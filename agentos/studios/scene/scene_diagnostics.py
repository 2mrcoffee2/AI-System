"""Диагностика 3D без передачи содержимого запросов и ответов модели."""

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

_REASONS = {
    "StructuredOutputError": ("Модель vision не вернула корректный JSON.",
                              "Повторите задачу. При повторном сбое выберите instruct-вариант модели vision."),
    "OllamaTimeout": ("Истекло время ожидания Ollama.", "Проверьте нагрузку Ollama и повторите задачу."),
    "OllamaUnavailable": ("Ollama недоступна.", "Запустите локальную Ollama и повторите задачу."),
    "blender_python": ("Проверка пыталась импортировать bpy обычным Python.",
                       "Повторите задачу с проверкой сценария внутри Blender."),
    "stuck": ("Агент остановился после повторных неудачных действий.",
              "Уточните описание сцены или повторите с другой локальной моделью кодера."),
    "verify_failed": ("Дочерняя задача не прошла проверку сценария.",
                      "Проверьте сценарий выбранным движком и повторите задачу."),
    "preview_unassessable": ("Объект неразличим на превью.",
                             "Проверьте кадрирование и освещение после контрольного рендера."),
    "review_failed": ("Сцена не прошла проверку требований.", "Уточните описание или допуски и повторите задачу."),
}
# G.3: OpenSCAD собирает тела из примитивов и не воспроизводит органические формы
# (ствол, крона, корни). Если пользователь выбрал его явно для такого описания и
# агент не справился, совет "проверьте модели" бесполезен — нужна другая подсказка.
_ORGANIC = re.compile(
    r"\btrees?\b|\boaks?\b|canopy|foliage|trunk|roots?|gnarled|organic"
    r"|дерев|дуб|крон[аы]|ствол|корн|листв|органич", re.IGNORECASE)
_STAGES = {
    "specify": ("Не удалось получить описание объекта по схеме.",
                "Уточните тип объекта, форму и основные детали, затем повторите."),
    "describe_photo": ("Фото не удалось описать.", "Проверьте референс PNG или JPEG и модель vision."),
    "model": ("Агент не завершил создание сценария.", "Проверьте локальные модели и повторите задачу."),
    "openscad_verify": ("OpenSCAD не создал STL.", "Проверьте доступность образа Docker для 3D и повторите задачу."),
    "render": ("Рендер завершился ошибкой.", "Проверьте сценарий и образ Docker для 3D."),
    "geometry": ("Не удалось проверить геометрию.", "Проверьте требования к сетке и повторите задачу."),
    "vision": ("Визуальная проверка не завершилась.", "Проверьте модель vision и повторите задачу."),
    "prepare_result": ("Не удалось подготовить STL или PNG.", "Повторите задачу для создания новых файлов."),
}


def scene_failure(stage: str | None, attempt: int | None, error: str,
                  *, child_id: str | None = None, backend: str | None = None,
                  description: str | None = None) -> dict:
    """Сформировать безопасную причину для истории задачи."""
    reason, next_step = _REASONS.get(error) or _STAGES.get(stage, (
        "Подробности сбоя не сохранились.", "Повторите задачу для записи диагностики."))
    if backend == "openscad" and error == "verify_failed":
        next_step = "Проверьте вывод компилятора OpenSCAD и исправьте model.scad."
    if stage == "specify" and error == "StructuredOutputError":
        reason, next_step = _STAGES[stage]
    if backend == "openscad" and stage == "model" and description and _ORGANIC.search(description):
        next_step = ("OpenSCAD собирает тела из примитивов и не воспроизводит органические формы "
                     "(ствол, крона, корни). Выберите Blender или режим «игровой объект».")
    return {"stage": stage, "attempt": attempt, "reason": reason, "next_step": next_step,
            **({"child_id": child_id} if child_id else {})}


