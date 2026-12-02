"""Pin layouts per footprint name (footprints.py), a library entry's own layout, and the layout on GET /api/controllers/{id}."""

import asyncio

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from api import controllers, footprints, main
from test_controllers import BOARD, db, ids  # noqa: F401 (db is a fixture)


def boards() -> dict[str, dict]:
    return {c["name"]: c for c in controllers.SHIPPED.values() if c["kind"] == "board"}


def test_the_xiao_has_seeeds_pin_order():
    lay = footprints.resolve(controllers.SHIPPED["xiao esp32c6"])
    # left D0-D6 top to bottom, right 5V GND 3V3 D10 D9 D8 D7, USB-C at the top (Seeed's footprint pads 1-14)
    assert lay["left"] == ["D0", "D1", "D2", "D3", "D4", "D5", "D6"]
    assert lay["right"] == ["5V", "GND", "3V3", "D10", "D9", "D8", "D7"]
    assert (lay["usb"], lay["from"], lay["top"], lay["bottom"], lay["back"]) == ("top", "footprint", [], [], [])
    # the JTAG pads on the back aren't on an edge: listed, without a place
    assert lay["other"] == ["MTDO", "MTDI", "MTCK", "MTMS"]
    assert "Seeed" in lay["source"]


def test_every_built_in_board_has_a_drawing():
    for name, b in boards().items():
        lay = footprints.resolve(b)
        assert lay is not None, name
        pins = {p["pin"] for p in b["pins"]}
        placed = [n for s in footprints.SIDES for n in lay[s] if n in pins]
        assert len(placed) == len(set(placed)), name  # each pin in one place
        # what isn't a pin of the entry is ground, not connected or a second supply pin, never a lost GPIO
        assert {n for s in footprints.SIDES for n in lay[s] if n not in pins} <= {"GND", "NC", "3V3", "5V"}, name
        assert len(lay["left"]) == len(lay["right"]), name
        if b["vendor"] != "Seeed Studio":
            assert lay["other"] == [], name  # every pin of a Pico or a DevKit is on a header


def test_the_devkits_and_the_pico():
    kit = footprints.resolve(controllers.SHIPPED["esp32-c6-devkitc-1"])
    # J1 on the left, J3 on the right, pin 1 at the antenna end; USB at the bottom; 16 pins a side
    assert kit["left"][:3] == ["J1-1", "J1-2", "J1-3"] and kit["left"][-3:] == ["J1-14", "GND", "NC"]
    assert kit["right"][:2] == ["GND", "J3-2"] and len(kit["right"]) == 16 and kit["usb"] == "bottom"
    # the ESP32-DevKitM-1 is one header 1-34: 1-17 down the left, 34-18 down the right
    m1 = footprints.resolve(controllers.SHIPPED["esp32-devkitm-1"])
    assert m1["left"][:3] == ["GND", "2", "3"] and m1["right"][:3] == ["GND", "33", "32"] and m1["right"][-1] == "18"
    # on the PICO kits J3 is the left header
    assert footprints.resolve(controllers.SHIPPED["esp32-pico-kit-1"])["left"][1] == "J3-2"
    assert footprints.resolve(controllers.SHIPPED["esp32-pico-devkitm-2"])["right"][7:9] == ["NC", "NC"]
    pico = footprints.resolve(controllers.SHIPPED["raspberry pi pico 2 w"])
    assert pico["left"][:3] == ["GP0", "GP1", "GND"] and pico["right"][:2] == ["VBUS", "VSYS"]
    assert pico["right"][-1] == "GP16" and len(pico["left"]) == 20


def test_the_layout_comes_from_the_footprints_name():
    c6 = controllers.SHIPPED["xiao esp32c6"]
    # a copy or an edited built-in keeps the footprint, so it keeps the drawing
    mine = {**c6, "name": "My XIAO", "notes": "edited"}
    assert footprints.resolve(mine)["left"] == footprints.resolve(c6)["left"]
    assert footprints.resolve({**c6, "footprint": "xiao plus"})["from"] == "footprint"  # any case
    # a kit stored before the kits got their own footprint ("DevKit") finds it by its own name
    old = {**controllers.SHIPPED["esp32-c6-devkitc-1"], "footprint": "DevKit"}
    assert footprints.resolve(old)["from"] == "name" and footprints.resolve(old)["left"][0] == "J1-1"
    # no layout for an unknown footprint, a module or an MCU
    assert footprints.resolve({**c6, "name": "Odd", "footprint": "Feather"}) is None
    assert footprints.resolve({**c6, "footprint": ""}) is None
    assert footprints.resolve(controllers.SHIPPED["esp32-c6-wroom-1"]) is None
    # a pin the edited entry lost is drawn as the maker's name (the row stays), a renamed one moves to "other"
    fewer = {**c6, "pins": [p for p in c6["pins"] if p["pin"] != "D3"] + [{"pin": "X1", "gpio": "GPIO21"}]}
    assert footprints.resolve(fewer)["left"][3] == "D3" and footprints.resolve(fewer)["other"][-1] == "X1"


