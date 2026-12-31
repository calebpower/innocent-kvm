import test from 'node:test';
import assert from 'node:assert/strict';
import { usageFor } from '../js/keys.js';

test('letters, digits and function keys', () => {
  assert.deepEqual(['KeyA', 'KeyZ', 'Digit1', 'Digit9', 'Digit0', 'F1', 'F12', 'F13', 'F24'].map(usageFor),
    [0x04, 0x1D, 0x1E, 0x26, 0x27, 0x3A, 0x45, 0x68, 0x73]);
});

test('the keys a console needs', () => {
  const expected = { Enter: 0x28, Escape: 0x29, Backspace: 0x2A, Tab: 0x2B, Space: 0x2C, Delete: 0x4C,
    ArrowUp: 0x52, ArrowDown: 0x51, ArrowLeft: 0x50, ArrowRight: 0x4F, Home: 0x4A, End: 0x4D,
    ControlLeft: 0xE0, ShiftLeft: 0xE1, AltLeft: 0xE2, MetaLeft: 0xE3, ControlRight: 0xE4, AltRight: 0xE6,
    Numpad1: 0x59, Numpad9: 0x61, Numpad0: 0x62, NumpadEnter: 0x58 };
  for (const [code, usage] of Object.entries(expected)) assert.equal(usageFor(code), usage, code);
});

test('agrees with the Python client on every key it has', () => {
  // tools/avsp.py: '#' is Shift+3 (0x20), '-' 0x2D, '\\' 0x31, ';' 0x33, "'" 0x34, '`' 0x35, '/' 0x38
  assert.deepEqual(['Digit3', 'Minus', 'Backslash', 'Semicolon', 'Quote', 'Backquote', 'Slash'].map(usageFor),
    [0x20, 0x2D, 0x31, 0x33, 0x34, 0x35, 0x38]);
});

test('no two keys share a usage, and unknown keys give zero', () => {
  const codes = ['Escape', 'Enter', 'Tab', 'Space', 'CapsLock', 'NumLock', 'ScrollLock', 'Pause', 'Insert', 'PrintScreen',
    'ContextMenu', 'IntlBackslash', 'IntlHash', 'NumpadAdd', 'NumpadSubtract', 'NumpadMultiply', 'NumpadDivide', 'NumpadDecimal',
    ...Array.from({ length: 26 }, (_, i) => 'Key' + String.fromCharCode(65 + i)),
    ...Array.from({ length: 10 }, (_, i) => 'Digit' + i), ...Array.from({ length: 10 }, (_, i) => 'Numpad' + i),
    ...Array.from({ length: 24 }, (_, i) => 'F' + (i + 1))];
  const usages = codes.map(usageFor);
  assert.ok(usages.every(u => u > 0));
  assert.equal(new Set(usages).size, usages.length);
  assert.equal(usageFor('MediaPlayPause'), 0);
  assert.equal(usageFor(''), 0);
});
