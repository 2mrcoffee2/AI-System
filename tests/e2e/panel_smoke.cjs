// Смоук панели 2.0 в настоящем браузере на подставном API (без backend, Docker и Ollama).
// Запуск: cd tests/e2e && npm install && node panel_smoke.cjs [--screenshots]
// Браузер: установленный Microsoft Edge или Chrome (channel), загрузка браузеров Playwright не нужна.
'use strict';
const fs = require('fs');
const path = require('path');
const {chromium} = require('playwright-core');

const ROOT = path.resolve(__dirname, '..', '..');
const AGENTOS = path.join(ROOT, 'agentos');
const SHOTS = path.join(ROOT, 'docs', 'panel-screenshots');
const ORIGIN = 'http://127.0.0.1:18765';
const TOKEN = 'smoke-token';
const failures = [];
const check = (condition, message) => { if (!condition) failures.push(message); console.log((condition ? 'ok   ' : 'FAIL ') + message); };

function cubeStl() {
  const v = [[0, 0, 0], [30, 0, 0], [30, 20, 0], [0, 20, 0], [0, 0, 10], [30, 0, 10], [30, 20, 10], [0, 20, 10]];
  const faces = [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]];
  const buffer = Buffer.alloc(84 + faces.length * 50);
  buffer.writeUInt32LE(faces.length, 80);
  faces.forEach((face, i) => face.forEach((index, j) => v[index].forEach((value, k) => buffer.writeFloatLE(value, 84 + i * 50 + 12 + j * 12 + k * 4))));
  return buffer;
}
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==', 'base64');
const now = new Date('2026-11-18T10:00:00Z').toISOString();
const at = seconds => new Date(Date.parse(now) + seconds * 1000).toISOString();

/** Изменяемое состояние подставного API. */
function world() {
  return {
    online: true, projects: true, codeStatus: 'awaiting_approval', errorType: null, comfy: true,
    calls: [], syncApplied: false, drafts: {}, consent: {}, consentPosts: [], created: null,
  };
}

const projectsList = w => !w.projects ? [] : [
  {id: 'shop', name: 'shop', windows_path: 'D:\\Projects\\shop', wsl_path: '/home/u/.local/share/agentos/projects/shop', mode_sync: 'mirror', privacy: 'confidential', created: now, archived: 0, active_tasks: 1, available: true, sync: 'ready'},
  {id: 'game', name: 'game-assets', windows_path: 'D:\\Art\\game-assets', wsl_path: '/mnt/d/Art/game-assets', mode_sync: 'direct', privacy: 'open', created: now, archived: 0, active_tasks: 0, available: true, sync: 'direct'},
  {id: 'printer', name: 'printer-parts', windows_path: 'D:\\3D\\printer-parts', wsl_path: '/home/u/x', mode_sync: 'mirror', privacy: 'confidential', created: now, archived: 0, active_tasks: 0, available: true, sync: 'ready'},
];

function codeTask(w) {
  const base = {id: 't1code', request: 'Добавь экспорт заказов в CSV с тестами', criteria: 'pytest проходит', created: now, project_id: 'shop', kind: 'code', chat_id: null, archived: 0, status: w.codeStatus, last_activity: at(260), plan: '1. Найти модель заказов\n2. Написать экспорт\n3. Тесты', report: null};
  if (w.codeStatus === 'awaiting_approval') base.approvals = [{approval_id: 'ap1', name: 'run_command', arguments: {cmd: 'pip install pandas==2.2.3'}, created: at(240), age_s: 300, reapprove_in_s: 86100}];
  else base.approvals = [];
  if (w.codeStatus === 'queued') base.queue = {reason: 'active_task', blocker: {id: 'other123456', status: 'running', project_id: 'shop', kind: 'code'}, last_poll_at: at(250)};
  if (w.codeStatus === 'error') base.error_type = w.errorType || 'OllamaUnavailable';
  if (w.codeStatus === 'done') base.report = '# REPORT\n\nЭкспорт заказов готов. Тесты: 6 passed.';
  if (w.codeStatus === 'running') base.current_action = {stage: 'tool', step: 3, tool: 'run_command'};
  return base;
}
const steps = w => [
  {id: 'a1', title: 'План', meta: 'coder', outcome: 'done', started: at(2), ended: at(30)},
  {id: 'a2', title: 'Ход модели · шаг 1', meta: 'coder · → read_file', outcome: 'done', started: at(31), ended: at(60)},
  {id: 'a3', title: 'Запись файла', meta: 'coder · write_file · shop/export.py', outcome: 'done', started: at(61), ended: at(62)},
  {id: 'a4', title: 'Команда в песочнице', meta: 'run_command · pytest -q', outcome: w.codeStatus === 'error' ? 'failed' : 'done', started: at(63), ended: at(90)},
  ...(w.codeStatus === 'awaiting_approval' ? [{id: 'a5', title: 'Команда в песочнице', meta: 'run_command · pip install pandas==2.2.3', outcome: 'waiting', started: at(240), ended: at(240)}] : []),
  ...(w.codeStatus === 'running' ? [{id: 'a6', title: 'Команда в песочнице', meta: 'run_command · pytest -q', outcome: 'running', started: at(250), ended: null}] : []),
];
const syncPlan = {digest: 'd1', changes: [
  {path: 'shop/export.py', action: 'add', diff: '+++ Копия/shop/export.py\n+import csv\n+def export(orders):\n+    pass\n'},
  {path: 'shop/models.py', action: 'modify', diff: '--- Windows/shop/models.py\n+++ Копия/shop/models.py\n@@ -1 +1 @@\n-old\n+new\n'},
  {path: 'old_report.txt', action: 'delete', diff: '--- Windows/old_report.txt\n-устарело\n'},
]};
const services = w => [
  {id: 'ollama', name: 'Ollama', state: 'ok', detail: 'работает', fix: null, command: null},
  {id: 'docker', name: 'Docker', state: 'ok', detail: 'работает', fix: null, command: null},
  {id: 'sandbox', name: 'Образы песочницы', state: 'ok', detail: 'собраны', fix: null, command: null},
  w.statusTimeout ? {id: 'image_3d', name: 'Образ 3D', state: 'unknown', detail: 'проверяется', reason: 'timeout',
    checked_at: now, latency_ms: 8000, last_known: {state: 'ok', detail: 'собран', checked_at: now}}
    : {id: 'image_3d', name: 'Образ 3D', state: 'failed', detail: 'не собран', fix: 'Соберите образы, включая agentos-sandbox:3d', command: 'cd ~/agent-os && source .venv/bin/activate && agentos sandbox build --all'},
  w.comfy ? {id: 'comfyui', name: 'ComfyUI', state: 'ok', detail: 'работает', fix: null, command: null}
    : {id: 'comfyui', name: 'ComfyUI', state: 'warn', detail: 'выключен', fix: 'Запустите ComfyUI и включите comfyui.enabled', command: null},
  {id: 'vision', name: 'Vision-модель', state: 'warn', detail: 'не установлена', fix: 'Загрузите модель', command: 'ollama pull qwen3-vl:4b'},
];
const imageTasks = [
  {id: 'img1', request: 'Рыцарь в доспехах, масляная живопись', status: 'done', created: now, project_id: 'game', kind: 'image', media_result: {status: 'done', files: ['image.png'], provider: 'comfyui', parameters: {seed: 418230, steps: 25, checkpoint: 'pony.safetensors'}}},
  {id: 'img2', request: 'Рыцарь в доспехах, масляная живопись', status: 'done', created: now, project_id: 'game', kind: 'image', media_result: {status: 'done', files: ['image.png'], provider: 'comfyui', parameters: {seed: 418231}}},
  {id: 'img3', request: 'Рыцарь в доспехах, масляная живопись', status: 'running', created: now, project_id: 'game', kind: 'image', media_result: null, current_action: {stage: 'generate'}},
];
const timedOutFrame = {...imageTasks[2], request: 'Отказ проверки изображения', status: 'failed',
  image_failure: {code: 'review_unavailable', message: 'Проверяющая модель не ответила вовремя.'}};
const frames = w => w.completeFrame ? [...imageTasks.slice(0, 2), {
  ...imageTasks[2], status: 'done', media_result: {status: 'done', files: ['image.png'], parameters: {seed: 418232}},
}] : w.reviewTimeout ? [...imageTasks.slice(0, 2), timedOutFrame] : imageTasks;
const sceneTask = {id: 'sc1', request: 'Кронштейн 30×20×10 мм', status: 'done', created: now, project_id: 'printer', kind: 'scene', approvals: [], media_result: {status: 'geometry_only', files: ['model.stl', 'preview.png'], backend: 'openscad', attempts: 2, visual_review: false}};
const secondScene = {...sceneTask, id: 'sc2', request: 'Вторая модель для проверки выбора'};
const SCAD = Buffer.from('// Кириллица\r\n\t// <img src=x onerror="alert(1)">\r\n// \u0001' + 'x'.repeat(5000));
const sourceUrl = '/media/sc1/model.scad?project_id=printer';

function json(route, body, status = 200) {
  return route.fulfill({status, contentType: 'application/json', body: JSON.stringify(body)});
}

