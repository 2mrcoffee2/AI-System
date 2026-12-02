# HANDOFF

## F4.1–F4.3 — аудит S12–S15 и диагностика оркестратора (2026-12-02, ветка sprint-canonical-studio-1)

Цель: понять, что из S12–S15 (надёжность, маршрутизация, документация, эксплуатация)
реально есть, и закрыть три приоритетных дефицита плюс известный дефект оркестратора.

F4.1 (аудит, без изменений кода): S12 частично — `is_solved`, `pass@1`/`pass^k`,
таксономия провалов, повтор (`--repeat`), уборщик зависших контейнеров есть;
нет `seed` в запросе, `soak.sh`, сторожа ресурсов, холодного старта; в наборе 25
задач вместо 50. S13 почти нет: роутер — это выбор модели по роли, а не
классификатор типов задач; нет `Pipeline`, `evals/routing.yaml`. S14 — нет вообще
(`USER_GUIDE.md`, `ARCHITECTURE.md`, `agentos doctor`, `config validate`). S15 — нет
(`backup`/`restore`, `agentos health` как команда, `--version`, `CHANGELOG.md`).

Сделано (F4.2–F4.3):
- F4.2.1 (`f935f9f`): `agentos doctor` (`agentos/doctor.py`) — Ollama, Docker,
  образ песочницы, диск, ComfyUI (если включён), пути проектов, Telegram-токен
  только по факту «задан», без значения.
- F4.2.2 (`531b4c9`): `agentos backup create|restore` (`agentos/backup.py`) —
  `state.sqlite`, `communications.sqlite`, `skills/`, `tools/generated/`,
  `config.yaml`/`config.local.yaml`; `.env` и путь-обход (`..`) отбрасываются
  явно и при создании, и при восстановлении (fail-closed).
- F4.2.3 (`1875da9`): `scripts/check_cli_docs.py` — все команды `agentos ...`
  в документации (кроме планов/аудитов: `ROADMAP.md`, `STATE.md` и т.п.) должны
  быть в `agentos --help`.
- F4.3 (`deb5394`): `execute_plan`/`_default_run_step` (`agentos/execution.py`)
  теперь читают последнее завершённое действие стадии `verify` и передают его
  сжатую диагностику (`agentos/failures.py:feedback`, ≤2000 знаков) в `recover`,
  а не только короткий код статуса (`verify_failed`). Решает дефект из прошлого
  отчёта: раньше вторая попытка исправлялась только после того, как traceback
  передали вручную.
- Пункт (4) таблицы S12–S15 («остальное по порядку») не начат — не вместилось
  в сессию; следующий кандидат по приоритету — `agentos health` как команда CLI.

Проверки (WSL, `.venv` в PATH):
- `ruff check .` → без замечаний.
- `pytest -q -m "not live and not docker"` → **855 passed** (было 833).
- `pytest -q -m security` → **157 passed**.
- `python scripts/check_state.py` → без замечаний.
- Измерение числа попыток оркестратора до/после на тестовом проекте (analytics)
  **не проверено вживую**: нужен полный прогон с реальной Ollama и Docker,
  запускает владелец (`agentos run --orchestrate ...` на двух коммитах).

Остаток для владельца:
1. Прогнать `agentos backup create` и проверить архив вручную хотя бы раз.
2. Измерить F4.3 на проекте analytics (попыток до/после) и прислать числа.
3. Push делает владелец.
