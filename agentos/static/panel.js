// Ядро панели Agent-OS 2.0: API-клиент, состояние, проекты, очередь и история.
// Данные пользователя и модели выводятся только через textContent.
import * as activity from './activity.js';
import * as code from './code.js';
import {confirmAction} from './dialog.js';
import * as scene from './scene.js';
import * as image from './image.js';
import {mountProjectAdmin} from './project-admin.js';
import {mountOverview} from './project-overview.js';
import * as system from './system.js';
import {projectDrafts} from './project-drafts.js';
import {mountComposer} from './composer.js';
import {mountTaskFeed} from './task-feed.js';
import {mountWorkspaces, hasWorkspace, refreshShell} from "./workspaces.js";

export const state = {
  token: '', connected: false, offline: false, projects: [], projectId: null,
  section: 'code', view: 'section', preferences: null, roles: {}, worker: null,
};
const sections = {code, scene, image};
const bus = new EventTarget();
const START_COMMAND = 'cd ~/agent-os && source .venv/bin/activate && agentos panel';

export function emit(name, detail) { bus.dispatchEvent(new CustomEvent(name, {detail})); }
export function on(name, handler) { bus.addEventListener(name, event => handler(event.detail)); }

export const statusNames = {
  queued: 'В очереди', running: 'Выполняется', awaiting_approval: 'Ждёт вашего решения', blocked: 'Ждёт ресурс',
  cancel_requested: 'Отмена запрошена', done: 'Готово', completed: 'Готово', error: 'Ошибка',
  failed: 'Ошибка', verify_failed: 'Проверка не пройдена', unverified: 'Проверка не задана', interrupted: 'Прервано',
  cancelled: 'Отменено', budget_steps: 'Лимит шагов', budget_time: 'Лимит времени',
  context_exhausted: 'Контекст исчерпан', paused: 'Пауза', pause_requested: 'Пауза запрошена',
  stuck: 'Задача зациклилась', gave_up: 'Агент остановился',
};
export const ACTIVE = ['queued', 'running', 'awaiting_approval', 'cancel_requested', 'pause_requested'];
export const FAILED = ['error', 'failed', 'verify_failed', 'unverified', 'interrupted', 'budget_steps', 'budget_time',
  'context_exhausted', 'stuck', 'gave_up'];
export function statusLabel(value) { return statusNames[value] || value || '—'; }

export const queueReasons = {
  approval: 'другая задача ждёт подтверждения', active_task: 'выполняется другая задача проекта',
  busy: 'worker занят предыдущей задачей', sqlite_retry: 'SQLite занят, повтор',
  cli_queue: 'задача из очереди CLI', stopping: 'worker останавливается',
  stopped: 'worker остановлен, перезапустите панель', polling: 'ждёт своей очереди',
};

export class ApiError extends Error {
  constructor(status, message, code) { super(message); this.status = status; this.code = code; }
}

/** Запрос к локальному API с токеном из sessionStorage. */
export async function api(path, options = {}) {
  const {raw, isolated, ...init} = options;
  const headers = {Authorization: 'Bearer ' + state.token, ...(init.headers || {})};
  if (typeof init.body === 'string') headers['Content-Type'] = 'application/json';
  let response;
  try {
    response = await fetch(path, {cache: 'no-store', ...init, headers});
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    if (!isolated) goOffline();
    throw new ApiError(0, 'Нет связи с панелью');
  }
  if (response.status === 401) {
    if (!isolated) askToken('Токен не подошёл или устарел. Введите значение AGENTOS_PANEL_TOKEN из .env.');
    throw new ApiError(401, 'Нужен токен панели');
  }
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}));
    const detail = typeof problem.detail === 'string' ? problem.detail : 'Запрос не выполнен';
    throw new ApiError(response.status, detail + ' (HTTP ' + response.status + ')', problem.code);
  }
  if (raw) return response;
  const type = response.headers.get('content-type') || '';
  return type.includes('json') ? response.json() : response.text();
}

export function postJson(path, body) { return api(path, {method: 'POST', body: JSON.stringify(body)}); }
export async function apiBlob(path, options) { return (await api(path, {...options, raw: true})).blob(); }

/** Создать элемент: свойства и дети, текст только через textContent. */
export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  node.append(...children.flat(Infinity).filter(child => child !== null && child !== undefined && child !== false));
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key === 'class') node.className = value;
    else if (key === 'text') node.textContent = String(value);
    else if (key === 'dataset') Object.assign(node.dataset, value);
    else if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2), value);
    else if (['value', 'checked', 'disabled', 'hidden', 'selected', 'open'].includes(key)) node[key] = value;
    else node.setAttribute(key, value === true ? '' : String(value));
  }
  return node;
}

