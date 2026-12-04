"""A revision's pin map (migration 025, #54): what the pins of its controllers do in this hardware design.

- One map per revision, by pin name: D4 is D4 on every XIAO, so every controller of the revision shares it. The GPIO
  behind a pin and what it can do come per controller from the controller library (controllers.py), so one map can be
  fine on the XIAO C6 and wrong on the C3.
- `uses` (level 1): {id "u1", pin "D4", name "SDA", kind, for [sensor ids], wake? (interrupts), notes, source, agent,
  checked, fine?}. A person's entry is checked; an agent's is "by agent, not checked" until a person ticks it (or edits
  it). Agents write only behind Settings → Agents → library edits, the same switch as the sensors.
- `points` (level 2): the outside points of the design you can clip on, connectors and test points: {id "x1", at
  "J1-3", group "J1", signal, notes, source, agent, checked}. The signal is a use's id ("u1": the point carries what
  that pin does), "3v3" or "gnd", or a name (EN, 5V). A dev board without a carrier has none: its own pins are the
  points. A point named after a use is joined to it; a point whose use is removed keeps that use's name. Agents as for
  uses.
- No limit on how many SDA, SCL, SPI or UART uses a map has: some boards have two I2C buses.
- Design checks (check()): read from the library and the revision only, no hardware. A warning can be marked "fine"
  with a reason; that mark belongs to one check on one use and holds only while the use stays on the same pin.
- Compared with the revision before (diff()): a use is the same entry when its id is (a copied revision keeps them),
  else when it has the same name; it moved when its pin differs. Uses that are gone are listed.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .footprints import resolve

KINDS = ("i2c_sda", "i2c_scl", "spi_clk", "spi_mosi", "spi_miso", "spi_cs", "uart_tx", "uart_rx", "output", "input",
         "interrupt", "analog", "other")
KIND_NAMES = {"i2c_sda": "I2C data", "i2c_scl": "I2C clock", "spi_clk": "SPI clock", "spi_mosi": "SPI MOSI",
              "spi_miso": "SPI MISO", "spi_cs": "SPI chip select", "uart_tx": "UART out (TX)",
              "uart_rx": "UART in (RX)", "output": "output", "input": "input", "interrupt": "interrupt",
              "analog": "analog in", "other": "other"}
DRIVES = {"i2c_sda", "i2c_scl", "spi_clk", "spi_mosi", "spi_cs", "uart_tx", "output"}  # the pin must be an output
# check codes: per board (from its library entry), and for the whole map
CHECKS = ("missing", "no_gpio", "adc", "wake", "input_only", "strap", "flash", "usb", "onboard", "twice", "no_i2c",
          "no_spi", "point_signal")
POWER = {"3v3": "3V3", "gnd": "GND"}  # what a point carries without a pin behind it
POWER_WORDS = {"3v3": "3v3", "3.3v": "3v3", "+3v3": "3v3", "gnd": "gnd", "ground": "gnd", "0v": "gnd"}
PIN = r"^\S(.{0,22}\S)?$"
MAX_USES = 128


class MapError(ValueError):
    pass


class Fine(BaseModel):
    """A person says this warning is fine here: kept as a grey line with the reason, while the use stays on `pin`."""
    check: Literal[CHECKS]  # type: ignore[valid-type]
    reason: str = Field(min_length=1, max_length=200)
    pin: str | None = Field(None, max_length=24)  # the pin it was marked on; None: the use's pin now


class Use(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    id: str | None = Field(None, pattern=r"^u[0-9]{1,4}$")  # None: a new use
    pin: str = Field(min_length=1, max_length=24, pattern=PIN)  # the pin's name, as on the board (D4) or pad (12)
    name: str = Field(min_length=1, max_length=40)  # what it's for here: SDA, Log TX, Sensor power
    kind: Literal[KINDS]  # type: ignore[valid-type]
    for_: list[str] = Field(default_factory=list, alias="for", max_length=32)  # the parts (sensor ids) it serves
    wake: bool | None = None  # an interrupt that wakes the board from deep sleep
    notes: str = Field("", max_length=300)
    checked: bool = True  # a person's tick on an agent's entry; ignored from agents
    fine: list[Fine] = Field(default_factory=list, max_length=len(CHECKS))

    @model_validator(mode="after")
    def _wake(self):
        if self.wake and self.kind != "interrupt":
            raise ValueError(f"{self.name}: only an interrupt wakes the board")
        if any(not re.fullmatch(r"s[0-9]{1,4}", s) for s in self.for_):
            raise ValueError(f"{self.name}: 'for' lists part ids (s1, s2, ...)")
        return self


class Point(BaseModel):
    """An outside point of the design (level 2): a connector's pin or a test point, and what it carries."""
    id: str | None = Field(None, pattern=r"^x[0-9]{1,4}$")  # None: a new point
    at: str = Field(min_length=1, max_length=24, pattern=PIN)  # J1-3, TP1: as printed on the PCB
    group: str = Field("", max_length=24)  # J1; empty: from `at` (J1-3 is on J1)
    signal: str = Field(min_length=1, max_length=40)  # a use's id (u1) or name, 3v3, gnd, or another name (EN, 5V)
    notes: str = Field("", max_length=300)
    checked: bool = True  # a person's tick on an agent's entry; ignored from agents


