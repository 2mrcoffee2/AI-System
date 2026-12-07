// Раздел «3D»: форма сцены, просмотр STL через локальный Three.js и проверки геометрии.
import {fitDistance, pixelScale, verticalPan, zoomDistance} from "./scene-camera.js";
import {
  ACTIVE, FAILED, api, apiBlob, currentProject, el, emit, fmtDateTime, icon, on, postJson, projectQuery,
  recordDraft, refreshQueue, showError, state, statusLabel, toast, watchEvents,
} from './panel.js';
import {showQueued} from './activity.js';
import {fixBlock, openSystem, refreshSystem} from './system.js';
import {readReference, referenceZone} from './image.js';
import {mountSceneSource} from './scene-source.js';
import {mountSceneTemplates} from './scene-templates.js';

const STAGES = {model: 'Модель пишет сцену', specify: 'Проверка спецификации объекта', render: 'Рендер', reframe: 'Объект неразличим на превью · контрольный рендер STL', geometry: 'Проверка геометрии', review: 'Проверка сцены', vision: 'Визуальная проверка',
  describe_photo: 'Описание фото', prepare_result: 'Подготовка результата', blender_verify: 'Проверка сценария в Blender',
  neural_waiting_gpu: "Ожидание GPU", neural_inference: "Нейро-генерация", neural_finish: "Доводка модели",
  neural_fidelity: "Сравнение с референсом", neural_done: "Модель подготовлена",
  openscad_verify: 'Компиляция OpenSCAD', switch_model: 'Переключение модели', save_result: 'Запись в папку Windows'};
const ui = {};
let caps = null, task = null, controller = null, poll = null, viewer = null, three = null, modelFor = null;
let geometryInfo = null, stlBlob = null, selected = null;
let selectionVersion = 0;
let submitting = false;
let editParent = null;
let revisionOf = null, studioMode = null, candidateItems = [];
const viewOptions = {wire:false, grid:true, spin:false, background:'studio'};

export function mount(form, work) {
  ui.form = el('div', {class:'scene-editor'});
  form.append(ui.form);
  ui.viewerCard = el('section', {class: 'scene-viewport', 'aria-label': 'Просмотр модели'});
  ui.candidates = el("section", {class:"card scene-candidates", hidden:true, "aria-label":"Галерея вариантов"});
  ui.checksCard = el('section', {class: 'card', 'aria-labelledby': 'checks-title'});
  ui.source = el('section', {class:'card scene-source'});
  ui.sourceCard = mountSceneSource(ui.source, saveBlob);
  ui.view = el('details', {class:'v3-inspector-section', open:true});
  ui.export = el('details', {class:'v3-inspector-section'});
  work.append(ui.viewerCard, ui.candidates, ui.source);
  document.getElementById('scene-checks').append(ui.checksCard);
  buildForm();
  ui.templates = mountSceneTemplates(ui.form, id => {
    toast('Задача шаблона поставлена в очередь');
    showQueued(id);
    refreshQueue();
    selectTask(id);
  }, selectTask, syncTemplate);
  ui.backend.addEventListener('change', renderFormState);
  renderViewer();
  on('section', name => { if (name === 'scene') { loadCaps(); latest(); } else stop(); });
  on('project', () => { if (state.section === 'scene') renderFormState(); });
  on('connected', () => { if (state.section === 'scene') loadCaps(); });
  on('open-task', detail => { if (detail.kind === 'scene') selectTask(detail.id); });
  document.addEventListener('agentos-system', () => { if (state.section === 'scene') renderFormState(); });
}

export function inspector() { return [ui.view, ui.export]; }

export function focusPrompt() { ui.prompt.focus(); }

export function draftSelection() { return {taskId: selected}; }
export function resetDraft() {
  stop(); task = selected = revisionOf = null; candidateItems = [];
  ui.reference.clear(); clearModel(); renderViewer();
}
export function restoreDraft(value) {
  selected = value.taskId || null;
  if (state.section === 'scene') latest();
}

export function draftField(field) {
  if (field === ui.backend) field.dispatchEvent(new Event('change', {bubbles:true}));
}

/* ---------- Форма ---------- */

function buildForm() {
  ui.prompt = el('textarea', {id: 'scene-prompt', maxlength: '4000', placeholder: 'Кронштейн для полки, два отверстия под винт M4'});
  ui.backend = el('select', {id: 'scene-backend'}, ...Object.entries({
    openscad: 'OpenSCAD', blender: 'Blender', auto: 'Авто', character: 'Blender · Персонаж · Конструктор (по слотам)',
    'character-legacy': 'Blender · Персонаж · Старый шаблон', prop: 'Blender · Игровой объект · Конструктор',
    'prop-legacy': 'Blender · Игровой объект · Старый шаблон',
  }).map(([value, text]) => el('option', {value, text})));
  ui.style = el("select", {id:"scene-asset-style"}, el("option", {value:"low", text:"Low-poly"}),
    el("option", {value:"mid", text:"Mid-poly"}));
  ui.variants = el("select", {id:"scene-variants"}, ...[1,2,3,4].map(value => el("option", {value, text:value})));
  ui.bodyBase = el("select", {id:"scene-body-base"}, el("option", {value:"own", text:"Собственная"}),
    el("option", {value:"makehuman", text:"CC0 MakeHuman (A-поза)", disabled:true}));
  ui.bodyField = el("label", {class:"field", for:"scene-body-base"}, el("span", {text:"Основа тела"}), ui.bodyBase);
  ui.bodyBase.onchange = () => { ui.bodyBase.dataset.selected = "1"; };
  ui.gameOptions = el("div", {class:"grid-2 scene-game-options", hidden:true},
    ui.bodyField,
    el("label", {class:"field", for:"scene-asset-style"}, el("span", {text:"Стиль"}), ui.style),
    el("label", {class:"field", for:"scene-variants"}, el("span", {text:"Количество вариантов"}), ui.variants));
  ui.propPreset = el("select", {id:"scene-prop-preset"}, ...["Godot", "Unity", "Unreal"].map(text =>
    el("option", {value:text.toLowerCase(), text})));
  ui.propPresetField = el("label", {class:"field", for:"scene-prop-preset"},
    el("span", {text:"Пресет FBX"}), ui.propPreset);
  ui.dims = el('input', {id: 'scene-dims', placeholder: '60 40 20', inputmode: 'decimal', autocomplete: 'off'});
  ui.features = el('textarea', {id: 'scene-features', class: 'short', placeholder: 'по одному на строку'});
  ui.reference = referenceZone('scene', 'Перетащите фото-референс сюда (PNG/JPEG)');
  ui.reference.node.querySelector('.dropzone').setAttribute('aria-label', 'Прикрепить фото');
  ui.form.addEventListener('agentos-accept-photo', event => ui.reference.take(event.detail));
  ui.holeCount = el('input', {id: 'scene-hole-count', type: 'number', min: '0', max: '200'});
  ui.holeDiameter = el('input', {id: 'scene-hole-diameter', type: 'number', min: '0.01', max: '100000', step: 'any'});
  ui.holeTolerance = el('input', {id: 'scene-hole-tolerance', type: 'number', min: '0', max: '1000', step: 'any'});
  ui.submit = el('button', {type: 'submit', class: 'btn btn-primary', text: 'Создать модель'});
  ui.copyPrompt = el('button', {type:'button', class:'btn btn-outline btn-small', text:'Изменить описание', disabled:true,
    onclick:() => {
      if (!task) return;
      if (task.scene_status?.character_engine === "kit") {
        revisionOf = editParent = task.id; ui.backend.value = "character";
        ui.backend.dispatchEvent(new Event("change", {bubbles:true}));
        ui.prompt.value = ""; renderViewer();
      } else { ui.prompt.value = task.request; }
      recordDraft("scene"); focusPrompt();
    }});
  ui.revise = el('button', {type:'button', class:'btn btn-outline btn-small', text:'Новая версия', disabled:true,
    onclick:() => {
      editParent = null;
      revisionOf = revisionOf === task?.id ? null : task?.id;
      if (revisionOf) {
        ui.prompt.value = task.request;
        const mode = task.scene_status?.route?.mode;
        const info = task.scene_status || {};
        ui.backend.value = mode === "character" && info.character_engine !== "kit" ? "character-legacy"
          : mode === "prop" && info.prop_engine === "legacy" ? "prop-legacy"
          : mode || task.media_result?.backend || "blender";
        if (info.asset_style) ui.style.value = info.asset_style;
        if (info.body_base) { ui.bodyBase.value = info.body_base; ui.bodyBase.dataset.selected = "1"; }
        ui.backend.dispatchEvent(new Event("change", {bubbles:true}));
        focusPrompt();
      }
      renderViewer();
    }});
  ui.notReady = el('div', {class: 'form-card'});
  ui.fields = el('section', {class: 'card scene-form-card', id:'options-scene'},
    el('h2', {class:'card-title', id:'scene-form-title', text:'Параметры модели'}),
    el('label', {class: 'field', for: 'scene-prompt'}, el('span', {text: 'Описание объекта'}), ui.prompt),
    el('div', {class: 'grid-2'},
      el('label', {class: 'field', for: 'scene-dims'}, el('span', {text: 'Габариты, мм'}), ui.dims),
      el('label', {class: 'field', for: 'scene-hole-count'}, el('span', {text: 'Число отверстий'}), ui.holeCount),
      el('label', {class: 'field', for: 'scene-hole-diameter'}, el('span', {text: 'Диаметр отверстий, мм'}), ui.holeDiameter),
      el('label', {class: 'field', for: 'scene-hole-tolerance'}, el('span', {text: 'Допуск диаметра, мм'}), ui.holeTolerance)),
    el('details', {class: 'more'}, el('summary', {text: 'Референс и обязательные признаки'}),
      ui.reference.node, el('label', {class: 'field', for: 'scene-features'}, el('span', {text: 'Обязательные признаки'}), ui.features)),
    el('div', {class: 'submit-row'}, ui.submit, ui.copyPrompt, ui.revise));
  ui.modelName = el('output', {class:'scene-model-name'});
  ui.createForm = el('form', {class: 'scene-form', 'aria-labelledby': 'scene-form-title', onsubmit: submit},
    ui.fields, el('section', {class:'card scene-form-card'}, el('h2', {class:'card-title', text:'Движок и модель'}),
      el('label', {class:'field', for:'scene-backend'}, el('span', {text:'Геометрический движок'}), ui.backend),
      el('div', {class:'field'}, el('span', {text:'Локальная модель'}), ui.modelName), ui.gameOptions, ui.propPresetField, ui.notReady));
  ui.form.append(ui.createForm);
  ui.prompt.addEventListener('keydown', event => {
    if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
      event.preventDefault();
      if (!ui.submit.disabled) ui.prompt.form.requestSubmit(ui.submit);
    }
  });
}

