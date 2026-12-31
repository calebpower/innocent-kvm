# The video path: from digitizer to socket

How `main_app` gets compressed video from the hardware and onto TCP port 8192,
and what a program of our own would have to do instead. Firmware 3.7.1.23.
Static analysis only: nothing here has been tried on a switch. Addresses with
`0x100...` are virtual addresses in `main_app`; addresses with `0xc0...` are in
the kernel image (`vmlinux.bin` loaded at 0xc0000000); kernel-module functions
are given by their symbol names, which the modules still carry.

Words used below: "Confirmed" means read in decompiled code or disassembly at
the address given. "Inferred" means it follows from the code but the hardware's
side of it cannot be seen. "Not confirmed:" marks a guess.

## Short answer

- **The FPGA does the compression.** The bytes that follow the 20-byte header
  of a video packet are produced by the video FPGA and are never touched by
  software. `main_app` writes the header in front of them and hands the buffer
  to the kernel. Our program has no pixels to process.
- **The data path is: FPGA FIFO, processor DMA, a ring of 8 KB buffers in
  reserved memory, then TCP.** The kernel driver `avctdma` moves the bytes;
  the program sees finished buffers through `/dev/mem` and a ring of
  descriptors. One driver ioctl sends a buffer to a socket without copying,
  but a plain `send()` of the same memory is also used by `main_app` and would
  do for us.
- **The stock kernel is patched for this.** It has six extra system calls,
  four hook pointers that the modules fill in, and a function `tcp_vidmem`
  inside its TCP code. Keeping the kernel keeps all of that.
- **The hard part is not the FPGA, it is the digitizer.** The FPGA needs about
  a dozen register writes. The Genesis gmZAN3 in front of it needs mode
  detection, a 108-entry mode table, clock and scaler setup and calibration:
  roughly 40 functions and 9 KB of tables in `main_app` (`0x100d9000` to
  `0x100e2c00`). That is what a replacement has to reimplement or port.
- Each digitizer channel is limited to about 400 KB/s by the DMA driver's
  design (2048 bytes per 5 ms tick). This is inferred from code and agrees
  with the 1.5 MB in four seconds measured in
  [viewer-protocol.md](viewer-protocol.md).

## Where things are in main_app

| Range | What (names from the debug strings) |
|---|---|
| `0x1002b568` to `0x1002cdd8` | `fpga...`: video FPGA register functions |
| `0x1002ce88` to `0x1002e2b0` | `vidfpga_...`: buffer ring, the thread that waits for buffers, canned screens |
| `0x10033a40` to `0x100355e8` | `VidMgrThread`: one per session, turns session commands into calls |
| `0x1004b930` to `0x1004cfa0` | `Vid...`: per-channel block queue, consumers, pacing, statistics |
| `0x1004d080` to `0x1004dd94` | `VidCtrl...`: thin wrappers that pick FPGA and ADC functions per channel |
| `0x100073fc` to `0x10008320` | the thread that owns the video sockets |
| `0x100d9230` to `0x100da7c4` | ADC auto adjust |
| `0x100db2c4` to `0x100e2a9c` | ADC (gmZAN3) driver: bus access, mode detection, mode setup, user settings |

Verified by: decompiling every function in those ranges (270 functions; twelve
of them were not defined in the Ghidra project and had to be created at their
prologue), plus a disassembly listing for every call whose constant arguments
the decompiler dropped. The helper scripts are in `notes/decomp/video/scripts`.

## 1. The video FPGA's registers

### Addressing

- Physical base 0x30000000, mapped through `/dev/mem` (4 KB) by `vidfpga_init`
  at `0x1002ce88`. The pointer is the global at `0x101c4e54`.
- **One block of 0x40 bytes per channel**: channel `c` (0-based) is at
  `0x30000000 + c * 0x40`. There is no channel field in a register. Both
  `main_app` and the kernel driver use this stride. `main_app` probes four
  channels, the driver eight.
- Registers are 16 bits, big-endian. `main_app` addresses them by index; the
  byte offset is index times 2.
- All access goes through one function, `0x1002d700`
  `(channel, index, clear_mask, set_bits)`: it reads the register, and if
  either argument is non-zero writes `(old & ~clear_mask) | set_bits` and reads
  again. So `(…, 0, 0)` is a read, `(…, 0xffff, v)` a plain write.

### Map

Offsets are within a channel's block.

