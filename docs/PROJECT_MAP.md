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

- **`agentos/`** — весь код пакета (без подпакетов, кроме `tools/`).
  Единый плоский пакет: ориентируйтесь по [MODULE_INDEX.md](MODULE_INDEX.md),
  не по дереву файлов.
  - **`agentos/tools/`** — базовые примитивы инструментов агента
    (`ToolError`, реестр, `DockerExecutor`, `Workspace`, снапшоты git).
  - **`agentos/scripts_data/`** — `.py`-файлы, которые не импортируются
    как модули: читаются как текст (`agentos/resources.py:read_script`)
    и отправляются в Docker-песочницу, где их исполняет Blender или
    отдельный интерпретатор. Сюда входят все процедурные генераторы 3D
    (`character_body.py`, `character_parts.py`, `blender_kit.py` и т.д.)
    и анализаторы печати/сетки. **Заморожено** — см. раздел «Границы».
  - **`agentos/static/`** — JS/CSS панели, без сборки (ванильный JS,
    модули через `<script type="module">`), плюс `panel.html`.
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

- `agentos panel` (`agentos/cli.py:cmd_panel` → `agentos/panel.py:create_app`)
  — локальный веб-сервер на `127.0.0.1`, единственный пользовательский
  интерфейс. Требует `AGENTOS_PANEL_TOKEN`.
- `agentos run` — выполнить одну программную задачу в Docker напрямую из
  терминала (минуя панель и очередь).
- `agentos queue add/list/run` — та же очередь задач, что видит панель.
- `agentos scene`, `agentos print`, `agentos video`, `agentos message`,
  `agentos backup`, `agentos bot` — отдельные CLI для 3D/печати/видео/
  переписки/бэкапа/Telegram-бота; у каждого есть зеркало в панели.
- Полный список подкоманд: `agentos --help`, либо `agentos/cli.py` (секция
  `add_parser`).

## Ключевые потоки данных

1. **Код-задача**: панель/CLI → `agentos/engine.py` (цикл агента) →
   `agentos/orchestrator.py`/`agentos/queue.py` → `agentos/tools/sandbox.py`
   (Docker без сети) → результат и журнал действий в SQLite.
2. **3D/печать**: запрос → `agentos/character_kit.py` или `scene_asset.py`/
   `prop_scene.py`/`print_scene.py`/`figurine.py` на хосте собирают
   спецификацию → копируют нужные файлы из `agentos/scripts_data/` в
   рабочую папку контейнера `agentos-sandbox:3d-assets` → Blender/OpenSCAD
   строит сетку и пишет `scene-report.json` → хост читает отчёт и
   проверяет валидность. Хост никогда не импортирует `bpy`.
3. **Изображения/видео**: панель → `agentos/image_providers.py`/
   `comfyui.py`/`comfy_video.py` → локальный ComfyUI по HTTP/WS
   (`comfy_ws.py`) → файлы в рабочей папке проекта, модерация в
   `art_review.py`.
4. **Исследования**: панель → `agentos/research_panel.py` (API) →
   `research_pipeline.py` (декомпозиция запроса, поиск, чтение страниц,
   анализ) → `research_core.py` (хранение шагов/источников/отчёта) →
   таблицы `research*` в SQLite.

## Где что искать

- **API панели**: `agentos/panel.py` — создаёт `FastAPI`-приложение и
  подключает роутеры: `activity.py`, `panel_media.py` (сцены/медиа/3D),
  `panel_video.py`, `research_panel.py`, `panel_history.py`,
  `panel_system.py`. Авторизация — Bearer-токен (`AGENTOS_PANEL_TOKEN`),
  проверяется в `panel.py:authorize`.
- **БД**: `agentos/state.py` — единственный модуль, создающий и мигрирующий
  схему SQLite (`SCHEMA_VERSION`, таблицы `tasks`/`events`/`projects`/
  `scene_*`/`research_*`/`video_*` и т.д.). Остальной код получает доступ
  через `Store`/`PanelWorker`, не трогает схему напрямую.