const ICONS = {
  copy: 'M8 8V4h12v12h-4M4 8h12v12H4z',
  close: 'M5 5l14 14M19 5L5 19',
  spark: 'M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z',
  code: 'M16 18l6-6-6-6M8 6l-6 6 6 6',
  cube: 'M21 16V8a2 2 0 0 0-1-1.7l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.7l7 4a2 2 0 0 0 2 0l7-4a2 2 0 0 0 1-1.7zM3.3 7L12 12l8.7-5M12 22V12',
  picture: 'M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2zM7 8.5a1.5 1.5 0 1 0 3 0 1.5 1.5 0 1 0-3 0M21 15l-5-5L5 21',
  menu: 'M3 6h18M3 12h18M3 18h18',
  plus: 'M12 5v14M5 12h14',
  send: 'M12 19V5M5 12l7-7 7 7',
  stop: 'M7 7h10v10H7z',
  rotate: 'M19 10a7 7 0 1 0 0 5m0-10v5h-5',
  layers: 'M12 3 3 8l9 5 9-5-9-5zM3 12l9 5 9-5M3 16l9 5 9-5',
  target: 'M12 3v4m0 10v4M3 12h4m10 0h4M7 7h10v10H7z',
  grid: 'M4 4h16v16H4zM4 9h16M4 15h16M9 4v16M15 4v16',
  download: 'M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3',
  clip: 'M21.4 11.6l-9.2 9.2a6 6 0 0 1-8.5-8.5l9.2-9.2a4 4 0 0 1 5.7 5.7l-9.2 9.2a2 2 0 0 1-2.8-2.8l8.5-8.5',
  sliders: 'M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6',
  gear: 'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2v3m0 14v3M2 12h3m14 0h3M5 5l2 2m10 10 2 2M5 19l2-2M17 7l2-2',
  lock: 'M5 10h14v11H5zM8 10V6a4 4 0 0 1 8 0v4',
};
export function icon(name, size = 16) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('width', size); svg.setAttribute('height', size);
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS(ns, 'path');
  path.setAttribute('d', ICONS[name]); path.setAttribute('fill', 'none');
  path.setAttribute('stroke', 'currentColor'); path.setAttribute('stroke-width', '1.8');
  path.setAttribute('stroke-linejoin', 'round'); path.setAttribute('stroke-linecap', 'round');
  svg.append(path);
  return svg;
}

export function fmtTime(iso) {
  if (!iso) return '';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleTimeString('ru-RU', {hour: '2-digit', minute: '2-digit', second: '2-digit'});
}
export function fmtDateTime(iso) {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString('ru-RU', {day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit'});
}
export function fmtDuration(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return '';
  if (seconds < 60) return Math.round(seconds) + ' с';
  const minutes = Math.round(seconds / 60);
  return minutes < 60 ? minutes + ' мин' : Math.floor(minutes / 60) + ' ч ' + (minutes % 60) + ' мин';
}

export async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch { /* ниже запасной путь */ }
  const area = el('textarea', {value: text, 'aria-hidden': 'true', class: 'mono'});
  area.style.position = 'fixed'; area.style.opacity = '0';
  document.body.append(area); area.select();
  let done = false;
  try { done = document.execCommand('copy'); } catch { done = false; }
  area.remove();
  return done;
}
export function copyButton(text, label = 'Копировать') {
  const button = el('button', {type: 'button', class: 'btn btn-outline btn-small', 'aria-label': label + ': ' + text},
    icon('copy', 14), ' ' + label);
  button.addEventListener('click', async () => {
    const done = await copyText(text);
    button.lastChild.textContent = done ? ' Скопировано' : ' Выделите и скопируйте';
    setTimeout(() => { button.lastChild.textContent = ' ' + label; }, 1600);
  });
  return button;
}
export function commandLine(command) {
  return el('div', {class: 'copy-line'}, el('code', {text: command}), copyButton(command));
}

/** Кнопка опасного действия: без автофокуса, Enter не срабатывает, первые 600 мс клик игнорируется. */
export function guardedButton(label, className, handler) {
  const armedAt = performance.now() + 600;
  const button = el('button', {type: 'button', class: className, text: label});
  button.addEventListener('keydown', event => { if (event.key === 'Enter') event.preventDefault(); });
  button.addEventListener('click', event => {
    if (performance.now() < armedAt) { event.preventDefault(); return; }
    handler(event);
  });
  return button;
}

let toastTimer = null;
export function toast(message, kind = '') {
  document.querySelector('.toast')?.remove();
  const node = el('div', {class: 'toast ' + kind, role: kind === 'error' ? 'alert' : 'status', text: message});
  document.body.append(node);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.remove(), kind === 'error' ? 8000 : 3500);
}
export function showError(error) {
  if (error?.name === 'AbortError' || error?.status === 401 || error?.status === 0) return;
  toast(String(error?.message || error), 'error');
}

export function currentProject() {
  return state.projects.find(project => project.id === state.projectId) || null;
}
export function projectQuery(params = new URLSearchParams()) {
  if (state.projectId) params.set('project_id', state.projectId); else params.set('unassigned', 'true');
  return params;
}

/** Поток SSE задачи через fetch, чтобы токен шёл заголовком. Переподключается сам.
 * extra — дополнительные параметры запроса, например project_id видеозадачи. */
