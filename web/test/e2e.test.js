// End to end, without the hardware: the page's session code, through the real
// bridge, to the stand-in switch in fake-switch.js. Needs a C compiler.

import test, { before, after } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import net from 'node:net';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { Session } from '../js/session.js';
import { colorOf } from '../js/dvc.js';
import * as avsp from '../js/avsp.js';
import { startFakeSwitch } from './fake-switch.js';
import { readSwitch, portsOf, firmwareOf } from '../js/manage.js';

const forge = createRequire(import.meta.url)('node-forge');
const root = fileURLToPath(new URL('../..', import.meta.url));
const compiler = process.env.CC || 'cc';
let haveCompiler = true;
try { execFileSync(compiler, ['--version'], { stdio: 'ignore' }); } catch { haveCompiler = false; }

let fake, bridge, dir, bridgePort;

const freePort = () => new Promise(resolve => {
  const server = net.createServer().listen(0, '127.0.0.1', () => { const { port } = server.address(); server.close(() => resolve(port)); });
});
const until = async (condition, what, ms = 8000) => {
  const deadline = Date.now() + ms;
  while (!condition()) {
    if (Date.now() > deadline) throw new Error('timed out waiting for ' + what);
    await new Promise(resolve => setTimeout(resolve, 20));
  }
};

function open(port, password = '') {
  const log = { states: [], frames: 0, leds: null };
  const session = new Session({
    forge, bridge: `ws://127.0.0.1:${bridgePort}`, user: 'Admin', password, port,
    onState: (state, detail) => log.states.push([state, detail]),
    onFrame: () => { log.frames += 1; },
    onLeds: leds => { log.leds = leds; },
  });
  session.connect();
  return { session, log };
}

before(async () => {
  if (!haveCompiler) return;
  dir = mkdtempSync(join(tmpdir(), 'innocent-kvm-'));
  execFileSync(compiler, ['-std=c99', '-D_POSIX_C_SOURCE=200112L', '-D_DEFAULT_SOURCE', '-O1', '-o', join(dir, 'bridge'), join(root, 'bridge', 'bridge.c')]);
  fake = await startFakeSwitch({ width: 320, height: 200, frameEveryMs: 40 });
  bridgePort = await freePort();
  // -a: Node's WebSocket sends no Origin header. The origin rule has its own tests in tests/test_bridge.py.
  bridge = spawn(join(dir, 'bridge'), ['-a', '-l', String(bridgePort), '-w', join(root, 'web'), '-s', String(fake.sessionPort), '-v', String(fake.videoPort),
    // -M: the stand-in is on this machine, where the bridge would otherwise refuse to relay management.
    '-m', String(fake.managementPort), '-M', '127.0.0.1'], { stdio: 'ignore' });
  for (let i = 0; i < 100; i++) {
    const ok = await new Promise(resolve => { const s = net.connect(bridgePort, '127.0.0.1', () => { s.destroy(); resolve(true); }).on('error', () => resolve(false)); });
    if (ok) return;
    await new Promise(resolve => setTimeout(resolve, 30));
  }
  throw new Error('the bridge did not start');
});

after(async () => {
  if (bridge) bridge.kill();
  if (fake) await fake.close();
  if (dir) rmSync(dir, { recursive: true, force: true });
});

test('a session goes live and shows exactly the picture the switch has', { skip: !haveCompiler }, async () => {
  const { session, log } = open(15);
  await until(() => session.state === 'live', 'the first frame');
  assert.deepEqual(log.states.map(s => s[0]), ['connecting', 'logging in', 'starting video', 'live']);
  assert.deepEqual(session.resolution, { width: 320, height: 200 });
  assert.deepEqual([session.decoder.width, session.decoder.height], [320, 200]);
  assert.deepEqual(log.leds, { scroll: false, num: false, caps: false });
  const expected = Uint32Array.from(fake.state.picture, colorOf);
  await until(() => session.decoder.pixels.every((v, i) => v === expected[i]), 'the picture to match');

  // The picture changes on the switch; the page follows.
  fake.paint(10, 10, 50, 30, 0x1234);
  const changed = Uint32Array.from(fake.state.picture, colorOf);
  await until(() => session.decoder.pixels.every((v, i) => v === changed[i]), 'the changed picture');
  assert.ok(log.frames >= 2);
  await until(() => fake.state.confirms >= 2, 'video confirmations');

  session.close();
  await until(() => session.state === 'closed', 'the close');
  await until(() => fake.state.closed === 1, 'the switch to see the close');
  assert.ok(fake.state.messages.includes(avsp.VIDEO_ENABLE));
});

