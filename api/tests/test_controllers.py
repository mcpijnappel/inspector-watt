"""The controller library: MCUs, modules and dev boards, their built-ins, validation and who may write."""

import asyncio
import re

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from api import chips, controllers, main

AGENT = {"X-PST-Client": "mcp", "X-PST-Agent": "Claude Code"}


class FakeDb:
    """Just enough of the database for the controller routes and seed()."""

    def __init__(self):
        self.rows: dict[int, dict] = {}
        self.mcp: dict = {}
        self.next = 1

    async def q_one(self, sql, p=None):
        r = await self.q_all(sql, p)
        return r[0] if r else None

    boards: list = []  # project controllers: (name, type id)

    def _new(self, kind, name, based_on, body, source, agent, checked):
        if (kind == "mcu") != (based_on is None):
            raise AssertionError("CHECK (kind = 'mcu') = (based_on IS NULL)")
        i, self.next = self.next, self.next + 1
        self.rows[i] = {"id": i, "kind": kind, "name": name, "based_on": based_on, "body": body, "source": source,
                        "agent": agent, "checked": checked, "created_at": None, "updated_at": None}
        return self.rows[i]

    async def q_all(self, sql, p=None):
        s = " ".join(sql.split())
        by_name = lambda n: [r for r in self.rows.values() if r["name"].lower() == n.lower()]  # noqa: E731
        if s.startswith("SELECT id, kind, name, based_on, body") and s.endswith("ORDER BY lower(name)"):
            return sorted(self.rows.values(), key=lambda r: r["name"].lower())
        if s.startswith("INSERT INTO controller_types") and "'built-in', true" in s:
            return [self._new(p[0], p[1], p[2], p[3].obj, "built-in", None, True)]
        if s.startswith("INSERT INTO controller_types"):
            return [self._new(p[0], p[1], p[2], p[3].obj, p[4], p[5], p[6])]
        if s.startswith("UPDATE controller_types SET name = %s, based_on = %s, body = %s, source = 'built-in'"):
            self.rows[p[3]].update(name=p[0], based_on=p[1], body=p[2].obj, source="built-in", agent=None, checked=True)
            return [self.rows[p[3]]]
        if s.startswith("UPDATE controller_types SET name = %s"):
            self.rows[p[6]].update(name=p[0], based_on=p[1], body=p[2].obj, source=p[3], agent=p[4], checked=p[5])
            return [self.rows[p[6]]]
        if s.startswith("UPDATE controller_types SET body = %s, based_on = %s, checked = true"):
            self.rows[p[2]].update(body=p[0].obj, based_on=p[1], checked=True)
            return [{"id": p[2]}]
        if s.startswith("UPDATE controller_types SET body = %s WHERE id"):
            self.rows[p[1]]["body"] = p[0].obj
            return [{"id": p[1]}]
        if s.startswith("UPDATE controller_types SET checked"):
            r = self.rows.get(p[1])
            if r is None or r["source"] == "built-in":
                return []
            r["checked"] = p[0]
            return [r]
        if s.startswith("SELECT id FROM controller_types WHERE id"):
            return [{"id": p[0]}] if p[0] in self.rows else []
        if s.startswith("SELECT id FROM controller_types WHERE lower(name)"):
            return [{"id": r["id"]} for r in by_name(p[0])]
        if s.startswith("SELECT id, body, based_on, source, checked FROM controller_types WHERE lower(name)"):
            return by_name(p[0])
        if s.startswith("SELECT p.name || ' · ' || r.name || ' · ' || c.name AS name FROM controllers"):
            return [{"name": f"Garden node · Rev A · {n}"} for n, t in self.boards if t == p[0]]
        if s.startswith("DELETE FROM controller_types"):
            if any(r["based_on"] == p[0] for r in self.rows.values()):
                raise AssertionError("ON DELETE RESTRICT")
            r = self.rows.pop(p[0], None)
            return [r] if r else []
        raise AssertionError(f"unexpected query: {s}")


@pytest.fixture
def db(monkeypatch):
    f = FakeDb()
    monkeypatch.setattr(main, "q_one", f.q_one)
    monkeypatch.setattr(main, "q_all", f.q_all)

    async def mcp_settings():
        return {"lan": False, "hardware": False, "library": False, **f.mcp}
    monkeypatch.setattr(main, "mcp_settings", mcp_settings)
    return f


