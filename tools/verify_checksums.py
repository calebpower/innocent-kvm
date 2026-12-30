#!/usr/bin/env python3
"""Verify every checksum in an Avocent DSR firmware file (.fl) and in subsys.bin.

    python3 tools/verify_checksums.py <firmware.fl> <subsys.bin>

Standard library only. No vendor data in here: the CRC tables are generated
from the polynomial. Exit status 0 if everything matches, 1 otherwise.

Algorithms (see notes/checksums.md for where each one is in the code):

.fl file, all big-endian
    part table at 0x4c: three entries of (offset, size, checksum).
    Which checksum is chosen by an option record of type 3 in the option
    block (offset at 0x98, size at 0x9c). No such record means type 0.
        type 0  32-bit sum of the bytes of the part
        type 1  CRC-32 (the zlib one)
        type 2  CRC-16/ARC, zero-extended to 32 bits
    The boot wrapper (first part) has its own header: magic feedbeef,
    +8 header length, +0xc payload length, +0x10 32-bit sum of the payload
    bytes. That one is always the plain sum.

subsys.bin, all big-endian
    container: +0 u32 length (file length minus 6), +4 u16 checksum over
    bytes 6 .. 6+length. Each image has the same header: +0 u32 length,
    +4 u16 checksum over image bytes 6 .. 6+length (so the flags, kind,
    target id and version are covered, the length and the checksum are not).
    Two algorithms exist:
        "avocent-nibble"  seed 0x55AA, CRC-16/ARC's 4-bit table, but the
                          table index takes (crc + 5) instead of crc
        "crc16-arc"       plain CRC-16/ARC, seed 0
    In this file the images whose flags word (+6) is 0x0200 use the second
    one and everything else, the container included, uses the first.
    This script tries both and says which one matched.
"""
import struct
import sys
import zlib

POLY_ARC_REFLECTED = 0xA001  # x^16 + x^15 + x^2 + 1, bit-reversed


def _table(bits):
    out = []
    for i in range(1 << bits):
        c = i
        for _ in range(bits):
            c = (c >> 1) ^ POLY_ARC_REFLECTED if c & 1 else c >> 1
        out.append(c)
    return out


_T4 = _table(4)
_T8 = _table(8)


def sum32(data):
    """32-bit sum of the bytes (.fl checksum type 0, and the boot wrapper)."""
    return sum(data) & 0xFFFFFFFF


def crc32(data):
    """.fl checksum type 1."""
    return zlib.crc32(data) & 0xFFFFFFFF


def crc16_arc(data, crc=0):
    """CRC-16/ARC: .fl checksum type 2, and the newer subsys images."""
    for b in data:
        crc = (crc >> 8) ^ _T8[(crc ^ b) & 0xFF]
    return crc


def crc16_avocent_nibble(data, crc=0x55AA):
    """The older subsys checksum. A nibble-at-a-time CRC-16/ARC, low nibble
    first, except that 5 is added to the register before its low four bits
    are used as the table index. The addition makes it non-linear, so it is
    not a CRC with different parameters."""
    for b in data:
        for nibble in (b & 0x0F, b >> 4):
            crc = (crc >> 4) ^ _T4[(crc + 5) & 0x0F] ^ _T4[nibble]
    return crc


FL_ALGORITHMS = {0: ("sum32", sum32), 1: ("crc32", crc32), 2: ("crc16-arc", crc16_arc)}
FL_PARTS = ["boot wrapper", "root filesystem", "boot monitor"]


def fl_checksum_type(d):
    """Walk the option records the way the firmware does: u16 type, u16
    length, value. Type 3 holds the checksum type. Default 0."""
    off, size = struct.unpack(">II", d[0x98:0xA0])
    block = d[off:off + size]
    kind = 0
    at = 0
    while at + 4 < len(block):
        rec, length = struct.unpack(">HH", block[at:at + 4])
        if rec == 3:
            kind = struct.unpack(">H", block[at + 4:at + 6])[0]
        at += 4 + length
    return kind


def report(label, field, computed, width, note=""):
    ok = field == computed
    print(f"{label:44s} field {field:0{width}x}  computed {computed:0{width}x}  "
          f"{'OK' if ok else 'MISMATCH'}{'  ' + note if note else ''}")
    return ok


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def verify_fl(path):
    d = _read(path)
    if d[0x40:0x44] != b"\xbe\xef\x11\x11":
        print(f"{path}: no beef1111 magic at 0x40")
        return False
    kind = fl_checksum_type(d)
    if kind not in FL_ALGORITHMS:
        print(f"{path}: checksum type {kind} is not one the firmware accepts")
        return False
    name, fn = FL_ALGORITHMS[kind]
    good = True
    for i, part in enumerate(FL_PARTS):
        off, size, field = struct.unpack(">III", d[0x4C + 12 * i:0x58 + 12 * i])
        good &= report(f".fl part {i} {part} [{off:#x}+{size:#x}]", field,
                       fn(d[off:off + size]), 8, name)
    # The boot wrapper's own header.
    off, size = struct.unpack(">II", d[0x4C:0x54])
    w = d[off:off + size]
    if w[:4] == b"\xfe\xed\xbe\xef":
        hdr, length, field = struct.unpack(">III", w[8:20])
        good &= report(f".fl boot wrapper payload [{off + hdr:#x}+{length:#x}]", field,
                       sum32(w[hdr:hdr + length]), 8, "sum32")
    else:
        print(".fl boot wrapper: no feedbeef magic, inner sum not checked")
        good = False
    return good


def verify_subsys_header(label, blob):
    """blob starts at a header. Returns True if either algorithm matches."""
    length, field, flags = struct.unpack(">IHH", blob[:8])
    body = blob[6:6 + length]
    if len(body) != length:
        print(f"{label}: length field {length:#x} runs past the end")
        return False
    for name, fn in (("avocent-nibble", crc16_avocent_nibble), ("crc16-arc", crc16_arc)):
        value = fn(body)
        if value == field:
            return report(label, field, value, 4, f"{name}, flags {flags:04x}")
    return report(label, field, crc16_avocent_nibble(body), 4,
                  f"neither algorithm matches (crc16-arc gives {crc16_arc(body):04x}), flags {flags:04x}")


def verify_subsys(path):
    d = _read(path)
    good = True
    length = struct.unpack(">I", d[:4])[0]
    if length + 6 != len(d):
        print(f"subsys container: length field {length:#x} + 6 is not the file length {len(d):#x}")
        good = False
    good &= verify_subsys_header("subsys container", d)
    n = struct.unpack(">I", d[0x10:0x14])[0]
    offsets = struct.unpack(f">{n}I", d[0x14:0x14 + 4 * n])
    for i, off in enumerate(offsets):
        kind, target = struct.unpack(">HH", d[off + 8:off + 12])
        version = ".".join(str(b) for b in d[off + 12:off + 16])
        good &= verify_subsys_header(
            f"subsys image {i:2d} kind {kind:04x} id {target:04x} v{version}", d[off:])
    return good


def main(argv):
    if len(argv) != 3:
        sys.exit(__doc__)
    ok_fl = verify_fl(argv[1])
    ok_sub = verify_subsys(argv[2])
    print("all checksums reproduced" if ok_fl and ok_sub else "NOT all checksums reproduced")
    return 0 if ok_fl and ok_sub else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
