"""Voltage checks (#102, migration 026): do the parts of a revision get a supply and an I2C voltage they take?

Checked from the design only, no hardware; warnings, never blocks.

- Rails: a voltage with a name. The board's own come from the controller library: its power inputs (Battery pads up
  to 4.2 V, 5V pin) and its outputs (the 3V3 pin). A bare chip or module gets the revision's power input
  (`revisions.power`) or its own supply range. Your PCB's converters (an LDO making 1V8 from 3V3) are the revision's
  `power_design.rails`, each made from another rail by name, so one design resolves per library entry, like the pin
  checks ("on the XIAO C6"). A battery input without a lowest voltage in the library is taken as one Li-ion cell
  (3.0 V), and the checks that lean on it say so.
- Pull-ups: one rail per I2C bus (`power_design.pullups`); a switch port with its own pull-ups gets its own row. Not
  set: the controller's I/O rail, said as assumed.
- Parts (`revisions.sensors`): `rail` (VDD) and, for a chip with an I/O supply, `io_rail` (VDDIO; empty: the same
  rail). A level shifter is a part with its bus side on `rail` and its parts side on `io_rail`; parts `behind` it
  sit on its parts side. Which side is its A and which its B follows from the voltages when the A side must be the
  lower (PCA9306, TXS0102, TCA9406). `breakout` replaces the chip's ranges with the breakout's (VIN, what its I2C pins take, where they read
  high); without numbers the part isn't checked. A part without a rail is assumed on the controller's I/O rail.
- The checks: a part's supply and I/O supply against its rails (a range rail such as a battery at both ends), its I2C
  pins against the voltage its place is pulled up to (too high for what they take, too low to read as high; measured
  against the I/O supply when the chip has one, capped at the top of its range so a wrong rail doesn't hide a wrong
  bus), a converter's input, headroom and output, a board regulator's headroom, a level shifter's two sides, and the
  controller's own pins against each bus.
- "Fine" marks (`power_design.fine`): a person says a warning is fine, with a reason. Each holds for one check on one
  thing (`ref`: a part id, a rail id, a board rail's name, "bus 1") while what the check looked at (`on`) stays the
  same, like the pin map's.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from .volts import MV, ChipVoltage, Converter, IoVoltage, Range, Shifter

NAME = r"^\S(.{0,22}\S)?$"
MAX_RAILS = 16
LEVEL_ORDER = {"warn": 0, "note": 1}
LIION_LOW_MV = 3000  # a battery input without a lowest voltage: one Li-ion / LiPo cell, empty

# which side of a part a check is about, for the power tree's VDD / VDDIO rows
VDD_CODES = ("supply", "no_rail")
VDDIO_CODES = ("io_supply", "io_over", "no_io_rail")
SHIFT_CODES = ("no_rail", "no_io_rail", "shift_a", "shift_b", "shift_gap")
PIN_CODES = ("pins_high", "pins_low")
RAIL_CODES = ("conv_in", "headroom", "boost", "conv_out", "rail_from")


class DesignError(ValueError):
    pass


class Breakout(BaseModel):
    """A part on a breakout board: the breakout's own ranges replace the chip's (its regulator, its level shifter)."""
    model_config = ConfigDict(extra="forbid")
    vin: Range | None = None  # what its VIN takes
    pins_max_mv: MV | None = None  # what its I2C pins take
    high_from_mv: MV | None = None  # where they read high

    def empty(self) -> bool:
        return self.vin is None and self.pins_max_mv is None and self.high_from_mv is None


class RailIn(BaseModel):
    """A rail your PCB makes: from another rail, by a power part (LDO, buck, boost) or typed."""
    model_config = ConfigDict(populate_by_name=True)
    id: str | None = Field(None, pattern=r"^r[0-9]{1,4}$")  # None: a new rail
    name: str = Field(min_length=1, max_length=24, pattern=NAME)  # 1V8
    from_: str = Field(alias="from", min_length=1, max_length=40)  # the rail it's made from, by name
    part: str | None = Field(None, max_length=48)  # a power part in the sensor library; None: typed
    mv: MV | None = None  # its voltage; from the part when it has one fixed output
    notes: str = Field("", max_length=300)
    checked: bool = True  # a person's tick on an agent's entry; ignored from agents


class PullUp(BaseModel):
    bus_no: int = Field(1, ge=1, le=8)
    port: int | None = Field(None, ge=0, le=7)  # a switch port with its own pull-ups; None: the bus
    rail: str = Field(min_length=1, max_length=40)


class DesignIn(BaseModel):
    rails: list[RailIn] = Field(default_factory=list, max_length=MAX_RAILS)
    pullups: list[PullUp] = Field(default_factory=list, max_length=24)


class FineIn(BaseModel):
    """Mark a warning fine (reason), or take the mark off (reason None). check, ref and on as the check gives them."""
    check: str = Field(min_length=1, max_length=24)
    ref: str = Field(min_length=1, max_length=40)
    on: str = Field(min_length=1, max_length=300)
    reason: str | None = Field(None, min_length=1, max_length=200)


# words -------------------------------------------------------------------------------------------------------------
def volts(mv: int | float) -> str:
    """3300 -> "3.3 V", 1980 -> "1.98 V", 1710 -> "1.71 V"."""
    mv = round(mv)
    return f"{mv / 1000:.{1 if mv % 100 == 0 else 2 if mv % 10 == 0 else 3}f} V"


def span(lo: int | None, hi: int | None) -> str:
    if hi is None:
        return "unknown"
    if lo is None:
        return f"up to {volts(hi)}"
    if lo == hi:
        return volts(hi)
    return f"{volts(lo)[:-2]}–{volts(hi)}"


def label(s: dict) -> str:
    return s.get("name") or s.get("chip") or s.get("role") or "a part"


def part_key(s: dict) -> str:
    """A part's rails and place: what its checks looked at."""
    return (f"{s.get('rail') or ''}|{s.get('io_rail') or ''}|{s.get('bus', 'none')}:{s.get('bus_no') or 1}:"
            f"{'' if s.get('port') is None else s['port']}:{s.get('behind') or ''}")


