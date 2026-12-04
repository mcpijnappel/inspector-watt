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
- No limit on how many SDA, SCL, SPI or UART uses a map has: some boards have two I2C buses. An I2C, SPI or UART use
  has a bus number (`bus_no`, 1 when there's only one: a map stored before it existed reads as bus 1), and an I2C part
  of the parts list says which bus it's on (projects.Sensor.bus_no). The checks go per bus.
- Kinds: the buses (I2C, SPI, UART, I2S, CAN), plain pins (output, input, interrupt, analog in, other), PWM out and
  pulse in / counter.
- Design checks (board_checks(), feature_checks(), map_checks()): read from the library and the revision only, no
  hardware. With the chip's feature list (controllers.Feature) they count uses against its peripherals (only where the
  datasheet's count is clearly a number), and on a chip where a peripheral goes on one of a few pins (GPIO `options`)
  they say when a pin can't do a use, when one bus is split over two blocks (RP2040 I2C0 and I2C1), and when two PWM
  outputs share a slice. A chip where it goes on any pin (ESP32 GPIO matrix, nRF52 PSEL) gets none of the "can't".
  nRF54: clock lines only on the pins the data flags as clock pins, where it has the pin at all. A warning can be marked "fine"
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
         "interrupt", "analog", "other", "pwm_out", "pulse_in", "i2s_clk", "i2s_ws", "i2s_din", "i2s_dout", "can_tx",
         "can_rx")
KIND_NAMES = {"i2c_sda": "I2C data", "i2c_scl": "I2C clock", "spi_clk": "SPI clock", "spi_mosi": "SPI MOSI",
              "spi_miso": "SPI MISO", "spi_cs": "SPI chip select", "uart_tx": "UART out (TX)",
              "uart_rx": "UART in (RX)", "output": "output", "input": "input", "interrupt": "interrupt",
              "analog": "analog in", "other": "other", "pwm_out": "PWM out", "pulse_in": "pulse in / counter",
              "i2s_clk": "I2S clock", "i2s_ws": "I2S word select", "i2s_din": "I2S data in", "i2s_dout": "I2S data out",
              "can_tx": "CAN TX", "can_rx": "CAN RX"}
DRIVES = {"i2c_sda", "i2c_scl", "spi_clk", "spi_mosi", "spi_cs", "uart_tx", "output", "pwm_out", "i2s_clk", "i2s_ws",
          "i2s_dout", "can_tx"}  # the pin must be an output
# the kinds with a bus number (1 when there's only one bus: nothing to fill in), and the bus each belongs to
BUS_OF_KIND = {"i2c_sda": "i2c", "i2c_scl": "i2c", "spi_clk": "spi", "spi_mosi": "spi", "spi_miso": "spi",
               "spi_cs": "spi", "uart_tx": "uart", "uart_rx": "uart"}
MAX_BUS = 8
# check codes: per board (from its library entry), and for the whole map
CHECKS = ("missing", "no_gpio", "adc", "wake", "input_only", "strap", "flash", "usb", "onboard", "twice", "no_i2c",
          "no_spi", "point_signal", "bus_line", "count", "cant", "block", "slice", "clock")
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
    bus_no: int | None = Field(None, ge=1, le=MAX_BUS)  # I2C, SPI, UART: which bus (None: 1); ignored for other kinds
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


def bus_no(u: dict) -> int | None:
    """A use's bus number: 1 when not stored (a map from before bus numbers); None for a kind without one."""
    return (u.get("bus_no") or 1) if u.get("kind") in BUS_OF_KIND else None


def _content(u: dict) -> tuple:
    return (*((u.get(k) or None) if k != "for" else tuple(u.get("for") or ()) for k in CONTENT), bus_no(u))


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
        if u.kind in BUS_OF_KIND:
            d["bus_no"] = u.bus_no or 1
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
    return out + feature_checks(uses, board)


