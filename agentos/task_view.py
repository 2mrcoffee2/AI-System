"""Единое отображение внутренних состояний и оценка времени кадра."""

from statistics import median

WAITING_STATES = {"pause_requested", "paused", "interrupted"}
PUBLIC_STATES = {"queued", "running", "awaiting_approval", "blocked", "cancelled", "done", "error"}


def public_status(status, stage=None):
    if (stage == "gpu_wait" and status == "running") or status in WAITING_STATES:
        return "blocked"
    if status == "cancel_requested":
        return "running"
    if status == "completed":
        return "done"
    return status if status in PUBLIC_STATES else "error"


GPU_WAIT_SQL = """
    SELECT CASE WHEN e.component='gpu_wait' THEN json_set(e.payload,'$.stage','gpu_wait') ELSE e.payload END
    FROM events e WHERE e.task_id=? AND e.component IN ('stage','gpu_wait') AND e.sequence>
      COALESCE((SELECT MAX(sequence) FROM events WHERE task_id=e.task_id AND
       component='state' AND json_extract(payload,'$.status')='running'),0)
    ORDER BY e.sequence DESC LIMIT 1
"""


def frame_time(store, task_id):
    """Медиана последних 12 кадров того же checkpoint и размера."""
    with store.connection() as db:
        start = db.execute("SELECT julianday(timestamp) FROM events WHERE task_id=? AND component='stage' "
                           "AND json_extract(payload,'$.stage')='generate' ORDER BY sequence DESC LIMIT 1",
                           (task_id,)).fetchone()
        if not start:
            return None
        rows = db.execute("""SELECT (julianday(end.timestamp) - (SELECT julianday(timestamp) FROM events
              WHERE task_id=t.id AND component='stage' AND json_extract(payload,'$.stage')='generate'
              ORDER BY sequence DESC LIMIT 1)) * 86400 AS seconds
            FROM tasks t JOIN panel_jobs j ON j.task_id=t.id JOIN panel_jobs current ON current.task_id=?
            JOIN events end ON end.task_id=t.id AND end.component='media_result'
            WHERE t.kind='image' AND t.status='done'
              AND json_extract(j.options,'$.options.checkpoint') IS json_extract(current.options,'$.options.checkpoint')
              AND json_extract(j.options,'$.options.width') IS json_extract(current.options,'$.options.width')
              AND json_extract(j.options,'$.options.height') IS json_extract(current.options,'$.options.height')
            ORDER BY end.sequence DESC LIMIT 12""", (task_id,)).fetchall()
        elapsed = db.execute("SELECT (julianday('now')-?)*86400", (start[0],)).fetchone()[0]
    durations = [row["seconds"] for row in rows if row["seconds"] and row["seconds"] > 0]
    if not durations:
        return None
    total = round(median(durations))
    return {"total_s": total, "remaining_s": max(0, total - round(elapsed or 0)), "samples": len(durations)}
