// Video Studio: сборка ролика, видеосерии и галерея готовых MP4.
// Контракт выдачи — docs/VIDEO_WEB.md. Серверные значения выводятся только через textContent.
import {
  ACTIVE, FAILED, api, apiBlob, el, emit, fmtDateTime, fmtDuration, icon, postJson, projectQuery,
  showError, state, statusLabel, toast, watchEvents,
} from './panel.js';
import {confirmAction} from './dialog.js';
import {readReference, referenceZone} from './image.js';
import {openSystem} from './system.js';

/** Этапы видеозадачи из контракта. */
const STAGES = {
  preflight: 'Проверки среды', prepare: 'Подготовка сцены', gpu_wait: 'Ожидание GPU',
  wan: 'Генерация сцен', tts: 'Озвучка',
  asr: 'Распознавание речи', assembly: 'Сборка ролика', publish: 'Публикация', done: 'Готово',
};
/** Обязательные проверки среды: без них отправка не обещается. */
const CHECKS = {
  comfyui: 'ComfyUI', wan_weights: 'Веса Wan', wan_nodes: 'Узлы Wan', ffmpeg: 'FFmpeg',
  ffprobe: 'FFprobe', worker: 'Исполнитель задач', kokoro: 'Озвучка Kokoro', silero: 'Озвучка Silero',
  asr: 'Распознавание речи', storage: 'Хранилище',
};
const CHECK_STATES = {ready: 'готово', unavailable: 'недоступно', unknown: 'нет данных'};
const ENGLISH_SPEECH = {language: 'en', provider: 'kokoro', voice: 'af_heart'};
const LANGUAGES = {en: 'English', ru: 'Русский'};
const LIMITS = {prompt: 2000, text: 4000, negative: 2000};
let maxBatch = 3;

const ui = {};
let caps = null, capsError = '', capsLoading = false;
let capsVersion = 0, galleryVersion = 0, taskVersion = 0, batchVersion = 0;
let projectVersion = 0, previewVersion = 0;
let gallery = [], galleryError = '', galleryLoading = false;
let selected = null, task = null, taskError = '';
let batch = null, batchTasks = [], batchError = '';
let seriesList = [], seriesBusy = false, seriesKey = null;
let submitting = false, batchSubmitting = false, cancelling = false;
let jobRows = [], nextRow = 0;
let tab = 'Генерация видео';
const watchers = new Map();
let preview = {id: null, url: null, name: ''};
let previewRequest = null, previewError = '';
let poll = null;

/* ---------- Мелкие помощники ---------- */

const note = text => el('p', {class: 'hint', text});
const card = (title, ...content) => el('section', {class: 'card'},
  el('h3', {class: 'card-title', text: title}), ...content.filter(Boolean));
const short = value => (value || '').slice(0, 8);
const key = name => 'agentos-video-' + name + '-' + (state.projectId || 'none');

function remember(name, value) {
  try {
    if (value) sessionStorage.setItem(key(name), value);
    else sessionStorage.removeItem(key(name));
  } catch { /* приватный режим браузера: выбор просто не сохранится */ }
}
function recall(name) {
  try { return sessionStorage.getItem(key(name)); } catch { return null; }
}

/** Понятная причина отказа конкретной задачи. */
export function failureText(item) {
  if (!item) return '';
  const error = item.video?.error;
  if (error) return error.message + (error.code ? ' · ' + error.code : '');
  if (item.status === 'interrupted') return 'Задание прервано; этап ' + stageText(item) + ' не возобновляется автоматически.';
  if (FAILED.includes(item.status)) return statusLabel(item.status);
  return '';
}

/** Текущий этап задачи по-русски. */
export function stageText(item) {
  if (!item) return '—';
  if (item.status === 'queued') return 'В очереди';
  if (item.status === 'cancel_requested') return 'Отмена запрошена';
  if (item.status === 'cancelled') return 'Отменено';
  const stage = item.video?.stage;
  if (stage && STAGES[stage]) return STAGES[stage];
  if (item.status === 'done') return STAGES.done;
  return statusLabel(item.status);
}

/** Доля выполнения измеримого этапа или null. */
export function progressValue(item) {
  const value = item?.video?.progress;
  return typeof value === 'number' && value >= 0 && value <= 1 ? value : null;
}

function progressBar(item) {
  const value = progressValue(item);
  const bar = el('span');
  if (value !== null) bar.style.width = Math.round(value * 100) + '%';
  return el('div', {class: 'progress' + (value !== null ? ' determinate' : ''),
    role: value !== null ? 'progressbar' : null,
    'aria-valuemin': value !== null ? '0' : null, 'aria-valuemax': value !== null ? '100' : null,
    'aria-valuenow': value !== null ? String(Math.round(value * 100)) : null,
    'aria-hidden': value !== null ? null : 'true'}, bar);
}

/** Неготовые обязательные проверки с серверным текстом. */
export function blockingChecks(capabilities, language = 'en') {
  const checks = capabilities?.checks || {};
  return Object.entries(CHECKS)
    .filter(([id]) => id !== (language === 'ru' ? 'kokoro' : 'silero'))
    .filter(([id]) => checks[id] && checks[id].status !== 'ready')
    .map(([id, name]) => ({id, name, status: checks[id].status, message: checks[id].message || ''}));
}

function languageReady(language) {
  return Boolean(caps?.speech?.[language]?.ready ?? (language === 'en' && caps?.ready));
}

export function videoReady() { return languageReady(ui.language?.value || 'en') && Boolean(state.projectId); }

function artifacts(item) { return item?.result?.artifacts || item?.video?.result?.artifacts || null; }
function hasVideo(item) { return Boolean(artifacts(item)?.video?.preview_url); }

/* ---------- Состояние и подписки ---------- */

