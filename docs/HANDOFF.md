# HANDOFF

## H.1–H.6 — доводка сетки персонажа, fidelity, повтор G.1–G.3 (2026-12-03, sprint-canonical-studio-1)

H.1–H.6 почти целиком повторяла уже сделанное G.1–G.3 (тот же список
дефектов из той же сессии владельца). Проверил каждый пункт заново —
коммит только там, где код действительно менялся.

- H.1–H.3 — без изменений, уже в `04319f4`/`6a0aadd`/`57cf2bf` (раздел G.
  ниже): режим файлов vs shebang, `ruff` через `python -m`, детерминированный
  kind предметов (tree/lantern/crate/barrel) — всё уже покрыто тестами.
- H.4 (`3cc0849`) — `agentos/character_finish.py`: доводка сетки персонажа
  в `agentos-sandbox:3d-assets` (чистка мелких кусков, слияние вершин,
  нормали, дыры, ось/масштаб/децимация, один материал) плюс необязательный
  `rig_humanoid` (12 костей, авто-веса, тест деформации → `rig_quality`).
  Хост-обёртка `character_finish_tools.py` через `DockerExecutor`.
- H.5 (`d112542`) — `agentos/fidelity.py`: IoU силуэта и цветовое расстояние
  вида спереди против референсного фото → `fidelity` в `scene-report.json`;
  `fidelity_average` рядом с `vision_average` и owner в `eval_3d.py`.
  Отступление: считается на Pillow (уже зависимость), не на numpy в
  контейнере как в постановке буквально — тот же результат, без новой
  зависимости.

Проверки (чистый клон `/tmp/cc`): `ruff check .` → без замечаний; `pytest -q
-m "not live and not docker"` → **1628 passed** (было 1600 после G, +28 новых
тестов H.4/H.5); `pytest -q -m security` → **158 passed** (не изменилось);
`check_state.py` → без замечаний. `integration_tests -m docker` (включая 2
новых теста H.4) — **48 passed**.

Остаток владельцу: `character_finish` проверен только на процедурных сетках
(`tests/data/character_finish`), не на реальном выводе image-to-3D; `fidelity`
не подключён к фиксированному `evals/3d/requests.json` (его менять нельзя) и
работает только когда есть референсное фото. Push делает владелец.

## G.1–G.6 — режимы файлов, ruff в CI, тип 3D, согласие, школьный контекст (2026-12-03, sprint-canonical-studio-1)

Пять точечных дефектов владельца, каждый — отдельный коммит `G.1`…`G.5`.
- G.1 — `tests/test_file_modes.py`: режим в git-индексе против shebang для
  каждого файла; нашёл и исправил 2 реальных несоответствия (`sandbox/dotnet/
  agentos-dotnet`, `agentos-unity-check`: shebang при режиме 100644). В
  `scripts/ci_local.sh` (уже клонировал репозиторий во временный каталог)
  добавлен недостающий шаг `pytest -m security`.
- G.2 — `agentos/gates.py::fast_command` звал `ruff` по имени (PATH); заменено
  на `python -m ruff`. `tests/test_engine.py::test_repair_loop` (провал без
  PATH в прошлом HANDOFF) теперь проходит без активного `.venv`.
- G.3 — `explicit_design()` в `agentos/scene_asset.py` определяет kind
  (tree/lantern/crate/barrel) по ключевым словам до модели, ответ модели его
  не перезаписывает; воспроизведён и исправлен дефект из постановки (дуб).
  Ошибка несовпадения называет выбор модели и ожидание. Провал OpenSCAD на
  органике советует Blender/«игровой объект». `docs/SCENE_WEB.md` честно про
  шаблон tree (3 конуса, не процедурное дерево).
- G.4 — проектное согласие убрано (чекбокса не было и не нужно, решение
  владельца). `agentos/art_consent.py` удалён; обе жёсткие блокировки
  остаются fail-closed; каждая попытка генерации пишется в `project_audit`
  (`art_generation_requested`, хеш запроса).
- G.5 — `art_review.py::SYSTEM` просил модель всегда возвращать `uncertain`
  для школьного контекста без возраста, блокируя нейтральные сцены.
  `school_context_is_safe()` — детерминированный обход: без сексуальных/
  интимных/обнажённых и без youth-признаков школьная сцена разрешена, обход
  по лору/имени персонажа через `ADULT`. Сексуальный школьный контекст с
  неясным возрастом остаётся отказом.

Проверки (чистый клон `/tmp/cc`, не рабочая папка — `scripts/ci_local.sh`):
`ruff check .` → без замечаний; `pytest -q -m "not live and not docker"` →
**1600 passed**; `pytest -q -m security` → **158 passed**; `python
scripts/check_state.py` → без замечаний.

