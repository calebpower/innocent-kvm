# Boot monitor, flash layout and recovery

Project issue #5. Everything here is static analysis of firmware 3.7.1.23:
the boot monitor (`unpacked/parts/part3.bin`), the boot wrapper
(`unpacked/parts/boot.bin`), the kernel (`unpacked/parts/vmlinux.bin`) and
`main_app`. **Nothing has been tried on hardware.** Addresses in the monitor
are its run addresses (see "Loading the monitor into Ghidra"); addresses
starting `0x100…` are in `main_app`; addresses starting `0x40…` are in the
boot wrapper.

Each statement below is marked by how it was established:

- **[code]** read from decompiled or disassembled code at the address given
- **[data]** read from bytes in the image, or recomputed with a script
- **Not confirmed:** inferred, with the reason it could not be confirmed

## Short answers

1. **There is a recovery path that needs no programmer, as long as the boot
   monitor itself is intact.** The monitor has a serial menu and can fetch a
   complete `.fl` file by TFTP and program it. If the stored image fails its
   checks, it tries this by itself, with no serial console needed, using fixed
   addresses (unit 10.0.0.2, server 10.0.0.3, file name `DSRxx20.fl`).
2. **If the monitor is damaged, there is no recovery without JTAG or a flash
   programmer.** The monitor is the first code that runs after reset. There is
   no second copy and no protected boot block in front of it.
3. **An ordinary firmware update does not touch the monitor when the monitor
   version in the file equals the one in flash.** The file carries monitor
   3.0.0.0. On a unit that already has 3.0.0.0 the risky step is skipped and
   an interrupted update is recoverable over TFTP. On a unit with any other
   monitor version, the update rewrites the monitor, and a power loss during
   those few seconds bricks the unit. **Read the unit's monitor version before
   updating it** (it is in the banner the monitor prints at power-on).
4. **There is no fallback image.** The kernel defines two image partitions
   (`rom0`, `rom1`), and `main_app` has A/B logic for them, but in this build
   they overlap and the code always writes `rom0`, over the image that is
   running.

## Loading the monitor into Ghidra

`part3.bin` starts with a 0x24-byte header, not code **[data]**:

| Offset | Value | Meaning |
|---|---|---|
| 0x00 | `bfab0030` | magic |
| 0x04 | `fff82020` | entry point |
| 0x0c | `000342b8` | size of text |
| 0x10 | `fff80000` | address of text |
| 0x14 | `0000917c` | size of initialized data |
| 0x18 | `00006000` | RAM address of data (also used to set the first stack) |
| 0x1c | `0000c948` | size of bss |
| 0x20 | `0000f17c` | RAM address of bss |

The field meanings are inferred from the values adding up (0x342b8 + 0x917c is
the last non-0xFF byte of the file; 0x6000 + 0x917c = 0xf17c) and from the
code: the entry code at `0xfff82020` loads the exception-vector prefix with
`0xfff80000`, takes the stack pointer from header offset 0x18, and every data
reference in the C code resolves to a sensible string once data is placed at
0x6000 **[code]**.

So the correct import is two blocks:

- file 0x00000 to 0x3ffff at `0xfff80000` (text is the first 0x342b8 bytes)
- file 0x342b8, length 0x917c, also at RAM `0x00006000` (data)
- uninitialized: 0x0000 to 0x5fff (vectors, scratch) and 0xf17c, length 0xc948 (bss)

Language `PowerPC:BE:32:4xx`. With that layout Ghidra resolves string
references and `tools/ghidra_scripts/DumpFuncs.java` works on it. A string at
file offset X (X >= 0x342b8) has run address X - 0x342b8 + 0x6000.

**This corrects the task's assumption** that the image ends at 0xFFFFFFFF. It
ends at 0xFFFBFFFF. The reset vector at 0xFFFFFFFC is not in the firmware file
at all (see "Top of flash").

The monitor is a derivative of IBM's 405 evaluation-kit ROM monitor (same
header magic, a "PowerPC ROM Monitor Debugger", an IIC "SEPROM" strapping
tool, Marvell `sk98lin` code for a PCI gigabit port that this product may not
have). Avocent's additions are the menu, the VPD block and the flash-file
loader. "Atlantis" is the platform name.

## Flash layout

