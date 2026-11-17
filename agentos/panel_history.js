'use strict';

let currentChat = null, chatRecord = null, chatVersion = 0, chatSignature = '';
let lastActivity = null, lastTaskStatus = null;

function resetChat() {
  currentChat = null; chatRecord = null; chatSignature = ''; chatVersion++;
  $('chat-title').textContent = 'Начните новый чат';
  $('chat-messages').textContent = 'Чаты сохраняются отдельно от журнала задач.';
  $('chat-jobs').replaceChildren();
  $('chat-memory').checked = false;
  $('rename-chat').disabled = true; $('archive-chat').disabled = true;
}

async function refreshChats() {
  if (!connected) return;
  const version = ++chatVersion, project = currentProject, kind = domain;
  const params = new URLSearchParams({kind, q: $('chat-search').value,
    order: $('chat-sort').value, archived: $('chat-archived').checked});
  if (project) params.set('project_id', project); else params.set('unassigned', true);
  const rows = await api('/chats?' + params);
  if (version !== chatVersion || project !== currentProject || kind !== domain) return;
  $('chats').replaceChildren();
  if (!rows.length) $('chats').textContent = 'Чатов пока нет. Создайте новый.';
  for (const chat of rows) {
    const button = document.createElement('button');
    button.className = 'item secondary' + (chat.id === currentChat ? ' selected' : '');
    button.textContent = chat.title + ' · ' + new Date(chat.updated).toLocaleString() +
      ' · ' + chat.kind + (chat.status ? ' · ' + statusLabel(chat.status) : '');
    button.setAttribute('aria-pressed', chat.id === currentChat);
    button.onclick = () => openChat(chat.id).catch(showError);
    $('chats').append(button);
  }
}

async function openChat(id) {
  clearTask(); currentChat = id; chatSignature = '';
  await refreshChatDetail();
  await refreshChats();
}

async function refreshChatDetail() {
  if (!currentChat || !connected) return;
  const id = currentChat, project = currentProject, kind = domain;
  const chat = await api('/chats/' + id);
  if (id !== currentChat || project !== currentProject || kind !== domain) return;
  if (chat.project_id !== project || chat.kind !== kind) { resetChat(); return; }
  chatRecord = chat;
  $('chat-title').textContent = chat.title;
  $('chat-context').textContent = (project ? projects.find(p => p.id === project)?.name : 'Без проекта') +
    ' · ' + kind + (chat.archived ? ' · архив' : '');
  $('chat-memory').checked = Boolean(chat.memory_enabled);
  $('rename-chat').disabled = false; $('archive-chat').disabled = false;
  $('archive-chat').textContent = chat.archived ? 'Восстановить' : 'Архивировать';
  $('send-message').disabled = Boolean(chat.archived) || kind !== 'code';
  $('chat-compose').hidden = kind !== 'code';
  const signature = JSON.stringify([chat.messages, chat.tasks]);
  if (signature === chatSignature) return;
  chatSignature = signature;
  const area = $('chat-messages'), atEnd = area.scrollHeight - area.scrollTop - area.clientHeight < 120;
  area.replaceChildren();
  if (!chat.messages.length) area.textContent = 'Сообщений пока нет. Напишите модели или создайте задачу.';
  for (const message of chat.messages) {
    const article = document.createElement('article');
    article.className = 'chat-message ' + message.role;
    const label = document.createElement('small'), content = document.createElement('p');
    label.textContent = (message.role === 'user' ? 'Вы' : 'Agent-OS') + ' · ' + new Date(message.created).toLocaleString();
    content.textContent = message.content;
    article.append(label, content); area.append(article);
  }
  if (atEnd) area.scrollTop = area.scrollHeight;
  $('chat-jobs').replaceChildren();
  for (const job of chat.tasks) {
    const button = document.createElement('button');
    button.className = 'secondary';
    button.textContent = job.kind + ' · ' + statusLabel(job.status) + ' · ' + job.id.slice(0, 8);
    button.onclick = () => selectTask(job.id).catch(showError);
    if (job.kind !== 'chat') $('chat-jobs').append(button);
    else {
      const status = document.createElement('span');
      status.textContent = 'Ответ модели: ' + statusLabel(job.status);
      $('chat-jobs').append(status);
      if (['queued', 'running', 'awaiting_approval'].includes(job.status)) {
        const cancel = document.createElement('button');
        cancel.className = 'secondary'; cancel.textContent = 'Отменить ответ';
        cancel.onclick = () => api('/tasks/' + job.id + '/cancel', {method: 'POST'}).then(refreshChatDetail).catch(showError);
        $('chat-jobs').append(cancel);
      }
    }
  }
}