function publishContext() {
  const result = tab === "Галерея"
    ? gallery.find(item => item.id === selected)?.result
    : task?.video?.result;
  const generation = result?.generation;
  const profile = generation && result.export ? {
    ...generation,
    id: generation.profile || caps?.profiles?.find(item => ["width", "height", "frames", "fps", "steps"]
      .every(key => item[key] === generation[key]))?.id,
    export_width: result.export.width, export_height: result.export.height,
  } : caps?.profiles?.find(item => item.id === task?.video?.profile) || currentProfile();
  emit('video-context', {
    profile: profile ? {id: profile.id, width: profile.width, height: profile.height, frames: profile.frames,
      fps: profile.fps, steps: profile.steps, export_width: profile.export_width, export_height: profile.export_height} : null,
    mode: result ? generation?.mode || 't2v' : task?.video?.mode || (ui.reference?.file ? 'i2v' : 't2v'),
    speech: result?.speech || (tab !== 'Галерея' && task?.video?.speech)
      || (result && ENGLISH_SPEECH) || caps?.speech?.[ui.language?.value || 'en'] || ENGLISH_SPEECH,
    durations: result ? {wan: generation?.duration_s, speech: result.speech?.duration_s,
      export: result.export?.duration_s} : null,
    ready: videoReady(), checks: blockingChecks(caps, ui.language?.value), capsError,
    task: task ? {id: task.id, status: task.status, stage: stageText(task), progress: progressValue(task),
      failure: failureText(task), batch: task.video?.batch_id || null} : null,
    batch: batch ? {id: batch.id, total: batch.ids.length,
      done: batchTasks.filter(hasVideo).length, failed: batchTasks.filter(item => failureText(item)).length} : null,
  });
}

function stopWatchers() {
  for (const controller of watchers.values()) controller.abort();
  watchers.clear();
  clearInterval(poll);
  poll = null;
}

/** Подписка на штатные события задачи; project_id обязателен по контракту. */
function watch(id) {
  if (!id || watchers.has(id)) return;
  const controller = new AbortController();
  watchers.set(id, controller);
  const project = state.projectId;
  watchEvents(id, controller.signal, events => {
    if (project !== state.projectId) return;
    if (events.some(event => ['state', 'video_progress', 'recovery'].includes(event.component))) refreshTask(id);
  }, 0, project ? {project_id: project} : null);
}

function schedulePoll() {
  clearInterval(poll);
  const tracked = [task, ...batchTasks].filter(Boolean);
  if (!tracked.some(item => ACTIVE.includes(item.status) || item.status === 'scheduled')) return;
  poll = setInterval(() => {
    if (document.hidden || !ui.body?.isConnected) return;
    if (task) refreshTask(task.id);
    if (batch) refreshBatch();
  }, 5000);
}

/** Короткая подпись задачи: перерисовываем экран, только когда она изменилась. */
function signature(item) {
  if (!item) return 'none';
  return JSON.stringify([item.id, item.status, item.ui_status, item.video?.stage,
    item.video?.progress, failureText(item), hasVideo(item)]);
}
const signatures = new Map();

function changed(item) {
  if (!item) return false;
  const value = signature(item);
  if (signatures.get(item.id) === value) return false;
  signatures.set(item.id, value);
  return true;
}

/** Счётчик запросов на каждую задачу: ответ по чужой или устаревшей задаче не применяется. */
const taskVersions = new Map();

function stale(id, version) {
  return taskVersions.get(id) !== version || !inView(id);
}
function inView(id) { return id === selected || Boolean(batch?.ids.includes(id)); }

/** Выбрать задачу: подписка на прежнюю снимается, выбор переживает F5 в пределах проекта. */
function selectTask(id) {
  if (id !== selected) {
    resetPreview();
    task = null;
    taskError = '';
  }
  if (selected && selected !== id && !batch?.ids.includes(selected)) {
    watchers.get(selected)?.abort();
    watchers.delete(selected);
  }
  selected = id;
  remember('task', id);
}

export function openVideoTask(id) {
  selectTask(id);
  if (tab !== 'Генерация видео') select('Генерация видео');
  watch(id);
  void refreshTask(id);
}

async function refreshTask(id) {
  const project = state.projectId, version = ++taskVersion;
  taskVersions.set(id, version);
  let moved = false;
  try {
    const data = await api('/tasks/' + encodeURIComponent(id) + '?' + projectQuery(new URLSearchParams()));
    if (stale(id, version) || project !== state.projectId) return;
    if (id === selected) taskError = '';
    moved = changed(data);
    if (batch?.ids.includes(id)) {
      if (batch.items) void refreshBatch();
      else batchTasks = batchTasks.map(item => (item.id === id ? data : item));
      if (selected === id) task = data;
    } else task = data;
    if (!ACTIVE.includes(data.status)) { watchers.get(id)?.abort(); watchers.delete(id); }
  } catch (error) {
    if (stale(id, version) || project !== state.projectId) return;
    moved = true;
    if (id !== selected) return;
    if (error.status === 404) selectTask(null);
    else taskError = error.message;
  }
  if (project !== state.projectId || !moved) return;
  schedulePoll();
  publishContext();
  if (tab === 'Генерация видео') renderStudio();
  if (tab === 'Пакетное производство' && !batch?.items) renderBatch();
}

async function refreshBatch() {
  if (!batch) return;
  const project = state.projectId, version = ++batchVersion;
  try {
    const data = await api(batchPath());
    if (version !== batchVersion || project !== state.projectId) return;
    batch = data;
    batchTasks = data.items;
    batchError = '';
    schedulePoll();
    publishContext();
    if (tab === 'Пакетное производство') ui.batchLive?.replaceChildren(batchResults());
    return;
  } catch (error) {
    if (version !== batchVersion || project !== state.projectId) return;
    if (error.status !== 404) {
      batchError = error.message;
      if (tab === 'Пакетное производство') ui.batchLive?.replaceChildren(batchResults());
      return;
    }
  }
  const reads = batch.ids.map(id => {
    const readVersion = ++taskVersion;
    taskVersions.set(id, readVersion);
    return [id, readVersion];
  });
  let moved = false;
  try {
    let items = await Promise.all(reads.map(([id]) =>
      api('/tasks/' + encodeURIComponent(id) + '?' + projectQuery(new URLSearchParams()))
        .catch(error => ({id, status: 'unknown', request: '', missing: error.message}))));
    if (version !== batchVersion || project !== state.projectId) return;
    items = items.map((item, i) => stale(item.id, reads[i][1])
      ? batchTasks.find(previous => previous.id === item.id) || item : item);
    moved = items.map(changed).some(Boolean) || items.length !== batchTasks.length;
    batchTasks = items;
    batchError = '';
  } catch (error) {
    if (version !== batchVersion || project !== state.projectId) return;
    moved = true;
    batchError = error.message;
  }
  for (const item of batchTasks) {
    if (ACTIVE.includes(item.status)) watch(item.id);
    else { watchers.get(item.id)?.abort(); watchers.delete(item.id); }
  }
  if (!moved) return;
  schedulePoll();
  publishContext();
  if (tab === 'Пакетное производство') renderBatch();
}