MCU = {"kind": "mcu", "name": "TESTCHIP", "family": "test", "gpios": [{"name": "GPIO0", "can": ["pwm", "adc"]},
                                                                       {"name": "GPIO1", "can": ["wake"]}]}
BOARD = {"kind": "board", "name": "Test board", "based_on": "TESTCHIP", "pins": [{"pin": "D0", "gpio": "GPIO0"},
                                                                                 {"pin": "3V3"}]}


def ids(c: TestClient) -> dict[str, dict]:
    return {r["name"]: r for r in c.get("/api/controllers").json()}


def test_entries_are_checked():
    controllers.parse(MCU)
    b = controllers.parse({**BOARD, "power_inputs": [{"name": "Battery pads", "min_mv": 3000, "max_mv": 4200, "charger": True}],
                           "usb": [{"connector": "USB-C", "kind": "native", "needs_vbus": False}],
                           "onboard": [{"name": "IMU", "gpio": ["GPIO1"], "chip": "LSM6DS3TR-C", "bus": "i2c", "address": 0x6A}]})
    assert controllers.entry(b)["power_inputs"] == [{"name": "Battery pads", "min_mv": 3000, "max_mv": 4200, "charger": True}]
    assert controllers.parse({**MCU, "gpios": [{"name": "GPIO0", "can": ["wake", "adc", "wake"]}]}).gpios[0].can == ["adc", "wake"]
    for bad in ({**MCU, "kind": "toaster"},
                {**MCU, "gpios": []},
                {**MCU, "gpios": [{"name": "GPIO0"}, {"name": "GPIO0"}]},  # each GPIO once
                {**MCU, "gpios": [{"name": "GPIO0", "can": ["laser"]}]},  # features from the fixed list
                {**MCU, "flash_family": "nrf"},  # only the tracker's flash backends
                {**MCU, "voltage": {"min_mv": 3600, "max_mv": 3000}},
                {**MCU, "name": "X<script>"},
                {**MCU, "url": "javascript:alert(1)"},
                {**BOARD, "pins": []},
                {**BOARD, "pins": [{"pin": "D0", "gpio": "GPIO0"}, {"pin": "D0", "gpio": "GPIO1"}]},  # each pin once
                {**BOARD, "pins": [{"pin": "D0", "gpio": "GPIO 0"}]},
                {**BOARD, "power_inputs": [{"name": "BAT", "min_mv": 4200, "max_mv": 3000}]},
                {**BOARD, "usb": [{"connector": "USB-C", "kind": "wireless"}]},
                {**BOARD, "flash": {"default_power": "mains"}},
                {**BOARD, "flash": {"family": "nrf"}},  # only the tracker's flash backends, or none
                {**BOARD, "onboard": [{"name": "IMU", "address": 0x80}]}):
        with pytest.raises(ValidationError):
            controllers.parse(bad)


def test_every_gpio_must_be_on_its_mcu():
    lib = {"testchip": controllers.entry(MCU)}
    assert controllers.problems(controllers.entry(BOARD), lib) == []
    assert controllers.problems({**BOARD, "based_on": "nope"}, lib) == ["nope isn't in the library"]
    wrong = controllers.problems({**BOARD, "pins": [{"pin": "D9", "gpio": "GPIO9"}], "onboard": [{"name": "LED", "gpio": ["GPIO7"]}]}, lib)
    assert wrong == ["not a GPIO of TESTCHIP: D9 (GPIO9), LED (GPIO7)"]
    # a module is built on an MCU; a board on a module or an MCU, and takes its GPIOs from the module's MCU
    mod = {"kind": "module", "name": "TESTMOD", "based_on": "TESTCHIP", "pins": [{"pin": "4", "gpio": "GPIO1"}]}
    lib["testmod"] = mod
    assert controllers.problems(mod, lib) == [] and controllers.problems({**BOARD, "based_on": "TESTMOD"}, lib) == []
    assert "needs mcu" in controllers.problems({**mod, "name": "M2", "based_on": "TESTMOD"}, lib)[0]
    lib["test board"] = controllers.entry(BOARD)
    assert "needs module or mcu" in controllers.problems({**BOARD, "name": "B2", "based_on": "Test board"}, lib)[0]


