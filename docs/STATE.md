# Состояние Agent-OS

Снимок исходного кода на 7 ноября 2026 года, ветка sprint-0.

## Модули

- agentos/config.py: load_config читает YAML и проверяет настройки.
- agentos/router.py: Router.chat вызывает Ollama, повторяет неверный JSON и проверяет контекст; embed вызывает API эмбеддингов.
- agentos/tools/workspace.py: Workspace.resolve ограничивает пути рабочей папкой.
- agentos/tools/fs.py: файловые инструменты чтения, записи, поиска и карты кода.
- agentos/tools/sandbox.py: DockerExecutor без сети с лимитами; LocalExecutor для отладки.
- agentos/tools/gitsnap.py: Snapshots создаёт коммиты и откаты; git-каталог пока внутри рабочей папки, это дефект T0.5.
- agentos/tools/base.py: ToolRegistry регистрирует схемы и выполняет вызовы.
- agentos/privacy.py, cloud.py, project.py: проверка текста, режим проекта, подтверждаемый облачный запрос и аудит.
- agentos/engine.py: TaskService.run создаёт задачу, запрашивает план, циклически вызывает модель и инструменты, проверяет pytest; _observed_chat пишет метрики и heartbeat.
- agentos/state.py: Store хранит задачи, действия и события в SQLite; recover помечает прерванные запуски.
- agentos/cli.py: main регистрирует команды.

## Хранилище и события

SQLite по умолчанию в каталоге ~/.local/share/agentos. Таблицы: tasks(id, request, criteria, status, created), actions(id, task_id, payload, status, result), events(sequence, task_id, timestamp, component, payload). Версия схемы 1. Компоненты событий: state, action, recovery, error, model_metrics. Действие и событие записываются транзакционно.

## CLI и запуск

Установка: python3 -m venv .venv; pip install -e .[dev]. Команды по agentos/cli.py: run, ping, roles, chat, bench, cloud, tools, tool, sandbox build/check. Запуск задачи: agentos run с текстом задачи и ролью. Песочница: agentos sandbox build, затем agentos sandbox check. Настройки Ollama заданы в config.yaml.

## Тесты

Файлы: test_engine.py, test_privacy_cloud.py, test_router.py, test_state.py, test_tools.py, test_workspace_boundaries.py. Прогоны отложены пользователем.

## Расхождения с ROADMAP

- S1: цикл модели и инструментов есть, но нет finish, --verify, продолжения, снапшотов по ходам и большинства статусов. Роутер передаёт схемы, но не нормализует ToolCall.
- S2: evals и раннера нет.
- S3: запрос плана и журнал есть, но нет Spec, Plan, Critic и оркестратора шагов.
- S4–S10: реализации не обнаружены.
- S0: git снапшотов внутри папки Docker; PYTHONPYCACHEPREFIX указывает в рабочую папку; все шаблоны .env.* блокируются.
