"""A very small TLS 1.0 client for one cipher suite: RSA key exchange with
RC4 and MD5 (TLS_RSA_WITH_RC4_128_MD5).

The switch's management port offers nothing else, and current TLS libraries
have dropped RC4 altogether, so there is no setting that makes them talk to
it. This is enough of TLS 1.0 to do so, and no more.

It is for talking to a 2005 device on a bench. RC4 and MD5 are both broken,
the server's certificate is not checked (the switch's is self-signed and long
expired), and nothing here is hardened. Do not use it for anything else.

Needs the "cryptography" package, only to read the server's RSA key out of
its certificate and to do the RSA encryption.
"""

import hashlib
import hmac
import os
import struct

HANDSHAKE, CHANGE_CIPHER_SPEC, ALERT, APPLICATION_DATA = 22, 20, 21, 23
VERSION = b"\x03\x01"
SUITE = b"\x00\x04"                       # TLS_RSA_WITH_RC4_128_MD5


class TlsError(RuntimeError):
    pass


class Rc4:
    def __init__(self, key):
        s, j = list(range(256)), 0
        for i in range(256):
            j = (j + s[i] + key[i % len(key)]) & 0xFF
            s[i], s[j] = s[j], s[i]
        self.s, self.i, self.j = s, 0, 0

    def process(self, data):
        s, i, j, out = self.s, self.i, self.j, bytearray(len(data))
        for n, byte in enumerate(data):
            i = (i + 1) & 0xFF
            j = (j + s[i]) & 0xFF
            s[i], s[j] = s[j], s[i]
            out[n] = byte ^ s[(s[i] + s[j]) & 0xFF]
        self.i, self.j = i, j
        return bytes(out)


def _expand(digest, secret, seed, length):
    out, a = b"", seed
    while len(out) < length:
        a = hmac.new(secret, a, digest).digest()
        out += hmac.new(secret, a + seed, digest).digest()
    return out[:length]


def prf(secret, label, seed, length):
    """The TLS 1.0 pseudo-random function: MD5 on one half of the secret, SHA-1 on the other."""
    half = (len(secret) + 1) // 2
    md5 = _expand(hashlib.md5, secret[:half], label + seed, length)
    sha = _expand(hashlib.sha1, secret[len(secret) - half:], label + seed, length)
    return bytes(a ^ b for a, b in zip(md5, sha))