def test_built_ins_are_consistent():
    by_name = dict(controllers.SHIPPED)
    assert len(by_name) == len(controllers.BUILT_IN)  # names are unique (any case)
    for name, c in by_name.items():
        assert controllers.problems(c, by_name) == [], name
        # each names the maker's document (and version) it was taken from, and links it
        assert c["datasheet"] and c["datasheet_url"].startswith("https://"), name
    kinds = {k: [c["name"] for c in by_name.values() if c["kind"] == k] for k in controllers.KINDS}
    assert len(kinds["mcu"]) >= 18 and len(kinds["module"]) >= 18 and len(kinds["board"]) >= 42
    # the MCUs come before what's built on them (seed() inserts in this order)
    seen: set[str] = set()
    for c in controllers.BUILT_IN:
        assert c["kind"] == "mcu" or c["based_on"].lower() in seen, c["name"]
        seen.add(c["name"].lower())
    # every Seeed XIAO and every plain Espressif DevKit is there
    xiao = {n for n in kinds["board"] if n.startswith("XIAO")}
    assert {"XIAO ESP32C3", "XIAO ESP32C5", "XIAO ESP32C6", "XIAO ESP32S3", "XIAO ESP32S3 Sense", "XIAO RP2040",
            "XIAO RP2350", "XIAO SAMD21", "XIAO nRF52840", "XIAO nRF52840 Sense", "XIAO nRF54L15", "XIAO RA4M1",
            "XIAO MG24", "XIAO MG24 Sense", "XIAO STM32C5"} <= xiao
    kits = {c["name"] for c in by_name.values() if c["kind"] == "board" and c["vendor"] == "Espressif"}
    assert len(kits) == 15 and {"ESP32-DevKitC", "ESP32-PICO-KIT-1", "ESP32-C6-DevKitC-1", "ESP32-H2-DevKitM-1"} <= kits
    # boards the tracker can't flash yet say so (no flash family on their MCU)
    lib = {k: v for k, v in by_name.items()}
    for n in ("xiao nrf52840", "xiao samd21", "xiao ra4m1", "xiao mg24", "xiao nrf54l15", "xiao stm32c5"):
        assert controllers.mcu_of(lib[n], lib).get("flash_family") is None, n
    assert controllers.mcu_of(lib["xiao esp32c6"], lib)["flash_family"] == "esp32"
    assert controllers.mcu_of(lib["raspberry pi pico 2"], lib)["flash_family"] == "rp2"


def test_the_xiao_esp32c6_as_seeed_draws_it():
    c6 = controllers.SHIPPED["xiao esp32c6"]
    pins = {p["pin"]: p.get("gpio") for p in c6["pins"]}
    assert [pins[f"D{i}"] for i in range(11)] == ["GPIO0", "GPIO1", "GPIO2", "GPIO21", "GPIO22", "GPIO23", "GPIO16",
                                                    "GPIO17", "GPIO19", "GPIO20", "GPIO18"]
    defaults = {p["pin"]: p.get("default") for p in c6["pins"]}
    assert defaults["D4"] == ["i2c_sda"] and defaults["D6"] == ["uart_tx"] and defaults["D10"] == ["spi_mosi"]
    parts = {o["name"]: o.get("gpio") for o in c6["onboard"]}
    assert parts["User LED"] == ["GPIO15"] and parts["BOOT button"] == ["GPIO9"]
    assert parts["RF switch power"] == ["GPIO3"] and parts["Antenna select"] == ["GPIO14"]
    bat = c6["power_inputs"][0]
    assert bat["name"] == "Battery pads" and bat["max_mv"] == 4200 and bat["charger"]
    # what the pins can do comes from the chip: D0-D2 are LP GPIOs (deep-sleep wake), D3 is not
    gpio = {g["name"]: g for g in controllers.SHIPPED["esp32-c6"]["gpios"]}
    assert "wake" in gpio["GPIO0"]["can"] and "adc" in gpio["GPIO2"]["can"] and "wake" not in gpio["GPIO21"].get("can", [])
    assert "strap" in gpio["GPIO9"]["can"] and "usb" in gpio["GPIO12"]["can"]
    # the XIAO RP2040 has no battery pads, the nRF52840's USB needs VBUS
    assert [p["name"] for p in controllers.SHIPPED["xiao rp2040"]["power_inputs"]] == ["5V pin", "3V3 pin"]
    assert controllers.SHIPPED["xiao nrf52840"]["usb"][0]["needs_vbus"] is True