One flash bank of 16 MB at physical `0xFF000000` to `0xFFFFFFFF`.

From the kernel's MTD partition table at file offset 0x21765c of
`vmlinux.bin` (five entries of name pointer, size, offset) **[data]**:

| MTD | Name (as in `/proc/mtd`) | Offset | Size | Physical |
|---|---|---|---|---|
| mtd0 | `JFFS2 file system` | 0xE00000 | 0x180000 | FFE00000 to FFF7FFFF |
| mtd1 | `Kernel_Cramfs rom0:FF000000` | 0x000000 | 0xE00000 | FF000000 to FFDFFFFF |
| mtd2 | `Kernel_Cramfs rom1:FF700000` | 0x700000 | 0x700000 | FF700000 to FFDFFFFF |
| mtd3 | `Avo405EP BOOT` | 0xF80000 | 0x080000 | FFF80000 to FFFFFFFF |
| mtd4 | `Avo405EP Flash Bank 1` | 0x000000 | 0x1000000 | all of it |

`rom1` lies entirely inside `rom0`. mtd0 being JFFS2 agrees with
`/dev/mtdblock0` on `/mnt/jffs` in `notes/README.md`.

What the monitor and `main_app` put where **[code]**, both agree:

| Physical | What |
|---|---|
| FF000000 | root filesystem (cramfs), always at the very start |
| FF000000 + cramfs length rounded up to 0x400 | boot wrapper (`feedbeef` header, then the gzip kernel). For 3.7.1.23: FF6C7000, ending at FF7DA747 |
| up to FFDFFFFF | unused (0xFF) |
| FFE00000 to FFF7FFFF | JFFS2, the settings |
| FFF80000 to FFFBFFFF | boot monitor (0x40000) |
| FFFC0000 to FFFDFFFF | VPD sector: a 0xd4-byte record at FFFC0000 |
| FFFE0000 to FFFFFFFF | top sector: two MAC addresses and the reset vector in the last 16 bytes |

The monitor's own limits for an image are FF000000 to FFDFFFFF (two words at
RAM 0xf12c) **[data]**.

Erase sector size is 0x20000 (128 KB) everywhere **[code]**. The monitor's
flash routine uses the Intel command set (block erase, buffered write of 16
words, read status, read array) with the command in the upper byte of a 16-bit
write, and the kernel links the Intel CFI driver. That fits a 16 MB
StrataFlash-type part. **Not confirmed:** the actual part; needs a look at the
board.

The current image is 0x7DA748 bytes, more than the 7 MB a `rom0`/`rom1` pair
would allow. That is probably why the two partitions overlap in this kernel.

### Top of flash

The firmware file never contains the last 256 KB of flash. What is there is
known only from how the monitor uses it **[code]**:

- `0xFFFC0000`: the VPD record (next section).
- `0xFFFFFFF0` to `0xFFFFFFF5`: "network address 1" (6 bytes).
- `0xFFFFFFF6` to `0xFFFFFFFB`: "network address 0", the MAC used for EMAC0.
- `0xFFFFFFFC`: the reset vector, one instruction.

When the MAC is changed from the configuration menu (`0xfff853c8`), the code
reads the 16 bytes at FFFFFFF0, replaces the two addresses, keeps the last
word, erases the whole top sector and writes just those 16 bytes back. The
flash routine erases whole sectors and does not preserve anything
(`0xfffa8548`). So the top sector holds nothing but those 16 bytes, and the
reset vector must be a single branch into the monitor image.

**Not confirmed:** the branch target (the header says the entry is
0xFFF82020); it is not in the file. It follows that there is no separate boot
block: the monitor at FFF80000 is the first real code after reset.

### The VPD record

0xd4 bytes at 0xFFFC0000, copied to RAM 0xf398 by `0xfff83390`. Layout from
the monitor (`0xfff83390`, `0xfff853c8`, `0xfff87a10`) and `main_app`
(`0x1003ad94`, `0x1003a93c`), which agree **[code]**:

