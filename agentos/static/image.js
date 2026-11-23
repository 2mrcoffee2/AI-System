// Раздел «Изображения»: форма серии, галерея проекта и общие помощники форм.
import {
  ACTIVE, FAILED, api, apiBlob, applyDraftChoices, currentProject, el, fmtDateTime, fmtDuration, icon, on, postJson, projectQuery, recordDraft, refreshQueue,
  showError, state, statusLabel, toast,
} from './panel.js';
import {showQueued} from './activity.js';
import {askText, confirmAction} from './dialog.js';
import {fixBlock, openSystem, refreshSystem} from './system.js';

const MAX_REFERENCE = 2000000;
const ui = {};
let providers = [], gallery = [], selected = null, poll = null, galleryVersion = 0;
const thumbs = new Map();
let trashVersion = 0;
const trashThumbs = new Map();

/* ---------- Общие помощники ---------- */

/** Зона перетаскивания фото: PNG/JPEG до 2 МБ, превью и «Убрать фото». */
export function referenceZone(prefix, text) {
  let file = null, url = null, enabled = true, disabledText = '';
  const input = el('input', {type: 'file', id: prefix + '-reference', accept: 'image/png,image/jpeg', hidden: true});
  const label = el('span', {text});
  const preview = el('img', {alt: 'Выбранный референс', hidden: true});
  const remove = el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Убрать фото', hidden: true});
  const zone = el('div', {class: 'dropzone', role: 'button', tabindex: '0', 'aria-describedby': prefix + '-reference-hint'},
    label, preview, el('span', {class: 'hint', id: prefix + '-reference-hint', text: 'или нажмите для выбора · до 2 МБ'}));
  const clear = () => {
    if (url) URL.revokeObjectURL(url);
    file = null; url = null; input.value = '';
    preview.hidden = true; preview.removeAttribute('src'); remove.hidden = true; label.textContent = enabled ? text : disabledText;
  };
  const take = candidate => {
    if (!candidate) return;
    if (!['image/png', 'image/jpeg'].includes(candidate.type) || candidate.size > MAX_REFERENCE) {
      toast('Нужен PNG или JPEG до 2 МБ', 'error'); return;
    }
    clear();
    file = candidate; url = URL.createObjectURL(candidate);
    preview.src = url; preview.hidden = false; remove.hidden = false; label.textContent = candidate.name;
  };
  const pick = () => { if (enabled) input.click(); };
  zone.addEventListener('click', pick);
  zone.addEventListener('keydown', event => { if (event.key === ' ' || event.key === 'Enter') { event.preventDefault(); pick(); } });
  zone.addEventListener('dragover', event => { if (!enabled) return; event.preventDefault(); zone.classList.add('drag'); });
  zone.addEventListener('dragleave', () => zone.classList.remove('drag'));
  zone.addEventListener('drop', event => { event.preventDefault(); zone.classList.remove('drag'); if (enabled) take(event.dataTransfer.files[0]); });
  input.addEventListener('change', () => take(input.files[0]));
  remove.addEventListener('click', clear);
  return {
    node: el('div', {class: 'field'}, el('span', {class: 'field-label', text: 'Фото-референс (необязательно)'}), zone, input, remove),
    get file() { return file; },
    clear,
    setEnabled(value, reason) {
      enabled = value; disabledText = reason || '';
      input.disabled = !value;
      zone.setAttribute('aria-disabled', String(!value));
      if (!value) clear();
      label.textContent = value ? (file ? file.name : text) : disabledText;
    },
  };
}

export async function readReference(zone) {
  const file = zone.file;
  if (!file) return {};
  const data = await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',', 2)[1]);
    reader.onerror = () => reject(new Error('Фото не удалось прочитать'));
    reader.readAsDataURL(file);
  });
  return {reference: data, mime: file.type};
}

function randomSeed() {
  const words = crypto.getRandomValues(new Uint32Array(2));
  return (words[0] % 2097152) * 4294967296 + words[1];
}

/* ---------- Форма ---------- */

export function mount(form, work) {
  ui.form = el('div');
  form.append(ui.form);
  ui.gallery = el('section', {class: 'card', 'aria-labelledby': 'gallery-title'});
  ui.bubble = el('p', {class: 'task-bubble', hidden: true});
  ui.trash = el('section', {class: 'card', hidden: true, 'aria-labelledby': 'image-trash-title'});
  work.append(ui.bubble, ui.gallery, ui.trash);
  buildForm();
  renderGallery();
  on('section', name => { if (name === 'image') { loadProviders(); loadGallery(); loadConsent(); } else clearInterval(poll); });
  on('project', () => {
    consentVersion++;
    consent = null;
    ui.consentHint.textContent = '';
    renderConsent();
    ui.historyBox.open = false;  // история принадлежит проекту: при смене проекта — заново
    ui.history.replaceChildren();
    if (state.section === 'image') { loadProviders(); loadConsent(); }
  });
  on('connected', () => { if (state.section === 'image') loadProviders(); });
  on('open-task', detail => { if (detail.kind === 'image') { selected = detail.id; recordDraft('image'); loadGallery(); } });
  document.addEventListener('agentos-system', () => { if (state.section === 'image') renderFormState(); });
}

