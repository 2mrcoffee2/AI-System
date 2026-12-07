// Исходник показывается как текст, а скачивается в исходных байтах.
import {apiBlob, el, icon} from './panel.js';

function artifactUrl(task, source) {
  if (!['model.scad', 'model.blend'].includes(source?.name) || typeof source.download_url !== 'string'
      || !source.download_url.startsWith('/media/')) return null;
  const url = new URL(source.download_url, location.origin);
  if (url.origin !== location.origin || url.hash || url.pathname !== '/media/' + encodeURIComponent(task.id) + '/' + source.name) return null;
  const fields = [...url.searchParams];
  if (task.project_id ? fields.length !== 1 || fields[0][0] !== 'project_id' || fields[0][1] !== task.project_id
    : fields.length !== 0) return null;
  return url.pathname + url.search;
}

const sourceMessages = {
  source_not_verified: 'Подтверждённый исходник отсутствует.',
  not_completed: 'Исходник будет доступен после принятия результата сцены.',
  not_openscad: 'Исходник OpenSCAD недоступен для этого движка.',
};

export function mountSceneSource(root, saveBlob) {
  const title = el('span', {text:'Сгенерированный OpenSCAD'});
  const status = el('p', {class:'hint scene-source-status', role:'status'});
  const code = el('code');
  const preview = el('pre', {class:'scene-source-preview', tabindex:0, 'aria-label':'Текст исходника OpenSCAD', hidden:true}, code);
  const download = el('button', {type:'button', class:'btn btn-outline btn-small', text:'Скачать SCAD', disabled:true});
  const retry = el('button', {type:'button', class:'btn btn-outline btn-small', text:'Повторить загрузку', hidden:true});
  const rebuild = el('button', {type:'button', class:'btn btn-outline btn-small', disabled:true, text:'Пересобрать'});
  const note = el('p', {class:'hint scene-source-note'});
  root.append(el('div', {class:'card-head'},
    el('h2', {class:'card-title'}, icon('code', 14), title),
    el('div', {class:'actions'}, retry, download, rebuild)), status, preview, note);
  let selection;

  async function load(current) {
    preview.hidden = true;
    retry.hidden = true;
    status.textContent = 'Загрузка исходника…';
    try {
      const blob = await apiBlob(current.url, current.options);
      const text = await blob.text();
      if (selection !== current || current.options.signal?.aborted) return;
      code.textContent = text;
      preview.hidden = false;
      status.textContent = 'Исходник доступен.';
    } catch (error) {
      if (selection !== current || current.options.signal?.aborted) return;
      status.textContent = error.status === 404 ? 'Исходник больше недоступен.' : 'Не удалось загрузить исходник.';
      retry.hidden = false;
    }
  }

  return (task, signal, onRebuild) => {
    const result = task?.media_result;
    rebuild.disabled = !onRebuild;
    rebuild.onclick = onRebuild;
    note.textContent = onRebuild ? 'Пересборка использует значения из карточки параметров и создаёт новую задачу.'
      : result?.template ? 'Пересборка требует готового результата и доступного шаблона OpenSCAD.'
        : 'Для этой сцены нет поддерживаемой схемы пересборки.';
    const source = result?.source;
    const blender = result?.backend === 'blender';
    const url = source?.status === 'available' ? artifactUrl(task, source) : null;
    const reason = Object.hasOwn(sourceMessages, source?.reason) ? sourceMessages[source.reason] : null;
    const message = !task ? 'Выберите сцену, чтобы увидеть исходник.'
      : blender ? url ? 'Редактируемая сцена Blender доступна.' : sourceMessages.not_openscad
        : url ? '' : source?.status === 'available' ? 'Ссылка на исходник этой сцены недоступна.'
          : reason || 'Для этого результата сведений об исходнике нет.';
    const key = JSON.stringify([task?.id, task?.project_id, url, source?.sha256, message]);
    if (selection?.key === key && selection.options.signal === signal) return;
    const current = {key, url, options:{signal, redirect:'error', isolated:true}};
    selection = current;
    title.textContent = blender ? 'Сценарий Blender' : 'Сгенерированный OpenSCAD';
    download.textContent = blender && url ? 'Скачать .blend' : 'Скачать SCAD';
    code.textContent = '';
    preview.hidden = retry.hidden = true;
    preview.scrollTop = preview.scrollLeft = 0;
    download.disabled = !url;
    status.textContent = message;
    if (!url) return;
    retry.onclick = () => load(current);
    download.onclick = async () => {
      download.disabled = true;
      try {
        const blob = await apiBlob(url, current.options);
        if (selection === current && !signal?.aborted) saveBlob(blob, source.name);
      } catch {
        if (selection === current && !signal?.aborted) status.textContent = 'Не удалось скачать исходник.';
      } finally {
        if (selection === current) download.disabled = false;
      }
    };
    if (!blender) void load(current);
  };
}
