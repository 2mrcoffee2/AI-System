// Раздел «Код»: форма задачи, ход выполнения, подтверждения, перенос в Windows, отчёт.
import {
  ACTIVE, FAILED, api, applyDraftChoices, currentProject, el, emit, fmtDateTime, fmtDuration, fmtTime, guardedButton, icon, on, recordDraft,
  openTask, postJson, projectQuery, queueReasons, refreshQueue, showError, state, statusLabel, toast, watchEvents,
} from './panel.js';
import {showQueued} from './activity.js';
import {confirmAction} from './dialog.js';
import {openSystem} from './system.js';

const ERRORS = {
  ApprovalExpired: ['Срок подтверждения истёк.', 'Действие не выполнялось.', 'Поставьте задачу снова и ответьте на запрос.'],
  OllamaUnavailable: ['Ollama не отвечает.', 'Модель недоступна из WSL.', 'Запустите Ollama в Windows и проверьте раздел «Система».'],
  OllamaTimeout: ['Истёк тайм-аут Ollama.', 'Модель отвечала слишком долго.', 'Выберите роль полегче или увеличьте тайм-аут в config.local.yaml.'],
  ModelNotInstalled: ['Модель роли не установлена.', 'Ollama не нашла модель.', 'Выполните ollama pull для модели из раздела «Система».'],
  ToolError: ['Инструмент или Docker не начал операцию.', 'Нет образа, доступа к папке или ошибка команды.', 'Проверьте журнал и раздел «Система».'],
};
const STATUS_EXPLAIN = {
  verify_failed: ['Проверка результата не пройдена.', 'Тесты или команда проверки завершились ошибкой.', 'Откройте отчёт и журнал, уточните задачу и поставьте снова.'],
  unverified: ['Проверка не задана.', 'В проекте нет команды проверки (npm test, Makefile, CMake, Cargo) — результат не засчитан.', 'Попросите агента добавить тесты и скрипт проверки или укажите команду в «Дополнительно».'],
  interrupted: ['Выполнение прервано.', 'Панель остановилась во время действия.', 'Проверьте файлы и журнал перед повторным запуском.'],
  budget_steps: ['Достигнут лимит шагов.', 'Агенту не хватило шагов.', 'Увеличьте лимит в «Дополнительно» или разбейте задачу.'],
  budget_time: ['Истекло время задачи.', 'Превышен бюджет времени.', 'Увеличьте время в «Дополнительно».'],
  context_exhausted: ['Контекст модели исчерпан.', 'История шагов не помещается в контекст.', 'Сократите задачу или используйте роль heavy.'],
  stuck: ['Агент зациклился.', 'Одинаковые действия повторялись.', 'Уточните критерии приёмки.'],
  gave_up: ['Агент остановился.', 'Модель не нашла решения.', 'Уточните задачу или выберите другую роль.'],
};
const TOOL_ACTIONS = {run_command: 'выполнить команду', write_file: 'записать файл', edit_file: 'изменить файл',
  web_search: 'веб-поиск', web_fetch: 'загрузить страницу', study_library: 'изучить библиотеку',
  request_dependency: 'установить зависимость'};

const ui = {};
let task = null, taskId = null, controller = null, pollTimer = null, refreshTimer = null, journal = [];
let syncPlan = null, rejectedDigest = null, syncResult = null, syncProblem = null, syncVersion = 0;
let tab = 'report', filesPath = '';
let chatId = null, chatTimer = null, estimateCache = new Map(), lastStatus = null;
let historyVersion = 0, chats = [], historyTasks = [], chatSubmitting = false;

export function mount(form, work) {
  buildForm(form);
  ui.progress = el('section', {class: 'card code-progress', 'aria-labelledby': 'progress-title'});
  ui.approval = el('div');
  ui.sync = el('div');
  ui.progressDetails = el('section', {class: 'card code-details', hidden: true});
  ui.tabs = el('section', {class: 'card'});
  ui.bubble = el('p', {class: 'task-bubble', hidden: true});
  ui.history = document.getElementById('studio-history');
  ui.chatDock = document.getElementById('studio-chat-dock');
  work.append(ui.bubble, el('div', {class: 'code-summary'}, ui.progress, ui.approval, ui.sync), ui.progressDetails, ui.tabs);
  renderProgress();
  renderTabs();
  on('project', () => { refreshSync(); estimate(); refreshHistory(); });
  on('section', name => { if (name === 'code') renderTabs(); });
  on('open-task', detail => {
    if (detail.kind === 'chat') { openChat(detail.chatId); return; }
    if (detail.kind === 'code') selectTask(detail.id).then(() => {
      if (task?.id !== detail.id) return;
      if (detail.report) {
        tab = 'report';
        renderTabs();
        ui.tabs.scrollIntoView({block: 'nearest'});
        ui.tabs.querySelector('#tab-report')?.focus({preventScroll: true});
        recordDraft('code');
      }
      if (!detail.approval) return;
      const title = document.getElementById('approval-title');
      title?.scrollIntoView({block: 'center'});
      title?.focus({preventScroll: true});
    });
  });
}

export function draftSelection() { return {taskId, tab, chatId}; }
export function draftField(field) { if (field === ui.stack) updateStackHint(); }
export function resetDraft() {
  stopWatching();
  task = taskId = chatId = lastStatus = syncPlan = rejectedDigest = syncResult = syncProblem = null;
  syncVersion++;
  tab = 'report'; filesPath = '';
  historyVersion++; chats = []; historyTasks = [];
  renderHistory();
  reportFor = reportData = null;
  updateStackHint();
  renderAll(); renderTabs(); renderSync();
}
export function restoreDraft(value) {
  ui.projectStack = 'code-stack' in value ? null : currentProject()?.stack;
  if ([...ui.stack.options].some(option => option.value === ui.projectStack)) {
    ui.stack.value = ui.projectStack;
    ui.projectStack = null;
    updateStackHint();
  }
  tab = TABS.some(([key]) => key === value.tab) ? value.tab : 'report';
  chatId = typeof value.chatId === 'string' ? value.chatId : null;
  renderTabs();
  selectLatest(value.taskId);
}

/* ---------- Форма ---------- */

