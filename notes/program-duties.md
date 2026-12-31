# What `main_app` does quietly: the duties a replacement inherits

Firmware 3.7.1.23. Static analysis only: Ghidra decompilation and raw
instruction scans of `main_app`, the kernel image (`vmlinux.bin`, loaded at
0xC0000000), the boot monitor (`part3.bin`) and the strings of the four vendor
kernel modules. Nothing here was tried on a device. Addresses are in `main_app`
unless they start with `0xc0` (kernel) or `0xfff` (boot monitor).

"Verified" means: read in the decompiler output or the disassembly at the
address given. "Verified by scan" means: every instruction of the program's
code segment was searched for the pattern named (for example every
load of a given address, or every call of a given function with its constant
arguments), so an absence is meaningful. Anything else is marked
"Not confirmed:".

## Short answers

- **The watchdog is a software timer in the kernel, and it is off until some
  program opens `/dev/watchdog`.** Once opened it resets the processor 120
  seconds after the last write. Closing the device does not stop it.
  `main_app` writes once every 30 seconds. A replacement that never opens the
  device is never reset. A replacement started on a running unit after
  killing `main_app` inherits an armed watchdog and has at most 120 seconds
  to feed it or switch it off. The processor's own hardware watchdog is not
  used by anything.
- **No fan control, no temperature sensor, no power supply monitoring** exist
  in this program. The power supply traps are dead code.
- **The only lights the program drives are two per port**, through two
  registers of the UART FPGA. No keep-alive is involved.
- **GPIO:** the program uses six pins, all at start-up or as interrupt inputs.
  It never touches the pin the boot monitor raises around flash writes.
- **Nothing is periodic at the hardware level except** polling the modules
  (already in [bdtp.md](bdtp.md)), the two light registers, and the watchdog
  write. Everything else periodic is session or network housekeeping.
- **Network:** the kernel has the drivers; `main_app` itself brings the
  interface up (through a bonding device) and runs `dhcpcd`. It does not force
  the link speed: it stores the wanted speed in the VPD record in boot flash
  and reboots.
- **The program reflashes server modules by itself** when their version
  differs from the image it carries. Nothing else is reflashed without being
  asked.

## Corrections and additions to other notes

1. `notes/README.md` register table for the UART FPGA lacks three blocks found
   here: `0x300` to `0x30a` (two PS/2 ports for the local console), `0x380`
   and `0x382` (the port lights). See sections 4 and 6.
2. `notes/README.md` says the network is one controller. The kernel carries
   the Marvell driver (`sk98lin`) and a bonding driver, and `main_app`
   configures `bond0` with `eth0` as its only member and skips `eth1` on
   purpose. See section 8.
3. `notes/console-and-debug.md`, listening ports: the two wait loops in `main`
   are now identified (section 1, steps 17 and 19).
4. `notes/console-and-debug.md`, "Use LEDs for AHI test status": identified
   (section 4).
5. `notes/console-and-debug.md`, factory command 0x30 (appliance status): the
   values "power supply 1 failed" and "power supply 2 failed" can never be
   returned by this firmware (section 3).
6. `notes/module-messages.md` section 5 asks whether a user setting gates the
   automatic module upgrade. No gate was found at the point where the upgrade
   is scheduled (section 9).

## The two halves of the program

It helps to know that `main_app` is two programs in one process:

- the **main board side**, older code from Avocent's analog switches
  (source names `main_board_thread.c`, `ARI_API.c`, `RIP_Task.c`,
  `DSR_SW.c`, `user_mod.c`, `PS2DK.C`, `hal/LED_mod.c`, `hal/osc_draw.c`,
  `oscr_scrns.c`). It owns the module links, the video matrix, the local
  console with its on-screen menu, and the port lights. It runs in one thread
  driven by a 5 ms tick.
- the **digital side** (the strings call it RCM): network sessions, the
  management protocol, the web server, settings.

They talk through in-process byte queues with a small message format (first
byte `0x41`). The digital side asks the main board side for its identity at
start-up and waits for the answer before it opens its network ports.

## 1. Start-up, in order

`/etc/rc.sysinit` mounts `/proc`, usbdevfs and three RAM file systems
(`/mnt/ram`, `/tmp`, `/var`), configures `lo`, and starts `/auto_run`, which
loads `avctdma.o`, `avctedge.o`, `avctgpt.o`, `avctebc.o`, unpacks `jar.tar`
to `/mnt/ram`, starts `pcscd` and then `/main_app`. Verified in the two
scripts.

`main` is at `0x100244b4`.

1. Parse the built-in version string into four numbers (`0x10025b74`), print
   the banner.
2. Write `/mnt/ram/sysctl.conf` (eight socket buffer and TCP settings) and
   run `sysctl -p` on it.
3. Map the GPIO block (`0x10037c7c`: `/dev/mem`, 0x10000 bytes at physical
   0xEF600000, pointer advanced by 0x700). Clear the output-select bits of
   GPIO 1 to 9 in register `0x708` (mask kept: `0xC0000FFF`) and set GPIO 1
   high (output register `|= 0x40000000`). See section 5.
4. Load the three FPGA images (`0x10046a5c`), described below.
5. `mount -n -t jffs2 /dev/mtdblock0 /mnt/jffs`.
6. Read the boot monitor's version: find the mtd partition named `BOOT` in
   `/proc/mtd` (`0x10046568`), read 0x1000 bytes at offset 0x2000
   (`0x10048de0`), find the text "ROM Monitor" and parse the four numbers
   after it (`0x10048cd0`).
7. Read version registers for the version screen: video FPGA `+0x42`, OSCAR
   `+0x610`, `+0x612`, `+0x614`.
8. Set up default thread attributes (detached, normal scheduling,
   `0x100451c0`) and lower the main thread to nice 10 (`0x10045278` with 0).
9. Install a SIGINT handler (`0x10024958`: stop the web server, close the
   video channels, exit).
10. Initialize mutex tables (`0x10038404`), OpenSSL (`0x100093c8`; it prints
    that hardware encryption is disabled), and three session lists
    (`0x1004e930`, `0x1004f528`).
