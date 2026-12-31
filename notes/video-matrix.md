# How the video matrix is switched

> A later reading ([video-path.md](video-path.md)) found that offset 0x42 of the
> video FPGA's window is the second video FPGA's version register, which makes
> the pairing of labels and values on the version screen described below
> doubtful. Not resolved.

Project issue #3. Firmware 3.7.1.23, `main_app`, static analysis only. Nothing
here has been tried on hardware. Addresses are virtual addresses in `main_app`.

## Short answer

- The matrix is not an FPGA. It is one or more parts that the firmware's own
  debug messages call "Intersil" (`Intersil[part][register] = value`). Each part
  has four 16-to-1 input selectors and sixteen 4-bit registers.
- The parts are written through the **UART FPGA** (physical 0x40000000), one
  16-bit register per part. Each write carries one byte: register number in the
  high nibble, 4 bits of data in the low nibble.
- To put port N on an output, three such bytes are written: select the port,
  route the selector to the output, turn the selector on. Details below.
- No kernel module is involved. All writes go through the `/dev/mem` mapping.
- The label "Matrix FPGA:" on the on-screen version page almost certainly shows
  the UART FPGA's version register (see "The Matrix FPGA string").

## Where the registers are

`map_uart` at `0x10037bc8` maps physical 0x40000000. The function at
`0x100706c4` stores that base in the global at `0x101c52bc`, which every
function in `hal/video_switch.c` uses. All registers are 16 bits, big-endian;
only the low byte is used.

| UART FPGA offset | Name in debug strings | Use |
|---|---|---|
| 0x340 | `dVIDEO_MUX_1`, "part 0" | command byte to Intersil part 0 |
| 0x342 | `dVIDEO_MUX_2`, "part 1" | command byte to Intersil part 1 (not reached on a 16-port, 4-channel unit, see below) |
| 0x350, 0x352 | parts 2 and 3 | only in the register-D helpers; unused here |
| 0x344 | `CYA_Image` | three control bits, see below |
| 0x3a0 | version | shown on screen as the "Matrix FPGA" version (inferred) |

This adds to the UART FPGA table in `notes/README.md`, which stops at 0x320
and resumes at 0x3a0.

Verified by: reading every function between `0x1005ab2c` and `0x1005ccd8`,
and listing every reference to the global at `0x101c52bc` (Ghidra reference
list). Offsets 0x340, 0x342, 0x344, 0x350, 0x352 are touched only by
`hal/video_switch.c` code.

## The command byte

    byte = (register << 4) | data        register 0..15, data 0..15

The firmware keeps a shadow copy of all 16 registers for each part: part 0 at
`0x101a3496`, part 1 at `0x101a34a6`, 16 bytes each. Their initial contents in
the data section are `00 10 20 ... f0`, which confirms the nibble split. Two
more bytes in front, at `0x101a3494` and `0x101a3495`, hold register 4 for
part 0 and part 1 and start as 0x40.

After every write the code calls the delay function at `0x10045f00` with
argument 1. It busy-waits on the CPU timebase, divided by 266, so the unit is
probably one microsecond. Not confirmed: the timebase frequency was not checked.

Registers as the firmware uses them (my names, from the debug strings):

| Reg | Value at start-up | Meaning |
|---|---|---|
| 0..3 | 0x00, 0x11, 0x22, 0x33 (part 1: 0x04, 0x15, 0x26, 0x37) | input selector k (k = register number): data = port 0..15. At start-up each selector is parked on a different port. |
| 4 | 0x40 | selector enable mask: bit k turns selector k on. Strings: `Sw1_Mux_Enable`, `Sw2_Mux_Enable`. |
| 5 | 0x50 | written once as zero, never again |
| 6 | not written | |
| 7 | 0x7f | written once, never again |
| 8..B | 0x80, 0x90, 0xa0, 0xb0 | output k (k = register minus 8), the feed to one digitizer channel: data 0 = off, data `0b11kk` = on. Only ever written with its own k in the low two bits. |
| C | 0xcd (part 1: 0xc0) | the local console output: data `0b11kk` = show selector k; 0 = off |
| D | bit 0 and bit 1 cleared at start-up | bit 0 "AutoCal", bit 1 "Toggle", bit 2 "Transparent" |
| E | 0xef | written once, never again |
| F | not written | |