function select(id, options, value) {
  const node = el('select', {id}, options.map(([key, label]) => el('option', {value: key, text: label})));
  node.value = value;
  return node;
}

function buildForm(root) {
  ui.request = el('textarea', {id: 'code-request', maxlength: '20000', placeholder: 'Например: добавь в shop экспорт заказов в CSV с тестами'});
  ui.criteria = el('textarea', {id: 'code-criteria', class: 'short', maxlength: '4000', placeholder: 'pytest проходит; README описывает запуск'});
  // Список стеков приходит из реестра backend (GET /stacks); до ответа доступен только стек по умолчанию.
  ui.stack = select('code-stack', [['python', 'Python']], 'python');
  ui.autonomy = select('code-autonomy', [['ask-risky', 'Рискованные'], ['ask-always', 'Все действия'], ['autonomous-in-sandbox', 'Автономно в Docker']], 'ask-risky');
  ui.role = select('code-role', [['coder', 'coder'], ['fast', 'fast'], ['heavy', 'heavy']], 'coder');
  ui.verify = el('input', {id: 'code-verify', value: 'auto', maxlength: '500', spellcheck: 'false'});
  ui.steps = el('input', {id: 'code-steps', type: 'number', min: '1', max: '100', value: '24'});
  ui.timeout = el('input', {id: 'code-timeout', type: 'number', min: '10', max: '604800', value: '28800'});
  ui.mode = select('code-mode', [['confidential', 'Закрытый'], ['open', 'Открытый']], 'confidential');
  ui.modeField = el('label', {class: 'field', for: 'code-mode'}, el('span', {text: 'Режим задачи без проекта'}), ui.mode);
  ui.unityVersion = el('input', {id: 'code-unity-version', value: '2022.3', maxlength: '20', spellcheck: 'false',
    placeholder: '2022.3.20f1', pattern: '\\d{4}\\.\\d{1,2}(\\.\\d{1,3}[abfp]\\d{1,3})?'});
  ui.unityField = el('label', {class: 'field', for: 'code-unity-version', hidden: true},
    el('span', {text: 'Версия Unity'}), ui.unityVersion);
  ui.stackHint = el('p', {class: 'hint', id: 'code-stack-hint', 'aria-live': 'polite', hidden: true});
  ui.stack.setAttribute('aria-describedby', 'code-stack-hint');
  ui.stack.addEventListener('change', updateStackHint);
  ui.submit = el('button', {type: 'submit', class: 'btn btn-primary', text: 'Поставить в очередь'});
  ui.repository = el('input', {id:'code-repository', placeholder:'/home/mrc/projects/my-app', maxlength:'1000'});
  ui.estimate = el('span', {class: 'hint', text: '≈ —', title: 'Оценка по последним завершённым задачам проекта'});
  const formNode = el('form', {class: 'card form-card', 'aria-labelledby': 'code-form-title', onsubmit: submit},
    el('h2', {class: 'card-title', id: 'code-form-title', text: 'Новая задача'}),
    el('label', {class: 'field', for: 'code-request'}, el('span', {text: 'Что сделать'}), ui.request),
    el('div', {class: 'grid-2'},
      el('label', {class: 'field', for: 'code-stack'}, el('span', {text: 'Стек'}), ui.stack),
      el('label', {class: 'field', for: 'code-autonomy'}, el('span', {text: 'Подтверждения'}), ui.autonomy)),
    ui.stackHint, ui.unityField,
    el('label', {class: 'field', for: 'code-criteria'}, el('span', {text: 'Критерии приёмки'}), ui.criteria),
    el('details', {class: 'more'}, el('summary', {text: 'Дополнительно'}),
      el('div', {class: 'stack'},
        el('label', {class:'field', for:'code-repository'},
          el('span', {text:'Спринт в изолированной копии WSL-репозитория'}), ui.repository),
        el('div', {class: 'grid-2'},
          el('label', {class: 'field', for: 'code-role'}, el('span', {text: 'Роль модели'}), ui.role),
          el('label', {class: 'field', for: 'code-verify'}, el('span', {text: 'Проверка (auto или команда)'}), ui.verify)),
        el('div', {class: 'grid-2'},
          el('label', {class: 'field', for: 'code-steps'}, el('span', {text: 'Лимит шагов'}), ui.steps),
          el('label', {class: 'field', for: 'code-timeout'}, el('span', {text: 'Время, с'}), ui.timeout)),
        ui.modeField)),
    el('div', {class: 'submit-row'}, ui.submit, ui.estimate));
  root.append(formNode);
  ui.request.addEventListener('keydown', event => {
    if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
      event.preventDefault();
      if (!ui.submit.disabled) formNode.requestSubmit(ui.submit);
    }
  });
  on('connected', () => {
    loadStacks();
    for (const option of ui.role.options) option.disabled = state.roles[option.value] === false;
    if (ui.role.selectedOptions[0]?.disabled) ui.role.value = [...ui.role.options].find(option => !option.disabled)?.value || 'coder';
  });
  on('project', () => { ui.modeField.hidden = Boolean(state.projectId); });
}

async function loadStacks() {
  try {
    const registry = await api('/stacks');
    const previous = ui.stack.value;
    state.stacks = registry;
    ui.stack.replaceChildren(...registry.stacks.map(item => el('option', {value: item.name, text: item.title})));
    const desired = ui.projectStack || previous;
    ui.stack.value = registry.stacks.some(item => item.name === desired) ? desired : registry.default;
    ui.projectStack = null;
    if (registry.unity?.version && ui.unityVersion.value === '2022.3') ui.unityVersion.value = registry.unity.version;
    applyDraftChoices('code');
  } catch { /* старый backend без /stacks: остаётся стек по умолчанию */ }
  updateStackHint();
}

/** Подсказка о проверке стека; для Unity — источник ссылочных сборок и поле версии. */
function updateStackHint() {
  const stack = ui.stack.value;
  const unity = stack === 'unity';
  ui.unityField.hidden = !unity;
  ui.stackHint.hidden = !['unity', 'csharp'].includes(stack);
  if (stack === 'csharp') {
    ui.stackHint.textContent = 'Проверка: dotnet build -warnaserror и dotnet test в контейнере без сети; пакеты только из офлайн-источника образа.';
  } else if (unity) {
    const refs = state.stacks?.unity?.references;
    const source = !refs ? 'источник ссылок неизвестен (нет ответа /stacks)'
      : refs.source === 'unity' ? 'ссылки: каталог Unity (только чтение)'
        : 'Unity-сборки не найдены: проверка по упрощённым заглушкам UnityEngine (' + refs.detail + ')';
    ui.stackHint.textContent = source + '. Проверяется только компиляция; поведение в игре не проверяется.';
  }
}

