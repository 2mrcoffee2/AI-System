"""T19.8: метрики задач из журнала state.sqlite — стадии, роли, повторы, токены, исход.

Отдельной записи метрик нет: всё считается из уже записанных действий и событий
(model_metrics, gate, final_review, strategy_change), поэтому старые задачи тоже видны.
"""

from __future__ import annotations

import json
import statistics
from datetime import datetime

STAGE_TITLES = {"plan": "план", "model": "ход модели", "write": "запись файла", "tool": "другие инструменты",
                "verify": "проверка", "critic": "критик"}
FINISHED = {"done", "gave_up", "verify_failed", "unverified", "stuck", "budget_steps", "budget_time",
            "context_exhausted", "error", "failed", "cancelled", "completed"}
SPANS_SQL = """SELECT actions.task_id AS task_id, json_extract(actions.payload,'$.stage') AS stage,
        json_extract(actions.payload,'$.tool') AS tool, actions.result AS result,
        (SELECT timestamp FROM events WHERE events.task_id=actions.task_id AND component='action'
         AND json_extract(events.payload,'$.action_id')=actions.id ORDER BY sequence LIMIT 1) AS started,
        (SELECT timestamp FROM events WHERE events.task_id=actions.task_id AND component='action'
         AND json_extract(events.payload,'$.action_id')=actions.id ORDER BY sequence DESC LIMIT 1) AS ended
        FROM actions WHERE status='finished'"""
REVIEWS_SQL = """SELECT e.task_id AS task_id,
        (SELECT timestamp FROM events v WHERE v.task_id=e.task_id AND v.sequence<e.sequence
         AND v.component='action' ORDER BY v.sequence DESC LIMIT 1) AS started, e.timestamp AS ended
        FROM events e WHERE e.component='final_review'"""


def _seconds(started: str | None, ended: str | None) -> float | None:
    if not started or not ended:
        return None
    return max(0.0, (datetime.fromisoformat(ended) - datetime.fromisoformat(started)).total_seconds())


def stage_spans(db, task_id: str | None = None) -> list[tuple[str, str, float]]:
    """(задача, стадия, секунды) по завершённым действиям и итоговым проверкам Critic.

    Действия, отложенные до подтверждения человека, не входят: ожидание решения — не работа системы.
    """
    where, args = (" AND actions.task_id=?", (task_id,)) if task_id else ("", ())
    spans = []
    for row in db.execute(SPANS_SQL + where, args):
        if row["result"] and '"deferred": true' in row["result"]:
            continue
        stage = row["stage"]
        if stage == "tool":
            stage = "write" if row["tool"] in {"write_file", "edit_file"} else "tool"
        seconds = _seconds(row["started"], row["ended"])
        if stage in STAGE_TITLES and seconds is not None:
            spans.append((row["task_id"], stage, seconds))
    review_where, review_args = (" AND e.task_id=?", (task_id,)) if task_id else ("", ())
    for row in db.execute(REVIEWS_SQL + review_where, review_args):
        seconds = _seconds(row["started"], row["ended"])
        if seconds is not None:
            spans.append((row["task_id"], "critic", seconds))
    return spans


def task_metrics(store, task_id: str) -> dict:
    """Сводка одной задачи."""
    task = store.task(task_id)
    with store.connection() as db:
        events = db.execute("SELECT timestamp, component, payload FROM events WHERE task_id=? ORDER BY sequence",
                            (task_id,)).fetchall()
        spans = stage_spans(db, task_id)
    stages: dict[str, float] = {}
    for _, stage, seconds in spans:
        stages[stage] = round(stages.get(stage, 0.0) + seconds, 3)
    roles: dict[str, dict] = {}
    gate_failures = critic_rejections = strategy_changes = 0
    for row in events:
        payload = json.loads(row["payload"])
        if row["component"] == "model_metrics":
            item = roles.setdefault(payload.get("role") or "?", {"calls": 0, "prompt_tokens": 0,
                                                                  "completion_tokens": 0, "model_s": 0.0})
            item["calls"] += 1
            item["prompt_tokens"] += int(payload.get("prompt_tokens") or 0)
            item["completion_tokens"] += int(payload.get("completion_tokens") or 0)
            item["model_s"] = round(item["model_s"] + float(payload.get("duration_s") or 0), 3)
        elif row["component"] == "gate" and not payload.get("ok"):
            gate_failures += 1
        elif row["component"] == "final_review" and not payload.get("solved"):
            critic_rejections += 1
        elif row["component"] == "strategy_change":
            strategy_changes += 1
    duration = _seconds(events[0]["timestamp"], events[-1]["timestamp"]) if events else None
    return {"task_id": task_id, "kind": task.get("kind"), "project_id": task.get("project_id"),
            "created": task["created"], "outcome": task["status"], "duration_s": duration, "stages": stages,
            "roles": roles, "model_calls": sum(item["calls"] for item in roles.values()),
            "prompt_tokens": sum(item["prompt_tokens"] for item in roles.values()),
            "completion_tokens": sum(item["completion_tokens"] for item in roles.values()),
            "retries": gate_failures + critic_rejections, "strategy_changes": strategy_changes}


