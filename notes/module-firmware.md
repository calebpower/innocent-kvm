# Module firmware: the link seen from the module's side

Project issue #6. Firmware 3.7.1.23. Static analysis only: nothing here has
been seen on a wire or on a board.

Subject: image 03 of `unpacked/subsys/` (target id 0002, application
02.00.03.04, "Sun & USB", the application the real test module reports), with
image 04 (its boot loader) and images 00, 01, 06 to 09, 12, 13 for comparison.
The purpose is to confirm or contradict [bdtp.md](bdtp.md) and
[module-messages.md](module-messages.md), which were both read from the
switch's side.

All addresses below are 8051 code addresses in the combined image described
in section 1, unless marked otherwise. "XDATA" is the 8051 external data
space (on-chip expanded RAM here), "IDATA" the internal RAM.

## 0. Short answers

- **Bit rate: 38400 bit/s, 8 data bits, no parity, 1 stop bit.** The ratio
  "one timer tick = 153.6 bit times" is certain. The absolute value rests on
  three independent pieces of evidence that all give 38400 bit/s and a 4 ms
  tick (section 2). None of them is a measurement.
- **The module's BDTP code is the slave half of the switch's `bdtp.c`**,
  compiled for the 8051. Framing, checksum, header, frame types, acknowledge
  codes, sequence rule and the discovery handshake agree with `bdtp.md`.
  Differences that matter to a replacement controller are listed in
  section 4: the module filters on destination address, an addressed module
  does not answer the broadcast "who is there", upper-layer replies always go
  to address 0x8F, the module only answers upper-layer requests if its own
  address is 0x50 or higher, and it resets itself to "no address" if a data
  frame it sent is not answered for 190 ticks.
- **Keys are not gated by the select message.** `0x24` data is taken at any
  time. The select (`0x30`) switches the video enable line and decides whether
  status reports (`0x25`, including the keyboard lights) are sent back.
- **This processor does no USB.** It hands keys and mouse movement to a second
  device over a 4-bit handshake port. The USB (or Sun) side is in that second
  device, whose firmware is not in `subsys.bin`.
- **Video:** one output pin (P1.7) under firmware control, driven by the mode
  byte of the select message. The boot loader also writes a fixed 128-byte EDID
  into an I2C EEPROM, which is what the server reads over DDC.

## 1. Loading the images

`tools/split_subsys.py` strips a 16-byte header from each image. For the
Eudora 8051 images that header is part of the memory map:

| Code address | Content |
|---|---|
| 0x0000 to 0x4F9F | boot loader. Reset vector at 0x0000, timer 0 vector at 0x000B, serial vector at 0x0023. No other interrupt is used |
| 0x007C | boot loader's own header copy: kind 0x3CAE, id 0x0002, then version 02.00.02.00 at 0x0080 |
| 0x5000 | the 16-byte image header of the application (kind and id at 0x5008, version at 0x500C) |
| 0x5010 | application entry. The application file loads here (file offset 0 = 0x5010) |
| 0xF0E0, 0xF0EB, 0xF0F6 | three copies of the 8-byte unit ID (plain, complemented, XOR 0xAA), read at 0x8468 |

How the load addresses were found:

- Application (image 03): tried every base and counted call targets that land
  just after a return instruction. Base 0x5010 gives 139 hits, the next best
  15. The same test gives 0x5010 for image 00.
- Boot image (image 04, 28560 bytes) is two things. File offset 0x1FF0 onward
  is the boot loader itself, to be placed at address 0: it starts with three
  long jumps exactly at the reset, timer 0 and serial vector positions. The
  first 0x1FF0 bytes are a separate program that starts with a jump to 0x5020.
  Not confirmed: that this first part is a "reloader" that runs in the
  application space and rewrites the boot loader. The Nemo boot image (08)
  contains messages that say exactly that about itself; the Eudora part was
  not disassembled.
- For analysis the boot loader (from file offset 0x1FF0 of image 04) and the
  application (image 03) were placed in one 64 KB image at 0x0000 and 0x5010
  and imported into Ghidra as `8051:BE:16:default`, with entry points 0x0000,
  0x000B, 0x0023, 0x5010. About a quarter of the application is reached only
  through jump tables, so undisassembled bytes that follow a return or jump
  were disassembled as well, and the one compiler switch table (at 0x7E62) was
  decoded by hand. Output: `notes/decomp/module-fw/combo03/` (git-ignored),
  with the helper scripts in `notes/decomp/module-fw/scripts/`.

Reliability: Ghidra's decompiler loses register return values on this
compiler's output. Everything in sections 2 to 5 was read in the disassembly.
Where only the decompiler was used, the text says so.

The interrupt handlers live in the boot loader and are shared: the serial
handler (0x2CFF) and the timer handler (0x4173) work on fixed XDATA locations
that the application's BDTP code also uses (the port object at XDATA 0x011A).
The application never calls boot loader code.

Both programs test a variant byte (IDATA 0x3D: 0x81 or 0x42), set at 0x00A0
from whether special-function register 0xC0 reads 0xFF. See section 7.

