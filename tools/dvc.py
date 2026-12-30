"""Decoder for the switch's "DVC" video encoding, 15-bit variant.

The switch digitizes a server's analog video and sends it as a stream of
commands, each of which fills the next pixels of a frame in raster order.
A frame usually spans many packets, and "no change" commands leave pixels as
they were in the previous frame, so the framebuffer has to be kept between
frames. See notes/viewer-protocol.md for the format.

Only the 15-bit variant (packet kind 0x81) is implemented. The 7-bit variant
(0x82) adds a fifth command and a palette; it has not been seen from a unit
that was asked for 15-bit color.
"""

import struct
import zlib

NO_CHANGE, COPY_LEFT, COPY_ABOVE, MAKE_SERIES = 0, 1, 2, 3

START_OF_FRAME = 0x01
END_OF_FRAME = 0x02

# Offsets within the packet body, that is, after the 8-byte packet header.
_GEOMETRY = 4      # u16 height, u16 width, u8 flags
_COMMANDS = 12     # first command byte


class DvcError(ValueError):
    pass


class Dvc15:
    """Keeps a framebuffer of 15-bit pixels (0rrrrrgggggbbbbb) and applies packets to it."""

    def __init__(self):
        self.width = 0
        self.height = 0
        self.pixels = []
        self.cursor = 0
        self.frames = 0
        self._run_op = None      # a run command whose length may still grow
        self._run_value = 0
        self._run_bytes = 0
        self._half_pixel = None  # first byte of a pixel split across packets

    def _reset_parser(self):
        self._run_op = None
        self._run_value = 0
        self._run_bytes = 0
        self._half_pixel = None

    def packet(self, body):
        """Apply one video packet (the bytes after its 8-byte header).

        Returns True when the packet completed a frame.
        """
        if len(body) < _COMMANDS:
            raise DvcError("video packet too short: %d bytes" % len(body))
        height, width, flags = struct.unpack_from(">HHB", body, _GEOMETRY)
        if flags & START_OF_FRAME:
            if (width, height) != (self.width, self.height):
                if not (0 < width <= 4096 and 0 < height <= 4096):
                    raise DvcError("implausible frame size %dx%d" % (width, height))
                self.width, self.height = width, height
                self.pixels = [0] * (width * height)
            self.cursor = 0
            self._reset_parser()
        elif not self.pixels:
            return False     # joined mid-frame: wait for the next start of frame

        data = body[_COMMANDS:]
        i, n = 0, len(data)
        while i < n:
            byte = data[i]
            if self._half_pixel is not None:
                self._pixel((self._half_pixel << 8) | byte)
                self._half_pixel = None
                i += 1
            elif byte & 0x80:                       # make pixel: 1rrrrrgg gggbbbbb
                self._finish_run()
                if i + 1 < n:
                    self._pixel(((byte & 0x7F) << 8) | data[i + 1])
                    i += 2
                else:
                    self._half_pixel = byte & 0x7F
                    i += 1
            else:                                   # run command: ooovvvvv
                op = byte >> 5
                if self._run_op is not None and (op != self._run_op or self._run_bytes == 5):
                    self._finish_run()
                self._run_op = op
                self._run_value |= (byte & 0x1F) << (5 * self._run_bytes)
                self._run_bytes += 1
                i += 1

        if flags & END_OF_FRAME:
            self._finish_run()
            self.frames += 1
            return True
        return False

    def _pixel(self, value):
        if self.cursor < len(self.pixels):
            self.pixels[self.cursor] = value
        self.cursor += 1

    def _finish_run(self):
        op, count = self._run_op, self._run_value
        self._run_op, self._run_value, self._run_bytes = None, 0, 0
        if op is None:
            return
        pixels, start = self.pixels, self.cursor
        end = min(start + count, len(pixels))
        if op == COPY_LEFT:
            value = pixels[start - 1] if 0 < start <= len(pixels) else 0
            pixels[start:end] = [value] * (end - start)
        elif op == COPY_ABOVE:
            width = self.width
            for j in range(start, end):
                pixels[j] = pixels[j - width] if j >= width else 0
        elif op == MAKE_SERIES:
            raise DvcError("make-series command in a 15-bit stream")
        self.cursor = start + count              # NO_CHANGE only moves the cursor

    def rgb(self):
        """The framebuffer as width*height*3 bytes, 8 bits per component."""
        out = bytearray(len(self.pixels) * 3)
        j = 0
        for v in self.pixels:
            out[j] = ((v >> 10) & 31) * 255 // 31
            out[j + 1] = ((v >> 5) & 31) * 255 // 31
            out[j + 2] = (v & 31) * 255 // 31
            j += 3
        return bytes(out)

    def write_png(self, path):
        if not self.pixels:
            raise DvcError("no frame yet")
        rgb, stride = self.rgb(), self.width * 3
        raw = b"".join(b"\x00" + rgb[y * stride:(y + 1) * stride] for y in range(self.height))

        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

        with open(path, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n"
                    + chunk(b"IHDR", struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0))
                    + chunk(b"IDAT", zlib.compress(raw, 6))
                    + chunk(b"IEND", b""))
