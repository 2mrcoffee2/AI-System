# Песочница CI

В предоставленном журнале 13 тестов упали и 2 завершились ошибкой
подготовки из-за отсутствия `agentos-sandbox:3d-assets`. Job sandbox
собирал базовый образ `3d`, а тесты конструктора, доводки, предметов
и фигурок запускают отдельный образ с `--pull=never`.

Workflow собирает расширение после загрузки базового образа.
Сборщик `default` использует локальное хранилище Docker.

Для воспроизведения в чистом клоне установите `.[dev]`, соберите
пять базовых образов по Dockerfile из workflow, затем выполните:

```sh
DOCKER_BUILDKIT=0 docker build -f sandbox/Dockerfile.3d-assets -t agentos-sandbox:3d-assets sandbox
agentos sandbox check --all
pytest -q -m docker integration_tests -p no:randomly
```

## Результат прогона 8

В чистом клоне собраны `py`, `node`, `build-tools`, `3d` и `3d-assets`.
`agentos sandbox check --all` прошёл, в Docker-наборе workflow 85 тестов
прошли. Сборка .NET с нуля была остановлена после 10 минут локального
`dotnet restore`. Для проверки использован ранее собранный .NET-образ,
его офлайн-компиляция и тесты прошли. Очистка общего Docker-кэша в WSL
не выполнялась. GitHub job без push не перезапускался.

[Локальная пересборка](../runs/3d-run8/ci-build-all.log) ·
[3D Assets](../runs/3d-run8/ci-build-assets-final.log) ·
[Проверка песочницы](../runs/3d-run8/sandbox-check-final.log) ·
[Docker pytest](../runs/3d-run8/docker-pytest.log).

## Прогон 9

Доступный журнал по-прежнему относится к старому падению, где отсутствовал
3D Assets. Нового результата GitHub нет. В холодной сборке .NET NuGet
нужен на шаге сборки, а рантайм читает локальный источник без сети.
Restore получил три ограниченных по времени попытки с паузами и меньшим
параллелизмом. После исчерпания попыток сборка падает. Кэш слоя Buildx
в workflow сохранён.