## 2. Serial port, timers, bit rate

### What the code does (verified)

Serial set-up, application 0xA458 (boot loader 0x40D7 is identical):

- serial mode 1 (8 data bits, no parity bit, one stop bit);
- timer 1 in 8-bit auto-reload mode as the bit-rate generator, reload value
  0xFC (4 counts), `SMOD` = 1, timer 2 explicitly not used for the serial port;
- so: bit rate = timer clock / 64, where "timer clock" is the rate at which
  the timers count (oscillator / 12 on a classic 8051, oscillator / 6 with the
  clock doubler on).

Tick timer, application 0xA5B2 and the handler at 0x4173: timer 0 in 16-bit
mode, reloaded with 0xD99B in the handler, which is 9829 counts (a few more
with the reload latency). The handler increments two tick counters (IDATA
0x12 and 0x14). All BDTP timing uses the low tick byte at IDATA 0x14.

**Crystal-independent ratio: one tick = 9829 / 64 = 153.6 bit times.**
So bit rate x tick length = 153.6: 38400 bit/s with 4 ms, 19200 with 8 ms,
57600 with 2.67 ms, 115200 with 1.33 ms.

Variant 0x81 only, at 0x8A10: bit 0 of register 0x8F is set. On the chip
family identified in section 7 that is the clock-doubler ("X2") bit.

Line direction, 0xA1F1 (start of a transmission) and the serial handler
0x2CFF (end): to send, the code sets P1.5 and P1.6 and clears the receive
enable bit; when the transmit queue is empty it clears P1.5 and P1.6 and
enables the receiver again. So the link is half duplex at the module, with
two pins acting as transmit enables, and the module does not hear itself.

### Evidence for the absolute rate

1. **The poll timeout.** The module drops its address after 250 ticks without
   a poll (section 3). The switch's own slave code uses 200 ticks, which
   `bdtp.md` takes as 1 s at 5 ms. 250 ticks is 1 s only if the module tick is
   4 ms. At 4 ms the ratio gives 38400 bit/s.
2. **The EEPROM timing register.** Variant 0x81 writes 0x92 (146) to register
   0xD3 before using the on-chip EEPROM (0x97ED). From memory of the
   Atmel/Temic T89C51RD2 data sheet, that register is to be loaded with
   10 x the crystal frequency in MHz when the clock doubler is on. That gives
   about 14.6 MHz, that is a 14.7456 MHz crystal, a timer clock of
   2.4576 MHz, a tick of 4.000 ms and 38400 bit/s. Not confirmed: the data
   sheet was not consulted during this work (no network access was used).
   The PS/2 module images (00, 01) support the reading: they write 0x49 (73)
   to the same register, use reload 0xFE for timer 1 (2 counts) and 4914
   counts for the tick. Every clock-dependent constant is halved together,
   as it would be for a 7.3728 MHz crystal, and the result is again 38400
   bit/s and 4 ms.
3. **Timer 2.** The application (0xA611) programs timer 2 as a clock output on
   P1.0 with a reload of 0xE801, 6143 counts. With the standard formula
   (oscillator / (4 x counts), halved divisor with the doubler) the output is
   bit rate / 32. At 38400 bit/s that is 1200 Hz. A Sun keyboard runs at 1200
   bit/s and this image is the "Sun & USB" one. Not confirmed: what P1.0 is
   connected to.

Other 8051 images, by pattern search only: the serial module (06, 07) uses the
same reload values as image 03. The Nemo images (08, 09) reload timer 0 with
24000 counts, which is 4 ms on a 24 MHz part whose timers count at a quarter
of the clock (as the Cypress EZ-USB FX family can). Consistent, not analyzed.

What would settle it: an oscilloscope on the line, or the crystal marking in
an opened module (expect 14.7456 MHz next to an Atmel/Temic part, or 29.4912
MHz if the part has no clock doubler).

### Module timing in ticks

| What | Ticks | At 4 ms | Where |
|---|---|---|---|
| no poll for this long: address dropped (but see below) | 250 | 1.0 s | 0x62F6 |
| wait for the acknowledge of a data frame the module sent | 190 | 760 ms | 0x5E57 sets it, 0x6449 checks it |
| transmit watchdog (frame still not sent) | more than 200 | 0.8 s | 0x6381, 0x63D6 |
| random delay before an unaddressed identity reply | 0 to 5 | 0 to 20 ms | 0x6042 |
| keyboard or mouse output backed up: BDTP "busy" flag set | more than 12 | 48 ms | 0x520D, 0x5240 |
| keyboard or mouse output stuck: input discarded | more than 200 | 0.8 s | 0x51FE, 0x5226 |

## 3. BDTP in the module

Port object: one, at XDATA 0x011A, 0x2C bytes. Same fields as the switch's
(appendix of `bdtp.md`) at different offsets:

