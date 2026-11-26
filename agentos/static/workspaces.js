// Рабочие пространства v3. Серверные значения выводятся через textContent.
import {api, el, icon, projectQuery, state, on, statusLabel, openTask} from './panel.js';
import {openSettings, openSystem, refreshSystem} from './system.js';

const spaces = {
  code:['Главная студия','spark'], scene:['3D Studio','cube'], image:['Image Studio','picture'],
  video:['Video Studio','picture'], research:['Исследования','spark'], analytics:['Аналитика','sliders'],
  automation:['Автоматизация','menu'], materials:['Библиотека материалов','clip'],
  models:['Менеджер моделей','cube'], monitor:['Системный монитор','sliders'], settings:['Настройки','gear'],
};
const video = {
  'Генерация видео':'Нужны проверенный экспорт Wan и видеоадаптер AgentOS.',
  'Умная нарезка':'Нужны FFmpeg, FFprobe и транскрипция ASR.',
  'Видеоредактор':'Нужны видеохранилище и сборка MP4 через FFmpeg.',
  'Тематические ролики':'Нужна связка сценария, клипов, озвучки, субтитров и сборки.',
  'Пакетное производство':'Нужны видеозадачи с лимитами, возобновлением и отчётом.',
  'Шаблоны':'Нужно хранилище параметров видеомонтажа.',
  'Галерея':'Нужны регистрация и выдача видеоартефактов проекта.',
  'Корзина':'Нужно управляемое удаление и восстановление видеоартефактов.',
};
const imageTools = {
  'Image-to-Image':'Требуется workflow с входным изображением.',
  'Редактирование':'Требуется workflow редактирования изображения.',
  'Повышение разрешения':'Требуется профиль масштабирования.',
  'Удаление фона':'Требуется адаптер сегментации.',
  'Текстуры':'Требуется workflow карт материалов.',
};
const sceneTools = {
  'Игровые ассеты':'Нужны профили проверки и экспорта игровых ассетов.',
  'Нейро-генерация 3D':'Требуется отдельный адаптер нейрогенерации.',
  'Подготовка товара':'Нужен профиль проверки и упаковки товара.',
  'Корзина':'Требуется управляемое удаление и восстановление STL и превью.',
};
const tabsByScreen = {
  video, research:{
    "Новое исследование":"Отдельный API исследований пока не подключён. Поиск доступен инструментам агента в задачах кода.",
    "Собранные данные":"Нужна регистрация источников по исследованию.", "Отчёт":"Нужно сохранение отчётов исследования.",
    "История":"Нужен реестр исследований проекта.",
  },
  monitor:{'Сервисы и API':null,'Ресурсы':'Непрерывные показатели GPU, CPU, RAM и дисков не поступают из API.','Ошибки и логи':'Доступны статусы сервисов и журналы отдельных задач.'},
  models:{'Локальные модели':null,'Каталог':'Установка и внешний каталог моделей пока не подключены.'},
  materials:{'Файлы проекта':null,'PNG и 3D':null,'Видео':'Нужно видеохранилище проекта.'},
  analytics:{'Обзор':null,'Рынок':'Нужны источники и хранилище рыночных данных.','Продажи':'Нет подключённых данных о продажах и доходах.'},
  automation:{'Очередь':null,'Сценарии':'Нужны шаги автоматизации и расписание.','Ночной пакет':'Нужен исполнитель и восстановление пакетных этапов.'},
};
const $ = id => document.getElementById(id);
const action = (text, onclick) => el('button', {type:'button', class:'btn btn-outline btn-small', text, onclick});
const note = text => el('p', {class:'hint', text});
const list = rows => rows.length
  ? el('ul', {class:'v3-rows'}, rows.map(item => el('li', {}, item)))
  : note('Данных пока нет.');
const card = (title, ...content) => el('section', {class:'card'},
  el('h3', {class:'card-title', text:title}), ...content);
let surface, tools, active = 'code', tab, version = 0;
let contextSnapshot, studioContext = {}, sceneContext = null;
const storedContext = sessionStorage.getItem('agentos-v3-context');
let contextOpen = storedContext === null ? matchMedia('(min-width:1101px)').matches : storedContext === '1';
let navCollapsed = sessionStorage.getItem('agentos-v3-nav') === '1';

export function hasWorkspace(key) { return key === 'settings' || Object.hasOwn(tabsByScreen, key); }