def rail_key(r: dict) -> str:
    return f"{r.get('from', '')}|{r.get('part') or ''}|{r.get('mv') or ''}"


# storing -----------------------------------------------------------------------------------------------------------
def check_design(body: DesignIn | dict, stored: dict | None, power_parts: dict[str, dict], agent: str | None) -> dict:
    """The design to store: ids for new rails, part names as the library spells them, each rail's voltage, who wrote
    it and whether a person checked it; the fine marks stay. power_parts: lower-case name -> {"name", "body"} (the
    sensor library; only parts with a `converter` make rails)."""
    d = body if isinstance(body, DesignIn) else DesignIn.model_validate(body)
    stored = stored or {}
    before = {r["id"]: r for r in stored.get("rails") or []}
    used = [int(r.id[1:]) for r in d.rails if r.id]
    if len(used) != len(set(used)):
        raise DesignError("two rails have the same id")
    names = [r.name.lower() for r in d.rails]
    twice = sorted({r.name for r in d.rails if names.count(r.name.lower()) > 1})
    if twice:
        raise DesignError(f"{', '.join(twice)}: two rails with the same name")
    nxt = max([*used, *(int(i[1:]) for i in before)], default=0) + 1
    rails = []
    for r in d.rails:
        if r.from_.strip().lower() == r.name.lower():
            raise DesignError(f"{r.name} can't be made from itself")
        out: dict = {"id": r.id, "name": r.name.strip(), "from": r.from_.strip()}
        if r.part:
            t = power_parts.get(r.part.strip().lower())
            if t is None or not t["body"].get("converter"):
                raise DesignError(f"{r.name}: {r.part} isn't a power part in the sensor library")
            out["part"] = t["name"]
            conv = t["body"]["converter"]
            fixed = conv.get("outputs_mv") or []
            mv = r.mv if r.mv is not None else (fixed[0] if len(fixed) == 1 and not conv.get("adjustable") else None)
            if mv is None:
                raise DesignError(f"{r.name}: give its voltage ({t['name']} comes in more than one)")
        elif r.mv is None:
            raise DesignError(f"{r.name}: give its voltage, or the part that makes it")
        else:
            mv = r.mv
        out["mv"] = mv
        if r.notes.strip():
            out["notes"] = r.notes.strip()
        if not out["id"]:
            out["id"], nxt = f"r{nxt}", nxt + 1
        prev = before.get(out["id"])
        changed = prev is None or any(prev.get(k) != out.get(k) for k in ("name", "from", "part", "mv", "notes"))
        if agent:
            if changed:
                out.update(source="agent", agent=agent[:60], checked=False)
            else:
                out.update(source=prev.get("source", "agent"), checked=bool(prev.get("checked")),
                           **({"agent": prev["agent"]} if prev.get("agent") else {}))
        elif prev is None or prev.get("source") != "agent":
            out.update(source="you", checked=True)
        else:
            out.update(source="agent", checked=True if changed else r.checked,
                       **({"agent": prev["agent"]} if prev.get("agent") else {}))
        rails.append(out)
    seen = set()
    pullups = []
    for p in d.pullups:
        k = (p.bus_no, p.port)
        if k in seen:
            raise DesignError(f"bus {p.bus_no}{'' if p.port is None else f' port {p.port}'} has two pull-up rails")
        seen.add(k)
        pullups.append({"bus_no": p.bus_no, **({"port": p.port} if p.port is not None else {}), "rail": p.rail.strip()})
    pullups.sort(key=lambda p: (p["bus_no"], -1 if p.get("port") is None else p["port"]))
    out = {"rails": rails, "pullups": pullups}
    if stored.get("fine"):
        out["fine"] = stored["fine"]
    return out


def set_fine(design: dict, f: FineIn, refs: set[str]) -> dict:
    """The design with a fine mark set or taken off. refs: what the checks are on now (marks on anything else go)."""
    if f.reason is not None and f.ref not in refs:
        raise DesignError(f"no warning on {f.ref} to mark")
    marks = [m for m in design.get("fine") or [] if m["ref"] in refs and not (m["check"] == f.check and m["ref"] == f.ref)]
    if f.reason is not None:
        marks.append({"check": f.check, "ref": f.ref, "on": f.on, "reason": f.reason.strip()})
    return {**design, "fine": marks}


