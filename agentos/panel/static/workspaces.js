// Рабочие пространства v3. Серверные значения выводятся через textContent.
import {api, apiBlob, el, icon, projectQuery, state, on, statusLabel, openTask, postJson} from './panel.js';
import {openSettings, openSystem, refreshSystem} from './system.js';
import {leaveVideo, openVideoTask, renderVideoTab, resetVideoProject} from './video.js';

const spaces = {
  code:['Главная студия','spark'], scene:['3D Studio','cube'], image:['Image Studio','picture'],
  video:['Video Studio','picture'], research:['Исследования','spark'], analytics:['Аналитика','sliders'],
  automation:['Автоматизация','menu'], materials:['Библиотека материалов','clip'],
  models:['Менеджер моделей','cube'], monitor:['Системный монитор','sliders'], settings:['Настройки','gear'],
};
// Рабочие вкладки Video Studio идут первыми; остальные показывают фактическую причину недоступности.
const video = {
  'Генерация видео':null,
  'Пакетное производство':null,
  'Галерея':null,
  'Умная нарезка':'Нужны FFmpeg, FFprobe и транскрипция ASR как отдельная серверная операция.',
  'Видеоредактор':'Нужны видеохранилище и сборка MP4 по монтажному листу.',
  'Тематические ролики':'Нужна связка сценария, набора клипов, озвучки, субтитров и сборки.',
  'Шаблоны':'Нужно хранилище параметров видеомонтажа.',
  'Корзина':'Нужно управляемое удаление и восстановление видеоартефактов.',
};
const imageTools = {
  'Image-to-Image':'Требуется workflow с входным изображением.',
  'Редактирование':'Требуется workflow редактирования изображения.',
  'Повышение разрешения':'Требуется профиль масштабирования.',
  'Удаление фона':'Требуется адаптер сегментации.',
  'Текстуры':'Требуется workflow карт материалов.',
};
const tabsByScreen = {
  video, research:{
    "Новое исследование":"Отдельный API исследований пока не подключён. Поиск доступен инструментам агента в задачах кода.",
    "Собранные данные":"Нужна регистрация источников по исследованию.", "Отчёт":"Нужно сохранение отчётов исследования.",
    "История":"Нужен реестр исследований проекта.",
  },
  monitor:{'Ресурсы':null,'Сервисы и API':null,'Ошибки и логи':'Доступны статусы сервисов и журналы отдельных задач.'},
  models:{'Все модели':null,'LLM':null,'Изображения':null,'Видео':'Видеомодели не зарегистрированы в API панели.',
    'Аудио':'Аудиоматериалы и модели синтеза пока не подключены.','3D':'Каталог нейромоделей 3D пока не подключён.',
    'Embedding':null,'Облачные':'Подключение облака задаётся в настройках и действует через существующие разрешения.'},
  materials:{'Все материалы':null,'Изображения':null,'Видео':'Нужно видеохранилище проекта.',
    'Аудио':'Нужен учёт аудиоартефактов.','3D-модели':null,'Исследования':'Нет реестра материалов исследований.',
    'Отчёты':'Отчёты доступны из отдельных задач.','Цифровые товары':'Нет реестра товаров.',
    'Архивы':'Нет общего индекса архивов.','Корзина':'Удалённые PNG доступны через Image Studio.'},
  analytics:{'Обзор':null,'Исследование рынка':'Нужны источники и хранилище рыночных данных.','Конкуренты':'Нет набора данных о конкурентах.',
    'Тренды':'Нет источника данных о трендах.','Видео':'Нужны метрики видео.','Товары':'Нет реестра товаров.',
    'Продажи':'Нет подключённых данных о продажах и доходах.','Расходы':'API не выдаёт финансовые расходы.',
    'Эксперименты':'Результаты evals доступны в Настройках → Статистика.','Рекомендации агента':'Нет реестра рекомендаций.'},
  automation:{'Конструктор':'Нужны сохраняемые цепочки и их исполнитель.','Шаблоны':'Нет реестра шаблонов автоматизации.',
    'Расписание и лимиты':'Нет API расписаний.','Очередь задач':null,'Управление GPU':'Нет телеметрии и управления GPU через API.',
    'История запусков':null,'Утренние отчёты':'Нужен исполнитель и восстановление пакетных этапов.'},
};
const $ = id => document.getElementById(id);
const action = (text, onclick) => el('button', {type:'button', class:'btn btn-outline btn-small', text, onclick});
const note = text => el('p', {class:'hint', text});
const list = rows => rows.length
  ? el('ul', {class:'v3-rows'}, rows.map(item => el('li', {}, item)))
  : note('Данных пока нет.');