Start-up sequence: `0x1005c1b0`, called once from the main board thread at
`0x10070a40`. Order for part 0: register D twice (clear bit 0, then bit 1),
then 0, 1, 2, 3, 4, 5, 7, 8, 9, A, B, C, E with the values in the table. Then
the same for part 1.

Not confirmed: what the two high data bits in registers 8..C mean (enable bits,
or a wider source field), and what registers 5, 7 and E do. The firmware only
writes constants there.

## Users, video channels and selectors

- **User**: 0..4. A user is "local" (the console on the switch) or "network"
  (a remote session); `0x10093aa0` tests the local flag, `0x10093424` the
  network flag, both in a per-user table at `0x10224628` (0x28 bytes each).
  In practice user 0 is the local console and users 1..4 are remote sessions.
- **Video channel**: 0..3 (`dMAX_VIDEO_CHANNELS` is 4). A network user always
  gets channel = user minus 1 (`0x10093460`). The local user gets the lowest
  channel that is free (`0x1005b5f0`), searching channels 0 to count minus 1,
  where the count comes from `0x100549e4` (see "Model differences").
- **Selector k** on the chip. The channel-to-selector mapping is fixed in the
  switch statement of the connect function:

  | Video channel | Selector k | Port register | Output register | Enable bit in reg 4 |
  |---|---|---|---|---|
  | 0 | 1 | 1 | 9 | 0x2 |
  | 1 | 2 | 2 | A | 0x4 |
  | 2 | 0 | 0 | 8 | 0x1 |
  | 3 | 3 | 3 | B | 0x8 |

  Channels 4..7 exist in the code with the same pattern on part 1 (offset
  0x342), but the channel number is limited to 0..3 before it gets there
  (`0x1005b7ec`), so they are unreachable in this build.

Tables: `0x10306bf8` holds two bytes per user (current channel, previous
channel; 0xff = none). `0x101c5084` holds one byte per channel (port plus 1;
0 = free).

So the structure is: 16 ports feed four selectors. Selector k feeds digitizer
output k directly (registers 8..B), and the local console output can be pointed
at any one of the four selectors (register C). A remote user therefore owns a
selector, and the local console borrows whichever selector is free, or shares
one that is already on the wanted port.

Not confirmed: which physical digitizer is behind each output register. The
code ties network user u to channel u minus 1, but the wiring from chip output
to digitizer cannot be read from firmware.

## To put port N on an output

Connect function: `VIDSW_ConnectVideo(user, port)` at `0x1005ab2c`. The channel
must have been assigned first by `0x1005b7ec` (called from the switch-request
handler in `DSR_SW.c`, `0x1006e3fc`). With `k` from the table above and all
writes to UART FPGA offset 0x340:

    # remote session on video channel c, selector k
    write (k << 4) | N               # selector k takes port N
    delay 1
    write ((8 + k) << 4) | 0xC | k   # output k on        (0x8c, 0x9d, 0xae, 0xbf)
    delay 1
    reg4 |= (1 << k)
    write 0x40 | reg4                # enable selector k

    # local console, using selector k
    clear bit 7 of OSCAR register +0x0A for that user (see below)
    write (k << 4) | N
    delay 1
    write 0xC0 | 0xC | k             # local output shows selector k  (0xcc..0xcf)
    delay 1
    reg4 |= (1 << k)
    write 0x40 | reg4

Example: remote user 1 (channel 0, selector 1) to port 5 (zero-based) writes
0x15, 0x9d, then 0x42 if nothing else was enabled.

The function does nothing if the channel is already on that port.

Disconnect: `VIDSW_DisconnectVideo(user)` at `0x1005b1ac`. It first records the
channel as the user's "previous" channel. Hardware is touched only if no other
user is still on that channel (`0x1005b8e4`):

    # remote session
    write (8 + k) << 4               # output k off        (0x80, 0x90, 0xa0, 0xb0)
    # selector and enable bit are left as they were

    # local console
    set bit 7 of OSCAR register +0x0A; write 0x0001 to UART FPGA 0x344
    reg4 &= ~(1 << k)
    write 0x40 | reg4                # selector k off; register C is left alone

