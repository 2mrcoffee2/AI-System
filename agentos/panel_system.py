"""Сводный статус сервисов и лента шагов задачи для панели 2.0."""

from __future__ import annotations

import json
import subprocess

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query

from . import stacks
from .panel_media import SCENE_IMAGE, local_ollama
from .status_monitor import StatusMonitor, unknown

BUILD_COMMAND = "cd ~/agent-os && source .venv/bin/activate && agentos sandbox build --all"
COMFY_HINT = ("Запустите ComfyUI на 127.0.0.1:8188 (portable: run_nvidia_gpu.bat --lowvram) "
              "и включите comfyui.enabled: true в config.local.yaml, см. docs/COMFYUI.md")
TOOL_TITLES = {
    "write_file": "Запись файла", "edit_file": "Правка файла", "read_file": "Чтение файла",
    "list_dir": "Просмотр папки", "search": "Поиск по проекту", "find_code": "Поиск кода",
    "repo_map": "Карта проекта", "run_command": "Команда в песочнице", "finish": "Завершение",
    "web_search": "Веб-поиск", "web_fetch": "Загрузка страницы", "study_library": "Изучение библиотеки",
    "request_dependency": "Запрос зависимости",
}
STAGE_TITLES = {
    "plan": "План", "model": "Ход модели", "verify": "Проверка результата",
    "image_generate": "Генерация изображения", "describe_photo": "Описание фото",
    "render": "Рендер и геометрия", "vision": "Визуальная проверка",
}


def service(state, reason, detail, fix=None, command=None):
    return {"state": state, "reason": reason, "detail": detail, "fix": fix, "command": command}


def docker_command(args, timeout):
    result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout, check=False)
    if result.returncode:
        raise OSError("Docker недоступен")
    return result.stdout


def ollama_models(cfg, timeout):
    with httpx.Client(trust_env=False) as client:
        response = client.get(cfg.ollama.base_url.rstrip("/") + "/api/tags", timeout=timeout)
        response.raise_for_status()
        models = response.json()["models"]
    if not isinstance(models, list) or any(not isinstance(item["name"], str) for item in models):
        raise ValueError("Некорректный список моделей")
    return {item["name"] for item in models}


def status_probes(worker):
    router, cfg = worker.router, worker.router.cfg
    timeout = cfg.status.timeout_s

    def ollama():
        if not local_ollama(router):
            return dict.fromkeys(("ollama", "vision"), unknown("disabled"))
        names = ollama_models(cfg, timeout)
        missing = [role for role, spec in cfg.roles.items()
                   if spec.model not in names and spec.model + ":latest" not in names]
        general = next((role for role in missing if role != "vision"), None)
        def absent(role):
            return service("failed", "model_missing", "модель не установлена",
                           "Загрузите недостающую модель", "ollama pull " + cfg.roles[role].model)
        return {"ollama": absent(general) if general else service("ok", "ready", "работает"),
                "vision": (unknown("disabled") if "vision" not in cfg.roles else
                           absent("vision") if "vision" in missing else service("ok", "ready", "установлена"))}

    def docker():
        try:
            docker_command(["version", "--format", "{{.Server.Version}}"], timeout)
        except FileNotFoundError:
            return {"docker": service("failed", "docker_missing", "не установлен")}
        return {"docker": service("ok", "ready", "работает")}

    def images():
        tags = set(docker_command(["image", "ls", "--format", "{{.Repository}}:{{.Tag}}"], timeout).splitlines())
        required = set(stacks.sandbox_images(cfg.sandbox.image)) - {SCENE_IMAGE}
        def check(missing):
            return (service("failed", "no_image", "не собран: " + ", ".join(sorted(missing)),
                            "Соберите образы песочницы", BUILD_COMMAND) if missing else service("ok", "ready", "собран"))
        return {"sandbox": check(required - tags), "image_3d": check({SCENE_IMAGE} - tags)}

    def comfyui():
        adapter = worker.media.providers.get("comfyui")
        if not cfg.comfyui.enabled or adapter is None:
            return {"comfyui": service("unknown", "disabled", "выключен", COMFY_HINT)}
        with adapter.client() as client:
            data = adapter.json(client, "GET", "/object_info/CheckpointLoaderSimple", timeout=timeout)
        names = data["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"][0]
        if not isinstance(names, list) or any(not isinstance(name, str) for name in names):
            raise ValueError("Некорректный ответ ComfyUI")
        return {"comfyui": (service("ok", "ready", "работает") if names else
                            service("failed", "model_missing", "нет checkpoints", "Установите checkpoint вручную"))}

    def unity():
        from .unity import resolve as unity_references

        references = unity_references(cfg, worker.data_dir)
        return {"unity_refs": service("ok", "ready", "каталог Unity (только чтение)") if references.source == "unity" else
                service("unknown", "disabled", "заглушки: " + references.detail,
                        "Для ссылочных сборок задайте unity.managed_path и unity.allow_mount в config.local.yaml")}

    def telegram():
        owner = cfg.telegram.owner_id
        suffix = f" · …{str(owner)[-3:]}" if owner and owner >= 1000 else ""
        return {"telegram": (service("ok", "ready", "владелец задан" + suffix) if cfg.telegram.enabled and owner else
                             service("unknown", "disabled", "владелец не задан" if not owner else "выключен"))}

    return {
        "ollama": ({"ollama": "Ollama", "vision": "Vision-модель"}, ollama),
        "docker": ({"docker": "Docker"}, docker),
        "images": ({"sandbox": "Образы песочницы", "image_3d": "Образ 3D"}, images),
        "comfyui": ({"comfyui": "ComfyUI"}, comfyui),
        "unity": ({"unity_refs": "Ссылки Unity"}, unity),
        "telegram": ({"telegram": "Telegram"}, telegram),
    }


