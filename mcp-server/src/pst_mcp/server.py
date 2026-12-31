"""MCP tools for Inspector Watt: analyse recorded sessions, look at the live measurement, and edit
phase rules / cycle types. Hardware tools (power, voltage, recording, USB console) exist only while the user has
switched them on, and each call needs the user's OK (see hardware.py)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Literal

import asyncio

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from .client import Api, ApiError
from .hardware import HW_ANNOTATIONS, HW_META, Hardware
from .jobs import NO_METER, NO_POWER, Jobs
from .modules import Modules

INSTRUCTIONS = """\
Inspector Watt: a bench for a sensor board (e.g. a XIAO ESP32-C6). A current meter (a Nordic PPK2) measures the board's
current at 100 kS/s and usually powers it, while its serial logs and buses are recorded alongside. Use these tools to
analyse recordings and the live measurement.

Instruments: a bench has the ones the user owns, and none of them is required: the PPK2 (current, power), a UART adapter,
the board's own USB, a logic analyzer (UART, I2C, SPI). live_status lists the ones this bench has, how each is doing and
what it provides. One the bench doesn't have isn't broken: don't tell the user to connect it unless they ask how to get
what it gives. Without a current meter everything but current works, live and recorded: the serial logs, bus messages,
phases, cycles and their durations, resets, wake reasons. When nothing can switch the board's power, the power tools are
gone.

Hardware (board power, voltage, measuring, recording, the board's USB console) only when the user has switched on
"Hardware control" in the tracker (Settings → Agents); otherwise those tools don't exist and you ask the user.
The first hardware call of a session waits until the user allows this session in the tracker's web UI (tell
them to look there), and Claude Code asks them before every call. The board's USB console: while it's open the
board can't deep-sleep, so close it when done. Firmware is flashed with PlatformIO, never through MCP.

Deleting recorded sessions (delete_sessions) only when the user has switched on "Agents may ask to delete sessions"
(Settings → Agents). It's for good. Tell the user which sessions, by name, before you call it; the tracker's web UI
then asks them to confirm, every time. Never pick sessions to delete that the user didn't ask to clean up.

Units: current in A (1e-3 = 1 mA, 1e-6 = 1 µA), charge in C (3.6 C = 1 mAh), time in seconds. Times in a
session are seconds since the session started (start_s/end_s); wall-clock times are ISO 8601.

Serial logs: a session can store several, one per source (uart = the UART adapter on the board's debug pins,
usb = the board's own USB, a module's like analyzer:uart0). One of them is the main log: phase rules, resets
and wake reasons read it, and log tools use it unless you name a `source` (get_session lists them).

Concepts:
- session: one recording. `recorded` says what it stored (current, log, I2C, ...), fixed when it started. With current,
  "detail" keeps every sample and "soak" 10 ms summaries plus raw data around wakes. A session without current has no
  kind, and everything about current (average, charge, wakes, battery life) is empty (null): it wasn't measured, so it's
  not 0. Its phases, cycles, durations, resets and wake reasons are as good as any other's: compare durations with it.
- phase rules: each project has its own (a revision may have its own too), and its sessions are read with them; the
  Library has presets to copy from. A phase starts at the first log line matching its rule; the first rule starts a
  new cycle (usually a wake). Each phase runs until the next phase starts. The "Default" preset finds plain
  lines firmware can print at the start of each phase, in this order: Boot (ESP32's "rst:0x..", or "Booting"),
  "Measuring", "Connecting to ...", "Uploading ..." / "Sending ..." / "Publishing ...", "Going to deep sleep
  for N s"; plus "Wake source: <reason>" once per wake. When the user asks you to make their firmware work
  with the tracker, add those lines (flush the serial output before sleeping) rather than writing new rules; the guide
  is docs/firmware-logging.md in the Inspector Watt repository.
- cycle types (with the phase rules): kinds of cycles. A type begins at a phase and runs until the next begin, or until
  its end phase ("stretch", e.g. Connect + upload). "must" / "exclude" keep only cycles with / without some phases;
  "woken_by" keeps only cycles with a wake reason (Timer, an interrupt, ...).
  "All wakes" is every cycle. A cycle is "complete" (used in averages) when it ended, has no data gaps (in a
  session without current: gaps in its log), and the board's power wasn't switched in it.
- wake reason: what woke the board, from the firmware's log line (the rules' wake_pattern).
- unexpected resets: every reset in the serial log except deep-sleep wakes and power-ons the tracker caused
  (brownout, watchdog, crash, software reset e.g. after an update, power lost); get_session groups them.
- battery life uses the real mix of complete wakes; what-ifs change sleep time, drop phases or change how
  often a whole-wake type happens.

Sensor library (with the logic analyzer module): chip tables shared by every board say how each chip talks, one
entry per bus (I2C, SPI) with its own registers or commands and formulas that turn bytes into readings, so the Bus
panel names what it decodes. To add
a chip from its datasheet: chips_list / chip_get, then chip_save (the user checks it later); put it in the project with
set_project_sensors; bus_decode shows what the board really sends, to check the table against. A chip's `voltage`
(supply, I/O supply, what its bus pins take, where they read high), a regulator's `converter` (category power) and a
level shifter's `shifter` feed the voltage checks: fill them only from the datasheet and name it in `source`. During a recording the
analyzer decodes the bus around each wake by itself: session_bus reads a session's messages, named the same way.

Controller library: MCUs (bare chips), the modules built on them and dev boards, with their pinouts and what each
GPIO can do (ADC, deep-sleep wake, strapping, USB, ...), an MCU's features (PWM, I2C, UART, timers, ...: how many,
on which pins, in deep sleep or not), power inputs and their range, an MCU's GPIO voltages (`io`), a board's 3V3
output (`rails`), USB and onboard parts: controllers_list /
controller_get; controller_save adds or fills one from the maker's pages (the user checks it).

