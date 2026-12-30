# BDTP: header, acknowledgements and bus rules

Project issue #1. Firmware 3.7.1.23, `main_app`. Static analysis only: nothing
here has been seen on a wire. Every address is a function entry in `main_app`.

Method: Ghidra decompilation of the whole `bdtp.c` range (0x100673b4 to
0x10068c5c), the glue in `hal/bdtpapp.c` (0x1005322c to 0x10053f48), the byte
queue (`QUEUE.C`, 0x1007ba38 to 0x1007c2f8), and the transmit wrapper checked
instruction by instruction in the disassembly. The frame layout was read
independently from the receive path and from the transmit path and the two agree.

"Decoded frame" below means the bytes between leader and trailer after escapes
are removed, without the checksum. Byte numbers `b0, b1, ...` index the decoded frame.

## 1. Summary

    9B  b0 b1 b2 [b3 b4 ...]  checksum  9C

| Byte | Field |
|---|---|
| b0 | bits 7..6: frame type. bits 5..0: sequence number, 1 to 63 (0 only before the first frame) |
| b1 | destination address. 0x80 is broadcast |
| b2 | source address |
| b3 | payload length `n` (number of bytes that follow, not counting the checksum). Absent in a poll frame |
| b4 .. b4+n-1 | payload. For a data frame, b4 is the upper-layer message type |

Frame types (b0 & 0xC0):

| Value | Name used here | Sent by | Meaning |
|---|---|---|---|
| 0x00 | data | master, or slave in answer to a poll | carries one upper-layer message |
| 0x40 | poll | master | "send me what you have". Three bytes only: b0 b1 b2 |
| 0x80 | acknowledge | the receiver of a frame | b3 = 1 and b4 = result code, or b3 = 9 for the identity reply |
| 0xC0 | out-of-band | master | address management. b4 is the command |

The switch is the master on all 16 ports. A module never starts an exchange:
it answers a poll, either with a data frame or with "nothing to send".

## 2. Framing (confirms and corrects `notes/README.md`)

Receive: `BDTP_UnWrapLACT` 0x10067d1c. Transmit: 0x100688c0 (called by
`BDTP_WrapLACT` 0x10068aa4).

- Leader 9B, trailer 9C, escape 9A: as in the README.
- **Correction to the README:** the transmitter escapes four values, 9A, 9B, 9C
  **and 9D**. A byte `v` in that range is sent as `9A` then `v + 0x66`
  (so `9A 00`, `9A 01`, `9A 02`, `9A 03`). The receiver subtracts 0x66 from
  whatever follows a 9A, so it accepts all four.
