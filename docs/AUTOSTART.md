# Автозапуск панели

Панель запускается скриптом `scripts/start-panel.ps1` через WSL Ubuntu и слушает только `127.0.0.1`. Перед установкой задайте `AGENTOS_PANEL_TOKEN` в `.env` внутри WSL и проверьте ручной запуск `agentos panel`.

В Windows PowerShell выполните `scripts/install-autostart.ps1`. Скрипт регистрирует задачу планировщика для текущего пользователя при входе в Windows. Порт можно изменить через `-Port 8765`. Для удаления: `Unregister-ScheduledTask -TaskName 'Agent-OS Panel' -Confirm:$false`.

После запуска выполните в WSL `agentos health`. Код 0 означает, что панель, Ollama, Docker и SQLite доступны; ненулевой код указывает на проблему, подробнее показывает `agentos doctor`.
