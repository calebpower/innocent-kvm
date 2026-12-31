// A stand-in for a DSR switch, for trying the page and for the end-to-end test
// without the hardware. It speaks the same messages as the real one for the
// little this project uses: login, the video connection, a picture, keyboard
// and mouse. It is not an emulator of anything else.
//
//     node test/fake-switch.js [session-port] [video-port] [management-port]
//
// Log in as "Admin" with any password, to port 15. Port 14 answers "nothing
// connected", and a second session to port 15 answers "in use". The picture
// is color bars; every key press paints a block, and the mouse moves a marker.

import net from 'node:net';
import { createRequire } from 'node:module';

const forge = createRequire(import.meta.url)('node-forge');
const bin = bytes => Buffer.from(bytes).toString('binary');

function selfSigned() {
  const keys = forge.pki.rsa.generateKeyPair(1024);
  const cert = forge.pki.createCertificate();
  cert.publicKey = keys.publicKey;
  cert.serialNumber = '01';
  cert.validity.notBefore = new Date(2005, 3, 28);
  cert.validity.notAfter = new Date(2015, 3, 26);       // expired, like the real one
  const name = [{ name: 'organizationName', value: 'stand-in switch' }];
  cert.setSubject(name);
  cert.setIssuer(name);
  cert.sign(keys.privateKey, forge.md.sha1.create());
  return { cert: forge.pki.certificateToPem(cert), key: forge.pki.privateKeyToPem(keys.privateKey) };
}

function command(kind, payload = []) {
  const packet = Buffer.alloc(16);
  packet.write('BEEF', 0, 'latin1');
  packet.writeUInt16BE(kind, 4);
  packet.writeUInt16BE(16, 6);
  Buffer.from(payload).copy(packet, 8);
  return packet;
}

// Encode the difference between two pictures (arrays of 15-bit pixels) as video packets.
export function encodeFrame(previous, current, width, height) {
  const data = [];
  const run = (op, count) => {
    for (let first = true; first || count; first = false, count = Math.floor(count / 32)) data.push((op << 5) | (count % 32));
  };
  let i = 0, lastOp = -1;
  const size = width * height;
  while (i < size) {
    let same = 0;
    while (i + same < size && previous && previous[i + same] === current[i + same]) same++;
    if (same > 0 && lastOp !== 0) { run(0, same); i += same; lastOp = 0; continue; }
    let left = 0;
    while (i > 0 && i + left < size && current[i + left] === current[i - 1] && (!previous || left < 2000)) left++;
    if (left > 1 && lastOp !== 1) { run(1, left); i += left; lastOp = 1; continue; }
    data.push(0x80 | (current[i] >> 8), current[i] & 0xFF);
    i += 1;
    lastOp = -1;
  }
  const packets = [];
  const chunk = 8000;
  for (let at = 0; at < data.length || at === 0; at += chunk) {
    const piece = data.slice(at, at + chunk);
    const flags = (at === 0 ? 1 : 0) | (at + chunk >= data.length ? 2 : 0);
    const packet = Buffer.alloc(20 + piece.length);
    packet.writeUInt8(1, 0); packet.writeUInt8(1, 4); packet.writeUInt8(0x81, 5);
    packet.writeUInt16BE(packet.length, 6);
    packet.writeUInt32BE(0xDEADBEEF, 8);
    packet.writeUInt16BE(height, 12);
    packet.writeUInt16BE(width, 14);
    packet.writeUInt8(flags, 16);
    Buffer.from(piece).copy(packet, 20);
    packets.push(packet);
  }
  return packets;
}