| Offset | Size | Field |
|---|---|---|
| 0x00 | 12 | the text `VPD_START` |
| 0x0c | 4 | record version, text; this code writes `1.4` and upgrades `1.3` and older in memory |
| 0x10 | 4 | boot address: address of the `feedbeef` header. Bit 0 set means "No Boot": go straight to the menu |
| 0x14 | 4 | not identified |
| 0x18 | 8 | Ethernet setting: speed (10, 100, 1000 or 0) and duplex (0 auto, 1 half, 2 full) |
| 0x20 | 4 | "Remote IP": the TFTP server used by menu items B and L |
| 0x24 | 4 | "Local IP" |
| 0x28 | 4 | network mask |
| 0x2c | 0x80 | not identified (zeroed when upgrading from a version before 1.3) |
| 0xac | 4 | kernel (wrapper) address |
| 0xb0 | 4 | kernel length |
| 0xb4 | 4 | kernel checksum |
| 0xb8 | 4 | root filesystem address |
| 0xbc | 4 | root filesystem length |
| 0xc0 | 4 | root filesystem checksum |
| 0xc4 | 4 | checksum type: 0 additive, 1 CRC-32, 2 CRC-16 |
| 0xc8 | 12 | the text `VPD_END` |

Every VPD update erases the whole sector and writes the record again.

## What the monitor does at power-on

Start-up code at `0xfff82020`, C entry at `0xfffa89a4`, main routine at
`0xfff83bc4` **[code]**.

1. CPU, SDRAM and PLL set-up, then a short RAM test of low memory. A failure
   prints a message and halts.
2. Both on-chip UARTs are set to **9600 baud, 8 data bits, no parity, 1 stop
   bit**, DTR and RTS asserted (`0xfff88c38`, called for 0xEF600300 and
   0xEF600400 with the rate 0x2580).
3. All console output and input use the UART at **0xEF600400** only (the
   405EP's second UART): character out `0xfff89090`, wait for a key
   `0xfff88f70`, key-pressed test `0xfff88fcc`.
4. It prints the banner with the monitor version, reads the VPD record and
   the MAC addresses.
5. If the "No Boot" bit is clear it prints "Booting in 2 seconds, Press a key
   now to bring up menu..." and polls the UART for 2 seconds. **Any received
   byte** interrupts the boot. There is no magic key and no password.
6. If no key came, it verifies the image (next section) and jumps to the
   wrapper. A key that arrives during verification also stops the boot (the
   UART is tested once more just before the jump).
7. If verification fails: "System boot failed, flash is invalid", then
   "Loading from network in 2 seconds, Press a key now to bring up menu...",
   then the automatic network load (below). If that fails it starts again at
   the verification step, forever.

### Which connector is that UART?

In both the boot wrapper's serial table (0x4050c4, entries of 0xcc bytes) and
the kernel's (in `vmlinux.bin` the two base addresses are at file offsets
0x212514 and 0x2125e0, 0xcc apart, the same entry size), entry 0 is
0xEF600400 and entry 1 is 0xEF600300 **[data]**. So:

- monitor console = wrapper console = Linux **`ttyS0`** = 405EP UART1 at 0xEF600400
- Linux `ttyS1` = 405EP UART0 at 0xEF600300

So the port with the root shell and the port with the monitor menu are the
same port. `ttyS1` is the modem port. The rear SETUP port is neither of them:
it is a UART inside the UART FPGA that `main_app` drives itself (see
[console-and-debug.md](console-and-debug.md)).

**Seen on a real DSR2020:** the SETUP port was recorded at 9600 baud through a
reset from the console menu. It showed `main_app`'s own messages and then the
menu again, and no monitor text at any point. That fits the above: the monitor
does not use the SETUP port.

**Not confirmed:** where UART1 comes out on the board (another rear connector,
or an internal header), and its signal levels. That needs the hardware.

### How the image is verified

Using the VPD fields **[code]**:

1. Root filesystem (`0xfff84fd0`, `0xfff83a88`): if address and length are
   not both zero, the range must lie inside FF000000 to FFDFFFFF and its
   checksum, of the type in the VPD, must equal the stored one. If both are
   zero the check is skipped.
2. Kernel (`0xfff85048`): the same, for the kernel fields. Also skipped when
   both are zero.
3. Wrapper header at the boot address (`0xfff85170`): the address must be in
   range, the first word must be `feedbeef`, the text at +0x14 must be
   "Avocent DS Appliance", and the byte sum of the body must equal the stored
   sum.

Boot wrapper header **[code]**, checked against the file **[data]**:

