# Design

What this project is building, and why. This is the current answer to "decide
the architecture" (issue #18). It records decisions with their dates, so that a
later change of mind can see what it is changing.

## What it is for

- **Reuse the hardware.** The switch's 16-port matrix, its two digitizers, its
  server modules and its CAT5 cabling are the reason to bother. The hardware
  matters more than the software that came with it.
- **Reach it from a browser.** HTML5 and nothing else: no Java, no plugins, no
  client to install.
- **Do what PiKVM does**, in our own code. PiKVM's functions are the yardstick
  (screen, keyboard, mouse, and the conveniences around them), not its codebase.
- **Add as little as possible.** The best outcome needs no hardware beyond the
  switch. A small microcontroller is acceptable if that turns out impossible.
- **For one owner, documented for others.** It is built for a single unit, and
  written up so that someone else with the same switch can repeat it.

## The shape

    browser                            the switch
    +---------------------------+      +----------------------------------+
    | the page                  |      | bridge: relays bytes, knows      |
    |   screen: video decoder   | <--> | nothing                          |
    |   keyboard, mouse, ports  |      |        |                         |
    |   session adapter         |      | the vendor's program (for now)   |
    +---------------------------+      +----------------------------------+

**The page does the work; the bridge does none.**

A browser cannot open the kind of connection the switch expects, so something
has to relay bytes between the two. That relay is the bridge. It does not log
in, does not decrypt and does not understand video. Everything that needs
understanding happens in the page.

The reason for the split: whatever sits between the browser and the switch has
to be rebuilt when it moves onto the switch itself, and whatever runs in the
browser does not. So the part that moves is made as small as it can be.

A consequence worth having: the switch's password travels from the browser to
the switch inside the switch's own encryption. The bridge never sees it.

### The page has three layers

| Layer | Depends on | If the vendor's program is replaced |
|---|---|---|
| Screen: decoding the video and drawing it | the encoding produced by the switch's video FPGA, which is hardware | stays |
| Interface: keyboard, mouse, the list of ports, everything the user touches | nothing of the vendor's | stays |
| Session adapter: logging in, and the format of each message | the vendor's program | replaced, or kept if a replacement speaks the same messages |

The seams between these are the point. The vendor's program is treated as
replaceable: if it proves brittle, it goes, and only the smallest layer of the
page goes with it.

### The bridge

- Relays bytes between a browser connection (a WebSocket) and the two ports the
  switch's sessions use (2068 and 8192).
- Written in plain C with no dependencies (one planned exception: a small TLS
  library, see "Where this is going"), from the first version, because of
  where it has to end up: the switch runs Linux 2.4 with a C library from 2003,
  has no scripting language, and its 16 MB of flash holds a 15 MB image.
- The same program in both stages below. Only the address it relays to changes.

### Managing the switch is the exception

The switch's management protocol (port 3211, [management-protocol.md](management-protocol.md))
trusts a client that connects from the switch itself: it becomes an
administrator with no password. So once the bridge runs on the switch, it must
not relay that port blindly, or every browser that reaches the bridge would be
an administrator. For the two session ports this does not arise, because the
switch asks for a password there wherever the connection comes from.

It is worse than that on a unit left in its default security mode: there, a
client anywhere on the network that asks for TLS becomes an administrator with
an empty login. This was tried on the bench unit on 2026-12-30 and it is so.
The switch's passwords do not protect its management port.

What is built so far is the harmless half: the page reads the switch's state
without logging in (which ports have a server, their names, the switch's name
and firmware), through a third relayed path, `/manage`. The bridge refuses that
path when the switch's address is the bridge's own machine, so the blind relay
cannot become an open door once the bridge runs on the switch. How the page
will do the administrator's half (a reboot, settings, accounts) is not decided:
on the network it would log in over TLS like any client; on the switch itself
it needs something that checks who is asking.

What is decided: the documentation has to tell people to keep port 3211 off
any network they do not trust.

## Two stages

| Stage | Where the bridge runs | Needs |
|---|---|---|
| 1 | any machine on the same network | nothing more than is known today |
| 2 | on the switch | a way to install a program on it |