def group_of(at: str) -> str:
    """The connector a point is on, from its name: J1-3 and J1.3 are on J1; TP1 is on nothing."""
    m = re.fullmatch(r"(.+?)[-.:/][0-9A-Za-z]+", at)
    return m.group(1) if m else ""


class PinsIn(BaseModel):
    uses: list[Use] = Field(default_factory=list, max_length=MAX_USES)
    points: list[Point] | None = Field(None, max_length=MAX_USES)  # None: keep the stored ones


CONTENT = ("pin", "name", "kind", "for", "wake", "notes")


def _content(u: dict) -> tuple:
    return tuple((u.get(k) or None) if k != "for" else tuple(u.get("for") or ()) for k in CONTENT)


def check_map(body: PinsIn | dict, stored: dict | None, sensor_ids: set[str], known_pins: list[str],
              agent: str | None) -> dict:
    """The map to store: ids for new uses, pin names as the boards spell them, who wrote each entry and whether a
    person checked it, fine marks that still hold. agent: the agent's name when an agent saves, else None (a person).
    stored: the map now. known_pins: the pin names of the revision's controllers."""
    m = body if isinstance(body, PinsIn) else PinsIn(**body)
    stored = stored or {}
    before = {u["id"]: u for u in stored.get("uses") or []}
    used = [int(u.id[1:]) for u in m.uses if u.id]
    if len(used) != len(set(used)):
        raise MapError("two uses have the same id")
    spell = {p.lower(): p for p in known_pins}
    nxt = max([*used, *(int(i[1:]) for i in before)], default=0) + 1
    out = []
    for u in m.uses:
        missing = [s for s in u.for_ if s not in sensor_ids]
        if missing:
            raise MapError(f"{u.name}: no part {', '.join(missing)} in this revision's parts list")
        d: dict = {"id": u.id, "pin": spell.get(u.pin.lower(), u.pin), "name": u.name.strip(), "kind": u.kind,
                   "for": list(dict.fromkeys(u.for_)), "notes": u.notes.strip()}
        if u.kind == "interrupt":
            d["wake"] = bool(u.wake)
        if not d["id"]:
            d["id"], nxt = f"u{nxt}", nxt + 1
        prev = before.get(d["id"])
        changed = prev is None or _content(prev) != _content(d)
        if agent:
            if changed:
                d.update(source="agent", agent=agent[:60], checked=False)
            else:
                d.update(source=prev.get("source", "agent"), checked=bool(prev.get("checked")),
                         **({"agent": prev["agent"]} if prev.get("agent") else {}))
            fine = (prev or {}).get("fine") or []  # agents don't mark warnings fine
        else:
            if prev is None or prev.get("source") != "agent":
                d.update(source="you", checked=True)
            else:  # an agent's entry: a person's tick, or a person's edit, checks it
                d.update(source="agent", checked=True if changed else u.checked,
                         **({"agent": prev["agent"]} if prev.get("agent") else {}))
            fine = [f.model_dump() for f in u.fine]
        kept = {}
        for f in fine:
            pin = f.get("pin") or d["pin"]
            if pin == d["pin"]:  # back when the pin changes
                kept[f["check"]] = {"check": f["check"], "pin": pin, "reason": f["reason"].strip()}
        if kept:
            d["fine"] = list(kept.values())
        out.append(d)
    if m.points is None:
        points = [dict(p) for p in stored.get("points") or []]
        _join(points, out, before, strict=False)
    else:
        points = []
        pids = [int(p.id[1:]) for p in m.points if p.id]
        if len(pids) != len(set(pids)):
            raise MapError("two points have the same id")
        ats = [p.at.lower() for p in m.points]
        twice = sorted({p.at for p in m.points if ats.count(p.at.lower()) > 1})
        if twice:
            raise MapError(f"{', '.join(twice)}: two points at the same place")
        old = {p["id"]: p for p in stored.get("points") or []}
        pn = max([*pids, *(int(i[1:]) for i in old)], default=0) + 1
        for p in m.points:
            d = {"id": p.id, "at": p.at, "group": p.group.strip() or group_of(p.at), "signal": p.signal.strip(),
                 "notes": p.notes.strip()}
            if not d["id"]:
                d["id"], pn = f"x{pn}", pn + 1
            points.append(d)
        _join(points, out, before)
        for d, p in zip(points, m.points):
            prev = old.get(d["id"])
            same = prev is not None and all(prev.get(k) == d.get(k) for k in ("at", "group", "signal", "notes"))
            if agent and not same:
                d.update(source="agent", agent=agent[:60], checked=False)
            elif agent:
                d.update({k: prev[k] for k in ("source", "agent", "checked") if k in prev})
            elif prev is None or prev.get("source") != "agent":
                d.update(source="you", checked=True)
            else:
                d.update(source="agent", checked=True if not same else p.checked,
                         **({"agent": prev["agent"]} if prev.get("agent") else {}))
    return {"uses": out, "points": points}


