# Системный аудит 17 ноября 2026

Исходная версия `f2382b1`, ветка `sprint-16`, дерево чистое, origin совпадает.
Файла AGENTS.md в репозитории нет. Применены инструкции владельца из переписки.
Наблюдение владельца о стабильной очереди после рестарта принято как ручное.
В доступной сессии WSL слушатели 8765 и 8188 отсутствовали. Из default SQLite
прочитана схема 10 и статус старой задачи `f21fc5c…` — `cancelled`.
В таблице оставалась одна `cancel_requested`; без активного процесса панели
нельзя подтвердить её текущий worker. Данные пользователя не менялись.
Ollama отвечала локально, Python-образ Docker был установлен, образ 3D отсутствовал.

## Карта пользовательских потоков

| Поток | Вход, функции и зависимости | Хранение и результат |
|---|---|---|
| Код из панели | panel.html → POST /tasks → PanelWorker.add/enqueue → Store.claim_next → TaskService.run → Router.chat → ToolRegistry → DockerExecutor. Требуются локальные роли и Docker | tasks, panel_jobs, actions, events, checkpoints в state.sqlite; файлы проекта, runs/ID/snapshots.git, diff. REPORT.md создаёт задача |
| Код CLI | cli.cmd_run → TaskService.run, продолжение по ID, run-report и delivery.run_orchestrated → planner/execute_plan/critic. queue → TaskQueue.run_next | CLI очередь исключает panel_jobs. Архив и отчёт выдаёт delivery; неизвестное действие блокирует resume |
| Evals | cli eval → evals, изолированная папка и скриптованная или выбранная модель | evals/results и артефакты отдельного запуска. Долгий набор не запускался |
| Проект Windows | project allow/add/use → paths.to_wsl_path → ProjectRegistry.workspace_path; direct mount или mirror → ProjectSync | allowlist и реестр SQLite. Метаданные .agentos/project.yaml. Windows-файлы только direct или подтверждённый sync-out |
| 3D | POST /scene/tasks или cli.cmd_scene → scene_pipeline.build_scene/photo_scene.describe_photo → SceneTools → Docker Blender/OpenSCAD | Изолированные scene-work, scene-state, PNG/STL; геометрия и при доступной vision визуальная проверка. Живой образ отсутствует |
| Изображения | POST /images/tasks → provider registry → PanelMedia.run → ComfyUIProvider.generate_job → локальные prompt/history/view | panel_jobs и media_result, параметры, PNG в runs/ID/media. Галерея фильтруется по проекту, API сохранения использует исходный project_id |
| Приватность | project confidential/open → cloud.ask_cloud → scan → точное подтверждение → CloudPool | cloud audit хранит хеш и статус. По умолчанию cloud.enabled=false. Тесты используют MockTransport |
| Outbox | draft → Outbox.preview/send → сверка хеша и получателя → транспорт или dry-run | communications.sqlite, история и хеш. Неопределённая отправка не возвращает draft автоматически |
| SQLite | Store мигрирует старую схему, BEGIN IMMEDIATE защищает claim, owner PID + start проверяет recover | WAL и стабильный sequence. Схема из будущего теперь отклоняется. Состояния и unknown сохраняются |

## Дефекты

Индекс исходников и регрессионных проверок для таблиц ниже:

