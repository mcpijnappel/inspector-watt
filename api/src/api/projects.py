"""Projects: one sensor node across its life (migration 015).

- A project has hardware revisions (Rev A on breakouts, Rev B on a carrier PCB, Rev C on your own PCB with a bare
  chip). At most one is current; old ones stay; a retired one stays readable with its sessions but can't go on the
  bench. A new revision starts as a copy of another (its controllers, sensors and settings).
- A revision has controllers: the real boards ("C6 #1"), each built on a controller library entry (a dev board, a
  module or a bare MCU, controllers.py). A revision on a bare chip or a module has exactly one controller (another
  chip is a sibling revision, 3.A / 3.B); one on dev boards may have several. A bare chip or module gets its power
  input from the revision (`power`), a dev board from its own power inputs.
- A revision has sensors: the parts list. Each has a role ("temperature, humidity"), the part filling it (a chip
  type from the sensor library, or none for a plain part such as a soil probe) and where it sits (I2C main bus or a
  switch port and address, SPI, or no bus). A revision compared with the one before it shows a part replaced,
  moved or removed. Two chips at one I2C address on the same bus are a clash. With two I2C buses in the pin map, an
  I2C part says which one it's on (bus_no, 1 when not said).
- A revision has a pin map (migration 025, pins.py): what each pin of its controllers does (SDA on D4), shared by
  all its controllers, with design checks per library entry and the diff against the revision before.
- Settings resolve project → revision → controller: the project sets the wake threshold, log speed and stream uses; a
  revision's and then a controller's `overrides` change what differs (resolve()).
- A project has its own phase rules (migration 019: a row in profiles with its project_id), copied from a preset in
  the Library; a revision may have its own, a copy of the project's. A session is read with the rules of where it is.
- A project lists its batteries (migration 018), one of them the default; a revision uses that one unless its
  `overrides.battery` picks another of them (battery_of()). Battery-life estimates use the revision's battery.

The board on the bench is a controller (settings.bench); the api turns it into capture's voltage limit and stream
uses (main.py: active_bench / push_bench). Agents read projects; they write only sensors and the pin map, and only
when Settings → Agents allows library edits.

Scratch (migration 017) is the built-in project for a board that isn't part of any project, so every session has a
project. It always exists, keeps its name and its one revision, and can't be deleted; a deleted project's sessions
move there. Only there a controller may be a Generic board: no library entry (type_id None), just its default voltage
and its max. Putting a board on the bench in Scratch uses one controller per library board (scratch_board()).
"""

from __future__ import annotations

import re
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import controllers as library
from . import guide as setup_guide
from . import pins as pin_map
from . import voltages
from .signals import CURRENT, has_current
from .voltages import Breakout
from . import streams as stream_uses

SETTINGS = ("wake_threshold_ua", "log_baud")  # the ones a revision or controller may override
STATUSES = ("current", "old", "retired")
SENSOR_BUSES = ("i2c", "spi", "none")
SINGLE = ("mcu", "module")  # a revision on one of these has exactly one controller
NAME = r"^\S(.*\S)?$"
BATTERY_ID = r"^b[0-9]{1,4}$"
SPI_KEY = "spi"
GENERIC = {"id": None, "kind": "generic", "name": "Generic board", "body": {}}  # a Scratch board without a library entry


class ProjectError(ValueError):
    pass


# models -------------------------------------------------------------------------------------------------------------
class Overrides(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wake_threshold_ua: float | None = Field(None, gt=0, le=1e7)
    log_baud: int | None = Field(None, ge=300, le=12_000_000)
    streams: dict[str, dict] | None = Field(None, max_length=20)
    battery: str | None = Field(None, pattern=BATTERY_ID)  # a revision only: one of the project's batteries


class Battery(BaseModel):
    id: str | None = Field(None, pattern=BATTERY_ID)  # None: a new one
    name: str = Field(min_length=1, max_length=40, pattern=NAME)  # "1000 mAh LiPo", "2× AA"
    capacity_mah: float = Field(gt=0, le=1_000_000)
    default: bool = False


class DaysSessionIn(BaseModel):
    session_id: int | None


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=60, pattern=NAME)
    notes: str = Field("", max_length=2000)
    wake_threshold_ua: float = Field(5000, gt=0, le=1e7)
    log_baud: int = Field(115200, ge=300, le=12_000_000)
    streams: dict[str, dict] = Field(default_factory=dict, max_length=20)


class StreamsIn(BaseModel):
    """One level's stream uses and log speed (the Logs and buses tab): the project's, one of its revisions', or one
    of its controllers' (id: the revision's or controller's). A revision or controller sets only what differs: a
    source it doesn't name and a null log_baud follow the level above; an entry may set only a speed."""
    level: Literal["project", "revision", "controller"]
    id: int | None = None
    streams: dict[str, dict] = Field(default_factory=dict, max_length=20)
    log_baud: int | None = Field(None, ge=300, le=12_000_000)


class NewProjectIn(ProjectIn):
    revision: str = Field("Rev A", min_length=1, max_length=30, pattern=NAME)  # its first hardware revision
    preset_id: int | None = None  # its phase rules start as a copy of this preset; None: without rules


class PowerIn(BaseModel):
    name: str = Field("supply", min_length=1, max_length=40)
    min_mv: int | None = Field(None, ge=500, le=30000)
    max_mv: int = Field(ge=500, le=30000)

    @model_validator(mode="after")
    def _order(self):
        if self.min_mv is not None and self.min_mv > self.max_mv:
            raise ValueError("the lowest voltage is above the highest")
        return self


class RevisionIn(BaseModel):
    name: str = Field(min_length=1, max_length=30, pattern=NAME)
    status: Literal[STATUSES] = "current"  # type: ignore[valid-type]
    notes: str = Field("", max_length=2000)
    overrides: Overrides = Field(default_factory=Overrides)
    power: PowerIn | None = None  # a bare chip's or module's power input


class NewRevisionIn(BaseModel):
    name: str = Field(min_length=1, max_length=30, pattern=NAME)
    copy_from: int | None = None  # a revision of this project; default: the current one (else the newest)
    notes: str | None = Field(None, max_length=2000)


class ControllerIn(BaseModel):
    revision_id: int
    name: str = Field(min_length=1, max_length=40, pattern=NAME)
    type_id: int | None  # its controller library entry; None: a Generic board (Scratch only)
    power_input: str = Field("", max_length=40)
    voltage_mv: int = Field(3700, ge=800, le=5000)
    max_mv: int | None = Field(None, ge=800, le=5000)
    notes: str = Field("", max_length=2000)
    overrides: Overrides = Field(default_factory=Overrides)


class ScratchBoardIn(BaseModel):
    """Put a board on the bench in Scratch: a library entry, or a Generic board (type_id None) with its voltage and max."""
    type_id: int | None = None
    voltage_mv: int | None = Field(None, ge=800, le=5000)
    max_mv: int | None = Field(None, ge=800, le=5000)


class Sensor(BaseModel):
    id: str | None = Field(None, pattern=r"^s[0-9]{1,4}$")  # kept when a revision is copied
    role: str = Field("", max_length=60)  # what it's there for: the library's tags ("temperature, humidity"), free text
    name: str = Field("", max_length=40)  # its name on the board ("Light north"); empty: the part's
    chip: str | None = Field(None, max_length=48)  # its chip type in the sensor library; None: a plain part
    bus: Literal[SENSOR_BUSES] = "none"  # type: ignore[valid-type]
    port: int | None = Field(None, ge=0, le=7)  # I2C: behind this switch port; None: the main bus
    bus_no: int | None = Field(None, ge=1, le=8)  # I2C: which of the pin map's I2C buses (None: 1, the only one)
    address: int | None = Field(None, ge=0x03, le=0x77)  # I2C: 7-bit address
    switch: bool | None = None  # an I2C switch (its writes open ports); None: from its type, or guessed
    notes: str = Field("", max_length=300)
    # voltages (#102, voltages.py): the rails it's on by name (None: assumed on the controller's I/O rail), the level
    # shifter it sits behind (a part id), and a breakout's own ranges in place of the chip's
    rail: str | None = Field(None, min_length=1, max_length=40)  # VDD; a level shifter's bus side
    io_rail: str | None = Field(None, min_length=1, max_length=40)  # VDDIO (None: on `rail`); a level shifter's parts side
    behind: str | None = Field(None, pattern=r"^s[0-9]{1,4}$")
    breakout: Breakout | None = None

    @model_validator(mode="after")
    def _where(self):
        if self.bus != "i2c" and (self.port is not None or self.address is not None or self.switch or self.bus_no
                                  or self.behind):
            raise ValueError(f"{self.label()}: port, address, switch, bus number and level shifter are for I2C parts")
        if self.behind and self.port is not None:
            raise ValueError(f"{self.label()}: behind a level shifter or on a switch port, not both")
        return self

    def label(self) -> str:
        return self.name or self.chip or self.role or "a part"


# settings: project → revision → controller --------------------------------------------------------------------------
def check_overrides(o: Overrides | dict | None) -> dict:
    """What's stored: only the values set, stream uses checked (streams.py)."""
    if o is None:
        return {}
    d = (o if isinstance(o, Overrides) else Overrides(**o)).model_dump(exclude_none=True)
    if "streams" in d:
        d["streams"] = check_streams(d["streams"], partial=True)
        if not d["streams"]:
            del d["streams"]
    return d


def check_streams(s: dict, partial: bool = False) -> dict:
    """partial: a revision's or controller's overrides, where an entry may set only a speed."""
    for sid in s:
        if not re.match(stream_uses.SOURCE_ID, sid):
            raise ProjectError(f"not a source id: {sid!r}")
    try:
        return stream_uses.check_streams(s, partial)
    except stream_uses.StreamsError as e:
        raise ProjectError(str(e)) from e