class Tls:
    """Wraps a connected socket. After handshake(), send() and recv() carry application data."""

    def __init__(self, sock):
        self.sock = sock
        self._transcript = b""
        self._write = self._read = None            # (Rc4, mac key, sequence) once keys are in use
        self._plain = b""
        self._handshake_buffer = b""
        self.asked_for_certificate = False
        self.server_certificate = None

    # ---- records ----

    def _read_exactly(self, count):
        data = b""
        while len(data) < count:
            piece = self.sock.recv(count - len(data))
            if not piece:
                raise TlsError("connection closed during TLS")
            data += piece
        return data

    def _mac(self, state, kind, data):
        return hmac.new(state[1], struct.pack(">QB", state[2], kind) + VERSION + struct.pack(">H", len(data)) + data, hashlib.md5).digest()

    def _send_record(self, kind, data):
        if self._write:
            body = self._write[0].process(data + self._mac(self._write, kind, data))
            self._write[2] += 1
        else:
            body = data
        self.sock.sendall(struct.pack(">B", kind) + VERSION + struct.pack(">H", len(body)) + body)

    def _read_record(self):
        kind, major, minor, length = struct.unpack(">BBBH", self._read_exactly(5))
        if major != 3 or length > 18432:
            raise TlsError("not a TLS record (the switch may have answered in clear)")
        body = self._read_exactly(length)
        if self._read:
            body = self._read[0].process(body)
            if len(body) < 16:
                raise TlsError("TLS record too short")
            body, mac = body[:-16], body[-16:]
            if not hmac.compare_digest(mac, self._mac(self._read, kind, body)):
                raise TlsError("TLS record failed its integrity check")
            self._read[2] += 1
        if kind == ALERT:
            if len(body) == 2 and body[1] == 0:
                raise TlsError("the switch closed the TLS session")
            raise TlsError("TLS alert %s from the switch" % body.hex())
        return kind, body

    # ---- handshake ----

    def _send_handshake(self, kind, body):
        message = struct.pack(">B", kind) + struct.pack(">I", len(body))[1:] + body
        self._transcript += message
        self._send_record(HANDSHAKE, message)

    def _next_handshake(self):
        while len(self._handshake_buffer) < 4 or len(self._handshake_buffer) < 4 + int.from_bytes(self._handshake_buffer[1:4], "big"):
            kind, body = self._read_record()
            if kind != HANDSHAKE:
                raise TlsError("expected a handshake message, got record type %d" % kind)
            self._handshake_buffer += body
        length = int.from_bytes(self._handshake_buffer[1:4], "big")
        message, self._handshake_buffer = self._handshake_buffer[:4 + length], self._handshake_buffer[4 + length:]
        self._transcript += message
        return message[0], message[4:]

    def handshake(self):
        from cryptography import x509
        from cryptography.hazmat.primitives.asymmetric import padding

        client_random = os.urandom(32)
        self._send_handshake(1, VERSION + client_random + b"\x00" + b"\x00\x02" + SUITE + b"\x01\x00")
        server_random = None
        while True:
            kind, body = self._next_handshake()
            if kind == 2:                                    # ServerHello
                if body[:2] != VERSION:
                    raise TlsError("the switch chose protocol version %s" % body[:2].hex())
                server_random = body[2:34]
                session_length = body[34]
                if body[35 + session_length:37 + session_length] != SUITE:
                    raise TlsError("the switch chose another cipher suite")
            elif kind == 11:                                 # Certificate
                first = int.from_bytes(body[3:6], "big")
                self.server_certificate = body[6:6 + first]
            elif kind == 13:                                 # CertificateRequest
                self.asked_for_certificate = True
            elif kind == 14:                                 # ServerHelloDone
                break
            else:
                raise TlsError("unexpected handshake message %d" % kind)
        if server_random is None or self.server_certificate is None:
            raise TlsError("handshake without a server hello or certificate")

        if self.asked_for_certificate:
            self._send_handshake(11, b"\x00\x00\x00")        # we have none: an empty list
        premaster = VERSION + os.urandom(46)
        import warnings
        with warnings.catch_warnings():
            # The switch's certificate has a serial number of zero, which the library complains about.
            warnings.simplefilter("ignore")
            key = x509.load_der_x509_certificate(self.server_certificate).public_key()
        encrypted = key.encrypt(premaster, padding.PKCS1v15())
        self._send_handshake(16, struct.pack(">H", len(encrypted)) + encrypted)

        master = prf(premaster, b"master secret", client_random + server_random, 48)
        block = prf(master, b"key expansion", server_random + client_random, 64)
        client_mac, server_mac, client_key, server_key = block[0:16], block[16:32], block[32:48], block[48:64]

        self._send_record(CHANGE_CIPHER_SPEC, b"\x01")
        self._write = [Rc4(client_key), client_mac, 0]
        digest = hashlib.md5(self._transcript).digest() + hashlib.sha1(self._transcript).digest()
        self._send_handshake(20, prf(master, b"client finished", digest, 12))

        kind, body = self._read_record()
        if kind != CHANGE_CIPHER_SPEC:
            raise TlsError("expected the switch to change cipher, got record type %d" % kind)
        self._read = [Rc4(server_key), server_mac, 0]
        expected = prf(master, b"server finished", hashlib.md5(self._transcript).digest() + hashlib.sha1(self._transcript).digest(), 12)
        kind, body = self._next_handshake()
        if kind != 20 or not hmac.compare_digest(body, expected):
            raise TlsError("the switch's handshake check did not match")

    # ---- application data, with the two methods the ASMP client needs ----

    def sendall(self, data):
        for at in range(0, len(data), 16000):
            self._send_record(APPLICATION_DATA, data[at:at + 16000])

    def recv(self, count):
        while not self._plain:
            kind, body = self._read_record()
            if kind == APPLICATION_DATA:
                self._plain += body
        data, self._plain = self._plain[:count], self._plain[count:]
        return data

    def close(self):
        try:
            self._send_record(ALERT, b"\x01\x00")
        except OSError:
            pass
        self.sock.close()
