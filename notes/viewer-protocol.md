# The viewer protocol

How the switch's own remote viewer talks to it, and enough to replace that
viewer. `tools/avsp.py` and `tools/dvc.py` implement what is described here.

Sources: the Java viewer the switch serves to browsers (decompiled; its class
names are intact), and a real DSR2020 running application 03.07.01.18. Each
section says which of the two a statement rests on. "Seen" means observed on the
unit; "read" means taken from the viewer's code and not yet exercised.

The viewer's code calls the protocol AVSP.

## Getting the viewer

The switch serves it without a login at `http://<switch>/webstart2/`
(`avctVideo.jar` is the viewer, `avctVM.jar` virtual media, the rest native
helpers for keyboard grabbing and smart cards). The launch descriptor comes
from the web interface after login and passes the viewer four things: the
switch's address, the port number, the user name, and a one-time password made
from the web session's number. The viewer needs no native code for the protocol
itself.

## Connections

| Port | Carries | Encryption |
|---|---|---|
| TCP 2068 | session: login, keyboard, mouse, control, status | TLS from the first byte |
| TCP 8192 | video, and the client's confirmations of it | none on this unit (the login reply can ask for TLS) |

Seen: the unit accepts TLS 1.0 and nothing newer. Its certificate is
self-signed and expired in 2015; the viewer does not check it. The unit prefers
a Diffie-Hellman key exchange with parameters too short for current OpenSSL, so
a client has to offer only the plain RSA suites (`AES128-SHA` works) and lower
OpenSSL's security level for that connection.

## Packets

Every packet on both connections has an 8-byte header. All numbers are
big-endian.

| Offset | Size | Session connection | Video connection |
|---|---|---|---|
| 0 | 4 | the letters `BEEF` | not `BEEF`; zero in what the client sends |
| 4 | 2 | message type | byte 5 is the kind of packet |
| 6 | 2 | total length, header included | the same |

A receiver reads 8 bytes, then length minus 8 more. Nearly every session
message is 16 bytes, padded with zeros. Types with the top bit set travel from
the switch to the client.

## Starting a session

Seen, in this order, on the real unit:

1. Connect to 2068 with TLS and send the **login**, type `0x0100`, 216 bytes:

   | Offset | Size | Field |
   |---|---|---|
   | 8 | 1 | length of the user name |
   | 9 | 96 | user name |
   | 105 | 1 | length of the password |
   | 106 | 96 | password |
   | 202 | 8 | a module identifier; zero when a port number is given |
   | 210 | 1 | **port number** on the switch |
   | 211 | 1 | channel on a cascaded switch, else zero |
   | 212 | 4 | a random number chosen by the client |

   The user name and password are sent as they are, inside TLS. A local
   account's own password works; the web interface's one-time password is not
   required. Type `0x0101` is the same message asking to take the port from
   another user (read).

2. The switch answers with type `0x8300`, 113 bytes: a status byte at offset 8
   (zero means accepted), flags at 11, its own random number at 12, then the
   user name. Flags were `0x10` on the unit. Read: bit 0 clear means a video
   connection is used, bit 1 set means that connection wants TLS.

3. Connect to 8192 and send 16 bytes that tie it to the session: four zero
   bytes, `01 01`, the length `00 10`, the client's random number, then the
   switch's. The reply has `0x84` in byte 5 and a status of zero at offset 8.

4. On the session connection send a heartbeat (`0x0400`) and a request for the
   keyboard lights (`0x0204`).

5. The switch then reports, without being asked: its protocol version
   (`0x8302`: 1.7 on the unit), keyboard lights (`0x8100`), and after about a
   second the **input resolution** (`0x8206`: width, height, a mode number;
   `0x8200` is the same without the mode), then the largest display size
   (`0x8201`) and a list of supported modes (`0x8415`).

6. On the first input resolution the client asks for 15-bit color (`0x0403`
   with bytes `00 0f 01 00`), asks for the video settings (`0x0300`), and sends
   the **display area** (`0x0302`: width, height). The display area is what
   starts video. The viewer also sends a transmit limit (`0x0402`, zero for the
   fastest) and a mouse alignment (`0x0202`).

