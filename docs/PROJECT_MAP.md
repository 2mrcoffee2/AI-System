# PROJECT_MAP.md — карта проекта Agent-OS

Читать в первую очередь, вместе с [MODULE_INDEX.md](MODULE_INDEX.md), до
того как открывать файлы в `agentos/` напрямую или перечислять каталог
целиком. Эта карта отвечает на «что где искать», а не «что как устроено
внутри» — для внутренней логики модуля открывайте сам модуль разделами
(поиском по функции/классу), не читая его целиком, если он большой.

## Назначение

Локальная мультиагентная система разработки одного владельца: агент пишет
код в Docker-песочнице без сети, генерирует изображения и видео через
ComfyUI, собирает 3D-модели и печатные STL через Blender/OpenSCAD в
контейнере, ведёт очередь задач и панель управления ими. Всё бесплатно и
локально — модели через Ollama на хосте Windows, без обязательного облака.

## Основные папки и их роль

`agentos/` — весь код пакета, разложенный по подпакетам (P3). Ориентируйтесь
по [MODULE_INDEX.md](MODULE_INDEX.md), не по дереву файлов.

- **`agentos/resources.py`** — единственное место, знающее корень репозитория
  и расположение `scripts_data/`; остальные пути выводятся из него. Инвариант:
  путь внутрь `scripts_data/` строит только этот модуль, а ссылка на соседний
  `.py` допустима, если это настоящий модуль-сосед и файл действительно лежит
  рядом (`video_pipeline.py` → `video_worker.py`). Закреплено
  [tests/test_resources_invariant.py](../tests/test_resources_invariant.py),
  обоснование — [AUDIT_P4.md](AUDIT_P4.md), Д8.
- **`agentos/cli/`** — командная строка `agentos ...`; здесь же `perf.py`
  (реализация `agentos profile`): замеры по своей природе обращаются к панели
  и движку агента, поэтому модуль лежит в верхнем слое, а не в `core/`.
- **`agentos/core/`** — общая инфраструктура: конфиг, роутер моделей Ollama,
  SQLite-состояние (`state.py`), безопасность путей (`paths.py`), реестр
  стеков (`stacks.py`), память, журнал диалогов и т.д.
- **`agentos/agent/`** — цикл программного агента: `engine.py` (исполнение
  задачи в Docker-песочнице), `orchestrator.py`/`planner.py` (план),
  `critic.py`/`escalation.py` (проверка и лестница попыток),
  `agent/forge/` (создание и ревизия сгенерированных инструментов).
- **`agentos/studios/`** — предметные студии:
  - **`studios/image/`** — локальный ComfyUI, проверка контента (`art_review.py`).
  - **`studios/video/`** — Wan-видео через ComfyUI, озвучка, сборка ролика.
  - **`studios/research/`** — конвейер исследований (декомпозиция/поиск/отчёт).
  - **`studios/scene/`** — 3D-персонажи, предметы, печать, нейро-3D.
    **Заморожено** — см. раздел «Границы».
- **`agentos/panel/`** — локальная веб-панель. Ядро разбито (P5): `app.py`
  (`create_app`, статика, страница, подключение роутеров), `worker.py`
  (`PanelWorker`: очередь, диспетчер по kind, отмена, восстановление),
  `schemas.py` (схемы запросов), `routes_tasks.py` (маршруты задач, проектов,
  подтверждений, событий). Маршруты по областям — `panel_video.py`,
  `research_panel.py`, `panel_history.py`, `panel_system.py`, `activity.py`,
  `project_admin.py`). Медиа разбиты (P5): `media_common.py` — общее для двух
  студий (схемы, базовый класс `MediaCommon`, маршруты `/media/*`),
  `routes_image.py` — Image Studio (`/images/*`), `routes_scene.py` — 3D Studio
  (`/scene/*`), `panel_media.py` — только композиция: `PanelMedia` из миксинов
  и общий роутер. `agentos/panel/static/` — JS/CSS без сборки
  (ванильный JS, модули через `<script type="module">`), плюс `panel.html`.
- **`agentos/projects/`** — реестр проектов владельца и синхронизация с
  папкой Windows.
- **`agentos/integrations/`** — внешние каналы: Telegram, почта, черновики,
  журнал исходящих (`outbox.py`).
- **`agentos/tools/`** — базовые примитивы инструментов агента (`ToolError`,
  реестр, `DockerExecutor`, `Workspace`, снапшоты git).
- **`agentos/scripts_data/`** — `.py`-файлы, которые не импортируются как
  модули: читаются как текст (`agentos/resources.py:read_script`) и
  отправляются в Docker-песочницу, где их исполняет Blender или отдельный
  интерпретатор. Сюда входят все процедурные генераторы 3D
  (`character_body.py`, `character_parts.py`, `blender_kit.py` и т.д.) и
  анализаторы печати/сетки. **Заморожено** — см. раздел «Границы».

