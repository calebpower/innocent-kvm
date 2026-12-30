# Messages carried over BDTP between the switch and its server modules

Project issue #2. Firmware 3.7.1.23, `main_app`. Static analysis only: nothing
here has been seen on a wire. All addresses are `main_app` addresses.

Scope: the layer above BDTP (what a replacement controller has to say to an IQ
module, "RIP" in Avocent's naming). The BDTP frame itself (control byte,
acknowledgements, bus arbitration) belongs to issue #1. Where discovery and
keep-alive turn out to be done by BDTP-level frames rather than by upper-layer
messages, this note says so and gives only what the upper layer's callbacks show.

## How this was established

- Decompiled every function in `0x10052000..0x10098000` (the "main board" code)
  and `0x1003c000..0x1004b800` (the `rcm*` code on the network side) with Ghidra,
  plus a call graph of the whole program. Output is in
  `notes/decomp/rip-messages/` (git-ignored).
- Started from the two routines that touch BDTP: send at `0x100673b4`
  (it prints "BDTP_Send() bad message bSize") with its one-line wrapper
  `0x10067644`, and receive at `0x100674b4`. Read all 43 callers of the send
  wrapper and the receive dispatcher `0x1007c790`.
- Source file names come from assertion strings. The relevant ones are
  `hal/bdtpapp.c` (glue to BDTP), `ARI_API.c` and `ARI_Task.c` (per-port state),
  `RIP.c` (receive side, not mentioned in `notes/README.md`), `RIP_Task.c`
  (per-module state machine), `hal/network.c` (the same message format used
  inside the box), `user_mod.c` (keyboard and mouse routing), `ACI_Client.c`
  (cascaded Avocent switches, not covered here).
- Two tables were read as raw bytes from the ELF: the module type table at
  `0x1011ccf4` and the local keyboard key map at `0x101a331c`.

"Verified" below means: read in the decompiled code of the function named.

## 1. Where the upper-layer payload starts

Assumption, stated explicitly: a decoded BDTP frame (after removing leader,
escapes, checksum and trailer) is

    [0] control   [1] destination   [2] source   [3] length N   [4 .. 4+N-1] payload

The application buffer handed to and from BDTP is the same thing without the
control byte: `[dst][src][N][payload...]`.

Evidence (verified):

- Send `0x100673b4(size, buf, port, word)`: rejects the message unless
  `size == buf[2] + 3`.
- Receive `0x100674b4`: returns `[dst][src][N]` then N bytes, and the caller
  `0x10053a54` asserts `returned == buf[2] + 3`.
- The BDTP packet handler at `0x10068038` checks `received count == frame[3] + 4`
  and queues the frame from offset 1 for the application.
- Receive dispatch looks the module up by `buf[1]` (source) and every sender
  puts the module address in `buf[0]`.

**All layouts below are offsets from the start of the upper-layer payload**
(decoded frame offset 4, application buffer offset 3). Payload byte 0 is the
command code. N counts the command byte and its arguments. Multi-byte integers
are big-endian (helpers `0x10056d9c`, `0x10056dd8`, `0x10057278`, `0x10057338`).

Addresses seen (verified in the senders):

| Address | Used as |
|---|---|
| `0x8F` | source of every upper-layer message the switch sends to a module |
| `0x50 + n` | module addresses; the switch owns a pool per port, set up at `0x1007e134` (n = 0 .. number of module records per port, minus 1) |
| `0x80` | broadcast destination, only in BDTP-level frames |
| `0x7F` | initial "own address" of each port structure (`0x1005322c`), used as source in BDTP-level frames; a device announcing itself from `0x7F` is treated as a cascaded switch, not a module (`0x1005e000`) |
| `0xFF` | "no address yet" |
| `0x40`, `0x41`, `0x10..0x17` | not on the wire: the same message format is used on an internal queue between the network side (`rcm*`) and the main-board code |

