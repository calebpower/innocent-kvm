#!/usr/bin/env python3
"""A read-only client for the switch's management protocol (ASMP, TCP 3211).

It logs in the way an anonymous client on the network may, and reads: the
protocol version, the switch's identity and versions, its security mode, and
the table of server modules. It cannot change anything: there is no "set" in
this file. The protocol is described in notes/management-protocol.md.

    python3 tools/asmp.py <switch>
"""

import socket
import struct
import sys

PORT = 3211
ENTERPRISE = (1, 3, 6, 1, 4, 1, 10418, 7, 2)      # everything of the switch's own lives under here

LOGIN, LOGOUT, GET, GET_NEXT, KEEP_ALIVE, VERSION = 0x01, 0x02, 0x10, 0x11, 0x26, 0x31

INTEGER, TEXT, NULL, OBJECT, ADDRESS = 0x02, 0x04, 0x05, 0x06, 0x40
NUMERIC_TYPES = (INTEGER, 0x41, 0x42, 0x43)

STATUS = {
    0: "no error", 1: "packet too big", 2: "no such name", 3: "bad value", 4: "read only", 5: "general error",
    6: "no access for this login", 0x0100: "invalid request", 0x0103: "login refused", 0x0104: "too many connections",
    0x0105: "not logged in",
}

MODULE_TABLE = ENTERPRISE + (2, 2, 1)
MODULE_COLUMNS = {3: "type", 4: "port", 5: "eid", 9: "status", 11: "upgrade", 13: "boot", 14: "application", 17: "available"}
MODULE_TYPES = {1: "PS/2", 2: "Sun", 3: "USB", 7: "serial", 9: "USB2", 10: "PS2M", 12: "VMC"}
MODULE_STATUS = {1: "offline", 2: "online"}
UPGRADE_STATUS = {1: "ready", 2: "in progress", 3: "succeeded", 4: "failed"}
VERSIONS_TABLE = ENTERPRISE + (1, 26, 1)
SECURITY_MODES = {1: "trust all", 2: "secure"}


class AsmpError(RuntimeError):
    pass


# ---- messages (pure functions, tested without a switch) ----

def record(tag, value=b""):
    return struct.pack(">BH", tag, len(value)) + value


def message(sequence, kind, records=b""):
    return b"\x01ASMP" + struct.pack(">HBI", sequence, kind, len(records) + 1) + records + b"\xff\x0d"


def object_record(oid, value_type=NULL, value=b""):
    """One object in a get or get-next request."""
    body = struct.pack(">BH", OBJECT, 4 * len(oid)) + b"".join(struct.pack(">I", n) for n in oid)
    return record(1, body + struct.pack(">BH", value_type, len(value)) + value)


def login_message(sequence, name="", password=""):
    # Both records are always sent, even empty: the switch reads them without checking they are there.
    return message(sequence, LOGIN, record(1, name.encode()) + record(2, password.encode()))


def split_message(data):
    """(sequence, kind, [(tag, value), ...]) from one complete message."""
    if len(data) < 14 or data[:5] != b"\x01ASMP":
        raise AsmpError("not an ASMP message")
    sequence, kind, count = struct.unpack(">HBI", data[5:12])
    if len(data) != count + 13 or data[-2:] != b"\xff\x0d":
        raise AsmpError("ASMP message with a wrong length or ending")
    records, at, end = [], 12, len(data) - 2
    while at < end:
        if at + 3 > end:
            raise AsmpError("record header runs past the end of the message")
        tag, length = struct.unpack(">BH", data[at:at + 3])
        if at + 3 + length > end:
            raise AsmpError("record runs past the end of the message")
        records.append((tag, data[at + 3:at + 3 + length]))
        at += 3 + length
    return sequence, kind, records