async function editChat(fields) {
  if (!chatRecord) return;
  await api('/chats/' + chatRecord.id, {method: 'PATCH', body: JSON.stringify({
    title: chatRecord.title, archived: Boolean(chatRecord.archived),
    memory_enabled: Boolean(chatRecord.memory_enabled), ...fields})});
  await refreshChatDetail(); await refreshChats();
}

$('new-chat').onclick = async () => {
  try {
    const project = currentProject, kind = domain;
    const chat = await api('/chats', {method: 'POST', body: JSON.stringify({project_id: project, kind})});
    if (project === currentProject && kind === domain) await openChat(chat.id);
  } catch (error) { showError(error); }
};
$('rename-chat').onclick = () => {
  const title = prompt('Новое название чата', chatRecord?.title);
  if (title?.trim()) editChat({title: title.trim()}).catch(showError);
};
$('archive-chat').onclick = () => {
  if (!chatRecord || !confirm('Изменить состояние архива чата? Сообщения, задачи и артефакты сохраняются.')) return;
  editChat({archived: !chatRecord.archived}).catch(showError);
};
$('chat-memory').onchange = () => editChat({memory_enabled: $('chat-memory').checked}).catch(showError);
$('chat-compose').onsubmit = async event => {
  event.preventDefault();
  const content = $('chat-message').value.trim();
  if (!content || !connected) return;
  $('send-message').disabled = true;
  const project = currentProject, kind = domain;
  try {
    if (!currentChat) {
      const chat = await api('/chats', {method: 'POST', body: JSON.stringify({
        project_id: project, kind, title: content.slice(0, 60)})});
      if (project !== currentProject || kind !== domain) return;
      await openChat(chat.id);
    }
    const id = currentChat;
    await api('/chats/' + id + '/messages', {method: 'POST',
      body: JSON.stringify({content, role: $('role').value})});
    if (currentChat === id) { $('chat-message').value = ''; await refreshChatDetail(); await refreshChats(); }
  } catch (error) { showError(error); }
  finally { $('send-message').disabled = false; }
};
$('chat-message').onkeydown = event => {
  if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') $('chat-compose').requestSubmit();
};
for (const id of ['chat-search', 'chat-sort', 'chat-archived']) {
  $(id).addEventListener(id === 'chat-search' ? 'input' : 'change', () => refreshChats().catch(showError));
}
$('tasks-archived').onchange = () => refreshTasks().catch(showError);
function toggleSidebar() {
  const mobile = matchMedia('(max-width: 760px)').matches;
  document.body.classList.toggle(mobile ? 'sidebar-open' : 'sidebar-collapsed');
  const expanded = mobile ? document.body.classList.contains('sidebar-open') :
    !document.body.classList.contains('sidebar-collapsed');
  $('sidebar-toggle').setAttribute('aria-expanded', expanded);
  $('sidebar-open').setAttribute('aria-expanded', expanded);
  if (mobile && !expanded) $('sidebar-open').focus();
}
$('sidebar-toggle').onclick = toggleSidebar;
$('sidebar-open').onclick = toggleSidebar;
$('connect-project').onclick = () => {
  $('project-connection').open = true; $('project-path').focus(); $('project-connection').scrollIntoView();
};

