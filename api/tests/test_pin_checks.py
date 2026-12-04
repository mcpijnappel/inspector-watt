"""Bus numbers, the newer kinds of use and the checks from a chip's feature list (pins.py, feature/pin-checks): per
bus, counts against the chip's peripherals, "can't" on pick-a-few chips (never on any-pin chips or where the data
says nothing), one bus on one block, PWM slices, nRF54 clock pins, and the pin picker's greyed pins. All on the
library's own boards and chip data."""

import pytest

from api import controllers, pins
from api import projects as pj
from api.pins import check_map, clear_count

LIB = controllers.SHIPPED
PARTS = {"s1", "s2", "s3"}


def entry(name):
    return LIB[name]


def store(rows, stored=None, agent=None, board="xiao esp32c6"):
    return check_map({"uses": rows}, stored, PARTS, [p["pin"] for p in entry(board)["pins"]], agent)


def use(pin, name, kind, **x):
    return {"pin": pin, "name": name, "kind": kind, **x}


def view(uses, board="xiao esp32c6", sensors=(), stored=False):
    """The view of a map on one board. stored: the uses as they are (a map from before bus numbers), not through
    check_map."""
    e = entry(board)
    m = {"uses": uses} if stored else store(uses, board=board)
    rev = {"id": 2, "name": "Rev A", "pins": m}
    return pins.view(rev, None, [({"name": "#1"}, {"id": 1, "kind": e["kind"], "name": e["name"], "body": e})],
                     lambda b: controllers.mcu_of(b, LIB), list(sensors))


def checks(v, code=None):
    """(code, message) of the board's and the map's checks."""
    out = [(c["code"], c["message"]) for c in v["boards"][0]["checks"] + v["checks"]]
    return [c for c in out if code is None or c[0] == code]


# bus numbers ----------------------------------------------------------------------------------------------------------
def test_bus_uses_get_bus_1_and_other_kinds_none():
    m = store([use("D4", "SDA", "i2c_sda"), use("D1", "SDA2", "i2c_sda", bus_no=2), use("D6", "TX", "uart_tx"),
               use("D8", "LED", "output", bus_no=3), use("D9", "Fan", "pwm_out")])
    assert [u.get("bus_no") for u in m["uses"]] == [1, 2, 1, None, None]
    with pytest.raises(ValueError):
        store([use("D4", "SDA", "i2c_sda", bus_no=9)])


def test_a_map_from_before_bus_numbers_loads_as_bus_1():
    old = [{"id": "u1", "pin": "D4", "name": "SDA", "kind": "i2c_sda", "for": [], "notes": "", "source": "agent",
            "agent": "a", "checked": False},
           {"id": "u2", "pin": "D5", "name": "SCL", "kind": "i2c_scl", "for": [], "notes": "", "source": "you", "checked": True}]
    v = view(old, stored=True, sensors=[{"id": "s1", "chip": "SHT4x", "bus": "i2c", "address": 0x44}])
    assert checks(v) == []  # one bus, both lines, the part on it: nothing to say
    # saved again unchanged by an agent: still the agent's, still not checked; a person's save keeps it the same use
    again = store([{k: v for k, v in u.items() if k != "source"} for u in old], {"uses": old}, agent="a")
    assert [(u["bus_no"], u["checked"]) for u in again["uses"]] == [(1, False), (1, True)]
    # a bus number that changes is an edit: the agent's entry is "not checked" again
    moved = store([{**old[1], "bus_no": 2}], {"uses": old}, agent="b")
    assert (moved["uses"][0]["bus_no"], moved["uses"][0]["source"], moved["uses"][0]["checked"]) == (2, "agent", False)


def test_checks_go_per_bus():
    v = view([use("D4", "SDA", "i2c_sda"), use("D5", "SCL", "i2c_scl"), use("D2", "SDA2", "i2c_sda", bus_no=2),
              use("D8", "SCK", "spi_clk"), use("D9", "CS", "spi_cs", bus_no=2), use("D10", "MOSI 2", "spi_mosi", bus_no=2)],
             sensors=[{"id": "s1", "chip": "SHT4x", "bus": "i2c", "address": 0x44},
                      {"id": "s2", "chip": "VEML7700", "bus": "i2c", "address": 0x10, "bus_no": 3}])
    assert checks(v, "bus_line") == [
        ("bus_line", "I2C bus 2 has SDA (SDA2 on D2) but no SCL."),
        ("bus_line", "SPI bus 1 has a clock (SCK on D8) but no MOSI or MISO."),
        ("bus_line", "SPI bus 2 has MOSI 2 on D10, CS on D9 but no clock.")]
    assert checks(v, "no_i2c") == [
        ("no_i2c", "The parts list has I2C parts on bus 3 (VEML7700), but the map has no SDA and SCL on bus 3.")]
    # a bus-line warning belongs to a use, so it can be marked fine
    w = next(c for c in v["checks"] if c["code"] == "bus_line")
    assert w["use"] and w["level"] == "warn"


