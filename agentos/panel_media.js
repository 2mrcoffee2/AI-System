'use strict';

let sceneReady = false, visionReady = false, configuredProviders = [], mediaCheck = 0;
let resultKey = '', resultPreview = null;
const references = new Map();

function clearReference(kind) {
  const previous = references.get(kind);
  if (previous) URL.revokeObjectURL(previous);
  references.delete(kind);
  $(kind + '-reference').value = '';
  $(kind + '-preview').removeAttribute('src');
  $(kind + '-preview').hidden = true;
  $(kind + '-remove').hidden = true;
}

for (const kind of ['scene', 'image']) {
  $(kind + '-remove').onclick = () => clearReference(kind);
  $(kind + '-reference').onchange = () => {
    const file = $(kind + '-reference').files[0];
    if (references.has(kind)) URL.revokeObjectURL(references.get(kind));
    references.delete(kind);
    $(kind + '-preview').removeAttribute('src');
    $(kind + '-preview').hidden = true;
    $(kind + '-remove').hidden = true;
    if (!file) return;
    if (!['image/png', 'image/jpeg'].includes(file.type) || file.size > 2000000) {
      clearReference(kind);
      showError('Выберите PNG или JPEG до 2 МБ.');
      return;
    }
    const url = URL.createObjectURL(file);
    references.set(kind, url);
    const preview = $(kind + '-preview');
    preview.onerror = () => {
      if (references.get(kind) !== url) return;
      clearReference(kind);
      showError('Браузер не смог прочитать изображение.');
    };
    preview.src = url;
    preview.hidden = false;
    $(kind + '-remove').hidden = false;
    showError('');
  };
}

for (const button of document.querySelectorAll('[data-domain]')) {
  button.onclick = async () => {
    if (domain === button.dataset.domain) return;
    domain = button.dataset.domain;
    if (typeof resetChat === 'function') resetChat();
    clearTask();
    clearMediaResult();
    for (const tab of document.querySelectorAll('[data-domain]')) {
      tab.setAttribute('aria-pressed', tab.dataset.domain === domain);
    }
    for (const section of document.querySelectorAll('[data-code]')) section.hidden = domain !== 'code';
    $('scene-form').hidden = domain !== 'scene';
    $('image-form').hidden = domain !== 'image';
    $('media-result').hidden = domain === 'code';
    $('history-title').textContent = {code: 'Кодовые задачи', scene: 'Сцены', image: 'Галерея и задачи'}[domain];
    $('media-heading').textContent = domain === 'scene' ? 'Предпросмотр и экспорт' : 'Результат изображения';
    $('task-filter').value = '';
    $('tasks').textContent = connected ? 'Загрузка…' : 'Подключитесь, чтобы увидеть задачи.';
    $('more-tasks').hidden = true;
    showError('');
    try { await Promise.all([refreshTasks(), refreshMediaControls(), refreshChats()]); } catch (error) { showError(error); }
  };
}

async function refreshMediaControls() {
  const version = ++mediaCheck;
  if (!connected || domain === 'code') return;
  if (domain === 'scene') {
    $('scene-create').disabled = true;
    $('scene-readiness').textContent = 'Проверка Docker и локальной Ollama…';
    const readiness = await api('/scene/capabilities');
    if (version !== mediaCheck || domain !== 'scene') return;
    sceneReady = readiness.image_available && readiness.coder && readiness.critic;
    visionReady = readiness.vision;
    $('scene-readiness').textContent = !readiness.image_available ?
      'Нужен установленный Docker-образ agentos-sandbox:3d. Команда сборки указана в docs/PANEL.md.' :
      !readiness.coder || !readiness.critic ? 'Нужны локальные роли coder и heavy для генерации и проверки.' :
      visionReady ? 'Docker и модели доступны. Фото обрабатывает локальная Ollama.' :
      'Доступна проверка геометрии. Для обработки фото и визуальной проверки нужна локальная роль vision.';
    $('scene-reference').disabled = !visionReady;
    $('scene-create').disabled = !sceneReady;
    return;
  }
  $('image-controls').hidden = true;
  $('image-readiness').textContent = 'Проверка настроенных адаптеров…';
  const result = await api('/images/providers');
  if (version !== mediaCheck || domain !== 'image') return;
  configuredProviders = result.providers;
  const select = $('image-provider');
  const selectedProvider = select.value;
  select.replaceChildren(new Option('Выберите провайдера', ''));
  for (const provider of configuredProviders) {
    const option = new Option(provider.name, provider.id);
    option.disabled = !provider.available ||
      (provider.external && projects.find(project => project.id === currentProject)?.privacy !== 'open');
    select.add(option);
  }
  if ([...select.options].some(option => option.value === selectedProvider && !option.disabled)) {
    select.value = selectedProvider;
  }
  const available = [...select.options].some(option => option.value && !option.disabled);
  $('image-controls').hidden = configuredProviders.length === 0;
  $('image-readiness').textContent = available ? 'Выберите провайдера и проверьте, куда поступят данные.' :
    configuredProviders.length ? (configuredProviders.find(p => p.capabilities?.message)?.capabilities.message ||
      'Для этого проекта нет доступного провайдера. Проверьте настройку адаптера и режим проекта.') :
    'Включите локальный ComfyUI в config.local.yaml. Инструкция в docs/COMFYUI.md.';
  updateImageProvider();
}

