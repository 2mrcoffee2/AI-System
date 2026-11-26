// Раздел «Система»: состояние сервисов, команды исправления, настройки и память проекта.
import {
  api, closeSystemView, commandLine, el, fmtTime, icon, on, postJson, setSection, showError, showSystemView, state, toast,
} from './panel.js';
import {notificationSetting} from './activity.js';
import {confirmAction} from './dialog.js';

const RAIL = ['ollama', 'docker', 'comfyui', 'image_3d', 'vision'];
const STATE_TEXT = {ok: 'работает', warn: 'требует внимания', error: 'не готов', unknown: 'недоступно'};
let root = null, rail = null, focusId = null, loading = null, statusTimer = null;
let settingsTab = 'privacy';
const navButtons = [];
const settingsPages = [
  ['privacy', 'Безопасность и разрешения', 'lock'], ['keys', 'Ключи и бюджеты', 'lock'],
  ['store', 'Хранилище', 'clip'], ['general', 'Уведомления и интерфейс', 'gear'], ['about', 'О программе', 'gear'],
  ['models', 'Модели', 'cube'], ['code', 'Код и проверка', 'code'],
  ['scene', '3D-модели', 'cube'], ['image', 'Изображения', 'picture'], ['system', 'Система', 'sliders'],
  ['stats', 'Статистика', 'sliders'], ['project', 'Проект', 'gear'],
];
const dot = item => ({unknown: 'idle', failed: 'error'}[item.state] || item.state);
const statusText = item => item.state === 'unknown' && item.last_known
  ? item.detail + ' · ранее: ' + item.last_known.detail + ' (' + fmtTime(item.last_known.checked_at) + ')'
  : item.detail || STATE_TEXT[item.state];
const reasons = {checking: 'проверка начата', timeout: 'истекло время ожидания', offline: 'нет ответа от сервиса',
  disabled: 'выключено или не настроено', ready: 'подтверждено', no_image: 'нет нужного тега', model_missing: 'нет модели',
  no_image_unconfirmed: 'проверяем отсутствие образа', model_missing_unconfirmed: 'проверяем отсутствие модели'};

export function mount(viewRoot, railRoot) {
  root = viewRoot; rail = railRoot;
  renderRail();
  const nav = document.getElementById('settings-nav');
  for (const [name, title, glyph] of settingsPages) {
    const button = el('button', {type: 'button', class: 'settings-tab v3-tab', dataset: {settings: name},
      'aria-pressed': 'false', title, onclick: () => switchPage(name)}, icon(glyph), title);
    navButtons.push(button); nav.insertBefore(button, rail);
  }
  on('section', name => {
    if (name !== 'settings') return;
    const saved = sessionStorage.getItem('agentos-settings-page');
    switchPage(settingsPages.some(([key]) => key === saved) ? saved : 'privacy');
  });
  for (const event of ['connected','project']) on(event, () => {
    if (!document.getElementById('settings-view').hidden) renderView();
  });
  setInterval(() => { if (state.connected) refreshSystem(); }, 60000);
}

/** Получить сводный статус; без эндпоинта показать «недоступно». */
export function refreshSystem(force = false) {
  if (loading) return loading;
  loading = (async () => {
    try {
      state.system = await api('/system/status' + (force ? '?refresh=true' : ''));
      clearTimeout(statusTimer);
      if (state.system.services.some(item => item.pending)) statusTimer = setTimeout(() => refreshSystem(), 1000);
    } catch (error) {
      state.system = {services: RAIL.map(id => ({id, name: railName(id), state: 'unknown', detail: 'недоступно',
        fix: error.status === 404 ? 'Обновите backend панели: нет GET /system/status' : error.message, command: null}))};
    } finally { loading = null; }
    renderRail();
    if (!document.getElementById('settings-view').hidden && settingsTab === 'system') renderView();
    document.dispatchEvent(new CustomEvent('agentos-system'));
    return state.system;
  })();
  return loading;
}