11. `0x10024148` starts the first group of threads, with one-second pauses:
    watchdog and timer thread, console thread, target-select thread,
    `rcmRecvThread` (which in turn starts the whole main board side), mouse
    and keyboard message threads, video manager thread, `KmSendRecvThread`,
    one more session thread, the network configuration thread (through
    `0x1002fe74`), then `vidMgrInit(4)` (`0x100355e8`) and the video FPGA
    channel set-up (`0x1002b9f0`, which starts `vidfpgaThread`). The video
    parts belong to the video path notes.
12. Load the language file: `strings.mls` in the working directory, or
    `/mnt/jffs/strings.mls`. If neither loads the program exits.
13. Load the settings database (`0x100196b0`, files in section 7).
14. Start the LDAP module initializer, the discovery (AIDP) thread and the
    settings write-behind thread.
15. Signal the main board side that the digital side is up (`0x1003f270`).
16. Back in `main`: wait until the network configuration thread reports done
    (`0x10012998` reads a flag that `0x1001298c` sets).
17. Copy network settings into the MIB (`0x10010314`) and start the
    management protocol listener (port 3211, `0x1009d4a0`).
18. Wait until the main board side has answered the identity request
    (`0x1003ea04` returns 100; set by `rcmDownloadThread`, which gives up
    after 120 attempts of one second each and sets it anyway).
19. Set the session limit (`0x1004f5c4`), start the listeners for ports 3871,
    8192 and 2068, sleep 7 seconds, start the PPP monitor thread and the
    power-unit thread, send the start-up SNMP traps if SNMP is on
    (`0x10016b38` with 1 and 2), start the SNMP thread, register three
    change callbacks.
20. Loop forever, once a second: restart the web server or re-read name
    servers when a flag asks for it.

The web server (`webs`) is started with `system("cd webpages/LINUX; ./webs&")`
from `0x1003388c` when it is enabled in the settings.

### FPGA loading (`0x10046a5c`)

Verified in the decompiler output.

1. Optional override files `videofpga.hx`, `oscarfpga.hx`, `uartfpga.hx` in
   the working directory.
2. Map the three windows: OSCAR 0x20000000, video 0x30000000, UART
   0x40000000, each 0x10000000 bytes long (`0x10037a60`, `0x10037b14`,
   `0x10037bc8`).
3. GPIO set-up: GPIO 15 made an input (direction register `0x704`, bit
   `0x00010000` cleared; input-select register `0x730` low two bits set to
   01); GPIO 16 switched to plain output (register `0x70c`, top two bits
   cleared).
4. Loop until done:
   - pulse GPIO 16 (output bit `0x8000`): high, low, high. This is the
     FPGAs' program pin;
   - slow the external bus: `/dev/avctebc`, ioctl `0xc004f130` reads and
     `0xc004f131` writes a (register number, value) pair; registers 0x13 and
     0x14 are set to `0x01855200` (`0x10046ed8`);
   - UART FPGA: each byte is written eight times to the first register of
     its window, shifted right one bit each time (serial load, low bit
     first), then eight writes of 0xFF;
   - video FPGA: each byte written once to the first register of its window;
   - OSCAR: each byte written once to the first register of its window;
   - restore the bus timing: registers 0x13 and 0x14 to `0x01028200`
     (`0x1004705c`);
   - read GPIO 15 (input register `0x71c`, bit `0x00010000`). 1 means all
     loaded. 0 repeats the whole loop, forever.
5. Print the UART FPGA version (`+0x3a0`) and video FPGA version (`+0x02`).

A replacement must do exactly this at every power-on. Nothing else loads the
FPGAs.

### Device nodes and mappings the program uses

| What | How | Where |
|---|---|---|
| `/dev/mem` | GPIO at 0xEF600700; OSCAR, video, UART windows; a second 4 KB map of 0x30000000 for the video code | `0x10037c7c`, `0x10037a60`, `0x10037b14`, `0x10037bc8`, `0x100dcc08` |
| `/dev/avctebc` | bus timing, two ioctls, only during FPGA load | `0x10046ed8`, `0x1004705c` |
| `/dev/avctedge` | opened three times; ioctl `0xc004f110` with an interrupt number, then `select()` wakes on each interrupt. Number 1: module links. Number 0: local PS/2. Number 3: SETUP and power-unit UARTs | `0x10070760`, `0x100489ac` |
| `/dev/avctgpt` | ioctl `0xc004f101` with 5: the file becomes readable every 5 time units. This is the main board tick | `0x10070760` |
| `/dev/avctdma` | video (not covered here) | |
| `/dev/watchdog` | section 2 | `0x10024348` |
| `/dev/input/events` | a USB keyboard or mouse on the local console (`lld_usb_thread`) | `0x1005245c` |
| the `BOOT` mtd partition, by name from `/proc/mtd` | boot monitor version, MAC addresses, VPD record | `0x10046568` |
| `/dev/ttyS1` | factory loopback test only | see console notes |

Not confirmed: the time unit of the `avctgpt` tick. The module has a symbol
named `wait1ms`, so 1 ms units and a 5 ms tick are likely.

The program also uses three **system calls that are not standard Linux**:
numbers 0xE2, 0xE1 and 0xE5 (0xD2, 0xD1, 0xD5 on another kernel version; the
choice is made in `0x100456b4`). The delay routine `0x10045350` calls them
for delays of 1, 5 and 10 ms. Not confirmed: that they are exactly 1, 5 and 10
ms waits; this is inferred from how the delay routine adds them up. The vendor
kernel must provide them. A replacement can avoid them by using
`/dev/avctgpt` or ordinary sleeps.

### Threads

Created through `0x10045cdc`. Priorities are set with `0x10045278`: 0 means
ordinary scheduling at nice 10, 6 to 13 mean round-robin real-time at that
level above the minimum. The list comes from a scan of every call of the
create routine.

