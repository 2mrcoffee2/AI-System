"""Базовые измерения производительности Agent-OS (T19.1): `agentos profile`.

Каждое измерение — строка «что, значение, единица, где получено». Числа без
источника не пишутся: если сервис недоступен, строка получает пометку
«измерить человеку» и команду. `--dry-run` использует подставные клиенты
(Ollama, nvidia-smi, Docker, ComfyUI) и проверяет только сбор и формат.
"""

from __future__ import annotations

import gzip
import json
import statistics
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import httpx

HUMAN = "измерить человеку"


@dataclass
class Measurement:
    group: str
    name: str
    value: float | None
    unit: str
    source: str            # «машина агента», «dry-run», HUMAN
    note: str = ""
    details: dict = field(default_factory=dict)

    def cell(self) -> str:
        if self.value is None:
            return "—"
        return f"{self.value:.3f}".rstrip("0").rstrip(".") if isinstance(self.value, float) else str(self.value)


def _ms(seconds: float) -> float:
    return round(seconds * 1000, 1)


# ---------- Ollama ----------

def ollama_role(client: httpx.Client, role: str, model: str, *, clock=time.perf_counter, source: str,
                num_predict: int = 48, vram: Callable | None = None) -> list[Measurement]:
    """Холодный и тёплый старт одной роли: TTFT, ток/с, загрузка, выгрузка."""
    rows: list[Measurement] = []

    def unload() -> float:
        started = clock()
        client.post("/api/generate", json={"model": model, "keep_alive": 0}, timeout=120).raise_for_status()
        return clock() - started

    def generate() -> dict:
        body = {"model": model, "prompt": "Ответь одним словом: готов?", "stream": True, "think": False,
                "keep_alive": "5m", "options": {"num_predict": num_predict, "temperature": 0}}
        started = clock()
        first, final = None, {}
        with client.stream("POST", "/api/generate", json=body, timeout=900) as response:
            if response.status_code == 400 and "think" in response.read().decode("utf-8", "replace"):
                body.pop("think")
                return generate_plain(body, started)
            response.raise_for_status()
            for line in response.iter_lines():
                if not line:
                    continue
                chunk = json.loads(line)
                if first is None and (chunk.get("response") or chunk.get("thinking")):
                    first = clock() - started
                if chunk.get("done"):
                    final = chunk
        return {"ttft": first, "total": clock() - started, **final}

    def generate_plain(body, started) -> dict:
        first, final = None, {}
        with client.stream("POST", "/api/generate", json=body, timeout=900) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if line:
                    chunk = json.loads(line)
                    if first is None and (chunk.get("response") or chunk.get("thinking")):
                        first = clock() - started
                    if chunk.get("done"):
                        final = chunk
        return {"ttft": first, "total": clock() - started, **final}

    unload()
    for phase in ("холодный", "тёплый"):
        result = generate()
        eval_s = (result.get("eval_duration") or 0) / 1e9
        rate = (result.get("eval_count") or 0) / eval_s if eval_s else None
        rows += [
            Measurement("ollama", f"{role} ({model}) · {phase} · время первого токена", _ms(result["ttft"] or 0), "мс", source),
            Measurement("ollama", f"{role} ({model}) · {phase} · токены/с", round(rate, 1) if rate else None, "ток/с", source),
        ]
        if phase == "холодный":
            rows.append(Measurement("ollama", f"{role} ({model}) · загрузка модели",
                                    round((result.get("load_duration") or 0) / 1e9, 2), "с", source))
    # Видеопамять — пока модель загружена (до выгрузки).
    used = vram() if vram is not None else None
    if used is not None:
        rows.append(Measurement("gpu", f"видеопамять с загруженной {role} ({model})", used, "МиБ", source))
    rows.append(Measurement("ollama", f"{role} ({model}) · выгрузка (keep_alive 0)", _ms(unload()), "мс", source))
    return rows