def resolve(project: dict, revision: dict | None = None, controller: dict | None = None) -> tuple[dict, dict]:
    """The settings that apply to a controller, and where each comes from ("project", "revision", "controller").
    Stream uses merge per source and per field (a level may change a source's use, its speed, or both): `from.streams`
    says where each use comes from, `from.stream_baud` where each speed set with a use does. A level that names a
    main log makes the main logs above it extra logs."""
    levels = [("revision", (revision or {}).get("overrides") or {}), ("controller", (controller or {}).get("overrides") or {})]
    out: dict = {}
    src: dict = {}
    own = (revision or {}).get("profile_id")  # the revision's own phase rules, else the project's
    out["profile_id"], src["profile_id"] = (own, "revision") if own is not None else (project.get("profile_id"), "project")
    for k in SETTINGS:
        out[k], src[k] = project.get(k), "project"
        for lvl, o in levels:
            if o.get(k) is not None:
                out[k], src[k] = o[k], lvl
    streams: dict = {}
    ssrc: dict = {}
    bsrc: dict = {}
    for lvl, d in [("project", project.get("streams") or {}), *[(lvl, o.get("streams") or {}) for lvl, o in levels]]:
        if any(v.get("use") == "main" for v in d.values()):
            for sid, v in streams.items():
                if v.get("use") == "main" and (d.get(sid) or {}).get("use") is None:
                    streams[sid] = {**v, "use": "extra"}
        for sid, v in d.items():
            cur = streams.setdefault(sid, {})
            if v.get("use") is not None:
                cur["use"], ssrc[sid] = v["use"], lvl
            if v.get("baud") is not None:
                cur["baud"], bsrc[sid] = v["baud"], lvl
    out["streams"], src["streams"], src["stream_baud"] = streams, ssrc, bsrc
    return out, src


def streams_view(project: dict, revision: dict, controllers: list[dict], default: dict | None = None) -> list[dict]:
    """The Logs and buses tab, per level (the project, the revision, each of its controllers): what's set there
    (`set`, `log_baud_set`), and what applies there once resolve_streams() adds the bench's defaults and the log speed
    (`streams` {id: {use, baud?}}), with where each use, speed and the log speed come from (a level; "default": the
    tracker's own, no level sets it; "log": the speed is the log speed)."""
    out = []
    rows = [("project", project, (project,)), ("revision", revision, (project, revision)),
            *[("controller", c, (project, revision, c)) for c in controllers]]
    for level, obj, args in rows:
        s, src = resolve(*args)
        applied = stream_uses.resolve_streams(s["streams"], s["log_baud"], default)
        own = project if level == "project" else (obj.get("overrides") or {})
        out.append({
            "level": level, "id": obj["id"], "name": obj["name"],
            "set": own.get("streams") or {}, "log_baud_set": own.get("log_baud"),
            "log_baud": s["log_baud"], "log_baud_from": src["log_baud"], "streams": applied,
            "from": {sid: src["streams"].get(sid, "default") for sid in applied},
            "baud_from": {sid: src["stream_baud"].get(sid) or ("log" if "baud" in v else "default")
                          for sid, v in applied.items()},
        })
    return out


# batteries: the project's list, and the one a revision uses -------------------------------------------------------------
def check_batteries(items: list[Battery | dict]) -> list[dict]:
    """The stored list: ids given to new ones, names unique, exactly one default (the first when none is marked)."""
    if len(items) > 20:
        raise ProjectError("at most 20 batteries")
    bs = [x if isinstance(x, Battery) else Battery(**x) for x in items]
    used = [int(b.id[1:]) for b in bs if b.id]
    if len(used) != len(set(used)):
        raise ProjectError("two batteries have the same id")
    if len({b.name.lower() for b in bs}) != len(bs):
        raise ProjectError("two batteries have the same name")
    if sum(b.default for b in bs) > 1:
        raise ProjectError("one battery is the default")
    nxt = max(used, default=0) + 1
    out = []
    for b in bs:
        bid = b.id
        if bid is None:
            bid, nxt = f"b{nxt}", nxt + 1
        out.append({"id": bid, "name": b.name, "capacity_mah": b.capacity_mah, "default": b.default})
    if out and not any(b["default"] for b in out):
        out[0]["default"] = True
    return out


def battery_of(project: dict, revision: dict | None = None) -> dict | None:
    """The battery a revision's estimates use: the one its overrides pick, else the project's default. {id, name,
    capacity_mah, from: "revision" | "project"}; None: the project has no batteries."""
    bs = project.get("batteries") or []
    own = ((revision or {}).get("overrides") or {}).get("battery")
    b, src = next((b for b in bs if b["id"] == own), None), "revision"
    if b is None:
        b, src = next((b for b in bs if b.get("default")), None), "project"
    return {**{k: b[k] for k in ("id", "name", "capacity_mah")}, "from": src} if b else None


# power ----------------------------------------------------------------------------------------------------------------
def power_inputs(kind: str, body: dict, chip: dict | None, revision: dict) -> list[dict]:
    """Where a controller can be fed: a dev board's power inputs; for a bare chip or module, the revision's power
    input, else its own supply range."""
    if kind == "generic":
        return []  # its own max is its limit
    if kind == "board":
        return [{"name": p["name"], "min_mv": p.get("min_mv"), "max_mv": p.get("max_mv"), "charger": p.get("charger", False)}
                for p in body.get("power_inputs", [])]
    if revision.get("power"):
        return [{**revision["power"], "charger": False}]
    v = body.get("voltage") or (chip or {}).get("voltage")
    return [{"name": "supply", "min_mv": v.get("min_mv"), "max_mv": v.get("max_mv"), "charger": False}] if v else []


def limit_mv(controller: dict, inputs: list[dict]) -> int | None:
    """The controller's voltage limit: its own max, capped by its power input's highest voltage."""
    inp = next((p for p in inputs if p["name"] == controller.get("power_input")), inputs[0] if len(inputs) == 1 else None)
    top = (inp or {}).get("max_mv")
    own = controller.get("max_mv")
    vals = [v for v in (own, top) if v]
    return min(vals) if vals else None


def check_controller(c: ControllerIn, kind: str, inputs: list[dict], others: list[dict], scratch: bool = False) -> None:
    """others: the revision's other controllers, each with its library kind. scratch: the revision is Scratch's."""
    if kind == "generic":
        if not scratch:
            raise ProjectError("a Generic board is for Scratch only: in a project, pick what the board is from the "
                               "library (or add it there)")
        if c.max_mv is None:
            raise ProjectError("a Generic board needs its max voltage (it has no library entry to take it from)")
    if kind in SINGLE and others:
        raise ProjectError("a revision on a bare chip or module has one controller: another chip goes in a sibling "
                           "revision (3.A, 3.B)")
    single = next((o for o in others if o["kind"] in SINGLE), None)
    if single:
        raise ProjectError(f"this revision is built on {single['type_name']} ({single['name']}), a "
                           f"{'bare chip' if single['kind'] == 'mcu' else 'module'}: it has one controller")
    names = [p["name"] for p in inputs]
    if c.power_input and c.power_input not in names:
        raise ProjectError(f"no power input {c.power_input!r} (there are: {', '.join(names) or 'none'})")
    inp = next((p for p in inputs if p["name"] == c.power_input), inputs[0] if len(inputs) == 1 else None)
    top = (inp or {}).get("max_mv")
    if c.max_mv and top and c.max_mv > top:
        raise ProjectError(f"the limit is above what {inp['name']} takes ({top / 1000:.2f} V)")
    lim = min(v for v in (c.max_mv, top) if v) if (c.max_mv or top) else None
    if lim and c.voltage_mv > lim:
        raise ProjectError(f"the default voltage is above the limit ({lim / 1000:.2f} V)")
    lo = (inp or {}).get("min_mv")
    if lo and c.voltage_mv < lo:
        raise ProjectError(f"the default voltage is below what {inp['name']} needs ({lo / 1000:.2f} V)")


# sensors ------------------------------------------------------------------------------------------------------------
def place(s: dict) -> str:
    """Where a part sits, for people: "0x44", "port 2 · 0x10", "bus 2 · 0x44", "SPI", "no bus"."""
    if s.get("bus") == "i2c":
        on = f"bus {s['bus_no']} · " if (s.get("bus_no") or 1) != 1 else ""
        addr = f"0x{s['address']:02X}" if s.get("address") is not None else "I2C"
        return f"{on}{'' if s.get('port') is None else f'port {s['port']} · '}{addr}"
    return "SPI" if s.get("bus") == "spi" else "no bus"


def label(s: dict) -> str:
    return s.get("name") or s.get("chip") or s.get("role") or "a part"


