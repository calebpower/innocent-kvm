"""Split subsys.bin (the images the switch flashes into its IQ modules and
other subsystems) into its parts.

    python3 split_subsys.py <subsys.bin> <out-dir>

Layout, all big-endian:
    0x00  u32  length of what follows the first 6 bytes
    0x04  u16  checksum over everything from 0x06 (see verify_checksums.py)
    0x10  u32  number of images, n
    0x14  u32  x n: offset of each image
Each image:
    +0  u32  length of the image, counted from +6
    +4  u16  checksum over the image from +6 (see verify_checksums.py)
    +6  u16  flags (0x0000, or 0x0200 on the newer images)
    +8  u16  kind  (0x3c8e application, 0x3cad boot; 0x3cac and 0x3cae seen too)
    +10 u16  target id (which module or subsystem it is for)
    +12 4 bytes: version, a.b.c.d
    +16 the code
"""
import os
import struct
import sys

KIND = {0x3C8E: "app", 0x3CAD: "boot", 0x3CAC: "x3cac", 0x3CAE: "x3cae"}


def main(src, out):
    d = open(src, "rb").read()
    n = struct.unpack(">I", d[0x10:0x14])[0]
    offs = list(struct.unpack(f">{n}I", d[0x14:0x14 + 4 * n])) + [len(d)]
    os.makedirs(out, exist_ok=True)
    for i in range(n):
        o = offs[i]
        length, cksum, flags, kind, target = struct.unpack(">IHHHH", d[o:o + 12])
        ver = ".".join(f"{b:02d}" for b in d[o + 12:o + 16])
        end = o + 6 + length
        assert end <= offs[i + 1], f"image {i} overruns the next one"
        name = f"{i:02d}_id{target:04x}_{KIND.get(kind, hex(kind))}_{ver}.bin"
        with open(os.path.join(out, name), "wb") as fh:
            fh.write(d[o + 16:end])
        print(f"{name:40s} {end - o - 16:6d} bytes  flags {flags:04x}  cksum {cksum:04x}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