def test_onboard_sensors_link_to_the_chip_library():
    library = {c["name"].lower() for c in chips.BUILT_IN}
    imus = [(b["name"], o["chip"]) for b in controllers.SHIPPED.values() if b["kind"] == "board"
            for o in b.get("onboard", []) if o.get("bus") == "i2c" and o.get("chip") and "IMU" in o["name"]]
    assert ("XIAO nRF52840 Sense", "LSM6DS3TR-C") in imus and all(c.lower() in library for _, c in imus)


def test_people_and_agents_write_differently(db):
    c = TestClient(main.app)
    assert c.post("/api/controllers", json=MCU, headers=AGENT).status_code == 403  # the library switch is off
    db.mcp["library"] = True
    r = c.post("/api/controllers", json=MCU, headers=AGENT).json()
    assert (r["kind"], r["source"], r["agent"], r["checked"], r["built_in"]) == ("mcu", "agent", "Claude Code", False, False)
    assert c.post("/api/controllers", json={**MCU, "name": "testchip"}).status_code == 409  # by name, any case
    assert c.post(f"/api/controllers/{r['id']}/check", headers=AGENT).status_code == 403
    assert c.post(f"/api/controllers/{r['id']}/check").json()["checked"] is True
    assert c.put(f"/api/controllers/{r['id']}", json=MCU, headers=AGENT).json()["checked"] is False
    assert c.put(f"/api/controllers/{r['id']}", json=MCU).json()["checked"] is True
    assert c.delete(f"/api/controllers/{r['id']}", headers=AGENT).status_code == 403


def test_a_board_on_its_mcu(db):
    c = TestClient(main.app)
    assert c.post("/api/controllers", json=BOARD).status_code == 422  # TESTCHIP isn't there yet
    mid = c.post("/api/controllers", json=MCU).json()["id"]
    assert c.post("/api/controllers", json={**BOARD, "pins": [{"pin": "D9", "gpio": "GPIO9"}]}).status_code == 422
    b = c.post("/api/controllers", json={**BOARD, "based_on": "testchip"}).json()
    assert (b["based_on"], b["mcu"], b["body"]["based_on"]) == ("TESTCHIP", "TESTCHIP", "TESTCHIP")  # the library's spelling
    assert [g["name"] for g in b["gpios"]] == ["GPIO0", "GPIO1"] and b["problems"] == []
    assert ids(c)["TESTCHIP"]["used_by"] == ["Test board"]
    # the MCU can't lose a GPIO a board uses, can't change kind, and can't go while the board is built on it
    assert c.put(f"/api/controllers/{mid}", json={**MCU, "gpios": [{"name": "GPIO1"}]}).status_code == 422
    assert c.put(f"/api/controllers/{mid}", json={**BOARD, "name": "TESTCHIP"}).status_code == 422
    assert c.delete(f"/api/controllers/{mid}").status_code == 409
    # a new name is followed by what's built on it
    assert c.put(f"/api/controllers/{mid}", json={**MCU, "name": "TESTCHIP2"}).json()["used_by"] == ["Test board"]
    assert db.rows[b["id"]]["body"]["based_on"] == "TESTCHIP2" and db.rows[b["id"]]["based_on"] == mid
    assert c.get(f"/api/controllers/{b['id']}").json()["problems"] == []
    db.boards = [("C6 #1", b["id"])]  # a project's real board is built on it
    assert c.delete(f"/api/controllers/{b['id']}").json()["detail"] == "used by Garden node · Rev A · C6 #1"
    db.boards = []
    assert c.delete(f"/api/controllers/{b['id']}").json() == {"deleted": b["id"]}
    assert c.delete(f"/api/controllers/{mid}").status_code == 200
    assert c.get(f"/api/controllers/{mid}").status_code == 404


