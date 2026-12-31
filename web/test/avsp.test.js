// Tests for js/avsp.js. The expected bytes are the same as in tests/test_avsp.py.

import test from 'node:test';
import assert from 'node:assert/strict';
import * as avsp from '../js/avsp.js';

const hex = bytes => Buffer.from(bytes).toString('hex');
const ascii = text => Array.from(Buffer.from(text, 'latin1'));

test('command: sixteen bytes with marker, type and length', () => {
  assert.equal(hex(avsp.displayArea(1024, 768)), hex(ascii('BEEF')) + '0302001004000300' + '00000000');
  assert.throws(() => avsp.command(avsp.HEARTBEAT, new Uint8Array(9)), avsp.AvspError);
});

test('login layout', () => {
  const packet = avsp.login('Admin', 'secret', 15, Uint8Array.from([1, 2, 3, 4]), 2);
  assert.equal(packet.length, 216);
  assert.equal(hex(packet.subarray(0, 8)), hex(ascii('BEEF')) + '010000d8');
  assert.equal(packet[8], 5);
  assert.equal(Buffer.from(packet.subarray(9, 14)).toString(), 'Admin');
  assert.ok(packet.subarray(14, 105).every(b => b === 0));
  assert.equal(packet[105], 6);
  assert.equal(Buffer.from(packet.subarray(106, 112)).toString(), 'secret');
  assert.ok(packet.subarray(112, 210).every(b => b === 0));
  assert.deepEqual([packet[210], packet[211]], [15, 2]);
  assert.equal(hex(packet.subarray(212)), '01020304');
});

test('login with an empty password, and its limits', () => {
  const packet = avsp.login('Admin', '', 1, new Uint8Array(4));
  assert.equal(packet[105], 0);
  assert.ok(packet.subarray(106, 210).every(b => b === 0));
  assert.throws(() => avsp.login('u'.repeat(97), '', 1, new Uint8Array(4)), avsp.AvspError);
  assert.throws(() => avsp.login('u', 'p'.repeat(97), 1, new Uint8Array(4)), avsp.AvspError);
  assert.throws(() => avsp.login('u', '', 256, new Uint8Array(4)), avsp.AvspError);
  assert.throws(() => avsp.login('u', '', 1, new Uint8Array(3)), avsp.AvspError);
});

test('login status and refusals', () => {
  const body = Uint8Array.from([0, 0, 0, 0x10, 0, 0, 0, 0x2a, 5, ...ascii('Admin')]);
  const status = avsp.parseLoginStatus(body);
  assert.deepEqual([status.status, status.flags, hex(status.nonce)], [0, 0x10, '0000002a']);
  assert.throws(() => avsp.parseLoginStatus(new Uint8Array(2)), avsp.AvspError);
  assert.match(avsp.refusal(5), /nothing is connected/);
  assert.match(avsp.refusal(6), /in use/);
  assert.match(avsp.refusal(8), /channels are in use/);
  assert.match(avsp.refusal(13), /updating the firmware.*do not unplug/);
  assert.match(avsp.refusal(99), /status 99/);
});

test('video bind carries both nonces and no marker', () => {
  assert.equal(hex(avsp.videoBind(ascii('AAAA'), ascii('BBBB'))), '00000000' + '01010010' + hex(ascii('AAAABBBB')));
});

test('video confirm', () => {
  assert.equal(hex(avsp.videoConfirm(3)), '000000000000' + '0010' + '03' + '00000000000000');
});

test('key press and release', () => {
  assert.equal(hex(avsp.key(0x20, true).subarray(4, 12)), '0200001001000020');
  assert.equal(hex(avsp.key(0xE1, false).subarray(8, 12)), '010100e1');
});

test('mouse messages', () => {
  assert.equal(hex(avsp.mouse(avsp.MOUSE_ABSOLUTE, 1 | 4, 640, 480).subarray(4)), '02010010' + '0005' + '0280' + '01e0' + '0000');
  assert.equal(hex(avsp.mouse(avsp.MOUSE_RELATIVE, 0, -3, 5, -1).subarray(4)), '02090010' + '0000' + 'fffd' + '0005' + 'ffff');
  assert.throws(() => avsp.mouse(avsp.KEYBOARD, 0, 0, 0), avsp.AvspError);
});

test('packet reader: whole packets, split packets and several at once', () => {
  const seen = [];
  const reader = new avsp.PacketReader((kind, header, body) => seen.push([kind, header.length, hex(body)]));
  const a = avsp.command(0x8100, [1, 2]), b = avsp.login('x', '', 3, new Uint8Array(4));
  reader.feed(a);
  assert.deepEqual(seen, [[0x8100, 8, '0102000000000000']]);
  reader.feed(b.subarray(0, 5));
  reader.feed(b.subarray(5, 100));
  assert.equal(seen.length, 1);
  const rest = new Uint8Array(116 + 16 + 3);
  rest.set(b.subarray(100), 0);
  rest.set(a, 116);
  rest.set(a.subarray(0, 3), 132);
  reader.feed(rest);
  assert.deepEqual(seen.map(s => s[0]), [0x8100, 0x0100, 0x8100]);
  assert.equal(seen[1][2].length, 208 * 2);
  reader.feed(a.subarray(3));
  assert.equal(seen.length, 4);
});

test('packet reader: a video packet is found by its length, with no marker', () => {
  const seen = [];
  const reader = new avsp.PacketReader((kind, header, body) => seen.push([header[5], body.length]));
  const packet = new Uint8Array(8 + 20);
  packet.set([1, 0, 0, 0, 1, 0x81, 0, 28], 0);
  reader.feed(packet);
  assert.deepEqual(seen, [[0x81, 20]]);
});

test('packet reader: a length shorter than the header is an error', () => {
  const reader = new avsp.PacketReader(() => {});
  assert.throws(() => reader.feed(new Uint8Array(8)), avsp.AvspError);
});