async function submit(event) {
  event.preventDefault();
  const request = ui.request.value.trim();
  if (!request) { ui.request.focus(); toast('Опишите, что сделать', 'error'); return; }
  ui.submit.disabled = true;
  const project = state.projectId;
  try {
    const created = await postJson('/tasks', {
      request, criteria: ui.criteria.value, mode: project ? currentProject()?.privacy || 'confidential' : ui.mode.value,
      role: ui.role.value, verify: ui.verify.value || 'auto', project_id: project, stack: ui.stack.value,
      autonomy: ui.autonomy.value, max_steps: Number(ui.steps.value) || 24,
      repository: ui.repository.value.trim() || null,
      timeout_s: Number(ui.timeout.value) || 28800, chat_id: chatId,
      unity_version: ui.stack.value === 'unity' ? ui.unityVersion.value.trim() || null : null,
    });
    if (project === state.projectId) {
      ui.request.value = ''; ui.criteria.value = '';
      recordDraft('code');
    }
    toast('Задача поставлена в очередь');
    showQueued(created.id);
    refreshQueue();
    if (project === state.projectId) { selectTask(created.id); refreshHistory(); }
  } catch (error) { showError(error); }
  finally { ui.submit.disabled = false; }
}

async function estimate() {
  const key = state.projectId || 'none';
  if (estimateCache.has(key)) { ui.estimate.textContent = estimateCache.get(key); return; }
  ui.estimate.textContent = '≈ —';
  try {
    const params = projectQuery(new URLSearchParams({kind: 'code', status: 'done', limit: '5'}));
    const done = await api('/tasks?' + params);
    const details = await Promise.all(done.map(item => api('/tasks/' + item.id).catch(() => null)));
    const durations = details.filter(Boolean).map(item => (Date.parse(item.last_activity) - Date.parse(item.created)) / 1000)
      .filter(value => Number.isFinite(value) && value > 0).sort((a, b) => a - b);
    const text = durations.length ? '≈ ' + fmtDuration(durations[Math.floor(durations.length / 2)]) : '≈ —';
    estimateCache.set(key, text);
    if (key === (state.projectId || 'none')) ui.estimate.textContent = text;
  } catch { /* оценка необязательна */ }
}

/* ---------- Выбор задачи и поток событий ---------- */

async function selectLatest(saved) {
  stopWatching();
  task = null; taskId = null; renderAll();
  if (!state.connected) return;
  const project = state.projectId;
  try {
    const params = projectQuery(new URLSearchParams({kind: 'code', limit: '10'}));
    const tasks = await api('/tasks?' + params);
    if (project !== state.projectId || taskId) return;
    const pick = tasks.find(item => item.id === saved) || tasks.find(item => ACTIVE.includes(item.status)) || tasks[0];
    if (pick) await selectTask(pick.id);
  } catch (error) { showError(error); }
}

function stopWatching() {
  controller?.abort(); controller = null;
  clearInterval(pollTimer); clearTimeout(refreshTimer);
  journal = [];
}

async function selectTask(id) {
  stopWatching();
  taskId = id; task = null; lastStatus = null;
  emit('task-selection');
  renderHistory();
  recordDraft('code');
  const active = new AbortController();
  controller = active;
  await refreshTask(active);
  if (controller !== active) return;
  pollTimer = setInterval(() => {
    if (task && ACTIVE.includes(task.status) && !document.hidden) refreshTask(active);
  }, 4000);
  watchEvents(id, active.signal, batch => {
    for (const event of batch) {
      journal.push(event);
    }
    journal = journal.slice(-200);
    renderJournalTail();
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(() => refreshTask(active), 500);
  });
}

async function refreshTask(active) {
  if (!active || controller !== active || !taskId) return;
  const id = taskId;
  try {
    const [detail, steps] = await Promise.all([
      api('/tasks/' + encodeURIComponent(id), {signal: active.signal}),
      api('/tasks/' + encodeURIComponent(id) + '/steps', {signal: active.signal}).catch(() => null),
    ]);
    if (controller !== active || taskId !== id || (detail.project_id || null) !== state.projectId) return;
    const previous = lastStatus;
    task = detail; task.steps = steps; lastStatus = detail.status;
    renderAll();
    if (previous && previous !== detail.status && !ACTIVE.includes(detail.status)) {
      refreshQueue(); refreshSync(); estimateCache.delete(state.projectId || 'none');
      refreshHistory();
      if (tab === 'report') loadReport();
    }
  } catch (error) { if (controller === active) showError(error); }
}

/* ---------- Отрисовка ---------- */

let tabsTask = undefined;
function renderAll() {
  renderProgress(); renderApproval();
  // Вкладки перестраиваются только при смене задачи; отчёт кэшируется по статусу.
  if (tabsTask !== (task?.id || null)) { tabsTask = task?.id || null; if (tab !== 'chat') renderTabs(); }
  else if (tab === 'report') loadReport();
  updateStudioContext();
}

function updateStudioContext() {
  const step = task?.steps?.findLast(item => ['running', 'waiting'].includes(item.outcome));
  const chat = chats.find(item => item.id === chatId);
  emit('studio-context', tab === 'chat' ? {mode:'Чат', id:chatId, title:chat?.title}
    : {mode:'Задача с инструментами', id:task?.id, status:task && statusLabel(task.status),
      title:task?.request, stage:step?.title,
      steps: task?.steps?.length ? task.steps.filter(item => item.outcome === 'done').length + ' из ' + task.steps.length : null});
}