def test_seeding_adds_only_missing_entries(db):
    n = len(controllers.BUILT_IN)
    assert asyncio.run(controllers.seed(db.q_one, Jsonb)) == n
    assert asyncio.run(controllers.seed(db.q_one, Jsonb)) == 0
    assert all(r["source"] == "built-in" and r["checked"] for r in db.rows.values())
    rows = {r["name"]: r for r in db.rows.values()}
    assert rows["XIAO ESP32C6"]["based_on"] == rows["ESP32-C6"]["id"]
    assert rows["ESP32-C6-DevKitC-1"]["based_on"] == rows["ESP32-C6-WROOM-1"]["id"]
    # an older built-in is brought up to date; one somebody changed is left alone
    rows["ESP32-C6"]["body"] = {**rows["ESP32-C6"]["body"], "core": "old"}
    rows["XIAO RP2040"].update(source="you", body={**rows["XIAO RP2040"]["body"], "notes": "mine"})
    assert asyncio.run(controllers.seed(db.q_one, Jsonb)) == 1
    assert rows["ESP32-C6"]["body"]["core"] != "old" and rows["XIAO RP2040"]["body"]["notes"] == "mine"


def test_built_ins_restore_but_dont_delete(db):
    asyncio.run(controllers.seed(db.q_one, Jsonb))
    c = TestClient(main.app)
    c6 = ids(c)["XIAO ESP32C6"]
    assert (c6["source"], c6["checked"], c6["built_in"], c6["mcu"], c6["flash_family"]) == ("built-in", True, True, "ESP32-C6", "esp32")
    assert ids(c)["XIAO nRF52840"]["flash_family"] is None  # "no flash yet"
    assert c.delete(f"/api/controllers/{c6['id']}").status_code == 409
    assert c.post(f"/api/controllers/{c6['id']}/check?checked=false").status_code == 409
    body = c.get(f"/api/controllers/{c6['id']}").json()["body"]
    changed = c.put(f"/api/controllers/{c6['id']}", json={**body, "notes": "mine"}).json()
    assert (changed["source"], changed["built_in"]) == ("you", True)
    assert c.post(f"/api/controllers/{c6['id']}/restore", headers=AGENT).status_code == 403
    back = c.post(f"/api/controllers/{c6['id']}/restore").json()
    assert (back["source"], back["checked"], back["body"]) == ("built-in", True, controllers.SHIPPED["xiao esp32c6"])
    own = c.post("/api/controllers", json={**BOARD, "name": "My C6", "based_on": "ESP32-C6",
                                           "pins": [{"pin": "D0", "gpio": "GPIO0"}]}).json()
    assert own["built_in"] is False and c.post(f"/api/controllers/{own['id']}/restore").status_code == 409
    # the list leaves the pin tables out; one entry has them, with its MCU's GPIOs and its module
    assert "body" not in ids(c)["ESP32-C6-DevKitC-1"]
    kit = c.get(f"/api/controllers/{ids(c)['ESP32-C6-DevKitC-1']['id']}").json()
    assert kit["module"]["name"] == "ESP32-C6-WROOM-1" and len(kit["gpios"]) == 31
    assert {r["kind"] for r in c.get("/api/controllers?kind=module").json()} == {"module"}


def test_the_migration_matches_the_routes():
    sql = (main.Path(controllers.__file__).parent / "migrations" / "014_controller_library.sql").read_text()
    cols = re.findall(r"^\s+(\w+) ", sql, re.M)
    assert [c for c in cols if c not in ("CHECK",)] == [c.strip() for c in controllers.COLS.split(",")]


