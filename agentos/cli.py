"""Командная строка: agentos ping | roles | chat | bench | cloud | tools | tool | sandbox."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from .cloud import CloudBlocked, ask_cloud
from .config import load_config
from .project import load_project
from .router import AgentOSError, Router, estimate_tokens
from .tools import DockerExecutor, ToolError, Workspace, build_registry

BENCH_PROMPT = "Напиши на Python функцию сортировки слиянием с докстрингом и тестами pytest."


def _gpu_split(router: Router, model: str) -> str:
    for m in router.running():
        if m.get("name") == model or m.get("model") == model:
            size, vram = m.get("size", 0), m.get("size_vram", 0)
            ctx = m.get("context_length", "?")
            if size:
                pct = round(100 * vram / size)
                return f"GPU {pct}% / CPU {100 - pct}%, окно {ctx}"
    return "нет данных (модель уже выгружена)"


def cmd_ping(router: Router, args) -> int:
    print(f"Ollama отвечает, версия {router.ping()} ({router.cfg.ollama.base_url})")
    return 0


def cmd_roles(router: Router, args) -> int:
    rows = router.check_roles()
    bad = 0
    for name, model, ok in rows:
        rc = router.cfg.roles[name]
        mark = "ok " if ok else "НЕТ"
        bad += 0 if ok else 1
        print(f"[{mark}] {name:<6} {model:<24} окно {rc.num_ctx:<6} {rc.description}")
    if bad:
        print(f"\nНе установлено моделей: {bad}. Установите: ollama pull <имя>")
    return 1 if bad else 0


def cmd_chat(router: Router, args) -> int:
    prompt = " ".join(args.prompt) if args.prompt else sys.stdin.read()
    if not prompt.strip():
        print("Пустой запрос.", file=sys.stderr)
        return 2
    messages = []
    if args.system:
        messages.append({"role": "system", "content": args.system})
    messages.append({"role": "user", "content": prompt})
    think = True if args.think else (False if args.no_think else None)
    res = router.chat(args.role, messages, think=think, num_predict=args.num_predict)
    if res.thinking and args.show_thinking:
        print("--- размышления ---\n" + res.thinking + "\n--- ответ ---")
    print(res.content)
    print(
        f"\n[{res.model}: вход {res.prompt_tokens} ток, выход {res.completion_tokens} ток, "
        f"{res.tokens_per_s:.1f} ток/с, загрузка {res.load_s:.0f} с]",
        file=sys.stderr,
    )
    return 0


def cmd_bench(router: Router, args) -> int:
    roles = args.roles or [r for r in router.cfg.roles if r != "embed"]
    print(f"Замер: до {args.num_predict} токенов на роль. Первый запуск включает загрузку модели.\n")
    for role in roles:
        rc = router.role(role)
        print(f"== {role}: {rc.model} (окно {rc.num_ctx})")
        try:
            if role == "embed":
                import time
                t = time.time()
                vecs = router.embed(["тест эмбеддингов"], role)
                print(f"   размерность вектора {len(vecs[0]) if vecs else 0}, {time.time() - t:.1f} с")
                continue
            prompt = BENCH_PROMPT if not args.long else BENCH_PROMPT + " " + " ".join(f"{i:05d}" for i in range(args.long // 2))
            res = router.chat(
                role, [{"role": "user", "content": prompt}], num_predict=args.num_predict, num_ctx=max(rc.num_ctx, estimate_tokens(prompt) + args.num_predict + 1024)
            )
            print(
                f"   генерация {res.tokens_per_s:.1f} ток/с | вход {res.prompt_tokens_per_s:.1f} ток/с "
                f"| загрузка {res.load_s:.0f} с"
            )
            print(f"   размещение: {_gpu_split(router, rc.model)}")
        except AgentOSError as e:
            print(f"   ОШИБКА: {e}")
    return 0


def cmd_cloud(router: Router, args) -> int:
    cfg = router.cfg
    project = load_project(args.project, cfg)

    def confirm(text: str) -> bool:
        print("=== В ОБЛАКО УЙДЁТ РОВНО ЭТО ===")
        print(text)
        print("===============================")
        return input("Отправить? [y/N] ").strip().lower() in ("y", "yes", "д", "да")

    try:
        print(ask_cloud(cfg, project, " ".join(args.prompt), confirm=confirm))
    except CloudBlocked as e:
        print(f"Заблокировано: {e}", file=sys.stderr)
        return 3
    return 0


def _task_dir(router: Router, args) -> Path:
    if getattr(args, "workspace", None):
        return Path(args.workspace)
    return router.cfg.root / router.cfg.workspace_root / "scratch"


def _selected_project_id(store, explicit: str | None) -> str | None:
    if explicit:
        return explicit
    with store.connection() as db:
        row = db.execute("SELECT value FROM settings WHERE key='current_project'").fetchone()
    return row["value"] if row else None


def cmd_tools(router: Router, args) -> int:
    if args.action:
        if not args.name:
            print("Укажите имя инструмента.", file=sys.stderr)
            return 2
        from .engine import TaskService
        from .generated_registry import GeneratedRegistry
        from .tool_lifecycle import ToolLifecycle

        store = TaskService(router).store
        registry = GeneratedRegistry(router.cfg.root / "tools" / "generated",
                                     store.path.parent / "generated-index.sqlite", router)
        registry.load_all()
        lifecycle = ToolLifecycle(registry, store, router.cfg.root)
        if args.action == "promote":
            def confirm(text):
                print("Манифест инструмента для повышения:")
                print(text)
                return input("Повысить до trusted? [y/N] ").strip().lower() in ("y", "yes", "д", "да")

            lifecycle.promote(args.name, confirm)
        elif args.action == "revoke":
            lifecycle.revoke(args.name)
        else:
            lifecycle.rollback(args.name, args.ref)
        print(f"Обновлён инструмент {args.name}")
        return 0
    reg, ws, _ = build_registry(router.cfg, _task_dir(router, args))
    print(f"Рабочая папка: {ws.root}\n")
    for name, desc, risky in reg.describe():
        print(f"{name:<12}{'[risky]' if risky else '':<8}{desc}")
    return 0


def cmd_tool(router: Router, args) -> int:
    reg, _, _ = build_registry(router.cfg, _task_dir(router, args))
    res = reg.call(args.name, args.args)
    print(res.output)
    return 0 if res.ok else 1


def cmd_sandbox(router: Router, args) -> int:
    sb = router.cfg.sandbox
    if args.action == "build":
        ctx = router.cfg.root / "sandbox"
        images = [(sb.image, "Dockerfile")]
        if args.all:
            images.extend([("agentos-sandbox:node", "Dockerfile.node"),
                           ("agentos-sandbox:build-tools", "Dockerfile.build-tools"),
                           ("agentos-sandbox:3d", "Dockerfile.3d")])
        for image, dockerfile in images:
            print(f"Сборка образа {image} из {ctx} (нужен интернет)...")
            status = subprocess.call(["docker", "build", "-f", str(ctx / dockerfile),
                                      "-t", image, str(ctx)])
            if status:
                return status
        return 0
    if sb.mode != "docker":
        print("sandbox.mode не docker: изоляции нет.", file=sys.stderr)
        return 1
    ws = Workspace(router.cfg.root / router.cfg.workspace_root / "_sandbox_check")
    ex = DockerExecutor(ws, sb.image, sb.memory, sb.cpus, sb.allow_network)
    res = ex.run("python --version && pytest --version && ruff --version && echo ГОТОВО", 120)
    print(res.format(120))
    if res.exit_code != 0:
        return 1
    net = ex.run("python -c \"import socket; socket.create_connection(('1.1.1.1', 53), 3)\"", 30)
    if sb.allow_network:
        print("Сеть в песочнице ВКЛЮЧЕНА (allow_network: true).")
    elif net.exit_code != 0:
        print("Сеть в песочнице закрыта: ок.")
    else:
        print("ВНИМАНИЕ: из песочницы есть выход в сеть, хотя allow_network: false!", file=sys.stderr)
        return 1
    return 0


def cmd_run(router, args):
    from .engine import TaskService
    import json

    if not args.prompt and not args.resume:
        print("Укажите задачу или --resume ID.", file=sys.stderr)
        return 2
    if args.orchestrate:
        from .delivery import run_orchestrated

        def confirm_cloud(text):
            print("=== В ОБЛАКО УЙДЁТ РОВНО ЭТО ===")
            print(text)
            return input("Отправить? [y/N] ").strip().lower() in ("y", "yes", "д", "да")

        data_dir = Path(os.environ.get("AGENTOS_DATA", "~/.local/share/agentos")).expanduser()
        result = run_orchestrated(args.prompt or "", router, data_dir,
                                  workspace=args.workspace, no_ask=args.no_ask,
                                  ask=lambda question: input(question + " "),
                                  confirm_cloud=confirm_cloud)
        print(f"Статус: {result.status}\nФайлы: {result.workspace}")
        if result.report:
            print(f"Отчёт: {result.report}\nАрхив: {result.archive}")
        return 0 if result.status == "done" else 1

    def confirm(name, arguments):
        print(f"Инструмент: {name}\nАргументы: {json.dumps(arguments, ensure_ascii=False, indent=2)}")
        return input("Разрешить действие? [y/N] ").strip().lower() in ("y", "yes", "д", "да")

    service = TaskService(router)
    service.store.recover()
    from .tools.sandbox import image_for_stack
    project_id = (args.project or
                  (None if args.resume or args.workspace else
                   _selected_project_id(service.store, None)))
    task = service.run(args.prompt or "", role=args.role, resume=args.resume,
                       verify=args.verify or "auto", autonomy=args.autonomy, confirm=confirm,
                       workspace=args.workspace, think=args.think, project_id=project_id,
                       sandbox_image=(image_for_stack(args.stack, router.cfg.sandbox.image)
                                      if getattr(args, "stack", None) else None))
    with service.store.connection() as db:
        status = db.execute("SELECT status FROM tasks WHERE id=?", (task,)).fetchone()[0]
    task_project = service.store.task(task)["project_id"]
    if task_project:
        from .project import ProjectRegistry
        result_path = Path(ProjectRegistry(service.store, service.root, router.cfg).show(
            task_project)["wsl_path"])
    else:
        result_path = Path(args.workspace) if args.workspace else service.root / "projects" / task
    print(f"Задача {task}: {status}\nФайлы: {result_path}")
    if status in {"budget_steps", "budget_time", "error", "context_exhausted"}:
        print(f"Продолжить: agentos run --resume {task}")
    for event in service.store.events(task):
        if event["component"] == "error":
            print(event["payload"])
    return 0 if status == "done" else 1


def cmd_run_report(router, args):
    import json
    from .engine import TaskService

    events = TaskService(router).store.events(args.id, limit=1000)
    metrics = [json.loads(event["payload"]) for event in events
               if event["component"] == "model_metrics"]
    if not metrics:
        print("Метрики запуска не найдены.", file=sys.stderr)
        return 1
    print("Ход  Роль   Вход  Выход  Скорость  Рост входа")
    previous = None
    previous_out = 0
    for step, item in enumerate(metrics):
        incoming = item.get("prompt_tokens", 0)
        outgoing = item.get("completion_tokens", 0)
        seconds = item.get("eval_s", 0)
        speed = outgoing / seconds if seconds else 0
        growth = "да" if previous is not None and incoming > previous + previous_out else "нет"
        print(f"{step:>3}  {item.get('role', '?'):<5}  {incoming:>5}  {outgoing:>5}  {speed:>8.1f}  {growth}")
        previous = incoming
        previous_out = outgoing
    return 0


def cmd_eval(router, args):
    from datetime import datetime
    from .evals import (compare_eval_results, load_eval_task, run_eval_task,
                        save_eval_results, stability_report, validate_reference)

    if args.eval_action == "compare":
        for row in compare_eval_results(args.first, args.second):
            direction = "улучшение" if row["after"] else "регрессия"
            print(f"{row['id']}: {direction}")
        return 0
    root = router.cfg.root / "evals" / "tasks"
    tasks = [load_eval_task(path) for path in sorted(root.iterdir()) if path.is_dir()]
    if args.tasks:
        tasks = [task for task in tasks if task.id in args.tasks or set(args.tasks) & set(task.meta.tags)]
    if args.eval_action == "validate":
        def executor_factory(ws):
            sb = router.cfg.sandbox
            return DockerExecutor(ws, sb.image, sb.memory, sb.cpus, False)

        failed = 0
        for task in tasks:
            reference_ok, empty_fails = validate_reference(task, executor_factory)
            print(f"{task.id}: эталон={'ok' if reference_ok else 'ошибка'}, "
                  f"пустое решение={'отклонено' if empty_fails else 'принято ошибочно'}")
            failed += not (reference_ok and empty_fails)
        return 1 if failed else 0
    results = []
    for task in tasks:
        for _ in range(args.repeat):
            row = run_eval_task(task, router, args.role, router.cfg.root / "evals" / "runs",
                                use_memory=args.memory)
            results.append(row)
            print(f"{row['id']:<24} {row['status']:<18} {'успех' if row['success'] else 'провал'} "
                  f"ходы={row['steps']} токены={row['prompt_tokens'] + row['completion_tokens']} "
                  f"время={row['elapsed_s']}с")
    mode = "memory" if args.memory else "no-memory"
    output = router.cfg.root / "evals" / "results" / f"{datetime.now():%Y%m%d-%H%M%S}-{args.role}-{mode}.json"
    print(f"Результаты: {save_eval_results(results, output)}")
    print(stability_report(results, args.repeat))
    return 0


def cmd_queue(router, args):
    from .engine import TaskService
    from .model_manager import ModelManager
    from .queue import TaskQueue

    service = TaskService(router)
    queue = TaskQueue(service.store, ModelManager(router))
    if args.queue_action == "add":
        project_id = _selected_project_id(service.store, args.project)
        if project_id:
            from .project import ProjectRegistry
            ProjectRegistry(service.store, service.root, router.cfg).show(project_id)
        print(queue.add(args.prompt, project_id=project_id))
        return 0
    if args.queue_action == "list":
        for row in queue.list():
            print(f"{row['id']}  {row['request'][:100]}")
        return 0
    while task_id := queue.run_next(router, role=args.role):
        print(f"Обработана задача {task_id}: {service.store.task(task_id)['status']}")
    return 0


def cmd_skills(router, args):
    from .engine import TaskService
    from .recipes import RecipeManager, propose_recipe

    service = TaskService(router)
    if getattr(args, "project", None):
        from .project import ProjectRegistry
        ProjectRegistry(service.store, service.root, router.cfg).show(args.project)
        recipe_dir = service.root / "projects" / args.project / "skills"
        from .state import Store
        recipe_store = Store(service.root / "projects" / args.project / "recipes.sqlite")
    else:
        recipe_dir = router.cfg.root / "skills"
        recipe_store = service.store
    manager = RecipeManager(recipe_dir, recipe_store, router)
    if args.skills_action == "propose":
        name, text = propose_recipe(service.store, args.run_id)
        if not sys.stdin.isatty():
            raise PermissionError("Активация рецепта требует интерактивного терминала")
        print(text)
        if input(f"Для сохранения введите {name}: ").strip() != name:
            raise PermissionError("Рецепт отклонён")
        print(manager.add(name, text))
    elif args.skills_action == "add":
        source = Path(args.path)
        print(manager.add(source.stem, source.read_text(encoding="utf-8")))
    else:
        manager.load()
        for name in manager.list():
            print(name)
    return 0


def cmd_panel(router, args) -> int:
    """Запустить локальную панель без внешнего сетевого интерфейса."""
    import uvicorn
    from .panel import create_app

    data_dir = Path(os.environ.get("AGENTOS_DATA", "~/.local/share/agentos")).expanduser()
    app = create_app(router, data_dir)
    uvicorn.run(app, host="127.0.0.1", port=args.port)
    return 0


def cmd_project_allow(router, args) -> int:
    """Добавить корень только из интерактивного терминала человека."""
    from .engine import TaskService
    from .project import ProjectRegistry

    if not sys.stdin.isatty():
        raise PermissionError("Добавление разрешённого корня требует интерактивного терминала")
    service = TaskService(router)
    registry = ProjectRegistry(service.store, service.root, router.cfg)
    print(f"Разрешить Agent-OS создавать проекты внутри {args.path}?")
    if input("Введите ALLOW: ").strip() != "ALLOW":
        raise PermissionError("Добавление корня отклонено")
    print(registry.allow_root(args.path))
    return 0


def cmd_dispatch(router, args) -> int:
    """Один вход для программных, 3D, коммуникационных и информационных задач."""
    from .pipelines import dispatch_request

    data_dir = Path(os.environ.get("AGENTOS_DATA", "~/.local/share/agentos")).expanduser()
    import uuid
    workspace = (Path(args.workspace).expanduser() if args.workspace else
                 data_dir / "projects" / uuid.uuid4().hex)

    def ask(question):
        if not sys.stdin.isatty():
            return None
        return input(question + " ").strip()

    def confirm_web(text):
        if not sys.stdin.isatty():
            return False
        print("Внешний запрос:\n" + text)
        return input("Введите SEND для продолжения: ").strip() == "SEND"

    result = dispatch_request(router, args.prompt, workspace, data_dir,
                              contact_id=args.contact, template=args.template,
                              ask=ask, confirm_web=confirm_web)
    print(f"{result.kind}: {result.status}\n{result.detail}")
    if result.artifact:
        print(f"Результат: {result.artifact}")
    return 0 if result.status in {"done", "draft"} else 1


def cmd_doctor(router, args) -> int:
    """Показать состояние окружения и команды исправления."""
    from .doctor import diagnose, diagnose_models

    findings = [*diagnose(router.cfg), *diagnose_models(router)]
    for item in findings:
        print(f"{'OK' if item.ok else 'ПРОБЛЕМА'} {item.name}: {item.detail}")
        if not item.ok:
            print(f"  Что делать: {item.action}")
    return 0 if all(item.ok for item in findings) else 1


def cmd_config(router, args) -> int:
    """Проверить версию конфигурации и при запросе записать миграцию."""
    import shutil
    import yaml
    from .config import Config, find_config, migrate_config

    path = find_config(args.config)
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    migrated, changed = migrate_config(raw)
    Config.model_validate(migrated)
    print(f"Конфигурация корректна: версия {migrated['version']}")
    if changed:
        print("Доступна миграция с версии 1 на 2")
    if changed and args.write:
        backup = path.with_name(path.name + ".v1.bak")
        if backup.exists():
            raise FileExistsError(f"Резервная копия уже существует: {backup}")
        shutil.copy2(path, backup)
        temporary = path.with_name(path.name + ".tmp")
        try:
            temporary.write_text(yaml.safe_dump(migrated, allow_unicode=True,
                                                sort_keys=False), encoding="utf-8", newline="\n")
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        print(f"Миграция записана; исходный файл: {backup}")
    return 0


def cmd_backup(router, args) -> int:
    """Создать архив или восстановить его в пустую папку."""
    from .backup import create_backup, restore_backup

    data_dir = Path(os.environ.get("AGENTOS_DATA", "~/.local/share/agentos")).expanduser()
    if args.cmd == "backup":
        result = create_backup(router.cfg.root, data_dir, args.path)
        print(f"Резервная копия: {result}")
    else:
        result = restore_backup(args.archive, args.path)
        print(f"Восстановлено в {result}; конфиг: {result / 'config.yaml'}, данные: {result / 'data'}")
    return 0


def cmd_cleanup(router, args) -> int:
    """Показать или применить политику хранения старых данных."""
    from .engine import TaskService
    from .retention import apply_cleanup, cleanup_candidates, rotate_logs

    service = TaskService(router)
    candidates = cleanup_candidates(service.root, service.store,
                                    router.cfg.logging.retention_days)
    for path in candidates:
        print(path)
    if args.apply:
        if not sys.stdin.isatty():
            raise PermissionError("Очистка требует интерактивного терминала")
        if input(f"Удалить {len(candidates)} путей? Введите CLEAN: ").strip() != "CLEAN":
            raise PermissionError("Очистка отклонена")
        print(f"Удалено: {apply_cleanup(service.root, candidates)}")
        print(f"Ротировано логов: {len(rotate_logs(router.cfg.root / 'logs', router.cfg.logging.max_log_mb * 1024 * 1024))}")
    return 0


def cmd_health(router, args) -> int:
    """Проверить локальные службы для планировщика и человека."""
    from .health import check_health

    data_dir = Path(os.environ.get("AGENTOS_DATA", "~/.local/share/agentos")).expanduser()
    rows = check_health(router, data_dir, args.port)
    for row in rows:
        print(f"{'OK' if row.ok else 'НЕТ'} {row.component}: {row.detail}")
    return 0 if all(row.ok for row in rows) else 1


def cmd_project(router, args) -> int:
    """Управлять реестром без удаления файлов проекта."""
    from .engine import TaskService
    from .project import ProjectRegistry

    service = TaskService(router)
    registry = ProjectRegistry(service.store, service.root, router.cfg)
    action = args.project_action
    if action == "add":
        identifier = registry.add(args.name, args.path, args.mode, template=args.template)
        row = registry.show(identifier)
        if args.mode == "mirror":
            import json
            manifest = service.root / "projects" / identifier / "sync-manifest.json"
            copied = len(json.loads(manifest.read_text(encoding="utf-8"))["files"])
            print(f"Проект {identifier}: скопировано файлов {copied}; рабочая папка {row['wsl_path']}")
        else:
            print(f"Проект {identifier}: работа прямо в {row['windows_path']}")
            print("Предупреждение: direct может быть медленным на диске Windows")
    elif action == "list":
        for row in registry.list(include_archived=args.all):
            print(f"{row['id']}  {row['name']}  {row['windows_path']}  "
                  f"{row['mode_sync']}  {row['privacy']}"
                  + ("  [архив]" if row["archived"] else ""))
    elif action == "show":
        import json
        print(json.dumps(registry.show(args.id), ensure_ascii=False, indent=2))
    elif action == "use":
        print(f"Выбран проект: {registry.use(args.id)['name']}")
    elif action == "archive":
        registry.archive(args.id)
        print("Проект архивирован; файлы сохранены")
    elif action == "privacy":
        if not sys.stdin.isatty():
            raise PermissionError("Смена режима требует интерактивного терминала")

        def confirm_open(project):
            print(f"Проект {project['name']} сможет отправлять одобренные запросы в облако.")
            return input("Введите OPEN: ").strip() == "OPEN"

        registry.set_privacy(args.id, args.mode, confirm_open)
        print(f"Режим проекта: {args.mode}")
    elif action in {"sync-in", "diff", "sync-out"}:
        from .paths import to_wsl_path
        from .project_sync import ProjectSync

        row = registry.show(args.id)
        if row["mode_sync"] != "mirror":
            raise ValueError("Синхронизация доступна только для режима mirror")
        source = to_wsl_path(row["windows_path"], repo_root=router.cfg.root,
                             data_dir=service.root)
        sync = ProjectSync(source, row["wsl_path"], service.root / "projects" / row["id"],
                           router.cfg.projects.max_sync_file_mb)
        if action == "sync-in":
            print(sync.sync_in())
        else:
            import json
            plan = sync.plan()
            print(json.dumps(plan, ensure_ascii=False, indent=2))
            if action == "sync-out":
                if not sys.stdin.isatty():
                    raise PermissionError("Перенос изменений требует интерактивного терминала")

                def confirm(current):
                    return input(f"Для применения введите {current['digest'][:12]}: ").strip() == current["digest"][:12]

                print(sync.sync_out(plan["digest"], confirm))
    else:
        if not sys.stdin.isatty():
            raise PermissionError("Удаление записи требует интерактивного терминала")
        row = registry.show(args.id)
        print(f"Удалить запись {row['name']}? Файлы останутся на месте.")
        if input("Введите REMOVE: ").strip() != "REMOVE":
            raise PermissionError("Удаление записи отклонено")
        registry.remove(args.id)
        print("Запись удалена; файлы сохранены")
    return 0


def cmd_scene(router, args) -> int:
    """Запустить 3D-цикл по описанию или фото внутри рабочей папки."""
    from dataclasses import asdict
    from .photo_scene import build_scene_from_photo
    from .scene_pipeline import SceneRequirements, build_scene

    workspace = Path(args.workspace).expanduser().resolve()
    data_dir = Path(os.environ.get("AGENTOS_DATA", "~/.local/share/agentos")).expanduser()
    if args.photo:
        result = build_scene_from_photo(args.photo, router, data_dir, workspace,
                                        backend=args.backend)
    else:
        requirements = SceneRequirements(description=args.description,
                                         features=args.feature or [],
                                         dimensions_mm=tuple(args.dimensions) if args.dimensions else None)
        result = build_scene(requirements, router, data_dir, workspace, backend=args.backend)
    print(asdict(result))
    return 0 if result.status == "done" else 1


def cmd_message(router, args) -> int:
    """Управлять контактами и черновиками; отправка требует интерактивного подтверждения."""
    from .communications import CommStore
    from .drafting import generate_draft
    from .outbox import Outbox
    from .connectors import sync_email_unsubscribes

    data_dir = Path(os.environ.get("AGENTOS_DATA", "~/.local/share/agentos")).expanduser()
    store = CommStore(data_dir / "communications.sqlite")
    if args.message_action == "contact":
        print(store.add_contact(args.name, args.channel, args.address,
                                args.consented_at, args.consent_source))
    elif args.message_action == "template":
        store.save_template(args.name, args.body)
        print("Шаблон сохранён")
    elif args.message_action == "draft":
        print(generate_draft(store, router, args.contact_id, args.template,
                             args.topic, args.tone))
    elif args.message_action == "preview":
        print(Outbox(store).preview(args.draft_id))
    elif args.message_action == "send":
        outbox = Outbox(store)
        if args.live:
            if not sys.stdin.isatty():
                raise ValueError("Живая отправка требует интерактивного терминала")

            def confirm(text, code):
                print("=== ТОЧНЫЙ ТЕКСТ И АДРЕС ОТПРАВКИ ===")
                print(text)
                print("====================================")
                return input(f"Для отправки введите код {code}: ").strip()

            print(outbox.send(args.draft_id, confirm, dry_run=False))
        else:
            print(outbox.preview(args.draft_id))
            print(outbox.send(args.draft_id))
    elif args.message_action == "unsubscribe":
        store.unsubscribe(args.contact_id)
        print("Получатель отписан")
    elif args.message_action == "export":
        import json
        print(json.dumps(store.export_contact(args.contact_id), ensure_ascii=False, indent=2))
    elif args.message_action == "delete":
        if not sys.stdin.isatty():
            raise ValueError("Удаление контакта требует интерактивного терминала")
        contact = store.contact(args.contact_id)
        print(f"Удалить контакт {contact['name']} ({contact['address']}) и его историю?")
        if input("Введите DELETE: ").strip() != "DELETE":
            raise PermissionError("Удаление отклонено")
        store.delete_contact(args.contact_id)
        print("Контакт удалён")
    else:
        print(f"Отписаны по IMAP: {sync_email_unsubscribes(store)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    from . import __version__
    p = argparse.ArgumentParser(prog="agentos", description="Agent-OS")
    p.add_argument("--version", action="version", version=f"agentos {__version__}")
    p.add_argument("--config", help="путь к config.yaml")
    sub = p.add_subparsers(dest="cmd", required=True)

    dispatch = sub.add_parser("ask", help="автоматически выбрать конвейер задачи")
    dispatch.add_argument("prompt")
    dispatch.add_argument("--workspace")
    dispatch.add_argument("--contact", help="ID контакта для черновика")
    dispatch.add_argument("--template", help="имя шаблона сообщения")
    dispatch.set_defaults(fn=cmd_dispatch)
    sub.add_parser("doctor", help="проверить WSL, Ollama, Docker и ресурсы").set_defaults(fn=cmd_doctor)
    config_command = sub.add_parser("config", help="проверить и обновить конфигурацию")
    config_sub = config_command.add_subparsers(dest="config_action", required=True)
    validate = config_sub.add_parser("validate")
    validate.add_argument("--write", action="store_true", help="записать миграцию после резервного копирования")
    validate.set_defaults(fn=cmd_config)
    backup = sub.add_parser("backup", help="создать резервную копию состояния")
    backup.add_argument("path")
    backup.set_defaults(fn=cmd_backup)
    restore = sub.add_parser("restore", help="восстановить архив в пустую папку")
    restore.add_argument("archive")
    restore.add_argument("path")
    restore.set_defaults(fn=cmd_backup)
    cleanup = sub.add_parser("cleanup", help="очистить старые рабочие папки и логи")
    cleanup.add_argument("--apply", action="store_true", help="после просмотра удалить старые данные")
    cleanup.set_defaults(fn=cmd_cleanup)
    health = sub.add_parser("health", help="проверить здоровье панели и служб")
    health.add_argument("--port", type=int, default=8765)
    health.set_defaults(fn=cmd_health)

    project = sub.add_parser("project", help="реестр проектов Windows")
    project_sub = project.add_subparsers(dest="project_action", required=True)
    allow = project_sub.add_parser("allow", help="разрешить корневую папку для проектов")
    allow.add_argument("path")
    allow.set_defaults(fn=cmd_project_allow)
    add = project_sub.add_parser("add", help="зарегистрировать папку Windows")
    add.add_argument("path")
    add.add_argument("--name", required=True)
    add.add_argument("--mode", choices=["mirror", "direct"], default="mirror")
    add.add_argument("--template", choices=["python", "node", "empty"], default="empty")
    add.set_defaults(fn=cmd_project)
    project_list = project_sub.add_parser("list")
    project_list.add_argument("--all", action="store_true")
    project_list.set_defaults(fn=cmd_project)
    show = project_sub.add_parser("show")
    show.add_argument("id", nargs="?")
    show.set_defaults(fn=cmd_project)
    for action in ("use", "archive", "remove"):
        command = project_sub.add_parser(action)
        command.add_argument("id")
        command.set_defaults(fn=cmd_project)
    for action in ("sync-in", "diff", "sync-out"):
        command = project_sub.add_parser(action)
        command.add_argument("id", nargs="?")
        command.set_defaults(fn=cmd_project)
    privacy = project_sub.add_parser("privacy")
    privacy.add_argument("id")
    privacy.add_argument("mode", choices=["confidential", "open"])
    privacy.set_defaults(fn=cmd_project)

    run = sub.add_parser("run", help="выполнить программную задачу в Docker")
    run.add_argument("prompt", nargs="?")
    run.add_argument("--role", default="coder")
    run.add_argument("--resume", metavar="ID")
    run.add_argument("--verify", metavar="COMMAND")
    run.add_argument("--workspace")
    run.add_argument("--project", help="ID зарегистрированного проекта")
    run.add_argument("--stack", help="стек задачи, например 3d или node")
    run.add_argument("--orchestrate", action="store_true")
    run.add_argument("--no-ask", action="store_true")
    thinking = run.add_mutually_exclusive_group()
    thinking.add_argument("--think", dest="think", action="store_const", const=True, default=None)
    thinking.add_argument("--no-think", dest="think", action="store_const", const=False)
    run.add_argument("--autonomy", choices=["ask-always", "ask-risky", "autonomous-in-sandbox"],
                     default="autonomous-in-sandbox")
    run.set_defaults(fn=cmd_run)

    report = sub.add_parser("run-report", help="метрики токенов по ходам запуска")
    report.add_argument("id")
    report.set_defaults(fn=cmd_run_report)

    ev = sub.add_parser("eval", help="набор задач и сравнение прогонов")
    ev.add_argument("--tasks", nargs="*")
    ev.add_argument("--role", default="fast")
    ev.add_argument("--repeat", type=int, default=1)
    memory = ev.add_mutually_exclusive_group()
    memory.add_argument("--memory", dest="memory", action="store_true", default=True)
    memory.add_argument("--no-memory", dest="memory", action="store_false")
    ev.set_defaults(fn=cmd_eval, eval_action="run")
    evsub = ev.add_subparsers(dest="eval_action")
    evcompare = evsub.add_parser("compare")
    evcompare.add_argument("first")
    evcompare.add_argument("second")
    evcompare.set_defaults(fn=cmd_eval)
    evvalidate = evsub.add_parser("validate")
    evvalidate.set_defaults(fn=cmd_eval)

    queue = sub.add_parser("queue", help="очередь задач")
    queue_sub = queue.add_subparsers(dest="queue_action", required=True)
    queue_add = queue_sub.add_parser("add")
    queue_add.add_argument("prompt")
    queue_add.add_argument("--project", help="ID проекта; по умолчанию выбранный проект")
    queue_add.set_defaults(fn=cmd_queue)
    queue_sub.add_parser("list").set_defaults(fn=cmd_queue)
    queue_run = queue_sub.add_parser("run")
    queue_run.add_argument("--role", default="coder")
    queue_run.set_defaults(fn=cmd_queue)

    skills = sub.add_parser("skills", help="рецепты задач")
    skills_sub = skills.add_subparsers(dest="skills_action", required=True)
    skills_add = skills_sub.add_parser("add")
    skills_add.add_argument("path")
    skills_add.add_argument("--project")
    skills_add.set_defaults(fn=cmd_skills)
    skills_list = skills_sub.add_parser("list")
    skills_list.add_argument("--project")
    skills_list.set_defaults(fn=cmd_skills)
    skills_propose = skills_sub.add_parser("propose")
    skills_propose.add_argument("run_id")
    skills_propose.add_argument("--project")
    skills_propose.set_defaults(fn=cmd_skills)

    panel = sub.add_parser("panel", help="локальная веб-панель на 127.0.0.1")
    panel.add_argument("--port", type=int, default=8765)
    panel.set_defaults(fn=cmd_panel)

    scene = sub.add_parser("scene", help="создать 3D-объект по описанию или фото")
    scene_source = scene.add_mutually_exclusive_group(required=True)
    scene_source.add_argument("--description")
    scene_source.add_argument("--photo", help="путь к фото внутри рабочей папки")
    scene.add_argument("--workspace", required=True)
    scene.add_argument("--backend", choices=["openscad", "blender"], default="openscad")
    scene.add_argument("--feature", action="append")
    scene.add_argument("--dimensions", type=float, nargs=3, metavar=("X", "Y", "Z"))
    scene.set_defaults(fn=cmd_scene)

    message = sub.add_parser("message", help="контакты, черновики и подтверждаемая отправка")
    msg_sub = message.add_subparsers(dest="message_action", required=True)
    contact = msg_sub.add_parser("contact")
    contact.add_argument("name")
    contact.add_argument("channel", choices=["email", "telegram"])
    contact.add_argument("address")
    contact.add_argument("--consented-at", required=True)
    contact.add_argument("--consent-source", required=True)
    contact.set_defaults(fn=cmd_message)
    template = msg_sub.add_parser("template")
    template.add_argument("name")
    template.add_argument("body")
    template.set_defaults(fn=cmd_message)
    draft = msg_sub.add_parser("draft")
    draft.add_argument("contact_id")
    draft.add_argument("template")
    draft.add_argument("topic")
    draft.add_argument("--tone", default="нейтральный")
    draft.set_defaults(fn=cmd_message)
    for action in ("preview", "send"):
        command = msg_sub.add_parser(action)
        command.add_argument("draft_id")
        if action == "send":
            command.add_argument("--live", action="store_true", help="реальная отправка после точного подтверждения")
        command.set_defaults(fn=cmd_message)
    unsubscribe = msg_sub.add_parser("unsubscribe")
    unsubscribe.add_argument("contact_id")
    unsubscribe.set_defaults(fn=cmd_message)
    for action in ("export", "delete"):
        command = msg_sub.add_parser(action)
        command.add_argument("contact_id")
        command.set_defaults(fn=cmd_message)
    msg_sub.add_parser("sync-imap").set_defaults(fn=cmd_message)

    sub.add_parser("ping", help="проверить связь с Ollama").set_defaults(fn=cmd_ping)
    sub.add_parser("roles", help="роли и установлены ли их модели").set_defaults(fn=cmd_roles)

    c = sub.add_parser("chat", help="один запрос к роли")
    c.add_argument("role")
    c.add_argument("prompt", nargs="*")
    c.add_argument("--system")
    c.add_argument("--think", action="store_true")
    c.add_argument("--no-think", action="store_true")
    c.add_argument("--show-thinking", action="store_true")
    c.add_argument("--num-predict", type=int)
    c.set_defaults(fn=cmd_chat)

    b = sub.add_parser("bench", help="скорость и размещение моделей (GPU/CPU)")
    b.add_argument("roles", nargs="*")
    b.add_argument("--num-predict", type=int, default=128)
    b.add_argument("--long", type=int, choices=[4096, 8192], help="длина входа в токенах")
    b.set_defaults(fn=cmd_bench)

    k = sub.add_parser("cloud", help="запрос в облако (только проект open, с подтверждением)")
    k.add_argument("--project", default=".")
    k.add_argument("prompt", nargs="+")
    k.set_defaults(fn=cmd_cloud)

    t = sub.add_parser("tools", help="список инструментов агента")
    t.add_argument("action", nargs="?", choices=["promote", "revoke", "rollback"])
    t.add_argument("name", nargs="?")
    t.add_argument("--ref", default="HEAD~1")
    t.add_argument("--workspace")
    t.set_defaults(fn=cmd_tools)

    tc = sub.add_parser("tool", help="вызвать инструмент вручную (отладка)")
    tc.add_argument("name")
    tc.add_argument("--args", default="{}", help='аргументы JSON, например \'{"path": "a.py"}\'')
    tc.add_argument("--workspace")
    tc.set_defaults(fn=cmd_tool)

    sbx = sub.add_parser("sandbox", help="песочница: build | check")
    sbx.add_argument("action", choices=["build", "check"])
    sbx.add_argument("--all", action="store_true", help="собрать образы Python, Node и build-tools")
    sbx.set_defaults(fn=cmd_sandbox)

    args = p.parse_args(argv)
    try:
        import logging
        cfg = load_config(args.config)
        logging.basicConfig(level=getattr(logging, cfg.logging.level))
        router = Router(cfg)
        return args.fn(router, args)
    except (AgentOSError, ToolError, ValueError, PermissionError, KeyError, RuntimeError) as e:
        from .errors import format_error
        print(format_error(e), file=sys.stderr)
        return 1
    except (FileNotFoundError, FileExistsError) as e:
        from .errors import format_error
        print(format_error(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
