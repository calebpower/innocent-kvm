"""Tests for bridge/bridge.c: it is built, started against stand-in servers on
this machine, and driven with a small WebSocket client written here.

Set BRIDGE_CFLAGS="-fsanitize=address,undefined -g" to run them against a
build that checks memory use."""

import base64
import hashlib
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SOURCE = os.path.join(ROOT, "bridge", "bridge.c")
COMPILER = shutil.which(os.environ.get("CC", "cc"))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def read_exactly(sock, count):
    data = b""
    while len(data) < count:
        piece = sock.recv(count - len(data))
        if not piece:
            raise EOFError("closed after %d of %d bytes" % (len(data), count))
        data += piece
    return data


class Backend:
    """A TCP server standing in for one of the switch's ports."""

    def __init__(self, handler):
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.handler = handler
        self.connections = 0
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.connections += 1
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        try:
            self.handler(conn)
        except OSError:
            pass
        finally:
            conn.close()

    def close(self):
        self.sock.close()


def echo(conn):
    while True:
        data = conn.recv(65536)
        if not data:
            return
        conn.sendall(data)


def send_pattern_then_hang_up(conn):
    conn.sendall(bytes(range(256)) * 1200)       # 307,200 bytes


class WebSocket:
    def __init__(self, port, path, origin="same", extra=None, key=b"0123456789abcdef"):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=10)
        self.key = base64.b64encode(key).decode()
        host = "127.0.0.1:%d" % port
        lines = ["GET %s HTTP/1.1" % path, "Host: " + host, "Upgrade: websocket", "Connection: Upgrade",
                 "Sec-WebSocket-Key: " + self.key, "Sec-WebSocket-Version: 13"]
        if origin == "same":
            lines.append("Origin: http://" + host)
        elif origin:
            lines.append("Origin: " + origin)
        lines += extra or []
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            piece = self.sock.recv(4096)
            if not piece:
                break
            head += piece
        self.head, _, self.pending = head.partition(b"\r\n\r\n")
        self.status = int(self.head.split(b" ")[1]) if self.head else 0

    def _read(self, count):
        while len(self.pending) < count:
            piece = self.sock.recv(65536)
            if not piece:
                raise EOFError
            self.pending += piece
        data, self.pending = self.pending[:count], self.pending[count:]
        return data

    def send(self, payload, opcode=2, fin=True, mask=b"\x11\x22\x33\x44", masked=True):
        first = (0x80 if fin else 0) | opcode
        if len(payload) < 126:
            head = bytes([first, (0x80 if masked else 0) | len(payload)])
        else:
            head = bytes([first, (0x80 if masked else 0) | 126]) + struct.pack(">H", len(payload))
        if masked:
            body = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
            self.sock.sendall(head + mask + body)
        else:
            self.sock.sendall(head + payload)

    def frame(self):
        first, second = self._read(2)
        length = second & 0x7F
        if length == 126:
            length = struct.unpack(">H", self._read(2))[0]
        assert not second & 0x80, "frames from a server must not be masked"
        return first & 0x0F, self._read(length)

    def binary(self, count):
        """Collect `count` payload bytes from binary frames."""
        data = b""
        while len(data) < count:
            opcode, payload = self.frame()
            if opcode == 8:
                raise EOFError("closed after %d bytes" % len(data))
            if opcode == 2:
                data += payload
        return data

    def close(self):
        self.sock.close()


