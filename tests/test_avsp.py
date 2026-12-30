"""Tests for the packet builders in tools/avsp.py. Nothing here talks to a switch."""

import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import avsp  # noqa: E402


class Builders(unittest.TestCase):
    def test_command_is_sixteen_bytes_with_marker_type_and_length(self):
        packet = avsp.command(avsp.VIDEO_DISPLAY_AREA, struct.pack(">HH", 1024, 768))
        self.assertEqual(packet, b"BEEF" + bytes.fromhex("0302 0010 0400 0300 0000 0000"))

    def test_command_rejects_a_long_payload(self):
        with self.assertRaises(avsp.AvspError):
            avsp.command(avsp.HEARTBEAT, bytes(9))

    def test_login_layout(self):
        packet, nonce = avsp.login_packet("Admin", "secret", 15, cascade_channel=2, nonce=b"\x01\x02\x03\x04")
        self.assertEqual(len(packet), 216)
        self.assertEqual(packet[:8], b"BEEF" + bytes.fromhex("0100 00d8"))
        self.assertEqual((packet[8], packet[9:14]), (5, b"Admin"))
        self.assertEqual(packet[14:105], bytes(91))
        self.assertEqual((packet[105], packet[106:112]), (6, b"secret"))
        self.assertEqual(packet[112:210], bytes(98))
        self.assertEqual((packet[210], packet[211]), (15, 2))
        self.assertEqual(packet[212:216], nonce)

    def test_login_with_an_empty_password(self):
        packet, _ = avsp.login_packet("Admin", "", 1, nonce=bytes(4))
        self.assertEqual((packet[105], packet[106:210]), (0, bytes(104)))

    def test_login_makes_its_own_nonce(self):
        self.assertNotEqual(avsp.login_packet("a", "", 1)[1], avsp.login_packet("a", "", 1)[1])

    def test_login_limits(self):
        for user, password, port in (("u" * 97, "", 1), ("u", "p" * 97, 1), ("u", "", 256)):
            with self.assertRaises(avsp.AvspError):
                avsp.login_packet(user, password, port)

    def test_login_status(self):
        payload = bytes([0, 0, 0, 0x10]) + b"\x00\x00\x00\x2a" + b"\x05Admin" + bytes(91)
        self.assertEqual(avsp.parse_login_status(payload), (0, 0x10, b"\x00\x00\x00\x2a"))
        with self.assertRaises(avsp.AvspError):
            avsp.parse_login_status(b"\x00\x00")

    def test_video_bind_carries_both_nonces_and_no_marker(self):
        self.assertEqual(avsp.video_bind_packet(b"AAAA", b"BBBB"), bytes(4) + bytes.fromhex("0101 0010") + b"AAAABBBB")

    def test_video_confirm(self):
        self.assertEqual(avsp.video_confirm_packet(3), bytes(6) + bytes.fromhex("0010 03") + bytes(7))

    def test_key_packet_press_and_release(self):
        self.assertEqual(avsp.key_packet(0x20, True)[4:12], bytes.fromhex("0200 0010 0100 0020"))
        self.assertEqual(avsp.key_packet(0xE1, False)[8:12], bytes.fromhex("0101 00e1"))

    def test_mouse_packets(self):
        absolute = avsp.mouse_packet(avsp.MOUSE_ABSOLUTE, 1 | 4, 640, 480)
        self.assertEqual(absolute[4:], bytes.fromhex("0201 0010 00 05 0280 01e0 0000"))
        relative = avsp.mouse_packet(avsp.MOUSE_RELATIVE, 0, -3, 5, wheel=-1)
        self.assertEqual(relative[4:], bytes.fromhex("0209 0010 00 00 fffd 0005 ffff"))
        with self.assertRaises(avsp.AvspError):
            avsp.mouse_packet(avsp.KEYBOARD, 0, 0, 0)

    def test_split_header(self):
        self.assertEqual(avsp.split_header(b"BEEF" + bytes.fromhex("8300 0071")), (0x8300, 113))
        with self.assertRaises(avsp.AvspError):
            avsp.split_header(bytes(8))


class Keys(unittest.TestCase):
    def test_letters_digits_and_shift(self):
        self.assertEqual(avsp.key_for("a"), (0x04, False))
        self.assertEqual(avsp.key_for("Z"), (0x1D, True))
        self.assertEqual(avsp.key_for("1"), (0x1E, False))
        self.assertEqual(avsp.key_for("0"), (0x27, False))
        self.assertEqual(avsp.key_for("#"), (0x20, True))     # the key press tried on a real unit

    def test_symbols(self):
        expected = {"-": (0x2D, False), "_": (0x2D, True), "\\": (0x31, False), "|": (0x31, True),
                    ";": (0x33, False), ":": (0x33, True), "'": (0x34, False), '"': (0x34, True),
                    "`": (0x35, False), "~": (0x35, True), "/": (0x38, False), "?": (0x38, True)}
        for char, key in expected.items():
            self.assertEqual(avsp.key_for(char), key, char)

    def test_control_characters(self):
        self.assertEqual(avsp.key_for("\n"), (0x28, False))
        self.assertEqual(avsp.key_for(" "), (0x2C, False))

    def test_every_printable_ascii_character_has_a_key(self):
        for code in range(0x20, 0x7F):
            avsp.key_for(chr(code))

    def test_unknown_character(self):
        with self.assertRaises(avsp.AvspError):
            avsp.key_for("é")


if __name__ == "__main__":
    unittest.main()