export function draftSelection() { return {taskId: selected, needsComposition: ui.needsComposition === true, descriptionMatches: ui.descriptionMatches === true}; }
export function resetDraft() {
  galleryVersion++;
  closeTrash();
  composeVersion++;
  composing = false;
  clearInterval(poll);
  gallery = []; selected = null;
  for (const url of thumbs.values()) URL.revokeObjectURL(url);
  thumbs.clear();
  ui.composeStatus.textContent = '';
  ui.needsComposition = false;
  ui.descriptionMatches = false;
  ui.custom.hidden = ui.size.value !== 'custom';
  ui.sampler.removeAttribute('data-touched');
  ui.workflow.removeAttribute('data-touched');
  renderGallery();
}
export function restoreDraft(value) {
  ui.defaultPreset = 'image-preset' in value ? '' : currentProject()?.preset;
  selected = value.taskId || null;
  ui.needsComposition = value.needsComposition === true;
  ui.descriptionMatches = value.descriptionMatches === true;
  if (state.section === 'image') loadGallery();
}
export function draftField(field) {
  if (field === ui.size) ui.custom.hidden = ui.size.value !== 'custom';
  if (field === ui.provider || field === ui.model) renderFormState();
  if (field === ui.preset) renderPresetHint();
  if (field === ui.sampler) ui.sampler.dataset.touched = '1';
  if (field === ui.workflow) ui.workflow.dataset.touched = '1';
}

function buildForm() {
  ui.prompt = el('textarea', {id: 'image-prompt', maxlength: '4000', placeholder: 'Портрет рыцаря в доспехах, мягкий свет, масляная живопись'});
  ui.model = el('select', {id: 'image-model'});
  ui.description = el('textarea', {id: 'image-description', maxlength: '4000', oninput: () => {
    ui.needsComposition = Boolean(ui.description.value.trim());
    ui.descriptionMatches = false;
  }});
  ui.prompt.addEventListener('input', () => { ui.needsComposition = false; ui.descriptionMatches = false; });
  ui.compose = el('button', {type: 'button', class: 'btn btn-outline', text: 'Составить запрос', onclick: () => compose(false)});
  ui.composeGenerate = el('button', {type: 'button', class: 'btn btn-outline', text: 'Составить и сгенерировать',
    onclick: () => compose(true)});
  ui.composeStatus = el('p', {class: 'hint', role: 'status'});
  ui.autoCompose = el('input', {id: 'image-auto-compose', type: 'checkbox'});
  ui.mature = el('input', {id: 'image-mature-mode', type: 'checkbox'});
  ui.safetyWarning = el('p', {class: 'hint', role: 'status'});
  ui.negative = el('textarea', {id: 'image-negative', class: 'short', maxlength: '4000', placeholder: 'размытость, лишние пальцы, текст'});
  ui.size = el('select', {id: 'image-size'},
    el('option', {value: '832x1216', text: '832×1216'}), el('option', {value: '1024x1024', text: '1024×1024'}),
    el('option', {value: '512x512', text: '512×512'}), el('option', {value: 'custom', text: 'Свой'}));
  ui.width = el('input', {id: 'image-width', type: 'number', min: '64', max: '2048', step: '8', value: '832'});
  ui.height = el('input', {id: 'image-height', type: 'number', min: '64', max: '2048', step: '8', value: '1216'});
  ui.custom = el('div', {class: 'grid-2', hidden: true},
    el('label', {class: 'field', for: 'image-width'}, el('span', {text: 'Ширина'}), ui.width),
    el('label', {class: 'field', for: 'image-height'}, el('span', {text: 'Высота'}), ui.height));
  ui.size.addEventListener('change', () => { ui.custom.hidden = ui.size.value !== 'custom'; });
  ui.steps = el('input', {id: 'image-steps', type: 'number', min: '1', max: '80', value: '25'});
  ui.series = el('input', {id: 'image-series', type: 'number', min: '1', max: '8', value: '4'});
  ui.provider = el('select', {id: 'image-provider'});
  ui.provider.addEventListener('change', renderFormState);
  ui.workflow = el('select', {id: 'image-workflow', onchange: () => { ui.workflow.dataset.touched = '1'; }});
  ui.sampler = el('select', {id: 'image-sampler'});
  ui.seed = el('input', {id: 'image-seed', type: 'number', min: '0', max: '9007199254740991', placeholder: 'случайный'});
  // T19.10: пресет меняет только параметры и текст запроса; узлов графа он не добавляет.
  ui.preset = el('select', {id: 'image-preset'});
  ui.preset.addEventListener('change', applyPreset);
  ui.presetHint = el('p', {class: 'hint', id: 'image-preset-hint'});
  ui.history = el('div', {class: 'history-list', id: 'image-history'});
  ui.historyBox = el('details', {class: 'more', id: 'image-history-box'}, el('summary', {text: 'История запросов проекта'}), ui.history);
  ui.historyBox.addEventListener('toggle', () => { if (ui.historyBox.open) loadHistory(); });
  // Подтверждение «вымышленные совершеннолетние» — одно на проект (S17), а не флажок в каждом запросе.
  ui.agree = el('input', {type: 'checkbox', 'aria-describedby': 'image-consent-hint'});
  ui.consentHint = el('p', {class: 'hint', id: 'image-consent-hint', 'aria-live': 'polite'});
  ui.consent = el('div', {id: 'image-consent'},
    el('label', {class: 'check'}, ui.agree, 'Персонажи вымышленные и совершеннолетние; реальных людей без согласия нет'),
    ui.consentHint);
  ui.agree.addEventListener('change', saveConsent);
  ui.submit = el('button', {type: 'submit', class: 'btn btn-primary', text: 'Сгенерировать серию'});
  ui.notReady = el('div', {class: 'form-card'});
  ui.comfy = el('div', {class: 'form-card'},
    el('label', {class: 'field', for: 'image-description'}, el('span', {text: 'Опишите словами, что хотите'}), ui.description),
    el('div', {class: 'actions'}, ui.compose, ui.composeGenerate),
    el('details', {class: 'more'}, el('summary', {text: 'Настройки изображений'}),
      el('label', {for: 'image-auto-compose'}, ui.autoCompose, ' Сразу запускать после составления'),
      el('p', {class: 'hint', text: 'Если включено, «Составить и сгенерировать» ставит проверенный запрос в очередь. Иначе сначала откроется запрос для правки.'})),
    ui.composeStatus, ui.safetyWarning,
    el('label', {class: 'check'}, ui.mature, 'Режим 18+ для вымышленных взрослых'),
    el('label', {class: 'field', for: 'image-preset'}, el('span', {text: 'Пресет'}), ui.preset),
    ui.presetHint,
    el('label', {class: 'field', for: 'image-negative'}, el('span', {text: 'Что исключить (negative)'}), ui.negative),
    el('div', {class: 'grid-3'},
      el('label', {class: 'field', for: 'image-size'}, el('span', {text: 'Размер'}), ui.size),
      el('label', {class: 'field', for: 'image-steps'}, el('span', {text: 'Шаги'}), ui.steps),
      el('label', {class: 'field', for: 'image-series'}, el('span', {text: 'Серия'}), ui.series)),
    ui.custom,
    el('p', {class: 'hint', text: 'Проверка текста по шаблонам запрещает сексуализацию несовершеннолетних и интимные изображения реальных людей без согласия.'}));
  ui.fields = el('div', {class: 'form-card'},
    el('label', {class: 'field', for: 'image-prompt'}, el('span', {text: 'Положительный запрос'}), ui.prompt),
    el('label', {class: 'field', for: 'image-model'}, el('span', {text: 'Модель'}), ui.model),
    ui.comfy,
    el('details', {class: 'more'}, el('summary', {text: 'Дополнительно'}),
      el('div', {class: 'stack'},
        el('label', {class: 'field', for: 'image-provider'}, el('span', {text: 'Провайдер'}), ui.provider),
        el('div', {class: 'grid-2'},
          el('label', {class: 'field', for: 'image-workflow'}, el('span', {text: 'Workflow'}), ui.workflow),
          el('label', {class: 'field', for: 'image-sampler'}, el('span', {text: 'Sampler'}), ui.sampler)),
        el('label', {class: 'field', for: 'image-seed'}, el('span', {text: 'Seed первого кадра'}), ui.seed))),
    el('div', {class: 'submit-row'}, ui.submit, el('span', {class: 'hint', text: '≈ 1–3 мин на кадр'})),
    ui.historyBox);
  ui.form.append(el('form', {class: 'card form-card', 'aria-labelledby': 'image-form-title', onsubmit: submit},
    el('h2', {class: 'card-title', id: 'image-form-title', text: 'Новое изображение'}), ui.consent, ui.notReady, ui.fields));
  renderConsent();
}