| Entry | Name (from strings where one exists) | Priority | What it does |
|---|---|---|---|
| `0x10024348` | watchdog and timer thread | 12 | 5 ms loop: runs the software timer list (`0x10045fe8`); feeds the watchdog. Section 2 |
| `0x10025fb4` | console | | SETUP port menu ([console-and-debug.md](console-and-debug.md)) |
| `0x10027e3c`, `0x10027ef0` | SYS and USR loggers | | debug text to standard output and to the SETUP port |
| `0x100489ac` | bvComm receive | 13 | receive interrupts of the SETUP and power-unit UARTs |
| `0x1003c5a4` | `dsrTargetSelectThread` | 6 | every 50 ms: pending channel selections (`0x1003c7dc`) |
| `0x1003ea10` | `rcmRecvThread` | 7 | starts the main board side (`0x100706c4`), then reads its messages |
| `0x10070730` | `mainBoardThread` (body `0x10070a40`) | 9 | the whole main board side, one pass per tick |
| `0x10070760` | `mainBoardIsrThread` | 13 | waits on the three interrupt sources; module link receive (`0x10053f90`), PS/2 wake-up, tick |
| `0x10055530` | PS/2 low-level thread | 11 | bit-level housekeeping of the two local PS/2 ports. Section 6 |
| `0x1005245c` | `lld_usb_thread` | | reads `/dev/input/events` for a local USB keyboard or mouse |
| `0x10078048` | "OSCAR Helper" | | slow jobs asked for by the on-screen menu, including reboot |
| `0x1003f568` | `rcmDownloadThread` | | asks the main board side for its identity, then ends |
| `0x1003f774` | `rcmBackgroundThread` | | requests the server table and similar from the main board side |
| `0x1003cb60` | mouse message thread | 6 | mouse data from sessions to the main board side; 10 ms timer |
| `0x1003c8f8` | keyboard message thread | 6 | keyboard data and keyboard light requests |
| `0x1004c628` | video manager | | 50 ms timer; starts `0x1004ba4c` |
| `0x1004ba4c` | load monitor | | every 5 s reads `/proc/stat` and prints processor load and video rate |
| `0x1004dd94` | `vidCtrlThread` | 0 | one per video channel |
| `0x1002d884` | `vidfpgaThread` | 0 | video |
| `0x10004d18` | `KmSendRecvThread` | 0 | session traffic; starts `kmLoginThread` `0x10004f2c` and `kmShutdownThread` `0x100054dc` |
| `0x100073fc` | second session thread | 0 | 5 s timer; Not confirmed: its exact role |
| `0x10033a40` | virtual media / video command thread | | per session |
| `0x10030a0c` | `ipConfigThread` | | network bring-up and later changes. Section 8 |
| `0x100240ac` | LDAP module start | | runs once |
| `0x100e2a98` | `aidpThread` | | discovery protocol |
| `0x1001bb0c` | `flash_update` | | writes changed settings sections to `/mnt/jffs` after a delay |
| `0x1009d4a0`, `0x100c0670` | management protocol listener and per-connection thread | | port 3211 |
| `0x1000452c`, `0x100041d8`, `0x10004340` | listeners | | ports 3871, 8192, 2068 |
| `0x10009628` | PPP monitor | | waits on the FIFO `/mnt/ram/pppfifo`. Section 10 |
| `0x100475d0` | `spcThread` | | power-unit port. Section 10 |
| `0x1009d404` | `snmpThread` | | checks every 2 s whether SNMP is enabled, runs the agent while it is |
| `0x10050c34`, `0x1008db44` | smart card (local and session) | | only with a card reader |
| `0x10019334`, `0x10019428` | settings file create and load | | on request from the management protocol |
| `0x10049878` | local login check | | per login |
| `0x10036184` | firmware download | | on request |
| `0x100393bc` | delayed reboot | | on request |

## 2. The watchdog

### What it is

A driver built into the kernel, the MontaVista "PPC 405 watchdog", registered
as `/dev/watchdog`. In this build it is a **software** timer: it never programs
the processor's watchdog bits.

Verified in the kernel image:

- The kernel writes the timer control register once (`0xc02279c4`), with
  `0x04400000`: periodic interrupt and auto-reload only. The watchdog period,
  watchdog reset and watchdog interrupt fields are zero. Verified by scan:
  there is no other write of that register in the kernel.
- The boot monitor first writes zero to that register (`0xfff82030`) and later
  sets and clears only the same two bits (`0xfff885a0`, `0xfff885f8`).
  Verified by scan of all writes of the register in the monitor. So the
  processor's own watchdog reset is never armed.
- The timer interrupt (`0xc0005e68`) counts a word down once per tick (100
  ticks a second). When it passes zero the kernel calls the watchdog's
  routine (`0xc00c1474`). If the watchdog is enabled that routine calls the
  machine restart hook with the text "Watchdog Timer Timed out, system
  reset!". The restart hook (`0xc000d708`) prints and resets the processor
  through the debug control register (`0xc00022d8`).
- Enable flag and period are zero at boot (they are in zero-initialized
  memory). They can be set from the kernel command line with `wdt=<seconds>`
  (`0xc02279f4`). None of the five command lines in the boot wrapper contains
  `wdt=`. Not confirmed: that the boot monitor passes no other command line.
- **open** (`0xc00c14f4`): only one opener at a time (a second open returns
  "busy"). If the period is zero it becomes 120 seconds. The watchdog is
  enabled and the countdown is loaded with period times 100 ticks.
- **write** (`0xc00c1574`): any write of at least one byte reloads the
  countdown.
- **close** (`0xc00c1550`): clears the "open" flag and nothing else. **The
  watchdog stays enabled.** There is no magic character.
- **ioctl** (`0xc00c15a4`): `0x40045705` reloads the countdown (keep-alive).
  `0x40045704` takes a pointer to a word: bit 0 set disables the watchdog,
  bit 1 set enables it. `0x40285700` returns an identity block.
  `0x80045707` looks like "set period" but only reloads the countdown; the
  value passed is not stored. So the period is 120 seconds unless `wdt=` was
  given.

### Who feeds it

Thread `0x10024348` in `main_app`, started first of all threads:

    if the kernel command line contains "/dev/nfs"  (0x1002edec)
       or the file /mnt/jffs/no_watchdog can be opened:
        print "=== WARNING === WATCHDOG TIMER IS DISABLED"; never open the device
    else:
        fd = open("/dev/watchdog", write-only); exit(1) if that fails
    set priority 12; register seven software timers (section 9)
    count = 6000
    forever:
        count += 1
        delay 5 ms                  (0x10045350)
        run the software timer list (0x10045fe8)
        if count >= 6000:
            count = 0
            if fd is open: write 1 byte to it