| Offset | Use |
|---|---|
| 0x00 | own address, 0xFF at start (0x974F) |
| 0x02, 0x03 | complete frames waiting in the raw receive / transmit queue (maintained by the serial handler) |
| 0x05, 0x06 | destination of the last frame built; queue position where it starts |
| 0x07 | sequence number |
| 0x08 | tick of the last byte received or sent |
| 0x09, 0x0A | timeout in ticks; tick when the wait started |
| 0x0B | tick of the last poll answered |
| 0x0C | tick of the last good frame |
| 0x0D | flags: 0x80 polled recently, 0x40 address assigned, 0x08 busy |
| 0x0E | state |
| 0x0F | decoded length of the current frame |
| 0x10 | duplicate flag |
| 0x11 to 0x1C | saturating error counters |
| 0x1D to 0x1F | "take the bus" callback: null in the module |
| 0x20, 0x22 | raw receive and transmit queues (64 bytes each, at XDATA 0x0051 and 0x000E) |
| 0x24, 0x26 | application receive and transmit queues (64 bytes each) |
| 0x28 | work buffer, XDATA 0x0146 |

Functions:

| Address | Role |
|---|---|
| 0x2CFF (boot) | serial interrupt: bytes between 9B and 9C go to the raw receive queue; a 9C counts one frame; next byte to send comes from the raw transmit queue; a 9C sent counts one frame out |
| 0x6254 | daemon: in odd states, unwrap one frame, check its sequence number, dispatch on the type bits, then run the state handler |
| 0x71A7 | unwrap (receive framing) |
| 0x8271 | wrap (transmit framing) |
| 0x7AF0 | build and queue one frame from the work buffer |
| 0x8C8B | sequence number rule |
| 0x6FA3 | data frame received |
| 0x5B04 | poll received |
| 0xA1C3 | acknowledge received |
| 0x5EC0 | out-of-band frame received |
| 0xA496 | "link lost": reset the port object and queues, own address back to 0xFF, P1.7 high, release all keys |
| 0x816D, 0xA161 | receive and send for the layer above |
| 0xA4D2 | called from the main loop: daemon, then fetch one message and dispatch it |

States (offset 0x0E), from the table at 0x62DB:

| State | Meaning | Leaves when |
|---|---|---|
| 0 | an acknowledge is going out | sent: to 1. Watchdog: to 8 |
| 1 | idle; watches the poll timer | |
| 2, 6 | a data frame is going out | sent: to 3 / 7. Watchdog: to 8 |
| 3, 7 | waiting for the acknowledge of that data frame | acknowledge: to 1. Any other valid frame is handled normally. Timeout: "link lost", to 8 |
| 4 | unaddressed identity reply waiting out its random delay | delay over and line quiet: to 5. A byte seen on the line: reply dropped, to 1 |
| 5 | that reply is going out | sent: to 1 |
| 8 | recover: flush the transmit queue, to 1 | |

There is no master code in the module (no states for sending polls or
out-of-band commands, no retry counter).

Transmission is not started by the BDTP code. The main loop (0x5187) starts
the transmitter whenever a complete frame is queued and the receiver is
enabled, by calling 0xA1F1. There is no carrier sense except in state 4.

### The poll timeout is stretched by the application

BDTP itself drops the address 250 ticks after the last poll (0x62F6: clear
the "polled recently" flag, and if the address was assigned by a master set
it to 0xFF, then "link lost"). But the application main loop (0x5262 to
0x527E) rewrites the "last poll" stamp every 126 ticks for the next 12 such
periods after each frame the module starts to send. Reading that literally,
a module that stops being polled keeps its address for roughly 12 x 126 + 250
ticks, about 7 s, not 1 s. A controller should still poll well inside 1 s;
the point is that a module may still hold an old address several seconds
after its master went away, and then ignores a broadcast "who is there"
(see the table, discovery row).

## 4. Switch-side claims checked against the module

Source column: B = `bdtp.md`, M = `module-messages.md`, R = `notes/README.md`.

### BDTP

