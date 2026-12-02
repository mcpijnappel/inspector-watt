"""Where a dev board's pins sit, for the pin drawing: per footprint name, the pins along each edge in order.

A layout is five lists of pin names, as seen from the top of the board: `left` and `right` from top to bottom, `top`
and `bottom` from left to right, and `back` for pads underneath. `usb` says which edge the USB connector is on, so the
drawing can be held next to the board the right way up.

- The layout is found by the footprint's NAME (`XIAO`, `XIAO Plus`, `Pico`, or an Espressif DevKit's own name), so a
  built-in the user changed (seed() no longer updates it) and a copy of one ("Copy as new") still get the drawing.
  Before 2026-12-02 every Espressif kit had the footprint "DevKit"; an entry still named like a kit finds its layout by
  its own name.
- A library entry's own `body.layout` wins (for boards that differ, e.g. the XIAO nRF54LM20A, whose pins have other
  names).
- A name that isn't one of the entry's pins (GND, NC) is drawn without a GPIO. The entry's pins that aren't in the
  layout (pads on the back, a Plus board's extra pads) are listed under the drawing as `other`, without a position:
  where they sit differs per board.

Positions are facts read from the makers' pages and drawings (the pages were read on 2026-12-02). Nothing is copied
from them: no picture and no KiCad file (Seeed's are CC-BY-SA; this repository is MIT).
"""

from __future__ import annotations

SIDES = ("left", "right", "top", "bottom", "back")
USB_SIDES = ("top", "bottom", "left", "right")

Row = tuple[str, str]  # (the pin's name in the library entry, what the maker prints there when it isn't an entry pin)


def plain(text: str) -> list[Row]:
    """Pins named the same on every board of the footprint (D0, GP0); GND is no entry pin and is drawn as is."""
    return [(n, n) for n in text.split()]


def header(prefix: str, printed: str, start: int = 1, down: bool = False) -> list[Row]:
    """One pin header from its numbered list, as in the maker's header table: row n is the entry's pin
    "<prefix>-<n>" (or just "<n>" without a prefix); the printed name is used when the entry hasn't got that pin (G,
    GND, NC). `down`: the numbers run the other way along the edge (highest at the top)."""
    names = printed.split()
    rows = [(f"{prefix}-{start + i}" if prefix else str(start + i), _printed(n)) for i, n in enumerate(names)]
    return rows[::-1] if down else rows


def _printed(n: str) -> str:
    if n == "G":
        return "GND"
    if n.startswith("NC"):  # "NC/14": not connected on this board (GPIO14 only without PSRAM)
        return "NC"
    return n


# Seeed Studio XIAO ---------------------------------------------------------------------------------------------------
# The 14 castellated pins of every XIAO, USB-C at the top: left D0-D6 top to bottom; right 5V (VBUS), GND, 3V3, D10,
# D9, D8, D7 top to bottom. Source: Seeed's KiCad footprint XIAO-ESP32-C6-SMD (OPL_Kicad_Library, "Seeed Studio XIAO
# Series Library"): pads 1-7 in one column, pad 1 at the USB end, pads 8-14 in the other column with pad 14 at the USB
# end; the symbol names them D0..D6, D7..D10, 3V3_OUT, GND, VBUS. The same order is on Seeed's wiki front pinouts
# (XIAO ESP32C6, ESP32S3 Plus, nRF54LM20A, STM32C5).
XIAO = {"left": plain("D0 D1 D2 D3 D4 D5 D6"), "right": plain("5V GND 3V3 D10 D9 D8 D7"), "usb": "top",
        "source": "Seeed Studio's KiCad XIAO footprint (pads 1-14) and wiki pinouts"}
# The Plus boards have the same 14 pins (pads 1-14 of Seeed's XIAO-ESP32-S3-Plus-SMD and XIAO-nRF52840-Plus-SMD
# footprints, in the same place). Their extra pins are pads on the back, and those sit differently per board (the S3
# Plus and nRF52840 Plus order D17-D19 the other way round; the SAMD21 and RP2040 Plus have 16 pads, D12-D27,
# elsewhere), so they are not in the footprint: the drawing lists them under "other pads".
XIAO_PLUS = {**XIAO, "source": "Seeed Studio's KiCad XIAO Plus footprints (pads 1-14) and wiki pinouts"}