A point that looks odd in the decompiler output and is not: the enable write
appears as a bare mask value, but the shadow byte starts at 0x40, so the byte
on the bus is 0x4m.

Verified by: decompiling both functions and matching every constant against
the shadow-array layout and its initial data.

## What kind of part, and what to look for on the board

- The debug strings name the vendor (Intersil) but not the part.
- From the software side the part has a 4-bit register address and 4-bit data.
  Whether the FPGA presents that as a parallel bus with a strobe, or shifts it
  out serially, cannot be seen from `main_app`: the framing is inside the UART
  FPGA bitstream, which was not analyzed. There is no bit-banging in software.
  The 1-unit delay after each write suggests the FPGA needs a short time to
  deliver each byte.
- The firmware addresses up to four parts (0x340, 0x342, 0x350, 0x352), and
  video is three signals (red, green, blue) plus sync. Not confirmed: whether
  "part 0" is one chip or a set of chips written in parallel (one per color).
- Register D has "AutoCal", "Toggle" and "Transparent" bits, and "Transparent"
  is driven from the on-screen-display code (`0x10059e08` calls `0x1005ccd8` for
  parts 0 and 1). So the part, or the FPGA logic in front of it, also takes
  part in overlaying the menu on the local console's video.

To settle it: a photograph of the main board showing the chips between the 16
RJ45 ports and the digitizer section, with markings readable. Look for Intersil
(or Elantec "EL") parts in groups of three or four, and note how many pins run
from them to the larger of the Xilinx parts. With the part number, the datasheet
register map can be compared with the table above. A logic analyzer on those
pins during a switch would show the framing; the bytes to expect are listed
above.

## What else changes on a switch

Checked in the connect and disconnect functions and their callers:

- **Blanking**: none. The three writes go out back to back; there is no mute
  or wait for vertical blanking.
- **OSCAR (on-screen display) FPGA**, physical 0x20000000. Per-user register
  blocks are set up at `0x100595c8`: +0x700 for user 0, +0x720, +0x900, +0x920.
  Bit 7 of the word at block +0x0A is cleared when a local user is connected
  (`0x100595a8`) and set when disconnected (`0x100596a4`), and set for four
  blocks at start-up (`0x1005b930`). Not confirmed: its exact meaning. It
  behaves like "no live video behind the menu".
- **`CYA_Image`, UART FPGA 0x344** (shadow at `0x101c527d`):

  | Bit | Set means | Strings |
  |---|---|---|
  | 0 | video gain adjust disabled | `Disable_Video_Gain_Adjust` / `Enable_...` |
  | 1 | background video blocked | `Block_Background_Video` / `Pass_...` |
  | 2 | sync-on-green on | `SOG_On` / `SOG_Off` |

  Bit 0 is set once at start-up (`0x1005c1b0`). A local disconnect writes the
  literal value 1. Nothing else writes this register in this build: the
  helper functions that would (`0x1005c61c` to `0x1005c7c0`), and the AutoCal
  and Toggle helpers (`0x1005c814` to `0x1005cbe4`), have no caller. I checked
  the Ghidra reference list, scanned the text section for any branch to them,
  and scanned the file for their addresses as stored pointers. The same goes
  for `OSD_Shuffle` (`0x1005bb60`) and `Port_Shuffle` (`0x1005c02c`, with
  `Change_Input_Mux` at `0x1005bec4`, which would move a parked selector off a
  port onto an unused one).
- **Gain, cable-length compensation, termination**: not controlled per switch
  from the matrix code. Gain adjust is disabled at start-up and stays so. Any
  compensation is therefore either in the IQ module, fixed, or done on the
  digitizer side (there are per-channel ADC gain and offset calibration
  strings in the video code, which is outside this topic).
- **Sync**: no separate sync routing writes. Sync appears to follow the same
  selector. The sync-on-green bit is never changed after start-up.
- **Telling the digitizer**: the matrix code does not call into the video
  (digitizer) code. Not confirmed, because the video code was not traced: the
  digitizer side appears to find the new source by itself from the sync it
  measures (strings such as "SyncState : No Sync" and the mode-detection
  messages). The layers above are told through the "SelectServerStatus" call
  at `0x10095264`.
