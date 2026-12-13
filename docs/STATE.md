# Состояние Agent-OS

Актуальный цикл — 4 декабря 2026, седьмой прогон 3D-1 на ветке
`sprint-3d-1`. Базовый коммит прогона `b947b30`, журнал в
[3D_PROGRESS.md](3D_PROGRESS.md).
ComfyUI теперь имеет опциональный реальный API-адаптер basic-v1, проверенный
через тестовый HTTP-сервер. Инструкция — [COMFYUI.md](COMFYUI.md).
Полная карта потоков и дефекты — [SYSTEM_AUDIT.md](SYSTEM_AUDIT.md).
Числа в абзацах с датами ниже относятся к предыдущим прогонам и оставлены как
исторический журнал. Результаты текущего прогона — в `runs/3d-run7/verification-*.log`.

Исторический результат (замерено 2026-12-03 в чистом клоне `/tmp/cc`, не в рабочей
папке — `scripts/ci_local.sh`): `pytest -q -m "not live and not docker"` —
**1600 passed**; `pytest -q -m security` — **158 passed** (входят в 1600, не
складывать); `ruff check .` — без замечаний; `python scripts/check_state.py` —
без замечаний. Рост числа тестов относительно прежних 802 в основном даёт
новый `tests/test_file_modes.py` (719 параметров — по одному на отслеживаемый
файл репозитория), остальное — новые тесты G.3/G.5 и правки G.4. В
`integration_tests/` отмечено маркером `docker` 9
тестов — не запускались в этом цикле (Docker не поднимался агентом). Тестов с
маркером `live` в репозитории не найдено. `agentos sandbox check`, браузерный
Playwright/Edge smoke и живая генерация ComfyUI/3D/видео в этом цикле **не
подтверждены** — агент их не запускал.

Версия 2 ROADMAP, обновлено 12 ноября 2026 года. Работа ведётся в WSL `~/agent-os`. Исходный прогон после `2d42f0c`: `pytest -q` — 135 passed, 2 failed; обе тестовые предпосылки исправлены. После исправления панели и новых тестов: `pytest -q` — 167 passed; Docker-интеграции — 7 passed. `ruff check .` — 0 ошибок; `scripts/check_state.py` прошёл. `agentos sandbox check` прошёл. Временный каталог на `/mnt/d` был доступен Docker-контейнеру на запись и виден хосту; это подтверждает только проверенный bind mount, а не любой Windows-диск. Реальный сценарий с локальной моделью и Docker достиг `done` после pytest, Ruff и Critic ранее; в текущем цикле модель не запускалась. Браузерная приёмка обновлённой панели не выполнена из-за тайм-аута инструмента; API и клиентский JavaScript проверены отдельно. Подробности и границы проверки — в `docs/QUALITY_AUDIT.md` и `docs/SMOKE.md`. «Код» означает наличие реализации, **не** приёмку всей задачи; статусы отдельных строк ниже будут обновлены после проверки каждого критерия.

## Живая приёмка ключевых сценариев

Четыре сценария, которые решают, работает ли система на деле, а не только в
тестах. Ни один из них не подтверждён живым запуском: тесты используют
подставные сервисы, изолированные HTTP-серверы и фикстуры. Строки сверяет
`scripts/check_state.py`: «проверено вживую» принимается только с датой.

