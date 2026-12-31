# Serial console, telnet and debug switches

What the DSR2020 offers at its serial ports and on the network before any
modification. Firmware 3.7.1.23, static analysis only: the root filesystem
(`etc/inittab`, `etc/rc.sysinit`, `auto_run`, `etc/inetd.conf`, `etc/mgetty`,
`etc/ppp`, `sbin/avogetty`, `webpages/`) and Ghidra decompilation of `main_app`.
Nothing here was tried on a device. Addresses are in `main_app` unless stated.

"Verified" below means: read in the decompiler output or in the file named.
Anything else is marked "Not confirmed:".

## Summary

- The rear SETUP port is **not a Linux tty**. It is channel 0 of a two-channel
  UART inside the UART FPGA ("bvComm"), driven directly by `main_app`.
- `ttyS1` is the **MODEM** port (`avogetty`, then `pppd`). `ttyS0` carries an
  unauthenticated root shell, and by default the kernel console and the
  standard output of `main_app`. Where `ttyS0` comes out on the board cannot be
  told from the firmware.
- Telnet cannot work: the image contains no `inetd` and no `in.telnetd`, and
  nothing starts one.
- The console has hidden words: `testmode`, `scanMAC`, `scanEID`.
- The console also answers a binary **factory test protocol** (STX ... ETX)
  that is handled before the console password is checked.
- No command that selects a target port was found on the serial side.

## Corrections to `notes/README.md`

1. README: "`main_app` opens `ttyS1` ... Guess: `ttyS0` is an internal debug
   header and `ttyS1` the rear setup port." The code says otherwise. `ttyS1`
   is the modem port: `/sbin/avogetty` holds the string for running `pppd` on
   `/dev/ttyS1` and the modem AT strings, and `inittab` respawns it. `main_app`
   opens `/dev/ttyS1` in one place only, a factory loopback test (command 0x23
   below). The setup console uses the FPGA UART, not a tty.
2. README: "`inetd.conf` has telnet enabled, as root. Not known whether the
   running unit blocks it." Nothing blocks it; the daemon does not exist. See
   "Telnet".
3. README register table, row "`0x320...` a second, 2-channel block used by
   `bvComm` (not looked at)": now looked at, see "The bvComm UART".

## Which serial port is which

| Name | What it is | Who uses it | Verified by |
|---|---|---|---|
| bvComm channel 0 | UART in the UART FPGA, registers at FPGA + 0x320 | setup console menu, 9600 baud | console init `0x100395c8` opens channel 0 with rate 0x2580 (9600) |
| bvComm channel 1 | same block, + 0x328 | `spcThread` (`0x100475d0`), 9600 baud: the SPC (power strip) port | thread started from `main` with argument 1 |
| `/dev/ttyS0` | 405EP on-chip UART 0 | `inittab`: `/bin/sh` respawned, no login, runlevels 1 to 3 | `etc/inittab` |
| `/dev/ttyS1` | 405EP on-chip UART 1 | `inittab`: `/sbin/avogetty -d`, runlevels 2 to 5; it waits for a modem CONNECT and runs `pppd` at 57600 with `etc/ppp/options.server` | `etc/inittab`, strings of `avogetty` |

The unit was observed to answer on the rear SETUP port at 9600 8N1 with the
Main Menu. That menu is printed only through bvComm channel 0 (`0x100264d0`
calls the bvComm write `0x100484e4`). So the rear SETUP connector is wired to
the FPGA, at least once the FPGA is loaded.

Not confirmed: where `ttyS0` appears physically. The firmware has no
information on board wiring. Reasoning for the board visit:

- The boot monitor (`part3.bin`) prints a "Press a key now to bring up menu"
  prompt two seconds before booting. It runs before `main_app` loads the FPGAs,
  so it cannot be using the FPGA UART. It must use a CPU UART, most likely
  UART 0.
- The kernel command lines in the boot wrapper have no `console=` argument, so
  a 2.4 kernel with a serial console uses the first one registered, `ttyS0`.
  Not confirmed: I did not find the registration order in the kernel binary.
- `main_app` is started by `init` through `rc.sysinit` and `auto_run`, so its
  standard output is `/dev/console`. Everything it prints with `puts`/`printf`
  and the whole "SYS LOGGER" stream (below) goes there.

A cheap test that needs no opening of the case: watch the SETUP port while
powering the unit on. If the boot monitor text or kernel messages appear there
(try 9600 first, then other rates), then UART 0 shares that connector until the
FPGA takes over, and the boot monitor menu is reachable from outside. If the
port stays silent until "Console Ready", UART 0 is on an internal header or
test pads.

