"""Последовательное исполнение программных задач в отдельном Docker workspace."""
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path

import httpx
from pydantic import BaseModel, Field

from ..agent.forge.forge import run_generated_tool
from ..agent.forge.generated_registry import GeneratedRegistry
from ..agent.forge.tool_lifecycle import ToolLifecycle
from ..core import stacks
from ..core.conversations import History
from ..core.memory import VectorIndex
from ..core.router import AgentOSError, ContextOverflow, estimate_tokens
from ..core.state import Store
from ..projects.project import load_project
from ..studios.scene.scene_tools import SceneTools, register_scene_tools
from ..tools import (
    DockerExecutor,
    LocalExecutor,
    Snapshots,
    ToolRegistry,
    Workspace,
    build_executor,
)
from ..tools.base import Tool, ToolError, ToolResult
from ..tools.fs import register_fs_tools
from ..tools.sandbox import register_shell_tools
from . import gates
from .code_index import RepoIndexer, register_find_code
from .dependencies import DependencyBroker, register_dependency_tool
from .docs_research import DocsResearch, register_docs_tools
from .escalation import _stronger
from .web_tools import WebClient, register_web_tools

HANDLED_ERRORS = (AgentOSError, ToolError, OSError, ValueError, TypeError, RuntimeError,
                  KeyError, IndexError, AttributeError, StopIteration, sqlite3.Error,
                  httpx.HTTPError, subprocess.SubprocessError)

CONFIG_POLICY = (
    "Секретные .env и .env.* недоступны. Если пользователю надо заполнить URL или ключ, "
    "создай config.example.yaml или .env.example с пустым значением. Не выдумывай секреты. "
    "У песочницы нет сети. Для сетевого скрипта отдели запуск у пользователя от разработки "
    "и проверяй обработку ответов на локальных тестовых данных."
)
SELF_CHECK = ("Самопроверка перед finish: после последней правки файлов ты не запускал проверку. "
              "Запусти тесты командой run_command (например, python -m pytest -q), прочитай вывод, "
              "сверь результат с критериями задачи и только потом вызови finish снова.")


class ApprovalExpired(ToolError):
    """Действие не выполнено: истёк срок подтверждения панели."""


class ApprovalPending(Exception):
    """Действие ещё не выполнялось; точное продолжение сохранено в SQLite."""


def approval_required(name, args, executor, autonomy, tool, generated=False):
    """Обратимые файлы и известные проверки Docker не требуют отдельных кликов."""
    if isinstance(executor, LocalExecutor):
        return True
    if autonomy == "ask-always":
        return True
    if name in {"web_search", "web_fetch", "study_library", "request_dependency"} or generated:
        return True
    if name == "run_command":
        values = json.loads(args) if isinstance(args, str) else args
        command = values.get("cmd", "")
        return not (isinstance(executor, DockerExecutor)
                    and not re.search(r"[;&|<>\x60$\n]", command)
                    and (re.match(r"^(?:python(?:3)? -m (?:pytest|ruff check)|pytest|ruff check)(?:\s|$)", command)
                         or re.fullmatch(r"agentos-(?:dotnet (?:test|build)|unity-check)", command.strip())))
    if name in {"read_file", "list_dir", "search", "repo_map", "write_file", "edit_file", "find_code"}:
        return False
    return bool(tool and tool.risky)


def _write_path_error(workspace, name, args):
    if name not in {"write_file", "edit_file"}:
        return None
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return None
    if isinstance(args, dict) and isinstance(args.get("path"), str):
        try:
            workspace.resolve(args["path"], writable=True)
        except ToolError as error:
            return str(error)
    return None


def _recover_openscad_write(message: dict) -> bool:
    """Восстановить запись model.scad, если Ollama вынесла её в текст ответа."""
    calls = message.get("tool_calls") or []
    if any(not isinstance(call, dict) or (call.get("function") or {}).get("name") != "finish" for call in calls):
        return False
    match = re.fullmatch(
        r"\s*(?:<tool_call>\s*)?<function=write_file>\s*"
        r"<parameter=path>\s*model\.scad\s*</parameter>\s*"
        r"<parameter=content>\r?\n(.*?)</parameter>\s*</function>\s*</tool_call>\s*",
        message.get("content") or "", flags=re.DOTALL,
    )
    if not match or not match[1].strip():
        return False
    arguments = {"path": "model.scad", "content": match[1]}
    message["tool_calls"] = [{"function": {"name": "write_file", "arguments": arguments}}, *calls]
    message["content"] = ""
    return True


