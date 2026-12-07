"""Окна, попытки и просмотр видеосерий поверх основной очереди панели."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

MAX_SERIES_ITEMS = 10
ACTIVE = {"running", "cancel_requested"}
RETRY_CODES = {"wan_unreachable"}


class SeriesWindow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: str = Field(max_length=24)
    cutoff: str = Field(max_length=24)
    zone: str = Field(min_length=1, max_length=80)

    def utc_bounds(self):
        try:
            zone = ZoneInfo(self.zone)
            values = []
            for raw in (self.start, self.cutoff):
                value = datetime.fromisoformat(raw)
                if value.tzinfo is not None or "T" not in raw:
                    raise ValueError
                instant = value.replace(tzinfo=zone)
                if (instant.utcoffset() != value.replace(tzinfo=zone, fold=1).utcoffset()
                        or instant.astimezone(UTC).astimezone(zone).replace(tzinfo=None) != value):
                    raise ValueError
                values.append(instant.astimezone(UTC))
        except (ZoneInfoNotFoundError, ValueError, OverflowError) as error:
            raise HTTPException(422, "Нужны местные дата и время, однозначные в выбранной зоне IANA.") from error
        start, cutoff = values
        if start >= cutoff:
            raise HTTPException(422, "Конец окна должен быть позже начала.")
        return start, cutoff


class SeriesResume(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int = Field(ge=1)
    window: SeriesWindow | None = None


class SeriesReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review: Literal["pending", "approved", "retry"]


def window_fields(window, now):
    if not window:
        return None, None, None
    start, cutoff = window.utc_bounds()
    if cutoff <= now:
        raise HTTPException(422, "Окно уже закончилось.")
    return start.isoformat(), cutoff.isoformat(), window.zone


def queue_phase(series, now):
    if series["cancelled_at"]:
        return "cancelled"
    if series["cutoff_at"] and now >= series["cutoff_at"]:
        return "expired"
    if series["start_at"] and now < series["start_at"]:
        return "scheduled"
    return "open"


class VideoSeries:
    def __init__(self, video):
        self.video = video
        self.worker = video.worker
        self.store = self.worker.store

    def existing(self, db, series):
        found = db.execute("SELECT project_id,fingerprint FROM video_series WHERE id=?",
                           (series["id"],)).fetchone()
        if not found:
            return None
        if (found["project_id"], found["fingerprint"]) != (series["project_id"], series["fingerprint"]):
            raise HTTPException(409, "Этот ключ отправки уже использован.")
        return [row[0] for row in db.execute("""SELECT task_id FROM video_attempts
            WHERE series_id=? AND attempt=1 ORDER BY item""", (series["id"],))]

    def insert(self, db, series):
        db.execute("""INSERT INTO video_series(id,project_id,created,fingerprint,start_at,cutoff_at,zone)
            VALUES (:id,:project_id,:created,:fingerprint,:start_at,:cutoff_at,:zone)""", series)

    def get(self, db, series_id, project_id):
        row = db.execute("SELECT * FROM video_series WHERE id=? AND project_id=?",
                         (series_id, project_id)).fetchone()
        if row is None:
            raise HTTPException(404, "Серия не найдена в этом проекте.")
        return dict(row)

    def list(self, project_id):
        self.video.project(project_id)
        with self.store.connection() as db:
            return [dict(row) for row in db.execute("""SELECT id,created,start_at,cutoff_at
                FROM video_series WHERE project_id=? ORDER BY created DESC,id DESC LIMIT 50""", (project_id,))]

    def rows(self, db, series_id):
        return db.execute("""
            SELECT va.*,t.status,t.request,t.created,
            (SELECT min(timestamp) FROM events WHERE task_id=t.id AND component='state'
              AND json_extract(payload,'$.status')='running') AS started,
            (SELECT max(timestamp) FROM events WHERE task_id=t.id AND component IN ('state','recovery')) AS changed
            FROM video_attempts AS va JOIN tasks AS t ON t.id=va.task_id
            WHERE va.series_id=? ORDER BY va.item, va.attempt
        """, (series_id,)).fetchall()

    def summary(self, series_id, project_id):
        self.video.project(project_id)
        now = self.store.now()
        with self.store.connection() as db:
            series = self.get(db, series_id, project_id)
            rows = self.rows(db, series_id)
            closed = [dict(row) for row in db.execute("""SELECT revision,start_at,cutoff_at,zone,deferred,resumed_at
                FROM video_closed_windows WHERE series_id=? ORDER BY revision""", (series_id,))]
        phase = queue_phase(series, now)
        groups = {}
        for row in rows:
            groups.setdefault(row["item"], []).append(row)
        counts = dict.fromkeys(("generated", "valid", "reviewed", "approved", "failed", "cancelled",
                                "deferred", "interrupted", "scheduled", "queued", "running", "retried"), 0)
        items = []
        for item, attempts in groups.items():
            latest = attempts[-1]
            task = self.store.task(latest["task_id"])
            video = self.video.status(task)
            status = latest["status"]
            if status == "queued" and phase in {"scheduled", "expired"}:
                status = "scheduled" if phase == "scheduled" else "deferred"
            elif status in ACTIVE:
                status = "running"
            if status in counts:
                counts[status] += 1
            valid = self.video.artifacts_ready(task, video["result"])
            if valid:
                counts["valid"] += 1
                counts["reviewed"] += latest["review"] != "pending"
                counts["approved"] += latest["review"] == "approved"
            counts["generated"] += any(row["status"] == "done" or
                self.video.media.latest(row["task_id"], "video_raw") is not None for row in attempts)
            counts["retried"] += len(attempts) > 1
            items.append({"item": item, "id": task["id"], "request": task["request"],
                          "status": status, "review": latest["review"], "valid": valid, "video": video,
                          "attempts": [{"id": row["task_id"], "attempt": row["attempt"], "status": row["status"],
                                        "reason": row["reason"], "review": row["review"]} for row in attempts]})
        active = counts["running"] + counts["queued"] + counts["scheduled"]
        end = now if active else max([series["created"], *(row["changed"] or row["created"] for row in rows),
                                      *([series["cutoff_at"]] if counts["deferred"] else [])])
        started = min((row["started"] for row in rows if row["started"]), default=end)
        elapsed = max(0, (datetime.fromisoformat(end) - datetime.fromisoformat(started)).total_seconds())
        return {key: value for key, value in series.items() if key != "fingerprint"} | {
            "phase": phase, "elapsed_s": round(elapsed), "counts": counts,
            "closed_windows": closed,
            "ids": [item["id"] for item in items], "items": items,
        }

    def resume(self, series_id, project_id, value):
        self.video.project(project_id)
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            series = self.get(db, series_id, project_id)
            if series["revision"] != value.revision:
                raise HTTPException(409, "Окно серии уже изменилось. Обновите сводку.")
            deferred = db.execute("""
                SELECT count(*) FROM video_attempts JOIN tasks ON tasks.id=video_attempts.task_id
                WHERE series_id=? AND tasks.status='queued'""", (series_id,)).fetchone()[0]
            resumed = self.store.now()
            if queue_phase(series, resumed) != "expired" or not deferred:
                raise HTTPException(409, "У серии нет отложенных задач.")
            start, cutoff, zone = window_fields(value.window, datetime.now(UTC))
            db.execute("""INSERT INTO video_closed_windows
                (series_id,revision,start_at,cutoff_at,zone,deferred,resumed_at)
                VALUES (:id,:revision,:start_at,:cutoff_at,:zone,:deferred,:resumed)""",
                series | {"deferred": deferred, "resumed": resumed})
            db.execute("""UPDATE video_series SET start_at=?,cutoff_at=?,zone=?,revision=revision+1
                WHERE id=?""", (start, cutoff, zone, series_id))
        self.worker.wake.set()
        return self.summary(series_id, project_id)

    def cancel(self, series_id, project_id):
        self.video.project(project_id)
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self.get(db, series_id, project_id)
            db.execute("UPDATE video_series SET cancelled_at=coalesce(cancelled_at,?) WHERE id=?",
                       (self.store.now(), series_id))
            ids = []
            for row in self.rows(db, series_id):
                tid = row["task_id"]
                if row["status"] == "queued":
                    db.execute("UPDATE tasks SET status='cancelled' WHERE id=?", (tid,))
                    self.store._event(db, tid, "state", {"status": "cancelled"})
                elif row["status"] in ACTIVE:
                    ids.append(tid)
        for task_id in ids:
            self.worker.cancel(task_id)
        return self.summary(series_id, project_id)

    def review(self, series_id, project_id, task_id, value):
        self.video.project(project_id)
        task = self.store.task(task_id) if self.contains(series_id, project_id, task_id) else None
        if task is None:
            raise HTTPException(404, "Попытка не найдена.")
        if not self.video.artifacts_ready(task, self.video.result(task)):
            raise HTTPException(409, "Для просмотра нужен проверенный экспорт.")
        with self.store.connection() as db:
            db.execute("UPDATE video_attempts SET review=?,reviewed_at=? WHERE task_id=?",
                       (value.review, self.store.now(), task_id))
        return self.summary(series_id, project_id)

    def decisions(self, series_id, project_id):
        """Строки таблицы ручной приёмки: язык озвучки, решение, когда принято."""
        self.video.project(project_id)
        with self.store.connection() as db:
            self.get(db, series_id, project_id)
            rows = self.rows(db, series_id)
        return [{
            "item": row["item"], "attempt": row["attempt"], "task_id": row["task_id"],
            "status": row["status"],
            "language": self.video.status(self.store.task(row["task_id"]))["speech"]["language"],
            "review": row["review"], "reviewed_at": row["reviewed_at"] or "", "request": row["request"],
        } for row in rows]

    def contains(self, series_id, project_id, task_id):
        with self.store.connection() as db:
            self.get(db, series_id, project_id)
            return bool(db.execute("SELECT 1 FROM video_attempts WHERE series_id=? AND task_id=?",
                                   (series_id, task_id)).fetchone())

    def retry_transient(self, task):
        error = self.video.media.latest(task["id"], "video_error") or {}
        if error.get("code") in RETRY_CODES:
            self.rerun(task, error["code"], automatic=True)

    def rerun(self, task, reason="manual", *, automatic=False):
        tid = task["id"]
        sent = self.video.media.latest(tid, "wan_dispatch") is not None
        reconciled = self.video.media.latest(tid, "video_reconciliation") or {}
        if automatic and sent:
            return None
        if (sent and task["status"] != "done" and reconciled.get("external") not in {"done", "failed"}
                and self.video.media.latest(tid, "video_raw") is None):
            raise HTTPException(409, "Сначала подтвердите завершение прежнего задания в ComfyUI.")
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT va.*,vs.cancelled_at, p.options,t.status
                FROM video_attempts va JOIN video_series vs ON vs.id=va.series_id
                JOIN panel_jobs p ON p.task_id=va.task_id JOIN tasks t ON t.id=va.task_id
                WHERE va.task_id=?""", (tid,)).fetchone()
            if row is None or row["cancelled_at"] or (automatic and row["attempt"] != 1):
                if automatic:
                    return None
                raise HTTPException(409, "Повтор для этой серии недоступен.")
            if row["status"] not in {"done", "failed", "cancelled", "interrupted"}:
                raise HTTPException(409, "Дождитесь завершения текущей попытки.")
            subsequent = db.execute("""SELECT task_id FROM video_attempts
                WHERE series_id=? AND item=? AND attempt=?""",
                (row["series_id"], row["item"], row["attempt"] + 1)).fetchone()
            if subsequent:
                return subsequent[0]
            options = json.loads(row["options"])
            reference = self.video.first_frame(tid, options)
            new_id = self.worker._insert_job(db, task["request"], task["criteria"],
                                             task["project_id"], "video", options, reference)
            retry_at = (datetime.now(UTC) + timedelta(seconds=15)).isoformat() if automatic else None
            db.execute("""INSERT INTO video_attempts(task_id,series_id,item,attempt,reason,not_before)
                VALUES(?,?,?,?,?,?)""", (new_id, row["series_id"], row["item"], row["attempt"] + 1, reason, retry_at))
        self.worker.wake.set()
        return new_id
