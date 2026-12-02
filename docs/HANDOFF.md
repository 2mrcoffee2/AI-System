# HANDOFF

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
