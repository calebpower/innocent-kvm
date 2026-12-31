// The messages of the switch's management protocol (ASMP, TCP 3211): how each
// one is laid out. Nothing here touches the network. See
// notes/management-protocol.md, and tools/asmp.py for the same in Python.
//
// Read-only on purpose: there is no "set" in this file.

export const LOGIN = 0x01, LOGOUT = 0x02, GET = 0x10, GET_NEXT = 0x11, KEEP_ALIVE = 0x26, VERSION = 0x31;
export const INTEGER = 0x02, TEXT = 0x04, NULL = 0x05, OBJECT = 0x06, ADDRESS = 0x40;

// Everything of the switch's own lives under this identifier.
export const ENTERPRISE = [1, 3, 6, 1, 4, 1, 10418, 7, 2];
export const under = (...rest) => [...ENTERPRISE, ...rest];

const STATUS = {
  0: 'no error', 1: 'packet too big', 2: 'no such name', 3: 'bad value', 4: 'read only', 5: 'general error',
  6: 'no access for this login', 0x0100: 'invalid request', 0x0103: 'login refused', 0x0104: 'too many connections',
  0x0105: 'not logged in',
};
export const describe = status => STATUS[status] || `status 0x${status.toString(16).padStart(4, '0')}`;

export class AsmpError extends Error {}

const SIGNATURE = [0x01, 0x41, 0x53, 0x4D, 0x50];      // 01 "ASMP"

function concat(parts) {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const part of parts) { out.set(part, at); at += part.length; }
  return out;
}

const u16 = v => [(v >> 8) & 0xFF, v & 0xFF];
const u32 = v => [(v >>> 24) & 0xFF, (v >>> 16) & 0xFF, (v >>> 8) & 0xFF, v & 0xFF];

export function record(tag, value = []) {
  return Uint8Array.from([tag, ...u16(value.length), ...value]);
}

export function message(sequence, kind, records = []) {
  return Uint8Array.from([...SIGNATURE, ...u16(sequence), kind, ...u32(records.length + 1), ...records, 0xFF, 0x0D]);
}

// One object in a get or get-next request.
export function objectRecord(oid) {
  return record(1, [OBJECT, ...u16(4 * oid.length), ...oid.flatMap(u32), NULL, 0, 0]);
}

// Both records are always sent, even empty: the switch reads them without checking they are there.
export function login(sequence, name = '', password = '') {
  const encoder = new TextEncoder();
  return message(sequence, LOGIN, [...record(1, encoder.encode(name)), ...record(2, encoder.encode(password))]);
}

// {sequence, kind, records: [[tag, bytes], ...]} from one complete message.
export function split(data) {
  if (data.length < 14 || SIGNATURE.some((b, i) => data[i] !== b)) throw new AsmpError('not an ASMP message');
  const view = new DataView(data.buffer, data.byteOffset, data.byteLength);
  const count = view.getUint32(8);
  if (data.length !== count + 13 || data[data.length - 2] !== 0xFF || data[data.length - 1] !== 0x0D) {
    throw new AsmpError('ASMP message with a wrong length or ending');
  }
  const records = [], end = data.length - 2;
  for (let at = 12; at < end;) {
    if (at + 3 > end) throw new AsmpError('record header runs past the end of the message');
    const length = view.getUint16(at + 1);
    if (at + 3 + length > end) throw new AsmpError('record runs past the end of the message');
    records.push([data[at], data.subarray(at + 3, at + 3 + length)]);
    at += 3 + length;
  }
  return { sequence: view.getUint16(5), kind: data[7], records };
}

// {oid, type, value} from the value of a tag-3 record.
export function parseObject(value) {
  if (value.length < 3 || value[0] !== OBJECT) throw new AsmpError('object record does not start with an identifier');
  const view = new DataView(value.buffer, value.byteOffset, value.byteLength);
  const length = view.getUint16(1);
  if (length % 4 || 3 + length + 3 > value.length) throw new AsmpError('object identifier with a bad length');
  const oid = [];
  for (let at = 3; at < 3 + length; at += 4) oid.push(view.getUint32(at));
  const type = value[3 + length], size = view.getUint16(4 + length), start = 6 + length;
  if (start + size > value.length) throw new AsmpError('object value runs past the end of its record');
  const raw = value.subarray(start, start + size);
  let parsed = raw;
  if (type === INTEGER && size === 4) parsed = view.getInt32(start);
  else if ((type === 0x41 || type === 0x42 || type === 0x43) && size === 4) parsed = view.getUint32(start);
  else if (type === TEXT) parsed = String.fromCharCode(...raw);
  else if (type === ADDRESS && size === 4) parsed = Array.from(raw).join('.');
  else if (type === OBJECT && size % 4 === 0) { parsed = []; for (let at = start; at < start + size; at += 4) parsed.push(view.getUint32(at)); }
  return { oid, type, value: parsed };
}

export function statusOf(records) {
  if (!records.length || records[0][0] !== 1 || records[0][1].length !== 2) throw new AsmpError('reply without a status record');
  return (records[0][1][0] << 8) | records[0][1][1];
}

// Cuts a byte stream into whole messages; calls onMessage(bytes) for each.
export class MessageReader {
  constructor(onMessage) {
    this.onMessage = onMessage;
    this.pending = new Uint8Array(0);
  }

  feed(bytes) {
    let data = this.pending.length ? concat([this.pending, bytes]) : bytes;
    while (data.length >= 12) {
      const count = new DataView(data.buffer, data.byteOffset, data.byteLength).getUint32(8);
      if (count > 0x4000) throw new AsmpError('ASMP message too long');
      if (data.length < count + 13) break;
      this.onMessage(data.subarray(0, count + 13));
      data = data.subarray(count + 13);
    }
    this.pending = data.slice();
  }
}