export async function watchEvents(taskId, signal, onBatch, after = 0, extra = null) {
  let cursor = after;
  while (!signal.aborted) {
    try {
      const query = new URLSearchParams(extra || {});
      query.set('after', String(cursor));
      const response = await fetch('/tasks/' + encodeURIComponent(taskId) + '/events?' + query,
        {headers: {Authorization: 'Bearer ' + state.token}, signal, cache: 'no-store'});
      if (!response.ok) throw new ApiError(response.status, 'Поток событий: HTTP ' + response.status);
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      for (;;) {
        const {value, done} = await reader.read();
        if (done || signal.aborted) break;
        buffer += decoder.decode(value, {stream: true});
        const batch = [];
        let end;
        while ((end = buffer.indexOf('\n\n')) >= 0) {
          const frame = buffer.slice(0, end); buffer = buffer.slice(end + 2);
          const line = frame.split('\n').find(part => part.startsWith('data: '));
          if (!line) continue;
          const event = JSON.parse(line.slice(6));
          if (event.task_id !== taskId || event.sequence <= cursor) continue;
          cursor = event.sequence;
          batch.push(event);
        }
        if (batch.length) onBatch(batch);
      }
    } catch (error) {
      if (signal.aborted || error.name === 'AbortError') return;
      if (error.status === 401 || error.status === 404) return;
    }
    await new Promise(resolve => setTimeout(resolve, 1200));
  }
}

/* ---------- Подключение ---------- */

const banners = () => document.getElementById('banners');
let retryTimer = null;

function setBanner(node) { banners().replaceChildren(...(node ? [node] : [])); }

function goOffline() {
  if (state.offline) return;
  state.offline = true; state.connected = false;
  refreshShell();
  setBanner(el('div', {class: 'banner error', role: 'alert'},
    el('div', {class: 'banner-text'},
      el('strong', {text: 'Нет связи с панелью. '}),
      'Запустите в WSL:',
      commandLine(START_COMMAND)),
    el('button', {type: 'button', class: 'btn btn-outline', text: 'Повторить', onclick: () => connect()})));
  clearInterval(retryTimer);
  retryTimer = setInterval(() => connect(true), 5000);
}

function askToken(message) {
  state.connected = false;
  clearInterval(retryTimer);
  const input = el('input', {type: 'password', id: 'token-input', autocomplete: 'off', spellcheck: 'false'});
  const form = el('form', {onsubmit: event => {
    event.preventDefault();
    state.token = input.value.trim();
    connect();
  }},
  el('label', {class: 'field', for: 'token-input'}, el('span', {text: 'Токен панели (AGENTOS_PANEL_TOKEN)'}), input),
  el('button', {type: 'submit', class: 'btn btn-primary', text: 'Подключиться'}));
  setBanner(el('div', {class: 'banner'},
    el('div', {class: 'banner-text'}, el('strong', {text: 'Нужен токен панели. '}), message), form));
  input.focus();
}

export async function connect(silent = false) {
  if (!state.token) { askToken('Значение хранится только в этой вкладке до её закрытия.'); return; }
  try {
    await api('/status');
  } catch (error) {
    if (error.status === 0 && !silent) goOffline();
    return;
  }
  state.offline = false; state.connected = true;
  clearInterval(retryTimer);
  sessionStorage.setItem('agentos-token', state.token);
  setBanner(null);
  try {
    await loadProjects();
    state.preferences = await api('/preferences').catch(() => null);
    state.roles = await api('/status/roles').catch(() => ({}));
  } catch (error) { showError(error); }
  renderTopbar();
  emit('connected');
  changeProjectView();
  refreshQueue();
  system.refreshSystem();
}

/* ---------- Проекты ---------- */

export async function loadProjects() {
  state.projects = await api('/projects');
  const stored = sessionStorage.getItem('agentos-project');
  const known = id => state.projects.some(project => project.id === id);
  if (state.projectId && !known(state.projectId)) state.projectId = null;
  if (!state.projectId && stored !== 'none') {
    state.projectId = known(stored) ? stored : state.projects[0]?.id || null;
  }
  renderProjects();
}

function renderProjects() {
  const list = document.getElementById('project-list');
  const picker = document.getElementById('rail-project-select');
  picker.replaceChildren(...state.projects.map(project => el('option', {value:project.id, text:project.name})),
    el('option', {value:'', text:'Без проекта'}));
  picker.value = state.projectId || '';
  const cards = state.projects.map(project => {
    const active = project.active_tasks > 0;
    const meta = project.available === false ? 'Папка недоступна' : active
      ? project.active_tasks + ' ' + plural(project.active_tasks, 'активная задача', 'активные задачи', 'активных задач')
      : 'Нет активных задач';
    return projectCard(project.id, project.name, project.windows_path, meta, active);
  });
  if (!state.projects.length) cards.push(el('p', {class: 'hint', text: 'Проектов пока нет. Подключите папку Windows.'}));
  cards.push(projectCard(null, 'Без проекта', 'временная папка задачи', 'код без привязки к папке', false));
  list.replaceChildren(...cards);
  renderInvite();
}