def test_a_board_can_override_its_mcus_flash_family(db):
    asyncio.run(controllers.seed(db.q_one, Jsonb))
    c = TestClient(main.app)
    nrf = ids(c)["XIAO nRF52840"]
    assert (nrf["flash_family"], nrf["flash_from"], nrf["mcu_flash_family"]) == (None, "mcu", None)
    pins = [{"pin": "D0", "gpio": "P0.02"}]
    # a board with a bootloader the tracker can use, though the bare chip can't be flashed
    b = c.post("/api/controllers", json={**BOARD, "name": "nRF with UF2", "based_on": "nRF52840", "pins": pins,
                                         "flash": {"family": "rp2", "default_power": "usb"}}).json()
    assert (b["flash_family"], b["flash_from"], b["mcu_flash_family"]) == ("rp2", "board", None)
    # and one that can't be flashed though its chip can
    b = c.post("/api/controllers", json={**BOARD, "name": "C6 without USB", "based_on": "ESP32-C6",
                                         "pins": [{"pin": "D0", "gpio": "GPIO0"}], "flash": {"family": "none"}}).json()
    assert (b["flash_family"], b["flash_from"], b["mcu_flash_family"]) == (None, "board", "esp32")
    assert ids(c)["XIAO ESP32C6"]["flash_from"] == "mcu"
    assert controllers.flash_family(controllers.SHIPPED["esp32-c6"], controllers.SHIPPED) == ("esp32", "mcu")


FEATURES = [{"kind": "pwm", "name": "LEDC", "count": "6 channels", "pins": "any"},
            {"kind": "i2c", "name": "LP I2C", "count": "1", "pins": {"SDA": ["GPIO0"], "SCL": ["GPIO1"]}, "sleep": True},
            {"kind": "timer", "name": "Timer group", "pins": "none"},
            {"kind": "adc", "name": "SAR ADC", "pins": "per-gpio"}]


def test_features_and_options_are_checked():
    m = controllers.parse({**MCU, "features": FEATURES, "gpios": [{"name": "GPIO0", "options": ["I2C0 SDA", "PWM0 A"]},
                                                                  {"name": "GPIO1"}]})
    e = controllers.entry(m)
    assert e["features"][0] == {"kind": "pwm", "name": "LEDC", "count": "6 channels", "pins": "any"}  # defaults left out
    assert e["features"][1]["sleep"] is True and e["gpios"][0]["options"] == ["I2C0 SDA", "PWM0 A"]
    assert "options" not in e["gpios"][1]
    for bad in ({**MCU, "features": [{**FEATURES[0], "kind": "laser"}]},  # kinds from the fixed list
                {**MCU, "features": [{**FEATURES[0], "pins": "some"}]},  # any, none, per-gpio or per signal
                {**MCU, "features": [{**FEATURES[0], "pins": {}}]},
                {**MCU, "features": [{**FEATURES[0], "pins": {"SDA": []}}]},
                {**MCU, "features": [{**FEATURES[0], "pins": {"SDA": ["GPIO 0"]}}]},
                {**MCU, "features": [{**FEATURES[0], "name": ""}]},
                {**MCU, "gpios": [{"name": "GPIO0", "options": [""]}]},
                {**MCU, "gpios": [{"name": "GPIO0", "options": ["x" * 49]}]}):
        with pytest.raises(ValidationError):
            controllers.parse(bad)
    # every GPIO a feature names is one of the MCU's
    with pytest.raises(ValidationError, match=r"not a GPIO of TESTCHIP: LP I2C SCL \(GPIO7\)"):
        controllers.parse({**MCU, "features": [{**FEATURES[1], "pins": {"SDA": ["GPIO0"], "SCL": ["GPIO7"]}}]})