def map_checks(uses: list[dict], sensors: list[dict]) -> list[dict]:
    """What doesn't fit within the map, whatever the board: a pin used twice, a bus missing a line (per bus number),
    bus parts without their bus."""
    out = []
    by_pin: dict[str, list[dict]] = {}
    for u in uses:
        by_pin.setdefault(u["pin"], []).append(u)
    for pin, us in by_pin.items():
        for u in us[1:]:
            out.append({"code": "twice", "level": "warn", "use": u["id"], "pin": pin,
                        "message": f"{pin} is used twice: {us[0]['name']} and {u['name']}."})
    i2c_parts = [s for s in sensors if s.get("bus") == "i2c"]
    # "bus 2" only once there's more than bus 1: one bus has nothing to fill in, and nothing to say about it
    many = {g: any(bus_no(u) != 1 for u in uses if BUS_OF_KIND.get(u["kind"]) == g) for g in ("i2c", "spi", "uart")}
    many["i2c"] = many["i2c"] or any((s.get("bus_no") or 1) != 1 for s in i2c_parts)

    def on(kind: str, n: int | None = None) -> list[dict]:
        return [u for u in uses if u["kind"] == kind and (n is None or bus_no(u) == n)]

    def line(u: dict, msg: str) -> None:
        out.append({"code": "bus_line", "level": "warn", "use": u["id"], "pin": u["pin"], "message": msg})

    def bw(g: str, n: int) -> str:
        return f" bus {n}" if many[g] else ""
    for n in sorted({bus_no(u) for u in uses if BUS_OF_KIND.get(u["kind"]) == "i2c"}):
        sda, scl = on("i2c_sda", n), on("i2c_scl", n)
        if sda and not scl:
            line(sda[0], f"I2C{bw('i2c', n)} has SDA ({_on(sda)}) but no SCL.")
        elif scl and not sda:
            line(scl[0], f"I2C{bw('i2c', n)} has SCL ({_on(scl)}) but no SDA.")
    for n in sorted({bus_no(u) for u in uses if BUS_OF_KIND.get(u["kind"]) == "spi"}):
        clk = on("spi_clk", n)
        data = on("spi_mosi", n) + on("spi_miso", n)
        if not clk:
            rest = data + on("spi_cs", n)
            line(rest[0], f"SPI{bw('spi', n)} has {_on(rest)} but no clock.")
        elif not data:
            line(clk[0], f"SPI{bw('spi', n)} has a clock ({_on(clk)}) but no MOSI or MISO.")
    i2s = [u for u in uses if u["kind"].startswith("i2s_")]
    if i2s:
        missing = [w for k, w in (("i2s_clk", "clock"), ("i2s_ws", "word select")) if not on(k)]
        if not on("i2s_din") and not on("i2s_dout"):
            missing.append("data line")
        if missing:
            line(i2s[0], f"I2S has {_on(i2s)} but no {' and no '.join(missing)}.")
    tx, rx = on("can_tx"), on("can_rx")
    if bool(tx) != bool(rx):
        line((tx or rx)[0], f"CAN has {'TX' if tx else 'RX'} ({_on(tx or rx)}) but no {'RX' if tx else 'TX'}: its "
                            "transceiver needs both.")

    def names(parts: list[dict]) -> str:
        return ", ".join(s.get("name") or s.get("chip") or s.get("role") or s["id"] for s in parts)
    for n in sorted({s.get("bus_no") or 1 for s in i2c_parts}):
        if not on("i2c_sda", n) and not on("i2c_scl", n):
            here = [s for s in i2c_parts if (s.get("bus_no") or 1) == n]
            out.append({"code": "no_i2c", "level": "note", "use": None, "pin": None,
                        "message": f"The parts list has I2C parts{f' on bus {n}' if many['i2c'] else ''} ({names(here)}), "
                                   f"but the map has no SDA and SCL{f' on bus {n}' if many['i2c'] else ''}."})
    if any(s.get("bus") == "spi" for s in sensors) and not on("spi_clk"):
        out.append({"code": "no_spi", "level": "note", "use": None, "pin": None,
                    "message": f"The parts list has SPI parts ({names([s for s in sensors if s.get('bus') == 'spi'])}), "
                               "but the map has no SPI clock."})
    return out


def _on(us: list[dict]) -> str:
    return ", ".join(f"{u['name']} on {u['pin']}" for u in us)