function projectCard(id, name, path, meta, active) {
  return el('button', {type: 'button', class: 'project-card', title: path, 'aria-current': String(id === state.projectId),
    onclick: () => selectProject(id).catch(showError)},
    el('span', {class: 'dot ' + (active ? 'active' : 'idle')}),
    el('span', {class: 'project-card-copy'}, el('span', {class: 'project-name', text: name}),
      el('span', {class: 'project-meta', text: meta})));
}

function plural(count, one, few, many) {
  const n = Math.abs(count) % 100, m = n % 10;
  if (n > 10 && n < 20) return many;
  if (m === 1) return one;
  return m > 1 && m < 5 ? few : many;
}

let projectSelection = 0;
export async function selectProject(id) {
  const selection = ++projectSelection;
  if (id) await api('/projects/' + encodeURIComponent(id) + '/use', {method: 'POST'});
  if (selection !== projectSelection) return;
  state.projectId = id;
  sessionStorage.setItem('agentos-project', id || 'none');
  renderProjects();
  renderTopbar();
  closeRail();
  await changeProjectView();
}

function renderInvite() {
  let invite = document.getElementById('invite');
  if (state.projects.length || !state.connected) { invite?.remove(); return; }
  if (invite) return;
  invite = el('section', {class: 'card', id: 'invite'},
    el('div', {class: 'card-title', text: 'Создайте первый проект'}),
    el('p', {class: 'muted', text: 'Проект связывает задачи с папкой Windows. Mirror работает с копией в WSL и переносит изменения только после вашего подтверждения.'}),
    el('div', {class: 'actions'}, el('button', {type: 'button', class: 'btn btn-primary', text: '+ Новый проект',
      onclick: openProjectDialog})));
  invite.style.marginBottom = '0';
  document.getElementById('work-col').prepend(invite);
}

function renderTopbar() {
  const project = currentProject();
  document.getElementById('project-title').textContent = project ? project.name : state.projectId === null ? 'Без проекта' : 'Проект не выбран';
  refreshShell();
  document.getElementById('project-path').textContent = project
    ? project.windows_path
    : 'временная папка задачи в WSL';
  const open = project?.privacy === 'open';
  const cloud = state.preferences?.cloud_enabled ? 'облако включено' : 'облако выключено';
  document.getElementById('privacy-pill').replaceChildren(icon('lock', 12),
    open ? 'Открытый проект · ' + cloud : 'Закрытый · облако выключено');
}

/* ---------- Новый проект ---------- */

