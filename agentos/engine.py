"""Последовательное исполнение программных задач в отдельном Docker workspace."""
import json
import os
import time
import threading
import re
from dataclasses import asdict
from pathlib import Path
from .state import Store
from .tools import Workspace, ToolRegistry, DockerExecutor
from .tools.fs import register_fs_tools
from .tools.sandbox import register_shell_tools

class TaskService:
    def __init__(self, router, data_dir=None):
        self.router = router
        self.root = Path(data_dir or os.environ.get("AGENTOS_DATA", "~/.local/share/agentos")).expanduser().resolve()
        self.store = Store(self.root / "state.sqlite")

    def run(self, request, criteria="", role="coder", max_steps=24, timeout_s=1800, executor_factory=None):
        task = self.store.create(request, criteria)
        self.store.transition(task, "running")
        ws = Workspace(self.root / "projects" / task)
        reg = ToolRegistry()
        register_fs_tools(reg, ws)
        sb = self.router.cfg.sandbox
        executor = executor_factory(ws) if executor_factory else DockerExecutor(ws, sb.image, sb.memory, sb.cpus, False)
        register_shell_tools(reg, executor, sb.default_timeout_s, sb.max_timeout_s)
        messages = [{"role": "system", "content": "Выполни программную задачу инструментами. Сначала составь краткий план и критерии, затем создай файлы и pytest-тесты. Исправляй ошибки. Когда файлы готовы, ответь без tool_calls: система самостоятельно запустит pytest. Не используй сеть."}, {"role": "user", "content": request + "\nКритерии: " + criteria}]
        started = time.monotonic()
        repeats = {}
        try:
            plan_action = self.store.begin_action(task, {"stage": "plan"})
            plan = self.router.chat(role, [{"role": "user", "content": "Составь краткий план и критерии проверки задачи: " + request + "\n" + criteria}], num_predict=512)
            self.store.finish_action(plan_action, {"plan": plan.content})
            messages.append({"role": "user", "content": "План: " + plan.content})
            for step in range(max_steps):
                if time.monotonic() - started > timeout_s:
                    raise RuntimeError("Превышен общий лимит времени")
                action = self.store.begin_action(task, {"stage": "model", "step": step, "role": role})
                response = self._observed_chat(task, role, messages, tools=reg.ollama_specs(), step=step)
                msg = dict(response.raw.get("message") or {"role": "assistant", "content": response.content})
                msg.pop("thinking", None)
                messages.append(msg)
                calls = msg.get("tool_calls") or []
                self.store.finish_action(action, {"message": msg})
                if calls:
                    for call in calls:
                        fn = call.get("function", {})
                        name, args = fn.get("name", ""), fn.get("arguments", {})
                        key = json.dumps([name, args], sort_keys=True)
                        repeats[key] = repeats.get(key, 0) + 1
                        if repeats[key] > 3:
                            raise RuntimeError("Обнаружен цикл одинаковых действий")
                        action = self.store.begin_action(task, {"stage": "tool", "step": step, "tool": name, "arguments": args})
                        result = reg.call(name, args)
                        self.store.finish_action(action, asdict(result))
                        messages.append({"role": "tool", "tool_name": name, "content": result.output})
                    continue
                action = self.store.begin_action(task, {"stage": "verify", "step": step, "command": "python -m pytest -q -p no:cacheprovider"})
                result = executor.run("python -m pytest -q -p no:cacheprovider", min(sb.default_timeout_s, max(1, int(timeout_s - (time.monotonic()-started)))))
                self.store.finish_action(action, asdict(result))
                tests = list(ws.root.rglob("test_*.py")) + list(ws.root.rglob("*_test.py"))
                passed_match = re.search(r"(\d+) passed", result.stdout + result.stderr)
                passed = int(passed_match.group(1)) if passed_match else 0
                if result.exit_code == 0 and not result.timed_out and tests and passed > 0:
                    self.store.transition(task, "completed")
                    return task
                messages.append({"role": "user", "content": "Проверка НЕ пройдена. Исправь файлы: " + json.dumps(asdict(result), ensure_ascii=False)})
            raise RuntimeError("Превышен лимит шагов")
        except Exception as exc:
            with self.store.connection() as db:
                self.store._event(db, task, "error", {"type": type(exc).__name__, "message": str(exc)})
            self.store.transition(task, "failed")
            return task

    def _observed_chat(self, task, role, messages, stage="model", step=None, **kwargs):
        model = self.router.role(role).model
        started = time.monotonic()
        stop = threading.Event()
        def heartbeat():
            while not stop.wait(10):
                print(f"[{task}] этап={stage} роль={role} модель={model} ожидание={int(time.monotonic()-started)}с", flush=True)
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
