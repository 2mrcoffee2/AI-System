"""Сумма наблюдаемых проверок нейро-кандидата, без оценок владельца."""

from math import isfinite


def unit(value):
    if type(value) not in (int, float) or not isfinite(value):
        return None
    return min(1.0, max(0.0, value))


def neural_score(report):
    finish = report.get("finish", {})
    mesh = finish.get("after", {})
    fidelity = report.get("fidelity", {})
    iou = unit(fidelity.get("silhouette_iou"))
    delta = unit_distance(fidelity.get("color_delta"))
    rig = finish.get("rig_quality") or {}
    critic = report.get("critic") or {}
    grade = critic.get("score")
    checks = {
        "closed": int(mesh["watertight"]) if isinstance(mesh.get("watertight"), bool) else None,
        "shells": int(mesh["shells"] == 1) if type(mesh.get("shells")) is int else None,
        "anatomy": unit((finish.get("anatomy") or {}).get("bilateral_fit")),
        "silhouette": iou,
        "color": delta,
        "rig_quality": {"ok": 1, "suspect": .5, "failed": 0}.get(rig.get("status")),
        "critic": (grade-1)/4 if type(grade) in (float, int) and 1 <= grade <= 5 else None,
    }
    return {"total": round(sum(value for value in checks.values() if value is not None), 4),
            "checks": checks}


def unit_distance(value):
    if type(value) not in (int, float) or not isfinite(value) or value < 0:
        return None
    return unit(1 - value / 441.673)