def archived_model_failure(data_dir: Path, attempt: int | None, status: str) -> dict:
    """Восстановить связь и известный признак ошибки из старой дочерней базы."""
    path = data_dir / "state.sqlite"
    failure = scene_failure("model", attempt, status)
    if path.is_symlink() or data_dir.is_symlink() or not path.is_file():
        return failure
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            child = db.execute("SELECT id FROM tasks ORDER BY rowid DESC LIMIT 1").fetchone()
            if not child or not re.fullmatch("[0-9a-f]{32}", child[0]):
                return failure
            signature = db.execute(
                "SELECT 1 FROM events WHERE task_id=? AND component='final_review' "
                "AND instr(payload, ?) > 0 LIMIT 1", (child[0], "No module named 'bpy'")).fetchone()
            return scene_failure("model", attempt, "blender_python" if signature else status, child_id=child[0])
    except sqlite3.Error:
        return failure


def recorded_blender_failure(data_dir: Path, failure: dict) -> dict:
    """Уточнить сохранённую ошибку выполнения по известной сигнатуре, без вывода журнала."""
    path = data_dir / "state.sqlite"
    child_id = failure.get("child_id") or ""
    if (failure.get("stage") != "model" or not re.fullmatch("[0-9a-f]{32}", child_id)
            or path.is_symlink() or data_dir.is_symlink() or not path.is_file()):
        return failure
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            match = db.execute(
                "SELECT 1 FROM actions WHERE task_id=? AND json_extract(payload, '$.stage')='verify' "
                "AND json_extract(result, '$.exit_code') != 0 AND instr(result, ?) > 0 LIMIT 1",
                (child_id, "Mesh' object has no attribute 'use_auto_smooth'")).fetchone()
    except sqlite3.Error:
        return failure
    if match:
        return {**failure, "step": "blender_verify",
                "reason": "Сценарий обращается к Mesh.use_auto_smooth, которого нет в Blender 4.3.",
                "next_step": "Уточните в запросе версию Blender и повторите задачу с совместимым сценарием."}
    return failure


def recorded_openscad_failure(data_dir: Path, failure: dict) -> dict:
    """Показать первый сбой компиляции или подтверждённый пробел старой проверки."""
    path = data_dir / "state.sqlite"
    child_id = failure.get("child_id") or ""
    if (failure.get("stage") != "model" or not re.fullmatch("[0-9a-f]{32}", child_id)
            or path.is_symlink() or data_dir.is_symlink() or not path.is_file()):
        return failure
    try:
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as db:
            actions = db.execute("""SELECT payload,result FROM actions WHERE task_id=?
                AND json_extract(payload,'$.stage')='verify' AND result IS NOT NULL ORDER BY rowid""", (child_id,)).fetchall()
            rejected = db.execute("""SELECT 1 FROM events WHERE task_id=? AND component='final_review'
                AND json_extract(payload,'$.critic_passed')=0 LIMIT 1""", (child_id,)).fetchone()
    except sqlite3.Error:
        return failure
    actions = [(json.loads(command).get("command", ""), json.loads(result)) for command, result in actions]
    for command, result in actions:
        if "openscad" in command and (result.get("exit_code") or result.get("timed_out")):
            lines = result.get("stderr", "").splitlines()
            prefixes = ("ERROR:", "Parser error", "WARNING:", "Can't open input file")
            message = next((line for line in lines if line.lstrip().startswith(prefixes)), "")
            detail = ("истекло время проверки" if result.get("timed_out")
                      else f"код {result['exit_code']}" + (f" · {message.strip()[:240]}" if message else ""))
            return {**failure, "step": "openscad_verify", "reason": f"OpenSCAD: {detail}.",
                    "next_step": "Исправьте model.scad и повторите задачу."}
    if rejected and actions and all(command == "test -s model.scad" for command, _ in actions):
        return {**failure, "step": "openscad_verify",
                "reason": "Проверили только наличие model.scad. Критик отклонил сценарий без результата компиляции OpenSCAD.",
                "next_step": "Повторите задачу со штатной проверкой компилятором OpenSCAD."}
    return failure
