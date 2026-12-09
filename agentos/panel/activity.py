"""Состояние очереди и ожидающие решения во всех проектах панели."""

import asyncio
import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from ..core.task_view import public_status


def waiting(worker, task, stage=None, queue=None):
    if stage and stage.get("stage") == "gpu_wait":
        from ..core.task_view import GPU_WAIT_SQL

        with worker.store.connection() as db:
            candidates = db.execute("""SELECT t.id,t.project_id,t.kind,t.status,p.name FROM tasks t
                LEFT JOIN projects p ON p.id=t.project_id WHERE t.id!=? AND t.status='running'
                AND (t.kind='image')!=? ORDER BY t.created,t.id""", (task["id"], task["kind"] == "image")).fetchall()
            for owner in candidates:
                event = db.execute(GPU_WAIT_SQL, (owner["id"],)).fetchone()
                if event and json.loads(event[0]).get("stage") == "gpu_wait":
                    continue
                project = owner["name"] or "Без проекта"
                return {"code": "gpu", "text": f"Ждёт видеокарту: задача {owner['id'][:8]} в проекте «{project}»",
                        "blocker": dict(owner)}
        return {"code": "gpu", "text": "Ждёт видеокарту. " + stage.get("reason", ""), "blocker": None}
    if not queue:
        return None
    blocker = queue["blocker"]
    if blocker:
        with worker.store.connection() as db:
            row = db.execute("SELECT name FROM projects WHERE id=?", (blocker["project_id"],)).fetchone()
        project = row["name"] if row else "Без проекта"
        label = blocker["id"][:8]
        if queue["reason"] == "approval":
            return {"code": "approval", "text": f"Ждёт вашего подтверждения задачи {label} в проекте «{project}»",
                    "blocker": blocker}
        if task["project_id"] and task["project_id"] == blocker["project_id"]:
            return {"code": "project_write", "text": f"Ждёт завершения записи задачи {label} в проекте «{project}»",
                    "blocker": blocker}
        return {"code": "worker", "text": f"Ждёт воркер: задача {label} в проекте «{project}»", "blocker": blocker}
    return {"code": "worker", "text": "Воркер остановлен" if queue["reason"] == "stopped" else "Ждёт воркер",
            "blocker": None}


def snapshot(worker):
    from .worker import age_seconds

    with worker.store.connection() as db:
        columns = """SELECT t.id,t.project_id,t.kind,t.status,t.created,p.name AS project_name,
            t.chat_id,
            (SELECT timestamp FROM events WHERE task_id=t.id ORDER BY sequence DESC LIMIT 1) AS updated,
            (SELECT timestamp FROM events WHERE task_id=t.id AND component='state'
             AND json_extract(payload,'$.status')='running' ORDER BY sequence DESC LIMIT 1) AS started,
            (SELECT CASE WHEN component='gpu_wait' THEN json_set(payload,'$.stage','gpu_wait') ELSE payload END
             FROM events WHERE task_id=t.id AND component IN ('stage','gpu_wait')
              AND sequence > COALESCE((SELECT MAX(sequence) FROM events WHERE task_id=t.id
                 AND component='state' AND json_extract(payload,'$.status')='running'),0)
             ORDER BY sequence DESC LIMIT 1) AS stage,
            (SELECT payload FROM actions WHERE task_id=t.id AND status='running' ORDER BY rowid DESC LIMIT 1) AS action
            FROM tasks t LEFT JOIN projects p ON p.id=t.project_id
            WHERE t.archived=0 AND (t.project_id IS NULL OR p.archived=0 OR p.id IS NULL) """
        active_states = "('queued','running','awaiting_approval','pause_requested','cancel_requested')"
        active = db.execute(columns + f"AND t.status IN {active_states} ORDER BY t.created,t.id").fetchall()
        recent = db.execute(columns + f"AND t.status NOT IN {active_states} ORDER BY updated DESC,t.created DESC LIMIT 12").fetchall()

    result = {"running": [], "queued": [], "approvals": [], "recent": []}
    for row in (*active, *recent):
        task = {key: row[key] for key in ("id", "project_id", "kind", "status", "project_name", "chat_id", "updated")}
        stage = json.loads(row["stage"] or row["action"] or "{}")
        task["ui_status"] = public_status(task["status"], stage.get("stage"))
        if row["status"] == "awaiting_approval":
            for approval in worker.approvals(row["id"]):
                result["approvals"].append({**task, "approval_id": approval["approval_id"],
                                            "age_s": approval["age_s"], "stage": approval["name"]})
        elif row["status"] == "queued":
            reason = waiting(worker, task, queue=worker.queue_status(task))
            result["queued"].append({**task, "waiting": reason, "elapsed_s": int(age_seconds(row["created"]))})
        elif row["status"] in {"running", "pause_requested", "cancel_requested"}:
            reason = waiting(worker, task, stage)
            target = "queued" if reason else "running"
            result[target].append({**task, "stage": stage.get("stage"), "waiting": reason,
                                   "elapsed_s": int(age_seconds(row["started"] or row["created"]))})
        else:
            result["recent"].append(task)
    return result


def routes(worker, authorize):
    router = APIRouter(dependencies=[Depends(authorize)])

    @router.get("/activity")
    def activity():
        return snapshot(worker)

    @router.get("/activity/events")
    async def events(request: Request):
        async def stream():
            while not worker.stop_event.is_set() and not await request.is_disconnected():
                body = await asyncio.to_thread(snapshot, worker)
                yield "event: activity\ndata: " + json.dumps(body, ensure_ascii=False) + "\n\n"
                await asyncio.sleep(2)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    return router