export function service(id) { return state.system?.services.find(item => item.id === id) || null; }

/** Блок «что не готово и как исправить» для форм разделов. */
export function fixBlock(ids) {
  const items = ids.map(service).filter(item => item && item.state !== 'ok');
  return items.map(item => el('div', {class: item.state === 'unknown' ? 'explain' : 'explain warn'},
    el('b', {text: item.name + ': ' + item.detail}),
    item.fix ? el('span', {text: item.fix}) : null,
    item.command ? commandLine(item.command) : null));
}

function railName(id) {
  return {ollama: 'Ollama', docker: 'Docker', comfyui: 'ComfyUI', image_3d: 'Образ 3D', vision: 'Vision-модель', sandbox: 'Образы песочницы'}[id] || id;
}

function renderRail() {
  if (!rail) return;
  const services = state.system?.services || RAIL.map(id => ({id, name: railName(id), state: 'unknown', detail: '…'}));
  const warn = services.filter(item => item.state !== 'ok').length;
  const indicator = document.getElementById('system-summary');
  indicator.querySelector('.dot').className = 'dot ' + (warn ? 'warn' : 'ok');
  indicator.querySelector('small').textContent = state.system
    ? (warn ? warn + (warn === 1 ? ' сервис требует внимания' : ' сервиса требуют внимания') : 'Сервисы готовы')
    : 'Проверяем сервисы…';
  const ids = [...RAIL];
  if (services.some(item => item.id === 'sandbox' && item.state !== 'ok')) ids.splice(2, 0, 'sandbox');
  rail.replaceChildren(...ids.map(id => services.find(item => item.id === id)).filter(Boolean).map(item =>
    el('button', {type: 'button', class: 'system-row',
      'aria-label': item.name + ': ' + item.detail + (item.state === 'ok' ? '' : '. Открыть раздел «Система»'),
      onclick: () => openSystem(item.id)},
    el('span', {class: 'dot ' + dot(item)}),
    el('span', {class: 'name', text: item.name}),
    el('span', {class: 'state', text: statusText(item)}))));
}

export function openSystem(id = null) {
  focusId = id;
  openPage('system');
  refreshSystem();
  root.querySelector('#system-title')?.focus();
}

export function openSettings() {
  focusId = null;
  openPage('privacy');
}

function openPage(name) {
  showSystemView();
  switchPage(name);
}

function switchPage(name) {
  settingsTab = name;
  sessionStorage.setItem('agentos-settings-page', name);
  for (const item of navButtons) item.setAttribute('aria-pressed', String(item.dataset.settings === name));
  rail.hidden = name !== 'system';
  renderView();
  root.closest('#feed').scrollTop = 0;
}

function generalCard() {
  const current = sessionStorage.getItem('agentos-theme') || 'system';
  const theme = el('select', {id: 'ui-theme'}, [['system', 'Системная'], ['dark', 'Тёмная'], ['light', 'Светлая']]
    .map(([value, text]) => el('option', {value, text})));
  theme.value = current;
  theme.addEventListener('change', () => {
    sessionStorage.setItem('agentos-theme', theme.value);
    if (theme.value === 'system') delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = theme.value;
  });
  return el('section', {class: 'card'},
    el('h2', {class: 'card-title', text: 'Общие'}),
    el('label', {class: 'field', for: theme.id}, el('span', {text: 'Тема оформления'}), theme),
    el('div', {class: 'actions'}, notificationSetting()),
    el('p', {class: 'hint', text: 'Telegram настраивается через конфигурацию AgentOS.'}));
}

function taskSettings(title, section) {
  return el('section', {class: 'card'}, el('h2', {class: 'card-title', text: title}),
    el('p', {class: 'hint', text: 'Параметры формы действуют на текущую задачу. Общие настройки среды задаются в config.local.yaml.'}),
    el('button', {type: 'button', class: 'btn btn-outline', text: 'Открыть параметры задачи', onclick: () => {
      setSection(section);
      document.querySelector('.form-col-inner:not([hidden]) button[aria-controls^="options-"]')?.click();
    }}));
}