function openProjectDialog() {
  const dialog = document.getElementById('project-dialog');
  let ready = false;
  const path = el('input', {id: 'np-path', placeholder: 'D:\\Projects\\shop', autocomplete: 'off', spellcheck: 'false'});
  const name = el('input', {id: 'np-name', maxlength: '100'});
  const result = el('div', {class: 'notice', role: 'status', text: 'Введите путь вида D:\\test_agent\\1 и проверьте доступ.'});
  const template = el('select', {id: 'np-template'},
    el('option', {value: 'empty', text: 'Пустой'}), el('option', {value: 'python', text: 'Python'}), el('option', {value: 'node', text: 'Node'}));
  const mirror = el('input', {type: 'radio', name: 'np-mode', value: 'mirror', checked: true});
  const direct = el('input', {type: 'radio', name: 'np-mode', value: 'direct'});
  const create = el('button', {type: 'button', class: 'btn btn-primary', text: 'Создать проект', disabled: true});

  const check = async () => {
    const value = path.value;
    ready = false; create.disabled = true;
    result.className = 'notice'; result.textContent = 'Проверка…';
    try {
      const info = await api('/fs/check?path=' + encodeURIComponent(value));
      if (path.value !== value) return;
      if (!info.exists) {
        result.className = 'notice warn';
        result.textContent = 'Папка недоступна в WSL: ' + info.wsl_path + '. Проверьте подключение диска и создайте папку вручную.';
        return;
      }
      if (!info.allowed) {
        result.className = 'notice warn';
        result.replaceChildren('Папка доступна: ' + info.wsl_path + ', но она вне разрешённых корней. ');
        if (info.allow_command) {
          result.append('Выполните в WSL и введите ALLOW, затем проверьте снова:',
            commandLine('cd ~/agent-os && source .venv/bin/activate && ' + info.allow_command));
        } else result.append('Выберите папку на уровень глубже: корень диска не разрешается.');
        return;
      }
      result.className = 'notice ok';
      result.textContent = 'Папка доступна и находится в разрешённом корне (' + info.wsl_path + ').';
      if (!name.value) name.value = info.path.split('\\').filter(Boolean).pop() || '';
      ready = true; create.disabled = false;
    } catch (error) {
      result.className = 'notice warn';
      result.textContent = 'Проверка не пройдена: ' + error.message;
    }
  };
  path.addEventListener('input', () => { ready = false; create.disabled = true; result.className = 'notice'; result.textContent = 'Путь изменён. Проверьте доступ снова.'; });
  const browse = el('button', {type: 'button', class: 'btn btn-outline', text: 'Попробовать диалог Windows', onclick: async () => {
    try {
      const selected = await api('/fs/select-windows', {method: 'POST'});
      path.value = selected.path;
      await check();
    } catch (error) {
      result.className = 'notice warn';
      result.textContent = error.status === 503
        ? 'Диалог Windows недоступен из WSL. Введите путь вручную и нажмите «Проверить доступ».'
        : error.message;
      path.focus();
    }
  }});
  create.addEventListener('click', async () => {
    if (!ready) return;
    create.disabled = true;
    try {
      const project = await postJson('/projects', {path: path.value, name: name.value.trim(),
        mode: direct.checked ? 'direct' : 'mirror', template: template.value});
      dialog.close();
      await loadProjects();
      await selectProject(project.id);
      toast('Проект создан');
    } catch (error) {
      result.className = 'notice warn'; result.textContent = error.message;
      create.disabled = false;
    }
  });
  dialog.replaceChildren(el('div', {class: 'dialog-body'},
    el('div', {class: 'dialog-head'},
      el('h2', {class: 'card-title', id: 'project-dialog-title', text: 'Новый проект'}),
      el('button', {type: 'button', class: 'icon-btn', 'aria-label': 'Закрыть', onclick: () => dialog.close()}, icon('close'))),
    el('label', {class: 'field', for: 'np-path'}, el('span', {text: 'Папка Windows'}), path),
    el('div', {class: 'actions'}, el('button', {type: 'button', class: 'btn btn-outline', text: 'Проверить доступ', onclick: check}), browse),
    result,
    el('label', {class: 'field', for: 'np-name'}, el('span', {text: 'Название'}), name),
    el('fieldset', {class: 'field'}, el('legend', {class: 'field-label', text: 'Режим'}),
      el('div', {class: 'radio-row'},
        el('label', {}, mirror, 'Mirror: копия в WSL, перенос после подтверждения'),
        el('label', {}, direct, 'Direct: правка папки Windows через WSL'))),
    el('label', {class: 'field', for: 'np-template'}, el('span', {text: 'Шаблон'}), template),
    el('div', {class: 'actions'}, create, el('button', {type: 'button', class: 'btn btn-outline', text: 'Отмена', onclick: () => dialog.close()}))));
  dialog.querySelector('fieldset').style.border = '0';
  dialog.querySelector('fieldset').style.padding = '0';
  dialog.querySelector('fieldset').style.margin = '0';
  dialog.showModal();
  path.focus();
}

/* ---------- Очередь и история ---------- */

export async function refreshQueue() {
  if (!state.connected) return;
  const text = document.getElementById('queue-text');
  try {
    const worker = await api('/worker');
    state.worker = worker;
    const counts = worker.counts || {};
    const running = (counts.running || 0) + (counts.cancel_requested || 0);
    if (!worker.alive) text.textContent = 'Очередь остановлена';
    else if (text.textContent === 'Очередь') text.textContent = running + ' выполняется · '
      + ((counts.queued || 0) + (counts.blocked || 0)) + ' в очереди';
  } catch (error) {
    text.textContent = error.status === 404 ? 'Сведения об очереди недоступны' : 'Очередь недоступна';
  } finally { refreshShell(); }
}