async function loadCaps() {
  if (!state.connected) return;
  void ui.templates.load();
  try { caps = await api('/scene/capabilities'); }
  catch (error) { caps = {error: error.message}; }
  await refreshSystem();
  renderFormState();
  renderChecks();
}

const GAME_ENGINES = ["character", "character-legacy", "prop", "prop-legacy"];

export function setStudioMode(mode, chooseDefault = true) {
  studioMode = mode;
  if (chooseDefault && mode === "game" && !GAME_ENGINES.includes(ui.backend.value)) ui.backend.value = "character";
  if (chooseDefault && mode === "ordinary" && GAME_ENGINES.includes(ui.backend.value)) ui.backend.value = "auto";
  if (chooseDefault && mode === "parametric") ui.backend.value = "openscad";
  renderFormState();
}

function renderFormState() {
  const selectedEngine = ui.backend.value;
  ui.bodyField.hidden = selectedEngine !== "character";
  ui.bodyBase.options[1].disabled = !caps?.cc0_body;
  if (!ui.bodyBase.dataset.selected && caps) ui.bodyBase.value = caps.default_body || "own";
  ui.propPresetField.hidden = !["prop", "auto"].includes(selectedEngine);
  ui.createForm.hidden = studioMode === "parametric";
  const assetMode = GAME_ENGINES.includes(selectedEngine);
  ui.gameOptions.hidden = !assetMode;
  const assetReady = caps?.asset_image && caps?.asset_model;
  const ready = caps && !caps.error && (['character', 'prop'].includes(selectedEngine) ? caps.asset_image : caps.image_available && (
    assetMode ? assetReady : selectedEngine === 'blender' ? caps.coder && caps.critic : selectedEngine === 'auto'
      ? caps.coder || caps.asset_image : caps.coder));
  const blender = ui.backend.querySelector('[value="blender"]');
  blender.disabled = !caps?.critic;
  blender.textContent = blender.disabled ? 'Blender (требуется heavy)' : 'Blender';
  ui.modelName.textContent = (assetMode ? state.preferences?.roles?.fast?.model : null)
    || state.preferences?.roles?.coder?.model || 'Нет данных';
  ui.submit.disabled = !ready || submitting;
  ui.notReady.hidden = Boolean(ready);
  ui.reference.setEnabled(Boolean(caps?.vision), 'Фото недоступно: нужна vision-модель (см. «Система»)');
  syncTemplate();
  if (ready) return;
  const reasons = !caps ? [el('p', {class: 'empty', text: 'Проверка Docker и моделей…'})]
    : caps.error ? [el('p', {class: 'empty', text: '3D недоступно: ' + caps.error})]
      : [el("p", {text: selectedEngine === "character" ? "Для конструктора нужен Docker-образ agentos-sandbox:3d-assets."
        : !caps.image_available ? "Не собран Docker-образ agentos-sandbox:3d."
        : assetMode ? 'Для GLB требуется Docker-образ agentos-sandbox:3d-assets и локальная модель fast или coder.'
        : 'Для генерации нужна роль Ollama coder, для проверки Blender — heavy.'}),
        ...fixBlock(caps.image_available ? ['ollama'] : ['image_3d', 'docker'])];
  ui.notReady.replaceChildren(...reasons, el('div', {class: 'actions'},
    el('button', {type: 'button', class: 'btn btn-outline', text: 'Проверить снова', onclick: loadCaps}),
    el('button', {type: 'button', class: 'btn btn-outline', text: 'Открыть «Система»', onclick: () => openSystem('image_3d')})));
}

async function submit(event) {
  event.preventDefault();
  if (!state.connected || ui.submit.disabled) return;
  const prompt = ui.prompt.value.trim();
  if (!prompt) { ui.prompt.focus(); toast('Опишите объект', 'error'); return; }
  const text = ui.dims.value.trim().replace(/[x×,;]/gi, ' ');
  const sizes = text ? text.split(/\s+/).map(Number) : null;
  if (sizes && (sizes.length !== 3 || sizes.some(value => !Number.isFinite(value) || value <= 0))) {
    toast('Габариты: три положительных числа в мм через пробел', 'error'); ui.dims.focus(); return;
  }
  submitting = ui.submit.disabled = true;
  const project = state.projectId;
  try {
    const mode = ui.backend.value, features = ui.features.value.split('\n').map(line => line.trim()).filter(Boolean);
    const asset = GAME_ENGINES.includes(mode) ? mode.split("-")[0] : null;
    const backend = asset ? 'blender' : mode;
    const number = input => input.value === '' ? null : Number(input.value);
    const holes = {hole_count: number(ui.holeCount), hole_diameter_mm: number(ui.holeDiameter),
      hole_tolerance_mm: number(ui.holeTolerance)};
    const reference = await readReference(ui.reference);
    if (project !== state.projectId) return;
    const created = await postJson('/scene/tasks', {prompt, backend, asset,
      character_engine: mode === 'character-legacy' ? 'legacy' : null,
      body_base: mode === 'character' ? ui.bodyBase.value : null,
      prop_engine: mode === "prop-legacy" ? "legacy" : null,
      general: studioMode === "ordinary", asset_style: asset ? ui.style.value : null,
      variants: asset ? Number(ui.variants.value) : 1, prop_preset: ui.propPreset.value, revision_of:revisionOf, edit_character:Boolean(revisionOf && revisionOf === editParent), dimensions_mm: sizes, features,
      project_id: project, ...holes, ...reference});
    if (project === state.projectId) ui.reference.clear();
    revisionOf = editParent = null;
    toast('3D-задача поставлена в очередь');
    showQueued(created.id);
    refreshQueue();
    if (project === state.projectId) selectTask(created.id);
  } catch (error) { showError(error); }
  finally { submitting = false; renderFormState(); }
}