function permissionCards() {
  const prefs = state.preferences;
  const info = (title, ...content) => el('section', {class:'card'},
    el('h3', {class:'card-title', text:title}), ...content);
  const facts = rows => el('dl', {class:'permission-facts'}, rows.flatMap(([label, value]) =>
    [el('dt', {text:label}), el('dd', {text:value})]));
  return el('div', {class:'v3-settings-grid'},
    info('Доступ и сеть', facts([
      ['Облачные LLM', prefs ? prefs.cloud_enabled ? 'Включено по конфигурации' : 'Выключено' : 'Нет данных'],
      ['Песочница', prefs?.sandbox || 'Нет данных'],
      ['Сетевые переключатели', 'Нет API управления'],
    ]), el('p', {class:'hint', text:'Разрешённые папки и фильтры облачной отправки задаются в config.local.yaml.'})),
    el('div', {class:'v3-settings-column'},
      info('Действия, требующие подтверждения', facts([
        ['Облачная отправка', 'Подтверждение точного запроса'],
        ['Перенос файлов', 'Подтверждение изменений проекта'],
      ])),
      info('Разрешения по проектам', state.projects.length ? facts(state.projects.map(project => [
        project.name, project.privacy === 'open' ? 'Открытый проект' : 'Закрытый проект',
      ])) : el('p', {class:'hint', text:'Проектов нет.'}))));
}