Projects: one sensor node each, across its hardware revisions (Rev A on breakouts, Rev B on a carrier PCB, ...). A
revision has controllers (the real boards, e.g. "C6 #1", each a library entry) and sensors (the parts list: role,
chip, where it sits on the bus). Settings (wake threshold, log speed, stream uses) are the project's; a revision
and then a controller can override them. The phase rules are the project's, or the revision's own. The board on the
bench is one project's controller; every session records project, revision and controller, so recording needs a board
on the bench (Scratch is the built-in project for a board that isn't part of one). project_list / project_get read them (read-only for agents);
project_sensors / set_project_sensors read and change a revision's parts (the latter only with "Agents may edit the
library" in Settings → Agents).

Pin map: per revision, what each pin of its controllers does (SDA on D4, Log TX on D6, sensor power on D8), by pin name,
so all controllers of a revision share it; the GPIO behind a pin and what it can do come per board from the controller
library. I2C, SPI and UART uses have a bus number (1 unless the board has two buses); an I2C part says its bus
(set_project_sensors bus_no) once there are two. pin_map reads it with the design checks (strapping pins, no ADC, can't
wake, a pin the board's own parts use, a pin used twice, a bus missing a line, more buses or PWM outputs than the chip
has, a pin that can't be that signal on an RP2040 / STM32 / SAMD21 / RA4M1, ...) per board and what moved against the
revision before; set_pin_map fills it, e.g. from the
firmware's pin definitions (config.h, platformio.ini), behind the same switch as the sensors. What you save is "by
agent, not checked" until the user ticks it. The logic analyzer's channels are the bench's, not the map's: never
change them from a pin map.

Voltages: rail_map reads a revision's rails (the board's power inputs and 3V3 come from the controller library;
the ones your PCB makes, e.g. an LDO's 1V8, are the revision's), where each I2C bus is pulled up, and per board the
power and I2C trees with the voltage checks (a part on a rail outside its range, I2C pins pulled up too high or too
low, converter input and headroom, level shifter sides). set_rail_map fills the rails and pull-ups, e.g. from the
schematic; set_project_sensors says which rail each part is on (rail, io_rail), the level shifter it's behind, and a
breakout's own ranges. Same switch and "not checked" marks as the pin map; only the user marks a warning fine.

Start with list_sessions, then get_session / cycle_summary / search_log. For "what is the device doing now",
use live_status and live_window. To add phases: search_log for the lines, test_phase_rules, then save_profile.
"""

HARDWARE_TOOLS = {"dut_power", "power_cycle", "set_voltage", "measuring", "start_recording", "stop_recording",
                  "save_live_range", "usb_console", "usb_key", "usb_send"}


# The sensor library and a board's chips: only with a module that decodes buses (the logic analyzer).
LIBRARY_TOOLS = {"chips_list", "chip_get", "chip_save", "bus_decode", "session_bus"}


class TrackerMCP(FastMCP):
    async def list_tools(self):
        """The hardware tools only while Settings → Agents → Hardware control is on, delete_sessions only while its own
        switch there is; the sensor library's tools only
        while a bus-decoding module is installed, the power and measuring tools only on a bench that can."""
        tools = await super().list_tools()
        hidden = (await jobs.hidden() if await hw.enabled() else HARDWARE_TOOLS) | (set() if await modules.bus_decoding() else LIBRARY_TOOLS)
        if not await hw.may_delete():
            hidden = hidden | {"delete_sessions"}
        return [t for t in tools if t.name not in hidden]

    async def call_tool(self, name, arguments):
        if name in LIBRARY_TOOLS and not await modules.bus_decoding():
            raise ToolError(f"{name} needs the logic analyzer module, and it isn't installed")
        if await hw.enabled() and (why := await jobs.why_not(name)):  # before anyone is asked to allow it
            raise ToolError(f"{name}: {why}")
        return await super().call_tool(name, arguments)


mcp = TrackerMCP(
    "inspector-watt",
    instructions=INSTRUCTIONS,
    # Stateful: each client connection gets an Mcp-Session-Id, which hardware control is allowed for.
    stateless_http=False,
    json_response=True,
    # Host check against DNS rebinding (the local port needs no token): local names, and nginx's proxy name.
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True,
                                                 allowed_hosts=["localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*", "mcp", "mcp:*"]),
)
api = Api()
hw = Hardware(api)
modules = Modules(api)
jobs = Jobs(api)

SessionId = Annotated[int, Field(description="Session id (from list_sessions)")]
StartS = Annotated[float | None, Field(description="Start, seconds since the session started (default: the start)")]
EndS = Annotated[float | None, Field(description="End, seconds since the session started (default: the end)")]
Source = Annotated[str | None, Field(pattern=r"^[a-z0-9_-]+(:[a-z0-9_-]+)?$",
                                     description="Serial log source: uart, usb, or a module's like analyzer:uart0 "
                                                 "(default: the main log)")]


NO_CURRENT = "this session recorded no current (see `recorded`): its log, phases, cycles and durations are there"


def iso(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="milliseconds") if ts else None


# sessions --------------------------------------------------------------------------------------------------------
@mcp.tool()
async def list_sessions(
    search: Annotated[str | None, Field(description="Only sessions whose name or notes contain this")] = None,
    project: Annotated[str | None, Field(description="Only sessions of this project (name contains)")] = None,
    controller: Annotated[str | None, Field(description="Only sessions on this controller, the real board (name "
                                                        "contains, e.g. C6 #1)")] = None,
    revision: Annotated[str | None, Field(description="Only sessions of this hardware revision (name, e.g. Rev B)")] = None,
    kind: Annotated[Literal["detail", "soak"] | None, Field(description="Only this kind")] = None,
    limit: Annotated[int, Field(ge=1, le=200)] = 20,
) -> dict:
    """Recorded sessions, newest first: name, what was recorded (recorded: current, log, I2C, ...), kind, start, duration,
    average current, charge, project, revision, controller (the board), wakes. One without current has no kind, average,
    charge or wakes (null), but a number of cycles."""
    rows = await api.get("/api/sessions")
    out = []
    for s in rows:
        text = f"{s.get('name') or ''} {s.get('notes') or ''}".lower()
        if search and search.lower() not in text:
            continue
        if project and project.lower() not in (s.get("project_name") or "").lower():
            continue
        if controller and controller.lower() not in (s.get("controller_name") or "").lower():
            continue
        if revision and revision.lower() != (s.get("revision_name") or "").lower():
            continue
        if kind and s.get("kind") != kind:
            continue
        out.append({
            "id": s["id"], "name": s["name"], "kind": s["kind"], "status": s["status"], "started_at": s["started_at"],
            "recorded": s.get("recorded"), "duration_s": s.get("duration_s"), "avg_current_a": s.get("avg_current_a"), "charge_c": s.get("charge_c"),
            "project": s.get("project_name"), "revision": s.get("revision_name"), "controller": s.get("controller_name"),
            "profile_id": s.get("profile_id"), "wakes": s.get("wakes"),
            **({"cycles": s["cycles"]} if s.get("cycles") is not None else {}),
            **({"notes": s["notes"][:300]} if s.get("notes") else {}),
        })
    return {"sessions": out[:limit], "total": len(out)}


@mcp.tool()
async def get_session(session_id: SessionId) -> dict:
    """One session: what it recorded (recorded, in words; signals: which source), settings (voltage, kind, battery emulation, ...; config.bench: the project's settings that
    applied when it started), project, revision and controller, notes, event counts, stored data, its
    serial logs (log_sources: id, lines, which is the main log), unexpected board resets (grouped by kind and the log line before them), and per cycle type how many cycles it
    has and what woke them."""
    s = await api.get(f"/api/sessions/{session_id}")
    out = {k: s.get(k) for k in ("id", "name", "recorded", "signals", "kind", "status", "started_at", "stopped_at", "duration_s", "avg_current_a",
                                 "charge_c", "notes", "project_name", "revision_name", "controller_name", "profile_id", "config", "events", "log_sources", "raw",
                                 "resets")}
    try:
        cyc = await api.get(f"/api/sessions/{session_id}/cycles")
        out["profile"] = cyc["profile"]
        out["cycle_types"] = [{"type": t["type"], "kind": t["kind"], "cycles": t["cycles"], "usable": t["usable"],
                               "woken_by": t.get("woken_by")} for t in cyc["types"]]
    except ApiError as e:
        out["cycle_types"] = f"none ({e})"
    return out


@mcp.tool()
async def range_stats(session_id: SessionId, start_s: StartS = None, end_s: EndS = None) -> dict:
    """Average, charge, peak and minimum current over a time range of a session (exact from raw samples when
    they're stored there, else from summaries), plus the wakes in it. All null in a session without current."""
    return await api.get(f"/api/sessions/{session_id}/stats", start_s=start_s, end_s=end_s)


@mcp.tool()
async def current_over_time(
    session_id: SessionId, start_s: StartS = None, end_s: EndS = None,
    points: Annotated[int, Field(ge=10, le=300, description="Rows to return (time bins)")] = 60,
) -> dict:
    """The current over a time range in bins: rows of [t_s, mean_a, min_a, max_a]. Zoom in by narrowing the
    range; short ranges come from raw samples."""
    t = await api.get(f"/api/sessions/{session_id}/trace", start_s=start_s, end_s=end_s, points=points)
    xs, mean, mn, mx = t.get("x", []), t.get("mean", []), t.get("min", []), t.get("max", [])
    rows = [[round(x, 6), mean[i], mn[i] if i < len(mn) else None, mx[i] if i < len(mx) else None] for i, x in enumerate(xs)]
    step = max(1, len(rows) // points)
    return {"start_s": t.get("start_s"), "end_s": t.get("end_s"), "source": t.get("source"),
            **({"note": NO_CURRENT} if t.get("source") == "none" else {}),
            "columns": ["t_s", "mean_a", "min_a", "max_a"], "rows": rows[::step][:points]}


@mcp.tool()
async def search_log(
    session_id: SessionId,
    contains: Annotated[str | None, Field(description="Case-insensitive text to look for")] = None,
    start_s: StartS = None, end_s: EndS = None,
    limit: Annotated[int, Field(ge=1, le=2000)] = 100,
    source: Source = None,
) -> dict:
    """Serial log lines of a session (its main log, or another source), in order, with their session time (t_s) and
    wall-clock time."""
    lines = await api.get(f"/api/sessions/{session_id}/lines", source=source, q=contains, start_s=start_s, end_s=end_s,
                          limit=limit + 1)
    return {"lines": [{"t_s": round(l["t"], 4), "wall": l["wall"], "text": l["text"]} for l in lines[:limit]],
            "more": len(lines) > limit, **({"source": lines[0]["source"]} if lines else {})}


@mcp.tool()
async def list_events(
    session_id: SessionId,
    kind: Annotated[str | None, Field(description="e.g. wake, gap, reset, flash, power_on, power_off, dut_restore, dut_not_restored, log_gap, low_disk, battery, battery_end, computer")] = None,
    start_s: StartS = None, end_s: EndS = None,
    limit: Annotated[int, Field(ge=1, le=2000)] = 100,
) -> dict:
    """Events recorded during a session: wakes (current above the wake threshold), data gaps, unexpected board
    resets (from the serial log: brownout, watchdog, crash, software reset, power lost; with the log line before
    it), firmware flashes by the tracker (data: project, version, git, host, result; resets during them are
    expected), battery-emulation voltage steps, board power changes, stretches where lines of a log were lost because
    its source was away (log_gap; data: source, label, reason), stretches where the tracker's own computer had
    under-voltage, a slowed CPU or urgent heat (computer; data: what = undervoltage | slowed | hot, reason): current,
    timing and logs from then may be off, ..."""
    ev = await api.get(f"/api/sessions/{session_id}/events", kind=kind, start_s=start_s, end_s=end_s, limit=limit + 1)
    return {"events": ev[:limit], "more": len(ev) > limit}


# cycles and battery ----------------------------------------------------------------------------------------------
@mcp.tool()
async def cycle_summary(
    session_id: SessionId,
    cycle_type: Annotated[str | None, Field(description="One cycle type by name (default: all wakes and every type)")] = None,
) -> dict:
    """Cycles of a session per cycle type: count, typical / p10-p90 duration and charge, average current, what woke
    them (woken_by: reason -> count), a per-phase table (in how many cycles, duration, charge per cycle, share of the
    charge, time_share) and unusual cycles (index, start). Without current the charges are null, and the typical and the
    unusual cycles go by duration."""
    return await api.get(f"/api/sessions/{session_id}/cycles", type=cycle_type)


@mcp.tool()
async def get_cycle(
    session_id: SessionId,
    index: Annotated[int, Field(ge=0, description="Cycle index within the type, from 0")],
    cycle_type: Annotated[str | None, Field(description="Cycle type (default: all wakes)")] = None,
) -> dict:
    """One cycle: what woke it, its phases (start, duration, charge, mean and peak current) and the log lines inside it."""
    return await api.get(f"/api/sessions/{session_id}/cycles", type=cycle_type, index=index)


@mcp.tool()
async def battery_life(
    session_id: SessionId,
    capacity_mah: Annotated[float, Field(gt=0, description="Battery capacity in mAh")] = 1000,
    sleep_s: Annotated[float | None, Field(gt=0, description="What if: sleep this long per wake")] = None,
    without_phases: Annotated[list[str] | None, Field(description="What if: these phases didn't happen")] = None,
    cycle_type: Annotated[str | None, Field(description="What if: this whole-wake type happens every N wakes")] = None,
    every_n_wakes: Annotated[float | None, Field(ge=1, description="N for cycle_type")] = None,
) -> dict:
    """Battery life from the session's measured mix of wakes, and optionally a what-if. Null in a session without current."""
    return await api.request("GET", f"/api/sessions/{session_id}/battery", params={
        "capacity_mah": capacity_mah, "sleep_s": sleep_s, "without": without_phases or None,
        "type": cycle_type, "every": every_n_wakes})


# live ------------------------------------------------------------------------------------------------------------
@mcp.tool()
async def live_status() -> dict:
    """Right now: the instruments on this bench (how each is doing, what it provides), the current meter (connected,
    measuring; null: this bench has none), the board's power (what powers it, whether it can be switched from here, on,
    voltage, limit), the board on the bench (project, revision, controller), the serial logs (each source's use: main,
    extra, bus or off; which one is the main log), the session being recorded (if any; recorded: what it stores), and
    the logic analyzer's wiring: per channel the signal it reads, where its clip goes on the board on the bench (an
    outside point of its revision, else the pin), what it reads now, clips to move and the bench checks."""
    st = await api.get("/api/device/status")
    m, p = st.get("meter"), st.get("power") or {}
    sources = st.get("sources") or {}
    sess = st.get("session") or {}
    return {
        "time": iso(st.get("time")),
        "instruments": [{**{k: i.get(k) for k in ("id", "label", "state", "detail")},
                         **({"error": i["error"]} if i.get("error") else {}),
                         "provides": [x["kind"] if x["kind"] == x["id"] else f"{x['kind']}: {x['label']}" for x in i["provides"]]}
                        for i in await api.get("/api/instruments") if i.get("on_bench")],
        "meter": {"instrument": m.get("label"), "connected": m.get("connected"), "measuring": m.get("streaming"),
                  "error": m.get("error"), "lost_samples": (m.get("stream") or {}).get("lost"),
                  # someone reset the count on the website: it runs from then, not from when measuring started
                  **({"lost_samples_since": iso(m["stream"]["lost_since"])} if (m.get("stream") or {}).get("lost_since") else {})} if m else None,
        "power": {"by": p.get("by"), "can_switch": p.get("can_switch"), "on": p.get("on"), "voltage_mv": p.get("voltage_mv"),
                  "limit_mv": p.get("max_mv"), "mode": p.get("mode"),
                  # after a dropout during a recording: why the board didn't get its power back, or what it will get
                  **{k: p[k] for k in ("not_restored", "after_dropout") if p.get(k)}} if p.get("can_switch") else
                 {"by": p.get("by"), "can_switch": False, "note": NO_POWER},
        "timeline_clock": (st.get("timeline") or {}).get("clock"),
        "bench": _bench_brief(await api.get("/api/bench")),
        "serial_logs": {sid: {k: v for k, v in src.items() if k in ("label", "use", "connected", "baud", "lines", "error")}
                        for sid, src in sources.items()},
        "main_log": st.get("main_log"),
        "recording": _recording_brief(sess["session"], m) if sess.get("active") else None,
        "idle_power_off": st.get("idle_power_off"),
        "usb": usb_brief(sources.get("usb")),
        "last_flash": flash_brief(st.get("flash")),
        "wiring": await _wiring_brief(),
    }


async def _wiring_brief() -> dict | None:
    """The clip list (GET /api/bench/wiring), in a few words per channel. None: no analyzer on this bench."""
    try:
        w = await api.get("/api/bench/wiring")
    except ApiError:
        return None
    if not w.get("analyzer"):
        return None
    return {"clips": [{k: v for k, v in {"channel": c["name"], "reads_signal": c["label"],
                                          "use": (c.get("use") or {}).get("name"),
                                          "goes_on": c["at"], "on": c["on"], "reads_now": c["reads"],
                                          "move_from": (c.get("move") or {}).get("from")}.items() if v is not None}
                      for c in w["clips"]],
            "ground_goes_on": w.get("ground"),
            **({"move": [f"{m['name']} from {m['from']} to {m['to']}" for m in w["moves"]]} if w.get("moves") else {}),
            "checks": [c["message"] for c in w.get("checks") or []],
            "note": "the analyzer's channels are the bench's own settings: agents don't change them"}


def _recording_brief(s: dict, meter: dict | None) -> dict:
    """The running recording, and a word when a meter was plugged in after it started: that isn't recorded."""
    late = meter and meter.get("connected") and not any(x["kind"] == "current" for x in s.get("signals") or [])
    return {**s, **({"note": f"{meter['label']} connected: stop and start again to record its current"} if late else {})}


def _bench_brief(b: dict | None) -> dict | None:
    if not b:
        return None
    c = b["controller"]
    return {"project": b["project"]["name"], "project_id": b["project"]["id"], "revision": b["revision"]["name"],
            "controller": c["name"], "controller_id": c["id"], "type": c["type"]["name"], "mcu": c["type"]["mcu"],
            "voltage_mv": c["voltage_mv"], "limit_mv": c["limit_mv"],
            "wake_threshold_ua": b["settings"]["wake_threshold_ua"], "log_baud": b["settings"]["log_baud"]}


def usb_brief(u: dict | None) -> dict | None:
    if not u:
        return None
    return {"present": u.get("present"), "console_open": u.get("wanted"), "flashing": u.get("held"),
            "menu": u.get("menu"), "error": u.get("error"),
            "note": "present = the board is awake (the port disappears in deep sleep); while the console is open the board "
                    "can't deep-sleep"}


def flash_brief(f: dict | None) -> dict | None:
    if not f:
        return None
    return {"id": f.get("id"), "status": f.get("status"), "progress": f.get("progress"), "error": f.get("error"),
            **{k: f.get("meta", {}).get(k) for k in ("project", "env", "version", "git", "host")},
            "started": iso(f.get("created")), "finished": iso(f.get("finished")),
            "seconds": round(f["finished"] - f["created"], 1) if f.get("finished") else None,
            "power_cycled": f.get("power_cycled"), "recording": f.get("session_id"), "choice": f.get("choice"),
            "board": (f.get("board") or {}).get("label"),
            "waiting_for_bench": (f.get("question") or {}).get("from") if f.get("status") == "waiting_bench" else None}


@mcp.tool()
async def live_window(
    seconds: Annotated[float, Field(gt=0, le=300, description="How far back, from now (the buffer keeps ~5 min)")] = 10,
    points: Annotated[int, Field(ge=10, le=200, description="Rows in the current profile")] = 40,
    source: Source = None,
) -> dict:
    """The last N seconds of the live measurement: average / peak / charge, a coarse current profile
    (rows of [seconds_ago, mean_a, min_a, max_a]) and the serial lines from that time (the main log, or another
    source). On a bench without a current meter: the lines only."""
    st = await api.get("/api/device/status")
    buf = st.get("buffer") or {}
    period = buf.get("sample_period_s", 1e-5)
    end = buf.get("end_idx", 0)
    start = max(buf.get("start_idx", 0), end - round(seconds / period))
    if end - start < 10:
        return {"error": "no live data yet: capture just started"}
    stats, w = {}, {"start": start}
    if st.get("meter") is not None:
        stats = await api.get("/api/device/buffer/stats", start=start, end=end)
        w = await api.get("/api/device/buffer/window", start=start, end=end, points=points)
    k = w.get("bin_samples", 1)
    mean = w.get("mean") or w.get("current") or []
    mn = w.get("min") or w.get("current") or []
    mx = w.get("max") or w.get("current") or []
    rows = [[round((end - (w["start"] + i * k)) * period, 4), mean[i], mn[i], mx[i]] for i in range(len(mean))]
    lines = []
    sid = source or st.get("main_log")
    n = ((st.get("sources") or {}).get(sid) or {}).get("lines") or 0
    if n:
        end_wall = buf.get("end_wall") or st.get("time")
        got = await api.get(f"/api/device/sources/{sid}/lines", after_seq=max(-1, n - 1 - 500), limit=500)
        lines = [{"seconds_ago": round(end_wall - l["wall"], 3), "text": l["text"]} for l in got
                 if end_wall - l["wall"] <= (end - start) * period]
    out = {"seconds": (end - start) * period, "board_power": (st.get("power") or {}).get("on")}
    if st.get("meter") is None:
        return {**out, "current": f"not measured: {NO_METER}", "log": lines, "log_source": sid}
    return {**out, "mean_a": stats.get("mean_a"), "max_a": stats.get("max_a"), "min_a": stats.get("min_a"),
            "charge_c": stats.get("charge_c") if stats.get("mean_a") is not None else None, "lost_samples": stats.get("lost"),
            "columns": ["seconds_ago", "mean_a", "min_a", "max_a"], "rows": rows, "log": lines, "log_source": sid}


# phase rules and cycle types -----------------------------------------------------------------------------------
class Rule(BaseModel):
    name: str = Field(description="Phase name")
    pattern: str = Field(description="Text (or regex) of the log line that starts the phase")
    match: Literal["contains", "regex"] = "contains"
    color: str = Field("#8b949e", description="Colour in the web UI, #rrggbb")
    snap: bool = Field(False, description="Move the start onto the nearest current step (±20 ms)")


class TypeEnd(BaseModel):
    phase: str
    include: bool = Field(False, description="True: run through the end of this phase; false: stop when it starts")


class CycleType(BaseModel):
    name: str
    begin: str = Field(description="Phase that starts a cycle of this type")
    end: TypeEnd | None = Field(None, description="None: run until the next begin")
    must: list[str] = Field([], description="Only cycles that contain these phases")
    exclude: list[str] = Field([], description="Not cycles that contain any of these phases")
    woken_by: list[str] = Field([], description="Only cycles that begin in a wake with one of these wake reasons "
                                                "(e.g. Timer, GPIO; see woken_by in cycle_summary)")


@mcp.tool()
async def list_profiles() -> dict:
    """Phase rules: the Library's presets (kind "preset"), and each project's own rules (kind "project") and a
    revision's own (kind "revision"), copied from a preset once. Each with its phase rules (in order; the first starts
    a cycle), cycle types, and the sessions read with them (a preset has none)."""
    profiles = await api.get("/api/profiles")
    sessions = await api.get("/api/sessions")
    for p in profiles:
        p["kind"] = "preset" if p.get("project_id") is None else "project" if p.get("revision_id") is None else "revision"
        if p["kind"] != "preset":
            p["sessions"] = [s["id"] for s in sessions if s.get("profile_id") == p["id"]]
    return {"profiles": profiles}


@mcp.tool()
async def test_phase_rules(session_id: SessionId, rules: list[Rule]) -> dict:
    """Try phase rules on a session without saving: how many cycles there are and in how many each phase is found."""
    r = await api.request("POST", f"/api/sessions/{session_id}/phases/test", json={"rules": [x.model_dump() for x in rules]})
    return {"cycles": r["cycles"], "found": [{"phase": x.name, "in_cycles": n} for x, n in zip(rules, r["found"])]}


@mcp.tool()
async def test_cycle_types(session_id: SessionId, types: list[CycleType]) -> dict:
    """Try cycle types on a session (with its saved phase rules) without saving: cycles found per type and why
    others were left out."""
    r = await api.request("POST", f"/api/sessions/{session_id}/types/test", json={"types": [x.model_dump() for x in types]})
    return {"types": [{"type": t["name"], "kind": t["kind"], "cycles": len(t["instances"]), "left_out":
                       {"filtered": t["filtered"], "no_end_phase": t["no_end"], "gaps": t["gaps"]}, "error": t["error"]}
                      for t in r]}


@mcp.tool()
async def save_profile(
    profile_id: Annotated[int | None, Field(description="The rules to change (list_profiles; a session's profile_id are "
                                                        "its project's); leave out to make a new preset")] = None,
    name: Annotated[str | None, Field(description="A preset's name (required for a new one); a project's rules have none")] = None,
    rules: Annotated[list[Rule] | None, Field(description="All phase rules, in order (replaces them)")] = None,
    types: Annotated[list[CycleType] | None, Field(description="All cycle types (replaces them)")] = None,
    wake_pattern: Annotated[str | None, Field(description="Regex for the log line saying what woke the board; its first "
                                                          "group is the reason. Empty string = the default")] = None,
) -> dict:
    """Change a project's (or a revision's own) phase rules and/or cycle types: every session of it is read with them at
    once. Or make or change a preset in the Library, which touches no project (the user loads a preset in a project's
    Phases tab). Test first with test_phase_rules / test_cycle_types."""
    body: dict = {}
    if name:
        body["name"] = name
    if rules is not None:
        body["rules"] = [x.model_dump() for x in rules]
    if types is not None:
        body["types"] = [x.model_dump() for x in types]
    if wake_pattern is not None:
        body["wake_pattern"] = wake_pattern
    if profile_id is None:
        if not name:
            raise ApiError("a new preset needs a name")
        p = await api.request("POST", "/api/profiles", json=body)
    else:
        p = await api.request("PUT", f"/api/profiles/{profile_id}", json=body)
    return {"profile": p}


# the sensor library and a board's chips -------------------------------------------------------------------------
class ChipValue(BaseModel):
    name: str = Field(description="What it is, e.g. temperature")
    unit: str = Field("", description="e.g. °C, %RH, counts")
    expr: str = Field(description="Formula over the bytes that came back: numbers, + - * /, brackets and u8(i) s8(i) "
                                  "u16(i) s16(i) (big-endian), u16le(i) s16le(i), u24(i), u32(i) u32le(i); i = index of "
                                  "the first byte. E.g. -45 + 175 * u16(0) / 65535")


class ChipRegister(BaseModel):
    addr: int = Field(description="Register address (a number; 0x44 = 68)")
    name: str = Field(description="Name as in the datasheet, e.g. STATUS2")
    rw: Literal["r", "w", "rw"] = "rw"
    about: str = Field("", description="What it is, one line")
    fields: str = Field("", description="Its bits, e.g. bit 6 AVALID · bits 2:0 gain")
    bytes: int | None = Field(None, description="How many bytes a read returns, when not the chip's reg_bytes")
    values: list[ChipValue] = Field([], description="Readings from what a read returns")


class ChipCommand(BaseModel):
    code: int = Field(description="Command code (a number)")
    name: str = Field(description="e.g. measure (high precision)")
    reply: int = Field(0, description="Bytes it answers with (read separately, after the wait)")
    wait_ms: float | None = Field(None, description="Time before the answer is ready")
    about: str = ""
    values: list[ChipValue] = Field([], description="Readings from the answer")


class ChipBank(BaseModel):
    reg: int = Field(description="The register with the bank or page bit")
    mask: int = Field(description="The bit(s) that pick the bank, e.g. 0x10")
    about: str = Field("", description="Which bank holds which registers")


class ChipBus(BaseModel):
    bus: Literal["i2c", "spi"] = Field(description="The bus this entry is for; one entry per bus the chip can use")
    addresses: list[int] = Field([], description="I2C: the 7-bit addresses it can answer at (numbers)")
    read_bit: int | None = Field(None, description="SPI: the bit of the first byte that says read or write (usually 0x80)")
    read_when_set: bool | None = Field(None, description="SPI: True (default) = that bit set means read")
    inc_bit: int | None = Field(None, description="SPI: auto-increment bit, if any (ST: 0x40)")
    mode: int | None = Field(None, description="SPI mode 0-3 (leave out when the chip takes more than one)")
    max_hz: int | None = Field(None, description="SPI: highest clock the datasheet allows, in Hz")
    style: Literal["registers", "commands", "switch", "basic"] = Field(
        "basic", description="registers: write a register address then read / write address + data. commands: a "
                             "command, the answer read later. switch: an I2C switch (bit n opens port n). basic: no table")
    reg_bytes: Literal[1, 2] = Field(1, description="Data bytes per register")
    byte_order: Literal["big", "little"] = "big"
    registers: list[ChipRegister] = Field([], description="This bus's registers (repeat them for each bus, or differ)")
    commands: list[ChipCommand] = []
    ports: int | None = Field(None, description="I2C switch: number of ports")
    bank: ChipBank | None = Field(None, description="Only for chips that page their registers (AS7343, BME680 on SPI)")


class VRange(BaseModel):
    min_mv: int = Field(ge=100, le=60000, description="Lowest, in mV, e.g. 1710")
    max_mv: int = Field(ge=100, le=60000, description="Highest, in mV, e.g. 3600")


class PinsMax(BaseModel):
    kind: Literal["supply_plus", "fixed"] = Field(description="supply_plus: the datasheet gives the bus pins' absolute "
                                                              "maximum as the supply (or I/O supply) plus a margin, "
                                                              "e.g. VDD + 0.3 V; fixed: as one voltage, e.g. 3.6 V")
    mv: int = Field(ge=0, le=60000, description="supply_plus: the margin in mV (300); fixed: the voltage in mV (3600)")
    cap_mv: int | None = Field(None, ge=100, le=60000, description="supply_plus: a hard top the datasheet adds, e.g. 4800 "
                                                                   "for 'VDDIO + 0.3 V, at most 4.8 V'")
    of_supply: bool = Field(False, description="supply_plus on a chip with an I/O supply: the margin is over the main "
                                               "supply (VDD + 0.5 V) instead of the I/O supply")


class HighFrom(BaseModel):
    kind: Literal["ratio", "fixed"] = Field(description="The lowest input-high voltage (VIH min): a share of the supply "
                                                        "(or I/O supply), or a fixed voltage")
    ratio: float | None = Field(None, gt=0, le=1, description="ratio: e.g. 0.7 for 0.7 × VDD")
    mv: int | None = Field(None, ge=100, le=60000, description="fixed: in mV, e.g. 1260")


class ChipVoltage(BaseModel):
    supply: VRange = Field(description="The supply (VDD) operating range")
    io_supply: VRange | None = Field(None, description="Only when the chip has its own I/O supply pin (VDDIO): its range")
    io_over_supply_mv: int | None = Field(None, ge=0, le=2000, description="When the I/O supply may not exceed the supply "
                                                                           "by more than this, e.g. 100 for 'VDD_IO max = "
                                                                           "VDD + 0.1 V', 0 for 'at most VDD'")
    pins_max: PinsMax | None = Field(None, description="Absolute maximum on the I2C / SPI pins (against the I/O supply "
                                                       "when there is one)")
    high_from: HighFrom | None = Field(None, description="VIH min of the bus pins (against the I/O supply when there is one)")
    source: str = Field("", description="Document, revision and table, e.g. 'DS001046 v6-00, table 4 and 5'")
    notes: str = ""


class Converter(BaseModel):
    kind: Literal["ldo", "buck", "boost", "buck_boost"]
    input: VRange = Field(description="Input operating range")
    outputs_mv: list[int] = Field([], description="Fixed output voltages in mV the part comes in, e.g. [1800, 3300]")
    adjustable: VRange | None = Field(None, description="Adjustable output range, when it has one")
    dropout_mv: int | None = Field(None, ge=0, le=5000, description="LDO: dropout at its rated current, in mV")
    max_ma: int | None = Field(None, ge=1, le=100000, description="Rated output current, in mA")
    source: str = ""


class Shifter(BaseModel):
    a: VRange = Field(description="The A side's supply range (VCCA)")
    b: VRange = Field(description="The B side's supply range (VCCB)")
    a_below_b: bool = Field(False, description="The datasheet says VCCA must be at or below VCCB")
    gap_mv: int | None = Field(None, ge=0, le=5000, description="... and VCCB at least this much above VCCA, e.g. 600 "
                                                                "for the PCA9306 (VREF2 >= VREF1 + 0.6 V)")
    source: str = ""


class ChipTable(BaseModel):
    name: str = Field(description="Chip type, e.g. SHT4x, VEML7700 (a family name when the variants share a table)")
    vendor: str = ""
    kind: str = Field("", description="What it is, e.g. Ambient light")
    category: Literal["sensor", "switch", "memory", "clock", "display", "converter", "gpio", "power", "shifter", "other"] | None = Field(
        None, description="For the library's type filter: switch = I2C switch/mux, converter = ADC, current or battery "
                          "monitor, gpio = GPIO expander, power = voltage regulator (LDO, buck, boost; fill converter), "
                          "shifter = I2C level shifter (fill shifter). Only power and shifter parts may have no buses")
    tags: list[Literal["temperature",  # the same list as api chips.TAGS "humidity", "pressure", "gas", "co2", "light", "spectral", "uv", "infrared",
                       "acceleration", "rotation", "magnetic", "distance", "current", "voltage", "power", "battery",
                       "analog"]] = Field([], description="What it measures, as many as fit (its main functions only, "
                                                          "not e.g. an accelerometer's on-chip temperature sensor)")
    buses: list[ChipBus] = Field([], description="One entry per bus it talks on (I2C, SPI), each with its own settings and table")
    voltage: ChipVoltage | None = Field(None, description="Its supply and bus pin voltages, for the voltage checks; only "
                                                          "what the datasheet states")
    converter: Converter | None = Field(None, description="category power only: input and output")
    shifter: Shifter | None = Field(None, description="category shifter only: its two sides")
    datasheet: str = Field("", description="Which datasheet (title, document number, revision) the table comes from")
    datasheet_url: str = Field("", description="Link to that datasheet (https://...)")
    notes: str = ""


@mcp.tool()
async def chips_list() -> dict:
    """The sensor library: every chip type with its addresses, how complete its table is, whether it's checked
    (built-in tables are checked against their datasheet by the project; an agent's table until a person checks it),
    and which boards use it."""
    rows = await api.get("/api/chips")
    def bus(b: dict) -> dict:
        return {"bus": b["bus"], **({"addresses": [hex(a) for a in b.get("addresses", [])]} if b["bus"] == "i2c" else {}),
                "style": b.get("style", "basic"), "registers": len(b.get("registers", [])), "commands": len(b.get("commands", []))}
    return {"chips": [{"name": r["name"], "vendor": r["body"].get("vendor", ""), "kind": r["body"].get("kind", ""),
                       "category": r["body"].get("category"), "tags": r["body"].get("tags", []),
                       "buses": [bus(b) for b in r["body"].get("buses", [])],
                       "source": r["source"], "checked": r["checked"], "boards": r["boards"]} for r in rows]}


@mcp.tool()
async def chip_get(name: Annotated[str, Field(description="Chip type name, e.g. AS7343")]) -> dict:
    """One chip table from the sensor library, in the form chip_save takes."""
    for r in await api.get("/api/chips"):
        if r["name"].lower() == name.lower():
            return {"table": r["body"], "source": r["source"], "agent": r["agent"], "checked": r["checked"], "boards": r["boards"]}
    raise ApiError(f"{name} is not in the sensor library (chips_list shows what is)")


@mcp.tool()
async def chip_save(table: ChipTable, ctx: Context) -> dict:
    """Add a chip type to the sensor library, or replace its table (matched by name), e.g. from its datasheet.
    Only put in what the datasheet says: leave out registers or formulas you're not sure of, and name the datasheet
    and its revision. What you save is marked "by agent, not checked" until the user checks it in the Library →
    Chips and sensors; saving over a built-in table makes it yours (the user can put the built-in back). Needs
    "Agents may edit the sensor library" in Settings → Agents; if it's off, ask the user to switch it on."""
    body = table.model_dump(exclude_none=True)
    body["buses"] = [b.model_dump(exclude_none=True) for b in table.buses]
    for k in ("voltage", "converter", "shifter"):
        if getattr(table, k) is not None:
            body[k] = getattr(table, k).model_dump(exclude_none=True, exclude_defaults=True)
    who = hw.client_name(ctx)
    for r in await api.get("/api/chips"):
        if r["name"].lower() == table.name.lower():
            saved = await api.request("PUT", f"/api/chips/{r['id']}", json=body, agent=who)
            return {"updated": saved["name"], "checked": saved["checked"], "boards": saved["boards"]}
    saved = await api.request("POST", "/api/chips", json=body, agent=who)
    return {"added": saved["name"], "checked": saved["checked"]}


class Breakout(BaseModel):
    vin: VRange | None = Field(None, description="What its VIN pin takes (its regulator's input)")
    pins_max_mv: int | None = Field(None, ge=100, le=60000, description="The most its I2C pins take (5500 behind its own "
                                                                       "level shifter)")
    high_from_mv: int | None = Field(None, ge=100, le=60000, description="The lowest voltage its I2C pins read as high")


class SensorEdit(BaseModel):
    id: str | None = Field(None, description="The part's id (s1, s2, ... from project_sensors) to change it; leave out "
                                             "to match by name, or to add a part")
    role: str | None = Field(None, description="What it's there for, from the sensor library's tags (temperature, "
                                               "humidity, light, ...); left out for a library chip: its tags")
    name: str | None = Field(None, description="Its name on the board, e.g. Light north; empty = the chip's name")
    chip: str | None = Field(None, description="Chip type from the sensor library (chips_list); empty for a plain part "
                                               "(a soil probe, a button)")
    bus: Literal["i2c", "spi", "none"] | None = Field(None, description="i2c, spi (the logic analyzer's chip select), or "
                                                                        "none (no bus: analog, GPIO)")
    port: int | None = Field(None, ge=0, le=7, description="I2C: the switch port it's behind; leave out for the main bus")
    bus_no: int | None = Field(None, ge=1, le=8, description="I2C: which of the pin map's I2C buses it's on (the uses' "
                                                             "bus_no); leave out while the map has one bus (1)")
    address: int | None = Field(None, ge=3, le=0x77, description="I2C: 7-bit address in decimal, e.g. 68 for 0x44")
    switch: bool | None = Field(None, description="I2C: it's an I2C switch (its writes open ports)")
    notes: str | None = None
    rail: str | None = Field(None, max_length=40, description="The rail its supply (VDD) is on, by name: a board's (3V3, "
                                                             "Battery pads, 5V pin) or one of rail_map's (1V8); a "
                                                             "level shifter: its bus side. Empty string: not set (then "
                                                             "assumed on the controller's 3V3)")
    io_rail: str | None = Field(None, max_length=40, description="A chip with its own I/O supply (VDDIO): the rail that is "
                                                                "on, when not `rail`; a level shifter: its parts side. "
                                                                "Empty string: not set")
    behind: str | None = Field(None, description="I2C: the level shifter it sits behind (its part id s1.., or name); "
                                                 "empty string: on the bus itself. A level shifter is a part too: I2C, "
                                                 "no address")
    breakout: Breakout | None = Field(None, description="It's on a breakout board: the breakout's own ranges replace "
                                                        "the chip's (its VIN, what its I2C pins take, where they read "
                                                        "high); {} when on a breakout whose ranges aren't known (then "
                                                        "not checked)")


async def _revision(project: str | int | None, revision: str | None) -> tuple[dict, dict]:
    """The project and one of its revisions: by id or name; default the bench's (else the project's current one)."""
    if project is None:
        b = await api.get("/api/bench")
        if not b:
            raise ApiError("no board on the bench: give the project (project_list shows them)")
        project = b["project"]["id"]
        revision = revision or b["revision"]["name"]
    pid = None
    for p in await api.get("/api/projects"):
        if str(p["id"]) == str(project) or p["name"].lower() == str(project).lower():
            pid = p["id"]
            break
    if pid is None:
        raise ApiError(f"no project {project!r} (project_list shows them)")
    full = await api.get(f"/api/projects/{pid}")
    revs = full["revisions"]  # current first
    rev = next((r for r in revs if r["name"].lower() == revision.lower()), None) if revision else (revs[0] if revs else None)
    if rev is None:
        raise ApiError(f"{full['name']} has no revision {revision!r} (it has {', '.join(r['name'] for r in revs)})")
    return full, rev


def _part(s: dict) -> dict:
    return {k: s[k] for k in ("id", "role", "name", "chip", "bus", "bus_no", "port", "address", "switch", "notes", "place",
                              "status", "was", "rail", "io_rail", "behind", "breakout")
            if s.get(k) not in (None, "")}


def _controller_brief(c: dict) -> dict:
    return {"id": c["id"], "name": c["name"], "type": c["type"]["name"], "kind": c["type"]["kind"], "mcu": c["type"]["mcu"],
            "flash": c["type"]["flash_family"] or "no flash yet", "power_input": c["power_input"] or None,
            "voltage_mv": c["voltage_mv"], "limit_mv": c["limit_mv"], "on_bench": c.get("on_bench", False),
            "settings": {k: v for k, v in c["settings"].items() if k != "streams"}, "streams": c["settings"]["streams"],
            "from": c["from"], "sessions": c.get("sessions", 0),
            "last_session": (c.get("last_session") or {}).get("id"), **({"notes": c["notes"]} if c.get("notes") else {})}


@mcp.tool()
async def project_list() -> dict:
    """The projects (one sensor node each): their hardware revisions (current, old, retired), the current
    revision's controllers (the real boards), how many sessions, and which board is on the bench. Read-only.
    builtin: Scratch, the built-in project for a board that isn't part of one (a Generic board or any library board)."""
    rows = await api.get("/api/projects")
    bench = await api.get("/api/bench")
    return {"bench": _bench_brief(bench), "projects": [
        {"id": p["id"], "name": p["name"], "revisions": [f"{r['name']} ({r['status']})" for r in p["revisions"]],
         "current": p["current"], "controllers": [f"{c['name']} ({c['type_name']})" for c in p["controllers"]],
         "sessions": p["sessions"], "last_session_at": p["last_session_at"], **({"builtin": True} if p.get("scratch") else {}),
         **({"notes": p["notes"][:300]} if p.get("notes") else {})} for p in rows]}


@mcp.tool()
async def project_get(
    project: Annotated[str, Field(description="Project name or id (project_list)")],
    revision: Annotated[str | None, Field(description="One hardware revision by name (default: all of them)")] = None,
) -> dict:
    """One project: its settings (phase rules, wake threshold, log speed, stream uses) and per hardware revision its
    own phase rules if it has them (profile_id, else it follows the project), its controllers (library entry, power
    input, voltage and limit, the settings that apply to each and where each comes from: project, revision or
    controller), its parts (role, chip, where it sits; replaced / moved / added against the revision before, and what
    it dropped) and I2C address clashes. Read-only."""
    full, rev = await _revision(project, revision)
    revs = [rev] if revision else full["revisions"]
    return {"id": full["id"], "name": full["name"], "notes": full["notes"],
            "settings": {"profile_id": full["profile_id"], "phases": full["phases"],
                         "wake_threshold_ua": full["wake_threshold_ua"], "log_baud": full["log_baud"], "streams": full["streams"]},
            "sessions": full["sessions"],
            "revisions": [{"id": r["id"], "name": r["name"], "status": r["status"], "before": r["before"],
                           "notes": r["notes"], "profile_id": r.get("profile_id"), "overrides": r["overrides"], "power": r["power"], "sessions": r["sessions"],
                           "one_controller": r["single"], "controllers": [_controller_brief(c) for c in r["controllers"]],
                           "sensors": [_part(s) for s in r["sensors"]], "removed": r["removed"],
                           "clashes": [c["message"] for c in r["clashes"]]} for r in revs]}


@mcp.tool()
async def project_sensors(
    project: Annotated[str | None, Field(description="Project name or id; default: the bench's")] = None,
    revision: Annotated[str | None, Field(description="Revision name; default: the bench's, else the current one")] = None,
) -> dict:
    """A revision's parts list: each part's id, role, chip (sensor library type), name, where it sits (I2C main bus
    or switch port and address, SPI, or no bus), how it changed against the revision before, and I2C clashes."""
    full, rev = await _revision(project, revision)
    return {"project": full["name"], "revision": rev["name"], "sensors": [_part(s) for s in rev["sensors"]],
            "removed": rev["removed"], "clashes": [c["message"] for c in rev["clashes"]]}


@mcp.tool()
async def set_project_sensors(
    sensors: Annotated[list[SensorEdit], Field(description="Parts to add or change: by id, else by name (only the "
                                                           "fields given change)")] = [],
    remove: Annotated[list[str], Field(description="Parts to take off, by id or name")] = [],
    project: Annotated[str | None, Field(description="Project name or id; default: the bench's")] = None,
    revision: Annotated[str | None, Field(description="Revision name; default: the bench's, else the current one")] = None,
) -> dict:
    """Add parts to a revision's parts list (from the sensor library, or plain parts), change or remove them; the
    others stay as they are. Needs "Agents may edit the library" in Settings → Agents."""
    full, rev = await _revision(project, revision)
    now = [{k: v for k, v in s.items() if k in SensorEdit.model_fields} for s in await api.get(f"/api/revisions/{rev['id']}/sensors")]

    def find(key: str) -> dict | None:
        k = key.lower()
        return next((s for s in now if s.get("id") == key), None) or next(
            (s for s in now if (s.get("name") or s.get("chip") or "").lower() == k), None)
    for key in remove:
        hit = find(key)
        if hit is None:
            raise ApiError(f"no part {key!r} in {full['name']} {rev['name']}")
        now.remove(hit)
    for e in sensors:
        d = e.model_dump(exclude_none=True)
        hit = find(e.id) if e.id else (find(e.name) if e.name else None)
        if e.id and hit is None:
            raise ApiError(f"no part {e.id} in {full['name']} {rev['name']}")
        if d.get("behind"):
            sh = find(d["behind"])
            if sh is None:
                raise ApiError(f"no part {d['behind']!r} to sit behind in {full['name']} {rev['name']}")
            if not sh.get("id"):
                raise ApiError(f"{d['behind']} is new: add it first, then put parts behind it in a second call")
            d["behind"] = sh["id"]
        if hit:
            if "chip" in d and (hit.get("chip") or "").lower() != d["chip"].lower() and "role" not in d:
                hit["role"] = ""  # the new chip's tags
            hit.update(d)
            for k in ("port", "address", "switch", "bus_no", "behind"):
                if hit.get("bus") != "i2c":
                    hit.pop(k, None)
        else:
            now.append(hit := d)
        for k in ("rail", "io_rail", "behind"):
            if hit.get(k) == "":
                hit.pop(k)  # not set
    saved = await api.request("PUT", f"/api/revisions/{rev['id']}/sensors", json=now)
    return {"project": full["name"], "revision": rev["name"], "sensors": saved}


PIN_KINDS = Literal["i2c_sda", "i2c_scl", "spi_clk", "spi_mosi", "spi_miso", "spi_cs", "uart_tx", "uart_rx", "output",
                    "input", "interrupt", "analog", "other", "pwm_out", "pulse_in", "i2s_clk", "i2s_ws", "i2s_din",
                    "i2s_dout", "can_tx", "can_rx"]
BUS_KINDS = ("i2c_sda", "i2c_scl", "spi_clk", "spi_mosi", "spi_miso", "spi_cs", "uart_tx", "uart_rx")


class PinUseEdit(BaseModel):
    id: str | None = Field(None, description="The use's id (u1, u2, ... from pin_map) to change it; leave out to match by "
                                             "name, or to add a use")
    pin: str | None = Field(None, max_length=24, description="The pin's name as the board prints it (D4, GP2, a module "
                                                             "pad number, or a bare chip's GPIO5)")
    name: str | None = Field(None, max_length=40, description="What it does here, short: SDA, Log TX, Sensor power, LED data")
    kind: PIN_KINDS | None = Field(None, description="i2c_sda / i2c_scl, spi_clk / spi_mosi / spi_miso / spi_cs, uart_tx "
                                                      "(the board sends) / uart_rx, output, input, interrupt, analog "
                                                      "(analog in), pwm_out (LED dimming, buzzer, heater, fan), pulse_in "
                                                      "(pulse in / counter: flow meter, anemometer, a fan's tach), i2s_clk "
                                                      "/ i2s_ws (word select) / i2s_din / i2s_dout (I2S mics and amps), "
                                                      "can_tx / can_rx (to a CAN transceiver), other (e.g. a supply pin)")
    bus_no: int | None = Field(None, ge=1, le=8, description="I2C, SPI and UART only: which bus, 1 (the default) or 2, "
                                                             "... when the board has two, e.g. a second I2C bus; the "
                                                             "checks go per bus")
    parts: list[str] | None = Field(None, description="The parts it serves (sensor ids s1.. or names from project_sensors), "
                                                      "e.g. the sensors a power pin switches")
    wake: bool | None = Field(None, description="interrupt only: it wakes the board from deep sleep")
    notes: str | None = Field(None, max_length=300)


class PinPointEdit(BaseModel):
    id: str | None = Field(None, description="The point's id (x1, x2, ... from pin_map) to change it; leave out to match by "
                                             "`at`, or to add a point")
    at: str | None = Field(None, max_length=24, description="Where it is on the PCB, as printed: J1-3, TP1")
    group: str | None = Field(None, max_length=24, description="The connector it's on (J1); left out: from `at`")
    signal: str | None = Field(None, max_length=40, description="What it carries: a use's id or name (SDA, Log TX: the "
                                                               "point carries what that pin does), 3V3, GND, or another "
                                                               "name (5V, EN)")
    notes: str | None = Field(None, max_length=300)


def _by(u: dict) -> str:
    if u.get("source") != "agent":
        return "you"
    return f"agent {u.get('agent') or ''}".strip() + (", checked" if u.get("checked") else ", not checked")


def _pin_map(m: dict, project: str) -> dict:
    labels = {s["id"]: s["label"] for s in m["sensors"]}

    def check(c: dict) -> str:
        return c["message"] + (f" [marked fine: {c['fine']}]" if c.get("fine") else "")

    def can(p: dict) -> str:
        bits = [p["gpio"]] if p.get("gpio") else ["no GPIO"]
        bits += [p["adc"]] if p.get("adc") else []
        bits += [c for c in p.get("can", []) if c not in ("pwm", "adc")]
        bits += [f"can be {', '.join(p['options'])}"] if p.get("options") else []
        bits += [f"board's {o}" for o in p.get("onboard", [])]
        return " · ".join(bits)

    def any_gpio(b: dict) -> list[str]:
        return [f["name"] for f in b.get("features") or [] if f.get("pins") == "any"]
    return {"project": project, "revision": m["revision"]["name"], "before": m["before"],
            "uses": [{k: v for k, v in {"id": u["id"], "pin": u["pin"], "name": u["name"], "kind": u["kind"],
                                        "bus_no": (u.get("bus_no") or 1) if u["kind"] in BUS_KINDS else None,
                                        "parts": [labels.get(i, i) for i in u.get("for") or []] or None,
                                        "wake": u.get("wake"), "notes": u.get("notes") or None, "by": _by(u),
                                        "since_before": (f"moved from {u['was']}" if u.get("status") == "moved"
                                                         else u.get("status")) if m["before"] else None}.items()
                      if v is not None} for u in m["uses"]],
            **({"gone": m["gone"]} if m["gone"] else {}),
            "points": [{k: v for k, v in {"id": p["id"], "at": p["at"], "group": p.get("group") or None,
                                          "carries": p.get("label") or p["signal"], "pin": p.get("pin"),
                                          "notes": p.get("notes") or None, "by": _by(p)}.items() if v is not None}
                       for p in m.get("points") or []],
            "boards": [{"entry": b["name"], "controllers": b["controllers"], "mcu": b["mcu"],
                        "pins": {p["pin"]: can(p) for p in b["pins"]},
                        **({"any_gpio_also_does": any_gpio(b)} if any_gpio(b) else {}),
                        "checks": [check(c) for c in b["checks"]]}
                       for b in m["boards"]],
            "checks": [check(c) for c in m["checks"]]}


@mcp.tool()
async def pin_map(
    project: Annotated[str | None, Field(description="Project name or id; default: the bench's")] = None,
    revision: Annotated[str | None, Field(description="Revision name; default: the bench's, else the current one")] = None,
) -> dict:
    """A revision's pin map: each use (level 1: id, pin, name, kind, the bus number of an I2C / SPI / UART use, the
    parts it serves, whether it wakes, who wrote it and whether a person checked it, how it changed against the
    revision before) and the uses that are gone; the
    outside points of the design (level 2: connectors and test points you can clip on, what each carries and the pin
    behind it; none on a dev board without a carrier: its own pins are the points); per library entry of its
    controllers every pin with its GPIO and what it can do (on a pick-a-few chip what it can be: "I2C1 SDA"), the
    features any GPIO can do, and the design checks (a warning a person marked fine says why): per bus (a bus missing
    a line), more uses than the chip has of a peripheral, a pin that can't do its use on a pick-a-few chip (RP2040,
    STM32, SAMD21, RA4M1; never on an any-pin chip such as the ESP32 or nRF52), one bus split over two blocks (I2C0 and
    I2C1), PWM outputs sharing an RP2040 slice, nRF54 clock lines off a clock pin. Empty uses: nothing is filled in
    yet. The chip's full feature list: controller_get on its MCU."""
    full, rev = await _revision(project, revision)
    return _pin_map(await api.get(f"/api/revisions/{rev['id']}/pins"), full["name"])


@mcp.tool()
async def set_pin_map(
    ctx: Context,
    uses: Annotated[list[PinUseEdit], Field(description="Uses to add or change: by id, else by name (only the fields "
                                                         "given change; a new one needs pin, name and kind)")] = [],
    remove: Annotated[list[str], Field(description="Uses to take off, by id or name")] = [],
    points: Annotated[list[PinPointEdit], Field(description="Outside points to add or change: by id, else by `at` (only "
                                                             "the fields given change; a new one needs at and signal)")] = [],
    remove_points: Annotated[list[str], Field(description="Outside points to take off, by id or at")] = [],
    project: Annotated[str | None, Field(description="Project name or id; default: the bench's")] = None,
    revision: Annotated[str | None, Field(description="Revision name; default: the bench's, else the current one")] = None,
) -> dict:
    """Add uses (level 1: what a pin of the module or dev board does) and outside points (level 2: a carrier PCB's
    connectors and test points, and what each carries) to a revision's pin map, change or remove them; the others stay.
    Use the pin names the board prints (pin_map lists them per board). What you save is marked "by agent, not checked"
    until the user ticks it. Never touches the logic analyzer's channels. Needs "Agents may edit the library" in
    Settings → Agents; if it's off, ask the user to switch it on."""
    full, rev = await _revision(project, revision)
    m = await api.get(f"/api/revisions/{rev['id']}/pins")
    now = [dict(u) for u in m["uses"]]
    parts = {s["id"]: s for s in m["sensors"]}

    def find(key: str) -> dict | None:  # a use added in this call has no id yet
        return next((u for u in now if u.get("id") == key), None) or next(
            (u for u in now if u["name"].lower() == key.lower()), None)

    def part(key: str) -> str:
        if key in parts:
            return key
        hit = [s["id"] for s in m["sensors"] if s["label"].lower() == key.lower()]
        if len(hit) != 1:
            raise ApiError(f"no part {key!r} in {full['name']} {rev['name']} (project_sensors lists them)" if not hit
                           else f"{len(hit)} parts are called {key!r}: give its id")
        return hit[0]
    for key in remove:
        hit = find(key)
        if hit is None:
            raise ApiError(f"no use {key!r} in the pin map of {full['name']} {rev['name']}")
        now.remove(hit)
    for e in uses:
        d = e.model_dump(exclude_none=True, exclude={"id", "parts"})
        if e.parts is not None:
            d["for"] = [part(k) for k in e.parts]
        hit = find(e.id) if e.id else (find(e.name) if e.name else None)
        if e.id and hit is None:
            raise ApiError(f"no use {e.id} in the pin map of {full['name']} {rev['name']}")
        if hit:
            if not e.id:
                d.pop("name", None)  # matched by name: a rename goes by id
            hit.update(d)
            if hit.get("kind") != "interrupt":
                hit.pop("wake", None)
            if hit.get("kind") not in BUS_KINDS:
                hit.pop("bus_no", None)
        else:
            now.append(d)
    body: dict = {"uses": now}
    if points or remove_points:
        pts = [{k: p[k] for k in ("id", "at", "group", "signal", "notes", "checked") if k in p} for p in m.get("points") or []]

        def find_point(key: str) -> dict | None:
            return next((p for p in pts if p["id"] == key), None) or next(
                (p for p in pts if p["at"].lower() == key.lower()), None)
        for key in remove_points:
            hit = find_point(key)
            if hit is None:
                raise ApiError(f"no point {key!r} in the pin map of {full['name']} {rev['name']}")
            pts.remove(hit)
        for e in points:
            d = e.model_dump(exclude_none=True, exclude={"id"})
            hit = find_point(e.id) if e.id else (find_point(e.at) if e.at else None)
            if e.id and hit is None:
                raise ApiError(f"no point {e.id} in the pin map of {full['name']} {rev['name']}")
            if hit:
                if not e.id:
                    d.pop("at", None)  # matched by its place: a move goes by id
                if "at" in d and "group" not in d:
                    hit["group"] = ""  # from the new place
                hit.update(d)
            elif not (e.at and e.signal):
                raise ApiError("a new point needs at and signal")
            else:
                pts.append(d)
        body["points"] = pts
    saved = await api.request("PUT", f"/api/revisions/{rev['id']}/pins", json=body, agent=hw.client_name(ctx))
    return _pin_map(saved, full["name"])


class RailEdit(BaseModel):
    id: str | None = Field(None, description="The rail's id (r1, r2, ... from rail_map) to change it; leave out to "
                                             "match by name, or to add a rail")
    name: str | None = Field(None, max_length=24, description="Its name as the schematic says it: 1V8, VDD_SENS, 5V")
    from_: str | None = Field(None, alias="from", max_length=40,
                              description="The rail it's made from, by name: a board's (3V3, Battery pads, 5V pin) or "
                                          "another of yours")
    part: str | None = Field(None, max_length=48, description="The power part that makes it (an LDO, buck or boost from "
                                                              "chips_list, category power); empty string: typed, no part")
    mv: int | None = Field(None, ge=100, le=60000, description="Its voltage in mV; left out with a part that has one "
                                                               "fixed output: that one")
    notes: str | None = Field(None, max_length=300)
    model_config = {"populate_by_name": True}


class PullUpEdit(BaseModel):
    bus_no: int = Field(1, ge=1, le=8, description="The I2C bus (the pin map's bus number)")
    port: int | None = Field(None, ge=0, le=7, description="A switch port with its own pull-ups (a different voltage than "
                                                           "the bus); leave out for the bus itself")
    rail: str = Field(max_length=40, description="The rail its pull-up resistors go to, by name; empty string: take "
                                                 "this row off")


def _lines(nodes: list[dict], pre: str | None = None) -> list[str]:
    """A tree as text: "└ 1V8 (TLV755P · your PCB): 1.8 V ✓"."""
    out = []
    marks = {"ok": " ✓", "warn": " ⚠", "none": " (not checked)"}
    for i, n in enumerate(nodes):
        last = i == len(nodes) - 1
        br = "" if pre is None else ("└ " if last else "├ ")
        bits = [n["label"]] + ([f"[{', '.join(n['tags'])}]"] if n["tags"] else []) + ([f"({n['why']})"] if n["why"] else [])
        val = f": {n['value']}" if n["value"] else ""
        out.append(f"{pre or ''}{br}{' '.join(bits)}{val}{marks.get(n['state'], '')}")
        out += _lines(n["children"], "" if pre is None else pre + ("   " if last else "│  "))
    return out


def _power(m: dict, project: str) -> dict:
    labels = {p["id"]: p["label"] for p in m["parts"]}

    def check(c: dict) -> str:
        return c["message"] + (f" [marked fine: {c['fine']}]" if c.get("fine") else "")

    def rail(r: dict) -> dict:
        return {k: v for k, v in {"id": r["id"], "name": r["name"], "from": r["from"], "part": r.get("part"),
                                  "mv": r.get("mv"), "notes": r.get("notes") or None, "by": _by(r),
                                  "since_before": r.get("status") if m["before"] else None}.items() if v is not None}

    def pull(p: dict) -> str:
        return f"bus {p['bus_no']}{'' if p.get('port') is None else f' port {p['port']}'} on {p['rail']}"

    def part(p: dict) -> dict:
        return {k: v for k, v in {"id": p["id"], "part": p["label"], "rail": p.get("rail"), "io_rail": p.get("io_rail"),
                                  "behind": labels.get(p.get("behind"), p.get("behind")), "breakout": p.get("breakout")}.items()
                if v is not None}
    return {"project": project, "revision": m["revision"]["name"], "before": m["before"],
            "rails": [rail(r) for r in m["rails"]], **({"gone": m["gone"]} if m["gone"] else {}),
            "pullups": [pull(p) for p in m["pullups"]],
            "parts": [part(p) for p in m["parts"] if p["bus"] != "none" or p.get("rail") or p.get("chip")],
            "boards": [{"entry": b["name"], "controllers": b["controllers"], "mcu": b["mcu"], "io_rail": b["io"],
                        "power_tree": _lines(b["power"]), "i2c_tree": _lines(b["i2c"]),
                        "checks": [check(c) for c in b["checks"]]} for b in m["boards"]]}


@mcp.tool()
async def rail_map(
    project: Annotated[str | None, Field(description="Project name or id; default: the bench's")] = None,
    revision: Annotated[str | None, Field(description="Revision name; default: the bench's, else the current one")] = None,
) -> dict:
    """A revision's power design and voltage checks. Its rails: the ones your PCB makes (id, name, the rail it's made
    from, the power part, voltage, who wrote it, how it changed against the revision before); the I2C pull-ups (per bus,
    and switch ports with their own); per part the rails it's on (rail: VDD; io_rail: VDDIO, or a level shifter's
    parts side), the shifter it's behind, a breakout's ranges. Per library entry of the controllers: the power tree
    (power input → the board's 3V3 → your rails → parts) and the I2C tree (the controller's pins → bus → switch port →
    part), with ✓ / ⚠, and the checks: a part's supply and I/O supply against its rails (a battery at both ends), its
    I2C pins against the voltage they're pulled up to (too high to take, too low to read high), converters' input,
    headroom and output, level shifter sides, the controller's own pins; notes for what isn't set (assumed on the
    controller's 3V3) or has no voltages in the sensor library. A warning a person marked fine says why."""
    full, rev = await _revision(project, revision)
    return _power(await api.get(f"/api/revisions/{rev['id']}/power"), full["name"])


@mcp.tool()
async def set_rail_map(
    ctx: Context,
    rails: Annotated[list[RailEdit], Field(description="Rails your PCB makes to add or change: by id, else by name (only "
                                                       "the fields given change; a new one needs name, from, and a part "
                                                       "or mv)")] = [],
    remove_rails: Annotated[list[str], Field(description="Rails to take off, by id or name")] = [],
    pullups: Annotated[list[PullUpEdit], Field(description="Where each I2C bus is pulled up: per bus (and switch port with "
                                                           "its own pull-ups) the rail; replaces that row")] = [],
    project: Annotated[str | None, Field(description="Project name or id; default: the bench's")] = None,
    revision: Annotated[str | None, Field(description="Revision name; default: the bench's, else the current one")] = None,
) -> dict:
    """Fill a revision's power design, e.g. from its schematic: the rails your PCB makes (an LDO making 1V8 from 3V3:
    the part from chips_list, category power) and the rail each I2C bus is pulled up to. The board's own rails (its
    power inputs, its 3V3) come from the controller library: don't add those. Which rail each part is on goes with
    set_project_sensors (rail, io_rail, behind). What you save is marked "by agent, not checked" until the user ticks
    it; only the user marks a warning fine. Needs "Agents may edit the library" in Settings → Agents; if it's off, ask
    the user to switch it on."""
    full, rev = await _revision(project, revision)
    m = await api.get(f"/api/revisions/{rev['id']}/power")
    now = [{k: r[k] for k in ("id", "name", "from", "part", "mv", "notes") if r.get(k) is not None} for r in m["rails"]]

    def find(key: str) -> dict | None:
        return next((r for r in now if r.get("id") == key), None) or next(
            (r for r in now if r["name"].lower() == key.lower()), None)
    for key in remove_rails:
        hit = find(key)
        if hit is None:
            raise ApiError(f"no rail {key!r} in the power design of {full['name']} {rev['name']}")
        now.remove(hit)
    for e in rails:
        d = e.model_dump(exclude_none=True, by_alias=True, exclude={"id"})
        hit = find(e.id) if e.id else (find(e.name) if e.name else None)
        if e.id and hit is None:
            raise ApiError(f"no rail {e.id} in the power design of {full['name']} {rev['name']}")
        if hit:
            if not e.id:
                d.pop("name", None)  # matched by name: a rename goes by id
            if "part" in d and "mv" not in d:
                hit.pop("mv", None)  # the new part's voltage
            hit.update(d)
            if hit.get("part") == "":
                hit.pop("part")
        elif not (e.name and e.from_):
            raise ApiError("a new rail needs name and from")
        else:
            now.append({k: v for k, v in d.items() if v != ""})
    ups = {(p["bus_no"], p.get("port")): p for p in m["pullups"]}
    for p in pullups:
        if p.rail.strip():
            ups[(p.bus_no, p.port)] = {"bus_no": p.bus_no, **({"port": p.port} if p.port is not None else {}), "rail": p.rail}
        else:
            ups.pop((p.bus_no, p.port), None)
    saved = await api.request("PUT", f"/api/revisions/{rev['id']}/power", json={"rails": now, "pullups": list(ups.values())},
                              agent=hw.client_name(ctx))
    return _power(saved, full["name"])


@mcp.tool()
async def bus_decode(seconds: Annotated[float, Field(gt=0, le=30, description="How many of the last seconds")] = 5) -> dict:
    """Decode the logic analyzer's last seconds of I2C/SPI (it keeps 30 s) without putting them on the timeline: the
    messages (address, writes and reads with their bytes, NACK) with times, and the board's chips. Use it to check a
    chip table against what the board really sends. Needs the analyzer module, streaming."""
    r = await api.request("POST", "/api/modules/analyzer/decode", json={"seconds": seconds, "post": False})
    items = r.get("items", [])
    out = [{"time": iso(i["t"]), "kind": i["kind"], **{k: v for k, v in i["data"].items() if k != "label"}} for i in items[:400]]
    chips = {}
    try:
        b = await api.get("/api/bench")
        if b:
            chips = await api.get(f"/api/revisions/{b['revision']['id']}/bus-chips")
    except ApiError:
        pass
    return {"seconds": seconds, "found": r.get("found"), "shown": len(out), "truncated": r.get("truncated") or len(items) > 400,
            "messages": out, "board_chips": chips}


@mcp.tool()
async def session_bus(
    session_id: SessionId,
    start_s: StartS = None, end_s: EndS = None,
    cycle: Annotated[int | None, Field(ge=0, description="One cycle (index from 0, as cycle_summary / get_cycle count "
                                                         "them) instead of start_s / end_s")] = None,
    cycle_type: Annotated[str | None, Field(description="The cycle's type (default: all wakes)")] = None,
    chip: Annotated[str | None, Field(description="Only chips whose name, type or place contains this, e.g. VEML "
                                                  "or port 2")] = None,
    limit: Annotated[int, Field(ge=1, le=2000)] = 300,
) -> dict:
    """The I2C / SPI messages the logic analyzer decoded during a recording (around each wake, or all of it), and the
    frames of its UART pin when that's used as a bus (a GPS), read only. Each message: time (t_s, session seconds),
    chip (its name on the board, else its type; UART), where it sits (m:0x44 on the main bus, port 2:0x10 behind the
    I2C switch, uart), kind (reg = register read, set = register write, cmd = command and its answer, probe, read,
    write, spi, uart), the register or command name and readings from the sensor library, and the bytes (a UART
    frame: text, or hex). The same message repeated in a row is one entry with times, every_ms and the last
    reading. decoded.missed: stretches the analyzer couldn't decode, or that weren't stored (and why)."""
    if cycle is not None:
        c = await api.get(f"/api/sessions/{session_id}/cycles", type=cycle_type, index=cycle)
        start_s, end_s = c["start_s"], c["end_s"]
    return await api.get(f"/api/sessions/{session_id}/bus/named", start_s=start_s, end_s=end_s, chip=chip, limit=limit)


# the controller library: MCUs, modules, dev boards ---------------------------------------------------------------
_CAN = Literal["adc", "dac", "touch", "pwm", "wake", "strap", "usb", "jtag", "swd", "flash", "input_only", "nfc", "xtal",
               "reset"]  # the same list as api controllers.CAN
_DEFAULT = Literal["i2c_sda", "i2c_scl", "uart_tx", "uart_rx", "spi_sck", "spi_miso", "spi_mosi", "spi_cs", "usb_dp",
                   "usb_dm"]


class CtlVoltage(BaseModel):
    min_mv: int = Field(description="Lowest supply voltage in mV, e.g. 3000")
    max_mv: int = Field(description="Highest supply voltage in mV, e.g. 3600")


class CtlGpio(BaseModel):
    name: str = Field(description="As the datasheet names it: GPIO4, P0.02, PA02, GP26 is GPIO26")
    can: list[_CAN] = Field([], description="What it can do: adc, dac, touch, pwm, wake (wakes the chip from deep sleep "
                                            "/ System OFF / DORMANT), strap (strapping / boot-mode pin), usb, jtag, swd, "
                                            "flash (used by in-package or module flash / PSRAM), input_only, nfc, xtal, reset")
    adc: str = Field("", description="Its ADC channel, e.g. ADC1_CH0 or AIN7")
    options: list[str] = Field([], description="Only on a chip where a peripheral goes on one of a few pins (RP2040 "
                                               "function select, STM32 alternate functions, SAMD21 SERCOM pads): what "
                                               "this GPIO can be, as the datasheet's table writes it, e.g. \"I2C1 SDA\", "
                                               "\"PWM3 A\", \"TIM2_CH1 (AF1)\". Leave empty on ESP32 / nRF (any pin)")
    notes: str = Field("", description="e.g. LP_GPIO0, TOUCH4, U0TXD")


_FEATURE_KIND = Literal["pwm", "motor_pwm", "pulse_counter", "capture", "timer", "rtc", "i2c", "spi", "uart", "i2s", "pdm",
                        "can", "usb", "rmt", "pio", "adc", "dac", "touch", "comparator", "wake", "sdio", "ethernet",
                        "other"]  # the same list as api controllers.FEATURE_KINDS


class CtlFeature(BaseModel):
    kind: _FEATURE_KIND = Field(description="What it is: pwm, motor_pwm, pulse_counter, capture, timer, rtc, i2c, spi, "
                                            "uart, i2s, pdm, can, usb, rmt, pio, adc, dac, touch, comparator, wake, "
                                            "sdio, ethernet, other")
    name: str = Field(description="As the datasheet names it, e.g. LED PWM (LEDC), LP I2C, TIM2 / TIM3, SERCOM0-5")
    count: str = Field("", description="How many, as the datasheet says it, e.g. 6 channels, 2 × 54-bit, 4 units × 2 channels")
    pins: Literal["any", "none", "per-gpio"] | dict[str, list[str]] = Field(
        description='Where it goes: "any" (any GPIO: a GPIO matrix, nRF PSEL), "none" (no pins of its own: a timer), '
                    '"per-gpio" (the GPIOs\' own can flags say which: adc, dac, touch, wake), or per signal the GPIOs it '
                    'can be on, e.g. {"SDA": ["GPIO6"], "SCL": ["GPIO7"]} (one GPIO: fixed; more: pick one). Every '
                    'GPIO must be one of the MCU\'s')
    sleep: bool = Field(False, description="Only if the datasheet says it works in deep sleep / System OFF / Standby")
    notes: str = ""
    source: str = Field("", description="Where in the datasheet: version, section, table")


class CtlPin(BaseModel):
    pin: str = Field(description="As printed on the board (D0, J1-3, GP0) or the module's pad number")
    gpio: str | None = Field(None, description="The MCU GPIO it is; leave out for power, ground and reset pins")
    label: str = Field("", description="What's printed next to it, e.g. A0 SDA, TX, MOSI")
    default: list[_DEFAULT] = Field([], description="Default bus function(s) the board marks on it")
    notes: str = ""


class CtlPower(BaseModel):
    name: str = Field(description="e.g. Battery pads, 5V pin, 3V3 pin, VSYS pin")
    pin: str = ""
    min_mv: int | None = Field(None, description="Lowest voltage the maker allows here, in mV")
    max_mv: int | None = Field(None, description="Highest voltage the maker allows here, in mV")
    charger: bool = Field(False, description="A charger on the board charges a battery on this input")
    notes: str = ""


class CtlUsb(BaseModel):
    connector: str = Field(description="USB-C, Micro-USB")
    kind: Literal["native", "bridge", ""] = Field("", description="native: the chip's own USB; bridge: a USB-to-UART "
                                                                  "chip; empty: the maker doesn't say")
    bridge: str = Field("", description="The bridge chip, e.g. CP2102N")
    needs_vbus: bool | None = Field(None, description="Needs 5 V on the cable to work (only if the datasheet says)")
    notes: str = ""


class CtlPart(BaseModel):
    name: str = Field(description="e.g. User LED, BOOT button, IMU, RF switch power")
    gpio: list[str] = Field([], description="The GPIOs it uses")
    chip: str = Field("", description="Its part number; for a bus chip the chip library's name (chips_list)")
    bus: Literal["i2c", "spi", "qspi", "pdm", "i2s", "dvp", "uart", "analog", "gpio", ""] = ""
    address: int | None = Field(None, description="7-bit I2C address, if the maker states it")
    notes: str = ""


class CtlIo(BaseModel):
    io_supply: VRange | None = Field(None, description="Only when the GPIOs have their own supply pin (RP2040 IOVDD)")
    pins_max: PinsMax | None = Field(None, description="Absolute maximum on a GPIO (5 V tolerant pins: fixed 5500 or so)")
    high_from: HighFrom | None = Field(None, description="VIH min of a GPIO")
    source: str = Field("", description="Document, version and table")


class CtlRail(BaseModel):
    name: str = Field(description="How a revision names it, e.g. 3V3")
    pin: str = Field("", description="Where it comes out, e.g. 3V3 pin")
    mv: int = Field(ge=100, le=60000, description="Its voltage in mV, e.g. 3300")
    part: str = Field("", description="The regulator, when the maker names it (schematic)")
    fed_by: list[str] = Field([], description="The power_inputs (by name) it runs from")
    max_ma: int | None = Field(None, ge=1, le=100000, description="What the maker says it can deliver, in mA")
    dropout_mv: int | None = Field(None, ge=0, le=5000)
    source: str = ""
    notes: str = ""


class CtlLayout(BaseModel):
    left: list[str] = Field([], description="Pin names down the left edge, top to bottom, seen from the top")
    right: list[str] = Field([], description="Pin names down the right edge, top to bottom")
    top: list[str] = Field([], description="Along the top edge, left to right")
    bottom: list[str] = Field([], description="Along the bottom edge, left to right")
    back: list[str] = Field([], description="Pads underneath")
    usb: Literal["top", "bottom", "left", "right", ""] = Field("", description="The edge with the USB connector")


class ControllerEntry(BaseModel):
    kind: Literal["mcu", "module", "board"] = Field(description="mcu: a bare chip; module: a chip with flash / antenna "
                                                                "on a small PCB with pads; board: a dev board")
    name: str = Field(description="e.g. ESP32-C6, ESP32-C6-WROOM-1, XIAO ESP32C6")
    vendor: str = ""
    based_on: str | None = Field(None, description="module: its MCU; board: its module, or its MCU if it has the bare "
                                                   "chip (names from controllers_list)")
    family: str | None = Field(None, description="mcu: lower-case family, e.g. esp32, rp2, nrf52")
    flash_family: Literal["esp32", "rp2", "none"] | None = Field(
        None, description="mcu: the tracker's flash backend that programs it (leave out if neither). board: only when "
                          "the board's upload path differs from its MCU's (none = the tracker can't flash this board); "
                          "leave out to use the MCU's")
    core: str = Field("", description="mcu: CPU and radio, one line")
    voltage: CtlVoltage | None = Field(None, description="mcu / module: supply range")
    io: CtlIo | None = Field(None, description="mcu: what its GPIOs take and read as high, for the voltage checks")
    rails: list[CtlRail] = Field([], description="board: the voltages it puts out for your parts (its 3V3 pin)")
    gpios: list[CtlGpio] = Field([], description="mcu: every GPIO")
    features: list[CtlFeature] = Field([], description="mcu: its peripherals (PWM, I2C, UART, timers, ...): how many, "
                                                       "where they go and whether they work in deep sleep")
    memory: str = Field("", description="module: flash / PSRAM")
    footprint: str = Field("", description="board: e.g. XIAO, XIAO Plus, Pico, or an Espressif kit's own name; the "
                                           "pin drawing comes from it")
    layout: CtlLayout | None = Field(None, description="board: only when its footprint has no layout or its pins sit "
                                                       "differently: where each pin is, from the maker's pinout. Names "
                                                       "that aren't pins (GND, NC) are drawn as they are")
    pins: list[CtlPin] = Field([], description="module: its pads; board: its pins. Every GPIO must exist on the MCU")
    power_inputs: list[CtlPower] = Field([], description="board: where it can be powered, with the maker's range")
    usb: list[CtlUsb] = Field([], description="board: its USB ports")
    default_power: Literal["ppk2", "usb"] | None = Field(None, description="board: how it's powered while flashed")
    onboard: list[CtlPart] = Field([], description="board: LEDs, buttons, sensors, switches on it")
    url: str = Field("", description="The maker's product or pinout page (https://...)")
    datasheet: str = Field("", description="Which document (title, version) the entry comes from")
    datasheet_url: str = Field("", description="Link to that document")
    notes: str = ""


def _ctl_row(r: dict) -> dict:
    return {"name": r["name"], "kind": r["kind"], "vendor": r["vendor"], "based_on": r["based_on"], "mcu": r["mcu"],
            "flash": r["flash_family"] or "no flash yet", **({"flash_set_on": "board"} if r.get("flash_from") == "board" else {}),
            "source": r["source"], "checked": r["checked"],
            **({"used_by": r["used_by"]} if r["used_by"] else {})}


@mcp.tool()
async def controllers_list(
    kind: Annotated[Literal["mcu", "module", "board"] | None, Field(description="Only this kind")] = None,
    search: Annotated[str | None, Field(description="Only entries whose name, MCU or vendor contains this")] = None,
) -> dict:
    """The controller library: MCUs (bare chips), the modules built on them and dev boards (XIAO, Espressif DevKits,
    Raspberry Pi Pico, ...), each with the MCU it comes down to, whether the tracker can flash it (esp32, rp2, or "no
    flash yet") and whether it's checked (built-ins are checked against the maker's pages; an agent's entry until a
    person checks it)."""
    rows = await api.get("/api/controllers", kind=kind)
    q = (search or "").lower()
    return {"controllers": [_ctl_row(r) for r in rows if not q or q in f"{r['name']} {r['mcu'] or ''} {r['vendor']}".lower()]}


@mcp.tool()
async def controller_get(name: Annotated[str, Field(description="Library entry name, e.g. XIAO ESP32C6 or ESP32-C6")]) -> dict:
    """One library entry in the form controller_save takes. An MCU's entry has its features (peripherals: how many,
    where they go: any GPIO, none, per GPIO, or per signal the GPIOs it can be on; works in deep sleep) and per GPIO
    its options on a pick-a-few chip. For a board or module, `pins_can` also says what each pin can do (from its MCU's
    GPIO): ADC channel, deep-sleep wake, strapping, USB, ..., its options, and `mcu_features` lists the MCU's
    features. For a board, `layout` says where its pins sit, seen from the top (left / right top to bottom, the USB
    edge, `other`: pins not on an edge), from its footprint or its own layout."""
    for r in await api.get("/api/controllers"):
        if r["name"].lower() == name.lower():
            full = await api.get(f"/api/controllers/{r['id']}")
            gpio = {g["name"]: g for g in full.get("gpios") or []}
            pins = [{**p, **({k: v for k, v in (("can", gpio[p["gpio"]].get("can", [])), ("adc", gpio[p["gpio"]].get("adc")),
                                                ("options", gpio[p["gpio"]].get("options"))) if v or k == "can"}
                             if p.get("gpio") in gpio else {})} for p in full["body"].get("pins", [])]
            lay = full.get("layout")
            lay = {k: v for k, v in lay.items() if v} if lay else None
            return {"entry": full["body"], **({"pins_can": pins} if pins and gpio else {}),
                    **({"mcu_features": full["features"]} if full.get("features") else {}),
                    **({"layout": lay} if lay else {}), "mcu": full["mcu"],
                    "flash": full["flash_family"] or "no flash yet", "source": full["source"], "agent": full["agent"],
                    "checked": full["checked"], "used_by": full["used_by"], "problems": full["problems"]}
    raise ApiError(f"{name} is not in the controller library (controllers_list shows what is)")


@mcp.tool()
async def controller_save(entry: ControllerEntry, ctx: Context) -> dict:
    """Add an MCU, module or dev board to the controller library, or replace one (matched by name), e.g. from the
    maker's pinout page and datasheet. Only put in what those say, and name the document and its version. A board's
    pins name their MCU GPIO (what a pin can do comes from the MCU's GPIO list), so add the MCU first. What you save is
    marked "by agent, not checked" until the user checks it in Library → Controllers; saving over a
    built-in makes it yours (the user can put the built-in back). Needs "Agents may edit the library" in Settings →
    Agents; if it's off, ask the user to switch it on."""
    body = entry.model_dump(exclude_none=True, exclude={"default_power"})
    if entry.kind == "board":
        body["flash"] = {k: v for k, v in (("family", body.pop("flash_family", None)), ("default_power", entry.default_power)) if v}
    elif body.get("flash_family") == "none":
        body.pop("flash_family")
    keep = {"mcu": {"family", "flash_family", "core", "voltage", "io", "gpios", "features"}, "module": {"based_on", "voltage", "memory", "pins"},
            "board": {"based_on", "footprint", "layout", "pins", "power_inputs", "usb", "flash", "onboard", "rails"}}[entry.kind]
    common = {"kind", "name", "vendor", "url", "datasheet", "datasheet_url", "notes"}
    body = {k: v for k, v in body.items() if k in keep | common}
    who = hw.client_name(ctx)
    for r in await api.get("/api/controllers"):
        if r["name"].lower() == entry.name.lower():
            saved = await api.request("PUT", f"/api/controllers/{r['id']}", json=body, agent=who)
            return {"updated": saved["name"], "checked": saved["checked"], "mcu": saved["mcu"]}
    saved = await api.request("POST", "/api/controllers", json=body, agent=who)
    return {"added": saved["name"], "checked": saved["checked"], "mcu": saved["mcu"]}


# the board's USB console and firmware uploads (read-only) ---------------------------------------------------------
@mcp.tool()
async def usb_console_lines(
    last: Annotated[int, Field(ge=1, le=1000, description="How many of the newest lines")] = 100,
) -> dict:
    """The newest lines from the board's own USB console (only while it was open, or while its use keeps it open; it
    usually repeats the serial log), and a key menu the firmware is waiting on, if any."""
    st = await api.get("/api/device/status")
    u = (st.get("sources") or {}).get("usb") or {}
    n = u.get("lines") or 0
    got = await api.get("/api/device/sources/usb/lines", after_seq=max(-1, n - 1 - last), limit=last) if n else []
    return {"usb": usb_brief(u), "lines": [{"time": iso(l["wall"]), "text": l["text"]} for l in got]}


@mcp.tool()
async def list_uploads(
    job_id: Annotated[int | None, Field(description="One upload, with its esptool log")] = None,
) -> dict:
    """Firmware uploads from PlatformIO through the tracker since it started (newest first): what, for which board
    (each board has its own upload token), from where, result, how long, whether the board was power-cycled or a
    recording marked. An upload for a board that isn't on the bench waits for the user to switch the bench (status
    waiting_bench): agents can't answer that. With job_id: that upload's log."""
    if job_id is not None:
        j = await api.get(f"/api/flash/{job_id}")
        return {**flash_brief(j), "log": j.get("log", [])}
    return {"uploads": [flash_brief(j) for j in await api.get("/api/flash/jobs")]}


# deleting sessions (only when switched on in Settings → Agents; the web UI asks the user every time) -----------
@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False))
async def delete_sessions(
    session_ids: Annotated[list[int], Field(min_length=1, max_length=50, description="Session ids (from list_sessions)")],
    ctx: Context | None = None,
) -> dict:
    """Delete recorded sessions for good: their current, logs, events and files. First tell the user which ones, by name
    and id. The call then waits (up to 2 minutes) until the user confirms in the tracker's web UI, where a banner names
    them; tell them to look there. A session that's still recording is refused, the others still go. Returns what was
    deleted, how much disk space that freed (freed_mb: the files; rows in the database aren't counted) and what wasn't
    deleted and why."""
    return await hw.delete_sessions(ctx, session_ids)


# hardware (only when switched on in Settings → Agents; every call needs the user's OK) ------------------------
def _hw_tool():
    return mcp.tool(meta=HW_META, annotations=HW_ANNOTATIONS)


async def _status() -> dict:
    return await api.get("/api/device/status")


async def _power_status() -> tuple[dict, bool]:
    """The board's power now, and whether the current meter is measuring. Refused when nothing here can switch it."""
    st = await _status()
    p = st.get("power") or {}
    if not p.get("can_switch"):
        raise ApiError(NO_POWER)
    return p, bool((st.get("meter") or {}).get("streaming"))


def _power_brief(st: dict) -> dict:
    p = st.get("power") or {}
    return {"board_power": p.get("on"), "voltage_mv": p.get("voltage_mv"), "measuring": (st.get("meter") or {}).get("streaming"),
            "limit_mv": p.get("max_mv"), "recording": ((st.get("session") or {}).get("session") or {}).get("name")
            if (st.get("session") or {}).get("active") else None}


@_hw_tool()
async def dut_power(
    on: Annotated[bool, Field(description="true = power the board, false = switch it off")],
    voltage_mv: Annotated[int | None, Field(ge=800, le=5000, description="Voltage to power it at (default: the bench "
                                                                          "board's voltage, or the one set now)")] = None,
    ctx: Context | None = None,
) -> dict:
    """Switch the board's power (the PPK2 output) on or off. On: sets the voltage first (never above the board's
    limit) and starts measuring if needed. Off doesn't stop a recording."""
    async def act():
        p, measuring_now = await _power_status()
        if on:
            mv = voltage_mv
            if mv is None:
                b = await api.get("/api/bench")
                mv = (b or {}).get("controller", {}).get("voltage_mv") or (p.get("voltage_mv") if p.get("voltage_from") == "set" else None)
            if mv is None:
                raise ApiError("no voltage known: give voltage_mv")
            set_first = p.get("voltage_from") != "set" or p.get("voltage_mv") != mv or p.get("mode") != "source"
            await api.hardware("POST", "/api/device/power", {**({"voltage_mv": mv} if set_first else {}), "on": True, "by": "agent"})
            if not measuring_now:
                await api.hardware("POST", "/api/device/meter/stream", {"on": True})
        else:
            await api.hardware("POST", "/api/device/power", {"on": False, "by": "agent"})
        return _power_brief(await _status())
    return await hw.run(ctx, "dut_power", {"on": on, "voltage_mv": voltage_mv}, act)


@_hw_tool()
async def power_cycle(
    off_s: Annotated[float, Field(ge=0.2, le=30, description="How long the board stays off, in seconds")] = 1.0,
    ctx: Context | None = None,
) -> dict:
    """Switch the board off, wait, and switch it on again: a cold boot at the voltage set now (e.g. to restart the
    firmware, or to see a full boot in the log). A running recording keeps going and marks both switches, so the
    boot doesn't count as an unexpected reset."""
    async def act():
        p, measuring_now = await _power_status()
        if p.get("voltage_from") != "set":
            raise ApiError("the tracker hasn't set the voltage yet: use dut_power(on=true) first")
        if p.get("on"):
            await api.hardware("POST", "/api/device/power", {"on": False, "by": "agent"})
            await asyncio.sleep(off_s)
        await api.hardware("POST", "/api/device/power", {"on": True, "by": "agent"})
        if not measuring_now:
            await api.hardware("POST", "/api/device/meter/stream", {"on": True})
        return {**_power_brief(await _status()), "was_on": bool(p.get("on")), "off_s": off_s if p.get("on") else 0}
    return await hw.run(ctx, "power_cycle", {"off_s": off_s}, act)


@_hw_tool()
async def set_voltage(
    voltage_mv: Annotated[int, Field(ge=800, le=5000, description="The board's new voltage (its limit applies)")],
    ctx: Context | None = None,
) -> dict:
    """Change the board's supply voltage (the PPK2 output). A running battery-emulation recording sets it by itself."""
    async def act():
        await _power_status()
        await api.hardware("POST", "/api/device/power", {"voltage_mv": voltage_mv})
        return _power_brief(await _status())
    return await hw.run(ctx, "set_voltage", {"voltage_mv": voltage_mv}, act)


@_hw_tool()
async def measuring(
    on: Annotated[bool, Field(description="true = the current meter measures, false = it stops")],
    ctx: Context | None = None,
) -> dict:
    """Start or stop measuring (the current meter's stream). Recording current needs it on; the board's power doesn't change."""
    async def act():
        if (await _status()).get("meter") is None:
            raise ApiError(NO_METER)
        await api.hardware("POST", "/api/device/meter/stream", {"on": on})
        return _power_brief(await _status())
    return await hw.run(ctx, "measuring", {"on": on}, act)


def _no_bench(e: ApiError) -> ApiError:
    """The api refuses recording with nothing on the bench; agents can't put a board there, so say who can."""
    if "nothing is on the bench" in str(e):
        return ApiError(f"{e}. Agents can't change the bench: ask the user to put a board on the bench in the web UI "
                        "(the bench chip, or Live in a project or in Scratch)")
    return e


@_hw_tool()
async def start_recording(
    name: Annotated[str, Field(min_length=1, max_length=200, description="Session name")],
    kind: Annotated[Literal["detail", "soak"] | None, Field(description="detail = every sample; soak = 10 ms summaries "
                                                                        "+ raw around wakes (default: as last time)")] = None,
    voltage_mv: Annotated[int | None, Field(ge=800, le=5000, description="Default: as last time / the device's")] = None,
    max_duration_s: Annotated[float | None, Field(gt=0, description="Stop by itself after this long")] = None,
    notes: Annotated[str, Field(max_length=2000)] = "",
    without_current: Annotated[bool, Field(description="Only when the bench's current meter isn't connected, and the user "
                                                       "wants to record anyway: the logs and buses")] = False,
    ctx: Context | None = None,
) -> dict:
    """Start a recording. On a bench with a current meter: with the last recording's settings (like the web UI's Record),
    changing only what you give, and it powers the board at the session voltage. On a bench without one it records the
    logs and buses (kind and voltage don't apply); what it stores is fixed at the start. Needs a board on the bench
    (live_status: bench): the session belongs to its project (Scratch for a quick test)."""
    args = {"name": name, "kind": kind, "voltage_mv": voltage_mv, "max_duration_s": max_duration_s,
            **({"without_current": True} if without_current else {})}

    async def act():
        m = (await _status()).get("meter")
        if m is None or without_current:
            body = {"name": name, "notes": notes, **({"max_duration_s": max_duration_s} if max_duration_s else {}),
                    **({"without_current": True} if without_current else {})}
            try:
                r = await api.hardware("POST", "/api/sessions", body)
            except ApiError as e:
                raise _no_bench(e) from e
            return {"recording": r.get("session"), "settings": {"max_duration_s": max_duration_s}}
        if not m.get("connected"):
            raise ApiError(f"the {m.get('label') or 'current meter'} is set up but not connected: ask the user to plug it in, or "
                           "whether to record without current (without_current)")
        last = await api.get("/api/last-session-config") or {}
        body = {k: v for k, v in (last.get("config") or {}).items() if v is not None}
        body.update({"name": name, "notes": notes, "kind": kind or body.get("kind") or "detail"})
        if voltage_mv is not None:
            body["voltage_mv"] = voltage_mv
            body.pop("battery", None)
        if max_duration_s is not None:
            body["max_duration_s"] = max_duration_s
        try:
            r = await api.hardware("POST", "/api/sessions", body)
        except ApiError as e:
            raise _no_bench(e) from e
        return {"recording": r.get("session"), "settings": {k: body.get(k) for k in ("kind", "voltage_mv", "max_duration_s")}}
    return await hw.run(ctx, "start_recording", args, act)


@_hw_tool()
async def stop_recording(
    dut_off: Annotated[bool, Field(description="Also switch the board off")] = False,
    ctx: Context | None = None,
) -> dict:
    """Stop the running recording (it's kept; see get_session)."""
    async def act():
        return await api.hardware("POST", "/api/sessions/stop", {"dut_off": dut_off})
    return await hw.run(ctx, "stop_recording", {"dut_off": dut_off}, act)


@_hw_tool()
async def save_live_range(
    name: Annotated[str, Field(min_length=1, max_length=200)],
    seconds: Annotated[float, Field(gt=0, le=300, description="The last N seconds of the live buffer (~5 min kept)")] = 60,
    notes: Annotated[str, Field(max_length=2000)] = "",
    ctx: Context | None = None,
) -> dict:
    """Keep the last N seconds of the live measurement (and its serial log) as a session, without recording; when nothing
    was measured in them, only the log. Like a recording it needs a board on the bench, and belongs to its project."""
    async def act():
        st = await _status()
        b = st.get("buffer") or {}
        end = b.get("end_idx", 0)
        start = max(b.get("start_idx", 0), end - round(seconds / b.get("sample_period_s", 1e-5)))
        if end - start < 10:
            raise ApiError("no live data yet: capture just started")
        try:
            return await api.hardware("POST", "/api/device/sessions/save-buffer",
                                      {"name": name, "start_idx": start, "end_idx": end, "notes": notes,
                                       **({} if (st.get("meter") or {}).get("connected") else {"without_current": True})})
        except ApiError as e:
            raise _no_bench(e) from e
    return await hw.run(ctx, "save_live_range", {"name": name, "seconds": seconds}, act)


async def _usb_after(n_before: int, wait_s: float = 1.5) -> dict:
    await asyncio.sleep(wait_s)
    st = await _status()
    got = await api.get("/api/device/sources/usb/lines", after_seq=n_before - 1, limit=200)
    return {"usb": usb_brief((st.get("sources") or {}).get("usb")), "new_lines": [l["text"] for l in got]}


@_hw_tool()
async def usb_console(
    open: Annotated[bool, Field(description="true = open the board's USB console, false = close it")],
    ctx: Context | None = None,
) -> dict:
    """Open or close the board's own USB console. Open: the firmware sees USB, shows its debug menu on the next boot
    and can't deep-sleep (this changes the current you measure). Close it when done."""
    async def act():
        n = (((await _status()).get("sources") or {}).get("usb") or {}).get("lines") or 0
        await api.hardware("POST", "/api/device/usb/open", {"on": open})
        return await _usb_after(n, 1.0)
    return await hw.run(ctx, "usb_console", {"open": open}, act)


@_hw_tool()
async def usb_key(
    key: Annotated[str, Field(min_length=1, max_length=8, description="The key, e.g. 'n' from the menu's [n]")],
    ctx: Context | None = None,
) -> dict:
    """Answer a key menu on the board's USB console (e.g. its debug menu): sends the key alone. Returns the lines
    that followed."""
    async def act():
        n = (((await _status()).get("sources") or {}).get("usb") or {}).get("lines") or 0
        await api.hardware("POST", "/api/device/usb/key", {"key": key})
        return await _usb_after(n)
    return await hw.run(ctx, "usb_key", {"key": key}, act)


@_hw_tool()
async def usb_send(
    text: Annotated[str, Field(min_length=1, max_length=500, description="A line to send (a newline is added)")],
    ctx: Context | None = None,
) -> dict:
    """Send a line to the board over its USB console (it must be open). Returns the lines that followed."""
    async def act():
        n = (((await _status()).get("sources") or {}).get("usb") or {}).get("lines") or 0
        await api.hardware("POST", "/api/device/sources/usb/send", {"text": text, "eol": "\n"})
        return await _usb_after(n)
    return await hw.run(ctx, "usb_send", {"text": text}, act)