async function loadProviders() {
  if (!state.connected) return;
  const project = state.projectId;
  let available = [], message = '';
  try { available = (await api('/images/providers')).providers; }
  catch (error) { message = error.message; }
  await refreshSystem();
  if (project !== state.projectId) return;
  providers = available;
  ui.loadError = message;
  api('/images/safety').then(value => { if (project === state.projectId) ui.safetyWarning.textContent = value.warning || ''; })
    .catch(() => {});
  const previous = ui.provider.value;
  ui.provider.replaceChildren(...providers.map(item => el('option', {value: item.id, text: item.name + (item.available ? '' : ' · недоступен'),
    disabled: !item.available || (item.external && currentProject()?.privacy !== 'open')})));
  const usable = providers.filter(item => item.available && !(item.external && currentProject()?.privacy !== 'open'));
  ui.provider.value = usable.some(item => item.id === previous) ? previous : usable.find(item => item.id === 'comfyui')?.id || usable[0]?.id || '';
  renderFormState();
  if (ui.defaultPreset && [...ui.preset.options].some(item => item.value === ui.defaultPreset)) {
    ui.preset.value = ui.defaultPreset;
    ui.defaultPreset = '';
    applyPreset();
  }
  applyDraftChoices('image');
}

function provider() { return providers.find(item => item.id === ui.provider.value) || null; }

function fill(selectNode, values) {
  const previous = selectNode.value;
  selectNode.replaceChildren(...values.map(value => el('option', {value, text: value})));
  if (values.includes(previous)) selectNode.value = previous;
}

function renderFormState() {
  const current = provider();
  updateSubmit();
  const ready = Boolean(current?.available);
  ui.fields.hidden = !ready;
  ui.notReady.hidden = ready;
  if (!ready) {
    const comfy = providers.find(item => item.id === 'comfyui');
    ui.notReady.replaceChildren(
      el('p', {text: ui.loadError ? 'Изображения недоступны: ' + ui.loadError
        : comfy?.capabilities?.message || (providers.length ? 'Нет доступного провайдера для этого проекта.' : 'Локальный ComfyUI не включён.')}),
      ...fixBlock(['comfyui']),
      el('div', {class: 'actions'},
        el('button', {type: 'button', class: 'btn btn-outline', text: 'Проверить снова', onclick: loadProviders}),
        el('button', {type: 'button', class: 'btn btn-outline', text: 'Открыть «Система»', onclick: () => openSystem('comfyui')})));
    return;
  }
  const comfy = current.id === 'comfyui';
  ui.comfy.hidden = !comfy;
  const capabilities = current.capabilities || {};
  fill(ui.model, comfy ? capabilities.checkpoints || [] : [current.name]);
  ui.model.disabled = !comfy;
  fill(ui.workflow, capabilities.workflows || ['basic-v1']);
  fill(ui.sampler, capabilities.samplers || []);
  if ((capabilities.samplers || []).includes('euler_ancestral') && !ui.sampler.dataset.touched) ui.sampler.value = 'euler_ancestral';
  ui.sampler.onchange = () => { ui.sampler.dataset.touched = '1'; };
  ui.model.onchange = () => {
    ui.workflow.removeAttribute('data-touched');
    renderFormState();
  };
  fillPresets(comfy ? capabilities.presets || [] : []);
  const defaultWorkflow = selectedPreset()?.workflow || 'basic-v1';
  if (!ui.workflow.dataset.touched && (capabilities.workflows || []).includes(defaultWorkflow)) {
    ui.workflow.value = defaultWorkflow;
  }
}

