# Logic analyzer module

Decodes I2C and SPI on the board's pins next to the current, with sigrok (issue #12), and a UART on one of its
pins: the board's log without a UART adapter, or a sensor that talks UART (a GPS). One container.

Works with FX2-based analyzers (nanoDLA, the 8-channel 24 MHz "Saleae clones"): sigrok loads its open firmware
(fx2lafw) into them at every connect.

Install: Settings › Instruments › Logic analyzer goes through it.

1. USB access: `sudo sh setup.sh`, once (`host-setup/setup.sh` in the repository, or the download in Settings ›
   Instruments). Its rules cover FX2 analyzers.
2. In `.env`: `COMPOSE_PROFILES=analyzer`, then `docker compose up -d` (in a clone: `./dc up -d`).
3. The guide shows whether it was found, which channel carries what, whether each wired channel changes (`GET
   /api/modules/analyzer/edges`), and whether the wires look right (below).

A channel is stored as `D0` to `D7` and shown as "ch 0" to "ch 7", as on the analyzer's case: "D0" is also a pin of many
boards.

The simulator uses sigrok's demo device (`ANALYZER_DRIVER=demo`). It has no UART and no I2C, so `ANALYZER_DEMO_UART=D7:115200`
(in `sim.env`) writes a made-up board log, one line a second, onto that channel of what it streams, and
`ANALYZER_DEMO_I2C=D0:D1` an I2C bus (SDA:SCL) with a switch and two sensors. Swap SDA and SCL in the settings to see the
warning.

## Do the wires look right?

`GET /api/modules/analyzer/check` says it per bus that's wired, counted all the time on the samples that stream anyway
(`src/pst_analyzer/check.py`):

| State | I2C | UART (a log) |
|---|---|---|
| `ok` | the messages fit the order in the settings | its bytes are readable text |
| `swapped` | they fit with SDA and SCL the other way round, and not this way | |
| `unreadable` | | they aren't: a wrong speed, or the clip is elsewhere |
| `nonsense` | neither order: not I2C, a clip that's off, noise | |
| `quiet` | nothing changes on the wires | nothing came in yet |
| `checking` | not enough seen yet | not enough came in yet |
| `off` | not streaming | not streaming, or not used as a log (a bus may send binary) |

How it knows: between a start and the next start or stop, I2C's clock ticks 9 times per byte, plus once. In the right order
every message fits that; swapped, none does, whatever is sent. The verdict comes after 20 messages that fit, and stays while
the bus is idle. `swapped` and `unreadable` are shown on Live, in the Record menu and in the analyzer's guide; "Swap in the
settings" changes the two channels. Nothing changes by itself, and recording stays possible. The wiring and the verdict at
the start are kept with a recording, and with a piece saved from Live (`config.bench.wiring`: `channels`, `check`, and
`changes` when the wiring was changed while it ran).

## In recordings

While a recording runs, the module decodes the bus by itself (Settings → Modules → Logic analyzer, *Decode in
recordings*): around each wake (default: *Before each wake* to *After each wake* past its end), all of it, or off.
It asks the api once a second which wakes capture found (`GET /api/modules/analyzer/recording`) and decodes each
window once it has passed; a long wake, and *All of it*, go in pieces of a few seconds. The messages are stored with
the recording, with a `bus_window` event per decoded stretch (or one saying why a stretch was missed). The session
page shows them in a Bus panel and as chip lanes under the current, Compare lines up both cycles' lanes, and agents
read them with the MCP tool `session_bus`. Only the decoded messages are kept, not the raw samples.

## UART

Wire the board's TX (or the sensor's) to a channel and GND to GND, and pick that channel as *UART (board's TX)*
(`uart0_rx`) under Wiring. The channels are the analyzer's own and the same for every board; a channel can't be used
by a bus and the UART at once. While it's wired, the module provides the serial source `analyzer:uart0` (and the bus
kind `uart`).

What it's for, and its speed, come from the tracker (`GET /api/modules/analyzer/streams`, asked every 2 s; set with
`PUT /api/streams`, see the main README):

| Use | What the module does |
|---|---|
| `main`, `extra` | sends its lines to the api (`POST /api/modules/analyzer/lines`): the live log, and the session's log with source `analyzer:uart0`. At the board's UART speed unless the setting gives a `baud`. |
| `bus` | sends frames as bus events of kind `uart` (Live list, the recording, the Bus panel and chip lanes): a frame ends at a newline or after 20 byte times without a byte, so NMEA sentences and binary packets (UBX) both come out whole. Text is kept as text, other bytes as hex. Set its `baud` (else 115200). |
| `off` (the default) | nothing is decoded or sent |

It decodes all the time while the analyzer streams, not only around wakes: every 0.25 s it reads what came into the
buffer since the last time, in Python (`src/pst_analyzer/uart.py`, numpy for the per-sample work). 8N1: idle high, a
falling start bit, each bit read in its middle. A byte that crosses the end of one chunk is read whole with the next,
and so is a line, so nothing is lost or doubled. A line's time is its first start bit, which capture puts on the
PPK2's timeline. A byte with a low stop bit (the board lost power, a break, the wrong speed) is counted and dropped.
The tests check it against sigrok's own `uart` decoder. The speed needs at least 4 samples per bit (the default
4 MHz goes to 921600 baud with room to spare); a faster one shows in the module's health. Decoding costs about 2 %
of a core on a quiet line and 10 % on one that's busy all the time at 115200 baud.

Settings → Modules → Logic analyzer → Health shows the UART's state; `GET /api/modules/analyzer/status` has its
counts (bytes, lines or frames sent, framing errors).
