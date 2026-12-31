// The interface: the screen, the keyboard, the mouse and the list of ports.
// Nothing in this file knows how the switch is spoken to; that is session.js.

import { Session } from './session.js';
import { usageFor, LEFT_CONTROL, LEFT_ALT, DELETE } from './keys.js';
import { MOUSE_ABSOLUTE, MOUSE_RELATIVE } from './avsp.js';
import { readSwitch, portsOf, firmwareOf } from './manage.js';

const PORTS = 16;
const $ = id => document.getElementById(id);
const canvas = $('screen'), context = canvas.getContext('2d', { alpha: false });
const stage = $('stage');

let session = null;
let image = null;             // ImageData sharing memory with the decoder's picture
let drawQueued = false;
const held = new Set();       // keys currently down, so they can be released if focus is lost
let buttons = 0;
let lastMouse = 0;
let wasLive = false;          // the session now ending did show a picture
let askedToClose = false;
let retries = 0;              // reconnections in a row that did not reach a picture
const MAX_RETRIES = 3;

// ---- the list of ports ----

const wanted = new URLSearchParams(location.search);
const startPort = Number(wanted.get('port')) || Number(localStorage.getItem('port')) || 1;
for (let port = 1; port <= PORTS; port++) {
  const label = document.createElement('label');
  label.innerHTML = `<input type="radio" name="port" value="${port}"><span>${port}</span>`;
  label.dataset.port = port;
  if (port === startPort) label.firstChild.checked = true;
  $('ports').append(label);
}

// ---- what is on each port (read from the switch's management port, without logging in) ----

