// The messages of the switch's session protocol: how each one is laid out.
//
// This is the layer tied to the vendor's program on the switch. Nothing here
// touches the network or the screen. See notes/viewer-protocol.md.

export const SESSION_PORT = 2068;
export const VIDEO_PORT = 8192;

// Client to switch.
export const LOGIN = 0x0100;
export const KEYBOARD = 0x0200;
export const MOUSE_ABSOLUTE = 0x0201;
export const MOUSE_ALIGN = 0x0202;
export const LED_STATUS_REQUEST = 0x0204;
export const MOUSE_RELATIVE = 0x0209;
export const VIDEO_SETUP_REQUEST = 0x0300;
export const VIDEO_REFRESH = 0x0301;
export const VIDEO_DISPLAY_AREA = 0x0302;
export const VIDEO_ENABLE = 0x030E;
export const HEARTBEAT = 0x0400;
export const VIDEO_TRANSMIT_LIMIT = 0x0402;
export const COLOR_DEPTH = 0x0403;

// Switch to client.
export const KEYBOARD_LEDS = 0x8100;
export const MOUSE_ACKNOWLEDGE = 0x8101;
export const INPUT_RESOLUTION = 0x8200;
export const INPUT_RESOLUTION_WITH_MODE = 0x8206;
export const LOGIN_STATUS = 0x8300;

// Kinds of packet on the video connection (byte 5 of the header).
export const VIDEO_DVC15 = 0x81;
export const VIDEO_BIND_STATUS = 0x84;
export const VIDEO_STOPPED = 0x85;

// Why a login was refused. Codes 5, 6, 8 and 13 were seen on a real unit; the
// rest are read from the vendor's viewer.
export const LOGIN_REFUSALS = {
  1: 'unknown user name',
  2: 'wrong password',
  3: 'no access to this port',
  4: 'the port is in use',
  5: 'nothing is connected to this port',
  6: 'the port is in use (it can be taken over)',
  7: 'the port is in use at the local console',
  8: 'all of the switch\'s channels are in use',
  9: 'this account may not do that',
  10: 'the account is locked out',
  11: 'the port is in use at the local console (it can be taken over)',
  12: 'the port is in exclusive use at the local console',
  13: 'the switch is updating the firmware of the module on this port; wait for it to finish, and do not unplug the module',
  14: 'the port is in exclusive use by another user',
};

export class AvspError extends Error {}

const BEEF = [0x42, 0x45, 0x45, 0x46];

// A 16-byte command for the session connection.
export function command(kind, payload = []) {
  if (payload.length > 8) throw new AvspError('payload too long for a 16-byte command');
  const packet = new Uint8Array(16);
  packet.set(BEEF, 0);
  packet[4] = kind >> 8; packet[5] = kind & 0xFF;
  packet[7] = 16;
  packet.set(payload, 8);
  return packet;
}

// The 216-byte login. `nonce` is four random bytes; it ties the video connection to the session.
export function login(user, password, port, nonce, cascadeChannel = 0) {
  const encoder = new TextEncoder();
  const userBytes = encoder.encode(user), passwordBytes = encoder.encode(password);
  if (userBytes.length > 96 || passwordBytes.length > 96) throw new AvspError('user name or password longer than 96 bytes');
  if (!(Number.isInteger(port) && port >= 0 && port <= 255)) throw new AvspError('port out of range');
  if (nonce.length !== 4) throw new AvspError('the nonce is four bytes');
  const packet = new Uint8Array(216);
  packet.set(BEEF, 0);
  packet[4] = LOGIN >> 8; packet[5] = LOGIN & 0xFF;
  packet[7] = 216;
  packet[8] = userBytes.length;
  packet.set(userBytes, 9);
  packet[105] = passwordBytes.length;
  packet.set(passwordBytes, 106);
  packet[210] = port;
  packet[211] = cascadeChannel;
  packet.set(nonce, 212);
  return packet;
}

// {status, flags, nonce} from the body of a login reply.
export function parseLoginStatus(body) {
  if (body.length < 8) throw new AvspError('login reply too short');
  return { status: body[0], flags: body[3], nonce: body.slice(4, 8) };
}

export function refusal(status) {
  return LOGIN_REFUSALS[status] || `refused with status ${status}`;
}

export function videoBind(clientNonce, switchNonce) {
  const packet = new Uint8Array(16);
  packet[4] = 1; packet[5] = 1; packet[7] = 16;
  packet.set(clientNonce, 8);
  packet.set(switchNonce, 12);
  return packet;
}

export function videoConfirm(count = 1) {
  const packet = new Uint8Array(16);
  packet[7] = 16;
  packet[8] = count;
  return packet;
}

// `usage` is a USB keyboard usage code.
export function key(usage, down) {
  return command(KEYBOARD, [1, down ? 0 : 1, usage >> 8, usage & 0xFF]);
}

// `kind` is MOUSE_ABSOLUTE (x, y in pixels of the server's screen) or
// MOUSE_RELATIVE (x, y are movements). Buttons: left 1, right 2, middle 4, then 8 and 16.
export function mouse(kind, buttons, x, y, wheel = 0) {
  if (kind !== MOUSE_ABSOLUTE && kind !== MOUSE_RELATIVE) throw new AvspError('not a mouse message type');
  const s16 = v => [(v >> 8) & 0xFF, v & 0xFF];
  return command(kind, [0, buttons & 0x1F, ...s16(x), ...s16(y), ...s16(wheel)]);
}

export function displayArea(width, height) {
  return command(VIDEO_DISPLAY_AREA, [width >> 8, width & 0xFF, height >> 8, height & 0xFF]);
}

// Cuts a byte stream into packets. Feed it whatever arrives; it calls
// `onPacket(kind, header, body)` once for each complete packet, where `kind`
// is the 16-bit type on the session connection (on the video connection, look
// at header[5]).
export class PacketReader {
  constructor(onPacket) {
    this.onPacket = onPacket;
    this.pending = new Uint8Array(0);
  }

  feed(bytes) {
    let data = bytes;
    if (this.pending.length) {
      data = new Uint8Array(this.pending.length + bytes.length);
      data.set(this.pending, 0);
      data.set(bytes, this.pending.length);
    }
    let at = 0;
    while (data.length - at >= 8) {
      const length = (data[at + 6] << 8) | data[at + 7];
      if (length < 8) throw new AvspError(`packet length ${length} is shorter than its header`);
      if (data.length - at < length) break;
      const kind = (data[at + 4] << 8) | data[at + 5];
      this.onPacket(kind, data.subarray(at, at + 8), data.subarray(at + 8, at + length));
      at += length;
    }
    this.pending = data.slice(at);
  }
}