| # | Switch-side claim | Module-side finding | Verdict |
|---|---|---|---|
| 1 | B2: leader 9B, trailer 9C, escape 9A | same constants in 0x71A7, 0x8271 and the serial handler | agrees |
| 2 | B2: four values are escaped, 9A to 9D, sent as 9A then value + 0x66 | 0x8271 tests "value + 0x66 is 0 to 3" and sends 9A, value + 0x66. 0x71A7 subtracts 0x66 from whatever follows a 9A | agrees |
| 3 | B2: checksum: start at 0x9B, add raw bytes, an escaped pair counts as 9A plus the decoded byte, total with trailer is 0 | 0x71A7 keeps a raw sum from the leader and requires it to be 0 at the trailer. 0x8271 computes 0x64 minus the running sum | agrees |
| 4 | B2: an escaped checksum is sent as 9A then 0x66 to 0x69 | 0x8271 adds 0x66 a second time for the checksum byte | agrees |
| 5 | B2: at least three decoded bytes including the checksum; a second leader restarts the frame; bad checksum dropped silently | same thresholds and counters in 0x71A7 | agrees |
| 6 | B1: header b0 = type bits and 6-bit sequence, b1 destination, b2 source, b3 length, b4.. payload | every handler reads and writes the work buffer that way | agrees |
| 7 | B1: types 0x00 data, 0x40 poll, 0x80 acknowledge, 0xC0 out-of-band | dispatch at 0x628C on b0 and 0xC0, to 0x6FA3, 0x5B04, 0xA1C3, 0x5EC0 | agrees |
| 8 | B2: data frame length must equal b3 + 4, else code 0x10 | 0x7034 | agrees |
| 9 | B11.4: "the switch's receive path does not filter on destination. Does a module?" | **Yes.** 0x72EA: a frame is accepted only if b1 equals the module's own address or 0x80. Anything else is dropped without a reply. The source is never checked | answers an open point |
| 10 | B6: acknowledge layout: b0 = 0x80 or'ed with the sequence number, b1 = source of the frame answered, b2 = own address, b3 = 1, b4 = code | 0x7093 and following, 0x5B04, 0x5EC0 | agrees |
| 11 | B6: code 0x01 accepted | 0x7064 | agrees |
| 12 | B6: code 0x02 duplicate, not delivered again | 0x700B | agrees |
| 13 | B6: code 0x04 answer to a poll, nothing to send | 0x5B04 | agrees |
| 14 | B6: code 0x05 queue full, dropped | 0x7080: free space in the application queue smaller than the frame | agrees |
| 15 | B6: code 0x08 busy, message stored anyway if it fitted | 0x706C: the message is queued first, then code 1 or 0x10 is replaced by 8 if the busy flag is set. A poll is answered with code 8 and no data while busy (0x5B04) | agrees |
| 16 | B11.5: "what sets the busy flag? Nothing in the switch does" | The module application does, 0x524A: set while keyboard or mouse output to the server side has been waiting more than 12 ticks, cleared otherwise | answers an open point |
| 17 | B6: data to the broadcast address is never acknowledged | 0x708A | agrees |
| 18 | B7: one sequence counter; a reply carries the number of the frame it answers, including data sent in answer to a poll | 0x8C8B stores the received number; acknowledges and poll replies are built from it | agrees |
| 19 | B7: same number twice in a row on a non-acknowledge frame is a retransmission: data gets code 0x02, a repeated poll gets the previous reply again | 0x8D05 and the duplicate branch of 0x5B04 (rewinds the transmit queue to the saved frame start). One detail: the module exempts every frame with bit 7 of b0 set, so out-of-band frames are never treated as duplicates either | agrees, with that detail |
| 20 | B7: a number that is neither the same nor the next is adopted; zero is skipped | 0x8CC2 | agrees |
| 21 | B5: out-of-band 0x04, broadcast, "who is there"; identity reply b3 = 9, b4 = 0x14, b5..b12 = 8-byte ID, b2 = own address or 0xFF | 0x5F2B. The ID comes from XDATA 0x022E (0xA3F5) | agrees |
| 22 | B5: "if the query was a broadcast and the unit has no address, delay the reply; otherwise the reply goes out at once" | Unaddressed and broadcast: delayed reply. Addressed to me: immediate reply. **Broadcast while I have an address: no reply at all** (0x609E requires b1 = own address) | disagrees on the third case |
| 23 | B5, B8: random delay 0 to 20 ticks, from an 8-bit shift register, scaled by 2/25 | random byte x 5 / 255, so 0 to 5 ticks (0x6042). The random byte (XDATA 0x01DD) is a shift register stepped in the main loop (0x51C9) | disagrees on the range. In time: 0 to 20 ms here against 0 to 100 ms in the switch's code |
| 24 | B5: while waiting, any byte seen on the line abandons the reply | 0x64A7. Done by setting the "last byte" stamp 56 ticks into the future when the wait starts; the serial handler overwrites it with the current tick on any byte | agrees |
| 25 | B5: out-of-band 0x08, b5 = new address, b6..b13 = ID; if the ID is mine take the address and reply code 1 | 0x6142: compares 8 bytes at b6 with its ID (0x99FC), takes b5, sets flags 0x80 and 0x40, replies code 1. No range check on the address | agrees |
| 26 | B5: out-of-band 0x05: reply code 1 | 0x60BF: the reply carries code **0x10** | disagrees (the switch never sends it) |
| 27 | B5, M3: out-of-band 0x09: "what does a module do with it?" | Nothing. 0x5EC0 handles 0x04, 0x05 and 0x08 only | answers an open point: ignored by this firmware |
| 28 | B8: slave drops an assigned address after 200 ticks (1 s) without a poll | 250 ticks in 0x62F6, which is 1 s at 4 ms; stretched to about 7 s by the application (section 3) | agrees on the rule and on 1 s; the tick count and the stretch are new |
| 29 | B8: the master acknowledges nothing special after a poll reply; "acknowledge every data frame the module returns" (B10) | The module waits 190 ticks for that acknowledge. Any valid frame addressed to it ends the wait. If nothing arrives it treats the link as lost and resets to address 0xFF (0x6449, 0xA496) | agrees, and makes the requirement firm |
| 30 | B3, B4, M1: data frames from the switch carry source 0x8F; BDTP's own frames carry 0x7F; why? | The module sends every upper-layer message to destination 0x8F with its own address as source (0x7F3E, 0x9647), whatever the source of the request was. BDTP acknowledges go back to the source of the frame they answer. So 0x8F is the fixed address of the switch's application layer | answers an open point |
| 31 | B4: module addresses are 0x50 + i | The module refuses to send any upper-layer message while its address is 0xFF or below 0x50 (0xA161). Requests are still accepted and acknowledged | agrees, and adds a lower bound |
| 32 | B8: echo: does the switch hear its own transmission? | Not answerable here. The module disables its receiver while it transmits, so it does not hear itself | could not check for the switch |
| 33 | B8: tick is nominally 5 ms on the switch | Module tick is 4 ms if the bit rate is 38400 (section 2). The 1 s poll timeout matches at 250 x 4 ms and 200 x 5 ms | supports 5 ms for the switch |
| 34 | B11.8, R: bit rate and parity unknown | section 2: 38400, 8N1, with the stated caveats | new |
| 35 | B2: largest payload 252 bytes | The module's queues are 64 bytes each and the serial handler discards bytes when the raw queue is full. A frame to this module must stay under 64 bytes on the wire, escapes included | new limit |