| Область / ID | Исходники | Проверки |
|---|---|---|
| Sync A21.1, A21.7; Windows/direct/mirror | [project_sync.py](../agentos/projects/project_sync.py), [sync_fs.py](../agentos/core/sync_fs.py), [project.py](../agentos/projects/project.py), [paths.py](../agentos/core/paths.py) | [test_project_sync_security.py](../tests/test_project_sync_security.py), [test_panel_api.py](../tests/test_panel_api.py) |
| Git A21.2; ZIP A21.3, A21.10 | [gitsnap.py](../agentos/tools/gitsnap.py), [delivery.py](../agentos/agent/delivery.py) | [test_workspace_boundaries.py](../tests/test_workspace_boundaries.py), [test_delivery.py](../tests/test_delivery.py) |
| Outbox A21.4; cloud | [outbox.py](../agentos/integrations/outbox.py), [cloud.py](../agentos/integrations/cloud.py) | [test_outbox_contract.py](../tests/test_outbox_contract.py), [test_privacy_cloud.py](../tests/test_privacy_cloud.py) |
| Resume/SQLite A21.5, A21.6, A21.12; CLI A21.11 | [engine.py](../agentos/agent/engine.py), [state.py](../agentos/core/state.py), [queue.py](../agentos/agent/queue.py), [cli/__init__.py](../agentos/cli/__init__.py) | [test_engine.py](../tests/test_engine.py), [test_state.py](../tests/test_state.py), [test_queue.py](../tests/test_queue.py) |
| Панель, медиа A21.8, A21.9 | [panel/app.py](../agentos/panel/app.py), [panel.html](../agentos/panel/panel.html), [panel_media.py](../agentos/panel/panel_media.py), [comfyui.py](../agentos/studios/image/comfyui.py) | [test_panel_api.py](../tests/test_panel_api.py), [test_comfyui.py](../tests/test_comfyui.py) |
| Модели, renderer, sandbox | [router.py](../agentos/core/router.py), [scene_pipeline.py](../agentos/studios/scene/scene_pipeline.py), [sandbox.py](../agentos/tools/sandbox.py) | [test_router.py](../tests/test_router.py), [test_panel_media.py](../tests/test_panel_media.py), [test_tools.py](../tests/test_tools.py), [test_docker_contract.py](../integration_tests/test_docker_contract.py) |

| ID | Severity | Evidence | Impact | Reproduction | Proposed fix | Test |
|---|---|---|---|---|---|---|
| A21.1 | P0 | ProjectSync: проверка ссылки, затем Path.open/copyfile/rename | Чтение или запись вне проекта при подмене каталога | Заменить nested symlink между scan и read/write | Дескрипторы каталогов с NOFOLLOW, atomic replace относительно dir_fd | test_sync_read_rejects_directory_swap_after_scan, test_sync_write_keeps_open_directory_after_swap |
| A21.2 | P0 | Snapshots._git отключал system config, но оставлял global filter | Выполнение clean-filter на хосте при git add | Глобальный фильтр + агентский .gitattributes | Изолировать Git environment, global config, templates и attributesFile | test_snapshot_cannot_execute_global_clean_filter |
| A21.3 | P0 | archive_workspace использовал ZipFile.write после Workspace.resolve | Архив мог прочитать внешний файл после подмены ссылки | Подменить путь перед открытием | Поток через Workspace.open_file | test_archive_rechecks_file_at_open_after_symlink_swap |
| A21.4 | P0 | Outbox проверял прежний contact, не сверяя новый contact_id draft | Подтверждение могло относиться к изменённой привязке получателя | Сменить contact_id в callback confirm | Повторная проверка ID в транзакции | test_outbox_recipient_cannot_change_during_confirmation |
| A21.5 | P1 | TaskService.resume не запрещал unknown/незавершённое действие. Store.transition мог присвоить задачу другого живого процесса | Повторное выполнение операции | resume до recovery или при unknown/чужом владельце | Отказ и проверка ownership | test_resume_cannot_repeat_action_with_unknown_outcome, test_resume_cannot_repeat_unfinished_action_before_recovery, test_running_owner_cannot_be_stolen |
| A21.6 | P1 | Store всегда выставлял user_version=10 | Старая версия могла понизить метку новой БД | Открыть БД user_version=11 | Отказ до миграции | test_newer_schema_is_not_silently_downgraded |
| A21.7 | P1 | ProjectSync не фиксировал manifest после частичного переноса и не сериализовал вызовы | Несогласованная база синхронизации при сбое/конкуренции | Сбой второго write после переноса первого файла | Lock и manifest после каждого переноса | test_sync_out_preserves_progress_after_partial_failure |
| A21.8 | P2 | В поставляемом реестре 2D нет адаптера | Генерация из UI недоступна | Открыть раздел images | Опциональный локальный ComfyUI, фиксированный workflow | tests/test_comfyui.py |
| A21.9 | P2 | get_task возвращал последнюю media-stage даже после done/failed | UI показывал устаревший этап как текущий | Завершить media-задачу и открыть карточку | Скрыть current_action в конечном статусе | test_comfy_panel_to_gallery_and_project |
| A21.10 | P1 | archive_workspace допускал output внутри проекта | Архив включает себя, возможен рост файла до заполнения диска | Назначить work/result.zip | Отклонить путь до создания ZIP | test_archive_cannot_include_its_own_output |
| A21.11 | P1 | TaskQueue.run_next получал claim до вызова ModelManager.switch, без обработки сбоя подготовки | Задание оставалось running при исключении до запуска модели | Ошибка switch роли | fail_active перед передачей исключения CLI | test_cli_queue_model_setup_failure_has_terminal_status |
| A21.12 | P1 | Store.__init__: executescript и последующие ALTER без общей транзакции | Частичная схема после сбоя, гонка двух миграторов | Ошибка второго ALTER сохраняла первый owner_pid; регрессионный тест сначала падал | BEGIN IMMEDIATE до проверки версии, все DDL и user_version в одной транзакции | test_migration_failure_is_atomic, test_parallel_migrations_preserve_old_task |