Остаток для владельца (проверить в панели):
1. Дуб/oak tree в режиме «игровой объект» — без ошибки типа Blender.
2. Генерация изображения — без чекбокса, журнал видно в `project_audit`.
3. Нейтральная школьная сцена (форма, класс, без сексуального содержания) —
   не блокируется; явно сексуальная школьная сцена без возраста — блокируется.
4. Push делает владелец.

## F5.1–F5.3 — полосы Wan I2V, сон Windows, ручная приёмка (2026-12-03, ветка sprint-canonical-studio-1)

Цель: три точечных дефицита ночной серии — полосы на градиентах Wan I2V,
отсутствие предупреждения о сне Windows, явный экран приёмки RU/EN с
выгрузкой решений.

Сделано:
- F5.1 — `docs/VIDEO_PIPELINE.md` (раздел «F5.1 · полосы (banding)»):
  4 проверяемые гипотезы (разрядность кадра Wan, VAE, цветовое пространство
  FFmpeg, отсутствие дизеринга). `scripts/video_banding_probe.py` — метрика
  ступеней яркости по кадру (ffmpeg + Pillow, без numpy). Опциональный флаг
  `export.deband` (по умолчанию `false`) в `ExportSpec`
  (`agentos/video_pipeline.py`) добавляет фильтр `gradfun=strength=1.2:radius=16`
  в `_render_args` (`agentos/video_assembler.py`) на каждый клип.
- F5.2 — предупреждения о сне не было вообще (только общая пометка про
  WSL/Windows). Добавлено явное предупреждение в блоке «Окно запуска»
  (`agentos/static/video.js:windowControls`) и раздел «Сон Windows на время
  серии» в `docs/VIDEO_WEB.md` с ручными шагами (`powercfg /query`,
  отключение сна в параметрах или `powercfg /change standby-timeout-ac 0`).
  Автоматического изменения схемы питания нет — как и требовалось.
- F5.3 — экран приёмки (прослушивание через предпросмотр MP4 с аудио,
  кнопки «Одобрен»/«Нужна новая попытка»/«Ожидает проверки») уже существовал
  (`video_series.review`, карточки задания в `video.js`); отсутствовал
  экспорт решений. Добавлен `VideoSeries.decisions()` (`agentos/video_series.py`)
  и маршрут `GET /video/batches/{id}/decisions.csv` (`agentos/panel_video.py`)
  с колонками `item,attempt,task_id,status,language,review,reviewed_at,request`;
  кнопка «Скачать решения приёмки (CSV)» на вкладке «Пакетное производство».

Изменённые файлы: `agentos/video_assembler.py`, `agentos/video_pipeline.py`,
`agentos/video_series.py`, `agentos/panel_video.py`, `agentos/static/video.js`,
`docs/VIDEO_PIPELINE.md`, `docs/VIDEO_WEB.md`, `scripts/video_banding_probe.py`
(новый), тесты `tests/test_video_assembler.py`, `tests/test_video_pipeline.py`,
`tests/test_panel_video.py`.

Проверки (WSL, `.venv` в PATH):
- `ruff check .` → без замечаний.
- `pytest -q -m "not live and not docker"` → **859 passed, 1 failed**;
  провал — `tests/test_engine.py::test_repair_loop`, воспроизводится и на
  чистом HEAD до этой сессии (`git stash` + прогон дал тот же провал), к
  видео и этой задаче не относится, не трогал.
- `pytest -q -m security` → **157 passed**.
- `python scripts/check_state.py` → без замечаний.
- Сравнение метрики полос до/после `deband` на настоящем клипе Wan I2V
  **не выполнено**: в репозитории нет такого клипа (результаты пайплайна
  вне Git, в `root`/`staging_root`). Фильтр и метрика проверены только
  модульными тестами на синтетических клипах.
- Экран приёмки и сон Windows не проверялись вживую (нужны реальная
  ComfyUI-серия и Windows): задача F5.2/F5.3 — текст предупреждения и
  выгрузка CSV, без доступа к которым владелец не может сравнить до/после.

Остаток для владельца:
1. Прогнать `scripts/video_banding_probe.py` на одном клипе с
   `deband: false` и `deband: true`, прислать числа (`до`/`после`/`diff`).
2. Проверить предупреждение о сне в интерфейсе на реальном запуске окна
   и, по желанию, решить публичную формулировку инструкции в
   `docs/VIDEO_WEB.md`.
3. Скачать CSV с решениями приёмки на реальной серии и свериться вживую.
4. Разобраться с `tests/test_engine.py::test_repair_loop` (не из этой сессии).
5. Push делает владелец.
