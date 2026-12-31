"""Tests for the message builders and parsers in tools/asmp.py. No switch involved."""

import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import asmp  # noqa: E402

MODE = asmp.ENTERPRISE + (1, 35, 0)


def reply(sequence, kind, *records):
    return asmp.message(sequence, kind | 0x80, b"".join(records))


def obj(oid, value_type, value):
    body = struct.pack(">BH", asmp.OBJECT, 4 * len(oid)) + b"".join(struct.pack(">I", n) for n in oid)
    return asmp.record(3, body + struct.pack(">BH", value_type, len(value)) + value)


class Building(unittest.TestCase):
    def test_version_query(self):
        self.assertEqual(asmp.message(1, asmp.VERSION), bytes.fromhex("01 41534d50 0001 31 00000001 ff 0d"))

    def test_login_always_carries_both_records(self):
        self.assertEqual(asmp.login_message(2), bytes.fromhex("01 41534d50 0002 01 00000007 010000 020000 ff 0d"))
        named = asmp.login_message(3, "Admin", "pw")
        self.assertEqual(named[12:-2], bytes.fromhex("01 0005") + b"Admin" + bytes.fromhex("02 0002") + b"pw")
        self.assertEqual(struct.unpack(">I", named[8:12])[0], len(named) - 13)

    def test_get_request_for_one_object(self):
        request = asmp.message(3, asmp.GET, asmp.object_record(MODE))
        self.assertEqual(request, bytes.fromhex(
            "01 41534d50 0003 10 0000003a 01 0036 06 0030"
            "00000001 00000003 00000006 00000001 00000004 00000001 000028b2 00000007 00000002 00000001 00000023 00000000"
            "05 0000 ff 0d"))

    def test_there_is_no_set(self):
        # This client is read-only on purpose. A set is message type 0x12.
        self.assertFalse(hasattr(asmp, "SET"))
        self.assertNotIn(0x12, (asmp.LOGIN, asmp.LOGOUT, asmp.GET, asmp.GET_NEXT, asmp.KEEP_ALIVE, asmp.VERSION))


class Parsing(unittest.TestCase):
    def test_round_trip(self):
        sequence, kind, records = asmp.split_message(asmp.login_message(7, "a", ""))
        self.assertEqual((sequence, kind, records), (7, asmp.LOGIN, [(1, b"a"), (2, b"")]))

    def test_version_reply(self):
        data = reply(1, asmp.VERSION, asmp.record(1, b"\x00\x00"), asmp.record(2, b"3.0"))
        _, kind, records = asmp.split_message(data)
        self.assertEqual((kind, asmp.status_of(records), records[1]), (0xB1, 0, (2, b"3.0")))

    def test_values_of_each_type(self):
        cases = [(asmp.INTEGER, struct.pack(">i", -2), -2), (asmp.TEXT, b"03.07.01.18", "03.07.01.18"),
                 (asmp.ADDRESS, bytes([192, 168, 1, 182]), "192.168.1.182"), (0x43, struct.pack(">I", 4000000000), 4000000000),
                 (asmp.OBJECT, struct.pack(">3I", 1, 3, 6), (1, 3, 6)), (0x99, b"\x01\x02", b"\x01\x02")]
        for value_type, raw, expected in cases:
            oid, got_type, value = asmp.parse_object(obj(MODE, value_type, raw)[3:])
            self.assertEqual((oid, got_type, value), (MODE, value_type, expected))

    def test_statuses_in_words(self):
        self.assertEqual(asmp.describe(0x0103), "login refused")
        self.assertEqual(asmp.describe(6), "no access for this login")
        self.assertEqual(asmp.describe(0x7777), "status 0x7777")

    def test_malformed_messages_are_rejected(self):
        good = reply(1, asmp.GET, asmp.record(1, b"\x00\x00"), obj(MODE, asmp.INTEGER, b"\x00\x00\x00\x01"))
        for bad in (good[:-1], b"\x02" + good[1:], good[:-2] + b"\xff\x00", good[:8] + b"\x00\x00\x00\x02" + good[12:],
                    asmp.message(1, 0x90, b"\x01\x00\x09\x00")):
            with self.assertRaises(asmp.AsmpError):
                asmp.split_message(bad)
        with self.assertRaises(asmp.AsmpError):
            asmp.status_of([(3, b"")])
        for bad in (b"\x05\x00\x00", b"\x06\x00\x05" + bytes(8), b"\x06\x00\x04" + bytes(4) + b"\x02\x00\x09\x00"):
            with self.assertRaises(asmp.AsmpError):
                asmp.parse_object(bad)


if __name__ == "__main__":
    unittest.main()