class FinishArgs(BaseModel):
    summary: str = Field(description="Итог выполненной задачи")
    success: bool = Field(description="Удалось ли выполнить задачу")


class FindToolArgs(BaseModel):
    query: str = Field(min_length=1, description="Описание нужного инструмента")
    top_k: int = Field(default=5, ge=1, le=8)


def compact_history(messages: list[dict], token_limit: int) -> list[dict]:
    """Скрыть старые результаты и большие аргументы, сохранив задачу и последний результат."""
    compacted = [dict(message) for message in messages]
    if sum(estimate_tokens(json.dumps(m, ensure_ascii=False)) for m in compacted) <= token_limit:
        return compacted
    tool_indexes = [i for i, message in enumerate(compacted) if message.get("role") == "tool"]
    newest_tool = tool_indexes[-1] if tool_indexes else -1
    for i in range(2, len(compacted)):
        message = compacted[i]
        if message.get("role") == "tool" and i != newest_tool:
            message["content"] = "[старый результат инструмента скрыт]"
        if message.get("role") == "assistant" and message.get("tool_calls"):
            calls = json.loads(json.dumps(message["tool_calls"], ensure_ascii=False))
            for call in calls:
                arguments = call.get("function", {}).get("arguments")
                if isinstance(arguments, dict):
                    for key in ("content", "old", "new"):
                        if key in arguments:
                            arguments[key] = "[старый аргумент скрыт]"
            message["tool_calls"] = calls
        if sum(estimate_tokens(json.dumps(m, ensure_ascii=False)) for m in compacted) <= token_limit:
            break
    return compacted

