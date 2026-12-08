// Minimal Chrome DevTools Protocol driver (no dependencies; Node 22+ has fetch and WebSocket).
// Opens the page in a fresh target at an exact viewport, waits, presses keys, writes a PNG screenshot and a JSON account of the browser.
// Usage: node cdp_capture.mjs --port P --url U --width W --height H --wait MS --steps JSON --out PNG --info JSON --timeout MS
import { writeFileSync } from 'node:fs';

const arg = (name, fallback) => {
  const i = process.argv.indexOf('--' + name);
  return i > 0 && i + 1 < process.argv.length ? process.argv[i + 1] : fallback;
};
const port = arg('port');
const url = arg('url');
const width = parseInt(arg('width'), 10);
const height = parseInt(arg('height'), 10);
const wait = parseInt(arg('wait', '1500'), 10);
const steps = JSON.parse(arg('steps', '[]'));
const out = arg('out');
const infoPath = arg('info');
const deadline = Date.now() + parseInt(arg('timeout', '90000'), 10);

const KEYS = {
  ArrowUp: ['ArrowUp', 38], ArrowDown: ['ArrowDown', 40], ArrowLeft: ['ArrowLeft', 37], ArrowRight: ['ArrowRight', 39],
  Space: ['Space', 32, ' '], Enter: ['Enter', 13, '\r'], Escape: ['Escape', 27], Tab: ['Tab', 9], Backspace: ['Backspace', 8],
};
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, Math.max(0, Math.min(ms, deadline - Date.now()))));
const fail = (message) => { process.stderr.write('cdp_capture: ' + message + '\n'); process.exit(3); };
setTimeout(() => fail('timed out'), Math.max(1000, deadline - Date.now())).unref();

const version = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json().catch((e) => fail('no DevTools endpoint: ' + e));
const ws = new WebSocket(version.webSocketDebuggerUrl);
await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = () => reject(new Error('websocket error')); }).catch((e) => fail(String(e)));

let next = 0;
const pending = new Map();
const listeners = [];
const errors = [];
ws.onmessage = (message) => {
  const data = JSON.parse(typeof message.data === 'string' ? message.data : message.data.toString());
  if (data.id && pending.has(data.id)) {
    const { resolve, reject } = pending.get(data.id);
    pending.delete(data.id);
    if (data.error) reject(new Error(data.method + ' ' + JSON.stringify(data.error)));
    else resolve(data.result);
    return;
  }
  if (data.method === 'Runtime.exceptionThrown') {
    const d = data.params.exceptionDetails || {};
    errors.push('exception: ' + ((d.exception && d.exception.description) || d.text || 'unknown'));
  } else if (data.method === 'Log.entryAdded' && data.params.entry.level === 'error' && !/\/favicon\.ico$/.test(data.params.entry.url || '')) {
    errors.push('log: ' + data.params.entry.text + (data.params.entry.url ? ' (' + data.params.entry.url + ')' : ''));
  }
  for (const listener of listeners.slice()) listener(data);
};
const send = (method, params = {}, sessionId) => new Promise((resolve, reject) => {
  const id = ++next;
  pending.set(id, { resolve, reject });
  ws.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
});
const once = (method, sessionId) => new Promise((resolve) => {
  const listener = (data) => {
    if (data.method === method && data.sessionId === sessionId) {
      listeners.splice(listeners.indexOf(listener), 1);
      resolve(data.params);
    }
  };
  listeners.push(listener);
});

const { targetId } = await send('Target.createTarget', { url: 'about:blank' });
const { sessionId } = await send('Target.attachToTarget', { targetId, flatten: true });
await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false }, sessionId);
await send('Page.enable', {}, sessionId);
await send('Runtime.enable', {}, sessionId);
await send('Log.enable', {}, sessionId);
const loaded = once('Page.loadEventFired', sessionId);
const navigation = await send('Page.navigate', { url }, sessionId);
if (navigation.errorText) fail('the page did not load: ' + navigation.errorText);
await loaded;
await sleep(wait);
for (const step of steps) {
  if (step.key) {
    const [code, keyCode, text] = KEYS[step.key] || [step.key.length === 1 ? 'Key' + step.key.toUpperCase() : step.key, step.key.length === 1 ? step.key.toUpperCase().charCodeAt(0) : 0, step.key.length === 1 ? step.key : undefined];
    const key = step.key === 'Space' ? ' ' : step.key;
    const base = { key, code, windowsVirtualKeyCode: keyCode, nativeVirtualKeyCode: keyCode };
    await send('Input.dispatchKeyEvent', { type: text ? 'keyDown' : 'rawKeyDown', ...base, ...(text ? { text } : {}) }, sessionId);
    await send('Input.dispatchKeyEvent', { type: 'keyUp', ...base }, sessionId);
  }
  if (step.wait_ms) await sleep(step.wait_ms);
}
const shot = await send('Page.captureScreenshot', { format: 'png', fromSurface: true, captureBeyondViewport: false }, sessionId);
writeFileSync(out, Buffer.from(shot.data, 'base64'));
let gpu = '';
try {
  const system = await send('SystemInfo.getInfo');
  const device = ((system.gpu || {}).devices || [])[0] || {};
  gpu = device.deviceString || device.vendorString || '';
} catch (error) {
  gpu = '';
}
writeFileSync(infoPath, JSON.stringify({ product: version.Browser, user_agent: version['User-Agent'], protocol: version['Protocol-Version'], gpu, url, errors: errors.slice(0, 50) }, null, 1));
await send('Target.closeTarget', { targetId }).catch(() => {});
ws.close();
process.exit(0);