const normalized = text => (text || '').toLowerCase().replace(/[^a-z0-9]/g, '');

/** Пресеты, подходящие к выбранной модели: «match» входит в имя checkpoint (пустой — к любой). */
function compatiblePresets(presets) {
  const model = normalized(ui.model.value);
  return presets.filter(item => model.includes(normalized(item.match)));
}

function fillPresets(presets) {
  const previous = ui.preset.value;
  const usable = compatiblePresets(presets);
  const auto = usable.find(item => item.auto);
  ui.preset.replaceChildren(
    el('option', {value: '', text: auto ? 'Авто: ' + (auto.title || auto.name) : 'Без пресета'}),
    ...usable.filter(item => !item.auto).map(item => el('option', {value: item.name, text: item.title || item.name})));
  ui.preset.disabled = usable.length === 0;
  ui.preset.value = usable.some(item => item.name === previous && !item.auto) ? previous : '';
  ui.presetData = usable;
  renderPresetHint();
}

function selectedPreset() {
  const list = ui.presetData || [];
  return ui.preset.value ? list.find(item => item.name === ui.preset.value) : list.find(item => item.auto);
}

function renderPresetHint() {
  const preset = selectedPreset();
  ui.presetHint.textContent = preset
    ? [preset.prefix && 'префикс: ' + preset.prefix, preset.style && 'стиль: ' + preset.style,
      preset.steps + ' шагов', preset.sampler, 'CFG ' + preset.cfg].filter(Boolean).join(' · ')
    : 'Параметры задаются вручную.';
}

/** Перенести размер, шаги, sampler и negative пресета в форму; свой negative не затирается. */
function applyPreset() {
  const preset = selectedPreset();
  renderPresetHint();
  if (!preset) return;
  const [width, height] = preset.sizes?.[0] || [];
  if (width && height) {
    const value = width + 'x' + height;
    if ([...ui.size.options].some(option => option.value === value)) { ui.size.value = value; ui.custom.hidden = true; }
    else { ui.size.value = 'custom'; ui.custom.hidden = false; ui.width.value = width; ui.height.value = height; }
  }
  ui.steps.value = preset.steps;
  if ([...ui.sampler.options].some(option => option.value === preset.sampler)) ui.sampler.value = preset.sampler;
  if (!ui.negative.value.trim() && preset.negative) ui.negative.value = preset.negative;
  ui.workflow.removeAttribute('data-touched');
  if ([...ui.workflow.options].some(option => option.value === preset.workflow)) ui.workflow.value = preset.workflow;
}