/* ---------- Выбор задачи ---------- */

function stop() { selectionVersion++; controller?.abort(); controller = null; clearInterval(poll); }

async function latest() {
  stop(); task = null; candidateItems = []; clearModel(); renderViewer();
  if (!state.connected) return;
  const project = state.projectId, version = selectionVersion;
  try {
    const tasks = await api('/tasks?' + projectQuery(new URLSearchParams({kind: 'scene', limit: '10'})));
    if (project !== state.projectId || version !== selectionVersion) return;
    const pick = tasks.find(item => item.id === selected) || tasks.find(item => ACTIVE.includes(item.status)) || tasks[0];
    if (pick) selectTask(pick.id);
  } catch (error) { if (version === selectionVersion) showError(error); }
}

async function selectTask(id) {
  if (revisionOf !== id) revisionOf = null;
  stop(); task = null; candidateItems = []; clearModel(); renderViewer();
  selected = id;
  recordDraft('scene');
  const active = new AbortController();
  controller = active;
  const refresh = async () => {
    try {
      const detail = await api('/tasks/' + encodeURIComponent(id), {signal: active.signal});
      if (controller !== active || (detail.project_id || null) !== state.projectId || detail.archived) return;
      const changed = !task || task.id !== detail.id || task.status !== detail.status;
      task = detail;
      renderViewer(changed);
      await loadCandidates(detail, active);
    } catch (error) { if (controller === active) showError(error); }
  };
  await refresh();
  if (controller !== active) return;
  poll = setInterval(() => { if (task && (ACTIVE.includes(task.status) || candidateItems.some(item => ACTIVE.includes(item.status))) && !document.hidden) refresh(); }, 3000);
  watchEvents(id, active.signal, () => refresh());
}

async function loadCandidates(detail, active) {
  const batch = detail.scene_status?.candidate;
  if (!batch || batch.total < 2 || !detail.project_id) return;
  try {
    const query = new URLSearchParams({project_id: detail.project_id});
    const rows = await api("/scene/variants/" + encodeURIComponent(batch.group) + "?" + query, {signal:active.signal});
    if (controller !== active || task?.id !== detail.id) return;
    candidateItems = rows.filter(row => !row.archived);
    ui.candidates.hidden = candidateItems.length < 2;
    const completed = batch.neural && !candidateItems.some(row => ACTIVE.includes(row.status));
    const top = completed ? candidateItems.filter(row => row.ranking).slice(0, 3) : [];
    const display = top.length ? top : candidateItems;
    ui.candidates.replaceChildren(el("h2", {class:"card-title", text:top.length ? "Лучшие кандидаты" : "Варианты модели"}),
      el("div", {class:"actions"}, display.map(row => el("button", {type:"button", class:"btn btn-outline",
        text:"Вариант " + row.index + " · " + statusLabel(row.status) + (row.best ? " · Лучший по проверкам" : "") + (row.ranking ? " · " + row.ranking.total : ""), "aria-pressed":String(row.id === detail.id),
        onclick:() => selectTask(row.id)}))));
  } catch (error) {
    if (controller === active) showError(error);
  }
}

/* ---------- Просмотр ---------- */

function placeholder(text, busy = false) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 120 100'); svg.setAttribute('width', '140'); svg.setAttribute('aria-hidden', 'true');
  for (const d of ['M60 10 L105 32 L105 72 L60 94 L15 72 L15 32 Z', 'M15 32 L60 54 L105 32', 'M60 54 L60 94', 'M37 21 L82 43 M82 21 L37 43']) {
    const path = document.createElementNS(ns, 'path');
    path.setAttribute('d', d); path.setAttribute('fill', 'none'); path.setAttribute('stroke', 'currentColor');
    path.setAttribute('stroke-width', '1.2'); path.setAttribute('stroke-dasharray', d.startsWith('M37') ? '3 3' : '');
    svg.append(path);
  }
  return el('div', {class: 'placeholder'}, svg, el('span', {text}),
    busy ? el('div', {class: 'progress', 'aria-hidden': 'true'}, el('span')) : null);
}

function clearModel() {
  if (viewer) { viewer.dispose(); viewer = null; }
  geometryInfo = null; stlBlob = null; modelFor = null; ui.area = null;
}

function syncTemplate() {
  ui.templates?.sync(task, ui.backend.value, Boolean(caps?.image_available));
  ui.sourceCard(task, controller?.signal, ui.templates?.canRebuild() ? ui.templates.rebuild : null);
}