Stage 1 is not a detour. The page, which is most of the work, is the same in
both, and stage 1 is where it gets written and used.

Stage 2 depends on getting onto the switch safely, in this order
([boot-and-recovery.md](boot-and-recovery.md), [console-and-debug.md](console-and-debug.md)):

1. find the processor's second serial port on the board; it carries the boot
   monitor's menu and a root shell
2. back up the flash, above all its top 256 KB, which exists in no firmware file
3. only then install anything

If the bridge does not fit on the switch, it stays on another machine. The page
is unaffected.

## What stays the vendor's

- **The FPGA images.** They digitize and compress the video, run the serial
  ports and draw the on-screen menu. Replacing them is a project of its own and
  is not planned. They are loaded from the user's own copy of the firmware.
- **The kernel and its four drivers.** Linux dropped this processor family in
  version 6.11, and the drivers exist only as binaries for the old kernel.
- **The vendor's program**, for now. The bridge runs beside it. It is the first
  candidate for replacement, and what is needed to replace it (the video matrix,
  the module link and its messages) is already written up in these notes.

## What this does not solve

- **Servers without VGA.** The whole system carries analog video. The cheap
  answer to try first is an HDMI-to-VGA adapter in front of an ordinary module.
  Digital modules exist for the vendor's newer switches; whether any works
  with this one is not known. Building a module is possible on the data side
  and unknown on the video side: see [module-firmware.md](module-firmware.md).
- **Picture quality.** It is what the switch's digitizers produce.

## Decisions

| Date | Decision |
|---|---|
| 2026-12-09 | Open source; nothing of the vendor's in the repository. |
| 2026-12-29 | Speak the switch's own session protocol instead of capturing its analog video. It was shown to work on a real unit ([viewer-protocol.md](viewer-protocol.md)). |
| 2026-12-29 | Our own code, matching what PiKVM does. PiKVM itself is not required. |
| 2026-12-29 | The page does the work and the bridge only relays, so that nothing is thrown away when the bridge moves onto the switch. |
| 2026-12-29 | The vendor's program stays for now and is treated as replaceable. The hardware is what is being kept. |

| 2026-12-30 | The aim is our own firmware, with nothing of the vendor's program kept: its security gaps are to be closed, not worked around. The page and bridge on the stock switch are the first stage of that, not the end. See "Where this is going". |
| 2026-12-31 | Restated: the aim is a good HTML5 interface served by the switch itself. Replacing the vendor's program is not a goal; the row above went too far. The bridge and page move onto the switch and the vendor's program stays underneath. |
| 2026-12-31 | The switch will always sit behind a WireGuard gateway. The pressure is browser compatibility, not security: the page must work in a current browser as it is; HTTPS on it is wanted if possible and comes after everything else works. |
| 2026-12-31 | HTTPS is to be served by the bridge on the switch, not by a proxy at the gateway: the switch should be complete by itself, and some browser features need an HTTPS page. |
| 2026-12-30 | When the bridge needs to know who is asking (first of all for management, on the switch), it asks for a login itself. No second helper program: firmware wants one program, and that program is the seed of our own. |

## Where this is going

The owner's aim, as restated on 2026-12-31: **plug the switch into a network, browse
to it, and get a good HTML5 interface in place of the old one and its Java
viewer.** How much of the vendor's software stays is not a goal either way.
(Two days earlier the aim had been written here as replacing the vendor's
program entirely. That went further than was wanted.)

So the target is stage 2 of this design, made permanent: the bridge and the
page living on the switch, started when it starts, answering on the web port,
with the vendor's program still doing what it does well underneath (the
module links, the video matrix, the digitizers, the sessions).

What that takes:

1. A way onto the switch: the console on header H1 ([board.md](board.md)),
   then a backup of the flash.
2. The bridge built for the switch (PowerPC, Linux 2.4, a C library from 2003).
3. A first run from the RAM disk, with nothing written to flash.
4. The bridge's management path made safe on the switch. There it cannot
   relay blindly ([management-protocol.md](management-protocol.md)): it has to
   let the page read the port list and nothing more, or ask for a login.