async function handle(route, w) {
  const request = route.request();
  const url = new URL(request.url());
  const p = url.pathname, method = request.method();
  if (p === '/' || p.startsWith('/static/')) {
    const file = p === '/' ? path.join(AGENTOS, 'panel.html') : path.join(AGENTOS, 'static', ...p.slice(8).split('/'));
    const type = file.endsWith('.woff2') ? 'font/woff2' : file.endsWith('.css') ? 'text/css' : file.endsWith('.js') ? 'text/javascript' : 'text/html';
    return route.fulfill({status: 200, contentType: type + '; charset=utf-8', body: fs.readFileSync(file),
      headers: {'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob:; connect-src 'self'; object-src 'none'"}});
  }
  if (!w.online) return route.abort('connectionrefused');
  if (request.headers().authorization !== 'Bearer ' + TOKEN) return json(route, {detail: 'Нужен токен панели'}, 401);
  w.calls.push(method + ' ' + p + url.search);
  const kind = url.searchParams.get('kind');
  if (p === '/images/gallery' && w.galleryRouteMissing) return json(route, {detail: 'Not Found'}, 404);
  if (p === '/images/gallery') return json(route, url.searchParams.get('project_id') === 'game'
    ? frames(w).filter(item => !w.trashed?.has(item.id)) : []);
  if (p === '/images/trash') return json(route, url.searchParams.get('project_id') === 'game'
    ? imageTasks.filter(item => w.trashed?.has(item.id)).map(item => ({id: item.id, request: item.request,
      deleted_at: now, expires_at: at(30 * 86400)})) : []);
  if (p === '/images/trash/img1/thumbnail') return route.fulfill({status: 200, contentType: 'image/png', body: PNG});
  if (p === '/images/trash/img1/restore') { w.trashed.delete('img1'); return json(route, {ok: true}); }
  const project = url.searchParams.get('project_id');
  if (p === '/status') return json(route, {backend: 'ok', ollama: 'доступна'});
  if (p === '/status/roles') return json(route, {coder: true, fast: true, heavy: true, vision: false});
  if (p === '/preferences') return json(route, {roles: {coder: {model: 'qwen2.5-coder:7b'}}, cloud_enabled: false, sandbox: 'docker', secrets_configured: {AGENTOS_PANEL_TOKEN: true}});
  if (p === '/worker') return json(route, {alive: true, state: 'busy', counts: {running: 1, queued: 2}});
  if (p === '/system/status') return json(route, {services: services(w), checked_at: now});
  if (p === '/system/stats') {
    return json(route, w.stats ? {tasks: 4, outcomes: {done: 3, verify_failed: 1}, success_rate: 0.75,
      duration_median_s: 312.4, tokens_per_task: 18250, retries_per_task: 0.5, strategy_changes: 1,
      stages: {plan: {title: 'план', median_s: 33.6, total_s: 140.2, tasks: 4},
        model: {title: 'ход модели', median_s: 95.1, total_s: 402.7, tasks: 4}},
      roles: {coder: {calls: 21, prompt_tokens: 60400, completion_tokens: 12600, model_s: 455.3}}}
      : {tasks: 0, outcomes: {}, success_rate: null, duration_median_s: null, tokens_per_task: null,
        retries_per_task: null, strategy_changes: 0, stages: {}, roles: {}});
  }
  if (p === '/art-consent') {
    const key = project || route.request().postDataJSON()?.project_id || 'none';
    if (method === 'POST' && w.failConsent) return json(route, {detail: 'Проверочный сбой'}, 503);
    if (method === 'POST') { w.consent[key] = true; w.consentPosts.push(route.request().postDataJSON()?.project_id ?? null); }
    if (method === 'DELETE') w.consent[key] = false;
    return json(route, {project_id: project, confirmed: Boolean(w.consent[key]),
      confirmed_at: w.consent[key] ? '2026-11-19T00:00:00Z' : null,
      text: 'Персонажи в запросах изображений этого проекта — вымышленные совершеннолетние.'});
  }
  if (p === '/stacks') {
    return json(route, {default: 'python', templates: ['empty', 'node', 'unity', 'csharp', 'python'],
      stacks: [{name: 'node', title: 'Node.js'}, {name: 'build-tools', title: 'C/C++, Rust (build-tools)'},
        {name: 'unity', title: 'Unity (C#)'}, {name: 'csharp', title: 'C# (.NET)'}, {name: 'python', title: 'Python'}],
      planned: [{name: 'cpp', title: 'C++', note: 'позже'}],
      unity: {version: '2022.3', references: {source: 'stubs', title: 'упрощённые заглушки UnityEngine Agent-OS',
        detail: 'unity.managed_path не задан в config.local.yaml', configured: false, game_behavior_checked: false}}});
  }
  const draftRoute = /^\/projects\/([^/]+)\/ui-state(?:\/([^/]+))?$/.exec(p);
  if (draftRoute) {
    const [, id, section] = draftRoute;
    w.drafts[id] ||= {};
    if (method === 'PUT') w.drafts[id][section] = route.request().postDataJSON();
    return json(route, method === 'PUT' ? {saved: true} : w.drafts[id]);
  }
  if (p === '/activity') return json(route, {running: [], recent: [], approvals: w.activity ? [{...codeTask(w),
    status: 'awaiting_approval', project_name: 'shop', approval_id: 'ap1', stage: 'run_command', age_s: 10}] : [],
    queued: w.activity ? [{id: 'waiting', project_id: 'shop', kind: 'image', project_name: 'shop',
      waiting: {text: 'Ждёт вашего подтверждения задачи t1code'}}] : []});
  if (p === '/activity/events') return route.fulfill({status: 200, contentType: 'text/event-stream',
    body: 'event: activity\ndata: ' + JSON.stringify({running: [], recent: [], queued: w.activity ? [{id: 'waiting',
      project_id: 'shop', kind: 'image', project_name: 'shop', waiting: {text: 'Ждёт вашего подтверждения задачи t1code'}}] : [],
    approvals: w.activity ? [{...codeTask(w), status: 'awaiting_approval', project_name: 'shop', approval_id: 'ap1',
      stage: 'run_command', age_s: 10}] : []}) + '\n\n'});
  if (p === '/fs/check') return json(route, {exists: true, allowed: true, path: 'D:\\Projects\\temp', wsl_path: '/mnt/d/projects/temp'});
  if (p === '/projects' && method === 'POST') {
    const body = route.request().postDataJSON();
    w.temp = {id: 'tmp', name: body.name, description: '', stack: 'python', preset: '', windows_path: body.path,
      mode_sync: body.mode, privacy: 'confidential', archived: 0};
    return json(route, w.temp);
  }
  if (p === '/projects' && method === 'GET') return json(route, [...projectsList(w),
    ...(w.temp && (!w.temp.archived || url.searchParams.has('include_archived')) ? [w.temp] : [])]);
  if (p === '/projects/tmp' && method === 'PATCH') { Object.assign(w.temp, route.request().postDataJSON()); return json(route, w.temp); }
  if (p === '/projects/tmp' && method === 'DELETE') { w.temp = null; return json(route, {ok: true}); }
  if (p === '/projects/tmp') return json(route, w.temp);
  if (p === '/projects/tmp/overview') return json(route, {...w.temp, sync_status: 'копия синхронизирована',
    counts: {tasks: 0, images: 0}, recent: [], activity_at: null});
  if (p === '/projects/tmp/archive') { w.temp.archived = 1; return json(route, w.temp); }
  if (/^\/projects\/[^/]+\/use$/.test(p)) return json(route, {});
  if (p === '/projects/shop/changes' && w.missingSync) return json(route, {code: 'project_path_missing',
    detail: 'Папка проекта недоступна: проверьте, что диск подключён и путь существует'}, 404);
  if (p === '/projects/shop/changes' && method === 'GET') return json(route, w.syncApplied ? {digest: 'd2', changes: []} : syncPlan);
  if (p === '/projects/shop/changes' && method === 'POST') { w.syncApplied = true; return json(route, {applied: 2, conflicts: ['shop/models.py'], declined: false}); }
  if (/^\/projects\/[^/]+\/changes$/.test(p)) return json(route, {digest: 'e', changes: []});
  if (/^\/projects\/[^/]+\/files$/.test(p)) return json(route, {path: '', entries: ['README.md', 'shop', 'tests']});
  if (p === '/projects/game/memory/n1' && method === 'DELETE') { w.noteDeleted = true; return json(route, {ok: true}); }
  if (/^\/projects\/[^/]+\/memory$/.test(p)) return json(route, {enabled: false,
    notes: w.dialogCases && p === '/projects/game/memory' && !w.noteDeleted
      ? [{id: 'n1', content: 'Проверочная заметка', source: 'user', updated: now}] : []});
  if (p === '/chats' && method === 'GET') return json(route, w.studioChat && project === 'shop'
    ? [{id:'studio-chat', title:'Диалог мастерской', updated:now}] : []);
  if (p === '/chats/studio-chat') return json(route, {messages:[
    {role:'user', content:'Проверить параметры экспорта', created:now},
    ...((w.studioMessages || []).map(content => ({role:'user', content, created:now}))),
  ], tasks:[]});
  if (p === '/chats/studio-chat/messages' && method === 'POST') {
    (w.studioMessages ||= []).push(request.postDataJSON().content);
    return json(route, {id:'message'}, 201);
  }
  if (p === '/evals') return json(route, []);
  if (p === '/tasks/t1code/queue' && method === 'DELETE') { w.codeStatus = 'cancelled'; return json(route, {ok: true}); }
  if (p === '/tasks/t1code/history' && method === 'DELETE') { w.taskArchived = true; return json(route, {ok: true}); }
  if (p === '/tasks/t1code/cancel' && method === 'POST') { w.codeStatus = 'cancelled'; return json(route, {ok: true}); }
  if (p === '/tasks' && method === 'GET') {
    if (kind === 'code' && project === 'shop') return json(route, url.searchParams.get('status') === 'done' ? [] : [codeTask(w)]);
    if (kind === 'code' && project === 'game' && w.created) return json(route, [w.created]);
    if (kind === 'image' && project === 'game') return json(route, frames(w));
    if (kind === 'scene' && project === 'printer') return json(route, w.secondScene ? [sceneTask, secondScene] : [sceneTask]);
    return json(route, []);
  }
  if (p === '/tasks' && method === 'POST') {
    w.created = {...route.request().postDataJSON(), id: 'smoke-new', kind: 'code', status: 'queued', created: now};
    return json(route, {id: w.created.id}, 201);
  }
  if (p === '/tasks/smoke-new') return json(route, w.created);
  if (p === '/tasks/t1code') return json(route, codeTask(w));
  if (p === '/tasks/t1code/steps') return json(route, steps(w));
  if (p === '/tasks/t1code/changes') return json(route, {diff: '+++ b/shop/export.py\n+import csv\n', report: w.codeStatus === 'done' ? '# REPORT' : null});
  if (p === '/tasks/t1code/journal') return json(route, [{sequence: 1, timestamp: now, component: 'state', payload: '{"status": "queued"}'}]);
  if (p === '/tasks/t1code/approve') {
    if (w.staleApproval) return json(route, {detail: 'Файлы проекта изменились после запроса. Задача запросит подтверждение заново.'}, 409);
    return json(route, {ok: true});
  }
  if (p.endsWith('/events')) {
    const id = p.split('/')[2];
    return route.fulfill({status: 200, contentType: 'text/event-stream', body: 'id: 1\nevent: update\ndata: ' + JSON.stringify({sequence: 1, task_id: id, timestamp: now, component: 'state', payload: '{"status":"running"}'}) + '\n\n'});
  }
  const image = frames(w).find(item => p === '/tasks/' + item.id);
  if (image && w.trashed?.has(image.id)) return json(route, {...image, media_result: {...image.media_result, files: []}});
  if (image) return json(route, w.dialogCases ? {...image, series: {id: 'series-test', index: 0, size: 3}} : image);
  if (p === '/tasks/sc1') return json(route, w.scadSource ? {...sceneTask, media_result:{...sceneTask.media_result,
    source:{status:'available', name:'model.scad', download_url:w.scadUrl || sourceUrl}}} : sceneTask);
  if (p === '/media/sc1/model.scad') {
    if (url.search !== '?project_id=printer') return json(route, {detail:'Другой проект'}, 404);
    w.onScadRequest?.();
    if (w.scadGate) await w.scadGate;
    if (w.scadError) return json(route, {detail:'Тестовый сбой'}, w.scadError);
    return route.fulfill({status:200, contentType:'application/octet-stream', body:SCAD});
  }
  if (p === '/tasks/sc2') {
    if (w.sceneGate) await w.sceneGate;
    return json(route, secondScene);
  }
  if (p === '/media/sc2/model.stl') {
    const model = cubeStl();
    model.write('model-sc2');
    return route.fulfill({status: 200, contentType: 'application/octet-stream', body: model});
  }
  if (p === '/media/sc1/model.stl') return route.fulfill({status: 200, contentType: 'application/octet-stream', body: cubeStl()});
  if (p === '/media/sc1/preview.png') return route.fulfill({status: 200, contentType: 'image/png', body: PNG});
  if (p === '/images/series/series-test/cancel' && method === 'POST') return json(route, {cancelled: ['img3']});
  if (p === '/media/img1/image.png' && method === 'DELETE') {
    (w.trashed ||= new Set()).add('img1');
    return json(route, {ok: true});
  }
  if (/^\/media\/[^/]+\/(image|preview)\.png$/.test(p)) return route.fulfill({status: 200, contentType: 'image/png', body: PNG});
  if (p === '/images/generate' && method === 'POST') {
    const body = route.request().postDataJSON();
    if (body.provider === 'external-test') { w.externalBody = body; return json(route, {id: 'external-task'}, 201); }
    w.imageBody = body;
    return json(route, {id: 'smoke-image'}, 201);
  }
  if (p === '/images/compose') {
    w.composeBody = route.request().postDataJSON();
    if (w.composeBlocked) return json(route, {detail: 'Запрос заблокирован проверкой'}, 403);
    if (w.composeBody.description.includes('рыцаря') && !w.composeOffline) {
      return json(route, {prompt: 'score_9, score_8_up, score_7_up, knight, soft lighting, oil painting',
        negative_prompt: 'child, loli, shota, underage, young', width: 832, height: 1216, steps: 25});
    }
    if (w.composeOffline) return json(route, {detail: 'Ollama недоступна. Введите запрос вручную.'}, 503);
    return json(route, {prompt: 'lighthouse, fog', negative_prompt: 'blurry', width: 1024, height: 1024, steps: 25});
  }
  if (p === '/images/prompts') {
    return json(route, {project_id: project, prompts: [
      {prompt: 'старый маяк в тумане', provider: 'comfyui', count: 2, last_used: now,
        options: {checkpoint: 'sdxl_base.safetensors', width: 1024, height: 1024, steps: 30, sampler: 'euler', negative_prompt: 'люди'}}]});
  }
  if (p === '/scene/capabilities') return json(route, {docker_image: 'agentos-sandbox:3d', image_available: true, coder: true, critic: true, vision: Boolean(w.sceneVision)});
  if (p === '/scene/tasks' && method === 'POST') return json(route, {id:'sc2'}, 201);
  if (p === '/images/providers' && w.dialogCases) return json(route, {providers: [
    {id: 'external-test', name: 'Внешний тестовый сервис', destination: 'images.example.test', external: true, available: true},
  ]});
  if (p === '/images/providers') {
    return json(route, {providers: w.comfy ? [{id: 'comfyui', name: 'ComfyUI · локально', destination: '127.0.0.1', external: false, accepts_reference: false, available: true,
      capabilities: {online: true, checkpoints: ['ponyDiffusionV6XL.safetensors', 'sdxl_base.safetensors'], samplers: ['euler', 'euler_ancestral'], workflows: ['basic-v1', 'sdxl-pony-v1'],
        presets: [
          {name: 'pony-v6-xl', title: 'Pony V6 XL: базовый', match: 'ponydiffusionv6', workflow: 'sdxl-pony-v1', sizes: [[832, 1216]], steps: 25, sampler: 'euler_ancestral', cfg: 7, prefix: 'score_9', negative: 'score_4', style: '', auto: true},
          {name: 'pony-landscape', title: 'Pony: пейзаж', match: 'ponydiffusionv6', workflow: 'sdxl-pony-v1', sizes: [[1216, 832]], steps: 25, sampler: 'euler_ancestral', cfg: 7, prefix: 'score_9', negative: 'score_4', style: 'wide shot', auto: false},
          {name: 'sdxl-draft', title: 'SDXL: черновик (быстро)', match: '', workflow: 'basic-v1', sizes: [[1024, 1024]], steps: 12, sampler: 'euler_ancestral', cfg: 6, prefix: '', negative: 'low quality', style: '', auto: false}]}}]
      : [{id: 'comfyui', name: 'ComfyUI · локально', destination: '127.0.0.1', external: false, accepts_reference: false, available: false, capabilities: {online: false, checkpoints: [], message: 'ComfyUI недоступен'}}]});
  }
  return json(route, {detail: 'нет в подставном API'}, 404);
}

/**
 * Орбита просмотрщика: камера ходит вокруг цели, а собственный поворот модели
 * не меняется, поэтому STL и сетка остаются на одной плоскости мира.
 */
async function checkOrbit(page, check) {
  const canvas = page.locator('.viewer canvas');
  const read = async () => ({
    camera: (await canvas.getAttribute('data-camera') || '').split(',').map(Number),
    model: await canvas.getAttribute('data-model'),
  });
  const start = await read();
  check(start.camera.length === 3 && start.camera.every(Number.isFinite),
    'просмотрщик публикует состояние камеры: ' + start.camera.join(','));
  const box = await canvas.boundingBox();
  const cx = box.x + box.width / 2, cy = box.y + box.height / 2;
  const drag = async (dx, dy) => {
    await page.mouse.move(cx, cy);
    await page.mouse.down();
    for (let i = 1; i <= 4; i++) await page.mouse.move(cx + dx * i / 4, cy + dy * i / 4);
    await page.mouse.up();
    await page.waitForTimeout(120);
  };

  await drag(160, 0);
  const horizontal = await read();
  check(Math.abs(horizontal.camera[0] - start.camera[0]) > 0.5,
    `перетаскивание по горизонтали поворачивает камеру: ${start.camera[0]} → ${horizontal.camera[0]}`);
  check(horizontal.model === start.model,
    'перетаскивание не меняет собственный поворот модели, поэтому сетка не отстаёт: ' + horizontal.model);

  await drag(0, -90);
  const vertical = await read();
  check(vertical.camera[1] > horizontal.camera[1] && vertical.camera[1] < Math.PI / 2,
    `перетаскивание вверх поднимает камеру в пределах полюса: ${horizontal.camera[1]} → ${vertical.camera[1]}`);
  check(vertical.model === start.model, 'перетаскивание по вертикали не меняет собственный поворот модели');

  await page.mouse.move(cx, cy);
  await page.mouse.wheel(0, -240);
  await page.waitForTimeout(120);
  const zoomed = await read();
  check(zoomed.camera[2] < vertical.camera[2], `колесо приближает камеру: ${vertical.camera[2]} → ${zoomed.camera[2]}`);
  check(zoomed.model === start.model, 'зум не меняет собственный поворот модели');

  await page.getByRole('button', {name: 'Вписать в кадр', exact: true}).click();
  await page.waitForTimeout(150);
  const fitted = await read();
  check(fitted.camera[0] === start.camera[0] && fitted.camera[1] === start.camera[1],
    '«Вписать в кадр» возвращает исходный ракурс: ' + fitted.camera.join(','));

  const spin = page.getByRole('button', {name: 'Автовращение', exact: true});
  await spin.click();
  await page.waitForTimeout(600);
  const spun = await read();
  await spin.click();
  await page.waitForTimeout(100);
  check(spun.camera[0] > fitted.camera[0] && spun.camera[1] === fitted.camera[1],
    `автовращение ведёт ту же орбиту: ${fitted.camera[0]} → ${spun.camera[0]}`);
  check(spun.model === start.model, 'автовращение не меняет собственный поворот модели');
  await page.getByRole('button', {name: 'Вписать в кадр', exact: true}).click();
  await page.waitForTimeout(100);
}

async function exerciseDialog(page, w, trigger, title, signature, preview) {
  const dialog = page.locator('#action-dialog');
  const count = () => w.calls.filter(call => call === signature).length;
  const before = count();
  await trigger.click();
  await dialog.getByRole('heading', {name: title}).waitFor();
  check(await dialog.getAttribute('aria-modal') === 'true' && (!preview || (await dialog.innerText()).includes(preview)),
    title + ' показывает встроенный диалог и нужный текст');
  check(count() === before, title + ' не отправляет запрос при открытии');
  await dialog.getByRole('button', {name: 'Отмена', exact: true}).click();
  await dialog.waitFor({state: 'detached'});
  check(count() === before, title + ': «Отмена» ничего не отправляет');
  await trigger.click();
  const [method, path] = signature.split(' ');
  await Promise.all([
    page.waitForResponse(response => response.request().method() === method && new URL(response.url()).pathname === path),
    dialog.getByRole('button', {name: 'Подтвердить', exact: true}).click(),
  ]);
  await dialog.waitFor({state: 'detached'});
  check(count() === before + 1, title + ': подтверждение отправляет один запрос');
}

async function openQueue(page) {
  const trigger = page.locator('.activity-trigger');
  if ((await trigger.locator('..').getAttribute('open')) === null) await trigger.click();
}
async function openOptions(page) {
  const trigger = page.locator('.form-col-inner:not([hidden]) [aria-label="Параметры"]');
  if ((await trigger.getAttribute('aria-expanded')) !== 'true') await trigger.click();
}
async function openSettings(page, name) {
  const settings = page.locator('#settings-view');
  if (!(await settings.isVisible())) await page.locator('#v3-top-settings').click();
  await settings.getByRole('button', {name, exact: true}).click();
}

async function checkActionDialogs(page, w, choose, go) {
  w.dialogCases = true;
  await choose(/game-assets/, 'game-assets');
  await go('Изображение');
  await page.locator('#image-provider option[value="external-test"]').waitFor({state: 'attached'});
  const text = 'маяк <b>точный текст</b>\nв тумане';
  await page.locator('#image-prompt').fill(text);
  const generate = page.getByRole('button', {name: 'Отправить', exact: true});
  const dialog = page.locator('#action-dialog');
  const before = w.calls.filter(call => call === 'POST /images/generate').length;
  await generate.click();
  await dialog.getByRole('heading', {name: 'Внешняя отправка'}).waitFor();
  check((await dialog.locator('#action-dialog-message').textContent()).endsWith('?\n\n' + text)
    && await dialog.locator('#action-dialog-message b').count() === 0, 'внешний запрос показан дословно как текст');
  const cancel = dialog.getByRole('button', {name: 'Отмена', exact: true});
  const accept = dialog.getByRole('button', {name: 'Подтвердить', exact: true});
  const focused = locator => locator.evaluate(node => document.activeElement === node);
  check(await focused(cancel), 'первый фокус на безопасной кнопке');
  await page.keyboard.press('Tab');
  check(await focused(accept), 'Tab переводит фокус на подтверждение');
  await page.keyboard.press('Tab');
  check(await focused(cancel), 'Tab с последней кнопки остаётся в диалоге');
  await page.keyboard.press('Shift+Tab');
  check(await focused(accept), 'Shift+Tab с первой кнопки остаётся в диалоге');
  await page.evaluate(() => document.dispatchEvent(new CustomEvent('agentos-system')));
  await page.keyboard.press('Escape');
  await dialog.waitFor({state: 'detached'});
  check(await focused(generate) && w.calls.filter(call => call === 'POST /images/generate').length === before,
    'Esc закрывает диалог и возвращает фокус, запрос не отправлен');
  await exerciseDialog(page, w, generate, 'Внешняя отправка', 'POST /images/generate', 'images.example.test');
  check(w.externalBody.prompt === text && w.externalBody.confirmed && w.externalBody.project_id === 'game',
    'во внешний сервис подтверждён точный текст и проект');

  await exerciseDialog(page, w, page.getByRole('button', {name: 'Отменить серию', exact: true}),
    'Отмена серии', 'POST /images/series/series-test/cancel');
  await exerciseDialog(page, w, page.getByRole('button', {name: 'Удалить', exact: true}),
    'Удаление кадра', 'DELETE /media/img1/image.png');
  await page.getByText('seed 418230', {exact: true}).waitFor({state: 'hidden'});
  await page.reload();
  await page.getByText('seed 418231', {exact: true}).waitFor();
  check(await page.getByText('seed 418230', {exact: true}).count() === 0, 'кадр остаётся скрытым после перезагрузки');
  await page.getByRole('button', {name: 'Корзина', exact: true}).click();
  await page.locator('.trash-image img').waitFor();
  await page.getByRole('button', {name: 'Восстановить', exact: true}).click();
  await page.getByText('seed 418230', {exact: true}).waitFor();
  check(!w.trashed.size && await page.getByText('seed 418231', {exact: true}).count() === 1,
    'восстановление возвращает кадр с тем же seed и сохраняет соседний');

  w.codeStatus = 'queued';
  await choose(/shop/, 'shop');
  await go('Код');
  await openQueue(page);
  await page.getByRole('button', {name: 'Открыть историю'}).click();
  const history = page.locator('#history-dialog');
  await exerciseDialog(page, w, history.getByRole('button', {name: 'Убрать из очереди', exact: true}),
    'Удаление из очереди', 'DELETE /tasks/t1code/queue');
  await exerciseDialog(page, w, history.getByRole('button', {name: 'В архив', exact: true}),
    'Архивация задачи', 'DELETE /tasks/t1code/history');
  await history.getByRole('button', {name: 'Закрыть'}).click();
  w.codeStatus = 'running';
  await page.reload();
  await exerciseDialog(page, w, page.getByRole('button', {name: 'Отменить', exact: true}),
    'Отмена задачи', 'POST /tasks/t1code/cancel');

  await choose(/game-assets/, 'game-assets');
  await openSettings(page, 'Проект');
  // Память проекта расположена во вкладке проекта.
  const note = page.locator('.history-row').filter({hasText: 'Проверочная заметка'});
  await exerciseDialog(page, w, note.getByRole('button', {name: 'Удалить', exact: true}),
    'Удаление заметки памяти', 'DELETE /projects/game/memory/n1');
  await page.keyboard.press('Escape');
  w.dialogCases = false;
}

async function main() {
  const screenshots = process.argv.includes('--screenshots');
  const channel = process.env.AGENTOS_SMOKE_BROWSER ||
    (fs.existsSync('C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe') ? 'msedge' : 'chrome');
  // SwiftShader даёт WebGL в headless-режиме без видеокарты.
  const browser = await chromium.launch({channel, headless: true, ignoreDefaultArgs: ['--headless=old'],
    args: ['--headless=new', '--use-angle=swiftshader', '--enable-unsafe-swiftshader']});
  const w = world();
  const context = await browser.newContext({viewport: {width: 1440, height: 900}, locale: 'ru-RU'});
  const errors = [];
  await context.route('**/*', route => handle(route, w));
  const page = await context.newPage();
  page.on('pageerror', error => errors.push(String(error)));
  page.on('console', message => { if (message.type() === 'error' && !/Failed to load resource|ERR_CONNECTION_REFUSED/.test(message.text())) errors.push(message.text()); });
  const text = () => page.locator('body').innerText();

  // 1. Запрос токена и подключение.
  await page.goto(ORIGIN + '/');
  await page.getByText('Нужен токен панели').waitFor();
  check(true, 'без токена показан запрос токена');
  await page.fill('#token-input', TOKEN);
  await page.getByRole('button', {name: 'Подключиться'}).click();
  await page.getByText('Добавь экспорт заказов в CSV').first().waitFor();
  check(await page.evaluate(() => sessionStorage.getItem('agentos-token')) === TOKEN, 'токен сохранён в sessionStorage');
  check(await page.evaluate(() => localStorage.length) === 0, 'localStorage не используется');

  // 1а. Стеки C# и Unity из реестра: подсказка об отсутствии Unity-сборок и поле версии.
  await openOptions(page);
  await page.locator('#code-stack option[value="unity"]').waitFor({state: 'attached'});
  check(await page.locator('#code-unity-version').isHidden(), 'поле «Версия Unity» скрыто для Python');
  await page.selectOption('#code-stack', 'unity');
  const hint = await page.locator('#code-stack-hint').innerText();
  check(hint.includes('Unity-сборки не найдены') && hint.includes('заглушкам'), 'подсказка об отсутствии Unity-сборок: ' + hint);
  check(hint.includes('поведение в игре не проверяется'), 'подсказка: поведение игры не проверяется');
  check(await page.locator('#code-unity-version').isVisible() &&
    await page.locator('#code-unity-version').inputValue() === '2022.3', 'поле «Версия Unity» видно и заполнено');
  await page.selectOption('#code-stack', 'csharp');
  check((await page.locator('#code-stack-hint').innerText()).includes('dotnet build -warnaserror'), 'подсказка стека C#');
  check(await page.locator('#code-unity-version').isHidden(), 'поле версии скрыто для C#');
  check(!(await page.locator('#code-stack option[value="cpp"]').count()), 'C++ недоступен в выборе стека');
  await page.selectOption('#code-stack', 'python');
  await page.keyboard.press('Escape');

  // 2. Ждёт подтверждения: карточка, Enter не срабатывает, клик срабатывает.
  await page.getByText('Требуется подтверждение: выполнить команду').waitFor();
  const allow = page.getByRole('button', {name: 'Разрешить'});
  check(await page.evaluate(() => document.activeElement?.textContent !== 'Разрешить'), 'кнопка «Разрешить» не получает автофокус');
  await page.waitForTimeout(700);
  await allow.focus();
  await page.keyboard.press('Enter');
  await page.waitForTimeout(300);
  check(!w.calls.some(call => call.startsWith('POST /tasks/t1code/approve')), 'Enter на «Разрешить» не отправляет подтверждение');
  check((await text()).includes('Ждёт вашего решения'), 'пилюля «Ждёт вашего решения»');
  check((await text()).includes('запрос ждёт 5 мин · повторное подтверждение через 23 ч 55 мин'), 'возраст запроса и срок повтора');
  if (screenshots) await shoot(page, 'code', 'dark', 1440);

  // 3. Перенос в Windows: только по клику.
  const apply = page.getByRole('button', {name: /Применить в D:\\Projects\\shop/});
  await apply.waitFor();
  check((await text()).includes('3 файлов · +4 −2'), 'счётчик изменений перед переносом');
  await apply.focus();
  await page.keyboard.press('Enter');
  await page.waitForTimeout(300);
  check(!w.calls.some(call => call.startsWith('POST /projects/shop/changes')), 'Enter на «Применить» не вызывает sync-out');
  await apply.click();
  await page.getByText('Перенос в Windows завершён').waitFor();
  check(w.calls.filter(call => call.startsWith('POST /projects/shop/changes')).length === 1, '«Применить» вызывает sync-out ровно один раз после клика');
  check((await text()).includes('Конфликт файлов: 1'), 'показан конфликт файла (.agentos-conflict)');
  w.staleApproval = true;
  await allow.click();
  await page.getByText('Файлы проекта изменились после запроса').waitFor({timeout: 3000})
    .then(() => check(true, 'устаревший запрос (409) объяснён пользователю'), () => check(false, 'устаревший запрос (409) объяснён'));
  w.staleApproval = false;
  await page.reload();
  await page.getByRole('button', {name: 'Разрешить'}).waitFor();
  await page.waitForTimeout(700);
  await page.getByRole('button', {name: 'Разрешить'}).click();
  await page.waitForTimeout(200);
  check(w.calls.filter(call => call.startsWith('POST /tasks/t1code/approve')).length === 2, 'клик «Разрешить» отправляет решение');

  // 4. Состояния задачи.
  for (const [status, expected] of [['queued', 'В очереди: выполняется другая задача проекта'], ['running', 'Выполняется'],
    ['error', 'Что случилось:'], ['done', 'Готово']]) {
    w.codeStatus = status;
    await page.reload();
    await page.getByText(expected).first().waitFor({timeout: 5000}).then(() => check(true, 'состояние ' + status + ': «' + expected + '»'),
      () => check(false, 'состояние ' + status + ': «' + expected + '»'));
  }
  await page.getByRole('tab', {name: 'Отчёт'}).click();
  await page.getByText('Экспорт заказов готов').waitFor().then(() => check(true, 'вкладка «Отчёт» показывает REPORT.md'), () => check(false, 'вкладка «Отчёт»'));
  await page.getByRole('tab', {name: 'Файлы'}).click();
  await page.getByRole('button', {name: 'README.md'}).waitFor().then(() => check(true, 'вкладка «Файлы»'), () => check(false, 'вкладка «Файлы»'));
  if (screenshots) { w.codeStatus = 'awaiting_approval'; w.syncApplied = false; await page.reload(); await page.getByText('Требуется подтверждение').waitFor(); }

  await page.locator('#code-request').fill('сохранённый черновик shop');
  // 5. Переключение проектов и разделов.
  await page.getByRole('button', {name: /game-assets/}).click();
  await page.locator('#project-title').filter({hasText: 'game-assets'}).waitFor({timeout: 5000})
    .then(() => check(true, 'переключение проекта меняет заголовок'), () => check(false, 'переключение проекта меняет заголовок'));
  check((await page.locator('#privacy-pill').innerText()).startsWith('Открытый'), 'пилюля режима открытого проекта');
  await page.getByText('В этом проекте пока нет задач').waitFor().then(() => check(true, 'проект без задач: пустое состояние'), () => check(false, 'проект без задач'));
  await page.locator('#section-switch button[data-section="code"]').focus();
  await page.keyboard.press('ArrowLeft');
  await page.keyboard.press('ArrowLeft');
  check(await page.locator('#section-switch button[data-section="image"]').getAttribute('aria-pressed') === 'true', 'стрелки переключают раздел');
  await page.getByText('seed 418230').waitFor().then(() => check(true, 'галерея показывает seed'), () => check(false, 'галерея показывает seed'));
  const imageLeft = await page.locator('#feed').boundingBox();
  const imageRight = await page.locator('.image-prompt-side').boundingBox();
  check(imageLeft.x + imageLeft.width <= imageRight.x, 'результаты изображений и параметры занимают отдельные колонки');
  check((await text()).includes('2 готово · 1 готовится'), 'счётчик галереи');
  w.galleryRouteMissing = true;
  await page.getByRole('alert').filter({hasText: 'Маршрут галереи недоступен'}).waitFor({timeout: 10000});
  check(!await page.getByText('Галерея пуста', {exact: true}).isVisible(), 'HTTP 404 показывается отдельно от пустой галереи');
  w.galleryRouteMissing = false;
  w.completeFrame = true;
  await page.getByText('seed 418232').waitFor({timeout: 10000});
  check((await text()).includes('3 готово'), 'после ошибки опрос подхватывает готовый кадр без обновления страницы');
  w.completeFrame = false;
  w.reviewTimeout = true;
  await page.reload();
  await page.getByText('seed 418230').waitFor();
  check(await page.locator('.gallery .tile').count() === 2, 'после F5 галерея скрывает отказ без PNG');
  await openQueue(page);
  await page.locator('#open-history').click();
  await page.locator('#history-dialog .open').filter({hasText: timedOutFrame.request}).click();
  await page.locator('.task-bubble').filter({hasText: 'Проверяющая модель не ответила вовремя'}).waitFor();
  check(true, 'причина скрытого из галереи отказа доступна из истории');
  w.reviewTimeout = false;
  await page.reload();
  await page.getByText('seed 418230').waitFor();
  const generate = page.getByRole('button', {name: 'Отправить'});
  const dialogs = [];
  const onDialog = dialog => { dialogs.push(dialog.type()); dialog.dismiss(); };
  page.on('dialog', onDialog);
  await openOptions(page);
  check(await page.locator('#image-consent, #image-mature-mode').count() === 0, 'в форме нет подтверждений 18+');
  const description = page.locator('#image-description');
  const positive = page.locator('#image-prompt');
  const composeAndGenerate = page.getByRole('button', {name: 'Составить и сгенерировать', exact: true});
  const writes = () => w.calls.filter(call => call === 'POST /images/generate').length;
  const sent = () => page.waitForResponse(response => response.url().endsWith('/images/generate')
    && response.request().method() === 'POST' && response.status() === 201);
  await description.fill('Старое описание');
  await positive.fill('red ceramic mug');
  const [byClick] = await Promise.all([sent(), generate.click()]);
  await description.fill('');
  const [byKey] = await Promise.all([sent(), positive.press('Control+Enter')]);
  const buttonBody = byClick.request().postDataJSON(), keyBody = byKey.request().postDataJSON();
  delete buttonBody.options.seed; delete keyBody.options.seed;
  check(buttonBody.prompt === 'red ceramic mug' && buttonBody.series === 1 && buttonBody.description === ''
    && !['confirmed', 'mature_mode', 'adult_fictional'].some(name => Object.hasOwn(buttonBody, name))
    && JSON.stringify(buttonBody) === JSON.stringify(keyBody), 'клик и Ctrl+Enter используют нижнее поле и создают по кадру');
  await openOptions(page);
  await description.fill('портрет рыцаря в доспехах');
  check(await page.locator('#image-workflow').inputValue() === 'sdxl-pony-v1', 'Pony выбирает граф с CLIP skip');
  w.composeOffline = true;
  const beforeComposition = writes();
  await composeAndGenerate.click();
  await page.getByText(/введите запрос на английском вручную/i).last().waitFor();
  check(writes() === beforeComposition, 'без Ollama описание не ставится в очередь');
  w.composeOffline = false;
  await Promise.all([sent(), composeAndGenerate.click()]);
  check(writes() === beforeComposition + 1 && w.imageBody.series === 1 && w.imageBody.prompt.includes('knight')
    && w.imageBody.options.negative_prompt.includes('underage') && w.imageBody.description.includes('рыцаря'),
    'кнопка параметров использует описание и ставит ровно один кадр');

  const presetNames = await page.locator('#image-preset option').allInnerTexts();
  check(presetNames[0] === 'Авто: Pony V6 XL: базовый' && presetNames.includes('Pony: пейзаж') && presetNames.includes('SDXL: черновик (быстро)'),
    'пресеты для выбранной модели: авто и библиотека');
  await page.locator('#image-preset').selectOption('pony-landscape');
  check(await page.locator('#image-size').inputValue() === 'custom' && await page.locator('#image-width').inputValue() === '1216',
    'пресет переносит размер в форму');
  await page.locator('#image-model').selectOption('sdxl_base.safetensors');
  check(!(await page.locator('#image-preset option').allInnerTexts()).includes('Pony: пейзаж'), 'пресеты Pony скрыты для другой модели');
  await page.locator('#image-history-box summary').click();
  await page.getByRole('button', {name: 'Подставить'}).click();
  check(await page.locator('#image-prompt').inputValue() === 'старый маяк в тумане' && await page.locator('#image-steps').inputValue() === '30'
    && await page.locator('#image-negative').inputValue() === 'люди', 'история запросов подставляет запрос и параметры');
  check(await page.getByRole('button', {name: 'Скачать с параметрами'}).count() === 1 && await page.getByRole('button', {name: 'Параметры JSON'}).count() === 1,
    'экспорт кадра с параметрами');
  if (screenshots) await shoot(page, 'image', 'dark', 1440);
  const words = page.locator('#image-description');
  await words.fill('маяк проекта A');
  await page.getByRole('button', {name: 'Составить запрос', exact: true}).click();
  await page.getByText('Запрос готов к правке.').waitFor();
  check(await page.locator('#image-prompt').inputValue() === 'lighthouse, fog'
    && await page.locator('#image-negative').inputValue() === 'blurry', 'помощник заполняет редактируемые запросы');
  w.composeOffline = true;
  await page.getByRole('button', {name: 'Составить запрос', exact: true}).click();
  await page.getByText(/Ollama недоступна/).last().waitFor();
  check(await page.locator('#image-prompt').isEditable(), 'без Ollama доступен ручной ввод');
  w.composeOffline = false;
  const imageCount = writes();
  w.composeBlocked = true;
  await composeAndGenerate.click();
  await page.getByText(/Запрос заблокирован проверкой/).last().waitFor();
  check(writes() === imageCount, 'проверка содержания блокирует отправку из параметров');
  w.composeBlocked = false;
  const go = name => page.getByRole('button', {name, exact: true}).click();
  const draftReady = () => page.locator('.form-col-inner[data-section="image"]:not([inert])').waitFor({state: 'attached'});
  const choose = async (name, title) => {
    await page.getByRole('button', {name}).click();
    await page.locator('#project-title').filter({hasText: title}).waitFor();
    await draftReady();
  };
  await go('Код');
  await page.locator('#code-request').fill('черновик задачи A');
  await choose(/printer-parts/, 'printer-parts');
  check(await page.locator('#code-request').inputValue() === '', 'проект B не получил текст формы кода A');
  await go('Изображение');
  check(await words.inputValue() === '', 'проект B не получил описание изображения A');
  await choose(/game-assets/, 'game-assets');
  check(await words.inputValue() === 'маяк проекта A', 'описание A восстановилось после возврата');
  await openOptions(page);
  await go('Код');
  check(await page.locator('#code-request').inputValue() === 'черновик задачи A', 'текст кода A восстановился');
  await page.waitForTimeout(450);
  await page.reload();
  await page.locator('#project-title').filter({hasText: 'game-assets'}).waitFor();
  await draftReady();
  check(await page.locator('#code-request').inputValue() === 'черновик задачи A', 'серверный черновик переживает перезагрузку');
  await page.getByRole('button', {name: 'Отправить'}).click();
  await page.getByText('Задача поставлена в очередь').waitFor();
  await choose(/printer-parts/, 'printer-parts');
  await page.getByText('В этом проекте пока нет задач').waitFor();
  check(w.created.project_id === 'game' && !(await text()).includes('черновик задачи A'), 'задача проекта A не видна в B');
  await page.getByRole('button', {name: /printer-parts/}).click();
  await page.getByRole('button', {name: '3D', exact: true}).click();
  await page.getByText('12 треугольников').waitFor({timeout: 8000}).then(() => check(true, 'STL загружен и разобран (12 треугольников)'), () => check(false, 'STL загружен'));
  check((await text()).includes('30.0 × 20.0 × 10.0 мм'), 'габариты модели');
  check((await text()).includes('замкнута'), 'проверка замкнутости');
  await page.locator('.viewer canvas').waitFor({timeout: 5000}).then(() => check(true, 'Three.js отрисовал canvas'),
    async () => check(false, 'Three.js отрисовал canvas: ' + await page.locator('.viewer').innerText()));
  check((await text()).includes('модель не установлена'), 'vision не готова отмечена');
  check((await text()).includes('Только геометрическая проверка'), 'статус geometry_only виден в проверках 3D');
  check(await page.locator('.scene-source').getByRole('button', {name:'Скачать SCAD',exact:true}).isDisabled(),
    'старая карточка SCAD без контракта объясняет отсутствие исходника');
  check(!await page.locator('.scene-form #section-switch').count(), 'форма 3D не содержит режимов чата');
  const gridButton = page.getByRole('button', {name:'Оси и сетка',exact:true});
  await gridButton.click();
  check(await gridButton.getAttribute('aria-pressed') === 'false'
    && !await page.getByRole('checkbox', {name:'Показывать сетку'}).isChecked(), 'сетка синхронизируется с инспектором');
  await page.getByRole('checkbox', {name:'Показывать сетку'}).check();
  check(await gridButton.getAttribute('aria-pressed') === 'true', 'инспектор включает сетку в просмотрщике');
  await checkOrbit(page, check);
  w.sceneVision = true;
  await page.locator('#v3-nav [data-workspace=code]').click();
  await page.getByRole('button', {name: '3D', exact: true}).click();
  await page.locator("#scene-reference:enabled").waitFor({state:"attached"});
  const dropPhoto = (name, type) => page.locator('#scene-prompt').evaluate((target, file) => {
    const dataTransfer = new DataTransfer();
    dataTransfer.items.add(new File([new Uint8Array(file.bytes)], file.name, {type: file.type}));
    target.dispatchEvent(new DragEvent('drop', {bubbles: true, cancelable: true, dataTransfer}));
  }, {name, type, bytes: [...PNG]});
  const uploadsBefore = w.calls.filter(call => call === 'POST /scene/tasks').length;
  await dropPhoto('first.png', 'image/png');
  const attachment = page.locator('#options-scene .dropzone');
  await attachment.getByText('first.png').waitFor();
  check(w.calls.filter(call => call === 'POST /scene/tasks').length === uploadsBefore, 'перетаскивание прикрепляет фото без отправки');
  await dropPhoto('text.txt', 'text/plain');
  await page.getByText('Нужен PNG или JPEG до 2 МБ').waitFor();
  check(await attachment.getByText('first.png').isVisible(), 'неподдерживаемый файл сохраняет прикреплённое фото');
  const [chooser] = await Promise.all([page.waitForEvent('filechooser'),
    page.getByRole('button', {name: 'Прикрепить фото'}).click()]);
  await chooser.setFiles({name: 'second.png', mimeType: 'image/png', buffer: PNG});
  await attachment.getByText('second.png').waitFor();
  // Миниатюра появляется после декодирования blob, поэтому её ждут, а не читают сразу.
  const photo = attachment.locator('img');
  await photo.waitFor({state: 'visible', timeout: 5000}).catch(() => {});
  check(await photo.isVisible(), 'фото отображается в карточке параметров');
  const removePhoto = page.getByRole('button', {name: 'Убрать фото', exact:true});
  await removePhoto.click();
  check(!await removePhoto.isVisible(), 'удаление очищает вложение черновика');
  await dropPhoto('before-switch.png', 'image/png');
  await choose(/game-assets/, 'game-assets');
  check(!await removePhoto.isVisible(), 'смена проекта очищает вложение черновика');
  await choose(/printer-parts/, 'printer-parts');
  await page.locator('.viewer canvas').waitFor();
  const previewButton = page.getByRole('button', {name: 'Показать PNG'});
  await page.getByRole('button', {name:'Открыть экспорт', exact:true}).click();
  await previewButton.click();
  const preview = page.locator('.preview-dialog');
  await preview.getByRole('img').waitFor();
  await page.locator(".preview-dialog img").evaluate(img => img.decode());
  await page.keyboard.press('Escape');
  await preview.waitFor({state: 'detached'});
  const [download] = await Promise.all([page.waitForEvent('download'), page.getByRole('button', {name: 'Скачать PNG'}).click()]);
  check(download.suggestedFilename() === 'preview.png' && fs.readFileSync(await download.path()).equals(PNG),
    'PNG открывается в диалоге, закрывается по Esc и скачивается без изменения байтов');
  w.secondScene = true;
  let releaseScene;
  w.sceneGate = new Promise(resolve => { releaseScene = resolve; });
  await openQueue(page);
  await page.locator('#open-history').click();
  await page.locator('#history-dialog .open').filter({hasText: secondScene.request}).click();
  const stlButton = page.getByRole('button', {name: 'Скачать STL'});
  check(await stlButton.isDisabled(), 'при открытии другой 3D-задачи старая загрузка сразу недоступна');
  releaseScene();
  await page.locator('.viewer canvas').waitFor();
  const [secondDownload] = await Promise.all([page.waitForEvent('download'), stlButton.click()]);
  check(fs.readFileSync(await secondDownload.path()).subarray(0, 9).toString() === 'model-sc2',
    'скачивание после переключения относится к выбранной 3D-задаче');
  const sceneWrites = () => w.calls.filter(call => call === 'POST /scene/tasks').length;
  const initialWrites = sceneWrites();
  const sceneResponse = () => page.waitForResponse(response => response.url().endsWith('/scene/tasks')
    && response.request().method() === 'POST');
  const prompt = page.locator('#scene-prompt');
  for (const [label, backend] of [['Обычные модели','blender'], ['Параметрика','openscad']]) {
    await page.locator('#v3-tools').getByRole('button', {name:label,exact:true}).click();
    await prompt.fill('Тестовый объект');
    await page.locator('#scene-dims').fill('30 20 10');
    const [sent] = await Promise.all([sceneResponse(), backend === 'blender' ? prompt.press('Control+Enter')
      : page.getByRole('button', {name:'Создать модель',exact:true}).click()]);
    const payload = sent.request().postDataJSON();
    check(sent.status() === 201 && payload.backend === backend && payload.project_id === 'printer'
      && payload.dimensions_mm.join(' ') === '30 20 10', 'форма отправляет проект, размеры и движок ' + backend);
  }
  check(sceneWrites() === initialWrites + 2, 'кнопка и Ctrl+Enter создают по одной сцене');
  const sourceCard = page.locator('.scene-source');
  const code = sourceCard.locator('pre code');
  const openFirstScene = async () => {
    await openQueue(page);
    await page.locator('#open-history').click();
    await page.locator('#history-dialog .open').filter({hasText:sceneTask.request}).click();
  };
  w.scadSource = true;
  w.scadError = 503;
  await openFirstScene();
  await sourceCard.getByText('Не удалось загрузить исходник.', {exact:true}).waitFor();
  await page.locator('.viewer canvas').waitFor();
  check(await stlButton.isEnabled() && await previewButton.isEnabled(), 'ошибка SCAD не мешает PNG и STL');
  w.scadError = 404;
  await sourceCard.getByRole('button', {name:'Повторить загрузку',exact:true}).click();
  await sourceCard.getByText('Исходник больше недоступен.', {exact:true}).waitFor();
  w.scadError = null;
  await sourceCard.getByRole('button', {name:'Повторить загрузку',exact:true}).click();
  await sourceCard.getByText('Исходник доступен.', {exact:true}).waitFor();
  check(await code.textContent() === SCAD.toString() && !await code.locator('img').count(),
    'исходник с кириллицей, управляющим символом и разметкой выводится текстом');
  const [scad] = await Promise.all([page.waitForEvent('download'), sourceCard.getByRole('button', {name:'Скачать SCAD'}).click()]);
  check(scad.suggestedFilename() === 'model.scad' && fs.readFileSync(await scad.path()).equals(SCAD),
    'скачанный SCAD сохраняет имя, CRLF и байты');
  await page.setViewportSize({width:390,height:844});
  check(await page.evaluate(() => {
    const pre = document.querySelector('.scene-source-preview');
    return pre.scrollWidth > pre.clientWidth && document.documentElement.scrollWidth <= innerWidth;
  }), 'длинная строка прокручивается внутри карточки на телефоне');
  await page.setViewportSize({width:1440,height:900});
  await openQueue(page);
  await page.locator('#open-history').click();
  await page.locator('#history-dialog .open').filter({hasText:secondScene.request}).click();
  await sourceCard.getByText('Для этого результата сведений об исходнике нет.', {exact:true}).waitFor();
  check(await code.textContent() === '' && !await code.isVisible(), 'выбор другой сцены в проекте сбрасывает исходник');
  w.scadUrl = '/media/sc1/model.scad?project_id=shop';
  const scadReads = () => w.calls.filter(call => call.startsWith('GET /media/sc1/model.scad')).length;
  const beforeInvalid = scadReads();
  await openFirstScene();
  await sourceCard.getByText('Ссылка на исходник этой сцены недоступна.', {exact:true}).waitFor();
  check(scadReads() === beforeInvalid, 'ссылка SCAD другого проекта отклоняется до запроса');
  w.scadUrl = 'https://example.invalid/media/sc1/model.scad';
  await openFirstScene();
  await sourceCard.getByText('Ссылка на исходник этой сцены недоступна.', {exact:true}).waitFor();
  check(scadReads() === beforeInvalid, 'внешняя ссылка SCAD отклоняется до запроса');
  w.scadUrl = null;
  let releaseScad;
  const scadStarted = new Promise(resolve => { w.onScadRequest = resolve; });
  w.scadGate = new Promise(resolve => { releaseScad = resolve; });
  await openFirstScene();
  await scadStarted;
  await sourceCard.getByText('Загрузка исходника…', {exact:true}).waitFor();
  await Promise.all([
    page.waitForEvent('requestfailed', {predicate: request => request.url().endsWith(sourceUrl)}),
    choose(/game-assets/, 'game-assets'),
  ]);
  releaseScad();
  w.scadGate = w.onScadRequest = null;
  check(!await code.isVisible() && await code.textContent() === '',
    'смена проекта сбрасывает старый текст и отменяет запрос исходника');
  await choose(/printer-parts/, 'printer-parts');
  if (screenshots) await shoot(page, 'scene', 'dark', 1440);

  // Центр активности показывает причину и открывает подтверждение другого проекта.
  w.activity = true;
  w.codeStatus = 'awaiting_approval';
  await openQueue(page);
  await page.getByText('Ждёт вашего подтверждения задачи t1code').waitFor();
  check((await page.title()) === '(1) Agent-OS', 'счётчик подтверждений в заголовке вкладки');
  await page.locator('[data-activity="ap1"]').click();
  await page.locator('#approval-title').waitFor();
  check(await page.locator('#project-title').innerText() === 'shop', 'уведомление открыло проект и карточку решения');
  check(await page.locator('#code-request').inputValue() === 'сохранённый черновик shop',
    'уведомление восстановило черновик собственного проекта');
  w.activity = false;
  await page.locator('#new-project').click();
  await page.locator('#np-path').fill('D:\\Projects\\temp');
  await page.getByRole('button', {name: 'Проверить доступ'}).click();
  await page.locator('#np-name').fill('Временный проект');
  await page.getByRole('button', {name: 'Создать проект', exact: true}).click();
  await page.locator('#project-title').filter({hasText: 'Временный проект'}).waitFor();
  await openQueue(page);
  await page.getByRole('button', {name: 'Обзор', exact: true}).click();
  await page.getByText('В проекте пока нет задач.', {exact: true}).waitFor();
  check(await page.locator('#project-overview').isVisible(), 'обзор показывает пустое состояние проекта');
  await page.getByRole('button', {name: 'К задачам', exact: true}).click();
  await openQueue(page);
  await page.getByRole('button', {name: 'Управление проектом'}).click();
  const manage = page.locator('#manage-project-dialog');
  await manage.getByLabel('Имя', {exact: true}).fill('Переименован');
  await manage.getByRole('button', {name: 'Сохранить проект'}).click();
  await page.locator('#project-title').filter({hasText: 'Переименован'}).waitFor();
  await openQueue(page);
  await page.getByRole('button', {name: 'Управление проектом'}).click();
  const saveProject = manage.getByRole('button', {name: 'Сохранить проект'});
  await manage.waitFor({state: 'visible'});
  await manage.getByLabel('Синхронизация').selectOption('direct');
  await exerciseDialog(page, w, saveProject, 'Изменение проекта', 'PATCH /projects/tmp',
    'Синхронизация: mirror → direct');
  check(w.temp.mode_sync === 'direct' && w.temp.confirm_sync, 'подтверждён точный режим синхронизации');
  await manage.waitFor({state: 'hidden'});
  await openQueue(page);
  await page.getByRole('button', {name: 'Управление проектом'}).click();
  await manage.waitFor({state: 'visible'});
  await manage.getByLabel('Приватность').selectOption('open');
  await exerciseDialog(page, w, saveProject, 'Изменение проекта', 'PATCH /projects/tmp',
    'Приватность: confidential → open');
  check(w.temp.privacy === 'open' && w.temp.confirm_open, 'подтверждён точный режим приватности');
  await manage.waitFor({state: 'hidden'});
  await openQueue(page);
  await page.getByRole('button', {name: 'Управление проектом'}).click();
  await manage.getByRole('button', {name: 'Архивировать проект'}).click();
  await openQueue(page);
  await page.getByRole('button', {name: 'Архив проектов'}).click();
  await manage.getByRole('button', {name: 'Переименован'}).click();
  await manage.getByRole('button', {name: 'Удалить данные Agent-OS'}).click();
  const deleteDialog = page.locator('#action-dialog');
  const projectName = deleteDialog.getByLabel('Введите имя «Переименован»');
  const deleteProject = deleteDialog.getByRole('button', {name: 'Подтвердить'});
  await projectName.fill('другое имя');
  check(await deleteProject.isDisabled(), 'удаление проекта требует точного имени');
  await projectName.fill('Переименован');
  await deleteProject.click();
  await manage.waitFor({state: 'hidden'});
  check(w.temp === null, 'панель создала, переименовала, архивировала и удалила проект');
  await page.getByRole('button', {name: /printer-parts/}).click();

  // 6. Пустая галерея, сервис не готов, раздел «Система».
  await page.getByRole('button', {name: 'Изображение', exact: true}).click();
  await page.getByText('Галерея пуста').waitFor().then(() => check(true, 'пустая галерея'), () => check(false, 'пустая галерея'));
  w.comfy = false;
  await page.reload();
  await page.getByText('ComfyUI недоступен').first().waitFor().then(() => check(true, 'сервис не готов: форма показывает причину'), () => check(false, 'сервис не готов'));
  await openSettings(page, 'Система');
  await page.locator('#system-list').getByRole('button', {name: /Образ 3D/}).click();
  await page.locator('#system-title').waitFor();
  check((await text()).includes('agentos sandbox build --all'), 'раздел «Система» показывает команду исправления');
  check(await page.getByRole('button', {name: /Копировать: ollama pull qwen3-vl:4b/}).count() === 1, 'кнопка «Копировать» для команды vision');
  await openSettings(page, 'Статистика');
  const statsCard = page.locator('section.card', {has: page.locator('#stats-title')});
  await statsCard.getByText('Завершённых задач пока нет').waitFor().then(() => check(true, 'статистика: пустое состояние'),
    () => check(false, 'статистика: пустое состояние'));
  w.stats = true;
  await openSettings(page, 'Система');
  await page.locator('section.card', {has: page.locator('#system-title')}).getByRole('button', {name: 'Проверить снова'}).click();
  await openSettings(page, 'Статистика');
  await statsCard.getByText('75%').waitFor().then(
    () => check(true, 'статистика: доля успешных'), () => check(false, 'статистика: доля успешных'));
  const statsText = await statsCard.innerText();
  check(statsText.includes('ход модели') && statsText.includes('1 мин 35 с') && statsText.includes('60400 / 12600'),
    'статистика: стадии словами и токены роли');
  if (screenshots) await shoot(page, 'system-stats', 'light', 1440);
  w.stats = false;
  w.statusTimeout = true;
  await openSettings(page, 'Система');
  await page.locator('section.card', {has: page.locator('#system-title')}).getByRole('button', {name: 'Проверить снова'}).click();
  const imageStatus = page.locator('#svc-image_3d');
  await imageStatus.getByText(/проверяется.*ранее: собран/).waitFor();
  check(await imageStatus.locator('.dot.idle').count() === 1 && !(await imageStatus.innerText()).includes('не собран'),
    'тайм-аут проверки образа отображается серым с последним результатом');
  w.statusTimeout = false;
  await page.keyboard.press('Escape');
  w.comfy = true;

  // Подтверждения работают и при подавленных диалогах браузера.
  await checkActionDialogs(page, w, choose, go);
  check(dialogs.length === 0, 'во всех действиях нет нативных диалогов');
  page.off('dialog', onDialog);

  w.missingSync = true;
  await choose(/shop/, 'shop');
  await go('Код');
  const syncProblem = page.locator('section[aria-labelledby="sync-title"]');
  await syncProblem.getByText('Папка проекта недоступна', {exact: false}).waitFor();
  check(await page.locator('.toast').filter({hasText: 'Папка проекта недоступна'}).count() === 0,
    'недоступная папка объяснена в блоке изменений, без тоста');
  w.missingSync = false;
  await syncProblem.getByRole('button', {name: 'Проверить папку снова'}).click();
  await syncProblem.waitFor({state: 'hidden'});
  check(true, 'повторная проверка убирает сообщение после подключения папки');

  // 7. Нет проектов и нет связи.
  w.projects = false;
  await page.reload();
  await page.getByText('Создайте первый проект').waitFor().then(() => check(true, 'нет проектов: приглашение'), () => check(false, 'нет проектов'));
  w.projects = true;
  w.online = false;
  await page.reload();
  await page.getByText('Нет связи с панелью').waitFor().then(() => check(true, 'нет связи: плашка с командой'), () => check(false, 'нет связи'));
  check((await text()).includes('agentos panel'), 'плашка содержит команду запуска');
  w.online = true;

  // 8. Узкий экран: меню проектов.
  await page.setViewportSize({width: 390, height: 844});
  await page.reload();
  await page.getByRole('button', {name: 'Проекты', exact: true}).click();
  check(await page.evaluate(() => document.body.classList.contains('rail-open')), 'на узком экране «Проекты» открывает меню');
  await page.keyboard.press('Escape');
  check(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1), 'нет горизонтальной прокрутки на 390 px');
  await page.setViewportSize({width:1440,height:900});
  await page.locator("#v3-nav [data-workspace=video]").click();
  await page.getByRole("heading", {name:"Video Studio",exact:true}).waitFor();
  check(await page.locator("#v3-tools .v3-tab").count() === 8, "Video Studio показывает восемь вкладок");
  await page.getByRole("button", {name:"Умная нарезка",exact:true}).click();
  check(await page.getByText("Нужны FFmpeg, FFprobe и транскрипция ASR.",{exact:true}).isVisible(), "видео сообщает конкретную зависимость");
  if (!await page.locator("#v3-context").isVisible()) await page.locator("#v3-context-toggle").click();
  await page.reload();
  await page.getByRole("heading", {name:"Video Studio",exact:true}).waitFor();
  check(await page.locator("#v3-context").isVisible(), "раздел и контекстная панель восстановлены после F5");
  await page.locator("#v3-context-toggle").click();
  for (const [width,height] of [[1920,1080],[1440,900],[1280,720],[390,844]]) {
    await page.setViewportSize({width,height});
    check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), "каркас без общей прокрутки при " + width);
  }
  await page.locator("#v3-nav-toggle").click();
  await page.locator("#v3-nav [data-workspace=models]").click();
  await page.getByRole("heading",{name:"Менеджер моделей",exact:true}).waitFor();
  check(await page.locator("#v3-nav-toggle").getAttribute("aria-expanded") === "false", "переход на мобильном закрывает навигацию");
  await page.setViewportSize({width:1440,height:900});
  await choose(/game-assets/, "game-assets");
  let allowOldFiles, oldFilesRequested;
  const oldFilesGate = new Promise(resolve => { allowOldFiles = resolve; });
  const oldFilesStarted = new Promise(resolve => { oldFilesRequested = resolve; });
  await page.route("**/projects/game/files", async route => {
    oldFilesRequested();
    await oldFilesGate;
    await json(route, {path:"",entries:["late-game-file.txt"]});
  });
  await page.locator("#v3-nav [data-workspace=materials]").click();
  await oldFilesStarted;
  await choose(/printer-parts/, "printer-parts");
  await page.locator(".v3-content").getByText("README.md",{exact:true}).waitFor();
  await Promise.all([page.waitForResponse(r => r.url().endsWith("/projects/game/files")), Promise.resolve().then(allowOldFiles)]);
  check(await page.locator(".v3-content").getByText("late-game-file.txt",{exact:true}).count() === 0,
    "поздний ответ библиотеки старого проекта проигнорирован");
  await page.locator('#v3-nav [data-workspace=scene]').click();
  if (!await page.locator('#v3-context').isVisible()) await page.locator('#v3-context-toggle').click();
  for (const width of [1440, 1920]) {
    await page.setViewportSize({width, height:900});
    const tabs = page.locator('#v3-tools .v3-tabs');
    check(await tabs.evaluate(node => node.scrollWidth === node.clientWidth)
      && await tabs.getByRole('button', {name:'Корзина', exact:true}).isVisible(), '3D-вкладки целиком помещаются при ' + width);
  }
  await page.locator('#v3-tools').getByRole('button', {name:'Корзина', exact:true}).click();
  check(await page.getByText('Требуется управляемое удаление и восстановление STL и превью.',{exact:true}).isVisible(),
    'корзина 3D объясняет недоступность');
  w.studioChat = true;
  await choose(/shop/, 'shop');
  await page.locator('#v3-nav [data-workspace=code]').click();
  const studioHistory = page.locator('#studio-history');
  await studioHistory.getByRole('button', {name:/Добавь экспорт заказов/}).click();
  await page.locator('#v3-context').getByText('t1code',{exact:true}).waitFor();
  check(await studioHistory.getByRole('button', {name:/Добавь экспорт заказов/}).getAttribute('aria-current') === 'true',
    'история студии выделяет задачу, правая панель показывает её ID');
  await studioHistory.getByRole('button', {name:/Диалог мастерской/}).click();
  await page.locator('#tab-panel .message').getByText('Проверить параметры экспорта').waitFor();
  await page.locator('#chat-input').fill('Проверка диалога из нижней формы');
  await Promise.all([
    page.waitForResponse(response => response.url().endsWith('/projects/shop/ui-state/code')
      && response.request().method() === 'PUT' && response.request().postDataJSON().chatId === 'studio-chat'
      && response.request().postDataJSON().tab === 'chat'),
    page.locator('#chat-input').press('Control+Enter'),
  ]);
  await page.locator('#tab-panel .message').getByText('Проверка диалога из нижней формы').waitFor();
  check(w.studioMessages.length === 1, 'Ctrl+Enter отправляет одно сообщение из формы диалога');
  await page.reload();
  await page.locator('#tab-panel .message').getByText('Проверка диалога из нижней формы').waitFor();
  check(await studioHistory.getByRole('button', {name:/Диалог мастерской/}).getAttribute('aria-current') === 'true',
    'выбранный диалог и сообщения восстанавливаются после F5');
  await page.setViewportSize({width:390,height:844});
  if (await page.locator('#v3-context').isVisible()) await page.locator('#v3-context-toggle').click();
  await page.locator('#studio-history-toggle').click();
  check(await studioHistory.isVisible() && await page.locator('#chat-input').isVisible(), 'история и поле диалога доступны на телефоне');
  await page.locator('#studio-history-toggle').click();
  await page.locator('#v3-top-settings').click();
  await page.locator('#settings-view').getByRole('button', {name:'Безопасность и разрешения'}).waitFor();
  check(await page.locator('#settings-view').isVisible() && !await page.locator('dialog[open]').count(),
    'настройки открываются как рабочая область');
  check(errors.length === 0, 'нет ошибок JS в консоли' + (errors.length ? ': ' + errors.join(' | ') : ''));

  if (screenshots) await allScreenshots(browser, w);
  await browser.close();
  console.log(failures.length ? '\n' + failures.length + ' проверок не прошло' : '\nВсе проверки прошли');
  process.exit(failures.length ? 1 : 0);
}