# the chip's features: what a pin can be, and how many of each ------------------------------------------------------
# which features of a chip (controllers.FEATURE_KINDS) a kind of use needs
FEATURE_OF = {"i2c_sda": ("i2c",), "i2c_scl": ("i2c",), "spi_clk": ("spi",), "spi_mosi": ("spi",), "spi_miso": ("spi",),
              "uart_tx": ("uart",), "uart_rx": ("uart",), "i2s_clk": ("i2s",), "i2s_ws": ("i2s",), "i2s_din": ("i2s",),
              "i2s_dout": ("i2s",), "can_tx": ("can",), "can_rx": ("can",), "pwm_out": ("pwm", "motor_pwm", "timer"),
              "pulse_in": ("pulse_counter", "capture")}
# the signal a kind is in a feature's pin list, as the datasheets write it: I2C0 SDA, I2C1_SCL, SDA0 (RA4M1 IIC0),
# SPI0 TX (the RP2040's MOSI), MOSIA and RSPCKA (RA4M1 SPI A), CTX0, FDCAN1_TX, I2S1_CK, I2S SD0 (SAMD21, in or out),
# SSIBCK0. None: any signal of the feature (a PWM output, a capture or counter input).
ROLES = {"i2c_sda": "SDA", "i2c_scl": "SCL", "spi_clk": "R?SPCK|SCK|SCLK", "spi_mosi": "MOSI|TX|SDO|COPI",
         "spi_miso": "MISO|RX|SDI|CIPO", "uart_tx": "TXD?", "uart_rx": "RXD?", "i2s_clk": "SSIBCK|BCLK|BCK|SCK|CK",
         "i2s_ws": "SSILRCK|LRCK|WS|FS", "i2s_din": "SSIRXD|SDIN|DIN|SDI|SD", "i2s_dout": "SSITXD|DOUT|SDO|SD",
         "can_tx": "C?TX", "can_rx": "C?RX", "pwm_out": None, "pulse_in": None}
NOT_OUT = re.compile(r"BKIN|ETR|_IN\d|^AGTEE|GTETRG")  # a timer's input signals: no PWM out on them
CLOCKS = ("i2c_scl", "spi_clk", "i2s_clk")  # nRF54: only on a pin flagged "clock pin"
# the lines of one bus, in the order the checks name them (the first is the one the others go with)
BUS_LINES = {"i2c": ("i2c_sda", "i2c_scl"), "spi": ("spi_clk", "spi_mosi", "spi_miso"), "uart": ("uart_tx", "uart_rx"),
             "i2s": ("i2s_clk", "i2s_ws", "i2s_din", "i2s_dout"), "can": ("can_tx", "can_rx")}


def clear_count(text: str | None) -> int | None:
    """How many, from a feature's count as the datasheet says it, only when that's clearly one number: "6 channels,
    4 timers, duty up to 20 bits" is 6, "2 (UART0, UART1)" is 2, "8 slices × 2 outputs (A/B) = 16 channels" is 16. "4 units × 2 channels",
    "3 USART, 3 UART and 1 LPUART", "2 per channel", "up to 6": None (not sure, so no check). "8 (one per
    slice)" is 8."""
    t = (text or "").strip()
    # "2 per channel", "4 units, each with 2 inputs", "2 I/O pins per channel": how many depends on what you count
    if not t or re.match(r"up to\b|\d+\s+per\b", t) or re.search(r"\beach\b|\bper channel\b", t):
        return None
    m = re.search(r"=\s*(\d+)\s+channels\b", t)
    if m:
        return int(m[1])
    if "×" in t or re.search(r"\d\s*x\s*\d", t):
        return None
    m = re.match(r"(\d+)\s*(?:(?:channels?|units?|controllers?|instances?|blocks?|general-purpose)\b)?\s*(?:[,:;(]|$)", t)
    return int(m[1]) if m else None


def _short(name: str) -> str:
    """A feature's short name: LEDC of "LED PWM (LEDC)"; else its name."""
    m = re.search(r"\(([A-Za-z0-9]+)\)\s*$", name)
    return m[1] if m else name


def _or(xs: list[str]) -> str:
    return xs[0] if len(xs) == 1 else f"{', '.join(xs[:-1])} or {xs[-1]}"