function openHistory() {
  const dialog = document.getElementById('history-dialog');
  dialog.addEventListener('close', () => {
    const trigger = document.querySelector('.activity-trigger');
    (trigger?.getClientRects().length ? trigger : document.querySelector('.attention-chip'))?.focus();
  }, {once: true});
  let offset = 0;
  const scope = el('select', {id: 'h-scope'},
    el('option', {value: 'current', text: 'Текущий проект'}), el('option', {value: 'all', text: 'Все проекты'}),
    el('option', {value: 'none', text: 'Без проекта'}));
  const kind = el('select', {id: 'h-kind'},
    el('option', {value: 'code', text: 'Код'}), el('option', {value: 'scene', text: '3D'}),
    el('option', {value: 'image', text: 'Изображения'}), el('option', {value: 'chat', text: 'Диалоги'}));
  kind.value = state.section;
  const status = el('select', {id: 'h-status'}, el('option', {value: '', text: 'Все'}),
    Object.entries(statusNames).filter(([key]) => key !== 'completed').map(([value, label]) => el('option', {value, text: label})));
  const archived = el('input', {type: 'checkbox', id: 'h-archived'});
  const list = el('div', {class: 'history-list', 'aria-live': 'polite'});
  const more = el('button', {type: 'button', class: 'btn btn-outline', text: 'Показать ещё', hidden: true});
  const names = new Map(state.projects.map(project => [project.id, project.name]));

  const load = async (append = false) => {
    if (!append) { offset = 0; list.replaceChildren(el('p', {class: 'empty', text: 'Загрузка…'})); }
    const params = new URLSearchParams({kind: kind.value, limit: '30', offset: String(offset), archived: String(archived.checked)});
    if (scope.value === 'current') projectQuery(params);
    if (scope.value === 'none') params.set('unassigned', 'true');
    if (status.value) params.set('status', status.value);
    try {
      const tasks = await api('/tasks?' + params);
      if (!append) list.replaceChildren();
      if (!tasks.length && !append) list.append(el('p', {class: 'empty', text: 'Подходящих задач нет.'}));
      for (const task of tasks) list.append(historyRow(task, names, dialog, () => load()));
      offset += tasks.length;
      more.hidden = tasks.length < 30;
    } catch (error) { list.replaceChildren(el('p', {class: 'empty', text: error.message})); }
  };
  for (const control of [scope, kind, status, archived]) control.addEventListener('change', () => load());
  more.addEventListener('click', () => load(true));
  dialog.replaceChildren(el('div', {class: 'dialog-body'},
    el('div', {class: 'dialog-head'},
      el('h2', {class: 'card-title', id: 'history-dialog-title', text: 'История задач'}),
      el('button', {type: 'button', class: 'icon-btn', 'aria-label': 'Закрыть', onclick: () => dialog.close()}, icon('close'))),
    el('div', {class: 'filters'},
      el('label', {class: 'field', for: 'h-scope'}, el('span', {text: 'Проект'}), scope),
      el('label', {class: 'field', for: 'h-kind'}, el('span', {text: 'Раздел'}), kind),
      el('label', {class: 'field', for: 'h-status'}, el('span', {text: 'Состояние'}), status),
      el('label', {class: 'check', for: 'h-archived'}, archived, 'Архив')),
    list, more));
  dialog.showModal();
  load();
}

function historyRow(task, names, dialog, reload) {
  const where = task.project_id ? names.get(task.project_id) || 'проект' : 'без проекта';
  const open = el('button', {type: 'button', class: 'open', onclick: async () => {
    dialog.close();
    try { await openTask(task); } catch (error) { showError(error); }
  }},
  el('span', {text: task.request.slice(0, 140)}),
  el('span', {text: statusLabel(task.status) + ' · ' + fmtDateTime(task.created) + ' · ' + where}));
  const row = el('div', {class: 'history-row'}, el('span', {class: 'dot ' + dotFor(task.status)}), open);
  if (task.archived) return row;
  if (task.status === 'queued') {
    row.append(el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Убрать из очереди', onclick: async () => {
      if (!await confirmAction('Удаление из очереди', 'Убрать задачу из очереди? История и файлы сохранятся.')) return;
      try { await api('/tasks/' + task.id + '/queue', {method: 'DELETE'}); reload(); refreshQueue(); } catch (error) { showError(error); }
    }}));
  } else if (!ACTIVE.includes(task.status)) {
    row.append(el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'В архив', onclick: async () => {
      if (!await confirmAction('Архивация задачи', 'Скрыть запись задачи в архив? База, сообщения и артефакты сохранятся.')) return;
      try { await api('/tasks/' + task.id + '/history', {method: 'DELETE'}); reload(); } catch (error) { showError(error); }
    }}));
  }
  return row;
}

export function dotFor(status) {
  if (status === 'awaiting_approval') return 'waiting';
  if (['running', 'cancel_requested', 'done', 'completed'].includes(status)) return 'done';
  if (FAILED.includes(status)) return 'failed';
  return 'idle';
}

export async function openTask(task, {report = false} = {}) {
  if ((task.project_id || null) !== state.projectId) await selectProject(task.project_id || null);
  const target = task.kind === 'chat' ? 'code' : task.kind;
  setSection(target);
  emit('open-task', {id: task.id, kind: task.kind, chatId: task.chat_id,
    approval: task.status === 'awaiting_approval', report});
}

/* ---------- Разделы и узкий экран ---------- */

const roots = {};
const drafts = projectDrafts(api);
let draftEpoch = 0, restoringDraft = false, pendingValues = {}, scrollPositions = {};

function controls(root) {
  return [...root.form.querySelectorAll('input[id]:not([type=file]),select[id],textarea[id]')];
}

export function recordDraft(section) {
  const root = roots[section];
  if (!state.connected || restoringDraft || !root) return;
  const values = {...pendingValues[section]};
  for (const field of controls(root)) {
    if (field.id in (pendingValues[section] || {})) continue;
    values[field.id] = field.type === 'checkbox' ? field.checked : field.value;
  }
  Object.assign(values, sections[section].draftSelection?.());
  if (section === state.section) scrollPositions[section] = Math.round(document.getElementById('feed').scrollTop);
  values.scroll = scrollPositions[section] || 0;
  drafts.save(state.projectId, section, values);
}

