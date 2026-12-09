# Индекс модулей agentos

Генерируется `scripts/build_module_index.py`, не редактируйте руками —
повторный запуск скрипта перезапишет файл. Одна строка на модуль: путь,
назначение (первая строка docstring модуля) и ключевые публичные имена
(классы, функции, константы верхнего уровня, без `_`-префикса).

`agentos/scripts_data/` не входит в индекс: это не модули пакета, а
`.py`-тексты, которые читаются как данные и исполняются внутри Blender/
Docker-песочницы (см. `agentos/resources.py`).

| Модуль | Назначение | Ключевые имена |
|---|---|---|
| `agentos/__init__.py` | Agent-OS: локальная мультиагентная система разработки. | — |
| `agentos/agent/__init__.py` | Цикл программного агента: оркестратор, движок задач, инструменты генерации кода. | — |
| `agentos/agent/code_index.py` | Инкрементальный индекс файлов рабочей папки и инструмент find_code. | RepoIndexer, FindCodeArgs, register_find_code |
| `agentos/agent/coding_sprint.py` | Постоянный последовательный спринт над снимком WSL-репозитория. | GIT, git, source_snapshot, export_tree, difference, review_only, useful_command, worker_context, FileRepair, Repair |
| `agentos/agent/critic.py` | Независимая проверка шага: команды в песочнице и вердикт модели. | Issue, CriterionCheck, Verdict, split_criteria, apply_criteria, review_commands, review_step |
| `agentos/agent/delivery.py` | Полный путь оркестратора от запроса до проверенного архива. | Delivery, archive_workspace, ensure_delivery_files, run_orchestrated |
| `agentos/agent/dependencies.py` | Загрузка разрешённых пакетов на хосте и установка из кэша без сети. | DependencyArgs, DependencyBroker, cached_wheel, register_dependency_tool |
| `agentos/agent/docs_research.py` | Изучение документации с локальным индексом и указанием источников. | StudyLibraryArgs, FindDocsArgs, DocsResearch, register_docs_tools |
| `agentos/agent/engine.py` | Последовательное исполнение программных задач в отдельном Docker workspace. | HANDLED_ERRORS, CONFIG_POLICY, SELF_CHECK, ApprovalExpired, ApprovalPending, approval_required, FinishArgs, FindToolArgs, compact_history, TaskService |
| `agentos/agent/escalation.py` | Лестница попыток для неуспешного шага. | EscalationResult, resolve_failure |
| `agentos/agent/evals.py` | Загрузка и изолированная проверка задач evals. | EvalMeta, EvalTask, reliability_metrics, load_eval_task, eval_executor, dry_run, stage_eval, verify_hidden, run_eval_task, save_eval_results |
| `agentos/agent/execution.py` | Последовательное выполнение проверяемого плана с откатом шага. | MAX_DIAGNOSTIC_CHARS, last_verify_diagnostic, execute_plan |
| `agentos/agent/forge/__init__.py` | Цикл создания, хранения и ревизии сгенерированных агентом инструментов. | — |
| `agentos/agent/forge/forge.py` | Контракт и загрузка инструментов, созданных агентом. | ToolRights, ToolLimits, ToolManifest, tool_digest, verification_problem, load_generated_tool, run_generated_tool |
| `agentos/agent/forge/generated_registry.py` | Поиск по сгенерированным инструментам и выдача ограниченного набора схем. | GeneratedRegistry |
| `agentos/agent/forge/tool_forge.py` | Цикл создания сгенерированного инструмента с тестами и статической проверкой. | BANNED_IMPORTS, BANNED_CALLS, TEST_ALLOWED_IMPORTS, scan_generated_source, ForgeResult, ToolForge, write_manifest |
| `agentos/agent/forge/tool_lifecycle.py` | Повышение, отзыв и откат версий сгенерированных инструментов. | REF_RE, ToolLifecycle |
| `agentos/agent/gates.py` | T19.5: ступени проверки задачи и защита от зацикливания. | GATE_TITLES, SYNTAX_SCRIPT, FAILED_TEST, SKIP_DIRS, MAX_TARGETED, STREAK_LIMIT, fast_command, targeted_tests, targeted_command, early_gates |
| `agentos/agent/orchestrator.py` | Структурирование задачи и проверка плана оркестратора. | Spec, intake |
| `agentos/agent/planner.py` | План шагов оркестратора и проверка зависимостей. | PlanStep, Plan, build_plan |
| `agentos/agent/queue.py` | Очередь программных задач поверх существующей таблицы Store. | TaskQueue |
| `agentos/agent/recipes.py` | Процедурные рецепты Agent-OS с поиском по описанию. | RecipeManager |
| `agentos/agent/solved.py` | Единое правило успешного завершения программной задачи. | RunChecks, is_solved |
| `agentos/agent/web_tools.py` | Ограниченные веб-поиск и загрузка на хосте с проверкой каждого адреса. | WebBlocked, WebPage, SearchHit, WebSearchArgs, WebFetchArgs, WebClient, register_web_tools |
| `agentos/cli/__init__.py` | Командная строка: agentos ping \| roles \| chat \| bench \| cloud \| tools \| tool \| sandbox. | BENCH_PROMPT, cmd_ping, cmd_roles, cmd_chat, cmd_bench, cmd_cloud, cmd_tools, cmd_tool, cmd_backup, cmd_doctor |
| `agentos/cli/__main__.py` | Точка входа для `python -m agentos.cli`. | — |
| `agentos/cli/perf.py` | Базовые измерения производительности Agent-OS (T19.1): `agentos profile`. | HUMAN, Measurement, ollama_role, ollama_roles, nvidia_smi, stage_durations, docker_overhead, SERIES_COMMANDS, docker_series, sqlite_ops |
| `agentos/core/__init__.py` | Общая инфраструктура: конфиг, роутер моделей, состояние, пути, стеки. | — |
| `agentos/core/backup.py` | T15.1: `agentos backup` и `restore` — база, рецепты, сгенерированные инструменты, конфиг без секретов. | FORBIDDEN_NAMES, backup_sources, create_backup, RestoreError, restore_backup |
| `agentos/core/bitmaps.py` | Ограниченное декодирование PNG/JPEG для локальных загрузок панели. | MAX_UPLOAD, MAX_PIXELS, BITMAP_TYPES, decode_bitmap |
| `agentos/core/config.py` | Загрузка и валидация config.yaml. | OllamaCfg, RoleCfg, ContextCfg, SchedulingCfg, CloudProviderCfg, CloudCfg, ProjectsCfg, ResearchDepth, ResearchCfg, default_research_depths |
| `agentos/core/context.py` | Сборка короткого контекста для модели с явными приоритетами. | ContextBuilder |
| `agentos/core/conversations.py` | Диалоги, сообщения и точные продолжения задач в существующей SQLite. | migrate, fingerprint, History |
| `agentos/core/doctor.py` | T14.3: `agentos doctor` — проверка окружения без вывода секретов. | MIN_FREE_DISK_GB, Check, check_ollama, check_docker, check_sandbox_image, check_comfyui, check_disk, check_project_paths, check_telegram_token, run_checks |
| `agentos/core/dotnet.py` | Общие сведения о стеках .NET: версии офлайн-пакетов и файлы решений. | COPY_ROOT, DIAGNOSTIC, PROJECT_ERROR, TEST_SUMMARY, FAILED_TEST, Diagnostic, DotnetOutput, COPY_ROOTS, relative, parse_output |
| `agentos/core/failures.py` | T19.9: таксономия провалов проверки и короткая сводка ошибки для модели. | FailureKind, KINDS, UNKNOWN, PYTEST_KEEP, classify, summarize, feedback |
| `agentos/core/gpu.py` | Единая блокировка видеопамяти между Ollama и ComfyUI (T17.3). | WAIT_REASON_IMAGE, WAIT_REASON_MODEL, GpuBusy, GpuCoordinator, coordinator_for |
| `agentos/core/image_trash.py` | Корзина управляемых PNG. История задачи и её референс остаются в том же каталоге. | RETENTION, CLEAN_INTERVAL_S, OWNED_FILES, stamp, ImageTrash |
| `agentos/core/managed_media.py` | Регистрация результатов в выбранной папке проекта и безопасное перемещение. | VIDEO_FILES, ManagedMedia |
| `agentos/core/memory.py` | Чанкинг кода и Markdown, поиск по эмбеддингам через sqlite-vec. | chunk_python, chunk_markdown, VectorIndex, ProjectMemory |
| `agentos/core/model_manager.py` | Последовательная смена моделей, прежде всего coder и heavy. | ModelManager |
| `agentos/core/paths.py` | Преобразование Windows-путей и защита от системных и чужих папок. | ProjectPathError, ProjectPathMissing, project_directory_available, _DRIVE, _RESERVED, reject_redirects, to_wsl_path, to_windows_path |
| `agentos/core/png_meta.py` | T19.10: параметры генерации внутри PNG (чанки iTXt) без перекодирования пикселей. | SIGNATURE, MAX_TEXT, itxt_chunk, with_text, a1111_text |
| `agentos/core/privacy.py` | Проверка текста перед отправкой в облако. | Finding, scan |
| `agentos/core/router.py` | Роутер моделей: единая точка доступа к локальным моделям через Ollama. | AgentOSError, OllamaUnavailable, OllamaTimeout, ModelNotInstalled, ContextOverflow, StructuredOutputError, estimate_tokens, ToolCall, ChatResult, parse_tool_calls |
| `agentos/core/stacks.py` | Единый реестр стеков: образ, проверка, шаблон проекта и рецепт. | PYTEST_VERIFY, DOTNET_IMAGE, NETWORK_PROBE, UnknownStack, StackNotImplemented, Stack, _REGISTRY, DEFAULT, get, require |
| `agentos/core/state.py` | Транзакционное состояние задач и журнал событий вне рабочих проектов. | STATES, SCHEMA_VERSION, INDEXES, TRANSITIONS, gpu_group, pick_candidate, Store |
| `agentos/core/status_monitor.py` | Фоновая проверка доступности с подтверждением отрицательных результатов. | POOL, unknown, StatusMonitor |
| `agentos/core/sync_fs.py` | Операции синхронизации относительно закреплённых каталогов WSL/Linux. | directory, SyncFiles |
| `agentos/core/task_stats.py` | T19.8: метрики задач из журнала state.sqlite — стадии, роли, повторы, токены, исход. | STAGE_TITLES, FINISHED, SPANS_SQL, REVIEWS_SQL, stage_spans, task_metrics, collect, aggregate, render_text |
| `agentos/core/task_view.py` | Единое отображение внутренних состояний и оценка времени кадра. | WAITING_STATES, PUBLIC_STATES, public_status, GPU_WAIT_SQL, frame_time |
| `agentos/core/unity.py` | Стек Unity: ссылочные сборки, монтирование только для чтения, шаблон проекта. | MOUNT_TARGET, STUBS, UNITY, References, resolve, validate_managed_path, mounts, project_settings, template |
| `agentos/core/unity_rules.py` | Статические правила Unity для скриптов модели (T18.5). | FRAME_METHODS, ENABLE_METHODS, DISABLE_METHODS, UNITY_OBJECT_TYPES, FIND_CALLS, THREAD_STARTS, UNITY_API, Violation, strip_code, methods |
| `agentos/integrations/__init__.py` | Внешние каналы: Telegram, почта, черновики и журнал исходящих. | — |
| `agentos/integrations/cloud.py` | Облачная эскалация (Gemini и другие OpenAI-совместимые API). | CloudBlocked, CloudProvider, CloudPool, ask_cloud |
| `agentos/integrations/communications.py` | Отдельная локальная БД контактов, шаблонов и истории сообщений. | CommStore |
| `agentos/integrations/connectors.py` | Транспорт Telegram, SMTP и чтение отписок IMAP; доступ только через Outbox. | _PERMIT, TelegramLogFilter, TelegramTransport, EmailTransport, sync_email_unsubscribes |
| `agentos/integrations/drafting.py` | Генерация черновиков сообщений через локальную модель. | generate_draft |
| `agentos/integrations/outbox.py` | Единственный путь отправки: предпросмотр, точное подтверждение, лимиты и журнал. | Outbox |
| `agentos/integrations/telegram_bot.py` | Команды локального бота. Любой ответ остаётся черновиком Outbox до подтверждения. | recipient_key, resolve_recipient, TelegramBot |
| `agentos/integrations/telegram_owner.py` | Разрешённые автоответы владельцу и аудит без текста и адресов. | STATUS, owner_template, deliver_owner |
| `agentos/panel/__init__.py` | Локальная веб-панель: API, статика, маршруты по областям. | — |
| `agentos/panel/activity.py` | Состояние очереди и ожидающие решения во всех проектах панели. | waiting, snapshot, routes |
| `agentos/panel/app.py` | Сборка приложения панели: статика, страница, подключение роутеров. | STATIC_DIR, STATIC_TYPES, STATIC_NAME, PAGE_POLICY, GZIP_MIN_BYTES, static_response, create_app |
| `agentos/panel/media_common.py` | Общее для Image Studio и 3D Studio: схемы, хранилище медиа, маршруты /media/*. | SCENE_IMAGE, EXPORT_LIMIT, ARTIFACT_TYPES, HISTORY_FIELDS, EXPORT_FIELDS, MediaSaveError, MediaInput, SceneInput, ForgeRequest, ForgeApproval |
| `agentos/panel/model_planner.py` | Прогрев следующей модели Ollama только при достаточной видеопамяти (T19.2). | free_vram_mib, ModelPlanner |
| `agentos/panel/panel_history.py` | Авторизованные маршруты диалогов, памяти и архива задач. | ChatInput, ChatEdit, MessageInput, NoteInput, MemoryToggle, api_errors, history_routes |
| `agentos/panel/panel_media.py` | Сборка медиа-части панели: PanelMedia из миксинов и один роутер на две студии. | PanelMedia, media_routes |
| `agentos/panel/panel_system.py` | Сводный статус сервисов и лента шагов задачи для панели 2.0. | BUILD_COMMAND, COMFY_HINT, TOOL_TITLES, STAGE_TITLES, service, status_probes, summarize_step, system_routes |
| `agentos/panel/panel_video.py` | Видеозадачи панели, работающие через общие Store и очередь. | PROFILE, DRAFT_PROFILE, QUALITY_PROFILE, PROFILES, WAN, MAX_FRAMES, SPEECH, PUBLISHING_RU, CYRILLIC, ASR_MODEL |
| `agentos/panel/project_admin.py` | Управление реестром и внутренними данными проекта из панели. | ACTIVE, PANEL_PROJECT_LOCK, ProjectConflict, ProjectAdmin |
| `agentos/panel/research_panel.py` | Панельный сервис вкладки «Исследования»: разрешения, запуск, статус и экспорт. | ResearchStart, PanelResearch, research_routes |
| `agentos/panel/routes_image.py` | Image Studio: движок генерации изображений и маршруты /images/*. | ImageMedia, image_routes |
| `agentos/panel/routes_scene.py` | 3D Studio: сборка сцен и маршруты /scene/*. | SceneMedia, scene_routes |
| `agentos/panel/routes_tasks.py` | Маршруты задач, проектов, подтверждений и событий. Выделено из panel.py (P5). | register_task_routes |
| `agentos/panel/schemas.py` | Схемы запросов панели (pydantic). Выделено из panel.py (P5). | NewTask, NewProject, ProjectEdit, ProjectDeletion, ApprovalDecision, SyncDecision |
| `agentos/panel/worker.py` | Очередь задач панели: воркер, диспетчер по kind, отмена и восстановление. | APPROVAL_MAX_AGE_S, STALE_MESSAGES, ApprovalStale, age_seconds, tree_revision, PanelWorker |
| `agentos/projects/__init__.py` | Реестр проектов владельца и синхронизация с папкой Windows. | — |
| `agentos/projects/project.py` | Проекты и режим конфиденциальности. | PROJECT_FILE, Project, load_project, ProjectRegistry |
| `agentos/projects/project_sync.py` | Подтверждаемая синхронизация копии проекта с папкой Windows. | EXCLUDED, PUBLIC_ENV_TEMPLATES, _LOCK, UNITY_TOP, UNITY_EXCLUDED, unity_allowed, sync_profile, ProjectSync |
| `agentos/resources.py` | Единственное место, знающее расположение корня репозитория и скриптов-данных. | PACKAGE_DIR, SCRIPTS_DIR, REPO_ROOT, read_script, repo_file |
| `agentos/studios/__init__.py` | Предметные студии: изображения, видео, исследования, 3D. | — |
| `agentos/studios/image/__init__.py` | Студия изображений: локальный ComfyUI и проверка контента. | — |
| `agentos/studios/image/art_review.py` | Вторая ступень проверки текста изображений на локальной роли small. | OFFLINE_WARNING, SEXUAL, MINOR, REAL_PERSON, PERSON_ROLE, ADULT, FICTIONAL, SCHOOL_CONTEXT, SYSTEM, ENGLISH_AGE |
| `agentos/studios/image/comfy_ws.py` | Минимальный клиент WebSocket ComfyUI для прогресса по шагам (T17.4). | GUID, MAX_FRAME, WebSocketError, handshake, read_message, ProgressListener |
| `agentos/studios/image/comfyui.py` | Локальный ComfyUI с фиксированным графом и отменой конкретного prompt_id. | MAX_RESULT, PONY_CARD, PONY_WORKFLOW, CYRILLIC, WORKFLOW_ALIASES, ImageCancelled, ComfyOptions, find_preset, chosen_preset, apply_preset |
| `agentos/studios/image/image_providers.py` | Контракт доверенных адаптеров 2D. Поставляемый реестр пуст. | ImageProvider, provider_ready, require_provider |
| `agentos/studios/research/__init__.py` | Студия исследований: декомпозиция запроса, веб-поиск, отчёт. | — |
| `agentos/studios/research/research_core.py` | Ядро вкладки «Исследования»: модель данных, хранилище, провайдеры и безопасность URL. | RESEARCH_STATUSES, SOURCE_STATUSES, STEP_NAMES, ResearchBlocked, ResearchParams, ResearchSource, ResearchClaim, SearchProvider, PageFetcher, WebSearchProvider |
| `agentos/studios/research/research_pipeline.py` | Конвейер исследования: декомпозиция -> поиск -> отбор -> страницы -> таблица -> отчёт -> ссылки. | Decomposition, ExtractionCell, Extraction, ClaimOut, ReportResult, _DECOMPOSE_SYSTEM, _REPORT_SYSTEM, _EXTRACT_SYSTEM, ResearchPipeline |
| `agentos/studios/scene/__init__.py` | Студия 3D и печати: персонажи, предметы, сцены, печатная подготовка. Заморожено. | — |
| `agentos/studios/scene/cc0_body.py` | Закреплённые CC0 файлы MakeHuman, которые владелец размещает локально. | REVISION, FILES, TARGETS, verified_cc0, cc0_available, body_origin, stage_cc0 |
| `agentos/studios/scene/character_finish_tools.py` | Хост-обёртка доводки сетки персонажа (H.4): запускает scripts_data/character_finish.py | FINISH_SCRIPT, ASSET_IMAGE, FINISH_FILES, FinishSpec, CharacterFinishTools, finish_quality_summary |
| `agentos/studios/scene/character_kit.py` | Подбор слотов на хосте и запуск сборки персонажа в изолированном Blender. | KIT_FILES, KIT_SCRIPTS, PART_FEATURE, STYLE_RULES, select_slots, edit_sheet, prepare_kit, kit_evidence, render_kit |
| `agentos/studios/scene/character_sheet.py` | Слоты модульного гуманоидного персонажа и проверка входных данных. | PART_IDS, SlotModel, SPECIES_PRESETS, Body, Part, Cloak, slot_part, Hair, CharacterSheet, parse_sheet |
| `agentos/studios/scene/eval_3d.py` | F3.1: набор качества 3D-персонажей — рендеры, contact sheet и таблица оценок. | VIEWS, VIEW_NAMES, CELL, GUTTER, LABEL_WIDTH, SHEET_NAME, TABLE_NAME, VISION_TOKEN_BUDGET, Eval3DRequest, quality_score_model |
| `agentos/studios/scene/eval_print.py` | Исполняемый маршрут оценки печатных шаблонов. | render_print_request |
| `agentos/studios/scene/fidelity.py` | H.5: метрика соответствия референсу — вид спереди модели против референсного фото. | WHITE_THRESHOLD, silhouette_mask, silhouette_iou, color_delta, on_white, fidelity |
| `agentos/studios/scene/figurine.py` | Подготовка печатной фигурки из локального GLB конструктора. | FIGURINE_FILES, FigurineSettings, prepare_figurine |
| `agentos/studios/scene/kit_review.py` | Локальный визуальный критик и подсказка для сравнения вариантов кита. | KIT_VIEWS, CHECKLIST_THRESHOLD, CHECKLIST_RELIABLE, KitReview, KitChecklist, checklist_score, kit_contact_sheet, recover_review_json, review_kit, rank_kit |
| `agentos/studios/scene/licenses.py` | Локальный реестр и правила лицензионного профиля. | PERMISSIVE, Component, Registry, registry_path, load_registry, violation, check |
| `agentos/studios/scene/model_versions.py` | Идентификаторы и версии 3D-моделей в пределах проекта. | RESERVED, safe_title, ProposedName, proposal, reserve, details, assign |
| `agentos/studios/scene/neural_3d.py` | Контракт и закрытый по умолчанию реестр локальных адаптеров Image → 3D. | NEURAL_PENDING, CANDIDATES, CUSTOM_LICENSES, NeuralRequest, ProviderResult, Image3DProvider, ContainerImage3DProvider, Step1X3DProvider, NeuralRegistry, run_pipeline |
| `agentos/studios/scene/neural_config.py` | Настройки будущих локальных адаптеров 3D. | NeuralProviderCfg, Neural3DCfg |
| `agentos/studios/scene/neural_rank.py` | Сумма наблюдаемых проверок нейро-кандидата, без оценок владельца. | unit, neural_score, unit_distance |
| `agentos/studios/scene/neural_runtime.py` | Прерываемый исполнитель локального 3D-инференса и доводки. | RunControl, NeuralDocker |
| `agentos/studios/scene/part_forge.py` | Декларативное подмножество генератора и журнал ручного допуска. | SLOTS, OPERATIONS, LIBRARY, SLOT_RADII, parse_generator, generate_candidate, approve, approved_parts, audit_timestamp |
| `agentos/studios/scene/photo_scene.py` | Описание объекта по фото локальной VLM и передача в 3D-цикл. | PhotoDescription, PhotoLayout, describe_photo, build_scene_from_photo |
| `agentos/studios/scene/print_scene.py` | Хостовая обёртка анализатора STL и подготовки файлов печати. | inspect_print, try_thicken |
| `agentos/studios/scene/print_templates.py` | Собственные параметрические шаблоны OpenSCAD, размеры в миллиметрах. | PrintDesign, mm, dimensions, Parameters, design, tube, shell, PRINT_DESIGNS, print_source |
| `agentos/studios/scene/prop_scene.py` | Локальный подбор параметров и изолированная сборка игрового предмета. | PROP_FILES, prepare_prop, render_prop |
| `agentos/studios/scene/prop_sheet.py` | Анкета игрового предмета. Категория выбирается по исходному тексту. | PROP_WORDS, PropParameters, PropSheet, SIZES, prop_kind, rule_parameters |
| `agentos/studios/scene/scene_asset.py` | Проверяемое описание игрового объекта и сборка в контейнере Blender. | CHARACTERS, ASSET_FILES, ASSET_SCRIPT, CRITERIA, CRITERION_KEYS, QUALITY_UNRATED, quality_state, AssetSpec, ReferenceObservation, _PRINT |
| `agentos/studios/scene/scene_coverage.py` | Запрошенные признаки и свидетельства из построенной сцены. | FEATURE_RULES, FeatureMention, FeatureRequest, affirmed, keyword_features, normalize_feature, requested_features, KIT_RENDER_TERMS, NEGATIVE_CLAUSE, kit_requirements |
| `agentos/studios/scene/scene_diagnostics.py` | Диагностика 3D без передачи содержимого запросов и ответов модели. | _REASONS, _ORGANIC, _STAGES, scene_failure, archived_model_failure, recorded_blender_failure, recorded_openscad_failure |
| `agentos/studios/scene/scene_pipeline.py` | Цикл построения 3D-сцены с проверкой геометрии и локальной VLM. | VISION_TOKEN_BUDGET, PHOTO_LAYOUT_TOKEN_BUDGET, PHOTO_REVIEW_TOKEN_BUDGET, UNASSESSABLE_PREVIEW, OPENSCAD_STACK, OPENSCAD_MESH, OPENSCAD_DIGEST, SceneRequirements, VisualReview, PhotoVisualReview |
| `agentos/studios/scene/scene_source.py` | Выдача только подтверждённого исходника OpenSCAD. | SCAD_NAME, SCAD_LIMIT, source_files, legacy_scad |
| `agentos/studios/scene/scene_studio.py` | Параметры вариантов, качество владельца и подготовка печатного результата. | ProductRequest, candidate_jobs, candidate, shade_color, vary_legacy, owner_quality, prepare_product, variant_rows |
| `agentos/studios/scene/scene_templates.py` | Встроенные параметрические сцены, запускаемые без модели Ollama. | TEMPLATE_ID, TEMPLATE_VERSION, TEMPLATE_TITLE, PLATE_ID, PLATE_TITLE, OrganizerParameters, PlateParameters, VERSIONS, TemplateChanges, TemplateStart |
| `agentos/studios/scene/scene_tools.py` | Рендер и проверка 3D-геометрии внутри Docker без сети. | MESH_REPORT, BLENDER_PREVIEW, ASSET_IMAGE, openscad_command, RenderSceneArgs, InspectMeshArgs, SceneTools, register_scene_tools |
| `agentos/studios/scene/step1x_gate.py` | Проверка фиксированного релиза весов, аудита и локального образа Step1X. | WEIGHTS_REVISION, WEIGHTS_COMPONENT, CODE_COMPONENT, GEOMETRY_DIR, GATE_PATH, WEIGHT_FILES, GateComponent, GeometryAudit, load_audit, geometry_files |
| `agentos/studios/video/__init__.py` | Студия видео: Wan через ComfyUI, озвучка и сборка ролика. | — |
| `agentos/studios/video/comfy_video.py` | Контракт видео-выхода ComfyUI (Wan 2.2 TI2V-5B) поверх локального транспорта. | PREFIX, VIDEO_SUFFIXES, VideoOptions, VideoClip, WanSubmissionUnknown, WanBackendOffline, WanReferenceError, WanVideoProvider |
| `agentos/studios/video/video_assembler.py` | Независимая CPU-сборка вертикального ролика в рабочей папке задачи. | _RENDERED, _SUBTITLES, _DIRECTORY_FLAGS, VideoAssemblyError, VideoAssemblyTimeout, VideoAssemblyCancelled, VideoExport, VideoAssemblyResult, assemble_video |
| `agentos/studios/video/video_pipeline.py` | Пилотный исполнитель видеозаданий: до трёх роликов за один локальный запуск. | MAX_JOBS, INPUTS, EXPORT, MANIFEST, REPORT, WORKER_TIMEOUT, ToolsSpec, WanSpec, SceneSpec, ExportSpec |
| `agentos/studios/video/video_series.py` | Окна, попытки и просмотр видеосерий поверх основной очереди панели. | MAX_SERIES_ITEMS, ACTIVE, RETRY_CODES, SeriesWindow, SeriesResume, SeriesReview, window_fields, queue_phase, VideoSeries |
| `agentos/studios/video/video_worker.py` | Долгоживущий процесс озвучки и распознавания речи. | SAMPLE_RATE, ASR_RATE, SILERO_CIS_FILE, SILERO_CIS_SHA256, SILERO_CIS_VOICE, silero_cis_verified, timestamp, authored_captions, russian_speech_text, pyav_conflict |
| `agentos/tools/__init__.py` | Слой инструментов Agent-OS. | build_executor, build_registry |
| `agentos/tools/base.py` | Контракт инструментов и реестр. | ToolError, ToolResult, Tool, ERROR_LINE, truncate, ToolRegistry |
| `agentos/tools/fs.py` | Файловые инструменты: чтение, запись, точечная правка, список, поиск, карта репозитория. | MAX_READ_BYTES, MAX_SEARCH_FILE_BYTES, ReadFileArgs, WriteFileArgs, EditFileArgs, ListDirArgs, SearchArgs, RepoMapArgs, register_fs_tools |
| `agentos/tools/gitsnap.py` | Git-снапшоты рабочей папки, хранимые вне монтируемого в Docker дерева. | _REF_RE, _PROTECTED, Snapshots, GitLogArgs, GitDiffArgs, register_git_tools |
| `agentos/tools/sandbox.py` | Выполнение команд: Docker-песочница (по умолчанию) или локально (без изоляции). | ExecResult, docker_command, image_present, Executor, LocalExecutor, WARM_PREFIX, WARM_KEEPER, WARM_WRAPPER, DockerExecutor, image_for_stack |
| `agentos/tools/workspace.py` | Рабочая папка задачи: файловые инструменты не выходят за её границы. | IGNORED_DIRS, PUBLIC_ENV_TEMPLATES, is_ignored_dir, Workspace |