Which of those the unit truly requires has not been narrowed down; the client
sends the viewer's set minus two redundant queries, and that works.

A later input resolution means the server changed mode: send the display area
again.

### When the login is refused

The status byte says why. Seen on the unit:

| Status | Meaning (the name is read from the viewer) | When it was seen |
|---|---|---|
| 0 | accepted | |
| 5 | channel not found | a port with no module, or with a module that is offline |
| 6 | in use, and the caller may take it over | a second session to a port that already has one, by the same user |
| 8 | all channels in use | a third session while two others were open: the DSR2020 has two digitizers |
| 13 | channel upgrade in progress | a port whose module the switch was reflashing: the module had arrived with firmware 02.00.05.01, newer than the 02.00.03.04 the switch carries, and the switch started replacing it without being asked ([module-messages.md](module-messages.md)) |

Read: 1 and 2 are a wrong user name and a wrong password, 4 is in use, and
there are further codes for sharing, exclusive use
and lock-out. After a refusal the switch expects a new connection; there is no
second try on the same one.

To end, send `0x030E` with a zero byte (stop video), wait a moment, and close
both connections. There is no logout message.

## Keeping it alive

- **Video confirmations.** After every video packet the client sends 16 bytes
  on the video connection: six zero bytes, the length `00 10`, a count of
  packets received since the last confirmation, and seven zero bytes. Read: the
  switch stops sending without them. Not tested by withholding them.
- **Heartbeat.** `0x0400` on the session connection after five seconds without
  sending anything else. No reply comes back. Read; what the switch does
  without it has not been tried.
- **Input.** (The page deals with this by connecting again when a working
  session is dropped; see "Stay connected" in `web/js/app.js`.) The heartbeat
  does not count as activity. The switch has an
  inactivity timeout for sessions (web interface, KVM session settings: it was
  enabled and set to 15 minutes on the unit), and a session that only watched
  was closed by the switch at 15 minutes, after one message of warning. A
  second session that moved the mouse one step and back every five minutes ran
  for an hour, until the client closed it. Seen.

Seen in that hour: about a thousand frames a minute throughout, and no errors.
The server's cable was pulled for about a minute and a half in the middle;
video stopped, the switch sent a few short packets and status messages, and
the picture resumed by itself when the cable went back, with the session and
both connections intact. Which messages mark the loss and return of the signal
was not recorded.

## Keyboard

Type `0x0200`, seen working:

| Offset | Value |
|---|---|
| 8 | 1 |
| 9 | 0 for a key press, 1 for a release |
| 10 | 2 bytes: the key, as a USB keyboard usage code |

Modifier keys are ordinary keys: a capital letter is Left Shift (`0xE1`) down,
the letter down and up, Left Shift up. The switch reports the keyboard lights
with `0x8100` (bit 0 Scroll Lock, bit 1 Num Lock, bit 2 Caps Lock).

## Mouse

Seen: the switch accepts both forms and acknowledges every message. What the
server's pointer then does has not been watched.

| Type | Offset 9 | Offset 10 | Offset 12 | Offset 14 |
|---|---|---|---|---|
| `0x0201` absolute | buttons | X | Y | wheel |
| `0x0209` relative | buttons | X movement | Y movement | wheel |

Buttons: left 1, right 2, middle 4, then 8 and 16. Absolute positions are in
pixels of the server's resolution. The switch acknowledges mouse messages with
`0x8101`, whose byte at offset 8 counts how many it is acknowledging: twenty
relative movements sent 50 ms apart came back as 5, 5, 5, 4 and 1. The viewer
holds back once 50 are unacknowledged (read).

The common USB module's firmware has no absolute-position message
([module-firmware.md](module-firmware.md)), so for that module the switch must
turn absolute positions into movements itself.

## Video