// The stand-in's management catalogue: what an anonymous client may read on the real switch.
// It answers the same message types the page uses and refuses the rest, including every set.
const D = [1, 3, 6, 1, 4, 1, 10418, 7, 2];
const INTEGER = 2, TEXT = 4;
function catalogue(state) {
  const entries = [
    [[1, 3, 6, 1, 2, 1, 1, 5, 0], TEXT, 'DSR2020-STAND-IN'],
    [[...D, 1, 4, 0], TEXT, '520-364-514'], [[...D, 1, 5, 0], TEXT, '0000000000'], [[...D, 1, 6, 0], TEXT, '520364-000000-0000'],
    [[...D, 1, 35, 0], INTEGER, 1], [[...D, 2, 1, 0], INTEGER, 16],
  ];
  [['Application', '03.07.01.18'], ['Boot', '03.00.00.00']].forEach(([description, version], i) => {
    entries.push([[...D, 1, 26, 1, 1, i + 1], INTEGER, i + 1], [[...D, 1, 26, 1, 2, i + 1], TEXT, description], [[...D, 1, 26, 1, 3, i + 1], TEXT, version]);
  });
  // row, port, EID, online, upgrade status, name
  const modules = [[1, 14, '520307-00000E', false, 1, 'gone'], [2, 15, '520307-00000F', true, 1, 'stand-in server'],
    [3, 16, '520307-000010', true, 2, '520307-000010'], [5, 15, '520314-0000AA', false, 1, 'an older module']];
  for (const [row, port, eid, online, upgrade, name] of modules) {
    const m = [...D, 2, 2, 1], t = [...D, 1, 15, 1];
    entries.push([[...m, 1, row], INTEGER, row], [[...m, 3, row], INTEGER, 3], [[...m, 4, row], INTEGER, port], [[...m, 5, row], TEXT, eid],
      [[...m, 9, row], INTEGER, online ? 2 : 1], [[...m, 11, row], INTEGER, upgrade], [[...m, 13, row], TEXT, '02.00.02.00'],
      [[...m, 14, row], TEXT, upgrade === 2 ? '255.255.255.255' : '02.00.03.04'], [[...m, 17, row], TEXT, online ? '02.00.03.04' : ''],
      [[...t, 1, row], INTEGER, row], [[...t, 2, row], INTEGER, port], [[...t, 3, row], TEXT, eid], [[...t, 4, row], INTEGER, 0],
      [[...t, 5, row], TEXT, name], [[...t, 7, row], INTEGER, port === 15 && online && state.busy ? 3 : 1]);
  }
  const compare = (a, b) => { for (let i = 0; i < Math.max(a.length, b.length); i++) { if ((a[i] ?? -1) !== (b[i] ?? -1)) return (a[i] ?? -1) - (b[i] ?? -1); } return 0; };
  return { entries: entries.sort((a, b) => compare(a[0], b[0])), compare };
}

function startManagement(state, port) {
  const u16 = v => [(v >> 8) & 255, v & 255], u32 = v => [(v >>> 24) & 255, (v >>> 16) & 255, (v >>> 8) & 255, v & 255];
  const record = (tag, value) => [tag, ...u16(value.length), ...value];
  const server = net.createServer(socket => {
    let buffered = Buffer.alloc(0), loggedIn = false;
    state.management.connections += 1;
    const answer = (sequence, kind, status, records = []) => {
      const body = [...record(1, u16(status)), ...records];
      socket.write(Buffer.from([1, 0x41, 0x53, 0x4D, 0x50, ...u16(sequence), kind | 0x80, ...u32(body.length + 1), ...body, 0xFF, 0x0D]));
    };
    socket.on('data', data => {
      buffered = Buffer.concat([buffered, data]);
      while (buffered.length >= 12 && buffered.length >= buffered.readUInt32BE(8) + 13) {
        const total = buffered.readUInt32BE(8) + 13;
        const sequence = buffered.readUInt16BE(5), kind = buffered[7];
        const records = [];
        for (let at = 12; at < total - 2;) { const length = buffered.readUInt16BE(at + 1); records.push([buffered[at], buffered.subarray(at + 3, at + 3 + length)]); at += 3 + length; }
        buffered = buffered.subarray(total);
        state.management.messages.push(kind);
        if (kind === 0x31) answer(sequence, kind, 0, record(2, [0x33, 0x2E, 0x30]));
        else if (kind === 0x01) {
          const empty = records.length === 2 && records[0][1].length === 0 && records[1][1].length === 0;
          loggedIn = empty;                               // plain TCP from the network: anonymous only
          answer(sequence, kind, empty ? 0 : 0x0103);
        } else if (kind === 0x02) { answer(sequence, kind, loggedIn ? 0 : 0x0105); socket.end(); }
        else if (kind === 0x10 || kind === 0x11) {
          if (!loggedIn) continue;                        // the real switch does not answer a read before login
          const { entries, compare } = catalogue(state);
          const out = []; let status = 0, errorIndex = 0;
          records.filter(r => r[0] === 1).forEach((r, index) => {
            const count = r[1].readUInt16BE(1) / 4, oid = [];
            for (let i = 0; i < count; i++) oid.push(r[1].readUInt32BE(3 + 4 * i));
            const found = kind === 0x10 ? entries.find(e => compare(e[0], oid) === 0) : entries.find(e => compare(e[0], oid) > 0);
            if (!found) { if (!status) { status = 2; errorIndex = index + 1; } out.push(...record(3, [...r[1]])); return; }
            const value = found[1] === INTEGER ? u32(found[2]) : [...Buffer.from(found[2], 'latin1')];
            out.push(...record(3, [6, ...u16(4 * found[0].length), ...found[0].flatMap(u32), found[1], ...u16(value.length), ...value]));
          });
          answer(sequence, kind, status, [...record(2, u16(errorIndex)), ...out]);
        } else answer(sequence, kind, kind === 0x12 ? 6 : 0x0100);     // a set from an anonymous login: no access
      }
    });
    socket.on('error', () => {});
  });
  return new Promise(resolve => server.listen(port, '127.0.0.1', () => resolve(server)));
}