Остальные папки репозитория:

- **`sandbox/`** — Dockerfile-ы песочниц: `py`, `node`, `build-tools`,
  `dotnet`, `3d` (OpenSCAD), `3d-assets` (Blender). Собираются
  `agentos sandbox build --all`.
- **`tests/`** — unit-тесты (без Docker и реальных моделей; маркер
  `security` — инварианты безопасности, не ослаблять).
- **`integration_tests/`** — тесты с маркером `docker`, запускают
  настоящий контейнер (Blender/OpenSCAD/песочницы кода).
- **`docs/`** — документация. Эта карта и `MODULE_INDEX.md` — входная
  точка; `ROADMAP.md` (в корне) — план по шагам; `docs/STATE.md` — что
  реально готово и проверено вживую; `docs/DECISIONS.md` — архитектурные
  решения и обоснования зависимостей; `docs/KNOWN_ISSUES.md` — известные
  дефекты.
- **`evals/`**, **`skills/`**, **`licenses/`**, **`assets/`** — наборы
  оценки качества, сохранённые рецепты задач, реестр лицензий сторонних
  компонентов, библиотека сгенерированных деталей 3D.

## Точки запуска

- `agentos panel` (`agentos/cli/__init__.py:cmd_panel` →
  `agentos/panel/app.py:create_app`) — локальный веб-сервер на
  `127.0.0.1`, единственный пользовательский интерфейс. Требует
  `AGENTOS_PANEL_TOKEN`.
- `agentos run` — выполнить одну программную задачу в Docker напрямую из
  терминала (минуя панель и очередь).
- `agentos queue add/list/run` — та же очередь задач, что видит панель.
- `agentos scene`, `agentos print`, `agentos video`, `agentos message`,
  `agentos backup`, `agentos bot` — отдельные CLI для 3D/печати/видео/
  переписки/бэкапа/Telegram-бота; у каждого есть зеркало в панели.
- Полный список подкоманд: `agentos --help`, либо `agentos/cli/__init__.py`
  (секция `add_parser`).

## Ключевые потоки данных

1. **Код-задача**: панель/CLI → `agentos/agent/engine.py` (цикл агента) →
   `agentos/agent/orchestrator.py`/`agentos/agent/queue.py` →
   `agentos/tools/sandbox.py` (Docker без сети) → результат и журнал
   действий в SQLite.
2. **3D/печать**: запрос → `agentos/studios/scene/character_kit.py` или
   `scene_asset.py`/`prop_scene.py`/`print_scene.py`/`figurine.py` на хосте
   собирают спецификацию → копируют нужные файлы из `agentos/scripts_data/`
   в рабочую папку контейнера `agentos-sandbox:3d-assets` → Blender/OpenSCAD
   строит сетку и пишет `scene-report.json` → хост читает отчёт и проверяет
   валидность. Хост никогда не импортирует `bpy`.
3. **Изображения/видео**: панель → `agentos/studios/image/image_providers.py`/
   `comfyui.py` и `agentos/studios/video/comfy_video.py` → локальный ComfyUI
   по HTTP/WS (`comfy_ws.py`) → файлы в рабочей папке проекта, модерация в
   `art_review.py`.
4. **Исследования**: панель → `agentos/panel/research_panel.py` (API) →
   `agentos/studios/research/research_pipeline.py` (декомпозиция запроса,
   поиск, чтение страниц, анализ) → `research_core.py` (хранение
   шагов/источников/отчёта) → таблицы `research*` в SQLite.

## Где что искать

- **API панели**: `agentos/panel/app.py` — создаёт `FastAPI`-приложение и
  подключает роутеры: `activity.py`, `panel_media.py` (один роутер из
  `routes_image.py`, `routes_scene.py` и `media_common.py`), `panel_video.py`,
  `research_panel.py`, `panel_history.py`,
  `panel_system.py`. Авторизация — Bearer-токен (`AGENTOS_PANEL_TOKEN`),
  проверяется в `app.py:authorize`.
- **БД**: `agentos/core/state.py` — единственный модуль, создающий и
  мигрирующий схему SQLite (`SCHEMA_VERSION`, таблицы `tasks`/`events`/
  `projects`/`scene_*`/`research_*`/`video_*` и т.д.). Остальной код получает
  доступ через `Store`/`PanelWorker`, не трогает схему напрямую.
- **Интерфейс**: `agentos/panel/panel.html` + `agentos/panel/static/*.js`
  (по одному файлу на вкладку/область: `scene.js`, `video.js`, `system.js`,
  `project-overview.js` и т.д.) + `*.css`. Без сборки — правите файл,
  обновляете страницу.
