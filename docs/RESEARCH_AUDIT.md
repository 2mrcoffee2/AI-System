# RS-0 · Аудит для RESEARCH-1 (вкладка «Исследования»)

Машина: WIN-DVNT64R7FHB (WSL Ubuntu-24.04), x86_64. Worktree: `~/agent-os-research`, ветка `sprint-research-1`.
SHA: `886ddeeca53dd94baaaec0cb131d7fec62e77f14` (база sprint-3d-2).

## 1. Поиск и получение страниц

- `agentos/agent/web_tools.py` — `WebClient` (строки 160–262): `search()` через **Bing RSS**
  (`https://www.bing.com/search?format=rss&q=…`, единственный провайдер), `fetch()` возвращает
  `WebPage(url, markdown, fetched_at)`. Аргументы: `WebSearchArgs`, `WebFetchArgs` (pydantic).
- Защита уже есть и её переиспользуем: SSRF `_public_address` (строки 88–120, запрет localhost/`.local`/
  не-global IP), лимит размера `max_bytes=2_000_000`, таймаут `timeout_s=15`, ≤6 редиректов,
  whitelist content-type (text/html/xml/json), `_authorize` (privacy.scan + подтверждение человека,
  аудит `logs/web_audit.jsonl`). Ошибки — `WebBlocked`.
- `register_web_tools` регистрирует инструменты `web_search`/`web_fetch` для задач кода.
- `agentos/agent/docs_research.py` — `DocsResearch` (изучение доков через `WebClient` + `VectorIndex`).
- **Пробел:** нет интерфейса `SearchProvider`/`PageFetcher` (только `WebClient`). Создаём тонкие
  адаптеры `SearchProvider`/`PageFetcher` вокруг `WebClient` + `Fake*` для тестов. Провайдеры из
  прототипа (DuckDuckGo/SearxNG/Brave/Google) в проекте отсутствуют — в UI показываем только реальные.

## 2. Task Manager / очередь / Store

- `agentos/core/state.py` — `Store` (SQLite), `SCHEMA_VERSION=19`, миграции через `CREATE TABLE IF NOT EXISTS`
  + `PRAGMA user_version` + `_CHANGES`. Таблицы: `tasks`, `events`, `actions`, `checkpoints`, `steps`,
  `summaries`, `panel_jobs`, `projects`, `project_audit`, `managed_media` и др.
- Методы: `insert_task`, `task`, `transition`, `_event`, `events`, `save_step`, `save_checkpoint`,
  `save_summary`, `recover`. `events(task_id, after, limit)` — живые события панели.
- `agentos/panel/worker.py` — `PanelWorker` (один поток), `_execute` диспетчеризует по `kind`
  (`chat`/`code`/`video`/остальное → `media.run`). `PanelVideo` (`agentos/panel/panel_video.py`) — эталон
  панельной задачи: `panel_jobs` + `options` + отмена (`cancel_events`), маршруты через
  `video_routes(worker, authorize)`.
- **Решение:** исследование = панельная задача `kind="research"` через `PanelWorker.add`/`enqueue`,
  конвейер в новом `agentos/research_*.py`, восстановление через `Store.recover` (перевод
  `interrupted → queued`, как у video).

## 3. Router и роли

- `agentos/core/router.py` — `Router`: роли `fast`/`coder`/`heavy`/`small`/`embed` из `cfg.roles`.
  `Router.complete(role, msgs, schema, …)` (JSON-схема), `Router.embed`. Модели не добавляем.

## 4. Проекты и разрешения

- `agentos/projects/project.py` — `Project(name, path, mode)`, mode `confidential|open` из `.agentos-project.yaml`;
  `ProjectRegistry` (allowed_roots, `projects` таблица).
- `agentos/core/privacy.py` — `scan()` (конфиденциальные термины). `agentos/core/config.py` — `Config`
  (`cloud`, `projects.sensitive_terms`, `projects.allowed_roots`). Глобальный конфиг `config.yaml`.
- **Пробел:** независимых переключателей «интернет-поиск» / «получение страниц» в проекте сейчас нет —
  доступ к сети определяют mode проекта + подтверждение + `WebClient._authorize`. Создаём минимальный
  адаптер разрешений: старт исследования требует `project.is_open` (или подтверждения) и настраиваемого
  флага поиска; иначе понятная ошибка в стиле проекта (не обходим).

## 5. Материалы / манифесты / корзина

- `agentos/core/managed_media.py` — `ManagedMedia`: `publish()`, `manifest.json`, `ManagedMedia.name/info/
  read_file`, корзина `.agentos-trash/` (`move`/`unlink` с `trash=True`). Библиотека проекта = артефакты
  `managed_media` + файлы проекта.
- `agentos/core/memory.py` — `ProjectMemory`, `VectorIndex`, `chunk_markdown`.

## 6. События

- `Store._event(db, task_id, component, payload)`; чтение `Store.events`; API `/tasks/{id}/events`
  (`panel/routes_tasks.py`). Панель опрашивает события — живой статус исследования строим на этом.

## 7. Frontend вкладки «Исследования»

- `agentos/panel/static/workspaces.js` — `spaces.research` (строки 8, 31–35): `tabsByScreen.research` все вкладки
  («Новое исследование», «Собранные данные», «Отчёт», «История») сейчас показывают причину недоступности.
- Рендер: `drawExtra` (204–232) → `renderData(key, title, project)`. Эталон полного модуля — `video.js`
  (`renderVideoTab`, импорт в workspaces.js строка 4). Стили — `panel-v3.css`.
- **Решение:** новый `agentos/panel/static/research.js` (`renderResearchTab`), регистрация в `workspaces.js`,
  точечное добавление `research` в `renderData`/`drawExtra` (как `video`).

## 8. Тестовые утилиты

- `tests/conftest.py` — фикстура `cfg`, `make_router` (`httpx.MockTransport`, без реальной Ollama).
  Паттерн `FakeModel`/`FakeRouter` есть в `tests/telegram_mock.py` и др. Маркеры: `live`, `docker`,
  `security`; целевой запуск — `pytest -m "not live and not docker"`.

## Итог: переиспользуем / создаём

| Переиспользуем | Создаём |
|---|---|
| `WebClient` (SSRF, лимиты, аудит, privacy) | `SearchProvider`/`PageFetcher` интерфейсы + `BingSearch` + `Fake*` |
| `Store` + миграции (добавить таблицы, bump SCHEMA_VERSION) | `agentos/studios/research/research_core.py` (модель данных, пресеты) |
| `PanelWorker`/`panel_jobs`/отмена/восстановление | `agentos/studios/research/research_pipeline.py` (конвейер), `research_validate.py` (ссылки) |
| `Router` роли (без новых моделей) | `agentos/panel/research_panel.py` (маршруты API) |
| `ManagedMedia` (материалы/манифест/корзина) | `agentos/panel/static/research.js` + правки `workspaces.js` |
| События `Store.events` | `tests/test_research_*.py` |
| `config.yaml` (пресеты глубины, лимиты) | адаптер разрешений (поиск/получение страниц) |