async function refreshHistory() {
  if (!state.connected) return;
  const project = state.projectId, version = ++historyVersion;
  const params = projectQuery(new URLSearchParams({kind:'code', limit:'12'}));
  const [tasks, dialogs] = await Promise.allSettled([
    api('/tasks?' + params), api('/chats?' + params),
  ]);
  if (version !== historyVersion || project !== state.projectId) return;
  historyTasks = tasks.status === 'fulfilled' ? tasks.value : [];
  chats = dialogs.status === 'fulfilled' ? dialogs.value : [];
  renderHistory(tasks.status === 'rejected' || dialogs.status === 'rejected');
  updateStudioContext();
}

function renderHistory(incomplete = false) {
  const row = (title, meta, selected, run) => el('button', {type:'button', class:'studio-history-row',
    title, 'aria-current':String(selected), onclick:run}, el('strong', {text:title}), el('small', {text:meta}));
  ui.history.replaceChildren(
    el('div', {class:'studio-history-label', text:'История задач'}),
    ...historyTasks.map(item => row(item.request, statusLabel(item.status) + ' · ' + fmtDateTime(item.created),
      item.id === taskId && tab !== 'chat', () => { emit('studio-history-selection'); openStudioTab('report'); selectTask(item.id); })),
    el('div', {class:'studio-history-label', text:'Диалоги'}),
    ...chats.map(item => row(item.title, fmtDateTime(item.updated), item.id === chatId && tab === 'chat',
      () => openChat(item.id))),
    ...(incomplete ? [el('p', {class:'hint', text:'Часть истории недоступна.'})] : []),
    ...(!incomplete && !chats.length && !historyTasks.length ? [el('p', {class:'hint', text:'В этом проекте пока нет записей.'})] : []),
    el('button', {type:'button', class:'btn btn-outline btn-small studio-history-all', text:'Вся история задач',
      onclick:() => emit('studio-history-all')}));
}

function openChat(id) {
  emit('studio-history-selection');
  chatId = id;
  openStudioTab('chat');
}

export function newStudioTask() {
  if (tab === 'chat') {
    openChat(null);
    ui.chatDock.querySelector('textarea')?.focus();
    return;
  }
  stopWatching();
  taskId = task = lastStatus = null;
  ui.request.value = '';
  emit('task-selection');
  openStudioTab('report');
  renderAll();
  ui.request.focus();
}

function pillFor(status, queue) {
  if (status === 'awaiting_approval') return el('span', {class: 'pill pill-wait', text: 'Ждёт вашего решения'});
  if (status === 'running' || status === 'cancel_requested') return el('span', {class: 'pill pill-run', text: statusLabel(status)});
  if (status === 'queued') return el('span', {class: 'pill pill-idle', text: 'В очереди: ' + (queueReasons[queue?.reason] || 'ждёт своей очереди')});
  if (status === 'done' || status === 'completed') return el('span', {class: 'pill pill-done', text: 'Готово'});
  if (FAILED.includes(status)) return el('span', {class: 'pill pill-error', text: status === 'error' || status === 'failed' ? 'Ошибка' : statusLabel(status)});
  return el('span', {class: 'pill pill-idle', text: statusLabel(status)});
}

function taskPipeline() {
  const stage = task.current_action?.stage;
  const progress = task.status === 'done' ? 4 : ['verify', 'test', 'critic'].includes(stage) ? 2
    : stage && stage !== 'plan' || task.plan ? 1 : 0;
  return el('div', {class: 'task-pipeline', 'aria-label': 'Этапы выполнения'}, ['План', 'Разработка', 'Проверка', 'Готово']
    .map((label, index) => el('span', {class: index < progress ? 'done' : index === progress ? 'current' : '',
      'aria-current': index === progress ? 'step' : null, text: label})));
}

function renderProgress() {
  ui.bubble.hidden = !task;
  ui.bubble.textContent = task?.request || '';
  ui.progressDetails.hidden = !task;
  const head = el('div', {class: 'card-head'}, el('h2', {class: 'card-title', id: 'progress-title', text: 'Ход задачи'}));
  const status = el('div', {'aria-live': 'polite', 'aria-atomic': 'true'});
  head.append(status);
  if (!task) {
    ui.progress.replaceChildren(head, el('p', {class: 'empty', text: state.connected
      ? 'В этом проекте пока нет задач. Опишите задачу внизу и нажмите «Отправить».'
      : 'Подключитесь к панели, чтобы увидеть задачи.'}));
    return;
  }
  status.append(pillFor(task.ui_status === 'blocked' ? 'blocked' : task.status, task.queue));
  const cancel = ['queued', 'running', 'awaiting_approval', 'interrupted'].includes(task.status)
    ? el('button', {type: 'button', class: 'btn btn-outline btn-small', text: task.status === 'queued' ? 'Убрать из очереди' : 'Отменить',
      onclick: cancelTask}) : null;
  head.querySelector('h2').replaceChildren('Задача ' + task.id.slice(0, 8),
    el('span', {class: 'task-project', text: currentProject() ? ' · ' + currentProject().name : ''}));
  head.append(el('span', {class: 'task-timestamp small muted', text: fmtDateTime(task.created)}), ...(cancel ? [cancel] : []));
  if (cancel) {
    const label = cancel.textContent;
    cancel.classList.add('task-stop');
    cancel.setAttribute('aria-label', label);
    cancel.title = label;
    cancel.replaceChildren(icon('stop'), el('span', {text: label}));
  }
  const nodes = [head, taskPipeline()];
  if (task.sprint) {
    const sprint = task.sprint;
    const resume = ['failed','interrupted','cancelled'].includes(task.status);
    const diagnosis = el('textarea',{id:'code-resume-diagnosis',rows:2,maxlength:2000,
      value:sprint.resume_evidence || ''});
    nodes.push(el('section', {class:'card'},
      el('h3',{class:'card-title',text:'Спринт · ' + sprint.phase}),
      el('p',{class:'hint',text:sprint.source.path + ' · ' + sprint.source.base}),
      el('p',{class:'hint',text:'Рабочая копия · ' + (sprint.checkpoint || sprint.root)}),
      ...(sprint.steps || []).map(row => el('p',{class:'hint', text:row.id + ' · ' + row.title + ' · ' + row.status
        + (row.attempts?.length ? ' · ' + row.attempts.at(-1).model : '')})),
      sprint.integration_repair ? el('p',{class:'hint',text:'Исправление интеграции · ' +
        sprint.integration_repair.status + ' · ' + sprint.integration_repair.attempts.length + ' попыток'}) : null,
      sprint.reason ? el('p',{role:'alert',text:sprint.reason}) : null,
      sprint.patch ? el('p',{class:'hint',text:'Дифф · ' + sprint.patch}) : null,
      resume ? el('label',{class:'field',for:'code-resume-diagnosis'},
        el('span',{text:'Диагностика для возобновления (необязательно)'}),diagnosis) : null,
      resume ?
        el('button',{type:'button',class:'btn btn-outline',text:'Продолжить спринт',onclick:async () => {
          try { await postJson('/tasks/' + encodeURIComponent(task.id) + '/sprint-resume', {evidence:diagnosis.value}); refreshQueue(); }
          catch(error) { showError(error); }
        }}) : null));
  }
  const step = (task.steps || []).findLast(item => item.outcome === 'running' || item.outcome === 'waiting');
  if (step) nodes.push(el('div', {class: 'task-now'},
    el('span', {class: 'dot active'}), el('span', {text: [step.title, step.meta].filter(Boolean).join(' · ')})));
  if (task.ui_status === 'blocked' && task.current_action?.reason) nodes.push(el('p', {class: 'hint', text: task.current_action.reason}));
  const detailsNodes = [el('details', {class: 'more',
    open: ui.progressDetails.dataset.task !== task.id || Boolean(ui.progressDetails.querySelector('details[data-steps][open]')),
    'data-steps': ''}, el('summary', {text: 'Этапы выполнения'}), timeline())];
  ui.progressDetails.dataset.task = task.id;
  const explain = explainBlock();
  if (explain) nodes.push(explain);
  if (task.plan) detailsNodes.unshift(el('details', {class: 'more'}, el('summary', {text: 'План, сформированный моделью'}), el('pre', {text: task.plan})));
  ui.journalTail = el('pre', {text: journalText() || 'Событий пока нет'});
  detailsNodes.push(el('details', {class: 'more'}, el('summary', {text: 'Сырой журнал событий'}), ui.journalTail));
  const opened = new Set([...ui.progressDetails.querySelectorAll('details[open] > summary')].map(node => node.textContent));
  ui.progress.replaceChildren(...nodes);
  ui.progressDetails.replaceChildren(...detailsNodes);
  for (const details of ui.progressDetails.querySelectorAll('details')) {
    if (opened.has(details.querySelector('summary').textContent)) details.open = true;
  }
}

