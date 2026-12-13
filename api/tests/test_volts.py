"""Voltage facts in the libraries (#102): chip supplies and pin limits, power parts, level shifters, MCU I/O and
board rails."""

import pytest
from pydantic import ValidationError

from api import chips, controllers, volts

I2C = {"bus": "i2c", "addresses": [0x39]}


def test_pin_limits_follow_the_supply():
    p = volts.PinsMax(kind="supply_plus", mv=300)
    assert p.at(1800) == 2100 and p.at(3300) == 3600
    assert volts.PinsMax(kind="supply_plus", mv=300, cap_mv=4000).at(3800) == 4000  # "VDD + 0.3 V, max 4 V"
    assert volts.PinsMax(kind="fixed", mv=6000).at(1800) == 6000  # 5 V tolerant
    assert volts.HighFrom(kind="ratio", ratio=0.7).at(3300) == 2310
    assert volts.HighFrom(kind="fixed", mv=1400).at(3300) == 1400
    for bad in ({"kind": "fixed", "mv": 50}, {"kind": "fixed", "mv": 5000, "cap_mv": 6000}, {"kind": "supply_plus", "mv": 6000},
                {"kind": "other", "mv": 300}):
        with pytest.raises(ValidationError):
            volts.PinsMax.model_validate(bad)
    for bad in ({"kind": "ratio"}, {"kind": "ratio", "ratio": 1.5}, {"kind": "ratio", "ratio": 0.7, "mv": 2000}, {"kind": "fixed"},
                {"kind": "fixed", "mv": 2000, "ratio": 0.7}):
        with pytest.raises(ValidationError):
            volts.HighFrom.model_validate(bad)


def test_a_chip_says_its_voltages():
    v = {"supply": {"min_mv": 1700, "max_mv": 1980}, "pins_max": {"kind": "supply_plus", "mv": 300},
         "high_from": {"kind": "ratio", "ratio": 0.7}, "source": "DS001046 v6, section 7"}
    t = chips.table({"name": "AS7343", "buses": [I2C], "voltage": v})
    assert t["voltage"] == v
    icm = chips.ChipIn(name="ICM-20948", buses=[I2C], voltage={"supply": {"min_mv": 1710, "max_mv": 3600},
                                                               "io_supply": {"min_mv": 1710, "max_mv": 1950}})
    assert icm.voltage.io_supply.max_mv == 1950
    with pytest.raises(ValidationError):  # the lowest above the highest
        chips.ChipIn(name="X", buses=[I2C], voltage={"supply": {"min_mv": 3600, "max_mv": 1800}})


def test_power_parts_and_shifters_have_no_bus():
    ldo = chips.table({"name": "AP2112K", "category": "power", "converter": {
        "kind": "ldo", "input": {"min_mv": 2500, "max_mv": 6000}, "outputs_mv": [3300, 1800, 3300], "dropout_mv": 400, "max_ma": 600}})
    assert ldo["buses"] == [] and ldo["converter"]["outputs_mv"] == [1800, 3300]
    adj = chips.ChipIn(name="TPS63020", category="power", converter={"kind": "buck_boost", "input": {"min_mv": 1800, "max_mv": 5500},
                                                                     "adjustable": {"min_mv": 1200, "max_mv": 5500}})
    assert adj.converter.outputs_mv == []
    sh = chips.table({"name": "PCA9306", "category": "shifter", "shifter": {"a": {"min_mv": 1000, "max_mv": 3600},
                                                                           "b": {"min_mv": 1800, "max_mv": 5500}, "a_below_b": True}})
    assert sh["shifter"]["a_below_b"] is True and sh["category"] == "shifter"
    conv = {"kind": "ldo", "input": {"min_mv": 2500, "max_mv": 6000}, "outputs_mv": [3300]}
    shift = {"a": {"min_mv": 1000, "max_mv": 3600}, "b": {"min_mv": 1800, "max_mv": 5500}}
    for bad in ({"name": "X"},  # a chip without a bus must be a power part or a shifter
                {"name": "X", "converter": {**conv, "outputs_mv": []}},  # no output at all
                {"name": "X", "converter": {**conv, "kind": "charge pump"}},
                {"name": "X", "converter": conv, "shifter": shift}):
        with pytest.raises(ValidationError):
            chips.ChipIn.model_validate(bad)


