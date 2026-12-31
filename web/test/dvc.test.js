// Tests for js/dvc.js, on streams built here and on the shared vectors in
// tests/data/dvc-vectors.json (the Python decoder is tested on the same file).

import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { Dvc15, DvcError, colorOf, START_OF_FRAME, END_OF_FRAME } from '../js/dvc.js';

const NC = 0, CL = 1, CA = 2;
const WHOLE = START_OF_FRAME | END_OF_FRAME;

function body(width, height, flags, commands) {
  return Uint8Array.from([0xde, 0xad, 0xbe, 0xef, height >> 8, height & 255, width >> 8, width & 255, flags, 0, 0, 0, ...commands]);
}
const px = v => [0x80 | (v >> 8), v & 0xFF];
function run(op, count) {
  const out = [(op << 5) | (count & 0x1F)];
  for (count >>= 5; count; count >>= 5) out.push((op << 5) | (count & 0x1F));
  return out;
}
const colors = values => values.map(colorOf);
const picture = d => Array.from(d.pixels);

test('make pixel fills in raster order', () => {
  const d = new Dvc15();
  assert.equal(d.packet(body(2, 2, WHOLE, [...px(0x7FFF), ...px(1), ...px(0x7C00), ...px(0x03E0)])), true);
  assert.deepEqual(picture(d), colors([0x7FFF, 1, 0x7C00, 0x03E0]));
  assert.deepEqual([d.width, d.height, d.frames], [2, 2, 1]);
});

test('colors: five bits scaled to eight, in canvas byte order', () => {
  const bytes = v => Array.from(new Uint8Array(new Uint32Array([colorOf(v)]).buffer));
  assert.deepEqual(bytes(0x7FFF), [255, 255, 255, 255]);
  assert.deepEqual(bytes(0x7C00), [255, 0, 0, 255]);
  assert.deepEqual(bytes(0x03E0), [0, 255, 0, 255]);
  assert.deepEqual(bytes(0x001F), [0, 0, 255, 255]);
  assert.deepEqual(bytes(0x0421), [8, 8, 8, 255]);
});

test('copy left repeats the previous pixel across rows', () => {
  const d = new Dvc15();
  d.packet(body(3, 2, WHOLE, [...px(0x1234), ...run(CL, 5)]));
  assert.deepEqual(picture(d), colors(Array(6).fill(0x1234)));
});

test('copy above takes the pixel one row up, also for a run longer than a row', () => {
  const d = new Dvc15();
  d.packet(body(3, 3, WHOLE, [...px(1), ...px(2), ...px(3), ...run(CA, 6)]));
  assert.deepEqual(picture(d), colors([1, 2, 3, 1, 2, 3, 1, 2, 3]));
});

test('copy above on the first row gives black', () => {
  const d = new Dvc15();
  d.packet(body(3, 2, WHOLE, [...run(CA, 4), ...px(5), ...px(6)]));
  assert.deepEqual(picture(d), colors([0, 0, 0, 0, 5, 6]));
});

test('no change keeps the previous frame', () => {
  const d = new Dvc15();
  d.packet(body(2, 2, WHOLE, [...px(1), ...px(2), ...px(3), ...px(4)]));
  d.packet(body(2, 2, WHOLE, [...run(NC, 3), ...px(9)]));
  assert.deepEqual(picture(d), colors([1, 2, 3, 9]));
  assert.equal(d.frames, 2);
});

test('run length has no offset', () => {
  const d = new Dvc15();
  d.packet(body(4, 1, WHOLE, [...px(5), ...run(CL, 1), ...px(6), ...px(7)]));
  assert.deepEqual(picture(d), colors([5, 5, 6, 7]));
});

test('long run uses several bytes, low bits first', () => {
  const d = new Dvc15();
  d.packet(body(1001, 1, WHOLE, [...px(0x0ABC), ...run(CL, 1000)]));
  assert.deepEqual(picture(d), colors(Array(1001).fill(0x0ABC)));
  assert.equal(d.cursor, 1001);
});