const card = (title, ...content) => el('section', {class:'card'},
  el('h3', {class:'card-title', text:title}), ...content);
const grid = (...children) => el('div', {class:'v3-grid'}, ...children);
let surface, tools, sceneInspector, mediaPane, active = 'code', tab, version = 0, mediaVersion = 0;
let contextSnapshot, studioContext = {}, sceneContext = null, imageContext = null, videoContext = null;
const storedContext = sessionStorage.getItem('agentos-v3-context');
let contextOpen = storedContext === null ? matchMedia('(min-width:1101px)').matches : storedContext === '1';
let navCollapsed = sessionStorage.getItem('agentos-v3-nav') === '1';

export function hasWorkspace(key) { return key === 'settings' || Object.hasOwn(tabsByScreen, key); }

function toggleContext(open) {
  contextOpen = open;
  sessionStorage.setItem('agentos-v3-context', Number(open));
  $('v3-context').hidden = !open;
  $('v3-context-toggle').setAttribute('aria-expanded', String(open));
  $('v3-modes-switch').setAttribute('aria-expanded', String(open));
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
  const context = {scene:sceneContext, code:studioContext, image:imageContext, video:videoContext}[active];
  const snapshot = JSON.stringify([active, project?.name, model, state.offline, state.worker?.alive, state.worker?.active_task_id, serviceRows, context]);
  if (snapshot === contextSnapshot) return;
  contextSnapshot = snapshot;
  const params = rows => el('dl', {}, rows.flatMap(([label,value]) =>
    [el('dt', {text:label}), el('dd', {text:value ?? 'Нет данных'})]));
  const selected = active === 'scene' ? card('Активный объект', params([
    ['Задача', context?.id?.slice(0, 8)], ['Статус', context?.status], ['Движок', context?.backend],
    ['Файлы', context?.files || null], ['Треугольники', context?.triangles],
    ['Габариты, ' + (context?.dimensionUnit || 'мм'), context?.dimensions],
    ...(context?.stage ? [['Этап', context.stage]] : []),
  ])) : active === 'code' ? card('Контекст задачи', params([
    ['Проект', project?.name || 'Без проекта'], ['Задача', context?.id?.slice(0, 8)], ['Режим', context?.mode],
    ...(context?.title ? [['Название', context.title]] : []), ...(context?.status ? [['Статус', context.status]] : []),
    ...(context?.stage ? [['Этап', context.stage]] : []), ...(context?.steps ? [['Шаги завершены', context.steps]] : []),
  ])) : active === 'image' ? card('Партия', params([
    ['Серия', context?.series?.slice(0, 8)], ['Кадр', context?.id?.slice(0, 8)],
    ['Готово', context?.ready], ['В работе', context?.active], ['Модель', context?.checkpoint], ['Seed', context?.seed],
  ]), note('Постобработка требует отдельного workflow.')) : null;
  // Параметры ролика, его состояние и фактические проверки среды живут в предусмотренной панели.
  const videoCards = active === 'video' ? [
    card('Параметры ролика', params([
      ['Профиль', videoContext?.profile?.id],
      ['Режим', videoContext?.mode === 'i2v' ? 'Из изображения' : 'Из текста'],
      ['Кадр Wan', videoContext?.profile ? videoContext.profile.width + '×' + videoContext.profile.height : null],
      ['Кадров', videoContext?.profile?.frames], ['Частота', videoContext?.profile?.fps],
      ['Шагов', videoContext?.profile?.steps],
      ['Экспорт', videoContext?.profile ? videoContext.profile.export_width + '×' + videoContext.profile.export_height : null],
      ['Озвучка', videoContext?.speech ? [
        videoContext.speech.language === 'ru' ? 'Русский' : 'English',
        videoContext.speech.provider, videoContext.speech.voice,
        ...(videoContext.speech.license ? [videoContext.speech.license] : []),
      ].join(' · ') : null],
      ...([['Движение Wan', videoContext?.durations?.wan], ['Речь', videoContext?.durations?.speech],
        ['Итоговый MP4', videoContext?.durations?.export]]
        .filter(([, value]) => Number.isFinite(value))
        .map(([label, value]) => [label, value.toFixed(2) + ' с'])),
    ])),
    card('Текущая задача', params([
      ['Задача', videoContext?.task?.id?.slice(0, 8)], ['Статус', videoContext?.task?.status],
      ['Этап', videoContext?.task?.stage],
      ['Готовность', videoContext?.task?.progress == null ? null : Math.round(videoContext.task.progress * 100) + '%'],
      ...(videoContext?.task?.batch ? [['Пакет', videoContext.task.batch.slice(0, 8)]] : []),
    ]), videoContext?.task?.failure ? note(videoContext.task.failure) : null),
    ...(videoContext?.batch ? [card('Пакет', params([
      ['Идентификатор', videoContext.batch.id.slice(0, 8)], ['Заданий', videoContext.batch.total],
      ['Готово', videoContext.batch.done], ['С ошибкой', videoContext.batch.failed],
    ]))] : []),
    card('Проверки среды', videoContext?.capsError ? note(videoContext.capsError)
      : videoContext?.checks?.length
        ? list(videoContext.checks.map(item => item.name + ' · ' + (item.message || item.status)))
        : note(videoContext?.ready ? 'Все обязательные проверки пройдены.' : 'Проверки ещё не получены.')),
  ] : null;
  $('v3-context').replaceChildren(el('div', {class:'v3-context-head'}, icon('sliders', 14), 'Параметры',
    el('button', {type:'button', class:'icon-btn', 'aria-label':'Закрыть контекст', onclick:() => {
      toggleContext(false); $('v3-context-toggle').focus();
    }}, icon('close', 14))), ...(videoCards ? videoCards : selected ? [selected,
      ...(active === 'code' ? [card('Модель и ресурсы', params([['Модель роли coder', model], ['GPU-время', null]]))]
        : active === 'scene' ? sceneInspector() : [])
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
    const services = card('Сервисы', list(data.services.map(s => s.name + ' · ' + s.detail)),
      action('Диагностика сервисов', () => openSystem()));
    return title === 'Ресурсы' ? grid(card('GPU и VRAM', note('Нет данных')), card('CPU, RAM и диски', note('Нет данных')), services) : services;
  }
  if (key === 'models') {
    const [providers, available] = await Promise.all([api('/images/providers'), api('/status/roles')]);
    const roles = Object.entries(state.preferences?.roles || {}).filter(([role]) =>
      title === 'Все модели' || (title === 'Embedding' ? role === 'embed' : role !== 'embed'));
    const local = roles.map(([role, value]) => card(value.model,
      note(role + ' · ' + (available[role] === true ? 'доступна' : available[role] === false ? 'нет модели' : 'нет данных'))));
    const images = card('Модели изображений', list(providers.providers.flatMap(p =>
      p.capabilities?.checkpoints?.length ? p.capabilities.checkpoints : [p.name + ' · ' + (p.available ? 'нет списка моделей' : 'недоступен')])));
    if (title === 'Изображения') return images;
    return grid(...local, ...(title === 'Все модели' ? [images] : []));
  }
  if (key === 'analytics') {
    const data = await api('/system/stats?' + query);
    return grid(card('Завершённые задачи', note(String(data.tasks ?? 'Нет данных'))),
      card('Доля успешных', note(data.success_rate == null ? 'Нет данных' : Math.round(data.success_rate * 100) + '%')),
      card('Медиана длительности', note(data.duration_median_s == null ? 'Нет данных' : data.duration_median_s + ' с')),
      card('Исходы', list(Object.entries(data.outcomes || {}).map(([name,count]) => statusLabel(name) + ' · ' + count))));
  }
  if (key === 'automation') {
    query.set('limit', '20');
    const tasks = await api('/tasks?' + query);
    return card(title, taskRows(tasks.filter(task => title === 'Очередь задач'
      ? ['queued','running','awaiting_approval','cancel_requested'].includes(task.status)
      : !['queued','running','awaiting_approval','cancel_requested'].includes(task.status))));
  }
  if (key === 'materials' && title === 'Все материалы') {
    if (!project) return card(title, note('Выберите проект, чтобы увидеть его файлы.'));
    const data = await api('/projects/' + encodeURIComponent(project) + '/files');
    return card('Файлы проекта', list(data.entries || []));
  }
  if (key === 'materials') {
    return title === 'Изображения' ? card(title, taskRows(await api('/images/gallery?' + query)))
      : card(title, taskRows(await api('/tasks?' + new URLSearchParams([...query, ['kind','scene'],['status','done'],['limit','20']]))));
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
  const nav = el('nav', {class:'v3-tabs', 'aria-label':'Вкладки'}, Object.keys(choices).map(label =>
    el('button', {type:'button', class:'v3-tab', 'aria-pressed':String(label === title), text:label,
      onclick: () => { tab = label; sessionStorage.setItem('agentos-v3-tab-' + key, label); drawExtra(); }})));
  tools.replaceChildren(...(key === 'materials' ? [] : [nav]));
  surface.replaceChildren(key === 'materials' ? el('div', {class:'v3-library'}, nav, body) : body);
  if (key === 'video') {
    renderVideoTab(title, body, why, label => {
      tab = label;
      sessionStorage.setItem('agentos-v3-tab-video', label);
      drawExtra();
    });
    return;
  }
  if (why) { body.append(card(title, note(why))); return; }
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
  mediaVersion++;
  mediaPane.hidden = true;
  delete $('main').dataset.scenePane;
  delete $('main').dataset.imagePane;
  if (key !== 'image' && key !== 'scene') return;
  const showPane = content => {
    $('main').dataset[key + 'Pane'] = 'secondary';
    mediaPane.hidden = false;
    mediaPane.replaceChildren(content);
    $('main').scrollTop = 0;
  };
  const unavailable = (title, reason) => showPane(card(title, note(reason)));
  function sceneForge() {
    const project = state.projectId, current = ++mediaVersion;
    const prompt = el("input", {required:true, maxlength:160, "aria-label":"Новый признак"});
    const slot = el("select", {"aria-label":"Слот"}, Object.entries({head:"Голова",back:"Спина",hand:"Кисть"})
      .map(([value,text]) => el("option", {value,text})));
    const detail = el("div", {role:"status"});
    const submit = el("button", {type:"submit", class:"btn btn-primary", text:"Собрать кандидат"});
    const form = el("form", {onsubmit: async event => {
      event.preventDefault();
      detail.textContent = "Подготовка кандидата…"; submit.disabled = true;
      try {
        const candidate = await postJson("/scene/forge", {project_id:project,prompt:prompt.value,slot:slot.value});
        if (current !== mediaVersion || project !== state.projectId) return;
        const url = "/scene/forge/" + encodeURIComponent(candidate.id);
        const blob = await apiBlob(url + "/preview?" + new URLSearchParams({project_id:project}));
        if (current !== mediaVersion || project !== state.projectId) return;
        const preview = URL.createObjectURL(blob);
        const decision = candidate.review?.score === 5;
        const message = note(decision ? "Геометрия и критик приняли кандидат." : "Визуальная проверка не прошла или недоступна.");
        detail.replaceChildren(el("img", {src:preview, alt:"Предпросмотр части", width:240,
          onload:() => URL.revokeObjectURL(preview), onerror:() => URL.revokeObjectURL(preview)}), message,
          decision ? action("Подтвердить и добавить в библиотеку", async () => {
            try {
              await postJson(url + "/approve", {project_id:project,confirmed:true});
              detail.replaceChildren(note("Добавлено. Укажите в запросе " + candidate.id));
            } catch (error) { message.textContent = error.message; }
          }) : null);
      } catch (error) { if (current === mediaVersion) detail.textContent = error.message; }
      finally { submit.disabled = false; }
    }}, el("label", {class:"field"}, "Новый признак", prompt), el("label", {class:"field"}, "Слот", slot), submit);
    showPane(card("Кузница частей", project ? form : note("Выберите проект."), detail));
  }

  async function sceneGallery(archived = false) {
    const project = state.projectId, requested = ++mediaVersion;
    const title = archived ? 'Корзина 3D' : 'Галерея 3D';
    showPane(card(title, note('Загрузка…')));
    const history = action('Все задачи 3D', hooks.sceneHistory);
    try {
      const query = projectQuery(new URLSearchParams({kind:'scene', status:'done', limit:'30', archived}));
      const tasks = await api('/tasks?' + query);
      if (requested !== mediaVersion || project !== state.projectId) return;
      const tiles = tasks.map(task => card(task.model_version?.title
          ? task.model_version.title + ' · v' + task.model_version.version : archived ? 'Модель из истории' : 'Модель',
        task.sale_restriction ? note(task.sale_restriction) : null,
        archived ? note(task.request) : action(task.request, () => { activate(2); openTask(task); }),
        project ? action(archived ? 'Восстановить версию' : 'В корзину', async () => {
          const params = new URLSearchParams({project_id:project, archived:!archived});
          try {
            await postJson('/scene/tasks/' + encodeURIComponent(task.id) + '/archive?' + params, {});
            if (requested === mediaVersion && project === state.projectId) sceneGallery(archived);
          } catch (error) { showError(error); }
        }) : null));
      showPane(card(title, archived ? null : history, !archived && project ? action("Кузница частей", sceneForge) : null, tiles.length ? grid(...tiles) :
        note(archived ? 'Корзина пуста.' : 'Готовых моделей пока нет.')));
    } catch (error) {
      if (requested === mediaVersion && project === state.projectId) showPane(card(title, note(error.message)));
    }
  }
  async function neuralPane() {
    const request = ++mediaVersion;
    showPane(card("Нейро-генерация 3D", note("Проверка настройки…")));
    try {
      const status = await api("/scene/neural/status");
      if (request !== mediaVersion) return;
      const provider = status.providers.find(item => item.available);
      if (!provider || !state.projectId) {
        showPane(card("Нейро-генерация 3D", note(status.detail)));
        return;
      }
      const project = state.projectId;
      const title = el("input", {required:true, maxlength:200, "aria-label":"Название модели"});
      const file = el("input", {type:"file", accept:"image/png,image/jpeg", required:true, "aria-label":"Референс"});
      const count = el("input", {type:"number", min:1, max:4, value:3, required:true, "aria-label":"Число кандидатов"});
      const rig = el("input", {type:"checkbox", checked:true});
      const submit = el("button", {type:"submit", class:"btn btn-primary", text:"Создать кандидатов"});
      const feedback = el("p", {role:"status"});
      const form = el("form", {onsubmit:async event => {
        event.preventDefault();
        submit.disabled = true;
        try {
          const image = file.files[0];
          if (!image || image.size > 2_000_000) throw new Error("Нужен PNG или JPEG до 2 МБ.");
          const encoded = await new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(reader.result.split(",")[1]);
            reader.onerror = () => reject(new Error("Референс не прочитан."));
            reader.readAsDataURL(image);
          });
          if (request !== mediaVersion || state.projectId !== project) return;
          const result = await postJson("/scene/neural/tasks", {project_id:project, prompt:title.value,
            provider:provider.id, mime:image.type, reference:encoded, variants:count.valueAsNumber, rig:rig.checked});
          if (request === mediaVersion && state.projectId === project) {
            activate(2);
            openTask({id:result.id, kind:"scene", project_id:project});
          }
        } catch (error) { feedback.textContent = error.message; }
        finally { submit.disabled = false; }
      }}, el("label", {class:"field"}, "Название", title),
      el("label", {class:"field"}, "Референс", file), el("label", {class:"field"}, "Число кандидатов", count),
      el("label", {}, rig, " Шаблонный скелет"), submit, feedback);
      showPane(card("Нейро-генерация 3D", note(status.detail),
        provider.commercial_ok === false ? note("Только личное использование. " + provider.license_reasons.join(" ")) : null, form));
    } catch (error) {
      if (request === mediaVersion) showPane(card("Нейро-генерация 3D", note(error.message)));
    }
  }
  async function productPane() {
    const project = state.projectId, request = ++mediaVersion;
    showPane(card("Подготовка товара", note("Загрузка моделей…")));
    try {
      const controls = await hooks.sceneProduct(project, id => {
        if (request !== mediaVersion || project !== state.projectId) return;
        activate(2);
        openTask({id, kind:"scene", project_id:project});
      });
      if (request === mediaVersion && project === state.projectId) showPane(card("Подготовка товара", controls));
    } catch (error) {
      if (request === mediaVersion) showPane(card("Подготовка товара", note(error.message)));
    }
  }
  const tabs = key === 'scene' ? [
    ['Параметрика', hooks.parametric],
    ['Игровые ассеты', hooks.gameAssets],
    ['Обычные модели', hooks.ordinaryScene],
    ['Нейро-генерация 3D', neuralPane],
    ['Подготовка товара', productPane],
    ['Галерея', () => sceneGallery()],
    ['Корзина', () => sceneGallery(true)],
  ] : [['Text-to-Image', hooks.imageForm],
    ...Object.entries(imageTools).map(([label, reason]) => [label, () => unavailable(label, reason)]),
    ['Пакетные задачи', hooks.imageBatch], ['Галерея', hooks.gallery], ['Корзина', hooks.trash, 'Корзина изображений']];
  const engineTab = engine => ["character", "character-legacy", "prop", "prop-legacy"].includes(engine) ? 1
    : engine === "openscad" ? 0 : 2;
  const sceneKey = "agentos-v3-scene-tab-" + (state.projectId || "none");
  const saved = key === "scene" ? sessionStorage.getItem(sceneKey) : null;
  const preferred = saved === null || !state.connected ? -1 : tabs.findIndex(([label]) => label === saved);
  let selected = preferred >= 0 ? preferred : key === "scene" ? engineTab($("scene-backend").value) : 0;
  const buttons = tabs.map(([label, , ariaLabel], index) =>
    el("button", {type:"button", class:"v3-tab", text:label, "aria-label":ariaLabel,
      "aria-pressed":String(index === selected), onclick:() => activate(index)}));
  function highlight(index) {
    selected = index;
    buttons.forEach((button, number) => button.setAttribute("aria-pressed", String(number === index)));
  }
  function activate(index) {
    mediaVersion++;
    mediaPane.hidden = true;
    delete $("main").dataset[key + "Pane"];
    highlight(index);
    if (key === "scene") sessionStorage.setItem(sceneKey, tabs[index][0]);
    tabs[index][1]();
  }
  if (key === "scene") {
    sceneTabsSignal?.abort();
    sceneTabsSignal = new AbortController();
    $("scene-backend").addEventListener("change", event => {
      if (!mediaPane.hidden) return;
      const mapped = engineTab(event.target.value);
      if (mapped === 1 || selected === 1) {
        const index = mapped === 1 ? 1 : 2;
        highlight(index);
        sessionStorage.setItem(sceneKey, tabs[index][0]);
      }
    }, {signal:sceneTabsSignal.signal});
  }
  tools.append(el("nav", {class:"v3-tabs", "aria-label":"Вкладки"}, buttons));
  if (preferred >= 0) activate(preferred);
}

let sceneTabsSignal;
export function mountWorkspaces(work, hooks) {
  surface = el('div', {class:'v3-screen', hidden:true});
  tools = $('v3-tools');
  sceneInspector = hooks.sceneInspector;
  mediaPane = el('div', {id:'scene-secondary', class:'v3-content', hidden:true});
  work.prepend(surface, mediaPane);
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
  $('v3-nav').replaceChildren(el('p', {class:'label v3-nav-label', text:'Рабочие пространства'}), ...links);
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
  on('show-scene-inspector', () => toggleContext(true));
  toggleContext(contextOpen);
  on('video-context', detail => { videoContext = detail; refreshShell(); });
  on('open-task', detail => { if (detail.kind === 'video') openVideoTask(detail.id); });
  on('project', resetVideoProject);
  on('section', key => {
    if (active !== key) tab = sessionStorage.getItem("agentos-v3-tab-" + key);
    if (key !== 'video') leaveVideo();
    active = key; version++;
    document.body.dataset.workspace = key;
    surface.hidden = !Object.hasOwn(tabsByScreen,key);
    tools.hidden = key !== 'image' && key !== 'scene' && !Object.hasOwn(tabsByScreen,key);
    $('settings-view').hidden = key !== 'settings';
    $('v3-studio-bar').hidden = $('studio-modes').hidden = history.hidden = key !== 'code';
    $('scene-checks').hidden = key !== 'scene';
    showHistory(false);
    $('v3-active-title').hidden = !spaces[key];
    $('v3-active-title').replaceChildren(...(spaces[key] ? [icon(spaces[key][1], 15), spaces[key][0]] : []));
    $('v3-active-subtitle').textContent = key === 'scene' ? 'OpenSCAD · Blender' : '';
    sceneTabsSignal?.abort();
    for (const button of links) button.setAttribute('aria-current', button.dataset.workspace === key ? 'page' : 'false');
    drawTools(key, hooks);
    if (hasWorkspace(key)) drawExtra();
    refreshShell();
  });
  for (const event of ['project','connected']) on(event, () => {
    if (hasWorkspace(active)) drawExtra();
    else if (active === 'image' || active === 'scene') drawTools(active, hooks);
    refreshShell();
  });
  on('studio-context', detail => { studioContext = detail; refreshShell(); });
  on('image-context', detail => { imageContext = detail; refreshShell(); });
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
