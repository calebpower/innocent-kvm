# Checksums in the firmware file and in subsys.bin

Project issue #7. Firmware 3.7.1.23. Static analysis only; nothing here was
tried on hardware.

Result in one paragraph: every checksum in both files is identified and
reproduced. The `.fl` file uses plain 32-bit byte sums (three parts, plus one
inside the boot wrapper). `subsys.bin` uses two 16-bit algorithms: an Avocent
variant of a nibble-wise CRC-16 for the container and the twelve older images,
and standard CRC-16/ARC for the three newest images. There is no signature
and no keyed hash anywhere. `main_app` checks almost none of these itself: the
boot monitor and the modules do.

A script that recomputes all of them was handed over separately
(`verify_checksums.py`, 20 values, all match). It is not in `tools/` yet.

## 1. The .fl file

### 1.1 Fields (big-endian, offsets in the file)

| Offset | Size | What |
|---|---|---|
| 0x38 | 1 | must be `'A'` |
| 0x3a | 1 | must be 1 |
| 0x40 | 4 | magic `beef1111` |
| 0x44 | 4 | header version (2 here). The option records are only read when it is 2 or more |
| 0x48 | 4 | 0xa0. Not confirmed: looks like the header length; no code I read uses it |
| 0x4c, 0x50, 0x54 | 4 each | part 0, boot wrapper ("kernel" in the firmware's messages): offset, size, checksum |
| 0x58, 0x5c, 0x60 | 4 each | part 1, root filesystem: offset, size, checksum |
| 0x64, 0x68, 0x6c | 4 each | part 2, boot monitor: offset, size, checksum |
| 0x70, 0x74 | 4 each | 0x81a7e8 and 1. Not confirmed: 0x81a7e8 is where the text `000-000` sits, so probably a part-number string; not used by the code I read |
| 0x78 | 0x20 | version string |
| 0x98 | 4 | offset of the option records (0x81a7f0) |
| 0x9c | 4 | size of the option records (0x10) |

The 0x18-byte "trailer" of `notes/README.md` is therefore two things: 8 bytes
of text (`000-000` and a zero) and a 0x10-byte block of option records. Each
record is `u16 type, u16 length, value`:

| Record in this file | Meaning |
|---|---|
| `0001 0002 0000` | OEM type 0 |
| `0002 0002 000a` | product type 10 |
| `ffff 0000` | end |

Record type 3, when present, carries the checksum type. This file has none,
which both programs treat as type 0.

### 1.2 The algorithm

| Checksum type | Algorithm | Where |
|---|---|---|
| 0 (default, used here) | 32-bit sum of the bytes of the part | boot monitor `0xfff83a88` |
| 1 | CRC-32, the usual reflected one (table lookup, seed all ones, final inversion) | boot monitor `0xfff88718`, table at RAM `0x78ec` |
| 2 | CRC-16/ARC (reflected polynomial 0xA001, seed 0), table built at run time, result compared as a 32-bit value | boot monitor `0xfff88648` |

Each checksum covers exactly `size` bytes starting at `offset`, nothing else.

Verified: the byte sum reproduces all three fields of the real file
(0x08f75882, 0x37ea5193, 0x01739b43). Types 1 and 2 were read from the code
only; no file that uses them was available.

Inside part 0 there is a second header, the boot wrapper's own:

| Offset in part 0 | What |
|---|---|
| 0x00 | magic `feedbeef` |
| 0x08 | header length (0x40) |
| 0x0c | payload length (0x113708) |
| 0x10 | 32-bit sum of the payload bytes (0x08f74aee) |
| 0x14 | name, `Avocent DS Appliance`, compared by the monitor |

This one is always the plain byte sum, whatever the checksum type. Verified on
the real file. Checked by the boot monitor at `0xfff85170`.

### 1.3 Who checks what

Addresses starting `0x100` are in `main_app`. Addresses starting `0xfff8` are
in the boot monitor (`unpacked/parts/part3.bin`). The monitor has a small
header of its own: its code runs in place from `0xfff80000` and its data
section (file offset 0x342b8, length 0x917c) is copied to RAM at `0x6000`. To
get string references in Ghidra, load the file at `0xfff80000` and add a
second block at `0x6000` with those bytes.

`main_app`, when it loads a firmware file (`0x10035a08`):

1. Header test at `0x100361e0`: the three fixed values of the table above,
   then the option records. OEM type must be 0 or 0xfa, product type 10 or 13,
   checksum type at most 2. The checksum type is kept in a global
   (`0x101c4ea8`).
2. `0x10036494` runs the burn: boot monitor update (`0x100365ec`), then root
   filesystem and kernel (`0x10036964`), then `0x100365ec` again.
3. `0x100365ec` compares the version text after `ROM Monitor` in flash with
   the one in the file. Only if the file's is newer does it read part 2, sum
   its bytes and compare with the field at 0x6c. A wrong sum makes it return
   an error before the monitor is rewritten. This is the only checksum
   `main_app` computes over the firmware file, and it is always the byte sum.
4. `0x10036964` writes the root filesystem, padding to a 1 KB boundary, then
   the boot wrapper, one flash sector at a time, each with erase, write and
   read-back compare (the reader is `0x10037010`). It does **not** compute the
   checksum of either part.
5. `0x1003a93c` then writes a 0xd4-byte record between the texts `VPD_START`
   and `VPD_END` at offset 0x40000 of the boot flash. It holds the addresses,
   lengths and checksums of both parts, copied from the file header, and the
   checksum type.

The boot monitor, at every start (`0xfff83bc4`, message "Verifying flash
now..."): verifies the root filesystem and then the kernel against that record
with `0xfff83a88` using the stored checksum type (`0xfff85048` for the
kernel), then the boot wrapper's own header with `0xfff85170`. Any failure
ends in "System boot failed, flash is invalid" and the monitor's menu.

The monitor can also flash a `.fl` file itself. Its header test is
`0xfff8763c` (same rules, but product type must be 10 only and the OEM type
is not compared with anything), and after writing it verifies both parts with
`0xfff83a88` (`0xfff87bd0`).

Correction to `notes/console-and-debug.md`, step 4 of the loader: it lists
"checksums" as part of the burn. For the kernel and the root filesystem
`main_app` checks nothing before writing. The gate is the boot monitor at the
next start.

### 1.4 What is not protected

- The first 0x40 bytes (date, time, language).
- The 0x60-byte header itself, including the part table and the version.
- The `000-000` text and the option records.
- There is no checksum over the whole file and no signature.

So a modified file needs only: the three sums in the header, and the inner sum
at part 0 + 0x10 if the kernel payload changed.

Consequence worth knowing: a file with a wrong kernel or root filesystem sum
is still written to flash by `main_app`, and the unit then refuses to boot.
Recovery needs the boot monitor's console.

## 2. subsys.bin

### 2.1 Fields (big-endian)

The container and every image start with the same header:

| Offset | Size | What |
|---|---|---|
| +0 | 4 | length L: number of bytes after the first 6 |
| +4 | 2 | checksum over the L bytes from +6 to +6+L |
| +6 | 2 | flags |
| +8 | 2 | kind |
| +10 | 2 | target id |
| +12 | 4 | version |
| +16 | | content (for the container: image count, then the offset table) |

The checksum covers flags, kind, target id, version and content. It does not
cover the length or itself. For the container L is the file length minus 6, so
the container checksum covers the whole file from byte 6, images and padding
included. Changing one image means recomputing two values.

### 2.2 The older algorithm (container, images 00 to 11, flags 0x0000)

    crc = 0x55AA
    for each byte b:
        for nibble in (b & 15, b >> 4):          # low nibble first
            crc = (crc >> 4) ^ T[(crc + 5) & 15] ^ T[nibble]

`T` is the 16-entry table of CRC-16/ARC (reflected polynomial 0xA001):
`T[i]` is `i` shifted right four times, with 0xA001 xored in each time a one
falls out. Without the `+ 5` this would be ordinary CRC-16/ARC with seed
0x55AA. The addition makes it non-linear, which is why no CRC parameter search
finds it (I tried every 16-bit polynomial in both bit orders before finding
the code).

Code: the "Nemo" boot loader, image 08, an 8051 program that prints its own
function name, `RUS_Check_CRC`. Addresses in that program's own space (image
content offset minus 0x1ff0):

| Address | What |
|---|---|
| `0x3f2f` | the check: reads the length at 0x5000, rejects more than 0x17000, calls the routine from 0x5006 with seed 0x55AA, compares with the two bytes at 0x5004 |
| `0x2ee9` | the routine |
| `0x4c94` | the table, 16 big-endian words |

So the module verifies an application image where it sits in its own flash,
header at 0x5000. The same table is present in the other 8051 boot loaders
(content offsets 0x5ee4 in images 01 and 02, 0x60a7 in 04, 0x477a in 06). Not
confirmed: I did not read their code, only saw that the table is there and
that the algorithm reproduces their images.

Verified: reproduces the container and all twelve images with flags 0x0000,
and also four headers nested inside images (see 2.5).

### 2.3 The newer algorithm (images 12 to 14, flags 0x0200)

Standard CRC-16/ARC: reflected polynomial 0xA001, seed 0, no final xor. Same
byte range.

Code: the "Pacer" ARM boot loader, image 12. The content loads at `0x18010`
(the 16-byte header sits at `0x18000`):

| Address | What |
|---|---|
| `0x1bbc4` | end-of-transfer handler: computes over header+6 for the byte-swapped length, compares with the big-endian word at header+4, logs "CRC Mismatch" |
| `0x18494` | the routine: bit-reverses each byte, uses a 256-entry table for polynomial 0x8005, bit-reverses the result |
| `0x1844c` | bit reversal |
| `0x20240` | the table |

Verified: reproduces images 12, 13 and 14.

Not confirmed: that the flags word is what selects the algorithm. In this file
the three images with flags 0x0200 use CRC-16/ARC and everything with flags
0x0000 uses the older one, but each module family verifies with its own code
and neither routine I read looks at the flags. `main_app` uses the flags only
to choose the transfer block size (0x0100: 0x40 bytes, 0x0200: 0x80, otherwise
0x20), in the upgrade task `0x1007f0c8`. Image 14 is a bitstream with flags
0x0200 for target 0x001a; which code checks it was not looked for.

### 2.4 Who checks what

`main_app` checks none of the 16-bit values:

- `0x10056e18` reads `subsys.bin` into memory (at most 0xd0000 bytes) with no
  test at all.
- `0x10056bf0` finds an image by kind and target id. It only tests that the
  word at container +8 is `0x3e8b5893`.
- The upgrade task sends the image to the module from its first header byte:
  block N is `image start + N * block size` (`0x1007f0c8`, `0x100804dc`). So
  the module receives the header, checksum included, and checks it itself.
- The file-based reader for the same container format (`0x100438b4` open,
  `0x10043b20` count, `0x10043b7c` header of entry i, `0x100439c0` read) only
  tests that the file length is L + 6. It is used at `0x1003dc64` on
  `rcmflash.bin`.

`main_app` does contain the 16-entry table (`0x1011c0b8`) and a routine that
uses it with the same `+ 5` step (`0x100702a4`: pointer, 16-bit count, seed).
I found no caller: no branch to it, no pointer to it in the data, no code that
builds its address. Read from the instructions, it also takes the two bytes of
each table entry the other way round and indexes from the upper byte of the
register, and my transcription of it does not reproduce any value in the file.
Not confirmed: that transcription was not run against the real code in an
emulator. Either way it plays no part in loading `subsys.bin`.

Nobody was found to check the container's own checksum. It is still valid, and
a tool that rebuilds the file should keep it valid.

### 2.5 Nested headers

Four images contain a second header of the same format, with a correct
checksum by the older algorithm:

| Image | Offset in image | Length | Kind |
|---|---|---|---|
| 01, 02 | 0x1000 | 0xe1e | same as the outer image |
| 04 | 0x1000 | 0xe59 | same as the outer image |
| 08 | 0x20a0 | 0x4e50 | 0x3cae |

They are inside the outer checksum's range. Changing the inner code means
recomputing the inner value first, then the image's, then the container's.

Two corrections to `tools/split_subsys.py`'s description: kind 0x3cae is a
boot loader too (the nested one in image 08, and image 12), and the content of
an 8051 or ARM image is linked to run 0x10 bytes after the address where the
header is stored (image 12 at 0x18010, image 13 at 0x28010).

## 3. How this was established

- `.fl`: brute force found the byte sum first; then the code was read in
  `main_app` and in the boot monitor (imported into a separate Ghidra project
  as described in 1.3).
- `subsys.bin`: brute force failed (plain sums, Fletcher, rotating sums,
  truncated 32-bit CRCs, and a differential search over all 65535 polynomials
  using images 01 and 02, which have equal length). The ARM image's log text
  led to CRC-16/ARC, which matched only images 12 to 14. The 8051 image's
  `RUS_Check_CRC` text led to the older routine.
- Decompiler output is under `notes/decomp/checksums/` (`bootmon/`,
  `nemo_boot_image08/`, `pacer_image12/`, `container/`, `crc/` and the
  top-level files for the flash loader).
