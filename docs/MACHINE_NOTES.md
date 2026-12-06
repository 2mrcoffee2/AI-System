# Ноутбук Прогона 10 · 5 декабря 2026

| Измерение | Результат |
|---|---|
| GPU Windows | NVIDIA GeForce GTX 1660 Ti, 6144 МиБ, драйвер 610.91 |
| Оперативная память | Windows 23,84 ГиБ; WSL 5,8 ГиБ и 4 ГиБ swap |
| Свободно при старте | C: 116,9 ГиБ, D: 213,6 ГиБ, виртуальная ФС WSL 940 ГиБ |
| Исполнение | Ubuntu 24.04 WSL2, Python 3.12.3 в .venv; Windows Python 3.15.2, Node v24.22.2; в PATH Ubuntu Node отсутствует |
| Docker | Сервер 29.1.3 в WSL; Blender 4.3.2 в agentos-sandbox:3d. Запрос GPU контейнером отклонён драйвером Docker |
| Ollama | Windows, /api/tags доступен из WSL через localhost:11434 |

`ollama list` показал qwen3-vl:4b, qwen3-coder:30b, qwen3.6:latest,
devstral-small-2:latest, qwen3:1.7b, qwen3-embedding:0.6b, qwen2.5-coder:7b.
Модель 30b занимает 18 ГБ на диске. Наличие модели в списке не подтверждает скорость генерации.
Для обычного кода в штатной роли fast уже выбран qwen2.5-coder:7b.
У кузницы и критика отдельный допуск конкретной ревизии.
Машинные переопределения хранятся в игнорируемом config.local.yaml.
Локальный cc0_body_dir указывает на комплект в runs/3d-run10/cc0-input.
Все четыре файла совпали с закреплёнными SHA-256. В чистый клон тестам
передан этот же комплект через AGENTOS_CC0_BODY_DIR.
Исходная быстрая проверка дала 1821 passed, 1 deselected.
В чистом клоне финального кода — 1836 passed, 1 deselected.
Расширение agentos-sandbox:3d-assets собрано локально. Модель qwen3-vl:4b
ответила через Windows Ollama, независимо от отсутствия GPU в Docker.
[Быстрый набор до](../runs/3d-run10/baseline-fast.log) ·
[после](../runs/3d-run10/verification/fast.log).