# rails per library entry ---------------------------------------------------------------------------------------------
def board_rails(kind: str, body: dict, inputs: list[dict]) -> dict[str, dict]:
    """The rails a controller brings, by name: its power inputs (inputs: projects.power_inputs()) and a board's
    outputs. A board input on the same pin as one of its outputs (the XIAO's 3V3 pin) is that output."""
    out: dict[str, dict] = {}
    outputs = (body.get("rails") or []) if kind == "board" else []
    taken = {(r.get("pin") or "").lower() for r in outputs} - {""}
    pins = {p["name"]: (p.get("pin") or "").lower() for p in body.get("power_inputs") or []}
    for p in inputs:
        if pins.get(p["name"]) in taken:
            continue
        lo, assumed = p.get("min_mv"), False
        if lo is None and p.get("charger"):
            lo, assumed = LIION_LOW_MV, True
        out[p["name"]] = {"name": p["name"], "lo": lo, "hi": p.get("max_mv"), "where": "board", "kind": "input",
                          "what": "power input" if kind == "board" else "its supply", "from": None,
                          **({"assumed_lo": True} if assumed else {})}
    for r in outputs:
        out[r["name"]] = {"name": r["name"], "lo": r["mv"], "hi": r["mv"], "where": "board", "kind": "output",
                          "what": r.get("part") or "its regulator", "from": None, "fed_by": r.get("fed_by") or [],
                          "dropout_mv": r.get("dropout_mv")}
    return out


def with_design(rails: dict[str, dict], design: dict) -> dict[str, dict]:
    """The board's rails and the revision's own (a revision rail named like a board's wins: your PCB says so)."""
    out = dict(rails)
    for r in design.get("rails") or []:
        out[r["name"]] = {"name": r["name"], "lo": r["mv"], "hi": r["mv"], "where": "pcb", "kind": "pcb",
                          "what": r.get("part") or "", "from": r["from"], "id": r["id"], "part": r.get("part")}
    return out


def find(rails: dict[str, dict], name: str | None) -> dict | None:
    if not name:
        return None
    return rails.get(name) or next((r for n, r in rails.items() if n.lower() == name.lower()), None)


# the checks -----------------------------------------------------------------------------------------------------------
class Ctx:
    """One library entry's view of the revision: its rails, the bus voltages, what each part sits on."""

    def __init__(self, entry: str, kind: str, mcu: dict | None, rails: dict[str, dict], design: dict,
                 sensors: list[dict], chips: dict[str, dict], active: str | None):
        self.entry, self.kind, self.mcu = entry, kind, mcu
        self.rails, self.design, self.sensors, self.chips = rails, design, sensors, chips
        self.active = active if active in rails else None  # the power input the controller is fed on
        self.by_id = {s["id"]: s for s in sensors}
        self.io = self._io_rail()
        self.tops: dict[str, int] = {}  # part id -> the most its pins take
        self.out: list[dict] = []

    def _io_rail(self) -> str | None:
        """The rail the controller's GPIOs run on: a board's (first) output, else what it's fed on."""
        outs = [r["name"] for r in self.rails.values() if r["kind"] == "output"]
        if outs:
            return outs[0]
        if self.active:
            return self.active
        ins = [r["name"] for r in self.rails.values() if r["kind"] == "input"]
        return ins[0] if len(ins) == 1 else None

    def add(self, code: str, level: str, msg: str, ref: str | None = None, on: str = "", fix: str | None = None) -> None:
        self.out.append({"code": code, "level": level, "message": msg, "ref": ref, "on": on, "fix": fix})

    def chip(self, s: dict) -> dict | None:
        t = self.chips.get((s.get("chip") or "").lower())
        return t["body"] if t else None

    def supply_of(self, s: dict) -> tuple[str | None, bool]:
        """The part's supply rail by name, and whether it's assumed (not set)."""
        return (s["rail"], False) if s.get("rail") else (self.io, True)

    def pullup(self, bus_no: int, port: int | None) -> tuple[str | None, str, bool]:
        """The rail a place on a bus is pulled up to: (rail name, "port" | "bus", assumed)."""
        ups = self.design.get("pullups") or []
        if port is not None:
            own = next((p for p in ups if p["bus_no"] == bus_no and p.get("port") == port), None)
            if own:
                return own["rail"], "port", False
        bus = next((p for p in ups if p["bus_no"] == bus_no and p.get("port") is None), None)
        if bus:
            return bus["rail"], "bus", False
        return self.io, "bus", True

    def place_rail(self, s: dict) -> tuple[str | None, str, str]:
        """(the rail the part's I2C lines are pulled up to, how to say where, the fix hint)."""
        sh = self.by_id.get(s.get("behind") or "")
        if sh is not None:
            return sh.get("io_rail"), f"The {label(sh)}'s parts side", \
                f"Put the {label(sh)}'s parts side on a rail the {label(s)} takes."
        bus_no, port = s.get("bus_no") or 1, s.get("port")
        name, at, _ = self.pullup(bus_no, port)
        if port is not None and at == "port":
            return name, f"Switch port {port}", \
                f"Pull port {port} up to a rail the {label(s)} takes, or move the {label(s)} to another port."
        if port is not None:
            return name, f"Switch port {port} (same as bus {bus_no})", \
                f"Give port {port} its own pull-ups on a rail the {label(s)} takes, or put it behind a level shifter."
        return name, f"Bus {bus_no}", f"Pull bus {bus_no} up to a rail the {label(s)} takes, or put the part behind a level shifter."


def low(r: dict) -> int | None:
    return r["lo"] if r["lo"] is not None else r["hi"]