So: the first write comes on the first pass, then one write every 6000 passes,
nominally every 30 seconds, against a 120 second limit. No GPIO, no FPGA
register and no other device is involved. Verified in the decompiler output.

`/mnt/jffs/no_watchdog` switches off exactly one thing: the open of
`/dev/watchdog`. The thread and its timers run as before. Because the kernel's
watchdog is only armed by that open, a unit with this file has no watchdog at
all.

### What happens if nobody feeds it

- If `/dev/watchdog` was never opened since boot: nothing. There is no
  timeout.
- If it was opened and the writes stop (the program hangs, or exits; it calls
  `exit(1)` in dozens of error paths, which looks deliberate): the kernel
  resets the processor within 120 seconds of the last write.

### What this means for a replacement

1. A replacement that starts **instead of** `main_app` at boot has nothing to
   feed. It may open the device on purpose to get the same protection; then
   it must write at least every 120 seconds.
2. A replacement started **on a running unit after stopping `main_app`** has
   an armed watchdog and up to 120 seconds. It must open `/dev/watchdog` and
   either keep writing, or disable it once with ioctl `0x40045704` and a
   word with bit 0 set. The same applies to any experiment that kills
   `main_app` from a shell: the unit will reboot about two minutes later
   unless this is done. Not confirmed on hardware.
3. Creating `/mnt/jffs/no_watchdog` (it needs a shell) makes the stock program
   leave the watchdog unarmed from the next boot. That is the safest state
   for experiments that stop and start programs by hand.

Not confirmed: an external supervisor chip on the board that could reset the
processor on its own. The firmware shows no sign of one: no pin and no FPGA
register is written periodically for that purpose (the complete list of GPIO
writes is in section 5; the only FPGA registers written every tick are the two
light registers). The four vendor modules contain no watchdog code (strings
and symbol names only were checked).

## 3. Fans, temperature, power supplies

- **Fans:** no string, no register and no GPIO in `main_app` relates to a
  fan. Verified by searching the strings; the GPIO list in section 5 is
  complete. If the unit has a fan it is wired to run on its own.
- **Temperature:** the only temperature code reads a sensor in an attached
  power unit over the power-unit serial port (strings beginning
  `cycladesGetTemperature`). The switch has no temperature reading of its own
  in this program.
- **Power supplies:** the program has an "appliance status" (`0x10010454`)
  with eight values, of which 7 and 8 mean power supply 1 or 2 failed, and two
  trap routines (`0x1001795c` failure, `0x1001799c` restored). Verified by
  scan: the status routine is called from four places, always with 1 or 2
  (ready, start-up in progress); the two trap routines are called from
  nowhere and their addresses do not appear as data. So this firmware never
  detects a power supply failure. The code is left over from the models with
  two supplies. Nothing reads a power-good input.

A replacement has nothing to do for any of the three. Leaving them out breaks
nothing.

## 4. Lights

### What exists in the code

Only one kind: **two lights per port, 16 ports**, in `hal/LED_mod.c`.
There is no code for a power light, an "online" light for the unit, or
per-user lights. Not confirmed: whether such lights exist on the panel and are
hard-wired; GPIO 1, which `main` sets high once, could be one (section 5).

### How they are driven

Two 16-bit registers in the UART FPGA, one bit per port (bit n = port n):

| UART FPGA offset | What |
|---|---|
| `0x380` | light 1 of each port |
| `0x382` | light 2 of each port |

Both are written with zero at start (`0x10054d5c`) and then rewritten on every
pass of the main board loop (`0x10054ae8`) from a table in memory at
`0x101fee10`: two sets of 2 x 16 entries, each entry four 16-bit words
(state, saved state, blink period, last toggle time).

- Set a light: `0x10054e60` (set 0) and `0x10054dd8` (any set).
- Blink: `0x10054cb0` through `0x10054f24`. A period of 100 means "follow the
  common half-second phase" (a flag that flips every 100 ticks); another
  non-zero period toggles that light on its own. Period 0 restores the saved
  state.

What they show, verified from the call sites:

| Light | On | Off |
|---|---|---|
| 1 | a module on that port came online (`0x1005e000`), or a cascaded switch was registered on it (`0x10065a98`) | module offline (`0x1005ffe0`), cascade removed (`0x10065bb4`) |
| 2 | a user (local or remote) is connected to a module on that port (`0x1005e978` called with a non-zero mode) | the connection is released (same routine, mode 0) |
| both, blinking | the module on that port is being reflashed (`0x1007f0c8`) | |

Not confirmed: which color is which on the panel.

### "Use LEDs for AHI test status"

The Test Mode Menu item sets a byte (`0x101c5064`, through `0x10054f48` and
`0x10054f58`). That byte chooses which of the two sets in the table is copied
to the registers. Set 0 is normal operation. In set 1 only light 2 is ever
written, and it mirrors "module online" (the same two call sites as light 1
above, through `0x10054dd8` with set 1). So in that mode light 2 of every port
shows whether a module answers, and light 1 stays off. It is a manufacturing
check of the port links. It is not stored.

### For a replacement

Write the two registers whenever the state changes. No refresh is needed as
far as the code shows; the stock program rewrites them every tick only because
that is how its loop is built. Omitting them leaves the lights dark and breaks
nothing else.

## 5. GPIO and other memory outside the FPGA windows

The pointer to the GPIO block is one global (`0x101c4e1c`), set once in
`main`. Verified by scan: every load of that global was listed, and the
mapping routine is called from one place. The complete use is:

Bit masks are as written to the register; the 405EP numbers its pins from
the most significant bit, so mask `0x80000000` is GPIO 0.

