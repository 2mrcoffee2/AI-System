// Карточка проекта и ссылки на последние задачи.
import {api, el, fmtDateTime, on, openTask, showError, setSection, showOverviewView, state, statusLabel} from './panel.js';

export function mountOverview(form, work) {
  const card = el('section', {id: 'project-overview', class: 'card', hidden: true, 'aria-labelledby': 'overview-title'});
  const button = el('button', {id: 'overview-button', type: 'button', class: 'btn btn-outline',
    'aria-pressed': 'false', text: 'Обзор', onclick: () => { showOverviewView(); load(); }});
  document.getElementById('queue-actions').append(button);
  work.append(card);
  let version = 0;
  on('project', () => { if (state.view === 'overview') load(); });

  async function load() {
    const project = state.projectId, stamp = ++version;
    const title = el('h2', {id: 'overview-title', class: 'card-title', text: 'Обзор проекта'});
    const back = el('button', {type: 'button', class: 'btn btn-outline', text: 'К задачам', onclick: () => setSection(state.section)});
    const paragraph = text => el('p', {class: 'empty', text});
    card.replaceChildren(title, back, paragraph(project ? 'Загрузка…' : 'Выберите проект, чтобы увидеть обзор.'));
    if (!project) return;
    try {
      const value = await api('/projects/' + encodeURIComponent(project) + '/overview');
      if (stamp !== version || project !== state.projectId || state.view !== 'overview') return;
      const props = [['Папка Windows', value.windows_path], ['Приватность', value.privacy === 'open' ? 'Открытый' : 'Закрытый'],
        ['Синхронизация', value.mode_sync + ' · ' + value.sync_status], ['Стек', value.stack],
        ['Последняя активность', value.activity_at ? fmtDateTime(value.activity_at) : 'Пока нет'],
        ['Задачи', value.counts.tasks], ['Готовые изображения', value.counts.images]];
      card.replaceChildren(...[title, back, el('strong', {text: value.name}), el('p', {text: value.description || 'Описание пока не заполнено.'}),
        el('dl', {}, ...props.flatMap(([key, text]) => [el('dt', {text: key}), el('dd', {text: String(text)})])),
        el('h3', {text: 'Последние задачи'}), ...value.recent.map(task => el('button', {
          type: 'button', class: 'btn btn-outline activity-row',
          text: task.request.slice(0, 120) + ' · ' + statusLabel(task.status), onclick: () => openTask(task).catch(showError),
        })), value.recent.length ? null : paragraph('В проекте пока нет задач.')].filter(Boolean));
    } catch (error) {
      if (stamp === version && state.view === 'overview') card.replaceChildren(title, back, paragraph(error.message));
    }
  }
}
