# Диагностика CI, прогон #19

| Проверка | Причина | Исправление |
| --- | --- | --- |
| `test`: `ruff check .` (`EXE002`) | Обычные исходники Python, Markdown, YAML и Dockerfile были записаны в git с режимом `100755`; `.gitattributes` содержит только нормализацию LF и не задаёт режим, `core.fileMode` включён. | Сняты лишние executable-биты в индексе и рабочем дереве; executable оставлен только у запускаемых shell-скриптов с shebang. Добавлен `tests/test_repo_hygiene.py`, проверяющий режимы tracked-файлов. |
| `test`: ранее не запускавшийся `tests/test_engine.py::test_repair_loop` | `TestExecutor` подставлял `sys.executable` только для команды `python -m`; быстрые проверки запускаются как `python -c`, поэтому чистое окружение без alias `python` получало `command not found`, и тест завершался ошибкой после цикла исправления. | Тестовый исполнитель теперь подставляет текущий интерпретатор для обоих видов команды `python ...`; тест проверен отдельно в чистом клоне с изолированным `HOME`. |
| `sandbox`: интеграционные тесты ожидали образы `node`, `build-tools`, `dotnet` и `3d`, но workflow собирал только `py`. | Сборка была ограничена Python Dockerfile, при этом docker-тесты действительно используют остальные образы, включая 3D в `integration_tests/test_mesh_checks.py`. | Workflow собирает пять образов с отдельными GHA-кэшами и загружает их в daemon перед `agentos sandbox check --all` и полным docker-набором. |

## Прогон ci-fix на GitHub

[Прогон 44498025572](https://github.com/2mrcoffee2/AI-System/actions/runs/44498025572):
test (3.11) и test (3.12) завершились успешно. Sandbox дошёл до pytest.
Docker сообщил no space left on device при распаковке 3D-слоёв. Два теста
упали, три не смогли создать временные папки, 41 прошёл. Workflow S20
освобождает локальный кэш Buildx после загрузки образов и записи кэша GHA,
пишет состояние файловой системы в артефакт при сбое и запускает весь набор.