function timeline() {
  const list = el('ol', {class: 'timeline'});
  const add = (dot, title, meta, time) => list.append(el('li', {class: 'step'},
    el('span', {class: 'dot lg ' + dot}), el('div', {}, el('div', {class: 'step-title', text: title}),
      meta ? el('div', {class: 'step-meta', text: meta}) : null),
    el('span', {class: 'step-time', text: time || ''})));
  add('done', 'Задача принята', task.criteria ? 'критерии: ' + task.criteria.slice(0, 160) : null, fmtTime(task.created));
  const steps = task.steps || [];
  // Короткая лента держит карточку подтверждения в пределах экрана; полный список во вкладке «Журнал».
  for (const step of steps.slice(-8)) {
    const dot = {done: 'done', running: 'running', waiting: 'waiting', failed: 'failed', unknown: 'failed'}[step.outcome] || 'idle';
    const took = step.started && step.ended ? fmtDuration((Date.parse(step.ended) - Date.parse(step.started)) / 1000) : '';
    add(dot, step.title, [step.meta, step.outcome === 'unknown' ? 'исход неизвестен' : '', took].filter(Boolean).join(' · '), fmtTime(step.started));
  }
  if (steps.length > 8) list.children[0].after(el('li', {class: 'hint', text: '… ещё ' + (steps.length - 8) + ' шагов, полный список во вкладке «Журнал»'}));
  if (task.status === 'queued') add('idle', 'В очереди', queueReasons[task.queue?.reason] || 'ждёт своей очереди', fmtTime(task.queue?.last_poll_at));
  if (task.status === 'awaiting_approval') add('waiting', 'Ждёт подтверждения', task.approvals?.[0]?.name || '', '');
  if (task.status === 'done') add('done', 'Готово', 'проверка пройдена', fmtTime(task.last_activity));
  if (FAILED.includes(task.status)) add('failed', statusLabel(task.status), task.error_type || '', fmtTime(task.last_activity));
  if (task.status === 'cancelled') add('idle', 'Отменено', '', fmtTime(task.last_activity));
  return list;
}

function explainBlock() {
  let parts = null, warn = false;
  if (['error', 'failed'].includes(task.status)) parts = ERRORS[task.error_type] || ['Выполнение завершилось ошибкой' + (task.error_type ? ' (' + task.error_type + ')' : '') + '.', 'Подробности в журнале.', 'Откройте журнал, исправьте причину и поставьте задачу снова.'];
  else if (STATUS_EXPLAIN[task.status]) parts = STATUS_EXPLAIN[task.status];
  else if (task.status === 'queued' && task.queue?.blocker) {
    warn = true;
    parts = ['Задача ждёт.', (queueReasons[task.queue.reason] || 'очередь занята') + ': ' + task.queue.blocker.id.slice(0, 8) + '.', 'Ответьте на подтверждение той задачи или дождитесь её завершения.'];
  }
  if (!parts) return null;
  const block = el('div', {class: 'explain' + (warn ? ' warn' : ''), role: warn ? null : 'alert'},
    el('div', {}, el('b', {text: 'Что случилось: '}), parts[0]),
    el('div', {}, el('b', {text: 'Почему: '}), parts[1]),
    el('div', {}, el('b', {text: 'Что делать: '}), parts[2]));
  if (['ToolError', 'OllamaUnavailable', 'ModelNotInstalled'].includes(task.error_type)) {
    block.append(el('div', {}, el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Открыть «Система»', onclick: () => openSystem()})));
  }
  if (task.queue?.blocker) {
    const blocker = task.queue.blocker;
    block.append(el('div', {}, el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Открыть блокирующую задачу',
      onclick: () => openTask(blocker).catch(showError)})));
  }
  return block;
}