### Messages

| # | Switch-side claim | Module-side finding | Verdict |
|---|---|---|---|
| 36 | M1: application buffer is `[dst][src][N][payload]`, payload byte 0 is the command, N counts it | 0x7E4C reads N from buffer offset 2 and the command from offset 3; replies are built the same way | agrees |
| 37 | M2: commands 0x04, 0x05, 0x06, 0x0D, 0x24, 0x25, 0x30 switch to module | The dispatch table (0x7E62) has exactly 0x04, 0x05, 0x06, 0x0D, 0x24, 0x25, 0x30, 0x40 and 0xD2. Anything else is dropped without a reply | agrees. 0x40 is new (below). 0x35, 0xB0, 0xB4 are not handled by this firmware |
| 38 | M2.3: `24 marker [mouse] [keys]`, marker high nibble x low nibble = mouse byte count | 0x836D computes exactly that product to find where the keys start | agrees |
| 39 | M2.3: key event is 2 bytes, `usage flag`, HID usage, flag 0 make, 1 break | Keys are queued as two bytes (0x83F1). 0x882E takes them as (usage, flag): for a USB target the two bytes go to the second device unchanged; for a Sun target the usage indexes a table at 0x79DC that yields Sun key codes (usage 0x04 gives 0x4D, the Sun code for A), and flag 1 sets bit 7, which is the Sun break convention | agrees, both points |
| 40 | M2.5, M7.3: "does a module refuse 0x24 until selected?" | **No.** 0x836D does not look at the select state. Keys are discarded only when the keyboard output has been stuck for more than 200 ticks (flag bit 4 of IDATA 0x0E), mouse data only when the mouse output is stuck or the previous packet is still pending | answers an open point |
| 41 | M2.3: relative mouse, 4 bytes: buttons and sign bits, X, Y, wheel nibble | Only marker high nibble 1 is processed, 4 bytes copied (0x96E9). 0x6B5B (decompiler only): byte 0 bit 4 and 5 extend X and Y to 9 bits, byte 3 low 4 bits are a signed wheel count (ignored for Sun), byte 0 is compared with the previous buttons | agrees. Buttons 4 and 5 in byte 3: could not check |
| 42 | M2.3: absolute mouse, marker 0x23, 6 bytes | Not processed: when the marker's high nibble is not 1 the mouse bytes are skipped (0x83B8). Keys after them are still taken | this firmware does not support it |
| 43 | M2.4: `25 dev op`, dev bit 0 mouse, bit 1 keyboard | 0x7E8E: bit 1 passes the rest to the keyboard command handler (0x8BBC), bit 0 to the mouse command handler (0x9B65) | agrees |
| 44 | M2.4: op 05 status request, 06 reset, `25 02 25 country` | Keyboard ops in 0x8BBC: 05 send status report, 06 reset, 25 set country code, **29 release all keys**, 07 internal timer tick. Mouse ops in 0x9B65: 05, 06, 07 | agrees; settles `25 02 29` |
| 45 | M2.4: keyboard report `25 status p0..`, p0 = 0x20, lights in p3 bits 0..2 = Scroll, Num, Caps; p4 unknown | 0x8E99 builds 7 bytes: 0x20; 2 for USB or 3 for Sun; 5 for USB or 4 for Sun; lights and 0x1F; constant 0x50; a stored byte (XDATA 0x01CA); one flag bit. Sent as `25 02` + 7 bytes, N = 9 (0x9527, 0x9610). For Sun the lights are converted to the order Scroll, Num, Caps, Compose at 0xA318 | agrees. p4 is the constant 0x50. USB light order: could not check (comes from the second device) |
| 46 | M2.4: mouse report p0 = 0x40, type in p2, flag in p5 bit 2 | 0x92AE builds 6 bytes: 0x40, 5, 0x28 for USB or 0x14 for Sun, 0, 2, 1. Sent as `25 01` + 6 bytes | agrees on layout. p5 bit 2 is never set by this firmware |
| 47 | M2.4: "this is the only thing a module sends back for keyboard input" | The only unsolicited sender is 0x9610 (the two reports above), **and it sends only while the stored select mode has both 0x20 and 0x40 set** (0x9612). Otherwise the report is silently skipped | agrees, with a condition the switch side could not see |
| 48 | M2.5: `30 mode user port channel`, reply `31 mode other result user port channel`, N = 7, other = 0xFF, result 0 | 0x8743 stores the four bytes and replies `31 mode FF 00 user port channel`. The reply is sent only when the stored cascade type (IDATA 0x0D) is 0, the plain-module case | agrees |
| 49 | M2.5: mode bits 0x20 keyboard, 0x40 mouse, 0x10 "not confirmed: video" | 0x876D, on the high nibble of mode: 0x10 or 0x70 drive P1.7 low; 0x20, 0x40, 0x60 drive it high; anything else (including 0x00, 0x30, 0x50) is stored as mode 0, drives P1.7 high and releases all keys. The low nibble is ignored | agrees; supports "0x10 = video" (section 6) |
| 50 | M2.2: `0D block` request; two trailing bytes are stack garbage | 0x738F needs N of at least 2 and reads only the block number | agrees |
| 51 | M2.2 block 0 layout | Reply `0E 00 0F`, then: 02, 0C, type code, 01, 01, 08, 01, revision, 03, 0D, 0A, three version bytes, 00. See section 5 | agrees. Fills in fields |
| 52 | M2.2 block 1 layout | Reply `0E 01 17`, then: 03, application version (4), boot version (4), application header kind+id (4), boot header kind+id (4), run state 0x80, OEM code, 4 bytes of the identity record | agrees. Fills in "not confirmed" fields |
| 53 | M2.2 block 2: 8-byte ID at offset 4 | Reply `0E 02 09 06` + ID | agrees |
| 54 | M2.2: type codes 0x0A SUN, 0x0B USB | When no identity record is stored the type is 8 + 2 for Sun or 8 + 3 for USB (0x73AC) | agrees |
| 55 | M2.1: `05 09 00 00` header: data[1] country, data[2] cascade flag, data[4] channel count | 0x8915: data = 00, keyboard country code, cascade type (0 to 6), 00, channel count if cascade type is not 0, 00, 00 | agrees |
| 56 | M2.1: `05 09 00 01` name record, 32 data bytes | 0x68CC (decompiler only): 32 bytes from non-volatile storage; if no name is stored a default is built from the ID as hex digits with a dash | agrees |
| 57 | M2.1: status code 4 "table changed" from the module, at payload offset 5 | This firmware never sends a 0x04 on its own. Where it does send one (unknown object in 0x05, refused 0x06) the code is at payload offset 4: `04 obj idxH idxL 01` | could not check; this module type does not send that event |
| 58 | M5: upgrade messages `04 .. 07`, `04 type .. 03`, `04 .. 05` | 0x7D3B (decompiler only), code at payload offset 4: 05, 07, 0B and "03 with object 1" all end in a watchdog reset; 0A loops forever | agrees. All of them restart the module |
| 59 | M2.6: `D2` rewrites identity | 0x7861: `D2 00` reads the 10-byte identity record, `D2 01` writes it, `D2 02` returns ID, header and version words | agrees. Do not send `D2 01` |

