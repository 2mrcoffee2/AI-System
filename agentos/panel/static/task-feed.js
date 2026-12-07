// Короткие записи в ленте открываются тем же маршрутом, что и история.
import {ACTIVE, api, dotFor, el, fmtDateTime, on, openTask, projectQuery, showError, state, statusLabel} from './panel.js';

export function mountTaskFeed(root, selected) {
  let epoch = 0;

  async function refresh() {
    const version = ++epoch;
    if (!state.connected || state.section !== 'code' || state.view !== 'section') {
      root.replaceChildren();
      return;
    }
    try {
      const rows = await api('/tasks?' + projectQuery(new URLSearchParams({kind: 'code', limit: '10'})));
      if (version !== epoch) return;
      const current = selected() || (rows.find(task => ACTIVE.includes(task.status)) || rows[0])?.id;
      root.replaceChildren(...rows.filter(task => task.id !== current).slice(0, 2).reverse().map(task =>
        el('article', {class: 'card feed-task'},
          el('span', {class: 'dot ' + dotFor(task.status)}),
          el('span', {class: 'feed-task-name', text: 'Задача ' + task.id.slice(0, 8) + ' · ' + task.request}),
          el('span', {class: 'pill pill-' + dotFor(task.status), text: statusLabel(task.status)}),
          el('span', {class: 'muted small', text: fmtDateTime(task.created)}),
          el('button', {type: 'button', class: 'btn btn-outline btn-small',
            text: task.status === 'done' ? 'Открыть отчёт' : 'Подробнее',
            onclick: () => openTask(task, {report: task.status === 'done'}).catch(showError)}))));
    } catch { if (version === epoch) root.replaceChildren(); }
  }

  on('project', () => { root.replaceChildren(); refresh(); });
  on('connected', refresh);
  on('section', refresh);
  on('task-selection', refresh);
}