Not confirmed: why upper-layer messages carry source `0x8F` while BDTP-level
frames carry the port's own address byte (`0x7F` at start-up). Nothing was found
that rewrites the port address to `0x8F`. Issue #1 should settle this.

Side note for issue #1: the wrap routine at `0x100688c0` escapes every byte in
`0x9A..0x9D` (the test is "byte + 0x66 < 4"), which is four values, not the
three listed in `notes/README.md`.

## 2. Message set

Direction: S>M switch to module, M>S module to switch.

### 2.1 Generic object transfer (commands 0x04 to 0x07)

The same four commands are used for tables, names and firmware files. An
"object" byte selects what is being transferred and a 16-bit index selects the
record or block.

| Cmd | Dir | Payload | Meaning |
|---|---|---|---|
| `0x05` | S>M | `05 obj idxH idxL` | read record `idx` of object `obj` (`0x1007ff84`) |
| `0x06` | M>S | `06 obj idxH idxL data...` | record contents (handled at `0x1007d434`) |
| `0x06` | S>M | `06 obj idxH idxL data...` | write a record (`0x1007ec58`, `0x10080040`) or send a firmware block (`0x100804dc`) |
| `0x07` | M>S | `07 obj idxH idxL` | write acknowledged (`0x1007d868`) |
| `0x04` | both | `04 obj idxH idxL code` | status or event for an object (`0x10080444` sends, `0x1007c790` receives) |
| `0x05` | M>S | `05 fileType blkH blkL` | during an upgrade only: the module asks for firmware block `blk` |

Object `0x09` is the module's device table:

- Index 0, 7 data bytes (the reply has N = 0x0B). Verified uses at
  `0x1007d434`: data[1] is the keyboard country code the module holds, data[2]
  is non-zero when a cascaded switch sits behind the module, data[4] is that
  switch's channel count. Not confirmed: data[0], [3], [5], [6].
- Index 1 and up, 32 data bytes (the reply has N = 0x24): starts with the server
  name, NUL-terminated, at most 15 characters plus NUL (`0x1006b184`). For a
  plain module only index 1 exists. Not confirmed: the other 16 bytes.
- Writing a name: `06 09 idxH idxL` followed by 16 bytes, N = 0x14
  (`0x10080040`). This is stored in the module.

Status codes seen in command `0x04`:

| Code | Dir | Seen with | Meaning |
|---|---|---|---|
| 0 | S>M | file types 1, 2 | transfer complete |
| 3 | S>M | file types 1, 2 | initiate update |
| 4 | M>S | object 9 | table changed; the switch re-reads the names (`0x1007c790` sets task 0x40). The test is "payload byte 1 = 9 and payload byte 5 = 4", one byte later than where the switch puts the code in its own `0x04` messages. Not confirmed: the module's exact layout |
| 5 | S>M | file type 1 | sent after the last block; the module then drops off the bus |
| 7 | S>M | file type 0 | restart into the boot loader |
| 8 | (internal) | | transfer failed |

### 2.2 System information (commands 0x0D, 0x0E)

| Cmd | Dir | Payload |
|---|---|---|
| `0x0D` | S>M | `0D block xx xx`, N = 4. Only the block number is set; the last two bytes are whatever was on the stack (`0x1007fef0`) |
| `0x0E` | M>S | `0E block len ...` (`0x1007cc3c`). `len` behaves as "bytes that follow this byte" |

Reply layouts (offsets from the `0E` byte; verified at `0x1007cc3c` unless marked):

Block 0:

| Off | Size | Field |
|---|---|---|
| 1 | 1 | 0 |
| 2 | 1 | length |
| 3 | 1 | not used by the switch |
| 4 | 1 | device class; `0x10` or `0x11` means "this is a switch, not a module" and the port is handed to the ACI code |
| 5 | 1 | module type code (table below); `0xFF` is read as 1 |
| 6 | 4 | copied, not used |
| 10 | 1 | a revision byte, shown by the network side as a version (Not confirmed: hardware revision) |
| 11 | 1 | number of system-information blocks (at most 4) |
| 12 | 2 | present when length > 0x0E; not used |
| 14 | 4 | present when length > 0x0E; a version number passed on to the network side |
| 18 | 2 | present when length > 0x10; not used |