### The bvComm UART

Base pointer = UART FPGA mapping + 0x320 (`0x100488a8`, "bvCommInit").

| FPGA offset | What |
|---|---|
| 0x320 + ch*8 + 0 | data, 16-bit register, low byte used |
| 0x320 + ch*8 + 2 | status; bit 5 set = transmitter busy (write loop at `0x100484e4` waits on it) |
| 0x334 | bit rate, two bits per channel (channel 0 in bits 1..0, channel 1 in bits 3..2) |

Bit-rate codes written by `0x100482a8` ("bvCommOpen"): 0 = 38400, 1 = 19200,
2 = 9600, 3 = 4800. Any other requested rate falls back to 9600.

Receiving is done by a thread (`0x100489ac`, not read in detail) that fills a
512-byte ring per channel and wakes readers through a pipe; the read routine is
`0x10048638`. A per-channel flag makes the writer send CR before each LF
(`0x10048878`).

## The setup console

Thread entry `0x10025fb4`, started from `0x10024148`. Sequence:

1. Open bvComm channel 0 at 9600.
2. Print "Verifying subsystem flash versions...", sleep 10 seconds.
3. MAC check (`0x10026658`): if the stored MAC is all zero or one of two other
   placeholder values, loop printing "Found invalid ethernet address" and read
   a line; the word `testmode` opens the Test Mode Menu from here.
4. Read the console security record (`0x1003aa40`, 0xa0 bytes, valid when its
   first 16-bit word is 0x3379).
5. Print "... Console Ready", wait for any key, run the Main Menu
   (`0x10027714`). When the menu exits, go back to "Console Ready".

Input helpers: line read `0x10039420` (CR ends the line, backspace handled,
other control characters ignored, echo can be switched off), single key
`0x10039644`, number read `0x10026590`. All output goes through `0x100264d0`,
which prints only when the console mode variable (`0x101cade4`) is 1.

### Login

If the "console password" byte in the security record is set (`0x101cb0ca`),
the Main Menu first asks for a user name and password and checks them with the
ordinary user database (`0x1004948c`). The user must have access level 2
(appliance administrator). On the observed unit this is off: no password.

### Main Menu (`0x10027714`)

| Key | Item | Function |
|---|---|---|
| 1 | Network Configuration | `0x100282e8` |
| 2 | Security Configuration | `0x10029d5c` |
| 3 | Firmware Management | `0x1002a720` |
| 4 | Enable Debug Messages | inline, see "Debug output" |
| 5 | Restore Factory Defaults | asks YES/NO, calls `0x10026418`, then reboots |
| 6 | Reset Appliance | asks YES/NO, reboots through `0x1003937c` |
| 0 | Exit | back to "Console Ready" |
| `testmode` | hidden | Test Mode Menu, `0x10025c5c` |

The number reader `0x10026590` maps three words to pseudo-selections before it
tries to parse a number: `testmode` = 254, `scanMAC` = 253, `scanEID` = 252.
The comparison is exact and case-sensitive. Only 254 is acted on in the Main
Menu; 253 and 252 are acted on in the Test Mode Menu.

Network Configuration: 1 Network Speed (sub-menu `0x1002ac98`: auto, 10/100
half/full, 1000 full), 2 IP Configuration (sub-menu `0x1002afa0`: none, IPv4
static, IPv4 DHCP, IPv6 static, IPv6 DHCP), 3 IP Address, 4 Netmask or prefix
length, 5 Default Gateway, 6 ICMP Ping Response on/off, 7 Send ICMP Request,
8 to 10 DNS addresses, 0 Exit/Apply (asks to save; a change reboots).

Security Configuration: shows the four authentication servers and whether a
DSView 3 server manages the unit; 1 Console Password on/off, 2 Unbind from
DSView 3 Server, 3 OBWI SSLv2 support on/off, 0 Exit.

Firmware Management: one item, "Flash Download (IPv4 Only)". See below.

### Test Mode Menu (`0x10025c5c`), hidden

Reached by typing `testmode` at the Main Menu prompt (or at the invalid-MAC
prompt). No extra password.