async function loadCapabilities() {
  if (!state.connected || !state.projectId) return;
  const project = state.projectId, version = ++capsVersion;
  capsLoading = true;
  render();
  try {
    const data = await api('/video/capabilities?' + projectQuery(new URLSearchParams()));
    if (version !== capsVersion || project !== state.projectId) return;
    caps = data;
    capsError = '';
    maxBatch = Number.isInteger(data.max_batch) && data.max_batch > 0 ? Math.min(data.max_batch, 10) : 3;
    fillProfiles();
  } catch (error) {
    if (version !== capsVersion || project !== state.projectId) return;
    caps = null;
    capsError = error.status === 404
      ? 'Маршрут /video/capabilities недоступен: backend видео ещё не подключён.' : error.message;
  } finally {
    if (version === capsVersion && project === state.projectId) {
      capsLoading = false;
      publishContext();
      render();
    }
  }
}

async function loadGallery() {
  if (!state.connected || !state.projectId) return;
  const project = state.projectId, version = ++galleryVersion;
  galleryLoading = true;
  if (tab === 'Галерея') renderGallery();
  try {
    const data = await api('/video/gallery?' + projectQuery(new URLSearchParams({limit: '30', offset: '0'})));
    if (version !== galleryVersion || project !== state.projectId) return;
    gallery = (data.items || []).filter(item => item.result?.artifacts?.video);
    galleryError = '';
  } catch (error) {
    if (version !== galleryVersion || project !== state.projectId) return;
    gallery = [];
    galleryError = error.status === 404
      ? 'Маршрут /video/gallery недоступен: backend видео ещё не подключён.' : error.message;
  } finally {
    if (version === galleryVersion && project === state.projectId) {
      galleryLoading = false;
      if (tab === 'Галерея') renderGallery();
    }
  }
}

/* ---------- Форма ---------- */

function currentProfile() {
  const profiles = caps?.profiles || [];
  return profiles.find(item => item.id === ui.profile?.value) || profiles[0] || null;
}

function fillProfiles(select = ui.profile) {
  const profiles = caps?.profiles || [];
  const previous = select.value;
  select.replaceChildren(...profiles.map(item => el('option', {value: item.id,
    text: item.id + ' · ' + item.width + '×' + item.height + ' · ' + item.frames
      + (item.max_frames && item.max_frames !== item.frames ? '–' + item.max_frames : '') + ' кадров'})));
  if (profiles.some(item => item.id === previous)) select.value = previous;
  select.disabled = profiles.length < 2;
}

function firstFrameFields(fields, id) {
  fields.reference = referenceZone(id, 'Первый кадр для режима «Из изображения»');
  fields.motion = el('textarea', {id: id + '-motion', class: 'short', maxlength: '1000',
    placeholder: 'Кораблик плывёт вправо. Камера неподвижна.'});
  const motion = el('label', {class: 'field', for: fields.motion.id, hidden: true},
    el('span', {text: 'Движение и камера'}), fields.motion);
  fields.reference.node.addEventListener('agentos-reference', () => {
    motion.hidden = !fields.reference.file;
    if (!fields.reference.file) fields.motion.value = '';
    publishContext();
  });
  return el('div', {class: 'stack'}, fields.reference.node, motion);
}

function updateReference(fields) {
  fields.reference?.setEnabled(caps?.i2v?.status === 'ready',
    caps?.i2v?.message || 'Первый кадр недоступен до проверки среды.');
}

function languageSelect(id, onchange) {
  return el('select', {id, onchange}, Object.entries(LANGUAGES).map(
    ([value, text]) => el('option', {value, text})));
}

function buildForm() {
  ui.prompt = el('textarea', {id: 'video-prompt', maxlength: String(LIMITS.prompt), required: true,
    placeholder: 'Slow pan across a pottery studio, morning light'});
  ui.text = el('textarea', {id: 'video-text', maxlength: String(LIMITS.text), required: true,
    placeholder: 'A quiet morning at the pottery studio.'});
  ui.language = languageSelect('video-language', () => {
    ui.text.placeholder = ui.language.value === 'ru' ? 'Тихое утро в мастерской.' : 'A quiet morning at the pottery studio.';
    updateSubmit();
    publishContext();
  });
  ui.negative = el('textarea', {id: 'video-negative', class: 'short', maxlength: String(LIMITS.negative),
    placeholder: 'blurry, text, watermark'});
  ui.seed = el('input', {id: 'video-seed', type: 'number', min: '0', max: '9007199254740991', placeholder: 'случайный'});
  ui.profile = el('select', {id: 'video-profile', onchange: publishContext});
  ui.submit = el('button', {type: 'submit', class: 'btn btn-primary', text: 'Собрать ролик'});
  ui.reason = el('div', {class: 'v3-video-reason', role: 'status', 'aria-live': 'polite'});
  ui.form = el('form', {class: 'card form-card', 'aria-labelledby': 'video-form-title', onsubmit: submit},
    el('h2', {class: 'card-title', id: 'video-form-title', text: 'Новый ролик'}),
    note('Сервер собирает вертикальный MP4 1080×1920 из одной сцены Wan: клип, озвучка, субтитры и сборка. '
      + 'На выходе готовый ролик video.mp4 и исходный клип сцены.'),
    el('label', {class: 'field', for: 'video-prompt'},
      el('span', {class: 'field-label', text: 'Сцена для Wan (русский или английский, 1–2000 символов)'}), ui.prompt),
    el('label', {class: 'field', for: 'video-text'},
      el('span', {class: 'field-label', text: 'Текст озвучки (1–4000 символов)'}), ui.text),
    el('label', {class: 'field', for: 'video-language'},
      el('span', {class: 'field-label', text: 'Язык озвучки'}), ui.language),
    el('details', {class: 'more'}, el('summary', {text: 'Дополнительно'}),
      el('div', {class: 'stack'},
        el('label', {class: 'field', for: 'video-profile'}, el('span', {text: 'Профиль'}), ui.profile),
        el('label', {class: 'field', for: 'video-negative'}, el('span', {text: 'Что исключить (negative)'}), ui.negative),
        el('label', {class: 'field', for: 'video-seed'}, el('span', {text: 'Seed'}), ui.seed),
        firstFrameFields(ui, 'video-first-frame'))),
    el('div', {class: 'submit-row'}, ui.submit, el('span', {class: 'hint', text: 'Один ролик занимает GPU целиком'})),
    ui.reason);
}

