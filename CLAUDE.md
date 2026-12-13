# CLAUDE.md — карта проекта Agent-OS

Полные правила работы в репозитории — в [AGENTS.md](AGENTS.md); это тот же
набор правил для Claude (среда, инварианты безопасности, тесты, шаблон отчёта).
Эта карта только помогает ориентироваться.

## Что это

Локальная мультиагентная система разработки: Ollama (модели), Docker-песочница
без сети для кода агентов, ComfyUI (изображения, видео Wan), Blender/OpenSCAD
в контейнере для 3D. Один владелец, всё бесплатно и локально.

## Правила навигации

Перед тем как открывать файлы в `agentos/` напрямую или перечислять каталог
целиком — прочитать [docs/PROJECT_MAP.md](docs/PROJECT_MAP.md) (что где
лежит, точки входа, потоки данных, границы) и
[docs/MODULE_INDEX.md](docs/MODULE_INDEX.md) (одна строка на модуль: путь,
назначение, ключевые имена). Не перечислять `agentos/` целиком командой
листинга — модуль ищется по `MODULE_INDEX.md` или `grep`. Большой модуль
читать не целиком, а разделами: искать нужную функцию/класс точечно
(`grep -n`, Read с `offset`/`limit`), а не загружать весь файл.

**3D заморожен**: `agentos/scripts_data/`, `character_*.py`, `blender_*.py`,
`scene_*.py`, `*_scene.py`, `figurine*.py`, `print_*.py`, `part_forge.py`,
`neural_3d.py`, `step1x_*.py` — не менять без отдельной постановки задачи,
даже «заодно» с другой правкой. Если задача не про 3D — эти файлы не трогать.

## Где что искать

- Что строим и в каком порядке: [ROADMAP.md](ROADMAP.md) (единственный
  источник правды для плана; в `docs/` и в корне больше нет дублей). Единая
  нумерация `S<спринт>.T<задача>`, S0–S18 — исходный план, S19–S26 — то, что
  появилось в работе и в стратегии v3.
- 3D: [docs/3D_FROZEN.md](docs/3D_FROZEN.md) — заморожено, там же открытые
  дефекты и бывший спринт S9.
- Что реально готово сейчас, с тестами и статусом «проверено вживую»:
  [docs/STATE.md](docs/STATE.md).
- Непроверенное и известные дефекты: [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md),
  [docs/SYSTEM_AUDIT.md](docs/SYSTEM_AUDIT.md), [docs/QUALITY_AUDIT.md](docs/QUALITY_AUDIT.md),
  [docs/AUDIT_P4.md](docs/AUDIT_P4.md) (аудит переупаковки P1–P3 и поправки
  к записям о ней).
- Решения по зависимостям и архитектуре: [docs/DECISIONS.md](docs/DECISIONS.md).
- Video Studio: [docs/VIDEO_ASSEMBLER.md](docs/VIDEO_ASSEMBLER.md),
  [docs/VIDEO_PIPELINE.md](docs/VIDEO_PIPELINE.md), [docs/VIDEO_WEB.md](docs/VIDEO_WEB.md).
- 3D Studio: [docs/SCENE_WEB.md](docs/SCENE_WEB.md).
- Панель и API: [docs/PANEL.md](docs/PANEL.md).
- Интерфейс: [docs/UI_SPEC.md](docs/UI_SPEC.md) и
  [docs/UI_BACKEND_MAP.md](docs/UI_BACKEND_MAP.md) («элемент → компонент → API →
  пробел → приёмка» по 11 рабочим пространствам); прототип —
  [docs/design/AgentOS_Prototype.html](docs/design/AgentOS_Prototype.html).

## Основные папки

`agentos/` — пакет по подпакетам (P3): `core/` (инфраструктура), `agent/`
(цикл агента, движок, оркестратор), `studios/` (image/video/research/scene),
`panel/` (веб-панель и `panel/static/` — JS/CSS без сборки), `projects/`,
`integrations/`, `tools/`, `cli/`; `agentos/scripts_data/` — см. выше.
`sandbox/` — Dockerfile-ы песочниц (`py`, `node`, `build-tools`, `dotnet`,
`3d-assets`); `tests/` — unit/security-тесты; `integration_tests/` — тесты
с маркером `docker`; `docs/` — документация и аудиты.

## Запуск и проверка

```sh
pip install -e ".[dev]"
pytest -q -m "not live"
pytest -q -m security
ruff check .
python scripts/check_state.py
```

Ollama — на Windows, доступна по `http://localhost:11434`. Песочница —
`agentos-sandbox:py` и другие образы из `sandbox/`, собираются
`agentos sandbox build --all`.

## Правила, о которых чаще всего забывают

Один коммит — одна задача из сообщения-постановки, без смежного рефакторинга.
Правки файлов — напрямую, без `patch_*.py`/`sed` по коду. Тесты `-m security`
не ослаблять и не удалять. «Проверено вживую» ставит только владелец.
Код агентов выполняется только в Docker без сети — на хосте не запускать.
