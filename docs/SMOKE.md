# Короткая сквозная проверка Agent-OS

Аудит 17 ноября включает отдельный тестовый ComfyUI HTTP backend.
Результат текущего дерева: `pytest -q` и `not live` — по **230 passed**,
security — **34 passed**, Docker integrations — **8 passed**. Ruff, check_state,
sandbox check и JS syntax check прошли; подробности в [SYSTEM_AUDIT.md](SYSTEM_AUDIT.md).
Тесты `tests/test_comfyui.py` проходят полный путь API панели → workflow
→ prompt ID → history → PNG → галерея → сохранение в mirror-проект, а также
отмену и отсутствие повтора при тайм-ауте отправки. Backend не генерирует
модельные изображения. Живая генерация требует отдельного согласованного
прогона по [COMFYUI.md](COMFYUI.md).

Для проверки исправлений безопасности и обычных API:

```bash
cd ~/agent-os
source .venv/bin/activate
pytest -q
pytest -q -m "not live"
pytest -q -m security
pytest -q -m docker integration_tests
ruff check .
python scripts/check_state.py
agentos sandbox check
```

Выполнять из WSL `~/agent-os` с доступными Ollama и Docker. Временные данные
удаляются после прогона; пользовательские проекты, облако и Outbox не используются.
Образ `agentos-sandbox:py` должен быть собран заранее командой
`agentos sandbox build`. Модели автоматически не скачиваются.

```bash
cd ~/agent-os
source .venv/bin/activate
agentos sandbox check
python - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory

from agentos.core.config import load_config
from agentos.agent.engine import TaskService
from agentos.core.router import Router
from agentos.tools import Snapshots, Workspace

cfg = load_config()
# Critic использует ту же установленную локальную модель последовательно.
cfg.roles["heavy"].model = cfg.roles["coder"].model
with TemporaryDirectory(prefix="agentos-smoke-") as directory:
    root = Path(directory)
    workspace = root / "project"
    service = TaskService(Router(cfg), root / "data")
    task = service.run(
        "Создай add.py с функцией add(a, b) и test_add.py с функцией "
        "test_add, проверяющей add(2, 3) == 5. После создания вызови finish(success=true).",
        criteria="Функция возвращает сумму; pytest собирает и проходит минимум один "
                 "тест; ruff check . проходит.",
        role="coder", max_steps=8, max_verify_attempts=5, timeout_s=360,
        workspace=workspace, use_memory=False, autonomy="autonomous-in-sandbox",
    )
    print("Статус:", service.store.task(task)["status"])
    snaps = Snapshots(Workspace(workspace), root / "data" / "runs" / task / "snapshots.git")
    initial = snaps._git("rev-list", "--max-parents=0", "HEAD").strip()
    print("Diff:\n", snaps.diff_since(initial))
    print("Final review:", [event["payload"] for event in service.store.events(task)
                            if event["component"] == "final_review"])
PY
```

На проверке 10 ноября 2026 года роль `coder` создала оба файла, pytest и Ruff
прошли в Docker, `final_review` записал `critic_passed=true` и `solved=true`, а
задача получила `done`. Похожие прогоны с неверным тестом завершились
`verify_failed`, а при исчерпании шагов — `budget_steps`; эти статусы не следует
переименовывать в успех. Чтобы сохранить проект для разбора, замените
`TemporaryDirectory` отдельной пустой рабочей папкой внутри WSL и укажите отдельный
`data_dir`; не используйте существующий пользовательский проект.

## Проверка панели без реальной задачи

Из WSL запустите `agentos panel` и откройте `http://127.0.0.1:8765/`.
Введите токен панели, проверьте строку backend/Ollama. Для тестовой Windows-папки
внутри разрешённого корня нажмите «Проверить доступ», создайте проект mirror и
убедитесь, что список задач пуст. Проверка маршрутов регистрации, подтверждения,
отмены, восстановления и SSE выполняется также командой
`pytest -q tests/test_panel_api.py`; она не запускает Ollama. Визуальный браузерный
прогон с живой задачей здесь пока не подтверждён.

16 ноября браузерный smoke во временной панели с тестовым исполнителем
прошёл от подключения mirror-проекта до очереди, журнала и `REPORT.md`.
XSS-строка показана текстом. При переходе в 3D и 2D старая лента очищалась,
показывались отсутствующие зависимости, после обновления страницы проект и
история восстановились. Это проверка интерфейса. Для повторения HTTP-проверок:

```bash
pytest -q tests/test_panel_api.py tests/test_panel_media.py tests/test_state.py
ruff check .
python scripts/check_state.py
agentos sandbox check
pytest -q -m docker integration_tests
```

Для живого 3D сначала проверьте `docker image inspect agentos-sandbox:3d`
и локальные роли `coder` и `heavy`. В панели поставьте небольшую сцену без фото, например
замкнутый куб 10 × 10 × 10 мм, и сравните превью с экспортом STL. Фото
проверяется отдельно при наличии `vision`. Для 2D с пустым реестром
проверьте сообщение о настройке и отсутствие задания при отправке запроса
несуществующему провайдеру. Реальная генерация требует подключённого адаптера.

Два коротких запуска с установленной ролью `fast` и временной рабочей папкой
16 ноября не создали целевой файл. Первый завершился `error` при лимите
14 с на обращение к модели. Второй завершил планирование и два модельных
шага, затем получил `budget_steps`. Успешный результат в этом прогоне не принят.