def _signal(kind: str, key: str, feature: str) -> str | None:
    """The block a feature's signal belongs to when it is `kind` (I2C1 for "I2C1 SDA", IIC0 for RA4M1's "SDA0"), else
    None. PWM out and pulse in: the signal itself."""
    role = ROLES.get(kind)
    if role is None:
        return None if kind == "pwm_out" and NOT_OUT.search(key) else key
    if kind.startswith("spi_") and "I2S" in key:  # STM32's SPI1-3 list their I2S signals too
        return None
    toks = [t for t in re.split(r"[\s_/()]+", key) if t]
    for i, t in enumerate(toks):
        m = re.fullmatch(rf"(?:{role})(\d*|[AB]?)", t)
        if m:
            rest = [x for j, x in enumerate(toks) if j != i]
            prefix = re.match(r"[A-Za-z]+", feature)
            return " ".join(rest) + m[1] if rest else f"{prefix[0] if prefix else ''}{m[1]}"
    return None


class Chip:
    """What the checks need from a board's MCU: its features, each GPIO's options, and the nRF54 clock pins."""

    def __init__(self, board: dict):
        self.name = board.get("mcu") or board["name"]
        self.features: list[dict] = board.get("features") or []
        self.options = {g["name"]: g.get("options") or [] for g in board.get("gpios") or []}
        self.clock = {g for g, o in self.options.items() if "clock pin" in o}
        # a chip where a peripheral goes on one of a few pins lists each GPIO's options. The nRF54 lists only its
        # dedicated and clock pins, and only partly: it gets the clock-pin rule, never "can't".
        self.few = any(self.options.values()) and not self.clock
        self._t: dict[str, list[tuple[str, set[str], str]] | None] = {}

    def table(self, kind: str) -> list[tuple[str, set[str], str]] | None:
        """(block, the GPIOs, the feature's name) for each signal that does `kind`; None when any pin can, or the data
        doesn't say (no such feature, no signal that matches, not a pick-a-few chip)."""
        if kind not in self._t:
            fk = FEATURE_OF.get(kind)
            fs = [f for f in self.features if f.get("kind") in (fk or ()) and f.get("pins") not in ("none", "per-gpio")]
            rows = None
            if self.few and fs and not any(f.get("pins") == "any" for f in fs):
                rows = [(b, set(gs), f["name"]) for f in fs for key, gs in f["pins"].items()
                        if (b := _signal(kind, key, f["name"])) is not None] or None
            self._t[kind] = rows
        return self._t[kind]

    def able(self, kind: str) -> set[str] | None:
        """The GPIOs that can do `kind`; None: any, or not known."""
        t = self.table(kind)
        return set().union(*(gs for _, gs, _ in t)) if t else None

    def cant(self, kind: str, gpio: str) -> bool:
        """The data says this GPIO can't do `kind` (only on a GPIO the data lists options for)."""
        if self.clock and kind in CLOCKS:
            return bool(self.options.get(gpio)) and gpio not in self.clock
        ok = self.able(kind)
        return ok is not None and bool(self.options.get(gpio)) and gpio not in ok

    def blocks(self, kind: str, gpio: str) -> set[str]:
        return {b for b, gs, _ in self.table(kind) or [] if gpio in gs}

    def slice_of(self, gpio: str) -> tuple[str, str] | None:
        """RP2040 / RP2350: the PWM slice and channel (A, B) of a GPIO, when it has one."""
        hits = {(m[1], m[2]) for f in self.features if f.get("kind") == "pwm" and isinstance(f.get("pins"), dict)
                for key, gs in f["pins"].items() if gpio in gs and (m := re.fullmatch(r"PWM(\d+) ([AB])", key))}
        return next(iter(hits)) if len(hits) == 1 else None

    def count(self, kinds: tuple[str, ...], skip: str | None = None) -> tuple[int, list[dict]] | None:
        """How many the features of these kinds have together; None when there are none or one's count isn't clear."""
        fs = [f for f in self.features if f.get("kind") in kinds and not (skip and re.search(skip, f["name"], re.I))]
        ns = [clear_count(f.get("count")) for f in fs]
        if not fs or any(n is None for n in ns):
            return None
        return sum(ns), fs  # type: ignore[arg-type]


