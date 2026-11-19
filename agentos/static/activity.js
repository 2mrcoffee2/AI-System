// Центр активности доступен из любого проекта и раздела.
import {api, el, fmtDuration, on, openTask, showError, state, statusLabel} from './panel.js';

const sections = {code: 'Код', chat: 'Диалог', scene: '3D', image: 'Изображения'};
const stages = {plan: 'планирование', model: 'модель', tool: 'инструмент', generate: 'генерация',
  prepare_result: 'сохранение', render: 'рендер'};
let summary, toggle, list, details, controller, known = null;
let notify = sessionStorage.getItem('agentos-notifications') === 'on';

export function notificationSetting() {
  const button = el('button', {type: 'button', class: 'btn btn-outline',
    text: notify ? 'Выключить уведомления браузера' : 'Включить уведомления браузера'});
  button.disabled = !('Notification' in window);
  button.onclick = async () => {
    if (!notify && await Notification.requestPermission() !== 'granted') {
      button.textContent = 'Уведомления браузера запрещены';
      return;
    }
    notify = !notify;
    sessionStorage.setItem('agentos-notifications', notify ? 'on' : 'off');
    button.textContent = notify ? 'Выключить уведомления браузера' : 'Включить уведомления браузера';
  };
  return button;
}

function label(task) {
  return (task.project_name || 'Без проекта') + ' · ' + (sections[task.kind] || task.kind) + ' · ' + task.id.slice(0, 8);
}

function render(data) {
  const count = data.approvals.length;
  document.title = (count ? '(' + count + ') ' : '') + 'Agent-OS';
  const text = data.running.length + ' выполняется · ' + count + ' ждут вас · ' + data.queued.length + ' в очереди';
  if (summary.textContent !== text) summary.textContent = text;
  const focused = document.activeElement?.dataset?.activity;
  const groups = [[data.running, 'Выполняются'], [data.approvals, 'Ждут решения'],
    [data.queued, 'В очереди'], [data.recent, 'Недавние']];
  list.replaceChildren(...groups.filter(([rows]) => rows.length).map(([rows, title]) =>
    el('section', {}, el('h3', {text: title}), ...rows.map(task => {
      const detail = task.waiting?.text || (task.stage ? stages[task.stage] || task.stage : statusLabel(task.status));
      return el('button', {type: 'button', class: 'btn btn-outline activity-row',
        dataset: {activity: task.approval_id || task.id},
        onclick: async () => {
          details.open = false;
          try { await openTask(task); } catch (error) { showError(error); }
        }}, el('strong', {text: label(task)}),
        el('span', {text: detail + (task.age_s || task.elapsed_s ? ' · ' + fmtDuration(task.age_s ?? task.elapsed_s) : '')}));
    }))));
  if (focused) [...list.querySelectorAll('button')].find(button => button.dataset.activity === focused)?.focus();
  if (!list.children.length) list.append(el('p', {class: 'hint', text: 'Событий пока нет.'}));
  const active = new Set(data.approvals.map(task => task.approval_id));
  if (known && notify && 'Notification' in window && Notification.permission === 'granted') {
    for (const task of data.approvals.filter(item => !known.has(item.approval_id))) {
      const note = new Notification('Agent-OS: ждёт вашего решения', {body: label(task), silent: true});
      note.onclick = () => { window.focus(); openTask(task).catch(showError); note.close(); };
    }
  }
  known = active;
}

export async function showQueued(id) {
  try {
    const data = await api('/activity');
    render(data);
    const task = data.queued.find(item => item.id === id);
    if (!task) return;
    const node = el('div', {class: 'toast', role: 'status'}, (sections[task.kind] || 'Задача') + ' · ' + task.waiting.text + ' ',
      el('button', {type: 'button', class: 'btn btn-outline', text: 'Открыть', onclick: () => {
        node.remove();
        openTask(task.waiting.blocker || task).catch(showError);
      }}));
    document.querySelector('.toast')?.remove();
    document.body.append(node);
    setTimeout(() => node.remove(), 8500);
  } catch { /* старая версия панели продолжает показывать обычную очередь */ }
}

async function subscribe(signal) {
  while (!signal.aborted) {
    try {
      render(await api('/activity', {signal}));
      const response = await api('/activity/events', {raw: true, signal});
      if (!response.headers.get('content-type')?.includes('text/event-stream')) return;
      const reader = response.body.getReader(), decoder = new TextDecoder();
      let buffer = '';
      for (;;) {
        const {done, value} = await reader.read();
        if (done || signal.aborted) break;
        buffer += decoder.decode(value, {stream: true});
        let index;
        while ((index = buffer.indexOf('\n\n')) >= 0) {
          const frame = buffer.slice(0, index);
          buffer = buffer.slice(index + 2);
          const line = frame.split('\n').find(part => part.startsWith('data: '));
          if (line) render(JSON.parse(line.slice(6)));
        }
      }
    } catch (error) { if (signal.aborted || [401, 404].includes(error.status)) return; }
    await new Promise(resolve => setTimeout(resolve, 2000));
  }
}

export function mount(root) {
  summary = el('span', {'aria-live': 'polite', text: 'Проверяем очередь…'});
  list = el('div', {class: 'activity-list'});
  toggle = el('summary', {'aria-label': 'Уведомления', text: '🔔 Уведомления'});
  details = el('details', {class: 'activity-details'}, toggle, list);
  details.addEventListener('keydown', event => {
    if (event.key === 'Escape') { details.open = false; toggle.focus(); }
  });
  root.append(summary, details);
  on('connected', () => {
    controller?.abort();
    controller = new AbortController();
    subscribe(controller.signal);
  });
}