| Index | Offset | Dir | Meaning | Evidence |
|---|---|---|---|---|
| 0 | 0x00 | r/w | **control and status**, see below | many |
| 1 | 0x02 | r | FPGA version; printed as "FPGA_VERS" and shown on the version screen | `0x1002b9f0` |
| 2 | 0x04 | r/w | width of the picture to compress in bits 0..10, and a 4-bit **resolution code** in bits 12..15 | `0x1002c2b8` |
| 3 | 0x06 | r/w | height of the picture, bits 0..10 | `0x1002c2b8` |
| 4 | 0x08 | r/w | written with constant 0xB009 (9 in bits 0..9, 11 in bits 12..15, from the words at `0x101480dc` and `0x101480d8`). The debug string calls it "hvd". Not confirmed: probably a horizontal and vertical delay between the digitizer's sync and its first pixel | `0x1002c2b8` |
| 5 | 0x0A | w | **thresholds**, see below | `0x1002bf70`, `0x1002c500`, `0x1002c680` |
| 6 | 0x0C | w | written 0 once at start. Meaning unknown | `0x1002ce88` |
| 7 | 0x0E | r/w | **frame counter**, the flow control toward the FPGA, see below | `0x1002b568`, `0x1002c0e0`, `0x1002c110` |
| 8 | 0x10 | r | **FIFO status**: bit 0 a chunk is ready to be moved; bits 8..11 the resolution code of the frame; bit 13 the frame is a refresh; bit 14 first chunk of a frame; bit 15 last chunk of a frame | kernel `peek_vidstatus`, `startdma`, `postbuffer`; `0x1002d500` |
| 9 | 0x12 | r | number of bytes in the last chunk of a frame (used when bit 15 of the status is set) | kernel `get_vidstatus`, `startdma` |
| 0x0B | 0x16 | w | horizontal reduction ratio, used only when the input is wider than the requested picture; 0 otherwise | `0x100dfecc` |
| 0x0C | 0x18 | w | filter choice for that reduction (from `/mnt/jffs/filter.txt`, else a built-in default); 0 otherwise | `0x100dfecc` |
| 0x10 | 0x20 | r/w | **digitizer bus, address**: bits 0..8 the gmZAN3 register number, bit 15 written as 1 for a write and 0 for a read; reads back as "busy" in bit 15 | `0x100dcab4`, `0x100dcc08` |
| 0x11 | 0x22 | r/w | **digitizer bus, data** (low byte) | same |
| 0x12 | 0x24 | r/w | bit 0: "DLL enable". Set when the digitizer's output clock is valid, cleared around every digitizer reprogramming | `0x1002db40`, `0x1002dbdc` |
| 0x18 | 0x30 | r/w | **identity**: write 0, read back. Bits 4..15 must be 0x1CE; bits 0..2 are the channel number | `0x1002b9f0`; kernel `aopen`, `peek_vidstatus` |

Indexes not listed are not touched by `main_app` or by the driver.

Verified by: extracting register index, mask and value at every one of the 97
call sites of `0x1002d700` from the disassembly (script `fregs.py`), and reading
all 24 functions of `avctdma.o`.

A note on index 0x10: the "disable" function (`0x1002b76c`) reads index 0x10,
prints it as "fifoFlags" and waits for its bit 0 (which the strings call "FCA")
to clear. The FIFO status is at index 8, which the "refresh" function reads
under the same name. Index 0x10 is the digitizer bus address register. I read
this as a leftover from an older register layout: the wait still ends, because
the last digitizer access leaves an address there. Not confirmed.

### Control and status (index 0)

