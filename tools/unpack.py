"""Unpack the vendor's firmware file into the pieces the notes talk about.

    python3 tools/unpack.py [firmware/dsr_x020_3.7.1.23.fl] [unpacked]

The firmware is not in this repository and never will be: download it from
the vendor's support site yourself (see the README) and put it in firmware/.
Needs 7z (p7zip) on the path, for the root filesystem.

Writes, under the output folder (git-ignored):

    parts/boot.bin         the boot wrapper, with the compressed kernel in it
    parts/vmlinux.bin      the kernel, inflated
    parts/rootfs.cramfs    the root filesystem image
    parts/part3.bin        the boot monitor
    rootfs/                the root filesystem, extracted
    subsys/                the images the switch flashes into its modules
    fpga/                  the switch's own three FPGA images, from main_app

Only the one firmware version below is known. A different file stops at the
checksum, because the FPGA images are found by address.
"""

import hashlib
import os
import shutil
import struct
import subprocess
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import split_subsys  # noqa: E402

KNOWN = {
    # sha256 of the .fl file: (version, FPGA images as name -> (address in main_app, length))
    "1b2c65103435dc9af739acbdeea216fec24c07bd639e0ec56bfa5bbb531e0e25": ("3.7.1.23", {
        "video": (0x10148188, 0x18E80),
        "uart": (0x10161008, 0x2A4D8),
        "oscar": (0x1018B4E0, 0x17D74),
    }),
}
PART_NAMES = ["boot.bin", "rootfs.cramfs", "part3.bin"]


def parts_of(d):
    """The .fl header at 0x40: a magic, two words, then (offset, size,
    checksum) for each part, each offset being where the last part ended."""
    assert d[0x40:0x44] == b"\xbe\xef\x11\x11", "not a DSR .fl file"
    out, at = [], 0x4C
    for _ in PART_NAMES:
        off, size, _cksum = struct.unpack(">3I", d[at:at + 12])
        out.append(d[off:off + size])
        at += 12
    return out


def elf_file_offset(elf, va):
    phoff, = struct.unpack(">I", elf[28:32])
    phentsize, phnum = struct.unpack(">HH", elf[42:46])
    for i in range(phnum):
        kind, off, vaddr, _pa, filesz = struct.unpack(">5I", elf[phoff + i * phentsize:][:20])
        if kind == 1 and vaddr <= va < vaddr + filesz:
            return off + va - vaddr
    raise ValueError(f"address {va:#x} is not in a loaded segment")


def extract_rootfs(image, dest):
    shutil.rmtree(dest, ignore_errors=True)
    # 7z reports errors for the device nodes, which it writes as plain files.
    subprocess.run(["7z", "x", "-y", f"-o{dest}", image], capture_output=True)
    assert os.path.isfile(os.path.join(dest, "main_app")), "7z did not extract the root filesystem"
    # 7z rewrites absolute symlinks to point inside the output folder. Put
    # them back as they are in the image.
    root = os.path.abspath(dest)
    for folder, dirs, files in os.walk(dest):
        for name in dirs + files:
            path = os.path.join(folder, name)
            if os.path.islink(path):
                target = os.readlink(path)
                if target.startswith(root):
                    os.remove(path)
                    os.symlink(target[len(root):] or "/", path)


def main(src="firmware/dsr_x020_3.7.1.23.fl", out="unpacked"):
    d = open(src, "rb").read()
    digest = hashlib.sha256(d).hexdigest()
    if digest not in KNOWN:
        sys.exit(f"{src}: unknown firmware (sha256 {digest}). Known: "
                 + ", ".join(v[0] for v in KNOWN.values()))
    version, fpgas = KNOWN[digest]

    parts = os.path.join(out, "parts")
    os.makedirs(parts, exist_ok=True)
    blobs = parts_of(d)
    for name, blob in zip(PART_NAMES, blobs):
        with open(os.path.join(parts, name), "wb") as fh:
            fh.write(blob)

    gz = blobs[0].find(b"\x1f\x8b\x08")
    with open(os.path.join(parts, "vmlinux.bin"), "wb") as fh:
        fh.write(zlib.decompressobj(31).decompress(blobs[0][gz:]))

    rootfs = os.path.join(out, "rootfs")
    extract_rootfs(os.path.join(parts, "rootfs.cramfs"), rootfs)

    shutil.rmtree(os.path.join(out, "subsys"), ignore_errors=True)
    split_subsys.main(os.path.join(rootfs, "subsys.bin"), os.path.join(out, "subsys"))

    elf = open(os.path.join(rootfs, "main_app"), "rb").read()
    os.makedirs(os.path.join(out, "fpga"), exist_ok=True)
    for name, (va, length) in fpgas.items():
        at = elf_file_offset(elf, va)
        with open(os.path.join(out, "fpga", f"{name}fpga.bin"), "wb") as fh:
            fh.write(elf[at:at + length])
    print(f"firmware {version} unpacked to {out}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
