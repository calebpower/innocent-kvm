// One session to one port of the switch: the session adapter.
//
// It opens two WebSocket connections to the bridge, which relays them
// unchanged to the switch's session and video ports. The switch insists on
// TLS 1.0 for the session port, which no browser offers any more, so the TLS
// is done here in JavaScript (with the forge library) and the bridge only
// ever sees ciphertext. See notes/design.md and notes/viewer-protocol.md.

import * as avsp from './avsp.js';
import { Dvc15 } from './dvc.js';

const HEARTBEAT_AFTER_MS = 5000;

function toBinaryString(bytes) {
  let out = '';
  for (let at = 0; at < bytes.length; at += 8192) out += String.fromCharCode.apply(null, bytes.subarray(at, at + 8192));
  return out;
}

function fromBinaryString(text) {
  const bytes = new Uint8Array(text.length);
  for (let i = 0; i < text.length; i++) bytes[i] = text.charCodeAt(i);
  return bytes;
}

export class Session {
  // options:
  //   forge       the forge library
  //   bridge      WebSocket address of the bridge, like "ws://host:8080"
  //   user, password, port
  //   onState(state, detail)   'connecting', 'logging in', 'starting video', 'live',
  //                            'no signal', 'closed'
  //   onFrame(decoder)         a complete frame is in decoder.pixels
  //   onLeds({scroll, num, caps})
  //   WebSocket   a WebSocket constructor (default: the global one)
  //   random(n)   n random bytes (default: crypto.getRandomValues)
  constructor(options) {
    this.options = options;
    this.decoder = new Dvc15();
    this.resolution = null;
    this.state = 'new';
    this.mouseUnacknowledged = 0;
    this._lastSent = 0;
    this._closed = false;
    this._videoStarted = false;
    this._WebSocket = options.WebSocket || globalThis.WebSocket;
    this._random = options.random || (n => globalThis.crypto.getRandomValues(new Uint8Array(n)));
  }

  _setState(state, detail = '') {
    if (this._closed && state !== 'closed') return;
    this.state = state;
    if (this.options.onState) this.options.onState(state, detail);
  }

  connect() {
    const { forge, bridge, user, password, port } = this.options;
    this._nonce = this._random(4);
    this._setState('connecting');

    const socket = this._sessionSocket = new this._WebSocket(bridge + '/session');
    socket.binaryType = 'arraybuffer';
    const reader = new avsp.PacketReader((kind, header, body) => this._sessionPacket(kind, body));

    this._tls = forge.tls.createConnection({
      server: false,
      // The switch's own preference is a Diffie-Hellman suite with parameters
      // too short to be worth using; these two are the ones forge offers.
      cipherSuites: [forge.tls.CipherSuites.TLS_RSA_WITH_AES_128_CBC_SHA, forge.tls.CipherSuites.TLS_RSA_WITH_AES_256_CBC_SHA],
      // The switch's certificate is self-signed and expired in 2015, on every
      // unit. There is nothing to check it against.
      verify: () => true,
      connected: connection => {
        this._setState('logging in');
        connection.prepare(toBinaryString(avsp.login(user, password, port, this._nonce)));
      },
      tlsDataReady: connection => {
        const bytes = fromBinaryString(connection.tlsData.getBytes());
        if (socket.readyState === 1) socket.send(bytes);
      },
      dataReady: connection => {
        try {
          reader.feed(fromBinaryString(connection.data.getBytes()));
        } catch (error) {
          this._fail(error.message);
        }
      },
      closed: () => this._fail('the switch closed the session'),
      error: (connection, error) => this._fail('encryption: ' + error.message),
    });

    socket.onopen = () => this._tls.handshake();
    socket.onmessage = event => this._tls.process(toBinaryString(new Uint8Array(event.data)));
    socket.onerror = () => this._fail('cannot reach the bridge');
    socket.onclose = () => this._fail('the session connection closed');
  }

  _fail(reason) {
    if (this._closed) return;
    this._closed = true;
    clearInterval(this._timer);
    for (const socket of [this._sessionSocket, this._videoSocket]) {
      try { if (socket) socket.close(); } catch (error) { /* already closed */ }
    }
    this.state = 'closed';
    if (this.options.onState) this.options.onState('closed', reason);
  }

