"""Projects: settings that resolve project → revision → controller, the power a controller may get, and a revision's
parts (ids, roles, the diff against the revision before, I2C clashes, the Bus panel's chip names)."""

import pytest

from api import projects as pj
from api.projects import ControllerIn, ProjectError, Sensor

LIB = {"sht4x": {"name": "SHT4x", "body": {"tags": ["temperature", "humidity"], "buses": [{"bus": "i2c"}]}},
       "hdc2010": {"name": "HDC2010", "body": {"tags": ["temperature", "humidity"], "buses": [{"bus": "i2c"}]}},
       "tca9548a": {"name": "TCA9548A", "body": {"category": "switch", "buses": [{"bus": "i2c"}]}},
       "veml7700": {"name": "VEML7700", "body": {"tags": ["light"], "buses": [{"bus": "i2c"}]}}}


def test_settings_resolve_project_revision_controller():
    p = {"profile_id": 1, "wake_threshold_ua": 5000, "log_baud": 115200, "streams": {"uart": {"use": "main"}}}
    r = {"overrides": {"wake_threshold_ua": 1000}}
    c = {"overrides": {"log_baud": 921600, "streams": {"usb": {"use": "main"}}}}
    s, src = pj.resolve(p, r, c)
    assert (s["profile_id"], s["wake_threshold_ua"], s["log_baud"]) == (1, 1000, 921600)
    assert src == {"profile_id": "project", "wake_threshold_ua": "revision", "log_baud": "controller",
                   "streams": {"uart": "project", "usb": "controller"}}
    # the controller's main log makes the project's one an extra log (one main log)
    assert s["streams"] == {"uart": {"use": "extra"}, "usb": {"use": "main"}}
    assert pj.resolve(p)[0]["wake_threshold_ua"] == 5000
    assert pj.check_overrides({"wake_threshold_ua": 200, "streams": {}}) == {"wake_threshold_ua": 200}
    with pytest.raises(ProjectError):
        pj.check_overrides({"streams": {"uart": {"use": "main"}, "usb": {"use": "main"}}})
    with pytest.raises(ValueError):
        pj.check_overrides({"voltage": 3})  # not something a level can override


def test_power_inputs_and_the_limit():
    board = {"power_inputs": [{"name": "battery pads", "min_mv": 3000, "max_mv": 4200, "charger": True},
                              {"name": "3V3 pin", "min_mv": 3000, "max_mv": 3600}]}
    ins = pj.power_inputs("board", board, None, {})
    assert [i["name"] for i in ins] == ["battery pads", "3V3 pin"]
    assert pj.limit_mv({"power_input": "3V3 pin", "max_mv": None}, ins) == 3600
    assert pj.limit_mv({"power_input": "battery pads", "max_mv": 4000}, ins) == 4000
    assert pj.limit_mv({"power_input": "", "max_mv": None}, ins) is None  # two inputs, none picked
    # a bare chip: the revision's power input, else the chip's supply range
    chip = {"voltage": {"min_mv": 1800, "max_mv": 3600}}
    assert pj.power_inputs("mcu", chip, chip, {"power": {"name": "battery", "min_mv": 3000, "max_mv": 4200}})[0]["max_mv"] == 4200
    assert pj.power_inputs("mcu", chip, chip, {})[0] == {"name": "supply", "min_mv": 1800, "max_mv": 3600, "charger": False}

    def ctl(**kw):
        return ControllerIn(**{"revision_id": 1, "name": "C6 #1", "type_id": 1, **kw})
    pj.check_controller(ctl(power_input="battery pads", voltage_mv=3700), "board", ins, [])
    for bad in (ctl(power_input="USB"), ctl(power_input="3V3 pin", voltage_mv=3700),
                ctl(power_input="battery pads", max_mv=4500), ctl(power_input="battery pads", voltage_mv=2800)):
        with pytest.raises(ProjectError):
            pj.check_controller(bad, "board", ins, [])


def test_a_bare_chip_or_module_revision_has_one_controller():
    other = [{"name": "C6 #1", "kind": "board", "type_name": "XIAO ESP32-C6"}]
    pj.check_controller(ControllerIn(revision_id=1, name="C6 #2", type_id=1), "board", [], other)
    with pytest.raises(ProjectError, match="one controller"):
        pj.check_controller(ControllerIn(revision_id=1, name="C6 PCB", type_id=2), "mcu", [], other)
    with pytest.raises(ProjectError, match="one controller"):
        pj.check_controller(ControllerIn(revision_id=1, name="C6 #2", type_id=1), "board", [],
                            [{"name": "C6 PCB", "kind": "module", "type_name": "ESP32-C6-MINI-1"}])


