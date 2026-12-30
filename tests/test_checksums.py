"""Tests for tools/verify_checksums.py.

The files they check are built here. One extra test runs against the real
firmware when a copy is present (it is never in the repository).
"""

import contextlib
import io
import os
import struct
import sys
import tempfile
import unittest
import zlib

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "tools"))
import verify_checksums as vc  # noqa: E402

REAL_FL = os.path.join(ROOT, "firmware", "dsr_x020_3.7.1.23.fl")
REAL_SUBSYS = os.path.join(ROOT, "unpacked", "rootfs", "subsys.bin")


def arc_bitwise(data, crc=0):
    """CRC-16/ARC one bit at a time, written separately from the tool's table version."""
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def nibble_bitwise(data, crc=0x55AA):
    """The older module checksum, with the table entries worked out bit by bit."""
    def entry(index):
        value = index
        for _ in range(4):
            value = (value >> 1) ^ 0xA001 if value & 1 else value >> 1
        return value
    for byte in data:
        for nibble in (byte & 0x0F, byte >> 4):
            crc = (crc >> 4) ^ entry((crc + 5) & 0x0F) ^ entry(nibble)
    return crc


def quiet(function, *args):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        result = function(*args)
    return bool(result), out.getvalue()


class Algorithms(unittest.TestCase):
    SAMPLE = bytes(range(256)) * 3 + b"innocent-kvm"

    def test_sum32(self):
        self.assertEqual(vc.sum32(b"\x01\x02\xff"), 0x102)
        self.assertEqual(vc.sum32(b"\xff" * 0x2000000), 0xFE000000)      # wraps at 32 bits

    def test_crc32_is_the_common_one(self):
        self.assertEqual(vc.crc32(b"123456789"), 0xCBF43926)

    def test_crc16_arc_check_value(self):
        self.assertEqual(vc.crc16_arc(b"123456789"), 0xBB3D)
        self.assertEqual(vc.crc16_arc(self.SAMPLE), arc_bitwise(self.SAMPLE))

    def test_nibble_checksum_matches_a_bitwise_reference(self):
        for data in (b"", b"\x00", b"\xff", b"123456789", self.SAMPLE):
            self.assertEqual(vc.crc16_avocent_nibble(data), nibble_bitwise(data), data[:12])

    def test_nibble_checksum_is_seeded_and_is_not_plain_arc(self):
        self.assertEqual(vc.crc16_avocent_nibble(b""), 0x55AA)
        self.assertNotEqual(vc.crc16_avocent_nibble(b"123456789"), vc.crc16_arc(b"123456789", 0x55AA))


def make_fl(kernel=b"kernel-bytes" * 40, rootfs=b"rootfs" * 300, monitor=b"monitor" * 90,
            checksum=vc.sum32, option_records=b""):
    wrapper = bytearray(0x40)
    wrapper[0:4] = b"\xfe\xed\xbe\xef"
    struct.pack_into(">III", wrapper, 8, 0x40, len(kernel), vc.sum32(kernel))
    parts = [bytes(wrapper) + kernel, rootfs, monitor]
    out = bytearray(0xA0)
    out[0x40:0x44] = b"\xbe\xef\x11\x11"
    offset = 0xA0
    for index, part in enumerate(parts):
        struct.pack_into(">III", out, 0x4C + 12 * index, offset, len(part), checksum(part))
        offset += len(part)
    body = b"".join(parts) + b"000-000\x00"
    struct.pack_into(">II", out, 0x98, 0xA0 + len(body), len(option_records))
    return bytes(out) + body + option_records


def image(content, algorithm, flags, kind=0x3C8E, target=1, version=(1, 2, 3, 4)):
    covered = struct.pack(">HHH", flags, kind, target) + bytes(version) + content
    return struct.pack(">IH", len(covered), algorithm(covered)) + covered


def make_subsys(images):
    table = struct.pack(">I", len(images))
    offset = 0x14 + 4 * len(images)
    for item in images:
        table += struct.pack(">I", offset)
        offset += len(item)
    covered = bytes(10) + table + b"".join(images)        # bytes 6..0x10, then the table at 0x10
    return struct.pack(">IH", len(covered), vc.crc16_avocent_nibble(covered)) + covered


