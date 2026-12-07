// Версионированные параметры берутся из каталога и метаданных выбранной сцены.
import {api, el, postJson, state} from './panel.js';

export function mountSceneTemplates(root, onQueued, openScene, onControlsChanged) {
  const picker = el('select', {'aria-label':'Шаблон OpenSCAD'});
  const fields = el('div', {class:'grid-2'});
  const hint = el('p', {class:'hint'});
  const status = el('p', {class:'hint', role:'status'});
  const submit = el('button', {type:'submit', class:'btn btn-primary', text:'Создать по шаблону'});
  const reset = el('button', {type:'button', class:'btn btn-outline btn-small', text:'Сбросить параметры'});
  const fresh = el('button', {type:'button', class:'btn btn-outline btn-small', text:'Новый экземпляр'});
  const parent = el('button', {type:'button', class:'btn btn-outline btn-small', text:'Открыть исходную сцену'});
  const form = el('form', {class:'card scene-form-card scene-template-card', hidden:true},
    el('h2', {class:'card-title', text:'Параметры модели · шаблон'}), picker, fields, hint, status,
    el('div', {class:'actions'}, submit, reset, fresh, parent));
  root.append(form);

  let templates = [];
  let loading;
  let context = {};
  let picked;
  let asNew = false;
  let pending = false;
  const id = entry => entry.id + ':' + entry.version;
  const match = record => record && templates.find(entry => id(entry) === id(record));
  const original = () => asNew ? null : context.record;
  const canRebuild = () => !form.hidden && !pending && context.ready && context.task?.status === 'done'
    && Boolean(match(original()));

  function buttons() {
    submit.textContent = original() ? 'Пересобрать модель' : 'Создать по шаблону';
    submit.disabled = !picked || pending || !context.ready || Boolean(original() && !canRebuild());
    reset.disabled = !picked || pending;
    picker.disabled = pending || Boolean(original());
    fresh.hidden = !original();
    parent.hidden = !context.record?.parent_task_id;
  }

  function resetFields() {
    fields.replaceChildren(...Object.entries(picked?.schema.properties || {}).map(([key, spec]) => {
      const label = spec.title + (spec.unit ? ', ' + spec.unit : '');
      if (spec.type === "string") return el("label", {class:"field"}, el("span", {text:label}),
        el("input", {type:"text", name:key, required:true, maxlength:24,
          value:original()?.parameters[key] ?? spec.default}));
      return el('label', {class:'field'}, el('span', {text:label}),
        el('input', {type:'number', name:key, min:spec.minimum, max:spec.maximum, step:spec.type === 'integer' ? '1' : 'any', required:true,
          value:original()?.parameters[key] ?? spec.default, title:`${spec.minimum}–${spec.maximum}`}),
        el('small', {class:'hint', text:`${spec.minimum}–${spec.maximum}`}));
    }));
    hint.textContent = picked?.hint || '';
    buttons();
  }

  function sync(task, engine, ready) {
    const record = task?.scene_status?.template || task?.media_result?.template;
    const key = JSON.stringify([state.projectId, task?.id, record, engine]);
    const changed = key !== context.key;
    context = {key, task, project:state.projectId, record, engine, ready};
    form.hidden = !templates.length || !['openscad', 'auto'].includes(engine);
    if (changed) {
      asNew = pending = false;
      picked = match(record);
      picker.value = picked ? id(picked) : '';
      status.textContent = '';
      resetFields();
    }
    buttons();
  }

  async function load() {
    if (!state.connected || templates.length || loading) return;
    loading = api('/scene/templates?expanded=true', {isolated:true});
    try {
      templates = await loading;
      picker.replaceChildren(el('option', {value:'', text:'Выберите шаблон'}),
        ...templates.map(entry => el('option', {value:id(entry), text:entry.title + ' · v' + entry.version})));
      const {task, engine, ready} = context;
      context.key = null;
      sync(task, engine, ready);
      onControlsChanged();
    } catch { /* Обычные сцены доступны и без каталога. */ }
    finally { loading = null; }
  }

  picker.onchange = () => { picked = templates.find(entry => id(entry) === picker.value); resetFields(); };
  reset.onclick = resetFields;
  fresh.onclick = () => { asNew = true; status.textContent = ''; resetFields(); onControlsChanged(); };
  parent.onclick = () => openScene(context.record.parent_task_id);
  form.onsubmit = async event => {
    event.preventDefault();
    if (submit.disabled) return;
    const {key, project, task} = context;
    const rebuild = Boolean(original());
    const parameters = Object.fromEntries([...fields.querySelectorAll('input')].map(input => [input.name, input.type === 'text' ? input.value : input.valueAsNumber]));
    pending = true;
    buttons();
    onControlsChanged();
    status.textContent = 'Постановка в очередь…';
    try {
      const url = rebuild ? '/scene/tasks/' + encodeURIComponent(task.id) + '/rebuild' : '/scene/template-tasks';
      const input = {project_id:project, parameters,
        ...(!rebuild && {template_id:picked.id, template_version:picked.version})};
      const created = await postJson(url, input);
      if (context.key === key && project === state.projectId && state.section === 'scene' && state.view === 'section')
        onQueued(created.id);
    } catch (error) {
      if (context.key === key) status.textContent = error.message;
    } finally {
      if (context.key === key) { pending = false; buttons(); onControlsChanged(); }
    }
  };
  return {sync, load, canRebuild, rebuild:() => { if (canRebuild()) form.requestSubmit(); }};
}
