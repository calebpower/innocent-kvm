// Reading the switch's state over its management protocol: which ports have
// a server on them, what they are called, and what the switch itself is.
//
// Like session.js, this talks to the bridge over a WebSocket that is relayed
// unchanged to the switch (path /manage, the switch's port 3211). It logs in
// anonymously, which a client on the network may do without a password and
// which only allows reading. See notes/management-protocol.md.

import * as asmp from './asmp.js';

const TIMEOUT_MS = 8000;
const MODULES = asmp.under(2, 2, 1), TARGETS = asmp.under(1, 15, 1), VERSIONS = asmp.under(1, 26, 1);

export const MODULE_TYPES = { 1: 'PS/2', 2: 'Sun', 3: 'USB', 7: 'serial', 9: 'USB 2', 10: 'PS/2 with media', 12: 'virtual media' };

class Connection {
  constructor(socket) {
    this.socket = socket;
    this.sequence = 0;
    this.waiting = null;
    this.reader = new asmp.MessageReader(bytes => {
      const reply = asmp.split(bytes);
      const waiting = this.waiting;
      if (!waiting || reply.sequence !== waiting.sequence || reply.kind !== (waiting.kind | 0x80)) return;
      this.waiting = null;
      clearTimeout(waiting.timer);
      waiting.resolve(reply.records);
    });
    socket.onmessage = event => {
      try { this.reader.feed(new Uint8Array(event.data)); } catch (error) { this.fail(error); }
    };
    socket.onclose = () => this.fail(new asmp.AsmpError('the management connection closed'));
  }

  fail(error) {
    const waiting = this.waiting;
    this.waiting = null;
    if (waiting) { clearTimeout(waiting.timer); waiting.reject(error); }
  }

  // One request at a time: the protocol answers in order and the callers here are sequential.
  exchange(kind, records = []) {
    return new Promise((resolve, reject) => {
      this.sequence = this.sequence % 0xFFFF + 1;
      const timer = setTimeout(() => this.fail(new asmp.AsmpError('the switch did not answer')), TIMEOUT_MS);
      this.waiting = { sequence: this.sequence, kind, resolve, reject, timer };
      this.socket.send(asmp.message(this.sequence, kind, records));
    });
  }

  async objects(kind, oids) {
    const records = await this.exchange(kind, oids.flatMap(oid => Array.from(asmp.objectRecord(oid))));
    return { status: asmp.statusOf(records), objects: records.filter(r => r[0] === 3).map(r => asmp.parseObject(r[1])) };
  }

  // Values of the given objects; null for any the switch will not give.
  async get(...oids) {
    const { status, objects } = await this.objects(asmp.GET, oids);
    if (status === 0) return objects.map(o => o.value);
    if (oids.length === 1) return [null];
    const values = [];
    for (const oid of oids) values.push((await this.get(oid))[0]);
    return values;
  }

  // Row numbers of a table, by walking its first column.
  async rows(table) {
    const column = [...table, 1], found = [];
    let at = column;
    while (found.length < 400) {
      const { status, objects } = await this.objects(asmp.GET_NEXT, [at]);
      if (status !== 0 || !objects.length) break;
      const oid = objects[0].oid;
      if (oid.length <= column.length || column.some((n, i) => oid[i] !== n)) break;
      found.push(oid[oid.length - 1]);
      at = oid;
    }
    return found;
  }
}

function open(bridge, WebSocketImpl) {
  return new Promise((resolve, reject) => {
    const socket = new WebSocketImpl(bridge + '/manage');
    socket.binaryType = 'arraybuffer';
    socket.onopen = () => resolve(new Connection(socket));
    socket.onerror = () => reject(new asmp.AsmpError('cannot reach the switch\'s management port through the bridge'));
  });
}

// Everything the page shows about the switch, read in one go.
// Options: bridge (like "ws://host:8080"), WebSocket (default: the global one).
export async function readSwitch({ bridge, WebSocket: WebSocketImpl = globalThis.WebSocket }) {
  const connection = await open(bridge, WebSocketImpl);
  try {
    const status = asmp.statusOf(await connection.exchange(asmp.LOGIN, Array.from(asmp.login(0)).slice(12, -2)));
    if (status !== 0) throw new asmp.AsmpError('management login: ' + asmp.describe(status));

    const [name, part, serial, eid, securityMode, portCount] = await connection.get(
      [1, 3, 6, 1, 2, 1, 1, 5, 0], asmp.under(1, 4, 0), asmp.under(1, 5, 0), asmp.under(1, 6, 0), asmp.under(1, 35, 0), asmp.under(2, 1, 0));

    const versions = [];
    for (const row of await connection.rows(VERSIONS)) {
      const [description, version] = await connection.get([...VERSIONS, 2, row], [...VERSIONS, 3, row]);
      versions.push({ description, version });
    }
    const modules = [];
    for (const row of await connection.rows(MODULES)) {
      const [type, port, id, status9, upgrade, boot, application, available] =
        await connection.get(...[3, 4, 5, 9, 11, 13, 14, 17].map(column => [...MODULES, column, row]));
      modules.push({ row, type, port, eid: id, online: status9 === 2, upgrading: upgrade === 2, upgradeFailed: upgrade === 4, boot, application, available });
    }
    const targets = [];
    for (const row of await connection.rows(TARGETS)) {
      const [port, id, channel, targetName, session] = await connection.get(...[2, 3, 4, 5, 7].map(column => [...TARGETS, column, row]));
      // Seen on a real unit: 1 with no session, 3 while a remote session is open on the port. (The
      // vendor's web page also knows a 2; when the switch reports that has not been seen.)
      targets.push({ row, port, eid: id, channel, name: targetName, inUse: session === 2 || session === 3 });
    }
    return { name, part, serial, eid, securityMode, portCount: portCount || 16, versions, modules, targets };
  } finally {
    try { connection.socket.send(asmp.message(0xFFFF, asmp.LOGOUT)); } catch (error) { /* closing anyway */ }
    connection.socket.onclose = null;
    connection.socket.close();
  }
}

// One entry per port of the switch, from what readSwitch() returned:
//   {port, state: 'empty' | 'online' | 'upgrading' | 'offline', name, eid, type, firmware, inUse}
// A port can have several modules on record (the switch remembers every module
// it has seen); the one that is there now wins.
export function portsOf(state) {
  const ports = [];
  for (let port = 1; port <= state.portCount; port++) {
    const here = state.modules.filter(m => m.port === port);
    const module = here.find(m => m.upgrading) || here.find(m => m.online) || null;
    if (!module) {
      ports.push({ port, state: here.length ? 'offline' : 'empty', name: '', eid: '', type: '', firmware: '', inUse: false });
      continue;
    }
    const target = state.targets.find(t => t.eid === module.eid && !t.channel) || null;
    const named = target && target.name && target.name !== module.eid;
    ports.push({
      port, state: module.upgrading ? 'upgrading' : 'online',
      name: named ? target.name : '', eid: module.eid, type: MODULE_TYPES[module.type] || `type ${module.type}`,
      firmware: module.application, inUse: !!(target && target.inUse),
    });
  }
  return ports;
}

export function firmwareOf(state) {
  const application = state.versions.find(v => v.description === 'Application');
  return application ? application.version : '';
}