## 5. What a controller should know beyond the two notes

Commands this firmware accepts (dispatcher 0x7E4C, table at 0x7E62):

| Cmd | Handler | Reply | Side effects |
|---|---|---|---|
| 0x04 | 0x7D3B | `04 obj idx 01` or none | most codes reset the module |
| 0x05 | 0x68CC | `06 ...` or `04 obj idx 01` | none. Objects 0xF6 and 0xF7 are memory dump aids (32 bytes of RAM, 16 bytes of non-volatile storage) |
| 0x06 | 0x8560 | `07 ...` or `04 ...` | object 9 writes non-volatile storage |
| 0x0D | 0x738F | `0E block len ...` for blocks 0, 1, 2; nothing for others | none |
| 0x24 | 0x836D | none | keys and mouse to the server |
| 0x25 | 0x7E8E | none directly | see rows 43 to 47 |
| 0x30 | 0x8743 | `31 ...` | video enable pin, key release |
| **0x40** | 0x7EF9 | none | **immediate reset** through the watchdog. Not mentioned on the switch side. Do not send |
| 0xD2 | 0x7861 | `D2 ...` | sub-command 1 writes non-volatile storage |

To stay clear of anything that restarts or rewrites the module: never send
0x04, 0x06, 0x40 or 0xD2.

System information, block 0, offsets from the `0E` byte, as this firmware
fills them (0x73CB):

