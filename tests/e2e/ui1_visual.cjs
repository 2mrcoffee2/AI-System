// Снимки UI-1 на неизменных данных, без подключения к рабочей базе и Ollama.
'use strict';
const path = require('node:path');
const fs = require('node:fs');
const {chromium} = require('playwright-core');
const {handle, world, PNG, TOKEN, ORIGIN, json} = require('./panel_smoke.cjs');

const created = '2026-11-18T10:00:00Z';
const projects = [
  ['shop', 'Фоторедактор', 'photo-editor'], ['game', 'Арты · рыцарь', 'knight'],
  ['printer', 'Детали · кронштейн', 'bracket'],
].map(([id, name, folder]) => ({
  id, name, windows_path: 'D:\\agent\\' + folder, mode_sync: 'mirror',
  privacy: 'confidential', available: true, archived: 0, created, active_tasks: id === 'shop' ? 1 : 0,
}));
const code = [
  {id: '12', request: 'Создай фотошоп: открытие картинок, слои, кисть, фильтры, сохранение в PNG', status: 'running',
    current_action: {stage: 'tool', step: 8, tool: 'write_file'}, plan: 'Окно, открытие и сохранение\nСлои и кисть\nФильтры и экспорт в PNG'},
  {id: '11', request: 'Каркас окна и открытие файлов', status: 'done'},
  {id: '10', request: 'Консольная игра на сложение', status: 'verify_failed'},
].map(task => ({...task, kind: 'code', project_id: 'shop', created, approvals: []}));
const files = ['app.py', 'layers.py', 'brush.py', 'README.md'];
const images = [1887378745734622, 1887378745734621, 1887378745734620, 1887378745734619].map((seed, i) => ({
  id: 'art-' + i, request: 'Портрет рыцаря в доспехах, мягкий свет, масляная живопись', kind: 'image', status: 'done', project_id: 'game', created,
  media_result: {status: 'done', files: ['image.png'], provider: 'comfyui', parameters: {seed}},
}));
const scene = {id: 'bracket', request: 'Кронштейн для полки, два отверстия под винт M4, 60×40×20 мм', kind: 'scene',
  status: 'done', project_id: 'printer', created,
  media_result: {status: 'geometry_only', files: ['model.stl', 'preview.png'], backend: 'blender', visual_review: false}};
const all = [...code, ...images, scene];
const colors = [
  'iVBORw0KGgoAAAANSUhEUgAAAAIAAAADCAIAAAA2iEnWAAAAFElEQVR4nGO0dotgYGBgYmBgQFAAEFIA37v/KAwAAAAASUVORK5CYII=',
  'iVBORw0KGgoAAAANSUhEUgAAAAIAAAADCAIAAAA2iEnWAAAAFElEQVR4nGP0cgxmYGBgYmBgQFAAEMUA5Fab8jkAAAAASUVORK5CYII=',
  'iVBORw0KGgoAAAANSUhEUgAAAAIAAAADCAIAAAA2iEnWAAAAFElEQVR4nGM0CfBnYGBgYmBgQFAAD+IA2cnd/bkAAAAASUVORK5CYII=',
  'iVBORw0KGgoAAAANSUhEUgAAAAIAAAADCAIAAAA2iEnWAAAAFElEQVR4nGMM8rBiYGBgYmBgQFAAECgA2oxsfAUAAAAASUVORK5CYII=',
].map(data => Buffer.from(data, 'base64'));
const plate = fs.readFileSync(path.join(__dirname, '../data/meshes/plate_two_holes.stl'));