def feature_checks(uses: list[dict], board: dict) -> list[dict]:
    """What the chip's feature list says about the map on one board: a pin that can't do its use (pick-a-few chips),
    a clock line off a clock pin (nRF54), a bus split over two blocks, two PWM outputs on one slice, more uses than the
    chip has of a peripheral."""
    chip = Chip(board)
    if not chip.features:
        return []
    pins = {p["pin"]: p for p in board["pins"]}
    entry = board["name"]
    out: list[dict] = []

    def add(code: str, u: dict, msg: str, level: str = "warn") -> None:
        out.append({"code": code, "level": level, "use": u["id"], "pin": u["pin"], "message": msg})

    def gpio(u: dict) -> str | None:
        return (pins.get(u["pin"]) or {}).get("gpio")

    def where(gs: set[str]) -> list[str]:
        return [p["pin"] for p in board["pins"] if p.get("gpio") in gs]

    def at(u: dict) -> str:
        return _label(u["name"], u["pin"], gpio(u))

    def what(u: dict) -> str:  # "Fan tach (pulse in / counter)"; "CAN TX", not "CAN TX (CAN TX)"
        k = KIND_NAMES[u["kind"]]
        return u["name"] if u["name"].lower() == k.lower() else f"{u['name']} ({k})"
    cant: set[str] = set()
    for u in uses:
        g, k = gpio(u), u["kind"]
        if not g or k not in FEATURE_OF or not chip.cant(k, g):
            continue
        cant.add(u["id"])
        if chip.clock and k in CLOCKS:
            can = where(chip.clock)
            add("clock", u, f"{what(u)} is on {at(u)}, which isn't a clock pin of the {chip.name}: SCK, "
                            f"SCL and I2S clocks only work on one.{f' Clock pins here: {_or(can)}.' if can else ''}")
            continue
        can = where(chip.able(k) or set())
        named = sorted({n for _, _, n in chip.table(k) or []}) if k in ("pwm_out", "pulse_in") else []
        which = f" ({', '.join(named)})" if named else ""
        add("cant", u, f"{what(u)} is on {at(u)}, which can't do that on the {entry}. "
                       + (f"Pins that can{which}: {', '.join(can)}." if can else "None of its pins can."))
    # one bus, one block: SDA and SCL both on I2C1, not one on I2C0
    for grp, kinds in BUS_LINES.items():
        nums = sorted({bus_no(u) or 1 for u in uses if u["kind"] in kinds})
        for n in nums:
            mem = [u for k in kinds for u in uses if u["kind"] == k and (bus_no(u) or 1) == n and u["id"] not in cant
                   and gpio(u) and chip.table(k)]
            if len({u["kind"] for u in mem}) < 2:
                continue
            bl = {u["id"]: chip.blocks(u["kind"], gpio(u)) for u in mem}  # type: ignore[arg-type]
            if not all(bl.values()):
                continue
            # blocks only when every line has the same names: SAMD21's "SDA (PAD0)" and "SCL (PAD1)" don't say one
            uni = [{b for b, _, _ in chip.table(k) or []} for k in dict.fromkeys(u["kind"] for u in mem)]
            if not set.intersection(*uni):
                continue
            seen = [b for u in mem for b in sorted(bl[u["id"]])]
            best = max(dict.fromkeys(seen), key=lambda b: sum(b in x for x in bl.values()))
            with_best = [u for u in mem if best in bl[u["id"]]]
            for u in mem:
                if best in bl[u["id"]]:
                    continue
                to = where({g for b, gs, _ in chip.table(u["kind"]) or [] if b == best for g in gs})
                hint = f" {u['name']} could go on {_or(to)}." if to else ""
                add("block", u, f"{u['name']} on {at(u)} is {'/'.join(sorted(bl[u['id']]))} on the {entry}, but "
                                f"{_on(with_best)} {'is' if len(with_best) == 1 else 'are'} {best}: one bus needs one "
                                f"block.{hint}")
    # RP2040 / RP2350: the two outputs of a PWM slice share its counter
    by_slice: dict[str, list[tuple[dict, str]]] = {}
    for u in uses:
        sl = chip.slice_of(gpio(u) or "") if u["kind"] == "pwm_out" else None
        if sl:
            by_slice.setdefault(sl[0], []).append((u, sl[1]))
    for n, us in by_slice.items():
        first, ch = us[0]
        for u, c in us[1:]:
            same = (f"they put out the same signal (both channel {c})" if c == ch
                    else "they run at the same frequency")
            add("slice", u, f"{u['name']} on {u['pin']} and {first['name']} on {first['pin']} share PWM slice {n} on the "
                            f"{chip.name}: {same}.", "note")
    # how many: only where the datasheet's count is clearly a number, and only when over
    pio = any(f.get("kind") == "pio" for f in chip.features)
    more = " PIO can run more in software." if pio else ""
    pwm = [u for u in uses if u["kind"] == "pwm_out"]
    if pwm:
        have = chip.count(("pwm",))
        if have and len(pwm) > have[0]:
            what = _short(have[1][0]["name"]) if len(have[1]) == 1 else "PWM"
            extra = []
            for f in chip.features:
                m = re.search(r"(\d+) PWM outputs", f.get("count") or "") if f.get("kind") == "motor_pwm" else None
                if m and not re.search(r"\beach\b", f.get("count") or ""):
                    extra.append(f" {_short(f['name'])} has {m[1]} more.")
            add("count", pwm[have[0]], f"{len(pwm)} PWM outputs, but the {chip.name} has {have[0]} {what} channels."
                                       + "".join(extra))
    pulse = [u for u in uses if u["kind"] == "pulse_in"]
    if pulse:
        have = chip.count(("pulse_counter", "capture"), skip=r"QDEC|quadrature")
        if have and len(pulse) > have[0]:
            add("count", pulse[have[0]], f"{len(pulse)} pulse inputs, but the {chip.name} has {have[0]} "
                                         f"({', '.join(f['name'] for f in have[1])}).")
    for grp, word in (("i2c", "I2C"), ("spi", "SPI"), ("uart", "UART")):
        nums = sorted({bus_no(u) for u in uses if BUS_OF_KIND.get(u["kind"]) == grp})
        have = chip.count((grp,))
        if have and len(nums) > have[0]:
            u = next(x for x in uses if BUS_OF_KIND.get(x["kind"]) == grp and bus_no(x) == nums[have[0]])
            add("count", u, f"{len(nums)} {word} buses, but the {chip.name} has {have[0]} "
                            f"({', '.join(f['name'] for f in have[1])}).{more}")
    for kind, word in (("i2s_clk", "I2S"), ("can_tx", "CAN")):
        us = [u for u in uses if u["kind"] == kind]
        have = chip.count((word.lower(),)) if us else None
        if have and len(us) > have[0]:
            add("count", us[have[0]], f"{len(us)} {word} buses ({_on(us)}), but the {chip.name} has {have[0]} "
                                      f"({', '.join(f['name'] for f in have[1])}).{more}")
    return out