async function cancelTask() {
  if (!task) return;
  const {id, status} = task;
  const queued = status === 'queued';
  const message = queued ? 'Убрать задачу из очереди?' : 'Отменить задачу? Уже выполняемая команда завершится на безопасной границе.';
  if (!await confirmAction(queued ? 'Удаление из очереди' : 'Отмена задачи', message)) return;
  try { await api('/tasks/' + encodeURIComponent(id) + '/cancel', {method: 'POST'}); refreshTask(controller); refreshQueue(); }
  catch (error) { showError(error); }
}

function journalText() {
  return journal.map(event => '#' + event.sequence + ' ' + fmtTime(event.timestamp) + ' ' + event.component + ' ' + String(event.payload).slice(0, 400)).join('\n');
}
function renderJournalTail() {
  if (ui.journalTail) { ui.journalTail.textContent = journalText() || 'Событий пока нет'; ui.journalTail.scrollTop = ui.journalTail.scrollHeight; }
}

/* ---------- Подтверждение ---------- */

let approvalKey = '', approvalTimer = null;
function renderApproval() {
  const approval = task?.status === 'awaiting_approval' ? task.approvals?.[0] : null;
  const key = approval ? approval.approval_id : '';
  if (key === approvalKey) return;
  approvalKey = key;
  clearInterval(approvalTimer);
  if (!approval) { ui.approval.replaceChildren(); return; }
  const args = {...approval.arguments};
  const diff = args.preview_diff; delete args.preview_diff; delete args.workspace_revision;
  const target = args.cmd || args.path || args.query || args.url || '';
  const timer = el('span', {class: 'card-sub'});
  // Возраст считаем от ответа сервера, чтобы не зависеть от часов браузера.
  const shownAt = Date.now();
  const tick = () => {
    const passed = (Date.now() - shownAt) / 1000;
    const waited = (Number(approval.age_s) || 0) + passed;
    const left = Number(approval.reapprove_in_s);
    timer.textContent = 'запрос ждёт ' + (fmtDuration(waited) || '0 с') + (Number.isFinite(left)
      ? (left - passed > 0 ? ' · повторное подтверждение через ' + fmtDuration(left - passed) : ' · устарел, подтвердите заново')
      : '');
  };
  tick(); approvalTimer = setInterval(tick, 1000);
  const decide = approved => async () => {
    try {
      await postJson('/tasks/' + task.id + '/approve', {approval_id: approval.approval_id, approved});
      toast(approved ? 'Действие разрешено' : 'Действие отклонено');
      approvalKey = ''; ui.approval.replaceChildren();
      refreshTask(controller);
    } catch (error) {
      if (error.status === 409) {
        // Запрос устарел (24 часа или изменились файлы): задача создаст новый.
        toast(error.message.replace(/ \(HTTP 409\)$/, ''), 'error');
        approvalKey = ''; ui.approval.replaceChildren();
        refreshTask(controller);
      } else showError(error);
    }
  };
  ui.approval.replaceChildren(el('section', {class: 'card card-warn', role: 'region', 'aria-labelledby': 'approval-title'},
    el('div', {class: 'card-head'},
      el('h2', {class: 'card-title', id: 'approval-title', tabindex: '-1', text: 'Требуется подтверждение: ' + (TOOL_ACTIONS[approval.name] || approval.name)}), timer),
    target ? el('pre', {class: 'code-block', text: target}) : null,
    el('details', {class: 'more', open: !target}, el('summary', {text: 'Все аргументы'}), el('pre', {text: JSON.stringify(args, null, 2)})),
    diff ? el('details', {class: 'more', open: true}, el('summary', {text: 'Изменения файла'}), diffView(diff)) : null,
    el('div', {class: 'actions'},
      guardedButton('Разрешить', 'btn btn-primary', decide(true)),
      guardedButton('Отклонить', 'btn btn-outline', decide(false)),
      el('span', {class: 'hint', text: 'Enter не нажимает эти кнопки. Если файлы проекта изменятся или пройдёт 24 часа, задача спросит заново.'}))));
  ui.approval.querySelectorAll('pre').forEach(node => { node.style.marginBottom = '10px'; });
}

function diffView(text) {
  const pre = el('pre');
  for (const line of String(text).split('\n')) {
    const cls = line.startsWith('+++') || line.startsWith('---') ? 'diff-hunk' : line.startsWith('+') ? 'diff-add'
      : line.startsWith('-') ? 'diff-del' : line.startsWith('@@') ? 'diff-hunk' : '';
    pre.append(el('span', {class: cls, text: line + '\n'}));
  }
  return pre;
}

/* ---------- Перенос в Windows ---------- */

async function refreshSync() {
  const project = currentProject(), version = ++syncVersion;
  syncPlan = syncProblem = null;
  if (!project || project.mode_sync !== 'mirror' || !state.connected) { renderSync(); return; }
  try {
    const plan = await api('/projects/' + encodeURIComponent(project.id) + '/changes');
    if (version !== syncVersion || project.id !== state.projectId) return;
    syncPlan = plan.changes.length && plan.digest !== rejectedDigest ? plan : null;
  } catch (error) {
    if (version !== syncVersion || project.id !== state.projectId) return;
    if (error.code === 'project_path_missing') syncProblem = error.message;
    else if (error.status !== 409) showError(error);
  }
  renderSync();
}

function counts(changes) {
  let added = 0, removed = 0;
  for (const change of changes) {
    for (const line of String(change.diff || '').split('\n')) {
      if (line.startsWith('+') && !line.startsWith('+++')) added++;
      else if (line.startsWith('-') && !line.startsWith('---')) removed++;
    }
  }
  return {added, removed};
}

