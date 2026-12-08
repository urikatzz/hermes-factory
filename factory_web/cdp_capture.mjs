// Minimal Chrome DevTools Protocol driver (no dependencies; Node 22+ has fetch and WebSocket).
// Opens the page in a fresh target at an exact viewport, waits, presses keys, writes a PNG screenshot and a JSON account of the browser.
// With --layout it also writes how the page presents itself: every element's visibility, box and computed style (capture.py compares a capture
// state with normal play this way: the capture may set game state, never change how the page looks).
// Usage: node cdp_capture.mjs --port P --url U --width W --height H --wait MS --steps JSON --out PNG --info JSON [--layout JSON] --timeout MS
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
const layoutPath = arg('layout');
const deadline = Date.now() + parseInt(arg('timeout', '90000'), 10);

const KEYS = {
  ArrowUp: ['ArrowUp', 38], ArrowDown: ['ArrowDown', 40], ArrowLeft: ['ArrowLeft', 37], ArrowRight: ['ArrowRight', 39],
  Space: ['Space', 32, ' '], Enter: ['Enter', 13, '\r'], Escape: ['Escape', 27], Tab: ['Tab', 9], Backspace: ['Backspace', 8],
};
// Pre-order walk of the body. path = tag, #id and child index from the body, so the same element has the same path in both pages whatever classes
// the game state toggles. text = the element's whole text, digits included (a box that holds text may follow it). Canvas, SVG and iframe content
// is the game's drawing, not page presentation, so only their own box and style count. An animated element is marked: its style may differ by timing.
const PROPS = ['display', 'position', 'font-size', 'font-weight', 'font-family', 'font-style', 'line-height', 'letter-spacing', 'text-transform', 'text-align',
  'color', 'background-color', 'background-image', 'border-top-width', 'border-right-width', 'border-bottom-width', 'border-left-width', 'border-top-color',
  'border-radius', 'padding-top', 'padding-right', 'padding-bottom', 'padding-left', 'margin-top', 'margin-right', 'margin-bottom', 'margin-left',
  'min-width', 'min-height', 'max-width', 'max-height', 'gap', 'opacity', 'transform', 'filter', 'box-shadow', 'z-index', 'object-fit'];
const LAYOUT = `(() => {
  const props = ${JSON.stringify(PROPS)};
  const skip = new Set(['SCRIPT', 'STYLE', 'LINK', 'META', 'TEMPLATE', 'NOSCRIPT', 'TITLE', 'HEAD']);
  const items = [];
  const visit = (el, path) => {
    const style = getComputedStyle(el);
    const box = el.getBoundingClientRect();
    const shown = style.display !== 'none' && style.visibility !== 'hidden' && parseFloat(style.opacity || '1') > 0 && box.width > 0 && box.height > 0;
    const values = {};
    for (const prop of props) values[prop] = style.getPropertyValue(prop).slice(0, 120);
    items.push({ path, shown, box: [box.left, box.top, box.width, box.height].map((v) => Math.round(v)), style: values,
                 text: (el.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 80), animated: el.getAnimations ? el.getAnimations().length > 0 : false });
    if (['CANVAS', 'IFRAME', 'VIDEO'].includes(el.tagName) || el.namespaceURI === 'http://www.w3.org/2000/svg') return;
    [...el.children].forEach((child, i) => {
      if (!skip.has(child.tagName)) visit(child, path + '>' + child.tagName.toLowerCase() + (child.id ? '#' + child.id : '') + ':' + i);
    });
  };
  visit(document.body, 'body');
  return items;
})()`;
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
if (layoutPath) {
  const read = await send('Runtime.evaluate', { expression: LAYOUT, returnByValue: true }, sessionId);
  if (read.exceptionDetails || !Array.isArray(read.result && read.result.value)) fail('the page layout could not be read: ' + JSON.stringify(read.exceptionDetails || read.result).slice(0, 300));
  writeFileSync(layoutPath, JSON.stringify(read.result.value));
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