function renderViewer(reloadModel = false) {
  if (!task?.scene_status?.candidate || !candidateItems.length) ui.candidates.hidden = true;
  const result = task?.media_result;
  ui.copyPrompt.disabled = !task;
  ui.revise.disabled = task?.status !== 'done' || !task?.project_id || Boolean(task?.media_result?.template);
  ui.revise.textContent = revisionOf ? 'Отменить новую версию' : 'Новая версия';
  ui.submit.textContent = revisionOf ? 'Создать новую версию' : 'Создать модель';
  const files = result?.files || [];
  const hasStl = task && ['done', 'failed'].includes(task.status) && files.includes('model.stl');
  const hasGlb = task?.status === 'done' && files.includes('model.glb');
  const has3mf = files.includes("model.3mf");
  const meshName = hasGlb ? 'model.glb' : 'model.stl';
  const hasMesh = hasGlb || hasStl;
  if (reloadModel) clearModel();
  if (!ui.area) ui.area = el('div', {class: 'viewer', role: 'img', 'aria-label': 'Просмотр 3D-модели'});
  const area = ui.area;
  if (!task) area.replaceChildren(placeholder(state.connected ? 'Модель ещё не создана' : 'Нет подключения'));
  else if (ACTIVE.includes(task.status)) {
    const stage = task.current_action?.stage;
    area.replaceChildren(placeholder(task.status === 'queued' ? 'В очереди'
      : (STAGES[stage] || 'Выполняется') + (task.current_action?.attempt ? ' · попытка ' + task.current_action.attempt : ''), true));
  } else if (modelFor !== task.id) {
    modelFor = task.id;
    if (hasMesh) {
      area.replaceChildren(placeholder('Загрузка модели…', true));
      loadModel(task.id, area, meshName);
    } else if (files.includes('preview.png')) showPreview(task.id, area);
    else area.replaceChildren(placeholder(FAILED.includes(task.status) ? 'Модель не создана: ' + statusLabel(task.status) : 'Модель ещё не создана'));
  }
  const canSave = Boolean(currentProject()) && task?.project_id === state.projectId
    && ['done', 'geometry_only'].includes(task?.media_result?.status);
  const expandExport = () => {
    ui.export.open = true;
    emit('show-scene-inspector');
    ui.export.querySelector('summary').focus();
  };
  const toolbar = el('div', {class:'scene-view-tools', 'aria-label':'Управление камерой'},
    viewToggle('spin', 'Автовращение', 'rotate'),
    viewToggle('wire', 'Каркасный режим', 'layers'),
    el('button', {type:'button', class:'btn btn-outline icon-btn', 'aria-label':'Вписать в кадр', title:'Вписать в кадр',
      disabled:!viewer, onclick:() => viewer?.fit(), text:"Вписать"}),
    el("button", {type:"button", class:"btn btn-outline btn-small", disabled:!viewer, text:"Сброс", onclick:() => viewer?.reset()}),
    ...[["Спереди",0,0],["Сбоку",Math.PI/2,0],["Сзади",Math.PI,0],["Сверху",0,Math.PI/2-.001]].map(
      ([text,yaw,pitch]) => el("button", {type:"button", class:"btn btn-outline btn-small", disabled:!viewer, text, onclick:() => viewer?.view(yaw,pitch)})),
    viewToggle('grid', 'Оси и сетка', 'grid'),
    ...(viewer?.animate ? [el('select', {'aria-label':'Клип анимации', onchange:event => viewer.selectClip(event.target.value)},
      ...viewer.clipNames.map(name => el('option', {value:name, text:name}))),
      el('button', {type:'button', class:'btn btn-outline btn-small', text:'Анимация',
      onclick:() => viewer.animate()})] : []),
    el('button', {type:'button', class:'btn btn-outline icon-btn scene-export-shortcut', 'aria-label':'Открыть экспорт',
      title:'Открыть экспорт', onclick:expandExport}, icon('download', 13)));
  ui.viewerCard.dataset.background = viewOptions.background;
  ui.viewerCard.replaceChildren(area, toolbar,
    el('span', {class:'scene-view-badge mono', role:'status', text:task
      ? statusLabel(task.ui_status || task.status) + ' · ' + fmtDateTime(task.created) : 'Просмотр модели'}),
    ...(hasMesh ? [el('div', {class:'scene-view-info mono'},
      el('span', {text:meshName + (geometryInfo ? ' · ' + geometryInfo.triangles.toLocaleString('ru-RU') + ' треугольников' : '')}),
      el('span', {text:'ЛКМ — вращение · Ctrl + ЛКМ — высота · ПКМ или Shift + ЛКМ — панорама · колесо — зум к цели'}))] : []),
    el('span', {class:'scene-view-axes mono', hidden:!viewer || !viewOptions.grid, 'aria-hidden':'true', text:'X · Y · Z'}));
  syncTemplate();
  ui.view.replaceChildren(el('summary', {text:'Просмотр'}), viewSettings());
  ui.export.replaceChildren(el('summary', {text:'Экспорт'}), el('div', {class:'v3-inspector-body'},
    el('div', {class:'scene-format-list'}, ['STL','PNG','3MF','STEP','OBJ','GLB','FBX'].map(format =>
      el("span", {class:"scene-format", dataset:{supported:String(format === "GLB" ? hasGlb
        : format === "FBX" ? files.includes("model.fbx") : format === "3MF" ? has3mf : ["STL", "PNG"].includes(format))}, text:format}))),
    el('div', {class: 'actions'},
    ...(result?.commercial_ok === false ? [el("p", {class:"hint", text:"Только личное использование. " + (result.license_reasons || []).join(" ")})] : []),
    ...["model.glb", "model.fbx", "model.stl", "model.3mf"].filter(name => files.includes(name)).map(name =>
      el("button", {type:"button", class:"btn btn-outline", text:"Для продажи · " + name.split(".").at(-1).toUpperCase(),
        onclick:() => download(name, "sale")})),
    el('button', {type: 'button', class: 'btn btn-outline', disabled: !hasStl,
      onclick: () => download('model.stl')}, icon('download'), 'Скачать STL'),
    ...(has3mf ? [el("button", {type:"button", class:"btn btn-outline", text:"Скачать 3MF",
      onclick:() => download("model.3mf")})] : []),
    ...(files.includes("print-report.json") ? [el("button", {type:"button", class:"btn btn-outline",
      text:"Отчёт печати", onclick:() => download("print-report.json")})] : []),
    ...(hasGlb ? [el('button', {type:'button', class:'btn btn-outline', text:'Скачать GLB',
      onclick:() => download('model.glb')}),
    ...(files.includes('model.fbx') ? [el('button', {type:'button', class:'btn btn-outline', text:'Скачать FBX',
      onclick:() => download('model.fbx')})] : []),
    ...["game.glb","game.fbx","lod1.glb","lod2.glb","lod1.fbx","lod2.fbx"].filter(name => files.includes(name)).map(name =>
      el("button", {type:"button", class:"btn btn-outline", text:name.toUpperCase(), onclick:() => download(name)})),
    ...[['front.png','Вид спереди'], ['side.png','Вид сбоку'], ['back.png','Вид сзади'], ['pose.png','Поза'], ['scene-reference.png','Референс']].filter(([name]) => files.includes(name))
      .map(([name, label]) => el('button', {type:'button', class:'btn btn-outline', text:label,
        onclick:() => openPreview(name, label)})),
    el('button', {type:'button', class:'btn btn-outline', text:'Скачать спецификацию', onclick:() => download('scene-report.json')})] : []),
    el('button', {type: 'button', class: 'btn btn-outline', text: 'Показать PNG', disabled: !files.includes('preview.png'),
      onclick: openPreview}),
    el('button', {type: 'button', class: 'btn btn-outline', text: 'Скачать PNG', disabled: !files.includes('preview.png'),
      onclick: () => download('preview.png')}),
    el('button', {type: 'button', class: 'btn btn-primary', text: task?.media_save?.error ? 'Повторить сохранение' : 'Сохранить в Windows', disabled: !canSave,
      onclick: saveToProject})),
    el('p', {class:'hint', text:'OpenSCAD экспортирует STL, игровой Blender — GLB и .blend, конструктор также FBX.'}),
    ...(task?.media_save?.error ? [el('p', {class:'hint', role:'alert', text:task.media_save.error})] : []),
    ...Object.values(task?.media_save?.paths || {}).map(path => el('p', {class:'hint mono', text:path}))));
  renderChecks();
}

function viewToggle(key, label, glyph) {
  return el('button', {type:'button', class:'btn btn-outline icon-btn', 'aria-label':label, title:label,
    'aria-pressed':String(viewOptions[key]), dataset:{viewOption:key}, disabled:!viewer,
    onclick:() => setViewOption(key, !viewOptions[key])}, icon(glyph, 13));
}

function setViewOption(key, value) {
  viewOptions[key] = value;
  if (viewer) {
    viewer.spinning = viewOptions.spin;
    viewer.display(viewOptions);
  }
  ui.viewerCard.dataset.background = viewOptions.background;
  ui.viewerCard.querySelector('.scene-view-axes').hidden = !viewer || !viewOptions.grid;
  for (const root of [ui.viewerCard, ui.view]) {
    for (const button of root.querySelectorAll('[data-view-option]')) {
      const option = button.dataset.viewOption;
      button.setAttribute('aria-pressed', String(option === 'solid' ? !viewOptions.wire : viewOptions[option]));
    }
  }
  for (const input of ui.view.querySelectorAll('input')) input.checked = viewOptions[input.name];
}

function viewSettings() {
  const material = task?.media_result?.files?.includes('model.glb');
  const mode = (key, text, wire) => el('button', {type:'button', class:'btn btn-outline btn-small', text,
    'aria-pressed':String(viewOptions.wire === wire), dataset:{viewOption:key}, disabled:!viewer,
    onclick:() => setViewOption('wire', wire)});
  const background = el('select', {id:'scene-background'}, [['studio','Студия'],['gradient','Градиент'],['black','Чёрный']]
    .map(([value,text]) => el('option', {value,text})));
  background.value = viewOptions.background;
  background.onchange = () => setViewOption('background', background.value);
  const toggle = (key, text) => el('label', {class:'scene-switch'},
    el('span', {text}), el('input', {type:'checkbox', name:key, checked:viewOptions[key], disabled:!viewer,
      onchange:event => setViewOption(key, event.target.checked)}));
  return el('div', {class:'v3-inspector-body'},
    el('div', {class:'field'}, el('span', {text:'Режим отображения'}),
      el('div', {class:'scene-display-mode'}, mode('solid',material ? 'Материал' : 'Твёрдый',false), mode('wire','Каркас',true),
        !material ? el('button', {type:'button', class:'btn btn-outline btn-small', disabled:true, text:'Материал',
          title:'STL не хранит материалы'}) : null)),
    el('label', {class:'field', for:background.id}, el('span', {text:'Фон'}), background),
    toggle('grid','Показывать сетку'), toggle('spin','Автовращение'),
    !material ? el('p', {class:'hint', text:'Формат STL не хранит материалы.'}) : null);
}

const sceneFile = (taskId, name) => '/media/' + encodeURIComponent(taskId) + '/' + name + '?' + projectQuery();

