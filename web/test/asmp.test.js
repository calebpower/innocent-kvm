// Tests for js/asmp.js. The expected bytes are the same as in tests/test_asmp.py.

import test from 'node:test';
import assert from 'node:assert/strict';
import * as asmp from '../js/asmp.js';

const hex = bytes => Buffer.from(bytes).toString('hex');
const unhex = text => Uint8Array.from(Buffer.from(text.replace(/\s/g, ''), 'hex'));
const MODE = asmp.under(1, 35, 0);
const u32 = v => [(v >>> 24) & 255, (v >>> 16) & 255, (v >>> 8) & 255, v & 255];
const reply = (sequence, kind, ...records) => asmp.message(sequence, kind | 0x80, records.flatMap(r => Array.from(r)));
const obj = (oid, type, value) => asmp.record(3, [asmp.OBJECT, 0, 4 * oid.length, ...oid.flatMap(u32), type, value.length >> 8, value.length & 255, ...value]);

test('version query', () => {
  assert.equal(hex(asmp.message(1, asmp.VERSION)), '0141534d5000013100000001ff0d');
});

test('login always carries both records', () => {
  assert.equal(hex(asmp.login(2)), '0141534d5000020100000007010000020000ff0d');
  const named = asmp.login(3, 'Admin', 'pw');
  assert.equal(hex(named.subarray(12, named.length - 2)), '010005' + hex(Buffer.from('Admin')) + '020002' + hex(Buffer.from('pw')));
});

test('get request for one object', () => {
  assert.equal(hex(asmp.message(3, asmp.GET, asmp.objectRecord(MODE))),
    '0141534d500003100000003a0100360600300000000100000003000000060000000100000004000000010000' +
    '28b2000000070000000200000001000000230000000005' + '0000' + 'ff0d');
});

test('there is no set', () => {
  assert.equal(asmp.SET, undefined);
  assert.ok(![asmp.LOGIN, asmp.LOGOUT, asmp.GET, asmp.GET_NEXT, asmp.KEEP_ALIVE, asmp.VERSION].includes(0x12));
});

test('split and status', () => {
  const data = reply(1, asmp.VERSION, asmp.record(1, [0, 0]), asmp.record(2, [0x33, 0x2e, 0x30]));
  const { sequence, kind, records } = asmp.split(data);
  assert.deepEqual([sequence, kind, asmp.statusOf(records), hex(records[1][1])], [1, 0xB1, 0, '332e30']);
  assert.equal(asmp.describe(0x0103), 'login refused');
  assert.equal(asmp.describe(0x7777), 'status 0x7777');
});

test('values of each type', () => {
  const cases = [[asmp.INTEGER, [0xff, 0xff, 0xff, 0xfe], -2], [asmp.TEXT, Array.from(Buffer.from('03.07.01.18')), '03.07.01.18'],
    [asmp.ADDRESS, [192, 168, 1, 182], '192.168.1.182'], [0x43, u32(4000000000), 4000000000], [asmp.OBJECT, [...u32(1), ...u32(3), ...u32(6)], [1, 3, 6]]];
  for (const [type, raw, expected] of cases) {
    const parsed = asmp.parseObject(obj(MODE, type, raw).subarray(3));
    assert.deepEqual([parsed.oid, parsed.type, parsed.value], [MODE, type, expected]);
  }
});

test('malformed messages are rejected', () => {
  const good = reply(1, asmp.GET, asmp.record(1, [0, 0]), obj(MODE, asmp.INTEGER, [0, 0, 0, 1]));
  const wrongEnd = good.slice(); wrongEnd[wrongEnd.length - 1] = 0;
  const wrongStart = good.slice(); wrongStart[0] = 2;
  for (const bad of [good.subarray(0, good.length - 1), wrongStart, wrongEnd, asmp.message(1, 0x90, [1, 0, 9, 0])]) {
    assert.throws(() => asmp.split(bad), asmp.AsmpError);
  }
  assert.throws(() => asmp.statusOf([[3, new Uint8Array(0)]]), asmp.AsmpError);
  assert.throws(() => asmp.parseObject(unhex('050000')), asmp.AsmpError);
  assert.throws(() => asmp.parseObject(unhex('060005 0000000000000000')), asmp.AsmpError);
});

test('message reader: split, joined and several at once', () => {
  const seen = [];
  const reader = new asmp.MessageReader(m => seen.push(asmp.split(m).sequence));
  const a = asmp.login(7, 'x', ''), b = asmp.message(8, asmp.VERSION);
  reader.feed(a.subarray(0, 5));
  reader.feed(a.subarray(5, 13));
  assert.deepEqual(seen, []);
  const rest = new Uint8Array(a.length - 13 + b.length + 4);
  rest.set(a.subarray(13), 0); rest.set(b, a.length - 13); rest.set(b.subarray(0, 4), a.length - 13 + b.length);
  reader.feed(rest);
  assert.deepEqual(seen, [7, 8]);
  reader.feed(b.subarray(4));
  assert.deepEqual(seen, [7, 8, 8]);
  assert.throws(() => new asmp.MessageReader(() => {}).feed(unhex('0141534d50000110 00100000')), asmp.AsmpError);
});