# Raspberry Pi Pico ---------------------------------------------------------------------------------------------------
# Micro-USB at the top: header pins 1-20 down the left, 40 at the top right down to 21. Source: the pinout figure of
# the Raspberry Pi Pico 2 datasheet (figure 2) and the Pico 2 W datasheet; pin numbers and names as in the library's
# entries (Pico documentation). The 3-pin SWD header (SWCLK, GND, SWDIO) is left out: it is on the lower edge of the
# Pico and Pico 2 but in the middle of the W boards, which share this footprint.
PICO = {"left": plain("GP0 GP1 GND GP2 GP3 GP4 GP5 GND GP6 GP7 GP8 GP9 GND GP10 GP11 GP12 GP13 GND GP14 GP15"),
        "right": plain("VBUS VSYS GND 3V3_EN 3V3 ADC_VREF GP28 AGND GP27 GP26 RUN GP22 GND GP21 GP20 GP19 GP18 GND "
                       "GP17 GP16"),
        "usb": "top", "source": "Raspberry Pi Pico 2 datasheet, figure 2 (pinout)"}

# Espressif DevKits ---------------------------------------------------------------------------------------------------
# Each kit's "Header Block" tables (every row, also G and NC) from its esp-dev-kits user guide, the same guides the
# library's entries come from. Which header is on which side is only in each guide's "Pin Layout" picture: with the
# module's antenna at the top and the USB port(s) at the bottom, pin 1 of both headers is at the top, J1 (J2 on the
# ESP32-DevKitC) on the left and J3 on the right; on the two ESP32-PICO kits J3 is on the left and J2 on the right.
_ESP = "Espressif {} user guide: header tables and pin layout"


def _kit(name: str, left: list[Row], right: list[Row]) -> tuple[str, dict]:
    return name, {"left": left, "right": right, "usb": "bottom", "source": _ESP.format(name)}


_S_J1 = "3V3 3V3 RST 4 5 6 7 15 16 17 18 8 3 46 9 10 11 12 13 14 5V G"
_PICO_KIT_J3 = "GND SENSOR_VP SENSOR_VN IO25 IO26 IO32 IO33 IO27 IO14 IO12 IO13 IO15 IO2 IO4 IO0 3V3 GND 5V"
_C3_J1 = "G 3V3 3V3 RST G 4 5 6 7 G 8 9 5V 5V G"