| Key | Item | What it does |
|---|---|---|
| 1 | Configure debug messages | Additional Debug Messages Menu, `0x10026f94` |
| 2 | Display free/used system memory | prints the first three lines of `/proc/meminfo` |
| 3 | Set default video path | sub-menu `0x10027580`, choices 1 to 4, stores 0 to 3 in a RAM variable (`0x101c4f70`) through `0x10045134`. Not confirmed: what reads it; not persistent |
| 4 | Use LEDs for normal operations | clears a RAM flag (`0x101c5064`) |
| 5 | Use LEDs for AHI test status | sets the same flag |
| 6 | LDAP Auth Module Debug Level | 1 off, 2 production, 3 development |
| 0 | Exit | |
| `scanMAC` | hidden | `0x100267dc`: shows the MAC, reads 12 hex digits (meant for a barcode scanner), asks YES/NO, writes it to flash |
| `scanEID` | hidden | `0x10026ab8`: the same for the 8-byte EID, format `XXXXXX-XXXXXX-XXXX`, stored in `/mnt/jffs/VitalData/eidCurrent` |

`scanMAC` and `scanEID` are manufacturing steps. Do not use them: the MAC write
erases and rewrites a flash sector (see command 0x16 below).

### Factory test protocol on the same port

Verified in `0x10039420` and `0x10039644`: whenever the console reads a
character and gets 0x02 (STX), it calls the packet reader `0x100397e4` instead.
This happens at every prompt, including "Press any key" and the login prompt,
so **the console password does not protect it**.

Frame, host to unit: `02 <cmd> [arguments] 03`. Bytes are collected with a
500 ms gap timeout, 100 bytes at most. Where the closing 03 must be:

- cmd 0x16: 6 argument bytes; cmd 0x18: 34 argument bytes; cmd 0x1B: 16
  argument bytes; any other cmd below 0x1E: no arguments.
- cmd 0x1E and above (except 0xFF): `02 <cmd> <n> <n bytes> 03`.

Reply (`0x1003998c`): `02 <cmd> <payload> 03`.

| Cmd | Meaning | Changes state? |
|---|---|---|
| 0x00 | 8 status characters '0'/'1' from a table, then 8 '0'. Not confirmed: what the table holds | no |
| 0x01 | read MAC (6 bytes) | no |
| 0x16 | write MAC: erases 0x20000 bytes at offset 0x60000 of a flash device and rewrites 16 bytes at 0x7fff0 (`0x1003ace8`) | **yes, flash** |
| 0x17 | reboot | yes |
| 0x18 | TFTP firmware download and burn, **no confirmation**: 4-byte IPv4 address then file name (`0x1003a2d8`); reply is a result digit | **yes, flash** |
| 0x19 | firmware version, 4 bytes | no |
| 0x1A | get a 16-character challenge | no |
| 0x1B | send the 16-character response; if right, restore factory defaults. Reply '1' done, '2' wrong response, '3' restore failed | **yes** |
| 0x1D | replies 7. Not confirmed: meaning (a protocol or fixture version?) | no |
| 0x1E / 0x1F | read / write EID (8 bytes) | write: yes |
| 0x20 | set network parameters (address, mask, gateway, two flag bytes) | yes |
| 0x21 | four status bytes compared against stored values (subsystem versions; not traced further) | no |
| 0x22 | loopback test of bvComm channel 1 at 38400: sends the argument bytes and expects them back | disturbs the SPC port |
| 0x23 | runs `init 1` (this stops `avogetty`, which is not in runlevel 1), opens `/dev/ttyS1` at 38400 and does the same loopback test | **yes: modem port is dead until reboot** |
| 0x24 / 0x25 | read / write `/mnt/jffs/VitalData/PartNumber` | write: yes |
| 0x26 / 0x27 | read / write `/mnt/jffs/VitalData/SerialNumber` | write: yes |
| 0x30 | appliance status: '1' ready, '2' power supply 1 failed, '3' power supply 2 failed, '0' other | no |

The challenge and response of 0x1A/0x1B (`0x10044200`, `0x100442e4`,
`0x1004416c`): an 8-byte state is stepped by "add an 8-byte constant, then
permute the bytes through a table" (constants at `0x10148160` and `0x10148168`),
and printed as 16 characters through a 16-entry alphabet at `0x10148178`. The
challenge is the state after one step; the expected response is the state after
a further number of steps taken from one byte of the state itself. So the
response is a pure function of the challenge and of constants in the binary.
There is no per-unit secret. This is a vendor recovery path for a unit whose
console password is lost. It is not needed on the observed unit (no console
password, and Main Menu item 5 does the same thing).

None of these commands gives a shell, reads memory or selects a target port.

## Debug output

