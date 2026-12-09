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

## Status

Firmware analysis only; nothing has been tried on hardware yet. So far:

- the firmware file format, and a script that unpacks it
- what the switch runs (Linux 2.4 on a PowerPC 405EP) and how it starts
- where its three FPGA images are and how they are loaded
- the serial link to the server modules: its registers and its frame format

See [notes/README.md](notes/README.md). The same firmware image serves the
DSR1020 and DSR4020, so most of this should apply to them too.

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
