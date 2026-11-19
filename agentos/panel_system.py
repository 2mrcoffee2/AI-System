"""Сводный статус сервисов и лента шагов задачи для панели 2.0."""

from __future__ import annotations

import json
import subprocess
from concurrent.futures import ThreadPoolExecutor

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query

from . import stacks
from .panel_media import SCENE_IMAGE, installed_roles, local_ollama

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


def docker_ready() -> str:
    """Вернуть ok, stopped или missing без вывода деталей окружения."""
    try:
        result = subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"],
                                capture_output=True, timeout=5, check=False)
    except FileNotFoundError:
        return "missing"
    except (OSError, subprocess.TimeoutExpired):
        return "stopped"
    return "ok" if result.returncode == 0 else "stopped"


def image_present(name: str) -> bool:
    try:
        return subprocess.run(["docker", "image", "inspect", name], timeout=5,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def ollama_ready(router) -> bool:
    if not local_ollama(router):
        return False
    try:
        with httpx.Client(trust_env=False) as client:
            client.get(router.cfg.ollama.base_url.rstrip("/") + "/api/tags", timeout=2).raise_for_status()
    except (httpx.HTTPError, ValueError):
        return False
    return True


def service(identifier, name, state, detail, fix=None, command=None):
    return {"id": identifier, "name": name, "state": state, "detail": detail,
            "fix": fix, "command": command}


def collect_status(worker) -> dict:
    """Собрать только имена и состояния: без путей, адресов и секретов."""
    router = worker.router
    images = stacks.sandbox_images(router.cfg.sandbox.image)
    with ThreadPoolExecutor(max_workers=6) as pool:
        ollama_future = pool.submit(ollama_ready, router)
        docker_future = pool.submit(docker_ready)
        image_futures = {name: pool.submit(image_present, name) for name in images}
        comfy = worker.media.providers.get("comfyui")
        comfy_future = pool.submit(comfy.capabilities) if comfy is not None and hasattr(comfy, "capabilities") else None
        ollama = ollama_future.result()
        docker = docker_future.result()
        present = {name: future.result() for name, future in image_futures.items()}
        capabilities = comfy_future.result() if comfy_future else None
    roles: dict[str, bool] = {}
    if ollama:
        try:
            roles = installed_roles(router)
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            roles = {}
    services = []
    missing_roles = [name for name, ready in roles.items() if not ready and name != "vision"]
    if not ollama:
        services.append(service("ollama", "Ollama", "error", "не отвечает",
                                "Запустите Ollama в Windows и проверьте связь из WSL", "ollama serve"))
    elif missing_roles:
        model = router.cfg.roles[missing_roles[0]].model
        services.append(service("ollama", "Ollama", "warn", f"нет ролей: {', '.join(missing_roles)}",
                                "Загрузите недостающую модель", f"ollama pull {model}"))
    else:
        services.append(service("ollama", "Ollama", "ok", "работает"))
    if docker == "ok":
        services.append(service("docker", "Docker", "ok", "работает"))
    else:
        services.append(service("docker", "Docker", "error" if docker == "missing" else "warn",
                                "не установлен" if docker == "missing" else "выключен",
                                "Запустите Docker Desktop с интеграцией WSL и проверьте", "docker info"))
    sandbox = [name for name in images if name != SCENE_IMAGE and not present[name]]
    services.append(service("sandbox", "Образы песочницы", "ok" if not sandbox else "error",
                            "собраны" if not sandbox else "не собраны: " + ", ".join(sandbox),
                            None if not sandbox else "Соберите образы песочницы",
                            None if not sandbox else BUILD_COMMAND))
    services.append(service("image_3d", "Образ 3D", "ok" if present[SCENE_IMAGE] else "error",
                            "собран" if present[SCENE_IMAGE] else "не собран",
                            None if present[SCENE_IMAGE] else "Соберите образы, включая agentos-sandbox:3d",
                            None if present[SCENE_IMAGE] else BUILD_COMMAND))
    if not router.cfg.comfyui.enabled or capabilities is None:
        services.append(service("comfyui", "ComfyUI", "warn", "выключен", COMFY_HINT, None))
    elif not capabilities.get("online"):
        services.append(service("comfyui", "ComfyUI", "error", "не отвечает", COMFY_HINT, None))
    elif not capabilities.get("checkpoints"):
        services.append(service("comfyui", "ComfyUI", "warn", "нет checkpoints",
                                "Положите checkpoint .safetensors в ComfyUI/models/checkpoints", None))
    else:
        services.append(service("comfyui", "ComfyUI", "ok", "работает"))
    from .unity import resolve as unity_references

    references = unity_references(router.cfg, worker.data_dir)
    if references.source == "unity":
        services.append(service("unity_refs", "Ссылки Unity", "ok", "каталог Unity (только чтение)"))
    else:
        services.append(service(
            "unity_refs", "Ссылки Unity", "warn", "заглушки: " + references.detail,
            "Скрипты Unity проверяются по упрощённым заглушкам. Для настоящих сборок задайте в config.local.yaml "
            "unity.managed_path, unity.allowed_roots и unity.allow_mount: true (docs/UNITY.md)", None))
    vision = router.cfg.roles.get("vision")
    if vision is None:
        services.append(service("vision", "Vision-модель", "warn", "не настроена",
                                "Добавьте роль vision в config.yaml", None))
    elif roles.get("vision"):
        services.append(service("vision", "Vision-модель", "ok", "установлена"))
    else:
        services.append(service("vision", "Vision-модель", "warn", "не установлена",
                                "Загрузите модель для фото и визуальной проверки 3D",
                                f"ollama pull {vision.model}"))
    telegram = router.cfg.telegram
    suffix = str(telegram.owner_id)[-3:] if telegram.owner_id and telegram.owner_id >= 1000 else ""
    detail = "владелец задан" + (f" · …{suffix}" if suffix else "") if telegram.owner_id else "владелец не задан"
    services.append(service("telegram", "Telegram", "ok" if telegram.enabled and telegram.owner_id else "warn", detail))
    return {"services": services, "checked_at": worker.store.now()}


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

    @routes.get("/system/status")
    def system_status() -> dict:
        return collect_status(worker)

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