Block 1:

| Off | Size | Field |
|---|---|---|
| 1 | 1 | 1 |
| 2 | 1 | length |
| 3 | 1 | not used by the switch |
| 4 | 4 | application version. Compared with the bundled application image at `0x1007d348` |
| 8 | 4 | boot loader version. Compared with the bundled boot image in the upgrade task |
| 12 | 4 | Not confirmed |
| 16 | 4 | Not confirmed (one value, `0x06930119`, forces the type code to 0) |
| 20 | 1 | run state: `0x80` when the application is running. Any other value makes the switch start a firmware download on its own |
| 21 | 1 | OEM code, present when length > 0x16 |
| 22 | 4 | present when length > 0x16; Not confirmed |

Block 2: `0E 02 len xx` followed by the 8-byte EID at offset 4. Receiving it
ends the system-information task. The switch does not store this copy; the EID
it uses came from the BDTP-level announcement.

Block 3 (only when block 0 says there are 4 blocks): two 32-bit values at
offsets 6 and 10. The first is compared with the bundled FPGA image version.

Request order (verified, `0x1007e5c0` and the "next index" writes in
`0x1007cc3c`): 0, 1, then the highest block number, then 2.

Versions look like one byte per field (the network side prints `%02ld.%02ld.%02ld`).

EID: 8 bytes, printed as hex in the form `XXXXXX-XXXXXX-XXXX`. The example
`520307-061544` is the first six bytes.

Module type codes (table at `0x1011ccf4`, 0x2C bytes per entry: code, name,
three image identifiers, a mapped code). The low 16 bits of the image
identifiers are the "target id" values of `subsys.bin`:

| Code | Name in firmware | subsys target id |
|---|---|---|
| 0x01 (also 0x09) | PS/2 | 0001 |
| 0x02 (0x0A) | SUN | 0002 |
| 0x03 (0x0B) | USB | 0002 |
| 0x04 (0x0C) | KCO | 0001 |
| 0x05 (0x0D) | CCO | 0001 |
| 0x06 (0x0E) | CMC | 0006 |
| 0x07 | SRL (serial) | 0007 |
| 0x08 (0x0F) | UCO | 0002 |
| 0x10, 0x11 | LCAC PS2, LCAC USB | none |
| 0x12, 0x13 | QGlacierA, QGlacierD | none |
| 0x14 | USB2 | 0014 |
| 0x15 | PS2M | 0014 |
| 0x16 | SV1020 | 0001 |
| 0x1B | VMC | 001B |

### 2.3 Keyboard and mouse data (command 0x24)

Built at `0x100623e8` (live input) and `0x10062638` (stored key macros). S>M
only, sent to the module currently selected on the port.

    24  marker  [mouse bytes]  [keyboard bytes]

- `marker`: `0x00` no mouse data, `0x14` four mouse bytes follow (relative),
  `0x23` six mouse bytes follow (absolute). The network side decodes the marker
  as (high nibble) x (low nibble) = byte count (`0x10092ec0`).
- Keyboard bytes: zero or one key event in a live message; one or two in a
  macro message.

**Key event, 2 bytes: `usage flag`.**

- `usage` is a USB HID keyboard usage code. Verified three ways: the hot-key
  detector at `0x100940bc` tests for 0xE0..0xE7 (modifiers) and 0x46 (Print
  Screen); the local keyboard thread maps Linux key codes through the table at
  `0x101a331c`, whose entries are HID usages (Esc to 0x29, "1" to 0x1E, A to
  0x04); and the remote path copies the two bytes of the viewer's key message
  unchanged (`0x10006c30` to `0x1003ebfc` to `0x10092ec0`).
- `flag`: 0 = make, 1 = break. Verified on the local keyboard path
  (`0x100528a4` queues code + 0x100 on release, `0x10052294` splits that into
  the two bytes). Typematic repeats are sent as further make events.