| Offset | Value in 3.7.1.23 | Field |
|---|---|---|
| 0x00 | `feedbeef` | magic |
| 0x04 | 1 | not used by the monitor |
| 0x08 | 0x40 | offset of the body, which is also the entry point |
| 0x0c | 0x113708 | length of the body |
| 0x10 | 0x08f74aee | sum of the body's bytes, 32 bits |
| 0x14 | "Avocent DS Appliance" | name, compared as a string |

The "additive" checksum everywhere is the plain 32-bit sum of the bytes. I
recomputed all four sums in the file (three parts and the wrapper body) and
they match the stored values.

There is no version check and no signature. Anything with correct sums boots.

The jump goes to header + 0x40, in flash. The wrapper copies itself to
0x400000, inflates the kernel to address 0 and starts it.

### The boot wrapper

Main routine at `0x40018c`. It is the stock Linux 2.4 PowerPC "simple" boot
wrapper with small changes **[code]**:

- It fetches the board-information block by calling through a pointer stored
  in the monitor at `0xfff80b50` (`0x4015a0`). **The wrapper depends on the
  monitor being present at FFF80000.** Replacing the monitor with another
  boot loader means replacing the wrapper as well.
- If it was started from an address above 0xFEFFFFFF (from flash), the kernel
  command line is the `root=/dev/rom0 …` string at 0x405048: root on `rom0`,
  48 MB, loaded into a RAM disk. Otherwise the line stays empty and the
  kernel's built-in default (NFS root) applies. The `root=/dev/rom1` string
  exists but nothing in the wrapper refers to it.
- It prints "Linux/PPC load:" and the command line, then polls the console
  for about a second. A key press lets the operator edit the command line
  before the kernel starts (backspace, Ctrl-U or Ctrl-X to clear, Enter to
  go). **Not confirmed:** the exact length of the window; the delay routine
  was not timed.

## The monitor's menu

Main menu, `0xfff83bc4`. One key per command, either case, no Enter.

| Key | Does | Function |
|---|---|---|
| N | choose the network interface from a list (none, EMAC0, GMAC0) | `0xfff8642c` |
| B | boot from network: BOOTP, then TFTP a file into RAM at 0x25000 and run it. Does not write flash. | `0xfff85f34` |
| F | boot the image in flash. The address shown is the VPD boot address if it has a valid header; otherwise the monitor searches FF000000 upward in steps of 0x400 for a valid header. | `0xfff85318` (search) |
| L | load flash from network: BOOTP, TFTP a `.fl` file, program it | `0xfff86144` |
| R | system reset | `0xfffafcb0` |
| Z | core reset | `0xfffafca8` |
| C | configuration menu | `0xfff853c8` |
| T | test menu | `0xfff85b30` |
| E | erase flash menu | `0xfff85c88` |

Configuration menu (changes are held in RAM; on Esc it asks whether to save):

| Key | Does |
|---|---|
| 1 | Ethernet speed and duplex (`0xfff874b0`) |
| 2, 3, 4 | local IP, remote (server) IP, network mask |
| 5 | MAC address. **Saving this erases the sector that holds the reset vector** and rewrites its last 16 bytes. A power loss at that moment bricks the unit. Do not use it. |
| 7 | toggle "boot enable" (the "No Boot" bit) |

Item 6 is not offered in this build.

Test menu: RAM test, ping, PHY register access for each Ethernet interface
(`0xfff8692c`, `0xfff86dd0`), PCI scan and dumps. None of them writes flash.

Erase menu:

| Key | Does |
|---|---|
| 1 | "Erase Linux/Application". It does **not** erase the image. It zeroes the boot address and the six kernel and root filesystem fields in the VPD and rewrites the VPD. After that an unattended boot fails verification and goes to the network load. Menu F can still find the image by search. |
| 2 | "Erase JFFS files": erases FFE00000 to FFF7FFFF, which is exactly the settings partition. Both ask for `y` first. |

Item 2 is a factory reset of all stored settings from the monitor.
**Not confirmed:** that `main_app` starts cleanly on an empty JFFS2 partition
and recreates defaults (including the default user); that code was not read.

Not exposed in any menu: the IIC "SEPROM" strapping tool (`0xfffaba54`) and
the remote debugger (`0xfffada18` and neighbors). I did not trace how either
is entered, if at all.