async function refreshMemory() {
  $('memory-notes').replaceChildren();
  $('project-memory-enabled').disabled = !currentProject;
  $('save-memory').disabled = !currentProject;
  if (!currentProject) { $('memory-notes').textContent = 'Выберите проект для памяти.'; return; }
  const project = currentProject, result = await api('/projects/' + project + '/memory');
  if (project !== currentProject) return;
  $('project-memory-enabled').checked = result.enabled;
  for (const note of result.notes) {
    const row = document.createElement('article'), content = document.createElement('pre');
    content.textContent = note.content + '\nИсточник: ' + note.source + ' · ' + note.updated;
    const edit = document.createElement('button'), remove = document.createElement('button');
    edit.textContent = 'Изменить'; edit.className = 'secondary'; remove.textContent = 'Удалить заметку'; remove.className = 'danger';
    edit.onclick = async () => {
      const value = prompt('Короткая несекретная заметка', note.content);
      if (!value) return;
      try {
        await api('/projects/' + project + '/memory/' + note.id, {method: 'PUT', body: JSON.stringify({content: value})});
        if (project === currentProject) await refreshMemory();
      } catch (error) { showError(error); }
    };
    remove.onclick = async () => {
      if (!confirm('Удалить только эту заметку памяти?')) return;
      try { await api('/projects/' + project + '/memory/' + note.id, {method: 'DELETE'}); if (project === currentProject) await refreshMemory(); }
      catch (error) { showError(error); }
    };
    row.append(content, edit, remove); $('memory-notes').append(row);
  }
}
$('global-settings').onclick = async () => {
  $('settings-panel').hidden = !$('settings-panel').hidden;
  if ($('settings-panel').hidden) return;
  try { $('settings-view').textContent = JSON.stringify(await api('/preferences'), null, 2); await refreshMemory(); }
  catch (error) { showError(error); }
};
$('project-memory-enabled').onchange = async () => {
  if (!currentProject) return;
  try { await api('/projects/' + currentProject + '/memory', {method: 'PUT',
    body: JSON.stringify({enabled: $('project-memory-enabled').checked})}); await refreshMemory(); }
  catch (error) { showError(error); }
};
$('save-memory').onclick = async () => {
  if (!currentProject) return;
  try { await api('/projects/' + currentProject + '/memory', {method: 'POST',
    body: JSON.stringify({content: $('memory-note').value})}); $('memory-note').value = ''; await refreshMemory(); }
  catch (error) { showError(error); }
};
$('approval-reminders').checked = localStorage.getItem('agentos-reminders') === 'true';
$('approval-reminders').onchange = () => localStorage.setItem('agentos-reminders', $('approval-reminders').checked);

function showActivity(task) {
  lastActivity = task.last_activity; lastTaskStatus = task.status;
}
setInterval(() => {
  if (selected && lastActivity) {
    const elapsed = Math.max(0, Math.floor((Date.now() - Date.parse(lastActivity)) / 1000));
    $('activity-age').textContent = 'Последняя активность: ' + elapsed + ' с назад' +
      (lastTaskStatus === 'running' ? ' · backend выполняет этап' : '') +
      (lastTaskStatus === 'awaiting_approval' && $('approval-reminders').checked ? ' · требуется ваше решение, срок не истекает' : '');
  }
}, 1000);
let refreshingChat = false;
setInterval(async () => {
  if (!connected || !currentChat || refreshingChat) return;
  refreshingChat = true;
  try { await refreshChatDetail(); } catch (error) { showError(error); }
  finally { refreshingChat = false; }
}, 2500);

// Перемещаем существующие формы, сохраняя их обработчики и идентификаторы.
const oldColumn = document.querySelector('.grid > div'), workspace = document.querySelector('.workspace');
const projectSection = $('projects').closest('section'), connection = $('project-connection');
const connectionPanel = document.createElement('section'); connectionPanel.className = 'panel';
connectionPanel.append(connection); workspace.prepend(connectionPanel);
$('project-sidebar').append(projectSection);
$('task-sidebar').append($('tasks').closest('section'));
for (const child of [...oldColumn.children]) {
  if (child.querySelector('#create')) {
    const details = document.createElement('details');
    details.className = 'panel'; details.dataset.code = '';
    const summary = document.createElement('summary'); summary.textContent = 'Создать задачу с файлами и проверкой';
    details.append(summary, child); workspace.insertBefore(details, $('chat-workspace').nextSibling);
  } else workspace.append(child);
}
oldColumn.remove();
$('autonomy').value = 'autonomous-in-sandbox';
