# Node и TypeScript

Когда применять: сервер или консольная утилита на Node/TypeScript.

Шаги: определить команды в `package.json`; разделить обработку входа и точку запуска; включить строгий режим TypeScript; пакеты запрашивать через `request_dependency`; документировать версии и запуск.

Проверка: `node --check` для JavaScript или `tsc --noEmit` для TypeScript, затем локальные проверки проекта в образе `agentos-sandbox:node` без сети.