/** История запросов проекта: подставить запрос и его параметры (seed — новый). */
async function loadHistory() {
  const project = state.projectId;
  ui.history.replaceChildren(el('p', {class: 'empty', text: 'Загрузка…'}));
  try {
    const result = await api('/images/prompts' + (project ? '?project_id=' + encodeURIComponent(project) : ''));
    if (project !== state.projectId) return;
    ui.history.replaceChildren(...(result.prompts.length ? result.prompts.map(item => el('div', {class: 'history-row'},
      el('div', {class: 'open'}, el('span', {text: item.prompt.slice(0, 200)}),
        el('span', {text: [item.options.checkpoint, item.options.preset, item.count > 1 ? item.count + ' раз' : null]
          .filter(Boolean).join(' · ')})),
      el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Подставить', onclick: () => useHistory(item)})))
      : [el('p', {class: 'empty', text: 'В этом проекте ещё не было запросов изображений.'})]));
  } catch (error) {
    if (project !== state.projectId) return;
    ui.history.replaceChildren(el('p', {class: 'empty', text: error.status === 404 ? 'История недоступна в этой версии backend.' : error.message}));
  }
}

function useHistory(item) {
  const options = item.options || {};
  ui.prompt.value = item.prompt;
  ui.description.value = item.description || '';
  ui.needsComposition = false;
    ui.descriptionMatches = false;
  if (options.checkpoint && [...ui.model.options].some(option => option.value === options.checkpoint)) {
    ui.model.value = options.checkpoint;
    renderFormState();
  }
  if (options.preset && [...ui.preset.options].some(option => option.value === options.preset)) ui.preset.value = options.preset;
  renderPresetHint();
  ui.negative.value = options.negative_prompt || '';
  if (options.width && options.height) {
    const value = options.width + 'x' + options.height;
    if ([...ui.size.options].some(option => option.value === value)) { ui.size.value = value; ui.custom.hidden = true; }
    else { ui.size.value = 'custom'; ui.custom.hidden = false; ui.width.value = options.width; ui.height.value = options.height; }
  }
  if (options.steps) ui.steps.value = options.steps;
  if (options.sampler && [...ui.sampler.options].some(option => option.value === options.sampler)) ui.sampler.value = options.sampler;
  recordDraft('image');
  ui.prompt.focus();
  toast('Запрос подставлен в форму');
}

const CYRILLIC = /\p{Script_Extensions=Cyrillic}/u;

async function compose(generate, forSubmit = false, matureMode = ui.mature.checked) {
  const project = state.projectId, checkpoint = ui.model.value, source = ui.description.value.trim();
  const oldPrompt = ui.prompt.value.trim(), negative = ui.negative.value.trim(), preset = ui.preset.value;
  const description = forSubmit && CYRILLIC.test(oldPrompt)
    ? [...new Set([source, oldPrompt].filter(Boolean))].join('\n') : source;
  const version = ++composeVersion, automatic = generate && ui.autoCompose.checked;
  if (!description || !checkpoint) { ui.description.focus(); return false; }
  if (generate && !requireConsent()) return false;
  composing = true;
  updateSubmit();
  ui.composeStatus.textContent = 'Составляем запрос локально…';
  try {
    const result = await postJson('/images/compose', {project_id: project, checkpoint, description,
      negative_prompt: negative, preset: preset || null, mature_mode: matureMode});
    if (version !== composeVersion || project !== state.projectId || checkpoint !== ui.model.value
        || source !== ui.description.value.trim() || oldPrompt !== ui.prompt.value.trim()
        || negative !== ui.negative.value.trim() || preset !== ui.preset.value || matureMode !== ui.mature.checked) return false;
    ui.description.value = description;
    ui.prompt.value = result.prompt;
    ui.negative.value = result.negative_prompt;
    if (result.safety_warning) ui.safetyWarning.textContent = result.safety_warning;
    if (!forSubmit) {
      ui.steps.value = result.steps;
      ui.width.value = result.width;
      ui.height.value = result.height;
      const size = result.width + 'x' + result.height;
      ui.size.value = [...ui.size.options].some(option => option.value === size) ? size : 'custom';
      ui.custom.hidden = ui.size.value !== 'custom';
    }
    ui.prompt.dispatchEvent(new Event('input', {bubbles: true}));
    ui.descriptionMatches = true;
    recordDraft('image');
    if (forSubmit || (automatic && ui.autoCompose.checked && consent?.confirmed)) {
      ui.composeStatus.textContent = 'Запрос составлен. Ставим серию в очередь.';
      if (!forSubmit) await submit({preventDefault() {}});
    } else {
      ui.composeStatus.textContent = generate ? 'Проверьте запрос и нажмите «Отправить».' : 'Запрос готов к правке.';
      (generate ? ui.submit : ui.prompt).focus();
    }
    return true;
  } catch (error) {
    if (version === composeVersion && project === state.projectId) {
      ui.composeStatus.textContent = error.status === 503
        ? error.message + " Введите запрос на английском вручную." : error.message;
      if (forSubmit) toast(ui.composeStatus.textContent, 'error');
    }
    return false;
  } finally { if (version === composeVersion) { composing = false; updateSubmit(); } }
}

async function submit(event) {
  event.preventDefault();
  if (submitting) return;
  const current = provider();
  if (!current) return;
  const matureMode = ui.mature.checked;
  const comfy = current.id === 'comfyui';
  if (comfy && !requireConsent()) return;
  if (comfy && (ui.needsComposition || !ui.prompt.value.trim() || CYRILLIC.test(ui.prompt.value))) {
    if (!await compose(false, true, matureMode) || !requireConsent()) return;
  }
  const prompt = ui.prompt.value.trim();
  if (!prompt) { ui.prompt.focus(); toast('Опишите изображение', 'error'); return; }
  let base = {};
  if (comfy) {
    const [width, height] = ui.size.value === 'custom' ? [Number(ui.width.value), Number(ui.height.value)] : ui.size.value.split('x').map(Number);
    base = {checkpoint: ui.model.value, negative_prompt: ui.negative.value,
      ...(ui.workflow.dataset.touched ? {workflow: ui.workflow.value} : {}),
      width, height, steps: Number(ui.steps.value) || 25, sampler: ui.sampler.value,
      ...(ui.preset.value ? {preset: ui.preset.value} : {})};
  }
  const count = comfy ? Math.min(8, Math.max(1, Number(ui.series.value) || 1)) : 1;
  const first = ui.seed.value === '' ? null : Number(ui.seed.value);
  await enqueueSeries(current, prompt, base, count, first, comfy && ui.descriptionMatches ? ui.description.value.trim() : '', matureMode);
}

async function enqueueSeries(current, prompt, base, count, firstSeed, description = '', matureMode = false) {
  if (submitting) return;
  const project = state.projectId;
  if (current.external && !await confirmAction('Внешняя отправка',
    'Передать запрос во внешний сервис ' + current.destination + '?\n\n' + prompt)) return;
  if (submitting || project !== state.projectId) return;
  submitting = true;
  try {
    updateSubmit();
    // Серия ставится одним запросом: backend сохраняет seed каждого кадра (seed первого + i).
    const options = current.id === 'comfyui' ? {...base, seed: firstSeed === null ? randomSeed() : firstSeed} : {};
    const created = await postJson('/images/tasks', {provider: current.id, confirmed: Boolean(current.external), prompt, options,
      project_id: project, description, mature_mode: matureMode, series: current.id === 'comfyui' ? count : 1});
    toast(count > 1 ? 'Серия из ' + count + ' кадров поставлена в очередь' : 'Кадр поставлен в очередь');
    if (project === state.projectId && created.safety_warning) ui.safetyWarning.textContent = created.safety_warning;
    showQueued(created.id);
  } catch (error) {
    if (error.code === 'consent_required') {
      if (project === state.projectId) {
        consent = consent && {...consent, confirmed: false};
        renderConsent();
        await loadConsent();
        if (project === state.projectId && !consent?.confirmed) requireConsent();
      }
    } else if (error.status === 503 && current.id === 'comfyui' && project === state.projectId && CYRILLIC.test(base.negative_prompt || '')) {
      ui.composeStatus.textContent = error.message + ' При недоступности Ollama введите отрицательный запрос на английском вручную.';
    } else showError(error);
  } finally { submitting = false; updateSubmit(); }
  refreshQueue();
  if (project === state.projectId) loadGallery();
}

/* ---------- Галерея ---------- */

async function loadGallery() {
  clearInterval(poll);
  if (!state.connected) { renderGallery(); return; }
  const version = ++galleryVersion, project = state.projectId;
  try {
    const tasks = await api('/images/gallery?' + projectQuery(new URLSearchParams()));
    if (selected && !tasks.some(task => task.id === selected)) tasks.unshift({id: selected});
    const details = await Promise.all(tasks.map(item => api('/tasks/' + encodeURIComponent(item.id)).catch(() => ({...item, media_result: null}))));
    if (version !== galleryVersion || project !== state.projectId) return;
    gallery = details.filter(item => item.kind === 'image' && (item.project_id || null) === project && (item.status !== 'done' || hasImage(item)));
    for (const id of [...thumbs.keys()]) if (!gallery.some(item => item.id === id)) { URL.revokeObjectURL(thumbs.get(id)); thumbs.delete(id); }
    renderGallery();
    if (gallery.some(item => ACTIVE.includes(item.status))) {
      poll = setInterval(() => { if (!document.hidden && state.section === 'image') loadGallery(); }, 3000);
    }
  } catch (error) { showError(error); }
}

function hasImage(item) { return item.status === 'done' && item.media_result?.files?.includes('image.png'); }

function renderGallery() {
  const active = gallery.filter(item => ACTIVE.includes(item.status)).length;
  const ready = gallery.filter(hasImage).length;
  const count = el('span', {class: 'card-sub gallery-count', 'aria-live': 'polite',
    text: gallery.length ? ready + ' готово' + (active ? ' · ' + active + ' готовится' : '') : ''});
  const title = el('h2', {class: 'card-title', id: 'gallery-title'}, icon('picture'),
    gallery.length ? 'Изображения · ' + gallery.length : 'Галерея проекта');
  const trash = el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Корзина',
    'aria-expanded': String(!ui.trash.hidden), onclick: () => {
      if (!ui.trash.hidden) closeTrash();
      else { ui.trash.hidden = false; loadTrash(); }
      trash.setAttribute('aria-expanded', String(!ui.trash.hidden));
    }});
  const head = el('div', {class: 'card-head gallery-head'}, title, el('div', {class: 'actions'}, count, trash));
  if (!gallery.length) {
    ui.bubble.hidden = true;
    ui.gallery.replaceChildren(head, el('p', {class: 'empty', text: state.connected
      ? 'Галерея пуста. Опишите изображение внизу и нажмите «Отправить».' : 'Подключитесь к панели, чтобы увидеть галерею.'}));
    return;
  }
  if (!gallery.some(item => item.id === selected)) selected = (gallery.find(hasImage) || gallery[0]).id;
  const grid = el('div', {class: 'gallery'}, gallery.map(tile));
  const current = gallery.find(item => item.id === selected);
  ui.bubble.hidden = false;
  ui.bubble.textContent = current.request;
  const can = hasImage(current);
  const mirror = currentProject()?.mode_sync === 'mirror' && current.project_id === state.projectId;
  const series = current.series;
  const seriesActive = series && gallery.some(item => item.series?.id === series.id && ACTIVE.includes(item.status));
  const params = current.media_result?.parameters;
  const buttons = el('div', {class: 'actions gallery-actions'},
    el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Повторить с тем же seed',
      disabled: !can || params?.seed == null, onclick: () => repeat(current, true)}),
    el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Вариации', disabled: !can,
      onclick: () => repeat(current, false)}),
    el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Открыть PNG', disabled: !can,
      onclick: () => openImage(current)}),
    el('button', {type: 'button', class: 'btn btn-outline btn-small', disabled: !can, onclick: () => download(current)},
      icon('download'), 'Скачать'),
    el('button', {type: 'button', class: 'btn btn-primary btn-small gallery-save', text: 'Сохранить в проект',
      disabled: !can || !mirror, title: mirror ? null : 'Сохранение доступно в mirror-проекте', onclick: () => save(current)}));
  const extras = el('div', {class: 'actions'},
    el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Скачать с параметрами', disabled: !can,
      title: 'PNG с параметрами внутри (parameters и agentos) — пиксели те же', onclick: () => download(current, 'export.png')}),
    el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Параметры JSON', disabled: !can,
      onclick: () => download(current, 'parameters.json')}),
    el('button', {type: 'button', class: 'btn btn-danger btn-small', text: 'Удалить', disabled: !can, onclick: () => remove(current)}),
    seriesActive ? el('button', {type: 'button', class: 'btn btn-danger btn-small', text: 'Отменить серию',
      onclick: () => cancelSeries(series.id)}) : null);
  const details = el('details', {class: 'more image-details', open: ui.gallery.querySelector('.image-details')?.open},
    el('summary', {text: 'Запрос и параметры кадра'}),
    el('p', {text: current.request}),
    params?.negative_prompt ? el('p', {text: 'Отрицательный запрос: ' + params.negative_prompt}) : null,
    params ? el('pre', {text: JSON.stringify(params, null, 2)}) : null);
  const failure = current.image_failure?.message || current.art_review?.blocked;
  ui.gallery.replaceChildren(head, grid, buttons, ...[failure ? el('p', {class: 'hint', role: 'status', text: failure}) : null, current.art_review?.warning
    ? el('p', {class: 'hint', text: current.art_review.warning}) : null, details, extras].filter(Boolean));
}