def cant_map(board: dict) -> dict[str, list[str]]:
    """Per kind of use, the board's pins that can't do it, for the pin picker (greyed, still pickable: the checks say
    why): no GPIO behind it, input only for a kind that drives the pin, no ADC for an analog input, and what the chip's
    feature data says (pick-a-few chips, nRF54 clock pins)."""
    chip = Chip(board)
    out: dict[str, list[str]] = {}
    for k in KINDS:
        bad = []
        for p in board["pins"]:
            g, can = p.get("gpio"), set(p.get("can") or [])
            if not g:
                if k != "other":
                    bad.append(p["pin"])
            elif (k in DRIVES and "input_only" in can) or (k == "analog" and "adc" not in can) \
                    or (k in FEATURE_OF and chip.cant(k, g)):
                bad.append(p["pin"])
        if bad:
            out[k] = bad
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
        b["cant"] = cant_map(b)  # the pin picker greys these
        boards.append(b)
    checks = (map_checks(uses, sensors) if uses else []) + point_checks(uses, points, known_pins(boards))
    return {"revision": {"id": revision["id"], "name": revision["name"]}, "before": before["name"] if before else None,
            "uses": [{**u, **status.get(u["id"], {})} for u in uses], "gone": gone,
            "points": [{**p, **carried(p, uses)} for p in points],
            "sensors": [{"id": s["id"], "label": s.get("name") or s.get("chip") or s.get("role") or s["id"],
                         "bus": s.get("bus", "none"), **({"bus_no": s.get("bus_no") or 1} if s.get("bus") == "i2c" else {})}
                        for s in sensors],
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
        mine = sorted((u for u in uses if u["kind"] == kind), key=lambda x: bus_no(x) or 1) if kind else []  # bus 1 first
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
