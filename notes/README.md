# Avocent DSR2020: notes

What is being built and why: [design.md](design.md). How the switch is
managed (settings, the module list, a reboot): [management-protocol.md](management-protocol.md),
read from the firmware; its reading side has been tried on a real unit. What is on the
circuit board, from photographs: [board.md](board.md). How video gets from the
digitizers to the network: [video-path.md](video-path.md). Everything else the
vendor's program does, and what a replacement must not leave out:
[program-duties.md](program-duties.md). How the switch's own
remote sessions work, which is what the design rests on:
[viewer-protocol.md](viewer-protocol.md). The rest of this page, and the files
it links to, describe the firmware and the hardware underneath.

Everything here comes from firmware 3.7.1.23 (`firmware/dsr_x020_3.7.1.23.fl`,
sha256 `1b2c6510…531e0e25`), read by file structure, text strings and Ghidra decompilation of `main_app`.
Nothing has been checked on hardware.

## Layout of the .fl file (big-endian)

| Offset | Size | What |
|---|---|---|
| 0x00 | 0x40 | build date and time, language (`useng`) |
| 0x40 | 0x60 | header, magic `beef1111`: a table of (offset, size, checksum) for the three parts, then the version string |
| 0xa0 | 0x113748 | boot wrapper (magic `feedbeef`, "Avocent DS Appliance") with a gzip kernel at file offset 0x5b1f |
| 0x1137e8 | 0x6c7000 | root filesystem: cramfs, big-endian, old format |
| 0x7da7e8 | 0x40000 | "Atlantis 207 ROM Monitor 3.0.0.0 (12/9/05)", the boot monitor; see [boot-and-recovery.md](boot-and-recovery.md) |
| 0x81a7e8 | 0x18 | trailer, `000-000` |

`tools/unpack.py` reproduces all of this. Unpacked copies: `unpacked/parts/` (the three parts and the inflated kernel),
`unpacked/rootfs/` (the filesystem; device nodes came out as plain files).

## The switch itself

- CPU: IBM PowerPC 405EP. Kernel: Linux 2.4.20, MontaVista (`2.4.20_mvl31-405ep_eval`,
  built 2011-02-21). Boot arguments give it 48 MB of RAM.
- Startup: `/etc/rc.sysinit` mounts RAM disks and runs `/auto_run`, which loads
  four Avocent drivers (`avctdma`, `avctedge`, `avctgpt`, `avctebc`), starts
  `pcscd`, then `/main_app`.
- The kernel is not stock: it has private system calls, hooks that the four
  drivers fill in, and an addition to its TCP code for sending video
  ([video-path.md](video-path.md)). Whatever replaces `main_app` has to keep
  this kernel.
- `main_app` (1.8 MB, stripped, PowerPC ELF) is the whole product. It reaches
  hardware through `/dev/mem` (`map_gpio`, `map_uart`, `map_oscar`) and the four
  drivers. Assertion strings name its source files: `RIP_Task.c`,
  `hal/video_switch.c`, `DSR_SW.c`, `user_mod.c`, `ACFtoOSD.c`, `oscr_scrns.c`.
- Settings live in a JFFS2 partition, `/dev/mtdblock0` on `/mnt/jffs`.
- Flash is 16 MB at 0xFF000000: root filesystem first, the kernel wrapper
  after it, settings at 0xFFE00000, the boot monitor at 0xFFF80000. The layout,
  how an update is applied and how a unit with a bad image recovers are in
  [boot-and-recovery.md](boot-and-recovery.md).
- Serial: there are three serial paths. `inittab` respawns `/bin/sh` on
  `ttyS0` with no login, and that port also carries `main_app`'s debug output;
  where it comes out on the board is not known. `ttyS1` is the modem port
  (`avogetty`, then `pppd`). The rear SETUP port is neither: it is a UART
  inside the UART FPGA that `main_app` drives itself, and it only ever shows
  the setup menu. See [console-and-debug.md](console-and-debug.md).
- Network: no telnet and no SSH. `inetd.conf` lists telnet, but the image has
  no `inetd` and no telnet daemon, and a real unit has port 23 closed.
- FPGAs: three Xilinx images are embedded in `main_app` and loaded at every
  boot by the function at `0x10046a5c`. A file named `videofpga.hx`,
  `oscarfpga.hx` or `uartfpga.hx` in the working directory overrides the
  built-in one, which is a ready-made hook for loading our own. Extracted to
  `unpacked/fpga/` (stored bit-reversed within each byte, sync word `5599aa66`).

  | Image | Size | Mapped at (physical) | Device, from the ID code in the stream |
  |---|---|---|---|
  | video | 102,016 | 0x30000000 | 0x01414093: Spartan-3 XC3S200, if I have the code table right |
  | uart | 173,272 | 0x40000000 | 0x0141C093: Spartan-3 XC3S400, same caveat |
  | oscar | 97,652 | 0x20000000 | not read yet |

  GPIO is the 405EP's own, at 0xEF600700. The "Matrix FPGA" named in a string
  is most likely the UART FPGA under its on-screen name: the version screen
  fills that line from the UART FPGA's version register. The video matrix
  itself is a separate crosspoint part that the UART FPGA drives; see
  [video-matrix.md](video-matrix.md).