export function applyDraftChoices(section) {
  for (const field of controls(roots[section])) {
    const pending = pendingValues[section];
    if (!pending || !(field.id in pending)) continue;
    if (field.tagName === 'SELECT' && ![...field.options].some(option => option.value === pending[field.id] && !option.disabled)) continue;
    if (field.type === 'checkbox') field.checked = pending[field.id];
    else field.value = pending[field.id];
    delete pending[field.id];
    if (field.tagName === 'SELECT') sections[section].draftField?.(field);
  }
}

async function changeProjectView() {
  const version = ++draftEpoch, project = state.projectId;
  restoringDraft = true;
  pendingValues = {};
  scrollPositions = {};
  for (const [section, root] of Object.entries(roots)) {
    root.form.inert = true;
    for (const field of controls(root)) {
      const value = root.defaults[field.id];
      if (field.type === 'checkbox') field.checked = Boolean(value);
      else if (field.tagName !== 'SELECT' || [...field.options].some(option => option.value === value && !option.disabled)) field.value = value || '';
      else field.selectedIndex = [...field.options].findIndex(option => !option.disabled);
    }
    sections[section].resetDraft?.();
  }
  emit('project');
  const values = await drafts.load(project).catch(error => { if (version === draftEpoch) showError(error); return {}; });
  if (version !== draftEpoch) return;
  for (const [section, root] of Object.entries(roots)) {
    const value = values[section] || {};
    scrollPositions[section] = Number.isInteger(value.scroll) ? Math.max(0, value.scroll) : 0;
    pendingValues[section] = Object.fromEntries(controls(root).filter(field => field.id in value).map(field => [field.id, value[field.id]]));
    applyDraftChoices(section);
    sections[section].restoreDraft?.(value);
    root.form.inert = false;
  }
  document.getElementById('feed').scrollTo(0, scrollPositions[state.section] || 0);
  restoringDraft = false;
}

export function setSection(name) {
  if (name === 'settings' && state.view !== 'workspace') settingsReturnSection = state.section;
  if (hasWorkspace(name)) {
    if (state.view === "section") recordDraft(state.section);
    state.view = "workspace";
    document.getElementById("project-overview").hidden = true;
    document.getElementById("overview-button").setAttribute("aria-pressed", "false");
    for (const root of Object.values(roots)) { root.form.hidden = true; root.work.hidden = true; }
    sessionStorage.setItem("agentos-v3-workspace", name);
    document.getElementById("feed").scrollTo(0, 0);
    closeRail();
    emit("section", name);
    return;
  }
  if (!sections[name]) return;
  const changed = name !== state.section;
  if (changed && state.view === 'section') recordDraft(state.section);
  state.section = name;
  state.view = 'section';
  document.getElementById('project-overview').hidden = true;
  document.getElementById('overview-button').setAttribute('aria-pressed', 'false');
  sessionStorage.setItem('agentos-section', name);
  sessionStorage.removeItem("agentos-v3-workspace");
  for (const [key, root] of Object.entries(roots)) {
    root.form.hidden = key !== name;
    root.work.hidden = key !== name;
  }
  if (changed) document.getElementById('feed').scrollTo(0, scrollPositions[name] || 0);
  emit('section', name);
}

export function showOverviewView() {
  if (state.view === 'section') recordDraft(state.section);
  state.view = 'overview';
  for (const root of Object.values(roots)) { root.form.hidden = true; root.work.hidden = true; }
  document.getElementById('project-overview').hidden = false;
  document.getElementById('overview-button').setAttribute('aria-pressed', 'true');
  emit('section', 'overview');
}

let settingsReturnSection = 'code';
export function showSystemView() {
  if (document.getElementById('settings-view').hidden) setSection('settings');
}
export function closeSystemView() { setSection(settingsReturnSection); }

function openRail() {
  document.body.classList.add('rail-open');
  document.getElementById('backdrop').hidden = false;
  document.getElementById('rail-open').setAttribute('aria-expanded', 'true');
  document.querySelector('#project-list button')?.focus();
}

function focusProjects() {
  if (matchMedia('(max-width:899.98px)').matches) openRail();
  else {
    if (document.body.classList.contains('v3-nav-collapsed')) document.getElementById('v3-nav-toggle').click();
    document.getElementById('rail-project-select').focus();
  }
}
function closeRail() {
  if (!document.body.classList.contains('rail-open')) return;
  document.body.classList.remove('rail-open');
  document.getElementById('backdrop').hidden = true;
  const opener = document.getElementById('rail-open');
  opener.setAttribute('aria-expanded', 'false');
  opener.focus();
}