- **Конфигурация**: `config.yaml` (в репозитории, без секретов) +
  необязательный `config.local.yaml` (не в git, переопределяет). Схема и
  загрузка — `agentos/core/config.py:Config`/`load_config`. Секреты — `.env`
  (не в git, агенту недоступен).
- **Тесты**: `tests/` (unit, маркеры `security`/`slow`/`live`),
  `integration_tests/` (маркер `docker`). Команды — см. ниже.
- **Документация**: `docs/` по темам by filename (`VIDEO_*`, `3D_*`,
  `PANEL.md` и т.д.); `ROADMAP.md` в корне — план; `docs/STATE.md` — факт.

## Важные зависимости и границы между модулями

- **Ollama** (хост Windows, `http://localhost:11434`) — языковые модели,
  доступ только через `agentos/core/router.py`.
- **Docker** — обязателен для кода агента (`sandbox/py` и др.) и для 3D/
  печати (`agentos-sandbox:3d`, `agentos-sandbox:3d-assets`). Хост не
  исполняет и не импортирует код из песочницы напрямую.
- **ComfyUI** (локальный, отдельный процесс) — изображения и видео (Wan).
- **Blender / OpenSCAD** — только внутри Docker-контейнера `3d-assets`/`3d`,
  никогда на хосте.
- **Границы**: `agentos/studios/scene/` и `agentos/scripts_data/`
  (`character_*.py`, `blender_*.py`, `scene_*.py`, `*_scene.py`,
  `figurine*.py`, `print_*.py`, `part_forge.py`, `neural_3d.py`,
  `step1x_*.py`) — **заморожены**: не менять без отдельной постановки
  задачи, даже «заодно» с другой правкой.
  `agentos/studios/research/` — отдельная область, недавно влитая, активно
  развивается. `agentos/studios/video/` и `agentos/studios/image/` —
  отдельные области; не смешивать правки между ними в одном коммите.
  `agentos/core/` не импортирует из `agentos/studios/`, `agentos/agent/` или
  `agentos/panel/`, а `agentos/studios/` не импортирует из `agentos/panel/`.
  Правило закреплено тестом `tests/test_module_layers.py` (разбор AST, видит и
  ленивые импорты внутри функций, плюс проверка на запуске, что `core.config` не
  затягивает верхние слои). Исключений нет: последнее закрыто в P6 переносом
  схемы секции `neural_3d` в `agentos/core/neural_config.py`.

## Команды запуска и проверки

```sh
pip install -e ".[dev]"
pytest -q -m "not live and not docker"   # unit, без Docker и реальных моделей
pytest -q -m security                     # инварианты безопасности — не ослаблять
pytest -q integration_tests -m docker     # нужен собранный agentos-sandbox:*
ruff check .
python scripts/check_state.py             # сверка docs/STATE.md с ROADMAP.md и 3D_FROZEN.md
python scripts/build_module_index.py      # перегенерировать docs/MODULE_INDEX.md
agentos sandbox build --all               # собрать все образы песочниц
AGENTOS_PANEL_TOKEN=... agentos panel     # поднять панель на 127.0.0.1
```

## Подробные документы

- Архитектурные решения и обоснования зависимостей: [DECISIONS.md](DECISIONS.md)
- Что реально готово, с тестами и статусом «проверено вживую»: [STATE.md](STATE.md)
- Непроверенное и известные дефекты: [KNOWN_ISSUES.md](KNOWN_ISSUES.md), [SYSTEM_AUDIT.md](SYSTEM_AUDIT.md), [QUALITY_AUDIT.md](QUALITY_AUDIT.md), [AUDIT_P4.md](AUDIT_P4.md)
- Интерфейс: [UI_SPEC.md](UI_SPEC.md), [UI_BACKEND_MAP.md](UI_BACKEND_MAP.md),
  прототип [design/AgentOS_Prototype.html](design/AgentOS_Prototype.html)
- План по шагам: [ROADMAP.md](../ROADMAP.md) (единственный план; 3D вынесено
  в [3D_FROZEN.md](3D_FROZEN.md) и заморожено)
- Панель и API: [PANEL.md](PANEL.md)
- Видео: [VIDEO_ASSEMBLER.md](VIDEO_ASSEMBLER.md), [VIDEO_PIPELINE.md](VIDEO_PIPELINE.md), [VIDEO_WEB.md](VIDEO_WEB.md)
- 3D: [SCENE_WEB.md](SCENE_WEB.md), последний отчёт [3D_REPORT_RUN12.md](3D_REPORT_RUN12.md)
- Исследования: [RESEARCH_AUDIT.md](RESEARCH_AUDIT.md)
- Передача между сессиями: [HANDOFF.md](HANDOFF.md)