@unittest.skipUnless(COMPILER, "needs a C compiler")
class Bridge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.binary = os.path.join(cls.dir.name, "bridge")
        subprocess.run([COMPILER, "-std=c99", "-D_POSIX_C_SOURCE=200112L", "-D_DEFAULT_SOURCE",
                        "-Wall", "-Wextra", "-Wpedantic", "-Werror", "-O1",
                        *os.environ.get("BRIDGE_CFLAGS", "").split(), "-o", cls.binary, SOURCE], check=True)
        cls.web = os.path.join(cls.dir.name, "web")
        os.makedirs(os.path.join(cls.web, "js"))
        with open(os.path.join(cls.web, "index.html"), "w") as f:
            f.write("<p>page</p>")
        with open(os.path.join(cls.web, "js", "big.js"), "wb") as f:
            f.write(b"x" * 200000)
        with open(os.path.join(cls.dir.name, "secret.txt"), "w") as f:
            f.write("outside the web root")
        cls.session = Backend(echo)
        cls.video = Backend(send_pattern_then_hang_up)
        cls.port = free_port()
        cls.dead_port = free_port()
        cls.process = cls.start(cls.port)

    @classmethod
    def start(cls, port, *extra, session=None, host="127.0.0.1", management=True):
        # The stand-in servers are on this machine, which is exactly the case in which the bridge
        # refuses to relay management; -M turns that off for the tests that are not about it.
        process = subprocess.Popen(
            [cls.binary, "-l", str(port), "-w", cls.web, "-s", str(session or cls.session.port),
             "-v", str(cls.video.port), "-m", str(cls.session.port), *(["-M"] if management else []), *extra, host],
            stderr=open(os.path.join(cls.dir.name, "stderr-%d.txt" % port), "w"))
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                return process
            except OSError:
                time.sleep(0.05)
        raise RuntimeError("the bridge did not start")

    @classmethod
    def tearDownClass(cls):
        cls.process.terminate()
        cls.process.wait()
        complaints = ""
        for name in os.listdir(cls.dir.name):
            if name.startswith("stderr-"):
                with open(os.path.join(cls.dir.name, name)) as f:
                    text = f.read()
                if "ERROR" in text or "runtime error" in text:
                    complaints += text
        assert not complaints, complaints[:3000]
        cls.session.close()
        cls.video.close()
        cls.dir.cleanup()

    def http(self, request):
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as s:
            s.sendall(request)
            data = b""
            try:
                while True:
                    piece = s.recv(65536)
                    if not piece:
                        break
                    data += piece
            except ConnectionResetError:
                pass            # closed with our bytes unread: the reply may or may not have arrived
        head, _, body = data.partition(b"\r\n\r\n")
        return (int(head.split(b" ")[1]) if head else 0), head, body

    def get(self, path):
        return self.http(("GET %s HTTP/1.1\r\nHost: x\r\n\r\n" % path).encode())

    # ---- the WebSocket handshake ----

    def test_accept_key_follows_the_standard(self):
        ws = WebSocket(self.port, "/session")
        self.addCleanup(ws.close)
        self.assertEqual(ws.status, 101)
        expected = base64.b64encode(hashlib.sha1((ws.key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
        self.assertIn(b"Sec-WebSocket-Accept: " + expected, ws.head)

    def test_header_order_and_case_do_not_matter(self):
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as s:
            host = "127.0.0.1:%d" % self.port
            s.sendall(("GET /session HTTP/1.1\r\nsec-websocket-version: 13\r\nORIGIN: http://%s\r\n"
                       "sec-websocket-key: AAAAAAAAAAAAAAAAAAAAAA==\r\nconnection: keep-alive, Upgrade\r\n"
                       "upgrade: WebSocket\r\nhost: %s\r\n\r\n" % (host, host)).encode())
            self.assertTrue(s.recv(4096).startswith(b"HTTP/1.1 101"))

    def test_page_from_elsewhere_is_refused(self):
        for origin in ("http://evil.example", "http://127.0.0.1:1", None):
            ws = WebSocket(self.port, "/session", origin=origin)
            self.assertEqual(ws.status, 403, origin)
            ws.close()

    def test_any_origin_flag(self):
        port = free_port()
        process = self.start(port, "-a")
        try:
            ws = WebSocket(port, "/session", origin="http://elsewhere.example")
            self.assertEqual(ws.status, 101)
            ws.close()
        finally:
            process.terminate()
            process.wait()

    def test_plain_request_to_a_relay_path(self):
        self.assertEqual(self.get("/session")[0], 426)

    def test_unreachable_switch(self):
        port = free_port()
        process = self.start(port, session=self.dead_port)
        try:
            ws = WebSocket(port, "/session")
            self.assertEqual(ws.status, 502)
            ws.close()
        finally:
            process.terminate()
            process.wait()

    # ---- relaying ----

    def test_bytes_go_to_the_switch_and_come_back_unchanged(self):
        ws = WebSocket(self.port, "/session")
        self.addCleanup(ws.close)
        message = bytes(range(256)) + b"BEEF\x01\x00\x00\x10"
        ws.send(message)
        self.assertEqual(ws.binary(len(message)), message)

    def test_large_transfer_both_ways(self):
        ws = WebSocket(self.port, "/session")
        self.addCleanup(ws.close)
        payload = os.urandom(300000)
        received = bytearray()

        def reader():
            received.extend(ws.binary(len(payload)))

        thread = threading.Thread(target=reader)
        thread.start()
        for start in range(0, len(payload), 60000):
            ws.send(payload[start:start + 60000], mask=os.urandom(4))
        thread.join(30)
        self.assertEqual(bytes(received), payload)

    def test_fragmented_message_and_a_ping_in_the_middle(self):
        ws = WebSocket(self.port, "/session")
        self.addCleanup(ws.close)
        ws.send(b"first ", opcode=2, fin=False)
        ws.send(b"are you there", opcode=9)
        ws.send(b"second", opcode=0, fin=True)
        seen, pong = b"", None
        while len(seen) < 12 or pong is None:
            opcode, payload = ws.frame()
            if opcode == 10:
                pong = payload
            elif opcode == 2:
                seen += payload
        self.assertEqual((seen, pong), (b"first second", b"are you there"))

    def test_header_split_across_packets(self):
        ws = WebSocket(self.port, "/session")
        self.addCleanup(ws.close)
        payload = b"q" * 300
        frame = bytes([0x82, 0x80 | 126]) + struct.pack(">H", 300) + b"\x00\x00\x00\x00" + payload
        for byte in frame[:9]:
            ws.sock.sendall(bytes([byte]))
            time.sleep(0.01)
        ws.sock.sendall(frame[9:])
        self.assertEqual(ws.binary(300), payload)

    def test_video_stream_arrives_whole_then_the_socket_closes(self):
        ws = WebSocket(self.port, "/video")
        self.addCleanup(ws.close)
        self.assertEqual(ws.binary(307200), bytes(range(256)) * 1200)
        self.assertEqual(ws.frame()[0], 8)           # the switch hung up: a close frame follows

    def test_two_links_at_once_do_not_mix(self):
        a, b = WebSocket(self.port, "/session"), WebSocket(self.port, "/session")
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        a.send(b"A" * 5000)
        b.send(b"B" * 5000)
        self.assertEqual((a.binary(5000), b.binary(5000)), (b"A" * 5000, b"B" * 5000))

    def test_closing_the_browser_side_closes_the_switch_side(self):
        closed = threading.Event()

        def watch(conn):
            while conn.recv(4096):
                pass
            closed.set()

        backend = Backend(watch)
        port = free_port()
        process = self.start(port, session=backend.port)
        try:
            ws = WebSocket(port, "/session")
            ws.send(b"hello")
            ws.send(struct.pack(">H", 1000), opcode=8)
            self.assertEqual(ws.frame(), (8, struct.pack(">H", 1000)))
            self.assertTrue(closed.wait(5))
            ws.close()
        finally:
            process.terminate()
            process.wait()
            backend.close()

    # ---- the management port ----

    def test_management_is_relayed_like_the_others(self):
        ws = WebSocket(self.port, "/manage")
        self.addCleanup(ws.close)
        self.assertEqual(ws.status, 101)
        ws.send(b"\x01ASMP\x00\x01\x31\x00\x00\x00\x01\xff\x0d")
        self.assertEqual(ws.binary(14), b"\x01ASMP\x00\x01\x31\x00\x00\x00\x01\xff\x0d")

    def test_management_is_refused_when_the_switch_is_this_machine(self):
        for host in ("127.0.0.1", "localhost", "127.8.9.10"):
            port = free_port()
            process = self.start(port, host=host, management=False)
            try:
                ws = WebSocket(port, "/manage")
                self.assertEqual(ws.status, 403, host)
                ws.close()
                if host == "127.0.0.1":                         # where the stand-in servers listen
                    other = WebSocket(port, "/session")          # the session ports are not affected
                    self.assertEqual(other.status, 101, host)
                    other.close()
            finally:
                process.terminate()
                process.wait()

    # ---- frames the bridge must refuse ----

    def expect_close(self, code, **send):
        ws = WebSocket(self.port, "/session")
        self.addCleanup(ws.close)
        ws.send(**send)
        self.assertEqual(ws.frame(), (8, struct.pack(">H", code)))

    def test_unmasked_frame(self):
        self.expect_close(1002, payload=b"x", masked=False)

    def test_text_frame(self):
        self.expect_close(1003, payload=b"text", opcode=1)

    def test_oversized_control_frame(self):
        self.expect_close(1002, payload=b"p" * 126, opcode=9)

    def test_sixty_four_bit_length(self):
        ws = WebSocket(self.port, "/session")
        self.addCleanup(ws.close)
        ws.sock.sendall(bytes([0x82, 0x80 | 127]))
        self.assertEqual(ws.frame(), (8, struct.pack(">H", 1009)))

    # ---- the page's files ----

    def test_index(self):
        status, head, body = self.get("/")
        self.assertEqual((status, body), (200, b"<p>page</p>"))
        self.assertIn(b"Content-Type: text/html", head)

    def test_file_larger_than_the_buffers(self):
        status, head, body = self.get("/js/big.js?v=3")
        self.assertEqual((status, len(body)), (200, 200000))
        self.assertIn(b"Content-Type: text/javascript", head)
        self.assertIn(b"Content-Length: 200000", head)

    def test_nothing_outside_the_web_root(self):
        for path in ("/../secret.txt", "/js/../../secret.txt", "/%2e%2e/secret.txt", "//etc/passwd", "/js"):
            status, _, body = self.get(path)
            self.assertIn(status, (400, 404), path)
            self.assertNotIn(b"outside", body)
            self.assertNotIn(b"root:", body)

    def test_only_get(self):
        self.assertEqual(self.http(b"POST / HTTP/1.1\r\nHost: x\r\nContent-Length: 0\r\n\r\n")[0], 405)

    def test_oversized_request_header(self):
        # Refused: with a 431 if the reply got out before the close, else just closed.
        self.assertIn(self.http(b"GET / HTTP/1.1\r\nX: " + b"a" * 6000)[0], (431, 0))
        self.assertEqual(self.get("/")[0], 200)

    def test_more_browsers_than_slots(self):
        held = [WebSocket(self.port, "/session") for _ in range(16)]
        try:
            self.assertTrue(all(ws.status == 101 for ws in held))
            with socket.create_connection(("127.0.0.1", self.port), timeout=5) as extra:
                try:
                    extra.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
                    answer = extra.recv(100)
                except (ConnectionResetError, BrokenPipeError):
                    answer = b""
                self.assertEqual(answer, b"")                     # turned away, not left hanging
        finally:
            for ws in held:
                ws.close()
        time.sleep(0.3)
        self.assertEqual(self.get("/")[0], 200)                   # and the slots come back


if __name__ == "__main__":
    unittest.main()