def fits(c: Ctx, code: str, ref: str, on: str, rail: dict, rng: dict, subject: str, verb: str = "takes") -> None:
    """A rail against a range a part takes: a fixed rail by its voltage, a range rail at both ends."""
    lo, hi = rail["lo"], rail["hi"]
    if hi is None:
        return
    if lo == hi and (hi > rng["max_mv"] or hi < rng["min_mv"]):
        msg = f"{subject} {verb} {span(rng['min_mv'], rng['max_mv'])}, but {rail['name']} gives {volts(hi)}."
    elif hi > rng["max_mv"]:
        msg = f"{subject} is on {rail['name']}, which reaches {volts(hi)}; it takes up to {volts(rng['max_mv'])}."
    elif lo is not None and lo < rng["min_mv"]:
        guess = " (an empty LiPo)" if rail.get("assumed_lo") else ""
        msg = f"{rail['name']} goes down to {volts(lo)}{guess}; {subject} needs at least {volts(rng['min_mv'])}."
    else:
        return
    c.add(code, "warn", msg, ref, on, "sensors")


def has_data(c: Ctx, s: dict) -> bool:
    b = c.chip(s) or {}
    if s.get("breakout") is not None:
        return not Breakout.model_validate(s["breakout"]).empty()
    return bool(b.get("voltage") or b.get("shifter"))


def part_checks(c: Ctx, s: dict, assumed: list[str], no_data: list[str]) -> None:
    body = c.chip(s)
    if body is None or body.get("category") == "power":
        return  # a plain part, or a power part listed as a part: nothing to check
    name, was_assumed = c.supply_of(s)
    pr = c.place_rail(s)[0] if s.get("bus") == "i2c" else ""
    on = f"{part_key(s)}|{pr or ''}"
    sup = find(c.rails, name)
    if sup is None and name and not was_assumed:
        c.add("no_rail", "warn", f"{label(s)}'s supply is on {name}, which isn't a rail on the {c.entry}.", s["id"], on, "sensors")
    if body.get("category") == "shifter" and body.get("shifter"):
        if was_assumed:
            assumed.append(label(s))
        shifter_checks(c, s, Shifter.model_validate(body["shifter"]), sup, on)
        return
    br = Breakout.model_validate(s["breakout"]) if s.get("breakout") is not None else None
    if br is not None and br.empty():
        c.add("no_data", "note", f"{label(s)} is on a breakout without its ranges, so it isn't checked.", s["id"], fix="sensors")
        return
    v = ChipVoltage.model_validate(body["voltage"]) if body.get("voltage") and br is None else None
    if v is None and br is None:
        no_data.append(label(s))
        return
    if was_assumed:
        assumed.append(label(s))
    if sup is not None:
        if br is not None and br.vin is not None:
            fits(c, "supply", s["id"], on, sup, br.vin.model_dump(), f"{label(s)}'s breakout (VIN)")
        elif v is not None:
            fits(c, "supply", s["id"], on, sup, v.supply.model_dump(), label(s), "runs on")
    io = sup
    if v is not None and v.io_supply is not None:
        if s.get("io_rail"):
            io = find(c.rails, s["io_rail"])
            if io is None:
                c.add("no_io_rail", "warn", f"{label(s)}'s I/O supply is on {s['io_rail']}, which isn't a rail on the "
                                            f"{c.entry}.", s["id"], on, "sensors")
        if io is not None:
            fits(c, "io_supply", s["id"], on, io, v.io_supply.model_dump(), f"{label(s)}'s I/O supply (VDDIO)")
            if v.io_over_supply_mv is not None and sup is not None and io["hi"] is not None and low(sup) is not None \
                    and io["hi"] > low(sup) + v.io_over_supply_mv:
                over = "no higher than its supply" if v.io_over_supply_mv == 0 else \
                    f"at most {volts(v.io_over_supply_mv)} above its supply"
                c.add("io_over", "warn", f"{label(s)}'s I/O supply must be {over}; {io['name']} gives "
                                         f"{span(io['lo'], io['hi'])}, {sup['name']} {span(sup['lo'], sup['hi'])}.",
                      s["id"], on, "sensors")
    if s.get("bus") == "i2c":
        pin_checks(c, s, v, br, sup, io, on)


def _ref(rail: dict | None, rng: Range | None, end: str) -> int | None:
    """The voltage a pin limit is measured against: a rail's low or high end, capped at the top of the range its
    supply takes (a wrong supply mustn't hide a wrong bus)."""
    if rail is None or rail["hi"] is None:
        return None
    mv = low(rail) if end == "lo" else rail["hi"]
    return min(mv, rng.max_mv) if rng is not None else mv


def pin_checks(c: Ctx, s: dict, v: ChipVoltage | None, br: Breakout | None, sup: dict | None, io: dict | None,
               on: str) -> None:
    name, where_, hint = c.place_rail(s)
    bus = find(c.rails, name)
    if br is not None:
        top, high = br.pins_max_mv, br.high_from_mv
    else:
        own = v.io_supply is not None
        pins_ref = (sup, v.supply) if not own or (v.pins_max and v.pins_max.of_supply) else (io, v.io_supply)
        ref = _ref(*pins_ref, "lo")
        top = v.pins_max.at(ref) if v.pins_max and ref is not None else None
        hi_ref = _ref(*((io, v.io_supply) if own else (sup, v.supply)), "hi")
        high = v.high_from.at(hi_ref) if v.high_from and hi_ref is not None else None
    if top is not None:
        c.tops[s["id"]] = top
    if bus is None or bus["hi"] is None:
        return
    if top is not None and bus["hi"] > top:
        c.add("pins_high", "warn", f"{where_} is pulled up to {volts(bus['hi'])}; the {label(s)}'s pins take up to "
                                   f"{volts(top)}. {hint}", s["id"], on, "power")
    if high is not None and low(bus) < high:
        c.add("pins_low", "warn", f"{where_} is pulled up to {volts(low(bus))}; the {label(s)} reads high only from "
                                  f"{volts(high)}. {hint}", s["id"], on, "power")