function updateImageProvider() {
  const provider = configuredProviders.find(item => item.id === $('image-provider').value);
  $('image-create').disabled = !provider;
  $('image-destination').textContent = provider ?
    (provider.external ? 'Передача внешнему провайдеру: ' : 'Локальная обработка: ') + provider.destination : '';
  $('image-reference-field').hidden = !provider?.accepts_reference;
  if (!provider?.accepts_reference) clearReference('image');
  $('comfy-options').hidden = provider?.id !== 'comfyui';
  if (provider?.id === 'comfyui') {
    const workflow = $('image-workflow'), previousWorkflow = workflow.value;
    workflow.replaceChildren();
    for (const value of provider.capabilities?.workflows || ['basic-v1']) workflow.add(new Option(value, value));
    if ([...workflow.options].some(option => option.value === previousWorkflow)) workflow.value = previousWorkflow;
    $('image-license').textContent = provider.capabilities?.license_notice ||
      'Установите checkpoint вручную и проверьте model card/лицензию. Agent-OS ничего не скачивает.';
    for (const [id, values] of [['image-checkpoint', provider.capabilities?.checkpoints || []],
                              ['image-sampler', provider.capabilities?.samplers || []]]) {
      const field = $(id), previous = field.value;
      field.replaceChildren();
      for (const value of values) field.add(new Option(value, value));
      if (values.includes(previous)) field.value = previous;
    }
  }
}

$('image-provider').onchange = updateImageProvider;
$('image-refresh').onclick = () => refreshMediaControls().catch(showError);

async function encodeReference(kind) {
  const file = $(kind + '-reference').files[0];
  if (!file) return {};
  if (file.size > 2000000 || !['image/png', 'image/jpeg'].includes(file.type)) {
    throw new Error('Выберите PNG или JPEG до 2 МБ.');
  }
  const encoded = await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(',', 2)[1]);
    reader.onerror = () => reject(new Error('Фото не удалось прочитать.'));
    reader.readAsDataURL(file);
  });
  return {reference: encoded, mime: file.type};
}

async function submitMedia(kind, path, fields) {
  const project = currentProject;
  const prompt = fields.prompt ?? $(kind + '-prompt').value.trim();
  const button = $(kind + '-create');
  button.disabled = true;
  try {
    const reference = await encodeReference(kind);
    if (domain !== kind || project !== currentProject) return;
    const task = await api(path, {method: 'POST', body: JSON.stringify({
      ...fields, ...reference, project_id: project, prompt, chat_id: currentChat
    })});
    if (domain !== kind || project !== currentProject) return;
    clearReference(kind);
    await refreshTasks();
    if (domain === kind && project === currentProject) await selectTask(task.id);
  } catch (error) { showError(error); }
  finally {
    button.disabled = kind === 'scene' ? !sceneReady : !$('image-provider').value;
  }
}

$('scene-create').onclick = () => {
  if (!sceneReady || $('scene-reference').files.length && !visionReady) return;
  const dimensions = $('scene-dimensions').value.trim();
  const sizes = dimensions ? dimensions.split(/\s+/).map(Number) : null;
  if (sizes && (sizes.length !== 3 || sizes.some(value => !Number.isFinite(value) || value <= 0))) {
    showError('Укажите три положительных размера в мм.');
    return;
  }
  return submitMedia('scene', '/scene/tasks', {
    backend: $('scene-backend').value, dimensions_mm: sizes,
    features: $('scene-features').value.split('\n').map(line => line.trim()).filter(Boolean)
  });
};