function updateSubmit() {
  const ready = videoReady();
  ui.submit.disabled = submitting || !ready;
  ui.submit.textContent = submitting ? 'Отправляем…' : 'Собрать ролик';
  if (ui.batchSubmit) {
    const languages = Array.from(new Set(jobRows.map(row => row.fields.language.value)));
    const ready = languages.every(languageReady) && Boolean(state.projectId);
    ui.batchSubmit.disabled = batchSubmitting || !ready;
    ui.batchSubmit.textContent = batchSubmitting ? 'Отправляем…' : 'Запустить пакет';
    ui.batchReason.replaceChildren(...reasonNodes(languages, ready));
  }
  ui.reason.replaceChildren(...reasonNodes());
  updateReference(ui);
}

/** Конкретная серверная причина рядом с кнопкой запуска. */
function reasonNodes(languages = [ui.language?.value], ready = videoReady()) {
  if (!state.connected) return [note('Нет связи с панелью: отправка недоступна.')];
  if (!state.projectId) return [note('Выберите проект: видеозадача требует проектного контекста.')];
  if (capsError) return [el('p', {class: 'hint', role: 'alert', text: capsError}), recheckRow()];
  if (capsLoading && !caps) return [note('Проверяем среду…')];
  const blocking = [...new Map(languages.flatMap(language => blockingChecks(caps, language))
    .map(check => [check.id, check])).values()];
  if (!caps) return [note('Проверки среды ещё не получены.')];
  if (!blocking.length && ready) return [note('Проверки среды пройдены.')];
  return [
    el('p', {class: 'hint', role: 'alert', text: ready
      ? 'Сервер считает среду готовой, но часть проверок не подтверждена:'
      : 'Отправка недоступна: сервер не подтвердил обязательные зависимости.'}),
    el('ul', {class: 'v3-rows'}, blocking.map(item => el('li', {},
      el('b', {text: item.name + ' · ' + (CHECK_STATES[item.status] || item.status)}),
      item.message ? el('span', {class: 'hint', text: ' ' + item.message}) : null))),
    recheckRow(),
  ];
}

function recheckRow() {
  return el('div', {class: 'actions'},
    el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Проверить снова', onclick: loadCapabilities}),
    el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Открыть «Система»',
      onclick: () => openSystem('comfyui')}));
}

/** Собрать и проверить поля задания; null, если поля не заполнены. */
function collectJob(fields) {
  const prompt = fields.prompt.value.trim(), text = fields.text.value.trim();
  const negative = fields.negative.value.trim();
  const speech_language = fields.language?.value || 'en';
  if (!prompt) { fields.prompt.focus(); toast('Опишите сцену для Wan', 'error'); return null; }
  if (!text) { fields.text.focus(); toast('Введите текст озвучки', 'error'); return null; }
  const russian = (text.match(/[А-Яа-яЁё]/g) || []).length;
  const latin = (text.match(/(?=\p{Script=Latin})\p{L}/gu) || []).length;
  if (speech_language === 'en' && russian > latin) {
    fields.text.focus();
    toast('Для af_heart введите английский текст или выберите озвучку «Русский».', 'error');
    return null;
  }
  if (prompt.length > LIMITS.prompt || text.length > LIMITS.text || negative.length > LIMITS.negative) {
    toast('Текст длиннее, чем принимает сервер', 'error');
    return null;
  }
  const seed = fields.seed.value === '' ? null : Number(fields.seed.value);
  if (seed !== null && (!Number.isInteger(seed) || seed < 0 || seed > 9007199254740991)) {
    fields.seed.focus(); toast('Seed — целое число от 0 до 9007199254740991', 'error'); return null;
  }
  const selectedProfile = fields.profile?.value || currentProfile()?.id;
  const motion = fields.reference?.file ? fields.motion.value.trim() : '';
  return {profile: selectedProfile, prompt, negative, text, speech_language, ...(motion ? {motion} : {}),
    ...(seed === null ? {} : {seed})};
}

async function submit(event) {
  event.preventDefault();
  if (submitting || !videoReady()) return;
  const project = state.projectId, version = projectVersion;
  const job = collectJob(ui);
  if (!job) return;
  submitting = true;
  updateSubmit();
  try {
    const frame = await readReference(ui.reference);
    if (version !== projectVersion) return;
    if (frame.reference) job.first_frame = {data: frame.reference, mime: frame.mime};
    const created = await postJson('/video/tasks', {project_id: project, ...job});
    if (project !== state.projectId || version !== projectVersion) return;
    selectTask(created.id);
    task = null;
    watch(created.id);
    toast('Ролик поставлен в очередь');
    await refreshTask(created.id);
  } catch (error) { if (version === projectVersion) showError(error); }
  finally {
    submitting = false;
    render();
  }
}

/* ---------- Экран «Генерация видео» ---------- */

function previewFrame(item) {
  const frame = el('div', {class: 'v3-videoframe'});
  if (!item) { frame.append(note('Выберите или запустите ролик — предпросмотр появится здесь.')); return frame; }
  if (!hasVideo(item)) {
    frame.append(el('span', {class: 'hint', text: ACTIVE.includes(item.status)
      ? stageText(item) + '…' : failureText(item) || 'Готового MP4 у этой задачи нет.'}));
    if (ACTIVE.includes(item.status)) frame.append(progressBar(item));
    return frame;
  }
  if (preview.id === item.id && preview.url) {
    frame.append(el('video', {src: preview.url, controls: true, preload: 'metadata',
      'aria-label': 'Готовый ролик ' + short(item.id)}));
    frame.classList.add('v3-videoframe-filled');
    return frame;
  }
  if (previewError) {
    frame.append(note(previewError), el('button', {type:'button', class:'btn btn-outline btn-small',
      text:'Повторить загрузку MP4', onclick:() => openVideo(item)}));
    return frame;
  }
  frame.append(el('span', {class: 'hint', text: 'Загружаем MP4…'}));
  void openVideo(item);
  return frame;
}