There is **no serial download**: no XMODEM, no S-record loader. Images come in
by TFTP only.

### Booting from the network (B)

`0xfff85f34`, protocol in `0xfff8c918` **[code]**: a BOOTP request, then a
prompt "File to load:" with the name from the reply, then TFTP into RAM at
0x25000. Two formats are accepted:

- first word 0x0052504F: an IBM "treeboot" image. Word 1 is the destination
  address, word 4 the entry point (must be at least 0x25000); the data after
  the 0x20-byte header is copied to the destination and entered.
- an ELF magic: entered at a fixed offset of 0x10000 into the loaded file,
  without parsing the ELF headers.

The Avocent `feedbeef` wrapper is not accepted here. This command is still
useful later: it runs a kernel from RAM without changing flash.
**Not confirmed:** which fields of the BOOTP reply are honored (server
address, file name); `0xfff8d084` was only skimmed.

### Loading flash from the network (L, and the automatic path)

`0xfff86144(interface, mode)` **[code]**.

- **mode 0 (menu L):** own address by BOOTP, server = the VPD "Remote IP",
  file name prompted as for B.
- **mode 1 (automatic, after a failed verification):** no BOOTP. Own address
  **10.0.0.2**, server **10.0.0.3**, file name **`DSRxx20.fl`**, all fixed in
  the monitor (`0xfff8ca94`). Interface: EMAC0 if its PHY answers, otherwise
  GMAC0.

The whole file is received into RAM at 0x25000 (TFTP client at
`0xfff8c46c`), then:

1. Header check (`0xfff8763c`): byte 0x38 is `A`, byte 0x3a is 1, word 0x40
   is `beef1111`. For header version 2 or more it walks the option records:
   an OEM-type record must be 0 if present, a product-type record must be 10
   if present, a checksum-type record selects the algorithm (default
   additive).
2. The VPD is rewritten with the boot address and all six image fields zero
   (`0xfff87a10`). From here until the end, a reset finds "no image" and
   retries the network load.
3. `0xfff87bd0` erases from FF000000 enough 128 KB sectors for both parts,
   writes the root filesystem at FF000000, writes the wrapper after it at the
   next 0x400 boundary, then verifies each against the checksum in the file
   header.
4. The VPD is written again with the new addresses, lengths, checksums and
   checksum type.
5. Automatic path only: it jumps straight into the new image.

**The monitor never writes the monitor.** Part 3 of the file is ignored by
this loader.

### The `.fl` header, as the loaders read it

Adds to the table in `notes/README.md` **[code]** and **[data]**:

| Offset | Value in 3.7.1.23 | Field |
|---|---|---|
| 0x38 | `A` | must be `A` |
| 0x3a | 1 | must be 1 |
| 0x40 | `beef1111` | magic |
| 0x44 | 2 | header version |
| 0x4c, 0x50, 0x54 | 0xa0, 0x113748, 0x08f75882 | kernel (wrapper): offset, length, byte sum |
| 0x58, 0x5c, 0x60 | 0x1137e8, 0x6c7000, 0x37ea5193 | root filesystem: offset, length, byte sum |
| 0x64, 0x68, 0x6c | 0x7da7e8, 0x40000, 0x01739b43 | monitor: offset, length, byte sum |
| 0x70, 0x74 | 0x81a7e8, 1 | offset of the 8-byte `000-000` text; meaning not identified |
| 0x78 | `3.7.1.23` | version text |
| 0x98, 0x9c | 0x81a7f0, 0x10 | option records: offset, length |

Option records are (type, length, value…), 16-bit fields: type 1 = OEM type,
2 = product type, 3 = checksum type, 0xffff ends the list. This file has OEM
type 0 and product type 10 and no checksum-type record. So the 0x18-byte
"trailer" in `notes/README.md` is 8 bytes of text followed by 16 bytes of
option records.

`main_app` accepts product type 10 or 13 and OEM type 0 or 0xfa
(`0x100361e0`); the monitor accepts only 10 and 0.

## How the running system applies an update

`main_app`, all **[code]**.