def _join(points: list[dict], uses: list[dict], before: dict[str, dict], strict: bool = True) -> None:
    """A point's signal as stored: a use's id when it names a use of the map (by id or by name), 3v3 / gnd, else the
    name. A point whose use is gone keeps that use's name (a later use may get its id)."""
    ids = {u["id"]: u for u in uses}
    names: dict[str, list[dict]] = {}
    for u in uses:
        names.setdefault(u["name"].lower(), []).append(u)
    for d in points:
        sig = d["signal"]
        if re.fullmatch(r"u[0-9]{1,4}", sig):
            if sig in ids:
                continue
            if sig in before:
                d["signal"] = before[sig]["name"]
                continue
            if strict:
                raise MapError(f"{d['at']}: the map has no use {sig}")
            continue
        if sig.lower() in POWER_WORDS:
            d["signal"] = POWER_WORDS[sig.lower()]
        elif len(names.get(sig.lower(), [])) == 1:
            d["signal"] = names[sig.lower()][0]["id"]


def carried(p: dict, uses: list[dict]) -> dict:
    """What a point carries, for people: {label: SDA | 3V3 | GND | the name, use: the use's id, pin, kind} (use, pin and
    kind None when no use of the map is behind it)."""
    sig = p.get("signal") or ""
    u = next((x for x in uses if x["id"] == sig), None)
    if u:
        return {"label": u["name"], "use": u["id"], "pin": u["pin"], "kind": u["kind"]}
    return {"label": POWER.get(sig, sig), "use": None, "pin": None, "kind": None}


def point_checks(uses: list[dict], points: list[dict], pin_names: list[str]) -> list[dict]:
    """A point whose signal no pin carries: not a use of the map, not 3V3 or GND, not a pin of the boards (5V, EN)."""
    known = {n.lower() for n in pin_names} | {u["name"].lower() for u in uses}
    out = []
    for p in points:
        c = carried(p, uses)
        if c["use"] or p.get("signal") in POWER or c["label"].lower() in known:
            continue
        out.append({"code": "point_signal", "level": "warn", "use": None, "pin": None, "point": p["id"],
                    "message": f"{p['at']} carries {c['label']}, but no pin of the map does."})
    return out