| Bits | Meaning | Evidence |
|---|---|---|
| 0 | **enable** compression. Cleared to stop | `0x1002b568`, `0x1002b76c` |
| 1 | **refresh request**: the next frame is sent whole instead of as differences. Set together with enable (the value OR-ed in is 3), and alone for "full screen refresh" | `0x1002c1b8` |
| 2..4 | cleared, then set, between writing the height and the width. Inferred: latches or resets the size logic | `0x1002c2b8` |
| 5 | "BG REFRESH": background refresh on or off (the session's color-depth message carries the flag) | `0x1002cb70` |
| 6..7 | **color mode**: 0 = 15 bits, 1 = 12 bits, 2 = 9 bits, 3 = 3 bits or grayscale | `0x1002c8cc`, mapping in `0x10033a40` case 0x15 |
| 15 | **ACTIVE** (read only): a frame is in progress. Size changes are refused while bit 0 or bit 15 is set | `0x1002c2b8`, `0x1002b76c` |

### Thresholds (index 5)

One 16-bit word built from three numbers (`0x1002bf70` and four copies of the
same arithmetic):

    reg5 = ((priority + p_add) << 4) | (noise << 8) | d_thr

- `noise` is the session's noise threshold (message 0x0305), default 0x10.
- `priority` is the priority threshold (message 0x030F), default 6.
- `p_add` and `d_thr` come from two small tables at `0x100f49f4` indexed by the
  color mode and by a global "noise compensation" setting (`0x101c4e4c`, set
  through `0x1002ccdc`, which the menu and SNMP code call):

  | Color mode | 0 | 1 | 2 | 3 |
  |---|---|---|---|---|
  | `d_thr`, compensation off | 1 | 2 | 3 | 3 |
  | `d_thr`, compensation on | 5 | 6 | 7 | 7 |
  | `p_add`, compensation off | 0 | 1 | 2 | 2 |
  | `p_add`, compensation on | 4 | 5 | 6 | 6 |

The fields overlap if `priority + p_add` exceeds 15; the firmware does not
guard against it. Not confirmed: what the FPGA does with each field. The names
suggest: differences below `noise` are treated as "no change", `d_thr` is a
second difference threshold, and `priority` biases which changes are sent
first.

### Frame counter (index 7)

Three writes and one read exist:

| Write | When | String |
|---|---|---|
| 0x0000, then 0x8000 | at enable, for the first enable of a session | "Reset and Enable FrameCount" |
| 0xC000 | at enable, and once for every finished frame (see section 3) | "IncFrameCount" |

The low bits are read back and printed as "FrCnt" in the statistics
(`0x1004ba4c`). Inferred: bit 15 switches the FPGA into "send only as many
frames as I have been credited" mode and bit 14 adds one credit. Not confirmed:
how many frames the FPGA sends on one credit and what happens at zero; it
cannot be read from software. It must be assumed that **without the 0xC000
write per frame the FPGA stops after a frame or two.**

### Picture size and the resolution code

`fpgaSetActiveRect` at `0x1002c2b8` (and inline at start-up) keeps a ring of
16 (width, height) pairs per channel (`0x101cb1a0`, `0x101cb1e0`) and gives
each new size the next code, 0..15. It then writes, only if the FPGA is idle:
height to index 3, the constant to index 4, clears and sets control bits 2..4,
and writes `width | code << 12` to index 2. The FPGA returns the code with
every chunk (status bits 8..11), and `main_app` looks the size up again when it
fills the packet header. That is how a packet's width and height stay right
across a size change even though buffers arrive later.

## 2. Where the compression happens

**In the FPGA.** Confirmed in three independent ways:

1. `vidfpga_get_block` at `0x1002d500` takes a filled buffer from the ring and
   writes only the 20 header bytes in front of the data the DMA put there. It
   does not read the data.
2. The only code in `main_app` that understands the DVC commands is a
   **decoder**, used by auto adjust (`0x100d9bc0`, `0x100da7c4`; the latter
   complains about a "wierd op"). It counts "copy left" and "copy above"
   commands and sums pixels per row and column to find black borders. There is
   no encoder.
3. The exceptions prove the rule: when a channel has no signal or shows the
   test pattern, `main_app` sends "canned" packets it builds itself
   (`0x1002e0fc`, `0x100ddd08`). These come from ready-made command streams in
   the data section (`0x101c04b8` and `0x101c20fc`, 0x1C44 bytes each) that are
   patched for the picture size, not from an encoder.

### The packet header, as main_app fills it

`0x1002d500`, offsets from the start of the packet. This adds to the table in
[viewer-protocol.md](viewer-protocol.md).

| Offset | Size | Value |
|---|---|---|
| 0 | 1 | channel number, 0-based |
| 1 | 3 | zero |
| 4 | 1 | channel number again |
| 5 | 1 | 0x81 (video); canned "no video" packets use 0x85 |
| 6 | 2 | total length: data length from the descriptor plus 20 |
| 8 | 4 | `DE AD BE EF`; in a 0x85 packet byte 8 is 0 while auto adjust runs and 1 for no signal |
| 12 | 2 | height (looked up from the resolution code) |
| 14 | 2 | width |
| 16 | 1 | flags: bit 0 first packet of a frame, bit 1 last packet, **bit 2 refresh frame** |
| 17 | 3 | zero |
| 20 | | the FPGA's bytes |

This settles an open point in the viewer notes: **flag bit 2 marks a packet
of a refresh frame**, a frame that does not depend on the one before. Confirmed
by two users of it: a new consumer is not given any packet until one arrives
with bits 0 and 2 both set (`0x1004c070`), and the auto adjust byte counter
tells refresh frames (flags 4 to 7) from difference frames (flags 0 to 3) in
`0x1002df94`. A client that joins late, or loses its place, can use the same
rule.

## 3. From FPGA to socket

### What the kernel driver avctdma does

`avctdma.o` registers a misc device, `/dev/avctdma`, and has **one ioctl and
nothing else**: no read, no write, no mmap, and its poll entry returns an
error. Everything else it does happens by itself once the device is open.

At load (`init_module`, `init_memory_and_io`):

- refuses to work unless the kernel manages at most 52 MB (0x3400000), because
  it uses the memory above that as its own;
- maps the FPGA registers (0x30000000) and takes two interrupts: number 5
  (the processor's DMA channel 0; its handler is empty) and number 27 (0x1B,
  the processor's external interrupt 2: the FPGAs' "data ready" line);
- fixes a FIFO address per channel for the DMA to read from: channel 0 at
  physical 0x10000000, channel 1 at 0x10001000, then 0x10004000, 0x10005000,
  0x10008000, 0x10009000, 0x1000C000, 0x1000D000 (`set_reg_map`).

At first open (`aopen`): probes the identity register of each of eight channels
and marks the ones that answer; installs two functions into hook pointers that
the kernel exports (`timer_cb2 = do_dma_intr`, `vidwait_cb = do_vidwait`); and
resets its state (`reset_state_machine`), which makes it start reading the
descriptor ring at physical 0x3400000. **So the ring must be set up before the
device is opened.**

Running (`dma_manager`, called from the external interrupt and from the
kernel's timer hook):

    per channel:  wait for a free buffer  ->  wait for FIFO status bit 0
                  ->  DMA  ->  buffer full or frame ended?  post it : keep filling

- One DMA run moves at most 0x800 (2048) bytes per channel. If the status says
  "last chunk of the frame" the length is taken from FPGA register 9 instead.
  All channels that are ready go into one scatter/gather chain (the chain
  itself is built at physical 0x3FFF000).
- A buffer holds 0x2000 (8192) bytes. It is posted when fewer than 2048 bytes
  of room are left, or when a chunk carried the "last" bit. So **a buffer never
  holds parts of two frames**, and frame boundaries reach the program as
  flags, not by parsing.
- Posting (`postbuffer`) writes the descriptor: buffer address, channel, and a
  word with the data length in the low 16 bits and the FPGA's status in the
  high 16. Status bits 13 and 14 are kept from any chunk of the buffer, so
  "first" and "refresh" survive even when the buffer took four chunks.
- A DMA error (bit 0x800000 of the processor's DMA status register, DCR 0x120)
  marks the buffer with an error bit (0x20000000 in the first word) and logs
  "DMA error"; `main_app` then drops that buffer (`0x1002d500`). There is also
  a "DMA timeout" branch, but the counter it tests is only ever set to zero in
  this build, so it cannot fire.

Timing, inferred: the kernel's timer handler at `0xc0005e68` runs every 5 ms
(it counts in steps of 5 up to 10, and calls the hooks on both halves). A chain
is started in one call and finished in a later one, so each channel moves at
most 2048 bytes per 5 ms: about 400 KB/s. Not confirmed on hardware, but the
first four seconds of a session measured 1.5 MB.

### The descriptor ring and the buffers

Set up by `vidfpga_init` at `0x1002ce88`. All of it lives in the 12 MB between
physical 0x3400000 and 0x4000000, which `main_app` maps through `/dev/mem`.

| Physical | What |
|---|---|
| 0x3400000 | descriptors, 16 bytes each, 1000 of them by default (a number 1..1000 in `/mnt/jffs/dma.txt` overrides) |
| 0x3500000 | buffers, 0x2080 bytes apart: 0x40 bytes of room, 0x2000 of data, 0x40 spare |
| 0x3FFF000 | the driver's DMA chain |

A descriptor, four big-endian words:

| Word | Content |
|---|---|
| 0 | bit 31: filled, belongs to the program. Bit 30: last descriptor, wrap to the first. Bit 29: DMA error |
| 1 | channel (0xFFFFFFFF while empty) |
| 2 | low 16 bits: bytes of data. High 16 bits: FPGA status (bit 31 last, bit 30 first, bit 29 refresh, bits 24..27 resolution code) |
| 3 | physical address of the data (the buffer's start plus 0x40), or 0 while the buffer is in someone's hands |

Initial state: every descriptor has word 0 clear (bit 30 on the last one),
word 1 all ones, word 3 pointing at its buffer.

Four pointers walk the ring in the same direction. The driver takes a free
buffer where bit 31 is clear and word 3 is non-zero, and zeroes word 3. The
driver posts into the next descriptor whose word 3 is zero: writes words 1 to 3
and sets bit 31. The program takes a posted descriptor (bit 31 set, word 3
non-zero), remembers the address and zeroes word 3 (`0x1002d500`). The program
gives a buffer back by writing its address into the next descriptor that has
bit 31 set and word 3 zero, and clearing bit 31 (`vidfpga_free_block`,
`0x1002d214`).

The 0x40 bytes in front of the data are used like this:

| Address | Use |
|---|---|
| data - 0x40 | a count of kernel network buffers that still point into this buffer; the kernel's `tcp_vidmem` raises it. `main_app` frees a buffer only when it reads zero (`0x1002d8c4`) |
| data - 0x3C | a copy of the flags byte |
| data - 0x14 | the 20-byte packet header |

### Waiting for a buffer

The thread "vidfpgaThread" (`0x1002d884`) loops on a private system call and
then on `vidfpga_process` (`0x1002dce4`), which drains the ring. The call is
number 224 (0xE0) on this kernel and reaches `do_vidwait` in the driver through
the kernel's hook: it sleeps until the driver has posted a buffer, or five
ticks, whichever is first. `main_app` picks 0xE0 to 0xE5 or 0xD0 to 0xD5 for
its private calls by kernel version (`0x100456b4`); on 2.4.20 it is the 0xE0
set.

The six private system calls (table entries 224 to 229 in the kernel's table
at file offset 0x207490):

| Number | Kernel function | Does |
|---|---|---|
| 224 | `0xc0005d30` | calls `vidwait_cb`: wait for video (above) |
| 225 | `0xc0005c5c` | sleep until the next 5 ms tick |
| 226 | `0xc0005cf4` | calls `wait1ms_cb`: sleep about 1 ms (`avctgpt`) |
| 227 | `0xc0005d6c` | park the calling thread until another thread releases it |
| 228 | `0xc0005dd8` | release a parked thread, by process id |
| 229 | `0xc0005bc4` | sleep until the next 10 ms tick |

Only 224 belongs to the video path. `main_app`'s general sleep function
(`0x10045350`) uses 225, 226 and 229 for short delays. A program of ours can
poll the ring on an ordinary timer instead of calling 224; nothing else depends
on it.

### From buffer to socket

Per channel there is a queue of up to 1010 buffer pointers (`0x1004c370` fills
it) and up to twelve "consumers" (`VidOpen` at `0x1004be00`), one per viewer of
that channel, each with its own read position. Sharing a port between two
viewers is two consumers on one queue; the FPGA's bytes are sent to both.

The socket thread (`0x100073fc`) is a select loop over the video sockets. For
each consumer it takes the next buffer (`0x1004c070`) and sends it, header and
data in one piece, in one of three ways (`0x10007614`):

| Case | How |
|---|---|
| plain TCP, a real DMA buffer, one viewer | ioctl 0xC004F120 on `/dev/avctdma` (`0x1002d790`): `{socket fd, physical address of the header, length, physical address of the buffer's start}`. The driver calls the kernel's `tcp_vidmem` (`0xc018fef8`), which queues the buffer on the socket without copying |
| TLS | `SSL_vidwrite` in the vendor's libssl, with the physical address |
| a canned packet, a shared channel, or a retry of a partial send | ordinary `send()` with MSG_DONTWAIT |

So the zero-copy ioctl is an optimization. The same memory can be read through
the `/dev/mem` mapping and written to any socket.

### Flow control

Three mechanisms, all confirmed in code:

1. **Frame credit to the FPGA.** When a buffer with the "last" flag is released
   from a channel's queue, `0x1004b930` writes 0xC000 to FPGA register 7 (via
   `0x1002c0e0`). A buffer is released when every consumer has sent it.
2. **The client's confirmations drive the release.** A 16-byte packet with
   kind 0 on the video socket carries a count at offset 8
   (`0x10007b4c`); `0x1004c244` adds it up and, when the confirmations cover a
   whole frame or 25 of them have come in, posts message 0x10A to the video
   data thread (`0x1004c628`), which releases buffers and so gives the FPGA its
   credit. **No confirmations, no release, no credit: video stops.** This is
   the mechanism behind "the switch stops sending without them".
3. **A byte budget.** A 50 ms timer posts 0x10B; every second time, each
   consumer's budget is reset to one million bytes divided by the number of
   consumers (`0x1004ce14`). A consumer over budget gets nothing until the next
   reset. This is a cap of roughly 10 MB/s in total and cannot bind, given the
   DMA rate.

The client's transmit limit (message 0x0402) reaches `0x1004cb88`, which is an
empty function in this build, and the "is it throttled" test at `0x1004cb8c`
always answers no. So that message does nothing here.

Buffers still referenced by the kernel's TCP when released go on a waiting
list and are returned to the ring after 500 ms and once their count is zero
(`0x1004c628`, case 0x10B).

With no consumer on a channel, buffers are returned at once and no credit is
given ("tossing buffer", `0x1004c370`).

## 4. The digitizers (gmZAN3)

### The bus

There is no bit-banging and no GPIO. The video FPGA carries a small bridge to
the gmZAN3's host interface, in the channel's own register block:

    write(reg, value):  wait until bit 15 of FPGA 0x20 is clear (up to 200 tries)
                        FPGA 0x22 = value
                        FPGA 0x20 = reg | 0x8000
    read(reg):          wait as above
                        FPGA 0x20 = reg            (bit 15 clear)
                        wait as above
                        value = low byte of FPGA 0x22

`wr_gen` at `0x100dcab4`, `rd_gen` at `0x100dcc08`. On top of them:
8-bit write `0x100dc564`, 16-bit write `0x100dc5d4` (high byte first, at `reg`
and `reg + 1`), 24-bit write `0x100dc674`, 8-bit read `0x100dc824`, 16-bit read
`0x100dc88c`. gmZAN3 register numbers go up to 0x1FF. One mutex
(`0x10220a10`) covers all channels. Not confirmed: how the FPGA talks to the
chip (the gmZAN3 has a serial and a parallel host mode); it does not matter to
software.

The chip is recognized by reading register 0 and expecting 0x12
(`0x100dd45c`, "bad product ID").

### Registers the firmware uses

Collected from every call site (script `regs.py`). The names are mine, from
what the code does with each one, not from the Genesis datasheet, which I did
not have. Not confirmed: every name in this table.

| gmZAN3 register | Used for | Where |
|---|---|---|
| 0x000 | product identity, reads 0x12 | `0x100dd45c` |
| 0x004, 0x006, 0x01B to 0x020 | reset, clocks and host control at initialization | `0x100dd45c`, `0x100dd52c` |
| 0x00D to 0x015 | sync source selection and status (separate, composite, sync-on-green) | `0x100dc25c`, `0x100dd878` |
| 0x050 to 0x056 | ADC control and clamping | `0x100dd52c`, `0x100dc00c` |
| 0x05B/5C/5D, 0x05F/60/61, 0x063/64/65 | per color: offset 1, offset 2 (8 bits each) and gain (16 bits), in the order red, green, blue | `0x100df624`, `0x100df690`, `0x100da568` |
| 0x067 to 0x06A, 0x077, 0x078, 0x07A | calibration control and sync thresholds | `0x100d9e90`, `0x100dc108` |
| 0x08D, 0x08F | first active pixel, first active line: horizontal and vertical position | `0x100df7f0`, `0x100df864` |
| 0x093, 0x099 | active width and height of the input | `0x100dfc08` |
| 0x0AC | measurement control (also: minimum line count) | `0x100df938` |
| 0x0AF, 0x0B1 | measured horizontal period and sync width, in periods of a 24 MHz clock | `0x100dcf2c`, `0x100dcd8c` |
| 0x0B3, 0x0B5 | measured lines per frame and vertical sync width | `0x100dcfb0`, `0x100dd034` |
| 0x0B9 to 0x0BF, 0x0CA | measured active area boundaries | `0x100dd1c0` |
| 0x100, 0x101 | scaler filter coefficient index and value (33 entries) | `0x100dfecc` |
| 0x102, 0x105, 0x108, 0x10B, 0x10C | scaler mode, horizontal and vertical scale factors (24 bits) | `0x100dfecc` |
| 0x156 to 0x167 | the sampling clock synthesizer: control, status (bit 0 of 0x157: open loop), frequency (0x15A, 24 bits), **pixels per line (0x15D)**, **phase (0x15F)** | `0x100dfc08`, `0x100df704`, `0x100df8d8`, `0x100e04c0` |
| 0x16D to 0x179 | the output clock synthesizer | `0x100e06c4` |
| 0x1B6 to 0x1D1 | output ("panel") timing: totals, sync widths, active window | `0x100e06c4` |
| 0x1FF | "apply" strobes: written 1, 4 or 0x18 after a group of changes | `0x100dcf04`, `0x100dfc08` |

### Mode detection, in outline

Each channel has a 0x108-byte state block (pointers at `0x102222e8`) and, while
a session is open, a thread (`vidCtrlThread`, `0x1004dd94`) that calls the mode
handler (`0x100e0cdc`) in a loop with two 10 ms sleeps per turn.

1. **Sync search** (`0x100db2c4`): program the measurement block, try the sync
   sources (`0x100dc25c`; the strings name them SOG, DCS, DSS), then read the
   horizontal period (0x0AF) and line count (0x0B3) until four successive
   readings agree within 3 and 1; then average twenty readings 20 ms apart.
2. **Measure** (`0x100dcd8c`): sync widths give the two polarities;
   horizontal frequency is 24,000,000 divided by the period; vertical frequency
   follows from the line count.
3. **Look up** (`0x100e1c88`): search the mode table for an exact match
   (`0x100e1720`), then a "very close" one, then one that ignores sync type and
   polarity (`0x100e1a38`), then fall back to the last good mode if it is less
   than 7.2 seconds old; else "Unsupported mode".
4. **Set up** (`0x100dfc08`, "gmZx_ModeSetup"): active size, pixels per line,
   sampling clock (`0x100e04c0`), output clock and panel timing for the
   requested output size (`0x100e06c4`, "gmZx_SetupDClk"), phase, offsets and
   gains, scaler (`0x100dfecc`), position; wait for the clock to lock.
5. **Watch** (`0x100dbde8`, `0x100db64c`): re-read the measurements; a change
   sends the handler back to the start and reports "need disable" upward.

The handler reports state changes through a callback (`0x1004cfa0`) that posts
to the session's `VidMgrThread`: 0x107 "video detected", 0x106 "need disable".

**The mode table** is at `0x101bcad4`: 108 entries of 0x88 bytes, ended by an
entry with width 0. Fields (big-endian words unless noted): +0x04 horizontal
frequency in 0.1 kHz and +0x08 its tolerance; +0x0C vertical frequency in
0.1 Hz and +0x10 its tolerance; +0x14 lines per frame and +0x18 tolerance;
+0x1C pixels per line; +0x20 width; +0x24 height; +0x2A first pixel and +0x2E
first line (16 bits each); +0x30 sync polarity and +0x31 sync type (bytes);
+0x32 a name. It covers 23 sizes from 512 by 384 to 1280 by 1024, including
two 132-column text modes of the vendor's serial module.

**What the client is told** (message 0x8206): `adcGetInputResolution` at
`0x100de414` returns the table entry's width and height, and the mode number
`table index | 0x7000`. `VidMgrThread` polls it (command 3) and sends it again
whenever any of the three changes (`0x1004fecc`).

**Output size.** The gmZAN3 scales the input to the size the client asked for
with "display area", and the FPGA compresses that. A request larger than 1024
by 768 in both directions is refused (`0x10033a40`, case 6: "cannot attain"),
and for a new remote session the size defaults to the input size cut down to
1024 by 768. So a 1280 by 1024 server is seen scaled down. When the input is
wider than the output, the horizontal reduction is done by the FPGA
(registers 0x0B and 0x0C) and not by the gmZAN3.

Per-mode user settings are saved in a file named `adcparm` (`0x100e28f0`,
`0x100e23b4`), written at most every 500 turns of the handler.

### What the adjustment messages turn into

The session thread maps each message to a command for `VidMgrThread`
(`0x100070c4`), which calls the ADC or FPGA function.

| Message | Meaning | Becomes |
|---|---|---|
| 0x0301 | full refresh | FPGA control bit 1 (`0x1002c1b8`) |
| 0x0302 | display area | stop the FPGA; gmZAN3 output size and scaler (`0x100de528`); FPGA size (`0x1002c2b8`); start again |
| 0x0305 | noise threshold | FPGA register 5 (`0x1002c500`) |
| 0x030F | priority threshold | FPGA register 5 (`0x1002c680`) |
| 0x0308 | width | pixels per line, 0..2047: gmZAN3 0x15D and 0x103 (`0x100ded1c`), with the FPGA stopped around it |
| 0x0309 | fine | sampling phase, 0..240 in steps of 8: gmZAN3 0x15F (`0x100def20`) |
| 0x030A | vertical position | 10..50, 30 is the table's value: gmZAN3 0x08F (`0x100deba8`) |
| 0x030B | horizontal position | 3700..4100, 3900 is the table's value: gmZAN3 0x08D (`0x100dea34`) |
| 0x030C | brightness | 0..255, halved and added to the three calibrated offsets: gmZAN3 0x05C, 0x060, 0x064 (`0x100de8b8`) |
| 0x030D | contrast | 0..511: the three gains, gmZAN3 0x05D, 0x061, 0x065 (`0x100de6f8`) |
| 0x0306 | auto adjust | stop the FPGA, run `0x100d9230`, start, default thresholds, refresh |
| 0x0307 | test pattern | the FPGA is stopped and canned packets are sent instead |
| 0x030E | video on or off | FPGA enable or disable |
| 0x0403 | color depth | FPGA control bits 6..7 and bit 5 |
| 0x0402 | transmit limit | nothing (see section 3) |

**Auto adjust** (`0x100d9230`) works on the compressed stream itself, with
the session's video replaced by 0x85 packets meanwhile:

- position (`0x100d95a4`): ask for one refresh frame, decode it in software,
  look for black bands on the four sides, shift the first pixel and first line;
- phase (`0x100d9cf4`): for phase 0, 3, 6 ... 30, count the bytes of one
  difference frame (`0x1002d39c`); the phase with the fewest bytes has the
  least noise; then refine around it in steps of 1;
- brightness (`0x100d9fec`) and the offset and gain calibration
  (`0x100d9e90`, `0x100da568`).

## 5. Starting and stopping a channel

At program start (`0x10024148`), in this order: the threads for video data
(`0x1004c628`, which runs `vidfpga_init`) and for the video sockets
(`0x100073fc`) are created; then `vidMgrInit(4)` (`0x100355e8`) initializes the
ADC driver for four channels (`0x100de1cc`: reset each gmZAN3, write its
initialization table, calibrate); then `fpgaInit` (`0x1002b9f0`) clears each
FPGA's control register, turns the DLL bit off, sets 1024 by 768, default
thresholds, checks the identity and starts "vidfpgaThread". The FPGA images
were loaded earlier by `0x10046a5c`.

For a session (digitizer channel `c`; the session code ties a remote user to
video channel "user minus 1", see [video-matrix.md](video-matrix.md)):

1. The session logs in on port 2068. The switch code selects the port on the
   module link and, when the module answers, connects the matrix
   (`VIDSW_ConnectVideo`). **The video code never calls the matrix code and the
   matrix code never calls the video code** (checked: no function in the ranges
   above references `0x1005ab2c`, `0x1005b1ac` or `0x1005b7ec`). The digitizer
   finds the new source by itself from its sync.
2. A `VidMgrThread` is created for the channel and gets "init first remote
   session" (command 2): it starts the channel's `vidCtrlThread`
   (`0x1004d080`), and the mode handler begins to run.
3. The client connects to 8192 and sends its two random numbers; the socket
   thread matches them to the session (`0x1000817c`), answers with kind 0x84,
   and opens a consumer.
4. "Video detected" arrives from the mode handler: the input resolution goes to
   the client (0x8206); the FPGA is stopped, sized, and the gmZAN3 output is
   set to the same size; then **DLL bit on, wait 1 ms, FPGA enable**
   (`0x1004d19c`: `adcEnableVideo` at `0x100df534`, then `fpgaEnableVideo`).
5. The client's "display area" repeats the stop, size, start sequence if the
   size differs.

Order rules that the code keeps everywhere:

- **Size and digitizer changes only while the FPGA is idle.** Stop is: clear
  control bit 0, then poll every 20 ms, up to 50 times, until ACTIVE is clear
  (`0x1002b76c`). `fpgaSetActiveRect` silently does nothing if the FPGA is
  not idle.
- **DLL bit off before reprogramming the gmZAN3's output, on again after**,
  then 1 ms (`0x100de528`).
- **Enable is: frame counter reset and enable (first time), control |= 3, one
  frame credit.** The "3" asks for a refresh frame, so every start begins with
  a whole picture.
- Stop for good (`0x1004d220` with its second argument set): FPGA disable,
  then DLL bit off.

Ending: the client's "video off" disables the FPGA only. Closing the session
(command 0x105) disables the FPGA, clears the test-pattern state, stops
`vidCtrlThread` (which marks the ADC channel idle, `0x100df430`), and the
session code deselects the port and disconnects the matrix
(`0x10005570`).

Loss of signal: the mode handler reports "need disable" (0x106), the FPGA and
DLL are turned off, and the `vidfpga_process` loop sends a 0x85 packet once a
second until a mode is found again (`0x1002dce4`).

## 6. The other three kernel modules

All four are misc devices with symbols intact and a license string of "GPL".

| Module | Device | Offers | Used by main_app for |
|---|---|---|---|
| `avctedge` | `/dev/avctedge` | ioctl 0xC004F110 with an int 0..6: bind this open file to one of the processor's external interrupts (table: 0 is interrupt 25, 1 is 26, 3 is 28; entries 2, 4, 5, 6 are marked taken and refused; 2 is the one `avctdma` owns). After that, `select` or `poll` on the file reports "readable" once per interrupt | index 1: the UART FPGA's interrupt for the module links ("ARI"); index 0: the local keyboard and mouse ("PS/2"), both in `0x10070760`; one more in `0x100489ac` |
| `avctgpt` | `/dev/avctgpt` | ioctl 0xC004F101 with an int: period in ms (rounded down to 5 ms ticks, at least one); `select` then reports "readable" each period. ioctl 0xC004F102: read the processor's 64-bit time base. Also provides the 1 ms sleep behind system call 226, using the processor's timer block at 0xEF600000 and interrupt 19 | the 5 ms tick of the main board thread (`0x10070760`) |
| `avctebc` | `/dev/avctebc` | ioctl 0xC004F130: read, and 0xC004F131: write, one configuration register of the processor's external bus controller; argument is `{register number, value}` | slowing down and restoring the bus timing of two chip selects (registers 0x13 and 0x14) around FPGA loading (`0x10046ed8`, `0x1004705c`) |
| `avctdma` | `/dev/avctdma` | section 3 | video |

None of the three is needed for video. A program of ours needs `avctedge` and
`avctgpt` for the module links, as described in [bdtp.md](bdtp.md).

## 7. A minimal program for one channel

What the evidence says is needed to get channel `c`'s compressed video onto a
socket, with the stock kernel, the four modules loaded, and the FPGA images
loaded. Each step names what it rests on.

1. **Load the video FPGA image** as `main_app` does (`0x10046a5c`, not analyzed
   here), including the bus-timing change through `avctebc`.
2. **Map** physical 0x30000000 (4 KB) and 0x3400000 (12 MB) through
   `/dev/mem`. (`0x1002ce88`)
3. **Quiet the FPGA**: registers 0, 0x12, 6 and 7 of the channel to zero.
   (`0x1002ce88`)
4. **Build the descriptor ring** at 0x3400000 and zero the region: N
   descriptors, word 1 all ones, word 3 = 0x3500040 + i * 0x2080, bit 30 in
   word 0 of the last. (`0x1002ce88`)
5. **Open `/dev/avctdma`** and keep it open. From here the driver fills
   buffers by itself whenever the FPGA has data. (kernel `aopen`)
6. **Check the FPGA**: write 0 to register 0x18, expect 0x1CE in bits 4..15.
   (`0x1002b9f0`)
7. **Bring up the gmZAN3**: reset and initialization writes (`0x100dd45c`,
   `0x100dd52c`), calibration (`0x100d9e90`, `0x100da568`), then the loop of
   sync search, measurement, table lookup and mode setup of section 4. This is
   the large step. The result is a mode, and a digitizer that outputs the
   wanted size.
8. **Switch the matrix** to the port and tell the module it is selected
   ([video-matrix.md](video-matrix.md), [module-messages.md](module-messages.md)).
   Independent of steps 2 to 7, but there is no sync to find before it.
9. **Size the FPGA** while it is idle: register 3 = height; register 4 =
   0xB009; control bits 2..4 clear then set; register 2 = width | code << 12.
   Register 5 = thresholds (0x1061 is the default for 15-bit color:
   priority 6, noise 0x10, `d_thr` 1). Control bits 6..7 = 0 for 15-bit color.
   (`0x1002c2b8`, `0x1002bf70`, `0x1002c8cc`)
10. **Start**: register 0x12 = 1; wait 1 ms; register 7 = 0, then 0x8000;
    control |= 3; register 7 = 0xC000. (`0x100df534`, `0x1002b568`)
11. **Loop**: wait (system call 224, or a 5 ms timer), then for each
    descriptor with bit 31 set and word 3 non-zero: read channel, length and
    flags; zero word 3; write the 20-byte header in front of the data; send
    header and data to the socket; then give the buffer back by writing its
    address into the next returned-slot descriptor and clearing bit 31. If the
    buffer had the "last" flag, write 0xC000 to register 7 once the frame is
    on its way. (`0x1002dce4`, `0x1002d500`, `0x1004b930`, `0x1002d214`)
12. **Watch the mode**: keep polling the gmZAN3's measurements; on a change,
    stop (step 13), redo steps 7 and 9, start again.
13. **Stop**: clear control bit 0; wait for bit 15 to clear; register 0x12 = 0.
    (`0x1002b76c`, `0x100df488`)

For our own page the header can be anything we like, since we write it; the
decoder needs width, height, and the three flags.

What I could not determine for this list:

- **Step 1.** Whether one image is loaded into both FPGAs and how; the loader
  was outside this topic. `main_app` reports four channels probed and counts
  those that answer.
- **Step 7 in full.** I read the structure and every register number, but did
  not transcribe the initialization values, the clock arithmetic (it is
  floating point through soft-float calls, which decompile badly) or the
  calibration loops. Porting needs those functions read line by line, or the
  code lifted. The Genesis datasheet for the gmZAN3 would turn the register
  numbers into names and shorten this a great deal.
- **Step 10 and 11, the credit.** How the FPGA counts credits (section 1).
  If one write per frame turns out wrong, the symptom will be video that
  stops, or frames that pile up; `main_app`'s statistics line prints the
  counter and would show its behavior on a live unit.
- **Without `tcp_vidmem`.** `main_app` uses plain `send()` on these buffers
  for canned packets and shared channels, so it works; but whether a 405EP
  copying 400 KB/s per channel out of a `/dev/mem` mapping leaves enough
  processor time was not measured.
- **Memory.** The driver wants the kernel to manage no more than 52 MB and
  takes 52 to 64 MB for itself. The kernel image's built-in command line says
  48 MB; what the boot monitor actually passes was not checked here. If the
  kernel were given all 64 MB the driver would refuse to load.

## What is confirmed, inferred and unknown

Confirmed in code:

- the FPGA register block per channel, its stride, and every index in the map;
- compression in the FPGA; the header fields; flag bit 2 = refresh frame;
- the driver's interface (one ioctl), the ring, the buffer layout, the hooks,
  the six system calls, `tcp_vidmem`;
- the three flow-control mechanisms, and that the transmit-limit message is
  ignored;
- the digitizer bus through FPGA registers 0x20 and 0x22, and which gmZAN3
  registers each function touches;
- the mode table's layout and size, and the order of mode detection;
- the mapping from adjustment messages to registers;
- the start and stop order;
- what the other three modules offer.

Inferred:

- the meaning of control bits 2..4, of register 4, and of the fields inside
  the threshold register;
- the frame counter's credit semantics;
- the 5 ms tick and the resulting 400 KB/s per channel;
- every gmZAN3 register name.

Unknown:

- FPGA register 6; any register the firmware never touches;
- how the FPGA drives the gmZAN3's host interface, and its DDR memory;
- the internals of `SSL_vidwrite`;
- whether the local console's picture depends on any of this (the on-screen
  menu path was not part of this topic).

## Corrections to other notes

- [video-matrix.md](video-matrix.md), "The Matrix FPGA string", says the
  version screen reads "a version from offset 0x42 of the 0x30000000 mapping"
  and pairs it with the label "OSCAR FPGA". Offset 0x42 in that mapping is
  register 1 (version) of **video channel 1**, the second digitizer's FPGA. So
  either that line shows the second video FPGA's version, or the pairing of
  labels and values on that screen is off by one. Not resolved here.
- [viewer-protocol.md](viewer-protocol.md) lists "the meaning of flag bit 2"
  and "the unread header bytes" as unknown: bit 2 is "refresh frame"; bytes 0
  and 4 are the channel number; bytes 17 to 19 are zero. It also says the
  transmit limit is sent "for the fastest": on this firmware the message has no
  effect.
- [README.md](README.md) says `main_app` reaches hardware through `/dev/mem`
  and the four drivers. Add: and through six private system calls and kernel
  hooks; the kernel is not a stock MontaVista kernel with modules beside it.
- The design note's statement that the FPGA images "digitize and compress the
  video" is correct for "compress". The digitizing is done by the gmZAN3 under
  `main_app`'s control, and that control is the bulk of the work.

## How hard is it

- FPGA and DMA side: small. About a dozen register writes, a ring of
  descriptors, one loop. A few hundred lines of C. The kernel does the rest.
- Digitizer side: large but bounded. One chip, one bus, about 90 register
  numbers, a table of 108 modes, and a state machine whose shape is known. The
  honest options are to port those 40 functions carefully, or to get the
  datasheet and write a simpler driver for the handful of modes actually in
  use (a server's BIOS, text console and one or two desktop sizes), leaving
  auto adjust for later.
- A cheap first experiment needs neither: with `main_app` running and a
  session open, the ring at 0x3400000 can be read through `/dev/mem` from a
  second program to see real descriptors and buffers. Read only; taking
  buffers from under `main_app` would break its session.
