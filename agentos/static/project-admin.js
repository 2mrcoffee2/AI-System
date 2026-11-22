// Редактирование реестра. Для опасных изменений требуется отдельное подтверждение.
import {api, currentProject, el, loadProjects, on, postJson, selectProject, showError, state, toast} from './panel.js';
import {confirmAction} from './dialog.js';

const endpoint = id => '/projects/' + encodeURIComponent(id);
const action = (text, onclick, style = 'btn-outline') => el('button', {type: 'button', class: 'btn ' + style, text, onclick});
const field = (name, control) => el('label', {class: 'field'}, el('span', {text: name}), control);

function select(options, value) {
  const control = el('select', {}, options.map(([id, title]) => el('option', {value: id, text: title})));
  control.value = value;
  return control;
}

async function refresh(id) {
  await loadProjects();
  await selectProject(id && state.projects.some(project => project.id === id) ? id : null);
}

async function confirmDelete(dialog, project, detach, button) {
  const title = detach ? 'Только отвязать папку' : 'Удалить данные Agent-OS';
  const detail = detach ? 'Данные остаются в архиве.' : 'Внутренняя копия, чаты, задачи, галерея и память будут удалены.';
  if (!await confirmAction(title, 'Файлы в папке Windows никогда не удаляются.\n\n' + detail, {word: project.name})) return;
  button.disabled = true;
  try {
    await api(endpoint(project.id), {method: 'DELETE', body: JSON.stringify({name: project.name, detach})});
    dialog.close();
    await refresh(null);
    toast(detach ? 'Проект отвязан и архивирован' : 'Данные Agent-OS удалены');
  } catch (error) { showError(error); }
  finally { button.disabled = false; }
}

async function open(dialog, id) {
  try {
    const [project, stacks, providers] = await Promise.all([
      api(endpoint(id)), api('/stacks'), api('/images/presets').catch(() => []),
    ]);
    const name = el('input', {required: true, maxlength: '100', value: project.name});
    const description = el('textarea', {maxlength: '4000'});
    description.value = project.description;
    const stack = select(stacks.stacks.map(item => [item.name, item.title]), project.stack);
    const preset = select([['', 'Автоматически'], ...providers.map(item => [item.name, item.title])], project.preset);
    const mode = select([['mirror', 'Копия (mirror)'], ['direct', 'Прямой (direct)']], project.mode_sync);
    const privacy = select([['confidential', 'Закрытый'], ['open', 'Открытый']], project.privacy);
    let saving = false;
    const form = el('form', {class: 'stack', onsubmit: async event => {
      event.preventDefault();
      if (saving) return;
      const confirmSync = mode.value !== project.mode_sync;
      const changePrivacy = privacy.value !== project.privacy;
      const confirmOpen = changePrivacy && privacy.value === 'open';
      const body = {name: name.value, description: description.value, stack: stack.value, preset: preset.value,
        mode_sync: mode.value, privacy: privacy.value, confirm_open: confirmOpen, confirm_sync: confirmSync};
      const questions = [];
      if (confirmSync) questions.push('Сменить режим синхронизации? В direct рабочая папка находится в Windows.\n'
        + 'Синхронизация: ' + project.mode_sync + ' → ' + body.mode_sync);
      if (changePrivacy) questions.push((confirmOpen
        ? 'Открыть проект? Внешняя передача по-прежнему требует отдельного согласия.'
        : 'Закрыть проект?') + '\nПриватность: ' + project.privacy + ' → ' + body.privacy);
      saving = true;
      try {
        if (questions.length && !await confirmAction('Изменение проекта',
          'Проект: ' + project.name + '\n\n' + questions.join('\n\n'))) return;
        await api(endpoint(id), {method: 'PATCH', body: JSON.stringify(body)});
        dialog.close();
        await refresh(id);
      } catch (error) { showError(error); }
      finally { saving = false; }
    }},
    el('h2', {id: 'manage-project-title', text: 'Управление проектом'}),
    el('p', {class: 'mono', text: project.detached ? 'Папка отвязана' : project.windows_path}),
    field('Имя', name), field('Описание', description), field('Стек по умолчанию', stack),
    field('Пресет изображений по умолчанию', preset), field('Синхронизация', mode), field('Приватность', privacy),
    el('div', {class: 'actions'},
      el('button', {type: 'submit', class: 'btn btn-primary', disabled: Boolean(project.archived), text: 'Сохранить проект'}),
      project.detached ? null : action(project.archived ? 'Восстановить проект' : 'Архивировать проект', async () => {
        try {
          await postJson(endpoint(id) + (project.archived ? '/restore' : '/archive'), {});
          dialog.close();
          await refresh(project.archived ? id : null);
        } catch (error) { showError(error); }
      }), project.detached ? null : action('Только отвязать папку', event => confirmDelete(dialog, project, true, event.currentTarget)),
      action('Удалить данные Agent-OS', event => confirmDelete(dialog, project, false, event.currentTarget), 'btn-danger'),
      action('Закрыть', () => dialog.close())));
    dialog.replaceChildren(form);
    if (!dialog.open) dialog.showModal();
  } catch (error) { showError(error); }
}

export function mountProjectAdmin() {
  const dialog = document.getElementById('manage-project-dialog');
  const button = action('Управление проектом', () => open(dialog, state.projectId));
  button.hidden = true;
  document.getElementById('queue-actions').append(button);
  on('project', () => { button.hidden = !currentProject(); });
  document.getElementById('queue-actions').append(action('Архив проектов', async () => {
    try {
      const archived = (await api('/projects?include_archived=true')).filter(item => item.archived);
      dialog.replaceChildren(el('h2', {id: 'manage-project-title', text: 'Архив проектов'}),
        ...archived.map(item => action(item.name, () => open(dialog, item.id))),
        archived.length ? null : el('p', {text: 'В архиве пока нет проектов.'}),
        action('Закрыть', () => dialog.close()));
      dialog.showModal();
    } catch (error) { showError(error); }
  }));
}
