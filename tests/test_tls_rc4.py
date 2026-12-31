"""Tests for tools/tls_rc4.py: its cipher and key derivation against published
values, and a whole handshake against a small server written here."""

import hashlib
import hmac
import os
import socket
import struct
import sys
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import tls_rc4  # noqa: E402

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    from cryptography.x509.oid import NameOID
    import datetime
    HAVE_CRYPTOGRAPHY = True
except ImportError:
    HAVE_CRYPTOGRAPHY = False


class Primitives(unittest.TestCase):
    def test_rc4_keystream(self):
        # RFC 6229, 40-bit key 0x0102030405, first 16 bytes
        self.assertEqual(tls_rc4.Rc4(bytes.fromhex("0102030405")).process(bytes(16)).hex(), "b2396305f03dc027ccc3524a0a1118a8")

    def test_rc4_is_its_own_inverse_and_keeps_its_place(self):
        key, text = b"sixteen byte key", os.urandom(1000)
        a, b = tls_rc4.Rc4(key), tls_rc4.Rc4(key)
        self.assertEqual(b.process(a.process(text[:300])) + b.process(a.process(text[300:])), text)

    def test_prf(self):
        # The widely circulated TLS 1.0 test vector: 48 bytes of AB, "PRF Testvector", 64 bytes of CD.
        out = tls_rc4.prf(b"\xab" * 48, b"PRF Testvector", b"\xcd" * 64, 104)
        self.assertEqual(out[:16].hex(), "d3d4d1e349b5d515044666d51de32bab")
        self.assertEqual(out[-8:].hex(), "1afbc655a8c9a013")


def serve_once(listener, key, certificate, ask_for_certificate, log):
    """The server half of the same handshake, written separately for the test."""
    conn, _ = listener.accept()
    transcript, buffer = [b""], [b""]
    read_state = write_state = None

    def read_exactly(n):
        data = b""
        while len(data) < n:
            piece = conn.recv(n - len(data))
            if not piece:
                raise EOFError
            data += piece
        return data

    def mac(state, kind, data):
        return hmac.new(state[1], struct.pack(">QB", state[2], kind) + b"\x03\x01" + struct.pack(">H", len(data)) + data, hashlib.md5).digest()

    def read_record():
        kind, _, _, length = struct.unpack(">BBBH", read_exactly(5))
        body = read_exactly(length)
        if read_state:
            body = read_state[0].process(body)
            body, tag = body[:-16], body[-16:]
            assert tag == mac(read_state, kind, body), "bad MAC from the client"
            read_state[2] += 1
        return kind, body

    def send_record(kind, data):
        if write_state:
            data = write_state[0].process(data + mac(write_state, kind, data))
            write_state[2] += 1
        conn.sendall(struct.pack(">B", kind) + b"\x03\x01" + struct.pack(">H", len(data)) + data)

    def handshake_in():
        while len(buffer[0]) < 4 or len(buffer[0]) < 4 + int.from_bytes(buffer[0][1:4], "big"):
            kind, body = read_record()
            assert kind == 22
            buffer[0] += body
        length = int.from_bytes(buffer[0][1:4], "big")
        message, buffer[0] = buffer[0][:4 + length], buffer[0][4 + length:]
        transcript[0] += message
        return message[0], message[4:]

    def handshake_out(*messages):
        data = b""
        for kind, body in messages:
            message = struct.pack(">B", kind) + struct.pack(">I", len(body))[1:] + body
            transcript[0] += message
            data += message
        send_record(22, data)                      # several messages in one record, as old servers do

    try:
        kind, hello = handshake_in()
        client_random = hello[2:34]
        server_random = os.urandom(32)
        der = certificate.public_bytes(serialization.Encoding.DER)
        chain = struct.pack(">I", len(der))[1:] + der
        messages = [(2, b"\x03\x01" + server_random + b"\x00" + b"\x00\x04" + b"\x00"), (11, struct.pack(">I", len(chain))[1:] + chain)]
        if ask_for_certificate:
            messages.append((13, b"\x01\x01\x00\x00"))
        messages.append((14, b""))
        handshake_out(*messages)
        kind, body = handshake_in()
        if ask_for_certificate:
            log["client_certificate"] = body
            kind, body = handshake_in()
        premaster = key.decrypt(body[2:], padding.PKCS1v15())
        master = tls_rc4.prf(premaster, b"master secret", client_random + server_random, 48)
        block = tls_rc4.prf(master, b"key expansion", server_random + client_random, 64)
        assert read_record() == (20, b"\x01")
        read_state = [tls_rc4.Rc4(block[32:48]), block[0:16], 0]
        expected = tls_rc4.prf(master, b"client finished", hashlib.md5(transcript[0]).digest() + hashlib.sha1(transcript[0]).digest(), 12)
        kind, body = handshake_in()
        log["client_finished_ok"] = (kind, body) == (20, expected)
        send_record(20, b"\x01")
        write_state = [tls_rc4.Rc4(block[48:64]), block[16:32], 0]
        handshake_out((20, tls_rc4.prf(master, b"server finished", hashlib.md5(transcript[0]).digest() + hashlib.sha1(transcript[0]).digest(), 12)))
        kind, body = read_record()
        log["received"] = body
        send_record(23, b"reply to: " + body[:5])
        for _ in range(5):                         # more than one read's worth, in several records
            send_record(23, bytes(range(256)) * 16)
    except Exception as error:                     # reported through the log, checked by the test
        log["error"] = repr(error)
    finally:
        conn.close()