1. `0x10035a08` gets the file: by TFTP into `/mnt/ram/tftpDownload.bin` (it
   runs the `tftp` program), or from a file already in the RAM disk. It reads
   the first 0xa0 bytes and checks them with `0x100361e0` (same rules as the
   monitor's step 1 above).
2. `0x10036494` does the programming, in this order:
   1. `0x100365ec` with phase 1: the monitor, **only if the file's monitor is
      newer** than the one in flash.
   2. `0x10036964`: root filesystem and wrapper.
   3. `0x100365ec` with phase 0: the monitor, **only if the file's monitor is
      older** than the one in flash.
3. `0x1003a93c` rewrites the VPD (erase the sector at BOOT partition offset
   0x40000, write 0xd4 bytes) with the new boot address, lengths, checksums
   and checksum type.

### The monitor step

`0x100365ec` reads 0x1000 bytes at offset 0x2000 of the BOOT partition and of
the file's part 3, finds the text "ROM Monitor" in each and compares the four
numbers after it (`0x10036ee0`). Equal versions: nothing is done. Otherwise,
in the phase described above, it checks the byte sum of part 3 against the
header, then up to five times: erase the first 0x40000 of the BOOT partition,
write part 3, read back and compare.

Consequences:

- The monitor is **not** rewritten on every update. It is rewritten when its
  version in the file differs from the one in flash, in either direction.
- The VPD sector and the top sector are not touched by this step.
- Between the erase and the end of the write there is no valid code at the
  reset target. A power loss there, or five failed attempts, leaves a unit
  that cannot start. This is the one unrecoverable step.
- If a version string cannot be parsed on either side the comparison reports
  "newer", so the monitor is rewritten.

### The image step

`0x10036964` picks the target from `/proc/mtd`: if `rom1` is smaller than
`rom0` it logs "dual flash devices found : overlapping" and uses `rom0`. That
is the case with this kernel (0x700000 against 0xE00000). The other branch,
which writes whichever of `rom0`/`rom1` the kernel command line does *not*
name (`0x10036dc0`), is dead here.

It then goes sector by sector from offset 0 of `rom0`: erase, write, read
back and compare, up to five tries per sector. The data stream is the root
filesystem, 0xFF padding to a 0x400 boundary, then the wrapper
(`0x10037010`). This overwrites the running image in place; the system
survives because its root is a RAM-disk copy.

Things it does not do:

- It does **not** check the byte sums of the kernel and root filesystem parts
  before erasing. Only part 3 is summed. A damaged or truncated file is
  programmed as it is. The sums are checked by the monitor at the next boot.
- It does **not** clear the VPD first. Until step 3 the VPD still describes
  the old image.

### What a half-finished update leaves

| Interrupted during | State | Next power-on |
|---|---|---|
| monitor rewrite (only when versions differ) | no valid monitor | **dead; JTAG or programmer** |
| image write | new data partly over the old; VPD still has the old addresses and sums | monitor's checksum of the root filesystem or kernel fails, automatic network load from 10.0.0.3 |
| VPD erase and write | no VPD (monitor treats all fields as zero) | wrapper address 0 is out of range, so "flash is invalid", automatic network load. Stored server IP, Ethernet setting and the unidentified 0x80 bytes are lost; the MAC is elsewhere and survives. |
| after VPD write | complete | boots the new image |

One weak spot: a VPD written by much older software may have the kernel and
root filesystem fields zero (the code that upgrades old records zeroes them).
The monitor then skips those two checksums and tests only the wrapper's own
sum. A half-written root filesystem could pass and fail later inside Linux.
The serial menu (key during the 2-second window, then L) still recovers it.
**Not confirmed:** whether any unit in the field is in that state.

## Recovery procedure

For a unit whose image is bad but whose monitor still runs. Each step names
the evidence; none has been tried.

**A. Without a serial console (the automatic path)**

1. Put the `.fl` file on a TFTP server under the name `DSRxx20.fl`. Give the
   server the address 10.0.0.3 and connect it to the unit's LAN port,
   directly or through a switch. (Fixed strings and call in `0xfff8ca94`.)
2. Power the unit on. About 2 seconds for the boot prompt, the verification
   time, and 2 more seconds later it requests the file as 10.0.0.2.
   (`0xfff83bc4`.) It only does so if verification fails.
3. It receives the whole file (8.5 MB) before touching flash, programs it,
   verifies, updates the VPD and starts the new image. (`0xfff86144`,
   `0xfff87a10`, `0xfff87bd0`.)
4. If the transfer fails it loops: verify, wait, try again.

**Not confirmed:** that the unit's LAN port is EMAC0 (it is the 405EP's own
MAC, so very likely), and the netmask and ARP behavior, which were not read.