| Off | Value | Meaning |
|---|---|---|
| 3 | 0x02 | constant |
| 4 | 0x0C | device class (the switch tests for 0x10 and 0x11) |
| 5 | type code | from the identity record, or 0x0A / 0x0B |
| 6 to 9 | 01 01 08 01 | constants |
| 10 | revision | version byte 0 reported by the second device, plus 10 on processor variant 0x42 |
| 11 | 0x03 | number of blocks |
| 12, 13 | 0D 0A | constants |
| 14 to 16 | version | the three version bytes reported by the second device (byte 0 again with the +10 rule) |
| 17 | 0x00 | |

So the "revision" and the 32-bit "version" that the switch shows from block 0
describe the keyboard/mouse device behind this processor, not this firmware.

Keyboard path limits: the key queue (XDATA 0x0000) is 8 bytes, so at most
three key events can wait; an event that does not fit is dropped without any
indication other than the BDTP busy code that follows 48 ms later. One mouse
packet can be pending; a second one arriving before it is consumed is dropped.

Sun key emulation: when a per-keyboard mode byte is 1 (XDATA 0x01D0), 17 keys
are replaced before translation (table at 0x79BA): F1 to F12 and five keypad
keys become the Sun-specific keys (Stop, Again, Props, Undo, Front, Copy,
Open, Paste, Find, Cut, Power, Meta, Help, Mute, Compose, volume down and up).
Not confirmed: what switches that mode on.

## 6. USB, the second device, video

### No USB controller in this processor

Every special-function register the application and boot loader touch is
accounted for in section 7; none is a USB register, and there is no external
bus access above the on-chip RAM. Instead the firmware drives a 4-bit
parallel port with a two-wire handshake:

| Pin | Use | Where |
|---|---|---|
| P0.0 to P0.3 | data nibble, both directions | 0xA093 (write), 0x943A (read) |
| P1.2 | strobe from this processor | same |
| P1.1 | acknowledge from the other device | same |
| P1.0 | timer 2 clock output (1200 Hz if the link is 38400 bit/s) | 0xA611 |

On that port (0x9D97, 0xA5C7, 0xA59B, 0xA4B4, 0x9AB3): a transfer starts with
a handshake and a command nibble; bytes go low nibble first. Seen: "write"
packets introduced by nibble 7 (sub-command 2 carries one key as flag byte and
code byte), a status read (nibble 2), a register read (nibble 0xD), and a
three-byte version read (nibble 0xF).

The keyboard type byte (XDATA 0x01BA) is 3 for USB and something else for
Sun. For USB the second device receives HID usages and must be the USB
device controller. For Sun it receives finished Sun key codes, with 0x7F sent
when no key is down (0x8906). Not confirmed: what the second device is (a
second microcontroller is the obvious reading), and where the type byte comes
from. Its firmware is not among the images in `subsys.bin`, so it cannot be
upgraded from the switch and cannot be examined from this firmware file.

This corrects the implication in the task and in `notes/README.md` that the
non-standard registers might belong to a USB-capable 8051. They do not.

### Video

- **P1.7 is the only video-related output of the application.** It is driven
  low by a select whose mode has bit 4 set (0x10 or 0x70 in the high nibble),
  high by a select without it, high on release, and high when the link is
  lost (0xA496). The switch side had 0x10 as the unexplained third "what is
  connected" bit next to keyboard (0x20) and mouse (0x40). Reading: P1.7 low
  turns the module's video output onto the cable. Not confirmed: the
  polarity at the driver and what exactly the pin gates. If right, a module
  that has never been selected with bit 4 set sends no video.
- No gain, equalization or sync-encoding control was found in this firmware:
  the remaining port pins are accounted for by the serial link (P1.5, P1.6
  transmit enables), the nibble port, the I2C clock line P2.1 (left high,
  0x8ADA), and two pins that are only set once at start-up (P2.4 and P2.5 at
  0xA5EE; purpose not known).
- **DDC:** the boot loader contains a bit-banged I2C master on P2.0 (data)
  and P2.1 (clock) (start condition at 0x3FE2, byte write 0x3DB5, byte read
  0x3E1E) for a 24Cxx-style EEPROM at device address 0xA0. Routine 0x2C12
  writes a 128-byte table from code address 0x2E49 into it, 8 bytes at a
  time, reads it back and compares. The table is a valid EDID block (the
  8-byte EDID header, checksum correct, manufacturer code "AVO", monitor name
  "Smart Cable"). So the server's DDC pins see an ordinary EEPROM that the
  module's boot loader keeps loaded with a fixed EDID. Not confirmed: when
  0x2C12 is run (its one caller is at 0x3614 and was not traced), and that
  the EEPROM is wired to the VGA connector; the firmware only shows that it
  is written. The application never touches it.

## 7. Which microcontroller

`notes/README.md` says the chip is a vendor variant whose part number is
needed from an opened module. The register usage narrows it to two families,
and the firmware supports both in one image. The variant byte (IDATA 0x3D) is
chosen at 0x00A0: register 0xC0 reads 0xFF gives variant 0x81, anything else
gives 0x42.