def shifter_checks(c: Ctx, s: dict, x: Shifter, bus_side: dict | None, on: str) -> None:
    """Both sides in range; the A side the lower one (by the voltages, when the datasheet wants it lower; else the bus
    side), the B side at least the gap above it."""
    if not s.get("io_rail"):
        c.add("shift_parts", "note", f"{label(s)}'s parts side has no rail set, so the parts behind it aren't checked.",
              s["id"], fix="sensors")
        return
    far = find(c.rails, s["io_rail"])
    if far is None:
        c.add("no_io_rail", "warn", f"{label(s)}'s parts side is on {s['io_rail']}, which isn't a rail on the "
                                    f"{c.entry}.", s["id"], on, "sensors")
        return
    if bus_side is None or bus_side["hi"] is None or far["hi"] is None:
        return
    a, b = bus_side, far
    if x.a_below_b and low(far) < low(bus_side):
        a, b = far, bus_side
    fits(c, "shift_a", s["id"], on, a, x.a.model_dump(), f"{label(s)}'s A side ({a['name']})")
    fits(c, "shift_b", s["id"], on, b, x.b.model_dump(), f"{label(s)}'s B side ({b['name']})")
    if x.a_below_b and x.gap_mv and low(b) < a["hi"] + x.gap_mv:
        c.add("shift_gap", "warn", f"{label(s)}: its B side ({b['name']}, {volts(low(b))}) must be at least "
                                   f"{volts(x.gap_mv)} above its A side ({a['name']}, {volts(a['hi'])}).",
              s["id"], on, "sensors")


def rail_checks(c: Ctx, r: dict) -> None:
    """A revision rail: where it comes from, and its converter's input, headroom and output."""
    src = find(c.rails, r["from"])
    if src is None:
        c.add("rail_from", "warn", f"{r['name']} is made from {r['from']}, which isn't a rail on the {c.entry}.",
              r["id"], rail_key(r), "power")
        return
    on = f"{rail_key(r)}|{span(src['lo'], src['hi'])}"
    t = c.chips.get((r.get("part") or "").lower())
    conv = Converter.model_validate(t["body"]["converter"]) if t and t["body"].get("converter") else None
    if conv is None:
        return
    p, out = t["name"], r["mv"]
    if src["hi"] is not None and src["hi"] > conv.input.max_mv:
        c.add("conv_in", "warn", f"The {p} takes up to {volts(conv.input.max_mv)} in, but {src['name']} gives "
                                 f"{volts(src['hi'])}.", r["id"], on, "power")
    elif src["lo"] is not None and src["lo"] < conv.input.min_mv:
        c.add("conv_in", "warn", f"The {p} needs at least {volts(conv.input.min_mv)} in, but {src['name']} goes down "
                                 f"to {volts(src['lo'])}.", r["id"], on, "power")
    if conv.kind in ("ldo", "buck") and low(src) is not None:
        need = out + ((conv.dropout_mv or 0) if conv.kind == "ldo" else 0)
        if low(src) < need:
            drop = f" (dropout {volts(conv.dropout_mv)})" if conv.kind == "ldo" and conv.dropout_mv else ""
            c.add("headroom", "warn", f"Below {volts(need)} on {src['name']} the {p} can't hold {volts(out)}{drop}.",
                  r["id"], on, "power")
    elif conv.kind == "boost" and src["hi"] is not None and src["hi"] > out:
        c.add("boost", "warn", f"The {p} only steps up, but {src['name']} reaches {volts(src['hi'])}, above its "
                               f"{volts(out)} output.", r["id"], on, "power")
    made = out in conv.outputs_mv or (conv.adjustable is not None and conv.adjustable.min_mv <= out <= conv.adjustable.max_mv)
    if not made:
        outs = conv.outputs_mv
        opts = [", ".join(volts(m) for m in outs) if len(outs) <= 4 else
                f"{len(outs)} outputs from {volts(outs[0])[:-2]} to {volts(outs[-1])}"] if outs else []
        opts += [f"adjustable {span(conv.adjustable.min_mv, conv.adjustable.max_mv)}"] if conv.adjustable else []
        c.add("conv_out", "warn", f"{r['name']}: the {p} comes in {' or '.join(opts)}, not {volts(out)}.",
              r["id"], on, "power")


def board_checks(c: Ctx) -> None:
    """The board's own regulator: can it hold its output on the input it's fed from?"""
    for r in c.rails.values():
        if r["kind"] != "output" or not r.get("dropout_mv"):
            continue
        feeds = r.get("fed_by") or []
        src = find(c.rails, c.active) if c.active in feeds else (
            find(c.rails, feeds[0]) if not c.active and len(feeds) == 1 else None)
        if src is None or src["lo"] is None:
            continue
        need = r["hi"] + r["dropout_mv"]
        if src["lo"] >= need:
            continue
        if src.get("assumed_lo"):
            c.add("board_headroom", "note", f"Below {volts(need)} on {src['name']} (a LiPo runs down to about "
                                            f"{volts(src['lo'])}), the board's {r['name']} regulator can't hold "
                                            f"{volts(r['hi'])}.")
        else:
            c.add("board_headroom", "warn", f"Below {volts(need)} on {src['name']}, the board's {r['name']} regulator "
                                            f"can't hold {volts(r['hi'])}.", r["name"],
                  f"{c.entry}|{src['name']}|{span(src['lo'], src['hi'])}", "power")