## subsys.bin: what the switch flashes into other things

Avocent's internal name for an IQ module is **RIP**. `tools/split_subsys.py`
splits the file (format documented in the script) into `unpacked/subsys/`:

| # | Target id | What it looks like |
|---|---|---|
| 00, 01 | 0001 | RIP app 03.00.07.01 and boot, "Eudora project": 8051-style code |
| 02 | 0122 | another Eudora RIP boot image (header differs slightly) |
| 03, 04 | 0002 | RIP app 02.00.03.04 "Sun & USB" and boot |
| 05 | ? | Xilinx bitstream (sync word `aa995566` at +4) |
| 06, 07 | 0007 | "SRIP" boot and app (serial IQ module, presumably) |
| 08, 09 | 0014 | RIP boot and app, "Nemo project - USB"; talks to an FPGA |
| 10, 11 | 0014, 0015 | Xilinx bitstreams, presumably for the Nemo modules |
| 12, 13 | 001b | ARM code (vector table of `ldr pc`), "Pacer" boot and app |
| 14 | 001a | probably another bitstream |

The checksums here and in the firmware file are identified in
[checksums.md](checksums.md); `tools/verify_checksums.py` checks them all.

## Dongle link, switch side (from decompiling `main_app`)

Addresses below are in `main_app`; the scripts in `tools/ghidra_scripts/`
decompile them from your own copy. None of this has been seen on a wire yet.

**One UART per RJ45 port, inside the UART FPGA.** Registers are 16 bits wide,
big-endian, at physical 0x40000000:

| Offset | What |
|---|---|
| `port*8 + 0` | data: read a received byte, write a byte to send |
| `port*8 + 2` | status: bit 0 set = nothing received; bit 5 set = transmitter full |
| `port*8 + 4` | interrupt enable: bit 0 receive, bit 3 transmit |
| `port*8 + 6` | interrupt identity (only printed in an error path) |
| `0x320…` | a second UART block with two channels: the rear SETUP port and the power-unit port; bit rates at `0x334` |
| `0x340`, `0x342` | the video matrix: one byte per write, register in the high four bits ([video-matrix.md](video-matrix.md)) |
| `0x344` | video options: gain adjustment, background blocking, sync-on-green |
| `0x350`, `0x352` | two more matrix parts, unused on these models |
| `0x3a0` | FPGA version |
| `0x3c0` | which ports have an interrupt pending, one bit per port (16) |
| `0x3c2` | written with 0x9c at start-up: the frame-trailer byte |

No per-port bit-rate register is written, so the rate is fixed by the FPGA.
The module's firmware points to 38400 baud ([module-firmware.md](module-firmware.md)).

**The protocol is called BDTP** (`bdtp.c`, `hal/bdtpapp.c`; the layer above is
`ARI_API.c`, and the one above that `RIP_Task.c`). Framing, from
`BDTP_UnWrapLACT` at `0x10067d1c`:

    9B  <header and payload>  <checksum>  9C

- `9B` leader, `9C` trailer, `9A` escape. A data byte equal to 9A, 9B, 9C or 9D
  is sent as `9A` followed by the byte plus 0x66 (so `9A 00` to `9A 03`). An
  escaped checksum byte is the exception: it follows the `9A` as 0x66 to 0x69.
- Checksum: the 8-bit sum of everything from the leader to the trailer,
  inclusive, must be zero. An escaped pair counts as 0x9A plus the decoded byte.
- At least three bytes between leader and trailer.
- Byte 1 of the decoded frame is used as an address when sending. The link is
  treated as a shared bus: the sender has to "take the bus", there are
  acknowledgements, a master-idle message and a recovery state. That fits IQ
  modules being chained behind cascaded switches.

What is inside a frame (header, addresses, acknowledgements, polling and
address assignment) is in [bdtp.md](bdtp.md), which also corrects two details
of the framing that an earlier version of this page had wrong.

The messages carried in those frames (keyboard, mouse, keyboard lights, module
information, selecting a channel, and the upgrade messages to stay away from)
are in [module-messages.md](module-messages.md).

## Dongle side

The module's own firmware has been read for the common USB and Sun module
(application 02.00.03.04) and compared, point by point, with what the switch's
side implies: see [module-firmware.md](module-firmware.md). In short, the two
sides agree on the framing, the header, the acknowledge codes and the address
handshake. The module runs the link at what is most likely 38400 baud, half
duplex. Its 8051 is an Atmel T89C51RD2 or SST89C58 type and does no USB itself:
it hands keys and mouse movement to a second device over a 4-bit port.

## Open questions

1. The link's electrical layer: which pairs of the RJ45 and what levels. The bit
   rate is most likely 38400, inferred from the module firmware, not measured.
2. Where `ttyS0` comes out on the board, and at what bit rate.
3. The second device in a USB module, the one that does the USB, and its firmware.
4. The video matrix chip's part number, and which of its outputs goes to which
   digitizer and to the local console. What to write to switch it is known.
5. The messages carried in BDTP frames are in [module-messages.md](module-messages.md),
   read from the switch's side only. A capture of one module starting up
   would settle the tick length and which messages a module insists on.
