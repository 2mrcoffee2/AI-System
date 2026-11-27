// Смоук Video Studio в настоящем браузере на подставном backend (tests/e2e/video_stub.py).
// Только для разработки: ни скрипт, ни подставной backend в пакет `agentos` не входят.
//
// Запуск:
//   python3 tests/e2e/video_stub.py --port 18766 --token stub-token   # в отдельном окне
//   cd tests/e2e && npm install && node video_smoke.cjs [--screenshots]
//
// Браузер: установленный Microsoft Edge или Chrome (channel), загрузка браузеров Playwright не нужна.
'use strict';
const fs = require('fs');
const path = require('path');
const {chromium} = require('playwright-core');

const ORIGIN = process.env.VIDEO_STUB_ORIGIN || 'http://127.0.0.1:18766';
const TOKEN = process.env.VIDEO_STUB_TOKEN || 'stub-token';
const SHOTS = path.resolve(__dirname, '..', '..', 'docs', 'panel-screenshots');
const failures = [];
const check = (condition, message) => {
  if (!condition) failures.push(message);
  console.log((condition ? 'ok   ' : 'FAIL ') + message);
};
const control = params => fetch(ORIGIN + '/stub/control?' + new URLSearchParams(params)).then(r => r.json());
// Закрытая вкладка отменяет свои запросы; такой отказ не должен ронять отчёт о проверках.
process.on('unhandledRejection', error => {
  if (String(error).includes('TargetClosedError')) return;
  console.error(error);
  process.exit(2);
});
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));

/** Дождаться текста в правой колонке Video Studio. */
async function waitForSide(page, text, timeout = 30000) {
  const deadline = Date.now() + timeout;
  for (;;) {
    const content = await page.locator('.v3-video-side').innerText().catch(() => '');
    if (content.includes(text)) return content;
    if (Date.now() > deadline) return content;
    await wait(300);
  }
}

async function openPanel(browser, {width = 1440, height = 900, theme = 'dark'} = {}) {
  const context = await browser.newContext({viewport: {width, height}, colorScheme: theme, locale: 'ru-RU'});
  await context.addInitScript(([token, space]) => {
    sessionStorage.setItem('agentos-token', token);
    sessionStorage.setItem('agentos-v3-workspace', space);
  }, [TOKEN, 'video']);
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(String(error)));
  page.on('console', message => { if (message.type() === 'error') errors.push(message.text()); });
  page.on('response', response => {
    if (response.status() >= 400) errors.push('HTTP ' + response.status() + ' ' + new URL(response.url()).pathname);
  });
  const urls = [];
  page.on('request', request => urls.push(request.url()));
  await page.goto(ORIGIN + '/');
  await page.locator('.v3-video').waitFor();
  return {context, page, errors, urls};
}

async function fill(page, prompt, text) {
  await page.locator('#video-prompt').fill(prompt);
  await page.locator('#video-text').fill(text);
}