async function showPreview(taskId, area) {
  try {
    const url = URL.createObjectURL(await apiBlob(sceneFile(taskId, 'preview.png')));
    if (task?.id !== taskId) return URL.revokeObjectURL(url);
    const image = el('img', {alt: 'Предпросмотр сцены (PNG)', src: url});
    image.addEventListener('load', () => URL.revokeObjectURL(url), {once: true});
    area.replaceChildren(image);
  } catch (error) { area.replaceChildren(placeholder('Предпросмотр недоступен: ' + error.message)); }
}

async function loadModel(taskId, area, name) {
  try {
    const blob = await apiBlob(sceneFile(taskId, name));
    const data = await blob.arrayBuffer();
    if (task?.id !== taskId) return;
    try {
      three = three || await import('./vendor/three.module.min.js');
      let positions = null, gltf = null;
      if (name === 'model.glb') {
        const {GLTFLoader} = await import('./vendor/gltf-loader.js');
        const manager = new three.LoadingManager();
        manager.setURLModifier(url => {
          if (!/^(blob:|data:)/.test(url)) throw new Error('GLB должен содержать все ресурсы внутри файла.');
          return url;
        });
        const loader = new GLTFLoader(manager);
        // Встроенный PNG разрешён политикой img-src. Загружаем его как изображение.
        loader.register(parser => {
          parser.textureLoader = new three.TextureLoader(manager);
          return {name: "AgentOS_EmbeddedImages"};
        });
        gltf = await loader.parseAsync(data, "");
        const report = task?.media_result?.asset;
        geometryInfo = {triangles: report?.triangles || 0, size: report?.dimensions_m || [], openEdges:null};
      } else {
        positions = parseStl(data);
        geometryInfo = analyze(positions);
        stlBlob = blob;
      }
      if (task?.id !== taskId) return;
      viewer = createViewer(area, positions, gltf);
      viewer.spinning = viewOptions.spin;
    } catch (error) {
      area.replaceChildren(placeholder('Просмотр недоступен (WebGL или Three.js): ' + error.message));
    }
    renderViewer(false);
  } catch (error) {
    if (task?.id !== taskId) return;
    area.replaceChildren(placeholder('Не удалось открыть ' + name + ': ' + error.message));
    geometryInfo = null;
    renderChecks();
  }
}

/** Разобрать бинарный или ASCII STL в массив координат треугольников. */
export function parseStl(buffer) {
  const view = new DataView(buffer);
  if (buffer.byteLength >= 84) {
    const count = view.getUint32(80, true);
    if (84 + count * 50 === buffer.byteLength) {
      const out = new Float32Array(count * 9);
      for (let i = 0; i < count; i++) {
        const base = 84 + i * 50 + 12;
        for (let j = 0; j < 9; j++) out[i * 9 + j] = view.getFloat32(base + j * 4, true);
      }
      return out;
    }
  }
  const text = new TextDecoder().decode(buffer);
  const values = [];
  const pattern = /vertex\s+([-+\d.eE]+)\s+([-+\d.eE]+)\s+([-+\d.eE]+)/g;
  let match;
  while ((match = pattern.exec(text))) values.push(Number(match[1]), Number(match[2]), Number(match[3]));
  if (!values.length || values.length % 9) throw new Error('файл не похож на STL');
  return new Float32Array(values);
}

/** Габариты, число треугольников и замкнутость по рёбрам (каждое ребро у двух граней). */
export function analyze(positions) {
  const triangles = positions.length / 9;
  const min = [Infinity, Infinity, Infinity], max = [-Infinity, -Infinity, -Infinity];
  for (let i = 0; i < positions.length; i += 3) {
    for (let axis = 0; axis < 3; axis++) {
      min[axis] = Math.min(min[axis], positions[i + axis]);
      max[axis] = Math.max(max[axis], positions[i + axis]);
    }
  }
  let openEdges = null;
  if (triangles <= 300000) {
    const key = i => positions[i].toFixed(4) + ',' + positions[i + 1].toFixed(4) + ',' + positions[i + 2].toFixed(4);
    const edges = new Map();
    for (let t = 0; t < triangles; t++) {
      const v = [key(t * 9), key(t * 9 + 3), key(t * 9 + 6)];
      for (const [a, b] of [[v[0], v[1]], [v[1], v[2]], [v[2], v[0]]]) {
        const edge = a < b ? a + '|' + b : b + '|' + a;
        edges.set(edge, (edges.get(edge) || 0) + 1);
      }
    }
    openEdges = 0;
    for (const count of edges.values()) if (count !== 2) openEdges++;
  }
  return {triangles, size: max.map((value, axis) => value - min[axis]), openEdges};
}

/** Начальный ракурс орбиты из согласованного макета: азимут и подъём камеры в радианах. */
const ORBIT_START = {yaw: 0.72, pitch: 0.42, distance: 2.66};
const PITCH_LIMIT = Math.PI / 2 - 0.05;
/** Предел вращения моделей с рёбрами: на больших сетках рёбра не строятся. */
const EDGE_TRIANGLE_LIMIT = 60000;

