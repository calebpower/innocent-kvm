# innocent-kvm

An attempt to give an old 16-port KVM-over-IP switch a modern front end.

The Avocent DSR2020 has good bones: a 16-port analog video matrix, two
digitizer channels and a local console, with CAT5 runs to a small module at
each server. Its remote side is stuck on a Java viewer from the 2000s. The
aim here is to understand the hardware well enough to keep the switching and
replace the rest, most likely with [PiKVM](https://pikvm.org/).

This is an independent project. It is not affiliated with, or endorsed by,
Avocent or Vertiv, whose trademarks are used only to say what hardware this is
about.

## Why not just use PiKVM?

For a handful of machines, do: buy a PiKVM and stop reading. With its own
[Switch](https://docs.pikvm.org/switch/) it reaches 20 hosts, four per unit
and up to five units chained. This project is for the cases where the old
switch still has the better hardware:

- **Cabling.** One CAT5 run per server carries video, keyboard and mouse, and
  the module at the far end is powered by the server. The alternative is an
  HDMI cable and a USB cable per host, all of them reaching the switch.
- **Density.** Sixteen ports in 1U, already rack-mounted.
- **VGA.** Plenty of servers still have nothing else on the back, and each
  would need a VGA-to-HDMI converter in front of a PiKVM.
- **A module per server.** Each one keeps a keyboard, mouse and monitor
  present for its server whether or not that port is selected, so nothing
  hot-plugs when you switch.
- **Three consoles.** Two remote sessions and a local one, on different
  servers at the same time, from one box.
- **It already exists.** These switches and their modules are cheap second
  hand, and otherwise headed for scrap.

What it will not give you is PiKVM's picture: the video path is analog VGA,
with the resolutions of its era.

## Status

One thing works on a real DSR2020: `tools/avsp.py` logs in to the switch over
its own remote-session protocol, shows the screen of the server on a port, and
types on it, with no Java and no vendor code. See
[notes/viewer-protocol.md](notes/viewer-protocol.md).

    python3 tools/avsp.py 192.168.1.182 15 screenshot port15.png
    python3 tools/avsp.py 192.168.1.182 15 type 'uname -a'

The plan from here is a web page that does all the work in the browser, and a
small relay that can later run on the switch itself, so that nothing but the
switch is needed. [notes/design.md](notes/design.md) says what is being built,
why, and what was decided when.

Beyond that, firmware analysis:

- the firmware file format, and a script that unpacks it
- what the switch runs (Linux 2.4 on a PowerPC 405EP) and how it starts
- where its three FPGA images are and how they are loaded
- the serial link to the server modules: its registers and its frame format

See [notes/README.md](notes/README.md). The same firmware image serves the
DSR1020 and DSR4020, so most of this should apply to them too.

Tests: `python3 -m unittest discover -s tests`. They build their own data and
need neither a switch nor the firmware.

## What is not here

No vendor firmware, no files extracted from it, and no decompiled code. The
notes describe behaviour in our own words; the tools work on a copy of the
firmware that you supply.

## Reproducing the analysis

1. Download firmware 3.7.1.23 for the DSR1020/2020/4020 from Vertiv's legacy
   software downloads page, and save it as `firmware/dsr_x020_3.7.1.23.fl`.
2. Unpack it (needs Python 3 and `7z`):

       python3 tools/unpack.py

   It checks the file's SHA-256 first and writes everything under `unpacked/`.
3. For the code itself, import `unpacked/rootfs/main_app` into
   [Ghidra](https://ghidra-sre.org/). The scripts in `tools/ghidra_scripts/`
   pull out functions by the strings or addresses they refer to; the notes
   give addresses for the functions they describe.

`firmware/`, `unpacked/` and the Ghidra project are git-ignored.

## Licence

- Code (`tools/` and anything else that runs): the
  [Blue Oak Model License 1.0.0](LICENSE.md).
- Notes and documentation (`notes/`, and this file):
  [Creative Commons Attribution 4.0](notes/LICENSE).

Copyright Caleb L. Power and contributors.