def controller_checks(c: Ctx, buses: list[int]) -> None:
    """The controller's own pins against each bus's pull-ups."""
    if not buses:
        return
    io = IoVoltage.model_validate(c.mcu["io"]) if c.mcu and c.mcu.get("io") else None
    chip = (c.mcu or {}).get("name") or c.entry
    if io is None or not (io.pins_max or io.high_from):
        c.add("no_data", "note", f"The {chip} has no GPIO voltages in the library, so its pins aren't checked.")
        return
    rail = find(c.rails, c.io)
    if rail is None or rail["hi"] is None:
        return
    top = io.pins_max.at(_ref(rail, io.io_supply, "lo")) if io.pins_max else None
    high = io.high_from.at(_ref(rail, io.io_supply, "hi")) if io.high_from else None
    for n in buses:
        name, _, _ = c.pullup(n, None)
        bus = find(c.rails, name)
        if bus is None or bus["hi"] is None:
            continue
        on = f"{c.entry}|{name}"
        if top is not None and bus["hi"] > top:
            c.add("ctl_pins_high", "warn", f"Bus {n} is pulled up to {volts(bus['hi'])}; the {chip}'s pins take up "
                                           f"to {volts(top)}.", f"bus {n}", on, "power")
        if high is not None and low(bus) < high:
            c.add("ctl_pins_low", "warn", f"Bus {n} is pulled up to {volts(low(bus))}; the {chip} reads high only "
                                          f"from {volts(high)}.", f"bus {n}", on, "power")


def run(c: Ctx) -> list[dict]:
    """Every check for one library entry: warnings first, then notes, then the warnings marked fine."""
    assumed: list[str] = []
    no_data: list[str] = []
    board_checks(c)
    for r in c.design.get("rails") or []:
        rail_checks(c, r)
    for s in c.sensors:
        part_checks(c, s, assumed, no_data)
    i2c = sorted({s.get("bus_no") or 1 for s in c.sensors if s.get("bus") == "i2c"})
    for n in i2c:
        name, _, was = c.pullup(n, None)
        r = find(c.rails, name)
        if was:
            said = f"{volts(r['hi'])}, the controller’s I/O voltage ({name})" if r and r["hi"] else "unknown"
            c.add("no_pullup", "note", f"Bus {n} has no pull-up rail; assumed {said}.", fix="power")
        elif r is None:
            c.add("no_pullup", "warn", f"Bus {n} is pulled up to {name}, which isn't a rail on the {c.entry}.",
                  f"bus {n}", f"{c.entry}|{name}", "power")
    controller_checks(c, i2c)
    if assumed:
        c.add("assumed", "note", f"No supply rail set, assumed on {c.io or 'the controller’s I/O rail'}: "
                                 f"{', '.join(assumed)}.", fix="sensors")
    for n in no_data:
        c.add("no_data", "note", f"{n} has no voltages in the sensor library yet, so it isn't checked.")
    marks = {(m["check"], m["ref"], m["on"]): m["reason"] for m in c.design.get("fine") or []}
    out = [{**x, "fine": marks.get((x["code"], x["ref"], x["on"])) if x["level"] == "warn" else None} for x in c.out]
    return sorted(out, key=lambda x: (x["fine"] is not None, LEVEL_ORDER[x["level"]]))


# the trees ----------------------------------------------------------------------------------------------------------
def node(text: str, *, why: str = "", value: str = "", tags: list[str] | None = None, state: str = "",
         kind: str = "part", ref: str | None = None, children: list | None = None) -> dict:
    """A tree row. state: ok (✓), warn (⚠), none (no data, not checked), "" (nothing to say)."""
    return {"label": text, "why": why, "value": value, "tags": tags or [], "state": state, "kind": kind, "ref": ref,
            "children": children or []}


def state_of(cs: list[dict], ref: str, codes: tuple, checked: bool) -> str:
    if any(x["ref"] == ref and x["code"] in codes and x["level"] == "warn" and x["fine"] is None for x in cs):
        return "warn"
    return "ok" if checked else "none"


def where(c: Ctx, s: dict) -> str:
    if s.get("bus") == "spi":
        return "SPI"
    if s.get("bus") != "i2c":
        return ""
    sh = c.by_id.get(s.get("behind") or "")
    if sh is not None:
        return f"behind {label(sh)}"
    return " · ".join(x for x in (f"bus {s['bus_no']}" if (s.get("bus_no") or 1) != 1 else "",
                                  f"port {s['port']}" if s.get("port") is not None else "") if x)