Seen: with 15-bit color requested, every video packet is of kind `0x81`, apart
from an occasional `0x85` (video paused: byte 8 is 0 while the digitizer
calibrates, otherwise there is no signal). Kind `0x82` is a 7-bit variant and
`0x80` an older tile-based encoding; neither has been seen and neither is
implemented.

A video packet's body, counting from the start of the packet:

| Offset | Size | Field |
|---|---|---|
| 8 | 4 | `DE AD BE EF` on the unit; the viewer does not read it |
| 12 | 2 | height |
| 14 | 2 | width |
| 16 | 1 | flags: bit 0 first packet of a frame, bit 1 last packet of a frame, bit 2 "refresh frame" (read from the switch's program: a viewer that has just joined is held back until a frame with bits 0 and 2 arrives; seen set often on the unit) |
| 17 | 3 | not read by the viewer |
| 20 | | commands |

A frame usually spans many packets. The commands fill pixels in reading order,
left to right and top to bottom, from a position that starts at zero with the
first packet of a frame.

| First byte | Command | Effect |
|---|---|---|
| `1rrrrrgg` | make pixel | with the next byte `gggbbbbb`: one pixel, five bits each of red, green and blue |
| `000vvvvv` | no change | leave the next N pixels as they were in the previous frame |
| `001vvvvv` | copy left | the next N pixels take the value of the pixel before them |
| `010vvvvv` | copy above | the next N pixels each take the value of the pixel one row up |

N is the five-bit value. For longer runs, up to five bytes of the same command
follow each other and their values join, least significant first; a sixth byte
starts a new run. N is used as it is: there is no offset. (Read: the 7-bit
variant adds two. Seen: with no offset, every frame of a real capture ends
exactly at width times height pixels.)

Two things carry across packets within a frame: a run whose bytes reach the end
of a packet may be continued by the next packet, and a pixel's two bytes may be
split between packets. The first packet of a frame clears both.

Because of "no change", the picture has to be kept between frames.

Measured on the unit, a text console at 1024 by 768: a first full frame in
under a second, about 1.5 MB in the first four seconds, and later frames about
85% "no change". The picture comes from analog video, so near-black pixels
differ by a level or two from frame to frame; the switch keeps sending those
differences while the screen is still. The noise threshold (`0x0305`) and the
video adjustments below are there for that and have not been tuned.

## Two sessions at once

Seen: two sessions to two different ports run side by side, each with its own
pair of connections, and neither disturbs the other. With a still text screen
on both, one settled at about 12 frames a second and the other at about 5. A
third session is refused with status 8 while the two are open, and the two
carry on.

## Other messages

Read from the viewer and not exercised:

- Video adjustment, each with one 16-bit value: `0x0305` noise threshold,
  `0x0308` width, `0x0309` fine, `0x030A` vertical position, `0x030B`
  horizontal position, `0x030C` brightness, `0x030D` contrast, `0x030F`
  priority threshold. `0x0306` asks the switch to adjust by itself, `0x0307`
  shows a test pattern, `0x0301` asks for a complete frame.
- Sharing a port between users, taking one over, exclusive mode: `0x0410` to
  `0x0414` from the client, `0x8400` to `0x8415` from the switch.
- Smart-card and virtual-media traffic shares the session connection with its
  own packet type; a client that does not use them can discard it.

## What is not known

- Sharing one port between two sessions. A plain second login is refused
  (status 6); the viewer has a separate share request that was not tried.
- Which messages the switch sends when a server's signal is lost and when it
  returns, and the type of the warning it sends before closing an idle session.
- What the switch does with absolute mouse positions; the alignment and
  acceleration messages suggest it converts them to relative movement.
- Bytes 0 and 4 of a video packet's header are the digitizer channel's number
  (read from the switch's program; both were 1 in the capture). The transmit
  limit message (`0x0402`) does nothing on this firmware: it ends in an empty
  function. How the video gets into these packets is in [video-path.md](video-path.md).
- Whether other firmware versions differ. The viewer came from a unit on
  03.07.01.18 and was built in November 2009.
