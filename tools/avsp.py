#!/usr/bin/env python3
"""A small client for the switch's own remote-session protocol.

It logs in to a DSR switch the way the vendor's viewer does, shows one of its
ports, and can send keystrokes to the server on that port. The protocol is
described in notes/viewer-protocol.md.

    AVSP_PASSWORD=... python3 tools/avsp.py 192.168.1.182 15 screenshot out.png
    python3 tools/avsp.py 192.168.1.182 15 type 'uname -a'

The password is read from the environment variable AVSP_PASSWORD (empty if
unset), never from the command line.

The switch only speaks TLS 1.0 with ciphers that current systems disable. This
client lowers OpenSSL's limits for its own connection only.
"""

import os
import socket
import ssl
import struct
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dvc import Dvc15  # noqa: E402

SESSION_PORT = 2068
VIDEO_PORT = 8192
MAGIC = b"BEEF"

# Message types, client to switch.
LOGIN = 0x0100
KEYBOARD = 0x0200
MOUSE_ABSOLUTE = 0x0201
MOUSE_ALIGN = 0x0202
LED_STATUS_REQUEST = 0x0204
MOUSE_RELATIVE = 0x0209
MOUSE_ACKNOWLEDGE = 0x8101
MOUSE_SYNC = 0x020B
VIDEO_SETUP_REQUEST = 0x0300
VIDEO_REFRESH = 0x0301
VIDEO_DISPLAY_AREA = 0x0302
VIDEO_ENABLE = 0x030E
HEARTBEAT = 0x0400
VIDEO_TRANSMIT_LIMIT = 0x0402
COLOR_DEPTH = 0x0403

# Message types, switch to client.
LOGIN_STATUS = 0x8300
INPUT_RESOLUTION = 0x8200
INPUT_RESOLUTION_WITH_MODE = 0x8206

# Kinds of packet on the video connection (byte 5 of the header).
VIDEO_BIND_STATUS = 0x84
VIDEO_DVC15 = 0x81
VIDEO_STOPPED = 0x85

HEARTBEAT_AFTER = 5.0      # seconds without sending anything

# USB keyboard usage codes for the keys `type` needs (US layout).
KEY_ENTER, KEY_BACKSPACE, KEY_TAB, KEY_SPACE, KEY_LEFT_SHIFT = 0x28, 0x2A, 0x2B, 0x2C, 0xE1
_LETTERS = "abcdefghijklmnopqrstuvwxyz"           # usages 0x04..0x1D
_DIGITS = "1234567890"                           # usages 0x1E..0x27
_SHIFTED_DIGITS = "!@#$%^&*()"
# usage: (plain, shifted). 0x32 is the non-US key and is left out.
_SYMBOL_KEYS = {
    0x2D: "-_", 0x2E: "=+", 0x2F: "[{", 0x30: "]}", 0x31: "\\|",
    0x33: ";:", 0x34: "'\"", 0x35: "`~", 0x36: ",<", 0x37: ".>", 0x38: "/?",
}
_CONTROL_KEYS = {"\n": KEY_ENTER, "\r": KEY_ENTER, "\t": KEY_TAB, " ": KEY_SPACE, "\b": KEY_BACKSPACE}


class AvspError(RuntimeError):
    pass


def key_for(char):
    """(usage, needs_shift) for a character on a US keyboard layout."""
    if char in _CONTROL_KEYS:
        return _CONTROL_KEYS[char], False
    low = char.lower()
    if len(char) == 1 and low in _LETTERS:
        return 0x04 + _LETTERS.index(low), char != low
    if char in _DIGITS:
        return 0x1E + _DIGITS.index(char), False
    if char in _SHIFTED_DIGITS:
        return 0x1E + _SHIFTED_DIGITS.index(char), True
    for usage, (plain, shifted) in _SYMBOL_KEYS.items():
        if char == plain:
            return usage, False
        if char == shifted:
            return usage, True
    raise AvspError("no key for character %r" % char)


# ---- packet builders (pure functions, tested without a switch) ----

def command(kind, payload=b""):
    """A 16-byte command for the session connection."""
    if len(payload) > 8:
        raise AvspError("payload too long for a 16-byte command")
    return MAGIC + struct.pack(">HH", kind, 16) + payload.ljust(8, b"\x00")