function tile(item) {
  const frame = el('div', {class: 'tile-frame'});
  const seed = item.media_result?.parameters?.seed;
  let caption;
  if (hasImage(item)) {
    caption = 'seed ' + (seed ?? '—');
    const url = thumbs.get(item.id);
    if (url) frame.append(el('img', {src: url, alt: item.request.slice(0, 120)}));
    else {
      frame.append(icon('cube', 24));
      apiBlob('/media/' + encodeURIComponent(item.id) + '/image.png').then(blob => {
        if (blob.type !== 'image/png' || thumbs.has(item.id)) return;
        thumbs.set(item.id, URL.createObjectURL(blob));
        frame.replaceChildren(el('img', {src: thumbs.get(item.id), alt: item.request.slice(0, 120)}));
      }).catch(() => frame.replaceChildren(el('span', {class: 'hint', text: 'нет файла'})));
    }
  } else if (ACTIVE.includes(item.status)) {
    const stage = item.current_action?.stage;
    const steps = item.progress && item.progress.max ? item.progress : null;
    caption = item.status === 'queued' ? 'в очереди'
      : stage === 'gpu_wait' ? 'ждёт GPU · ' + (item.current_action.reason || 'видеопамять занята')
        : stage === 'prepare_result' ? 'идёт · сохранение'
          : steps ? 'идёт · ' + steps.value + ' из ' + steps.max + ' шагов' : 'идёт · генерация';
    const bar = el('span');
    const progress = el('div', {class: 'progress' + (steps ? ' determinate' : ''), role: steps ? 'progressbar' : null,
      'aria-valuemin': steps ? '0' : null, 'aria-valuemax': steps ? String(steps.max) : null,
      'aria-valuenow': steps ? String(steps.value) : null, 'aria-hidden': steps ? null : 'true'}, bar);
    if (item.eta?.remaining_s > 0) caption += ' · осталось ≈ ' + fmtDuration(item.eta.remaining_s);
    if (steps) bar.style.width = Math.round(100 * steps.value / steps.max) + '%';
    const status = item.ui_status || (stage === 'gpu_wait' ? 'blocked' : item.status);
    frame.append(el('span', {class: 'hint', text: statusLabel(status)}));
    if (status === 'running') frame.append(progress);
  } else {
    caption = item.art_review?.blocked || (FAILED.includes(item.status)
      ? 'ошибка' + (item.error_type ? ' · ' + item.error_type : '') : statusLabel(item.status));
    frame.append(el('span', {class: 'hint', text: item.status === 'done' ? 'файл удалён' : statusLabel(item.status)}));
  }
  return el('button', {type: 'button', class: 'tile', 'aria-pressed': String(item.id === selected),
    'aria-label': item.request.slice(0, 80) + ' · ' + caption, onclick: () => { selected = item.id; recordDraft('image'); renderGallery(); }},
  frame, el('span', {class: 'tile-caption', text: caption}));
}

