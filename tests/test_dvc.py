"""Tests for tools/dvc.py, on streams built here from the format's rules."""

import os
import struct
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from dvc import Dvc15, DvcError, START_OF_FRAME, END_OF_FRAME  # noqa: E402

NC, CL, CA = 0, 1, 2


def body(width, height, flags, commands):
    return b"\xde\xad\xbe\xef" + struct.pack(">HHB", height, width, flags) + bytes(3) + bytes(commands)


def px(value):
    return [0x80 | (value >> 8), value & 0xFF]


def run(op, count):
    """A run command, least significant five bits first; at least one byte."""
    out = [(op << 5) | (count & 0x1F)]
    count >>= 5
    while count:
        out.append((op << 5) | (count & 0x1F))
        count >>= 5
    return out


WHOLE = START_OF_FRAME | END_OF_FRAME


class Commands(unittest.TestCase):
    def test_make_pixel_fills_in_raster_order(self):
        d = Dvc15()
        self.assertTrue(d.packet(body(2, 2, WHOLE, px(0x7FFF) + px(0x0001) + px(0x7C00) + px(0x03E0))))
        self.assertEqual(d.pixels, [0x7FFF, 0x0001, 0x7C00, 0x03E0])
        self.assertEqual((d.width, d.height, d.frames), (2, 2, 1))

    def test_copy_left_repeats_the_previous_pixel_across_rows(self):
        d = Dvc15()
        d.packet(body(3, 2, WHOLE, px(0x1234) + run(CL, 5)))
        self.assertEqual(d.pixels, [0x1234] * 6)

    def test_copy_above_takes_the_pixel_one_row_up(self):
        d = Dvc15()
        d.packet(body(3, 2, WHOLE, px(1) + px(2) + px(3) + run(CA, 3)))
        self.assertEqual(d.pixels, [1, 2, 3, 1, 2, 3])

    def test_no_change_keeps_the_previous_frame(self):
        d = Dvc15()
        d.packet(body(2, 2, WHOLE, px(1) + px(2) + px(3) + px(4)))
        d.packet(body(2, 2, WHOLE, run(NC, 3) + px(9)))
        self.assertEqual(d.pixels, [1, 2, 3, 9])
        self.assertEqual(d.frames, 2)

    def test_run_length_has_no_offset(self):
        # A value of 1 means one pixel. (The 7-bit variant adds two; this one does not.)
        d = Dvc15()
        d.packet(body(4, 1, WHOLE, px(5) + run(CL, 1) + px(6) + px(7)))
        self.assertEqual(d.pixels, [5, 5, 6, 7])

    def test_long_run_uses_several_bytes_low_bits_first(self):
        self.assertEqual(run(CL, 1000), [0x20 | 8, 0x20 | 31])      # 1000 = 31*32 + 8
        d = Dvc15()
        d.packet(body(1001, 1, WHOLE, px(0x0ABC) + run(CL, 1000)))
        self.assertEqual(d.pixels, [0x0ABC] * 1001)
        self.assertEqual(d.cursor, 1001)

    def test_sixth_byte_of_the_same_kind_starts_a_new_run(self):
        five = [(NC << 5) | 1, NC << 5, NC << 5, NC << 5, NC << 5]   # value 1 in five bytes
        d = Dvc15()
        d.packet(body(4, 1, WHOLE, px(1) + px(2) + px(3) + px(4)))
        d.packet(body(4, 1, WHOLE, five + [(NC << 5) | 2] + px(8)))
        self.assertEqual(d.pixels, [1, 2, 3, 8])

    def test_a_different_kind_ends_the_run(self):
        d = Dvc15()
        d.packet(body(3, 2, WHOLE, px(1) + run(CL, 2) + run(CA, 3)))
        self.assertEqual(d.pixels, [1, 1, 1, 1, 1, 1])