/** Воспроизведение через штатный запрос с токеном в заголовке, Blob и URL.createObjectURL. */
async function openVideo(item) {
  const project = state.projectId;
  const file = artifacts(item)?.video;
  if (!file?.preview_url || item.id !== selected || previewRequest || preview.id === item.id) return;
  const version = ++previewVersion;
  previewRequest = version;
  previewError = '';
  try {
    const blob = await apiBlob(file.preview_url);
    if (project !== state.projectId || version !== previewVersion || item.id !== selected) return;
    if (preview.url) URL.revokeObjectURL(preview.url);
    preview = {id: item.id, url: URL.createObjectURL(blob), name: file.name || 'video.mp4'};
  } catch (error) {
    if (project !== state.projectId || version !== previewVersion || item.id !== selected) return;
    previewError = error.message;
  } finally {
    if (previewRequest === version) {
      previewRequest = null;
      render();
    }
  }
}

function resetPreview() {
  previewVersion++;
  previewRequest = null;
  previewError = '';
  if (preview.url) URL.revokeObjectURL(preview.url);
  preview = {id: null, url: null, name: ''};
}

async function download(item, which = 'video') {
  const project = state.projectId, version = projectVersion;
  const file = artifacts(item)?.[which];
  if (!file?.download_url) return;
  try {
    const url = URL.createObjectURL(await apiBlob(file.download_url));
    if (project !== state.projectId || version !== projectVersion) return URL.revokeObjectURL(url);
    const anchor = el('a', {href: url, download: short(item.id) + '-' + (file.name || 'video.mp4')});
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) { if (version === projectVersion) showError(error); }
}

async function cancel(item) {
  if (cancelling) return;
  const project = state.projectId, version = projectVersion;
  cancelling = true;
  try {
    if (!await confirmAction('Отмена ролика', 'Отменить задание ' + short(item.id)
      + '? Готовые результаты других заданий пакета сохранятся.') || version !== projectVersion) return;
    await postJson('/tasks/' + encodeURIComponent(item.id) + '/cancel?' + projectQuery(new URLSearchParams()), {});
    if (project !== state.projectId || version !== projectVersion) return;
    toast('Отмена запрошена');
    await refreshTask(item.id);
  } catch (error) { if (version === projectVersion) showError(error); }
  finally { cancelling = false; }
}

function taskActions(item) {
  const ready = hasVideo(item);
  const clip = Boolean(artifacts(item)?.clip?.download_url);
  return el('div', {class: 'actions'},
    el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Открыть MP4',
      disabled: !ready, onclick: () => openVideo(item)}),
    el('button', {type: 'button', class: 'btn btn-outline btn-small', disabled: !ready,
      onclick: () => download(item)}, icon('download'), 'Скачать ролик'),
    el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Скачать исходный клип Wan',
      disabled: !clip, onclick: () => download(item, 'clip')}),
    el('button', {type: 'button', class: 'btn btn-danger btn-small', text: 'Отменить',
      disabled: !ACTIVE.includes(item.status), onclick: () => cancel(item)}));
}

function stateCard(item) {
  if (taskError) return card('Состояние задачи', el('p', {class: 'hint', role: 'alert', text: taskError}),
    el('div', {class: 'actions'}, el('button', {type: 'button', class: 'btn btn-outline btn-small',
      text: 'Повторить', onclick: () => selected && refreshTask(selected)})));
  if (!item) {
    return card('Состояние задачи', note(selected
      ? 'Загрузка задачи ' + short(selected) + '…'
      : 'Задача не выбрана. Запустите ролик или выберите его в галерее.'));
  }
  const failure = failureText(item);
  const result = item.result || item.video?.result || null;
  const interrupted = item.status === 'interrupted';
  const prompt = item.video?.prompt;
  const rows = [['Задача', short(item.id)], ['Статус', statusLabel(item.ui_status || item.status)],
    ['Этап', stageText(item)],
    ...(item.video?.batch_id ? [['Пакет', short(item.video.batch_id)]] : []),
    ...(result?.generation ? [['Исходный клип Wan', result.generation.width + '×' + result.generation.height
        + ' · ' + result.generation.frames + ' кадров']] : []),
    ...(result?.export ? [['Длительность', fmtDuration(result.export.duration_s)]] : []),
    ...(result?.export ? [['Экспорт', result.export.width + '×' + result.export.height + ' · ' + result.export.fps + ' fps']] : [])];
  return card('Состояние задачи',
    el('dl', {}, rows.flatMap(([label, value]) => [el('dt', {text: label}), el('dd', {text: value ?? 'Нет данных'})])),
    ACTIVE.includes(item.status) ? progressBar(item) : null,
    failure ? el('p', {class: 'hint', role: 'alert', text: failure}) : null,
    interrupted ? note('Перед новым запуском проверьте очередь ComfyUI. «Собрать ролик» создаёт отдельную задачу.') : null,
    prompt ? el('details', {class: 'more'}, el('summary', {text: 'Исходный и фактический запрос Wan'}),
      note('Сцена: ' + prompt.original), prompt.original_motion ? note('Движение: ' + prompt.original_motion) : null,
      note('В Wan: ' + (prompt.sent || prompt.wan))) : null,
    taskActions(item));
}

function renderStudio() {
  if (!ui.body) return;
  updateSubmit();
  const item = task;
  ui.body.replaceChildren(el('div', {class: 'v3-video'},
    ui.form,
    el('div', {class: 'v3-video-side'},
      card('Предпросмотр', previewFrame(item)),
      stateCard(item))));
}

/* ---------- Экран «Пакетное производство» ---------- */

function makeJobRow() {
  const index = nextRow++;
  const fields = {
    prompt: el('textarea', {id: 'video-batch-prompt-' + index, maxlength: String(LIMITS.prompt),
      placeholder: 'Slow pan across a pottery studio'}),
    text: el('textarea', {id: 'video-batch-text-' + index, maxlength: String(LIMITS.text),
      placeholder: 'A quiet morning at the pottery studio.'}),
    negative: el('textarea', {id: 'video-batch-negative-' + index, class: 'short', maxlength: String(LIMITS.negative)}),
    seed: el('input', {id: 'video-batch-seed-' + index, type: 'number', min: '0', max: '9007199254740991',
      placeholder: 'случайный'}),
  };
  fields.language = languageSelect('video-batch-language-' + index, updateSubmit);
  fields.profile = el('select', {id: 'video-batch-profile-' + index});
  return {fields, firstFrame: firstFrameFields(fields, 'video-batch-frame-' + index)};
}