function toggleContext(open) {
  contextOpen = open;
  sessionStorage.setItem('agentos-v3-context', Number(open));
  $('v3-context').hidden = !open;
  $('v3-context-toggle').setAttribute('aria-expanded', String(open));
}

export function refreshShell() {
  if (!surface) return;
  const project = state.projects.find(item => item.id === state.projectId);
  const serviceRows = state.system?.services || [];
  const counts = state.worker?.counts;
  const model = state.preferences?.roles?.coder?.model;
  $('v3-top-project').replaceChildren(icon('clip', 12), el('span', {text:project?.name || 'Без проекта'}));
  $('v3-top-model').replaceChildren(icon('cube', 12), el('span', {text:model || 'Модель · Нет данных'}));
  $('v3-connection').textContent = state.offline ? 'Панель недоступна' : state.connected ? 'Панель подключена' : 'Панель · ожидание подключения';
  $('v3-services').textContent = serviceRows.filter(x => ['ollama','comfyui','docker'].includes(x.id))
    .map(x => x.name + ' · ' + x.detail).join('   ');
  $('v3-queue-status').textContent = counts && !state.offline
    ? 'Очередь ' + (counts.queued || 0) + ' · выполняется ' + (counts.running || 0) : 'Очередь · нет данных';
  const context = active === 'scene' ? sceneContext : active === 'code' ? studioContext : null;
  const snapshot = JSON.stringify([active, project?.name, model, state.offline, state.worker?.alive, state.worker?.active_task_id, serviceRows, context]);
  if (snapshot === contextSnapshot) return;
  contextSnapshot = snapshot;
  const params = rows => el('dl', {}, rows.flatMap(([label,value]) =>
    [el('dt', {text:label}), el('dd', {text:value ?? 'Нет данных'})]));
  const selected = active === 'scene' ? card('Активный объект', params([
    ['Задача', context?.id?.slice(0, 8)], ['Статус', context?.status], ['Движок', context?.backend],
    ['Файлы', context?.files || null], ['Треугольники', context?.triangles], ['Габариты, мм', context?.dimensions],
    ...(context?.stage ? [['Этап', context.stage]] : []),
  ])) : active === 'code' ? card('Контекст задачи', params([
    ['Проект', project?.name || 'Без проекта'], ['Задача', context?.id?.slice(0, 8)], ['Режим', context?.mode],
    ...(context?.title ? [['Название', context.title]] : []), ...(context?.status ? [['Статус', context.status]] : []),
    ...(context?.stage ? [['Этап', context.stage]] : []), ...(context?.steps ? [['Шаги завершены', context.steps]] : []),
  ])) : null;
  $('v3-context').replaceChildren(el('div', {class:'v3-context-head'}, icon('sliders', 14), 'Параметры',
    el('button', {type:'button', class:'icon-btn', 'aria-label':'Закрыть контекст', onclick:() => {
      toggleContext(false); $('v3-context-toggle').focus();
    }}, icon('close', 14))), ...(selected ? [selected,
      ...(active === 'code' ? [card('Модель и ресурсы', params([['Модель роли coder', model], ['GPU-время', null]]))] : [])
    ] : [card('Контекст',
    el('dl', {}, [['Раздел', spaces[active]?.[0] || 'Проект'], ['Проект', project?.name || 'Без проекта'],
      ['Worker', state.offline ? 'Нет связи' : state.worker?.alive ? 'Доступен' : 'Нет данных'],
      ['Задача', state.offline ? '—' : state.worker?.active_task_id || '—']]
      .flatMap(([label,value]) => [el('dt', {text:label}),el('dd',{text:value})])),
    action('Настройки панели', openSettings)),
    card('Сервисы', list(serviceRows.map(x => x.name + ' · ' + x.detail)))]));
}

