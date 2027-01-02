<p align="center"><img src="docs/img/logo.svg" width="96" alt=""></p>

# Inspector Watt

**An AI detective for your firmware's power use, on the Nordic PPK2.**

Measure how much power a battery-powered sensor really uses, and why. A Nordic **PPK2** powers the
sensor and measures its current 100,000 times a second, while the sensor's debug **UART** (serial log) is
recorded on the same timeline. You see every wake-up next to the log lines that explain it, from a short
look to a week-long soak test.

And you don't have to do the detective work alone: AI agents such as Claude Code can read the same
measurements through MCP. With your permission they can also switch the sensor's power, record, and flash
new firmware from PlatformIO, so an agent can change the firmware, measure the result and try again.

![Live view: current and serial log](docs/img/live.png)

**What you can do**

- **Live:** watch the current and the serial log as they happen, switch the sensor's power and voltage,
  record, or save the last few minutes afterwards.
- **Sessions:** record in full detail or as a long, compact soak test. Zoom from days down to 10 µs,
  search the log and see unexpected gaps.
- **Phases and cycles:** log lines split each wake-up into phases (boot, measure, connect, upload, sleep),
  with the charge of each phase. Name kinds of cycles (measure only, upload...) and get the average of each.
  Print a few [plain log lines](docs/firmware-logging.md) and the Default profile finds them with no setup.
- **Findings:** what stands out in a session, in a sentence each: the phase that takes the most charge, unexpected
  resets, warnings that keep coming back, a sleep current that changed. Add your own to a piece of the line.
- **Battery life:** an estimate from the real mix of wake-ups, with what-ifs (another sleep time, a phase
  left out, upload every N wakes).
- **Compare:** two cycles on top of each other, from one session or two (e.g. before and after a
  firmware change), with per-phase differences and both serial logs.
- **Battery emulation:** the PPK2 behaves like a draining battery, to see what the sensor does when it
  runs low.
- **Agents:** AI agents such as Claude Code analyse your sessions through MCP, and with hardware control
  switched on (off by default, asked for every call) power-cycle, record and use the sensor's USB console.
- **Flashing:** PlatformIO, ESP-IDF or any other build on the network sends its firmware to the tracker,
  which flashes the sensor over its own USB while the PPK2 keeps powering it. PlatformIO can also upload to
  the tracker as if it were an Arduino OTA device.

| Session | Compare |
|---|---|
| ![Session page](docs/img/session.png) | ![Compare two cycles](docs/img/compare.png) |

Screenshots: the built-in simulator.

---