function jobCard(row, index) {
  const {fields} = row;
  fillProfiles(fields.profile);
  updateReference(fields);
  return el('section', {class: 'card v3-batch-row'},
    el('div', {class: 'card-head'},
      el('h3', {class: 'card-title', text: 'Задание ' + (index + 1)}),
      el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Убрать',
        disabled: jobRows.length < 2 || batchSubmitting,
        onclick: () => { fields.reference.clear(); jobRows.splice(index, 1); renderBatch(); }})),
    el('label', {class: 'field', for: fields.prompt.id},
      el('span', {class: 'field-label', text: 'Сцена для Wan'}), fields.prompt),
    el('label', {class: 'field', for: fields.text.id},
      el('span', {class: 'field-label', text: 'Текст озвучки'}), fields.text),
    el('label', {class: 'field', for: fields.language.id},
      el('span', {class: 'field-label', text: 'Язык озвучки'}), fields.language),
    el('details', {class: 'more'}, el('summary', {text: 'Дополнительно'}),
      el('div', {class: 'stack'},
        el('label', {class: 'field', for: fields.negative.id}, el('span', {text: 'Что исключить'}), fields.negative),
        el('label', {class: 'field', for: fields.seed.id}, el('span', {text: 'Seed'}), fields.seed),
        el('label', {class: 'field', for: fields.profile.id}, el('span', {text: 'Профиль'}), fields.profile),
        row.firstFrame)));
}

async function submitBatch(event) {
  event.preventDefault();
  if (batchSubmitting || !state.projectId) return;
  const project = state.projectId, version = projectVersion;
  const jobs = [];
  const attachments = [];
  for (const row of jobRows) {
    const job = collectJob(row.fields);
    if (!job) return;
    if (!languageReady(job.speech_language)) {
      const problem = blockingChecks(caps, job.speech_language)[0];
      toast(problem?.message || 'Выбранный голос недоступен.', 'error');
      return;
    }
    jobs.push(job);
    attachments.push({file: row.fields.reference.file});
  }
  if (!jobs.length || jobs.length > maxBatch) { toast('Пакет принимает от 1 до ' + maxBatch + ' заданий', 'error'); return; }
  batchSubmitting = true;
  updateSubmit();
  try {
    for (const [index, attachment] of attachments.entries()) {
      const frame = await readReference(attachment);
      if (frame.reference) jobs[index].first_frame = {data: frame.reference, mime: frame.mime};
    }
    if (version !== projectVersion) return;
    const window = readWindow();
    if (window === undefined) return;
    const payload = {project_id: project, jobs, ...(window ? {window} : {})};
    const fingerprint = JSON.stringify(payload);
    if (seriesKey?.fingerprint !== fingerprint) {
      seriesKey = {fingerprint, id: crypto.randomUUID().replaceAll('-', '')};
    }
    const created = await postJson('/video/batches', {...payload, submission_id: seriesKey.id});
    seriesKey = null;
    if (project !== state.projectId || version !== projectVersion) return;
    ui.start.value = ''; ui.cutoff.value = '';
    for (const id of batch?.ids || []) {
      if (id !== selected) { watchers.get(id)?.abort(); watchers.delete(id); }
    }
    batchVersion++;
    batch = {id: created.batch_id, ids: created.ids || []};
    batchTasks = batch.ids.map(id => ({id, status: 'queued', request: ''}));
    remember('batch', batch.id);
    remember('batch-ids', batch.ids.join(','));
    toast('Пакет из ' + batch.ids.length + ' заданий поставлен в очередь');
    void loadSeries(false);
    await refreshBatch();
  } catch (error) { if (version === projectVersion) showError(error); }
  finally {
    batchSubmitting = false;
    render();
  }
}

function batchTaskCard(item, index) {
  const failure = item.missing || failureText(item);
  const label = {deferred: 'Отложено до возобновления', scheduled: 'Ожидает начала окна'}[item.status];
  const review = {approved: 'Одобрен', retry: 'Нужна новая попытка', pending: 'Ожидает проверки'};
  const attemptPath = '/items/' + encodeURIComponent(item.id);
  return el('section', {class: 'card v3-batch-task'},
    el('h3', {class: 'card-title', text: 'Задание ' + (index + 1) + ' · задача ' + short(item.id)}),
    el('p', {class: 'hint', text: label || stageText(item) + ' · ' + statusLabel(item.ui_status || item.status)}),
    ACTIVE.includes(item.status) ? progressBar(item) : null,
    failure ? el('p', {class: 'hint', role: 'alert', text: failure}) : null,
    item.video?.reconciliation ? note(item.video.reconciliation.message) : null,
    item.valid ? note('Ручная проверка · ' + review[item.review]) : null,
    item.attempts?.length > 1 ? el('details', {class: 'more'}, el('summary', {text: 'Попытки · ' + item.attempts.length}),
      el('ul', {class: 'v3-rows'}, item.attempts.map(previous => el('li', {},
        el('span', {text: short(previous.id) + ' · ' + statusLabel(previous.status) + ' · ' + (previous.reason || 'первая')}),
        previous.status === 'done' && previous.id !== item.id ? action('Открыть', () => openAttempt(previous.id)) : null)))) : null,
    item.valid ? el('div', {class: 'actions'},
      ...Object.entries(review).filter(([value]) => value !== item.review).map(([value, text]) =>
        action(text, () => seriesAction(attemptPath + '/review', {review: value})))) : null,
    el('div', {class: 'actions'},
      el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Открыть MP4',
        disabled: !hasVideo(item), onclick: () => { selectTask(item.id); task = item; select('Генерация видео'); }}),
      el('button', {type: 'button', class: 'btn btn-outline btn-small', disabled: !hasVideo(item),
        onclick: () => download(item)}, icon('download'), 'Скачать'),
      el('button', {type: 'button', class: 'btn btn-danger btn-small', text: 'Отменить',
        disabled: !ACTIVE.includes(item.status) && !label,
        onclick: () => cancel(item)}),
      item.attempts && ['done', 'failed', 'cancelled', 'interrupted'].includes(item.status)
        ? action('Повторить с тем же seed', () => seriesAction(attemptPath + '/rerun')) : null,
      item.video?.prompt_id && ['interrupted', 'failed', 'cancelled'].includes(item.status)
        ? action('Сверить ComfyUI', () => seriesAction(attemptPath + '/reconcile')) : null));
}

const action = (text, onclick) => el('button', {type: 'button', class: 'btn btn-outline btn-small', text, onclick});