| Register | Use in the firmware | Variant | Matches (from memory, not checked against data sheets) |
|---|---|---|---|
| 0xA6 | written 0x1E then 0xE1 to restart the watchdog | 0x81 | WDTRST of Atmel/Temic T89C51RD2 and relatives |
| 0xA7 | watchdog time-out selection | 0x81 | WDTPRG, same family |
| 0x8F bit 0 | set once at start | 0x81 | CKCON, X2 clock doubler |
| 0x8E | bit 0 set at start | both | AUXR (ALE off) |
| 0xD2, 0xD3 | on-chip EEPROM control and timing (0x97E5) | 0x81 | EECON, EETIM of T89C51RD2 |
| 0xA2 | boot loader only | 0x81 | AUXR1 |
| 0xC0 | written 0x0B, bit 1 set to restart the watchdog | 0x42 | WDTC of SST89C5x / SST89x5xRD |
| 0x85 | watchdog reload | 0x42 | WDTD, same family |
| 0xB1 to 0xB6 | flash self-programming: control, command (0x0B, 0x0E seen), address low and high, data, status (0x65D2) | 0x42 | SFCF, SFCM, SFAL, SFAH, SFDT, SFST of the SST parts |
| 0xC8 to 0xCB | timer 2 | both | standard 8052 |

So: an 8052-class part with on-chip expanded RAM, either an Atmel/Temic
T89C51RD2-type (variant 0x81, on-chip EEPROM for settings) or an SST
SST89C58-type (variant 0x42, settings kept in the small second flash block,
which is also where the ID copies at 0xF0E0 sit). No USB. Not confirmed:
exact part numbers, and which variant the test module contains. The register
named 0xAD in the README list is the timer 2 interrupt enable bit address,
not a register.

The clock doubler is only switched on for variant 0x81 while the timer
constants are common to both. If the same bit rate is to result, a variant
0x42 board needs a crystal of twice the frequency (29.4912 MHz against
14.7456 MHz). Not confirmed.

## 8. The other images, briefly

Not disassembled; from strings, vectors and constant patterns only.

| Images | What they are for |
|---|---|
| 00, 01, 02 (id 0001, 0122) | Eudora PS/2 family (types PS/2, KCO, CCO, SV1020 in the switch's table). Same BDTP constants as image 03 (250, 190, the 5/255 scaling, the +56 stamp). Timer constants are half of image 03's, see section 2 |
| 06, 07 (id 0007) | "SRIP", the serial module, 2003/2004. Image 07 contains a full-screen terminal emulator with help texts (history buffer, baud rate field). Same serial and tick reload values as image 03 |
| 08, 09 (id 0014) with bitstreams 10, 11 | "Nemo project - USB", 2004: the USB2 / PS2M module types (0x14, 0x15). Strings show USB descriptors built in firmware, mass-storage (bulk-only) emulation for virtual media, EDID configuration, an FPGA that is reset and switched between modes, and "DTP Speed Query" / "DTP Speed Select": these modules can be asked to change link speed, which is probably what the switch's `0xB0` sub-commands 0x0B/0x0C do. The 24000-count tick reload suggests a 24 MHz Cypress EZ-USB FX2-class 8051. Not confirmed |
| 12, 13 (id 001B) with bitstream 14 (id 001A) | "Pacer", type 0x1B "VMC": little-endian ARM, vector table of `ldr pc`, in-application-programming calls of the NXP LPC2000 kind. Strings show USB keyboard/mouse, virtual media, smart-card (CCID) pass-through, DDC handling with a table of EDIDs, an FPGA loaded by the boot code, and a DTP layer with test packets. Image 13 has a generic bit-rate table (100 to 921600) and a "setting UART" message, so its link speed is selectable |
| 05 | Xilinx bitstream with a header that does not fit the splitter's fields (the "id" and "kind" printed for it are not meaningful). Not identified |

For this project only the Eudora behavior matters: the test module reports
application 02.00.03.04, which is image 03. Eudora firmware has no speed
negotiation: the serial set-up is done once with constants.

## 9. Still unconfirmed

1. The absolute bit rate (38400 by three indirect arguments; no measurement).
2. Data sheet facts quoted from memory: the meaning of register 0xD3, the
   clock-doubler bit, the timer 2 clock-out formula, the SST register names.
3. What P1.5 and P1.6 enable (two transmit-enable pins), what P1.7 gates, and
   the line levels. Firmware cannot show these.
4. The identity and firmware of the second device that does USB or Sun.
5. When the boot loader rewrites the EDID EEPROM.
6. The boot loader's own command set (it has the same BDTP code and
   constants; its upper layer was not read). Relevant only for upgrades.
7. The cascade-related paths in the application (IDATA 0x0C, 0x0D, the
   address 0x4F written at 0xA156) were not followed.
8. Row 57: the "table changed" event layout, which this module type does not send.
9. The first 0x1FF0 bytes of the boot image (presumed reloader).
