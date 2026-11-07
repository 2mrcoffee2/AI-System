# Архитектура Agent-OS

```mermaid
flowchart LR
  Human[Человек: CLI или панель] --> API[Локальная панель и диспетчер]
  API --> State[(SQLite вне рабочих папок)]
  API --> Engine[Движок и оркестратор]
  Engine --> Router[Ollama в Windows]
  Engine --> Tools[Файловые инструменты]
  Engine --> Docker[Docker без сети]
  Engine --> Web[Веб-клиент с подтверждением]
  Web --> Internet[Публичный интернет]
  Engine --> Cloud[Облако с проверкой приватности]
  Cloud --> Provider[Внешний API]
  Tools --> Work[Рабочая папка одного проекта]
  Docker --> Work
  Work --> Sync[Подтверждаемая синхронизация]
  Sync --> Windows[Исходная папка Windows]
```

## Карта модулей

Вход и настройки: `__init__.py`, `cli.py`, `config.py`, `doctor.py`, `errors.py`, `resources.py`, `router.py`, `model_manager.py`. Классификация и диспетчер: `routing.py`, `pipelines.py`.

Задачи: `engine.py`, `state.py`, `queue.py`, `context.py`, `orchestrator.py`, `planner.py`, `execution.py`, `critic.py`, `solved.py`, `escalation.py`, `delivery.py`, `cold_start.py`, `failures.py`, `evals.py`.

Проекты и данные: `project.py`, `paths.py`, `project_sync.py`, `memory.py`, `code_index.py`, `recipes.py`, `file_analysis.py`, `dependencies.py`.

Инструменты: `tools/__init__.py`, `tools/base.py`, `tools/fs.py`, `tools/workspace.py`, `tools/gitsnap.py`, `tools/sandbox.py`, `forge.py`, `tool_forge.py`, `generated_registry.py`, `tool_lifecycle.py`, `docker_cleanup.py`.

Внешние данные: `web_tools.py`, `docs_research.py`, `privacy.py`, `cloud.py`. Панель: `panel.py`, `panel.html`. 3D: `scene_tools.py`, `scene_pipeline.py`, `photo_scene.py`. Сообщения: `communications.py`, `drafting.py`, `outbox.py`, `connectors.py`.

## Состояние и события

Главная SQLite база лежит в каталоге данных Agent-OS вне рабочей папки. Таблицы: `tasks` (включая `project_id`, состояние и владельца процесса), `events` (монотонный номер, время, компонент и JSON), `actions` (журнал действий), `checkpoints` (история диалога), `steps`, `summaries`, `recipes`, `generated_usage`, `projects`, `settings`, `allowed_roots`, `project_audit`. Для панели есть `panel_jobs`. Память зарегистрированного проекта хранится в отдельном `projects/<id>/memory.sqlite`; рецепты проекта — в `projects/<id>/recipes.sqlite`. Коммуникации хранятся в отдельной базе `communications.sqlite`.

Основные события: `state`, `action`, `checkpoint`, `step`, `summary`, `model_metrics`, `approval`, `recovery`, `resources`, `failure`, `final_review`, `error`. Незавершённое действие после сбоя помечается как неизвестное; `recover` не повторяет его автоматически. Снимки git хранятся вне рабочей папки; hooks и fsmonitor отключены.

## Границы доверия

На хосте работают CLI, панель, реестр проектов, проверка путей, индекс, сетевой клиент и синхронизация. Код, написанный моделью или сгенерированным инструментом, исполняется только в Docker без сети. В контейнер монтируется одна рабочая папка; секретные `.env` файлы в ней запрещены. Файловые инструменты принимают только относительные пути внутри этой папки и отвергают `..`, абсолютные пути, обратные слеши и ссылки.

Интернет вызывается через хостовый `WebClient`, который проверяет публичный адрес и требует подтверждения. Облако отключено по умолчанию; проект `confidential` не передаёт запросы. Для `open` нужны включённое облако, ключ, пустой результат сканера приватности и подтверждение точного текста. Аудит хранит хеш запроса вместо текста. Email и Telegram отправляются только после отдельного подтверждения человеком.

Исходная папка Windows не монтируется в Docker при `mirror`: агент меняет копию в WSL. `project_sync.py` сравнивает контрольные суммы, показывает diff, затем переносит изменения лишь по подтверждённому плану; конфликтный исходник сохраняется. В `direct` исходная папка служит рабочей, поэтому он включается только явно.