function batchPath(suffix = '') {
  return '/video/batches/' + encodeURIComponent(batch.id) + suffix + '?' + projectQuery(new URLSearchParams());
}

async function openAttempt(id) {
  selectTask(id);
  select('Генерация видео');
  await refreshTask(id);
}

async function downloadDecisions() {
  if (!batch) return;
  try {
    const url = URL.createObjectURL(await apiBlob(batchPath('/decisions.csv')));
    const anchor = el('a', {href: url, download: 'video-decisions-' + short(batch.id) + '.csv'});
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) { showError(error); }
}

async function seriesAction(suffix, payload = {}) {
  if (!batch || seriesBusy) return;
  const id = batch.id, project = state.projectId;
  seriesBusy = true;
  try {
    const data = await postJson(batchPath(suffix), payload);
    if (project !== state.projectId || id !== batch?.id) return;
    batch = data;
    batchTasks = data.items;
    await refreshBatch();
  } catch (error) { showError(error); }
  finally { seriesBusy = false; }
}

async function loadSeries(selectLatest = true) {
  const project = state.projectId, version = projectVersion;
  if (!project || !state.connected) return;
  try {
    const data = await api('/video/batches?' + projectQuery(new URLSearchParams()));
    if (version !== projectVersion || project !== state.projectId) return;
    seriesList = data.items;
    if (selectLatest && !batch && seriesList[0]) await chooseSeries(seriesList[0].id);
    if (tab === 'Пакетное производство') ui.batchLive?.replaceChildren(batchResults());
  } catch (error) {
    if (![404, 405].includes(error.status) && project === state.projectId) showError(error);
  }
}

async function chooseSeries(id) {
  if (!id) return;
  batch = {id, ids: []};
  batchTasks = [];
  remember('batch', id);
  await refreshBatch();
}

function windowControls() {
  if (ui.windowControls) return ui.windowControls;
  const field = (id, label, type, value) => {
    const input = el('input', {type, id, value, ...(type === 'datetime-local' ? {step: '1'} : {})});
    return [input, el('label', {class: 'field', for: id}, el('span', {text: label}), input)];
  };
  const [start, startLabel] = field('video-window-start', 'Начало окна', 'datetime-local', '');
  const [cutoff, cutoffLabel] = field('video-window-cutoff', 'Конец окна', 'datetime-local', '');
  const zoneName = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  const [zone, zoneLabel] = field('video-window-zone', 'Часовой пояс IANA', 'text', zoneName);
  Object.assign(ui, {start, cutoff, zone});
  ui.windowControls = el('details', {class: 'more'}, el('summary', {text: 'Окно запуска'}),
    note('Пустое окно запускает серию сразу. После конца окна новые задачи откладываются.'),
    note('Браузер можно закрыть. Для запуска нужна работающая панель, WSL и Windows.'),
    note('Сон или гибернация Windows на время окна остановят серию: панель не меняет ' +
      'схему питания сама. Перед запуском отключите сон вручную (Параметры → ' +
      'Питание и спящий режим, или «Никогда» на время серии) — см. docs/VIDEO_WEB.md.'),
    el('div', {class: 'stack'}, startLabel, cutoffLabel, zoneLabel));
  return ui.windowControls;
}

function readWindow() {
  if (!ui.start.value && !ui.cutoff.value) return null;
  if (!ui.start.value || !ui.cutoff.value || !ui.zone.value.trim()) {
    toast('Укажите начало, конец и часовой пояс.', 'error');
    return undefined;
  }
  return {start: ui.start.value, cutoff: ui.cutoff.value, zone: ui.zone.value.trim()};
}

function batchResults() {
  const choices = seriesList.length ? el('label', {class: 'field'}, el('span', {text: 'Сохранённая серия'}),
    el('select', {value: batch?.id || '', onchange: event => void chooseSeries(event.target.value)},
      seriesList.map(row => el('option', {value: row.id, text: short(row.id) + ' · ' + fmtDateTime(row.created)})))) : null;
  if (!batch) return card('Пакет', choices, note('Пакет ещё не запускался в этом проекте.'));
  const c = batch.counts;
  const dates = batch.start_at ? new Intl.DateTimeFormat('ru', {
    timeZone: batch.zone, dateStyle: 'short', timeStyle: 'medium',
  }) : null;
  const windowLabel = dates ? note(dates.format(new Date(batch.start_at)) + ' – '
    + dates.format(new Date(batch.cutoff_at)) + ' · ' + batch.zone) : null;
  const summary = c ? [
    note('Сгенерировано ' + c.generated + ' · Проверено ' + c.valid + ' · Просмотрено ' + c.reviewed + ' · Одобрено ' + c.approved),
    note('Ошибки ' + c.failed + ' · Отменено ' + c.cancelled + ' · Отложено ' + c.deferred
      + ' · Прервано ' + c.interrupted + ' · Повторы ' + c.retried + ' · Время ' + fmtDuration(batch.elapsed_s)),
    batch.phase === 'expired' && c.deferred ? note('Окно закончилось. Отложенные задачи ждут явного возобновления.') : null,
    c.scheduled ? note('Ожидает начала сохранённого окна.') : null,
    ...(batch.closed_windows || []).map(previous => note('При завершении окна ' + previous.revision
      + ' отложено задач: ' + previous.deferred)),
    c.deferred || c.queued || c.running || c.scheduled ? el('div', {class: 'actions'},
      c.deferred ? action('Возобновить серию', () => {
        const window = readWindow();
        if (window !== undefined) void seriesAction('/resume', {revision: batch.revision, window});
      }) : null,
      action('Отменить серию', async () => {
        if (await confirmAction('Отмена серии', 'Отменить активную и ожидающие задачи этой серии?')) {
          await seriesAction('/cancel');
        }
      })) : null,
  ] : [note('Готово ' + batchTasks.filter(hasVideo).length + ' из ' + batch.ids.length)];
  return card('Пакет ' + short(batch.id), choices, note('Идентификатор пакета: ' + batch.id), windowLabel, summary,
    c ? el('div', {class: 'actions'}, action('Скачать решения приёмки (CSV)', downloadDecisions)) : null,
    batchError ? el('p', {class: 'hint', role: 'alert', text: batchError}) : null,
    el('div', {class: 'v3-batch-rows'}, batchTasks.map(batchTaskCard)));
}