def ollama_roles(cfg, roles: list[str] | None, *, transport=None, source: str, vram: Callable | None = None,
                 clock=time.perf_counter) -> list[Measurement]:
    base = cfg.ollama.base_url.rstrip("/")
    selected = [name for name in (roles or cfg.roles) if name in cfg.roles and name != "embed"]
    rows: list[Measurement] = []
    try:
        with httpx.Client(base_url=base, trust_env=False, transport=transport) as client:
            client.get("/api/tags", timeout=5).raise_for_status()
            for role in selected:
                model = cfg.roles[role].model
                rows += ollama_role(client, role, model, clock=clock, source=source, vram=vram)
    except (httpx.HTTPError, ValueError) as error:
        rows.append(Measurement("ollama", "Ollama недоступна: " + type(error).__name__, None, "", HUMAN,
                                "agentos profile --roles fast"))
    return rows


# ---------- GPU ----------

def nvidia_smi(run=subprocess.run) -> float | None:
    """Занятая видеопамять, МиБ, или None, если nvidia-smi недоступна."""
    try:
        result = run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                     capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode:
        return None
    try:
        return float(result.stdout.strip().splitlines()[0])
    except (ValueError, IndexError):
        return None


# ---------- Стадии задач из журнала ----------

def stage_durations(store, *, source: str) -> list[Measurement]:
    """Медиана длительности стадий по завершённым действиям в state.sqlite.

    Действия, отложенные до подтверждения человека, исключаются: иначе в «запись
    файла» попадает ожидание решения. Медиана устойчива к старым задачам, где
    подтверждение ждали внутри действия.
    """
    with store.connection() as db:
        rows = db.execute("""SELECT json_extract(actions.payload,'$.stage') AS stage,
                json_extract(actions.payload,'$.tool') AS tool, actions.result AS result,
                (SELECT timestamp FROM events WHERE events.task_id=actions.task_id AND component='action'
                 AND json_extract(events.payload,'$.action_id')=actions.id ORDER BY sequence LIMIT 1) AS started,
                (SELECT timestamp FROM events WHERE events.task_id=actions.task_id AND component='action'
                 AND json_extract(events.payload,'$.action_id')=actions.id ORDER BY sequence DESC LIMIT 1) AS ended
                FROM actions WHERE status='finished'""").fetchall()
        reviews = db.execute("""SELECT
                (SELECT timestamp FROM events v WHERE v.task_id=e.task_id AND v.sequence<e.sequence
                 AND v.component='action' ORDER BY v.sequence DESC LIMIT 1) AS started, e.timestamp AS ended
                FROM events e WHERE e.component='final_review'""").fetchall()
    groups: dict[str, list[float]] = {}

    def add(name, started, ended):
        if started and ended:
            seconds = (datetime.fromisoformat(ended) - datetime.fromisoformat(started)).total_seconds()
            groups.setdefault(name, []).append(seconds)

    names = {"plan": "план", "model": "ход модели", "verify": "проверка"}
    for row in rows:
        stage = row["stage"]
        if row["result"] and '"deferred": true' in row["result"]:
            continue
        if stage == "tool" and row["tool"] in {"write_file", "edit_file"}:
            add("запись файла", row["started"], row["ended"])
        elif stage in names:
            add(names[stage], row["started"], row["ended"])
    for row in reviews:
        add("критик", row["started"], row["ended"])
    if not groups:
        return [Measurement("задачи", "стадии стандартной задачи: в журнале нет завершённых задач", None, "", HUMAN,
                            "выполните задачу из scripts/live_checklist.md и повторите agentos profile")]
    return [Measurement("задачи", f"стадия «{name}» (медиана по {len(values)})", round(statistics.median(values), 2), "с",
                        source, details={"mean_s": round(statistics.mean(values), 2), "count": len(values)})
            for name, values in sorted(groups.items())]


# ---------- Docker ----------

def docker_overhead(image: str, runs: int, *, run_command: Callable | None = None, source: str) -> list[Measurement]:
    """Накладные расходы холодного `docker run` с флагами песочницы на пустой команде."""
    from .tools import DockerExecutor, Workspace

    with tempfile.TemporaryDirectory(prefix="agentos-perf-") as directory:
        executor = DockerExecutor(Workspace(directory), image, read_only_workspace=True)
        run = run_command or (lambda: executor.run("true", 60))
        durations = []
        try:
            for _ in range(runs):
                started = time.perf_counter()
                result = run()
                durations.append(time.perf_counter() - started)
                if getattr(result, "exit_code", 0) != 0:
                    raise RuntimeError("контейнер завершился с ошибкой")
        except Exception as error:  # noqa: BLE001 — любой сбой Docker превращается в пометку «измерить человеку»
            return [Measurement("docker", f"запуск контейнера {image}: {type(error).__name__}", None, "", HUMAN,
                                "agentos profile --docker-runs 10")]
    return [Measurement("docker", f"холодный запуск контейнера {image} (среднее из {runs})",
                        _ms(statistics.mean(durations)), "мс", source,
                        details={"min_ms": _ms(min(durations)), "max_ms": _ms(max(durations))})]