- **When the switch happens**: not at the moment of the user's request. The
  request handler assigns the channel, the module on the port is told it is
  selected, and the connect function runs when the module's status comes back
  (`0x1005f73c`, `0x10061fc4`, `0x1006332c`). After a connect, `0x1006e348`
  connects every other user who is in the same state on that port (shared
  viewing); `0x1006e298` is the matching disconnect.

## Cascaded switches, in outline

- A port can carry a second-tier switch with up to 24 channels (the count is
  the global at `0x101c5275`, value 0x18). Status slots are indexed as
  `port * 25 + channel`, with channel 0 meaning the port itself.
- The matrix path does not change: the connect function is still called with
  only (user, port). The port's video is whatever the lower switch is sending
  up its user cable.
- What changes is the timing. In `0x1005f73c`, for a port record flagged as
  cascaded (byte +0xed, channel count at +0xee, a bit mask of selected channels
  at +0xf0), the connect function is called when the mask bit for the wanted
  channel becomes set, and the disconnect function when it clears. So the
  lower switch is asked over the data link to select its channel, and the
  local matrix follows once it reports that it has.
- The messages to the lower switch (`LocalPortCascade.c`, "C0" and "D0"
  commands) were not analyzed here.

## Model differences

- `hal/video_switch.c` never tests the model name. The strings `DSR1020`,
  `DSR2020`, `DSR4020` appear only next to SNMP object identifiers.
- The one model-dependent value is the number of video channels, the global at
  `0x101c505d`, read through `0x100549e4`. It starts as 1 (`0x100544ac`) and is
  set at `0x10054538` from a status record whose debug message calls it the
  "D-Module" record: byte 4 is the number of digital consoles.

  | Consoles reported | Channels | Presumed model |
  |---|---|---|
  | 1 | 2 | DSR1020 |
  | 2 | 3 | DSR2020 |
  | 3 | 4 | |
  | 4 | 4 | DSR4020 |
  | 8 | 8 | a larger model; would need part 1 |

  The formula is consoles plus one for the local port, at most 4. The
  local-port flag it tests (`0x101c505f` equal to 0x3c) is only ever written
  with 0x3c, so the local port always counts.
- Consequence: on a DSR4020 with all four remote sessions on different ports,
  the local console has no free selector and can only share one. On a DSR2020
  channels 0 and 1 belong to the two remote sessions and channel 2 (selector 0)
  is free for the local console.
- Not confirmed: that the smaller models have all four selectors and outputs
  populated. The code would write the same bytes either way.

## The "Matrix FPGA" string

`notes/README.md` says a "Matrix FPGA" is mentioned but never loaded, so it may
be a fixed part. The code suggests otherwise. The version screen builder at
`0x1005a5fc` formats, in this order: the application version, the video FPGA
version (`0x10059f60`), a version read from offset 0x42 of the 0x30000000
mapping (`0x1005a97c`), and the UART FPGA version from offset 0x3a0
(`0x1005a9bc`). The labels in the string table are, in the same order,
Application, Video FPGA, OSCAR FPGA, Matrix FPGA. So "Matrix FPGA" is the
user-facing name of the UART FPGA, which fits: that FPGA holds the matrix
control registers. Not confirmed: the label-to-value pairing is inferred from
order, since the labels are reached through a string table (pointer at
`0x101142ec`) and not referenced directly.

## Kernel modules

Not decompiled, because the matrix path does not go through them. From their
strings and from how `main_app` uses them: `avctdma` moves digitized video by
DMA, `avctedge` delivers external interrupts, `avctgpt` is a timer, `avctebc`
gets and sets bus timing. None has a matrix or mux function.

## Still open

1. The Intersil part number, and whether the FPGA talks to it in parallel or
   serially. Needs a board photograph, or a logic analyzer.
2. Which chip output goes to which digitizer and to the local console
   connector. Needs the board, or a test on a live unit.
3. Meaning of registers 5, 7, E and of the high data bits in 8..C. Needs the
   datasheet once the part is known.
4. Whether writing these registers from outside `main_app` is enough to switch
   video on a running unit. It should be, since the three writes are all the
   connect function does, but `main_app` keeps shadow state and will not know.
