'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

(async () => {
  const filename = path.resolve(__dirname, '../../agentos/panel/static/project-drafts.js');
  const moduleUrl = 'data:text/javascript;base64,' + fs.readFileSync(filename).toString('base64');
  const {projectDrafts} = await import(moduleUrl);
  const writes = [];
  const drafts = projectDrafts(async (url, options) => {
    if (!options) return url.includes('/a/') ? {image: {prompt: 'маяк'}} : {};
    writes.push([url, JSON.parse(options.body)]);
  });
  drafts.save('a', 'code', {request: 'текст A'});
  assert.deepEqual(await drafts.load('b'), {});
  drafts.save('b', 'code', {request: 'текст B'});
  assert.deepEqual(await drafts.load('a'), {code: {request: 'текст A'}, image: {prompt: 'маяк'}});
  await Promise.all([drafts.flush('b', 'code'), drafts.flush('a', 'code')]);
  assert.deepEqual(writes, [
    ['/projects/b/ui-state/code', {request: 'текст B'}],
    ['/projects/a/ui-state/code', {request: 'текст A'}],
  ]);
  console.log('Черновики разделены по проекту и разделу, записи адресованы исходным проектам.');
})().catch(error => { console.error(error); process.exitCode = 1; });