function createViewer(area, positions, gltf) {
  const T = three;
  const renderer = new T.WebGLRenderer({antialias: true, alpha: true});
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  const scene = new T.Scene();
  const camera = new T.PerspectiveCamera(40, 1, 0.1, 100000);
  const group = new T.Group();
  let geometry = null;
  const materials = new Set();
  let edges = null;
  if (gltf) {
    group.add(gltf.scene);
    gltf.scene.traverse(object => {
      if (object.isMesh) [].concat(object.material).forEach(material => materials.add(material));
    });
    const world = new T.Box3().setFromObject(group, true);
    group.position.sub(world.getCenter(new T.Vector3()));
  } else {
    geometry = new T.BufferGeometry();
    geometry.setAttribute('position', new T.BufferAttribute(positions, 3));
    geometry.computeVertexNormals();
    geometry.center();
    const material = new T.MeshStandardMaterial({color:0x17535a, roughness:0.62, metalness:0.04, side:T.DoubleSide});
    materials.add(material);
    group.add(new T.Mesh(geometry, material));
    // STL использует Z вверх. GLB уже использует Y вверх.
    group.rotation.x = -Math.PI / 2;
    if (positions.length / 9 <= EDGE_TRIANGLE_LIMIT) {
      edges = new T.LineSegments(new T.EdgesGeometry(geometry, 18),
        new T.LineBasicMaterial({color:0x5fe3d0, transparent:true, opacity:0.5}));
      edges.visible = !viewOptions.wire;
      group.add(edges);
    }
  }
  for (const material of materials) material.wireframe = viewOptions.wire;
  scene.add(group);
  const box = new T.Box3().setFromObject(group);
  const radius = box.getBoundingSphere(new T.Sphere()).radius || 1;
  camera.near = radius * .015;
  camera.far = radius * 60;
  const span = Math.max(box.max.x - box.min.x, box.max.z - box.min.z) || radius * 2;
  const grid = new T.GridHelper(span * 2.6, 12, 0x2e3d45, 0x2e3d45);
  grid.material.transparent = true;
  grid.material.opacity = 0.55;
  grid.position.y = box.min.y - radius * 0.015;
  grid.visible = viewOptions.grid;
  scene.add(grid);
  scene.add(new T.HemisphereLight(0xdff2f0, 0x16222a, 1.25));
  const light = new T.DirectionalLight(0xffffff, 1.15);
  light.position.set(1.1, 2.2, 1.6);
  scene.add(light);
  const center = box.getCenter(new T.Vector3());
  const target = center.clone();
  const orbit = {...ORBIT_START, distance: radius * ORBIT_START.distance};
  const fitted = () => fitDistance(radius, camera.aspect, camera.fov);
  const fit = () => { target.copy(center); orbit.distance = fitted(); place(); render(); };
  /** Поставить камеру на орбиту вокруг цели: сетка и модель меняют ракурс вместе. */
  const place = () => {
    const horizontal = Math.cos(orbit.pitch) * orbit.distance;
    camera.position.set(target.x + Math.sin(orbit.yaw) * horizontal,
      target.y + Math.sin(orbit.pitch) * orbit.distance,
      target.z + Math.cos(orbit.yaw) * horizontal);
    camera.lookAt(target);
  };
  place();
  area.replaceChildren(renderer.domElement);
  const canvas = renderer.domElement;
  canvas.dataset.format = gltf ? 'glb' : 'stl';
  canvas.setAttribute('tabindex', '0');
  canvas.setAttribute('aria-label', 'Модель: перетаскивайте для вращения камеры, стрелки поворачивают, колесо меняет масштаб');
  const size = () => {
    const width = area.clientWidth || 600, height = area.clientHeight || 300;
    renderer.setSize(width, height, false);
    camera.aspect = width / height; camera.updateProjectionMatrix();
  };
  const mixer = gltf?.animations.length ? new T.AnimationMixer(gltf.scene) : null;
  let animation = mixer?.clipAction(gltf.animations[0]);
  const state3d = {spinning: false, playing: false, frame: 0, lastTime: 0};
  const round = value => value.toFixed(3);
  const render = () => {
    // Состояние для проверок: ракурс камеры меняется, собственный поворот модели — нет.
    canvas.dataset.camera = [orbit.yaw, orbit.pitch, orbit.distance].map(round).join(',');
    canvas.dataset.model = [group.rotation.x, group.rotation.y, group.rotation.z].map(round).join(',');
    if (mixer) {
      canvas.dataset.animationTime = round(mixer.time);
      canvas.dataset.clip = animation.getClip().name;
      canvas.dataset.clipTime = round(animation.time);
    }
    renderer.render(scene, camera);
  };
  const turn = (dyaw, dpitch) => {
    orbit.yaw += dyaw;
    orbit.pitch = Math.max(-PITCH_LIMIT, Math.min(PITCH_LIMIT, orbit.pitch + dpitch));
    place(); render();
  };
  const loop = time => {
    state3d.frame = 0;
    if (!state3d.spinning && !state3d.playing) { state3d.lastTime = 0; return; }
    if (state3d.playing && state3d.lastTime) mixer.update(Math.min(.05, (time - state3d.lastTime) / 1000));
    state3d.lastTime = time;
    if (state3d.spinning) turn(0.008, 0);
    else render();
    state3d.frame = requestAnimationFrame(loop);
  };
  let drag = null;
  canvas.addEventListener("contextmenu", event => event.preventDefault());
  canvas.addEventListener('pointerdown', event => {
    if (event.pointerType === 'mouse' && ![0, 2].includes(event.button)) return;
    drag = {x: event.clientX, y: event.clientY, sign: event.pointerType === 'mouse' ? -1 : 1};
    drag.mode = event.button === 2 || event.shiftKey ? "screen" : event.ctrlKey ? "vertical" : "orbit";
    canvas.setPointerCapture(event.pointerId);
  });
  canvas.addEventListener('pointermove', event => {
    if (!drag) return;
    if (drag.mode === "orbit") {
      turn(drag.sign * (event.clientX - drag.x) * .008, drag.sign * (drag.y - event.clientY) * .006);
    } else {
      const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
      const height = canvas.clientHeight || 300;
      if (drag.mode === "vertical") target.y += verticalPan(dy, orbit.distance, camera.fov, height);
      else {
        const scale = pixelScale(orbit.distance, camera.fov, height);
        camera.updateMatrixWorld();
        target.addScaledVector(new T.Vector3().setFromMatrixColumn(camera.matrixWorld, 0), -dx * scale);
        target.addScaledVector(new T.Vector3().setFromMatrixColumn(camera.matrixWorld, 1), dy * scale);
      }
      place(); render();
    }
    drag.x = event.clientX;
    drag.y = event.clientY;
  });
  canvas.addEventListener('pointerup', () => { drag = null; });
  canvas.addEventListener('pointercancel', () => { drag = null; });
  canvas.addEventListener('wheel', event => {
    event.preventDefault();
    orbit.distance = zoomDistance(orbit.distance, radius, fitted(), event.deltaY);
    place(); render();
  }, {passive: false});
  canvas.addEventListener('keydown', event => {
    const turns = {ArrowLeft: [-0.15, 0], ArrowRight: [0.15, 0], ArrowUp: [0, 0.15], ArrowDown: [0, -0.15]};
    if (!turns[event.key]) return;
    event.preventDefault();
    turn(turns[event.key][0], turns[event.key][1]);
  });
  const observer = new ResizeObserver(() => { size(); render(); });
  observer.observe(area);
  size(); fit();
  return {
    get spinning() { return state3d.spinning; },
    set spinning(value) {
      state3d.spinning = value && !matchMedia('(prefers-reduced-motion: reduce)').matches;
      if (state3d.spinning && !state3d.frame) state3d.frame = requestAnimationFrame(loop);
    },
    display(options) {
      for (const material of materials) material.wireframe = options.wire;
      if (edges) edges.visible = !options.wire;
      grid.visible = options.grid;
      render();
    },
    fit,
    reset() { Object.assign(orbit, ORBIT_START); fit(); },
    view(yaw, pitch) { Object.assign(orbit, {yaw, pitch}); fit(); },
    clipNames: gltf?.animations.map(clip => clip.name) || [],
    selectClip(name) {
      const clip = gltf?.animations.find(item => item.name === name);
      if (!clip || !mixer) return;
      animation.stop();
      animation = mixer.clipAction(clip).reset();
      animation.play();
      animation.paused = !state3d.playing;
      mixer.update(0);
      render();
    },
    animate: animation ? () => {
      state3d.playing = !state3d.playing;
      animation.paused = !state3d.playing;
      if (state3d.playing) {
        animation.play();
        if (!state3d.frame) state3d.frame = requestAnimationFrame(loop);
      }
    } : null,
    dispose() {
      cancelAnimationFrame(state3d.frame); observer.disconnect();
      if (edges) { edges.geometry.dispose(); edges.material.dispose(); }
      mixer?.stopAllAction();
      group.traverse(object => { if (object.isMesh) object.geometry.dispose(); });
      for (const material of materials) {
        for (const value of Object.values(material)) if (value?.isTexture) value.dispose();
        material.dispose();
      }
      grid.geometry.dispose(); grid.material.dispose(); renderer.dispose();
    },
  };
}