def summarize_step(payload: dict, status: str, result: dict | None) -> dict:
    """Превратить действие в строку ленты без полного вывода инструментов."""
    stage = payload.get("stage", "")
    tool = payload.get("tool")
    title = TOOL_TITLES.get(tool, tool) if stage == "tool" and tool else STAGE_TITLES.get(stage, stage or "Действие")
    if stage == "model" and payload.get("step") is not None:
        title += f" · шаг {payload['step'] + 1}"
    meta = []
    if payload.get("role"):
        meta.append(payload["role"])
    if tool:
        meta.append(tool)
    arguments = payload.get("arguments")
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            arguments = {}
    if isinstance(arguments, dict):
        target = arguments.get("path") or arguments.get("cmd") or arguments.get("query") or arguments.get("url")
        if isinstance(target, str) and target:
            meta.append(target[:120])
    outcome = "running" if status == "running" else "unknown" if status == "unknown" else "done"
    if isinstance(result, dict):
        if result.get("deferred"):
            outcome = "waiting"
        elif result.get("ok") is False:
            outcome = "failed"
            output = result.get("output")
            if isinstance(output, str) and output:
                meta.append(output.strip().splitlines()[0][:120])
        message = result.get("message")
        if isinstance(message, dict):
            calls = [call.get("function", {}).get("name") for call in message.get("tool_calls") or []
                     if isinstance(call, dict)]
            if calls:
                meta.append("→ " + ", ".join(name for name in calls if name))
    return {"title": title, "meta": " · ".join(meta), "outcome": outcome}


def system_routes(worker, authorize):
    routes = APIRouter(dependencies=[Depends(authorize)])
    monitor = StatusMonitor(status_probes(worker), worker.store.now, worker.router.cfg.status.ttl_s)

    @routes.get("/system/status")
    def system_status(refresh: bool = False) -> dict:
        return monitor.snapshot(force=refresh)

    @routes.get("/system/stats")
    def system_stats(project_id: str | None = Query(None, max_length=80),
                     limit: int = Query(200, ge=1, le=1000)) -> dict:
        """T19.8: сводка завершённых задач; пустая база — tasks: 0 (панель показывает подсказку)."""
        from .task_stats import aggregate, collect

        return aggregate(collect(worker.store, project_id=project_id, limit=limit))

    @routes.get("/tasks/{task_id}/steps")
    def task_steps(task_id: str) -> list[dict]:
        try:
            worker.store.task(task_id)
        except KeyError as error:
            raise HTTPException(404, "Задача не найдена") from error
        with worker.store.connection() as db:
            rows = db.execute("""SELECT actions.id, actions.payload, actions.status, actions.result,
                (SELECT timestamp FROM events WHERE events.task_id=actions.task_id AND component='action'
                 AND json_extract(events.payload,'$.action_id')=actions.id ORDER BY sequence LIMIT 1) AS started,
                (SELECT timestamp FROM events WHERE events.task_id=actions.task_id AND component='action'
                 AND json_extract(events.payload,'$.action_id')=actions.id
                 AND json_extract(events.payload,'$.status')!='running' ORDER BY sequence DESC LIMIT 1) AS ended
                FROM actions WHERE task_id=? ORDER BY rowid DESC LIMIT 200""", (task_id,)).fetchall()
        steps = []
        for row in reversed(rows):
            try:
                payload = json.loads(row["payload"])
                result = json.loads(row["result"]) if row["result"] else None
            except ValueError:
                payload, result = {}, None
            steps.append({"id": row["id"], "started": row["started"], "ended": row["ended"],
                          **summarize_step(payload if isinstance(payload, dict) else {}, row["status"],
                                           result if isinstance(result, dict) else None)})
        return steps

    return routes