async function main() {
  const screenshots = process.argv.includes('--screenshots');
  await control({ready: 1, empty: 0, speed: '0.6'});
  let browser;
  for (const channel of ['msedge', 'chrome']) {
    try {
      // Без флага браузер запрещает автозапуск видео без клика, и проверку воспроизведения не сделать.
      browser = await chromium.launch({channel, args: ['--autoplay-policy=no-user-gesture-required']});
      break;
    } catch { /* пробуем следующий */ }
  }
  if (!browser) throw new Error('Не найден установленный Edge или Chrome');

  // 1. Недоступная среда: конкретная серверная причина и заблокированная кнопка.
  await control({ready: 0});
  let session = await openPanel(browser);
  let page = session.page;
  let reason = '';
  for (let i = 0; i < 40; i++) {
    reason = await page.locator('.v3-video-reason').innerText();
    if (!reason.includes('Проверяем среду')) break;
    await wait(250);
  }
  check(reason.includes('FFmpeg не найден в PATH') && reason.includes('ComfyUI не отвечает'),
    'при неготовой среде показаны серверные причины: ' + reason.split('\n')[0]);
  check(await page.getByRole('button', {name: 'Собрать ролик'}).isDisabled(),
    'при неготовой среде кнопка запуска заблокирована');
  await session.context.close();

  // 2. Готовая среда: запуск одного ролика, этапы, предпросмотр, перемотка и скачивание.
  await control({ready: 1});
  session = await openPanel(browser);
  page = session.page;
  const submitButton = page.getByRole('button', {name: 'Собрать ролик'});
  await submitButton.and(page.locator(':not([disabled])')).waitFor({timeout: 10000}).catch(() => {});
  check(await submitButton.isEnabled(), 'при готовой среде запуск доступен');
  await fill(page, 'Slow pan across a pottery studio', 'A quiet morning at the pottery studio.');
  await page.getByRole('button', {name: 'Собрать ролик'}).click();
  check((await waitForSide(page, 'Задача', 5000)).includes('Задача'), 'карточка задачи появилась сразу после отправки');
  const stages = new Set();
  for (let i = 0; i < 30; i++) {
    const content = await page.locator('.v3-video-side').innerText().catch(() => '');
    for (const stage of ['Проверки среды', 'Ожидание GPU', 'Генерация сцен', 'Озвучка', 'Распознавание речи',
      'Сборка ролика', 'Публикация', 'Готово']) if (content.includes(stage)) stages.add(stage);
    if (content.includes('Готово')) break;
    await wait(400);
  }
  check(stages.size >= 3, 'показаны промежуточные этапы: ' + [...stages].join(', '));
  await page.locator('.v3-videoframe video').waitFor({timeout: 20000});
  const playback = await page.evaluate(async () => {
    const video = document.querySelector('.v3-videoframe video');
    await video.play().catch(() => {});
    for (let i = 0; i < 50 && video.currentTime === 0; i++) await new Promise(resolve => setTimeout(resolve, 200));
    const played = video.currentTime;
    const playing = played > 0 || (!video.paused && video.readyState >= 3);
    video.currentTime = 4.2;
    await new Promise(resolve => setTimeout(resolve, 600));
    const seeked = video.currentTime;
    video.pause();
    return {played, playing, seeked, duration: video.duration, blob: video.currentSrc.startsWith('blob:')};
  });
  check(playback.blob, 'ролик проигрывается из Blob, а не по ссылке с токеном');
  check(playback.playing, 'воспроизведение идёт: ' + playback.played.toFixed(2) + ' с из ' + playback.duration);
  check(Math.abs(playback.seeked - 4.2) < 0.5, 'перемотка работает: ' + playback.seeked.toFixed(2) + ' с');
  const [download] = await Promise.all([
    page.waitForEvent('download', {timeout: 15000}).catch(() => null),
    page.getByRole('button', {name: 'Скачать ролик'}).click(),
  ]);
  check(Boolean(download) && download.suggestedFilename().endsWith('video.mp4'),
    'скачивание отдаёт MP4: ' + (download ? download.suggestedFilename() : 'файл не пришёл'));

  // 3. Выбранная задача переживает F5.
  const selected = await page.locator('.v3-video-side dd').first().innerText();
  await page.reload();
  await page.locator('.v3-video').waitFor();
  check((await waitForSide(page, selected, 10000)).includes(selected), 'выбранная задача восстановлена после F5: ' + selected);

  // 4. Отмена: подтверждение и настоящее состояние задачи.
  await control({speed: '4'});
  await fill(page, 'Another scene to stop halfway', 'Cancellation narration.');
  await page.getByRole('button', {name: 'Собрать ролик'}).click();
  await waitForSide(page, 'Выполняется', 15000);
  const cancelButton = page.locator('.v3-video-side').getByRole('button', {name: 'Отменить'});
  for (let i = 0; i < 40 && await cancelButton.isDisabled(); i++) await wait(250);
  check(await cancelButton.isEnabled(), 'у выполняемой задачи доступна отмена: '
    + (await page.locator('.v3-video-side').innerText()).replace(/\n/g, ' · ').slice(0, 90));
  await cancelButton.click();
  const dialog = page.locator('#action-dialog');
  await dialog.getByRole('heading', {name: 'Отмена ролика'}).waitFor();
  const [cancelResponse] = await Promise.all([
    page.waitForResponse(response => response.url().includes('/cancel'), {timeout: 10000}).catch(() => null),
    dialog.getByRole('button', {name: 'Подтвердить', exact: true}).click(),
  ]);
  check(Boolean(cancelResponse) && cancelResponse.status() === 200, 'подтверждение отправляет отмену по ID задачи');
  check((await waitForSide(page, 'Отмена запрошена', 10000)).includes('Отмена запрошена'),
    'карточка показывает настоящее состояние отмены');
  check((await waitForSide(page, 'Отменено', 20000)).includes('Отменено'), 'задача доходит до состояния «Отменено»');
  await control({speed: '0.6'});

  // 5. Пакет из трёх заданий, один отказ.
  await page.getByRole('button', {name: 'Пакетное производство'}).click();
  const add = page.getByRole('button', {name: 'Добавить задание'});
  await add.click();
  await add.click();
  check(await add.isDisabled(), 'больше трёх заданий добавить нельзя');
  const jobs = [['Slow pan across a pottery studio', 'First narration.'],
    ['fail this scene on purpose', 'Second narration.'],
    ['Close up of a spinning wheel', 'Third narration.']];
  for (const [index, [prompt, text]] of jobs.entries()) {
    await page.locator('#video-batch-prompt-' + index).fill(prompt);
    await page.locator('#video-batch-text-' + index).fill(text);
  }
  await page.getByRole('button', {name: 'Запустить пакет'}).click();
  await waitForSide(page, 'Идентификатор пакета', 15000);
  const batchText = await waitForSide(page, 'Готово 2 из 3', 60000);
  check(batchText.includes('Готово 2 из 3'), 'пакет показывает готовые ролики: ' + (batchText.match(/Готово \d из \d/) || [''])[0]);
  check(batchText.includes('ComfyUI вернул пустой результат для сцены'), 'отказ одного ролика показан причиной сервера');
  const batchId = (batchText.match(/Идентификатор пакета: (\w+)/) || [])[1];
  const taskIds = [...batchText.matchAll(/задача (\w+)/g)].map(match => match[1]);
  check(Boolean(batchId) && taskIds.length === 3 && !taskIds.some(id => batchId.startsWith(id)),
    'идентификатор пакета отличается от идентификаторов задач');

  // 6. Галерея, смена проекта и пустой проект.
  await page.getByRole('button', {name: 'Галерея', exact: true}).click();
  await page.locator('.gallery').waitFor({timeout: 15000});
  check(await page.locator('.gallery .tile').count() >= 2, 'галерея показывает готовые ролики проекта');
  await page.locator('#rail-project-select').selectOption('clips');
  await wait(1500);
  const otherProject = await page.locator('.v3-screen').innerText();
  check(otherProject.includes('Готовых роликов в проекте пока нет.'), 'в другом проекте галерея пуста');
  check(!otherProject.includes(taskIds[0]), 'ролики прежнего проекта не показываются после переключения');

  // 7. Телефон: колонки складываются, форма доступна.
  await page.locator('#rail-project-select').selectOption('shop');
  await page.getByRole('button', {name: 'Генерация видео'}).click();
  await page.setViewportSize({width: 390, height: 844});
  await wait(500);
  const columns = await page.evaluate(() => getComputedStyle(document.querySelector('.v3-video')).gridTemplateColumns);
  check(columns.split(' ').length === 1, 'на телефоне Video Studio складывается в одну колонку: ' + columns);
  check(await page.locator('#video-prompt').isVisible(), 'на телефоне форма запуска доступна');
  await page.setViewportSize({width: 1440, height: 900});

  // 8. Токен не попадает в адреса и в консоли нет ошибок.
  check(!session.urls.some(url => /token=|bearer/i.test(url)), 'ни один запрос не несёт токен в URL');
  check(session.errors.length === 0, 'нет ошибок JS в консоли' + (session.errors.length ? ': ' + session.errors.join(' | ') : ''));

  if (screenshots) {
    fs.mkdirSync(SHOTS, {recursive: true});
    await control({speed: '1.2'});
    for (const theme of ['dark', 'light']) {
      for (const [width, height] of [[1440, 900], [390, 844]]) {
        const shot = await openPanel(browser, {width, height, theme});
        await fill(shot.page, 'Slow pan across a pottery studio', 'A quiet morning at the pottery studio.');
        await wait(900);
        await shot.page.screenshot({path: path.join(SHOTS, `video-${theme}-${width}.png`), fullPage: true});
        // Прогресс и готовый ролик снимаем только на широком экране тёмной темы.
        if (theme === 'dark' && width === 1440) {
          await shot.page.getByRole('button', {name: 'Собрать ролик'}).click();
          await waitForSide(shot.page, 'Генерация сцен', 15000);
          await shot.page.screenshot({path: path.join(SHOTS, 'video-progress-dark-1440.png'), fullPage: true});
          await shot.page.locator('.v3-videoframe video').waitFor({timeout: 30000});
          await wait(600);
          await shot.page.screenshot({path: path.join(SHOTS, 'video-result-dark-1440.png'), fullPage: true});
          await shot.page.getByRole('button', {name: 'Пакетное производство'}).click();
          const more = shot.page.getByRole('button', {name: 'Добавить задание'});
          await more.click();
          await more.click();
          for (const [index, [prompt, text]] of jobs.entries()) {
            await shot.page.locator('#video-batch-prompt-' + index).fill(prompt);
            await shot.page.locator('#video-batch-text-' + index).fill(text);
          }
          await shot.page.getByRole('button', {name: 'Запустить пакет'}).click();
          await waitForSide(shot.page, 'Готово 2 из 3', 60000);
          await shot.page.locator('#feed').evaluate(node => node.scrollTo(0, 0));
          await wait(300);
          await shot.page.screenshot({path: path.join(SHOTS, 'video-batch-dark-1440.png'), fullPage: true});
        }
        await shot.page.close().catch(() => {});
        await shot.context.close().catch(() => {});
      }
    }
    console.log('Скриншоты: ' + SHOTS);
  }

  // Закрытие не должно ронять отчёт: ответы, пришедшие в закрытую вкладку, уже не важны.
  try {
    await session.page.close();
    await session.context.close();
    await browser.close();
  } catch { /* вкладка уже закрыта */ }
  console.log(failures.length ? '\n' + failures.length + ' проверок не прошло' : '\nВсе проверки прошли');
  process.exit(failures.length ? 1 : 0);
}

main().catch(error => { console.error(error); process.exit(2); });
