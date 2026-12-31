# ASMP: the switch's management protocol (TCP 3211)

How to read and change the switch's settings by speaking its own management
protocol, which the firmware calls ASMP. Read from firmware 3.7.1.23 by static
analysis of both ends: the server in `main_app` and the client in
`webpages/web/cgi-bin/kvm.cgi` (the program that builds every page of the
vendor's web interface). **Nothing here has been tried on a switch.** Where the
two programs agree, the item is marked "both sides"; where only one was read,
it says which.

Addresses starting `0x100b`, `0x100c`, `0x100d`, `0x1000`, `0x1001` (with a
note "main_app") are in `main_app`; addresses marked "kvm.cgi" are in that
file. Both load at `0x10000000`, so the marking matters.

## Tried on a real unit

2026-12-30, a DSR2020 running application 03.07.01.18, with `tools/asmp.py`
(which can only read). Everything it used behaved as written below:

- the framing, and the protocol version query, answered before login: `3.0`
- an anonymous login over plain TCP from the network, with both records empty
- get and get-next, the identity objects, the versions table (four rows:
  Application, Boot, OSCAR FPGA, Video FPGA) and the module table, whose
  columns for port, EID, type, status, versions and upgrade status matched the
  web interface's list, including a module the switch had just reflashed
  (upgrade status 3, succeeded)
- the security mode object: this unit is in mode 1, "trust all"

Later the same day, with a small TLS 1.0 client written for the purpose
(`tools/tls_rc4.py`; current TLS libraries no longer have RC4 at all):

- the session set-up message is answered in clear with status 0, and a TLS
  handshake with `RC4-MD5` then succeeds; the switch asks for a client
  certificate and accepts an empty list
- **the "trust all" reading is right.** On this unit, a client on the network
  that switches to TLS and logs in with an empty name and password can read
  what the anonymous login is refused: the inactivity timeout (15), the login
  timeout (30), the address, gateway and DHCP setting. No account, no
  password and no certificate were involved.
- **and it can write.** From that same login, setting `D.1.7.0` to 2 was
  answered with status 0 and the switch rebooted: its ports stopped answering
  13 seconds later and all were back 61 seconds after the request (the web
  server first, at 52 seconds). The modules came back online by themselves.

So on a unit in its default security mode, anyone who can reach TCP 3211 is
an administrator. Keep that port away from any network you do not trust.

Also seen: the target table (anonymous), whose names are the ones the
modules carry with them; the aggregate session status `D.3.4.0` is 1 with no
session and 2 with one; and the same reads made from a browser, by the page's
own code, through the bridge (a full read of the switch takes about a quarter
of a second).

Not tried: a login with a name, any other set, file transfer, the keep-alive,
and a unit in "secure" mode.

## Summary

- ASMP is a thin envelope around **SNMP version 1**. A get, get-next or set
  message carries object identifiers and values; `main_app` rebuilds a real
  SNMP packet from it and hands it to its built-in SNMP agent. The object
  catalogue is therefore a MIB, and its names are stored in `main_app`.
- A connection starts as plain TCP. One message asks to switch it to TLS.
- **From the network, plain TCP only ever gives a read-only "anonymous" login.**
  A name and password are refused on plain TCP unless the peer is the switch
  itself. To log in as a local user from the network the client must first
  switch the connection to TLS.
- **From the switch itself (127.0.0.1), an empty name and password give full
  administrator rights with no check at all.** That is how `kvm.cgi` works.
  It matters for stage 2 of the design: see "Consequences for the design".
- Reboot is one set: object `1.3.6.1.4.1.10418.7.2.1.7.0`, INTEGER 2.

## 1. Transport and session set-up

Listener: `0x100c042c` (main_app), on TCP 3211, one thread per connection
(`0x100c0670`). The switch sends nothing until spoken to (matches what was
seen on the real unit).

Every connection starts in plain TCP. Message type `0x30` ("session set-up",
handler `0x100bd6e4`) chooses how it continues. It is accepted only before
login and carries one record, tag 1, a 16-bit number:

| Value | Meaning |
|---|---|
| 1 | switch to TLS: the switch answers status 0 **in clear**, then waits up to 30 seconds for a TLS handshake on the same connection |
| 2 | stay on plain TCP (the switch answers status 0 and nothing changes) |

Sending type `0x30` is optional. `kvm.cgi` never sends it: it logs in on the
plain connection directly.

TLS details, from `0x1000891c` and `0x100085c4` (main_app) and the libraries in
the root filesystem:

- The library is OpenSSL 0.9.8 (July 2005), `SSLv23` server method: SSL 3.0 and
  TLS 1.0 at most. (Not confirmed: whether SSL 2.0 is turned off. One option
  word, value 4, is set and I did not identify it.)
- The cipher list is forced to two suites: `RC4-MD5` (RSA key exchange) and
  `ADH-RC4-MD5` (anonymous Diffie-Hellman with a 512-bit prime, no certificate
  at all). Nothing else is offered. A modern TLS library needs its security
  level lowered to talk to this, as for port 2068.
- A client certificate is requested but not required (verify mode is "peer"
  without "fail if no certificate").
- What the handshake did decides what the login may do (still in
  `0x100bd6e4`):

  | Handshake | Result |
  |---|---|
  | suite name contains `ADH-` | nothing granted; log in with name and password |
  | other suite, client certificate accepted | marked "certificate authenticated", level appliance administrator |
  | other suite, no client certificate, security mode is "trust all" | **also** marked "certificate authenticated", level appliance administrator |
  | other suite, no client certificate, security mode is "secure" | nothing granted; log in with name and password |

  "Security mode" is object `D.1.35.0` (1 = trust all, 2 = secure; getter
  `0x10015924`). The built-in default is 1 (`0x1001a104` sets it). "Secure" is
  what a unit becomes once the vendor's central server (DSView) has adopted
  it. A connection marked "certificate authenticated" then logs in with an
  **empty** name and password and is given administrator rights.

  Read plainly: on a unit in trust-all mode, any host that can reach port
  3211, asks for TLS, uses `RC4-MD5` and sends an empty login is an appliance
  administrator. Not confirmed on hardware; it is the first thing worth
  checking, and worth knowing about for the network the switch sits on.

For a connection that did not arrive over the dial-up link (see the
correction below), the log line says a name and password are allowed "for
test purposes", and a separate TLS context is used (`0x101c5364` instead of
`0x101c5368`). The code path is the same otherwise.

**Correction to console-and-debug.md.** That note says the accept loop
"notes whether the peer is the unit's own address". It does not. It compares
the *local* address of the accepted connection (`getsockname`, `0x10025ac0`)
with the fixed address 198.22.41.150 (`0x1002f858`), and the functions called
under that flag are the modem link's timers (`0x10009a60`, `0x10009b0c`,
`0x10009a0c`). So the flag means "this connection arrived over the dial-up
(PPP) link". The test for "the peer is the switch itself" exists, but in the
login handler: see section 3.

### Lifetime of a connection

- Each connection is entered in a table of eight "managers" by peer address
  and port (`0x100a055c`), with a deadline of 300 seconds (+5).
- Message type `0x26` (keep-alive, handler `0x100beb40`) moves the deadline to
  now + N + 5 seconds, N from record tag 2 (16 bits). Nothing else moves it:
  ordinary traffic does not count. `kvm.cgi` sends N = 600 (`0x10021670`,
  kvm.cgi).
- When the deadline passes, the switch sends one unsolicited message (type
  `0xFF`, sequence 0, record 1 = status 1, record 2 = a text) and closes
  (`0x100be9f8`, `0x100a309c`, `0x100a2f20`). The same message is used when
  the unit is about to reboot.
- A message whose bytes arrive too slowly (30 seconds after the first part)
  closes the connection. A bad header closes it without an answer.
- More than eight open connections: login is refused with status `0x0104`.

## 2. Framing