def check_sensors(items: list[Sensor | dict], library_chips: dict[str, dict]) -> list[dict]:
    """The stored list: ids given to new parts, chip names as the library spells them, each chip on a bus it has.
    library_chips: lower-case name → {"name", "body"}."""
    if len(items) > 64:
        raise ProjectError("at most 64 parts")
    parts = [x if isinstance(x, Sensor) else Sensor(**x) for x in items]
    used = [int(p.id[1:]) for p in parts if p.id]
    if len(used) != len(set(used)):
        raise ProjectError("two parts have the same id")
    nxt = max(used, default=0) + 1
    out = []
    for p in parts:
        d = p.model_dump(exclude_none=True)
        d["name"], d["role"] = d["name"].strip(), d["role"].strip()
        if d.get("bus_no") == 1:
            del d["bus_no"]  # bus 1 is what a part without one is on
        shifter = False
        if d.get("chip"):
            t = library_chips.get(d["chip"].lower())
            if t is None:
                raise ProjectError(f"not in the sensor library: {d['chip']}")
            d["chip"] = t["name"]
            shifter = t["body"].get("category") == "shifter"
            if d["bus"] != "none" and not (shifter and d["bus"] == "i2c") and \
                    d["bus"] not in {b.get("bus") for b in t["body"].get("buses", [])}:
                raise ProjectError(f"{t['name']} has no {d['bus'].upper()} entry in the sensor library")
            if not d["role"]:
                d["role"] = default_role(t["body"])
        else:
            d.pop("chip", None)
        if d["bus"] == "i2c" and d.get("address") is None and not shifter:
            raise ProjectError(f"{p.label()}: an I2C part needs its address")
        if shifter and (d.get("address") is not None or d.get("switch")):
            raise ProjectError(f"{p.label()}: a level shifter sits on the bus without an address of its own")
        for k in ("rail", "io_rail"):
            if k in d:
                d[k] = d[k].strip()
        if not d.get("id"):
            d["id"] = f"s{nxt}"
            nxt += 1
        out.append(d)
    by_id = {d["id"]: d for d in out}
    for d in out:
        if d.get("behind"):
            sh = by_id.get(d["behind"])
            t = library_chips.get((sh or {}).get("chip", "").lower()) if sh else None
            if sh is None or t is None or t["body"].get("category") != "shifter":
                raise ProjectError(f"{label(d)}: {d['behind']} isn't a level shifter in this parts list")
            if sh.get("bus") != "i2c" or (sh.get("bus_no") or 1) != (d.get("bus_no") or 1):
                raise ProjectError(f"{label(d)}: put {label(sh)} on its I2C bus too (bus {d.get('bus_no') or 1})")
    return out


def default_role(body: dict) -> str:
    """A chip's role from what it measures: its tags ("temperature, humidity"), else its category ("switch")."""
    return ", ".join(body.get("tags") or []) or (body.get("category") or "")


def clashes(sensors: list[dict], onboard: list[dict] | None = None) -> list[dict]:
    """Two I2C chips that answer at one address on the same bus: the same port, or one on the main bus and one
    behind a switch port (both answer while that port is open). Parts on two buses (bus numbers) never clash.
    onboard: the dev board's own I2C parts (main bus, bus 1)."""
    at: dict[tuple[int, int], list[dict]] = {}
    for s in sensors:
        if s.get("bus") == "i2c" and s.get("address") is not None:  # a level shifter has none
            at.setdefault((s.get("bus_no") or 1, s["address"]), []).append({"id": s["id"], "label": label(s), "port": s.get("port")})
    for o in onboard or []:
        if o.get("bus") == "i2c" and o.get("address") is not None:
            at.setdefault((1, o["address"]), []).append({"id": None, "label": f"{o['name']} (on the board)", "port": None})
    out = []
    for (_, addr), xs in sorted(at.items()):
        for i, a in enumerate(xs):
            for b in xs[i + 1:]:
                if a["port"] == b["port"]:
                    where = "the main bus" if a["port"] is None else f"port {a['port']}"
                    msg = f"{a['label']} and {b['label']} both answer at 0x{addr:02X} on {where}"
                elif a["port"] is None or b["port"] is None:
                    p = a["port"] if b["port"] is None else b["port"]
                    msg = (f"{a['label']} and {b['label']} both answer at 0x{addr:02X} while port {p} is open "
                           f"(one on the main bus, one behind the switch)")
                else:
                    continue
                out.append({"address": addr, "ids": [x for x in (a["id"], b["id"]) if x], "message": msg})
    return out


def diff(before: list[dict] | None, now: list[dict]) -> tuple[dict[str, dict], list[dict]]:
    """A revision's parts against the one before it: per part id {status: same | moved | replaced | added, was?},
    and the parts that are gone. A part is the same entry when its id is (a copied revision keeps the ids), else
    when it fills the same role."""
    if before is None:
        return {}, []
    left = list(before)
    out: dict[str, dict] = {}
    matched: dict[str, dict] = {}
    for s in now:
        prev = next((p for p in left if p.get("id") == s["id"]), None)
        if prev:
            matched[s["id"]] = prev
            left.remove(prev)
    for s in now:
        if s["id"] in matched or not s.get("role"):
            continue
        prev = next((p for p in left if (p.get("role") or "").lower() == s["role"].lower()), None)
        if prev:
            matched[s["id"]] = prev
            left.remove(prev)
    for s in now:
        prev = matched.get(s["id"])
        if prev is None:
            out[s["id"]] = {"status": "added"}
        elif (prev.get("chip") or "").lower() != (s.get("chip") or "").lower():
            out[s["id"]] = {"status": "replaced", "was": label(prev)}
        elif place(prev) != place(s):
            out[s["id"]] = {"status": "moved", "was": place(prev)}
        else:
            out[s["id"]] = {"status": "same"}
    return out, [{"label": label(p), "role": p.get("role", ""), "chip": p.get("chip"), "place": place(p)} for p in left]


def bus_chips(sensors: list[dict]) -> dict:
    """The parts as the Bus panel names chips (busnames.py, busfold.ts): {"m:68": {name, type?, switch?}, "2:16":
    ..., "spi": ...}. The first part at a place wins, bus 1 first (the analyzer's clips go on bus 1 when there are two)."""
    out: dict[str, dict] = {}
    for s in sorted(sensors, key=lambda s: s.get("bus_no") or 1):
        if s.get("bus") == "i2c" and s.get("address") is not None:
            key = f"{'m' if s.get('port') is None else s['port']}:{s['address']}"
        elif s.get("bus") == "spi":
            key = SPI_KEY
        else:
            continue
        if key not in out:
            out[key] = {"name": s.get("name", ""), **({"type": s["chip"]} if s.get("chip") else {}),
                        **({"switch": s["switch"]} if s.get("switch") is not None else {})}
    return out


CHIP_KEY = re.compile(r"^(m|[0-7]):([0-9]{1,3})$")


def from_bus_chips(sensors: list[dict], chips: dict[str, dict]) -> list[dict]:
    """The Bus panel saves all of a board's bus chips at once ({place: {name, type, switch}}): the parts at those
    places get the name, chip and switch flag; new places are new parts; bus parts at places no longer listed go.
    Parts without a bus stay."""
    def key(s: dict) -> str | None:
        if s.get("bus") == "i2c" and s.get("address") is not None:
            return f"{'m' if s.get('port') is None else s['port']}:{s['address']}"
        return SPI_KEY if s.get("bus") == "spi" else None

    out, seen = [], set()
    for s in sensors:
        k = key(s)
        if k is None:
            out.append(s)
        elif k in chips and k not in seen:
            c = chips[k]
            seen.add(k)
            n = {**s, "name": c.get("name", "")}
            n.pop("switch", None)
            if c.get("type"):
                if (s.get("chip") or "").lower() != c["type"].lower():
                    n["role"] = ""  # the library's again
                n["chip"] = c["type"]
            else:
                n.pop("chip", None)
            if c.get("switch") is not None:
                n["switch"] = c["switch"]
            out.append(n)
    for k, c in chips.items():
        if k in seen:
            continue
        if k == SPI_KEY:
            n = {"bus": "spi"}
        else:
            m = CHIP_KEY.match(k)
            if not m:
                raise ProjectError(f"not a chip position: {k!r} (m:<address> or <port>:<address>, or spi)")
            n = {"bus": "i2c", "address": int(m[2]), **({} if m[1] == "m" else {"port": int(m[1])})}
        n["name"] = c.get("name", "")
        if c.get("type"):
            n["chip"] = c["type"]
        if c.get("switch") is not None:
            n["switch"] = c["switch"]
        out.append(n)
    return out


# the api ------------------------------------------------------------------------------------------------------------
# profile_id: the phase rules (profiles), a project's, and the revision's own if it has them
P_COLS = ("id, name, notes, (SELECT f.id FROM profiles f WHERE f.project_id = projects.id AND f.revision_id IS NULL) AS profile_id, "
          "wake_threshold_ua, log_baud, streams, batteries, scratch, created_at, updated_at")
R_COLS = ("id, project_id, name, status, notes, (SELECT f.id FROM profiles f WHERE f.revision_id = revisions.id) AS profile_id, "
          "overrides, sensors, pins, power, power_design, guide, created_at, updated_at")
C_COLS = "id, revision_id, name, type_id, power_input, voltage_mv, max_mv, notes, overrides, firmware, days_pin, created_at, updated_at"
STATUS_ORDER = {"current": 0, "old": 1, "retired": 2}


class Deps:
    """What the routes need from main.py."""

    def __init__(self, q_one, q_all, Jsonb, mcp_settings, bench_id, bench_changed, recording, overview, sources=None,
                 default_streams=None, delete_session=None, firmware=None):
        self.q_one, self.q_all, self.Jsonb = q_one, q_all, Jsonb
        self.mcp_settings = mcp_settings  # async () -> dict
        self.bench_id = bench_id  # async () -> controller id on the bench, or None
        self.bench_changed = bench_changed  # async (controller id | None) -> None: push the bench again
        self.recording = recording  # async () -> bool
        self.overview = overview  # async (revision view, capacity_mah | None) -> {controllers: [...], sensors: {...} | None}
        self.sources = sources  # async () -> the serial sources and buses this bench has (main.py: stream_sources)
        self.default_streams = default_streams  # async () -> the stream uses on this bench until a project sets its own
        self.delete_session = delete_session  # async (session id) -> None: a session for good (main.py: remove_session)
        self.firmware = firmware  # async (controller, capacity_mah | None) -> battery life per firmware version (main.py)


