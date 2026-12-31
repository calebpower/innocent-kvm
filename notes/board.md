# The DSR2020's main board

What is on the board, read from photographs of one unit (board made in 2007;
application firmware 03.07.01.18) on 2026-12-31. Nothing here has been
measured yet. Where a marking could not be read, it says so.

Warning for anyone opening one: the power supply is an open-frame unit inside
the case, with mains voltage on exposed parts a few centimeters from the main
board's edge. Attach probes with the power off.

## Main parts

| Part | Marking | What it is |
|---|---|---|
| Processor | AMCC PowerPC PPC405EP-3LB266C | the 405EP at 266 MHz, as the firmware said |
| U40 | Xilinx Spartan XC3S400, FG456 | the "UART FPGA": the module links, the SETUP port, the path to the video matrix. Matches the device code in its image |
| two of | Xilinx Spartan XC3S200, FT256 | the two "video FPGAs", one per digitizer channel. Matches the device code in their image |
| two of | Genesis gmZAN3SL-LF | the digitizers: analog video in, pixels out. One per channel, each beside its XC3S200 |
| beside each XC3S200 | Micron 46V8M16 -75 | memory for that channel |
| large, Avocent's logo | OSCAR3-AA 680-002-501 | the on-screen menu chip. Avocent's own part, not a stock FPGA, although the firmware loads an image called "oscar" |
| by the OSCAR chip | IDT 71V3556 | fast static memory |
| U5, with a paper label | "560-301-502 ... 2006 Avocent Corporation" | the flash |
| near the rear panel | Marvell 88E8001 | gigabit Ethernet controller: the reason the setup menu offers 1000 Mbps |
| U6 | Cypress CY2308 | clock distribution |

Sixteen 74ACT244 buffers sit in a block between the UART FPGA and the OSCAR
chip; what they carry has not been traced.

## Around the 16 ports

Behind the two banks of RJ45 sockets:

- three rows of small 16-pin parts, repeated along the ports. One reads
  **IDT QS3253**, a dual four-way switch;
- a row of 8-pin parts with the Analog Devices logo, most likely the receivers
  for video arriving on twisted pairs;
- a **26LS32AC**, a four-channel differential line receiver of the RS-422
  kind. So the data link to the modules is very likely differential, on one
  pair;
- an LM339 (four comparators), an IDT QS3384 bus switch, and a TL712.

The firmware's own debug text calls the video matrix "Intersil"
([video-matrix.md](video-matrix.md)). No part with that name has been read
off the board yet; the large parts toward the front of the board were not
legible in these photographs.

## Unpopulated headers

| Label | Holes | Where | Guess |
|---|---|---|---|
| **H1** | 3 in a row, pin 1 square | on the board's edge by the power supply, beside U12 and the test points TP1 and TP66 (TP66 is marked GND) | **the processor's console: boot monitor, kernel messages, root shell.** See below |
| H3 | 2 x 12 | between the flash and the processor | processor debug (JTAG) |
| (near H1) J1 | 5 in a row inside an outline, with two rows of surface pads | below H1 | an unfitted connector; not identified |
| J5 | 4 in a row | on the same edge as H1, by a voltage regulator | power or a fan |
| J16 | 7 in a row | left of the flash, by an unfitted push-button (SW1) | FPGA programming, or serial |
| (unlabelled in the photos) | 2 x 20 | front left | factory test |

### H1

The best candidate for the serial port that the rear panel does not have
([console-and-debug.md](console-and-debug.md), [boot-and-recovery.md](boot-and-recovery.md)):
three pins are what a console needs (transmit, receive, ground), and a ground
test point sits beside it.

U12, the part next to it, has 14 pins, its marking is not readable, and there
are three resistors around it and no capacitors. An RS-232 driver would need
capacitors, so U12 is more likely a logic buffer, and H1 more likely at logic
level (3.3 V) than at RS-232 levels. **That is a guess from a photograph. The
level must be measured before anything is connected.**

To do, in this order:

1. Power off: check which H1 pin is connected to TP66 (ground).
2. Power on, scope grounded at TP66: look at the other two pins during a
   start. The boot monitor prints at 9600 baud, so its bits are about 104
   microseconds wide. The pin that carries them is the switch's transmit; note
   its idle voltage.
3. Listen only: connect ground and that one pin to a serial adapter of the
   matching level. Expect "Booting in 2 seconds, Press a key now to bring up
   menu".
4. Only then connect the third pin.