class TaskService:
    def __init__(self, router, data_dir=None):
        self.router = router
        self.root = Path(data_dir or os.environ.get("AGENTOS_DATA", "~/.local/share/agentos")).expanduser().resolve()
        self.store = Store(self.root / "state.sqlite")

    def run(self, *args, **kwargs):
        """Выполнить задачу, удерживая разделяемую блокировку GPU (генерация ComfyUI ждёт её конца)."""
        from ..core.gpu import GpuCoordinator

        ollama = getattr(getattr(getattr(self.router, "cfg", None), "ollama", None), "base_url", None)
        resume = kwargs.get("resume")

        waited = False

        def waiting(reason):
            nonlocal waited
            waited = True
            if resume:
                with self.store.connection() as db:
                    self.store._event(db, resume, "gpu_wait", {"reason": reason})

        gpu = GpuCoordinator(self.root, ollama)
        with gpu.model_work(on_wait=waiting, cancel=kwargs.get("cancel_event")):
            if waited and resume:
                with self.store.connection() as db:
                    self.store._event(db, resume, "stage", {"stage": "model"})
            task = self._run(*args, **kwargs)
        if resume and kwargs.get("confirm") and self.store.task(task)["status"] == "awaiting_approval":
            self._release_paused_model(gpu)
        return task

    def _release_paused_model(self, gpu):
        """Выгрузка после паузы не занимает слот воркера и уступает активным задачам."""
        from ..core.router import Router

        if not isinstance(self.router, Router):
            return

        def unload():
            with suppress(OSError, httpx.HTTPError, ValueError, TypeError), gpu.idle_image_lock() as idle:
                if idle:
                    gpu.unload_ollama(timeout=2)

        threading.Thread(target=unload, daemon=True, name="agentos-approval-gpu").start()

    def _run(self, request="", criteria="", role="coder", max_steps=24, timeout_s=1800,
            executor_factory=None, verify="auto", max_verify_attempts=3, resume=None,
            autonomy="autonomous-in-sandbox", confirm=None, workspace=None, think=None,
            use_memory=True, web_client=None, cancel_event=None, interrupt_event=None,
            sandbox_image=None, project_id=None, read_only_workspace=False, context_messages=None,
            stack=stacks.DEFAULT, unity_version=None, on_verify=None, local_workspace_only=False):
        if autonomy not in {"ask-always", "ask-risky", "autonomous-in-sandbox"}:
            raise ValueError("Неизвестный уровень автономности")
        stack_spec = stack if isinstance(stack, stacks.Stack) else stacks.require(stack)
        task = resume or self.store.create(request, criteria, project_id=project_id)
        if resume:
            saved = self.store.task(task)
            with self.store.connection() as db:
                if db.execute("SELECT 1 FROM actions WHERE task_id=? AND status IN ('unknown','running') LIMIT 1",
                              (task,)).fetchone():
                    raise ValueError("Есть действие неизвестного исхода. Требуется разбор перед продолжением")
            request = request or saved["request"]
            criteria = criteria or saved["criteria"]
            if project_id and project_id != saved["project_id"]:
                raise ValueError("Задача принадлежит другому проекту")
            project_id = saved["project_id"]
        registered = None
        if project_id:
            from ..projects.project import ProjectRegistry
            registry = ProjectRegistry(self.store, self.root, self.router.cfg)
            registered = registry.show(project_id)
            if registered["archived"]:
                raise ValueError("Архивный проект недоступен для задачи")
            if workspace and Path(workspace).resolve() != Path(registered["wsl_path"]).resolve():
                raise ValueError("Рабочая папка не совпадает с проектом задачи")
            workspace = registry.workspace_path(registered)
        if cancel_event is not None and not self.store.transition(
                task, "running", expected={"queued", "running", "interrupted"}):
            return task
        if cancel_event is None:
            self.store.transition(task, "running")
        ws = Workspace(workspace or self.root / "projects" / task)
        snaps = Snapshots(ws, self.root / "runs" / task / "snapshots.git")
        snaps.ensure_repo(capture_baseline=True)
        context_cfg = getattr(self.router.cfg, "context", None)
        reg = ToolRegistry(smart_truncate=getattr(context_cfg, "smart_truncate", True))
        if context_cfg is not None and not context_cfg.read_cache:
            reg.read_cache = None
        register_fs_tools(reg, ws)
        if registered:
            from ..projects.project import Project
            project = Project(registered["name"], ws.root, registered["privacy"])
        else:
            project = load_project(ws.root, self.router.cfg)
        if not local_workspace_only:
            web = web_client or WebClient(
                self.router.cfg, project,
                confirm=lambda text: bool(confirm and confirm("web_request", {"text": text})),
            )
            register_web_tools(reg, web)
            if hasattr(self.router, "embed"):
                project_key = hashlib.sha256(str(ws.root).encode("utf-8")).hexdigest()
                register_docs_tools(reg, DocsResearch(self.root / "docs" / project_key / "index.sqlite",
                                                      self.router, web))
        indexer = None
        if use_memory and hasattr(self.router, "embed"):
            memory_path = (self.root / "projects" / project_id / "memory.sqlite"
                           if project_id else self.store.path)
            indexer = RepoIndexer(ws, VectorIndex(memory_path, self.router))
            for file in ws.root.rglob("*"):
                if file.is_file() and file.suffix in {".py", ".md"}:
                    try:
                        indexer.update_path(file.relative_to(ws.root).as_posix())
                    except ToolError:
                        continue
            register_find_code(reg, indexer)
        generated = None
        active_generated = {}
        generated_dir = self.router.cfg.root / "tools" / "generated"
        if not local_workspace_only and generated_dir.is_dir():
            generated = GeneratedRegistry(generated_dir, self.root / "generated-index.sqlite", self.router,
                                          use_memory=use_memory and hasattr(self.router, "embed"))
            generated.load_all()

            def find_tool(args: FindToolArgs) -> str:
                selected = generated.search(args.query, args.top_k)
                active_generated.clear()
                active_generated.update((item.name, item) for item in selected)
                return json.dumps(GeneratedRegistry.ollama_specs(selected), ensure_ascii=False)

            reg.register(Tool("find_tool", "Найти готовый инструмент по описанию.",
                              FindToolArgs, find_tool))
        sb = self.router.cfg.sandbox
        # Стек со своим образом (C#, Unity) не может проверяться в образе Python.
        if (sandbox_image is None and executor_factory is None and stack_spec.image
                and stack_spec.name != stacks.DEFAULT):
            sandbox_image = stack_spec.image
        # Контейнер тёплый только внутри этой задачи; запускается при первой команде,
        # останавливается в finally ниже при любом исходе.
        executor = executor_factory(ws) if executor_factory else build_executor(self.router.cfg, ws, warm=True)
        if (sandbox_image or read_only_workspace) and isinstance(executor, DockerExecutor):
            executor = DockerExecutor(ws, sandbox_image or executor.image, sb.memory, sb.cpus,
                                      sb.allow_network, read_only_workspace=read_only_workspace,
                                      warm=executor.warm)
        if stack_spec.name == "unity":
            # Источник ссылок задаёт только конфиг человека; модель и API на него не влияют.
            from ..core.unity import mounts, resolve

            references = resolve(self.router.cfg, self.root)
            if isinstance(executor, DockerExecutor):
                executor.readonly_mounts = mounts(references)
            with self.store.connection() as db:
                self.store._event(db, task, "unity_check", references.status())
        register_shell_tools(reg, executor, sb.default_timeout_s, sb.max_timeout_s)
        if isinstance(executor, DockerExecutor):
            if not read_only_workspace:
                register_dependency_tool(reg, DependencyBroker(self.router.cfg, executor,
                                                               self.root / "wheelhouse"))
            if executor.image == "agentos-sandbox:3d":
                register_scene_tools(reg, SceneTools(ws, executor))
        reg.register(Tool("finish", "Сообщить итог задачи; успех будет проверен командой.",
                          FinishArgs, lambda a: a.summary))
        # Стабильный префикс (T19.3): постоянный текст и рецепт стека идут первыми и не зависят
        # от задачи, поэтому Ollama переиспользует кэш промпта между шагами и задачами.
        deliverable = ("Создай сценарий сцены средствами Blender и вызови finish. Собственный тестовый проект не требуется. "
                       "После finish сценарий будет проверен внутри Blender в песочнице."
                       if stack_spec.name == "3d" else
                       "Запиши только model.scad и сразу вызови finish. Компилятор OpenSCAD проверит сценарий, "
                       "а отдельный этап проверит сетку и рендер. Не создавай тестовый проект и не запускай проверки сам."
                       if stack_spec.name == "openscad" else
                       "Выполни программную задачу инструментами. Создай файлы и тесты, исправь ошибки, вызови finish.")
        resources = (" Используй только предоставленный снимок; код выполняй только в песочнице."
                     if local_workspace_only else
                     " Для документации доступны защищённые веб-инструменты хоста; код выполняй только в песочнице.")
        system_text = (deliverable + resources
                       + (" Существующие файлы правь через edit_file (только изменяемый фрагмент), а не "
                          "пересылкой всего файла через write_file; структуру проекта смотри через repo_map."
                          if getattr(context_cfg, "edit_hint", True) else "")
                       + stacks.prompt_hint(stack_spec, self.router.cfg.root / "skills"))
        if stack_spec.name == "unity":
            system_text += f"\nВерсия Unity проекта: {unity_version or self.router.cfg.unity.version}."
        if resume:
            try:
                last_step, messages = self.store.load_checkpoint(task)
                start_step = last_step + 1
            except KeyError:
                messages = [{"role": "system", "content": system_text}, {"role": "user", "content": request + "\nКритерии: " + criteria}]
                start_step = 0
        else:
            messages = [{"role": "system", "content": system_text}, {"role": "user", "content": request + "\nКритерии: " + criteria}]
            start_step = 0
        history = History(self.store)
        continuation = history.continuation(task) if resume else None
        if continuation:
            messages, start_step = continuation["messages"], continuation["step"]
            previous_result = continuation.get("result")
            if previous_result and not previous_result.get("deferred"):
                name = continuation["calls"][0]["function"]["name"]
                messages.append({"role": "tool", "tool_name": name, "content": previous_result.get("output", "")})
                continuation["calls"] = continuation["calls"][1:]
                history.save_continuation(task, start_step, messages, continuation["calls"])
        elif context_messages and start_step == 0:
            messages[1:1] = context_messages
        started = time.monotonic()
        previous_key = None
        repeat_count = 0
        error_streak = 0
        verify_attempts = 0
        failing_tests: list[str] = []   # T19.5: упавшие в прошлой проверке — первыми в точечной ступени
        guard = gates.LoopGuard()
        checked_since_change, self_check_reminded, self_check_pending = True, False, False
        policy = CONFIG_POLICY
        if read_only_workspace:
            policy += (" Файлы проекта меняй через write_file и edit_file. "
                       "Контейнер читает проект, временные результаты сохраняй в /tmp.")
        if not messages or messages[0]["role"] != "system":
            messages.insert(0, {"role": "system", "content": policy})
        elif CONFIG_POLICY not in messages[0]["content"]:
            messages[0] = {**messages[0], "content": messages[0]["content"] + "\n" + policy}
        try:
            if start_step == 0 and not continuation and stack_spec.name != "openscad":
                plan_action = self.store.begin_action(task, {"stage": "plan", "role": role})
                plan = self._observed_chat(role=role, task=task, stage="plan", messages=[
                    {"role": "system", "content": CONFIG_POLICY},
                    {"role": "user", "content": "Составь краткий план и критерии проверки задачи: " + request + "\n" + criteria},
                ], num_predict=512)
                self.store.finish_action(plan_action, {"plan": plan.content})
                messages.append({"role": "user", "content": "План: " + plan.content})
            for step in range(start_step, start_step + max_steps):
                if interrupt_event is not None and interrupt_event.is_set():
                    self.store.transition(task, "interrupted")
                    return task
                if cancel_event is not None and cancel_event.is_set():
                    self.store.transition(task, "cancelled")
                    return task
                if time.monotonic() - started > timeout_s:
                    self.store.transition(task, "budget_time")
                    return task
                if continuation:
                    calls = continuation["calls"]
                    continuation = None
                else:
                    action = self.store.begin_action(task, {"stage": "model", "step": step, "role": role})
                    try:
                        if stack_spec.name == "openscad":
                            specs = reg.ollama_specs(["read_file", "write_file", "edit_file", "finish"])
                        else:
                            specs = reg.ollama_specs() + GeneratedRegistry.ollama_specs(list(active_generated.values()))
                        response = self._observed_chat(task, role, messages, tools=specs,
                                                       step=step, think=think)
                    except ContextOverflow:
                        messages[:] = compact_history(messages, int(self.router.role(role).num_ctx * 0.6))
                        reg.invalidate_reads()  # старые результаты чтения вырезаны: повтор читает заново
                        response = self._observed_chat(task, role, messages, tools=specs,
                                                       step=step, think=think)
                    raw = response.raw.get("message") or {"content": response.content}
                    msg = {key: raw[key] for key in ("role", "content", "tool_calls") if key in raw}
                    msg["role"] = "assistant"
                    if stack_spec.name == "openscad" and _recover_openscad_write(msg):
                        calls = msg["tool_calls"]
                    else:
                        calls = response.tool_calls or msg.get("tool_calls") or []
                    messages.append(msg)
                    self.store.finish_action(action, {"message": msg})
                calls = [{"function": {"name": call.name, "arguments": call.arguments}}
                         if hasattr(call, "name") else call for call in calls]
                finish_requested = False
                if calls:
                    for call_index, call in enumerate(calls):
                        if interrupt_event is not None and interrupt_event.is_set():
                            self.store.transition(task, "interrupted")
                            return task
                        if cancel_event is not None and cancel_event.is_set():
                            self.store.transition(task, "cancelled")
                            return task
                        if hasattr(call, "name"):
                            name, args = call.name, call.arguments
                        else:
                            fn = call.get("function", {})
                            name, args = fn.get("name", ""), fn.get("arguments", {})
                        if name == "finish":
                            parsed = FinishArgs.model_validate(args)
                            if not parsed.success:
                                self.store.transition(task, "gave_up")
                                return task
                            if (verify == "auto" and stack_spec.tests != "none"
                                    and not checked_since_change and not self_check_reminded):
                                # T19.9: самопроверка — один раз за задачу просим запустить тесты самому,
                                # прежде чем объявлять готовность. Проверка движка после finish остаётся.
                                self_check_reminded = self_check_pending = True
                                messages.append({"role": "tool", "tool_name": "finish", "content": SELF_CHECK})
                                with self.store.connection() as db:
                                    self.store._event(db, task, "self_check", {"step": step})
                                break
                            finish_requested = True
                            break
                        key = json.dumps([name, args], sort_keys=True)
                        before_diff = (snaps.diff_since() if name in {"write_file", "edit_file", "run_command"}
                                       else None)
                        action = self.store.begin_action(task, {"stage": "tool", "step": step, "tool": name, "arguments": args})
                        history.save_continuation(task, step, messages, calls[call_index:], action)
                        tool = reg.get(name)
                        needs_approval = approval_required(name, args, executor, autonomy, tool,
                                                           name in active_generated)
                        path_error = _write_path_error(ws, name, args)
                        # Запрещённый веб-доступ блокируется самим WebClient до подтверждения.
                        if not project.is_open and name in {"web_search", "web_fetch", "study_library"}:
                            needs_approval = False
                        if path_error:
                            result = ToolResult(False, path_error)
                        elif needs_approval and not (confirm and confirm(name, args)):
                            result = ToolResult(False, "Действие отклонено человеком. Выберите другой путь.")
                        elif name in active_generated and generated is not None:
                            try:
                                output = run_generated_tool(generated_dir / name, ws, sb, args)
                                result = ToolResult(True, json.dumps(output, ensure_ascii=False))
                            except (ToolError, ValueError) as error:
                                result = ToolResult(False, str(error))
                            ToolLifecycle(generated, self.store, self.router.cfg.root).record_use(name, result.ok)
                            # T19.12: задача помнит, какой версией инструмента пользовалась.
                            used = active_generated[name]
                            with self.store.connection() as db:
                                self.store._event(db, task, "generated_tool", {
                                    "name": name, "version": used.version, "sha256": used.verified_sha256,
                                    "ok": result.ok})
                        else:
                            result = reg.call(name, args)
                        changed = (before_diff is not None and snaps.diff_since() != before_diff)
                        repeat_count = 1 if changed or key != previous_key else repeat_count + 1
                        previous_key = key
                        if repeat_count in {3, 4}:
                            messages.append({"role": "user", "content": "Вы повторяете одинаковое действие без изменений файлов. Смените подход."})
                        if repeat_count == 4 and "escalate" not in guard.used:
                            # T19.9: зацикливание на одном действии — задачу берёт более сильная роль.
                            stronger = _stronger(role, set(self.router.cfg.roles))
                            if stronger != role:
                                guard.used.append("escalate")
                                with self.store.connection() as db:
                                    self.store._event(db, task, "strategy_change", {
                                        "strategy": "escalate", "reason": "loop", "role": role, "to_role": stronger})
                                role = stronger
                                messages.append({"role": "user", "content": f"Смена роли: дальше задачу ведёт {role}, "
                                                 "потому что одно и то же действие повторилось 4 раза."})
                        if result.ok and name in {"write_file", "edit_file"}:
                            checked_since_change = False
                        elif name == "run_command":
                            checked_since_change = True
                        error_streak = error_streak + 1 if not result.ok else 0
                        if error_streak == 3:
                            messages.append({"role": "user", "content": "Три ошибки инструментов подряд. Смените подход."})
                        self.store.finish_action(action, asdict(result))
                        messages.append({"role": "tool", "tool_name": name, "content": result.output})
                        history.save_continuation(task, step, messages, calls[call_index+1:])
                        if interrupt_event is not None and interrupt_event.is_set():
                            self.store.transition(task, "interrupted")
                            return task
                        if cancel_event is not None and cancel_event.is_set():
                            self.store.transition(task, "cancelled")
                            return task
                        if repeat_count >= 6:
                            self.store.transition(task, "stuck")
                            return task
                        if error_streak >= 5:
                            self.store.transition(task, "stuck")
                            return task
                    else:
                        before = snaps.head()
                        snaps.snapshot(f"ход {step}")
                        if indexer is not None:
                            indexer.update_from_snapshot(snaps, before)
                        self.store.save_checkpoint(task, step, messages)
                        with self.store.connection() as db:
                            db.execute("DELETE FROM continuations WHERE task_id=?", (task,))
                        continue
                with self.store.connection() as db:
                    db.execute("DELETE FROM continuations WHERE task_id=?", (task,))
                before = snaps.head()
                snaps.snapshot(f"ход {step}")
                if indexer is not None:
                    indexer.update_from_snapshot(snaps, before)
                if self_check_pending:
                    self_check_pending = False
                    self.store.save_checkpoint(task, step, messages)
                    continue
                if not finish_requested:
                    initial = snaps.baseline()
                    if not snaps.diff_since(initial):
                        messages.append({"role": "user", "content":
                                         "В рабочей папке пока нет результата. Создайте файлы инструментами и запустите проверку."})
                        self.store.save_checkpoint(task, step, messages)
                        continue
                verify_cmd = stacks.verify_command(stack_spec, ws.root) if verify == "auto" else verify
                if cancel_event is not None and cancel_event.is_set():
                    self.store.transition(task, "cancelled")
                    return task
                if verify_cmd is None:
                    # Проверки нет: честный статус «проверка не задана», а не зелёный.
                    verify_attempts += 1
                    if verify_attempts >= max_verify_attempts:
                        self.store.transition(task, "unverified")
                        return task
                    messages.append({"role": "user", "content": "Проверка не задана. "
                                     + stacks.missing_verify_hint(stack_spec)})
                    self.store.save_checkpoint(task, step, messages)
                    continue
                # T19.5: ранние ступени (синтаксис, точечные тесты), затем обязательный полный набор.
                early = (gates.early_gates(stack_spec, ws.root, snaps.changed_paths(snaps.baseline()), failing_tests)
                         if verify == "auto" else [])
                stage_name = gates.FULL
                for stage_name, gate_cmd in [*early, (gates.FULL, verify_cmd)]:
                    action = self.store.begin_action(task, {"stage": "verify", "step": step, "gate": stage_name,
                                                            "command": gate_cmd})
                    if on_verify:
                        on_verify(True)
                    gate_started = time.monotonic()
                    result = executor.run(gate_cmd, min(sb.default_timeout_s, max(1, int(timeout_s - (time.monotonic()-started)))))
                    if on_verify:
                        on_verify(False)
                    self.store.finish_action(action, asdict(result))
                    gate_ok = result.exit_code == 0 and not result.timed_out
                    with self.store.connection() as db:
                        self.store._event(db, task, "gate", {"gate": stage_name, "ok": gate_ok, "step": step,
                                                             "seconds": round(time.monotonic() - gate_started, 2)})
                    if interrupt_event is not None and interrupt_event.is_set():
                        self.store.transition(task, "interrupted")
                        return task
                    if cancel_event is not None and cancel_event.is_set():
                        self.store.transition(task, "cancelled")
                        return task
                    if not gate_ok:
                        break
                output = result.stdout + result.stderr
                if stage_name != gates.FAST:
                    failing_tests = gates.failed_tests(output) or (failing_tests if not gate_ok else [])
                tests = stacks.has_tests(stack_spec, ws.root)
                passed = stacks.passed_count(stack_spec, output)
                # done достижим только отсюда: полный набор этой итерации прошёл.
                verified = stage_name == gates.FULL and gate_ok
                if verify == "auto" and stack_spec.tests != "none":
                    verified = verified and tests and passed > 0
                remarks = stacks.static_issues(stack_spec, ws.root) if verified else []
                if remarks:
                    # Статические правила стека (Unity): нарушения — замечания проверки для модели.
                    verified = False
                    with self.store.connection() as db:
                        self.store._event(db, task, "static_check", {"issues": remarks[:50]})
                if verified and stack_spec.name == "openscad":
                    with self.store.connection() as db:
                        self.store._event(db, task, "scene_compile", {"backend": "openscad", "passed": True})
                    self.store.transition(task, "done")
                    return task
                if verified:
                    from .critic import review_step
                    from .orchestrator import Spec
                    from .solved import RunChecks, is_solved

                    initial = snaps.baseline()
                    diff = snaps.diff_since(initial)
                    spec = Spec(goal=request or "Проверить задачу",
                                acceptance_criteria=[criteria] if criteria else [])
                    verdict = review_step(spec, diff, ws.root, executor, self.router,
                                          require_tests=verify == "auto", stack=stack_spec)
                    solved = is_solved(RunChecks(result.exit_code, result.timed_out,
                                                 verdict.passed, verdict.passed))
                    with self.store.connection() as db:
                        self.store._event(db, task, "final_review", {
                            "critic_passed": verdict.passed,
                            "issues": [issue.model_dump() for issue in verdict.issues],
                            "solved": solved})
                    if solved:
                        self.store.transition(task, "done")
                        return task
                    critic_text = json.dumps([issue.model_dump() for issue in verdict.issues], ensure_ascii=False)
                    messages.append({"role": "user", "content": "Critic отклонил результат: " + critic_text})
                    stage_name, output = gates.CRITIC, critic_text
                verify_attempts += 1
                # T19.5: три одинаковых провала подряд — смена стратегии, а не четвёртый такой же заход.
                if guard.record(gates.signature(stage_name, output)) >= gates.STREAK_LIMIT:
                    stronger = _stronger(role, set(self.router.cfg.roles))
                    strategy = guard.next_strategy(can_escalate=stronger != role)
                    guard.reset()
                    with self.store.connection() as db:
                        self.store._event(db, task, "strategy_change", {
                            "strategy": strategy, "gate": stage_name, "role": role,
                            **({"to_role": stronger} if strategy == "escalate" else {})})
                    if strategy == "clarify":
                        with self.store.connection() as db:
                            self.store._event(db, task, "clarification", {"question": (
                                f"Три раза подряд одна и та же ошибка на ступени «{gates.GATE_TITLES[stage_name]}», "
                                "смена роли и свежий контекст не помогли. Уточните требование или подход.")})
                        self.store.transition(task, "stuck")
                        return task
                    if strategy == "escalate":
                        role = stronger
                        note = f"Смена стратегии: дальше задачу ведёт более сильная роль {role}."
                    else:
                        messages[:] = messages[:2]
                        reg.invalidate_reads()
                        note = "Смена стратегии: прежний контекст сброшен. Перечитай файлы и реши иначе."
                    messages.append({"role": "user", "content": note + " Три попытки подряд дали одинаковую ошибку: "
                                     + gates.GATE_TITLES[stage_name] + "."})
                    verify_attempts = 0
                if verify_attempts >= max_verify_attempts:
                    self.store.transition(task, "verify_failed")
                    return task
                feedback = stacks.failure_feedback(stack_spec, output, timed_out=result.timed_out)
                if remarks:
                    feedback = (feedback or "") + "\nЗамечания правил Unity (исправь каждое):\n" + "\n".join(
                        "- " + remark for remark in remarks[:30])
                where = (f" (ступень: {gates.GATE_TITLES[stage_name]}; полный набор не запускался)"
                         if stage_name in {gates.FAST, gates.TARGETED} else "")
                messages.append({"role": "user", "content": f"Проверка НЕ пройдена{where}. Исправь файлы: " + (
                    feedback if feedback is not None else json.dumps(asdict(result), ensure_ascii=False))})
                self.store.save_checkpoint(task, step, messages)
            self.store.transition(task, "budget_steps")
            return task
        except ApprovalPending:
            with self.store.connection() as db:
                state = db.execute("SELECT status FROM actions WHERE id=?", (action,)).fetchone()
            if state and state["status"] == "running":
                self.store.finish_action(action, {"deferred": True})
            return task
        except ContextOverflow:
            self.store.transition(task, "context_exhausted")
            return task
        except HANDLED_ERRORS as exc:
            self.store.fail_active(task, type(exc).__name__)
            return task
        finally:
            if callable(getattr(executor, "close", None)):
                executor.close()
            unexpected = sys.exception()
            if isinstance(unexpected, Exception) and self.store.task(task)["status"] == "running":
                with self.store.connection() as db:
                    self.store._event(db, task, "error", {"type": type(unexpected).__name__})
                self.store.transition(task, "error")
            if use_memory and self.store.task(task)["status"] not in {
                "error", "cancel_requested", "cancelled", "interrupted", "awaiting_approval",
            }:
                self._remember(task, request, messages)

    def _remember(self, task: str, request: str, messages: list[dict]) -> None:
        """Сохранить локальную сводку завершённой задачи и её эмбеддинг."""
        if "small" not in self.router.cfg.roles:
            return
        status = self.store.task(task)["status"]
        recent = json.dumps(messages[-8:], ensure_ascii=False)[:4000]
        prompt = (f"Кратко опиши: что сделано, что сработало, какие были ошибки. "
                  f"Задача: {request}\nСтатус: {status}\nПоследние события: {recent}")
        try:
            summary = self.router.chat("small", [{"role": "user", "content": prompt}],
                                       num_predict=256).content
            self.store.save_summary(task, summary)
            if hasattr(self.router, "embed"):
                VectorIndex(self.store.path, self.router).add(
                    f"episodes/{task}.md", [(1, 1, summary)])
        except HANDLED_ERRORS as error:
            with self.store.connection() as db:
                self.store._event(db, task, "memory_error", {"type": type(error).__name__})

    def _observed_chat(self, task, role, messages, stage="model", step=None, **kwargs):
        model = self.router.cfg.roles[role].model
        started = time.monotonic()
        stop = threading.Event()
        def heartbeat():
            while not stop.wait(10):
                print(f"[{task}] этап={stage} роль={role} модель={model} ожидание={int(time.monotonic()-started)}с", flush=True)
                with self.store.connection() as db:
                    self.store._event(db, task, "heartbeat", {"stage": stage, "elapsed_s": int(time.monotonic()-started)})
        print(f"[{task}] этап={stage} роль={role} модель={model} запрос начат", flush=True)
        worker = threading.Thread(target=heartbeat, daemon=True)
        worker.start()
        try:
            result = self.router.chat(role, messages, **kwargs)
            metrics = {"duration_s": round(time.monotonic()-started, 2), "prompt_tokens": result.prompt_tokens,
                       "completion_tokens": result.completion_tokens, "load_s": result.load_s,
                       "prompt_eval_s": result.prompt_eval_s, "eval_s": result.eval_s}
            with self.store.connection() as db:
                self.store._event(db, task, "model_metrics", {"stage":stage,"role":role,"model":model,**metrics})
            print(f"[{task}] этап={stage} ответ получен; {metrics}", flush=True)
            return result
        finally:
            stop.set(); worker.join(timeout=1)