async def library_rows(q_all) -> tuple[dict[int, dict], dict[str, dict]]:
    rows = await q_all("SELECT id, kind, name, body FROM controller_types")
    return {r["id"]: r for r in rows}, {r["name"].lower(): r["body"] for r in rows}


def type_of(types: dict[int, dict], type_id: int | None) -> dict:
    """A controller's library entry (library_rows()); a Generic board's stand-in when it has none."""
    return GENERIC if type_id is None else types[type_id]


def type_info(t: dict, by_name: dict[str, dict]) -> dict:
    """A library entry, as a project's controller shows it."""
    if t["kind"] == "generic":
        return {"id": None, "kind": "generic", "name": GENERIC["name"], "vendor": "", "mcu": None, "family": None,
                "flash_family": None, "footprint": "", "usb": [], "default_power": None}
    b = t["body"]
    chip = library.mcu_of(b, by_name)
    fam, _ = library.flash_family(b, by_name)
    return {"id": t["id"], "kind": t["kind"], "name": t["name"], "vendor": b.get("vendor", ""),
            "mcu": chip["name"] if chip else None, "family": chip.get("family") if chip else None,
            "flash_family": fam, "footprint": b.get("footprint", ""),
            "usb": b.get("usb", []), "default_power": (b.get("flash") or {}).get("default_power")}


def controller_view(c: dict, t: dict, by_name: dict[str, dict], project: dict, revision: dict) -> dict:
    chip = library.mcu_of(t["body"], by_name) if t["kind"] != "generic" else None
    inputs = power_inputs(t["kind"], t["body"], chip, revision)
    settings, src = resolve(project, revision, c)
    return {**c, "type": type_info(t, by_name), "inputs": inputs, "limit_mv": limit_mv(c, inputs),
            "settings": settings, "from": src}