Confirmed from both sides: the server's reader `0x100c0670`, parser
`0x100bd020` and reply builder `0x100bd260`; the client's builder `0x100204e8`
and reader `0x10020758` (kvm.cgi). All numbers are big-endian.

    offset  size  field
    0       1     0x01
    1       4     "ASMP"  (41 53 4D 50)
    5       2     sequence number: chosen by the client, echoed in the reply
    7       1     message type; the reply has the same type with bit 7 set
    8       4     N = length of the records plus 1
    12      N-1   records
    12+N-1  1     0xFF   (end of records; counted in N)
    12+N    1     0x0D   (end of message; not counted in N)

So a message is N + 13 bytes long. The server refuses N above `0x4000`. The
server also accepts the signature "AIDP" in place of "ASMP" (the name of the
vendor's discovery protocol); what that is for was not examined.

A **record** ("drec" in the client's messages) is:

    tag (1 byte)   length L (2 bytes)   value (L bytes)

What a tag means depends on the message type. The first record of every reply
is tag 1, length 2: the **status**, 0 for success.

`kvm.cgi` reads a whole reply with a single `recv` of up to 10240 bytes and
checks: first byte, signature, sequence, total length, the `FF` and the `0D`.
The server reads 12 bytes, then N + 1 more, and does not care how they are
split across packets.

### Message types

| Type | Name (mine) | Request records | Reply records after the status | Handler (main_app) |
|---|---|---|---|---|
| `0x01` | login | 1 = name, 2 = password, 3 and 4 optional (section 3) | none | `0x100bdfd8` |
| `0x02` | logout | none | none; the switch then closes | `0x100be768` |
| `0x10` | get | one tag-1 record per object | tag 2 = error index, then one tag-3 record per object | `0x100be834` |
| `0x11` | get-next | same | same | same |
| `0x12` | set | one tag-1 record per object, with a value | same | same |
| `0x20` | open a file for writing | 1 = name, 2 = size (32 bits), 3 = kind (16 bits, 1 or 2) | none | `0x100d0bc0` |
| `0x21` | write a block | 1 = block number (16 bits, from 1), 2 = data | tag 2 = block number | same |
| `0x22` | close after writing | none | none | same |
| `0x23` | open a file for reading | 1 = name | tag 2 = size (32 bits) | same |
| `0x24` | read a block | 1 = block number (16 bits, from 1) | tag 2 = block number, tag 3 = up to 4096 bytes | same |
| `0x25` | close after reading | none | none | same |
| `0x26` | keep-alive | 1 = ignored (client sends 0), 2 = seconds (16 bits) | none | `0x100beb40` |
| `0x30` | session set-up | 1 = 1 (TLS) or 2 (TCP) | none | `0x100bd6e4` |
| `0x31` | protocol version | none | tag 2 = the three characters `3.0` | `0x100bec34` |
| `0xFF` | (from the switch only) termination notice | | record 1 = status 1, record 2 = text | `0x100be9f8` |

Dispatcher: `0x100bce84`. Any other type is answered with status `0x0100`.
Types `0x01`, `0x02`, `0x10`, `0x11`, `0x26` are confirmed from both sides (the
client sends them); `0x12` likewise. `0x20` to `0x25`, `0x30` and `0x31` are
from the server only: `kvm.cgi` does not use them.

There are no traps or notifications on this connection other than the `0xFF`
notice. SNMP traps go out by UDP to the configured trap hosts; a successful
or a failed ASMP login raises one (`0x100d2b78`, `0x100d28fc`).

### Objects and values (types 0x10 to 0x12)

Home-grown, not BER. In a request, each tag-1 record holds one object:

    06            marks an object identifier
    LL LL         4 x number of sub-identifiers
    xx xx xx xx   one 32-bit number per sub-identifier, all of them,
                  starting 1, 3, 6, 1, ...
    type          value type; 05 (null) in a get or get-next
    LL LL         value length; 0 in a get or get-next
    value

In a reply, each tag-3 record has the same layout, with the value filled in.
Both sides: client builders `0x100200a8` (get) and `0x100202b0` (set), client
checkers `0x10020d60` and `0x10020f08`; server parser `0x100bf6e4`, server
reply builder `0x100bfe84` with `0x100c002c`.

Value types as they appear on the wire:

| Type byte | Meaning | Encoding |
|---|---|---|
| `0x02` | INTEGER | always 4 bytes |
| `0x04` | OCTET STRING (text) | the bytes, no terminator |
| `0x05` | null | length 0; requests only |
| `0x06` | object identifier | 32-bit number per sub-identifier, as above |
| `0x40` | IpAddress | 4 bytes |
| `0x41`, `0x42`, `0x43` | Counter, Gauge, TimeTicks | 4 bytes |

One request may carry several objects; `kvm.cgi` reads ten columns of a row
in one get (`0x10017e7c`, kvm.cgi). The reply to a get, get-next or set has,
after the status, a tag-2 record of length 2: the **error index**, the
1-based position of the object that failed, 0 if none. When the status is
not 0 the tag-3 records are the request's objects handed back unchanged.

An optional tag-2 record in a get, get-next or set request is a user name
that replaces the logged-in name in what the switch records about the request
(`0x100bf29c`). `kvm.cgi` does not send it.

Inside `main_app` the request becomes an SNMP v1 packet (`0x100bf870`,
`0x100bf9d4`): PDU types `0xA0`, `0xA1`, `0xA3`, the sequence number as the
request id, and a 4-byte community made of the signature's letters minus
`0x40`. None of that is visible to the client.

### Walking a table

Tables are SNMP tables: the object for column C of row R of a table whose
entry is E is `E.C.R`. Get-next moves down a column and then to the top of
the next column, and after the last column to whatever object follows the
table. Rows are numbered from 1 and need not be contiguous. Two ways to walk,
both used by `kvm.cgi`:

- **Module, target and similar tables** (`0x10017e7c`, `0x1001b5d4`, kvm.cgi):
  get-next starting from `E.1` gives `E.1.R` for the first row R. Then one get
  with all the columns of row R. Then get-next from `E.1.R`, and so on, until
  the object that comes back is no longer under `E.1`.
- **Session table** (`0x100186c4`, kvm.cgi): get-next over and over, feeding
  each returned object back in, until the object that comes back is no longer
  under E or the status is not 0. Column and row are read from sub-identifiers
  13 and 14 of the returned object (counting from 1).

Server side, for example the module table: `0x100c0f28` (get-next),
`0x100c1310` (first), `0x100c0d1c` (get).

### Status codes

In the status record. `kvm.cgi` has the names in a table at `0x1003c1c4`
(kvm.cgi); the numeric values above `0x00FF` are from the server.

| Status | Meaning | Where it comes from |
|---|---|---|
| 0 | no error | |
| 1 | packet too big | SNMP |
| 2 | no such name (also: end of the catalogue on a get-next) | SNMP |
| 3 | bad value (wrong type or out of range on a set) | SNMP |
| 4 | read only | SNMP |
| 5 | general error | SNMP |
| 6 | no access: the object is hidden from this login's level | SNMP agent, `0x100d8e78`, `0x100d8be4` |
| `0x0100` | invalid request (malformed message, unknown type, unexpected record) | `0x100bd020` and the handlers |
| `0x0101` | out of memory (Not confirmed: name taken from the client's list by position) | |
| `0x0102` | appliance error (same caveat); also a file that cannot be opened or written | `0x100d0bc0` |
| `0x0103` | login refused: wrong name or password | `0x100bdfd8`, `0x100bdbb4` |
| `0x0104` | too many connections | `0x100bdfd8` |
| `0x0105` | not logged in: answer to a logout without login. A file request without login prepares this status too, but its reply is suppressed like a get's | `0x100be768`, `0x100d0bc0` |
| `0x0106` to `0x010A` | file transfer out of order: already open (write), not open (write), already open (read), not open (read), close with nothing open | `0x100d0bc0` |
| `0x010D`, `0x010E`, `0x010F` | login refused by the LDAP path, three kinds | `0x100bdfd8` |

**A get, get-next or set sent before login gets no answer at all** (the
handler suppresses the reply). The client just times out.

## 3. Login

Handler `0x100bdfd8` (main_app). Request records:

| Tag | Content |
|---|---|
| 1 | user name, text, may be empty |
| 2 | password, text, in clear, may be empty |
| 3 | optional: a number in text that names a file `/mnt/ram/<number>.user`; after a successful login the switch appends the method ("Local" or "LDAP") and the access level to that file (`0x100bda68`). This is how `kvm.cgi` learns the level of the user who logged in to the web interface |
| 4 | optional: "authorize only" (see the loopback table) |

Any other tag: status `0x0100`. There is no challenge and no hashing; the
password is protected only by TLS, when TLS is used. Client side:
`0x100218e0` (name, password, tags 3 and 4) and `0x100213e0` (empty name and
password) in kvm.cgi.

**Always send both tag 1 and tag 2, even when empty.** The handler reads the
first byte of each without checking that the record was present. Not
confirmed, but a login without them most likely crashes `main_app`.

Reply: one status record. 0 means logged in; the level is not reported. To
learn it, read an object that only some levels may read.

What happens depends on the transport and on where the connection comes from.

**Plain TCP** (`0x100bdbb4`). "Local" below means the peer address is
`127.0.0.1` or the switch's own address, **and** the file
`/mnt/jffs/dsview_cert` does not exist (it exists once the central server has
adopted the unit).

| Peer | Name and password | Result |
|---|---|---|
| local | both empty, no tag 4 | logged in as **appliance administrator**, no check. The log calls it "Local-Loopback Anonymous Transparent" |
| local | tag 4 present | logged in as appliance administrator, no password check; the name is recorded. ("Authorize only": the web interface vouches for a user it has already checked) |
| local | given, no tag 4 | checked like a normal login (below) |
| not local | both empty | logged in as **anonymous**: read-only, and only the objects marked "anon" in the catalogue |
| not local | given | **refused**, status `0x0103`, whatever the password |

**TLS** (after type `0x30` with value 1):

| Situation | Result |
|---|---|
| connection marked "certificate authenticated" (section 1) and both name and password empty | appliance administrator |
| otherwise | the switch first asks the central server, if one is configured (`0x100bde38`, `0x1000ca14`: it connects out to the server's port 3871, the ADSAP2 service, and asks it to check the name and password). If no server address is configured the answer is "unavailable" and the login falls through to the normal check |

**The normal check** (rest of `0x100bdfd8`): the local account list
(`0x1009dbc8` finds the name, `0x1009ee48` checks the password and returns
the account's level), and LDAP if it is enabled, in the order set by the
authentication table `D.12.1.1`. These are the same local accounts that the
web interface and the session protocol on port 2068 use.

### Levels and what they may touch

The login leaves a level on the connection. Each get, get-next or set is
given a read mask and a write mask from it (`0x100bf29c`), and every object
in the catalogue has a read mask and a write mask (`0x100d8e78`,
`0x100d8be4`, `0x100d91a8`). The request passes if the two masks share a bit.

| Login | Level | Read mask | Write mask |
|---|---|---|---|
| anonymous | 0 | `0x06` | 0 |
| user | 1 | `0x22` | `0x20` |
| user administrator | 2 | `0x12` | `0x12` |
| appliance administrator | 3 | `0x0A` | `0x0A` |

So an unauthenticated network client can: ask the protocol version, log in
with empty name and password over plain TCP, and then read the "anon" part of
the catalogue: identity, versions, the target table, the module table, the
cascade switch table, the hardware and image tables, appliance status, the
security mode. It cannot read the sessions, the users or the network
settings, and it cannot set anything.

The file transfer types `0x20` to `0x25` check only "logged in", not the
level. Not confirmed: whether an anonymous login can really read and write
files in `/mnt/ram/` this way. The code as read says yes.

### The three kinds of client

| Client | What it must do |
|---|---|
| On the network, read-only inventory | connect, type `0x01` with empty name and password, read |
| On the network, as a local user | connect, type `0x30` value 1, TLS handshake (either suite), type `0x01` with name and password |
| On the switch itself (later) | connect to 127.0.0.1, type `0x01` with empty name and password: full rights. Or with a name and password to have them checked |

`kvm.cgi` is the third kind. For every page it connects, logs in with empty
name and password, waits while `D.1.28.0` reads 2, builds the page, and logs
out (`0x10000f88`, kvm.cgi). When the web login form is submitted it logs
out, logs in again with the typed name and password and tag 3 to have them
checked, then goes back to the empty login. The web interface enforces the
user's level itself; `main_app` sees an administrator throughout.

### Consequences for the design

- Stage 1 (bridge on another machine): the page can manage the switch with
  the user's own name and password, but only over TLS with `RC4-MD5` or
  `ADH-RC4-MD5` inside the relayed connection, the same arrangement as for
  port 2068. The read-only inventory needs no TLS and no password.
- Stage 2 (bridge on the switch): a relay that forwards bytes to
  `127.0.0.1:3211`, or to the switch's own address, makes every client look
  local. Anyone who can reach the relay could then send an empty login and be
  an administrator. A bridge on the switch must not relay to port 3211
  blindly: it needs its own check, or must refuse that port.

## 4. Operations

**Get, get-next, set**: section 2. A set is checked for level, then type and
range by the object's own test function, then applied; some objects then run
an action (reboot, start an upgrade, disconnect a session).

**File transfer** (server only, `0x100d0bc0`; not used by `kvm.cgi`). Files
live in `/mnt/ram/` (a RAM disk). The name is 1 to 12 characters. Not
confirmed: the code read shows no check against `/` or `..` in the name. One
transfer at a time per connection, and a table of 20 locked files for the
whole unit (`0x1001b9e0`). Writing: open (`0x20`) with the total size, then
blocks numbered from 1 in order (`0x21`), then close (`0x22`). Reading: open
(`0x23`) returns the size, then blocks numbered from 1 (`0x24`), each up to
4096 bytes, then close (`0x25`). This is how the vendor's server delivers
firmware and fetches or restores configuration and user databases; the
objects that then act on the file are in section 7.

**Firmware upgrade of the switch** (client side `0x1001e0e0`, kvm.cgi; do not
use): with the image in `/mnt/ram/`, one set of two objects, the file name
into `D.1.27.1.4.1` and INTEGER 3 into `D.1.27.1.6.1`, then poll
`D.1.27.1.7.1` and finally set the reboot object.

## 5. The object catalogue

`main_app` holds the whole catalogue as a static table at `0x101a46e8`: 307
entries of 0x120 bytes (at +0 a pointer to the object's
name, +8 the identifier as 16-bit numbers with the first two sub-identifiers
folded into one, +0x108 its length, +0x10C a kind, +0x110 the read mask,
+0x112 the write mask, +0x114 the set-test function, +0x118 the data or a
pointer to the get and set functions). The lookup is `0x100d86b0`. The names
below are the firmware's own. They read like the object names of a vendor MIB
file. Not confirmed: that a published MIB for this product matches; if one
does, it would document the value ranges that I did not trace.

`D` stands for `1.3.6.1.4.1.10418.7.2`. "all" means every login including
anonymous. Tables are listed by their entry object; columns follow below.
"not followed" means the getter builds the value through a helper I did not
read, so the type is not stated. The standard MIB-2 groups (interfaces, ip,
icmp, tcp, udp, snmp, rs232) are also present and readable by every login;
they are left out. So are two Compaq objects and the `delProduct` group
(`1.3.6.1.4.1.10418.3.3.1`), which no ASMP login can read.

Masks confirmed from the server only. The identifiers that `kvm.cgi` uses
(most of the scalars under `D.1`, `D.2`, `D.3`, `D.4`, `D.9`, `D.11`,
`D.12`, `D.13`) are confirmed from both sides.

| OID | Name in the firmware | Type | Read | Write |
|---|---|---|---|---|
| `1.3.6.1.2.1.1.1.0` | sysDescr | OCTET STRING | all | none |
| `1.3.6.1.2.1.1.2.0` | sysObjectID | OID | all | none |
| `1.3.6.1.2.1.1.3.0` | sysUpTime | not followed | all | none |
| `1.3.6.1.2.1.1.4.0` | sysContact | not followed | all | user admin, appliance admin |
| `1.3.6.1.2.1.1.5.0` | sysName | not followed | all | user admin, appliance admin |
| `1.3.6.1.2.1.1.6.0` | sysLocation | not followed | all | user admin, appliance admin |
| `1.3.6.1.2.1.1.7.0` | sysServices | INTEGER | all | none |
| `D.1.1.0` | dsMibMajorVersion | INTEGER | all | none |
| `D.1.2.0` | dsMibMinorVersion | INTEGER | all | none |
| `D.1.3.0` | dsDigitizerTotal | INTEGER | all | none |
| `D.1.4.0` | dsPartNumber | OCTET STRING | all | none |
| `D.1.5.0` | dsSerialNumber | OCTET STRING | all | none |
| `D.1.6.0` | dsEIDNumber | OCTET STRING | all | none |
| `D.1.7.0` | dsReboot | INTEGER | appliance admin | appliance admin |
| `D.1.8.0` | dsIPAddress | IpAddress | user, user admin, appliance admin | appliance admin |
| `D.1.9.0` | dsSubnetMask | IpAddress | user, user admin, appliance admin | appliance admin |
| `D.1.10.0` | dsGateway | IpAddress | user, user admin, appliance admin | appliance admin |
| `D.1.11.0` | dsLanSpeed | INTEGER | user, user admin, appliance admin | appliance admin |
| `D.1.12.0` | dsBootpControl | INTEGER | user, user admin, appliance admin | appliance admin |
| `D.1.13.1` | dsKmEncryptionTableEntry | table | user, user admin, appliance admin | appliance admin (some columns) |
| `D.1.14.1` | dsVideoEncryptionTableEntry | table | user, user admin, appliance admin | appliance admin (some columns) |
| `D.1.15.1` | dsServerTableEntry | table | all | appliance admin (some columns) |
| `D.1.16.0` | bvAggregateServerStatus | OCTET STRING | all | none |
| `D.1.17.0` | dsCreateNewFileControl | INTEGER | appliance admin | appliance admin |
| `D.1.18.0` | dsFileCreationStatus | INTEGER | appliance admin | none |
| `D.1.19.0` | dsFileCreationFailReason | INTEGER | appliance admin | none |
| `D.1.20.0` | dsCreatedFileName | not followed | appliance admin | none |
| `D.1.21.0` | dsLoadFileControl | INTEGER | appliance admin | appliance admin |
| `D.1.22.0` | dsLoadFileName | not followed | appliance admin | appliance admin |
| `D.1.23.0` | dsLoadFileStatus | INTEGER | appliance admin | none |
| `D.1.24.0` | dsFileLoadFailReason | INTEGER | appliance admin | none |
| `D.1.25.1` | dsHardwareTableEntry | table | all | none |
| `D.1.26.1` | dsImageFileComponentTableEntry | table | all | none |
| `D.1.27.1` | dsImageFileTableEntry | table | all | appliance admin (some columns) |
| `D.1.28.0` | dsApplianceStatus | INTEGER | all | none |
| `D.1.29.0` | dsPingResponse | INTEGER | user, user admin, appliance admin | appliance admin |
| `D.1.30.1` | dsExitMacroTableEntry | table | user, user admin, appliance admin | appliance admin (some columns) |
| `D.1.31.0` | dsLocalAuthentication | INTEGER | user, user admin, appliance admin | appliance admin |
| `D.1.32.1` | dsAuthServerAddressTableEntry | table | user, user admin, appliance admin | appliance admin (some columns) |
| `D.1.33.1.0` | dsPPPControl | INTEGER | user, user admin, appliance admin | appliance admin |
| `D.1.33.2.0` | dsPPPLocalIPAddress | IpAddress | user, user admin, appliance admin | none |
| `D.1.33.3.0` | dsPPPRemoteIPAddress | IpAddress | user, user admin, appliance admin | none |
| `D.1.33.4.0` | dsPPPSubnetMask | IpAddress | user, user admin, appliance admin | none |
| `D.1.33.5.0` | dsPPPGateway | IpAddress | user, user admin, appliance admin | none |
| `D.1.33.6.0` | dsPppAuthenticationTimeout | INTEGER | user, user admin, appliance admin | appliance admin |
| `D.1.33.7.0` | dsPppInactivityTimeout | INTEGER | user, user admin, appliance admin | appliance admin |
| `D.1.33.8.0` | dsPPPLocalInetAddress | not followed | user, user admin, appliance admin | none |
| `D.1.33.9.0` | dsPPPRemoteInetAddress | not followed | user, user admin, appliance admin | none |
| `D.1.33.10.0` | dsPPPInetGateway | not followed | user, user admin, appliance admin | none |
| `D.1.34.0` | dsDhcpControl | INTEGER | user, user admin, appliance admin | appliance admin |
| `D.1.35.0` | dsSecurityMode | INTEGER | all | appliance admin |
| `D.1.36.0` | dsSecurityCredentials | INTEGER | all | none |
| `D.1.37.0` | dsNameChangedCounter | Counter | all | none |
| `D.1.38.0` | dsTopologyChangedCounter | Counter | all | none |
| `D.1.39.0` | dsModifiedServerName | not followed | appliance admin | appliance admin |
| `D.1.40.0` | dsServerInputPort | not followed | appliance admin | appliance admin |
| `D.1.41.0` | dsServerRipId | not followed | appliance admin | appliance admin |
| `D.1.42.0` | dsServerSwitchChannel | not followed | appliance admin | appliance admin |
| `D.1.43.0` | dsUpdateServerTableControl | not followed | appliance admin | appliance admin |
| `D.1.44.0` | dsLongNameDisplayMode | INTEGER | all | appliance admin |
| `D.1.45.0` | dsInetAddressType | INTEGER | user, user admin, appliance admin | none |
| `D.1.46.0` | dsInetAddress | not followed | user, user admin, appliance admin | appliance admin |
| `D.1.47.0` | dsNetworkPrefixLength | INTEGER | user, user admin, appliance admin | appliance admin |
| `D.1.48.0` | dsInetGatewayType | INTEGER | user, user admin, appliance admin | none |
| `D.1.49.0` | dsInetGateway | not followed | user, user admin, appliance admin | appliance admin |
| `D.1.50.0` | dsAutoAddDsviewServer | not followed | user, user admin, appliance admin | appliance admin |
| `D.1.51.0` | dsAutoAddRetryInterval | INTEGER | user, user admin, appliance admin | appliance admin |
| `D.1.52.0` | dsOscarConfigurationControl | INTEGER | user, user admin, appliance admin | user admin, appliance admin |
| `D.2.1.0` | dsRipInputPortTotal | INTEGER | all | none |
| `D.2.2.1` | dsRipTableEntry | table | all | appliance admin (some columns) |
| `D.2.3.0` | dsDeleteOfflineRips | INTEGER | appliance admin | appliance admin |
| `D.2.4.0` | dsKeyboardLanguage | INTEGER | all | appliance admin |
| `D.3.1.0` | dsGlobalSessionTimeout | INTEGER | user admin, appliance admin | appliance admin |
| `D.3.2.1` | dsSessionTableEntry | table | user admin, appliance admin | user admin, appliance admin (some columns) |
| `D.3.3.0` | dsDefaultPreemptionLevel | INTEGER | appliance admin | appliance admin |
| `D.3.4.0` | dsAggregateSessionStatus | INTEGER | all | none |
| `D.3.5.0` | dsSessionPppPreemptionControl | INTEGER | appliance admin | appliance admin |
| `D.3.6.0` | dsSessionVideoNoiseControl | INTEGER | appliance admin | appliance admin |
| `D.3.7.0` | dsSessionLoginTimeout | INTEGER | appliance admin | appliance admin |
| `D.4.1.0` | dsUserName | not followed | user admin, appliance admin | user admin, appliance admin |
| `D.4.2.0` | dsUserPassword | not followed | user admin, appliance admin | user admin, appliance admin |
| `D.4.3.0` | dsUserPreemptionLevel | not followed | user admin, appliance admin | user admin, appliance admin |
| `D.4.4.0` | dsModifiedUserName | not followed | user admin, appliance admin | user admin, appliance admin |
| `D.4.5.0` | dsUpdateuser | not followed | user admin, appliance admin | user admin, appliance admin |
| `D.4.6.0` | dsUserAccessLevel | not followed | user admin, appliance admin | user admin, appliance admin |
| `D.4.7.0` | dsUserRipId | not followed | user admin, appliance admin | user admin, appliance admin |
| `D.4.8.0` | dsUserChannel | not followed | user admin, appliance admin | user admin, appliance admin |
| `D.4.9.0` | dsUserSpcDevicePortNumber | not followed | user admin, appliance admin | user admin, appliance admin |
| `D.4.10.0` | dsUserSpcSocketNumber | not followed | user admin, appliance admin | user admin, appliance admin |
| `D.4.11.1` | dsUserTableEntry | table | user admin, appliance admin | none |
| `D.5.1.0` | dsSnmpControl | not followed | appliance admin | appliance admin |
| `D.5.2.0` | dsWriteCommunity | not followed | appliance admin | appliance admin |
| `D.5.3.0` | dsReadCommunity | not followed | appliance admin | appliance admin |
| `D.5.4.0` | dsTrapCommunity | not followed | appliance admin | appliance admin |
| `D.5.5.1` | dsAllowedManagerTableEntry | table | appliance admin | appliance admin (some columns) |
| `D.5.6.1` | dsTrapHostTableEntry | table | appliance admin | appliance admin (some columns) |
| `D.5.7.1` | dsTrapCfgTableEntry | table | appliance admin | appliance admin (some columns) |
| `D.5.8.1` | dsManagerStatusTableEntry | table | user admin, appliance admin | none |
| `D.5.9.0` | dsRebootRequired | not followed | appliance admin | none |
| `D.7.1.0` | dsSerialPortTotal | INTEGER | user, user admin, appliance admin | none |
| `D.7.2.1` | dsSerialTableEntry | table | all | appliance admin (some columns) |
| `D.8.1.1` | dsSpcDeviceTableEntry | table | all | appliance admin (some columns) |
| `D.8.2.1` | dsSpcSocketTableEntry | table | all | user, user admin, appliance admin (some columns) |
| `D.8.3.1` | dsSpcInletTableEntry | table | all | user, user admin, appliance admin (some columns) |
| `D.8.4.1` | dsSpcCircuitTableEntry | table | all | user, user admin, appliance admin (some columns) |
| `D.8.5.0` | dsDeleteOfflineSpcDevices | INTEGER | appliance admin | appliance admin |
| `D.9.1.0` | dsVirtualMediaLockedToKvm | INTEGER | user, user admin, appliance admin | appliance admin |
| `D.9.2.0` | dsVirtualMediaAccessMode | INTEGER | user, user admin, appliance admin | appliance admin |
| `D.9.3.1` | dsVmEncryptionTableEntry | table | user, user admin, appliance admin | appliance admin (some columns) |
| `D.10.1.0` | dsCsModifiedName | not followed | user admin, appliance admin | user admin, appliance admin |
| `D.10.2.0` | dsCsInputPort | not followed | user admin, appliance admin | user admin, appliance admin |
| `D.10.3.0` | dsCsRipId | not followed | user admin, appliance admin | user admin, appliance admin |
| `D.10.4.0` | dsCsTableControl | not followed | user admin, appliance admin | user admin, appliance admin |
| `D.10.5.1` | dsCsTableEntry | table | all | appliance admin (some columns) |
| `D.11.1.1` | dsDNSServerTableEntry | table | user, user admin, appliance admin | appliance admin (some columns) |
| `D.12.1.1` | dsAuthenticationTableEntry | table | user, user admin, appliance admin | appliance admin (some columns) |
| `D.12.2.0` | dsAuthenticationOverrideUserName | not followed | user admin, appliance admin | user admin, appliance admin |
| `D.12.3.0` | dsAuthenticationOverridePassword | not followed | user admin, appliance admin | user admin, appliance admin |
| `D.13.1.1` | dsLdapServerTableEntry | table | appliance admin | appliance admin (some columns) |
| `D.13.2.0` | dsLdapSearchDN | not followed | appliance admin | appliance admin |
| `D.13.3.0` | dsLdapSearchPasswd | not followed | appliance admin | appliance admin |
| `D.13.4.0` | dsLdapSearchBase | not followed | appliance admin | appliance admin |
| `D.13.5.0` | dsLdapSearchUid | not followed | appliance admin | appliance admin |
| `D.13.6.0` | dsLdapQueryModeAppliance | INTEGER | appliance admin | appliance admin |
| `D.13.7.0` | dsLdapQueryModeServer | INTEGER | appliance admin | appliance admin |
| `D.13.8.0` | dsLdapGroupContainer | not followed | appliance admin | appliance admin |
| `D.13.9.0` | dsLdapGroupContainerMask | not followed | appliance admin | appliance admin |
| `D.13.10.0` | dsLdapTargetMask | not followed | appliance admin | appliance admin |
| `D.13.11.0` | dsLdapAccessControl | not followed | appliance admin | appliance admin |
| `D.13.12.0` | dsLdapAuthenticateOnly | INTEGER | user admin, appliance admin | appliance admin |

### What the important objects mean

Appliance identity and versions (pages appliance-overview, appliance-identity,
view-versions):

| Object | Meaning |
|---|---|
| `1.3.6.1.2.1.1.5.0` | the appliance's name (the web page's "name" field) |
| `1.3.6.1.2.1.1.2.0` | product identifier; `kvm.cgi` turns its last number into a model name (`0x100065dc`, kvm.cgi) |
| `D.1.4.0`, `D.1.5.0`, `D.1.6.0` | part number, serial number, EID |
| `D.1.26.1` | versions table, 3 columns: 1 index, 2 description, 3 version text. Up to 12 rows. Rows 1 and 2 take their descriptions from the language table (not resolved; `kvm.cgi` shows row 1's version as "the" appliance version), row 3 is the OSCAR FPGA, row 4 the video FPGA (`0x10019540`, main_app) |
| `D.1.25.1` | hardware table, 3 columns, up to 10 rows (`0x100196b0` fills it; rows not read) |
| `D.1.28.0` | appliance status; `kvm.cgi` waits while it is 2. Other values not traced |
| `D.1.35.0` | security mode: 1 trust all, 2 secure |

Reboot:

| Object | Meaning |
|---|---|
| `D.1.7.0` | **set INTEGER 2 to reboot** (`kvm.cgi` writes 2: `0x10007274`, kvm.cgi). The server's test (`0x100c3e44`) accepts 1 or 2 and schedules the same action for both, so writing 1 is not safe either. The action (`0x1001830c`, reached through `0x100c3eb4`): call a routine for every active session (`0x1004a4f8`, not read; by its place it ends the session), then start a thread (`0x100393bc`, not read) with the argument 50. Appliance administrator only |
| `D.5.9.0` | "reboot required" flag, read-only |

Network (page networkappsetting). All readable from user level up, writable
by the appliance administrator:

| Object | Meaning |
|---|---|
| `D.1.45.0` | address family in use (read-only) |
| `D.1.46.0`, `D.1.47.0`, `D.1.49.0` | address (text), prefix length (INTEGER), gateway (text) |
| `D.1.8.0`, `D.1.9.0`, `D.1.10.0` | the same for IPv4 as IpAddress values |
| `D.1.11.0` | LAN speed selection |
| `D.1.34.0`, `D.1.12.0` | DHCP, BOOTP control |
| `D.1.29.0` | answer pings |
| `D.5.1.0` | SNMP on or off |
| `D.11.1.1.3.1` to `.3` | three DNS servers, as text |

Sessions and settings (pages settings-kvm, view-sessions):

| Object | Meaning |
|---|---|
| `D.3.1.0` | inactivity timeout for sessions: 0 = off, 1 to 90 (the server refuses more than 90: `0x100c785c`; the page's control runs 1 to 90). Not confirmed: the unit, presumably minutes. Readable by user administrator and appliance administrator, writable by the latter |
| `D.3.7.0` | login timeout |
| `D.3.3.0` | default preemption level (1 to 4 on the page) |
| `D.3.5.0` | whether a dial-up session can preempt |
| `D.3.6.0` | video noise compensation |
| `D.1.13.1.2.N`, `D.1.14.1.2.N`, `D.9.3.1.2.N` | N = 1 to 3: which encryption strengths are allowed for keyboard and mouse, video, virtual media |
| `D.1.31.0` | local (on-screen menu) authentication, 1 disabled, 2 enabled |
| `D.3.4.0` | aggregate session status, readable by everyone |

Sharing modes (share, passive share, stealth) and preemption between two
users are negotiated in the session protocol on port 2068, not here. The only
related objects are the preemption levels above and per user.

### Table columns

**Module table `D.2.2.1`** ("RIP" is the firmware's word for a server module).
19 columns, up to 288 rows. Server `0x100c0f28`; client decoder `0x1001b9c4`
and page code `0x1000d5ac` (kvm.cgi). Readable by every login.

| Col | Type | Meaning | Both sides? |
|---|---|---|---|
| 1 | INTEGER | row index | yes |
| 2 | INTEGER | not identified; writable, 1 to 8 | server |
| 3 | INTEGER | module type: 1 PS/2, 2 Sun, 3 USB, 7 serial, 9 USB2, 10 PS2M, 12 VMC | yes |
| 4 | INTEGER | switch port, counted from 1 | yes |
| 5 | text | EID (the module's identifier) | yes |
| 6 | INTEGER | what is behind the module: 2 a generic cascade switch, 3 an "AV2000", 4 a Dell blade chassis; 1 seems to be "nothing" | yes |
| 7 | INTEGER | not identified | |
| 8 | INTEGER | number of channels of the cascade switch | yes |
| 9 | INTEGER | status: 1 offline, 2 online | yes |
| 10 | INTEGER | **firmware upgrade control: set 2 to start upgrading this module** (`0x1001b588`, kvm.cgi; server test `0x100c10d8`, action `0x100c141c` to `0x1003f110`). Refused when the module is offline or an upgrade is already running | yes |
| 11 | INTEGER | upgrade status: 1 ready, 2 in progress, 3 succeeded, 4 failed. The page shows the module's status as "Upgrading" whenever this is 2 | yes |
| 12 | INTEGER | why the last upgrade failed: 1 no firmware image, 2 lost contact, 3 failed to restart; anything else "no upgrade attempted" | yes |
| 13 | text | boot version | yes |
| 14 | text | application (firmware) version | yes |
| 15 | text | hardware version | yes |
| 16 | text | FPGA version | yes |
| 17 | text | version available in the switch for this module | yes |
| 18 | INTEGER | USB speed, 1 = 1.1, 2 = 2.0; writable for types 9 and 10 | yes |
| 19 | INTEGER | virtual media, 1 disabled, 2 enabled; writable for types 9, 10, 12 | yes |

Is there an "auto upgrade" setting? **No object in the catalogue is one.**
From this protocol an upgrade can only be started (column 10) and watched
(columns 11, 12, 17). module-messages.md records that the switch also starts
upgrades by itself when versions differ; nothing in the MIB turns that off.
Not confirmed: whether a setting exists outside the MIB (flash settings or
the on-screen menu). The ASMP path only sets a request flag per module
(`0x1003f110`) and wakes a task; how that flag relates to the automatic path
was not traced.

Also: `D.2.1.0` number of input ports; `D.2.3.0` set 2 to delete offline
modules from the list; `D.2.4.0` keyboard language.

**Target device table `D.1.15.1`** (the page calls rows "target devices";
the firmware says "server table"). 10 columns, up to 384 rows. Server
`0x100c1dbc`; client `0x10017e7c`, `0x10018278` (kvm.cgi). Readable by every
login.

| Col | Type | Meaning | Both sides? |
|---|---|---|---|
| 1 | INTEGER | row index | yes |
| 2 | INTEGER | switch port, counted from 1 | yes |
| 3 | text | EID of the module it hangs on (the first six characters are a part number that `kvm.cgi` turns into a type name) | yes |
| 4 | INTEGER | channel on a cascade switch | yes |
| 5 | text | **name of the target device**; writable, up to 64 characters (`0x100c213c`). This is the port name | yes |
| 6 | INTEGER | 1 = the page shows "no power" | yes |
| 7 | INTEGER | session status. Read from the web page's code as 1 idle, 2 in use, 3 blocked; **seen on a real unit: 1 with no session and 3 while a remote session is open on the port**, back to 1 within two seconds of its closing. When 2 is reported has not been seen | yes |
| 8 | INTEGER | not identified; writable, 0 to 16 | server |
| 9 | text | not identified | |
| 10 | INTEGER | not identified | |

The objects `D.1.39.0` to `D.1.43.0` are a second way to edit this table (set
a name, port, module and channel, then a control object). `kvm.cgi` does not
use them; it writes column 5 directly.

**Cascade switch table `D.10.5.1`**: port, name, channels, status, type
(page view-cascade-switches). Columns not mapped.

**Session table `D.3.2.1`**. 15 columns, up to 22 rows; the row number is the
session's identifier, not a position. Server `0x100c70b4`, `0x100c7428`;
client `0x100186c4`, `0x10018428` (kvm.cgi). Readable by user administrator
and appliance administrator only.

| Col | Type | Meaning | Both sides? |
|---|---|---|---|
| 1 | INTEGER | session identifier | yes |
| 2 | INTEGER | **control: set 2 to disconnect the session** (`0x10018678`, kvm.cgi; server test `0x100c7680`). Refused with status 6 if the session's preemption level (column 10) is above the caller's | yes |
| 3 | INTEGER | duration in seconds | yes |
| 4 | INTEGER | not identified (stored value plus 1, like a port) | server |
| 5 | text | EID of the module | yes |
| 6 | INTEGER | not identified | |
| 7 | text | target device name | yes |
| 8 | text | user name | yes |
| 9 | IpAddress | client address (IPv4) | yes |
| 10 | INTEGER | preemption level of the session (used by the disconnect test) | server |
| 11, 12, 14 | INTEGER | not identified | |
| 13 | INTEGER | kind: 2 = virtual media, otherwise KVM | yes |
| 15 | text | client address as text (IPv4 or IPv6) | server |

**Local user table `D.4.11.1`**. 5 columns, up to 64 rows. Server
`0x1009ed64`. Readable by user administrator and appliance administrator
only, never writable directly.

| Col | Type | Meaning |
|---|---|---|
| 1 | INTEGER | row index |
| 2 | text | user name |
| 3 | text | a password field. `kvm.cgi` has a page placeholder for it. I did not look at what the switch puts there |
| 4, 5 | INTEGER | preemption level (1 to 4) and access level (1 user, 2 user administrator, 3 appliance administrator). Not confirmed: which of the two columns is which |

Accounts are changed through scalars, all in **one set message**: the name
into `D.4.1.0`, then as needed the password `D.4.2.0`, preemption level
`D.4.3.0`, access level `D.4.6.0`, new name `D.4.4.0`, and last the operation
into `D.4.5.0`: 2 add, 3 modify, 4 delete, 5 clear the user's access list, 6
add an access entry (with `D.4.7.0` module EID and `D.4.8.0` channel, or the
power-unit pair `D.4.9.0`, `D.4.10.0`). Client: `0x1001e300`, `0x1001e8b8`,
`0x1001ebd8`, `0x1001f3c8`, `0x1001f6e8`, `0x1001fbd4` (kvm.cgi). Passwords
travel in clear inside the message.

**Image file table `D.1.27.1`** (one row): 4 file name, 5 a server address
(IpAddress), 6 control (1 to 3), 7 status (2 = busy), 8 failure reason.
Firmware upgrade of the switch. Do not write.

### Which page uses what

From `kvm.cgi`: page placeholders are expanded in `0x1000d5ac`, form submits
are handled in `0x10007274`.

| Template | Reads | Writes on submit |
|---|---|---|
| appliance-overview | name (`1.3.6.1.2.1.1.5.0`), model (`1.3.6.1.2.1.1.2.0`), keyboard language `D.2.4.0` | **Reboot tool: `D.1.7.0` = 2**; name; `D.2.4.0` |
| appliance-identity | name, model, `D.1.4.0`, `D.1.5.0`, `D.1.6.0` | |
| view-versions | `D.1.26.1` (description, version) | |
| networkappsetting | `D.1.45.0`, `.46`, `.47`, `.49`, `.9`, `.11`, `.34`, `.29`, `D.5.1.0`, `D.11.1.1.3.x` | `D.1.46.0`, `.47`, `.49`, `.11`, `.34`, `.29`, `D.5.1.0`, `D.11.1.1.3.x` |
| settings-kvm | `D.3.1.0`, `D.3.6.0`, `D.3.7.0`, `D.1.13.1.2.N`, `D.1.14.1.2.N` | the same |
| settings-vm | `D.9.1.0`, `D.9.2.0`, `D.9.3.1.2.N`, `D.2.2.1` | the same; `D.2.2.1.19.N` (enable or disable virtual media per module) |
| settings-oscar | `D.3.3.0` (and, by its placeholder, `D.1.31.0`) | the same |
| settings-modem | `D.3.5.0`, `D.1.33.4.0`, `.6`, `.7`, `.8`, `.9`, `.10` | `D.3.5.0`, `D.1.33.6.0`, `D.1.33.7.0` |
| view-iq-adaptors, iq-adaptor-info | `D.2.2.1` all columns, and the target name from `D.1.15.1` | `D.2.2.1.10.N` = 2 (Upgrade), `D.2.2.1.18.N` (USB speed), `D.2.3.0` = 2 (delete offline) |
| view-units-by-target-devices | `D.1.15.1` columns 1 to 7, 9, 10 | `D.1.15.1.5.N` (rename) |
| view-cascade-switches | `D.10.5.1`, `D.2.2.1` | |
| view-sessions | `D.3.2.1` | `D.3.2.1.2.N` = 2 (Disconnect) |
| view-local-accounts, addlocaluser, settings-account | `D.4.11.1`, `D.1.15.1`, `D.3.3.0` | the `D.4.x.0` scalars |
| ldap-overview, ldap-search, ldap-query | `D.12.1.1.2.x`, `D.13.x` | the same |
| upgrade-firmware | `D.1.27.1.7.1` | `D.1.27.1.4.1`, `D.1.27.1.6.1` = 3, then `D.1.7.0` = 2 |
| spc-*, settings-socket and the other power-unit pages | `D.8.x`, `D.7.2.1` (not mapped) | `D.8.x` |

Not confirmed: the split of the write column between templates is by the
form field names in `0x10007274`, which I matched to templates by eye for
the less important pages.

## 6. Worked example

Constructed from the rules above by a short script of my own, not captured.
A network client on a unit that has a local account `Admin` with password
`secret` (both invented). `C` is the client, `S` the switch. Steps C3 onward
are inside TLS; the bytes shown are the plain text.

For a read-only inventory without a password, leave out C2 and S2 and send C3
with two empty records: `01 41 53 4d 50 00 03 01 00 00 00 07 01 00 00 02 00 00
ff 0d`. Then C5 to C8 work; C9 would be answered with status 6.

C1 version query (type 0x31, no records) (14 bytes):

    01 41 53 4d 50 00 01 31 00 00 00 01 ff 0d

S1 reply: status 0, version text "3.0" (25 bytes):

    01 41 53 4d 50 00 01 b1 00 00 00 0c 01 00 02 00
    00 02 00 03 33 2e 30 ff 0d

C2 session set-up (type 0x30), record 1 = 0x0001: switch this connection to TLS (19 bytes):

    01 41 53 4d 50 00 02 30 00 00 00 06 01 00 02 00
    01 ff 0d

S2 reply, still in clear: status 0. The TLS handshake follows on the same connection. (19 bytes):

    01 41 53 4d 50 00 02 b0 00 00 00 06 01 00 02 00
    00 ff 0d

C3 login (type 0x01), inside TLS: record 1 = user name "Admin", record 2 = password "secret" (31 bytes):

    01 41 53 4d 50 00 03 01 00 00 00 12 01 00 05 41
    64 6d 69 6e 02 00 06 73 65 63 72 65 74 ff 0d

S3 reply: status 0 = logged in (19 bytes):

    01 41 53 4d 50 00 03 81 00 00 00 06 01 00 02 00
    00 ff 0d

S3 alternative: status 0x0103 = wrong name or password (19 bytes):

    01 41 53 4d 50 00 03 81 00 00 00 06 01 00 02 01
    03 ff 0d

C4 keep-alive (type 0x26): record 1 = 0, record 2 = 600 seconds (24 bytes):

    01 41 53 4d 50 00 04 26 00 00 00 0b 01 00 02 00
    00 02 00 02 02 58 ff 0d

S4 reply: status 0 (19 bytes):

    01 41 53 4d 50 00 04 a6 00 00 00 06 01 00 02 00
    00 ff 0d

C5 get (type 0x10) of D.1.26.1.3.1: version text of image component 1 (79 bytes):

    01 41 53 4d 50 00 05 10 00 00 00 42 01 00 3e 06
    00 38 00 00 00 01 00 00 00 03 00 00 00 06 00 00
    00 01 00 00 00 04 00 00 00 01 00 00 28 b2 00 00
    00 07 00 00 00 02 00 00 00 01 00 00 00 1a 00 00
    00 01 00 00 00 03 00 00 00 01 05 00 00 ff 0d

S5 reply: status 0, error index 0, one result record. The 8 value bytes are a placeholder: the real text was not determined. (97 bytes):

    01 41 53 4d 50 00 05 90 00 00 00 54 01 00 02 00
    00 02 00 02 00 00 03 00 46 06 00 38 00 00 00 01
    00 00 00 03 00 00 00 06 00 00 00 01 00 00 00 04
    00 00 00 01 00 00 28 b2 00 00 00 07 00 00 00 02
    00 00 00 01 00 00 00 1a 00 00 00 01 00 00 00 03
    00 00 00 01 04 00 08 3f 3f 3f 3f 3f 3f 3f 3f ff
    0d

C6 get-next (type 0x11) from D.2.2.1.1: first row of the module table (75 bytes):

    01 41 53 4d 50 00 06 11 00 00 00 3e 01 00 3a 06
    00 34 00 00 00 01 00 00 00 03 00 00 00 06 00 00
    00 01 00 00 00 04 00 00 00 01 00 00 28 b2 00 00
    00 07 00 00 00 02 00 00 00 02 00 00 00 02 00 00
    00 01 00 00 00 01 05 00 00 ff 0d

S6 reply: next object is D.2.2.1.1.1 (column 1, row 1), INTEGER 1 (93 bytes):

    01 41 53 4d 50 00 06 91 00 00 00 50 01 00 02 00
    00 02 00 02 00 00 03 00 42 06 00 38 00 00 00 01
    00 00 00 03 00 00 00 06 00 00 00 01 00 00 00 04
    00 00 00 01 00 00 28 b2 00 00 00 07 00 00 00 02
    00 00 00 02 00 00 00 02 00 00 00 01 00 00 00 01
    00 00 00 01 02 00 04 00 00 00 01 ff 0d

C7 get (type 0x10) of four columns of row 1 in one message: 5 (EID), 4 (port), 9 (status), 14 (application version) (274 bytes):

    01 41 53 4d 50 00 07 10 00 00 01 05 01 00 3e 06
    00 38 00 00 00 01 00 00 00 03 00 00 00 06 00 00
    00 01 00 00 00 04 00 00 00 01 00 00 28 b2 00 00
    00 07 00 00 00 02 00 00 00 02 00 00 00 02 00 00
    00 01 00 00 00 05 00 00 00 01 05 00 00 01 00 3e
    06 00 38 00 00 00 01 00 00 00 03 00 00 00 06 00
    00 00 01 00 00 00 04 00 00 00 01 00 00 28 b2 00
    00 00 07 00 00 00 02 00 00 00 02 00 00 00 02 00
    00 00 01 00 00 00 04 00 00 00 01 05 00 00 01 00
    3e 06 00 38 00 00 00 01 00 00 00 03 00 00 00 06
    00 00 00 01 00 00 00 04 00 00 00 01 00 00 28 b2
    00 00 00 07 00 00 00 02 00 00 00 02 00 00 00 02
    00 00 00 01 00 00 00 09 00 00 00 01 05 00 00 01
    00 3e 06 00 38 00 00 00 01 00 00 00 03 00 00 00
    06 00 00 00 01 00 00 00 04 00 00 00 01 00 00 28
    b2 00 00 00 07 00 00 00 02 00 00 00 02 00 00 00
    02 00 00 00 01 00 00 00 0e 00 00 00 01 05 00 00
    ff 0d

C8 get-next from D.2.2.1.1.1: is there another row? (79 bytes):

    01 41 53 4d 50 00 08 11 00 00 00 42 01 00 3e 06
    00 38 00 00 00 01 00 00 00 03 00 00 00 06 00 00
    00 01 00 00 00 04 00 00 00 01 00 00 28 b2 00 00
    00 07 00 00 00 02 00 00 00 02 00 00 00 02 00 00
    00 01 00 00 00 01 00 00 00 01 05 00 00 ff 0d

S8 reply when row 1 was the last: the next object is column 2 of row 1, so the walk of column 1 is over (93 bytes):

    01 41 53 4d 50 00 08 91 00 00 00 50 01 00 02 00
    00 02 00 02 00 00 03 00 42 06 00 38 00 00 00 01
    00 00 00 03 00 00 00 06 00 00 00 01 00 00 00 04
    00 00 00 01 00 00 28 b2 00 00 00 07 00 00 00 02
    00 00 00 02 00 00 00 02 00 00 00 01 00 00 00 02
    00 00 00 01 02 00 04 00 00 00 01 ff 0d

C9 set (type 0x12) D.1.7.0 = INTEGER 2: REBOOTS THE SWITCH (75 bytes):

    01 41 53 4d 50 00 09 12 00 00 00 3e 01 00 3a 06
    00 30 00 00 00 01 00 00 00 03 00 00 00 06 00 00
    00 01 00 00 00 04 00 00 00 01 00 00 28 b2 00 00
    00 07 00 00 00 02 00 00 00 01 00 00 00 07 00 00
    00 00 02 00 04 00 00 00 02 ff 0d

S9 reply: status 0, error index 0, the object and value echoed (85 bytes):

    01 41 53 4d 50 00 09 92 00 00 00 48 01 00 02 00
    00 02 00 02 00 00 03 00 3a 06 00 30 00 00 00 01
    00 00 00 03 00 00 00 06 00 00 00 01 00 00 00 04
    00 00 00 01 00 00 28 b2 00 00 00 07 00 00 00 02
    00 00 00 01 00 00 00 07 00 00 00 00 02 00 04 00
    00 00 02 ff 0d

C10 logout (type 0x02, no records) (14 bytes):

    01 41 53 4d 50 00 0a 02 00 00 00 01 ff 0d

S10 reply: status 0; the switch then closes the connection (19 bytes):

    01 41 53 4d 50 00 0a 82 00 00 00 06 01 00 02 00
    00 ff 0d

Notes on the example:

- S5: only the eight value bytes are unknown (shown as `3f`). Everything
  else in the reply follows from the rules.
- S6 and S8: the row numbers and values are illustrative. The reply to C7 is
  not shown: status, error index, then four tag-3 records in the order asked.
- After S9 the switch ends all sessions and reboots (see `D.1.7.0` above for how far that was read). Not confirmed: whether
  the reply S9 always gets out before the connection dies.

## 7. What an experimenting client must never send

Reading is safe. These are not:

- **Any set (type `0x12`) at all**, until the object is one you mean to
  change. In particular:
  - `D.1.7.0`: reboots (values 1 and 2 both).
  - `D.2.2.1.10.N`: reflashes server module N. `D.2.2.1.2.N`, `.18.N`,
    `.19.N`: change a module's stored settings. `D.2.3.0`: deletes offline
    modules from the list.
  - `D.1.27.1.x.1`: starts a firmware upgrade of the switch (writes flash).
  - `D.1.21.0`, `D.1.22.0`: load a configuration or user database file over
    the current one. `D.1.17.0` creates such a file (harmless by itself, but
    it is a write).
  - `D.1.35.0`: security mode. Going from 2 to 1 runs an extra routine
    (`0x1000ee44`, not read).
  - `D.1.8.0` to `D.1.12.0`, `D.1.34.0`, `D.1.46.0`, `D.1.47.0`, `D.1.49.0`:
    network identity. A wrong value takes the unit off the network.
  - `D.4.x.0`: creates, changes and deletes accounts. Deleting or demoting
    the last administrator locks the unit.
  - `D.5.x`: SNMP communities and managers. `D.12.x`, `D.13.x`, `D.1.31.0`,
    `D.1.32.1`: how logins are checked.
  - `D.1.52.0`, `D.1.50.0`, `D.1.51.0`, `D.1.39.0` to `D.1.43.0`,
    `D.10.1.0` to `D.10.4.0`, `D.8.x`: not traced; `D.8.x` switches power
    outlets.
  - `D.3.2.1.2.N`: disconnects a user.
- **File writes: types `0x20`, `0x21`, `0x22`.** They put files in the RAM
  disk that other operations then flash or load.
- **A login (type `0x01`) without both record 1 and record 2.** Most likely
  crashes `main_app`.
- A factory reset was not found in the catalogue under that name. Not
  confirmed: whether one of the untraced control objects does it.
- Repeated wrong passwords: each failure sends an SNMP trap. No lock-out was
  seen in the ASMP path, but the account code was not read for one.

A read-only client needs only types `0x01`, `0x02`, `0x10`, `0x11`, `0x26`,
`0x30` and `0x31`.

## 8. How sure

Confirmed from both sides (server code and client code agree):

- framing, sequence echo, reply type = request type + `0x80`, the `FF 0D` tail
- record layout; status and error-index records
- the object and value encoding, INTEGER as 4 bytes, text, IpAddress
- login records 1 to 4; logout; keep-alive
- loopback login with empty name and password
- get, get-next, set; both table walks
- reboot = `D.1.7.0` set to 2; session disconnect; module upgrade start;
  target rename; the account operations
- column meanings marked "yes" above

From the server only:

- everything about TLS and message `0x30`; the trust-all rule
- that a network peer on plain TCP cannot log in with a name and password
- the level masks, and so the "Read" and "Write" columns of the catalogue
- file transfer; message `0x31`; the `0xFF` notice; the 300-second deadline
- status codes above `0x00FF`

Not known:

- anything observed on a wire: no exchange has been captured or tried
- the exact text of version strings; the meaning of `D.1.28.0` values
- columns marked "not identified"; the power-unit (`D.8`) and cascade tables
- whether module auto-upgrade can be disabled (no MIB object does it)
- the unit of the inactivity timeout
- the certificate the switch presents for `RC4-MD5`, and what a client
  certificate must contain in secure mode (`0x1000c780`, read only as far as
  "trust all passes everything")
- the ADSAP2 exchange itself (port 3871); only its role in login was read
- the "AIDP" signature on this port

## 9. Reproducing

- `tools/ghidra_scripts/DumpAddr.java` with the addresses above gives the
  server functions. Some handlers are reached only through tables and are not
  functions in the Ghidra project until created; the catalogue's get, set and
  test functions are all of that kind.
- The catalogue: read 307 records of 0x120 bytes at `0x101a46e8` in
  `main_app` (file offset = address - `0x10010000`) with the layout given in
  section 5.
- `kvm.cgi` needs its own Ghidra project. Its largest function, `0x1000d5ac`,
  needs a decompiler time limit of several minutes.