def test_an_entrys_own_layout_wins():
    lm = footprints.resolve(controllers.SHIPPED["xiao nrf54lm20a"])
    # Seeed names this XIAO's pins A0, SDA, ...: its own layout puts them where D0-D10 are on the others
    assert (lm["from"], lm["left"], lm["right"]) == ("entry", ["A0", "A1", "A2", "A3", "SDA", "SCL", "TX"],
                                                     ["VBUS", "GND", "3V3", "MOSI", "MISO", "SCK", "RX"])
    assert lm["other"] == ["NFC", "BAT+"]
    c6 = controllers.SHIPPED["xiao esp32c6"]
    own = footprints.resolve({**c6, "layout": {"left": ["D0"], "back": ["MTDO", "BAT+"], "usb": "bottom"}})
    assert (own["left"], own["right"], own["back"], own["usb"]) == (["D0"], [], ["MTDO", "BAT+"], "bottom")
    assert "MTDO" not in own["other"] and "D1" in own["other"]
    # an empty layout says nothing: the footprint's applies
    assert footprints.resolve({**c6, "layout": {"left": []}})["from"] == "footprint"


def test_a_layout_is_checked():
    ok = controllers.parse({**BOARD, "layout": {"left": ["D0", "GND", "GND"], "right": ["3V3"], "usb": "top"}})
    assert controllers.entry(ok)["layout"] == {"left": ["D0", "GND", "GND"], "right": ["3V3"], "usb": "top"}
    assert "layout" not in controllers.entry({**BOARD, "layout": {}})
    for bad in ({"left": ["D0"], "right": ["D0"]},  # a pin in two places
                {"usb": "front"},
                {"left": [""]},
                {"left": ["x" * 25]},
                {"left": ["GND"] * 61}):
        with pytest.raises(ValidationError):
            controllers.parse({**BOARD, "layout": bad})
    # every built-in still passes the model with its layout
    for name, b in controllers.SHIPPED.items():
        assert controllers.entry(b) == b, name


def test_the_api_gives_the_layout(db):  # noqa: F811
    asyncio.run(controllers.seed(db.q_one, Jsonb))
    c = TestClient(main.app)
    c6 = ids(c)["XIAO ESP32C6"]
    got = c.get(f"/api/controllers/{c6['id']}").json()
    assert got["layout"]["left"][0] == "D0" and got["layout"]["from"] == "footprint"
    assert c.get(f"/api/controllers/{ids(c)['ESP32-C6']['id']}").json()["layout"] is None  # an MCU has none
    # an edited built-in (seed() leaves it alone) still has the drawing, and its own layout is kept and wins
    body = got["body"]
    edited = c.put(f"/api/controllers/{c6['id']}", json={**body, "notes": "mine"}).json()
    assert edited["source"] == "you" and edited["layout"]["right"][0] == "5V"
    asyncio.run(controllers.seed(db.q_one, Jsonb))
    assert c.get(f"/api/controllers/{c6['id']}").json()["layout"]["from"] == "footprint"
    own = c.put(f"/api/controllers/{c6['id']}", json={**body, "layout": {"left": ["D1", "D0"], "usb": "top"}}).json()
    assert own["body"]["layout"] == {"left": ["D1", "D0"], "usb": "top"} and own["layout"]["from"] == "entry"
    assert c.put(f"/api/controllers/{c6['id']}", json={**body, "layout": {"left": ["D1"], "back": ["D1"]}}).status_code == 422
    # a kit stored with the old footprint "DevKit" by somebody's edit still draws
    kit = ids(c)["ESP32-C6-DevKitC-1"]
    kb = c.get(f"/api/controllers/{kit['id']}").json()["body"]
    assert kb["footprint"] == "ESP32-C6-DevKitC-1"
    old = c.put(f"/api/controllers/{kit['id']}", json={**kb, "footprint": "DevKit"}).json()
    assert old["layout"]["from"] == "name" and old["layout"]["left"][0] == "J1-1"