def test_i2s_and_can_need_their_lines():
    v = view([use("D1", "Mic data", "i2s_din"), use("D2", "Mic clock", "i2s_clk"), use("D3", "CAN TX", "can_tx")])
    assert checks(v, "bus_line") == [
        ("bus_line", "I2S has Mic data on D1, Mic clock on D2 but no word select."),
        ("bus_line", "CAN has TX (CAN TX on D3) but no RX: its transceiver needs both.")]
    ok = view([use("D1", "Mic data", "i2s_din"), use("D2", "BCLK", "i2s_clk"), use("D3", "LRCK", "i2s_ws"),
               use("D6", "CAN TX", "can_tx"), use("D7", "CAN RX", "can_rx")])
    assert checks(ok) == []


def test_new_kinds_that_drive_the_pin_need_an_output():
    # the ESP32's GPIO34 is input only (DevKitC J2-5)
    for kind in ("pwm_out", "i2s_clk", "i2s_ws", "i2s_dout", "can_tx"):
        v = view([use("J2-5", "Out", kind)], board="esp32-devkitc")
        assert "input_only" in [c[0] for c in checks(v)], kind
    for kind in ("pulse_in", "i2s_din", "can_rx"):
        assert "input_only" not in [c[0] for c in checks(view([use("J2-5", "In", kind)], board="esp32-devkitc"))]


# counts against the chip's features -----------------------------------------------------------------------------------
def test_more_pwm_outputs_than_the_chip_has():
    seven = [use(f"D{i}", f"PWM {i}", "pwm_out") for i in range(7)]
    v = view(seven)
    assert checks(v, "count") == [("count", "7 PWM outputs, but the ESP32-C6 has 6 LEDC channels. MCPWM has 6 more.")]
    assert next(c for c in v["boards"][0]["checks"] if c["code"] == "count")["use"] == v["uses"][6]["id"]  # the 7th
    assert checks(view(seven[:6]), "count") == []


def test_more_buses_than_the_chip_has():
    three = [use("D6", "TX", "uart_tx"), use("D9", "TX2", "uart_tx", bus_no=2), use("D2", "TX3", "uart_tx", bus_no=3)]
    assert checks(view(three, board="xiao rp2350"), "count") == [
        ("count", "3 UART buses, but the RP2350 has 2 (UART (PL011)). PIO can run more in software.")]
    assert checks(view(three[:2], board="xiao rp2350"), "count") == []
    # the C6: I2C plus LP I2C is 2
    i2c = [use("D4", "SDA", "i2c_sda"), use("D5", "SCL", "i2c_scl"), use("MTCK", "LP SDA", "i2c_sda", bus_no=2),
           use("MTDO", "LP SCL", "i2c_scl", bus_no=2)]
    assert checks(view(i2c), "count") == []
    assert checks(view([*i2c, use("D0", "SDA3", "i2c_sda", bus_no=3), use("D1", "SCL3", "i2c_scl", bus_no=3)]), "count") == [
        ("count", "3 I2C buses, but the ESP32-C6 has 2 (I2C, LP I2C).")]


def test_counts_only_where_the_datasheet_is_clear():
    assert [clear_count(t) for t in ("6 channels, 4 timers (20-bit), duty resolution up to 20 bits", "2 (UART0, UART1)",
                                     "8 slices × 2 outputs (A/B) = 16 channels, 16-bit counter", "8 (one per slice)",
                                     "5: UARTE00 up to 4 Mbps", "2 general-purpose (SPI0/SPI1 are used for flash)")] == [
        6, 2, 16, 8, 5, 2]
    for unclear in ("4 units × 2 channels", "3 USART, 3 UART and 1 LPUART on the 48-pin package", "2 per channel",
                    "up to 6 (any SERCOM in I2C mode)", "4 units, each with 2 pulse inputs", "", None,
                    "8 channels: GPT320-321 ...; 2 I/O pins and 2 registers per channel"):
        assert clear_count(unclear) is None, unclear
    # ESP32-C6 pulse counter "4 units × 2 channels": nine pulse inputs, but no count to hold them against
    assert checks(view([use(f"D{i}", f"P{i}", "pulse_in") for i in range(9)]), "count") == []
    # STM32C5 UARTs "3 USART, 3 UART and 1 LPUART": no check
    many = [use(p, f"TX{i}", "uart_tx", bus_no=i) for i, p in enumerate(("D0", "D1", "D2", "D3", "D6", "D8", "D9", "D10"), 1)]
    assert checks(view(many, board="xiao stm32c5"), "count") == []
    # nRF52840: its pulse counter is a quadrature decoder; pulses go through GPIOTE: no count
    assert checks(view([use("D1", "A", "pulse_in"), use("D2", "B", "pulse_in")], board="xiao nrf52840"), "count") == []