DEVKITS = dict([
    _kit("ESP32-DevKitC",
         header("J2", "3V3 EN VP VN IO34 IO35 IO32 IO33 IO25 IO26 IO27 IO14 IO12 GND IO13 D2 D3 CMD 5V"),
         header("J3", "GND IO23 IO22 TX RX IO21 GND IO19 IO18 IO5 IO17 IO16 IO4 IO0 IO2 IO15 D1 D0 CLK")),
    # one header numbered 1-34: 1-17 down the left, 34 at the top right down to 18 (pin layout picture)
    _kit("ESP32-DevKitM-1",
         header("", "GND 3V3 I36 I37 I38 I39 RST I34 I35 IO32 IO33 IO25 IO26 IO27 IO14 5V GND"),
         header("", "IO12 IO13 IO15 IO2 IO0 IO4 IO9 IO10 IO5 IO18 IO23 IO19 IO22 IO21 RXD0 TXD0 GND", 18, down=True)),
    _kit("ESP32-PICO-KIT-1", header("J3", _PICO_KIT_J3),
         header("J2", "IO20 IO21 IO22 IO19 IO8 IO7 IO5 IO10 IO9 RXD0 TXD0 IO35 IO34 IO38 IO37 EN GND 3V3")),
    _kit("ESP32-PICO-DevKitM-2", header("J3", _PICO_KIT_J3),
         header("J2", "IO20 IO21 IO22 IO19 IO8 IO7 IO5 NC NC RXD0 TXD0 IO35 IO34 IO38 IO37 EN GND 3V3")),
    _kit("ESP32-S2-DevKitC-1", header("J1", _S_J1),
         header("J3", "G TX RX 1 2 42 41 40 39 38 37 36 35 0 45 34 33 21 20 19 G G")),
    _kit("ESP32-S3-DevKitC-1", header("J1", _S_J1),
         header("J3", "G TX RX 1 2 42 41 40 39 38 37 36 35 0 45 48 47 21 20 19 G G")),
    _kit("ESP8684-DevKitM-1", header("J1", "G 3V3 3V3 2 3 G RST G 0 1 10 G 5V 5V G"),
         header("J3", "G TX RX G 9 8 G 7 6 5 4 G 18 G G")),
    _kit("ESP8684-DevKitC-02", header("J1", _C3_J1), header("J3", "G 0 1 2 3 G 10 G RX TX G 18 NC G G")),
    _kit("ESP32-C3-DevKitC-02", header("J1", _C3_J1), header("J3", "G 0 1 2 3 G 10 G RX TX G 18 19 G G")),
    _kit("ESP32-C3-DevKitM-1", header("J1", "GND 3V3 3V3 IO2 IO3 GND RST GND IO0 IO1 IO10 GND 5V 5V GND"),
         header("J3", "GND TX RX GND IO9 IO8 GND IO7 IO6 IO5 IO4 GND IO18 IO19 GND")),
    _kit("ESP32-C5-DevKitC-1", header("J1", "3V3 RST 2 3 0 1 6 7 8 9 10 26 25 5V G NC"),
         header("J3", "G TX RX 24 23 NC/15 27 4 5 NC 28 G 14 13 G NC")),
    _kit("ESP32-C6-DevKitC-1", header("J1", "3V3 RST 4 5 6 7 0 1 8 10 11 2 3 5V G NC"),
         header("J3", "G TX RX 15 23 22 21 20 19 18 9 G 13 12 G NC")),
    _kit("ESP32-C6-DevKitM-1", header("J1", "3V3 RST 2 3 4 5 0/N 1/N 8 6 7 14 G 5V G"),
         header("J3", "G TX RX 23 22 21 20 19 18 15 9 G 13 12 G")),
    _kit("ESP32-C61-DevKitC-1", header("J1", "3V3 RST 4 5 6 7 0 1 8 29 NC/14 2 3 5V G NC"),
         header("J3", "G TX RX 24 23 22 28 27 26 25 9 G 13 12 G NC")),
    _kit("ESP32-H2-DevKitM-1", header("J1", "3V3 RST 0 1 2 3 13/N 14/N 4 5 NC VBAT G 5V G"),
         header("J3", "G TX RX 10 11 25 12 8 22 G 9 G 27 26 G")),
])

# by lower-case footprint name (a DevKit's footprint is its own name)
LAYOUTS: dict[str, dict] = {"xiao": XIAO, "xiao plus": XIAO_PLUS, "pico": PICO,
                            **{k.lower(): v for k, v in DEVKITS.items()}}


def resolve(body: dict) -> dict | None:
    """A dev board's drawing: {left, right, top, bottom, back: [pin names], usb, other: [the entry's pins that aren't
    placed], from: "entry" | "footprint" | "name", source}, or None (not a board, or no layout for it). Rows of a
    footprint's layout name the entry's pin when it has it, else what the maker prints there (GND, NC)."""
    if body.get("kind") != "board":
        return None
    have = [p["pin"] for p in body.get("pins") or []]
    own = body.get("layout") or {}
    if any(own.get(s) for s in SIDES):
        lay = {s: list(own.get(s) or []) for s in SIDES}
        usb, how, source = own.get("usb") or "", "entry", "this library entry"
    else:
        fp = (body.get("footprint") or "").lower()
        found = LAYOUTS.get(fp)
        how = "footprint"
        if found is None:
            found, how = LAYOUTS.get((body.get("name") or "").lower()), "name"
        if found is None:
            return None
        pins = set(have)
        lay = {s: [rid if rid in pins else printed for rid, printed in found.get(s, [])] for s in SIDES}
        usb, source = found.get("usb", ""), found["source"]
    placed = {n for s in SIDES for n in lay[s]}
    return {**lay, "usb": usb, "other": [p for p in have if p not in placed], "from": how, "source": source}