def login_packet(user, password, port, cascade_channel=0, nonce=None):
    """The 216-byte login. Returns (packet, nonce); the nonce ties the video connection to it."""
    user_bytes, password_bytes = user.encode("utf-8"), password.encode("utf-8")
    if len(user_bytes) > 96 or len(password_bytes) > 96:
        raise AvspError("user name or password longer than 96 bytes")
    if not 0 <= port <= 255:
        raise AvspError("port out of range")
    nonce = os.urandom(4) if nonce is None else nonce
    packet = bytearray(216)
    packet[0:4] = MAGIC
    struct.pack_into(">HH", packet, 4, LOGIN, 216)
    packet[8] = len(user_bytes)
    packet[9:9 + len(user_bytes)] = user_bytes
    packet[105] = len(password_bytes)
    packet[106:106 + len(password_bytes)] = password_bytes
    packet[210] = port
    packet[211] = cascade_channel
    packet[212:216] = nonce
    return bytes(packet), nonce


def parse_login_status(payload):
    """(status, flags, switch_nonce) from the body of a login reply."""
    if len(payload) < 8:
        raise AvspError("login reply too short")
    return payload[0], payload[3], payload[4:8]


def video_bind_packet(client_nonce, switch_nonce):
    return bytes(4) + b"\x01\x01" + struct.pack(">H", 16) + client_nonce + switch_nonce


def video_confirm_packet(count=1):
    return bytes(6) + struct.pack(">H", 16) + bytes([count]) + bytes(7)


def key_packet(usage, down):
    return command(KEYBOARD, bytes([1, 0 if down else 1]) + struct.pack(">H", usage))


def mouse_packet(kind, buttons, x, y, wheel=0):
    """A mouse message. `kind` is MOUSE_ABSOLUTE (x, y in pixels of the server's
    screen) or MOUSE_RELATIVE (x, y are movements). Buttons: left 1, right 2,
    middle 4, then 8 and 16."""
    if kind not in (MOUSE_ABSOLUTE, MOUSE_RELATIVE):
        raise AvspError("not a mouse message type")
    return command(kind, bytes([0, buttons & 0x1F]) + struct.pack(">hhh", x, y, wheel))


def split_header(header):
    """(kind, total_length) from an 8-byte packet header."""
    kind, length = struct.unpack(">HH", header[4:8])
    if length < 8:
        raise AvspError("packet length %d is shorter than its header" % length)
    return kind, length


# ---- the session ----

def legacy_tls_context():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE          # the switch's certificate is self-signed and expired
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        context.minimum_version = ssl.TLSVersion.TLSv1
        context.maximum_version = ssl.TLSVersion.TLSv1
    # No Diffie-Hellman suites: the switch's parameters are too short for OpenSSL to accept.
    context.set_ciphers("AES128-SHA:AES256-SHA:DES-CBC3-SHA:RC4-SHA:RC4-MD5:@SECLEVEL=0")
    context.options |= getattr(ssl, "OP_LEGACY_SERVER_CONNECT", 0x4)
    return context


def _read_exactly(sock, count):
    data = b""
    while len(data) < count:
        piece = sock.recv(count - len(data))
        if not piece:
            raise AvspError("connection closed by the switch")
        data += piece
    return data


def _read_packet(sock):
    header = _read_exactly(sock, 8)
    kind, length = split_header(header)
    return kind, header, _read_exactly(sock, length - 8)