def test_parts_get_ids_roles_and_the_librarys_spelling():
    got = pj.check_sensors([{"chip": "sht4x", "bus": "i2c", "address": 0x44},
                            {"id": "s4", "name": "Soil probe", "role": "soil moisture"},
                            {"chip": "TCA9548A", "bus": "i2c", "address": 0x70, "switch": True}], LIB)
    assert [(s["id"], s["role"], s.get("chip")) for s in got] == [("s5", "temperature, humidity", "SHT4x"),
                                                                    ("s4", "soil moisture", None), ("s6", "switch", "TCA9548A")]
    for bad in ([{"chip": "Nope"}], [{"chip": "SHT4x", "bus": "spi"}], [{"bus": "i2c"}], [{"bus": "spi", "address": 3}],
                [{"id": "s1"}, {"id": "s1"}]):
        with pytest.raises((ProjectError, ValueError)):
            pj.check_sensors(bad, LIB)
    assert Sensor(name="", chip="SHT4x").label() == "SHT4x"


def test_a_revision_against_the_one_before():
    before = [{"id": "s1", "role": "temperature, humidity", "chip": "SHT4x", "bus": "i2c", "address": 0x44},
              {"id": "s2", "role": "switch", "chip": "TCA9548A", "bus": "i2c", "address": 0x70},
              {"id": "s3", "role": "light", "chip": "VEML7700", "bus": "i2c", "port": 0, "address": 0x10},
              {"id": "s4", "role": "soil moisture", "name": "Soil probe", "bus": "none"}]
    now = [{"id": "s9", "role": "temperature, humidity", "chip": "HDC2010", "bus": "i2c", "address": 0x40},  # new part, same role
           {"id": "s3", "role": "light", "chip": "VEML7700", "bus": "i2c", "address": 0x10},  # off the switch
           {"id": "s4", "role": "soil moisture", "name": "Soil probe", "bus": "none"},
           {"id": "s10", "role": "", "name": "Button", "bus": "none"}]
    status, removed = pj.diff(before, now)
    assert status == {"s9": {"status": "replaced", "was": "SHT4x"}, "s3": {"status": "moved", "was": "port 0 · 0x10"},
                      "s4": {"status": "same"}, "s10": {"status": "added"}}
    assert removed == [{"label": "TCA9548A", "role": "switch", "chip": "TCA9548A", "place": "0x70"}]
    assert pj.diff(None, now) == ({}, [])  # the first revision


def test_i2c_clashes():
    parts = [{"id": "s1", "name": "", "chip": "SHT4x", "bus": "i2c", "address": 0x44},
             {"id": "s2", "name": "Other", "chip": "SHT4x", "bus": "i2c", "address": 0x44},
             {"id": "s3", "name": "Light", "chip": "VEML7700", "bus": "i2c", "port": 0, "address": 0x10},
             {"id": "s4", "name": "Light 2", "chip": "VEML7700", "bus": "i2c", "port": 1, "address": 0x10},
             {"id": "s5", "name": "Light 3", "chip": "VEML7700", "bus": "i2c", "address": 0x10}]
    got = pj.clashes(parts, [{"name": "IMU", "bus": "i2c", "address": 0x6A}, {"name": "Other IMU", "bus": "i2c", "address": 0x44}])
    by = sorted((c["address"], tuple(c["ids"])) for c in got)
    # same bus: s1/s2 and s1/s2 against the board's own part; ports 0 and 1 don't clash, the main bus clashes with both
    assert by == [(0x10, ("s3", "s5")), (0x10, ("s4", "s5")), (0x44, ("s1",)), (0x44, ("s1", "s2")), (0x44, ("s2",))]
    assert any("while port 0 is open" in c["message"] for c in got)


def test_the_bus_panels_chip_names_round_trip():
    parts = [{"id": "s1", "role": "switch", "name": "", "chip": "TCA9548A", "bus": "i2c", "address": 112, "switch": True},
             {"id": "s2", "role": "light", "name": "VEML north", "chip": "VEML7700", "bus": "i2c", "port": 2, "address": 16},
             {"id": "s3", "role": "soil", "name": "Soil probe", "bus": "none"}]
    chips = pj.bus_chips(parts)
    assert chips == {"m:112": {"name": "", "type": "TCA9548A", "switch": True}, "2:16": {"name": "VEML north", "type": "VEML7700"}}
    # the Bus panel renames one, adds one and drops the switch; the probe without a bus stays
    out = pj.from_bus_chips(parts, {"2:16": {"name": "VEML south", "type": "VEML7700"}, "m:68": {"name": "", "type": "SHT4x"}})
    assert [(s.get("id"), s.get("name"), s.get("chip")) for s in out] == [
        ("s2", "VEML south", "VEML7700"), ("s3", "Soil probe", None), (None, "", "SHT4x")]
    assert out[1]["role"] == "soil" and out[0]["role"] == "light"
    with pytest.raises(ProjectError):
        pj.from_bus_chips([], {"x:1": {}})


def test_busnames_get_the_same_chips_as_before():
    from test_busnames import CHIPS, SENSORS
    assert pj.bus_chips(SENSORS) == CHIPS
