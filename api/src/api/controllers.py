"""The controller library: MCUs (bare chips), the modules built on them, and the dev boards built on a module or a
bare chip, shared by every project.

- An MCU lists its GPIOs and what each can do (ADC, PWM, wakes from deep sleep, strapping, USB, JTAG, ...), its
  supply range, what its GPIOs take and read as high (`io`, volts.py), and its flash family: which of the tracker's flash backends can program it (esp32, rp2, or none yet).
  Its features are its peripherals with how many and where they go (any GPIO, no pins, per GPIO, or per signal the
  GPIOs it can be on); on a chip where a peripheral goes on one of a few pins each GPIO also lists its options.
- A module (ESP32-C6-WROOM-1, ...) names its MCU, its pads and which GPIO each is, and its supply range.
- A dev board (XIAO ESP32-C6, ESP32-C6-DevKitC-1, ...) names its module or MCU, and has its pins (pin → GPIO, with the
  label and default bus printed next to it), power inputs with their range (battery pads, 5V pin, 3V3 pin), the
  rails its own regulator puts out for your parts (`rails`: the 3V3 pin's 3.3 V, which inputs feed it), USB
  ports (the chip's own USB or a bridge, whether it needs VBUS), the default flash power and its onboard parts (LEDs,
  buttons, RF switch, sensors with their chip from the chip library, ...).

What a pin can do comes from its MCU's GPIO; the board only says which GPIO it is. Every GPIO named on a board or
module must exist on its MCU.

All three kinds live in one table (`controller_types`, migration 014) with a `kind` and `based_on` (the entry it is
built on), so later a project's controller can point at any of them.

Built-ins ship with the tracker, taken from the makers' pinout pages and datasheets (controller_data.py) and counted
as checked. Like the chip library: agents (MCP) may add or change entries only when Settings → Agents allows library
edits, and what they save is "by agent, not checked" until a person checks it; a changed built-in stops getting the
shipped updates until someone puts it back ("restore"). Built-ins can't be deleted; checking, restoring and deleting
are for people only.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field, TypeAdapter, field_validator, model_validator

from .controller_data import BUILT_IN
from .footprints import SIDES, USB_SIDES, resolve
from .volts import IoVoltage, Rail

KINDS = ("mcu", "module", "board")
# what a GPIO can do, for the pinout tables and later the pin-map checks
CAN = ("adc", "dac", "touch", "pwm", "wake", "strap", "usb", "jtag", "swd", "flash", "input_only", "nfc", "xtal",
       "reset")
# the default bus functions a board prints next to a pin
DEFAULTS = ("i2c_sda", "i2c_scl", "uart_tx", "uart_rx", "spi_sck", "spi_miso", "spi_mosi", "spi_cs", "usb_dp",
            "usb_dm")
FLASH_FAMILIES = ("esp32", "rp2")
BUSES = ("i2c", "spi", "qspi", "pdm", "i2s", "dvp", "uart", "analog", "gpio")
NAME = r"^[A-Za-z0-9][A-Za-z0-9 ._+()/-]*$"
GPIO = r"^[A-Za-z][A-Za-z0-9_.]{0,15}$"
URL = r"^(https?://\S+)?$"
MV = Annotated[int, Field(ge=500, le=30000)]


class Voltage(BaseModel):
    min_mv: MV
    max_mv: MV

    @model_validator(mode="after")
    def _order(self):
        if self.min_mv > self.max_mv:
            raise ValueError("the lowest voltage is above the highest")
        return self


class Gpio(BaseModel):
    name: str = Field(pattern=GPIO)
    can: list[Literal[CAN]] = Field(default_factory=list, max_length=len(CAN))  # type: ignore[valid-type]
    adc: str = Field("", max_length=16)  # its ADC channel, e.g. ADC1_CH0 or AIN7
    # on a chip where a peripheral goes on one of a few pins (RP2040 function select, STM32 alternate functions,
    # SAMD21 SERCOM pads): what this GPIO can be, as the datasheet's function table writes it ("I2C1 SDA", "PWM3 A")
    options: list[Annotated[str, Field(min_length=1, max_length=48)]] = Field(default_factory=list, max_length=32)
    notes: str = Field("", max_length=200)

    @field_validator("can")
    @classmethod
    def _can(cls, v: list[str]) -> list[str]:
        return [c for c in CAN if c in v]


# what a feature of a chip is, for its name in the Features panel and later the pin-map checks
FEATURE_KINDS = ("pwm", "motor_pwm", "pulse_counter", "capture", "timer", "rtc", "i2c", "spi", "uart", "i2s", "pdm",
                 "can", "usb", "rmt", "pio", "adc", "dac", "touch", "comparator", "wake", "sdio", "ethernet", "other")
Signal = Annotated[str, Field(min_length=1, max_length=40)]
GpioName = Annotated[str, Field(pattern=GPIO)]


class Feature(BaseModel):
    """A peripheral of an MCU and where it can go: "any" GPIO (a GPIO matrix, nRF PSEL), "none" (a timer without
    pins), "per-gpio" (the GPIOs' own flags say which: ADC, touch, wake, DAC), or per signal the GPIOs it can be on
    (fixed to one pin, or a few to pick from)."""
    kind: Literal[FEATURE_KINDS]  # type: ignore[valid-type]
    name: str = Field(min_length=1, max_length=60)
    count: str = Field("", max_length=160)  # how many, as the datasheet says it ("6 channels", "2 × 54-bit")
    pins: Literal["any", "none", "per-gpio"] | Annotated[
        dict[Signal, Annotated[list[GpioName], Field(min_length=1, max_length=64)]], Field(min_length=1, max_length=80)]
    sleep: bool = False  # the datasheet says it works in deep sleep / System OFF / Standby
    notes: str = Field("", max_length=400)
    source: str = Field("", max_length=120)  # where in the datasheet: version, section, table


class Pin(BaseModel):
    pin: str = Field(min_length=1, max_length=24)  # as printed on the board or in the datasheet (D0, J1-3, 23)
    gpio: str | None = Field(None, pattern=GPIO)  # None: power, ground, reset, ...
    label: str = Field("", max_length=60)  # what's printed next to it (A0 SDA, TX, ...)
    default: list[Literal[DEFAULTS]] = Field(default_factory=list, max_length=4)  # type: ignore[valid-type]
    notes: str = Field("", max_length=200)


class PowerInput(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    pin: str = Field("", max_length=40)
    min_mv: MV | None = None
    max_mv: MV | None = None
    charger: bool = False  # a charger on the board charges a battery here
    notes: str = Field("", max_length=300)

    @model_validator(mode="after")
    def _order(self):
        if self.min_mv is not None and self.max_mv is not None and self.min_mv > self.max_mv:
            raise ValueError(f"{self.name}: the lowest voltage is above the highest")
        return self


class Usb(BaseModel):
    connector: str = Field(min_length=1, max_length=24)  # USB-C, Micro-USB
    kind: Literal["native", "bridge", ""] = ""  # the chip's own USB, a USB-to-UART bridge, or not known
    bridge: str = Field("", max_length=40)  # the bridge chip, e.g. CP2102N
    needs_vbus: bool | None = None  # needs 5 V on the cable to work (None: not known)
    notes: str = Field("", max_length=300)


class Flash(BaseModel):
    # the board's own upload path, when it differs from its MCU's (e.g. a bootloader on the board): esp32 / rp2, or
    # none = this board can't be flashed by the tracker. Left out: the MCU's flash family.
    family: Literal["esp32", "rp2", "none"] | None = None
    default_power: Literal["ppk2", "usb"] | None = None  # how the board is powered while it's flashed


def flash_family(c: dict, by_name: dict[str, dict]) -> tuple[str | None, str | None]:
    """The flash family that applies to an entry (None: no flash yet) and where it's set: "board" or "mcu"."""
    own = (c.get("flash") or {}).get("family") if c["kind"] == "board" else None
    if own:
        return (None if own == "none" else own), "board"
    chip = mcu_of(c, by_name)
    return (chip.get("flash_family") if chip else None), ("mcu" if chip else None)


class Onboard(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    gpio: list[str] = Field(default_factory=list, max_length=16)
    chip: str = Field("", max_length=40)  # its type in the chip library (Library → Chips and sensors)
    bus: Literal[BUSES] | Literal[""] = ""  # type: ignore[valid-type]
    address: int | None = Field(None, ge=0x03, le=0x77)  # 7-bit I2C address
    notes: str = Field("", max_length=300)

    @field_validator("gpio")
    @classmethod
    def _gpio(cls, v: list[str]) -> list[str]:
        bad = [g for g in v if not re.match(GPIO, g)]
        if bad:
            raise ValueError(f"not a GPIO name: {', '.join(bad)}")
        return v


class Base(BaseModel):
    name: str = Field(min_length=1, max_length=48, pattern=NAME)
    vendor: str = Field("", max_length=60)
    url: str = Field("", max_length=300, pattern=URL)  # the maker's product or pinout page
    datasheet: str = Field("", max_length=200)  # which document (and version) it comes from
    datasheet_url: str = Field("", max_length=300, pattern=URL)
    notes: str = Field("", max_length=2000)


class McuIn(Base):
    kind: Literal["mcu"]
    family: str = Field(min_length=1, max_length=24, pattern=r"^[a-z0-9]+$")  # esp32, rp2, nrf52, ...
    flash_family: Literal[FLASH_FAMILIES] | None = None  # type: ignore[valid-type]  # None: the tracker can't flash it yet
    core: str = Field("", max_length=120)
    voltage: Voltage | None = None
    io: IoVoltage | None = None  # what its GPIOs take and read as high (volts.py)
    gpios: list[Gpio] = Field(min_length=1, max_length=200)
    features: list[Feature] = Field(default_factory=list, max_length=60)

    @field_validator("gpios")
    @classmethod
    def _unique(cls, v: list[Gpio]) -> list[Gpio]:
        names = [g.name for g in v]
        if len(names) != len(set(names)):
            raise ValueError("a GPIO is listed twice")
        return v

    @model_validator(mode="after")
    def _feature_pins(self):
        """Every GPIO a feature names must be one of this MCU's."""
        have = {g.name for g in self.gpios}
        missing = [f"{f.name} {s} ({g})" for f in self.features if isinstance(f.pins, dict)
                   for s, gs in f.pins.items() for g in gs if g not in have]
        if missing:
            more = f" and {len(missing) - 6} more" if len(missing) > 6 else ""
            raise ValueError(f"not a GPIO of {self.name}: {', '.join(missing[:6])}{more}")
        return self


class ModuleIn(Base):
    kind: Literal["module"]
    based_on: str = Field(min_length=1, max_length=48)  # its MCU
    voltage: Voltage | None = None
    memory: str = Field("", max_length=120)  # flash / PSRAM
    pins: list[Pin] = Field(default_factory=list, max_length=200)

    @field_validator("pins")
    @classmethod
    def _unique(cls, v: list[Pin]) -> list[Pin]:
        names = [p.pin for p in v]
        if len(names) != len(set(names)):
            raise ValueError("a pad is listed twice")
        return v


LayoutName = Annotated[str, Field(min_length=1, max_length=24)]


class Layout(BaseModel):
    """Where the pins sit, for the drawing, as seen from the top: left / right top to bottom, top / bottom left to
    right, back for pads underneath (footprints.py has the built-in ones). A name that isn't a pin of the board (GND)
    is drawn without a GPIO."""
    left: list[LayoutName] = Field(default_factory=list, max_length=60)
    right: list[LayoutName] = Field(default_factory=list, max_length=60)
    top: list[LayoutName] = Field(default_factory=list, max_length=60)
    bottom: list[LayoutName] = Field(default_factory=list, max_length=60)
    back: list[LayoutName] = Field(default_factory=list, max_length=60)
    usb: Literal[USB_SIDES] | Literal[""] = ""  # type: ignore[valid-type]  # the edge with the USB connector


class BoardIn(Base):
    kind: Literal["board"]
    based_on: str = Field(min_length=1, max_length=48)  # its module, or the MCU for a bare chip
    footprint: str = Field("", max_length=40)  # XIAO, XIAO Plus, Pico, an Espressif kit's own name, ...
    layout: Layout | None = None  # its own drawing; left out: the footprint's (footprints.py)
    pins: list[Pin] = Field(min_length=1, max_length=200)
    power_inputs: list[PowerInput] = Field(default_factory=list, max_length=12)
    rails: list[Rail] = Field(default_factory=list, max_length=8)  # what its own regulator puts out (its 3V3 pin)
    usb: list[Usb] = Field(default_factory=list, max_length=4)
    flash: Flash = Field(default_factory=Flash)
    onboard: list[Onboard] = Field(default_factory=list, max_length=40)

    @field_validator("pins")
    @classmethod
    def _unique(cls, v: list[Pin]) -> list[Pin]:
        names = [p.pin for p in v]
        if len(names) != len(set(names)):
            raise ValueError(f"a pin is listed twice: {', '.join(sorted({n for n in names if names.count(n) > 1}))}")
        return v

    @model_validator(mode="after")
    def _rails(self):
        names = [r.name for r in self.rails]
        if len(names) != len(set(names)):
            raise ValueError("a rail is listed twice")
        inputs = {p.name for p in self.power_inputs}
        bad = sorted({f for r in self.rails for f in r.fed_by if f not in inputs})
        if bad:
            raise ValueError(f"a rail is fed by a power input the board doesn't have: {', '.join(bad)}")
        return self

    @model_validator(mode="after")
    def _placed_once(self):
        """A pin of the board sits in one place; other names (GND, NC) may repeat."""
        if self.layout:
            pins = {p.pin for p in self.pins}
            placed = [n for s in SIDES for n in getattr(self.layout, s) if n in pins]
            twice = sorted({n for n in placed if placed.count(n) > 1})
            if twice:
                raise ValueError(f"the layout places a pin twice: {', '.join(twice)}")
        return self


ControllerIn = Annotated[McuIn | ModuleIn | BoardIn, Field(discriminator="kind")]


_ADAPTER = TypeAdapter(ControllerIn)


def parse(c: dict) -> McuIn | ModuleIn | BoardIn:
    return _ADAPTER.validate_python(c)


def entry(c: dict | McuIn | ModuleIn | BoardIn) -> dict:
    """The stored body: what's filled in (defaults left out, easier to read and diff)."""
    m = c if isinstance(c, BaseModel) else parse(c)
    out = m.model_dump(exclude_defaults=True) | {"kind": m.kind}
    if out.get("layout") == {}:  # an empty layout says nothing: the footprint's applies
        del out["layout"]
    return out


def problems(c: dict, by_name: dict[str, dict]) -> list[str]:
    """What's wrong between this entry and the rest of the library (by_name: lower-case name → body): what it's built
    on must exist and be the right kind, and every GPIO it names must exist on its MCU."""
    out: list[str] = []
    if c["kind"] == "mcu":
        return out
    parent = by_name.get(c["based_on"].lower())
    want = ("mcu",) if c["kind"] == "module" else ("module", "mcu")
    if parent is None:
        return [f"{c['based_on']} isn't in the library"]
    if parent["kind"] not in want:
        return [f"{c['name']} can't be built on {parent['name']}, a {parent['kind']}: it needs {' or '.join(want)}"]
    chip = parent if parent["kind"] == "mcu" else by_name.get(parent["based_on"].lower())
    if chip is None:
        return [f"{parent['name']}'s MCU {parent['based_on']} isn't in the library"]
    have = {g["name"] for g in chip["gpios"]}
    missing = [f"{p['pin']} ({p['gpio']})" for p in c.get("pins", []) if p.get("gpio") and p["gpio"] not in have]
    missing += [f"{o['name']} ({g})" for o in c.get("onboard", []) for g in o.get("gpio", []) if g not in have]
    if missing:
        out.append(f"not a GPIO of {chip['name']}: {', '.join(missing)}")
    return out


def mcu_of(c: dict, by_name: dict[str, dict]) -> dict | None:
    while c and c["kind"] != "mcu":
        c = by_name.get(c["based_on"].lower())
    return c


SHIPPED = {c["name"].lower(): entry(c) for c in BUILT_IN}


# the api ------------------------------------------------------------------------------------------------------------
COLS = "id, kind, name, based_on, body, source, agent, checked, created_at, updated_at"


def setup(app, q_one, q_all, mcp_settings, Jsonb) -> None:
    """GET/POST /api/controllers, GET/PUT/DELETE /api/controllers/{id}, POST /api/controllers/{id}/check and /restore."""

    def is_agent(request: Request) -> str | None:
        if request.headers.get("x-pst-client") != "mcp":
            return None
        return request.headers.get("x-pst-agent") or "agent"

    async def may_write(request: Request) -> str | None:
        agent = is_agent(request)
        if agent and not (await mcp_settings()).get("library"):
            raise HTTPException(403, "agents may not edit the library: switch it on in Settings → Agents")
        return agent

    async def everything() -> list[dict]:
        return await q_all(f"SELECT {COLS} FROM controller_types ORDER BY lower(name)")

    def names(rows: list[dict]) -> dict[str, dict]:
        return {r["name"].lower(): r["body"] for r in rows}

    def summary(r: dict, rows: list[dict]) -> dict:
        """A list entry: what it is and where it sits, without its pin tables."""
        by_name = names(rows)
        b = r["body"]
        chip = mcu_of(b, by_name)
        built = [x["name"] for x in rows if x["based_on"] == r["id"]]
        family, family_from = flash_family(b, by_name)
        return {"id": r["id"], "kind": r["kind"], "name": r["name"], "vendor": b.get("vendor", ""),
                "based_on": b.get("based_on"), "mcu": chip["name"] if chip else None,
                "family": chip.get("family") if chip else None,
                "flash_family": family, "flash_from": family_from, "mcu_flash_family": chip.get("flash_family") if chip else None,
                "footprint": b.get("footprint", ""),
                "power_inputs": [{k: p.get(k) for k in ("name", "min_mv", "max_mv", "charger")} for p in b.get("power_inputs", [])],
                "rails": b.get("rails", []),
                "source": r["source"], "agent": r["agent"], "checked": r["checked"],
                "built_in": r["name"].lower() in SHIPPED, "used_by": built, "updated_at": r["updated_at"]}

    def full(r: dict, rows: list[dict]) -> dict:
        """One entry with its body, for a module or board its MCU's GPIOs and features (what each pin can do), and for a board
        where its pins sit (footprints.resolve; None without a layout)."""
        by_name = names(rows)
        chip = mcu_of(r["body"], by_name)
        module = by_name.get((r["body"].get("based_on") or "").lower()) if r["kind"] == "board" else None
        return {**summary(r, rows), "body": r["body"], "created_at": r["created_at"],
                "gpios": chip["gpios"] if chip and r["kind"] != "mcu" else None,
                "features": chip.get("features", []) if chip and r["kind"] != "mcu" else None,
                "io": chip.get("io") if chip and r["kind"] != "mcu" else None,
                "module": module if module and module["kind"] == "module" else None,
                "layout": resolve(r["body"]), "problems": problems(r["body"], by_name)}

    async def checked_body(body: McuIn | ModuleIn | BoardIn, rows: list[dict], cid: int | None) -> tuple[dict, int | None]:
        """The body to store and the id it's built on; 422 with what's wrong."""
        c = entry(body)
        by_name = {**names([x for x in rows if x["id"] != cid]), c["name"].lower(): c}
        bad = problems(c, by_name)
        if bad:
            raise HTTPException(422, "; ".join(bad))
        parent = None
        if c["kind"] != "mcu":
            parent = next(x["id"] for x in rows if x["name"].lower() == c["based_on"].lower())
            c["based_on"] = next(x["name"] for x in rows if x["id"] == parent)
        return c, parent

    @app.get("/api/controllers")
    async def list_controllers(kind: Literal["mcu", "module", "board"] | None = None):
        rows = await everything()
        return [summary(r, rows) for r in rows if kind is None or r["kind"] == kind]

    @app.get("/api/controllers/{cid:int}")
    async def get_controller(cid: int):
        rows = await everything()
        r = next((x for x in rows if x["id"] == cid), None)
        if r is None:
            raise HTTPException(404, "no such controller")
        return full(r, rows)

    @app.post("/api/controllers")
    async def create_controller(body: ControllerIn, request: Request):
        agent = await may_write(request)
        rows = await everything()
        if any(x["name"].lower() == body.name.lower() for x in rows):
            raise HTTPException(409, f"{body.name} is in the library already: update it instead")
        c, parent = await checked_body(body, rows, None)
        r = await q_one(f"INSERT INTO controller_types (kind, name, based_on, body, source, agent, checked) "
                        f"VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING {COLS}",
                        (c["kind"], c["name"], parent, Jsonb(c), "agent" if agent else "you", agent, not agent))
        return full(r, [*rows, r])

    @app.put("/api/controllers/{cid:int}")
    async def update_controller(cid: int, body: ControllerIn, request: Request):
        """A person's edit counts as checked; an agent's makes it "not checked" again. The kind stays; a new name is
        followed by the entries built on it."""
        agent = await may_write(request)
        rows = await everything()
        old = next((x for x in rows if x["id"] == cid), None)
        if old is None:
            raise HTTPException(404, "no such controller")
        if body.kind != old["kind"]:
            raise HTTPException(422, f"{old['name']} is a {old['kind']}; its kind can't change")
        if any(x["name"].lower() == body.name.lower() and x["id"] != cid for x in rows):
            raise HTTPException(409, f"another entry is called {body.name}")
        if body.kind == "mcu":  # GPIOs that modules and boards on it still use
            have, by_name, used = {g.name for g in body.gpios}, names(rows), []
            for x in rows:
                chip = mcu_of(x["body"], by_name) if x["kind"] != "mcu" else None
                if chip and chip["name"].lower() == old["name"].lower():
                    lost = ({p["gpio"] for p in x["body"].get("pins", []) if p.get("gpio")}
                            | {g for o in x["body"].get("onboard", []) for g in o.get("gpio", [])}) - have
                    if lost:
                        used.append(f"{x['name']} ({', '.join(sorted(lost))})")
            if used:
                raise HTTPException(422, f"GPIOs still used by {'; '.join(used)}")
        c, parent = await checked_body(body, rows, cid)
        old_name = old["name"]
        r = await q_one(f"UPDATE controller_types SET name = %s, based_on = %s, body = %s, source = %s, agent = %s, "
                        f"checked = %s, updated_at = now() WHERE id = %s RETURNING {COLS}",
                        (c["name"], parent, Jsonb(c), "agent" if agent else "you", agent, not agent, cid))
        if old_name != c["name"]:
            for x in rows:
                if x["based_on"] == cid:
                    await q_one("UPDATE controller_types SET body = %s WHERE id = %s RETURNING id",
                                (Jsonb({**x["body"], "based_on": c["name"]}), x["id"]))
        rows = await everything()
        return full(next((x for x in rows if x["id"] == cid), r), rows)

    @app.post("/api/controllers/{cid:int}/check")
    async def check_controller(cid: int, request: Request, checked: bool = True):
        """A person compared the entry with the maker's pages (or takes that back). Not for agents."""
        if is_agent(request):
            raise HTTPException(403, "only a person can mark a library entry as checked")
        r = await q_one(f"UPDATE controller_types SET checked = %s WHERE id = %s AND source <> 'built-in' RETURNING {COLS}",
                        (checked, cid))
        if r is None:
            if await q_one("SELECT id FROM controller_types WHERE id = %s", (cid,)):
                raise HTTPException(409, "built-in entries are checked against the maker's pages by the project")
            raise HTTPException(404, "no such controller")
        return full(r, await everything())

    @app.post("/api/controllers/{cid:int}/restore")
    async def restore_controller(cid: int, request: Request):
        """Put a changed built-in back to what this version ships (it gets later updates again). Not for agents."""
        if is_agent(request):
            raise HTTPException(403, "only a person can put a library entry back to its built-in version")
        rows = await everything()
        old = next((x for x in rows if x["id"] == cid), None)
        if old is None:
            raise HTTPException(404, "no such controller")
        shipped = SHIPPED.get(old["name"].lower())
        if shipped is None:
            raise HTTPException(409, f"{old['name']} isn't a built-in")
        parent = None
        if shipped["kind"] != "mcu":
            parent = next((x["id"] for x in rows if x["name"].lower() == shipped["based_on"].lower()), None)
            if parent is None:
                raise HTTPException(409, f"put {shipped['based_on']} back first: {old['name']} is built on it")
        r = await q_one(f"UPDATE controller_types SET name = %s, based_on = %s, body = %s, source = 'built-in', "
                        f"agent = NULL, checked = true, updated_at = now() WHERE id = %s RETURNING {COLS}",
                        (shipped["name"], parent, Jsonb(shipped), cid))
        return full(r, await everything())

    @app.delete("/api/controllers/{cid:int}")
    async def delete_controller(cid: int, request: Request):
        """Your own entries only, and only when nothing is built on them. Not for agents."""
        if is_agent(request):
            raise HTTPException(403, "agents can't delete library entries")
        rows = await everything()
        old = next((x for x in rows if x["id"] == cid), None)
        if old is None:
            raise HTTPException(404, "no such controller")
        if old["name"].lower() in SHIPPED:
            raise HTTPException(409, f"{old['name']} is built in: it can be put back, not deleted")
        built = [x["name"] for x in rows if x["based_on"] == cid]
        if built:
            raise HTTPException(409, f"{', '.join(built)} {'is' if len(built) == 1 else 'are'} built on {old['name']}")
        boards = [r["name"] for r in await q_all(
            "SELECT p.name || ' · ' || r.name || ' · ' || c.name AS name FROM controllers c JOIN revisions r ON r.id = c.revision_id "
            "JOIN projects p ON p.id = r.project_id WHERE c.type_id = %s ORDER BY 1", (cid,))]
        if boards:
            raise HTTPException(409, f"used by {', '.join(boards[:5])}{' and more' if len(boards) > 5 else ''}")
        await q_one("DELETE FROM controller_types WHERE id = %s RETURNING id", (cid,))
        return {"deleted": cid}


async def seed(q_one, Jsonb) -> int:
    """Put the built-in entries in the library, MCUs before what's built on them: the ones that aren't there yet (by
    name) are added, and built-ins nobody changed get this version's entry (built-ins count as checked). Returns how
    many were added or updated."""
    n = 0
    ids: dict[str, int] = {}
    for c in BUILT_IN:
        body = SHIPPED[c["name"].lower()]
        parent = ids.get(body["based_on"].lower()) if body["kind"] != "mcu" else None
        if parent is None and body["kind"] != "mcu":
            p = await q_one("SELECT id FROM controller_types WHERE lower(name) = lower(%s)", (body["based_on"],))
            parent = p["id"] if p else None
        r = await q_one("SELECT id, body, based_on, source, checked FROM controller_types WHERE lower(name) = lower(%s)",
                        (body["name"],))
        if r is None:
            r = await q_one("INSERT INTO controller_types (kind, name, based_on, body, source, checked) "
                            "VALUES (%s, %s, %s, %s, 'built-in', true) RETURNING id",
                            (body["kind"], body["name"], parent, Jsonb(body)))
            n += 1
        elif r["source"] == "built-in" and (r["body"] != body or not r["checked"] or r["based_on"] != parent):
            await q_one("UPDATE controller_types SET body = %s, based_on = %s, checked = true, updated_at = now() "
                        "WHERE id = %s RETURNING id", (Jsonb(body), parent, r["id"]))
            n += 1
        ids[body["name"].lower()] = r["id"]
    return n