async function shoot(page, section, theme, width) {
  fs.mkdirSync(SHOTS, {recursive: true});
  await page.screenshot({path: path.join(SHOTS, `${section}-${theme}-${width}.png`), fullPage: true});
}

async function allScreenshots(browser, w) {
  const plan = [['code', 'shop'], ['scene', 'printer'], ['image', 'game']];
  for (const theme of ['dark', 'light']) {
    for (const [width, height] of [[1440, 900], [390, 844]]) {
      Object.assign(w, {codeStatus: 'awaiting_approval', syncApplied: false, comfy: true, online: true, projects: true});
      const context = await browser.newContext({viewport: {width, height}, colorScheme: theme, locale: 'ru-RU'});
      await context.route('**/*', route => handle(route, w));
      await context.addInitScript(token => sessionStorage.setItem('agentos-token', token), TOKEN);
      const page = await context.newPage();
      for (const [section, project] of plan) {
        await page.addInitScript(([s, p]) => { sessionStorage.setItem('agentos-section', s); sessionStorage.setItem('agentos-project', p); }, [section, project]);
        await page.goto(ORIGIN + '/');
        await page.waitForTimeout(1500);
        await shoot(page, section, theme, width);
      }
      await context.close();
    }
  }
  console.log('Скриншоты: ' + SHOTS);
}

if (require.main === module) main().catch(error => { console.error(error); process.exit(2); });

module.exports = {handle, world, cubeStl, PNG, TOKEN, ORIGIN, json};