# Серия команд обычной задачи: проверки, тесты, линтер, файлы. Одинакова для «до» и «после».
SERIES_COMMANDS = [
    "python --version", "python -c 'print(sum(range(10)))'", "ls -la", "echo ok > /tmp/x && cat /tmp/x",
    "python -m pytest --version", "ruff --version", "python -c 'import json; print(json.dumps([1]))'",
    "test -d /work && echo work", "cat /etc/os-release | head -1", "true",
]


def docker_series(image: str, *, warm: bool, run_command: Callable | None = None,
                  source: str) -> list[Measurement]:
    """T19.4: серия из 10 команд одной задачи — новый контейнер на команду или один тёплый."""
    from .tools import DockerExecutor, Workspace

    label = "тёплый контейнер задачи" if warm else "контейнер на каждую команду"
    with tempfile.TemporaryDirectory(prefix="agentos-perf-") as directory:
        executor = DockerExecutor(Workspace(directory), image, read_only_workspace=True, warm=warm)
        started = time.perf_counter()
        try:
            for command in SERIES_COMMANDS:
                result = run_command() if run_command else executor.run(command, 120)
                if getattr(result, "exit_code", 0) != 0:
                    raise RuntimeError(f"команда {command!r} завершилась с ошибкой")
        except Exception as error:  # noqa: BLE001 — любой сбой Docker превращается в пометку «измерить человеку»
            return [Measurement("docker", f"серия из {len(SERIES_COMMANDS)} команд, {label}: {type(error).__name__}",
                                None, "", HUMAN, "agentos profile --docker-runs 5")]
        finally:
            executor.close()
        elapsed = time.perf_counter() - started
    return [Measurement("docker", f"серия из {len(SERIES_COMMANDS)} команд, {label}", round(elapsed, 2), "с", source)]


# ---------- SQLite, SSE, панель ----------