test('keys and mouse reach the switch, and mouse acknowledgements come back', { skip: !haveCompiler }, async () => {
  const { session } = open(15);
  await until(() => session.state === 'live', 'the first frame');
  const before = { keys: fake.state.keys.length, mouse: fake.state.mouse.length };
  session.key(0xE1, true); session.key(0x20, true); session.key(0x20, false); session.key(0xE1, false);
  assert.equal(session.mouse(avsp.MOUSE_ABSOLUTE, 1, 100, 50), true);
  assert.equal(session.mouse(avsp.MOUSE_RELATIVE, 0, -3, 4, -1), true);
  await until(() => fake.state.keys.length === before.keys + 4 && fake.state.mouse.length === before.mouse + 2, 'input to arrive');
  assert.deepEqual(fake.state.keys.slice(before.keys), [[0xE1, true], [0x20, true], [0x20, false], [0xE1, false]]);
  assert.deepEqual(fake.state.mouse.slice(before.mouse), [[avsp.MOUSE_ABSOLUTE, 1, 100, 50, 0], [avsp.MOUSE_RELATIVE, 0, -3, 4, -1]]);
  await until(() => session.mouseUnacknowledged === 0, 'mouse acknowledgements');
  session.close();
  await until(() => session.state === 'closed', 'the close');
  await until(() => !fake.state.busy, 'the port to be free');
});

test('the mouse is held back when acknowledgements stop coming', { skip: !haveCompiler }, async () => {
  const { session } = open(15);
  await until(() => session.state === 'live', 'the first frame');
  session.mouseUnacknowledged = 50;
  assert.equal(session.mouse(avsp.MOUSE_RELATIVE, 0, 1, 1), false);
  session.close();
  await until(() => !fake.state.busy, 'the port to be free');
});

test('refusals are reported in words', { skip: !haveCompiler }, async () => {
  const empty = open(14);
  await until(() => empty.session.state === 'closed', 'the refusal');
  assert.match(empty.log.states.at(-1)[1], /nothing is connected/);

  const first = open(15);
  await until(() => first.session.state === 'live', 'the first session');
  const second = open(15);
  await until(() => second.session.state === 'closed', 'the second session to be refused');
  assert.match(second.log.states.at(-1)[1], /in use/);
  assert.equal(first.session.state, 'live');                 // and the first one is undisturbed
  first.session.close();
  await until(() => !fake.state.busy, 'the port to be free');
});

test('the switch going away is noticed', { skip: !haveCompiler }, async () => {
  const dead = await freePort();
  const session = new Session({ forge, bridge: `ws://127.0.0.1:${dead}`, user: 'Admin', password: '', port: 15, onState: () => {} });
  session.connect();
  await until(() => session.state === 'closed', 'the failure');
});

test('the switch\'s state is read through the bridge, anonymously and without writing', { skip: !haveCompiler }, async () => {
  const before = fake.state.management.messages.length;
  const state = await readSwitch({ bridge: `ws://127.0.0.1:${bridgePort}` });
  assert.deepEqual([state.name, state.part, state.securityMode, state.portCount], ['DSR2020-STAND-IN', '520-364-514', 1, 16]);
  assert.equal(firmwareOf(state), '03.07.01.18');
  assert.deepEqual(state.modules.map(m => [m.row, m.port, m.online, m.upgrading]), [[1, 14, false, false], [2, 15, true, false], [3, 16, true, true], [5, 15, false, false]]);

  const ports = portsOf(state);
  assert.equal(ports.length, 16);
  assert.deepEqual(ports[0], { port: 1, state: 'empty', name: '', eid: '', type: '', firmware: '', inUse: false });
  assert.equal(ports[13].state, 'offline');                                  // a module on record that is not there now
  assert.deepEqual(ports[14], { port: 15, state: 'online', name: 'stand-in server', eid: '520307-00000F', type: 'USB', firmware: '02.00.03.04', inUse: false });
  assert.deepEqual([ports[15].state, ports[15].name], ['upgrading', '']);    // a name equal to the EID is no name

  const sent = fake.state.management.messages.slice(before);
  assert.ok(sent.every(kind => [0x01, 0x02, 0x10, 0x11].includes(kind)), 'only login, logout, get and get-next were sent');
});

test('a port in use shows as in use', { skip: !haveCompiler }, async () => {
  const { session } = open(15);
  await until(() => session.state === 'live', 'the first frame');
  const ports = portsOf(await readSwitch({ bridge: `ws://127.0.0.1:${bridgePort}` }));
  assert.equal(ports[14].inUse, true);
  session.close();
  await until(() => !fake.state.busy, 'the port to be free');
  assert.equal(portsOf(await readSwitch({ bridge: `ws://127.0.0.1:${bridgePort}` }))[14].inUse, false);
});

test('the bridge serves the page', { skip: !haveCompiler }, async () => {
  const response = await fetch(`http://127.0.0.1:${bridgePort}/js/dvc.js`);
  assert.equal(response.status, 200);
  assert.match(response.headers.get('content-type'), /javascript/);
  assert.match(await response.text(), /class Dvc15/);
});