async function visualRoute(route, state) {
  const req = route.request();
  const {pathname, searchParams} = new URL(req.url());
  if (pathname === '/projects' && req.method() === 'GET') return json(route, projects);
  if (pathname === '/worker') return json(route, {alive: true, state: 'busy', counts: {running: 1, queued: 1}});
  if (pathname === '/activity') return json(route, {running: [code[0]], recent: [], queued: [{...images[0], status: 'queued'}], approvals: [
    {id: 'decision-code', project_id: 'shop', kind: 'code', approval_id: 'files-code', request: code[0].request},
    {id: 'decision-scene', project_id: 'printer', kind: 'scene', approval_id: 'confirm-scene', request: scene.request},
  ]});
  if (pathname === '/activity/events') return route.fulfill({status: 200, contentType: 'text/event-stream', body: ': fixture\n\n'});
  if (pathname === '/images/gallery') return json(route, images.filter(task => task.project_id === searchParams.get('project_id')));
  if (pathname === '/tasks' && req.method() === 'GET') {
    return json(route, all.filter(task => task.kind === searchParams.get('kind') && task.project_id === searchParams.get('project_id')));
  }
  const task = all.find(item => pathname === '/tasks/' + item.id);
  if (task) return json(route, task);
  if (pathname === '/tasks/12/steps') return json(route, [
    {id: 'brush', title: 'Кодер пишет brush.py', meta: '8 из 15', outcome: 'running', started: created},
  ]);
  if (/^\/tasks\/(10|11|12)\/(steps|journal)$/.test(pathname)) return json(route, []);
  if (pathname === '/projects/shop/changes') return json(route, {digest: 'fixture', changes: files.map((file, index) =>
    ({path: file, action: index === files.length - 1 ? 'modify' : 'add', diff: '+ файл\n'}))});
  if (pathname === '/media/bracket/model.stl') return route.fulfill({status: 200, contentType: 'application/octet-stream', body: plate});
  if (/^\/media\/(bracket|art-[0-3])\/(image|preview)\.png$/.test(pathname)) {
    return route.fulfill({status: 200, contentType: 'image/png', body: colors[Number(pathname.match(/art-(\d)/)?.[1])] || PNG});
  }
  return handle(route, state);
}

async function main() {
  const out = process.argv[2];
  if (!out) throw new Error('Укажите каталог для снимков панели.');
  fs.mkdirSync(out, {recursive: true});
  const browser = await chromium.launch({channel: process.env.AGENTOS_SMOKE_BROWSER || 'chrome', headless: true,
    args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader']});
  try {
    for (const [file, width, height, section, project] of [
      ['desktop-initial', 1440, 900, 'code', 'shop'], ['mobile-initial', 390, 844, 'code', 'shop'],
      ['desktop-image', 1440, 900, 'image', 'game'], ['desktop-scene', 1440, 900, 'scene', 'printer'],
    ]) {
      const state = world();
      const context = await browser.newContext({viewport: {width, height}, locale: 'ru-RU', colorScheme: 'dark', deviceScaleFactor: 1});
      await context.route('**/*', route => visualRoute(route, state));
      await context.addInitScript(({section, project, token}) => {
        sessionStorage.setItem('agentos-token', token);
        sessionStorage.setItem('agentos-project', project);
        if (section !== 'code') sessionStorage.setItem('agentos-section', section);
      }, {section, project, token: TOKEN});
      const page = await context.newPage();
      await page.goto(ORIGIN);
      await page.locator('.task-bubble:visible').waitFor();
      await page.locator('#queue-text').filter({hasText: '1 выполняется · 1 в очереди'}).waitFor({state: 'attached'});
      if (section === 'code') await page.getByText(/Кодер пишет brush.py/).first().waitFor();
      if (section === 'scene') await page.locator('.viewer canvas').waitFor();
      if (section === 'image') await page.locator('.gallery img').last().waitFor();
      await page.evaluate(() => document.fonts.ready);
      if (!(await page.evaluate(() => document.fonts.check('14px Inter') && document.documentElement.scrollWidth === innerWidth))) {
        throw new Error('Проверьте шрифт и ширину панели: ' + file);
      }
      await page.screenshot({path: path.join(out, file + '.png'), animations: 'disabled'});
      await context.close();
      console.log(file + ' · ' + width + '×' + height);
    }
  } finally {
    await browser.close();
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