def diff(before: dict | None, now: dict) -> tuple[dict[str, dict], list[dict]]:
    """The uses against the revision before: per use id {status: same | moved | added, was?: the pin before}, and
    the uses that are gone. None: there is no revision before."""
    if before is None:
        return {}, []
    left = list(before.get("uses") or [])
    uses = now.get("uses") or []
    matched: dict[str, dict] = {}
    for u in uses:
        prev = next((p for p in left if p.get("id") == u["id"]), None)
        if prev:
            matched[u["id"]] = prev
            left.remove(prev)
    for u in uses:
        if u["id"] in matched:
            continue
        prev = next((p for p in left if p.get("name", "").lower() == u["name"].lower()), None)
        if prev:
            matched[u["id"]] = prev
            left.remove(prev)
    out = {}
    for u in uses:
        prev = matched.get(u["id"])
        if prev is None:
            out[u["id"]] = {"status": "added"}
        elif prev.get("pin") != u["pin"]:
            out[u["id"]] = {"status": "moved", "was": prev.get("pin")}
        else:
            out[u["id"]] = {"status": "same"}
    return out, [{"name": p.get("name", ""), "pin": p.get("pin", ""), "kind": p.get("kind", "other")} for p in left]


# the boards: pins and what they can do ------------------------------------------------------------------------------
def board_pins(kind: str, body: dict, gpios: list[dict]) -> list[dict]:
    """A library entry's pins with what each GPIO can do: a dev board's or module's pins, an MCU's GPIOs."""
    info = {g["name"]: g for g in gpios}
    parts: dict[str, list[str]] = {}
    for o in body.get("onboard") or []:
        for g in o.get("gpio") or []:
            parts.setdefault(g, []).append(o["name"])
    if kind in ("board", "module"):
        raw = body.get("pins") or []
    else:
        raw = [{"pin": g["name"], "gpio": g["name"]} for g in gpios]
    out = []
    for p in raw:
        g = info.get(p.get("gpio") or "", {})
        out.append({"pin": p["pin"], "gpio": p.get("gpio"), **({"label": p["label"]} if p.get("label") else {}),
                    **({"default": p["default"]} if p.get("default") else {}),
                    **({"notes": p["notes"]} if p.get("notes") else {}),
                    "can": g.get("can") or [], **({"adc": g["adc"]} if g.get("adc") else {}),
                    **({"options": g["options"]} if g.get("options") else {}),
                    **({"gpio_notes": g["notes"]} if g.get("notes") else {}),
                    **({"onboard": parts[p["gpio"]]} if p.get("gpio") in parts else {})})
    return out


def _label(name: str, pin: str, gpio: str | None) -> str:
    return f"{pin} ({gpio})" if gpio and gpio != pin else pin


def board_checks(uses: list[dict], board: dict) -> list[dict]:
    """What doesn't fit between the map and one library entry (its pins from board_pins())."""
    pins = {p["pin"]: p for p in board["pins"]}
    entry = board["name"]
    out = []

    def warn(code: str, u: dict, msg: str) -> None:
        out.append({"code": code, "level": "warn", "use": u["id"], "pin": u["pin"], "message": msg})

    def able(c: str) -> str:
        names = [p["pin"] for p in board["pins"] if c in p["can"]]
        return f" Pins that can: {', '.join(names[:12])}{', …' if len(names) > 12 else ''}." if names else ""

    for u in uses:
        p = pins.get(u["pin"])
        if p is None:
            warn("missing", u, f"{u['name']}: the {entry} has no pin {u['pin']}.")
            continue
        g = p.get("gpio")
        if not g:
            if u["kind"] != "other":
                warn("no_gpio", u, f"{u['name']}: {u['pin']} isn't a GPIO on the {entry} (power, ground or reset).")
            continue
        at = _label(u["name"], u["pin"], g)
        can = set(p["can"])
        if u["kind"] == "analog" and "adc" not in can:
            warn("adc", u, f"{u['name']} is an analog input, but {at} has no ADC on the {entry}.{able('adc')}")
        if u["kind"] == "interrupt" and u.get("wake") and "wake" not in can:
            warn("wake", u, f"{u['name']} wakes the board, but {at} can't wake the {entry} from deep sleep.{able('wake')}")
        if u["kind"] in DRIVES and "input_only" in can:
            warn("input_only", u, f"{u['name']} drives the pin, but {at} is input only on the {entry}.")
        why = f" ({p['gpio_notes']})" if p.get("gpio_notes") else ""
        if "strap" in can:
            warn("strap", u, f"{u['name']} is on {at}, a strapping pin of the {entry}: it's read at boot{why}.")
        if "flash" in can:
            warn("flash", u, f"{u['name']} is on {at}, which the {entry}'s flash or PSRAM uses.")
        if "usb" in can:
            warn("usb", u, f"{u['name']} is on {at}, the {entry}'s USB{why}.")
        for part in p.get("onboard") or []:
            warn("onboard", u, f"{u['name']} is on {at}, which the {entry}'s own {part} uses.")
    return out