### The print function

`0x10026138` is the firmware's debug print (the strings call it `avoPrintf`).
First argument: a 32-bit word. Bits 31..2 are category flags, bits 1..0 are a
level from 0 to 3 (call sites use 1 for errors and 3 for chatter).

    if ((arg & ~3) & mask) != (arg & ~3): drop     # every category bit asked for must be on
    queue the text for the SYS logger               # always
    if (arg & 3) <= console_level: queue it for the USR logger

A call with no category bits (plain 1, 2 or 3, which is most of the 995 call
sites) always passes the mask test.

- SYS logger thread `0x10027e3c`: writes every queued line to standard output,
  that is `/dev/console`. This runs all the time. It is the reason a `ttyS0`
  tap would be so useful: it shows the full log with no menu involved.
- USR logger thread `0x10027ef0`: writes to the SETUP port, only while the
  console mode variable is 2.

Both queues hold 511 lines; lines are dropped when a queue is full.

### Category flags (table at `0x10146f10`, 27 entries)

| Flag | Mask | Flag | Mask |
|---|---|---|---|
| FAILURE | 0x80000000 | RIP_STATUS | 0x00010000 |
| WARNING | 0x40000000 | SPC | 0x00008000 |
| INFO | 0x20000000 | KEYBOARD | 0x00004000 |
| ADHOC | 0x10000000 | VIDEO | 0x00002000 |
| BDTP | 0x08000000 | MOUSE | 0x00001000 |
| AIDP | 0x04000000 | LOCAL | 0x00000800 |
| ASMP | 0x02000000 | REMOTE | 0x00000400 |
| AVSP | 0x01000000 | CHANSELECT | 0x00000200 |
| ADSAP | 0x00800000 | LOGIN | 0x00000100 |
| PPP | 0x00400000 | STATUS_POLL | 0x00000080 |
| SSL | 0x00200000 | MIB | 0x00000040 |
| VIDFPGA | 0x00100000 | MAINBOARD | 0x00000010 |
| VIDMGR | 0x00080000 | | |
| ADC | 0x00040000 | | |
| RIP_NAMES | 0x00020000 | | |

Each name carries the prefix `AVODBG_` in the binary.

### How the mask is set

1. **At start**: the first call of the print function loads the mask from
   `/mnt/jffs/avoPrintf` (`0x10027fe0`). The file is text: flag names separated
   by white space, with or without the `AVODBG_` prefix, any letter case. If
   the file exists, a warning line and the accepted names are printed to
   standard output. No file: mask 0. This is the only persistent switch, and
   creating the file needs a shell.
2. **Main Menu item 4, "Enable Debug Messages"** (inline in `0x10027714`):
   sets the mask to 0xEFFFFFFC (every category except ADHOC), console mode 2,
   console level 3, and waits for one key. On that key it sets the mask to 0,
   mode 1, level 0. So: everything is streamed to the SETUP port until a key is
   pressed; it is **not persistent**; and leaving it also clears a mask that
   came from the file, until the next reboot.
3. **Test Mode Menu, item 1** (`0x10026f94`): shows the current mask; 1 add
   names, 2 remove names, 3 add all (0xFFFFFFFC), 4 remove all, 5 "Enable
   Debug" (mode 2, level 3 until a key is pressed; the mask is left as chosen),
   0 exit. The mask stays in RAM after leaving the menu, so the chosen
   categories keep going to standard output. Not persistent across a reboot.
   A defect to know about: in "Remove selections" a name typed **with** the
   `AVODBG_` prefix is added instead of removed; type the short name.

While mode is 2 the menus print nothing, by design.

For this project the useful selections are `BDTP`, `RIP_STATUS`, `RIP_NAMES`,
`CHANSELECT`, `KEYBOARD`, `MOUSE`, `LOCAL`, `MAINBOARD`: choose them in the
Test Mode Menu, press 5, then switch ports from the local OSD or a viewer and
read what the firmware says about each step. Item 4 of the Main Menu gives the
same and more, with no selection.

### Other files that switch behaviour

All are looked up under `/mnt/jffs` and need a shell (or a modified image) to
create. Only the first three were read in detail.