- [Requirements](#requirements)
- [Install](#install)
- [Using it](#using-it)
- [Agents (MCP)](#agents-mcp)
- [Flashing firmware](#flashing-firmware)
- [Operations: update, backup, move, troubleshoot](#operations)
- [Development](#development)
- [Reference](#reference)
- [License](#license)

## Requirements

**Hardware**

- A **Nordic Power Profiler Kit II** (PPK2), used as the power supply ("source mode") for the sensor. Without one
  you get the logs and buses, live and recorded, with phases and cycle times.
- A **USB-to-UART adapter** on the sensor's debug serial port: CH340, CH343, CP210x, FTDI or another one, at 3.3 V.
  Or the [logic analyzer](modules/analyzer/README.md) reads that pin, or the log comes over the board's own USB.
- The sensor board (the "device under test"). On this bench: a Seeed XIAO ESP32-C6 powered through its battery
  pins (see [Hardware notes](#hardware-notes)).
- Optional: the sensor's **own USB port**, through an adapter that **blocks the 5 V** (data lines and ground
  only), for its USB console and [flashing firmware](#flashing-firmware). A third free USB port.

**The computer it runs on**

- **x86-64 Linux**, always on. A cheap mini PC is enough: Intel N100/N150 or better, **8 GB RAM**, an
  **SSD** (not eMMC, not an SD card), two free USB ports (no hub) and wired Ethernet. Measured on an
  N150: capture uses about 20 % of one core at 100 kS/s, all services together about 700 MB RAM.
- A Raspberry Pi 4/5 (4 GB, 64-bit OS, USB SSD) should work but is untested. A Pi 3 or Zero is too small.
- Disk: a detail recording takes about **0.7–0.8 GB per hour**; a 1-day soak about 0.5 GB.
- **Docker** with the compose plugin. Linux only: Docker Desktop on Windows and macOS runs in a virtual
  machine that doesn't get the USB devices by itself.

## Install

You need Docker, one compose file and, once, a script that gives your user access to the instruments on USB. The images
are published for amd64 and arm64. (To change the code, see [Development](#development): that starts with a clone.)

1. **Docker**, if not installed yet:
   - Debian / Ubuntu: follow docs.docker.com/engine/install, or use your distribution's packages (`docker.io` and
     `docker-compose-v2`)
   - Fedora: install `docker-ce` from Docker's repository (docs.docker.com/engine/install/fedora)
   - Bazzite / Fedora Atomic (layered):
     ```
     sudo curl -fsSL https://download.docker.com/linux/fedora/docker-ce.repo -o /etc/yum.repos.d/docker-ce.repo
     sudo rpm-ostree install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
     systemctl reboot
     grep -q '^docker:' /etc/group || grep '^docker:' /usr/lib/group | sudo tee -a /etc/group
     ```

   Then, on all of them:
   ```
   sudo systemctl enable --now docker
   sudo usermod -aG docker $USER      # log out and in again
   ```

2. **The compose file and the setup script**, in a folder of their own on the PC the instruments are plugged into. Both
   come with the web image, so they fit the version you run:
   ```
   mkdir -p inspector-watt/data && cd inspector-watt
   docker run --rm ghcr.io/mcpijnappel/inspector-watt-web cat /files/compose.yaml > compose.yaml
   docker run --rm ghcr.io/mcpijnappel/inspector-watt-web cat /files/setup.sh > setup.sh
   ```
   Make the `data` folder yourself, as above: the containers run as your user and write in it. They run as user id 1000;
   if `id -u` or `id -g` shows something else, put `UID=` and `GID=` with your ids in a file `.env` next to `compose.yaml`.

3. **USB access**, once. Read the script first, it runs as root:
   ```
   less setup.sh
   sudo sh setup.sh
   ```
   It writes one udev rule file, says so before it does, and downloads nothing. It knows the PPK2, ESP32 and RP2 boards,
   FX2 logic analyzers and the common UART adapters. Unplug the instruments and plug them in again after.
   - `sh setup.sh check` shows what is plugged in and whether you may open it.
   - Another UART adapter: `sudo sh setup.sh add 0403:6015` (its USB ids, as `check` shows them).
   - A **headless PC** (nobody logged in at a desktop): it gives access to the user who ran `sudo`, or
     `--headless=NAME`. On a desktop PC the one who is logged in gets it.
   - `--dry-run` only says what it would do; `sudo sh setup.sh remove` undoes it.
   - **Restart and shut down from the app** (optional, its own command): `sudo sh setup.sh power`. It installs a small
     helper with two systemd units: the app leaves a request in `/run/inspector-watt`, the helper takes it and runs
     `systemctl poweroff` or `reboot`. The containers get no extra rights. A Raspberry Pi then never has to be
     unplugged while it writes. `sudo sh setup.sh power remove` undoes it; `sh setup.sh print power` shows what it writes.
   - **Backups to an NFS share or a USB disk** (optional; a network share over SMB is set up in the app instead, with
     nothing to install): `sudo sh setup.sh share nfs SERVER:/PATH`, or `sudo sh setup.sh share usb LABEL=NAME` (or
     `UUID=…`, as `lsblk -f` shows). It writes a systemd mount and automount with `nofail` and a 30 s timeout: the share
     is mounted at `/mnt/inspector-watt/share` the first time the app looks in it (again after the NAS was away), and
     the app gets `/mnt/inspector-watt` (`BACKUP_DIR`). The app writes as user id 1000 (`UID`): export the NFS folder
     to this computer with `all_squash,anonuid=1000,anongid=1000` (or let a NAS user with that id own it). A FAT or
     exFAT disk is mounted as that user; on ext4 it makes a folder `inspector-watt` of that user's.
     `sudo sh setup.sh share remove` undoes it (the files stay); `sh setup.sh print share nfs …` shows what it writes.

4. **Start** it:
   ```
   docker compose up -d
   ```
   Open **http://localhost:8080**. A new install asks *What is on your bench?*, then goes through a guide for each
   instrument: plug in, access, wiring, a test. Later they are in **Settings › Instruments**.

5. **The logic analyzer** (optional) is a module, a container of its own. Put `COMPOSE_PROFILES=analyzer` in `.env` and
   run `docker compose up -d` again; its guide in Settings › Instruments does the rest.

6. **From a laptop or phone** (optional): put `WEB_BIND=0.0.0.0` in `.env` and run `docker compose up -d` again, then
   open `http://<this machine>:8080`. By default the web UI only listens on this machine.

> **No login.** Anyone who can reach the web port can switch the sensor's power, flash firmware and read
> the upload and agent tokens in Settings. The tokens keep agents and scripts in line; they don't keep people
> out. Only open it up on a network you trust (or use an SSH tunnel).

Where this README says `./dc` (a small script in the repository), use `docker compose` with the stand-alone file. In a
clone of the repository use `./dc`: it always runs from the project's real path. (On Bazzite `/home` links to `/var/home`;
compose sees the two spellings as different projects and restarts containers, so with the stand-alone file always `cd` to
the same spelling.)

## Using it

### Live

The control strip at the top: **power** on/off and voltage, **Live / Pause**, **Record** and **Save...**.
The cards show the current now, the average of the visible window, a battery-life estimate and lost
samples. Drag across the chart to select a range; click a log line to put the cursor there. The log
filter **W+** shows warnings and errors, **E** only errors.

Dragging pauses the view. **Back to live** (above the chart, or in the control strip) goes on from now, and so does the
selection's **×** or the Escape key. If you had pressed Pause yourself, zoomed in, or the board is off, × and Escape only
clear the selection. **Reset** next to the lost count starts it again from now, for every browser: measuring simply runs
on, and a recording keeps its own gaps.

Not recording, but something interesting just happened? **Save...** stores the last 1, 2 or 5 minutes (or
a selected range) as a session: the live buffer keeps the last 5 minutes at full resolution.

The sensor is switched off by itself when nothing records and no browser has the app open for 10 minutes
(change it in Settings → Measurement & safety; 0 = never), so a forgotten board doesn't keep running.

### Recording

**Record** → pick a preset or set it up:

- **Detail:** every sample is kept (Parquet files, 1 per minute). About 0.7 GB/hour while the sensor is
  busy. Values are rounded to 12 significant bits (error ≤ 0.012 %); 23 bits (Settings → Measurement & safety →
  Raw precision) keeps them lossless (about 1.1 GB/h).
- **Soak:** for long runs. 10 ms summaries for the whole run; full-rate data only around each wake-up
  (current above the wake threshold, plus a margin before and after), optionally a rolling full-rate
  buffer of the last hours.

If the PPK2 drops out, stops sending (2 s watchdog), measuring is switched off or the capture service restarts
during a session, the session continues, also while the PPK2 is away: the part without current is stored as a
**gap** (with the reason), log lines keep their place, and the board gets back the voltage and power it had before,
also when the session sets none itself (switching measuring off and on doesn't touch the power). A board that was off
stays off, and so does one you switch off while the PPK2 is away. When the power can't be restored (it isn't known whether the board was on,
another board is on the bench, the limit is lower now, or restoring is off for this recording), Live and the bench menu
say so and the session gets a `dut_not_restored` event. The same goes for a computer that was suspended. The average
current is over the time that was measured, not over the gaps. If the database is briefly unreachable, data waits in memory (up to 1 hour) or on disk
(`data/spool/`) and is written later.

### Sessions, phases and cycles

The session page shows the whole session at the top and a detailed chart with the serial log below. The
**Time** view scrolls through the session; the **Cycles** view steps from wake-up to wake-up.

**Phase rules** (the project's **Phases** tab, or **More** on the session page) turn log lines into phases. A project
has its own rules, copied from a preset in **Library › Phase profiles**, and all its sessions are read with them. The
**Default** preset needs no setup when the firmware prints `Measuring`, `Connecting…`, `Uploading…` and
`Going to deep sleep…` at the start of those phases: see [Logging for Inspector Watt](docs/firmware-logging.md),
which you can also hand to a coding agent. A cycle
begins at each line that matches the first rule; the next rules mark where the next phases begin (text
or regular expression). A rule that doesn't match in a cycle is "not seen" there. Each phase gets its
duration, average current and charge; a boundary can snap to the nearest current step, since log lines
arrive 1–2 ms after the work they describe. The phase table unfolds a **spread** per phase over all cycles,
with the typical and unusual ones and links to compare them.

**Cycle types** (*Edit types...* in the cycle menu): not every wake-up does the same work, so the rules can
name kinds of cycles.

- A type **begins** at a phase and runs until the next begin, or until its **end** phase (stop before it,
  or include it: then it's a stretch of a cycle, such as Connect + upload).
- **Must have** / **Excluded** keep only the cycles with or without a phase.
- Examples (in the Default preset): *Measure only* = begin Boot, exclude Connect. *Upload to upload* =
  begin Connect (a period spanning several wake-ups).
- The cycle menu steps through one type and the phase table averages it. A cycle counts when it ended and
  its data is complete; it doesn't need every phase.

**Findings** are next to the chart, each with a number that is also above the line; click one to go there. The app finds:

- unexpected resets, and the phase that takes the most charge;
- errors and warnings that came three times or more (the three most frequent);
- a sleep current at least 10 % (and 1 µA) different from the session before it in which the same controller slept.

They say what was measured, not why. To add your own, drag over the line and choose **Add finding**, or press **+ Add** and
then pick the piece. *Hide* removes one of the app's from that session only. Your own are part of the session: they go along
in an export, a backup and the archive. The first finding is under the session's name in the Sessions list, and the
Overview shows them in the block of their phase.

**Battery life** uses the real mix of wake-ups, with what-ifs: another sleep time, a phase left out, a
type every N wakes, or another battery.

**Export and import.** **Export** under **More** on a session's page (or the download icon in the Sessions list) downloads the whole
recording as one `.zip`: its full-rate files, summaries, logs, bus messages, events, and the names of its project,
revision and board. **Import…** in the Sessions list adds such a file to this tracker or another one, under a new
number, with the project, revision and board of the same names (else under Scratch). Neither runs during a recording.
The format is in [Recording bundle](docs/bundle.md).

### Compare

**Compare** (or *Compare...* on a session page) puts two cycles on top of each other: A in orange, B in
blue, from the same session or two different ones.

- The **type menu** next to the title picks the kind of cycle; both sides step through that type (‹ ›).
- **Align on** the cycle start, a phase, a current level or a log line; fine-tune B with − / + or the
  ← / → keys.
- **Show** the awake part, the whole cycle, one phase or a stretch.
- **These cycles / Session averages** switches between the two cycles and the averages of both sessions.
  The table shows the difference per phase.
- The serial logs below: **Merged** or **Side by side**, optionally only the lines that differ.

### Battery emulation

Record → *other settings* → Supply: **Battery emulation**. The PPK2 output follows a draining battery
instead of a fixed voltage.

- **Chemistries** (approximate rest-voltage curves per cell): LiPo (4.20 → 3.00 V), LiPo HV (4.35 V),
  LiFePO4 (flat 3.2–3.3 V), Li-SOCl2 (flat 3.6 V primary cell), alkaline and NiMH AA (e.g. Eneloop,
  IKEA LADDA; 2–4 cells). Packs above the voltage limit start at a lower charge; the form picks it.
- **Drain** by the measured charge (with a speed-up: 1000 mAh at 50× is empty after 20 mAh of real use), or
  a straight time sweep to the cutoff.
- **At the cutoff:** *protect* switches the sensor off and stops, like a protection circuit; *hunt* keeps
  lowering the voltage to a floor to find the brown-out, then stops.
- Sag under load isn't emulated (the PPK2 can't follow millisecond peaks); a small resistor in series
  (0.2–1 Ω) gives a real one. The session page shows the voltage over time.

### Projects

Everything lives in a **project** (its name, on top, switches between them): one sensor node each, across its life.

- A project has **hardware revisions** (Rev A on breakouts, Rev B on a carrier PCB, …): one is current, old ones
  stay, a retired one stays readable with its sessions but can't go on the bench. A new revision starts as a copy
  of another (controllers, parts, power design, pin map, settings).
- **Setting one up is guided.** *New project* asks for a name, then a guide walks through the board and its battery,
  sensors, power rails, pins, logs and buses, phase rules, firmware upload and a first recording, each step with
  the real panel; any step can be skipped, and you can leave and come back. A *new revision* first asks what
  changed, with a card beside the steps that lists what the revision before has (controllers, parts, pins, power,
  firmware and logs), walks through only those parts (each stays open until *Done* or *Skip*), and ends with the
  differences against it (replaced, moved, added, removed). While something is open, the Overview's *Setup* panel says what is missing and what you
  lose by it ("no battery set, so no battery life").
- A revision has **controllers**: the real boards ("C6 #1"), each a dev board, module or bare chip from the
  controller library, with its power input, default voltage and a **voltage limit that the capture service
  enforces** (at most the input's highest voltage, never above the tracker's own limit). A revision on a bare chip
  or module has one controller (its power input is set on the revision); one on dev boards may have several.
- A revision has **sensors**: the parts list, each with a role (what it measures), the chip from the sensor library
  (or a plain part such as a soil probe) and where it sits (I2C main bus or switch port and address, SPI, no bus).
  Against the revision before, a part shows as replaced, moved or removed; two chips at one I2C address are flagged.
- A revision has a **power design** (Hardware › Power): the rails your PCB makes from the board's (an LDO making
  1V8 from 3V3, with the power part from the sensor library) and the rail each I2C bus is pulled up to, with a row for
  a switch port that has its own pull-ups. The board's own rails come from the controller library (its power inputs,
  its 3V3; a battery input without a lowest voltage counts as a LiPo, 3.0 V). In the parts list each part says which
  rail it's on (and a chip with its own I/O supply, its VDDIO), a level shifter sits on I2C without an address with
  parts behind it, and a part on a breakout can take the breakout's own ranges. The panel shows a power tree (input →
  3V3 → your rails → parts) or an I2C tree (the controller's pins → bus → switch port → part), Power | I2C
  remembered per browser, and checks it per board from the libraries' datasheet voltages: a part's supply and I/O
  supply against its rail (a battery at both ends), I2C pins pulled up too high for what they take or too low to read
  high, a converter's input, headroom and output, a level shifter's sides, the controller's own pins against each
  bus. A part without a rail is assumed on 3V3 (said as a note). Each warning says where it's mended (Fix in Sensors,
  Fix in Power) and can be marked fine with a reason; it comes back when the part's rails or place change. Checked
  from the design only, nothing measured.
- A revision has a **pin map**: what each pin does in this hardware design (SDA on D4, Log TX on D6, sensor power on
  D8), by the pin's name, so every controller of the revision shares it; the GPIO behind a pin comes per board from
  the controller library. It's checked per board: a pin used twice, a strapping, flash or USB pin, a pin the board's
  own parts use, an analog input without ADC, a wake interrupt on a pin that can't wake, a pin the board lacks, I2C
  parts but no SDA or SCL. Uses can be bus lines (I2C, SPI, UART, I2S, CAN), plain pins, PWM out or pulse in. An
  I2C, SPI or UART use has a bus number (1 unless the board has two buses), and an I2C part picks its bus once there
  are two; the checks go per bus (bus 2 has SDA but no SCL). From the chip's feature list: more PWM outputs or buses
  than the chip has (only where the datasheet's count is clear), and on a chip where a peripheral goes on one of a few
  pins (RP2040, STM32, SAMD21, RA4M1) a pin that can't do its use, one bus split over two blocks (I2C0 and I2C1) and
  two PWM outputs on one slice; on the nRF54, clock lines off a clock pin. The editor's pin picker greys the pins that
  can't. A warning can be marked fine with a reason; it comes back when the pin changes. Against
  the revision before, a use shows as moved, new or gone. A carrier PCB also lists its **outside points**:
  connector pins and test points (J1-3, TP1) and what each carries (a use, 3V3, GND or a name); one whose signal no
  pin carries is flagged. A dev board on its own has none: its pins are the points. A module or chip on a custom
  PCB is drawn in two levels, its pins on the left and the points that carry them on the right.
- With the logic analyzer, its guide's *Wire it* step lists the **clips** for the board on the bench: per channel
  (ch 0 to ch 7, the analyzer's own settings: the same for every board) the signal, where the clip goes (the
  revision's outside point for it, else the pin) and what it reads now. Another board, or a pin map that puts a
  signal elsewhere, says which clips to move ("ch 1 (SDA) from D4 to J1-3") in the bench menu and on Live, until
  *Moved* or the bus decodes from the new place. Nothing is blocked. A recording keeps where each clip went.
- **Settings** (wake threshold, log speed, stream uses) are the project's; a revision and then a controller can
  override them. A controller's details say where a value comes from.
- The **Phases** tab: the phase rules and cycle types, edited next to a session's log and tried on it. *Load a preset*
  replaces them with a copy from the Library, *Save to the library* makes a preset of them. A revision follows the
  project's rules unless you give it its own. The measurements never change, only how they are read.
- A project lists its **batteries**, one of them the default; a revision can pick another. Live, the Overview and the
  session pages estimate battery life with the revision's battery.
- The **Hardware** tab: the revisions (current on top) and the batteries; per revision its battery, controllers, pins
  (drawn where they sit on the board, or a table), logs and buses, and sensors (with the analyzer: whether each
  answered, and its last readings).
- The **bench menu** behind the bench chip ("Garden node · C6 #1") picks the controller being measured: a powered board is
  switched off first, it's refused while recording, and the new limit applies at once. Sessions remember project,
  revision and controller, and keep the settings used in `config.bench`.
- The **Overview** tab opens with the days on a charge, and a block per phase as big as the charge it uses. *If it wakes
  every* shows what waking less often does to both.
  - The days come from the newest finished session in which the board woke and slept, or from one you pick with *Use
    another session…*. A session counts as one with sleep when the board slept in at least half of its complete wakes.
    One without counts only when there is no other, and the page says so. Without phase rules, or without a complete wake
    in any session, the days come from the average of the whole recording. With more than one controller measured you
    switch between them.
  - Without a battery it opens with the average current, and the days for the battery sizes in the Library.
  - *Battery life per firmware* compares the versions a controller ran. A session's version comes from its log (a line
    like `firmware version: 1.4.2` or ESP-IDF's `App version: 1.4.2`), else from what the tracker flashed. A version
    without a session with sleep says so instead of showing a bar.
  - Below: the board on the bench with Record and Open Live, what is open in the setup, the latest sessions, every
    controller's numbers, and the notes.

### Library

**Library** in the menu: what every project picks from.

- **Controllers:** the controller library (MCUs, modules, dev boards with their pinouts).
- **Chips and sensors:** the sensor library (with the logic analyzer).
- **Phase profiles:** presets of phase rules and cycle types. *Use in a project…* copies one over a project's rules;
  editing or deleting a preset changes no project.
- **Batteries:** battery sizes, offered in a project's *Add a battery* and in a session's what-if.

### Settings

**Settings** in the menu:

- **Measurement & safety:** idle power-off, spike filter (smooths the PPK2's range-switch spikes), record presets.
- **Instruments:** what is on this bench, one line each, with a guide per instrument: its live state, its port, wiring
  and a test. Taking one off or giving it another port applies at once, without a restart; not while recording or
  flashing, and the PPK2 not while it powers the board (or may). Its red chip leads to the guide.
- **Firmware upload:** uploads, a token per board, the build setup.
- **Modules:** the logic analyzer and other extras.
- **Storage:** disk space and data per session.
- **Backups:** where backups and the archive go: a network share (SMB: server, share, folder, user, password) or a
  folder on this computer (an NFS share or USB disk, `sudo sh setup.sh share`). **Test** writes, reads and deletes a
  test file there and shows the SMB version, encryption, free space and speed. The app speaks SMB itself (SMB3 only,
  encrypted when the NAS offers it), so nothing is mounted for it. Give it a NAS user that can only reach that folder.
  The password is kept in `data/secrets/` (only the app's user may read it), never in the database, never shown again
  and never logged. Every install writes only in its own folder `inspector-watt/<its name>/` on the share (with an
  `install.json` that says whose it is), never in another install's; it may read any of them.
  **Back up to the share** (a switch) writes a settings snapshot and one bundle per recording (`docs/bundle.md`),
  after each recording, on a schedule, before an update or a restart, and with **Back up now**. It waits while a
  recording runs, never takes Scratch recordings, and keeps a deleted recording's copy in the share's bin for a day (to undo it).
  **Last runs** shows each run, and problems show as chips on every page. **Archive when the disk runs low** (its
  own switch, with or without backup) moves the oldest recordings' full-rate files to the share when free space drops
  below a set amount; their summaries, logs and phases stay, and zooming below 10 ms reads from the share. Also by
  hand (a recording's page, ticked rows in Sessions, next to the disk warning), and **Fetch back all**. Never the
  running recording, Scratch, or one pinned to stay. How it works: `docs/backups.md`.
- **Agents (MCP):** see below.
- **System health:** services, this computer (power on a Raspberry Pi, CPU slowed, temperature, disk left), PPK2 stream
  counters (lost samples, gaps, clock drift), UART, live buffer. A problem with the computer that needs you (a better
  power supply, air, disk space) also shows as a chip on every page while it lasts, an urgent one as a banner, and a
  recording it happened during keeps a mark. **Restart…** and **Shut down…** (also under **More** in the menu) stop a
  running recording (saved as it is) and switch the board's power off first; refused while firmware is flashing. They
  need `sudo sh setup.sh power` once on the computer (until then they show that command). People only, never agents.

## Agents (MCP)

The `mcp` service lets AI agents (Claude Code, other MCP clients) list and analyse sessions, search the
serial log, summarise cycles, estimate battery life, look at the live measurement, read the board's USB console
and recent firmware uploads, and edit phase rules and cycle types. Deleting sessions and hardware control are off unless you switch
it on (below). It never flashes firmware and can't see the upload tokens.

- This machine: `claude mcp add --transport http inspector-watt http://localhost:8300/mcp`
- Other machines on the network: switch it on in **Settings → Agents** and copy the command shown there
  (`... http://<tracker>:8080/mcp --header "Authorization: Bearer <token>"`).

Tools: `list_sessions`, `get_session`, `range_stats`, `current_over_time`, `search_log`, `list_events`,
`cycle_summary`, `get_cycle`, `battery_life`, `live_status`, `live_window`, `usb_console_lines`,
`list_uploads`, `list_profiles`, `test_phase_rules`, `test_cycle_types`, `save_profile`, `controllers_list`,
`controller_get`, `project_list`, `project_get`, `project_sensors`, `pin_map`, `rail_map`, `chips_list`, `chip_get`, `bus_decode`, `session_bus`. Units: A, C, seconds since the session start.

**Sensor library** (Library → Chips and sensors): chip tables shared by every board, one
entry per bus a chip talks on (I2C addresses, or SPI's read/write bit), each with its own registers or commands and
formulas that turn bytes into readings, so the logic analyzer's Bus panel can name what it decodes. A project revision lists its chips on the project's
Hardware tab. Filter the list by bus, what a chip measures (fixed tags: temperature, humidity, light, current, …), type, who
made it or whether a project uses it; add and edit chips in a form (formulas are
checked as you type) or as JSON, and import or export a chip as a JSON file. The built-in tables (29 common chips)
were checked against the datasheet each one names; change one and it's yours, with *Back to built in* to undo that.
With *Agents may edit the library* on (Settings → Agents, off by default), agents can also use
`chip_save` (e.g. a table from a datasheet), `set_project_sensors` (a revision's parts, and which rail each is on),
`set_pin_map` (a revision's pin map and its outside points, e.g. from the firmware's pin definitions; never the
analyzer's channels) and `set_rail_map` (a revision's own rails and I2C pull-ups, e.g. from the schematic); what they
save is marked *not checked* until you check it. Only you mark a voltage warning fine. Agents can't check, restore or delete tables.

**Controller library** (Library → Controllers): MCUs (bare chips) with every GPIO and what it can do
(ADC channel, wakes from deep sleep, strapping, USB, JTAG, flash/PSRAM, …), the modules built on them with their
pads, and dev boards built on a module or a bare chip: pin → GPIO with the label and default bus printed next to
it, power inputs with the maker's range (battery pads, 5V, 3V3), USB ports (the chip's own USB or a bridge, whether
it needs 5 V), how it's flashed (esp32, rp2 or *no flash yet*: its chip's, unless the board sets its own) and its onboard parts (LEDs, buttons, RF switch,
sensors with their chip from the chip library). Built in: every Seeed XIAO (with the Sense and Plus versions), the
plain Espressif DevKits and the modules they use, and the Raspberry Pi Pico, Pico W, Pico 2 and Pico 2 W, each
taken from the maker's pinout page or datasheet (linked on the entry) and counted as checked. A dev board's pins
show as a drawing (where each pin sits on the board; tap one for its GPIO) or as the table, with a *Drawing | Table*
switch this browser remembers. The drawing comes from the footprint's name (XIAO, XIAO Plus, Pico, each DevKit),
so an edited or copied board keeps it, or from the entry's own `layout`. *Add dev board*
copies one (Form or JSON); a changed built-in can go *Back to built in*, and built-ins can't be deleted. Agents read
it with `controllers_list` / `controller_get`, and with the library switch on add or fill entries with
`controller_save` (marked *not checked*). The library is the base for projects: a project's controller (a real
board) points at one of its entries.

**Deleting sessions** (Settings → Agents → *Agents may ask to delete sessions*, off by default, separate from hardware
control) adds `delete_sessions`: up to 50 session ids at once. The agent only asks: a banner in the web UI names each
session with its size, and nothing goes until you press *Delete*. That yes is for that list only; the next request asks
again, and one nobody answers in 2 minutes deletes nothing. A session that's still recording is refused. The agent hears
which sessions went, how much disk space their files took, and what stayed and why.

**Hardware control** (Settings → Agents, off by default) adds `dut_power`, `power_cycle`, `set_voltage`, `measuring`,
`start_recording`, `stop_recording`, `save_live_range`, `usb_console`, `usb_key` and `usb_send`. Three locks:

1. The switch. Off: the tools aren't listed and refuse to run; switching it off ends every allowed session.
2. A one-time allow per agent session. The first hardware call waits (up to 2 minutes) for a banner in the web
   UI: *Allow for this session* or *Deny*. The allow belongs to that MCP connection (its `Mcp-Session-Id`), so
   a new Claude Code session, `/mcp` reconnect or MCP service restart asks again. It ends after 8 h at the
   latest; the *Agent control* chip revokes it. A deny holds for 5 minutes.
3. Every hardware tool carries `_meta["anthropic/requiresUserInteraction"]`: Claude Code asks you before every
   call, in every permission mode (auto and bypassPermissions too), never offers "don't ask again", and
   refuses it in `dontAsk` / headless runs. Other MCP clients ignore this; for them the session allow is the
   check.

Every hardware action is logged (Settings → Agents → Recent agent actions). The capture limits still hold
(device voltage limit, voltage set before power-on). This guards the MCP tools only: the web UI and its API
are open to anyone on your network, so an agent with shell and network access could call them directly.
Firmware uploads by an agent go through PlatformIO and its token (see below); to keep auto mode from running
them, add an ask rule such as `"ask": ["Bash(pio run *upload*)"]` to the firmware project's
`.claude/settings.json`.

## Flashing firmware

With the sensor's own USB port connected (5 V blocked, see [Requirements](#requirements)), a build on any
machine on the network goes to the tracker, which flashes it with esptool (ESP32) or picotool (RP2040 /
RP2350, [below](#rp2040--rp2350)). The PPK2 keeps powering an ESP32 sensor the whole time.

Every way needs an **upload token**, and **each board has its own**: the project's Hardware tab
and Settings → Firmware upload show it (Copy / New). The token says which board the upload is for, so use
one PlatformIO environment per board. The tracker checks that the build's chip fits that board (the
library's MCU). If that board isn't the one on the bench, the tracker asks "switch the bench to it?" (that
powers the board on the bench off) in the web UI and in the terminal running the upload. Switching needs
the recording stopped, so with a recording running, the recording question comes first. Nobody answering
within 5 minutes means refused. A retired revision's tokens don't work. Settings → Firmware upload shows
each setup below per board, with this tracker's address and the board's token filled in. Once flashed,
the board remembers the firmware (project, env, version, git), and new sessions on it store that version.

**PlatformIO.** Put [`tools/pst_flash.py`](tools/pst_flash.py) next to `platformio.ini` (or download it from
Settings → Firmware upload), add an environment and run `pio run -e xiao_c6_tracker -t upload`:
```ini
[env:xiao_c6_tracker]
extends = env:seeed_xiao_esp32c6
upload_protocol = custom
extra_scripts = post:pst_flash.py
custom_tracker_url = http://<tracker>:8080
custom_tracker_token = <this board's upload token>
; custom_tracker_switch_bench = ask    ; yes | no | ask, when this board isn't the one on the bench
; custom_tracker_on_recording = ask    ; ask | keep | stop | after | cancel
; custom_tracker_when_asleep = wait    ; wait | always | cycle (default: Settings → Firmware upload)
; custom_tracker_full_flash = yes      ; write every image, also those already on the board
```

**PlatformIO over Arduino OTA**, no script: the tracker answers like an ESP32 running ArduinoOTA (UDP
3232, on the address `WEB_BIND` opens, or `OTA_BIND`) and flashes what it receives over USB.
```ini
[env:xiao_c6_ota]
extends = env:seeed_xiao_esp32c6
upload_protocol = espota
upload_port = <tracker address>
upload_flags = --auth=<this board's upload token>
```
Only the app goes over OTA: the tracker reads the partition table from the chip, writes the app into the
factory partition (else `ota_0`) and erases otadata so it boots. The password says which board it is; a
running recording, and switching the bench to that board, are asked about in the web UI only. It works on the local network, not through a reverse proxy, and the uploading machine must
accept the tracker's TCP connection back (a firewall may block it). A refused upload (not an app image,
another flash running) fails at once; one that's accepted but fails while flashing ends after espota's
5-minute wait with "No response from device".

**ESP-IDF, arduino-cli and anything else**, with the same `pst_flash.py` as a command (Python 3.8+, no
packages):
```sh
export PST_URL=http://<tracker>:8080 PST_FLASH_TOKEN=<the board's upload token>   # or --token
idf.py build && python pst_flash.py build/        # ESP-IDF: flasher_args.json + project_description.json
python pst_flash.py build/esp32.esp32.XIAO_ESP32C6/   # arduino-cli compile --export-binaries
python pst_flash.py firmware.merged.bin           # esptool merge-bin, espflash save-image --merge
python pst_flash.py firmware.bin                  # an app image alone: placed like an OTA upload
python pst_flash.py 0x0 boot.bin 0x8000 partitions.bin 0x10000 app.bin
python pst_flash.py --help                        # --token, --switch-bench, --chip, --on-recording, --when-asleep, --full-flash, --power, --dry-run
```
The chip comes from the build or the image header. A merged image is split along its own partition table
(bootloader, partition table, the partitions that hold data), so the erased gaps in it don't wipe the
board's NVS (its saved settings). Version and project name come from the app image when the build doesn't
say.

What happens:

- **Sensor asleep** (its USB port disappears in deep sleep): by default the upload waits for its next wake
  (its sleep cycle stays as it is) and power-cycles it with the PPK2 if it hasn't woken after 90 s. Or it
  always waits (never power-cycles), or it power-cycles it right away. Set in Settings → Firmware upload, or
  per upload (`custom_tracker_when_asleep`, `--when-asleep`). While it waits, the banner can power-cycle it
  now or cancel. Power-cycling needs the PPK2 voltage set by the tracker (switch the board on once).
- **Recording running:** the upload asks (in the terminal, or answer in the web UI): keep recording and mark
  the flash as a `flash` event, stop the recording first, flash when the recording stops, or cancel.
  `custom_tracker_on_recording` / `--on-recording` can answer up front. "After" queues it: the upload command
  ends right away and the tracker flashes when the recording stops. Resets during and just after a marked
  flash don't count as unexpected resets.
- An upload that's still waiting (for an answer, the recording or a wake) can be cancelled in the banner,
  and a newer upload replaces it. One that's flashing refuses new uploads until it's done.
- **Images already on the board aren't written again** (esptool `--skip-flashed` compares checksums
  first, whoever flashed it): usually the bootloader and partition table, or the whole build when it's
  unchanged. A rebuild of the same code often isn't byte-for-byte the same (build timestamps in the code).
  `custom_tracker_full_flash = yes` / `--full-flash` writes everything.
- If esptool fails, the sensor is power-cycled and it's tried once more.

In the web UI: the bench menu's **Board USB** shows the port (asleep, closed, console open, flashing), a
banner asks about a running recording and shows progress, the serial log has a **UART | USB** switch for
the console (a firmware key menu becomes buttons), and a flash shows on the charts and under a session's
Other events, with a *Compare before / after* link.

The USB port stays **closed** otherwise, and the link is suspended: the firmware sees no USB host and
deep-sleeps as if nothing were plugged in. Opening the USB console (`POST /api/device/usb/open
{"on": true}`) catches the firmware's boot menu on the next boot (`menu` in `GET /api/device/usb`; answer
with `POST /api/device/usb/key {"key": "n"}`) and keeps the sensor awake while it's open. After closing
it, the firmware notices within a sleep retry or two (~30 s here) and sleeps again. The first boot after a
flash still sees USB (esptool's reset keeps the link up). The MCP server can't flash or use the USB console.

Measured on the XIAO ESP32-C6: the port appears ~0.4 s after power-on; a 1.8 MB flash takes ~18 s
including the power-cycle; the same build again ~3 s (nothing written); reading the whole 4 MB flash (a
backup) takes ~20 s; over OTA the same 1.8 MB app arrives in ~1 s on the LAN. Writing only changed sectors (esptool `--diff-with`) was tried and dropped: even a
one-constant code change shifts almost the whole app (401 of ~444 sectors), so it saved nothing worth its
cost.

### RP2040 / RP2350

A Raspberry Pi Pico, XIAO RP2040 or any RP2040 / RP2350 board flashes over its own USB with picotool (in the
capture image). Its firmware needs USB serial (pico-sdk `stdio_usb`, arduino-pico `Serial`): the tracker
opens that port at 1200 baud, which restarts the board into its USB boot loader (BOOTSEL mode); picotool
then writes the UF2 (`--update`: sectors that already hold the same data aren't written), checks it and
starts it. A board already in BOOTSEL mode (blank, or BOOTSEL held while plugging it in) is flashed straight
away; firmware without USB serial needs that too.

By default such a board is on **USB power** (a plain cable, not on the PPK2): the upload doesn't touch the
PPK2, isn't asked about a running recording and doesn't mark it. Soldered to the PPK2 with the 5 V blocked
like an ESP32 sensor, set `custom_tracker_power = ppk2` / `--power ppk2` and it's woken and power-cycled like
one. Not measured on hardware yet.
```ini
[env:xiao_rp2040_tracker]
extends = env:seeed_xiao_rp2040   ; arduino-pico (platform raspberrypi); a Pico: env:pico
upload_protocol = custom
extra_scripts = post:pst_flash.py
custom_tracker_url = http://<tracker>:8080
```
```sh
python pst_flash.py build/blink.uf2                                # pico-sdk, or any .uf2
python pst_flash.py build/rp2040.rp2040.seeed_xiao_rp2040/         # arduino-cli compile --export-binaries
```
setup.sh's rules give RP boards `/dev/dut-usb` and let the capture service reach them in BOOTSEL mode
(`/dev/bus/usb`, mounted into the container): install it again after updating.

## Operations

### Update

```
docker compose pull
docker compose up -d
```
When the release notes or a guide say the compose file changed, get it again first (Install, step 2; your `.env` stays).
In a clone: `git pull`, `./dc pull`, `./dc up -d`. (Built from source: `git pull` and `./dc up -d --build`.) To stay on a version, set `IMAGE_TAG=1.2` in
`.env`. The api creates the database schema on the first start and applies changes when it starts; back up first
(below), since a change can drop old data (the serial logs moved to `log_lines`, and the old `uart_lines` table is
dropped, not converted). Rebuilding `capture` during a recording
leaves a gap of about 4 seconds in it; to update one service only: `./dc up -d --build --no-deps web`.

### Backup

Two things hold your data: the **database** (Docker volume `inspector-watt_pgdata`) and the
**full-rate files** in `./data` (or `DATA_DIR`).

```
./dc exec -T db pg_dump -U tracker -Fc tracker > backup-$(date +%F).dump   # database, a few minutes at most
rsync -a --exclude secrets/ data/ /path/to/backup/data/                    # full-rate files
```
`data/secrets/` holds the SMB password of Settings → Backups: leave it out, and type it again after a restore.
With **Settings → Backups** on, the settings and every recording (not Scratch) are on the share already
(`docs/backups.md`); the `pg_dump` above is still the one to make before an update that changes the database.
`pg_dump` warns about "circular foreign-key constraints" in TimescaleDB's own tables; that's expected.

### Restore from the backup share

With **Settings → Backups** on, a new install (a fresh Pi, a new SD card) gets everything back from the share:

1. [Install](#install) steps 1–3: Docker, the compose file and `setup.sh`, and `sudo sh setup.sh`.
2. For an NFS share or a USB disk, connect it as before (an SMB share needs nothing here):
   ```
   sudo sh setup.sh share nfs SERVER:/PATH
   ```
3. Start it, and open **http://localhost:8080**:
   ```
   docker compose up -d
   ```
4. **Settings → Backups:** pick the same share, type its login, Save and Test. The install name doesn't matter: the
   restore gives this install the old one's.
5. **Restore and import → Read the share**, then **Restore…** next to the old install's folder → **Everything** →
   **Restore**. Settings come first, then the recordings: whole ones from `recordings/`, archived ones as archived.
   It goes on by itself after a restart; recordings can start again once it's done.
6. Check Settings › Instruments (an adapter that's kept by its USB socket has to be picked again).

It also rolls the settings back (**Settings only**), brings back what's missing, and imports single recordings from
any install's folder, also one deleted today. See `docs/backups.md`, "Restore and import".

### Move to another machine, or restore a backup

To move just a few recordings, export them and import them on the other tracker (see [Sessions](#sessions-phases-and-cycles)).
With backups to a share, [Restore from the backup share](#restore-from-the-backup-share) does all of it. Without:

1. On the new machine: [Install](#install) steps 1–3. Copy `.env` (it holds settings and the first MCP
   token) and the `data/` folder over.
2. Start only the database (it starts empty) and restore into it:
   ```
   ./dc up -d db
   ./dc exec -T db psql -U tracker -d tracker -c "CREATE EXTENSION IF NOT EXISTS timescaledb;"
   ./dc exec -T db psql -U tracker -d tracker -c "SELECT timescaledb_pre_restore();"
   ./dc exec -T db pg_restore -U tracker -d tracker --clean --if-exists --no-owner < backup.dump
   ./dc exec -T db psql -U tracker -d tracker -c "SELECT timescaledb_post_restore();"
   ```
3. Start the rest: `./dc up -d` (or `./dc up -d --build` from source). Check
   Settings › Instruments (an adapter that's kept by its USB socket has to be picked again) and System health.

### Troubleshooting

| Problem | What to check |
|---|---|
| PPK2 or UART "not connected" | Its guide in Settings › Instruments says which step fails: not found, no access, or no data. `sh setup.sh check` on the PC shows the same from outside. After a replug the stream resumes by itself. |
| "Permission denied" on the port | Run `sudo sh setup.sh` (headless PC: with `--headless`), then replug. User id not 1000: set `UID`/`GID` in `.env`. |
| A ttyUSB adapter (FTDI, CP210x, CH340) "may not be opened by the container" | Your compose file is from before ttyUSB was allowed (major 188): get the new one and run `docker compose up -d`. |
| A CH340 or CP210x adapter doesn't show up at all | `brltty` (for braille displays) takes some of them: remove it if you don't use one. |
| "bind source path does not exist: …/data" | Make the folder next to `compose.yaml`: `mkdir data`. |
| Lost samples or gaps | Settings → System health. Plug the PPK2 straight into the computer (no hub, short cable) and keep heavy work off that machine. |
| An "Under-voltage" or "Power dropped" chip (Raspberry Pi) | The Pi's supply dropped below 4.63 V: it can freeze or lose USB devices. Use a 5.1 V / 3 A supply and a short, thick cable; check HATs and USB devices that draw from the Pi. |
| Board power shows "unknown" | Normal after the capture service restarted: it's known again after the next switch. The sensor keeps running. |
| A recording stops writing raw files or bus messages | The disk reached the free space to keep (Settings → Storage). Free space or delete old sessions. |
| "I2C SDA and SCL look swapped" | The analyzer's two I2C clips are the other way round than its settings say. Press *Swap in the settings*, or swap the clips. What was recorded before stays as it was decoded. |
| The log says a stretch is missing | Its source was away: the reason is in the row. An analyzer that keeps dropping off USB: another port or cable (`dmesg` says why). |
| Containers restart for no reason (Bazzite) | Run compose through `./dc`, not `docker compose` from `/home/...`. |
| Upload says "upload token missing or wrong" | Each board has its own token (Settings → Firmware upload): `custom_tracker_token`, `--token` or `PST_FLASH_TOKEN` must be one of them, of a revision that isn't retired. |
| Upload says "this upload is for esp32c3, but …'s chip is ESP32-C6" | The token belongs to another board than the build: use that board's env, or its token. |
| OTA upload stops at "Waiting for device..." | The tracker couldn't connect back to the uploading machine: allow incoming TCP from the tracker there (the port espota picks is random; `upload_flags = --host_port=...` fixes it). |
| Flash fails: "USB port didn't appear" | Settings › Instruments › Board USB, while the sensor is awake: is it found, and may it be opened? Check the adapter's cable. |
| Firmware thinks USB is connected with the console closed | Something else opens the port: usually ModemManager, which setup.sh's rules stop. |
| Agent on another machine gets "401" | Switch on Settings → Agents → *Other machines on the network* and use the token shown there. |

## Development

**From a clone:**
```
git clone https://github.com/mcpijnappel/inspector-watt.git && cd inspector-watt
cp .env.example .env               # optional: settings, see Reference
sudo sh host-setup/setup.sh        # USB access, once
./dc pull && ./dc up -d            # the published images, or build them here: ./dc up -d --build
```

**Simulator stack:** simulated PPK2 and sensor, separate ports and data, can run next to the real one:
```
WEB_PORT=8090 WEB_BIND=127.0.0.1 ./dc -p pst-sim --env-file sim.env up -d --build
```
Open http://localhost:8090. Use it for UI tests, so the real board isn't switched by accident.

Frontend with hot reload against the running stack (http://localhost:5173):
```
docker run --rm -it --network host -v "$PWD/frontend":/app:z -w /app node:22-alpine npm run dev
```

Tests (GitHub Actions runs the same on every push and pull request, and publishes the images from `main`
and version tags):
```
docker build --target test -t pst-capture-test capture && docker run --rm pst-capture-test
docker build --target test -t pst-api-test api && docker run --rm pst-api-test
docker build --target test -t pst-mcp-test mcp-server && docker run --rm pst-mcp-test
docker run --rm -v "$PWD/tools":/t:ro,z -w /t python:3.13-slim python -m unittest discover -s /t
docker run --rm -e THROWAWAY=1 -v "$PWD/host-setup":/h:ro,z python:3.13-slim python -m unittest discover -s /h
python3 host-setup/standalone.py --check
(cd frontend && docker run --rm -v "$PWD":/app:z -w /app node:22-alpine sh -c "npm run check && npm test")
```

**The stand-alone install.** `host-setup/compose.standalone.yaml` is made from `compose.yaml` and the modules' compose
files: after a change to one, run `python3 host-setup/standalone.py` (CI checks it). It and `host-setup/setup.sh` go into
the web image, as downloads (`/downloads/compose.yaml`, `/downloads/setup.sh`) and for the install (`/files/`), so a push
to `main` publishes them with the images; there is nothing else to upload.

## Reference

### How it fits together

```
capture (PPK2, serial sources, recorder) ──► TimescaleDB (sessions, 10 ms/1 s/1 min/1 h summaries, log lines, events, bus messages)
        │                                └──► ./data/sessions/<id>/<kind>/*.parquet (full-rate data)
        └── RAM buffer (last 5 min) ◄── api (:8000) ◄── web (:8080, Svelte + uPlot)
                                          ▲     ▲
                  modules (analyzer, …) ──┘     └── mcp (:8300, agents; via web /mcp on the network)
```

**Hardware → signals → uses.** The hardware on the bench (the PPK2, the UART adapter, the board's own USB, a
module such as the logic analyzer) gives signals: current, power, pins, serial streams and buses. Every signal is placed
on one timeline (serial lines ≈ 1–2 ms accuracy).

**Instruments and jobs.** Every instrument says what it provides, in one shape: `provides: [{kind, id, label}]`, kind
`serial`, `bus`, `pins`, `current`, `voltage` or `power` (which also says `can_switch` and `can_set`). Capture announces
the PPK2, the UART adapter and the board's USB (`capture/src/capture/instruments.py`), a module announces its own in its
manifest, and `GET /api/instruments` lists them all. What is provided fills the jobs on the bench: the **current meter**
(one or none), the **power** (one, or something else powers the board), the logs and buses, and the timeline. An
instrument the bench doesn't have isn't an error: its `state` is `none`. `failing` is only for one that's set up and not
working.

**What is on the bench, and its ports** (Settings › Instruments, `GET /api/setup`). `.env` (`PPK2_PORT`, `UART_PORT`,
`USB_PORT`) is the starting value; what's set in the web UI wins, per instrument, and applies without a restart. It's kept
in the setting `instruments` and by capture in `data/instruments.json` (capture starts before it can ask). A port that's
picked is kept by its adapter's USB ids and serial number (`usb:0403:6001:A50285BI:00`), so it survives a replug and
another adapter isn't taken for it; an adapter without a serial number of its own is kept by its USB socket. The PPK2 and
the board's USB can also be recognised by their ids (`auto`). Capture lists what's plugged in from `/sys`, and asks whether
it may open a port without opening it (`capture/src/capture/ports.py`). Only ports that were found can be set, never a path.
Which ids are known is in `ports.py` and `setup.sh` (`host-setup/standalone.py --check` compares them).

**A bench without a PPK2** (taken off in Settings › Instruments, or `PPK2_PORT=` in `.env`): the serial logs and the analyzer's messages are there, live and in
recordings, on the same timeline. There is no current, and nothing switches the board's power (so no idle power-off and no
power-cycle for an upload: press reset).

**What a recording stores** is fixed at its start, in `sessions.signals`: `[{kind, id, label}]`, kind `current`, `serial`
(a log), `bus` (later `voltage`). A recording without current is a session like any other with the parts it has: no raw
files, summaries or wakes, no `kind` (detail or soak is about how much of the current is kept), and `charge_c` is NULL,
never 0. Its phases, cycles, durations, resets and wake reasons come from the log; a cycle is complete when the log is (no
`gap` event for a suspended PC or a restart of capture in it), the typical cycle goes by duration, and there is no sleep
phase (it's the one with the lowest current). The analyzer's *Around each wake* decodes all of it. A meter that drops out
leaves a gap; one that's plugged in later isn't recorded until you stop and start again. A bench whose PPK2 is set up but
not connected has to ask for it: *Record without current*, or `"without_current": true`.

**The timeline** (`capture/src/capture/timeline.py`) is a count of 10 µs steps that runs as long as capture does and
never goes back. The PC's clock always runs it; while the PPK2 samples, its samples are the exact steps. When the
PPK2 stops (unplugged, measuring off, silent for 2 s) the PC's clock carries the same count on, and back when it
returns; in a recording each handover is a `clock` event, and the part without samples a `gap` event (reason
`ppk2_reconnect`, `ppk2_stall`, `ppk2_error`, `measuring_off`, `no_meter`, `suspend`, `capture_restart`). Expect up
to 0.3 ms of mismatch at a handover, plus the last 50 ms of samples, which become part of the gap. A suspended PC
makes the count jump by the time it slept.

**Clock times.** An index (and every `ts` in the database: `started_at` + index × 10 µs) is on the PPK2's clock, a
few ppm off the PC's: up to 0.5 s a day. So a recording notes once a minute which PC time belongs to which index, in
`sessions.clock_points` (`[[index, unix time], …]`; only the points needed to give every minute back within 0.5 ms).
A clock time between two points is on the line between them, outside them a step is 10 µs. One helper per layer does
it: `Timeline.wall_at` / `Timeline.stamp` in capture (live), `clocktimes.wall_at` / `wall_of` in the api (sessions:
`wall` of an event), `live.wallOf` in the web UI (from the status' `buffer.end_wall`). Your own SQL on `ts` stays on
the sample axis. A log line's `wall` is the PC's time when it came in.

Each serial stream is a **source** with an id (`uart` = the UART adapter, `usb` = the board's USB, a module's
like `analyzer:uart0`) and a **use**:

| Use | What happens to its lines |
|---|---|
| `main` | the session's log: phase rules, resets, wake reasons and the chart's markers read it; stored with recordings |
| `extra` | stored with recordings too, as another log |
| `bus` | messages like I2C / SPI ones (the analyzer's UART: one per newline or quiet gap, a GPS's NMEA sentences) |
| `off` | live only (the USB console) |

The api decides the uses in one place (`api/src/api/streams.py`): the bench's defaults, the `streams` setting (`PUT /api/streams`: a use and, for a UART, optionally a `baud`), and the board on the bench for
the speeds (the UART adapter's, and a module's source used as a log: the board's TX on an analyzer pin is the same
line). It pushes them to capture (`PUT /streams`), which knows nothing about boards; a module asks for its own
(`GET /api/modules/{name}/streams`). A session remembers which source was its main log (`config.main_log`). A
module's `provides` say which event kinds are bus messages, and which module sources may send lines.

**A log with a piece missing.** A source that was away says which stretch of its log is lost: a row in the log, hatching
on the timeline, and in a recording a `log_gap` event (`data`: `source`, `label`, `reason`). Only what is known to be lost:
the adapter was unplugged, the analyzer's stream stopped or its module was restarted, decoding fell behind, the board's
USB was there but couldn't be opened. Not a quiet log, a board that sleeps or a port closed on purpose. The module numbers
its lines per run and says how far it has read (`POST .../lines`: `run`, `first`, `reading`, `away`), so lines that are
sent again are kept once and a restart of it shows as a gap. Like a `gap`, one in the main log makes a cycle incomplete in
a session without current.

**What the database can't hold.** PostgreSQL's text has no NUL, and a UART read at a wrong speed is full of them. Capture
replaces them with U+FFFD where lines and events come in (`storable.py`; also halves of a surrogate pair, and NaN in an
event's data becomes null). If the database refuses something all the same, only those rows are left out and the recording
goes on: capture's log says which and why, and so does the recording, with a `log_gap` (lines), a `gap` (current), a
`bus_window` with `not_stored` (bus messages) or a `not_stored` event (`data.reason`). A database that's away, busy, full or
not migrated yet refuses nothing: what is to be stored is kept until it's back.

**Bus messages** (decoded I2C, SPI, UART frames) have a table of their own, `bus_messages`: a busy bus gives two million
an hour. TimescaleDB compresses each hour a little after it's over (10.6 million messages: 3.2 GB before, 70 MB after, as
few of them differ), and the hour being written is at most about 0.8 GB. Nothing counts them when a page loads:
`event_counts` has the numbers per session, module and kind, written in the same transaction. Below the free space to keep
(Settings → Storage) they aren't stored, like raw data: the stretch is a `bus_window` event with `missed` and `not_stored`.
Only the disk of `DATA_DIR` is looked at; a database volume on another disk isn't.

**Deleting a session** takes its row out of `sessions` and leaves one in `removed_sessions`; `api/src/api/removal.py`
removes the rest in the background, and goes on with it after a restart.

The default main log is one that's there: the UART adapter; without one the analyzer's UART pin, when it's wired; else the
board's USB, but only on a bench without a current meter (an open USB keeps the board out of deep sleep, so it isn't opened
by itself while the current is measured). Otherwise there's none until you pick one. Capture is told when that changes
(an instrument was set up, a pin was wired), but not while a recording runs.

**Without a UART adapter** (saves a USB port): take it off the bench (Settings › Instruments), wire the board's TX (and GND) to a logic
analyzer channel, and pick it as *UART (board's TX)* in Settings → Modules → Logic analyzer → Wiring. It's the main log
then, unless the project's stream uses say otherwise: `PUT /api/projects/{id}` with `"streams": {"analyzer:uart0": {"use": "main"}}`
(a revision or controller can override it). It runs at the project's log speed. Its lines are the live log and the session's log like the adapter's were: phases,
resets and markers read them. A sensor on a UART (a GPS) is `{"use": "bus", "baud": 9600}` instead. Picking the
use in the web UI comes with projects.

### Settings in `.env`

Defaults are in `compose.yaml`; see `.env.example`. The rest is set in the web UI: the voltage limit (4.2 V
at first; changing it needs a confirmation, and agents can't), idle power-off, measuring when the PPK2
connects and raw precision in Settings → Measurement & safety, the free disk to keep in Settings → Storage,
each project's log speed in its Hardware tab.

| Setting | Default | What |
|---|---|---|
| `PPK2_PORT`, `UART_PORT`, `USB_PORT` | `/host-dev/ppk2`, `/host-dev/dut-uart`, `/host-dev/dut-usb` | device paths to start with (`sim://` = simulator); empty (e.g. `PPK2_PORT=`): not on this bench. Settings › Instruments changes them without a restart |
| `RING_SECONDS` | 300 | live buffer, about 0.5 MB RAM per second |
| `DATA_DIR` | `./data` | full-rate files |
| `WEB_PORT`, `WEB_BIND` | 8080, 127.0.0.1 | web UI; `0.0.0.0` = the whole network |
| `OTA_PORT`, `OTA_BIND` | 3232, as `WEB_BIND` | Arduino OTA endpoint (UDP) for PlatformIO's `espota` uploads |
| `API_PORT`, `CAPTURE_PORT`, `MCP_PORT`, `DB_PORT` | 8000, 8100, 8300, 5432 | on 127.0.0.1 only |
| `MCP_TOKEN` | – | first start only; then Settings → Agents |
| `IMAGE_TAG` | latest | published image version for `./dc pull` (`sim` in `sim.env`) |
| `DB_PASSWORD`, `LOG_LEVEL`, `UID`, `GID` | tracker, INFO, 1000, 1000 | |
| `HOST_REQUESTS_DIR` | `/run/inspector-watt` | where the api leaves a restart / shut down request for the helper (`setup.sh power`); the simulator uses a folder of its own |
| `BACKUP_DIR`, `BACKUP_SUBDIR` | `/mnt/inspector-watt`, `share` | backups to a folder on this computer: `BACKUP_DIR` is given to the api, the backups go in its `BACKUP_SUBDIR` (where `setup.sh share` mounts the share; empty: `BACKUP_DIR` itself). The folder is mounted rather than the share in it, so the app starts while the NAS is away |

### api (port 8000, on this machine; `/api/...` through the web port)

| | |
|---|---|
| `GET /api/sessions`, `GET /api/sessions/{id}` | list / details (duration, charge, average current, data size) |
| `PATCH`, `DELETE /api/sessions/{id}` | rename / notes, delete (at once from every list; its rows and files go in the background) |
| `GET /api/sessions/{id}/export` | the recording as one zip ([format](docs/bundle.md)), streamed |
| `POST /api/sessions/import` | a zip from export as the body: a new session, by its project, revision and board names (else Scratch) |
| `POST /api/sessions`, `POST /api/sessions/stop` | start / stop recording (forwarded to capture) |
| `GET /api/sessions/{id}/trace?start_s=&end_s=&points=` | min/max/mean; source picked automatically (full-rate files, live buffer, or summaries) |
| `GET /api/sessions/{id}/stats?start_s=&end_s=` | mean current, charge, wake statistics |
| `GET /api/sessions/{id}/events?kind=` | wakes, gaps, clock handovers, restores, lost log lines, battery steps...; `wall` = the clock time |
| `GET /api/sessions/{id}/lines?source=&start_s=&end_s=&q=` | one serial log (default: the main log), with text search; the session's `log_sources` lists them |
| `GET /api/sessions/{id}/phases` | cycles and phases; `types[].instances` are ranges into all phases in order |
| `GET /api/sessions/{id}/cycles?type=&index=` | cycle summary per type, or one cycle |
| `GET /api/sessions/{id}/battery?capacity_mah=&sleep_s=&without=&type=&every=` | battery life with what-ifs |
| `POST /api/sessions/{id}/phases/test`, `.../types/test` | try rules / cycle types without saving |
| `/api/profiles`, `POST`, `DELETE /api/revisions/{id}/rules`, `/api/presets` | phase rules (the Library's presets, a project's and a revision's own), record presets |
| `/api/projects`, `/api/projects/{id}`, `.../revisions`, `.../controllers/{id}`, `/api/revisions/{id}`, `.../sensors`, `/api/projects/{id}/batteries` | projects, their hardware revisions, controllers (real boards; `measured`: their finished sessions with a current), parts and batteries |
| `GET`, `PUT /api/revisions/{id}/guide` `{"marks", "hidden", "changes"}` | a revision's guided setup: each step done (from the data or marked), open (with what is lost) or skipped; what a new revision changed. Not for agents |
| `GET /api/projects/{id}/overview?revision_id=&capacity_mah=` | per controller the `session` its days count on (`how`: from its complete `wakes`, or the `whole` recording), with a block per phase and the what-ifs (`options`); `slept`: false when the board slept in under half of them; `looked`: how many were searched, if not all; `newer`: a later session, and `why` it doesn't count; battery life: the revision's battery unless given; and which parts answered |
| `GET /api/projects/{id}/controllers/{id}/firmware?capacity_mah=` | a controller's firmware versions, oldest first, each with its average and days, and how many sessions don't say theirs (`unknown`) |
| `PUT /api/projects/{id}/controllers/{id}/days-session` `{"session_id"}` | the session the days count on; null: the newest one in which the board woke and slept. Not for agents |
| `GET /api/instruments` | every instrument, capture's and the modules': `id`, `label`, `module`, `on_bench`, `state` (ok, idle, failing, none), `detail`, `error`, `port`, `provides` |
| `GET /api/setup`, `PUT /api/setup/{id}` `{"on_bench", "port"}`, `PUT …/{id}/steps`, `POST /api/setup/first-start` | Settings › Instruments: each instrument's port, guide steps and the ports plugged in; changes only from the web UI |
| `GET`, `PUT /api/bench` `{"controller_id"}`, `GET /api/bench/choices` | the board on the bench (not while recording), and the bench menu |
| `GET /api/bench/wiring`, `POST /api/bench/wiring/moved` | the analyzer's clip list for the board on the bench (channel, signal, goes on, reads), clips to move and the bench checks; *Moved* |
| `GET /api/streams` | what each serial source is for with the bench board (set on its project: `streams`, a UART's `baud`) |
| `GET /api/modules/{name}/streams` | a module's own serial sources: `{"uart0": {"use", "baud"}}` |
| `POST /api/modules/{name}/events`, `.../lines` | from modules only (refused through the web port): events, and lines of a serial source they provide |
| `GET /api/record/signals` | what a recording started now would store: `meter` (ready, offline, none), `signals`, `recorded` in words |
| `GET /api/live/cycles` | the phases and cycles in the live buffer, from the main log and the bench project's rules |
| `/api/measurement`, `/api/storage`, `/api/mcp`, `/api/health` | the Settings pages |
| `GET`, `PUT /api/backups/share`, `DELETE …/password`, `POST …/test`, `GET /api/backups/installs` | Settings › Backups: the target (`kind`: none, smb, folder; the password is write-only), this install's name and id, Test, the install folders on the share. Not for agents |
| `GET /api/backups`, `PUT /api/backups/settings`, `POST /api/backups/run` | Settings › Backups: backing up (`phase` idle, waiting, running; `progress`; `next`; `pending`; the last `runs`; `warnings`), the switch and its ticks, Back up now. The warnings also come with `/api/health/computer`. Changing or starting them: not for agents |
| `GET /api/restore`, `GET /api/restore/installs`, `GET …/installs/{folder}`, `POST /api/restore`, `POST /api/restore/import`, `POST …/stop`, `POST …/go-on` | Settings › Backups › Restore and import: the job (`result` null while it runs; `here`: what this install has), the install folders with counts and sizes, one folder's snapshots and recordings (`here`: one with that start time is here), Restore… (`mode` everything, settings, missing; `confirm`: the folder's name on an install that isn't empty), Import… (`items`: `where` and `name`), Stop after this one, Go on. Refused with `X-PST-Client: mcp` |
| `GET /api/computer/power`, `POST` `{"action": "poweroff" \| "reboot", "stop_recording"}` | restart or shut down the computer: is the helper set up (`ready`, else the `setup` command), a running recording, a flash; the request stops the recording, switches the board's power off, then asks the helper. Not for agents |
| `/api/device/...` | the capture API below |

Example:
```
curl -XPOST localhost:8000/api/sessions -H 'content-type: application/json' \
  -d '{"name": "sleep test", "kind": "soak", "voltage_mv": 3700, "wake_threshold_ua": 500}'
curl -XPOST localhost:8000/api/sessions/stop -H 'content-type: application/json' -d '{}'
```
Without a current meter only `name`, `notes` and `max_duration_s` apply (with one that isn't connected: plus
`"without_current": true`). Battery emulation in the start request: `"battery": {"chemistry": "lipo", "cells": 1, "capacity_mah": 1000,
"speedup": 50, "cutoff_mv": 3000, "on_cutoff": "protect"}`, or `{"mode": "time", "start_mv": 4200,
"sweep_min": 120}`; `"hunt"` goes down to `floor_mv` (default 2500).

### Capture API (port 8100, internal; `/api/device/...` on the api)

| Method | Path | What |
|---|---|---|
| GET | `/status` | `instruments`, `meter` (null: no current meter; stream stats: rate, lost samples, CPU load, clock drift), `power` (`by`, `can_switch`, `can_set`, `on`, `voltage_mv`, `voltage_from`, the limit), `sources`, buffer, `timeline` (which clock runs it, since which index) |
| GET | `/instruments` | the instruments capture knows: the PPK2, the UART adapter, the board's USB (on this bench or not) |
| GET | `/setup` | which instruments this bench has, their port settings, and the USB ports plugged in (with whether they may be opened) |
| PUT | `/setup/{id}` `{"on": true, "port": "usb:…"}` | set one (by the api only); refused while recording, flashing, or while the PPK2 powers the board |
| POST | `/power` `{"voltage_mv": 3700, "on": true}` | the board's power: set the voltage, switch it, or both (the voltage first; it must be set before the first on) |
| PUT | `/bench` `{"id", "name", "max_mv"}` | the board on the bench and its voltage limit (set by the api) |
| POST | `/meter/stream` `{"on": true}` | start/stop measuring (a recording goes on, with a gap) |
| POST | `/meter/reset-lost` | count lost samples from now on (`stream.lost_since`); measuring and a recording go on, and a recording keeps its own gaps |
| POST | `/meter/spike-filter` `{"on": true}` | filter for range-switch spikes |
| GET | `/meter/metadata` | calibration table read from the PPK2 |
| GET, PUT | `/settings` | idle power-off, spike filter |
| GET | `/buffer/window?start=&end=&points=`, `/buffer/stats` | live buffer: raw, or min/max/mean bins |
| GET | `/sources` | the serial sources: id, label, use, lines, and their port's state |
| PUT | `/streams` `{"uart": {"use": "main", "baud": 115200}, "usb": {"use": "off"}}` | every source's use and speed (set by the api; unnamed ones go off) |
| GET | `/sources/{id}/lines?after_seq=` | a source's recent lines, with their timeline index |
| PUT | `/sources/{id}/config` `{"baud": 115200}` | change a port's baud rate |
| POST | `/sources/{id}/send` `{"text": "..."}` | send a line (the UART: TX not wired yet; `usb`: the console) |
| POST | `/modules/lines` `{"source": "analyzer:uart0", "lines": [{"t", "text"}]}` | a module's decoded lines (unix times), through the api |
| GET | `/usb` | the sensor's own USB port: present (awake), open, boot menu |
| POST | `/usb/open` `{"on": true}` | open/close the USB console (open = the firmware sees USB: no deep sleep) |
| POST | `/usb/key` `{"key": "n"}` | one key for a menu |
| POST | `/sim/ppk2`, `/sim/usb` `{"on": false}`, `/sim/ports` `{"node": "ttyUSB0", "plugged", "access"}` | simulator only: unplug the PPK2, the board's USB, or an adapter, or take the access away |
| POST | `/flash` | flash images (only through the api's `/api/flash`, which checks the token): `{family: "esp32", chip?, images: [{offset?, data_b64}], app_only?, flash_mode?, ...}` |
| GET | `/flash`, `/flash/{id}?after=`, `/flash/jobs` | the last or a given flash job (log from line `after`), or the last few without logs |
| POST | `/flash/{id}/answer` `{"choice": "keep"}` | keep / stop / after / cancel when a recording is running |
| POST | `/flash/{id}/cancel`, `/flash/{id}/now` | cancel a waiting upload; stop waiting for a wake and power-cycle now |
| GET | `/battery/chemistries` | battery emulation curves |
| WS | `/live?bin_us=1000` | about 25 updates/s: bins, `{"type": "lines", "source", "lines"}` per source, status |
| POST | `/sessions`, `/sessions/stop`, `/sessions/save-buffer`; GET `/sessions/current` | recording |

### Data

- Database: sessions (`signals` = what was recorded, `measured_s` = seconds with current, `charge_c` NULL without it), summaries (10 ms, 1 s, 1 min, 1 h), log lines (`log_lines`, tagged with their source),
  events, bus messages (`bus_messages`), profiles, devices, settings.
  From this machine: `psql postgresql://tracker:tracker@localhost:5432/tracker`.
- Full-rate files: `data/sessions/<id>/<kind>/*.parquet`. Ad-hoc analysis with DuckDB:
  ```sql
  SELECT avg(current_a) FROM 'data/sessions/1/detail/*.parquet' WHERE idx BETWEEN 0 AND 100000;
  ```

### Hardware notes

- The PPK2 (source mode) powers a **Seeed XIAO ESP32-C6 through its battery pins**: it stands in for a
  1-cell LiPo, so the voltage limit starts at 4.2 V. Don't plug USB into the XIAO while measuring, unless
  it's through an adapter that blocks the 5 V.
- The XIAO's USB (USB-Serial/JTAG, 303a:1001) shows up about 1 s after power-on and disappears in deep
  sleep. The console opens it with DTR and RTS as the kernel sets them (both on): clearing them one after
  the other passes through "RTS on, DTR off", which resets the chip.
- The sensor never powers up at a voltage this service hasn't set. After a PPK2 replug outside a
  session, power isn't restored (set the voltage again first); inside a session the board gets back what
  the app last set (kept in `data/power.json` for a restart of the capture service).
- The PPK2 port is opened with DTR kept high on close (HUPCL off): dropping DTR after the port had been
  open a while sometimes switched the PPK2 output off, rebooting the sensor on every restart.
- The capture container mounts the host's `/dev` read-only and may open USB serial ports (major 166 ttyACM, 188
  ttyUSB) and raw USB devices (189, for picotool) only, of those the ones the host's udev rules give its user, so `/dev/ppk2` keeps working after a replug without restarting the container.

## License

[MIT](LICENSE).

Inspector Watt is an independent project, not affiliated with or endorsed by Nordic Semiconductor. "Power
Profiler Kit" and "PPK2" are Nordic Semiconductor's names for their product.