function renderChecks() {
  const result = task?.media_result;
  const visionReady = Boolean(caps?.vision);
  const rows = [];
  const progress = task?.scene_status;
  const attempt = task?.current_action?.attempt || result?.attempts;
  const row = (dot, name, value) => rows.push(el('li', {}, el('span', {class: 'dot ' + dot}), el('span', {class: 'name', text: name}), el('span', {class: 'value', text: value})));
  const visionAvailability = !caps ? 'проверяется' : caps.error ? 'не удалось проверить'
    : visionReady ? 'модель готова' : 'модель не установлена';
  row(visionReady ? 'ok' : 'warn', 'Доступность vision', visionAvailability);
  if (progress?.has_reference) {
    const photo = progress.photo;
    const observation = result?.asset?.reference;
    row(observation || photo?.status === 'ok' ? 'ok' : 'idle', 'Анализ фото', observation
      ? observation.silhouette + ' · ' + observation.proportions : photo
      ? photo.description + (photo.scale_confirmed ? '' : ' · масштаб не подтверждён')
      : (task.current_action?.stage === 'describe_photo' ? 'выполняется' : 'результат отсутствует'));
  }
  const geometryCheck = progress?.geometry;
  if (geometryCheck && geometryCheck.attempt === attempt) {
    row(geometryCheck.status === 'ok' ? 'ok' : 'error', 'Проверка геометрии',
      (geometryCheck.detail || 'пройдена') + ' · попытка ' + attempt);
  }
  if (geometryInfo) {
    const closed = geometryInfo.openEdges;
    if (!result?.asset) row(closed === null ? 'idle' : closed === 0 ? 'ok' : 'error', 'Замкнутость',
      closed === null ? 'не проверялась (> 300 тыс.)' : closed === 0 ? 'замкнута' : closed + ' открытых рёбер');
    row('ok', 'Габариты', geometryInfo.size.map(value => value.toFixed(result?.asset ? 3 : 1)).join(' × ')
      + (result?.asset ? ' м' : ' мм'));
    row('ok', 'Треугольники', geometryInfo.triangles.toLocaleString('ru-RU'));
  }
  if (result) {
    const route = result.route || progress?.route;
    if (result.print) {
      if (result.print.readiness) row(result.print.readiness === "не готово" ? "warn" : "ok",
        "Готовность фигурки", [result.print.readiness, ...result.print.reasons].join(" · "));
      const recommendation = result.print.recommended_orientation;
      const wall = result.geometry?.wall;
      if (wall?.thin_status) {
        const states = {ok:["ok","ок"], warn:["warn","предупреждение"], not_ready:["error","не готово"], unavailable:["idle","недостаточно данных"]};
        const [level,label] = states[wall.thin_status];
        row(level, "Тонкие зоны", wall.thin_area_percent + "% · " + label +
          (wall.thin_points_mm.length ? " · XYZ, мм: " + wall.thin_points_mm.slice(0,3).map(v=>v.join(", ")).join(" | ") : ""));
      }
      if (result.print.repair) row(result.print.repair.status === "accepted" ? "ok" : "warn", "Утолщение",
        result.print.repair.reason || result.print.repair.before_percent + "% → " + result.print.repair.after_percent + "%");
      row(recommendation.fits_volume ? "ok" : "warn", "Объём принтера",
        recommendation.fits_volume ? "помещается" : "деталь превышает заданные габариты");
      row(result.print.checks.supports_free_estimate ? "idle" : "warn", "Положение для печати",
        recommendation.up + " вверх · нависания " + Math.round(100 * recommendation.overhang_fraction) + "%");
    }
    if (progress?.version?.folder) row('ok', 'Версия модели', progress.version.folder + ' · v' + progress.version.version);
    if (route) row('ok', 'Маршрут', (route.automatic ? 'Авто → ' : '') + route.engine +
      (route.mode ? ' · ' + (route.mode === 'character' ? 'персонаж' : 'игровой объект') : ''));
    if (result.asset) {
      const {spec, roundtrip, reference} = result.asset;
      row("ok", "Провайдер", result.character_engine === "kit" || result.asset.provider === "blender-props"
        ? "Blender · Конструктор" : reference ? "Blender · Старый шаблон по референсу" : "Blender · Старый шаблон");
      if (result.asset.validity?.status === "failed") row("warn", "Валидность сборки",
        Object.entries(result.asset.validity.checks).filter(([, ok]) => !ok).map(([key]) => key).join(" · "));
      row('ok', 'Валидность · импорт GLB', roundtrip.animated ? roundtrip.bones + ' костей · веса и анимация'
        : roundtrip.triangles.toLocaleString('ru-RU') + ' треугольников · материалы');
      // F3.2: качество — отдельная строка: собранная и валидная модель не обязательно хорошая.
      const missing = (result.coverage || []).filter(feature => feature.status === "missing");
      const approximate = (result.coverage || []).filter(feature => feature.status === "approximated");
      if (approximate.length) row("warn", "Построено приближённо", approximate.map(feature => feature.feature).join(" · "));
      if (missing.length) row("warn", "Не построено", missing.map(feature => feature.feature).join(" · "));
      if (spec.unsupported?.length) row('warn', 'Не смоделировано', spec.unsupported.join(' · '));
      const inferred = [...new Set([...(reference?.inferred || []), ...(spec.inferred || [])])];
      if (inferred.length) row('idle', 'Допущения', inferred.join(' · '));
    }
    const quality = result.quality;
    row(quality?.status === "assessed" ? "ok" : "idle", 'Качество',
      quality?.status === "assessed" ? (quality.rating ?? quality.average) + " из 5 · владелец" : 'не оценено · «собрана и валидна» не значит «хорошая»');
    if (result.status === 'geometry_only') row('warn', 'Результат', 'Только геометрическая проверка');
    const failure = result.failure;
    if (failure) {
      const stage = STAGES[failure.step || failure.stage] || 'Этап неизвестен';
      row('error', 'Этап', stage + (failure.attempt ? ' · попытка ' + failure.attempt : ''));
      row('error', 'Причина сбоя', failure.reason);
      row('warn', 'Следующий шаг', failure.next_step);
    } else if (result.attempts) row('ok', 'Попытки', String(result.attempts));
    // T19.11: измерения в контейнере — нормали, отверстия, стенки; недоступные проверки с причиной.
    const geometry = result.geometry;
    if (geometry) {
      row(geometry.normals === 'outward' ? 'ok' : geometry.normals === 'unknown' ? 'idle' : 'error', 'Нормали',
        {outward: 'наружу', inward: 'внутрь — грани перевёрнуты', inconsistent: 'несогласованы', unknown: 'не определены'}[geometry.normals] || '—');
      const holes = geometry.holes || [];
      row('ok', 'Отверстия', holes.length ? holes.map(hole => 'Ø' + hole.diameter_mm + ' мм по ' + hole.axis
        + (hole.kind === 'through' ? ', сквозное' : ', глухое')).join('; ') : 'нет');
      if ((geometry.cavities || []).length) row('warn', 'Внутренние полости', String(geometry.cavities.length));
      if (geometry.wall) row('ok', 'Толщина стенок', 'мин. ' + geometry.wall.min_mm + ' мм · медиана ' + geometry.wall.median_mm + ' мм');
    }
    if (Array.isArray(result.hole_requirements)) row(result.hole_requirements.length ? 'error' : 'ok',
      'Требования к отверстиям', result.hole_requirements.join(' · ') || 'выполнены');
    for (const line of result.unavailable || []) row('idle', 'Недоступно', line);
  }
  const visual = progress?.visual?.attempt === attempt ? progress?.visual : null;
  const verdict = visual || result?.checks?.vision;
  const visualPassed = verdict?.status === 'ok' && (!progress?.has_reference || Boolean(verdict.detail?.trim()));
  const kitReview = result?.kit_review;
  const unity = result?.asset?.unity_readiness;
  if (unity) row(unity.passed ? "ok" : "warn", "Unity-готовность",
    unity.passed ? "Пройдено для GLB и FBX" : unity.reasons.join(" · "));
  if (kitReview?.checklist) row("idle", "Визуальный критик (по мнению vision-модели, не влияет на выбор лучшего)",
    kitReview.overall + "/5 · " +
    (kitReview.reliability === "calibrated" ? "порог " + kitReview.threshold + "/5" : "ненадёжный") + " · " +
    Object.entries(kitReview.checklist).map(([key,value]) => ({face:"лицо",hands:"кисти",grip:"хват",clothing:"одежда",
      proportions:"пропорции",pose:"поза"}[key] + " " + ({yes:"да",no:"нет",unclear:"неясно"}[value]))).join(" · ")
    + (kitReview.defects.length ? " · " + kitReview.defects.join(" · ") : ""));
  else
  if (kitReview) row(kitReview.status === "assessed" ? "ok" : "idle",
    "Визуальная проверка (по мнению vision-модели, не влияет на выбор лучшего)",
    kitReview.status === "assessed" ? kitReview.overall + "/5 · признаки " + kitReview.features + "/5 · анатомия " + kitReview.anatomy +
      "/5 · силуэт " + kitReview.silhouette + "/5 · " + kitReview.comment +
      (kitReview.defects.length ? " · " + kitReview.defects.join(" · ") : "") :
      kitReview.detail || "Не настроено на этой машине: нужна локальная qwen3-vl:4b.");
  else
  row(visualPassed ? 'ok' : 'warn', 'Визуальная проверка (vision)', visualPassed
    ? 'пройдена · попытка ' + attempt
    : visual?.detail || (task?.current_action?.stage === 'vision' && !result ? 'выполняется' : 'не выполнена'));
  ui.checksCard.replaceChildren(
    el('div', {class: 'card-head'}, el('h2', {class: 'card-title', id: 'checks-title', text: 'Проверки'}),
      task ? el('span', {class: 'card-sub', text: result?.backend || progress?.backend || ''}) : null),
    rows.length ? el('ul', {class: 'checks'}, rows) : el('p', {class: 'empty', text: 'Проверки появятся после создания модели.'}),
    coveragePanel(result?.coverage), ownerRating(result?.quality));
  const files = result?.files || [];
  document.dispatchEvent(new CustomEvent('agentos-scene-context', {detail: task ? {
    id:task.id, status:statusLabel(task.status), backend:result?.backend || progress?.backend,
    files:files.join(' · '), triangles:geometryInfo?.triangles,
    dimensions:geometryInfo?.size.map(value => value.toFixed(result?.asset ? 3 : 1)).join(' × ') || null,
    dimensionUnit:result?.asset ? 'м' : 'мм',
    stage:STAGES[task.current_action?.stage],
  } : null}));
}