const BRIDGE = (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host;
const REFRESH_MS = 15000;
let known = null;             // the last list of ports, or null if the switch could not be asked
let asking = false;

const selectedPort = () => Number(new FormData($('login')).get('port'));

function describePort() {
  const box = $('about-port');
  box.textContent = '';
  if (!known) return;
  const port = known.find(p => p.port === selectedPort());
  if (!port) return;
  const strong = document.createElement('b');
  strong.textContent = `Port ${port.port}`;
  box.append(strong);
  const say = (text, className) => {
    const span = document.createElement('span');
    span.textContent = text;
    if (className) span.className = className;
    box.append(' · ', span);
  };
  if (port.state === 'empty') return say('nothing has been connected here');
  if (port.state === 'offline') return say('the module that was here is not answering');
  if (port.name) say(port.name);
  say(`${port.type} module ${port.eid}`);
  say(`firmware ${port.firmware}`);
  if (port.state === 'upgrading') say('the switch is updating this module: do not unplug it', 'warn');
  else if (port.inUse) say('in use');
  return undefined;
}

async function askSwitch() {
  if (asking) return;
  asking = true;
  try {
    const state = await readSwitch({ bridge: BRIDGE });
    known = portsOf(state);
    $('switch').textContent = [state.name, firmwareOf(state)].filter(Boolean).join(' · ');
    $('ports').classList.add('known');
    for (const label of $('ports').querySelectorAll('label')) {
      const port = known.find(p => p.port === Number(label.dataset.port));
      label.hidden = !port;                              // a switch with fewer ports
      if (!port) continue;
      label.dataset.state = port.state;
      label.dataset.inUse = port.inUse;
      label.title = port.state === 'empty' ? 'nothing connected' : port.state === 'offline' ? 'not answering'
        : [port.name, port.eid, port.state === 'upgrading' ? 'being updated' : port.inUse ? 'in use' : ''].filter(Boolean).join(' · ');
    }
  } catch (error) {
    // The page works without this: the ports are then simply not annotated.
    known = null;
    $('ports').classList.remove('known');
    $('switch').textContent = '';
  }
  describePort();
  asking = false;
}

$('ports').addEventListener('change', describePort);
askSwitch();
setInterval(() => { if (!document.hidden) askSwitch(); }, REFRESH_MS);
$('user').value = wanted.get('user') || localStorage.getItem('user') || 'Admin';

// ---- status ----

function notice(title, detail = '') {
  $('notice-title').textContent = title;
  $('notice-detail').textContent = detail;
}

const WORDS = {
  connecting: ['Connecting', 'Reaching the switch.'],
  'logging in': ['Logging in', ''],
  'starting video': ['Starting video', 'Waiting for the first picture.'],
};

function onState(state, detail) {
  $('state').textContent = state;
  $('state').dataset.state = state;
  const live = state === 'live';
  stage.classList.toggle('live', live);
  for (const id of ['cad', 'refresh', 'disconnect']) $(id).disabled = state === 'closed';
  if (state === 'closed' || state === 'live') setTimeout(askSwitch, 400);     // "in use" has just changed
  if (state === 'closed') {
    session = null;
    held.clear();
    $('connect').disabled = false;
    if (document.pointerLockElement === canvas) document.exitPointerLock();
    // The switch closes a session nobody has typed into for a while (15 minutes
    // by default). If this one was working and nobody asked for it to end, open
    // it again, a few times at most: a wrong password must not be tried forever.
    const again = !askedToClose && $('stay').checked && (wasLive || retries > 0) && retries < MAX_RETRIES;
    wasLive = false;
    if (again) {
      retries += 1;
      notice('Reconnecting', detail);
      setTimeout(() => { if (!session && !askedToClose) start(); }, 1500 * retries);
    } else {
      retries = 0;
      notice(askedToClose ? 'Disconnected' : 'Connection ended', askedToClose ? 'Pick a port and connect.' : detail);
    }
  } else if (state === 'no signal') {
    notice('No signal', detail);
  } else if (WORDS[state]) {
    notice(...WORDS[state]);
  } else if (live) {
    wasLive = true;
    retries = 0;
    canvas.focus();
  }
}

function onLeds(leds) {
  for (const name of ['num', 'caps', 'scroll']) $('led-' + name).classList.toggle('on', leds[name]);
}

// ---- the screen ----

function onFrame() {
  if (drawQueued) return;
  drawQueued = true;
  requestAnimationFrame(draw);
}

function draw() {
  drawQueued = false;
  if (!session) return;
  const decoder = session.decoder;
  if (decoder.resized || !image) {
    canvas.width = decoder.width;
    canvas.height = decoder.height;
    image = new ImageData(new Uint8ClampedArray(decoder.pixels.buffer), decoder.width, decoder.height);
    $('size').textContent = `${decoder.width} × ${decoder.height}`;
    decoder.dirtyTop = 0;
    decoder.dirtyBottom = decoder.height - 1;
  }
  if (decoder.dirtyBottom >= decoder.dirtyTop) {
    const rows = decoder.dirtyBottom - decoder.dirtyTop + 1;
    context.putImageData(image, 0, 0, 0, decoder.dirtyTop, decoder.width, rows);
  }
  decoder.clearDirty();
}

// ---- connecting ----

$('login').addEventListener('submit', event => {
  event.preventDefault();
  retries = 0;
  start();
});

function start() {
  if (session) return;
  askedToClose = false;
  if (!globalThis.forge) {
    notice('A file is missing', 'web/vendor/forge.min.js was not found. Run "npm install && npm run vendor" in the web folder.');
    return;
  }
  const port = Number(new FormData($('login')).get('port'));
  localStorage.setItem('port', String(port));
  localStorage.setItem('user', $('user').value);
  image = null;
  $('connect').disabled = true;
  session = new Session({
    forge: globalThis.forge,
    bridge: BRIDGE,
    user: $('user').value, password: $('password').value, port,
    onState, onFrame, onLeds,
  });
  session.connect();
}

$('disconnect').addEventListener('click', () => {
  askedToClose = true;
  if (session) session.close();
});
$('refresh').addEventListener('click', () => { if (session) { session.refresh(); canvas.focus(); } });
$('fullscreen').addEventListener('click', () => {
  if (document.fullscreenElement) document.exitFullscreen();
  else document.documentElement.requestFullscreen();
  canvas.focus();
});
$('cad').addEventListener('click', () => {
  if (!session) return;
  for (const usage of [LEFT_CONTROL, LEFT_ALT, DELETE]) session.key(usage, true);
  for (const usage of [DELETE, LEFT_ALT, LEFT_CONTROL]) session.key(usage, false);
  canvas.focus();
});

// ---- keyboard: only while the screen has the focus ----

canvas.addEventListener('keydown', event => {
  if (!session) return;
  const usage = usageFor(event.code);
  if (!usage) return;
  event.preventDefault();
  if (event.repeat) return;                 // the server repeats held keys itself
  held.add(usage);
  session.key(usage, true);
});

canvas.addEventListener('keyup', event => {
  if (!session) return;
  const usage = usageFor(event.code);
  if (!usage) return;
  event.preventDefault();
  held.delete(usage);
  session.key(usage, false);
});

function releaseEverything() {
  if (session) for (const usage of held) session.key(usage, false);
  held.clear();
  if (session && buttons) { buttons = 0; sendMouse(null, 0, 0, 0); }
}
canvas.addEventListener('blur', releaseEverything);
window.addEventListener('blur', releaseEverything);

// ---- mouse ----

let position = { x: 0, y: 0 };

function sendMouse(event, dx, dy, wheel) {
  if (!session || session.state !== 'live') return;
  if (document.pointerLockElement === canvas) {
    session.mouse(MOUSE_RELATIVE, buttons, dx, dy, wheel);
    return;
  }
  if (event) {
    const box = canvas.getBoundingClientRect();
    position = {
      x: Math.max(0, Math.min(canvas.width - 1, Math.round((event.clientX - box.left) * canvas.width / box.width))),
      y: Math.max(0, Math.min(canvas.height - 1, Math.round((event.clientY - box.top) * canvas.height / box.height))),
    };
  }
  session.mouse(MOUSE_ABSOLUTE, buttons, position.x, position.y, wheel);
}

canvas.addEventListener('mousemove', event => {
  const now = performance.now();
  if (now - lastMouse < 25 && document.pointerLockElement !== canvas) return;     // about forty a second is plenty
  lastMouse = now;
  sendMouse(event, event.movementX, event.movementY, 0);
});
for (const type of ['mousedown', 'mouseup']) {
  canvas.addEventListener(type, event => {
    event.preventDefault();
    canvas.focus();
    buttons = event.buttons & 0x1F;         // the browser's bits are the switch's: left 1, right 2, middle 4
    if (type === 'mousedown' && $('relative').checked && document.pointerLockElement !== canvas) {
      canvas.requestPointerLock();
      return;
    }
    sendMouse(event, 0, 0, 0);
  });
}
canvas.addEventListener('wheel', event => {
  event.preventDefault();
  sendMouse(event, 0, 0, event.deltaY > 0 ? -1 : 1);
}, { passive: false });
canvas.addEventListener('contextmenu', event => event.preventDefault());
$('relative').addEventListener('change', () => {
  if (!$('relative').checked && document.pointerLockElement === canvas) document.exitPointerLock();
});

window.addEventListener('beforeunload', () => session && session.close());

if (wanted.get('connect') === '1') $('login').requestSubmit();