- **Интерфейс**: `agentos/panel.html` + `agentos/static/*.js` (по одному
  файлу на вкладку/область: `scene.js`, `video.js`, `system.js`,
  `project-overview.js` и т.д.) + `*.css`. Без сборки — правите файл,
  обновляете страницу.
- **Конфигурация**: `config.yaml` (в репозитории, без секретов) +
  необязательный `config.local.yaml` (не в git, переопределяет). Схема и
  загрузка — `agentos/config.py:Config`/`load_config`. Секреты — `.env`
  (не в git, агенту недоступен).
- **Тесты**: `tests/` (unit, маркеры `security`/`slow`/`live`),
  `integration_tests/` (маркер `docker`). Команды — см. ниже.
- **Документация**: `docs/` по темам by filename (`VIDEO_*`, `3D_*`,
  `PANEL.md` и т.д.); `ROADMAP.md` в корне — план; `docs/STATE.md` — факт.

## Важные зависимости и границы между модулями

- **Ollama** (хост Windows, `http://localhost:11434`) — языковые модели,
  доступ только через `agentos/router.py`.
- **Docker** — обязателен для кода агента (`sandbox/py` и др.) и для 3D/
  печати (`agentos-sandbox:3d`, `agentos-sandbox:3d-assets`). Хост не
  исполняет и не импортирует код из песочницы напрямую.
- **ComfyUI** (локальный, отдельный процесс) — изображения и видео (Wan).
- **Blender / OpenSCAD** — только внутри Docker-контейнера `3d-assets`/`3d`,
  никогда на хосте.
- **Границы**: 3D-модуль (`agentos/scripts_data/`, `character_*.py`,
  `blender_*.py`, `scene_*.py`, `*_scene.py`, `figurine*.py`, `print_*.py`,
  `part_forge.py`, `neural_3d.py`, `step1x_*.py`) — **заморожен**: не
  менять без отдельной постановки задачи, даже «заодно» с другой правкой.
  Research (`research_*.py`) — отдельная область, недавно влитая, активно
  развивается. Video (`video_*.py`, `comfy_video.py`) и Image/ComfyUI
  (`comfyui.py`, `comfy_ws.py`, `image_*.py`, `art_review.py`) — отдельные
  области; не смешивать правки между ними в одном коммите.

## Команды запуска и проверки

```sh
pip install -e ".[dev]"
pytest -q -m "not live and not docker"   # unit, без Docker и реальных моделей
pytest -q -m security                     # инварианты безопасности — не ослаблять
pytest -q integration_tests -m docker     # нужен собранный agentos-sandbox:*
ruff check .
python scripts/check_state.py             # сверка docs/STATE.md с ROADMAP.md
python scripts/build_module_index.py      # перегенерировать docs/MODULE_INDEX.md
agentos sandbox build --all               # собрать все образы песочниц
AGENTOS_PANEL_TOKEN=... agentos panel     # поднять панель на 127.0.0.1
```

## Подробные документы

- Архитектурные решения и обоснования зависимостей: [DECISIONS.md](DECISIONS.md)
- Что реально готово, с тестами и статусом «проверено вживую»: [STATE.md](STATE.md)
- Непроверенное и известные дефекты: [KNOWN_ISSUES.md](KNOWN_ISSUES.md), [SYSTEM_AUDIT.md](SYSTEM_AUDIT.md), [QUALITY_AUDIT.md](QUALITY_AUDIT.md)
- План по шагам: [ROADMAP.md](../ROADMAP.md)
- Панель и API: [PANEL.md](PANEL.md)
- Видео: [VIDEO_ASSEMBLER.md](VIDEO_ASSEMBLER.md), [VIDEO_PIPELINE.md](VIDEO_PIPELINE.md), [VIDEO_WEB.md](VIDEO_WEB.md)
- 3D: [SCENE_WEB.md](SCENE_WEB.md), последний отчёт [3D_REPORT_RUN12.md](3D_REPORT_RUN12.md)
- Исследования: [RESEARCH_AUDIT.md](RESEARCH_AUDIT.md)
- Передача между сессиями: [HANDOFF.md](HANDOFF.md)