function renderSync() {
  const project = currentProject();
  const nodes = [];
  if (syncProblem) nodes.push(el('section', {class: 'card card-warn', 'aria-labelledby': 'sync-title'},
    el('h2', {class: 'card-title', id: 'sync-title', text: 'Изменения перед переносом в Windows'}),
    el('p', {role: 'status', text: syncProblem}),
    el('button', {type: 'button', class: 'btn btn-outline', text: 'Проверить папку снова', onclick: refreshSync})));
  if (syncResult && syncResult.projectId === state.projectId) {
    const result = syncResult.result;
    nodes.push(el('section', {class: 'card'},
      el('div', {class: 'card-head'}, el('h2', {class: 'card-title', text: 'Перенос в Windows завершён'}),
        el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Скрыть', onclick: () => { syncResult = null; renderSync(); }})),
      el('p', {text: 'Применено файлов: ' + result.applied + '. Удалённые файлы перенесены в .agentos-trash/.'}),
      result.conflicts.length ? el('div', {class: 'explain warn'},
        el('b', {text: 'Конфликт файлов: ' + result.conflicts.length}),
        el('span', {text: 'Эти файлы изменились в Windows после копирования. Ваша версия не тронута, версия агента сохранена рядом с суффиксом .agentos-conflict-…'}),
        el('ul', {class: 'file-list'}, result.conflicts.map(path => el('li', {class: 'modify', text: path})))) : null));
  }
  if (syncPlan && project) {
    const {added, removed} = counts(syncPlan.changes);
    const marks = {add: ['+', 'add', 'новый'], modify: ['~', 'modify', 'изменён'], delete: ['−', 'delete', 'удалён']};
    const digest = syncPlan.digest;
    const changes = el('details', {class: 'sync-changes'},
      el('summary', {class: 'btn btn-outline', 'aria-label': 'Посмотреть изменения'},
        el('span', {class: 'sync-verbose', text: 'Посмотреть изменения'}),
        el('span', {class: 'sync-short', 'aria-hidden': 'true', text: 'Изменения'})),
      el('ul', {class: 'file-list'}, syncPlan.changes.map(change => {
        const [mark, cls, label] = change.blocked ? ['×', 'blocked', 'не переносится'] : marks[change.action] || ['?', '', change.action];
        const note = change.blocked ? ' · не переносится: ' + change.blocked
          : change.companion ? ' · вместе с ' + change.companion : '';
        return el('li', {}, el('details', {},
          el('summary', {class: cls, 'aria-label': label + ': ' + change.path + note},
            el('span', {class: 'mark', text: mark}), el('span', {text: change.path + note})),
          diffView(change.diff || 'Предпросмотр недоступен')));
      })));
    const apply = guardedButton('Применить', 'btn btn-primary', async event => {
      event.currentTarget.disabled = true;
      try {
        const result = await postJson('/projects/' + encodeURIComponent(project.id) + '/changes', {digest, approved: true});
        syncResult = {projectId: project.id, result};
        toast('Изменения перенесены в Windows');
      } catch (error) {
        if (error.code !== 'project_path_missing') showError(error);
        else if (project.id === state.projectId) {
          syncPlan = null;
          syncProblem = error.message;
          renderSync();
          return;
        }
      }
      if (project.id === state.projectId) await refreshSync();
    });
    apply.setAttribute('aria-label', 'Применить в ' + project.windows_path);
    const reject = guardedButton('Отклонить', 'btn btn-outline', () => {
      rejectedDigest = digest;
      syncPlan = null;
      renderSync();
      toast('Перенос отклонён, Windows не изменена');
    });
    nodes.push(el('section', {class: 'card card-warn sync-decision', 'aria-labelledby': 'sync-title'},
      el('div', {class: 'card-head'},
        el('h2', {class: 'card-title', id: 'sync-title', text: 'Нужно ваше решение'}),
        el('span', {class: 'card-sub mono', text: syncPlan.changes.length + ' файлов · +' + added + ' −' + removed})),
      el('p', {text: 'Перенести файлы в ' + project.windows_path + '?'}),
      el('div', {class: 'actions'}, apply, changes, reject)));
  }
  ui.sync.replaceChildren(...nodes);
  ui.sync.style.display = nodes.length ? 'flex' : 'none';
  ui.sync.style.flexDirection = 'column';
  ui.sync.style.gap = '16px';
}

/* ---------- Вкладки ---------- */

const TABS = [['report', 'Отчёт'], ['files', 'Файлы'], ['journal', 'Журнал'], ['chat', 'Диалог']];

export function openStudioTab(name) {
  tab = name;
  recordDraft("code");
  renderTabs();
}

function renderTabs() {
  const bar = el('div', {class: 'tabs', role: 'tablist', 'aria-label': 'Результаты задачи'});
  for (const [key, label] of TABS) {
    bar.append(el('button', {type: 'button', role: 'tab', id: 'tab-' + key, 'aria-selected': String(tab === key),
      'aria-controls': 'tab-panel', tabindex: tab === key ? '0' : '-1', text: label,
      onclick: () => { tab = key; recordDraft('code'); renderTabs(); bar.parentNode?.querySelector('#tab-' + key)?.focus(); }}));
  }
  bar.addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    const index = TABS.findIndex(([key]) => key === tab);
    tab = TABS[(index + (event.key === 'ArrowRight' ? 1 : TABS.length - 1)) % TABS.length][0];
    recordDraft('code');
    renderTabs();
    ui.tabs.querySelector('#tab-' + tab)?.focus();
  });
  ui.panel = el('div', {id: 'tab-panel', role: 'tabpanel', 'aria-labelledby': 'tab-' + tab});
  ui.tabs.replaceChildren(bar, ui.panel);
  clearInterval(chatTimer);
  document.getElementById('main').dataset.studioTab = tab;
  ui.chatDock.hidden = tab !== 'chat';
  renderHistory();
  updateStudioContext();
  if (tab === 'report') loadReport();
  if (tab === 'files') loadFiles(filesPath);
  if (tab === 'journal') loadJournal();
  if (tab === 'chat') loadChat();
}