| File | Effect | Where |
|---|---|---|
| `no_watchdog` | the watchdog thread does not open `/dev/watchdog`. Also the case when the kernel command line contains `/dev/nfs` | `0x10024348`, `0x1002edec` |
| `avoPrintf` | debug mask, above | `0x10027fe0` |
| `enable.log` | network set-up messages are appended to `/mnt/ram/ipconfig.log`; `kvm.cgi` uses the same file to enable `/mnt/ram/cgi.log` | `0x1002e2b0` |
| `enable_aidp.log` | discovery protocol log in `/mnt/ram/aidp.log` | `0x100e2df8` |
| `enable_webs.log`, `enable_cons.log` | web server logging (strings of `webs`) | not read |
| `fpgahush.txt`, `dma.txt`, `makelock.txt`, `adcdbg.txt`, `logmode.txt`, `filter.txt`, `adcregs%02d.txt` | video and ADC debugging; all but the last are deleted by a factory reset (`0x100e258c`) | `0x1002ce88`, `0x100dfecc`, `0x100e0f80`, `0x100e1c88` not read in detail |
| `strings.mls` | replaces the built-in language file if the one in the working directory is missing | `0x10024148` |

## Telnet

Verified in the unpacked root filesystem:

- There is no `inetd` binary anywhere (`sbin`, `usr/sbin`, `bin`, `usr/bin`).
- There is no `in.telnetd`. `/usr/sbin/tcpd` exists, but it is only the wrapper.
- `/usr/lib/libwrap.so` and several other libraries are zero-length files.
- There is no `/bin/login` and no `/bin/bash` (root's shell in `etc/passwd`).
- `rc.sysinit` and `auto_run` start nothing but the drivers, `pcscd` and
  `main_app`. `inittab` starts only the shell on `ttyS0` and `avogetty`.
- `main_app` has no string `inetd`, `telnet`, `iptables` or `ipchains`, and its
  `main` (`0x100244b4`, which Ghidra had not marked as a function) starts no
  such process.

So `inetd.conf` is a leftover from the MontaVista template. Port 23 is closed
because nothing listens, not because of a filter. The same holds for port 22:
there is no SSH server in the image.

## Listening TCP ports

Listener helper: `0x10024bb0` (takes a name, a port, an optional address;
binds IPv6 any-address by default).

| Port | Name in code | Thread | What |
|---|---|---|---|
| 80, 443 | | `webs` (GoAhead), started by `0x1003388c` with a shell command that changes to `webpages/LINUX` | web interface; `/cgi-bin/kvm.cgi` builds every page. `kvm.cgi` is itself a client of `main_app`: it has an ASMP login routine and connects to 127.0.0.1 |
| 2068 | `KM` | `0x10004340` | viewer session (keyboard, mouse, control: the AVSP protocol), wrapped in TLS on accept |
| 8192 | `VIDEO` | `0x100041d8` | viewer video connection; handler `0x100047b0` (not read) |
| 3211 | `ASMP` | `0x100c042c`, started through `0x1009d4a0` | Avocent management protocol: a thin wrapper around SNMP-style get and set, described in [management-protocol.md](management-protocol.md). (An earlier version of this row said the accept loop tests whether the peer is the unit itself. It does not: that test is in the login handler.) |
| 3871 | `ADSAP2` | `0x1000452c` | DSView authentication and certificate exchange, TLS |

`main` (`0x100244b4`) starts the 2068, 8192 and 3871 listeners only after two
wait loops have finished (Not confirmed: what they wait for; network set-up
and the keyboard/video subsystem are the likely conditions). Not examined: UDP
(the AIDP discovery protocol, SNMP).

Over the modem, `pppd` gives the caller the address pair 198.22.41.150/151 and
`main_app` learns of the link through the FIFO `/mnt/ram/pppfifo`
(`0x10009628`); the same services are then offered over PPP. No shell there.

## Selecting a port by command

- Serial console: **no**. Neither the menus nor the factory protocol select a
  target. Verified for every menu function and every protocol command listed
  above. "Set default video path" is the nearest thing and is not a port
  selection (Not confirmed: its real effect).
- Network: a viewer selects its target inside the session on port 2068 (the
  firmware logs "rcmChanSelectSend" and "Kvm_AvspSelect" under `CHANSELECT`).
  That is the supported way to switch without the on-screen menu, and it is the
  subject of the AVSP work, not of this note.
- Not confirmed: whether ASMP on port 3211 has a set operation that connects
  or switches a port. `kvm.cgi` has MIB names for sessions and a "Disconnect"
  action, which suggests session control at least. Not traced.

## Firmware Management menu (outline)

`0x1002a720`. One action, "Flash Download (IPv4 Only)": it refuses unless IPv4
is configured, asks for a TFTP server address and a file name, asks YES/NO, and
calls the common loader `0x10035898` in the foreground with a console callback
(`0x1002b294`) that prints progress and asks "Program this version now?".

The loader (`0x10035a08`, "flashLoadProcess"):

1. Runs the `tftp` client as a child process (`0x10035640`) in octet mode and
   fetches the file to `/mnt/ram/tftpDownload.bin`. (The web upgrade path
   enters the same function with a file already uploaded to `/mnt/ram`.)
2. Reads the first 0xA0 bytes and checks them (`0x100361e0`): byte 0x38 must be
   'A', byte 0x3A must be 1, the word at 0x40 must be 0xBEEF1111. If the header
   version at 0x44 is 2 or more, a list of records at file offset [0x98],
   length [0x9C], is walked. Each record is: 16-bit type, 16-bit length, value.
   Type 1 is an OEM code and one of them must be 0xFA or 0; type 2 is a product
   type and one of them must be 10 or 13; type 3 selects the checksum type
   (0, 1 or 2).
3. Shows current and downloaded version. The console only warns when they are
   equal. A version compare exists (`0x10036ee0`) but the console path does not
   use it to refuse a downgrade.
4. Burns (`0x10036494` calling `0x100365ec` and `0x10036964`): erase, write,
   optional boot monitor update. The two analyses that read these functions
   ([boot-and-recovery.md](boot-and-recovery.md), [checksums.md](checksums.md))
   found that the kernel and root filesystem checksums are **not** checked
   before flashing; only the boot monitor part's is, and only when it is about
   to be written. The checksums are verified by the boot monitor at the next
   start.

There is no signature or keyed hash anywhere: the gate on this path is the
header fields. A file with a wrong checksum is written to flash and then
refused at boot, which is why the boot monitor's console matters before any
modified image is tried.

Two details checked because they looked like injection points, both negative:

- The file name is written to the `tftp` client's standard input in a `get`
  line. The console line reader drops control characters, so a second command
  line cannot be smuggled in, and the client has no shell escape anyway.
- "Send ICMP Request" builds a `ping` shell command (`0x10050774`), but from an
  address that was parsed to binary and printed again, not from the typed text.

## Routes to a root shell, ranked

Analysis only; none was tried.

| # | Route | Chance it works | Risk | Notes |
|---|---|---|---|---|
| 1 | Find the 405EP UART 0 pins (`ttyS0`) and attach a 3.3 V serial adapter | High if the pins are reachable: the shell is already running there with no login | Very low: passive connection, nothing written. Needs the case open | Also gives the boot monitor prompt, kernel log and the complete `main_app` log. Rate unknown; the boot monitor analyst may know it. First do the no-tools test: watch the SETUP port at power-on |
| 2 | From the boot monitor menu, "Boot from network" with our own kernel and root filesystem | Medium: needs route 1's port (or the SETUP port, if the power-on test shows boot text there) and a BOOTP/TFTP server | Low if only the boot item is used; it runs from RAM. The same menu has erase items | Belongs to the boot monitor analysis |
| 3 | Build a modified firmware file (for example with a second shell or a telnet daemon added to the root filesystem) and load it by Firmware Management | High once the checksums are reproduced: no signature seen | **High**: a bad image can leave the unit unbootable, and recovery needs the boot monitor console, that is route 1 | Do not attempt before route 1 is working as a safety net |
| 4 | Telnet as shipped | None | none | no daemon in the image |
| 5 | Modem port | None for a shell | none | only `pppd`; it gives network access to the same services |
| 6 | Factory protocol on the SETUP port | None for a shell | High for commands 0x16, 0x18, 0x1B, 0x20, 0x23 | read-only commands (0x01, 0x19, 0x1E, 0x24, 0x26, 0x30) are harmless but tell little |
| 7 | Command injection through a menu field | None found | - | two candidates checked, see above. The DHCP and route commands that `main_app` builds were not audited |

What is useful without any shell: Main Menu item 4, or `testmode` then item 1,
on the SETUP port. Both are read-only with respect to flash and settings.

## Still unknown

- Where `ttyS0` comes out, and its bit rate. Needs the board, or the power-on
  test above.
- Whether the kernel console really is `ttyS0` (inferred from the missing
  `console=` argument).
- What "default video path" and the "AHI test status" LED mode do.
- The meaning of the status table in factory command 0x00 and of the reply to
  0x1D and 0x21.
- ASMP: message format, whether port 3211 needs a login from the network, and
  whether it can connect a session.
- UDP services.