P0 обоснованы границами доступа или точностью разрешения внешнего действия.
P1 затрагивают повторное исполнение и сохранение пользовательских данных.
Всего: 4 P0, 6 P1, 2 P2, 0 P3.
Изменения A21.1–A21.12 реализованы в этом цикле. Живой ComfyUI и рендер 3D
остаются непроверенными.

## Ветви control/data flow

Эта таблица описывает код и тесты. Она не является живым прогоном.

| Ветвь | Status/events, данные и восстановление | UI и тест |
|---|---|---|
| Запись файла и verify success | queued → running, plan/model/tool/verify, final_review → done; снимки и checkpoint | Файлы и task-specific diff; test_direct_task_writes_safe_template_visible_through_api, test_repair_loop |
| Пустая очередь | claim_next возвращает None, worker ждёт wake, состояние polling | /worker; test_queue_survives_new_store_instance |
| Несколько заданий и pending approval | Один поток busy/awaiting_approval, следующее queued. Политика сериализации сохранена | Видна причина и ID блокирующей задачи; test_queue_reports_other_project_approval_then_continues |
| Approve/reject/expiry | Только точный approval ID, отказ возвращается модели, expiry → ApprovalExpired/error и очередь идёт дальше | Кнопки и срок; test_approval_is_bound_to_one_action_and_rejection, test_queue_reports_other_project_approval_then_continues |
| Cancel queued/running | queued → cancelled сразу; active → cancel_requested → cancelled на границе. Для Comfy сохраняется неоднозначный исход | test_active_cancellation_shows_pending_state, test_cancel_while_waiting_for_approval, test_comfy_running_cancel_settles_queue_without_reexecution |
| Offline/timeout Ollama | error и безопасный тип, plan/model завершается. Запрос имеет тайм-аут роли | Следующий шаг в UI; test_plan_error_settles_action_and_ui_reason |
| Malformed model | Router повторяет структурированный ответ в пределах лимита, затем StructuredOutputError; ошибочный tool даёт ToolResult | test_structured_gives_up, test_registry_unknown_validation_and_string_args |
| Docker/mount/permission | ToolError → инструмент может быть исправлен моделью, ошибка verify → error | test_docker_missing_image_message, test_docker_timeout_kills_container; живой permission на всех Windows-дисках не проверен |
| Verify failure/budget | verify_failed, budget_steps/budget_time, checkpoint и файлы сохраняются | test_finish_requires_successful_verification, test_budget_steps_status. Отдельного теста budget_time нет |
| Restart queued/running/approval/unknown | PID + start, recover ставит unknown/interrupted; задачи без unknown могут вернуться в queued. Вызов с unknown не повторяется | test_recovery_preserves_unknown_action, test_unknown_action_is_not_requeued_after_panel_restart |
| Переключение истории | Закрывается старая SSE, sequence и task_id проверяются. SQLite хранит историю, diff из своих Git-объектов | test_task_list_and_events_stay_with_project, test_code_options_and_task_specific_report. Браузерный smoke тестового backend выполнен |
| Direct/mirror/исчезнувший диск | direct использует /mnt; mirror пишет копию, sync-out требует digest и confirm. Исчезнувший source не создаётся заново | test_windows_path_and_allowlist_preflight, test_sync_roundtrip_confirmation_conflict_and_trash, test_disappeared_source_is_not_recreated_by_sync_out |
| Traversal/symlink/.env/.git | Workspace отклоняет, файловые операции через NOFOLLOW. Кодовая панель читает mount, пишет инструментами | tests/test_workspace_boundaries.py, test_panel_files_and_report_do_not_follow_secret_links, test_panel_sandbox_mount_is_read_only_and_checks_still_run |
| Image отсутствует/online/failure | Нет backend → 503 без задания; configured Comfy → image_generate + submission + media_result/done или failed. После неизвестного POST нет повторного enqueue | test_missing_provider_enqueues_nothing, test_comfy_panel_to_gallery_and_project, test_unknown_submission_is_not_retried, test_backend_failure_after_submission_does_not_resubmit |
| Renderer отсутствует/ошибка/результат | До enqueue проверка образа и ролей, 503 при отсутствии; pipeline возвращает review_failed/agent_failed/geometry_only/done | test_scene_preflight_and_export. Настоящий renderer не проверен |
| Cloud без согласия | CloudBlocked, хеш и причина в audit, HTTP не вызывается | test_cloud_declined_by_user, test_cloud_disabled, test_cloud_blocked_for_confidential_project |
| Outbox без согласия | dry-run по умолчанию; send без confirm отклонён; sent/sending не повторяются | tests/test_outbox_contract.py. Реальные SMTP/Telegram не вызывались |
| Миграция/lock | Старые записи и project_id сохраняются; BEGIN IMMEDIATE защищает claim и всю миграцию; ошибка DDL откатывает схему; worker повторяет lock, неизвестный результат хранится | tests/test_state.py, test_worker_retries_sqlite_operational_error |

