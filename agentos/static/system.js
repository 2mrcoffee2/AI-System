// Раздел «Система»: состояние сервисов, команды исправления, настройки и память проекта.
import {
  api, closeSystemView, commandLine, el, fmtTime, on, postJson, showError, showSystemView, state, toast,
} from './panel.js';

const RAIL = ['ollama', 'docker', 'comfyui', 'image_3d', 'vision'];
const STATE_TEXT = {ok: 'работает', warn: 'требует внимания', error: 'не готов', unknown: 'недоступно'};
let root = null, rail = null, focusId = null, loading = null;

export function mount(viewRoot, railRoot) {
  root = viewRoot; rail = railRoot;
  renderRail();
  on('project', () => { if (state.view === 'system') renderView(); });
  setInterval(() => { if (state.connected) refreshSystem(); }, 60000);
}

/** Получить сводный статус; без эндпоинта показать «недоступно». */
export function refreshSystem() {
  if (loading) return loading;
  loading = (async () => {
    try {
      state.system = await api('/system/status');
    } catch (error) {
      state.system = {services: RAIL.map(id => ({id, name: railName(id), state: 'unknown', detail: 'недоступно',
        fix: error.status === 404 ? 'Обновите backend панели: нет GET /system/status' : error.message, command: null}))};
    } finally { loading = null; }
    renderRail();
    if (state.view === 'system') renderView();
    document.dispatchEvent(new CustomEvent('agentos-system'));
    return state.system;
  })();
  return loading;
}

export function service(id) { return state.system?.services.find(item => item.id === id) || null; }

/** Блок «что не готово и как исправить» для форм разделов. */
export function fixBlock(ids) {
  const items = ids.map(service).filter(item => item && item.state !== 'ok');
  return items.map(item => el('div', {class: 'explain warn'},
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
  const ids = [...RAIL];
  if (services.some(item => item.id === 'sandbox' && item.state !== 'ok')) ids.splice(2, 0, 'sandbox');
  rail.replaceChildren(...ids.map(id => services.find(item => item.id === id)).filter(Boolean).map(item =>
    el('button', {type: 'button', class: 'system-row',
      'aria-label': item.name + ': ' + item.detail + (item.state === 'ok' ? '' : '. Открыть раздел «Система»'),
      onclick: () => openSystem(item.id)},
    el('span', {class: 'dot ' + (item.state === 'unknown' ? 'idle' : item.state)}),
    el('span', {class: 'name', text: item.name}),
    el('span', {class: 'state', text: item.detail}))));
}

export function openSystem(id = null) {
  focusId = id;
  showSystemView();
  root.hidden = false;
  renderView();
  refreshSystem();
  root.querySelector('h2')?.focus();
}

export function hideView() { if (root) root.hidden = true; }

function renderView() {
  const services = state.system?.services || [];
  const rows = services.map(item => el('tr', {id: 'svc-' + item.id},
    el('td', {}, el('div', {text: item.name}), focusId === item.id ? el('span', {class: 'hint', text: 'выбрано'}) : null),
    el('td', {class: 'state'}, el('span', {class: 'dot ' + (item.state === 'unknown' ? 'idle' : item.state)}), ' ',
      el('span', {text: item.detail || STATE_TEXT[item.state]})),
    el('td', {}, item.state === 'ok' && !item.fix ? el('span', {class: 'muted', text: 'ничего'}) :
      [item.fix ? el('div', {text: item.fix}) : null, item.command ? commandLine(item.command) : null])));
  const card = el('section', {class: 'card', 'aria-labelledby': 'system-title'},
    el('div', {class: 'card-head'},
      el('h2', {class: 'card-title', id: 'system-title', tabindex: '-1', text: 'Система'}),
      el('div', {class: 'actions'},
        el('span', {class: 'card-sub', text: state.system?.checked_at ? 'проверено ' + fmtTime(state.system.checked_at) : ''}),
        el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Проверить снова', onclick: () => refreshSystem()}),
        el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Вернуться к разделу', onclick: closeSystemView}))),
    services.length ? el('div', {class: 'table-wrap'}, el('table', {class: 'status'},
      el('thead', {}, el('tr', {}, el('th', {text: 'Сервис'}), el('th', {text: 'Состояние'}), el('th', {text: 'Что делать'}))),
      el('tbody', {}, rows))) : el('p', {class: 'empty', text: 'Проверка сервисов…'}));
  root.replaceChildren(card, settingsCard(), memoryCard(), evalsCard());
  if (focusId) root.querySelector('#svc-' + focusId)?.scrollIntoView({block: 'nearest'});
}

function settingsCard() {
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
    el('div', {class: 'card-head'}, el('h2', {class: 'card-title', text: 'Настройки'}),
      el('span', {class: 'card-sub', text: 'config.local.yaml и .env, затем перезапуск панели'})), body);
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
          if (!confirm('Удалить только эту заметку памяти?')) return;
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