def collect(store, *, project_id: str | None = None, limit: int = 200) -> list[dict]:
    """Сводки последних завершённых задач (новые первыми)."""
    marks = ",".join("?" for _ in FINISHED)
    clause, args = (" AND project_id=?", (project_id,)) if project_id else ("", ())
    with store.connection() as db:
        ids = [row["id"] for row in db.execute(
            f"SELECT id FROM tasks WHERE status IN ({marks}){clause} ORDER BY created DESC, rowid DESC LIMIT ?",
            (*sorted(FINISHED), *args, max(1, min(limit, 5000))))]
    return [task_metrics(store, task_id) for task_id in ids]


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 2) if values else None


def aggregate(rows: list[dict]) -> dict:
    """Итог по набору задач; пустой набор — пустая сводка (панель показывает подсказку)."""
    outcomes: dict[str, int] = {}
    for row in rows:
        outcomes[row["outcome"]] = outcomes.get(row["outcome"], 0) + 1
    stage_values: dict[str, list[float]] = {}
    roles: dict[str, dict] = {}
    for row in rows:
        for stage, seconds in row["stages"].items():
            stage_values.setdefault(stage, []).append(seconds)
        for role, item in row["roles"].items():
            total = roles.setdefault(role, {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "model_s": 0.0})
            for key in ("calls", "prompt_tokens", "completion_tokens"):
                total[key] += item[key]
            total["model_s"] = round(total["model_s"] + item["model_s"], 2)
    count = len(rows)
    tokens = [row["prompt_tokens"] + row["completion_tokens"] for row in rows]
    return {
        "tasks": count,
        "outcomes": dict(sorted(outcomes.items(), key=lambda item: (-item[1], item[0]))),
        "success_rate": round(outcomes.get("done", 0) / count, 3) if count else None,
        "duration_median_s": _median([row["duration_s"] for row in rows if row["duration_s"] is not None]),
        "tokens_per_task": round(statistics.mean(tokens)) if tokens else None,
        "retries_per_task": round(sum(row["retries"] for row in rows) / count, 2) if count else None,
        "strategy_changes": sum(row["strategy_changes"] for row in rows),
        "stages": {stage: {"title": STAGE_TITLES[stage], "median_s": _median(values), "total_s": round(sum(values), 1),
                           "tasks": len(values)}
                   for stage, values in sorted(stage_values.items(), key=lambda item: list(STAGE_TITLES).index(item[0]))},
        "roles": dict(sorted(roles.items())),
    }


def render_text(summary: dict) -> str:
    """Текст для `agentos stats`."""
    if not summary["tasks"]:
        return "Завершённых задач пока нет: статистика появится после первой задачи."
    head = (f"Задач: {summary['tasks']} · успешно: {round((summary['success_rate'] or 0) * 100)}% · "
            f"медиана длительности по часам (с ожиданием человека): {summary['duration_median_s']} с · токенов на задачу: {summary['tokens_per_task']} · "
            f"повторов проверки на задачу: {summary['retries_per_task']} · смен стратегии: {summary['strategy_changes']}")
    lines = [head,
             "Исходы: " + ", ".join(f"{name} {count}" for name, count in summary["outcomes"].items()),
             "Стадии (медиана на задачу, всего):"]
    lines += [f"  {item['title']}: {item['median_s']} с, всего {item['total_s']} с ({item['tasks']} задач)"
              for item in summary["stages"].values()]
    lines.append("Роли (вызовы, токены запроса/ответа, время модели):")
    lines += [f"  {role}: {item['calls']}, {item['prompt_tokens']}/{item['completion_tokens']}, {item['model_s']} с"
              for role, item in summary["roles"].items()]
    return "\n".join(lines)