let reportFor = null, reportData = null;
async function loadReport() {
  if (!ui.panel || tab !== 'report') return;
  if (!task) { ui.panel.replaceChildren(el('p', {class: 'empty', text: 'Выберите задачу, чтобы увидеть REPORT.md и diff.'})); return; }
  const id = task.id;
  if (reportFor !== id + task.status) {
    ui.panel.replaceChildren(el('p', {class: 'empty', text: 'Загрузка отчёта…'}));
    const current = task;
    let data;
    try { data = await api('/tasks/' + encodeURIComponent(id) + '/changes'); }
    catch (error) { data = {diff: '', report: null, error: error.message}; }
    if (task?.id !== current.id || task.status !== current.status) return;
    reportData = data;
    reportFor = id + task.status;
  }
  if (task?.id !== id || tab !== 'report') return;
  const report = task.report || reportData.report;
  ui.panel.replaceChildren(
    report ? el('pre', {text: report}) : el('p', {class: 'empty', text: ACTIVE.includes(task.status) ? 'Отчёт появится, когда задача завершится.' : 'Задача не создала REPORT.md.'}),
    el('details', {class: 'more', open: !report && Boolean(reportData.diff)}, el('summary', {text: 'Diff задачи'}),
      reportData.diff ? diffView(reportData.diff) : el('p', {class: 'empty', text: reportData.error || 'Нет зафиксированных изменений'})),
    el('div', {class: 'actions'}, el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Проверить изменения для Windows', onclick: refreshSync})));
  ui.panel.querySelector('details').style.marginTop = '12px';
}

async function loadFiles(path) {
  filesPath = path;
  if (!state.projectId) { ui.panel.replaceChildren(el('p', {class: 'empty', text: 'Файлы доступны для выбранного проекта.'})); return; }
  const project = state.projectId;
  try {
    const result = await api('/projects/' + encodeURIComponent(project) + '/files?path=' + encodeURIComponent(path));
    if (project !== state.projectId || tab !== 'files') return;
    const crumbs = el('div', {class: 'actions'},
      el('span', {class: 'mono small muted', text: '/' + path}),
      path ? el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Наверх',
        onclick: () => loadFiles(path.split('/').slice(0, -1).join('/'))}) : null,
      el('span', {class: 'hint', text: 'только чтение'}));
    if (result.content !== undefined) { ui.panel.replaceChildren(crumbs, el('pre', {text: result.content})); return; }
    ui.panel.replaceChildren(crumbs, result.entries.length ? el('ul', {class: 'tree'}, result.entries.map(name =>
      el('li', {}, el('button', {type: 'button', text: name, onclick: () => loadFiles([path, name].filter(Boolean).join('/'))}))))
      : el('p', {class: 'empty', text: 'Папка пуста.'}));
  } catch (error) { ui.panel.replaceChildren(el('p', {class: 'empty', text: error.message})); }
}

async function loadJournal(after = 0, rows = []) {
  if (!task) { ui.panel.replaceChildren(el('p', {class: 'empty', text: 'Выберите задачу.'})); return; }
  const id = task.id;
  try {
    const page = await api('/tasks/' + encodeURIComponent(id) + '/journal?after=' + after + '&limit=100');
    if (task?.id !== id || tab !== 'journal') return;
    const all = rows.concat(page);
    const pre = el('pre', {text: all.map(event => '#' + event.sequence + ' ' + event.timestamp + ' ' + event.component + ' ' + String(event.payload).slice(0, 2000)).join('\n') || 'Событий нет'});
    pre.style.maxHeight = '480px';
    ui.panel.replaceChildren(pre, page.length === 100 ? el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Загрузить ещё',
      onclick: () => loadJournal(page[page.length - 1].sequence, all)}) : null);
  } catch (error) { ui.panel.replaceChildren(el('p', {class: 'empty', text: error.message})); }
}

/* ---------- Диалог с локальной моделью ---------- */

async function loadChat() {
  const project = state.projectId;
  const panel = ui.panel;
  const active = () => panel === ui.panel && project === state.projectId && tab === 'chat';
  const messages = el('div', {class: 'chat', 'aria-live': 'polite'});
  const input = el('textarea', {id: 'chat-input', class: 'short', maxlength: '20000', placeholder: 'Вопрос локальной модели. Секреты сюда не вставляйте.'});
  const send = el('button', {type: 'submit', class: 'btn btn-primary', text: 'Отправить'});
  const formNode = el('form', {class: 'form-card', onsubmit: async event => {
    event.preventDefault();
    const content = input.value.trim();
    if (!content || chatSubmitting || !active()) return;
    chatSubmitting = send.disabled = true;
    try {
      if (project !== state.projectId) return;
      const dialog = chatId || (await postJson('/chats', {project_id: project, kind: 'code', title: content.slice(0, 60)})).id;
      if (!active()) return;
      chatId = dialog;
      recordDraft('code');
      await postJson('/chats/' + encodeURIComponent(dialog) + '/messages', {content, role: state.roles.fast ? 'fast' : 'coder'});
      input.value = '';
      if (active()) { draw(); refreshHistory(); }
    } catch (error) { showError(error); }
    finally { chatSubmitting = send.disabled = false; }
  }},
  el('label', {class: 'field', for: 'chat-input'}, el('span', {text: 'Сообщение (Ctrl+Enter)'}), input),
  el('div', {class: 'actions'}, el('span', {class: 'hint', text: 'Ответ без инструментов · Ctrl+Enter'}), send));
  input.addEventListener('keydown', event => { if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
      event.preventDefault();
      if (!send.disabled) formNode.requestSubmit(send);
    } });
  panel.replaceChildren(messages);
  ui.chatDock.replaceChildren(formNode);
  const draw = async () => {
    if (!chatId) { messages.replaceChildren(el('p', {class: 'empty', text: 'Сообщений пока нет.'})); return; }
    const id = chatId;
    try {
      const chat = await api('/chats/' + encodeURIComponent(id));
      if (id !== chatId || !active()) return;
      const atEnd = messages.scrollHeight - messages.scrollTop - messages.clientHeight < 80;
      messages.replaceChildren(...(chat.messages.length ? chat.messages.map(message => el('article', {class: 'message ' + message.role},
        el('small', {text: (message.role === 'user' ? 'Вы' : 'Agent-OS') + ' · ' + fmtDateTime(message.created)}), message.content))
        : [el('p', {class: 'empty', text: 'Сообщений пока нет.'})]));
      const pending = chat.tasks.find(job => job.kind === 'chat' && ACTIVE.includes(job.status));
      if (pending) messages.append(el('p', {class: 'hint', text: 'Модель отвечает · ' + statusLabel(pending.status)}));
      if (atEnd) messages.scrollTop = messages.scrollHeight;
    } catch (error) { if (active()) messages.replaceChildren(el('p', {class: 'empty', text: error.message})); }
  };
  void draw();
  chatTimer = setInterval(() => { if (!document.hidden && active() && state.section === 'code' && state.view === 'section') draw(); }, 2500);
}