def setup(app, d: Deps) -> None:
    q_one, q_all, Jsonb = d.q_one, d.q_all, d.Jsonb

    def bad(e: Exception) -> HTTPException:
        return HTTPException(422, str(e))

    async def chip_library() -> dict[str, dict]:
        return {r["n"]: r for r in await q_all("SELECT lower(name) AS n, name, body FROM chip_types")}

    async def get_project(pid: int) -> dict:
        p = await q_one(f"SELECT {P_COLS} FROM projects WHERE id = %s", (pid,))
        if p is None:
            raise HTTPException(404, "no such project")
        return p

    async def get_revision(rid: int) -> dict:
        r = await q_one(f"SELECT {R_COLS} FROM revisions WHERE id = %s", (rid,))
        if r is None:
            raise HTTPException(404, "no such revision")
        return r

    async def scratch_ids() -> tuple[int, int]:
        """Scratch's project id and its one revision's (migration 017 makes them)."""
        r = await q_one("SELECT p.id, (SELECT min(id) FROM revisions WHERE project_id = p.id) AS rid FROM projects p "
                        "WHERE p.scratch", ())
        if r is None or r["rid"] is None:
            raise HTTPException(500, "the built-in Scratch project is missing (migration 017)")
        return r["id"], r["rid"]

    async def new_rules(pid: int, rid: int | None, source: int | None) -> None:
        """A project's phase rules, or a revision's own: a copy of a preset or of other rules; None: empty."""
        if source is None:
            await q_one("INSERT INTO profiles (name, project_id, revision_id) VALUES ('', %s, %s) RETURNING id", (pid, rid))
        else:
            await q_one("INSERT INTO profiles (name, project_id, revision_id, rules, types, wake_pattern) "
                        "SELECT '', %s, %s, rules, types, wake_pattern FROM profiles WHERE id = %s RETURNING id", (pid, rid, source))

    async def counts(col: str) -> dict[int, dict]:
        return {r["k"]: r for r in await q_all(
            f"SELECT {col} AS k, count(*) AS n, max(started_at) AS last FROM sessions WHERE {col} IS NOT NULL GROUP BY 1")}

    async def full(pid: int) -> dict:
        """A project with its revisions (current first, then newest first), their controllers (with the settings
        that apply and where they come from) and sensors (against the revision before, clashes)."""
        p = await get_project(pid)
        revs = await q_all(f"SELECT {R_COLS} FROM revisions WHERE project_id = %s ORDER BY id", (pid,))
        ctls = await q_all(f"SELECT {C_COLS} FROM controllers WHERE revision_id = ANY(%s) ORDER BY id",
                           ([r["id"] for r in revs],))
        types, by_name = await library_rows(q_all)
        per_rev, per_ctl = await counts("revision_id"), await counts("controller_id")
        # the ones a headline can come from, like main.measured_sessions: the page knows at once whether there will be one
        measured = {r["k"]: r["n"] for r in await q_all(
            "SELECT controller_id AS k, count(*) AS n FROM sessions WHERE controller_id = ANY(%s) AND signals @> %s "
            "AND status <> 'running' GROUP BY 1", ([c["id"] for c in ctls], Jsonb(CURRENT)))}
        last = {r["controller_id"]: r for r in await q_all(
            "SELECT DISTINCT ON (controller_id) controller_id, id, name, started_at FROM sessions "
            "WHERE controller_id = ANY(%s) ORDER BY controller_id, id DESC", ([c["id"] for c in ctls],))}
        bench = await d.bench_id()
        prof = await q_one("SELECT rules FROM profiles WHERE id = %s", (p["profile_id"],))
        out_revs = []
        for i, r in enumerate(revs):
            mine = [c for c in ctls if c["revision_id"] == r["id"]]
            views = []
            for c in mine:
                v = controller_view(c, type_of(types, c["type_id"]), by_name, p, r)
                v["sessions"] = (per_ctl.get(c["id"]) or {}).get("n", 0)
                v["measured"] = measured.get(c["id"], 0)
                v["last_session"] = last.get(c["id"])
                v["on_bench"] = c["id"] == bench
                views.append(v)
            status, removed = diff(revs[i - 1]["sensors"] if i > 0 else None, r["sensors"])
            onboard = [o for c in mine for o in type_of(types, c["type_id"])["body"].get("onboard", [])] if len(mine) == 1 else []
            out_revs.append({**r, "sensors": [{**s, **status.get(s["id"], {}), "place": place(s)} for s in r["sensors"]],
                             "removed": removed, "clashes": clashes(r["sensors"], onboard),
                             "battery": battery_of(p, r),
                             "before": revs[i - 1]["name"] if i > 0 else None,
                             "single": any(v["type"]["kind"] in SINGLE for v in views),
                             "controllers": views, "sessions": (per_rev.get(r["id"]) or {}).get("n", 0)})
        out_revs.sort(key=lambda r: (STATUS_ORDER[r["status"]], -r["id"]))
        return {**p, "phases": [x["name"] for x in (prof["rules"] if prof else [])], "revisions": out_revs,
                "sessions": sum(r["sessions"] for r in out_revs)}

    async def bench_in(pid: int | None = None, rid: int | None = None, cid: int | None = None) -> bool:
        b = await d.bench_id()
        if b is None:
            return False
        r = await q_one("SELECT c.id, c.revision_id, r.project_id FROM controllers c JOIN revisions r ON r.id = c.revision_id "
                        "WHERE c.id = %s", (b,))
        return bool(r) and ((pid is not None and r["project_id"] == pid) or (rid is not None and r["revision_id"] == rid)
                            or (cid is not None and r["id"] == cid))

    async def refresh_bench(**where) -> None:
        if await bench_in(**where):
            await d.bench_changed(await d.bench_id())

    def is_agent(request: Request) -> bool:
        return request.headers.get("x-pst-client") == "mcp"

    def people_only(request: Request) -> None:
        if is_agent(request):
            raise HTTPException(403, "projects are read-only for agents (only their sensors, pin maps and power designs, with Settings → Agents)")

    @app.get("/api/bench/choices")
    async def bench_choices():
        """The bench menu: per project and revision (not retired ones; current first) its controllers, with their
        library entry, power input, voltage and limit."""
        ps = {p["id"]: p for p in await q_all(f"SELECT {P_COLS} FROM projects")}
        revs = await q_all(f"SELECT {R_COLS} FROM revisions WHERE status <> 'retired'")
        ctls = await q_all(f"SELECT {C_COLS} FROM controllers WHERE revision_id = ANY(%s) ORDER BY id", ([r["id"] for r in revs],))
        types, by_name = await library_rows(q_all)
        bench = await d.bench_id()
        revs.sort(key=lambda r: (bool(ps[r["project_id"]].get("scratch")), ps[r["project_id"]]["name"].lower(),
                                 STATUS_ORDER[r["status"]], -r["id"]))
        out = []
        for r in revs:
            views = [controller_view(c, type_of(types, c["type_id"]), by_name, ps[r["project_id"]], r) for c in ctls if c["revision_id"] == r["id"]]
            out.append({"project_id": r["project_id"], "project": ps[r["project_id"]]["name"], "revision_id": r["id"],
                        "revision": r["name"], "status": r["status"], "scratch": bool(ps[r["project_id"]].get("scratch")),
                        "controllers": [{"id": v["id"], "name": v["name"], "type": v["type"]["name"], "kind": v["type"]["kind"],
                                         "power_input": v["power_input"], "voltage_mv": v["voltage_mv"], "limit_mv": v["limit_mv"],
                                         "on_bench": v["id"] == bench} for v in views]})
        return out

    # projects
    @app.get("/api/projects")
    async def list_projects():
        ps = await q_all(f"SELECT {P_COLS} FROM projects ORDER BY scratch, lower(name)")  # Scratch last
        revs = await q_all("SELECT id, project_id, name, status FROM revisions ORDER BY id")
        ctls = await q_all("SELECT c.id, c.revision_id, c.name, c.type_id, coalesce(t.name, %s) AS type_name FROM controllers c "
                           "LEFT JOIN controller_types t ON t.id = c.type_id ORDER BY c.id", (GENERIC["name"],))
        per = await counts("project_id")
        out = []
        for p in ps:
            rs = sorted([r for r in revs if r["project_id"] == p["id"]], key=lambda r: (STATUS_ORDER[r["status"]], -r["id"]))
            ids = {r["id"] for r in rs}
            cur = next((r for r in rs if r["status"] == "current"), rs[0] if rs else None)
            out.append({**p, "revisions": rs, "current": cur["name"] if cur else None,
                        "controllers": [c for c in ctls if cur and c["revision_id"] == cur["id"]],
                        "all_controllers": sum(1 for c in ctls if c["revision_id"] in ids),
                        "sessions": (per.get(p["id"]) or {}).get("n", 0), "last_session_at": (per.get(p["id"]) or {}).get("last")})
        return out

    @app.post("/api/projects")
    async def create_project(body: NewProjectIn, request: Request):
        people_only(request)
        if body.preset_id is not None and not await q_one(
                "SELECT id FROM profiles WHERE id = %s AND project_id IS NULL", (body.preset_id,)):
            raise HTTPException(422, f"no preset {body.preset_id}")
        try:
            streams = check_streams(body.streams)
        except ProjectError as e:
            raise bad(e) from e
        if await q_one("SELECT id FROM projects WHERE lower(name) = lower(%s)", (body.name,)):
            raise HTTPException(409, "a project with that name exists")
        p = await q_one("INSERT INTO projects (name, notes, wake_threshold_ua, log_baud, streams) "
                        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
                        (body.name, body.notes, body.wake_threshold_ua, body.log_baud, Jsonb(streams)))
        await new_rules(p["id"], None, body.preset_id)
        await q_one("INSERT INTO revisions (project_id, name, status) VALUES (%s, %s, 'current') RETURNING id",
                    (p["id"], body.revision))
        return await full(p["id"])

    @app.get("/api/projects/{pid:int}")
    async def get_project_full(pid: int):
        return await full(pid)

    @app.put("/api/projects/{pid:int}")
    async def update_project(pid: int, body: ProjectIn, request: Request):
        """Name, notes and the settings every revision and controller start from. The board on the bench gets a new
        limit and stream uses at once (not while recording, when they'd change)."""
        people_only(request)
        old = await get_project(pid)
        if old.get("scratch") and body.name != old["name"]:
            raise HTTPException(422, f"{old['name']} is built in: its name stays")
        try:
            streams = check_streams(body.streams)
        except ProjectError as e:
            raise bad(e) from e
        if await q_one("SELECT id FROM projects WHERE lower(name) = lower(%s) AND id <> %s", (body.name, pid)):
            raise HTTPException(409, "a project with that name exists")
        if old["streams"] != streams and await bench_in(pid=pid) and await d.recording():
            raise HTTPException(409, "a session is recording on this project: stop it before changing the stream uses")
        await q_one("UPDATE projects SET name = %s, notes = %s, wake_threshold_ua = %s, log_baud = %s, "
                    "streams = %s, updated_at = now() WHERE id = %s RETURNING id",
                    (body.name, body.notes, body.wake_threshold_ua, body.log_baud, Jsonb(streams), pid))
        await refresh_bench(pid=pid)
        return await full(pid)

    @app.delete("/api/projects/{pid:int}")
    async def delete_project(pid: int, request: Request, sessions: Literal["scratch", "delete"] = "scratch"):
        """With its revisions, controllers and sensors. Its sessions move to Scratch (without a controller), or with
        sessions=delete go too, for good. Not Scratch itself."""
        people_only(request)
        p = await get_project(pid)
        if p.get("scratch"):
            raise HTTPException(409, f"{p['name']} is built in: it can't be deleted")
        if await bench_in(pid=pid):
            raise HTTPException(409, "a board of this project is on the bench: pick another one first")
        sp, sr = await scratch_ids()
        if sessions == "delete":
            mine = await q_all("SELECT id, status FROM sessions WHERE project_id = %s", (pid,))
            if any(s["status"] == "running" for s in mine):
                raise HTTPException(409, "a session of this project is recording: stop it first")
            for s in mine:
                await d.delete_session(s["id"])
            await q_one("DELETE FROM projects WHERE id = %s RETURNING id", (pid,))
            return {"deleted": pid, "sessions_deleted": len(mine), "sessions_moved": 0, "to": None}
        moved = await q_all("UPDATE sessions SET project_id = %s, revision_id = %s, controller_id = NULL WHERE project_id = %s "
                            "RETURNING id", (sp, sr, pid))
        await q_one("DELETE FROM projects WHERE id = %s RETURNING id", (pid,))
        return {"deleted": pid, "sessions_deleted": 0, "sessions_moved": len(moved), "to": sp}

    @app.put("/api/projects/{pid:int}/batteries")
    async def put_batteries(pid: int, body: list[Battery], request: Request):
        """All of the project's batteries at once (one the default). Not without one a revision picked."""
        people_only(request)
        await get_project(pid)
        try:
            batteries = check_batteries(body)
        except ProjectError as e:
            raise bad(e) from e
        ids = {b["id"] for b in batteries}
        picked = [r["name"] for r in await q_all(f"SELECT {R_COLS} FROM revisions WHERE project_id = %s ORDER BY id", (pid,))
                  if (r["overrides"] or {}).get("battery") not in (None, *ids)]
        if picked:
            raise HTTPException(409, f"{', '.join(picked)} use{'s' if len(picked) == 1 else ''} that battery: pick another "
                                     "one there first")
        await q_one("UPDATE projects SET batteries = %s, updated_at = now() WHERE id = %s RETURNING id", (Jsonb(batteries), pid))
        return await full(pid)

    # revisions
    @app.post("/api/projects/{pid:int}/revisions")
    async def new_revision(pid: int, body: NewRevisionIn, request: Request):
        """A new current revision, a copy of another (controllers, sensors, pin map, settings, power, power design, its own phase
        rules if it has them); the current one becomes old."""
        people_only(request)
        p = await get_project(pid)
        if p.get("scratch"):
            raise HTTPException(409, f"{p['name']} has one revision: hardware revisions belong to a project of your own")
        revs = await q_all(f"SELECT {R_COLS} FROM revisions WHERE project_id = %s ORDER BY id DESC", (pid,))
        if any(r["name"].lower() == body.name.lower() for r in revs):
            raise HTTPException(409, f"{body.name} exists already")
        src = (next((r for r in revs if r["id"] == body.copy_from), None) if body.copy_from is not None
               else next((r for r in revs if r["status"] == "current"), revs[0] if revs else None))
        if body.copy_from is not None and src is None:
            raise HTTPException(404, "no such revision in this project")
        await q_all("UPDATE revisions SET status = 'old', updated_at = now() WHERE project_id = %s AND status = 'current' "
                    "RETURNING id", (pid,))
        r = await q_one("INSERT INTO revisions (project_id, name, status, notes, overrides, sensors, pins, power, power_design, guide) "
                        "VALUES (%s, %s, 'current', %s, %s, %s, %s, %s, %s, '{\"changes\": []}') RETURNING id",
                        (pid, body.name, body.notes if body.notes is not None else "",
                         Jsonb((src or {}).get("overrides") or {}), Jsonb((src or {}).get("sensors") or []),
                         Jsonb((src or {}).get("pins") or {}),
                         Jsonb(src["power"]) if src and src.get("power") else None,
                         Jsonb((src or {}).get("power_design") or {})))
        if src:
            await q_all("INSERT INTO controllers (revision_id, name, type_id, power_input, voltage_mv, max_mv, notes, overrides) "
                        "SELECT %s, name, type_id, power_input, voltage_mv, max_mv, notes, overrides FROM controllers "
                        "WHERE revision_id = %s ORDER BY id RETURNING id", (r["id"], src["id"]))
            if src["profile_id"] is not None:
                await new_rules(pid, r["id"], src["profile_id"])
        return await full(pid)

    @app.put("/api/revisions/{rid:int}")
    async def update_revision(rid: int, body: RevisionIn, request: Request):
        """Name, status (a new current one makes the current one old; retired: not with its board on the bench),
        notes, overrides of the project's settings, and the power input of a bare chip or module."""
        people_only(request)
        r = await get_revision(rid)
        p = await get_project(r["project_id"])
        if (body.name != r["name"] or body.status != r["status"]) and p.get("scratch"):
            raise HTTPException(409, "Scratch's revision keeps its name and stays current")
        try:
            overrides = check_overrides(body.overrides)
        except (ProjectError, ValueError) as e:
            raise bad(e) from e
        if overrides.get("battery") and overrides["battery"] not in {b["id"] for b in p["batteries"]}:
            raise HTTPException(422, "not one of the project's batteries")
        if await q_one("SELECT id FROM revisions WHERE project_id = %s AND lower(name) = lower(%s) AND id <> %s",
                       (r["project_id"], body.name, rid)):
            raise HTTPException(409, f"{body.name} exists already")
        on_bench = await bench_in(rid=rid)
        if body.status == "retired" and on_bench:
            raise HTTPException(409, "a board of this revision is on the bench: pick another one before retiring it")
        if on_bench and (overrides.get("streams") != r["overrides"].get("streams")) and await d.recording():
            raise HTTPException(409, "a session is recording on this revision: stop it before changing the stream uses")
        if body.status == "current" and r["status"] != "current":
            await q_all("UPDATE revisions SET status = 'old', updated_at = now() WHERE project_id = %s AND status = 'current' "
                        "RETURNING id", (r["project_id"],))
        await q_one("UPDATE revisions SET name = %s, status = %s, notes = %s, overrides = %s, power = %s, updated_at = now() "
                    "WHERE id = %s RETURNING id",
                    (body.name, body.status, body.notes, Jsonb(overrides),
                     Jsonb(body.power.model_dump()) if body.power else None, rid))
        await refresh_bench(rid=rid)
        return await full(r["project_id"])

    @app.delete("/api/revisions/{rid:int}")
    async def delete_revision(rid: int, request: Request):
        """With its controllers and sensors; its sessions stay (without a revision). Not the last one. When it was the
        current one, the one before it is current again (else the newest one; a retired one stays retired)."""
        people_only(request)
        r = await get_revision(rid)
        if await bench_in(rid=rid):
            raise HTTPException(409, "a board of this revision is on the bench: pick another one first")
        n = await q_one("SELECT count(*) AS n FROM revisions WHERE project_id = %s", (r["project_id"],))
        if n["n"] <= 1:
            raise HTTPException(409, "a project keeps at least one revision")
        await q_one("DELETE FROM revisions WHERE id = %s RETURNING id", (rid,))
        if r["status"] == "current":
            await q_all("UPDATE revisions SET status = 'current', updated_at = now() WHERE id = (SELECT id FROM revisions "
                        "WHERE project_id = %s AND status = 'old' ORDER BY id < %s DESC, id DESC LIMIT 1) RETURNING id",
                        (r["project_id"], rid))
        return await full(r["project_id"])

    @app.post("/api/revisions/{rid:int}/rules")
    async def own_rules(rid: int, request: Request):
        """Give a revision its own phase rules: a copy of the project's. Its sessions are read with them."""
        people_only(request)
        r = await get_revision(rid)
        p = await get_project(r["project_id"])
        if p.get("scratch"):
            raise HTTPException(409, f"{p['name']} has one revision: edit the project's rules")
        if r["profile_id"] is not None:
            raise HTTPException(409, f"{r['name']} has its own rules already")
        await new_rules(p["id"], rid, p["profile_id"])
        await refresh_bench(rid=rid)
        return await full(p["id"])

    @app.delete("/api/revisions/{rid:int}/rules")
    async def project_rules(rid: int, request: Request):
        """A revision's own phase rules go: it and its sessions follow the project's again."""
        people_only(request)
        r = await get_revision(rid)
        if r["profile_id"] is None:
            raise HTTPException(404, f"{r['name']} follows the project's rules already")
        await q_one("DELETE FROM profiles WHERE id = %s RETURNING id", (r["profile_id"],))
        await refresh_bench(rid=rid)
        return await full(r["project_id"])

    # sensors
    async def may_write_sensors(request: Request, what: str = "project sensors") -> None:
        if is_agent(request) and not (await d.mcp_settings()).get("library"):
            raise HTTPException(403, f"agents may not edit {what}: switch it on in Settings → Agents")

    async def save_sensors(rid: int, items: list) -> list[dict]:
        try:
            sensors = check_sensors(items, await chip_library())
        except (ProjectError, ValueError) as e:
            raise bad(e) from e
        r = await q_one("UPDATE revisions SET sensors = %s, updated_at = now() WHERE id = %s RETURNING sensors",
                        (Jsonb(sensors), rid))
        if r is None:
            raise HTTPException(404, "no such revision")
        return r["sensors"]

    @app.get("/api/revisions/{rid:int}/sensors")
    async def get_sensors(rid: int):
        return (await get_revision(rid))["sensors"]

    @app.put("/api/revisions/{rid:int}/sensors")
    async def put_sensors(rid: int, body: list[Sensor], request: Request):
        """All of the revision's parts at once. Agents only when Settings → Agents allows library edits."""
        await may_write_sensors(request)
        await get_revision(rid)
        return await save_sensors(rid, body)

    @app.get("/api/revisions/{rid:int}/bus-chips")
    async def get_bus_chips(rid: int):
        """The revision's bus parts the way the Bus panel names chips ({"m:68": {name, type}, ...})."""
        return bus_chips((await get_revision(rid))["sensors"])

    @app.put("/api/revisions/{rid:int}/bus-chips")
    async def put_bus_chips(rid: int, body: dict[str, dict], request: Request):
        """From the Bus panel: all bus chips at once, by place; parts without a bus stay."""
        await may_write_sensors(request)
        r = await get_revision(rid)
        if len(body) > 128:
            raise HTTPException(422, "at most 128 chips")
        chips = {}
        for k, c in body.items():
            m = CHIP_KEY.match(k)
            if k != SPI_KEY and (not m or not 0x03 <= int(m[2]) <= 0x77):
                raise HTTPException(422, f"not a chip position: {k!r} (m:<address> or <port>:<address>, address 3-119, or spi)")
            name = str(c.get("name") or "").strip()
            if len(name) > 40:
                raise HTTPException(422, "a name has at most 40 characters")
            chips[k] = {"name": name, **({"type": c["type"]} if c.get("type") else {}),
                        **({"switch": bool(c["switch"])} if c.get("switch") is not None else {})}
        try:
            merged = from_bus_chips(r["sensors"], chips)
        except ProjectError as e:
            raise bad(e) from e
        return bus_chips(await save_sensors(rid, merged))

    # the pin map
    async def pins_of(r: dict) -> dict:
        before = await q_one(f"SELECT {R_COLS} FROM revisions WHERE project_id = %s AND id < %s ORDER BY id DESC LIMIT 1",
                             (r["project_id"], r["id"]))
        ctls = await q_all(f"SELECT {C_COLS} FROM controllers WHERE revision_id = %s ORDER BY id", (r["id"],))
        types, by_name = await library_rows(q_all)
        return pin_map.view(r, before, [(c, type_of(types, c["type_id"])) for c in ctls],
                            lambda b: library.mcu_of(b, by_name), r["sensors"])

    @app.get("/api/revisions/{rid:int}/pins")
    async def get_pins(rid: int):
        """The pin map: its uses (moved / added against the revision before, and the ones gone), and per library
        entry of the revision's controllers its pins (GPIO, what each can do, the drawing's layout) and the design
        checks; checks that hold whatever the board under `checks`."""
        return await pins_of(await get_revision(rid))

    @app.put("/api/revisions/{rid:int}/pins")
    async def put_pins(rid: int, body: pin_map.PinsIn, request: Request):
        """All uses at once, and all outside points (left out: they stay). An agent's new or changed entries are "not
        checked" until a person ticks them; agents only when Settings → Agents allows library edits."""
        await may_write_sensors(request, "the pin map")
        r = await get_revision(rid)
        if (await get_project(r["project_id"])).get("scratch"):
            raise HTTPException(409, "Scratch has no pin map: pins belong to a project's revision")
        agent = (request.headers.get("x-pst-agent") or "agent") if is_agent(request) else None
        view = await pins_of(r)
        try:
            pins = pin_map.check_map(body, r["pins"], {s["id"] for s in r["sensors"]}, pin_map.known_pins(view["boards"]), agent)
        except (pin_map.MapError, ValueError) as e:
            raise bad(e) from e
        r = await q_one(f"UPDATE revisions SET pins = %s, updated_at = now() WHERE id = %s RETURNING {R_COLS}",
                        (Jsonb(pins), rid))
        return await pins_of(r)

    # the power design and its voltage checks (#102)
    async def power_of(r: dict) -> dict:
        before = await q_one(f"SELECT {R_COLS} FROM revisions WHERE project_id = %s AND id < %s ORDER BY id DESC LIMIT 1",
                             (r["project_id"], r["id"]))
        ctls = await q_all(f"SELECT {C_COLS} FROM controllers WHERE revision_id = %s ORDER BY id", (r["id"],))
        types, by_name = await library_rows(q_all)
        status, _ = diff(before["sensors"] if before else None, r["sensors"])
        return voltages.view(r, before, [(c, type_of(types, c["type_id"])) for c in ctls],
                             lambda b: library.mcu_of(b, by_name),
                             lambda t, mcu: power_inputs(t["kind"], t["body"], mcu, r), await chip_library(), status)

    async def power_revision(rid: int) -> dict:
        r = await get_revision(rid)
        if (await get_project(r["project_id"])).get("scratch"):
            raise HTTPException(409, "Scratch has no power design: it belongs to a project's revision")
        return r

    @app.get("/api/revisions/{rid:int}/power")
    async def get_power(rid: int):
        """The power design (your PCB's rails, the I2C pull-ups) and per library entry of the revision's controllers
        its rails, the power and I2C trees and the voltage checks (warnings first; one a person marked fine says why)."""
        return await power_of(await get_revision(rid))

    @app.put("/api/revisions/{rid:int}/power")
    async def put_power(rid: int, body: voltages.DesignIn, request: Request):
        """All rails and pull-ups at once (fine marks stay). An agent's new or changed rails are "not checked" until a
        person ticks them; agents only when Settings → Agents allows library edits."""
        await may_write_sensors(request, "the power design")
        r = await power_revision(rid)
        agent = (request.headers.get("x-pst-agent") or "agent") if is_agent(request) else None
        try:
            design = voltages.check_design(body, r["power_design"], await chip_library(), agent)
        except (voltages.DesignError, ValueError) as e:
            raise bad(e) from e
        r = await q_one(f"UPDATE revisions SET power_design = %s, updated_at = now() WHERE id = %s RETURNING {R_COLS}",
                        (Jsonb(design), rid))
        return await power_of(r)

    @app.put("/api/revisions/{rid:int}/power/fine")
    async def put_power_fine(rid: int, body: voltages.FineIn, request: Request):
        """A person marks a voltage warning fine, with a reason (or takes the mark off: reason null)."""
        people_only(request)
        r = await power_revision(rid)
        try:
            design = voltages.set_fine(r["power_design"] or {}, body, voltages.refs(await power_of(r)))
        except voltages.DesignError as e:
            raise bad(e) from e
        r = await q_one(f"UPDATE revisions SET power_design = %s, updated_at = now() WHERE id = %s RETURNING {R_COLS}",
                        (Jsonb(design), rid))
        return await power_of(r)

    # the guided setup (#104)
    async def guide_of(r: dict) -> dict:
        p = await get_project(r["project_id"])
        if p.get("scratch"):
            raise HTTPException(409, "Scratch has no setup guide: it's for a quick test with any board")
        ctls = await q_all(f"SELECT {C_COLS} FROM controllers WHERE revision_id = %s ORDER BY id", (r["id"],))
        types, _ = await library_rows(q_all)
        power, pins = await power_of(r), await pins_of(r)
        warn = lambda checks: sum(1 for c in checks if c["level"] == "warn" and not c.get("fine"))  # noqa: E731
        prof = await q_one("SELECT rules FROM profiles WHERE id = %s", (r["profile_id"] or p["profile_id"],))
        n = await q_one("SELECT count(*) AS n FROM sessions WHERE revision_id = %s", (r["id"],))
        onboard = [o for c in ctls for o in type_of(types, c["type_id"])["body"].get("onboard", [])] if len(ctls) == 1 else []
        settings, _ = resolve(p, r)
        main = next((k for k, v in (settings.get("streams") or {}).items() if v.get("use") == "main"), None)
        return setup_guide.view(
            project=p, revision=r, battery=battery_of(p, r), clashes=len(clashes(r["sensors"], onboard)),
            controllers=[{"name": c["name"], "type": type_of(types, c["type_id"])["name"], "firmware": c["firmware"]} for c in ctls],
            rails=len(power["rails"]), power_warnings=sum(warn(b["checks"]) for b in power["boards"]),
            uses=len(pins["uses"]), pin_warnings=warn(pins["checks"]) + sum(warn(b["checks"]) for b in pins["boards"]),
            log_baud=settings["log_baud"], main_log=main, rules=len((prof or {}).get("rules") or []),
            own_rules=r["profile_id"] is not None, sessions=n["n"])

    @app.get("/api/revisions/{rid:int}/guide")
    async def get_guide(rid: int):
        """The guided setup of a revision: its steps (all of them, or for a new revision those its changes pick), each
        done, open or skipped, with a summary and what is lost while it's open (guide.py)."""
        return await guide_of(await get_revision(rid))

    @app.put("/api/revisions/{rid:int}/guide")
    async def put_guide(rid: int, body: setup_guide.GuideIn, request: Request):
        """Mark steps done or skipped (null: unmark), fold the Overview's Setup panel, or say what changed."""
        people_only(request)
        r = await get_revision(rid)
        await guide_of(r)  # Scratch: no guide
        r = await q_one(f"UPDATE revisions SET guide = %s WHERE id = %s RETURNING {R_COLS}",
                        (Jsonb(setup_guide.merge(r["guide"], body)), rid))
        return await guide_of(r)

    # controllers (the real boards)
    async def checked_controller(body: ControllerIn, cid: int | None) -> tuple[dict, dict]:
        r = await get_revision(body.revision_id)
        types, by_name = await library_rows(q_all)
        t = GENERIC if body.type_id is None else types.get(body.type_id)
        if t is None:
            raise HTTPException(422, "no such entry in the controller library")
        scratch = bool((await get_project(r["project_id"])).get("scratch"))
        others = [{**o, "kind": type_of(types, o["type_id"])["kind"], "type_name": type_of(types, o["type_id"])["name"]}
                  for o in await q_all("SELECT id, name, type_id FROM controllers WHERE revision_id = %s AND id <> %s",
                                       (r["id"], cid or 0))]
        if any(o["name"].lower() == body.name.lower() for o in others):
            raise HTTPException(409, f"{body.name} is in this revision already")
        if body.overrides.battery is not None:
            raise HTTPException(422, "a controller has no battery of its own: pick it for the revision")
        try:
            overrides = check_overrides(body.overrides)
            chip = library.mcu_of(t["body"], by_name) if t is not GENERIC else None
            check_controller(body, t["kind"], power_inputs(t["kind"], t["body"], chip, r), others, scratch)
        except (ProjectError, ValueError) as e:
            raise bad(e) from e
        return r, overrides

    @app.post("/api/projects/{pid:int}/controllers")
    async def add_controller(pid: int, body: ControllerIn, request: Request):
        people_only(request)
        r, overrides = await checked_controller(body, None)
        if r["project_id"] != pid:
            raise HTTPException(404, "no such revision in this project")
        await q_one("INSERT INTO controllers (revision_id, name, type_id, power_input, voltage_mv, max_mv, notes, overrides) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                    (body.revision_id, body.name, body.type_id, body.power_input, body.voltage_mv, body.max_mv, body.notes,
                     Jsonb(overrides)))
        return await full(pid)

    @app.put("/api/projects/{pid:int}/controllers/{cid:int}")
    async def update_controller(pid: int, cid: int, body: ControllerIn, request: Request):
        """A new limit and settings apply at once when it's on the bench (stream uses: not while recording)."""
        people_only(request)
        old = await q_one(f"SELECT {C_COLS} FROM controllers WHERE id = %s", (cid,))
        if old is None:
            raise HTTPException(404, "no such controller")
        if body.revision_id != old["revision_id"]:
            raise HTTPException(422, "a controller stays in its revision")
        r, overrides = await checked_controller(body, cid)
        if r["project_id"] != pid:
            raise HTTPException(404, "no such controller in this project")
        on_bench = await bench_in(cid=cid)
        if on_bench and overrides.get("streams") != old["overrides"].get("streams") and await d.recording():
            raise HTTPException(409, "a session is recording on this board: stop it before changing the stream uses")
        await q_one("UPDATE controllers SET name = %s, type_id = %s, power_input = %s, voltage_mv = %s, max_mv = %s, "
                    "notes = %s, overrides = %s, updated_at = now() WHERE id = %s RETURNING id",
                    (body.name, body.type_id, body.power_input, body.voltage_mv, body.max_mv, body.notes, Jsonb(overrides), cid))
        if on_bench:
            await d.bench_changed(cid)
        return await full(pid)

    @app.delete("/api/projects/{pid:int}/controllers/{cid:int}")
    async def delete_controller(pid: int, cid: int, request: Request):
        """Its sessions stay (without a controller)."""
        people_only(request)
        if await bench_in(cid=cid):
            raise HTTPException(409, "this board is on the bench: pick another one first")
        r = await q_one("DELETE FROM controllers c USING revisions r WHERE c.id = %s AND r.id = c.revision_id "
                        "AND r.project_id = %s RETURNING c.id", (cid, pid))
        if r is None:
            raise HTTPException(404, "no such controller in this project")
        return await full(pid)

    @app.post("/api/scratch/board")
    async def scratch_board(body: ScratchBoardIn, request: Request):
        """Putting a board on the bench in Scratch: Scratch's controller for a library entry (one per entry, made the
        first time, with a voltage its power input takes), or its Generic board with the voltage and max given. Answers
        with that controller; PUT /api/bench puts it there (the web UI switches a powered board off first)."""
        people_only(request)
        if await d.recording():
            raise HTTPException(409, "a session is recording: stop it before changing the board on the bench")
        sp, sr = await scratch_ids()
        types, by_name = await library_rows(q_all)
        t = GENERIC if body.type_id is None else types.get(body.type_id)
        if t is None:
            raise HTTPException(422, "no such entry in the controller library")
        mine = await q_all(f"SELECT {C_COLS} FROM controllers WHERE revision_id = %s ORDER BY id", (sr,))
        have = next((c for c in mine if c["type_id"] == body.type_id), None)
        if t is GENERIC:
            if body.voltage_mv is None or body.max_mv is None:
                raise HTTPException(422, "a Generic board needs its voltage and its max")
            voltage, top, power_input = body.voltage_mv, body.max_mv, ""
        elif have:
            voltage = body.voltage_mv if body.voltage_mv is not None else have["voltage_mv"]
            top = body.max_mv if body.max_mv is not None else have["max_mv"]
            power_input = have["power_input"]
        else:
            r = await get_revision(sr)
            inputs = power_inputs(t["kind"], t["body"], library.mcu_of(t["body"], by_name), r)
            # where the PPK2 usually goes: the battery input, else a 3.3 V one, else the only one
            takes = lambda p, mv: (p["min_mv"] or 0) <= mv <= (p["max_mv"] or mv)  # noqa: E731
            inp = next((p for p in inputs if p["charger"]), None) or next(
                (p for p in inputs if "3v3" in p["name"].lower() or (p["max_mv"] and takes(p, 3300))), None) or (
                inputs[0] if inputs else None)
            lo, hi = (inp or {}).get("min_mv"), (inp or {}).get("max_mv")
            fits = [v for v in ((3300, 3700) if inp and not inp["charger"] else (3700, 3300)) + (lo, hi)
                    if v and (lo or 0) <= v <= min(hi or 5000, 5000)]
            voltage = body.voltage_mv or (fits[0] if fits else 3300)
            top, power_input = body.max_mv, inp["name"] if inp else ""
        if have:
            name = have["name"]
        else:
            base = (t["name"][:40]).strip()
            taken = {c["name"].lower() for c in mine}
            name = next(n for n in (base, *(f"{base[:36].strip()} #{i}" for i in range(2, 100))) if n.lower() not in taken)
        c = ControllerIn(revision_id=sr, name=name, type_id=body.type_id, power_input=power_input, voltage_mv=voltage,
                         max_mv=top, notes=have["notes"] if have else "",
                         overrides=Overrides(**(have["overrides"] if have else {})))
        _, overrides = await checked_controller(c, have["id"] if have else None)
        if have:
            await q_one("UPDATE controllers SET voltage_mv = %s, max_mv = %s, updated_at = now() WHERE id = %s RETURNING id",
                        (voltage, top, have["id"]))
            cid = have["id"]
            if await bench_in(cid=cid):
                await d.bench_changed(cid)
        else:
            cid = (await q_one("INSERT INTO controllers (revision_id, name, type_id, power_input, voltage_mv, max_mv, overrides) "
                               "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                               (sr, name, body.type_id, power_input, voltage, top, Jsonb(overrides))))["id"]
        p = await full(sp)
        return next(v for rv in p["revisions"] for v in rv["controllers"] if v["id"] == cid)

    # logs and buses: the stream uses and log speed per level
    async def default_streams() -> dict | None:
        return await d.default_streams() if d.default_streams else None

    def applied(p: dict, r: dict, c: dict, default: dict | None) -> dict:
        s, _ = resolve(p, r, c)
        return stream_uses.resolve_streams(s["streams"], s["log_baud"], default)

    async def streams_of(pid: int, revision_id: int | None) -> dict:
        p = await get_project(pid)
        revs = await q_all(f"SELECT {R_COLS} FROM revisions WHERE project_id = %s", (pid,))
        revs.sort(key=lambda r: (STATUS_ORDER[r["status"]], -r["id"]))
        rev = next((r for r in revs if r["id"] == revision_id), None) if revision_id is not None else (revs[0] if revs else None)
        if rev is None:
            raise HTTPException(404, "no such revision in this project")
        ctls = await q_all(f"SELECT {C_COLS} FROM controllers WHERE revision_id = %s ORDER BY id", (rev["id"],))
        bench = await d.bench_id()
        levels = streams_view(p, rev, ctls, await default_streams())
        for lv in levels:
            lv["on_bench"] = lv["level"] == "controller" and lv["id"] == bench
        sources = list(await d.sources()) if d.sources else []
        known = {x["id"] for x in sources}
        for sid in sorted({sid for lv in levels for sid in lv["streams"]} - known):  # named, but not on this bench now
            sources.append({"id": sid, "kind": "serial", "label": sid, "module": sid.split(":")[0] if ":" in sid else None,
                            "comes_from": "", "present": False, "speed": True, "status": None})
        return {"project": {"id": p["id"], "name": p["name"]},
                "revision": {"id": rev["id"], "name": rev["name"], "status": rev["status"]},
                "levels": levels, "sources": sources}

    @app.get("/api/projects/{pid:int}/streams")
    async def get_project_streams(pid: int, revision_id: int | None = None):
        """The Logs and buses tab for a revision (default: the current one): every source this bench has (and any
        a level names), and per level (the project, the revision, each of its controllers) what's set and what
        applies."""
        return await streams_of(pid, revision_id)

    @app.put("/api/projects/{pid:int}/streams")
    async def put_project_streams(pid: int, body: StreamsIn, request: Request, revision_id: int | None = None):
        """One level's stream uses and log speed; the board on the bench gets them at once (not while recording,
        when what it gets would change). Answers like GET (revision_id: the revision shown)."""
        people_only(request)
        p = await get_project(pid)
        r = c = None
        if body.level == "project":
            if body.log_baud is None:
                raise HTTPException(422, "the project needs a log speed")
        elif body.level == "revision":
            r = await q_one(f"SELECT {R_COLS} FROM revisions WHERE id = %s AND project_id = %s", (body.id, pid))
            if r is None:
                raise HTTPException(404, "no such revision in this project")
        else:
            c = await q_one(f"SELECT {C_COLS} FROM controllers WHERE id = %s", (body.id,))
            r = await q_one(f"SELECT {R_COLS} FROM revisions WHERE id = %s AND project_id = %s", (c["revision_id"], pid)) if c else None
            if r is None:
                raise HTTPException(404, "no such controller in this project")
        try:
            streams = check_streams(body.streams, partial=body.level != "project")
        except ProjectError as e:
            raise bad(e) from e

        def changed(obj: dict) -> dict:
            o = {k: v for k, v in (obj.get("overrides") or {}).items() if k not in ("streams", "log_baud")}
            return {**obj, "overrides": {**o, **({"streams": streams} if streams else {}),
                                         **({"log_baud": body.log_baud} if body.log_baud is not None else {})}}

        new_p = {**p, "streams": streams, "log_baud": body.log_baud} if body.level == "project" else p
        new_r = changed(r) if body.level == "revision" else r
        new_c = changed(c) if body.level == "controller" else c
        # the board on the bench, if it's this project's: what it gets now, and with this change
        bid = await d.bench_id()
        bc = await q_one(f"SELECT {C_COLS} FROM controllers WHERE id = %s", (bid,)) if bid is not None else None
        br = await q_one(f"SELECT {R_COLS} FROM revisions WHERE id = %s AND project_id = %s", (bc["revision_id"], pid)) if bc else None
        moves = False
        if br:
            after_r = new_r if r and br["id"] == r["id"] else br
            after_c = new_c if c and bc["id"] == c["id"] else bc
            default = await default_streams()
            moves = applied(p, br, bc, default) != applied(new_p, after_r, after_c, default)
            if moves and await d.recording():
                raise HTTPException(409, "a session is recording on this project's board: stop it before changing "
                                         "what its logs are for")
        if body.level == "project":
            await q_one("UPDATE projects SET streams = %s, log_baud = %s, updated_at = now() WHERE id = %s RETURNING id",
                        (Jsonb(streams), body.log_baud, pid))
        elif body.level == "revision":
            await q_one("UPDATE revisions SET overrides = %s, updated_at = now() WHERE id = %s RETURNING id",
                        (Jsonb(new_r["overrides"]), r["id"]))
        else:
            await q_one("UPDATE controllers SET overrides = %s, updated_at = now() WHERE id = %s RETURNING id",
                        (Jsonb(new_c["overrides"]), c["id"]))
        if moves:
            await d.bench_changed(bid)
        return await streams_of(pid, revision_id if revision_id is not None else (r["id"] if r else None))

    @app.get("/api/projects/{pid:int}/overview")
    async def overview(pid: int, revision_id: int | None = None, capacity_mah: float | None = None):
        """The project's home: per controller of a revision (default: the current one) what its battery life comes from
        (the session pinned, else the newest finished one in which the board woke and slept; days.py): sleep, average, charge per
        wake, each phase's share, how long a charge lasts on the revision's battery (or capacity_mah), and the same when
        it wakes less often. And that revision's parts. capacity_mah None in the answer: no battery set, so no days."""
        p = await full(pid)
        rev = (next((r for r in p["revisions"] if r["id"] == revision_id), None) if revision_id is not None
               else (p["revisions"][0] if p["revisions"] else None))
        if rev is None:
            raise HTTPException(404, "no such revision in this project")
        if capacity_mah is None and rev["battery"]:
            capacity_mah = rev["battery"]["capacity_mah"]
        return {"project": {"id": p["id"], "name": p["name"]}, "revision": {"id": rev["id"], "name": rev["name"]},
                "capacity_mah": capacity_mah, **await d.overview(rev, capacity_mah)}

    async def controller_in(pid: int, cid: int) -> tuple[dict, dict]:
        """(a project's revision, its controller), as full() shows them."""
        for r in (await full(pid))["revisions"]:
            for c in r["controllers"]:
                if c["id"] == cid:
                    return r, c
        raise HTTPException(404, "no such controller in this project")

    @app.get("/api/projects/{pid:int}/controllers/{cid:int}/firmware")
    async def firmware_days(pid: int, cid: int, capacity_mah: float | None = None):
        """Average current and battery life per firmware version of a controller, oldest first. A session's version is what
        its log says at boot ("firmware version: 1.4.2"), else what the tracker had flashed."""
        rev, c = await controller_in(pid, cid)
        if capacity_mah is None and rev["battery"]:
            capacity_mah = rev["battery"]["capacity_mah"]
        return {"capacity_mah": capacity_mah, **await d.firmware(c, capacity_mah)}

    @app.put("/api/projects/{pid:int}/controllers/{cid:int}/days-session")
    async def pin_session(pid: int, cid: int, body: DaysSessionIn, request: Request):
        """The session a controller's days on a charge come from, until it's unpinned (session_id None: the newest finished
        one in which the board woke and slept again)."""
        people_only(request)
        await controller_in(pid, cid)
        at = None
        if body.session_id is not None:
            s = await q_one("SELECT started_at, status, signals FROM sessions WHERE id = %s AND controller_id = %s", (body.session_id, cid))
            if s is None:
                raise HTTPException(404, "no such session of this controller")
            if s["status"] == "running":
                raise HTTPException(409, "the session is still recording")
            if not has_current(s):
                raise HTTPException(422, "this session recorded no current")
            at = s["started_at"]
        await q_one("UPDATE controllers SET days_pin = %s WHERE id = %s RETURNING id", (at, cid))
        return {"session_id": body.session_id}