def map_checks(uses: list[dict], sensors: list[dict]) -> list[dict]:
    """What doesn't fit within the map, whatever the board: a pin used twice, bus parts without their bus."""
    out = []
    by_pin: dict[str, list[dict]] = {}
    for u in uses:
        by_pin.setdefault(u["pin"], []).append(u)
    for pin, us in by_pin.items():
        for u in us[1:]:
            out.append({"code": "twice", "level": "warn", "use": u["id"], "pin": pin,
                        "message": f"{pin} is used twice: {us[0]['name']} and {u['name']}."})
    kinds = {u["kind"] for u in uses}

    def names(bus: str) -> str:
        return ", ".join(s.get("name") or s.get("chip") or s.get("role") or s["id"] for s in sensors if s.get("bus") == bus)
    if any(s.get("bus") == "i2c" for s in sensors) and not {"i2c_sda", "i2c_scl"} <= kinds:
        out.append({"code": "no_i2c", "level": "note", "use": None, "pin": None,
                    "message": f"The parts list has I2C parts ({names('i2c')}), but the map has no "
                               f"{' and '.join(n for k, n in (('i2c_sda', 'SDA'), ('i2c_scl', 'SCL')) if k not in kinds)}."})
    if any(s.get("bus") == "spi" for s in sensors) and "spi_clk" not in kinds:
        out.append({"code": "no_spi", "level": "note", "use": None, "pin": None,
                    "message": f"The parts list has SPI parts ({names('spi')}), but the map has no SPI clock."})
    return out


LEVEL_ORDER = {"warn": 0, "note": 1}


def with_fine(checks: list[dict], uses: list[dict]) -> list[dict]:
    """Each check with the reason a person marked it fine (None: it isn't), warnings first, fine ones last."""
    fine = {(u["id"], f["check"]): f["reason"] for u in uses for f in u.get("fine") or [] if f.get("pin") == u["pin"]}
    out = [{**c, "fine": fine.get((c["use"], c["code"])) if c["use"] else None} for c in checks]
    return sorted(out, key=lambda c: (c["fine"] is not None, LEVEL_ORDER[c["level"]]))