| Pin | Mask | Direction | Use | Where |
|---|---|---|---|---|
| GPIO 1 | `0x40000000` | out | set high once at start-up, never changed. Not confirmed: what it drives | `main` |
| GPIO 1 to 9 | (register `0x708`) | | switched to plain GPIO outputs at start-up | `main` |
| GPIO 15 | `0x00010000` | in | "all FPGAs configured" | `0x10046a5c` |
| GPIO 16 | `0x00008000` | out | FPGA program pulse | `0x10046a5c` |
| GPIO 17 | `0x00004000` | in | local PS/2 interrupt line, read as a level (low = pending) besides arriving as interrupt 0 | `0x10070760` |
| GPIO 18 | `0x00002000` | in | module link interrupt line, read as a level in the receive loop (low = more to do) besides arriving as interrupt 1 | `0x10053f90` |
| GPIO 2 to 7 | `0x20000000` to `0x01000000` | out | timing marks for an oscilloscope in the PS/2 and module code. Dead: they are written only when a mode variable (`0x101c4e00`) is 1 or 5, and verified by scan nothing ever writes that variable | `0x10055530`, `0x100557a0`, `0x10055b2c`, `0x100553f8`, `0x100623e8`, `0x10070a40` |

**GPIO 30 (mask `0x00000002`), which the boot monitor raises around its flash
writes, is never touched by `main_app`.** When `main_app` writes flash (the
MAC sector, the VPD sector, a firmware update) it goes through the kernel's
mtd device and does nothing with GPIO. Not confirmed: whether the kernel's
flash driver handles that pin; if it is a write-protect or programming
voltage control, the kernel must be doing it, because updates from the running
system work.

The direction register is changed for GPIO 15 only. The directions of the
other pins are whatever the boot monitor and kernel left.

Other memory outside the three FPGA windows: none. Verified: the only
`/dev/mem` mappings are the five listed in section 1.

The external bus timing registers changed around FPGA loading go through
`/dev/avctebc`, not through memory.

## 6. The local console and the on-screen menu, in outline

### What it is

A monitor, keyboard and mouse plugged into the switch itself. The video comes
from one output of the video matrix ([video-matrix.md](video-matrix.md)) and
passes through the OSCAR chip, which can overlay a menu on it. Keyboard and
mouse are read by `main_app` and forwarded to the selected module as ordinary
link messages ([module-messages.md](module-messages.md), command `0x24`, built
at `0x100623e8`). There is no hardware path from the local keyboard to a
server: if the program does not forward keys, nothing arrives.

### Keyboard and mouse input

Two sources, both handled in software:

1. **PS/2**, two ports implemented in the UART FPGA. Registers (16 bits):

   | UART FPGA offset | What |
   |---|---|
   | `0x300` | control. Bit 0: reset pulse, port 1. Bit 1: receive enable, port 1. Bit 2: reset pulse, port 2. Bit 3: receive enable, port 2 |
   | `0x302` | status. Port 1: bits 0 and 1 transmit in progress, bit 2 byte received, bit 3 (with bit 2) line busy. Port 2: the same in bits 4 to 7 |
   | `0x304`, `0x306` | port 1 transmit data, receive data |
   | `0x308`, `0x30a` | port 2 transmit data, receive data |

   Bit meanings are inferred from how `0x10055530`, `0x100557a0`,
   `0x10055b2c` and `0x100553f8` use them; treat them as a starting point.
   Port 1 is the keyboard (`PS2DK.C`, set up at `0x1007a464`), port 2 the
   mouse (`0x1007b540`). The FPGA does the bit timing; the program handles
   bytes, with a 200-unit transmit timeout. Wake-up: interrupt 0 through
   `/dev/avctedge`, plus the level of GPIO 17.
2. **USB**, through the kernel's input layer: `lld_usb_thread`
   (`0x1005245c`) reads `/dev/input/events`. Not confirmed: the record format
   (not read).

The keyboard code keeps its own state (lights, typematic, scan set) and a
country setting from `/mnt/jffs/country.dat`.

### How the menu is drawn

The OSCAR chip is not a frame buffer in processor memory. It is a display
generator with its own memory (the board has a static RAM beside it), reached
through a small register block. From `hal/osc_draw.c` (`0x10057800` to
`0x1005ab00`, 62 functions, read in outline):

| OSCAR offset | Block | Registers seen |
|---|---|---|
| `0x600` | memory port, shared | `+0x00` address within a page (0 to 0x1FF), `+0x02` page number (pages from 0x1C0 hold fonts), `+0x04` access mode (values 1, 2, 4, 0x0C, 0x11 seen), `+0x06` data, `+0x08` and `+0x0A` cleared at start, `+0x0C` plane select, `+0x10` to `+0x14` version (three bytes), `+0x18` and `+0x1A` palette value and index (64 entries loaded from a table at `0x100fd52c`), `+0x94` written 1 at start |
| `0x700`, `0x720`, `0x900`, `0x920` | one per display channel (the code has room for four) | `+0x00`, `+0x02` menu position (start-up value 0x32, 0x32), `+0x04`, `+0x06` offset, `+0x08` control: bit 0 **menu shown**, bit 2 another overlay switch, `+0x0A` control: bit 7 pointer reset, bits 4 and 5 pointer, `+0x0C` a measured value of the incoming video (read; a change of more than 10 percent means the resolution changed, `0x10059fac`), `+0x0E` pointer shape, 16 words written in a row (`0x1005a424`), `+0x10`, `+0x12` set to 0xFF at start |

At start-up (`0x100595c8`, then `0x10057c84` for each local user) the program
loads two fonts and the palette into the chip's memory through the memory
port (`0x1005a1fc`, `0x1005a05c`). Drawing is done by queuing small drawing
commands into a 4 KB ring per channel, which a later routine (`0x10059264`)
turns into register writes. Screens are built from character cells and
glyphs, not pixels.

Not confirmed: the meaning of the access modes, the size of the cell memory,
and which of the four channel blocks is the DSR2020's single local port
(index 0, at `0x700`, is the one initialized with fonts).

### The minimum for "a selected server, a working keyboard, no menu"

1. Load the OSCAR image with the other FPGAs (section 1). Without it the
   local video path may be dead. Not confirmed: whether the chip passes video
   before it is configured.
2. Leave the menu off: bit 0 of channel register `+0x08` clear. After
   loading, the stock program clears it before it draws anything
   (`0x1005a05c`), so "never set it" is the whole job. Fonts and palette are
   only needed to show a menu.
3. Route a module's video to the local output with the video matrix
   ([video-matrix.md](video-matrix.md)).
4. Select the same module for keyboard and mouse on its link
   ([module-messages.md](module-messages.md), command `0x30`).