async function renderData(key, title, project) {
  const query = projectQuery(new URLSearchParams());
  const taskRows = rows => list(rows.map(t => action(statusLabel(t.status) + ' · ' + t.request, () => openTask(t))));
  if (key === 'monitor') {
    const data = await api('/system/status');
    return card('Сервисы', list(data.services.map(s => s.name + ' · ' + s.detail)),
      action('Диагностика сервисов', () => openSystem()));
  }
  if (key === 'models') {
    const [providers, available] = await Promise.all([api('/images/providers'), api('/status/roles')]);
    return el('div', {}, card('Ollama', list(Object.entries(state.preferences?.roles || {}).map(([role, value]) =>
      role + ' · ' + value.model + ' · ' + (available[role] === true ? 'доступна' : available[role] === false ? 'нет модели' : 'нет данных')))),
    card('Модели изображений', list(providers.providers.flatMap(p =>
      p.capabilities?.checkpoints?.length ? p.capabilities.checkpoints : [p.name + ' · ' + (p.available ? 'нет списка моделей' : 'недоступен')]))));
  }
  if (key === 'analytics') {
    const data = await api('/system/stats?' + query);
    return card('Статистика задач', note('Задач: ' + (data.tasks ?? 'нет данных')),
      list(Object.entries(data.outcomes || {}).map(([name,count]) => statusLabel(name) + ' · ' + count)));
  }
  if (key === 'automation') {
    query.set('limit', '20');
    return card('Задачи проекта', taskRows(await api('/tasks?' + query)));
  }
  if (key === 'materials' && title === 'Файлы проекта') {
    if (!project) return card(title, note('Выберите проект, чтобы увидеть его файлы.'));
    const data = await api('/projects/' + encodeURIComponent(project) + '/files');
    return card(title, list(data.entries || []));
  }
  if (key === 'materials') {
    const [images, scenes] = await Promise.all([api('/images/gallery?' + query),
      api('/tasks?' + new URLSearchParams([...query, ['kind','scene'],['status','done'],['limit','20']]))]);
    return el('div', {}, card('Изображения', taskRows(images)), card('3D', taskRows(scenes)));
  }
  return card(title, note('Нет данных.'));
}

function drawExtra() {
  const key = active, choices = tabsByScreen[key];
  if (!choices) return;
  const project = state.projectId, epoch = ++version;
  if (!Object.hasOwn(choices, tab || '')) tab = Object.keys(choices)[0];
  const title = tab, why = choices[title];
  const body = el('div', {class:'v3-content', 'aria-live':'polite'});
  surface.replaceChildren(el('div', {class:'v3-heading'}, icon(spaces[key][1]), el('h2', {text:spaces[key][0]})),
    el('nav', {class:'v3-tabs', 'aria-label':'Вкладки'}, Object.keys(choices).map(label =>
      el('button', {type:'button', class:'v3-tab', 'aria-pressed':String(label === title), text:label,
        onclick: () => { tab = label; sessionStorage.setItem("agentos-v3-tab-" + key, label); drawExtra(); }}))), body);
  if (why) {
    if (key === "video" && title === "Генерация видео") {
      body.append(el("div", {class:"v3-video-layout"},
        card("Предпросмотр", note("Превью появится после подключения видеоэкспорта.")),
        card(title, note(why))));
    } else body.append(card(title, note(why)));
    if (key !== 'video' || !state.connected) return;
    const query = projectQuery(new URLSearchParams({limit:'5'}));
    api('/tasks?' + query).then(rows => {
      if (epoch !== version || project !== state.projectId) return;
      body.append(card('Последние задачи проекта', list(rows.map(t =>
        action(statusLabel(t.status) + ' · ' + t.request, () => openTask(t))))));
    }).catch(error => { if (epoch === version) body.append(note(error.message)); });
    return;
  }
  if (!state.connected) { body.append(note('Нет связи с панелью.')); return; }
  body.append(note('Загрузка…'));
  renderData(key, title, project).then(node => {
    if (epoch === version && project === state.projectId) body.replaceChildren(node);
  }).catch(error => {
    if (epoch === version && project === state.projectId) body.replaceChildren(note(error.message));
  });
}

function drawTools(key, hooks) {
  tools.replaceChildren();
  if (key !== 'image' && key !== 'scene') return;
  const detail = el('div', {class:'v3-content', hidden:true});
  const unavailable = reason => { detail.hidden = false; detail.replaceChildren(note(reason)); };
  const tabs = key === 'scene' ? [
    ['Параметрика', hooks.parametric],
    ['Игровые ассеты', () => unavailable(sceneTools['Игровые ассеты'])],
    ['Обычные модели', hooks.ordinaryScene],
    ['Нейро-генерация 3D', () => unavailable(sceneTools['Нейро-генерация 3D'])],
    ['Подготовка товара', () => unavailable(sceneTools['Подготовка товара'])],
    ['Галерея', hooks.sceneHistory],
    ['Корзина', () => unavailable(sceneTools['Корзина'])],
  ] : [['Text-to-Image', hooks.imageForm], ['Галерея', hooks.gallery], ['Корзина изображений', hooks.trash],
    ['Пакетные задачи', hooks.imageBatch], ...Object.entries(imageTools).map(([label, reason]) => [label, () => unavailable(reason)])];
  const buttons = tabs.map(([label, run], index) =>
    el('button', {type:'button', class:'v3-tab', text:label, 'aria-pressed':String(index === 0), onclick:() => {
      detail.hidden = true;
      buttons.forEach(button => button.setAttribute('aria-pressed', String(button.textContent === label)));
      run();
    }}));
  if (key === 'scene') $('scene-backend').addEventListener('change', event => {
    buttons.forEach((button, index) => button.setAttribute('aria-pressed', String(index === (event.target.value === 'blender' ? 2 : 0))));
  }, {signal: sceneTabsSignal.signal});
  tools.append(el('nav', {class:'v3-tabs', 'aria-label':'Вкладки'}, buttons), detail);
}