@unittest.skipUnless(HAVE_CRYPTOGRAPHY, "needs the cryptography package")
class Handshake(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=1024)
        name = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "test")])
        now = datetime.datetime(2020, 1, 1)
        cls.certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(cls.key.public_key())
                           .serial_number(7).not_valid_before(now).not_valid_after(now + datetime.timedelta(days=1))
                           .sign(cls.key, hashes.SHA256()))

    def run_against_server(self, ask_for_certificate):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.addCleanup(listener.close)
        log = {}
        thread = threading.Thread(target=serve_once, args=(listener, self.key, self.certificate, ask_for_certificate, log))
        thread.start()
        sock = socket.create_connection(listener.getsockname(), timeout=10)
        self.addCleanup(sock.close)
        tls = tls_rc4.Tls(sock)
        tls.handshake()
        tls.sendall(b"hello, switch")
        first = tls.recv(100)
        rest = b""
        while len(rest) < 256 * 80:
            rest += tls.recv(4096)
        thread.join(10)
        self.assertNotIn("error", log, log.get("error"))
        self.assertTrue(log["client_finished_ok"])
        self.assertEqual(log["received"], b"hello, switch")
        self.assertEqual((first, rest), (b"reply to: hello", bytes(range(256)) * 80))
        return tls, log

    def test_plain_handshake_and_data_both_ways(self):
        tls, _ = self.run_against_server(False)
        self.assertFalse(tls.asked_for_certificate)

    def test_server_asking_for_a_certificate_gets_an_empty_list(self):
        tls, log = self.run_against_server(True)
        self.assertTrue(tls.asked_for_certificate)
        self.assertEqual(log["client_certificate"], b"\x00\x00\x00")

    def test_a_tampered_record_is_refused(self):
        tls = tls_rc4.Tls(socket.socket())
        tls._read = [tls_rc4.Rc4(b"k" * 16), b"m" * 16, 0]
        sealed = tls_rc4.Rc4(b"k" * 16).process(b"data" + b"\x00" * 16)          # wrong MAC
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        tls.sock.close()
        tls.sock = a
        b.sendall(b"\x17\x03\x01" + struct.pack(">H", len(sealed)) + sealed)
        with self.assertRaises(tls_rc4.TlsError):
            tls.recv(10)

    def test_a_clear_reply_where_tls_was_expected(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        b.sendall(b"\x01ASMP\x00\x01\xb0\x00\x00\x00\x06")
        with self.assertRaises(tls_rc4.TlsError):
            tls_rc4.Tls(a)._read_record()


if __name__ == "__main__":
    unittest.main()
