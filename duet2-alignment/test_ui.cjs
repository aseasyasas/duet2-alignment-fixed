// Run with node --test test_ui.cjs (no browser packages required).
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function page() {
  const read = name => fs.readFileSync(path.join(__dirname, 'static', name), 'utf8');
  const html = read('index.html');
  const elements = new Map();
  for (const [, tag, id] of html.matchAll(/<(\w+)[^>]*? id="([^"]+)"/g)) {
    elements.set(id, { tag, id, handlers: {}, hasAttribute: () => false,
      addEventListener(name, fn) { this.handlers[name] = fn; } });
  }
  const calls = [];
  const config = { board: { ip: '127.0.0.1', mock: true }, axes: [], defaults: {} };
  const tick = () => new Promise(resolve => setImmediate(resolve));
  const ctx = vm.createContext({
    document: {
      getElementById: id => elements.get(id),
      querySelectorAll: tag => Array.from(elements.values()).filter(el => el.tag === tag),
    },
    setInterval() {}, setTimeout() {}, clearTimeout() {},
    fetch: async (url, options) => {
      calls.push({ url, options });
      const data = await ctx.reply(url, options);
      return { ok: data.ok !== false, status: data.ok === false ? 502 : 200, json: async () => data };
    },
    reply: url => ({ '/api/config': config, '/api/macros': [], '/api/connect': { ok: true, mock: true },
      '/api/position': { ok: true, position: { X: 0 } } })[url],
  });
  ctx.window = ctx;
  for (const [, file] of html.matchAll(/<script src="\/static\/([^"]+)"/g)) {
    vm.runInContext(read(file), ctx, { filename: file });
    if (file === 'render.js') {
      for (const name of ['renderSettings', 'renderMacros', 'renderAxes', 'renderPosition']) ctx[name] = () => {};
    }
  }
  return { ctx, elements, calls, tick };
}

test('page loads its scripts, then connects using the selected settings', async () => {
  const { ctx, elements, calls, tick } = page();
  await tick();
  assert.equal(elements.get('btn-home').disabled, true);
  await ctx.pollPosition();
  assert.deepEqual(calls.map(r => r.url), ['/api/config', '/api/macros']);
  await elements.get('btn-connect').handlers.click();
  await tick();
  assert.deepEqual(calls.slice(2).map(r => r.url), ['/api/connect', '/api/position']);
  assert.equal(JSON.parse(calls[2].options.body).mock, true);
  assert.equal(elements.get('btn-home').disabled, false);
  assert.equal(ctx.AppState.position.X, 0);
});

test('duplicate click cannot submit a second move and failed reads clear coordinates', async () => {
  const { ctx, calls, elements, tick } = page();
  await tick();
  await ctx.connect();
  await tick();
  let finish;
  ctx.reply = url => url === '/api/move' ? new Promise(r => { finish = r; }) : { ok: false, error: 'offline' };
  const first = ctx.moveAxis('X', 1, 0.1);
  await ctx.moveAxis('X', 1, 0.1);
  assert.equal(elements.get('btn-home').disabled, true);
  assert.equal(calls.filter(r => r.url === '/api/move').length, 1);
  finish({ ok: true });
  await first;
  assert.equal(elements.get('btn-home').disabled, false);
  assert.equal(Object.keys(ctx.AppState.position).length, 0);
});

test('pending polls coalesce and stale data cannot be saved as a macro', async () => {
  const { ctx, calls, elements, tick } = page();
  await tick();
  await ctx.connect();
  await tick();
  calls.length = 0;
  let finish;
  ctx.reply = () => new Promise(r => { finish = r; });
  const first = ctx.pollPosition();
  const second = ctx.pollPosition();
  assert.equal(calls.length, 1);
  finish({ ok: true, position: { X: 1 } });
  await Promise.all([first, second]);
  elements.get('macro-name').value = 'position';
  ctx.reply = () => ({ ok: true, stale: true, position: { X: 1 } });
  await ctx.addMacro();
  assert.equal(calls.filter(r => r.url === '/api/macros').length, 0);
});

test('failed connect shows server error and keeps motion disabled', async () => {
  const { ctx, calls, elements, tick } = page();
  await tick();
  ctx.reply = () => ({ ok: false, error: 'wrong password' });
  await ctx.connect();
  assert.match(elements.get('toast').textContent, /wrong password/);
  assert.equal(elements.get('btn-home').disabled, true);
  assert.equal(calls.filter(r => r.url === '/api/position').length, 0);
});