| Сценарий | Реализовано | Протестировано | Проверено вживую |
|---|---|---|---|
| L1 | адаптер и шаблон Wan 2.2 TI2V-5B на месте (T21.4) | tests/test_comfy_video.py — изолированный HTTP-сервер, без ComfyUI и моделей | нет: настоящий Wan не запускался, нет RTX 5060 Ti (T21.1) |
| L2 | да, ComfyUI basic-v1 и пресеты | tests/test_comfyui.py, tests/test_comfyui_pony.py — тестовый HTTP-сервер | нет: полный раунд генерации кадра агентом не проводился, граф снят с запуска владельца |
| L3 | да, маршруты /research/* и конвейер | tests/test_research_core.py, tests/test_research_pipeline.py, tests/test_research_panel.py | нет: POST /research/tasks с живыми моделями и сетью не запускался |
| L4 | нет: нужен ночной пакет до десяти заданий (T21.5) | нет | нет: гипотеза «десять попыток, восемь годных роликов» не измерялась |

| Задача | Реализовано | Протестировано | Проверено вживую |
|---|---|---|---|
| T0.1 | код | нет | нет |
| T0.2 | код | нет | нет |
| T0.3 | код | нет | нет |
| T0.4 | код | нет | нет |
| T0.5 | код | нет | нет |
| T0.6 | код | нет | нет |
| T0.7 | код | нет | нет |
| T0.8 | нет | нет | нет |
| T1.1 | код | нет | нет |
| T1.2 | код | нет | нет |
| T1.3 | код | нет | нет |
| T1.4 | код | нет | нет |
| T1.5 | код | нет | нет |
| T1.6 | код | нет | нет |
| T1.7 | код | нет | нет |
| T1.8 | код | нет | нет |
| T1.9 | код | нет | нет |
| T1.10 | код | нет | нет |
| T2.1 | код | нет | нет |
| T2.2 | код | нет | нет |
| T2.3 | код | нет | нет |
| T2.4 | код | нет | нет |
| T2.5 | нет | нет | нет |
| T3.1 | код | нет | нет |
| T3.2 | код | нет | нет |
| T3.3 | код | нет | нет |
| T3.4 | код | нет | нет |
| T3.5 | код | нет | нет |
| T3.6 | код | нет | нет |
| T3.7 | код | нет | нет |
| T3.8 | код | нет | нет |
| T4.1 | код | нет | нет |
| T4.2 | код | нет | нет |
| T4.3 | код | нет | нет |
| T4.4 | код | нет | нет |
| T4.5 | код | нет | нет |
| T4.6 | код | нет | нет |
| T4.7 | код | нет | нет |
| T5.1 | код | нет | нет |
| T5.2 | код | нет | нет |
| T5.3 | код | нет | нет |
| T5.4 | код | нет | нет |
| T5.5 | код | нет | нет |
| T5.6 | код | нет | нет |
| T6.1 | код | нет | нет |
| T6.2 | код | нет | нет |
| T6.3 | код | нет | нет |
| T6.4 | код | нет | нет |
| T7.1 | код | нет | нет |
| T7.2 | код | нет | нет |
| T7.3 | код | нет | нет |
| T7.4 | нет, опционально | нет | нет |
| T7.5 | код | нет | нет |
| T8.1 | код | нет | нет |
| T8.2 | код | нет | нет |
| T8.3 | частично | нет | нет |
| T8.4 | частично | нет | нет |
| T8.5 | код | нет | нет |
| T9.1 | код | нет | нет |
| T9.2 | код | нет | нет |
| T9.3 | код | нет | нет |
| T9.4 | нет, опционально | нет | нет |
| T10.1 | код | нет | нет |
| T10.2 | код | нет | нет |
| T10.3 | код | нет | нет |
| T10.4 | нет | нет | нет |

## Модули и хранилище

16 ноября 2026 года в панели добавлены разделы «Код», «3D», «Изображения и арт».
Схема SQLite 10 добавляет вид работы и параметры панели. Старые задачи
сохраняют историю и получают вид `code`. Браузерный smoke во временном
mirror-проекте прошёл до отчёта с тестовым исполнителем. В 3D проверено
предупреждение об отсутствующем Docker-образе, в 2D — состояние пустого
реестра. Полный pytest в WSL дал 191 passed, Ruff чист. Семь Docker-интеграций
и проверка песочницы прошли. Живой рендер и генерация 2D ожидают установленных сред.

`agentos/core/config.py`, `router.py`, `engine.py` задают настройки, Ollama и цикл агента. `agentos/tools/` содержит файловые операции, Docker без сети и git-снапшоты вне рабочей папки. `state.py` хранит задачи, действия, события, чекпоинты, шаги, сводки, рецепты и использование инструментов в SQLite. `orchestrator.py`, `planner.py`, `execution.py`, `critic.py`, `escalation.py`, `delivery.py` реализуют путь от запроса до отчёта и архива.

`memory.py`, `code_index.py`, `recipes.py` отвечают за поиск и память. `forge.py`, `tool_forge.py`, `generated_registry.py`, `tool_lifecycle.py` — за сгенерированные инструменты. `web_tools.py`, `docs_research.py`, `cloud.py` — за внешний поиск, документы и подтверждаемое облако. `panel/app.py`, `panel/worker.py` и `panel.html` — за локальную панель. `dependencies.py` — за пакеты. `scene_tools.py`, `scene_pipeline.py`, `photo_scene.py` — за 3D. `communications.py`, `drafting.py`, `outbox.py`, `connectors.py` — за контакты и сообщения в отдельной БД.

CLI сейчас содержит `run`, `run-report`, `eval`, `queue`, `skills`, `ping`, `roles`, `chat`, `bench`, `cloud`, `tools`, `tool`, `sandbox`, `panel`, `scene`, `message`. Установка: `pip install -e ".[dev]"` в `.venv` WSL. Эта команда в текущем цикле не выполнялась.

## S18. C# и Unity (ветка sprint-18, 18 ноября 2026)

| Задача S18 | Реализовано | Протестировано | Проверено вживую |
|---|---|---|---|
| T18.1 реестр стеков | код | tests/test_stacks.py | нет |
| T18.2 образ dotnet | код | tests/test_dotnet_image.py, integration_tests/test_dotnet_image.py | 2026-11-18: sandbox build, sandbox check --all |
| T18.3 стек csharp | код | tests/test_csharp_stack.py, integration_tests/test_csharp_e2e.py | 2026-11-18: подставная модель + настоящий dotnet |
| T18.4 стек unity | код | tests/test_unity_stack.py, integration_tests/test_unity_compile.py | заглушки: 2026-11-18; каталог Unity: нет |
| T18.5 правила Unity | код | tests/test_unity_rules.py | нет |
| T18.6 mirror Unity | код | tests/test_unity_sync.py | нет |
| T18.7 панель и CLI | код | tests/test_panel_csharp_unity.py, tests/e2e/panel_smoke.cjs | нет |
| T18.8 evals и docs | код | tests/test_evals_csharp_unity.py, integration_tests/test_evals_csharp_unity.py | dry-run и validate: 2026-11-18; прогон с моделью: нет |

Ручная проверка человеком (Definition of Done S18), отметьте дату и итог:

- [ ] C#-библиотека по описанию из панели с зелёными тестами (живая модель).
- [ ] Unity-скрипт по описанию компилируется против `unity.managed_path`
      (строка «Источник ссылок: каталог Unity …» в журнале).
- [ ] Перенос в Unity-проект Windows через «Применить»; `.meta` не тронуты.
- [ ] Проект открыт в Unity без ошибок в Console; EditMode-тесты в Test Runner.
- [ ] Поведение в игре проверено вручную (Agent-OS его не проверяет).

## S17 (доведение) и S19 (ветка sprint-19, 18–19 ноября 2026)

«Проверено вживую» — дата и что именно. «агент» — запущено агентом на ноутбуке
владельца (реальные Ollama, Docker, GPU), «человек» — ждёт владельца по
`scripts/live_checklist.md`. Числа «до/после» — [PERF.md](PERF.md).

| Задача | Реализовано | Протестировано | Проверено вживую |
|---|---|---|---|
| T17.1 workflow sdxl-pony-v1, пресеты | да, 55ab643 | tests/test_comfyui_pony.py | граф снят с запуска владельца (180.1 с); кадр агентом не генерировался — человек |
| T17.2 лимит PNG 16 МБ из конфига | да, 19e49e4 | tests/test_image_limits.py | нет — человек |
| T17.3 GPU-блокировка, выгрузка Ollama, /free | да, 71827ab | tests/test_gpu_lock.py | выгрузка keep_alive 0: агент 2026-11-18 (`agentos profile`); очередь Ollama↔ComfyUI — человек |
| T17.4 серии, seed, прогресс, отмена | да, 1e27a22 | tests/test_image_series.py | WebSocket ComfyUI: агент 2026-11-18 (событие status); серия из 4 кадров — человек |
| T17.5 COMFYUI.md для GTX 1660 Ti | да, dd1478e | tests/test_docs_comfyui.py | нет — человек |
| T17.6 «Система» и готовность 3D | да (Панель 2.0) | tests/test_panel_static.py | /system/status: агент 2026-11-18 (всё ok, кроме каталога Unity) |
| T17.7 Панель 2.0 | да (Панель 2.0) | tests/e2e/panel_smoke.cjs, tests/test_panel_static.py | смоук в Edge на подставном API: агент 2026-11-19; сверка с макетом — человек |
| T17.8 галерея и сохранение | да (Панель 2.0) | tests/test_panel_media.py, tests/test_comfyui.py | нет — человек |
| S17 подтверждение проекта и жёсткие блокировки | да, 2e4792c | tests/test_art_consent.py (security) | нет — человек |
| T19.0 auto для node и build-tools | да, 1c34b72 | tests/test_verify_detect.py, integration_tests/test_verify_detect.py | Docker: агент 2026-11-18 |
| T19.1 agentos profile, базовая линия | да, 9f01d1b, 3d542aa | tests/test_perf.py | агент 2026-11-18: Ollama 5 ролей, nvidia-smi, Docker, SQLite, ComfyUI |
| T19.2 планирование моделей | да, db805ae | tests/test_scheduling.py | нет (симуляция очереди) — человек |
| T19.3 экономия контекста | да, 4fd0148 | tests/test_context_economy.py | нет (подставная модель) — человек |
| T19.4 тёплый контейнер, кэш колёс | да, 32eea98 | tests/test_warm_container.py, integration_tests/test_warm_container.py | Docker: агент 2026-11-19 (серия из 10 команд) |
| T19.5 ступени проверки | да, 1f0348c | tests/test_gates.py, integration_tests/test_gates.py | Docker: агент 2026-11-19 (быстрая ступень и точечные тесты в песочнице) |
| T19.6 индексы, SSE, ETag/gzip | да, cccba35 | tests/test_db_panel_perf.py | замеры в процессе: агент 2026-11-19; панель в браузере с backend — человек |
| T19.7 скорость тестов и CI | да, 2e47392 | tests/test_ci_config.py | локально: агент 2026-11-19 (`scripts/time_tests.sh`); время задачи в GitHub Actions — человек |
| T19.8 метрики, agentos stats | да, d210fb7 | tests/test_task_stats.py, tests/e2e/panel_smoke.cjs | `agentos stats` на базе владельца: агент 2026-11-19 |
| T19.9 цикл исправления, таксономия | да, 7b23064 | tests/test_fix_loop.py | логи записаны в песочнице: агент 2026-11-19; задача с живой моделью — человек |
| T19.10 пресеты, история, экспорт | да, b187c97 | tests/test_image_library.py, tests/e2e/panel_smoke.cjs | нет — человек |
| T19.11 3D: отверстия, стенки, нормали | да, 0dcfe42 | tests/test_mesh_checks.py, integration_tests/test_mesh_checks.py | agentos-sandbox:3d на эталонных сетках: агент 2026-11-19; сцена от модели — человек |
| T19.12 Tool-Forge: версии и проверка | да, c799ff8 | tests/test_tool_versions.py, tests/test_forge.py | 6 инструментов проверены в Docker: агент 2026-11-19 |
| T19.13 Telegram на подставном API | да, 544e839 | tests/test_telegram_mock_api.py (security) | нет (подставной API) — человек с настоящим ботом |
| T19.14 подтверждения | да, 252aa89 (до S19) | tests/test_panel_api.py, tests/test_conversations.py, tests/test_engine.py | нет — человек |

## S20. Прозрачность очереди и управление проектами

| Задача | Реализовано | Протестировано | Проверено вживую |
| --- | --- | --- | --- |
| T20.1 Ресурсы при подтверждении | Да | tests/test_s20_queue.py, tests/test_gpu_lock.py | Владелец |
| T20.2 Центр активности | Да | tests/test_s20_queue.py, браузерный смоук | Владелец |
| T20.3 Управление проектами | Да | tests/test_project_admin.py, браузерный смоук | Владелец |
| T20.4 Изоляция черновиков | Проверена реализация H.4 | tests/test_project_ui_state.py, tests/e2e/project_drafts.cjs, браузерный смоук | Владелец |
| T20.5 Обзор проекта | Да | tests/test_project_admin.py, браузерный смоук | Владелец |
| T20.6 Состояния и время кадра | Да | tests/test_task_view_s20.py, браузерный смоук | Владелец |
| T20.7 Решения владельца | Да | tests/test_s20_pony.py, tests/test_s20_art_review.py, tests/test_scheduling.py, tests/test_tool_forge.py, tests/test_mesh_checks.py | Владелец |
| T20.8 Документация и приёмка | Да | check_state.py и проверки чистого клона | GitHub после пуша владельца |
| T20.9 Автоответы в Telegram | Да, по умолчанию выключены | tests/test_telegram_auto_owner.py с MockTransport | Владелец |
| T20.10 Автозапуск кадра | Да, по умолчанию выключен | браузерный смоук и тесты API изображений | Владелец |

## VIDEO. Вертикальные ролики (ветки sprint-video-1 и sprint-video-pipeline-1, 27 ноября 2026)

Контракты: [VIDEO_ASSEMBLER.md](VIDEO_ASSEMBLER.md), [VIDEO_PIPELINE.md](VIDEO_PIPELINE.md).
«Проверено вживую» — дата и что именно запускалось на ноутбуке `2mrcoffee0`
(GTX 1660 Ti 6 ГБ). Целевого ПК с RTX 5060 Ti 16 ГБ у агента не было.

| Задача | Реализовано | Протестировано | Проверено вживую |
|---|---|---|---|
| VIDEO-1 CPU-сборка 1080×1920 | да, `5bdcc41` | tests/test_video_assembler.py (подставной subprocess, security) | 2026-11-27, агент: настоящий FFmpeg 6.1.1, два сценария длительности, кириллический SRT, отказ, таймаут и отмена |
| VIDEO-2 первый ролик из клипов Wan | нет: нужен вывод Wan | — | нет. Цепочка Kokoro → faster-whisper → сборщик пройдена 2026-11-27 на синтетических клипах, настоящими клипами не подтверждена |
| VIDEO-3-PREP пакет до трёх заданий | да, `ef24fc8` | tests/test_video_pipeline.py, tests/test_comfy_video.py (изолированный HTTP-сервер, без ComfyUI и моделей) | 2026-11-27, агент: сквозной прогон трёх заданий на фикстурах, 2 готово + 1 намеренно ошибочное, `--continue` переиспользует подтверждённые результаты |
| VIDEO-3-PREP контракт видео-выхода ComfyUI | да, `ef24fc8` | tests/test_comfy_video.py | нет: настоящий Wan не запускался |
| VIDEO-WEB-UI-1 интерфейс Video Studio | да, ветка `sprint-video-web-ui-1` | tests/test_panel_video_ui.py; смоук tests/e2e/video_smoke.cjs на подставном tests/e2e/video_stub.py | 2026-11-27, агент: настоящий Edge на подставном backend — запуск, этапы, предпросмотр, перемотка, скачивание, F5, отмена, пакет из трёх заданий с одним отказом, смена проекта, телефон. С настоящим backend не запускался: маршрутов `/video/*` в основной ветке ещё нет |
| BENCH-1 замеры Wan 2.2 TI2V-5B | нет | — | нет: заблокирован отсутствием RTX 5060 Ti. Веса (`wan2.2_ti2v_5B_fp16`, `umt5_xxl_fp8_e4m3fn_scaled`, `wan2.2_vae`), локальный шаблон `video_wan2_2_5B_ti2v.json` и ComfyUI 0.45.0 на месте |

Что живой прогон 2026-11-27 выяснил помимо кода:

- Коммит `5bdcc41` ветки `sprint-video-1` есть только в мосте
  `D:\AI_Agent_System\bridge\agent-os.git`; на `origin` его нет. Для работы на
  другой машине коммит нужно перенести.
- PyAV в `D:\aipipe\venv` несовместим с `faster_whisper.audio.decode_audio`
  (`av.open()` без `metadata_errors`). Обход: моно-WAV 16 кГц готовит FFmpeg на
  стороне пайплайна. Совместимость на стационарном ПК не проверялась.
- Интерпретатор Windows не читает каталоги WSL, печатает предупреждения в stdout
  и декодирует stdin по кодировке системы. Всё три закрыто в `ef24fc8`.

Ручная проверка человеком (Definition of Done VIDEO), отметьте дату и итог:

- [ ] Звук и синхронизация готового MP4 проверены на слух в плеере.
- [ ] BENCH-1: базовый прогон, два повтора и вертикальный прогон на RTX 5060 Ti.
- [ ] VIDEO-2: ролик собран из настоящих клипов Wan, а не из заглушек.
- [ ] Пакет из трёх заданий прошёл с `source: wan` на целевом ПК.

## 3D-STUDIO-CHAR. Персонажи Blender и монтажная плата (ветка sprint-canonical-studio-1, 30 ноября 2026)

Коммит `347ed83`. Новые модули: `agentos/scripts_data/blender_asset.py`, `agentos/studios/scene/scene_asset.py`,
статика `scene-source.js`, `scene-templates.js`, `scene.js`, библиотека
`vendor/buffer-geometry-utils.js`. Цель — персонажи и игровые ассеты через Blender
плюс общая монтажная плата (`plate`) для сцены.

| Задача | Реализовано | Протестировано | Проверено вживую |
|---|---|---|---|
| Персонажи Blender (поза/тело независимы) | да, `347ed83` | tests/test_canonical_features.py::test_fox_pose_and_body_are_independent | не подтверждено |
| Спецификация сцены и монтажная плата, запрет коллизий | да, `347ed83` | tests/test_scene_asset.py (`test_spec_requires_all_geometry_values_and_plate_rejects_collision`, `test_auto_respects_print_character_and_explicit_engine`) | не подтверждено |
| Повторная интерпретация референса с явным бюджетом | да, `347ed83` | tests/test_scene_asset.py::test_reference_interpretation_retries_once_with_explicit_budget | не подтверждено |

## CODING-SPRINT. Версии 3D-моделей и изолированные кодинг-спринты (ветка sprint-canonical-studio-1, 30 ноября 2026)

Коммит `ede8406`. Новый модуль `agentos/agent/coding_sprint.py` (393 строки) подключён
в `agentos/panel/worker.py` (`coding_sprint.source_snapshot`, `coding_sprint.run`);
новый `agentos/studios/scene/model_versions.py` — версионирование экспортированных 3D-моделей.

| Задача | Реализовано | Протестировано | Проверено вживую |
|---|---|---|---|
| Версионирование 3D-моделей при повторном экспорте | да, `ede8406` | tests/test_canonical_features.py::test_concurrent_version_numbers_and_casefold_collision | не подтверждено |
| Изолированный кодинг-спринт: группировка по модулю, карта зависимостей | да, `ede8406` | tests/test_canonical_features.py::test_planning_groups_same_module_and_maps_dependencies | не подтверждено |
| Ремонт ограничен запланированными файлами | да, `ede8406` | tests/test_canonical_features.py::test_integration_repair_is_scoped_to_planned_files | не подтверждено |
| Снапшот источника и запуск спринта из панели | код, `ede8406` (`panel/worker.py` вызывает `coding_sprint.source_snapshot`/`.run`) | tests/test_panel_media.py (упоминает `coding_sprint`) | не подтверждено |

Эти два раздела — внеплановая работа без строк в `ROADMAP.md`; раздел
«3D Studio (игровые ассеты)» и «Оркестратор разработки» добавлены туда (F1.3).
Отдельного отчёта в `docs/` для этих коммитов не найдено на момент замера.

## G. Пять точечных дефектов CI, 3D и согласия (ветка sprint-canonical-studio-1, 3 декабря 2026)

Внеплановая работа без строк в `ROADMAP.md` — исправление дефектов, найденных
владельцем. Подробный отчёт сессии — [HANDOFF.md](HANDOFF.md).

| Задача | Реализовано | Протестировано | Проверено вживую |
|---|---|---|---|
| G.1 тест режимов файлов (shebang/EXE001/EXE002) | да, `04319f4` | tests/test_file_modes.py (нашёл и исправил 2 реальных несоответствия) | не подтверждено |
| G.2 быстрая проверка вызывает `python -m ruff`, не `ruff` по PATH | да, `6a0aadd` | tests/test_engine.py::test_repair_loop (воспроизведён провал без PATH, подтверждён фикс) | не подтверждено |
| G.3 детерминированный kind для игровых предметов (дерево/фонарь/ящик/бочка) | да, `57cf2bf` | tests/test_scene_asset.py (воспроизведён дефект оригинального запроса о дубе, подтверждён фикс; персонаж по CHARACTERS не затронут) | нет — нужна проверка в панели (дуб без ошибки типа) |
| G.4 убрано проектное согласие на генерацию | да, `e0a68f2` | tests/test_art_consent.py, tests/test_consent_ui.py, tests/test_image_consent_checkbox.py (генерация без блокировки + журнал `art_generation_requested`) | нет — нужна проверка в панели (генерация без чекбокса) |
| G.5 школьный контекст без возраста не блокирует нейтральные сцены | да, `df08a57` | tests/test_s20_art_review.py (воспроизведён провал нейтральной сцены до фикса; сексуальный школьный контекст остаётся отказом) | нет — нужна проверка в панели (нейтральная школьная сцена) |

`pytest -q -m "not live and not docker"` → 1600 passed; `pytest -q -m security`
→ 158 passed (было 157 до G.1–G.5: +1 новый тест G.3, -1 снятый тест точного
текста согласия G.4, +1 тест G.5 — итог +1); `ruff check .` → без замечаний.
Всё измерено в чистом клоне (`rm -rf /tmp/cc && git clone . /tmp/cc && ...`),
не в рабочей папке, как требовала постановка задачи.

## H. Доводка сетки персонажа, fidelity, повтор G.1–G.3 (ветка sprint-canonical-studio-1, 3 декабря 2026)

H.1–H.6 почти целиком повторяла постановку G.1–G.3 (та же сессия владельца).
Подробный отчёт — [HANDOFF.md](HANDOFF.md).

| Задача | Реализовано | Протестировано | Проверено вживую |
|---|---|---|---|
| H.1 режимы файлов | да, уже `04319f4` (G.1) — без изменений | tests/test_file_modes.py | не подтверждено |
| H.2 `test_repair_loop` без PATH | да, уже `6a0aadd` (G.2) — без изменений | tests/test_engine.py::test_repair_loop, проверено без `.venv` в PATH | не подтверждено |
| H.3 детерминированный kind предметов | да, уже `57cf2bf` (G.3) — без изменений | tests/test_scene_asset.py | нет — см. G.3 |
| H.4 доводка сетки персонажа | да, `3cc0849` | tests/test_character_finish_tools.py (без Docker, записанные отчёты), integration_tests/test_character_finish.py (`@pytest.mark.docker`, 2 теста, прошли) | нет — только процедурные сетки, не реальный вывод image-to-3D |
| H.5 метрика fidelity (IoU силуэта, цвет) | да, `d112542` | tests/test_fidelity.py (синтетические силуэты), интеграция в tests/test_scene_asset.py, tests/test_eval_3d.py | нет — fidelity не подключён к фиксированному набору evals/3d, нужна проверка на реальном фото-референсе |
| H.6 HANDOFF/STATE | да, этот коммит | `scripts/check_state.py` | — |

`pytest -q -m "not live and not docker"` → 1628 passed (было 1600 после G,
+28 — tests/test_character_finish_tools.py, tests/test_fidelity.py и
добавленные случаи в test_scene_asset.py/test_eval_3d.py); `pytest -q -m
security` → 158 passed (не изменилось); `ruff check .` → без замечаний;
`python scripts/check_state.py` → без замечаний. `integration_tests -m
docker` (48 тестов, включая новые 2 для H.4) прогнаны в рабочей папке — все
прошли. Всё остальное измерено в чистом клоне `/tmp/cc`.

## 3D-1 · первый прогон конструктора (4 декабря 2026)

| Задача | Реализовано | Протестировано | Вживую |
|---|---|---|---|
| R1.1. Коммерческий профиль и аудит | да | tests/test_licenses.py, CLI на локальном реестре | нет |
| R1.2. Покрытие признаков | да | tests/test_scene_coverage.py, tests/test_scene_asset.py | нет |
| R1.3. CharacterSheet v2 | да | tests/test_character_sheet.py | нет |
| R1.4. Тело и скелет | да | integration_tests/test_character_body.py | нет |
| R1.5. Библиотека частей | да | integration_tests/test_character_parts.py | нет |
| R1.6. Сборка и маршрут | да | tests/test_character_kit.py, tests/test_panel_character_kit.py, integration_tests/test_character_kit.py | нет |
| R1.7. Набор и оценка | да | tests/test_eval_3d_kit.py, запуск и измерения в 3D_REPORT_RUN1.md | нет |
| R1.8. Закрытие прогона | да | scripts/check_state.py и журнал чистого клона | нет |

## 3D-1 · игровые предметы и печать, 4 декабря 2026

| Задача | Реализовано | Протестировано | Вживую |
|---|---|---|---|
| R2.1. Игровые предметы и экспорт | да | tests/test_prop_scene.py, integration_tests/test_prop_scene.py | нет |
| R2.2. Шаблоны OpenSCAD | да | tests/test_print_templates.py, integration_tests/test_print_templates.py | нет |
| R2.3. Анализатор и 3MF | да | tests/test_print_scene.py, integration_tests/test_print_scene.py | нет |
| R2.4. Печатная фигурка | частично | tests/test_figurine.py, integration_tests/test_figurine.py; полый mid-poly отклонён | нет |
| R2.5. Оценка и закрытие | да | tests/test_eval_3d_run2.py, 20 сборок, журнал чистого клона | нет |

## 3D-1 · интерфейс и нейро-путь, 4 декабря 2026

| Задача | Реализовано | Протестировано | Вживую |
|---|---|---|---|
| R3.1. 3D Studio | да | API, результаты Edge в 3D_PROGRESS.md | нет |
| R3.2. Контракт Image → 3D | да | подставной провайдер, результаты Docker в 3D_PROGRESS.md | нет |
| R3.3. Документация и ручная приёмка | да | ссылки, 10 шагов, check_state | нет |
| R3.4. Закрытие | да | журналы проверок в runs/3d-run3 | нет |

Инструкция и ручной сценарий — [USER_3D.md](USER_3D.md) и
[3D_ACCEPTANCE.md](3D_ACCEPTANCE.md). Подготовленные для владельца вопросы
по лицензиям — в [LICENSE_AUDIT.md](LICENSE_AUDIT.md).

Чистый клон с кодом `ba90789` прошёл Ruff и check_state. Обычный набор —
1754 теста, security — 158, Docker — 69. В Edge пройдены сценарии
вариантов, оценки после F5, печатной детали, галереи и корзины на четырёх
размерах экрана.

## 3D-1 · Step1X-3D и UniRig, 4 декабря 2026

| Задача | Реализовано | Протестировано | Вживую |
|---|---|---|---|
| R4.0. Предпроверка | да | среда, локальные хеши и проба Docker GPU | нет |
| R4.1. Коммерческий аудит | да | источники и реестр, все четыре этапа красные | нет |
| R4.2. Окружение геометрии | заблокировано | проверены условия допуска и наличие файлов | нет |
| R4.3. Референсы | да | 3 фронтальных PNG из Blender Docker | нет |
| R4.4. Нейрозамер | заблокировано | записаны причины, подготовлен протокол | нет |
| R4.5. Провайдер | да | тесты допуска и подставного запуска | нет |
| R4.6. Закрытие | да | журналы заключительных проверок в runs/3d-run4 | нет |

Инвентарь, аудит и протокол — [NEURAL_ENV.md](NEURAL_ENV.md),
[NEURAL_LICENSE_GATE.md](NEURAL_LICENSE_GATE.md) и
[RESULTS_STEP1X.md](RESULTS_STEP1X.md). Команды владельца —
[OWNER_STEPS.md](OWNER_STEPS.md).

На коде `f6fecf5` в чистом клоне прошли Ruff, 1775 обычных тестов,
158 тестов security, check_state и 69 Docker-тестов. Единственный
live-тест Step1X исключён из обычного прогона. Вызов
`GET /scene/neural/status` с авторизацией подтвердил `license_required`.

## 3D-1 · цвет, кандидаты и профили приёмки

| Задача | Реализовано | Протестировано | Вживую |
|---|---|---|---|
| R5.1 · UniRig | заблокировано | аудит и статическая карта проектных костей | нет |
| R5.2 · цвет | да | Blender Docker, экспорт COLOR_0 и достроение | нет |
| R5.3 · кандидаты | да | API очереди, ранжирование и версии на подставном провайдере | нет |
| R5.4 · профили | да | конфигурация, Docker-анализ и экспорт конструктора | нет |
| R5.5 · полость | да | регрессия mid-poly друида, STL и 3MF в Docker | нет |
| R5.6 · документация | да | check_state и журналы чистого клона | нет |

На коде `5b3a699` чистый клон прошёл Ruff, 1782 обычных теста,
158 тестов security, check_state и 72 Docker-теста. Live-тест
Step1X исключён штатным фильтром.

## 3D-1 · коммерческий скрининг и лицензии результатов

| Задача | Реализовано | Протестировано | Вживую |
|---|---|---|---|
| R6.1 | скрининг кода, весов и зависимостей | Git, HF API, PyPI API, реестр | нет |
| R6.2 | конструктор и ограниченный личный путь | сверка с вердиктами аудита | нет |
| R6.3 | личная маркировка и блокировка продажи | манифест, авторизованный API, подставной провайдер | нет |
| R6.4 | документация и закрытие | журналы чистого клона | нет |

Актуальные кандидаты и пробелы проверки — [NEURAL_SCREENING.md](NEURAL_SCREENING.md).

На коде `354be81` в чистом клоне прошли Ruff, 1788 обычных тестов,
158 тестов security, check_state и 72 Docker-теста. Live Step1X
исключён штатным фильтром.

## 3D-1 · седьмой прогон

| Задача | Реализовано | Протестировано | Вживую |
|---|---|---|---|
| R7.1 | базовая линия | 10 персонажей и 10 предметов, два контактных листа | нет |
| R7.2 | пресеты гуманоида, лицо, пальцы, анатомические части | метрики базового тела в Docker, распознавание ru | нет |
| R7.3 | кузница и ручной допуск кандидата | подставной запуск API, AST, геометрия и рендер в Docker, API подтверждения | нет |
| R7.4 | четыре пресета четвероногого | связность, риг, сгиб, экспорт и импорт GLB в Docker | нет |
| R7.5 | доля тонких зон и ремонт в пределах разрешения | эталонная пластина и измерение полого друида | нет |
| R7.6 | сравнительный отчёт | повторная сборка и журналы чистого клона | нет |

Метрики, результаты критика и открытые пункты ручной приёмки — в
[3D_REPORT_RUN7.md](3D_REPORT_RUN7.md).

Код `554e723` проверен в свежем клоне. Ruff без замечаний, 1 804 обычных
теста, 158 security-тестов, check_state.py и 84 Docker-теста прошли.