export function startFakeSwitch({ sessionPort = 0, videoPort = 0, managementPort = 0, width = 320, height = 200, frameEveryMs = 100 } = {}) {
  const pem = selfSigned();
  const state = {
    width, height,
    picture: new Uint16Array(width * height),
    keys: [], mouse: [], logins: 0, confirms: 0, heartbeats: 0, closed: 0, messages: [],
    busy: false, pendingVideo: new Map(),
    management: { connections: 0, messages: [] },
  };
  const sessions = new Set();
  const bars = [0x7FFF, 0x7FE0, 0x03FF, 0x03E0, 0x7C1F, 0x7C00, 0x001F, 0x0000];
  for (let y = 0; y < height; y++) for (let x = 0; x < width; x++) state.picture[y * width + x] = bars[Math.floor(x * 8 / width)];
  const paint = (x0, y0, w, h, color) => {
    for (let y = Math.max(0, y0); y < Math.min(height, y0 + h); y++)
      for (let x = Math.max(0, x0); x < Math.min(width, x0 + w); x++) state.picture[y * width + x] = color;
  };

  const sessionServer = net.createServer(socket => {
    let video = null, sent = null, timer = null, buffered = Buffer.alloc(0), mine = false;
    const tls = forge.tls.createConnection({
      server: true,
      cipherSuites: [forge.tls.CipherSuites.TLS_RSA_WITH_AES_128_CBC_SHA],
      getCertificate: () => pem.cert,
      getPrivateKey: () => pem.key,
      connected: () => {},
      tlsDataReady: c => socket.write(Buffer.from(c.tlsData.getBytes(), 'binary')),
      dataReady: c => {
        buffered = Buffer.concat([buffered, Buffer.from(c.data.getBytes(), 'binary')]);
        while (buffered.length >= 8 && buffered.length >= buffered.readUInt16BE(6)) {
          const length = buffered.readUInt16BE(6);
          handle(buffered.readUInt16BE(4), buffered.subarray(8, length));
          buffered = buffered.subarray(length);
        }
      },
      closed: () => socket.end(),
      error: () => socket.destroy(),
    });
    const send = packet => tls.prepare(bin(packet));
    const sendFrame = () => {
      if (!video || video.destroyed) return;
      const current = Uint16Array.from(state.picture);
      for (const packet of encodeFrame(sent, current, width, height)) video.write(packet);
      sent = current;
    };

    function handle(kind, body) {
      state.messages.push(kind);
      if (kind === 0x0100) {
        state.logins += 1;
        const user = body.subarray(1, 1 + body[0]).toString();
        const port = body[202];
        const status = user !== 'Admin' ? 1 : port === 14 ? 5 : port !== 15 ? 5 : state.busy ? 6 : 0;
        const reply = Buffer.alloc(113);
        reply.write('BEEF', 0, 'latin1');
        reply.writeUInt16BE(0x8300, 4);
        reply.writeUInt16BE(113, 6);
        reply[8] = status;
        reply[11] = 0x10;
        const nonce = Buffer.from([0, 0, 0, 0x2a + state.logins]);
        nonce.copy(reply, 12);
        reply[16] = user.length;
        reply.write(user, 17, 'latin1');
        send(reply);
        if (status === 0) {
          state.busy = mine = true;
          state.pendingVideo.set(Buffer.concat([body.subarray(204, 208), nonce]).toString('hex'), v => { video = v; });
        }
      } else if (kind === 0x0400) {
        state.heartbeats += 1;
        if (state.heartbeats === 1 || !sent) {
          send(command(0x8302, [1, 7]));
          send(command(0x8100, [0]));
          send(command(0x8206, [width >> 8, width & 255, height >> 8, height & 255, 0x70, 0x16]));
        }
      } else if (kind === 0x0302) {
        if (!timer) { sendFrame(); timer = setInterval(sendFrame, frameEveryMs); }
      } else if (kind === 0x0301) {
        sent = null;
      } else if (kind === 0x0200) {
        const usage = body.readUInt16BE(2), down = body[1] === 0;
        state.keys.push([usage, down]);
        if (down) paint((state.keys.length * 7) % (width - 8), height - 12, 8, 8, (usage * 977) & 0x7FFF);
      } else if (kind === 0x0201 || kind === 0x0209) {
        const x = body.readInt16BE(2), y = body.readInt16BE(4);
        state.mouse.push([kind, body[1], x, y, body.readInt16BE(6)]);
        send(command(0x8101, [1]));
        if (kind === 0x0201) paint(x - 2, y - 2, 5, 5, 0x7C00);
      } else if (kind === 0x030E) {
        clearInterval(timer);
        timer = null;
      }
    }

    sessions.add(socket);
    socket.on('data', data => tls.process(data.toString('binary')));
    const finish = () => {
      sessions.delete(socket);
      clearInterval(timer);
      if (mine) { state.busy = false; mine = false; state.closed += 1; }
      if (video) video.destroy();
    };
    socket.on('close', finish);
    socket.on('error', finish);
  });

  const videoServer = net.createServer(socket => {
    let bound = false, buffered = Buffer.alloc(0);
    socket.on('data', data => {
      buffered = Buffer.concat([buffered, data]);
      while (buffered.length >= 16) {
        const packet = buffered.subarray(0, 16);
        buffered = buffered.subarray(16);
        if (!bound) {
          const attach = state.pendingVideo.get(packet.subarray(8, 16).toString('hex'));
          const reply = Buffer.alloc(16);
          reply[5] = 0x84;
          reply[7] = 16;
          reply[8] = attach ? 0 : 1;
          socket.write(reply);
          if (!attach) { socket.end(); return; }
          state.pendingVideo.delete(packet.subarray(8, 16).toString('hex'));
          attach(socket);
          bound = true;
        } else {
          state.confirms += packet[8];
        }
      }
    });
    socket.on('error', () => {});
  });

  return new Promise(resolve => {
    sessionServer.listen(sessionPort, '127.0.0.1', () => videoServer.listen(videoPort, '127.0.0.1', async () => {
     const managementServer = await startManagement(state, managementPort);
     resolve({
      state,
      sessionPort: sessionServer.address().port,
      videoPort: videoServer.address().port,
      managementPort: managementServer.address().port,
      paint,
      // What the real switch does to an idle session: it just closes it.
      dropSessions: () => { for (const socket of sessions) socket.destroy(); },
      close: () => new Promise(done => { sessionServer.close(); videoServer.close(); managementServer.close(); setTimeout(done, 20); }),
     });
    }));
  });
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const fake = await startFakeSwitch({ sessionPort: Number(process.argv[2] || 2068), videoPort: Number(process.argv[3] || 8192),
    managementPort: Number(process.argv[4] || 3211), width: 640, height: 400 });
  console.log(`stand-in switch: session port ${fake.sessionPort}, video port ${fake.videoPort}, management port ${fake.managementPort}. Log in as Admin, port 15.`);
}