**B. With a serial console**

1. Connect to UART1 at 9600 8N1, no flow control. (See "Which connector".)
2. Power on and send any character within 2 seconds of the "Booting in 2
   seconds" line. The menu appears.
3. To reload: `C`, set the remote IP (item 3) to the TFTP server, Esc, `y`.
   Then `L`. The unit asks a BOOTP server for its own address, prompts for
   the file name, fetches and programs it. A BOOTP or DHCP server that
   answers BOOTP requests must be on the segment.
4. Alternative with no BOOTP server: `E`, `1`, `y` to zero the image fields
   in the VPD, then `R`. The unit now takes path A with the fixed addresses.
   The image itself is not erased by this, and `F` from the menu can still
   find and boot it.
5. `F` boots whatever valid wrapper the monitor can find, even with the VPD
   gone.

**C. Monitor damaged**

No path. Nothing runs before the monitor, there is no second copy, and no
serial or network loader exists outside it. The flash must be rewritten in
place (405EP JTAG) or out of circuit. To rebuild the 512 KB BOOT area one
needs part 3 of the `.fl` file for FFF80000, plus the VPD record and the last
16 bytes of flash (two MAC addresses and the reset branch), which are **not**
in any firmware file. **Take a dump of mtd3 from a working unit before any
experiment** (reading `/dev/mtd3` from the root shell is enough).

## How risky is an ordinary update?

- **Monitor version in flash equals 3.0.0.0:** low. Only the image and the
  VPD are written. Every failure point I found ends in the monitor's
  automatic TFTP recovery or its menu. The settings partition is not touched
  by the update code read here.
- **Monitor version differs:** the monitor is erased and rewritten once,
  about 256 KB. The exposure is a few seconds, but a power loss in it is
  fatal. Use a UPS, or do not update.
- **Unknown:** which monitor version the bench unit has. The banner at
  power-on says so. `main_app` also reads it (`0x10048cd0`, `0x10048de0`),
  presumably for a version screen; not traced.
- Writing our own image later: the monitor checks only magics, a name string
  and byte sums, so a modified image is accepted. Keep the monitor (part 3)
  byte-identical so that neither `main_app` nor anything else rewrites it,
  and prefer the monitor's own loader (path A or B) over `main_app`'s for
  experiments, because the monitor's loader cannot touch the monitor.

## Other things noticed

- While it writes flash, the monitor sets bit 0x00000002 in the first GPIO
  register at 0xEF600700 and clears it afterwards (`0xfffa8278`).
  **Not confirmed:** what it drives; a write-enable or programming-voltage
  control is the obvious guess, and if so the kernel's map driver must do the
  same. Worth checking before writing flash from our own code.
- The flash routine is copied to RAM at 0x1b100 and run from there with
  interrupts masked, as it must be.
- The monitor's flash loader erases only as many sectors as the new image
  needs, so leftovers of a longer old image can remain above it. Harmless.
- Menu B plus the wrapper's command-line editing give two ways to start a
  different kernel or different boot arguments without writing flash.

## Still unknown, and why

| Question | Why it is open |
|---|---|
| Where UART1 comes out, and its levels | hardware |
| The reset branch at FFFFFFFC and whether the top sector has anything else | not in the firmware file; inferred only from the MAC-update code |
| The flash part | hardware |
| The bench unit's monitor version | needs its boot banner |
| Whether an empty JFFS2 gives factory defaults | `main_app` start-up not read for this |
| BOOTP reply handling, TFTP timeouts and retries | skimmed only |
| How the debugger and the SEPROM tool are reached | not traced |
| VPD fields at 0x14 and 0x2c to 0xab | no code found that interprets them |

## Reproducing

Decompiler output for everything cited is under `notes/decomp/bootmon/`
(git-ignored): monitor functions in the top folder and `addr/`, `main_app`
functions in `main_app/`, the wrapper in `wrapper/`. The monitor was imported
as described at the top; the wrapper is the first 23500 bytes of `boot.bin`
imported at base 0x3FFFC0 so that file offset 0x40 lands on 0x400000.