function renderBatch() {
  if (!ui.body) return;
  if (!jobRows.length) jobRows = [makeJobRow()];
  updateSubmit();
  const form = el('form', {class: 'card form-card', 'aria-labelledby': 'video-batch-title', onsubmit: submitBatch},
    el('h2', {class: 'card-title', id: 'video-batch-title', text: 'Пакет заданий'}),
    note('От одного до ' + maxBatch + ' заданий. Каждое задание проходит штатную очередь отдельно: '
      + 'у пакета свой идентификатор, у каждого ролика — своя задача, свой статус и своя отмена.'),
    windowControls(),
    el('div', {class: 'v3-batch-rows'}, jobRows.map(jobCard)),
    el('div', {class: 'actions'},
      el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Добавить задание',
        disabled: jobRows.length >= maxBatch || batchSubmitting,
        onclick: () => { jobRows.push(makeJobRow()); renderBatch(); }}),
      ui.batchSubmit),
    ui.batchReason);
  ui.batchLive = el('div', {class: 'v3-video-side'}, batchResults());
  ui.body.replaceChildren(el('div', {class: 'v3-video'}, form, ui.batchLive));
}

/* ---------- Экран «Галерея» ---------- */

function galleryTile(item) {
  const file = item.result?.artifacts?.video;
  return el('button', {type: 'button', class: 'tile', 'aria-pressed': String(item.id === selected),
    'aria-label': 'Ролик ' + short(item.id), onclick: () => {
      selectTask(item.id);
      void openVideo(item);
      void refreshTask(item.id);
      renderGallery();
    }},
  el('div', {class: 'tile-frame'}, el('span', {class: 'hint', text: file?.name || 'video.mp4'})),
  el('span', {class: 'tile-caption', text: short(item.id) + ' · ' + (item.created ? fmtDateTime(item.created) : '')}));
}

function renderGallery() {
  if (!ui.body) return;
  const current = gallery.find(item => item.id === selected) || null;
  const body = galleryError
    ? card('Галерея роликов', el('p', {class: 'hint', role: 'alert', text: galleryError}),
      el('div', {class: 'actions'}, el('button', {type: 'button', class: 'btn btn-outline btn-small',
        text: 'Повторить загрузку', onclick: loadGallery})))
    : !state.projectId ? card('Галерея роликов', note('Выберите проект: ролики принадлежат проекту.'))
      : galleryLoading && !gallery.length ? card('Галерея роликов', note('Загрузка…'))
        : !gallery.length ? card('Галерея роликов', el('p', {class: 'empty',
          text: 'Готовых роликов в проекте пока нет.'}))
          : card('Галерея роликов · ' + gallery.length, el('div', {class: 'gallery'}, gallery.map(galleryTile)),
            current ? el('div', {class: 'actions'},
              el('button', {type: 'button', class: 'btn btn-outline btn-small', disabled: !hasVideo(current),
                onclick: () => download(current)}, icon('download'), 'Скачать ролик'),
              el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Скачать манифест',
                disabled: !current.result?.artifacts?.manifest?.download_url,
                onclick: () => download(current, 'manifest')})) : null);
  ui.body.replaceChildren(el('div', {class: 'v3-video'}, body,
    el('div', {class: 'v3-video-side'}, card('Предпросмотр', previewFrame(current)))));
  publishContext();
}

/* ---------- Точки входа для рабочего пространства ---------- */

function render() {
  if (!ui.body) return;
  if (tab === 'Генерация видео') renderStudio();
  else if (tab === 'Пакетное производство') renderBatch();
  else if (tab === 'Галерея') renderGallery();
}

let selectTab = null;
function select(name) { if (selectTab) selectTab(name); }

/** Нарисовать вкладку Video Studio в рабочей области. */
export function renderVideoTab(title, body, reason, onSelectTab) {
  ui.body = body;
  tab = title;
  selectTab = onSelectTab;
  if (!ui.form) {
    buildForm();
    ui.batchSubmit = el('button', {type: 'submit', class: 'btn btn-primary', text: 'Запустить пакет'});
    ui.batchReason = el('div', {class: 'v3-video-reason', role: 'status', 'aria-live': 'polite'});
  }
  if (!caps && !capsLoading && !capsError && state.connected
      && ["Генерация видео", "Пакетное производство", "Галерея"].includes(title)) {
    void loadCapabilities();
  }
  if (title === "Генерация видео" || title === "Пакетное производство") {
    restore();
    render();
    publishContext();
    return;
  }
  if (title === 'Галерея') {
    if (!galleryLoading && state.connected) void loadGallery();
    restore();
    renderGallery();
    return;
  }
  body.replaceChildren(card(title, note(reason || 'Раздел недоступен.')));
}

let restored = null;
function restore() {
  if (restored === (state.projectId || 'none')) return;
  restored = state.projectId || 'none';
  const storedTask = recall('task');
  if (storedTask && storedTask !== selected) { selectTask(storedTask); void refreshTask(storedTask); watch(storedTask); }
  const storedBatch = recall('batch'), storedIds = (recall('batch-ids') || '').split(',').filter(Boolean);
  if (storedBatch && batch?.id !== storedBatch) {
    batch = {id: storedBatch, ids: storedIds};
    batchTasks = storedIds.map(id => ({id, status: 'queued', request: ''}));
    void refreshBatch();
  }
  void loadSeries();
}

/** Смена проекта: ничего из прежнего проекта не показываем и не ждём. */
export function resetVideoProject() {
  projectVersion++;
  capsVersion++; galleryVersion++; taskVersion++; batchVersion++;
  stopWatchers();
  caps = null; capsError = ''; capsLoading = false;
  gallery = []; galleryError = ''; galleryLoading = false;
  task = null; taskError = ''; selected = null;
  batch = null; batchTasks = []; batchError = '';
  seriesList = []; seriesKey = null;
  if (ui.start) { ui.start.value = ''; ui.cutoff.value = ''; }
  for (const row of jobRows) row.fields.reference.clear();
  jobRows = [makeJobRow()];
  if (ui.form) {
    for (const field of [ui.prompt, ui.text, ui.negative, ui.seed]) field.value = '';
    ui.reference.clear();
  }
  signatures.clear();
  taskVersions.clear();
  restored = null;
  resetPreview();
  publishContext();
}

/** Уйти из Video Studio: подписки и опрос не остаются в фоне. */
export function leaveVideo() { stopWatchers(); }

export const VIDEO_CHECKS = CHECKS;
export const VIDEO_STAGES = STAGES;