5. A firmware image of our own making: the vendor's, plus the bridge and the
   page, started at boot. The image format and its checksums are known
   ([checksums.md](checksums.md)), about 6 MB of the firmware area is unused,
   and the boot monitor can reload a bad image ([boot-and-recovery.md](boot-and-recovery.md)).
   The vendor's program starts its old web server with one shell command;
   putting ours in its place is the likely way to be started without changing
   anything else.
6. The page made good: it is the interface people will see.
7. HTTPS from the bridge: a TLS library built in, the owner's certificate, and
   the WebSocket paths over the same. To be measured when it exists: how long
   a connection takes to open on a 266 MHz processor, and whether two video
   streams still keep up through it.

How it will be used (2026-12-31): never exposed to the internet, always behind a
WireGuard gateway. The pressure is not security. It is that current browsers
will not talk to the old interface at all. So:

- **The page must work in a current browser with nothing special done to it.**
  That is the whole point, and it is already true: the page is plain HTTP and
  WebSockets, and it does the switch's old encryption itself.
- **The page is to be served over modern TLS, by the bridge itself.** The
  owner's choice (2026-12-31), for two reasons: some things a browser only allows on
  an HTTPS page (reading the clipboard, which a "paste into the server" button
  needs), and the switch should be complete by itself, not dependent on a
  proxy somewhere else. So the bridge gets a small TLS library built into it
  and a certificate the owner supplies (one from a private certificate
  authority makes browsers accept it without a warning). This is the one
  exception to "no libraries" in the bridge, and it has to be a library that
  builds for the switch: plain C, no dependencies of its own.
  Until that is done, plain HTTP inside the WireGuard tunnel is acceptable.
  It comes last in the order above because nothing else depends on it.

What this leaves alone, on purpose: the vendor's program and its weaknesses on
the management port. Anyone using the result should still keep the switch on a
network they trust. The notes on the video path, the program's duties, the
module link and the matrix are what going further would need, and they stay
for whoever wants to.

## What changed since the first plan

The plan of 2026-12-09 expected to throw away the switch's digital side and
take analog video from the matrix into a PiKVM. Two of its assumptions turned
out wrong:

- "The video compression is the part we are replacing anyway." It is the part
  worth keeping: it works, and its output can be decoded in a few hundred lines.
- "The original processor is too weak to be useful." It is too weak for a modern
  stack, but relaying bytes asks almost nothing of it.

The three shapes that plan listed (a PiKVM on the local console, tapping the
matrix outputs, keeping the board as controller under our own program) are
still open as fallbacks, most likely for picture quality.

## Checked so far

- A client of our own logs in, shows a port's screen and types on it
  (`tools/avsp.py`), on a DSR2020 running application 03.07.01.18.
- The encryption the switch insists on (TLS 1.0) can be done in JavaScript: a
  pure-JavaScript library completed the handshake in about 150 ms and the login
  was accepted. This is what lets the bridge stay ignorant.

- A session stays up for an hour, given occasional input, and survives the
  server's cable being pulled and put back. Without input the switch closes it
  after its inactivity timeout (15 minutes on the test unit), so the page has
  to either reconnect or the timeout has to be turned off.

- The bridge and the page exist (`bridge/`, `web/`) and work together against a
  stand-in for the switch (`web/test/fake-switch.js`): in a real browser, the
  page logs in through the bridge, doing its own encryption, draws the picture
  exactly, and its keys and mouse arrive.
- **The page and the bridge work against the real switch** (2026-12-30): in a
  browser, a port's screen appears about three seconds after connecting and is
  redrawn about 19 times a second; two tabs showed two ports at once, and a
  third was refused in words ("all of the switch's channels are in use"). Typing
  and the mouse from the page have only been tried against the stand-in.
- Two sessions on two ports at once: seen, with the Python client and with the
  page.
- The JavaScript decoder turns a recording from the real unit into the same
  picture, bit for bit, as the Python one, at about 6 ms for a full
  1024 by 768 frame.

## Not yet checked

- That the server's pointer follows the mouse messages. The switch accepts and
  acknowledges them.
- Keys and mouse from the page to a real server, and a server's pointer
  following the mouse.
- Whether the bridge fits in the switch's free flash, and whether a program
  built for it runs. (Built for a PC it is about 30 kB.)
