// Смоук реальной панели через установленный Edge. Требуется Node.js 22+.
'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {setTimeout: pause} = require('node:timers/promises');

const origin = process.env.AGENTOS_SCENE_SMOKE_URL || 'http://127.0.0.1:18767';
const labels = ['Игровые ассеты','Обычные модели','Нейро-генерация 3D','Подготовка товара','Параметрика','Галерея','Корзина'];

async function waitFor(fn, title, timeout = 25000) {
  const end = Date.now() + timeout;
  while (Date.now() < end) {
    try { if (await fn()) return; } catch { /* Документ может перегружаться. */ }
    await pause(150);
  }
  throw new Error('Истёк срок проверки: ' + title);
}

async function cdp(port) {
  const targets = await (await fetch('http://127.0.0.1:' + port + '/json/list')).json();
  const socket = new WebSocket(targets.find(item => item.type === 'page').webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener('open', resolve, {once:true});
    socket.addEventListener('error', reject, {once:true});
  });
  const pending = new Map();
  const errors = [];
  let sequence = 0, dialogs = 0;
  socket.addEventListener('message', message => {
    const data = JSON.parse(message.data);
    if (data.id) {
      const item = pending.get(data.id);
      if (!item) return;
      pending.delete(data.id);
      data.error ? item.reject(new Error(data.error.message)) : item.resolve(data.result);
    } else if (data.method === 'Page.javascriptDialogOpening') {
      dialogs++;
      void send('Page.handleJavaScriptDialog', {accept:false});
    } else if (data.method === 'Runtime.exceptionThrown') {
      errors.push(data.params.exceptionDetails.exception?.description || data.params.exceptionDetails.text);
    }
  });
  function send(method, params = {}) {
    const id = ++sequence;
    return new Promise((resolve, reject) => {
      pending.set(id, {resolve,reject});
      socket.send(JSON.stringify({id,method,params}));
    });
  }
  return {send, errors, close:() => socket.close(), dialogs:() => dialogs};
}