$('image-create').onclick = () => {
  const provider = configuredProviders.find(item => item.id === $('image-provider').value);
  if (!provider) return;
  const prompt = $('image-prompt').value.trim();
  const reference = $('image-reference').files[0];
  const confirmed = provider.external && confirm(
    'Передать в ' + provider.destination + '\n\nЗапрос: ' + prompt +
    (reference ? '\nРеференс: ' + reference.name : ''));
  if (provider.external && !confirmed) return;
  const options = {};
  if (provider.id === 'comfyui') {
    Object.assign(options, {checkpoint: $('image-checkpoint').value, workflow: $('image-workflow').value,
      negative_prompt: $('image-negative').value, width: Number($('image-width').value),
      height: Number($('image-height').value), steps: Number($('image-steps').value),
      sampler: $('image-sampler').value});
    if ($('image-seed').value) options.seed = Number($('image-seed').value);
    if (!$('image-adult-fictional').checked) {
      showError('Подтвердите допустимый сценарий вымышленных совершеннолетних персонажей.');
      return;
    }
  }
  return submitMedia('image', '/images/tasks', {provider: provider.id, confirmed, prompt, options,
    adult_fictional: $('image-adult-fictional').checked});
};

$('image-workflow').onchange = () => {
  if ($('image-workflow').value !== 'pony-v6-xl') return;
  $('image-width').value = 1024; $('image-height').value = 1024; $('image-steps').value = 25;
  $('image-sampler').value = 'euler_ancestral';
  $('image-license').textContent += ' Pony: CLIP skip 2, CFG 7. Проверьте LICENSE своего файла; реальная совместимость требует отдельной проверки.';
};

function clearMediaResult() {
  resultKey = '';
  if (resultPreview) URL.revokeObjectURL(resultPreview);
  resultPreview = null;
}

async function fetchArtifact(taskId, name) {
  const response = await fetch('/media/' + encodeURIComponent(taskId) + '/' + encodeURIComponent(name),
    {headers: {Authorization: 'Bearer ' + token}});
  if (!response.ok) throw new Error('Файл результата недоступен (HTTP ' + response.status + ').');
  return response.blob();
}

function renderMediaResult(task) {
  const result = task.media_result;
  const key = JSON.stringify([task.id, task.status, result]);
  if (resultKey === key) return;
  clearMediaResult();
  resultKey = key;
  const files = $('media-files');
  files.replaceChildren();
  if (!result) {
    $('media-meta').textContent = 'Результата пока нет.';
    return;
  }
  const description = {geometry_only: 'Геометрия проверена. Визуальная проверка не выполнена.',
    done: 'Результат готов.', agent_failed: 'Агент не подготовил сцену.',
    review_failed: 'Сцена не прошла проверку. Экспорт, если есть, требует проверки.'};
  $('media-meta').textContent = [description[result.status] || statusLabel(task.status), task.created,
    result.provider || result.backend, result.attempts ? 'Попыток: ' + result.attempts : '',
    result.dimensions ? result.dimensions.join(' × ') + ' · ' + result.format : ''].filter(Boolean).join(' · ');
  if (result.parameters && Object.keys(result.parameters).length) {
    const details = document.createElement('details');
    const summary = document.createElement('summary');
    summary.textContent = 'Параметры генерации';
    const parameters = document.createElement('pre');
    parameters.textContent = JSON.stringify(result.parameters, null, 2);
    details.append(summary, parameters);
    files.append(details);
  }
  if (!['done', 'failed'].includes(task.status)) return;
  for (const name of result.files) {
    const download = new ButtonAction('Скачать ' + name, async () => {
      const url = URL.createObjectURL(await fetchArtifact(task.id, name));
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = name;
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
    files.append(download);
    if (name.endsWith('.png')) {
      fetchArtifact(task.id, name).then(blob => {
        if (resultKey !== key || selected !== task.id || blob.type !== 'image/png') return;
        resultPreview = URL.createObjectURL(blob);
        const image = document.createElement('img');
        image.className = 'preview';
        image.alt = 'Предпросмотр результата';
        image.src = resultPreview;
        files.prepend(image);
      }).catch(error => { if (resultKey === key) showError(error); });
    }
    if (name === 'image.png') {
      files.append(new ButtonAction('Удалить из галереи', async () => {
        if (!confirm('Удалить этот файл из галереи? Копия в проекте сохранится.')) return;
        await api('/media/' + task.id + '/image.png', {method: 'DELETE'});
        if (selected === task.id) await refreshTask();
      }));
      if (projects.find(project => project.id === task.project_id)?.mode_sync === 'mirror') {
        files.append(new ButtonAction('Сохранить в проект', async () => {
          const filename = prompt('Имя нового PNG в рабочей папке проекта', 'image.png');
          if (!filename) return;
          await api('/media/' + task.id + '/save', {method: 'POST', body: JSON.stringify({filename})});
          $('media-meta').append(' · Сохранено как ' + filename);
        }));
      }
    }
  }
}

function ButtonAction(label, run) {
  const button = document.createElement('button');
  button.className = 'secondary';
  button.textContent = label;
  button.onclick = () => run().catch(showError);
  return button;
}