# what a pin can be on a pick-a-few chip ----------------------------------------------------------------------------
def test_pulse_in_only_on_an_rp2040_pwm_b_pin():
    v = view([use("D8", "Fan tach", "pulse_in")], board="xiao rp2040")
    assert checks(v) == [("cant", "Fan tach (pulse in / counter) is on D8 (GPIO2), which can't do that on the XIAO "
                                  "RP2040. Pins that can (PWM input on B pins): D1, D3, D5, D7, D10.")]
    assert checks(view([use("D10", "Fan tach", "pulse_in")], board="xiao rp2040")) == []


def test_a_pin_that_cant_do_its_use_names_the_ones_that_can():
    v = view([use("D0", "CAN TX", "can_tx"), use("D11", "CAN RX", "can_rx")], board="xiao stm32c5")
    assert checks(v, "cant") == [("cant", "CAN TX is on D0 (PA0), which can't do that on the XIAO STM32C5. Pins that "
                                          "can: D4, D5, D7, D12, D14.")]
    # the warning can be marked fine (it belongs to the use), and holds while the use stays on its pin
    u = v["uses"][0]
    m = store([{**u, "fine": [{"check": "cant", "reason": "bit-banged"}]}, v["uses"][1]], board="xiao stm32c5")
    w = next(c for c in view(m["uses"], board="xiao stm32c5", stored=True)["boards"][0]["checks"] if c["code"] == "cant")
    assert w["fine"] == "bit-banged"


def test_any_pin_chips_and_missing_data_never_say_cant():
    every = [use("D0", "a", "i2c_sda"), use("D1", "b", "i2c_scl"), use("D2", "c", "pulse_in"), use("D3", "d", "can_tx"),
             use("D6", "e", "can_rx"), use("D7", "f", "spi_clk"), use("D8", "g", "spi_mosi"), use("D9", "h", "i2s_clk"),
             use("D10", "i", "i2s_ws"), use("MTDO", "j", "i2s_dout"), use("MTDI", "k", "pwm_out")]
    for board in ("xiao esp32c6", "xiao esp32s3", "xiao nrf52840"):
        got = [c for c in checks(view(every, board=board)) if c[0] in ("cant", "block", "clock", "slice")]
        assert got == [], board
    # SAMD21: UART is on SERCOM pads, which don't say TX or RX: quiet; its I2C pads don't name a block: no "block"
    v = view([use("D6", "TX", "uart_tx"), use("D7", "RX", "uart_rx"), use("D4", "SDA", "i2c_sda"), use("D5", "SCL", "i2c_scl")],
             board="xiao samd21")
    assert checks(v) == []
    # the RP2040 has no CAN: nothing in the data, so nothing said (PIO could)
    assert checks(view([use("D6", "CAN TX", "can_tx"), use("D7", "CAN RX", "can_rx")], board="xiao rp2040")) == []


def test_one_bus_on_one_block():
    v = view([use("D4", "SDA", "i2c_sda"), use("D7", "SCL", "i2c_scl")], board="xiao rp2040")
    assert checks(v) == [("block", "SCL on D7 (GPIO1) is I2C0 on the XIAO RP2040, but SDA on D4 is I2C1: one bus needs "
                                   "one block. SCL could go on D1, D5 or D10.")]
    assert checks(view([use("D4", "SDA", "i2c_sda"), use("D5", "SCL", "i2c_scl")], board="xiao rp2040")) == []
    # two buses, each on its own block: fine
    two = [use("D4", "SDA", "i2c_sda"), use("D5", "SCL", "i2c_scl"), use("D6", "SDA0", "i2c_sda", bus_no=2),
           use("D7", "SCL0", "i2c_scl", bus_no=2)]
    assert checks(view(two, board="xiao rp2040")) == []
    # SPI: the clock leads; UART too
    spi = view([use("D8", "SCK", "spi_clk"), use("D10", "MOSI", "spi_mosi"), use("D0", "MISO", "spi_miso")],
               board="xiao rp2040")
    assert [c[0] for c in checks(spi)] == ["cant"]  # GPIO26 is SPI1 SCK, not a MISO: "can't" first, no "block" on top
    uart = view([use("D9", "TX", "uart_tx"), use("D7", "RX", "uart_rx")], board="xiao rp2040")
    # UART1's RX isn't wired out on the XIAO: no pin to suggest
    assert checks(uart) == [("block", "RX on D7 (GPIO1) is UART0 on the XIAO RP2040, but TX on D9 is UART1: one bus needs "
                                      "one block.")]
    assert checks(view([use("D6", "TX", "uart_tx"), use("D3", "RX", "uart_rx")], board="xiao rp2040")) == []
    # RA4M1: the XIAO's I2C (D4, D5) is IIC1 and its SPI (D8-D10) SPI B: fine
    assert checks(view([use("D4", "SDA", "i2c_sda"), use("D5", "SCL", "i2c_scl"), use("D8", "SCK", "spi_clk"),
                        use("D9", "MISO", "spi_miso"), use("D10", "MOSI", "spi_mosi")], board="xiao ra4m1")) == []