async function download(name, purpose = "personal") {
  try {
    const path = sceneFile(task.id, name);
    const url = path + (path.includes("?") ? "&" : "?") + "purpose=" + purpose;
    const blob = (purpose === "personal" && name === "model.stl" && stlBlob) || await apiBlob(url);
    saveBlob(blob, name);
  } catch (error) { showError(error); }
}

function saveBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const anchor = el('a', {href: url, download: name});
  document.body.append(anchor); anchor.click(); anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function openPreview(name = 'preview.png', label = 'Предпросмотр PNG') {
  const id = task.id;
  try {
    const blob = await apiBlob(sceneFile(id, name));
    if (task?.id !== id) return;
    const url = URL.createObjectURL(blob);
    const dialog = el('dialog', {class: 'dialog dialog-wide preview-dialog', 'aria-labelledby': 'png-title'});
    const close = el('button', {class: 'icon-btn', type: 'button', 'aria-label': 'Закрыть превью',
      onclick: () => dialog.close()}, icon('close'));
    dialog.append(el('div', {class: 'dialog-head'}, el('h2', {id: 'png-title', class: 'card-title', text: label}), close),
      el('img', {src: url, alt: 'Предпросмотр сцены (PNG)'}));
    dialog.addEventListener('close', () => { URL.revokeObjectURL(url); dialog.remove(); }, {once: true});
    document.body.append(dialog);
    dialog.showModal();
  } catch (error) { showError(error); }
}

async function saveToProject() {
  const id = task.id;
  try {
    await postJson('/media/' + encodeURIComponent(id) + '/publish', {});
    if (task?.id === id) await selectTask(id);
    toast('Файлы сохранены в папку проекта Windows.');
  } catch (error) { showError(error); }
}

function coveragePanel(rows) {
  if (!rows?.length) return null;
  const labels = {built:"Построено", approximated:"Приближение", missing:"Не построено"};
  return el("section", {class:"scene-coverage", "aria-label":"Покрытие признаков"},
    el("h3", {class:"card-title", text:"Покрытие признаков"}),
    el("ul", {class:"checks"}, rows.map(row => el("li", {dataset:{coverage:row.status}},
      el("span", {class:"name", text:row.feature}), el("span", {class:"value", text:labels[row.status] +
        " · " + (row.reason || row.part || "Часть отсутствует в отчёте")})))));
}

function ownerRating(quality) {
  if (task?.status !== "done" || !task.project_id || !task.media_result) return null;
  const origin = task.id, project = task.project_id;
  const field = el("select", {"aria-label":"Оценка владельца", value:quality?.rating ?? ""},
    el("option", {value:"", text:"Выберите оценку"}), ...[1,2,3,4,5].map(value => el("option", {value, text:value})));
  const criteria = Object.entries({face:"Лицо", hands:"Кисти", proportions:"Пропорции", clothing:"Одежда", pose:"Поза"})
    .map(([key, label]) => {
      const select = el("select", {"aria-label":label, value:quality?.criteria?.[key] ?? ""},
        el("option", {value:"", text:"—"}), ...[1,2,3,4,5].map(value => el("option", {value, text:value})));
      return {key, select, control:el("label", {class:"field"}, label, select)};
    });
  const valid = () => field.value && (criteria.every(item => item.select.value) || criteria.every(item => !item.select.value));
  const save = el("button", {type:"button", class:"btn btn-outline", text:"Сохранить оценку", disabled:!valid(),
    onclick:async () => {
      save.disabled = true;
      try {
        const rating = await postJson("/scene/tasks/" + encodeURIComponent(origin) + "/rating", {
          project_id:project, rating:Number(field.value),
          ...(criteria.every(item => item.select.value) ? {criteria:Object.fromEntries(
            criteria.map(item => [item.key, Number(item.select.value)]))} : {}),
        });
        if (task?.id === origin && state.projectId === project) {
          task.media_result.quality = rating;
          renderChecks();
          toast("Оценка сохранена");
        }
      } catch (error) { showError(error); }
      finally { save.disabled = !valid(); }
    }});
  field.addEventListener("change", () => { save.disabled = !valid(); });
  for (const {select} of criteria) select.addEventListener("change", () => { save.disabled = !valid(); });
  return el("div", {class:"scene-rating"}, el("div", {class:"actions"}, field, save),
    el("div", {class:"grid-2"}, criteria.map(item => item.control)));
}

export async function productControls(project, onQueued) {
  if (!project) return el("p", {class:"hint", text:"Выберите проект с готовыми 3D-моделями."});
  const query = new URLSearchParams({kind:"scene", status:"done", project_id:project, limit:"50"});
  const options = await api("/tasks?" + query);
  if (!options.length) return el("p", {class:"hint", text:"В этом проекте пока нет готовых 3D-моделей."});
  const model = el("select", {"aria-label":"Исходная модель"},
    ...options.map(item => el("option", {value:item.id, text:item.request.slice(0, 160)})));
  if (options.some(item => item.id === task?.id)) model.value = task.id;
  const height = el("input", {type:"number", min:25, max:220, step:"any", value:80, required:true});
  const base = el("input", {type:"number", min:1.6, max:12, step:"any", value:3, required:true});
  const thicken = el("input", {type:"checkbox"});
  const repairOption = el("label", {hidden:true}, thicken, " Автоматически утолщать тонкие зоны");
  const cavity = el("input", {type:"number", min:.8, max:5, step:"any", placeholder:"Сплошная фигурка"});
  const fields = el("div", {class:"grid-2", hidden:true},
    el("label", {class:"field"}, "Высота, мм", height),
    el("label", {class:"field"}, "Подставка, мм", base),
    el("label", {class:"field"}, "Стенка полости, мм", cavity));
  const message = el("p", {class:"hint", role:"status"});
  const submit = el("button", {type:"submit", class:"btn btn-primary", text:"Подготовить файлы", disabled:true});
  let action, epoch = 0;
  async function inspectSource() {
    const request = ++epoch;
    submit.disabled = true;
    action = null;
    try {
      const detail = await api("/tasks/" + encodeURIComponent(model.value));
      if (request !== epoch || project !== state.projectId) return;
      if (detail.media_result?.sale_restriction) {
        fields.hidden = true;
        message.textContent = detail.media_result.sale_restriction;
        return;
      }
      const files = detail.media_result?.files || [];
      action = files.includes("model.glb") ? "figurine" : files.includes("model.stl") ? "inspect" : null;
      fields.hidden = action !== "figurine";
      repairOption.hidden = action !== "inspect";
      message.textContent = action === "figurine" ? "Фигурка с подставкой, STL, 3MF и отчёт печати."
        : action === "inspect" ? "Анализ STL, 3MF и отчёт печати." : "У модели нет GLB или STL.";
      submit.disabled = !action;
    } catch (error) { if (request === epoch) message.textContent = error.message; }
  }
  model.addEventListener("change", inspectSource);
  void inspectSource();
  return el("form", {class:"scene-form-card", onsubmit:async event => {
    event.preventDefault();
    if (!action || submit.disabled || project !== state.projectId) return;
    submit.disabled = true;
    model.disabled = true;
    try {
      const created = await postJson("/scene/tasks/" + encodeURIComponent(model.value) + "/product", {
        project_id:project, action, repair_thin:action === "inspect" && thicken.checked,
        ...(action === "figurine" ? {height_mm: height.valueAsNumber, base_mm: base.valueAsNumber,
          hollow_wall_mm:cavity.value === "" ? null : cavity.valueAsNumber} : {}),
      });
      onQueued(created.id);
    } catch (error) { message.textContent = error.message; }
    finally { submit.disabled = false; model.disabled = false; }
  }}, el("label", {class:"field"}, "Исходная модель", model), fields, repairOption, message, submit);
}