async function repeat(item, sameSeed) {
  const result = item.media_result || {};
  const current = providers.find(entry => entry.id === result.provider);
  if (!current?.available) { toast('Провайдер этого кадра сейчас недоступен', 'error'); return; }
  const {seed, ...options} = result.parameters || {};
  if (current.id === 'comfyui' && !requireConsent()) return;
  const count = sameSeed ? 1 : Math.min(8, Math.max(1, Number(ui.series.value) || 4));
  await enqueueSeries(current, item.request, options, count, sameSeed ? seed : null, result.description, ui.mature.checked);
}

let consent = null, submitting = false, composing = false, consentVersion = 0, composeVersion = 0;
const consentWrites = new Set();
const consentQuery = project => project ? '?project_id=' + encodeURIComponent(project) : '';

function updateSubmit() {
  ui.submit.disabled = submitting || composing || !provider()?.available;
  ui.compose.disabled = composing;
  ui.composeGenerate.disabled = composing;
}

function renderConsent() {
  ui.agree.checked = Boolean(consent?.confirmed);
  ui.agree.disabled = consentWrites.has(state.projectId);
  updateSubmit();
}

function requireConsent() {
  if (consent?.confirmed && !consentWrites.has(state.projectId)) return true;
  ui.consentHint.textContent = consentWrites.has(state.projectId)
    ? 'Сохраняем согласие…' : 'Отметьте галочку, чтобы генерировать в этом проекте';
  ui.form.querySelector("form").dispatchEvent(new Event("agentos-composer-options"));
  ui.agree.focus();
  return false;
}

async function loadConsent() {
  if (!state.connected || consentWrites.has(state.projectId)) return;
  const project = state.projectId, version = ++consentVersion;
  try {
    const value = await api('/art-consent' + consentQuery(project));
    if (project !== state.projectId || version !== consentVersion) return;
    consent = value;
  } catch (error) {
    if (project !== state.projectId || version !== consentVersion) return;
    ui.consentHint.textContent = 'Не удалось проверить согласие: ' + error.message;
  }
  renderConsent();
}

async function saveConsent() {
  const project = state.projectId, checked = ui.agree.checked, previous = consent;
  if (consentWrites.has(project)) return;
  consentWrites.add(project);
  const version = ++consentVersion;
  ui.agree.disabled = true;
  ui.consentHint.textContent = '';
  try {
    let text = previous?.text;
    if (checked && !text) text = (await api('/art-consent' + consentQuery(project))).text;
    const result = checked
      ? await postJson('/art-consent', {project_id: project, text})
      : await api('/art-consent' + consentQuery(project), {method: 'DELETE'});
    if (project === state.projectId && version === consentVersion) consent = {...previous, text, ...result};
  } catch (error) {
    if (project === state.projectId && version === consentVersion) {
      consent = previous;
      ui.consentHint.textContent = 'Не удалось сохранить согласие: ' + error.message;
    }
  } finally {
    consentWrites.delete(project);
    if (project === state.projectId) {
      renderConsent();
      if (version !== consentVersion) loadConsent();
    }
  }
}