def test_built_in_features():
    mcus = {c["name"]: c for c in controllers.SHIPPED.values() if c["kind"] == "mcu"}
    for name, m in mcus.items():
        have = {g["name"] for g in m["gpios"]}
        assert name == "EFR32MG24" or m.get("features"), name  # its datasheet couldn't be read yet
        for f in m.get("features", []):
            if isinstance(f["pins"], dict):
                assert {g for gs in f["pins"].values() for g in gs} <= have, (name, f["name"])
        assert all(g.get("options") for g in m["gpios"]) or not any(g.get("options") for g in m["gpios"]) \
            or name.startswith("nRF54"), name  # a pick-a-few chip lists every GPIO's options
    feat = lambda chip, name: next(f for f in mcus[chip]["features"] if f["name"] == name)  # noqa: E731
    assert feat("ESP32-C6", "Remote control peripheral (RMT)")["count"].startswith("4 channels")
    assert feat("ESP32-C6", "LP I2C")["pins"] == {"SDA": ["GPIO6"], "SCL": ["GPIO7"]} and feat("ESP32-C6", "LP I2C")["sleep"]
    assert feat("ESP32-C6", "LED PWM (LEDC)")["pins"] == "any"
    gpio = lambda chip: {g["name"]: g for g in mcus[chip]["gpios"]}  # noqa: E731
    assert gpio("RP2040")["GPIO6"]["options"] == ["SPI0 SCK", "UART1 CTS", "I2C1 SDA", "PWM3 A"]
    # the chip page shows the whole chip: GPIOs the XIAO doesn't wire out are added, with their ADC channel
    assert len(mcus["SAMD21G18"]["gpios"]) == 38 and gpio("SAMD21G18")["PA03"]["adc"] == "AIN1"
    assert len(mcus["RA4M1"]["gpios"]) == 36 and gpio("RA4M1")["P013"]["adc"] == "AN008"
    assert "dac" in gpio("RA4M1")["P014"]["can"]
    # the spot check's fixes: STM32C5 PC15 parsed, SWD on PA13/PA14, no Ethernet or trace port on 48 pins
    stm = gpio("STM32C5A3")
    assert len(stm) == 38 and stm["PC15"]["options"] == ["TIM12_CH2 (AF2)", "OSC32_OUT"]
    assert stm["PA13"]["options"][0] == "JTMS/SWDIO (AF0)" and stm["PA14"]["options"][0] == "JTCK/SWCLK (AF0)"
    assert not [o for g in stm.values() for o in g["options"] if o.startswith(("ETH1_", "TRACECLK"))]
    assert feat("SAMD21G18", "I2C on SERCOM")["pins"]["SDA (PAD0)"] == ["PA08", "PA12", "PA16", "PA22"]
    # partial chips say what's missing on their page
    assert "Feature list incomplete" in mcus["nRF54LM20A"]["notes"] and "Feature list incomplete" in mcus["EFR32MG24"]["notes"]
    # boards didn't change: the XIAO SAMD21 still has its own pins only
    assert "PA22" not in {p.get("gpio") for p in controllers.SHIPPED["xiao samd21"]["pins"]}


def test_features_come_with_a_board_and_restore(db):
    asyncio.run(controllers.seed(db.q_one, Jsonb))
    c = TestClient(main.app)
    xiao = c.get(f"/api/controllers/{ids(c)['XIAO RP2040']['id']}").json()
    assert [f["name"] for f in xiao["features"]][:2] == ["PWM slices", "PWM input on B pins"]
    assert next(g for g in xiao["gpios"] if g["name"] == "GPIO26")["options"][0] == "SPI1 SCK"
    assert c.get(f"/api/controllers/{ids(c)['RP2040']['id']}").json()["features"] is None  # an MCU has them in its body
    # a person changes a built-in MCU's features: it's theirs until it's put back
    rp = ids(c)["RP2040"]
    body = c.get(f"/api/controllers/{rp['id']}").json()["body"]
    mine = c.put(f"/api/controllers/{rp['id']}", json={**body, "features": body["features"][:1]}).json()
    assert len(mine["body"]["features"]) == 1 and mine["source"] == "you"
    assert asyncio.run(controllers.seed(db.q_one, Jsonb)) == 0  # seeding leaves it alone
    back = c.post(f"/api/controllers/{rp['id']}/restore").json()
    assert back["body"] == controllers.SHIPPED["rp2040"] and len(back["body"]["features"]) == 14
    # an agent's edit of features is "by agent, not checked"
    db.mcp["library"] = True
    gpios = [{**g, "options": ["I2C0 SDA"]} if g["name"] == "GPIO0" else g for g in body["gpios"]]
    a = c.put(f"/api/controllers/{rp['id']}", json={**body, "gpios": gpios}, headers=AGENT).json()
    assert (a["source"], a["checked"]) == ("agent", False) and a["body"]["gpios"][0]["options"] == ["I2C0 SDA"]
    bad = {**body, "features": [{"kind": "i2c", "name": "I2C", "pins": {"SDA": ["GPIO99"]}}]}
    assert c.put(f"/api/controllers/{rp['id']}", json=bad, headers=AGENT).status_code == 422