- So the module link carries the same representation as the remote-viewer
  protocol. There is no scan-code translation in the switch; that must happen
  in the module.
- Not confirmed: that the viewer's own flag uses the same polarity (it is
  passed through untouched, so if it differed the two paths would disagree).

**Relative mouse, 4 bytes** (builders `0x1003d2b0`, `0x1003d528`, `0x1005213c`;
merge and split at `0x10062ae0`, `0x10062c30`, `0x10062cc8`, `0x10060714`).
This is a PS/2 "IntelliMouse Explorer" style packet, not the viewer's 16-bit form:

| Byte | Bits |
|---|---|
| 0 | bits 0..2 buttons 1..3, bit 3 always 1, bit 4 X sign, bit 5 Y sign |
| 1 | X movement, low 8 bits of a 9-bit two's complement value, clamped to +/-127 per packet |
| 2 | Y movement, same; positive is up (the absolute-to-relative code negates the screen delta) |
| 3 | bits 0..3 wheel (4-bit two's complement, +/-7 or +/-15 depending on the source), bit 4 button 4, bit 5 button 5 |

A movement byte of `0xAA` is never sent: `0x10062e60` sends `0xAB` and
subtracts the extra count from the next packet (the builders also avoid it).
Larger movements are split over several packets.

**Absolute mouse, 6 bytes** (`0x1003d2b0`):

| Byte | Content |
|---|---|
| 0 | buttons, 5 bits |
| 1, 2 | X, 15 bits, high byte first: `x * 32768 / width` |
| 3, 4 | Y, same with height |
| 5 | wheel, negated |

Absolute packets are produced only when two per-session flags are set on the
network side. Not confirmed: exactly which module report sets them (the mouse
parameter report in 2.4 carries a candidate bit).

### 2.4 Keyboard and mouse parameters (command 0x25)

| Dir | Payload | Function |
|---|---|---|
| S>M | `25 dev op` | `0x100622d4` |
| S>M | `25 02 25 country` | set keyboard country code, `0x1008070c` |
| M>S | `25 status p0 p1 p2 p3 p4 p5 ...` | `0x100930bc` |

Requests seen: `dev op` = `01 05` ("mouse parameter request"), `03 05`
("keyboard LED status request"), `03 06` (reset, sent as "mouse reset" and when
a user asks to re-initialize keyboard and mouse), `02 29` (sent from the
keyboard path, purpose not confirmed). Reading `dev` as bit 0 mouse, bit 1
keyboard fits all of them. Not confirmed beyond that.

Replies: `status` bit 1 = keyboard block, bit 0 = mouse block.

- Keyboard block (`0x1007a194`, `0x10052ff8`): `p0 = 0x20` is the LED report,
  **LED state in `p3` bits 0..2: bit 0 Scroll Lock, bit 1 Num Lock, bit 2 Caps
  Lock** (the bit order is confirmed by the debug print at `0x1005d3c4` and by
  `0x1004fcb4`, which forwards it to the viewer). `p4` is stored but its
  meaning is not confirmed. `p0 = 0x06` means the keyboard was reset.
- Mouse block (`0x1007af9c`): `p0 = 0x40` carries the mouse type in `p2`, a
  value in `p4`, and a flag in `p5` bit 2. `p0 = 0x06` reset, `p0 = 0x01`
  another state change. Not confirmed: the meanings.

This is the only thing a module sends back for keyboard input. There is no
per-key reply above the BDTP acknowledgement.

### 2.5 Selecting and releasing (commands 0x30, 0x31)

| Cmd | Dir | Payload | Function |
|---|---|---|---|
| `0x30` | S>M | `30 mode user port channel`, N = 5 | `0x100621b0` |
| `0x31` | M>S | `31 mode other result user port channel`, N = 7 | `0x1007df38`, then `0x10095264` |

- Select: `mode` non-zero. Bits 4..6 say what is connected: 0x20 must be set
  for the switch to forward keys and 0x40 for mouse data (`0x100925f0`,
  `0x100923b0`); 0x10 is the remaining one (Not confirmed: video). Bits 0..1:
  1 = preempt, 2 = cooperative/shared. The network side sends `0x71` or `0x72`
  normally and `0x13` for one session type (`0x1003d9d0`).
- Release: `mode` = 0, same message (`0x1003edfc`, `0x1005e978`). If a stored
  "exit macro" exists for the channel it is typed first as `0x24` messages.
- `user` is the switch's user index, `port` the switch port, `channel` the
  channel behind a cascaded switch (0 for a plain module).
- The module answers `0x31` with a result byte; 0 is the success case in
  `0x10095264`, which updates the user's connection state from it. Not
  confirmed: the other result values and the `other` byte (0xFF when unused).
- After a module drops off and returns while selected, the switch sends the
  select again (task 0x10 in `0x1007e1f8`).

Not confirmed: whether a module refuses `0x24` data until it has been selected.
Only the module firmware can answer that.

### 2.6 Other commands seen, not needed by a minimal controller

| Cmd | Dir | Payload | Notes |
|---|---|---|---|
| `0x26` | M>S | `26 EF 30 flags value`, N = 5 | updates a per-channel bit mask for cascaded devices (`0x1007de5c`). Not confirmed |
| `0x35` | S>M | `35 00 05 00` | sent once to types 0x14, 0x15, 0x1B when the application is running (`0x10080950`). Not confirmed |
| `0xB0` | both | S>M `B0 sub [value]` | sub 0x0B/0x0D query, 0x0C/0x0E set (`0x100807a8` and three siblings). In replies the sub-code is at payload offset 2 and the value at offset 4. 0x0D is "VMC_CONFIG_QUERY" by its debug string; 0x0B is the USB speed mode by the way the result is used |
| `0xB4` | S>M | `B4 sub ...` | smart-card pass-through (`0x100871fc` and five siblings). These put `0x8F` in the destination position and the module address in the source position, the reverse of every other sender. Not confirmed whether that is a firmware bug or intended |
| `0xD2` | both | `D2 01 ...`, `D2 00` | rewrites the module's OEM and type identity (`0x100805f0`, `0x100806b8`). Do not send |

## 3. Discovery

Discovery is mostly BDTP-level (out-of-band frames, control byte top bits
`11`), seen here through the `hal/bdtpapp.c` callbacks. Issue #1 is
authoritative for the frame details.

1. While no user is connected on a port, every 200 ticks the port raises task
   0x40 (`0x1005e624`), which makes BDTP send a broadcast out-of-band frame of
   type 4 (`0x100536a0`): destination `0x80`, one payload byte `04`.
2. A device answers with out-of-band type `0x14` followed by its 8-byte EID
   (the switch's own device-side code at `0x10068484` does the same, with a
   random delay when it has no address yet).
3. `0x10053d68` passes source address and EID to `0x1005e000`, which finds or
   allocates a module record (address `0x50 + n`) and queues tasks.
4. Task 1 (`0x10053d4c`, then `0x100536a0`): broadcast out-of-band type 8,
   payload `08 newAddress EID[8]` (N = 10). The device with that EID adopts
   the address.
5. Task 2: out-of-band type 9 to the new address. Not confirmed: its purpose.
6. Upper layer, in this order (`0x1007c468` priorities): system information
   (2.2), then `05 09 00 00` (device table header), then `05 09 00 01` (name).
   If the country code in the header differs from the switch's setting, the
   switch sends `25 02 25 country`.
7. Results are pushed to the network side as internal messages (object 0x20
   "RipTable", object 9 "ServerTable": `0x10080138`, `0x100802f0`).

What the switch ends up knowing per module: EID (from step 2), address, type
code, boot and application versions, OEM code, run state, name, and whether a
cascaded switch is behind it.

## 4. Status and keep-alive

There is no upper-layer keep-alive message. Verified:

- Every 20 ticks a port with at least one known module raises task 0x10
  (`0x1005e70c`); BDTP then sends a query frame (control top bits `01`, no
  payload) to the address chosen by `0x1005de80`. The choice rotates over four
  slots: selected module, module with a request outstanding, selected module,
  next module in the list.
- A query that is not answered within 200 ticks is counted against the module
  (`0x10053b98`, `0x100608b0`). More than 5 misses takes it offline
  (`0x1005ffe0`). The counters are cleared every 12000 ticks (`0x1005dbe0`).
- Each upper-layer request has its own timeout of 1000 ticks in `RIP_Task.c`
  (6000 and 1800 in the upgrade task).
- Module-originated messages (0x25 reports, the object 9 "changed" event,
  0x31) are collected by the same queries.

Not confirmed: the tick length. The tick counter is advanced from the
`/dev/avctgpt` timer with a parameter of 5 (`0x10070760`), so 5 ms is the
likely value: poll every 100 ms, miss timeout 1 s.

## 5. Firmware upgrade: what to avoid

The upgrade task is `0x1007f0c8`. The messages are:

- `04 00 00 00 07`: restart into the boot loader.
- `04 type 00 00 03`: initiate update (type 1 firmware, 2 FPGA).
- module asks `05 type blkH blkL`; switch answers
  `06 type blkH blkL data` with 0x20, 0x40 or 0x80 data bytes. One mode sends
  blocks of `0xFF` (an erase pass).
- `04 type 00 00 00` complete, then `04 01 00 00 05`.
- `D2 ...` identity rewrite (2.6).

A controller that never sends command `0x04`, never sends `0x06` with object
1 or 2, and never sends `0xD2` cannot start any of this. Writes with object 9
(names, cascade channel count) are not firmware but are stored in the module.

Worth knowing: the stock switch starts this by itself. After block 2 of the
system information it begins a download if the module reports it is not
running its application, or if the application version differs from the image
bundled in the switch (`0x1007cc3c`, `0x1007d348`). Not confirmed: whether a
user setting gates the second case.

## 6. What a minimal controller needs

(a) Find a module:
- BDTP out-of-band type 4 broadcast, read the type `0x14` answer (EID),
  assign an address with type 8.
- `0D 00`, `0D 01`, `0D 02` to learn type, versions and run state (optional
  for typing, needed to know what is attached).
- `05 09 00 01` for the name (optional).

(b) Keep it alive: BDTP query frames to its address about every 20 ticks.
Nothing at the upper layer.

(c) Type a key:
- `30 72 user port 00` once (assumed needed, see 2.5), expect `31 ...` with
  result 0.
- `24 00 usage 00` for make, `24 00 usage 01` for break.
- LEDs arrive as `25 02 20 xx xx leds ...`, or ask with `25 03 05`.

(d) Move the mouse:
- relative: `24 14 b0 dx dy b3` as in 2.3.
- absolute: `24 23 buttons xH xL yH yL wheel`, only if the module accepts it.

Release with `30 00 user port 00`.

## 7. Still unconfirmed

1. Everything, on a wire. No capture exists yet.
2. Tick length (5 ms assumed).
3. Whether a module needs `0x30` before it accepts `0x24`, and what it does
   with the `user` and `port` bytes.
4. Key flag polarity on the remote path; meaning of request `25 02 29`.
5. Fields marked "Not confirmed" in the system information blocks, the device
   table header and the 32-byte name record.
6. Which module report enables absolute mouse packets.
7. Commands 0x26, 0x35, 0xB0 and out-of-band type 9.
8. Source address `0x8F` versus the port's own address in BDTP-level frames,
   and the reversed address order in the `0xB4` senders.
9. The 16-bit value that `0x100673b4` queues ahead of each message (600 in the
   one direct caller). It is consumed inside BDTP.
10. Whether SUN and serial (SRL) modules take the same `0x24` content. The
    switch-side senders do not branch on module type, so the switch sends the
    same bytes to all of them.