class Files(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def write(self, name, data):
        path = os.path.join(self.dir.name, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_good_firmware_file(self):
        ok, text = quiet(vc.verify_fl, self.write("a.fl", make_fl()))
        self.assertTrue(ok, text)
        self.assertEqual(text.count("OK"), 4)                 # three parts and the wrapper's own sum

    def test_one_changed_byte_in_each_part_is_caught(self):
        good = make_fl()
        for index in range(3):
            offset, size = struct.unpack(">II", good[0x4C + 12 * index:0x54 + 12 * index])
            bad = bytearray(good)
            bad[offset + size - 1] ^= 0x01
            ok, text = quiet(vc.verify_fl, self.write("b.fl", bytes(bad)))
            self.assertFalse(ok, index)
            self.assertIn("MISMATCH", text)

    def test_missing_magic(self):
        bad = bytearray(make_fl())
        bad[0x40] = 0
        self.assertFalse(quiet(vc.verify_fl, self.write("c.fl", bytes(bad)))[0])

    def test_option_record_selects_crc32(self):
        record = struct.pack(">HHH", 3, 2, 1)
        data = make_fl(checksum=lambda part: zlib.crc32(part) & 0xFFFFFFFF, option_records=record)
        ok, text = quiet(vc.verify_fl, self.write("d.fl", data))
        self.assertTrue(ok, text)
        self.assertIn("crc32", text)
        # The same file read as byte sums would not verify.
        self.assertFalse(quiet(vc.verify_fl, self.write("e.fl", data[:-len(record)]))[0])

    def test_option_record_selects_crc16(self):
        data = make_fl(checksum=vc.crc16_arc, option_records=struct.pack(">HHH", 3, 2, 2))
        self.assertTrue(quiet(vc.verify_fl, self.write("f.fl", data))[0])

    def test_unknown_checksum_type_is_refused(self):
        data = make_fl(option_records=struct.pack(">HHH", 3, 2, 9))
        self.assertFalse(quiet(vc.verify_fl, self.write("g.fl", data))[0])

    def test_good_module_container_with_both_algorithms(self):
        data = make_subsys([image(b"old style" * 20, vc.crc16_avocent_nibble, 0x0000),
                            image(b"new style" * 20, vc.crc16_arc, 0x0200, kind=0x3CAE, target=0x1B)])
        ok, text = quiet(vc.verify_subsys, self.write("s.bin", data))
        self.assertTrue(ok, text)
        self.assertEqual((text.count("avocent-nibble"), text.count("crc16-arc")), (2, 1))

    def test_changed_image_is_caught_in_the_image_and_the_container(self):
        data = bytearray(make_subsys([image(b"x" * 50, vc.crc16_avocent_nibble, 0),
                                      image(b"y" * 50, vc.crc16_arc, 0x0200)]))
        data[-1] ^= 0x80
        ok, text = quiet(vc.verify_subsys, self.write("t.bin", bytes(data)))
        self.assertFalse(ok)
        self.assertEqual(text.count("MISMATCH"), 2)

    def test_changed_version_is_covered(self):
        one = image(b"z" * 30, vc.crc16_avocent_nibble, 0)
        data = bytearray(make_subsys([one]))
        data[0x18 + 12] ^= 0x01                              # first version byte of the image
        self.assertFalse(quiet(vc.verify_subsys, self.write("u.bin", bytes(data)))[0])

    def test_truncated_container(self):
        data = make_subsys([image(b"q" * 30, vc.crc16_arc, 0x0200)])
        self.assertFalse(quiet(vc.verify_subsys, self.write("v.bin", data[:-5]))[0])


@unittest.skipUnless(os.path.exists(REAL_FL) and os.path.exists(REAL_SUBSYS),
                     "needs your own copy of firmware 3.7.1.23, unpacked")
class RealFirmware(unittest.TestCase):
    def test_every_checksum_in_the_real_files(self):
        ok, text = quiet(vc.verify_fl, REAL_FL)
        self.assertTrue(ok, text)
        ok, text = quiet(vc.verify_subsys, REAL_SUBSYS)
        self.assertTrue(ok, text)
        self.assertEqual(text.count("OK"), 16)               # the container and fifteen images


if __name__ == "__main__":
    unittest.main()
