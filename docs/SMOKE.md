# Короткая сквозная проверка Agent-OS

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

from agentos.config import load_config
from agentos.engine import TaskService
from agentos.router import Router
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