5. Run a PS/2 host on the two FPGA ports (reset the device, set lights,
   read scan codes), translate, and send command `0x24` messages. This is
   the real work: several hundred lines in the stock program. A USB keyboard
   through `/dev/input/events` is probably less work than PS/2.

Leaving the local console out entirely costs nothing elsewhere: the remote
path does not depend on it. Not confirmed: that an unconfigured or idle OSCAR
chip has no effect on the digitizers' video; the matrix feeds the digitizers
from separate outputs, so it should not.

## 7. Non-volatile storage

### Boot flash, outside any file system

Read through the mtd partition named `BOOT` (found by name in `/proc/mtd`,
`0x10046568`). Offsets are within that partition; the absolute addresses are
in [boot-and-recovery.md](boot-and-recovery.md).

| Offset | Size | What | Read by | Written by |
|---|---|---|---|---|
| `0x2000` | 0x1000 | boot monitor text; its version is parsed from here | `0x10048de0` | firmware update only |
| `0x40000` | 0xD4 | the VPD record. `main_app` uses offsets `0x18` (forced speed: 0, 10, 100 or 1000) and `0x1C` (0 automatic, 1 half, 2 full duplex), and the image fields during an update | `0x1003ad94` | `0x1003b220` when the speed setting changes; the update code. Each write erases the 0x20000 sector first |
| `0x7FFF0` | 16 | two MAC addresses of 6 bytes: the second one (offset `0x7FFF6`) is **the unit's MAC**; the first is a spare the program can read and write but does not use for the network | `0x1003aba4`, `0x1003ab14` | `0x1003ac14`, `0x1003ace8`: erases the sector at `0x60000`, which holds the reset vector. Never call |

The running system gets its MAC from the kernel: `ipConfigThread` asks `eth0`
for its hardware address and copies it to `bond0`. The flash copy is read only
for display, for the "invalid MAC" check at the console, and by the factory
protocol. **A replacement should take the MAC from the interface and never
write flash for it.**

### `/mnt/jffs` (JFFS2 on `/dev/mtdblock0`)

Formats are given in outline only. No values were extracted.

| File | What | Format | Secret? | Needed for identity? |
|---|---|---|---|---|
| `VitalData/eidCurrent` (older location: `eidCurrent`) | the unit's EID, 8 bytes | raw | no | **yes** |
| `VitalData/SerialNumber` | serial number | text | no | **yes** |
| `VitalData/PartNumber` | part number | text | no | yes, for display |
| `eeparm.dat` | 0x680 bytes written as one block (`0x1003af38`, read `0x1003b0ec`). Offset 0: 16 bytes of network basics, valid when the first 16-bit word is `0x3356` (address, mask, gateway, a speed code and a mode byte). Offset `0x40`: the console security record, 0xA0 bytes, valid when its first word is `0x3379`. Three more blocks at `0x100`, `0x120`, `0x580` not interpreted | binary | **yes** (console security) | no |
| `ip_parms.dat` | the full network configuration including IPv6 (`0x1002ffac` reads it) | not read | no | no |
| `resolv.conf` | name servers | text | no | no |
| `Avocent_<section>.dat`, with `.bak` and `.new` beside it | the settings database, one file per section. Sections seen: `user`, `server`, `options`, `exitmacro`, `cascadeswitch`, `serial`, `spcdevice`, `spcsocket`, `spcinlet`, `spccircuit` (and numbered `spc<N>...`), plus sections for modules, LDAP, SNMP, network parameters and virtual media whose exact names were not read | key and value text, as far as the key names in the strings show | **yes**: `user` holds the accounts; the SNMP section holds community names; the LDAP section may hold a bind password; the power-unit sections hold a device password | no |
| `appliance_cert`, `appliance_key` | the unit's TLS certificate and **private key** | not read | **yes** | only to keep the same TLS identity |
| `dsview_cert`, `certificate.dat` | management server certificate | not read | sensitive | no |
| `config.dat` | main board side: 4-byte header (first byte 1) and 0x18 bytes: a few option bytes and three version words that are compared with the running OSCAR and FPGA versions at start (`0x10090768`) | binary | no | no |
| `country.dat` | keyboard country | binary | no | no |
| `display.dat`, `menu.dat`, `flag.dat`, `scan.dat`, `broadcast.dat`, `security.dat` | on-screen menu settings: display, menu order, flag, scanning, broadcast, screen saver and menu password | binary | `security.dat`: **yes** | no |
| `strings.mls` | fallback language file | | no | no |
| `no_watchdog`, `avoPrintf`, `enable.log`, `enable_aidp.log`, `fpgahush.txt`, `dma.txt`, `makelock.txt`, `adcdbg.txt`, `logmode.txt`, `filter.txt`, `adcregs<NN>.txt` | switches and debug files ([console-and-debug.md](console-and-debug.md)) | | no | no |

How sections are saved (`0x10022be4`): the new content is written to
`<name>.new`; the old `.bak` is removed; `.dat` is renamed to `.bak`; `.new`
is renamed to `.dat`. Saving is delayed: a 100 ms timer (`0x1001c2b4`) counts
down per section and wakes the `flash_update` thread (`0x1001bb0c`).

Not confirmed: how each secret is stored (plain, hashed or encrypted). That
was deliberately not examined.

### What a replacement must read to keep a unit's identity

- MAC: from the network interface (the kernel has it).
- EID: `/mnt/jffs/VitalData/eidCurrent`, 8 bytes.
- Serial number: `/mnt/jffs/VitalData/SerialNumber`.
- Nothing else is needed for identity. The modules carry their own EIDs and
  names. The module table in the settings database is a cache of what the
  modules report, with user-given names.

A replacement that wants to coexist with the stock program on the same unit
(booting one or the other) should keep its own settings in its own files and
leave every file above untouched.

## 8. Network bring-up

Done by `main_app` itself, in `ipConfigThread` (`0x10030a0c`). The kernel only
provides drivers: its strings show the Marvell `sk98lin` driver, a bonding
driver and EHCI USB built in.

Normal boot (root not on NFS), verified in the decompiler output:

1. Read the stored configuration (`eeparm.dat` header through `0x1003a414`,
   then `/mnt/jffs/ip_parms.dat`).