test('a sixth byte of the same kind starts a new run', () => {
  const five = [(NC << 5) | 1, NC << 5, NC << 5, NC << 5, NC << 5];
  const d = new Dvc15();
  d.packet(body(4, 1, WHOLE, [...px(1), ...px(2), ...px(3), ...px(4)]));
  d.packet(body(4, 1, WHOLE, [...five, (NC << 5) | 2, ...px(8)]));
  assert.deepEqual(picture(d), colors([1, 2, 3, 8]));
});

test('pixel split between packets', () => {
  const d = new Dvc15();
  const [first, second] = px(0x5A5A);
  assert.equal(d.packet(body(2, 1, START_OF_FRAME, [...px(1), first])), false);
  assert.equal(d.packet(body(2, 1, END_OF_FRAME, [second])), true);
  assert.deepEqual(picture(d), colors([1, 0x5A5A]));
});

test('run continues into the next packet', () => {
  const [low, high] = run(CL, 40);
  const d = new Dvc15();
  d.packet(body(41, 1, START_OF_FRAME, [...px(7), low]));
  assert.equal(d.cursor, 1);
  d.packet(body(41, 1, END_OF_FRAME, [high]));
  assert.deepEqual(picture(d), colors(Array(41).fill(7)));
});

test('start of frame discards parser state', () => {
  const d = new Dvc15();
  d.packet(body(2, 1, START_OF_FRAME, [...px(1), px(2)[0]]));
  d.packet(body(2, 1, WHOLE, [...px(3), ...px(4)]));
  assert.deepEqual(picture(d), colors([3, 4]));
});

test('packets before the first start of frame are ignored', () => {
  const d = new Dvc15();
  assert.equal(d.packet(body(2, 1, END_OF_FRAME, [...px(1), ...px(2)])), false);
  assert.deepEqual([d.pixels.length, d.frames], [0, 0]);
});

test('a new size reallocates and says so', () => {
  const d = new Dvc15();
  d.packet(body(2, 1, WHOLE, [...px(1), ...px(2)]));
  d.clearDirty();
  d.packet(body(1, 3, WHOLE, [...px(5), ...run(CL, 2)]));
  assert.deepEqual([d.width, d.height, d.resized], [1, 3, true]);
  assert.deepEqual(picture(d), colors([5, 5, 5]));
});

test('dirty rows cover what changed and nothing else', () => {
  const d = new Dvc15();
  d.packet(body(4, 5, WHOLE, [...px(1), ...run(CL, 19)]));
  assert.deepEqual([d.dirtyTop, d.dirtyBottom], [0, 4]);
  d.clearDirty();
  d.packet(body(4, 5, WHOLE, [...run(NC, 9), ...px(7), ...px(7), ...run(NC, 9)]));   // pixels 9 and 10: rows 2 and 2
  assert.deepEqual([d.dirtyTop, d.dirtyBottom], [2, 2]);
  d.clearDirty();
  d.packet(body(4, 5, WHOLE, [...run(NC, 20)]));
  assert.deepEqual([d.dirtyTop, d.dirtyBottom], [Infinity, -1]);
});

test('an overrun does not write outside the frame', () => {
  const d = new Dvc15();
  d.packet(body(2, 1, WHOLE, [...px(1), ...run(CL, 500), ...px(9)]));
  assert.deepEqual(picture(d), colors([1, 1]));
});

test('bad packets are rejected', () => {
  assert.throws(() => new Dvc15().packet(new Uint8Array(5)), DvcError);
  assert.throws(() => new Dvc15().packet(body(60000, 60000, WHOLE, [])), DvcError);
  assert.throws(() => new Dvc15().packet(body(4, 1, WHOLE, [...px(1), 0x61])), DvcError);
});

test('shared vectors: every frame of every stream', () => {
  const { streams } = JSON.parse(readFileSync(new URL('../../tests/data/dvc-vectors.json', import.meta.url)));
  let checked = 0;
  for (const stream of streams) {
    const d = new Dvc15();
    let done = 0;
    for (const frame of stream.frames) {
      let finished = false;
      for (const hex of stream.packets.slice(done, frame.after_packets)) finished = d.packet(Uint8Array.from(Buffer.from(hex, 'hex')));
      done = frame.after_packets;
      assert.equal(finished, true);
      assert.deepEqual([d.width, d.height], [stream.width, stream.height]);
      assert.deepEqual(picture(d), colors(frame.pixels));
      checked += 1;
    }
  }
  assert.equal(checked, 15);
});