## Ограничения

Произвольная внешняя запись в исходник одновременно с sync-out всё ещё может
попасть в окно между проверкой содержимого и атомарной заменой. Lock сериализует
вызовы Agent-OS, а не сторонний редактор. Ссылки не разрешаются при фактическом
открытии. Подтверждение cloud не является механизмом DLP для изображений.
ComfyUI принимает только явный сценарий вымышленных взрослых, проверка текста
не гарантирует семантическую оценку каждого кадра. Backend и checkpoint должны
быть доверенными. Проверка mount в Docker и дальнейший bind также не атомарны.
Эти ограничения остаются открытыми и не объявляются пройденными тестами.

В браузере проверена отдельная панель с тестовым HTTP-сервером ComfyUI.
Выбор mirror-проекта, checkpoint, seed, постановка задания, SSE, PNG и
терминальный статус прошли. При переключении в «Код» лента очистилась.
«3D» показал отсутствие образа и заблокировал запуск. Реальный checkpoint
в этом сценарии не использовался.

## Выполненные проверки текущего дерева

- `.venv/bin/pytest -q` — **230 passed**, 19,29 с.
- `.venv/bin/pytest -q -m "not live"` — **230 passed**, 18,73 с.
- `.venv/bin/pytest -q -m security` — **34 passed, 196 deselected**, 6,22 с.
- `.venv/bin/ruff check .` — **All checks passed!**
- `.venv/bin/python scripts/check_state.py` и `git diff --check` — exit 0.
- Отдельные Docker integration tests — **8 passed**; `agentos sandbox check`
  подтвердил Python-образ и закрытую сеть.
- Node syntax check для embedded JS панели и `panel_media.js` — exit 0.
- Временный каталог на /mnt/d с Unicode и пробелом: sync-in, подтверждённый
  sync-out и чтение через read-only Docker mount прошли. Каталог удалён после
  проверки. Пользовательская TestAgent не использовалась.

Pytest сообщает один deprecation warning из установленного Starlette TestClient:
переход с httpx на httpx2. Предупреждение не подавлялось.
Удалённый CI, весь eval-набор, реальная генерация ComfyUI/3D, внешний cloud,
SMTP/Telegram и новый вызов модели не запускались. Доступность Ollama проверена
через version, а не через генерацию. Полный офлайн-набор поддерживается в
WSL/Linux; браузер и Ollama могут работать в Windows.

## Коммиты исправлений

| Коммит | Изменение |
|---|---|
| `2f8a7f6` | A21.1, A21.7: пути и частичный прогресс sync |
| `408dcdf` | A21.2, A21.3, A21.10: Git environment и архивы |
| `d1c7a68` | A21.5, A21.6, A21.11: исход действий, ownership, версия и CLI очередь |
| `bd49d8a` | A21.4: точная привязка получателя Outbox |
| `db55bc8` | A21.8, A21.9: ComfyUI, параметры, статусы и отмена |
| `4bb15e8` | A21.12: атомарные и сериализованные миграции |