2. Take `eth0` and `bond0` down. Every helper in this sequence does nothing
   when given the name `eth1` (each starts with a comparison against that
   name), although the sequence calls them for `eth1` too. So the second
   interface is deliberately left alone.
3. Read `eth0`'s MAC (ioctl `0x8927`) and set it on `bond0` (`0x8924`,
   `0x10031340`).
4. Bring `bond0` up (`0x10031214`), set its MTU to 1460 if different
   (`0x100312bc`), make `eth0` a member (ioctl `0x8990`, `0x100310b0`).
5. Write the name `bond0` to `/mnt/ram/enet_dev` (the web server's CGI reads
   it).
6. Apply the configuration (`0x100316fc`): static address, mask and gateway
   by ioctl, or `dhcpcd -t 40 -Y -N -l 604800 -L /mnt/ram bond0` (a 7-day
   lease request; `-B` with a 10 second timeout in the "detect" case), or
   the IPv6 equivalents (`dhcp6c` with a configuration written to
   `/mnt/ram/dhcp6c.conf`, a `route -A inet6` command). `dhcpcd -k` and a
   `kill` of the `dhcp6c` process undo them.
7. Report done; then wait for change requests on a message queue.

With root on NFS it uses `eth0` as the kernel left it.

**Link speed.** Verified by scan: `main_app` contains no ethtool or MII
ioctl (none of `0x8946` to `0x8949`, no device-private ioctl). The complete
set of socket ioctls it uses is `0x890B`, `0x890C`, `0x8913` to `0x8916`,
`0x8919`, `0x891B` to `0x891D`, `0x8921`, `0x8922`, `0x8924`, `0x8927`,
`0x8933`, `0x8936`, `0x8990`. The "Network Speed" setting is stored as a code
in `eeparm.dat` and, when it differs from the VPD, written into the VPD
record at offsets `0x18` and `0x1C` (`0x1003b220`); the menu then reboots.
Not confirmed: who applies it at the next boot. The kernel image does not
contain the text `VPD_START`, so it does not read the record itself; the boot
monitor does read it and has a speed menu of its own, so it most likely
programs the interface or passes the setting to the kernel.