async function main() {
  const edge = process.env.EDGE_BIN || path.join(process.env['ProgramFiles(x86)'] || '',
    'Microsoft', 'Edge', 'Application', 'msedge.exe');
  const profile = await fs.mkdtemp(path.join(os.tmpdir(), 'agentos-scene-edge-'));
  const browser = spawn(edge, ['--headless=new','--no-first-run','--no-default-browser-check',
    '--disable-background-networking','--disable-component-update','--enable-unsafe-swiftshader',
    '--use-angle=swiftshader','--remote-debugging-port=0','--user-data-dir='+profile,'about:blank'],
    {stdio:'ignore', windowsHide:true});
  let debug, inspect;
  try {
    const portFile = path.join(profile,'DevToolsActivePort');
    await waitFor(async () => (await fs.stat(portFile)).size, 'запуск Edge');
    debug = await cdp((await fs.readFile(portFile,'utf8')).split(/\s/)[0]);
    const {send} = debug;
    const evalJS = async expression => {
      const result = await send('Runtime.evaluate',{expression, returnByValue:true, awaitPromise:true});
      if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || expression);
      return result.result.value;
    };
    inspect = evalJS;
    const byText = (selector, name) => `[...document.querySelectorAll(${JSON.stringify(selector)})].find(
      el => el.textContent.trim() === ${JSON.stringify(name)} && el.getClientRects().length)`;
    const click = async (selector, name) => {
      const expr = byText(selector,name);
      await waitFor(() => evalJS(`Boolean(${expr} && !(${expr}).disabled)`), name);
      await evalJS(`(${expr}).click()`);
    };
    const set = (selector, value) => evalJS(`(() => {
      const field=document.querySelector(${JSON.stringify(selector)});
      field.value=${JSON.stringify(value)};
      field.dispatchEvent(new Event('input',{bubbles:true}));
      field.dispatchEvent(new Event('change',{bubbles:true}));
    })()`);
    const tab = (name) => click('#v3-tools button', name);
    await send('Page.enable');
    await send('Runtime.enable');
    await send('Page.addScriptToEvaluateOnNewDocument',{source:`
      if (location.origin === ${JSON.stringify(origin)}) {
        sessionStorage.setItem('agentos-token','scene-smoke-token');
        sessionStorage.setItem('agentos-project','studio-smoke');
        sessionStorage.setItem('agentos-section','scene');
      }`});
    const viewport = (width,height) => send('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false});
    await viewport(1440,960);
    await send('Page.navigate',{url:origin+'/'});
    await waitFor(() => evalJS("document.body.dataset.workspace === 'scene' && document.querySelectorAll('#v3-tools button').length===7"),'3D Studio');
    assert.deepEqual(await evalJS("[...document.querySelectorAll('#v3-tools button')].map(x=>x.textContent).sort()"), [...labels].sort());
    await tab('Галерея');
    await waitFor(() => evalJS("document.querySelector('#scene-secondary').textContent.includes('Готовых моделей пока нет')"),'пустая галерея');
    await tab('Нейро-генерация 3D');
    await waitFor(() => evalJS("document.querySelector('#scene-secondary').textContent.includes('Не настроено: модель не установлена; требуется проверка лицензии')"),'статус нейро-пути');
    await tab('Обычные модели');
    await waitFor(() => evalJS("import('/static/panel.js').then(({state}) => state.projectId === 'studio-smoke' && !document.querySelector('.scene-form').closest('[inert]'))"),"проект и черновик");
    await tab('Игровые ассеты');
    if (process.argv.includes('--clips')) {
      await set('#scene-backend','character');
      await set('#scene-prompt','Knight with a cloak and shield in an A-pose');
      await click('.scene-form button','Создать модель');
      const selector = '[aria-label="Клип анимации"]';
      await waitFor(() => evalJS(`document.querySelectorAll('${selector} option').length === 4`),'четыре клипа',150000);
      const names = await evalJS(`[...document.querySelectorAll('${selector} option')].map(opt=>opt.value)`);
      assert.deepEqual(names.sort(), ['Idle','Run','Walk','Wave']);
      await click('.scene-view-tools button','Анимация');
      for (const clip of names) {
        await set(selector, clip);
        await waitFor(() => evalJS(`document.querySelector('.scene-viewport canvas').dataset.clip === ${JSON.stringify(clip)}
          && Number(document.querySelector('.scene-viewport canvas').dataset.clipTime) > .02`), 'проигрывание ' + clip);
      }
      assert.deepEqual(debug.errors, []);
      console.log('Проверены выбор и воспроизведение Idle, Walk, Run, Wave в панели.');
      return;
    }
    await set('#scene-backend','prop');
    await set('#scene-prompt','Oak tree with a thick gnarled trunk, exposed roots and chunky canopy.');
    await set('#scene-asset-style','mid');
    await set('#scene-variants','2');
    assert.equal(await evalJS("document.querySelector('#scene-backend').value"),"prop");
    assert.equal(await evalJS("document.querySelector('#scene-variants').value"),"2");
    await click('.scene-form button','Создать модель');
    await waitFor(() => evalJS(`fetch("/tasks?kind=scene&project_id=studio-smoke",{headers:{Authorization:"Bearer scene-smoke-token"}})
      .then(x=>x.json()).then(x=>x.length===2)`),"варианты в очереди",12000);
    await waitFor(() => evalJS("document.querySelector('.scene-candidates').textContent.includes('Вариант 2 · Готово')"),'сборка двух вариантов',90000);
    await click('.scene-candidates button','Вариант 2 · Готово');
    await waitFor(() => evalJS("Boolean(document.querySelector('.scene-viewport canvas'))"),'настоящий WebGL GLB');
    await evalJS("document.querySelector('[aria-label=Автовращение]').click()");
    await waitFor(() => evalJS("document.querySelector('[aria-label=Автовращение]')?.getAttribute('aria-pressed') === 'true'"),'автовращение');
    await set('[aria-label="Оценка владельца"]','4');
    await click('.scene-rating button','Сохранить оценку');
    await waitFor(() => evalJS("document.querySelector('#scene-checks').textContent.includes('4 из 5')"),'оценка владельца');
    await waitFor(() => evalJS(`fetch('/projects/studio-smoke/ui-state',{headers:{Authorization:'Bearer scene-smoke-token'}})
      .then(x=>x.json()).then(x=>Boolean(x.scene?.taskId))`),'запись черновика');
    await send('Page.reload');
    await waitFor(() => evalJS("document.querySelector('#scene-checks')?.textContent.includes('4 из 5') && Boolean(document.querySelector('.scene-viewport canvas'))"),'F5: выбор и оценка');
    assert.equal(await evalJS("document.querySelector('#scene-asset-style').value"),'mid');
    for (const [w,h] of [[360,800],[768,960],[1024,768],[1440,960]]) {
      await viewport(w,h);
      await pause(250);
      assert(await evalJS('document.documentElement.scrollWidth <= innerWidth + 1'), 'переполнение страницы ' + w);
      assert(await evalJS("document.querySelector('#v3-tools').getBoundingClientRect().width > 0"), 'вкладки ' + w);
      console.log('ok viewport '+w+'×'+h);
    }
    await tab('Параметрика');
    await waitFor(() => evalJS("document.querySelector('[aria-label=\"Шаблон OpenSCAD\"] option[value=\"mounting-plate:1\"]') !== null"),'каталог печати');
    await set('[aria-label="Шаблон OpenSCAD"]','mounting-plate:1');
    await click('.scene-template-card button','Создать по шаблону');
    await waitFor(() => evalJS("document.querySelector('.scene-view-info')?.textContent.includes('model.stl')"),'пластина STL',45000);
    await tab('Подготовка товара');
    await waitFor(() => evalJS("document.querySelector('#scene-secondary').textContent.includes('Анализ STL')"),'производный товар');
    await click('#scene-secondary button','Подготовить файлы');
    await waitFor(() => evalJS("document.querySelector('#scene-checks').textContent.includes('Объём принтера')"),'анализ печатного товара',45000);
    await tab('Галерея');
    await waitFor(() => evalJS("[...document.querySelectorAll('#scene-secondary button')].some(b=>b.textContent==='В корзину')"),'галерея с результатами');
    await evalJS("[...document.querySelectorAll('#scene-secondary button')].find(b=>b.textContent==='В корзину').click()");
    await waitFor(() => evalJS(`fetch("/tasks?kind=scene&project_id=studio-smoke&archived=true",{headers:{Authorization:"Bearer scene-smoke-token"}})
      .then(x=>x.json()).then(x=>x.length===1)`),"архивация версии");
    await tab('Корзина');
    await click('#scene-secondary button','Восстановить версию');
    await waitFor(() => evalJS("document.querySelector('#scene-secondary').textContent.includes('Корзина пуста')"),'восстановление');
    assert.equal(debug.dialogs(),0,'нативные диалоги');
    assert.deepEqual(debug.errors,[],'ошибки JavaScript');
    console.log('ok 3D Studio: варианты, GLB, ротация, рейтинг, F5, OpenSCAD, товар, галерея и корзина');
  } catch (error) {
    if (inspect) console.error(await inspect(`({workspace:document.body.dataset.workspace,
      task:document.querySelector(".scene-view-badge")?.textContent,
      inputs:[...document.querySelectorAll(".scene-form input,.scene-form select,.scene-form textarea")].map(x=>[x.id,x.value,x.validity?.valid]),
      tabs:[...document.querySelectorAll("#v3-tools button[aria-pressed=true]")].map(x=>x.textContent),
      notices:[...document.querySelectorAll("[role=alert],.toast")].map(x=>x.textContent)})`).catch(()=>null));
    if (debug?.errors.length) console.error(debug.errors);
    throw error;
  } finally {
    if (debug) {
      await Promise.race([debug.send('Browser.close').catch(() => {}),pause(1500)]);
      debug.close();
    }
    browser.kill();
    if (path.dirname(profile) === path.resolve(os.tmpdir())) {
      await fs.rm(profile,{recursive:true,force:true,maxRetries:3}).catch(() => {});
    }
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
