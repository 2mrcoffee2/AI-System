# Agent-OS

[![CI](https://github.com/2mrcoffee2/AI-System/actions/workflows/ci.yml/badge.svg)](https://github.com/2mrcoffee2/AI-System/actions/workflows/ci.yml)

Что в этом пакете:

| Файл | Зачем |
|---|---|
| `config.yaml` | роли моделей, окно контекста у каждой, настройки облака |
| `agentos/router.py` | вызов моделей по роли, JSON по схеме с повтором, защита от тихого обрезания контекста |
| `agentos/cloud.py`, `privacy.py`, `project.py` | облако только для проектов `open`, проверка текста, ваше подтверждение, журнал |
| `agentos/cli.py` | команды `ping`, `roles`, `chat`, `bench`, `cloud` |
| `agentos/tools/` | инструменты агента: файлы, правка, поиск, карта репозитория, команды в песочнице, git-снапшоты |
| `sandbox/Dockerfile` | образ песочницы (Python, pytest, ruff, mypy, git; сеть выключена) |
| `tests/` | тесты без реальных моделей и без Docker |

## Установка в WSL (Ubuntu)

CI и полный набор тестов используют Ubuntu/WSL с Python 3.12. Дескрипторные
проверки синхронизации требуют Linux. Windows используется как клиент браузера
и хост Ollama. Режим `sandbox.mode: local`
использует Bash в Linux и `cmd.exe` в Windows; это отладочный режим без изоляции.
Docker-песочница запускает Linux-контейнер с отключённой сетью и непривилегированным
пользователем: UID/GID хоста в Linux, `1000:1000` в Windows.

Работайте только в `~/agent-os` на ext4; не копируйте проект через диск Windows, иначе обычные файлы могут получить бит исполнения.

Рабочая копия должна находиться в WSL `~/agent-os`. Обмен изменениями с GitHub выполняйте через `git push` и `git pull`; не копируйте исходники вручную через Windows-диск.

Панель и подключение папки Windows через разрешённый корень описаны в
[`docs/PANEL.md`](docs/PANEL.md). Начните с режима mirror; direct использует
Windows mount через WSL и требует отдельной проверки доступа Docker.

После установки откройте панель из WSL:

```bash
cd ~/agent-os
source .venv/bin/activate
pip install -e ".[dev]"
agentos panel
```

При обычном запуске соседний `config.local.yaml` дополняет `config.yaml`.
Вложенные словари объединяются, списки и отдельные значения заменяются.
С `--config` или `AGENTOS_CONFIG` используется явно выбранный файл целиком.

В браузере откройте `http://127.0.0.1:8765/`. В разделе **Код** подключаются
проекты и запускаются проверки. Раздел **3D** использует локальные Docker
и Ollama, показывает PNG и даёт скачать STL. В разделе **Изображения и арт**
генерация доступна после подключения локального ComfyUI через конфиг.
Для живой проверки откройте «Изображения», подтвердите условие для проекта,
выберите checkpoint и укажите описание по-русски. Нажмите «Составить запрос»,
проверьте положительный и негативный запросы, выберите один кадр и нажмите
«Сгенерировать серию». Дождитесь кадра в галерее и проверьте экспорт параметров.
Переключитесь на другой проект и обратно, чтобы проверить черновики форм.
По умолчанию провайдер выключен; настройка — [docs/COMFYUI.md](docs/COMFYUI.md).

В Ubuntu:

```bash
sudo apt install -y python3-venv python3-pip
git clone git@github.com:2mrcoffee2/AI-System.git ~/agent-os
cd ~/agent-os
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
pytest -q
```

Все тесты должны пройти. Если что-то упало, пришлите вывод `pytest -q` целиком.

Для архива только закоммиченного кода выполните `bash scripts/make_snapshot.sh`. По умолчанию файл создаётся в `D:\AI_Agent_System\agent-os-snapshot.zip`; `.env`, `.venv` и кэши в него не попадают, поскольку не отслеживаются git.

После отдельного согласия на проверки: `bash scripts/live_acceptance.sh --dry-run` показывает сценарии без запуска моделей; `bash scripts/overnight_baseline.sh --dry-run` показывает ночной план. Без `--dry-run` первый скрипт проводит живую приёмку, второй измеряет длинный вход и evals для трёх ролей и записывает вывод в `docs/BASELINE.md`. Для проверки Outbox задайте `AGENTOS_DRAFT_ID` существующего черновика; `message send` в этом сценарии работает только в `dry-run`.

## Первые команды (Ollama должна быть запущена в Windows)

```bash
agentos ping          # связь с Ollama
agentos roles         # какие модели из конфига установлены
agentos bench small   # быстрый замер одной роли
agentos bench         # замер всех ролей: скорость и доля GPU/CPU
agentos chat fast "Напиши функцию дедупликации списка с сохранением порядка"
```

`agentos bench` показывает строку вида `размещение: GPU 61% / CPU 39%, окно 8192`. Это главный
инструмент подбора `num_ctx`: увеличивайте окно в `config.yaml`, пока модель не начнёт сильно
уходить на процессор или не кончится память.

## Профилирование и статистика

```bash
agentos profile --dry-run --no-write         # проверить сбор без Ollama, Docker и ComfyUI
agentos profile                               # все роли, Docker, SQLite, SSE, панель, ComfyUI
agentos profile --roles fast,small --docker-runs 5 --output /tmp/perf.md   # быстрее, отчёт в другой файл
python scripts/profile.py                     # то же без установленной команды agentos
agentos stats                                 # завершённые задачи: исходы, стадии, роли, токены, повторы
agentos stats --project ID --json --tasks     # по проекту, JSON со сводкой каждой задачи
scripts/time_tests.sh cccba35                 # время тестов «до» (коммит) и «после» (рабочее дерево)
```

`agentos profile` без `--output` перезаписывает `docs/PERF_BASELINE.md`, а числа сохраняет в
таблицу `metrics` базы `~/.local/share/agentos/state.sqlite`. Холодный замер выгружает модели
Ollama (`keep_alive 0`): не запускайте его во время рабочей задачи. Строки «измерить человеку»
означают, что сервис был недоступен, — команда для повтора в примечании. Итог S19 «до/после» —
[docs/PERF.md](docs/PERF.md). В панели та же статистика — карточка «Статистика» в разделе «Система».
Ручная живая проверка — [scripts/live_checklist.md](scripts/live_checklist.md).

## Облако (по умолчанию закрыто)

1. Для личного включения скопируйте `config.yaml` в исключённый из Git `config.local.yaml`,
   задайте там `cloud.enabled: true` и установите `AGENTOS_CONFIG` в путь к этому файлу.
   Ключ храните только в `.env` (`GEMINI_API_KEY=...`). Поставляемый `config.yaml`
   оставляйте с `cloud.enabled: false`.
2. В папке проекта файл `.agentos-project.yaml` с `mode: open`. Без него проект `confidential`.
3. Названия проектов и кодовые имена впишите в `projects.sensitive_terms`: запрос с ними не уйдёт никогда.
4. `agentos cloud --project ~/my-open-project "Напиши функцию ..."` покажет точный текст и спросит `[y/N]`.

Журнал: `logs/cloud_audit.jsonl` (хеш запроса, время, результат; сам текст не пишется).

## Этап 2: Docker и песочница (один раз)

```bash
sudo apt install -y docker.io
sudo usermod -aG docker $USER
sudo systemctl enable --now docker     # если systemd в WSL выключен: sudo service docker start
```

Закройте Ubuntu, в PowerShell выполните `wsl --shutdown`, откройте Ubuntu снова и проверьте:

```bash
docker run --rm hello-world
cd ~/agent-os && source .venv/bin/activate
pip install -e ".[dev]"      # на случай обновлений зависимостей
pytest -q                     # теперь тестов больше
agentos sandbox build         # собирает образ (нужен интернет, первый раз несколько минут)
agentos sandbox check         # проверка: инструменты есть, сеть в контейнере закрыта
```

## Ручная проверка инструментов

```bash
agentos tools                                    # список инструментов
agentos tool write_file --args '{"path": "hello.py", "content": "print(\"привет\")\n"}'
agentos tool run_command --args '{"cmd": "python hello.py"}'
agentos tool repo_map
```

По умолчанию рабочая папка `workspace/scratch`; другую задайте через `--workspace ПАПКА`.

## Как устроена безопасность инструментов

- Файловые инструменты не выйдут за рабочую папку задачи (`..`, абсолютные пути и симлинки блокируются), `.git` менять нельзя.
- Команды выполняются только в Docker: без сети, 2 ГБ памяти, 2 ядра, без привилегий, от вашего uid. Режим `sandbox.mode: local` (без изоляции) включайте только осознанно.
- Длинный вывод обрезается посередине (начало и конец остаются, строки ошибок из середины сохраняются), чтобы не забивать контекстное окно.
- Команды одной задачи идут в одном контейнере с теми же флагами (`sandbox.warm`); между командами процессы завершаются, `/tmp` очищается, по окончании задачи контейнер удаляется. Зависшие убирает `agentos sandbox clean`.
- Сгенерированный инструмент включается, только если его код совпадает с проверенным: `agentos tools verify <имя>` (анализ кода, тесты в Docker).
- Снапшоты и откат делает код оркестратора, а не модель. Модель видит только `git_log` и `git_diff`.