def parse_object(value):
    """(oid, type, python value) from the value of a tag-3 record."""
    if len(value) < 3 or value[0] != OBJECT:
        raise AsmpError("object record does not start with an identifier")
    length = struct.unpack(">H", value[1:3])[0]
    if length % 4 or 3 + length + 3 > len(value):
        raise AsmpError("object identifier with a bad length")
    oid = struct.unpack(">%dI" % (length // 4), value[3:3 + length])
    value_type, size = struct.unpack(">BH", value[3 + length:6 + length])
    raw = value[6 + length:6 + length + size]
    if len(raw) != size:
        raise AsmpError("object value runs past the end of its record")
    if value_type in NUMERIC_TYPES and size == 4:
        return oid, value_type, struct.unpack(">i" if value_type == INTEGER else ">I", raw)[0]
    if value_type == TEXT:
        return oid, value_type, raw.decode("latin-1")
    if value_type == ADDRESS and size == 4:
        return oid, value_type, ".".join(str(b) for b in raw)
    if value_type == OBJECT and size % 4 == 0:
        return oid, value_type, struct.unpack(">%dI" % (size // 4), raw)
    return oid, value_type, raw


def status_of(records):
    if not records or records[0][0] != 1 or len(records[0][1]) != 2:
        raise AsmpError("reply without a status record")
    return struct.unpack(">H", records[0][1])[0]


def describe(status):
    return STATUS.get(status, "status 0x%04x" % status)


# ---- the connection ----

class Client:
    def __init__(self, host, timeout=8.0):
        self.sock = socket.create_connection((host, PORT), timeout)
        self.sequence = 0

    def _read(self, count):
        data = b""
        while len(data) < count:
            piece = self.sock.recv(count - len(data))
            if not piece:
                raise AsmpError("the switch closed the connection")
            data += piece
        return data

    def exchange(self, kind, records=b""):
        """Send one request and return its reply's records. Raises on a timeout."""
        self.sequence = self.sequence % 0xFFFF + 1
        self.sock.sendall(message(self.sequence, kind, records))
        try:
            head = self._read(12)
        except socket.timeout:
            raise AsmpError("no answer (the switch does not answer a read before login)")
        count = struct.unpack(">I", head[8:12])[0]
        if head[:5] != b"\x01ASMP" or count > 0x4000:
            raise AsmpError("unexpected reply header %s" % head.hex())
        sequence, reply_kind, records = split_message(head + self._read(count + 1))
        if reply_kind == 0xFF:
            raise AsmpError("the switch ended the session")
        if sequence != self.sequence or reply_kind != kind | 0x80:
            raise AsmpError("reply does not match the request")
        return records

    def protocol_version(self):
        records = self.exchange(VERSION)
        for tag, value in records[1:]:
            if tag == 2:
                return value.decode("latin-1")
        raise AsmpError("no version in the reply: %s" % describe(status_of(records)))

    def login(self, name="", password=""):
        status = status_of(self.exchange(LOGIN, login_message(0, name, password)[12:-2]))
        if status:
            raise AsmpError("login: " + describe(status))

    def _objects(self, kind, oids):
        records = self.exchange(kind, b"".join(object_record(oid) for oid in oids))
        return status_of(records), [parse_object(value) for tag, value in records if tag == 3]

    def get(self, *oids):
        """Values of the given objects; None for any the switch will not give."""
        status, objects = self._objects(GET, oids)
        if status:
            if len(oids) == 1:
                return [None]
            return [self.get(oid)[0] for oid in oids]            # find out which ones do exist
        return [value for _, _, value in objects]

    def get_next(self, oid):
        """(oid, value) of the object after `oid`, or (None, None) at the end."""
        status, objects = self._objects(GET_NEXT, [oid])
        if status or not objects:
            return None, None
        return objects[0][0], objects[0][2]

    def rows(self, table):
        """Row numbers of a table, by walking its first column."""
        column = table + (1,)
        found, at = [], column
        while len(found) < 400:
            oid, _ = self.get_next(at)
            if oid is None or oid[:len(column)] != column:
                break
            found.append(oid[-1])
            at = oid
        return found

    def logout(self):
        try:
            self.exchange(LOGOUT)
        except (AsmpError, OSError):
            pass
        self.sock.close()


def main(argv):
    if len(argv) != 2:
        sys.exit(__doc__.strip().splitlines()[-1].strip())
    client = Client(argv[1])
    try:
        try:
            print("protocol version:", client.protocol_version())
        except AsmpError as error:
            print("protocol version: not given before login (%s)" % error)
            client = Client(argv[1])
        client.login()
        print("logged in, anonymously")
        e = ENTERPRISE
        name, product, part, serial, eid, mode = client.get(
            (1, 3, 6, 1, 2, 1, 1, 5, 0), (1, 3, 6, 1, 2, 1, 1, 2, 0), e + (1, 4, 0), e + (1, 5, 0), e + (1, 6, 0), e + (1, 35, 0))
        print("name: %s\nproduct identifier: %s\npart number: %s\nserial number: %s\nEID: %s" % (
            name, ".".join(map(str, product)) if isinstance(product, tuple) else product, part, serial, eid))
        print("security mode: %s" % SECURITY_MODES.get(mode, mode))
        print("versions:")
        for row in client.rows(VERSIONS_TABLE):
            description, version = client.get(VERSIONS_TABLE + (2, row), VERSIONS_TABLE + (3, row))
            print("  %-22s %s" % (description, version))
        print("modules:")
        for row in client.rows(MODULE_TABLE):
            values = dict(zip(MODULE_COLUMNS.values(), client.get(*(MODULE_TABLE + (c, row) for c in MODULE_COLUMNS))))
            print("  port %-3s %-14s %-7s %-8s application %-12s boot %-12s switch has %-12s upgrade %s" % (
                values["port"], values["eid"], MODULE_TYPES.get(values["type"], values["type"]),
                MODULE_STATUS.get(values["status"], values["status"]), values["application"], values["boot"],
                values["available"], UPGRADE_STATUS.get(values["upgrade"], values["upgrade"])))
    finally:
        client.logout()


if __name__ == "__main__":
    try:
        main(sys.argv)
    except (AsmpError, OSError) as error:
        sys.exit("asmp: %s" % error)
