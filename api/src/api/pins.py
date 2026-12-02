"""A revision's pin map (migration 025, #54): what the pins of its controllers do in this hardware design.

- One map per revision, by pin name: D4 is D4 on every XIAO, so every controller of the revision shares it. The GPIO
  behind a pin and what it can do come per controller from the controller library (controllers.py), so one map can be
  fine on the XIAO C6 and wrong on the C3.
- `uses` (level 1): {id "u1", pin "D4", name "SDA", kind, for [sensor ids], wake? (interrupts), notes, source, agent,
  checked, fine?}. A person's entry is checked; an agent's is "by agent, not checked" until a person ticks it (or edits
  it). Agents write only behind Settings → Agents → library edits, the same switch as the sensors.
- `points` (level 2: connectors, test points) are stored but not filled in yet: the next branch (pin-points) does.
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
          "no_spi")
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
    """An outside point of the design (connector pin, test point): filled in by the pin-points branch."""
    id: str | None = Field(None, pattern=r"^x[0-9]{1,4}$")
    at: str = Field(min_length=1, max_length=24)  # J1-3, TP1
    group: str = Field("", max_length=24)  # J1
    signal: str = Field(min_length=1, max_length=40)  # a use's id, 3v3, gnd, or a name
    notes: str = Field("", max_length=300)
    checked: bool = True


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
        points = stored.get("points") or []
    else:
        points = []
        pids = [int(p.id[1:]) for p in m.points if p.id]
        if len(pids) != len(set(pids)):
            raise MapError("two points have the same id")
        old = {p["id"]: p for p in stored.get("points") or []}
        pn = max([*pids, *(int(i[1:]) for i in old)], default=0) + 1
        for p in m.points:
            d = p.model_dump(exclude={"checked"})
            if not d["id"]:
                d["id"], pn = f"x{pn}", pn + 1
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
            points.append(d)
    return {"uses": out, "points": points}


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
    status, gone = diff((before or {}).get("pins") if before else None, pmap)
    boards: list[dict] = []
    for c, t in controllers:
        b = next((x for x in boards if x["type_id"] == t["id"] and t["kind"] != "generic"), None)
        if b:
            b["controllers"].append(c["name"])
            continue
        if t["kind"] == "generic":
            boards.append({"type_id": None, "name": t["name"], "kind": "generic", "mcu": None, "footprint": "",
                           "controllers": [c["name"]], "layout": None, "pins": [], "checks": []})
            continue
        body = t["body"]
        chip = mcu_of(body)
        bp = board_pins(t["kind"], body, (chip or {}).get("gpios") or [])
        b = {"type_id": t["id"], "name": t["name"], "kind": t["kind"], "mcu": chip["name"] if chip else None,
             "footprint": body.get("footprint", ""), "controllers": [c["name"]],
             "layout": resolve(body) if t["kind"] == "board" else None, "pins": bp}
        b["checks"] = with_fine(board_checks(uses, b), uses) if uses else []
        boards.append(b)
    return {"revision": {"id": revision["id"], "name": revision["name"]}, "before": before["name"] if before else None,
            "uses": [{**u, **status.get(u["id"], {})} for u in uses], "gone": gone, "points": pmap.get("points") or [],
            "sensors": [{"id": s["id"], "label": s.get("name") or s.get("chip") or s.get("role") or s["id"],
                         "bus": s.get("bus", "none")} for s in sensors],
            "boards": boards, "checks": with_fine(map_checks(uses, sensors), uses) if uses else []}


def known_pins(boards: list[dict]) -> list[str]:
    return list(dict.fromkeys(p["pin"] for b in boards for p in b["pins"]))