def view(revision: dict, before: dict | None, controllers: list[tuple[dict, dict]], mcu_of, sensors: list[dict]) -> dict:
    """GET /api/revisions/{id}/pins. controllers: (the revision's controller, its library entry row {id, kind, name,
    body}; kind "generic" for a Generic board); mcu_of(body) -> the MCU's body or None."""
    pmap = revision.get("pins") or {}
    uses = pmap.get("uses") or []
    points = pmap.get("points") or []
    status, gone = diff((before or {}).get("pins") if before else None, pmap)
    boards: list[dict] = []
    for c, t in controllers:
        b = next((x for x in boards if x["type_id"] == t["id"] and t["kind"] != "generic"), None)
        if b:
            b["controllers"].append(c["name"])
            continue
        if t["kind"] == "generic":
            boards.append({"type_id": None, "name": t["name"], "kind": "generic", "mcu": None, "footprint": "",
                           "controllers": [c["name"]], "layout": None, "pins": [], "features": [],
                           "gpios": [], "checks": []})
            continue
        body = t["body"]
        chip = mcu_of(body)
        bp = board_pins(t["kind"], body, (chip or {}).get("gpios") or [])
        b = {"type_id": t["id"], "name": t["name"], "kind": t["kind"], "mcu": chip["name"] if chip else None,
             "footprint": body.get("footprint", ""), "controllers": [c["name"]],
             "layout": resolve(body) if t["kind"] == "board" else None, "pins": bp,
             # the chip's features and all its GPIOs, so the panel can light up the pins that can do one
             "features": (chip or {}).get("features") or [], "gpios": (chip or {}).get("gpios") or []}
        b["checks"] = with_fine(board_checks(uses, b), uses) if uses else []
        boards.append(b)
    checks = (map_checks(uses, sensors) if uses else []) + point_checks(uses, points, known_pins(boards))
    return {"revision": {"id": revision["id"], "name": revision["name"]}, "before": before["name"] if before else None,
            "uses": [{**u, **status.get(u["id"], {})} for u in uses], "gone": gone,
            "points": [{**p, **carried(p, uses)} for p in points],
            "sensors": [{"id": s["id"], "label": s.get("name") or s.get("chip") or s.get("role") or s["id"],
                         "bus": s.get("bus", "none")} for s in sensors],
            "boards": boards, "checks": with_fine(checks, uses)}


def known_pins(boards: list[dict]) -> list[str]:
    return list(dict.fromkeys(p["pin"] for b in boards for p in b["pins"]))


# the bench: which clip goes where ------------------------------------------------------------------------------------
# The analyzer's wiring settings (they keep their keys: the bench is global) and the kind of use each one reads.
READS = {"i2c_sda": "i2c_sda", "i2c_scl": "i2c_scl", "spi_clk": "spi_clk", "spi_mosi": "spi_mosi",
         "spi_miso": "spi_miso", "spi_cs": "spi_cs", "uart0_rx": "uart_tx"}
SHORT = {"i2c_sda": "SDA", "i2c_scl": "SCL", "spi_clk": "SCK", "spi_mosi": "MOSI", "spi_miso": "MISO", "spi_cs": "CS",
         "uart0_rx": "TX"}
BUS_OF = {"i2c_sda": "i2c", "i2c_scl": "i2c", "uart0_rx": "uart0"}  # the check (GET /check) that says what it reads
CLIP_CHECKS = ("no_map", "lacks", "two", "on_module", "swapped", "nonsense", "quiet", "unreadable")


def channel_name(ch: str) -> str:
    """Stored D0-D7, said "ch 0" to "ch 7": D0 is also a pin of a board and of the PPK2."""
    return re.sub(r"^D([0-7])$", r"ch \1", ch)