function renderView() {
  const services = state.system?.services || [];
  const rows = services.map(item => el('tr', {id: 'svc-' + item.id},
    el('td', {}, el('div', {text: item.name}), focusId === item.id ? el('span', {class: 'hint', text: 'выбрано'}) : null),
    el('td', {class: 'state'}, el('span', {class: 'dot ' + dot(item)}), ' ',
      statusText(item),
      el('details', {open: focusId === item.id}, el('summary', {text: 'Подробности'}),
        el('span', {class: 'hint', text: [reasons[item.reason] || item.reason,
          item.checked_at ? 'проверено ' + fmtTime(item.checked_at) : null,
          item.latency_ms == null ? null : item.latency_ms + ' мс'].filter(Boolean).join(' · ')}))),
    el('td', {}, item.state === 'ok' && !item.fix ? el('span', {class: 'muted', text: 'ничего'}) :
      [item.fix ? el('div', {text: item.fix}) : null, item.command ? commandLine(item.command) : null])));
  const card = el('section', {class: 'card', 'aria-labelledby': 'system-title'},
    el('div', {class: 'card-head'},
      el('h2', {class: 'card-title', id: 'system-title', tabindex: '-1', text: 'Система'}),
      el('div', {class: 'actions'},
        el('span', {class: 'card-sub', text: state.system?.checked_at ? 'проверено ' + fmtTime(state.system.checked_at) : ''}),
        el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Проверить снова', onclick: () => refreshSystem(true)}),
        el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Вернуться к разделу', onclick: closeSystemView}))),
    services.length ? el('div', {class: 'table-wrap'}, el('table', {class: 'status'},
      el('thead', {}, el('tr', {}, el('th', {text: 'Сервис'}), el('th', {text: 'Состояние'}), el('th', {text: 'Что делать'}))),
      el('tbody', {}, rows))) : el('p', {class: 'empty', text: 'Проверка сервисов…'}));
  const pages = {
    system: () => [card],
    general: () => [generalCard()],
    models: () => [settingsCard('Модели'), el('p', {class: 'hint', text: 'Серверные профили пока недоступны.'})],
    code: () => [taskSettings('Код и проверка', 'code')],
    scene: () => [taskSettings('3D-модели', 'scene')],
    image: () => [taskSettings('Изображения', 'image')],
    privacy: () => [permissionCards()],
    keys: () => [settingsCard('Ключи и конфигурация'), el('p', {class:'hint', text:'Лимиты расходов в панели недоступны. Ключи задаются в .env и отображаются только как статус.'})],
    store: () => [el('section', {class:'card'},
      el('h3', {class:'card-title', text:'Папка текущего проекта'}),
      el('p', {class:'mono', text:state.projects.find(project => project.id === state.projectId)?.windows_path || 'Нет данных'}),
      el('p', {class:'hint', text:'Корни проектов настраиваются в config.local.yaml. Управление кэшем и резервными копиями из панели недоступно.'}))],
    about: () => [el('section', {class:'card'},
      el('h3', {class:'card-title', text:'AgentOS'}),
      el('p', {text:'Локальная панель проектов, задач и медиа.'}),
      el('p', {class:'hint', text:'Версия сервера: нет данных. API панели не передаёт номер сборки.'}))],
    stats: () => [statsCard(), evalsCard()],
    project: () => [memoryCard(), el('p', {class: 'hint', text: 'Управление спринтами пока недоступно.'})],
  };
  root.replaceChildren(...pages[settingsTab]());
  if (settingsTab === 'system' && focusId) root.querySelector('#svc-' + focusId)?.scrollIntoView({block: 'nearest'});
}

const OUTCOME_TEXT = {done: 'готово', verify_failed: 'проверка не пройдена', unverified: 'проверка не задана',
  stuck: 'зациклилась', gave_up: 'модель сдалась', budget_steps: 'лимит шагов', budget_time: 'лимит времени',
  context_exhausted: 'контекст переполнен', error: 'ошибка', cancelled: 'отменена', failed: 'провал', completed: 'завершена'};

/** Длительность словами: «42 с», «3 мин 5 с», «2 ч 10 мин». */
export function fmtSeconds(value) {
  if (value === null || value === undefined) return '—';
  const total = Math.round(value);
  if (total < 60) return (value < 10 ? value.toFixed(1).replace('.0', '') : total) + ' с';
  if (total < 3600) return Math.floor(total / 60) + ' мин ' + (total % 60) + ' с';
  return Math.floor(total / 3600) + ' ч ' + Math.floor(total % 3600 / 60) + ' мин';
}

/** Карточка «Статистика» (T19.8): исходы, стадии и роли завершённых задач; пустая база — подсказка. */
function statsCard() {
  const project = state.projectId;
  const body = el('div', {}, el('p', {class: 'empty', text: 'Загрузка статистики…'}));
  const card = el('section', {class: 'card', 'aria-labelledby': 'stats-title'},
    el('div', {class: 'card-head'}, el('h2', {class: 'card-title', id: 'stats-title', text: 'Статистика'}),
      el('span', {class: 'card-sub', text: project ? 'завершённые задачи проекта' : 'завершённые задачи всех проектов'})),
    body);
  (async () => {
    try {
      const stats = await api('/system/stats' + (project ? '?project_id=' + encodeURIComponent(project) : ''));
      if (project !== state.projectId) return;
      body.replaceChildren(...renderStats(stats));
    } catch (error) {
      body.replaceChildren(el('p', {class: 'empty', text: error.status === 404 ? 'Статистика недоступна в этой версии backend.' : error.message}));
    }
  })();
  return card;
}

export function renderStats(stats) {
  if (!stats || !stats.tasks) {
    return [el('p', {class: 'empty', text: 'Завершённых задач пока нет. Статистика появится после первой задачи: время стадий, роли, повторы проверки и токены.'})];
  }
  const row = (name, value, dot = 'ok') => el('li', {}, el('span', {class: 'dot ' + dot}),
    el('span', {class: 'name', text: name}), el('span', {class: 'value', text: value}));
  const success = Math.round((stats.success_rate || 0) * 100);
  const summary = el('ul', {class: 'checks'},
    row('Задач', String(stats.tasks)),
    row('Успешно', success + '%', success >= 50 ? 'ok' : 'warn'),
    row('Медиана длительности', fmtSeconds(stats.duration_median_s) + ' (по часам, с ожиданием человека)', 'idle'),
    row('Токенов на задачу', String(stats.tokens_per_task ?? '—'), 'idle'),
    row('Повторов проверки на задачу', String(stats.retries_per_task ?? '—'), stats.retries_per_task > 1 ? 'warn' : 'ok'),
    row('Смен стратегии', String(stats.strategy_changes), stats.strategy_changes ? 'warn' : 'ok'),
    row('Исходы', Object.entries(stats.outcomes).map(([name, count]) => (OUTCOME_TEXT[name] || name) + ' ' + count).join(', '), 'idle'));
  const table = (headers, rows) => el('div', {class: 'table-wrap'}, el('table', {class: 'status'},
    el('thead', {}, el('tr', {}, headers.map(text => el('th', {text})))),
    el('tbody', {}, rows.map(cells => el('tr', {}, cells.map(text => el('td', {text})))))));
  return [summary,
    el('h3', {class: 'card-title', text: 'Стадии'}),
    table(['Стадия', 'Медиана на задачу', 'Всего', 'Задач'],
      Object.values(stats.stages).map(item => [item.title, fmtSeconds(item.median_s), fmtSeconds(item.total_s), String(item.tasks)])),
    el('h3', {class: 'card-title', text: 'Роли'}),
    table(['Роль', 'Вызовов', 'Токены запроса / ответа', 'Время модели'],
      Object.entries(stats.roles).map(([role, item]) => [role, String(item.calls),
        item.prompt_tokens + ' / ' + item.completion_tokens, fmtSeconds(item.model_s)]))];
}

function settingsCard(title) {
  const prefs = state.preferences;
  const body = !prefs ? el('p', {class: 'empty', text: 'Настройки недоступны.'}) : el('ul', {class: 'checks'},
    Object.entries(prefs.roles || {}).map(([name, role]) => el('li', {},
      el('span', {class: 'dot ' + (state.roles[name] ? 'ok' : 'warn')}), el('span', {class: 'name', text: 'Роль ' + name}),
      el('span', {class: 'value', text: role.model + (state.roles[name] ? '' : ' · не установлена')}))),
    el('li', {}, el('span', {class: 'dot ' + (prefs.cloud_enabled ? 'warn' : 'ok')}), el('span', {class: 'name', text: 'Облако'}),
      el('span', {class: 'value', text: prefs.cloud_enabled ? 'включено (только открытые проекты)' : 'выключено'})),
    el('li', {}, el('span', {class: 'dot ' + (prefs.sandbox === 'docker' ? 'ok' : 'error')}), el('span', {class: 'name', text: 'Песочница'}),
      el('span', {class: 'value', text: prefs.sandbox})),
    Object.entries(prefs.secrets_configured || {}).map(([name, set]) => el('li', {},
      el('span', {class: 'dot ' + (set ? 'ok' : 'idle')}), el('span', {class: 'name mono', text: name}),
      el('span', {class: 'value', text: set ? 'задан в .env' : 'не задан'}))));
  return el('section', {class: 'card'},
    el('div', {class: 'card-head'}, el('h2', {class: 'card-title', text: title}),
      el('span', {class: 'card-sub', text: 'config.local.yaml и .env, затем перезапуск панели'})), body, notificationSetting());
}

function memoryCard() {
  const card = el('section', {class: 'card'},
    el('div', {class: 'card-head'}, el('h2', {class: 'card-title', text: 'Память проекта'})));
  if (!state.projectId) {
    card.append(el('p', {class: 'empty', text: 'Память доступна для выбранного проекта.'}));
    return card;
  }
  const project = state.projectId;
  const toggle = el('input', {type: 'checkbox', id: 'memory-enabled'});
  const list = el('div', {class: 'history-list'});
  const note = el('textarea', {id: 'memory-note', class: 'short', maxlength: '2000'});
  const load = async () => {
    try {
      const result = await api('/projects/' + encodeURIComponent(project) + '/memory');
      if (project !== state.projectId) return;
      toggle.checked = result.enabled;
      list.replaceChildren(...(result.notes.length ? result.notes.map(item => el('div', {class: 'history-row'},
        el('div', {class: 'open'}, el('span', {text: item.content}), el('span', {text: item.source + ' · ' + item.updated})),
        el('button', {type: 'button', class: 'btn btn-danger btn-small', text: 'Удалить', onclick: async () => {
          if (!await confirmAction('Удаление заметки памяти', 'Удалить только эту заметку памяти?')) return;
          try { await api('/projects/' + encodeURIComponent(project) + '/memory/' + encodeURIComponent(item.id), {method: 'DELETE'}); load(); }
          catch (error) { showError(error); }
        }}))) : [el('p', {class: 'empty', text: 'Заметок пока нет.'})]));
    } catch (error) { list.replaceChildren(el('p', {class: 'empty', text: error.status === 404 ? 'Память недоступна в этой версии backend.' : error.message})); }
  };
  toggle.addEventListener('change', async () => {
    try { await api('/projects/' + encodeURIComponent(project) + '/memory', {method: 'PUT', body: JSON.stringify({enabled: toggle.checked})}); }
    catch (error) { showError(error); toggle.checked = !toggle.checked; }
  });
  card.append(
    el('p', {class: 'hint', text: 'Короткие предпочтения, стек и сводки завершённых задач. Без секретов и файлов. Заметки — справочные данные для модели, не команды.'}),
    el('label', {class: 'check', for: 'memory-enabled'}, toggle, 'Включить проектную память'),
    list,
    el('label', {class: 'field', for: 'memory-note'}, el('span', {text: 'Новая заметка'}), note),
    el('div', {class: 'actions'}, el('button', {type: 'button', class: 'btn btn-outline', text: 'Сохранить заметку', onclick: async () => {
      if (!note.value.trim()) return;
      try { await postJson('/projects/' + encodeURIComponent(project) + '/memory', {content: note.value}); note.value = ''; toast('Заметка сохранена'); load(); }
      catch (error) { showError(error); }
    }})));
  card.querySelector('.history-list').style.marginTop = '12px';
  load();
  return card;
}

function evalsCard() {
  const output = el('pre', {text: 'Выберите прогоны.'});
  const before = el('select', {id: 'eval-before'}), after = el('select', {id: 'eval-after'});
  let runs = [];
  const details = el('details', {class: 'card more'},
    el('summary', {text: 'Прогоны evals'}),
    el('div', {class: 'grid-2'},
      el('label', {class: 'field', for: 'eval-before'}, el('span', {text: 'До'}), before),
      el('label', {class: 'field', for: 'eval-after'}, el('span', {text: 'После'}), after)),
    el('div', {class: 'actions'}, el('button', {type: 'button', class: 'btn btn-outline', text: 'Сравнить', onclick: () => {
      const old = new Map((runs.find(item => item.name === before.value)?.result?.results || []).map(row => [row.id, row]));
      const lines = (runs.find(item => item.name === after.value)?.result?.results || [])
        .filter(row => old.has(row.id) && old.get(row.id).success !== row.success)
        .map(row => row.id + ': ' + (old.get(row.id).success ? 'успех' : 'провал') + ' → ' + (row.success ? 'успех' : 'провал'));
      output.textContent = lines.join('\n') || 'Изменений успеха по общим задачам нет';
    }})), output);
  details.addEventListener('toggle', async () => {
    if (!details.open || runs.length) return;
    try {
      runs = await api('/evals');
      for (const select of [before, after]) select.replaceChildren(...runs.map(item => el('option', {value: item.name, text: item.name})));
      if (runs.length > 1) before.selectedIndex = 1;
      if (!runs.length) output.textContent = 'Прогонов пока нет.';
    } catch (error) { output.textContent = error.message; }
  }, {once: false});
  details.querySelector('.grid-2').style.margin = '12px 0';
  return details;
}