def power_tree(c: Ctx, cs: list[dict], status: dict[str, dict]) -> list[dict]:
    """Power input → board rails → your PCB's rails → parts (a part with an I/O supply on another rail shows twice)."""
    def tags(s: dict) -> list[str]:
        st = (status.get(s["id"]) or {}).get("status")
        return [*(["breakout"] if s.get("breakout") is not None else []), *([st] if st in ("added", "moved", "replaced") else [])]

    def parts_on(name: str) -> list[dict]:
        out = []
        for s in c.sensors:
            b = c.chip(s)
            if b is not None and b.get("category") == "power":
                continue
            sup, assumed = c.supply_of(s)
            shifter = bool(b and b.get("shifter"))
            two = shifter or bool(b and (b.get("voltage") or {}).get("io_supply") and s.get("breakout") is None)
            io = s.get("io_rail") or (None if shifter else sup if two else None)
            why = " · ".join(x for x in (where(c, s), "assumed" if assumed else "") if x)
            checked = has_data(c, s)
            here_sup = bool(sup) and sup.lower() == name.lower()
            here_io = two and bool(io) and io.lower() == name.lower()
            if here_sup and here_io:
                t = ["both sides"] if shifter else ["VDD · VDDIO"]
                st = state_of(cs, s["id"], SHIFT_CODES if shifter else VDD_CODES + VDDIO_CODES, checked)
            elif here_sup:
                t = ["bus side"] if shifter else ["VDD"] if two else []
                st = state_of(cs, s["id"], SHIFT_CODES if shifter else VDD_CODES, checked)
            elif here_io:
                t = ["parts side"] if shifter else ["VDDIO"]
                st = state_of(cs, s["id"], SHIFT_CODES if shifter else VDDIO_CODES, checked)
            else:
                continue
            out.append(node(label(s), why=why, tags=t + tags(s), state=st if b else "", ref=s["id"]))
        return out

    seen: set[str] = set()

    def feeds(src: dict, out: dict) -> bool:
        fed = out.get("fed_by") or []
        if c.active in fed:
            return src["name"] == c.active
        return not c.active and bool(fed) and src["name"] == fed[0]

    def rail_node(r: dict) -> dict:
        seen.add(r["name"].lower())
        kids = [rail_node(x) for x in c.rails.values()
                if x["kind"] == "output" and x["name"].lower() not in seen and feeds(r, x)]
        kids += [rail_node(x) for x in c.rails.values()
                 if x["kind"] == "pcb" and x["name"].lower() not in seen and (x["from"] or "").lower() == r["name"].lower()]
        kids += parts_on(r["name"])
        if r["kind"] == "input":
            why = ["board" if c.kind == "board" else "its own range" if r["name"] == "supply" else "revision"]
            why += ["feeds it"] if r["name"] == c.active else []
            why += [f"low end {volts(r['lo'])} assumed (LiPo)"] if r.get("assumed_lo") else []
            return node(r["name"], why=" · ".join(why), value=span(r["lo"], r["hi"]), kind="rail", children=kids)
        if r["kind"] == "output":
            st = state_of(cs, r["name"], ("board_headroom",), True) if r.get("dropout_mv") else ""
            return node(r["name"], why=f"board · {r['what']}", value=span(r["lo"], r["hi"]), kind="rail", state=st,
                        children=kids)
        st = (status.get(r["id"]) or {}).get("status")
        return node(r["name"], why=" · ".join(x for x in (r.get("part") or "", "your PCB") if x),
                    value=span(r["lo"], r["hi"]), kind="rail", ref=r["id"],
                    state=state_of(cs, r["id"], RAIL_CODES, bool(r.get("part"))),
                    tags=[st] if st in ("added", "changed") else [], children=kids)

    roots = []
    for r in [x for x in c.rails.values() if x["kind"] == "input"]:
        n = rail_node(r)
        if n["children"] or r["name"] == c.active:
            roots.append(n)
        else:
            seen.discard(r["name"].lower())
    for r in c.rails.values():  # a board output not fed here (on the 3V3 pin), a rail made from one that isn't here
        if r["name"].lower() not in seen and r["kind"] != "input":
            n = rail_node(r)
            if r["kind"] == "pcb" and find(c.rails, r["from"]) is None:
                n.update(state="warn", why=f"from {r['from']} · not a rail here")
            roots.append(n)
    lost: dict[str, list] = {}
    for s in c.sensors:
        for k in ("rail", "io_rail"):
            if s.get(k) and find(c.rails, s[k]) is None:
                lost.setdefault(s[k], []).append(node(label(s), why=where(c, s), state="warn", ref=s["id"]))
    for name, kids in lost.items():
        roots.append(node(name, why="not a rail here", value="–", kind="rail", state="warn", children=kids))
    return roots