class AcrossPackets(unittest.TestCase):
    def test_pixel_split_between_packets(self):
        d = Dvc15()
        first, second = px(0x5A5A)
        self.assertFalse(d.packet(body(2, 1, START_OF_FRAME, px(1) + [first])))
        self.assertTrue(d.packet(body(2, 1, END_OF_FRAME, [second])))
        self.assertEqual(d.pixels, [1, 0x5A5A])

    def test_run_continues_into_the_next_packet(self):
        low, high = run(CL, 40)                                     # two bytes
        d = Dvc15()
        d.packet(body(41, 1, START_OF_FRAME, px(7) + [low]))
        self.assertEqual(d.cursor, 1)                               # not executed yet
        d.packet(body(41, 1, END_OF_FRAME, [high]))
        self.assertEqual(d.pixels, [7] * 41)

    def test_pending_run_is_executed_at_end_of_frame(self):
        d = Dvc15()
        d.packet(body(3, 1, WHOLE, px(4) + run(CL, 2)))
        self.assertEqual(d.pixels, [4, 4, 4])

    def test_start_of_frame_discards_parser_state(self):
        d = Dvc15()
        d.packet(body(2, 1, START_OF_FRAME, px(1) + [px(2)[0]]))    # half a pixel, never finished
        d.packet(body(2, 1, WHOLE, px(3) + px(4)))
        self.assertEqual(d.pixels, [3, 4])

    def test_packets_before_the_first_start_of_frame_are_ignored(self):
        d = Dvc15()
        self.assertFalse(d.packet(body(2, 1, END_OF_FRAME, px(1) + px(2))))
        self.assertEqual((d.pixels, d.frames), ([], 0))

    def test_new_size_reallocates(self):
        d = Dvc15()
        d.packet(body(2, 1, WHOLE, px(1) + px(2)))
        d.packet(body(1, 3, WHOLE, px(5) + run(CL, 2)))
        self.assertEqual((d.width, d.height, d.pixels), (1, 3, [5, 5, 5]))


class Robustness(unittest.TestCase):
    def test_overrun_does_not_write_outside_the_frame(self):
        d = Dvc15()
        d.packet(body(2, 1, WHOLE, px(1) + run(CL, 500) + px(9)))
        self.assertEqual(d.pixels, [1, 1])

    def test_short_packet_is_rejected(self):
        with self.assertRaises(DvcError):
            Dvc15().packet(b"\x00" * 5)

    def test_absurd_size_is_rejected(self):
        with self.assertRaises(DvcError):
            Dvc15().packet(body(60000, 60000, WHOLE, []))

    def test_make_series_is_rejected_in_15_bit(self):
        with self.assertRaises(DvcError):
            Dvc15().packet(body(4, 1, WHOLE, px(1) + [0x61]))


class Output(unittest.TestCase):
    def test_rgb_scales_five_bits_to_eight(self):
        d = Dvc15()
        d.packet(body(3, 1, WHOLE, px(0x7FFF) + px(0x0000) + px(0x7C00)))
        self.assertEqual(d.rgb(), bytes([255, 255, 255, 0, 0, 0, 255, 0, 0]))

    def test_png_round_trip(self):
        d = Dvc15()
        d.packet(body(2, 2, WHOLE, px(0x7FFF) + px(0x001F) + px(0x03E0) + px(0x7C00)))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "f.png")
            d.write_png(path)
            with open(path, "rb") as f:
                data = f.read()
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack(">II", data[16:24]), (2, 2))
        idat = data.index(b"IDAT")
        size = struct.unpack(">I", data[idat - 4:idat])[0]
        raw = zlib.decompress(data[idat + 4:idat + 4 + size])
        self.assertEqual(raw, b"\x00" + bytes([255, 255, 255, 0, 0, 255]) + b"\x00" + bytes([0, 255, 0, 255, 0, 0]))

    def test_png_needs_a_frame(self):
        with self.assertRaises(DvcError):
            Dvc15().write_png("unused.png")


class SharedVectors(unittest.TestCase):
    """The streams in tests/data/dvc-vectors.json, which the JavaScript decoder is tested against too."""

    def test_every_frame_of_every_stream(self):
        import json
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "dvc-vectors.json")
        with open(path) as f:
            streams = json.load(f)["streams"]
        checked = 0
        for stream in streams:
            d, done = Dvc15(), 0
            for frame in stream["frames"]:
                for packet in stream["packets"][done:frame["after_packets"]]:
                    finished = d.packet(bytes.fromhex(packet))
                done = frame["after_packets"]
                self.assertTrue(finished)
                self.assertEqual((d.width, d.height), (stream["width"], stream["height"]))
                self.assertEqual(d.pixels, frame["pixels"])
                self.assertEqual(d.cursor, stream["width"] * stream["height"])
                checked += 1
        self.assertEqual(checked, 15)


if __name__ == "__main__":
    unittest.main()
