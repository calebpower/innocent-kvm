// Keys: from the browser's name for a physical key (KeyboardEvent.code) to the
// USB keyboard usage code the switch wants.
//
// Physical keys, not characters: the server applies its own keyboard layout,
// exactly as it would to a keyboard plugged into it.

const USAGE = {
  Escape: 0x29, Backspace: 0x2A, Tab: 0x2B, Space: 0x2C, Enter: 0x28,
  Minus: 0x2D, Equal: 0x2E, BracketLeft: 0x2F, BracketRight: 0x30, Backslash: 0x31,
  IntlHash: 0x32, Semicolon: 0x33, Quote: 0x34, Backquote: 0x35, Comma: 0x36, Period: 0x37, Slash: 0x38,
  CapsLock: 0x39,
  PrintScreen: 0x46, ScrollLock: 0x47, Pause: 0x48,
  Insert: 0x49, Home: 0x4A, PageUp: 0x4B, Delete: 0x4C, End: 0x4D, PageDown: 0x4E,
  ArrowRight: 0x4F, ArrowLeft: 0x50, ArrowDown: 0x51, ArrowUp: 0x52,
  NumLock: 0x53, NumpadDivide: 0x54, NumpadMultiply: 0x55, NumpadSubtract: 0x56, NumpadAdd: 0x57,
  NumpadEnter: 0x58, NumpadDecimal: 0x63, NumpadEqual: 0x67,
  IntlBackslash: 0x64, ContextMenu: 0x65,
  ControlLeft: 0xE0, ShiftLeft: 0xE1, AltLeft: 0xE2, MetaLeft: 0xE3,
  ControlRight: 0xE4, ShiftRight: 0xE5, AltRight: 0xE6, MetaRight: 0xE7,
};
for (let i = 0; i < 26; i++) USAGE['Key' + String.fromCharCode(65 + i)] = 0x04 + i;
for (let i = 1; i <= 9; i++) { USAGE['Digit' + i] = 0x1D + i; USAGE['Numpad' + i] = 0x58 + i; }
USAGE.Digit0 = 0x27;
USAGE.Numpad0 = 0x62;
for (let i = 1; i <= 12; i++) USAGE['F' + i] = 0x39 + i;
for (let i = 13; i <= 24; i++) USAGE['F' + i] = 0x68 + i - 13;

// The usage code for a KeyboardEvent.code, or 0 if the switch has no such key.
export function usageFor(code) {
  return USAGE[code] || 0;
}

export const LEFT_CONTROL = 0xE0, LEFT_ALT = 0xE2, DELETE = 0x4C;