function boot() {
  const theme = sessionStorage.getItem("agentos-theme");
  if (["dark", "light"].includes(theme)) document.documentElement.dataset.theme = theme;
  state.token = sessionStorage.getItem('agentos-token') || '';
  const storedProject = sessionStorage.getItem('agentos-project');
  state.projectId = storedProject && storedProject !== 'none' ? storedProject : null;
  const form = document.getElementById('form-col');
  const work = document.getElementById('work-col');
  for (const [name, module] of Object.entries(sections)) {
    const formRoot = el('div', {class: 'form-col-inner', dataset: {section: name}});
    const workRoot = el('div', {class: 'work-col', dataset: {section: name}});
    workRoot.style.flex = 'none';
    form.append(formRoot); work.append(workRoot);
    roots[name] = {form: formRoot, work: workRoot};
    module.mount(formRoot, workRoot);
    const root = roots[name];
    root.defaults = Object.fromEntries(controls(root).map(field => [field.id, field.type === 'checkbox' ? field.checked : field.value]));
    const saveInput = event => {
      if (pendingValues[name]) delete pendingValues[name][event.target.id];
      recordDraft(name);
    };
    formRoot.addEventListener('input', saveInput);
    formRoot.addEventListener('change', saveInput);
  }
  document.getElementById('feed').addEventListener('scroll', () => {
    if (state.view === 'section') recordDraft(state.section);
  }, {passive: true});
  window.addEventListener('pagehide', () => {
    for (const section of Object.keys(sections)) drafts.flush(state.projectId, section)?.catch(() => {});
  });
  const systemRoot = document.getElementById('settings-content');
  const systemLinks = el('div', {id: 'system-list', class: 'system-list'});
  document.getElementById('settings-nav').append(systemLinks);
  system.mount(systemRoot, systemLinks);
  activity.mount(document.getElementById('activity'));
  mountProjectAdmin();
  mountOverview(form, work);
  mountComposer(form, roots);
  mountTaskFeed(document.getElementById('task-feed'), () => code.draftSelection().taskId);
  mountWorkspaces(work, {
    select: name => { closeRail(); setSection(name); },
    rail: () => document.body.classList.contains("rail-open") ? closeRail() : openRail(),
    chat: () => code.openStudioTab("chat"),
    agent: () => { document.querySelector('#section-switch [data-section="auto"]')?.click(); code.openStudioTab("report"); },
    code: () => { document.querySelector('#section-switch [data-section="code"]')?.click(); code.openStudioTab("report"); },
    imageForm: () => document.getElementById("image-prompt")?.focus(),
    gallery: () => document.getElementById("gallery-title")?.scrollIntoView({block:"nearest"}),
    trash: image.openProjectTrash,
    sceneHistory: openHistory,
    sceneInspector: scene.inspector,
    studioHistory: openHistory,
    newStudioTask: code.newStudioTask,
    imageBatch: () => document.getElementById("image-prompt")?.form.dispatchEvent(new Event("agentos-composer-options")),
    parametric: () => {
      const engine = document.getElementById("scene-backend");
      engine.value = "openscad";
      engine.dispatchEvent(new Event("change", {bubbles:true}));
    },
    gameAssets: () => {
      const engine = document.getElementById('scene-backend');
      engine.value = 'character';
      engine.dispatchEvent(new Event('change', {bubbles:true}));
      scene.focusPrompt();
    },
    ordinaryScene: () => {
      const engine = document.getElementById('scene-backend');
      if (!engine.querySelector('[value="blender"]').disabled) {
        engine.value = 'blender';
        engine.dispatchEvent(new Event('change', {bubbles:true}));
      }
      scene.focusPrompt();
    },
  });

  document.getElementById('system-summary').addEventListener('click', () => system.openSystem());
  document.getElementById('v3-top-settings').addEventListener('click', () => system.openSettings());
  document.getElementById('v3-top-model').addEventListener('click', () => setSection('models'));
  document.getElementById('v3-top-project').addEventListener('click', focusProjects);
  document.getElementById('rail-project-select').addEventListener('change', event => {
    selectProject(event.target.value || null).catch(error => { renderProjects(); showError(error); });
  });
  document.getElementById('v3-modes-switch').addEventListener('click', () => document.getElementById('v3-context-toggle').click());
  document.getElementById('rail-open').append(icon('menu'));
  document.getElementById('new-project').prepend(icon('plus'));
  document.getElementById('new-project').addEventListener('click', openProjectDialog);
  document.getElementById('open-history').addEventListener('click', openHistory);
  on('studio-history-all', openHistory);
  document.getElementById('rail-open').addEventListener('click', openRail);
  document.getElementById('rail-close').addEventListener('click', closeRail);
  document.getElementById('backdrop').addEventListener('click', closeRail);
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || document.querySelector('dialog[open]')) return;
    if (document.body.classList.contains('rail-open')) closeRail();
    else if (!document.getElementById('settings-view').hidden) closeSystemView();
  });

  const section = sessionStorage.getItem('agentos-section');
  setSection(sessionStorage.getItem("agentos-v3-workspace") || (sections[section] ? section : "code"));
  setInterval(() => { if (state.connected) refreshQueue(); }, 4000);
  setInterval(async () => {
    if (!state.connected) return;
    try {
      const previous = state.projectId;
      await loadProjects(); renderTopbar();
      if (state.projectId !== previous) await changeProjectView();
    } catch { /* сообщит api() */ }
  }, 15000);
  connect();
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
else boot();