def sqlite_ops(*, source: str, count: int = 1000) -> list[Measurement]:
    from .state import Store

    with tempfile.TemporaryDirectory(prefix="agentos-perf-") as directory:
        store = Store(Path(directory) / "state.sqlite")
        task = store.create("perf")
        started = time.perf_counter()
        for index in range(count):
            with store.connection() as db:
                store._event(db, task, "perf", {"i": index})
        insert = (time.perf_counter() - started) / count
        started = time.perf_counter()
        for _ in range(100):
            store.events(task, after=count // 2, limit=100)
        query = (time.perf_counter() - started) / 100
        started = time.perf_counter()
        for _ in range(100):
            store.task(task)
        read = (time.perf_counter() - started) / 100
    return [Measurement("sqlite", "запись события (отдельная транзакция)", _ms(insert), "мс", source),
            Measurement("sqlite", "чтение 100 событий задачи", _ms(query), "мс", source),
            Measurement("sqlite", "чтение задачи", _ms(read), "мс", source)]


# Запросы панели на большой базе (T19.6): список задач проекта, карточка задачи, журнал действий.
PANEL_QUERIES = {
    "список задач проекта (50 новых)": (
        ("SELECT id,request,status,created,project_id,kind,chat_id,archived FROM tasks "
         "WHERE project_id=:id AND kind='code' AND archived=0 ORDER BY created DESC, rowid DESC LIMIT 50"), "project"),
    "карточка задачи: план и активное действие": (
        ("SELECT (SELECT result FROM actions WHERE task_id=:id AND status='finished' "
         "AND json_extract(payload,'$.stage')='plan' ORDER BY rowid DESC LIMIT 1), "
         "(SELECT payload FROM actions WHERE task_id=:id AND status='running' ORDER BY rowid DESC LIMIT 1)"), "task"),
    "журнал действий задачи (200)": (
        "SELECT id,payload,status FROM actions WHERE task_id=:id ORDER BY rowid DESC LIMIT 200", "task"),
    "занят ли проект (активная задача)": (
        "SELECT 1 FROM tasks WHERE project_id=:id AND status IN ('running','awaiting_approval') LIMIT 1", "project"),
}


def sqlite_queries(*, source: str, tasks: int = 3000, actions_per_task: int = 30, repeats: int = 200,
                   path: Path | None = None) -> list[Measurement]:
    """Время запросов панели на синтетической базе: tasks задач в 10 проектах, actions_per_task действий."""
    from .state import Store

    with tempfile.TemporaryDirectory(prefix="agentos-perf-") as directory:
        store = Store(path or Path(directory) / "state.sqlite")
        with store.connection() as db:
            db.executemany("INSERT INTO tasks(id,request,criteria,status,created,project_id,kind) VALUES(?,?,?,?,?,?,?)",
                           [(f"t{index}", "x", "", "done", f"2026-01-01T00:{index // 60 % 60:02d}:{index % 60:02d}.{index:06d}",
                             f"p{index % 10}", "code") for index in range(tasks)])
            db.executemany("INSERT INTO actions(id,task_id,payload,status,result) VALUES(?,?,?,?,?)",
                           [(f"a{task}-{index}", f"t{task}", '{"stage": "model"}' if index else '{"stage": "plan"}',
                             "finished", '{"plan": "p"}') for task in range(tasks) for index in range(actions_per_task)])
        rows = []
        with store.connection() as db:
            for name, (sql, kind) in PANEL_QUERIES.items():
                started = time.perf_counter()
                for index in range(repeats):
                    db.execute(sql, {"id": f"p{index % 10}" if kind == "project" else f"t{(index * 37) % tasks}"}).fetchall()
                rows.append(Measurement("sqlite", f"{name}, база {tasks} задач / {tasks * actions_per_task} действий",
                                        round((time.perf_counter() - started) / repeats * 1000, 3), "мс", source))
    return rows


def panel_load(*, source: str, requests: int = 20) -> list[Measurement]:
    """Размер страницы и статики (как есть и gzip) и время ответа API без сети."""
    from fastapi.testclient import TestClient

    from .config import Config
    from .panel import STATIC_DIR, create_app

    files = [STATIC_DIR.parent / "panel.html", *sorted(STATIC_DIR.glob("*.css")), *sorted(STATIC_DIR.glob("*.js"))]
    vendor = sorted((STATIC_DIR / "vendor").glob("*.js"))
    own = sum(path.stat().st_size for path in files)
    own_gz = sum(len(gzip.compress(path.read_bytes())) for path in files)
    vendor_size = sum(path.stat().st_size for path in vendor)
    vendor_gz = sum(len(gzip.compress(path.read_bytes())) for path in vendor)
    cfg = Config.model_validate({"roles": {"coder": {"model": "x"}}})
    with tempfile.TemporaryDirectory(prefix="agentos-perf-") as directory:
        client = TestClient(create_app(type("R", (), {"cfg": cfg})(), directory, token="perf"))
        headers = {"Host": "localhost"}
        paths = ["/", *[f"/static/{path.relative_to(STATIC_DIR).as_posix()}" for path in files[1:]]]
        transferred = 0
        started = time.perf_counter()
        for _ in range(requests):
            for path in paths:
                response = client.get(path, headers={**headers, "Accept-Encoding": "gzip"})
                transferred += int(response.headers.get("content-length") or len(response.content))
        per_page = (time.perf_counter() - started) / requests
        # Повторная загрузка: браузер присылает ETag; неизменённые файлы — 304 без тела.
        tags = {path: client.get(path, headers=headers).headers.get("etag") for path in paths}
        repeat = 0
        for path in paths:
            response = client.get(path, headers={**headers, "Accept-Encoding": "gzip",
                                                 **({"If-None-Match": tags[path]} if tags[path] else {})})
            repeat += len(response.content)
    return [Measurement("панель", "повторная загрузка страницы (тела ответов)", round(repeat / 1024, 1), "КБ", source),
Measurement("панель", "своя статика (html, css, js) без сжатия", round(own / 1024, 1), "КБ", source),
            Measurement("панель", "своя статика, gzip", round(own_gz / 1024, 1), "КБ", source),
            Measurement("панель", "передано при загрузке страницы (без Three.js)", round(transferred / requests / 1024, 1), "КБ", source),
            Measurement("панель", "Three.js без сжатия / gzip", round(vendor_size / 1024, 1), "КБ", source,
                        f"gzip {round(vendor_gz / 1024, 1)} КБ"),
            Measurement("панель", "ответ API на все файлы страницы (без сети)", _ms(per_page), "мс", source)]


def sse_latency(*, source: str, samples: int = 5) -> list[Measurement]:
    """Задержка от записи события до его чтения через SSE /tasks/{id}/events."""
    import asyncio

    from .config import Config
    from .panel import create_app

    cfg = Config.model_validate({"roles": {"coder": {"model": "x"}}})
    with tempfile.TemporaryDirectory(prefix="agentos-perf-") as directory:
        app = create_app(type("R", (), {"cfg": cfg})(), directory, token="perf")
        store = app.state.worker.store
        task = store.create("sse")
        route = next(item for item in app.routes if getattr(item, "path", None) == "/tasks/{task_id}/events")

        class Request:
            async def is_disconnected(self):
                return False

        async def measure():
            delays = []
            response = await route.endpoint(task, Request(), after=0)
            iterator = response.body_iterator
            await iterator.__anext__()  # событие state при создании
            for index in range(samples):
                await asyncio.sleep(0.13 * (index + 1) % 0.5)
                written = time.perf_counter()
                with store.connection() as db:
                    store._event(db, task, "perf", {"i": index})
                await iterator.__anext__()
                delays.append(time.perf_counter() - written)
            await iterator.aclose()
            return delays

        delays = asyncio.run(measure())
    return [Measurement("sse", f"задержка события SSE (среднее из {samples})", _ms(statistics.mean(delays)), "мс", source,
                        details={"max_ms": _ms(max(delays))})]


# ---------- ComfyUI ----------

def comfy_frames(endpoint: str, *, transport=None, source: str) -> list[Measurement]:
    """Время кадров по журналу ComfyUI (/api/jobs): генерация не запускается."""
    try:
        with httpx.Client(base_url=endpoint, trust_env=False, timeout=5, transport=transport) as client:
            response = client.get("/api/jobs")
            response.raise_for_status()
            jobs = [job for job in response.json().get("jobs", []) if job.get("status") == "completed"
                    and job.get("execution_end_time") is not None and job.get("execution_start_time") is not None]
    except (httpx.HTTPError, ValueError) as error:
        return [Measurement("comfyui", "ComfyUI недоступен: " + type(error).__name__, None, "", HUMAN,
                            "сгенерируйте кадр из панели и повторите agentos profile")]
    if not jobs:
        return [Measurement("comfyui", "время кадра: в журнале ComfyUI нет завершённых кадров", None, "", HUMAN,
                            "сгенерируйте кадр из панели и повторите agentos profile")]
    seconds = [(job["execution_end_time"] - job["execution_start_time"]) / 1000 for job in jobs]
    sizes = sorted({f"{job.get('preview_output', {}).get('metadata', {}).get('width')}×"
                    f"{job.get('preview_output', {}).get('metadata', {}).get('height')}" for job in jobs})
    return [Measurement("comfyui", f"время кадра по журналу ComfyUI ({len(jobs)} кадр., {', '.join(sizes)})",
                        round(statistics.mean(seconds), 1), "с", source,
                        details={"min_s": round(min(seconds), 1), "max_s": round(max(seconds), 1)})]


# ---------- T19.3: токены на задачу ----------

def context_benchmark(workdir: Path, *, read_cache: bool, smart_truncate: bool, edit_hint: bool) -> dict:
    """Фиксированный сценарий подставной модели: сколько токенов уходит в модель за задачу.

    Сценарий: дважды list_dir и трижды read_file одного файла, pytest с длинным
    выводом (ошибка в середине), точечная правка, finish. Флаги выключены —
    поведение до T19.3.
    """
    from .config import Config
    from .engine import TaskService
    from .router import ChatResult, estimate_tokens
    from .tools import DockerExecutor
    from .tools.sandbox import ExecResult

    noise = "\n".join(f"tests/test_app.py::test_case_{index} PASSED" for index in range(600))
    failing = noise[: len(noise) // 2] + "\nE       AssertionError: assert total(3) == 6\nFAILED tests/test_app.py::test_total\n" \
        + noise[len(noise) // 2:]
    calls = [
        {"name": "list_dir", "arguments": {"path": "."}},
        {"name": "read_file", "arguments": {"path": "app.py"}},
        {"name": "list_dir", "arguments": {"path": "."}},
        {"name": "read_file", "arguments": {"path": "app.py"}},
        {"name": "run_command", "arguments": {"cmd": "pytest -q tests"}},
        {"name": "read_file", "arguments": {"path": "app.py"}},
        {"name": "edit_file", "arguments": {"path": "app.py", "old": "return value * 1", "new": "return value * 2"}},
        {"name": "finish", "arguments": {"success": True, "summary": "исправлено"}},
    ]
    tokens = {"prompt": 0, "calls": 0}
    seen_error = {"value": False}

    class Model:
        cfg = Config.model_validate({"roles": {"coder": {"model": "m"}, "heavy": {"model": "m"}},
                                     "sandbox": {"mode": "docker"},
                                     "context": {"read_cache": read_cache, "smart_truncate": smart_truncate,
                                                 "edit_hint": edit_hint}})

        def __init__(self):
            self.step = 0

        def role(self, _name):
            return self.cfg.roles["coder"]

        def chat(self, role, messages, tools=None, schema=None, **_kwargs):
            tokens["prompt"] += estimate_tokens(json.dumps(messages, ensure_ascii=False))
            tokens["calls"] += 1
            if schema is not None:
                return ChatResult(role, "m", "{}", parsed=schema.model_validate({"pass": True, "issues": []}))
            if any(message.get("role") == "tool" and "assert total(3) == 6" in message.get("content", "")
                   for message in messages):
                seen_error["value"] = True
            message = {"role": "assistant", "content": ""}
            if self.step > 0 and self.step <= len(calls):
                message["tool_calls"] = [{"function": calls[self.step - 1]}]
            self.step += 1
            return ChatResult(role, "m", "", raw={"message": message})

    class Executor(DockerExecutor):
        def __init__(self, ws):
            super().__init__(ws, "agentos-sandbox:py")

        def run(self, cmd, timeout_s):
            # Длинный вывод с ошибкой в середине — только у команды сценария; проверки задачи проходят.
            if cmd == "pytest -q tests":
                return ExecResult(1, failing, "")
            return ExecResult(0, "1 passed", "")

    root = workdir / "project"
    root.mkdir(parents=True, exist_ok=True)
    (root / "app.py").write_text("\n".join(f"def helper_{index}(value):\n    return value * 1" for index in range(120))
                                 + "\n", encoding="utf-8")
    (root / "test_app.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    service = TaskService(Model(), workdir / "data")
    task = service.run("Исправь helper_0", executor_factory=Executor, workspace=root, use_memory=False,
                       max_steps=12, autonomy="autonomous-in-sandbox")
    return {"status": service.store.task(task)["status"], "prompt_tokens": tokens["prompt"],
            "model_calls": tokens["calls"], "error_line_visible": seen_error["value"]}


# ---------- Отчёт ----------

def render_markdown(rows: list[Measurement], *, title: str, command: str, created: str) -> str:
    legend = ("Источник «машина агента» — измерено на ноутбуке владельца из сессии агента; "
              f"«{HUMAN}» — числа нет, команда для владельца в примечании; «dry-run» — подставные клиенты, "
              "числа не являются измерениями.")
    lines = [f"# {title}", "", f"Снято {created} командой `{command}`.", legend, ""]
    for group in dict.fromkeys(row.group for row in rows):
        lines += [f"## {group}", "", "| Что измеряли | Значение | Единица | Где получено | Примечание |",
                  "|---|---|---|---|---|"]
        for row in rows:
            if row.group == group:
                extra = ", ".join(f"{key}={value}" for key, value in row.details.items())
                note = "; ".join(part for part in (row.note, extra) if part)
                lines.append(f"| {row.name} | {row.cell()} | {row.unit} | {row.source} | {note} |")
        lines.append("")
    return "\n".join(lines)


def save_metrics(store, rows: list[Measurement], run_id: str) -> int:
    with store.connection() as db:
        for row in rows:
            db.execute("INSERT INTO metrics(run_id,measured_at,grp,name,value,unit,source,details) VALUES(?,?,?,?,?,?,?,?)",
                       (run_id, store.now(), row.group, row.name, row.value, row.unit, row.source,
                        json.dumps({"note": row.note, **row.details}, ensure_ascii=False)))
    return len(rows)


def collect(cfg, *, dry_run: bool, roles: list[str] | None, docker_runs: int, store=None,
            fakes: dict | None = None) -> list[Measurement]:
    """Собрать все измерения; в dry-run внешние клиенты подставные."""
    fakes = fakes or (dry_fakes() if dry_run else {})
    source = "dry-run" if dry_run else "машина агента"
    rows = ollama_roles(cfg, roles, transport=fakes.get("ollama"), source=source,
                        vram=fakes.get("vram", nvidia_smi), clock=fakes.get("clock", time.perf_counter))
    used = (fakes.get("vram") or nvidia_smi)()
    rows.append(Measurement("gpu", "видеопамять сейчас", used, "МиБ", source) if used is not None else
                Measurement("gpu", "nvidia-smi недоступна", None, "", HUMAN, "nvidia-smi в WSL"))
    if store is not None:
        rows += stage_durations(store, source=source)
    if docker_runs:
        rows += docker_overhead(cfg.sandbox.image, docker_runs, run_command=fakes.get("docker"), source=source)
        for warm in (False, True):
            rows += docker_series(cfg.sandbox.image, warm=warm, run_command=fakes.get("docker"), source=source)
    local = "машина агента" if not dry_run else "dry-run (локально)"
    # В dry-run объёмы малы: это проверка сбора, а не измерение (T19.7: −25 с на прогон тестов).
    rows += sqlite_ops(source=local, count=50 if dry_run else 1000)
    rows += sqlite_queries(source=local, **({"tasks": 100, "actions_per_task": 5, "repeats": 5} if dry_run else {}))
    rows += sse_latency(source=local, samples=2 if dry_run else 5)
    rows += panel_load(source=local, requests=2 if dry_run else 20)
    rows += comfy_frames(cfg.comfyui.endpoint, transport=fakes.get("comfyui"), source=source)
    return rows


def dry_fakes() -> dict:
    """Подставные Ollama, nvidia-smi, Docker и ComfyUI с детерминированными ответами."""
    from .tools.sandbox import ExecResult

    def ollama(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": []})
        body = json.loads(request.content or b"{}")
        if "prompt" not in body:
            return httpx.Response(200, json={})
        lines = [json.dumps({"response": "Да"}), json.dumps({"response": "", "done": True, "load_duration": 2_000_000_000,
                                                                "eval_count": 40, "eval_duration": 1_000_000_000})]
        return httpx.Response(200, content="\n".join(lines).encode())

    def comfy(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"jobs": [{"status": "completed", "execution_start_time": 0,
                                                  "execution_end_time": 180_100,
                                                  "preview_output": {"metadata": {"width": 832, "height": 1216}}}]})
    ticks = iter(range(10_000_000))
    return {"ollama": httpx.MockTransport(ollama), "comfyui": httpx.MockTransport(comfy),
            "vram": lambda: 1234.0, "docker": lambda: ExecResult(0, "", ""),
            "clock": lambda: next(ticks) * 0.05}


def run(cfg, *, dry_run: bool, roles: list[str] | None, docker_runs: int, output: Path | None, store) -> list[Measurement]:
    rows = collect(cfg, dry_run=dry_run, roles=roles, docker_runs=docker_runs, store=None if dry_run else store)
    run_id = uuid.uuid4().hex
    if store is not None and not dry_run:
        save_metrics(store, rows, run_id)
    if output is not None:
        command = "agentos profile" + (" --dry-run" if dry_run else "") + (f" --roles {','.join(roles)}" if roles else "")
        output.write_text(render_markdown(rows, title="Базовые измерения Agent-OS", command=command,
                                          created=datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")) + "\n",
                          encoding="utf-8", newline="\n")
    return rows


def as_dicts(rows: list[Measurement]) -> list[dict]:
    return [asdict(row) for row in rows]