- Checksum rule as the receiver applies it: start at 0x9B on the leader, add
  every raw byte, subtract 0x66 once for each escaped pair, add the trailer.
  The result must be 0 modulo 256. This is the README rule ("an escaped pair
  counts as 0x9A plus the decoded byte").
- Transmit side, in my own words:

      sum = 0x9B
      for each decoded byte v:  sum += v;  if v in 9A..9D: emit 9A, v+0x66; sum -= 0x66   else emit v
      c = (-sum - 0x9C) & 0xFF
      if c in 9A..9D: emit 9A, (c + 0xCC) & 0xFF      # i.e. 9A 66, 9A 67, 9A 68, 9A 69
      else:           emit c
      emit 9C

  Note the escaped checksum: its second byte is 0x66 to 0x69, not 0x00 to 0x03.
  That value is what makes the receiver's sum come out to zero. A receiver that
  follows the rule above needs no special case for it.
- Minimum: three decoded bytes including the checksum (so a poll, at b0 b1 b2
  plus checksum, is legal). A second leader inside a frame restarts the frame
  and bumps an error counter. A bad checksum drops the frame silently (counter only).
- The receiver records the decoded length without the checksum. For data frames
  it must equal `b3 + 4`, otherwise the frame is refused with code 0x10.
- The whole decoded frame lives in one 256-byte work buffer shared by all ports,
  and the raw transmit queue holds 255 bytes including escapes. The largest
  payload the application layer can pass is 252 bytes (receive call uses a
  255-byte limit including the three header bytes).

## 3. Where the upper layer starts (for issue #2)

`BDTP_Send` 0x100673b4 (thin wrapper 0x10067644, about 45 callers) and
`BDTP_Recv` 0x100674b4 exchange an "application message" that is the decoded
frame **without b0**:

| App buffer | Wire | Meaning |
|---|---|---|
| msg[0] | b1 | destination address |
| msg[1] | b2 | source address |
| msg[2] | b3 | length n |
| msg[3] | b4 | **upper-layer message type** (first payload byte) |
| msg[4..] | b5.. | message parameters |

- `BDTP_Send(total, msg, port, tag)` insists that `total == msg[2] + 3`.
- So the type byte that the RIP and ACI handlers switch on (`msg[3]`: 0x04,
  0x05, 0x06, 0x07, 0x0e, 0x25, 0x26, 0x31, 0xb0, 0xd2 ...) is wire byte b4,
  and the length in b3 counts the type byte.
- BDTP itself never looks inside the payload of a data frame.
- Every sender in the ARI/RIP/ACI code that I looked at puts the constant
  **0x8F** in msg[1] (source). One sender (0x10080444) uses the port's own
  address instead, which is 0x7F. Acknowledgements, polls and out-of-band
  frames generated inside BDTP always use the port's own address (0x7F).
  Not confirmed: why two different source values exist. The receive path of
  the switch does not check either.
- `BDTP_Send` stores two extra bytes (a 16-bit "tag", 600 in one caller,
  unset in most) in front of the message in the queue. They are discarded
  when the message is dequeued and never reach the wire.

## 4. Addresses

| Value | Meaning | Evidence |
|---|---|---|
| 0x80 | broadcast. Never acknowledged, except the identity reply described below | checks in 0x10068038, 0x100681ec, 0x10053b98 |
| 0xFF | "no address" (the assertion text calls it `dBDTP_LocalInvalid`). State of a port object before it is given one | 0x10067608 |
| 0x7F | own address of each of the switch's 16 ports, set at start-up | 0x1005322c |
| 0x8F | source address in data frames from the switch's application layer | see section 3 |
| 0x50 + i | module ("RIP") addresses the switch hands out, i = 0 .. 16 (17 records per port) | 0x1007e134, with the count 0x11 set in 0x100544ac |

Addresses are per port: each of the 16 ports has its own UART and its own
set of 0x50.. addresses.

## 5. Out-of-band commands and address assignment

Master side builds them in 0x100536a0, slave side handles them in
`BDTP_OutOfBandPacket` 0x10068484. All have type bits 0xC0.

| b4 | b1 | b3 | Extra payload | Slave reaction (as coded in the switch's own slave path) |
|---|---|---|---|---|
| 0x04 | 0x80 | 1 | none | "who is there": reply with an identity acknowledge (below) |
| 0x08 | 0x80 | 10 | b5 = new address, b6..b13 = 8-byte unit ID | if the ID is mine: take the address, reply acknowledge code 1. Otherwise ignore |
| 0x09 | 0x80, or one module address | 1 | none | ignored by the switch's slave path. Not confirmed: what a module does with it |
| 0x05 | any | (1) | none | reply acknowledge code 1. The master code in this firmware never sends it |

Identity acknowledge, sent in answer to command 0x04:

    b0 = 0x80 | seq    b1 = source of the query    b2 = my address (0xFF if none yet)
    b3 = 9             b4 = 0x14                   b5..b12 = my 8-byte unit ID

- If the query was a broadcast and the unit has no address yet (0xFF), the
  reply is delayed by a random 0 to 20 ticks (an 8-bit LFSR stepped every
  tick, scaled by 2/25). While waiting, if any byte is seen on the line the
  reply is abandoned. This is the only collision-avoidance in the protocol,
  and it exists so that several unaddressed units can share one line.
  Otherwise the reply goes out at once.
- The master passes (source address, 8-byte ID) to the ARI layer
  (0x10053d68 then 0x1005e000). A source address of **0x7F** in an identity
  reply is how the ARI layer recognises that the thing on the port is another
  switch rather than a module.

Sequence the master runs (triggers are per-port bit masks set by the ARI task,
0x10053cc0 to 0x10053d4c):

1. Broadcast 0x04. One transmission, 16-tick wait, no retry.
2. For a unit that answered: broadcast 0x08 carrying the chosen address and
   the unit's ID. Expect acknowledge code 1.
3. From then on, poll that address.

The ARI task asks for step 1 every 100, 200 or 1000 ticks depending on port
state (0x1005e624) and for a poll at most every 20 ticks while modules are
online (0x1005e70c). Those timers belong to issue #2; listed here only because
they set the pace on the wire.

## 6. Acknowledge codes (b4 of a type 0x80 frame, b3 = 1)

| Code | Meaning | Where |
|---|---|---|
| 0x01 | accepted | 0x10068038, 0x10068484 |
| 0x02 | duplicate (same sequence number as the previous frame); not delivered again | 0x10068038 |
| 0x04 | answer to a poll: nothing to send | 0x100681ec |
| 0x05 | receiver's queue full, frame dropped | 0x10068038 |
| 0x08 | receiver busy. For a data frame the message was still stored if it fitted | 0x10068038, 0x100681ec |
| 0x10 | length field does not match the frame length; dropped | 0x10068038 |
| 0x14 | identity reply, b3 = 9, see section 5 | 0x10068484 |

An acknowledge is built as: `b0 = 0x80 | seq of the frame being answered`,
`b1 = that frame's source`, `b2 = own address`.

What the master does with an acknowledge (0x1006784c): any valid acknowledge
frame ends the exchange and returns the port to idle. Only two cases are
passed up: code 0x14 while waiting on an out-of-band frame, and code 0x08
while waiting on a data frame (sets a "busy" flag for the ARI layer,
0x10053c48). **A negative code (0x05, 0x10) does not cause a retransmission.**
The acknowledge's addresses and sequence number are not compared with what
was sent.

## 7. Sequence numbers

`0x10067f90`. One counter per port, shared by both directions.

- The master increments it for every new frame it originates (data, poll,
  out-of-band): 1, 2, ... 63, 1, ... Zero is skipped.
- Every reply carries the sequence number of the frame it answers. That
  includes a **data frame sent in answer to a poll**: it reuses the poll's number.
- A receiver that sees the same number twice in a row on a non-acknowledge
  frame treats it as a retransmission: a repeated data frame is acknowledged
  with code 0x02 and not delivered; a repeated poll makes the slave resend
  its previous reply byte for byte.
- A number that is neither the same nor the next is adopted without complaint
  (a counter is incremented, nothing else).

## 8. Timing, retries, state machine

Time base: a 16-bit tick counter at 0x101c5294, incremented in 0x1005aa94
from the `avctgpt` driver's periodic wake-up. The thread asks the driver for
"5" and the driver divides that by 5, so the tick is nominally **5 ms**.
Not confirmed: the rate of the kernel hook that drives the driver was not
traced. Supporting evidence: the ARI layer has a 12000-tick timer and
200/1000-tick timers, which are 60 s, 1 s and 5 s at 5 ms.

| What | Ticks | At 5 ms | Where |
|---|---|---|---|
| wait for a reply to data, poll, out-of-band | 20 | 100 ms | 0x100686e4 |
| wait for replies to broadcast command 0x04 | 16 | 80 ms | 0x100686e4 |
| retries for data, poll, out-of-band (so 3 transmissions) | 2 | | 0x100686e4 |
| retries for command 0x04 | 0 | | 0x100686e4 |
| transmit watchdog: frame not fully sent this long after the last byte moved | 6 | 30 ms | 0x1006784c |
| random delay before an unaddressed identity reply | 0..20 | 0..100 ms | 0x10068484 |
| slave: no poll for this long means the master is gone; an assigned address is dropped back to 0xFF | 200 | 1 s | 0x1006784c |

`BDTP_Daemon` 0x1006784c runs once per port per pass of the main loop
(0x10070bd8 calls 0x10053a54 for ports 0 to 15), at most three state changes
per call. Port states (byte at offset 0x13 of the port object; names in
quotes come from log strings, the rest are mine):

| State | Meaning | Leaves when |
|---|---|---|
| 0 "PortSendAck" | an acknowledge is going out | transmit done: to 1. Watchdog: to 10 |
| 1 idle | master: run the idle routine (below). Slave: watch the 200-tick poll timer | |
| 2 / 6 / 8 | sending data / out-of-band / poll | transmit done: to 3 / 7 / 9 and start the reply timer. Watchdog: to 10 |
| 3 / 7 / 9 | waiting for the reply to data / out-of-band / poll | any valid frame handled; or timeout: retransmit (back to 2/6/8) while retries remain, else give up, flush the transmit queue, to 1 |
| 4 | unaddressed identity reply waiting out its random delay | delay over and line quiet: to 5. Line activity: reply dropped, to 1 |
| 5 | that reply is going out | transmit done: to 1 |
| 10 "PortRecover" | error recovery | immediately: flush transmit queue, clear counters, to 1 |

Received frames are only processed in the odd states (1, 3, 5, 7, 9), that is,
never while the port is itself transmitting.

"Master idle" is **not a message**. `BDTP_DoMasterIdle` 0x100686e4 is what a
master port does each time it is idle: pick the next thing to send, in this
order, and send it with the next sequence number:

1. a queued application message (data frame)
2. a pending out-of-band command: 0x04, then broadcast 0x09, then directed 0x09, then 0x08 (0x100536a0)
3. a pending poll: to the next module address chosen by the ARI layer
   (0x1005de80), or to the cascaded switch on that port (0x100538b8)

If nothing is pending, nothing is sent. There is no keep-alive at BDTP level;
the polls requested by the ARI layer serve as one.

When all retries are used up the master tells the upper layer (0x10053b98),
unless the frame was a broadcast. For a module the ARI layer counts misses and
takes the module offline after about seven in a row (0x100608b0); for a cascaded
switch the limit is ten (0x10065bb4).

### Taking the bus

On the switch, "take the bus" is a callback stored in the port object
(offset 0x28) that points to 0x10053e48, which only starts the FPGA UART's
transmitter (0x100543b8) and always reports success. There is no arbitration
on the switch side. Order on the line comes from three things:

- master/slave discipline (a slave speaks only when polled or queried);
- `BDTP_WrapLACT` refusing to build a frame while a previous one is still in
  the transmit queue or a retry is pending;
- the random back-off for unaddressed identity replies (section 5).

Observation for the hardware work: nothing in the receive path discards the
port's own transmission. If the line echoed, the switch would acknowledge its
own data frames. So either transmit and receive are separate, or the FPGA
mutes the receiver while sending. Not confirmed which.

Receive interrupt path: 0x10067668 stores each byte in the raw queue, and on a
9C (the value written to FPGA register 0x3c2) counts one complete frame and
wakes the main loop. Transmit path: the UART pulls bytes through 0x10053e98;
a 9C leaving the queue marks one frame as sent.

## 9. Cascaded switches

Partly established.

- A cascaded switch is discovered like a module: it answers command 0x04,
  but with source address 0x7F in its identity reply (0x1005e000).
- It is then given an ordinary address and, once the RIP layer has identified
  it (message type 0x0e handler calls 0x10065a98), the port is marked as an
  "ACI client" port with that one address stored as the server address.
- From then on BDTP on that port talks to that single address only: polls go
  to it every 100 timer units, and every received data frame goes to the ACI
  handler (0x100630e8) instead of the RIP handler (0x1007c790). The choice is
  made in 0x10053a54.
- **Modules behind the cascaded switch have no BDTP address on the upper
  switch's line.** They are selected inside the payload of ACI messages to the
  lower switch (for example 0x10063530 sends type 0x05 with a 16-bit number in
  the parameters). The content of those messages belongs to issue #2.

Not confirmed: the exact address given to a cascaded switch, and how the lower
switch behaves on its side of the link (its slave-side code is the same
`bdtp.c`, with the handlers in section 5, but which of its ports runs as a
slave was not found: all 16 module ports are set up as masters in 0x1005322c).

## 10. Building a frame, worked examples

Constructed by hand from the rules above with a short script of my own, then
decoded with a separate routine written from the receive rules (200,000 random
round trips, including all four escaped checksum values). They are not captures.

Assume a module holding address 0x50 on some port.

Poll, sequence 1 (b0 = 0x40|1, to 0x50, from 0x7F):

    9B 41 50 7F B9 9C
    check: 9B+41+50+7F = 0x1AB -> AB;  AB+B9 = 0x164 -> 64;  64+9C = 0x100 -> 00

Module has nothing to send (acknowledge, code 0x04):

    9B 81 7F 50 01 04 74 9C

Data frame, sequence 2, to 0x50 from 0x8F, two payload bytes 0D 9B
(type 0x0D, one parameter chosen to show an escape):

    9B 02 50 8F 02 0D 9A 01 A4 9C
    sum: 9B+02+50+8F+02+0D = 0x18B -> 8B; escaped 9B counts 9A+9B -> 8B+35 = C0
    checksum = -(C0) - 9C = A4

Its acknowledgement (type 0x80, same sequence number, to 0x8F from 0x50, code 0x01):

    9B 82 8F 50 01 01 66 9C

Address discovery and assignment:

    9B C3 80 7F 01 04 02 9C                                  broadcast "who is there", sequence 3
    9B C4 80 7F 0A 08 50 01 02 03 04 05 06 07 08 80 9C       give 0x50 to the unit whose ID is 01..08, sequence 4

To recognize an acknowledgement of a frame you sent: type bits 0x80, sequence
number equal to yours, b1 equal to the source you used, b3 = 1, b4 = 0x01
(or 0x02 if your frame was a retransmission the receiver had already taken).

A master that talks to a module therefore has to: discover and assign
(section 5), then poll at least once a second, keep its own sequence counter
per line, wait up to 20 ticks for each reply, and acknowledge every data
frame the module returns to a poll with code 0x01 and the same sequence number.

## 11. Still unconfirmed

1. **Everything about the module's behavior.** The slave rules above are the
   slave half of the switch's own `bdtp.c`. It is likely common code with the
   module firmware, but the module images in `unpacked/subsys/` were not
   examined. First thing to check on a capture or in the 8051 images: the
   acknowledge layout and the 1-second poll timeout.
2. The tick length (nominally 5 ms, see section 8).
3. Meaning of out-of-band command 0x09 (broadcast and directed) and 0x05.
4. Why data frames carry source 0x8F while BDTP's own frames carry 0x7F, and
   whether a module checks the source or destination at all. The switch's
   receive path does not filter on destination address, except for broadcast.
5. What sets the "busy" flag (bit 3 of port offset 0x12) that produces code 0x08.
   Nothing in `bdtp.c` or `bdtpapp.c` sets it.
6. Whether a port is ever switched from master to slave (bit 7 of port offset 0x16).
   Only the set at start-up was found.
7. Echo: whether the switch hears its own transmission (section 8).
8. Bit rate, parity and line levels: not in `main_app`.
9. Cascade details listed in section 9.

## Appendix: port object (0x4C bytes each, 16 of them from 0x101fe6ac)

Offsets established from use. Counters at 0x18 to 0x24 saturate at 0xFF.

| Offset | Use |
|---|---|
| 0x00 | own address |
| 0x01 | port number |
| 0x02 | complete frames waiting in the raw receive queue |
| 0x03 | complete frames waiting in the raw transmit queue |
| 0x05 | destination of the last frame built |
| 0x06 | queue position where that frame starts (for retransmission) |
| 0x07 | sequence number |
| 0x08 | tick (low byte) of the last byte received or sent |
| 0x0a | reply timeout in ticks; 0x0c: tick when the wait started |
| 0x0e | tick of the last poll answered (slave) |
| 0x10 | tick of the last good frame received |
| 0x12 | flags: 0x80 polled recently, 0x40 address was assigned by a master, 0x08 busy |
| 0x13 | state (section 8) |
| 0x14 | decoded length of the frame in the work buffer |
| 0x15 | duplicate flag for the current frame |
| 0x16 | bit 7: this port is a master |
| 0x17 | retries left |
| 0x18 | send refused, queue full; 0x1a take-bus failures; 0x1b watchdog; 0x1c reply timeouts; 0x1d bad checksums; 0x1e sequence jumps; 0x1f wrap failures; 0x20 duplicates; 0x21 repeated polls; 0x22 extra leaders; 0x23 bad trailers; 0x24 retransmissions |
| 0x28 | take-bus callback |
| 0x2c, 0x30 | raw receive and transmit queues (wire bytes) |
| 0x34, 0x38 | application receive and transmit queues (messages as in section 3) |
| 0x3c | decoded-frame work buffer (shared, 0x101fa4ec) |
| 0x44, 0x48 | lock and unlock callbacks around the frame counters |