Not confirmed: which hardware is `eth0`. The boot monitor knows two
interfaces (the processor's own and the Marvell part); the kernel names them
in its own order.

A replacement has to do steps 3 to 6 in some form, or simply configure `eth0`
directly. Nothing at link level is required of it.

## 9. Everything periodic

### Software timers

One list (`0x10045438` adds an entry; periods are rounded to 5 ms), run by
the watchdog thread. Verified by scan of every call of the add routine.

| Period | Routine | What |
|---|---|---|
| 10 ms | `0x10005188` | per-session countdown |
| 10 ms | `0x1000495c` | per-client counter; every 25th time calls `0x1004fd98` |
| 10 ms | `0x1003d1a0` | wakes the mouse message thread |
| 10 ms | `0x100714e4` | countdown used while module names are synchronized |
| 50 ms | `0x1004cf6c` | wakes the video manager |
| 100 ms | `0x10040154` | start-up sequencing of the digital side; sets "appliance ready" |
| 100 ms | `0x1001c2b4` | settings write-behind countdowns |
| 100 ms | `0x100513ac` | local smart card |
| 1 s | `0x1001357c` | elapsed-seconds counters for 22 table entries in the MIB |
| 1 s | `0x10004a14` | session inactivity timeout |
| 1 s | `0x100094d0` | PPP authentication and inactivity timers; runs `/etc/ppp/ppp-off` on expiry |
| 1 s | `0x10024b54` | removes finished entries from a list |
| 3 s | `0x10005208` | sends message `0x104` to every active video session |
| 5 s | `0x10005f68`, `0x10007e58` | wake the two session threads |
| configured, in seconds | `0x1000de8c` | "hello" to a DSView management server, only when one is configured |
| not read | registered at `0x1008dbb8` | smart card |

### Other periodic work

| Period | Where | What |
|---|---|---|
| 5 ms tick | `mainBoardThread` `0x10070a40` | one pass over: local users and menu (`0x10092d5c`), module name queues, switching requests (`0x1006db34`), menu redraw (`0x100746c8`), the 16 ports (`0x10070bd8`: link polling and module tasks), the lights (`0x10054ae8`) |
| 200 ticks | `0x100548fc` | asks the digital side for system information until it answers |
| 30 s | `0x10024348` | watchdog write |
| 50 ms | `0x1003c5a4` | pending target selections |
| 2 s | `0x1009d404` | is SNMP enabled? |
| 5 s | `0x100475d0` | power-unit port poll (section 10) |
| 5 s | `0x1004ba4c` | processor load from `/proc/stat` |
| 1 s | `main` | restart requests for the web server |
| 7 days | `dhcpcd` (separate process) | lease renewal |

There is **no clock setting** (no NTP, no call that sets the time; verified
in the imported symbol names), **no log rotation** (logs exist only in RAM and
only when a switch file asks for them), and SNMP traps are sent on events
only, with two at start-up.

### The "subsystem flash versions" check

The console line "Verifying subsystem flash versions..." itself does nothing:
the console thread prints it, sleeps 10 seconds and prints "done"
(`0x10025fb4`). The real check is on the main board side and concerns
**server modules only**:

1. `subsys.bin` is read into memory at start (`0x10056e18`, up to 0xD0000
   bytes). It holds only images for modules (application, boot loader and,
   for some types, a small FPGA image); see `notes/README.md`.
2. When a module has reported its system information, the handler
   (`0x1007cc3c`) compares the module's application version with the version
   of the bundled image for that module type (`0x1007d348`: look up the image
   for the type, compare the 32-bit version word; equal means nothing to do).
3. On any difference, or when the module says it is not running its
   application, the handler marks the module "needs upgrade" (bit `0x40` of
   the flag word at offset 6 of the module record) and sets bit 3 of its task
   word (offset 8), which is the bit of the upgrade task (`0x1007f0c8`). No
   setting is consulted at this point. Verified in the decompiler output of
   `0x1007cc3c`.
4. The upgrade task starts when the module is online and no other upgrade is
   running on that port. It also compares the boot loader version and, for
   module types with an FPGA, the FPGA image version
   ([module-messages.md](module-messages.md)). Both lights of the port blink
   while it runs.
5. The on-screen menu and the management protocol can start the same task on
   request (`0x1005f12c` counts and schedules all modules of one type that
   are marked).

So the comparison is "is different", not "is older": a module newer than the
bundled image is reflashed downward as well. Not confirmed: a gate further
inside the upgrade task (its state machine was not read to the end); but a
real unit has been seen reflashing a module on its own
([management-protocol.md](management-protocol.md)).

Nothing other than server modules is reflashed without being asked. The
switch's own flash is written only by: a firmware update that someone starts
(console, web, management protocol, factory command 0x18); a change of the
network speed setting (VPD sector); the manufacturing commands that set the
MAC; and ordinary settings files in JFFS2. A cascaded switch or an attached
power unit is upgraded only on request.

**For a replacement:** never send link command `0x04`, and the modules keep
whatever firmware they have ([module-messages.md](module-messages.md),
section 5). Not loading `subsys.bin` at all makes an accidental upgrade
impossible.

## 10. The power-unit port and the modem port

**Power-unit ("SPC") port.** `spcThread` (`0x100475d0`) opens channel 1 of the
FPGA's two-channel UART at 9600 baud and, every 5 seconds, runs one step of a
state machine (`0x100ad6e0`). With nothing attached the state stays at
"not found": each step tries to identify a power unit (`0x100adf0c`), gets no
answer and tries again 5 seconds later. Not confirmed: the exact bytes it
sends while probing. Nothing else in the program depends on the result. A
replacement can leave the port alone; the UART needs no servicing when its
receive interrupt is not enabled.

**Modem port.** `main_app` does not touch `/dev/ttyS1` in normal operation.
`init` runs `avogetty` on it, which waits for a modem and starts `pppd`.
`main_app` only creates the FIFO `/mnt/ram/pppfifo` and blocks reading it
(`0x10009628`); the PPP scripts write to it when a link comes up or goes
down, and the program then starts or stops its listeners on the PPP
interface and runs the two PPP timers. With no modem nothing ever arrives. A
replacement can ignore the port; to silence it completely, remove the
`avogetty` line from `inittab` in its own image.

## Summary table

Ranked by how soon leaving the duty out would hurt.

| # | Duty | How often | If a replacement omits it | Sure? |
|---|---|---|---|---|
| 1 | Feed or disable the watchdog, **only if** `/dev/watchdog` has been opened since boot (always the case when taking over from a running `main_app`) | write at least every 120 s (stock: 30 s) | processor reset within 120 s | high: kernel and program both read. Not tried on hardware |
| 2 | Load the three FPGA images, with the bus slowed during the load | once per power-on | no module links, no video, no SETUP port, no lights: a dead switch | high |
| 3 | Poll the module links | every tick ([bdtp.md](bdtp.md)) | modules drop offline after their own timeout; ports look dead | from the earlier notes |
| 4 | Bring the network up (`bond0` or `eth0`, address) | once, and on change | unreachable over the network | high |
| 5 | Not send upgrade commands to modules | never | (doing it by accident reflashes modules) | high |
| 6 | Program the video matrix and the video path | on selection | no picture | see the video notes |
| 7 | Forward local keyboard and mouse; keep the menu off | continuous, only if the local console is wanted | local console shows video at most, with no input | medium: registers inferred |
| 8 | Port lights (`0x380`, `0x382`) | on change | lights stay dark | high for the registers, colors unknown |
| 9 | Read EID and serial number from `VitalData` | once | the unit shows no identity; nothing fails | high |
| 10 | GPIO 1 high at start | once | Not known. The stock program sets it and never changes it | low: purpose unknown |
| 11 | Power-unit port polling | 5 s | nothing, without a power unit | high |
| 12 | Modem and PPP FIFO | never without a modem | nothing | high |
| 13 | SNMP, DSView hello, discovery, smart card, LDAP, web server | various | those services are absent | high |
| 14 | Fans, temperature, power supply monitoring | does not exist | nothing | high for "not in this program" |
| 15 | Setting the clock, rotating logs | does not exist | nothing | high |

Essential for a replacement that boots and stays up: 2, 3, 4, and 1 when it
applies. Essential not to do: 5, and any write to the `BOOT` partition.
Optional: everything else.

## Still unknown, and why

| Question | Why it is open |
|---|---|
| What GPIO 1 drives | no further use in the program; needs the board |
| Whether the board has an external reset supervisor | cannot be seen in firmware; nothing feeds one |
| Whether GPIO 30 matters for flash writes from Linux | the kernel's flash driver was not read |
| Who applies the forced network speed from the VPD | the monitor's network code was not read for this |
| Which interface is `eth0` | kernel driver order not read |
| The exact length of the tick and of the three private system calls | needs a measurement, or a reading of `avctgpt.o` and the kernel's system call table |
| Whether the upgrade task has a gate after it is scheduled | its state machine is large and was read only at its entry and where it uses the "needs upgrade" flag |
| PS/2 register bit meanings, OSCAR access modes | inferred from use; a capture or a careful reading of `PS2DK.C` and `hal/osc_draw.c` code would settle them |
| The bytes sent while probing for a power unit | `0x100adf0c` was not read past its messages |
| Formats of `ip_parms.dat` and of the settings sections; how secrets are stored | not needed for the inventory; secrets deliberately left alone |

## Reproducing

All from a private copy of the Ghidra project, as the shared brief describes.
Decompiler output is in `notes/decomp/duties/` (not published): the top level
holds `main` and what it calls; `kernel/` the watchdog driver and timer
interrupt; `threads/` thread and timer entries; `oscar/` the range
`0x10057800` to `0x1005ab2c`; `gpio/`, `net/`, `jffs/`, `power/` the
functions that reference those strings or globals.

Two things Ghidra's own cross-references missed, and how they were worked
around: (1) some code, `main` included, was never disassembled, so functions
were created by address before decompiling; (2) many references are formed by
an instruction pair that Ghidra did not resolve, so "who uses this address"
and "who calls this function with which constants" were answered by scanning
the code segment of the ELF file directly for the instruction pairs. The
kernel image was imported as a raw PowerPC binary at 0xC0000000 into a
separate project.