def i2c_tree(c: Ctx, cs: list[dict], status: dict[str, dict]) -> list[dict]:
    """Controller pins → bus N (pull-ups) → switch → port N → part; a level shifter is a step, its parts behind it."""
    i2c = [s for s in c.sensors if s.get("bus") == "i2c"]
    if not i2c:
        return []
    chip = (c.mcu or {}).get("name") or c.entry
    io = IoVoltage.model_validate(c.mcu["io"]) if c.mcu and c.mcu.get("io") else None
    rail = find(c.rails, c.io)
    top = io.pins_max.at(_ref(rail, io.io_supply, "lo")) if io and io.pins_max and rail and rail["hi"] else None
    ctl = any(x["code"].startswith("ctl_pins") and x["level"] == "warn" and x["fine"] is None for x in cs)
    root = node(f"{chip} pins", why=f"take up to {volts(top)}" if top else "no GPIO voltages in the library",
                state="warn" if ctl else "ok" if top else "none", kind="rail")

    def v(name: str | None) -> str:
        r = find(c.rails, name)
        return span(r["lo"], r["hi"]) if r else "unknown"

    def part_node(s: dict) -> dict:
        b = c.chip(s) or {}
        st = (status.get(s["id"]) or {}).get("status")
        tg = [*(["breakout"] if s.get("breakout") is not None else []), *([st] if st in ("added", "moved", "replaced") else [])]
        why = " · ".join(x for x in (f"0x{s['address']:02X}" if s.get("address") is not None else "",
                                     f"up to {volts(c.tops[s['id']])}" if s["id"] in c.tops else "") if x)
        if b.get("shifter"):
            kids = [part_node(x) for x in i2c if x.get("behind") == s["id"]]
            return node(label(s), why=f"level shifter · parts side on {s['io_rail']}" if s.get("io_rail")
                        else "level shifter · parts side not set", value=v(s["io_rail"]) if s.get("io_rail") else "",
                        tags=tg, kind="shifter", ref=s["id"], state=state_of(cs, s["id"], SHIFT_CODES, True), children=kids)
        return node(label(s), why=why, tags=tg, ref=s["id"], state=state_of(cs, s["id"], PIN_CODES, has_data(c, s)) if b else "")

    for n in sorted({s.get("bus_no") or 1 for s in i2c}):
        name, _, assumed = c.pullup(n, None)
        on_bus = [s for s in i2c if (s.get("bus_no") or 1) == n and not c.by_id.get(s.get("behind") or "")]
        main = [s for s in on_bus if s.get("port") is None]
        switch = next((s for s in main if s.get("switch") or (c.chip(s) or {}).get("category") == "switch"), None)
        kids = [part_node(s) for s in main]
        ports = []
        for p in sorted({s["port"] for s in on_bus if s.get("port") is not None}):
            pr, at, _ = c.pullup(n, p)
            ports.append(node(f"port {p}", why=f"pull-ups on {pr}" if at == "port" else "same as the bus", value=v(pr),
                              kind="port", children=[part_node(s) for s in on_bus if s.get("port") == p]))
        if switch is not None and ports:
            next(k for k in kids if k["ref"] == switch["id"])["children"] = ports
        else:
            kids += ports
        root["children"].append(node(f"bus {n}", why="no pull-ups set · assumed" if assumed else f"pull-ups on {name}",
                                     value=v(name), kind="bus", children=kids))
    return [root]


def diff(before: dict | None, now: dict) -> tuple[dict[str, dict], list[dict]]:
    """The revision's rails against the one before: per id {status: same | changed | added}, and the ones gone."""
    if before is None:
        return {}, []
    left = list(before.get("rails") or [])
    out = {}
    for r in now.get("rails") or []:
        prev = next((p for p in left if p.get("id") == r["id"]), None) or next(
            (p for p in left if p["name"].lower() == r["name"].lower()), None)
        if prev is None:
            out[r["id"]] = {"status": "added"}
            continue
        left.remove(prev)
        same = all(prev.get(k) == r.get(k) for k in ("name", "from", "part", "mv"))
        out[r["id"]] = {"status": "same" if same else "changed"}
    return out, [{"name": p["name"], "mv": p.get("mv"), "part": p.get("part")} for p in left]


def view(revision: dict, before: dict | None, controllers: list[tuple[dict, dict]], mcu_of, inputs_of,
         chips: dict[str, dict], sensor_status: dict[str, dict]) -> dict:
    """GET /api/revisions/{id}/power. controllers: (controller row, library row {id, kind, name, body}); mcu_of(body)
    -> the MCU's body or None; inputs_of(library row, MCU body) -> its power inputs (projects.power_inputs). chips:
    the sensor library, lower-case name -> {name, body}. sensor_status: projects.diff() of the parts."""
    design = revision.get("power_design") or {}
    status, gone = diff((before or {}).get("power_design") if before else None, design)
    sensors = revision.get("sensors") or []
    boards: list[dict] = []
    for ctl, t in controllers:
        b = next((x for x in boards if x["type_id"] == t["id"] and t["kind"] != "generic"), None)
        if b is not None:
            b["controllers"].append(ctl["name"])
            continue
        if t["kind"] == "generic":
            boards.append({"type_id": None, "name": t["name"], "kind": "generic", "controllers": [ctl["name"]],
                           "mcu": None, "rails": [], "io": None, "power": [], "i2c": [], "checks": []})
            continue
        mcu = mcu_of(t["body"])
        rails = with_design(board_rails(t["kind"], t["body"], inputs_of(t, mcu)), design)
        c = Ctx(t["name"], t["kind"], mcu, rails, design, sensors, chips, ctl.get("power_input") or None)
        cs = run(c)
        boards.append({"type_id": t["id"], "name": t["name"], "kind": t["kind"], "controllers": [ctl["name"]],
                       "mcu": mcu.get("name") if mcu else None, "io": c.io,
                       "rails": [{k: r[k] for k in ("name", "lo", "hi", "where", "kind", "what") if k in r} for r in rails.values()],
                       "power": power_tree(c, cs, {**sensor_status, **status}), "i2c": i2c_tree(c, cs, sensor_status),
                       "checks": cs})
    return {"revision": {"id": revision["id"], "name": revision["name"]}, "before": before["name"] if before else None,
            "rails": [{**r, **status.get(r["id"], {})} for r in design.get("rails") or []], "gone": gone,
            "pullups": design.get("pullups") or [], "boards": boards,
            "parts": [{"id": s["id"], "label": label(s), "chip": s.get("chip"), "bus": s.get("bus", "none"),
                       **{k: s[k] for k in ("bus_no", "port", "rail", "io_rail", "behind", "breakout") if s.get(k) is not None}}
                      for s in sensors]}


def refs(v: dict) -> set[str]:
    """What the checks in a view are on: where fine marks may go."""
    return {x["ref"] for b in v["boards"] for x in b["checks"] if x.get("ref")}