def clip_list(channels: list[dict], check: dict | None, pmap: dict | None, where: str | None,
              positions: dict | None, now: float, layout: bool = True) -> dict:
    """GET /api/bench/wiring: per analyzer channel the signal it reads, where its clip goes on the board on the bench
    (the outside point that carries it, else the pin itself) and what the check of the wires says it reads; the clips
    to move since they were last where they belong; the bench checks.

    channels: modules.channels_of(), [{channel D1, signal i2c_sda, label}]. check: the analyzer's GET /check. pmap: the
    pin map of the revision on the bench (None: nothing on the bench, or Scratch). where: the revision ("Rev A"), for
    the words. positions: where each signal's clip was last known to sit, {at: {signal: "D4"}, seen: {signal: t}}
    (settings `clips`). layout: the bench's board is drawn with its pins (a dev board): a bare module's pin can't be
    reached by hand. Returns also `positions`, to store when it changed."""
    check = check or {}
    pmap = pmap or {}
    uses, points = pmap.get("uses") or [], pmap.get("points") or []
    pos = {"at": dict((positions or {}).get("at") or {}), "seen": dict((positions or {}).get("seen") or {})}
    clips, moves, out = [], [], []

    def note(code: str, level: str, msg: str, channel: str | None = None) -> None:
        out.append({"code": code, "level": level, "channel": channel, "message": msg})

    if where and not uses:
        note("no_map", "note", f"{where} has no pin map yet, so this list can't say where each clip goes "
                               "(Hardware › Pins).")
    for c in channels:
        sig, ch = c["signal"], c["channel"]
        kind = READS.get(sig)
        name = f"{channel_name(ch)} ({SHORT.get(sig, c['label'])})"
        mine = [u for u in uses if u["kind"] == kind] if kind else []
        u = mine[0] if mine else None
        at_point = next((p for p in points if u and p.get("signal") == u["id"]), None)
        at, on = (at_point["at"], "point") if at_point else ((u["pin"], "pin") if u else (None, None))
        bus = BUS_OF.get(sig)
        res = check.get(bus) if bus else None
        reads = res.get("state") if isinstance(res, dict) else None
        if uses and kind and not u:
            note("lacks", "note", f"{name} reads {c['label']}, but {where or 'this board'} has no "
                                  f"{KIND_NAMES[kind]} in its pin map: that channel isn't used.", ch)
        if len(mine) > 1:
            note("two", "note", f"{where} has {len(mine)} pins for {KIND_NAMES[kind]} "
                                f"({', '.join(x['name'] + ' on ' + x['pin'] for x in mine)}): {name} goes on the first.", ch)
        if u and on == "pin" and points and not layout:
            note("on_module", "note", f"{name} goes on the module's pin {u['pin']} itself: no outside point carries "
                                      f"{u['name']}.", ch)
        row = {"channel": ch, "name": channel_name(ch), "signal": sig, "label": c["label"], "short": SHORT.get(sig, ""),
               "use": {"id": u["id"], "name": u["name"], "pin": u["pin"]} if u else None, "at": at, "on": on,
               "reads": reads, "move": None}
        was = pos["at"].get(sig)
        if at and was and was != at:
            seen = pos["seen"].setdefault(sig, now)
            if _decodes(sig, res, now - seen):
                pos["at"][sig] = at  # the bus decodes from where it is now: the clip was moved
                pos["seen"].pop(sig, None)
            else:
                row["move"] = {"from": was, "to": at}
                moves.append({"channel": ch, "name": name, "from": was, "to": at})
        elif at:
            pos["at"][sig] = at
            pos["seen"].pop(sig, None)
        clips.append(row)
    gnd = next((p["at"] for p in points if p.get("signal") == "gnd"), None)
    i2c, uart = check.get("i2c"), check.get("uart0")
    if isinstance(i2c, dict):
        sda, scl = channel_name(i2c.get("sda", "")), channel_name(i2c.get("scl", ""))
        if i2c.get("state") == "swapped":
            note("swapped", "warn", f"I2C SDA and SCL look swapped: {sda} behaves like the clock and {scl} like the "
                                    "data. Swap them in the analyzer's settings.")
        elif i2c.get("state") == "nonsense":
            note("nonsense", "warn", f"Nothing sensible on I2C ({sda}, {scl}): the messages fit neither order. Is each "
                                     "clip on its signal, and ground connected?")
        elif i2c.get("state") == "quiet" and uses:
            note("quiet", "note", f"Nothing changes on I2C ({sda}, {scl}) now: a sleeping board, or clips that aren't on.")
    if isinstance(uart, dict) and uart.get("state") == "unreadable":
        note("unreadable", "warn", f"The log on {channel_name(uart.get('pin', ''))} isn't readable text at "
                                   f"{uart.get('baud')} baud: check its speed, and that the clip is on the board's TX.")
    return {"clips": clips, "ground": gnd or "GND", "moves": moves, "checks": out, "positions": pos}


def _decodes(sig: str, res: dict | None, since_s: float) -> bool:
    """The bus a clip reads decodes from where it is now: a verdict on traffic that came after the clip had to move."""
    if not isinstance(res, dict) or res.get("state") != "ok":
        return False
    if sig.startswith("i2c_"):
        idle = res.get("idle_s")
        return idle is not None and idle < since_s
    if sig == "uart0_rx":  # readable text in the last 10 s, all of it after the move
        return since_s > 10.0 and (res.get("recent_bytes") or 0) > 0
    return False


def moved(clips: dict) -> dict:
    """"Moved": every clip is where the list says now."""
    pos = clips["positions"]
    return {"at": {**pos["at"], **{c["signal"]: c["at"] for c in clips["clips"] if c["at"]}}, "seen": {}}