  _send(packet) {
    if (this._closed || !this._tls) return;
    this._tls.prepare(toBinaryString(packet));
    this._lastSent = Date.now();
  }

  _sessionPacket(kind, body) {
    if (kind === avsp.LOGIN_STATUS) {
      const reply = avsp.parseLoginStatus(body);
      if (reply.status !== 0) return this._fail(avsp.refusal(reply.status));
      return this._openVideo(reply.nonce);
    }
    if (kind === avsp.INPUT_RESOLUTION || kind === avsp.INPUT_RESOLUTION_WITH_MODE) {
      const width = (body[0] << 8) | body[1], height = (body[2] << 8) | body[3];
      const first = this.resolution === null;
      this.resolution = { width, height };
      if (first) {
        this._send(avsp.command(avsp.COLOR_DEPTH, [0, 15, 1, 0]));    // 15 bits, color
        this._send(avsp.command(avsp.VIDEO_SETUP_REQUEST));
      }
      this._send(avsp.displayArea(width, height));                    // this starts video
      if (first) this._send(avsp.command(avsp.VIDEO_TRANSMIT_LIMIT, [0]));
      this._send(avsp.command(avsp.MOUSE_ALIGN));
      return undefined;
    }
    if (kind === avsp.MOUSE_ACKNOWLEDGE) {
      this.mouseUnacknowledged = Math.max(0, this.mouseUnacknowledged - body[0]);
    } else if (kind === avsp.KEYBOARD_LEDS && this.options.onLeds) {
      this.options.onLeds({ scroll: !!(body[0] & 1), num: !!(body[0] & 2), caps: !!(body[0] & 4) });
    }
    return undefined;
  }

  _openVideo(switchNonce) {
    this._setState('starting video');
    const socket = this._videoSocket = new this._WebSocket(this.options.bridge + '/video');
    socket.binaryType = 'arraybuffer';
    const reader = new avsp.PacketReader((kind, header, body) => this._videoPacket(header[5], body));
    socket.onopen = () => socket.send(avsp.videoBind(this._nonce, switchNonce));
    socket.onmessage = event => {
      try {
        reader.feed(new Uint8Array(event.data));
      } catch (error) {
        this._fail(error.message);
      }
    };
    socket.onerror = () => this._fail('cannot reach the bridge for video');
    socket.onclose = () => this._fail('the video connection closed');
  }

  _videoPacket(kind, body) {
    if (kind === avsp.VIDEO_BIND_STATUS) {
      if (body[0] !== 0) return this._fail('the switch refused the video connection');
      this._send(avsp.command(avsp.HEARTBEAT));
      this._send(avsp.command(avsp.LED_STATUS_REQUEST));
      this._timer = setInterval(() => {
        if (Date.now() - this._lastSent > HEARTBEAT_AFTER_MS) this._send(avsp.command(avsp.HEARTBEAT));
      }, 1000);
      return undefined;
    }
    if (kind === avsp.VIDEO_DVC15) {
      if (this.decoder.packet(body)) {
        if (this.state !== 'live') this._setState('live');
        if (this.options.onFrame) this.options.onFrame(this.decoder);
      }
    } else if (kind === avsp.VIDEO_STOPPED) {
      this._setState('no signal', body[0] === 0 ? 'the switch is adjusting to the video' : 'the server is sending no video');
    }
    // The switch stops sending video unless every packet is confirmed.
    if (!this._closed && this._videoSocket.readyState === 1) this._videoSocket.send(avsp.videoConfirm(1));
    return undefined;
  }

  // ---- input ----

  key(usage, down) {
    this._send(avsp.key(usage, down));
  }

  // The vendor's viewer holds back once 50 mouse messages are unacknowledged; so do we.
  mouse(kind, buttons, x, y, wheel = 0) {
    if (this.mouseUnacknowledged >= 50) return false;
    this.mouseUnacknowledged += 1;
    this._send(avsp.mouse(kind, buttons, x, y, wheel));
    return true;
  }

  refresh() {
    this._send(avsp.command(avsp.VIDEO_REFRESH));
  }

  close() {
    if (this._closed) return;
    try { this._send(avsp.command(avsp.VIDEO_ENABLE, [0])); } catch (error) { /* closing anyway */ }
    // Give the last message a moment to leave before the sockets go.
    setTimeout(() => this._fail('closed'), 150);
  }
}