async function cancelSeries(seriesId) {
  if (!await confirmAction('Отмена серии', 'Отменить оставшиеся кадры серии? Готовые кадры сохранятся.')) return;
  try {
    const result = await postJson('/images/series/' + encodeURIComponent(seriesId) + '/cancel', {});
    toast('Отменено кадров: ' + result.cancelled.length);
    refreshQueue();
    loadGallery();
  } catch (error) { showError(error); }
}

async function download(item, name = 'image.png') {
  try {
    const url = URL.createObjectURL(await apiBlob('/media/' + encodeURIComponent(item.id) + '/' + name));
    const extension = name.endsWith('.json') ? '.json' : '.png';
    const anchor = el('a', {href: url, download: 'image-' + (item.media_result?.parameters?.seed ?? item.id.slice(0, 8)) + extension});
    document.body.append(anchor); anchor.click(); anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) { showError(error); }
}

async function openImage(item) {
  try {
    const blob = await apiBlob('/media/' + encodeURIComponent(item.id) + '/image.png');
    if (!gallery.some(entry => entry.id === item.id) || document.getElementById('image-preview')) return;
    const url = URL.createObjectURL(blob);
    const dialog = el('dialog', {id: 'image-preview', class: 'dialog dialog-wide preview-dialog',
      'aria-labelledby': 'image-preview-title'});
    dialog.append(el('div', {class: 'dialog-head'},
      el('h2', {class: 'card-title', id: 'image-preview-title', text: 'Предпросмотр PNG'}),
      el('button', {type: 'button', class: 'icon-btn', 'aria-label': 'Закрыть превью',
        onclick: () => dialog.close()}, icon('close'))),
    el('img', {src: url, alt: item.request}));
    dialog.addEventListener('close', () => { URL.revokeObjectURL(url); dialog.remove(); }, {once: true});
    document.body.append(dialog);
    dialog.showModal();
  } catch (error) { showError(error); }
}

function closeTrash() {
  trashVersion++;
  ui.trash.hidden = true;
  for (const url of trashThumbs.values()) URL.revokeObjectURL(url);
  trashThumbs.clear();
  ui.trash.replaceChildren();
}

async function loadTrash() {
  const version = ++trashVersion, project = state.projectId;
  const head = el('h2', {class: 'card-title', id: 'image-trash-title', text: 'Корзина'});
  ui.trash.replaceChildren(head, el('p', {class: 'hint', text: 'Загрузка…'}));
  try {
    const items = await api('/images/trash?' + projectQuery(new URLSearchParams()));
    if (version !== trashVersion || project !== state.projectId) return;
    for (const [id, url] of trashThumbs) {
      if (!items.some(item => item.id === id)) { URL.revokeObjectURL(url); trashThumbs.delete(id); }
    }
    ui.trash.replaceChildren(head, items.length
      ? el('div', {class: 'trash-images'}, items.map(item => trashItem(item, version)))
      : el('p', {class: 'empty', text: 'Корзина пуста.'}));
  } catch (error) {
    if (version === trashVersion) ui.trash.replaceChildren(head, el('p', {class: 'hint', text: error.message}));
  }
}

function trashItem(item, version) {
  const base = '/images/trash/' + encodeURIComponent(item.id);
  const frame = el('img', {alt: 'Миниатюра удалённого изображения', hidden: true});
  const restore = el('button', {type: 'button', class: 'btn btn-outline btn-small', text: 'Восстановить', disabled: true,
    onclick: async () => {
      restore.disabled = true;
      try {
        await postJson(base + '/restore', {});
        if (version !== trashVersion) return;
        selected = item.id;
        recordDraft('image');
        await Promise.all([loadTrash(), loadGallery()]);
        toast('Кадр восстановлен');
      } catch (error) {
        if (version === trashVersion) { showError(error); loadTrash(); }
      }
    }});
  const note = el('p', {class: 'hint', hidden: true, text: 'Файл недоступен.'});
  const show = url => { frame.src = url; frame.hidden = false; restore.disabled = false; };
  const known = trashThumbs.get(item.id);
  if (known) show(known);
  else apiBlob(base + '/thumbnail').then(blob => {
    if (version !== trashVersion) return;
    const url = URL.createObjectURL(blob);
    trashThumbs.set(item.id, url);
    show(url);
  }).catch(() => { if (version === trashVersion) note.hidden = false; });
  return el('article', {class: 'trash-image'}, frame, el('strong', {text: item.request}),
    el('span', {class: 'hint', text: 'Удалено ' + fmtDateTime(item.deleted_at)}),
    el('span', {class: 'hint', text: 'Очистка ' + fmtDateTime(item.expires_at)}), note, restore);
}

async function remove(item) {
  const project = state.projectId;
  if (!await confirmAction('Удаление кадра',
    'Переместить кадр в корзину на 30 дней? Копия, сохранённая в проекте, останется.')) return;
  try {
    await api('/media/' + encodeURIComponent(item.id) + '/image.png', {method: 'DELETE'});
    if (state.projectId !== project) return;
    galleryVersion++;
    gallery = gallery.filter(entry => entry.id !== item.id);
    const url = thumbs.get(item.id);
    if (url) { URL.revokeObjectURL(url); thumbs.delete(item.id); }
    renderGallery();
    if (!ui.trash.hidden) loadTrash();
    loadGallery();
  } catch (error) { showError(error); }
}

async function save(item) {
  const seed = item.media_result?.parameters?.seed;
  const filename = await askText('Сохранить в проект', 'Имя нового PNG в рабочей копии проекта', 'image-' + (seed ?? 'new') + '.png');
  if (!filename) return;
  try {
    await postJson('/media/' + encodeURIComponent(item.id) + '/save', {filename, artifact: 'image.png'});
    toast('Сохранено как ' + filename + '. В Windows попадёт после подтверждения переноса в разделе «Код».');
  } catch (error) { showError(error); }
}