class Session:
    """One viewer session to one port of the switch."""

    def __init__(self, host, port, user="Admin", password="", timeout=10.0):
        self.decoder = Dvc15()
        self.resolution = None
        self.error = None
        self.on_message = None      # called with (type, payload) for every message from the switch
        self.video_packets = 0
        self._send_lock = threading.Lock()
        self._last_sent = time.monotonic()
        self._running = True

        self._session = legacy_tls_context().wrap_socket(socket.create_connection((host, SESSION_PORT), timeout))
        try:
            packet, nonce = login_packet(user, password, port)
            self._session.sendall(packet)
            kind, _, payload = _read_packet(self._session)
            if kind != LOGIN_STATUS:
                raise AvspError("unexpected reply 0x%04x to the login" % kind)
            status, _flags, switch_nonce = parse_login_status(payload)
            if status != 0:
                raise AvspError("login refused, status %d" % status)
            self._video = socket.create_connection((host, VIDEO_PORT), timeout)
            self._video.sendall(video_bind_packet(nonce, switch_nonce))
            reply = _read_exactly(self._video, 16)
            if reply[5] != VIDEO_BIND_STATUS or reply[8] != 0:
                raise AvspError("video connection refused")
        except Exception:
            self._session.close()
            raise
        self.send(HEARTBEAT)
        self.send(LED_STATUS_REQUEST)
        self._threads = [threading.Thread(target=self._guard, args=(loop,), daemon=True)
                         for loop in (self._session_loop, self._video_loop)]
        for thread in self._threads:
            thread.start()

    def send(self, kind, payload=b""):
        with self._send_lock:
            self._session.sendall(command(kind, payload))
            self._last_sent = time.monotonic()

    def _guard(self, loop):
        try:
            loop()
        except Exception as error:      # a closed socket ends the session either way
            if self._running:
                self.error = error

    def _session_loop(self):
        self._session.settimeout(1.0)
        while self._running:
            try:
                kind, _, payload = _read_packet(self._session)
            except (TimeoutError, socket.timeout):
                if time.monotonic() - self._last_sent > HEARTBEAT_AFTER:
                    self.send(HEARTBEAT)
                continue
            if self.on_message:
                self.on_message(kind, payload)
            if kind in (INPUT_RESOLUTION, INPUT_RESOLUTION_WITH_MODE):
                first = self.resolution is None
                self.resolution = struct.unpack(">HH", payload[0:4])
                if first:
                    self.send(COLOR_DEPTH, bytes([0, 15, 1, 0]))     # set: 15 bits, color
                    self.send(VIDEO_SETUP_REQUEST)
                self.send(VIDEO_DISPLAY_AREA, struct.pack(">HH", *self.resolution))   # this starts video
                if first:
                    self.send(VIDEO_TRANSMIT_LIMIT, b"\x00")
                self.send(MOUSE_ALIGN)

    def _video_loop(self):
        self._video.settimeout(1.0)
        while self._running:
            try:
                header = _read_exactly(self._video, 8)
            except (TimeoutError, socket.timeout):
                continue
            _, length = split_header(header)
            body = _read_exactly(self._video, length - 8)
            self.video_packets += 1
            if header[5] == VIDEO_DVC15:
                self.decoder.packet(body)
            self._video.sendall(video_confirm_packet(1))    # video stops without these

    def wait_for_frames(self, count=1, timeout=10.0):
        """Wait for `count` more complete frames. Returns how many arrived."""
        start, deadline = self.decoder.frames, time.monotonic() + timeout
        while self.decoder.frames < start + count and time.monotonic() < deadline:
            if self.error:
                raise AvspError("session failed: %s" % self.error)
            time.sleep(0.05)
        return self.decoder.frames - start

    def key(self, usage, down):
        with self._send_lock:
            self._session.sendall(key_packet(usage, down))
            self._last_sent = time.monotonic()

    def mouse(self, kind, x, y, buttons=0, wheel=0):
        with self._send_lock:
            self._session.sendall(mouse_packet(kind, buttons, x, y, wheel))
            self._last_sent = time.monotonic()

    def tap(self, usage, shift=False):
        if shift:
            self.key(KEY_LEFT_SHIFT, True)
            time.sleep(0.03)
        self.key(usage, True)
        time.sleep(0.05)
        self.key(usage, False)
        if shift:
            time.sleep(0.03)
            self.key(KEY_LEFT_SHIFT, False)

    def type(self, text):
        for char in text:
            self.tap(*key_for(char))
            time.sleep(0.03)

    def close(self):
        try:
            self.send(VIDEO_ENABLE, b"\x00")
            time.sleep(0.15)
        except OSError:
            pass
        self._running = False
        for sock in (self._session, self._video):
            try:
                sock.close()
            except OSError:
                pass


def main(argv):
    if len(argv) != 5 or argv[3] not in ("screenshot", "type"):
        sys.exit("usage: avsp.py <switch> <port> screenshot <file.png>\n"
                 "       avsp.py <switch> <port> type <text>\n"
                 "The password is read from the environment variable AVSP_PASSWORD,\n"
                 "the user name from AVSP_USER (default Admin).")
    host, port, action, argument = argv[1], int(argv[2]), argv[3], argv[4]
    session = Session(host, port, os.environ.get("AVSP_USER", "Admin"), os.environ.get("AVSP_PASSWORD", ""))
    try:
        if action == "screenshot":
            if not session.wait_for_frames(1, 15.0):
                raise AvspError("no video frame within 15 seconds")
            time.sleep(0.5)
            session.decoder.write_png(argument)
            print("%dx%d written to %s" % (session.decoder.width, session.decoder.height, argument))
        else:
            session.type(argument)
            time.sleep(0.3)
    finally:
        session.close()


if __name__ == "__main__":
    try:
        main(sys.argv)
    except AvspError as error:
        sys.exit("avsp: %s" % error)