BOARD = {"kind": "board", "name": "Test board", "based_on": "ESP32-C6", "pins": [{"pin": "3V3"}],
         "power_inputs": [{"name": "Battery pads", "max_mv": 4200}, {"name": "5V pin", "min_mv": 5000, "max_mv": 5000}]}


def test_boards_put_out_rails():
    b = controllers.entry({**BOARD, "rails": [{"name": "3V3", "pin": "3V3", "mv": 3300, "fed_by": ["Battery pads", "5V pin"],
                                               "max_ma": 700, "source": "Seeed wiki"}]})
    assert b["rails"][0]["fed_by"] == ["Battery pads", "5V pin"] and b["rails"][0]["mv"] == 3300
    for bad in ([{"name": "3V3", "mv": 3300, "fed_by": ["USB"]}],  # not one of its power inputs
                [{"name": "3V3", "mv": 3300}, {"name": "3V3", "mv": 3300}]):  # twice
        with pytest.raises(ValidationError):
            controllers.parse({**BOARD, "rails": bad})


def test_an_mcu_says_what_its_pins_take():
    m = controllers.parse({"kind": "mcu", "name": "X1", "family": "x", "gpios": [{"name": "GPIO0"}],
                           "io": {"pins_max": {"kind": "supply_plus", "mv": 300}, "high_from": {"kind": "ratio", "ratio": 0.75},
                                  "source": "datasheet table 5-3"}})
    assert m.io.pins_max.at(3300) == 3600 and m.io.high_from.at(3300) == 2475


def test_the_built_in_voltages_come_from_datasheets():
    """Every built-in chip has its voltages, each with a source; power parts and shifters have theirs and no bus."""
    shipped = {c["name"]: c for c in chips.BUILT_IN}
    for name, c in shipped.items():
        t = chips.ChipIn.model_validate(c)
        if t.category in ("power", "shifter"):
            assert not t.buses and (t.converter or t.shifter), name
            assert (t.converter or t.shifter).source, name
        else:
            assert t.voltage and t.voltage.source, f"{name} has no voltages"
    assert shipped["AS7343"]["voltage"]["pins_max"] == {"kind": "fixed", "mv": 3600}  # a 3.3 V bus is fine
    icm = chips.ChipIn.model_validate(shipped["ICM-20948"])
    assert icm.buses[0].addresses == [0x68, 0x69] and icm.voltage.io_supply.max_mv == 1950
    assert icm.voltage.pins_max.of_supply  # VDD + 0.5 V, not VDDIO
    assert {"TPS7A02", "PCA9306", "TXS0102"} <= shipped.keys()
    assert shipped["PCA9306"]["category"] == "shifter" and shipped["AP2112"]["category"] == "power"


def test_the_built_in_boards_and_mcus_say_their_voltages():
    by = {c["name"]: c for c in controllers.BUILT_IN}
    boards = [c for c in controllers.BUILT_IN if c["kind"] == "board"]
    for b in boards:
        rails = b.get("rails") or []
        assert len(rails) == 1 and rails[0]["mv"] == 3300 and rails[0]["source"], b["name"]
        r = volts.Rail.model_validate(rails[0])
        assert set(r.fed_by) <= {p["name"] for p in b["power_inputs"]}, b["name"]
    for m in (c for c in controllers.BUILT_IN if c["kind"] == "mcu" and c.get("io")):
        io = volts.IoVoltage.model_validate(m["io"])
        assert io.source and (io.pins_max or io.high_from), m["name"]
    assert "io" not in by["EFR32MG24"]  # its datasheet couldn't be read: nothing guessed
    assert by["RP2040"]["io"]["io_supply"] == {"min_mv": 1620, "max_mv": 3630}
    assert by["XIAO ESP32C3"]["rails"][0]["part"] == "TLV75733PDBVR"


def test_a_pin_limit_can_be_over_the_main_supply():
    p = volts.PinsMax(kind="supply_plus", mv=500, of_supply=True)
    assert p.at(3300) == 3800
    with pytest.raises(ValidationError):
        volts.PinsMax(kind="fixed", mv=3600, of_supply=True)