let sceneTabsSignal;
export function mountWorkspaces(work, hooks) {
  surface = el('div', {class:'v3-screen', hidden:true});
  tools = $('v3-tools');
  work.prepend(surface);
  const history = $('studio-history'), historyToggle = $('studio-history-toggle');
  const showHistory = open => {
    historyToggle.setAttribute('aria-expanded', String(open));
    history.classList.toggle('studio-history-open', open);
  };
  historyToggle.onclick = () => showHistory(historyToggle.getAttribute('aria-expanded') !== 'true');
  $('studio-new').onclick = hooks.newStudioTask;
  const modes = [['Чат', hooks.chat], ['Агент', hooks.agent], ['Редактор кода', hooks.code],
    ['Исследование', () => hooks.select('research')], ['Ночной конвейер', () => hooks.select('automation')]];
  $('studio-modes').replaceChildren(el('span', {text:'Быстрые режимы'}), ...modes.map(([label, run]) => action(label, run)));
  const links = Object.entries(spaces).map(([key,[name,glyph]]) => el('button', {type:'button',
    'data-workspace':key, 'aria-label':name, title:name, onclick:() => hooks.select(key)}, icon(glyph), el('span', {text:name})));
  $('v3-nav').replaceChildren(...links);
  const mobile = matchMedia('(max-width:899.98px)');
  const nav = $('v3-nav-toggle');
  function navState() {
    document.body.classList.toggle('v3-nav-collapsed', navCollapsed);
    nav.setAttribute('aria-expanded', String(mobile.matches ? document.body.classList.contains('rail-open') : !navCollapsed));
  }
  nav.onclick = () => {
    if (mobile.matches) hooks.rail();
    else { navCollapsed = !navCollapsed; sessionStorage.setItem('agentos-v3-nav', Number(navCollapsed)); }
    navState();
  };
  new MutationObserver(navState).observe($('rail-open'), {attributes:true, attributeFilter:['aria-expanded']});
  mobile.addEventListener('change', navState);
  navState();
  $('v3-context-toggle').onclick = () => toggleContext(!contextOpen);
  toggleContext(contextOpen);
  on('section', key => {
    if (active !== key) tab = sessionStorage.getItem("agentos-v3-tab-" + key);
    active = key; version++;
    document.body.dataset.workspace = key;
    surface.hidden = !Object.hasOwn(tabsByScreen,key);
    tools.hidden = key !== 'image' && key !== 'scene';
    $('settings-view').hidden = key !== 'settings';
    $('v3-studio-bar').hidden = $('studio-modes').hidden = history.hidden = key !== 'code';
    $('scene-checks').hidden = key !== 'scene';
    showHistory(false);
    $('v3-active-title').hidden = !['code','scene','image'].includes(key);
    $('v3-active-title').textContent = spaces[key]?.[0] || '';
    sceneTabsSignal?.abort();
    sceneTabsSignal = new AbortController();
    for (const button of links) button.setAttribute('aria-current', button.dataset.workspace === key ? 'page' : 'false');
    if (hasWorkspace(key)) drawExtra(); else drawTools(key, hooks);
    refreshShell();
  });
  for (const event of ['project','connected']) on(event, () => { if (hasWorkspace(active)) drawExtra(); refreshShell(); });
  on('studio-context', detail => { studioContext = detail; refreshShell(); });
  on('studio-history-selection', () => showHistory(false));
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && history.classList.contains('studio-history-open')) {
      showHistory(false); historyToggle.focus();
    }
  });
  document.addEventListener('agentos-scene-context', event => { sceneContext = event.detail; refreshShell(); });
  document.addEventListener('agentos-system', refreshShell);
  refreshShell();
  if (state.connected) refreshSystem();
}