def test_two_pwm_outputs_on_one_rp2040_slice():
    v = view([use("D8", "Heater", "pwm_out"), use("D10", "LED", "pwm_out"), use("D9", "Buzzer", "pwm_out")],
             board="xiao rp2040")
    got = [c for c in v["boards"][0]["checks"] if c["code"] == "slice"]
    assert [(c["level"], c["message"]) for c in got] == [
        ("note", "LED on D10 and Heater on D8 share PWM slice 1 on the RP2040: they run at the same frequency.")]
    # GPIO n and n+16 are the same channel of one slice (Pico GP0 and GP16)
    same = view([use("GP0", "A", "pwm_out"), use("GP16", "B", "pwm_out")], board="raspberry pi pico")
    assert checks(same, "slice")[0][1].endswith("they put out the same signal (both channel A).")


def test_nrf54_clock_lines_on_clock_pins_where_the_data_has_the_pin():
    v = view([use("D9", "SCK", "spi_clk"), use("D10", "MOSI", "spi_mosi")], board="xiao nrf54l15")
    assert checks(v) == [("clock", "SCK (SPI clock) is on D9 (P2.04), which isn't a clock pin of the nRF54L15: SCK, SCL "
                                   "and I2S clocks only work on one. Clock pins here: D0, D5, D8, D11, D12, D15 or NFC2.")]
    assert checks(view([use("D8", "SCK", "spi_clk"), use("D10", "MOSI", "spi_mosi")], board="xiao nrf54l15")) == []
    # D1 is P1.05: the data doesn't list it, so nothing is said (the nRF54 data is partial)
    assert checks(view([use("D4", "SDA", "i2c_sda"), use("D1", "SCL", "i2c_scl")], board="xiao nrf54l15")) == []
    # nRF54LM20A: its SCL pin (P1.07) is a clock pin; SCK on P1.04 isn't in the data: quiet
    assert checks(view([use("SDA", "SDA", "i2c_sda"), use("SCL", "SCL", "i2c_scl"), use("SCK", "SCK", "spi_clk"),
                        use("MOSI", "MOSI", "spi_mosi")], board="xiao nrf54lm20a")) == []


def test_the_pin_picker_greys_what_cant():
    rp = view([], board="xiao rp2040")["boards"][0]["cant"]
    assert rp["pulse_in"] == ["D0", "D2", "D4", "D6", "D8", "D9", "5V", "3V3"]
    assert rp["output"] == ["5V", "3V3"] and "other" not in rp
    c6 = view([])["boards"][0]["cant"]
    assert set(c6["i2c_sda"]) == set(c6["output"])  # any pin: only the pins without a GPIO
    assert "D3" in c6["analog"] and "D0" not in c6["analog"]
    nrf = view([], board="xiao nrf54l15")["boards"][0]["cant"]
    assert "D9" in nrf["spi_clk"] and "D1" not in nrf["spi_clk"] and "D9" not in nrf["spi_mosi"]


# the parts list ---------------------------------------------------------------------------------------------------
def test_an_i2c_part_picks_its_bus():
    lib = {"sht4x": {"name": "SHT4x", "body": {"tags": ["temperature"], "buses": [{"bus": "i2c"}]}}}
    got = pj.check_sensors([{"chip": "SHT4x", "bus": "i2c", "address": 0x44, "bus_no": 2},
                            {"chip": "SHT4x", "bus": "i2c", "address": 0x44, "bus_no": 1},
                            {"chip": "SHT4x", "bus": "i2c", "address": 0x45}], lib)
    assert [s.get("bus_no") for s in got] == [2, None, None]  # bus 1 is what no number means
    assert [pj.place(s) for s in got] == ["bus 2 · 0x44", "0x44", "0x45"]
    assert pj.clashes(got) == []  # one 0x44 on each bus
    with pytest.raises(ValueError, match="bus number"):
        pj.Sensor(role="x", bus="none", bus_no=2)
    # the Bus panel names a place after the part on bus 1
    assert pj.bus_chips([{**got[0], "name": "two"}, {**got[1], "name": "one"}])["m:68"]["name"] == "one"
