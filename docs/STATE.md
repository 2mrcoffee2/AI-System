# Состояние Agent-OS

Снимок исходного кода на 7 ноября 2026 года, ветка `sprint-10`. По просьбе владельца после кодовых изменений не запускались pytest, Ruff, Docker, Ollama и evals. Слова «реализовано» ниже означают наличие кода, а не подтверждённую приёмку.

## Ядро

- `agentos/config.py`: конфигурация ролей, облака, песочниц и разрешённых зависимостей; ключи загружаются из локального `.env`.
- `agentos/router.py`: Ollama chat, tool calls и эмбеддинги; `agentos/engine.py`: цикл модели и инструментов, чекпоинты, проверка результата, отмена и прерывание.
- `agentos/tools/`: ограниченная рабочая папка, файловые инструменты, Docker без сети, git-снапшоты вне рабочей папки.
- `agentos/state.py`: SQLite `tasks`, `events`, `actions`, `checkpoints`, `steps`, `summaries`, `recipes`, `generated_usage`; версия схемы 4. `agentos/queue.py`: очередь задач.
- `agentos/orchestrator.py`, `planner.py`, `execution.py`, `critic.py`, `escalation.py`, `delivery.py`: Spec, Plan, исполнение шагов, критик, восстановление и выдача архива.
- `agentos/evals.py`: загрузка eval-задач, скрытые проверки и сравнение результатов. В `evals/tasks` есть 20 базовых и 5 многошаговых задач. Численной базовой линии пока нет.

## Память и расширения

- `agentos/memory.py`, `code_index.py`, `context.py`, `recipes.py`: индекс sqlite-vec, поиск по коду, контекст и рецепты.
- `agentos/forge.py`, `tool_forge.py`, `generated_registry.py`, `tool_lifecycle.py`: изолированные генерируемые инструменты и их жизненный цикл. Шесть базовых инструментов находятся в `tools/generated`.
- `agentos/web_tools.py`, `docs_research.py`: веб-поиск и загрузка с SSRF-защитой, конфиденциальность запросов, индекс документации по рабочей папке.
- `agentos/cloud.py`: подтверждаемый облачный запрос и пул Gemini/Groq/OpenRouter; облако выключено по умолчанию.
- `agentos/panel.py`, `panel.html`: локальный API и страница, последовательный воркер и поток SSE.
- `agentos/dependencies.py`: загрузка разрешённых пакетов на хосте и установка из кэша внутри Docker.
- `agentos/scene_tools.py`, `scene_pipeline.py`, `photo_scene.py`: 3D-рендер, проверка STL и локальная визуальная роль.
- `agentos/communications.py`, `drafting.py`, `outbox.py`: отдельная БД согласий, черновики и отправка только после подтверждения.

## Команды и запуск

Репозиторий находится в WSL Ubuntu `~/agent-os`, окружение `.venv`. Установка: `pip install -e ".[dev]"`. CLI: `agentos run`, `run-report`, `eval`, `queue`, `skills`, `ping`, `roles`, `chat`, `bench`, `cloud`, `tools`, `tool`, `sandbox`, `panel`, `scene`, `message`. Панель запускается `agentos panel` либо `scripts/start-panel.ps1` из Windows. Сборка образов: `agentos sandbox build --all`.

## Непроверенное и отложенное

- `pytest -q`, `ruff check .`, `agentos sandbox check`, сборка новых Docker-образов и живые прогоны Ollama не запускались по прямой просьбе владельца. Тесты безопасности сохранены; новые проверочные тесты для S6–S10 ожидают отдельного этапа.
- S0 T0.8: числа для длинного входа не измерены. S2 T2.5: `docs/BASELINE.md` без фактических чисел. S8 T8.3–T8.4: новые стековые и крупные eval-задачи не проверены. S9: десять 3D eval-задач не созданы и не запущены.
- Необязательные T7.4 (Telegram-уведомления панели) и T9.4 (нейро-реконструкция) не включены. Для T9.4 нужен замер размещения на 6 ГБ VRAM.
- Совместимость версий Docker-образов, сторонних CLI и моделей требует проверки на окружении владельца. До этого результаты спринтов нельзя считать принятыми.
