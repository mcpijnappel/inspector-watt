"""The built-in chips' voltages (#102), for the voltage checks in a project's hardware: supply, I/O supply, what the
bus pins take (absolute maximum) and where they read high (VIH min). Every value is what the named datasheet states:
`source` names the document, its revision and the tables; where a datasheet gives no figure the field is left out
(VEML7700 and BH1750 give no absolute maximum for SDA/SCL). Read against the datasheets in December 2026. The same
document as the chip's `datasheet` unless `source` names another revision.

Also the built-in power parts (category "power": regulators, with `converter`) and level shifters (category
"shifter", with `shifter`): parts with no bus of their own that sit in a revision's Sensors list."""

# millivolts throughout; small helpers so each chip fits a few lines


def rng(lo: int, hi: int) -> dict:
    return {"min_mv": lo, "max_mv": hi}


def plus(mv: int, cap: int | None = None, of_supply: bool = False) -> dict:
    """Pins take the (I/O) supply + mv; never above cap; of_supply: over VDD even on a chip with an I/O supply."""
    return {"kind": "supply_plus", "mv": mv, **({"cap_mv": cap} if cap else {}), **({"of_supply": True} if of_supply else {})}


def upto(mv: int) -> dict:
    return {"kind": "fixed", "mv": mv}


def share(r: float) -> dict:
    return {"kind": "ratio", "ratio": r}


def at(mv: int) -> dict:
    return {"kind": "fixed", "mv": mv}


def volt(supply: dict, pins: dict | None, high: dict | None, source: str, io: dict | None = None,
         io_over: int | None = None, notes: str = "") -> dict:
    return {"supply": supply, **({"io_supply": io} if io else {}), **({"io_over_supply_mv": io_over} if io_over is not None else {}),
            **({"pins_max": pins} if pins else {}), **({"high_from": high} if high else {}), "source": source,
            **({"notes": notes} if notes else {})}


_MUX = ("Can join buses at different voltages (1.8, 2.5, 3.3 and 5 V): each port's pull-ups go to that bus's voltage. "
        "What the switch lets through (Vpass, set by VCC: about 1.6-2.8 V at VCC 3.3 V) must be at or below the lowest "
        "bus voltage.")
_BOSCH = "Never hold an interface pin high while VDDIO is off."

VOLTAGES: dict[str, dict] = {
    "TCA9548A": volt(rng(1650, 5500), upto(7000), share(0.7),
                     "SCPS207H, 5.1 Absolute maximum ratings (VI), 5.3 Recommended operating conditions (VCC, VIH)",
                     notes="VCC only up to 3.6 V above 85 °C. " + _MUX),
    "PCA9546A": volt(rng(2300, 5500), upto(7000), share(0.7),
                     "SCPS148I, 6.1 Absolute maximum ratings (VI), 6.3 Recommended operating conditions (VCC, VIH)", notes=_MUX),
    "SHT4x": volt(rng(1080, 3600), plus(300), share(0.7),
                  "SHT4x datasheet v7.3, 3 Electrical specifications (VDD, VIH), table 6 Absolute maximum ratings"),
    "VEML7700": volt(rng(2500, 3600), None, at(1300),
                     "Document 84286 rev. 1.8, Basic characteristics (VDD, VIH)",
                     notes="No absolute maximum for SDA/SCL given (the supply's is 4 V). VIH 1.3 V is stated at VDD 3.3 V."),
    "AS7343": volt(rng(1700, 1980), upto(3600), at(1260),
                   "DS001046 v6-00, figure 5 Absolute maximum ratings (digital pins), figure 6 Electrical characteristics (VDD, VIH)",
                   notes="A 1.8 V supply, but SCL, SDA, GPIO and INT take up to 3.6 V: a 3.3 V bus is fine."),
    "BME280": volt(rng(1710, 3600), plus(300), share(0.8),
                   "BST-BME280-DS001-24 rev. 1.24, Operating conditions (VDD, VDDIO), Absolute maximum ratings "
                   "(interface pins), Interface parameters (VIH)", io=rng(1200, 3600), notes=_BOSCH),
    "BMP280": volt(rng(1710, 3600), plus(300), share(0.8),
                   "BST-BMP280-DS001-26 rev. 1.26, Operating conditions (VDD, VDDIO), Absolute maximum ratings "
                   "(interface pins), table 26 Interface parameters (VIH)", io=rng(1200, 3600), notes=_BOSCH),
    "BME680": volt(rng(1710, 3600), plus(300), share(0.8),
                   "BST-BME680-DS001-09 rev. 1.9, Operating conditions (VDD, VDDIO), Absolute maximum ratings "
                   "(interface pins), table 26 Interface parameters (VIH)", io=rng(1200, 3600), notes=_BOSCH),
    "LIS3DH": volt(rng(1710, 3600), plus(300, 4800), share(0.8),
                   "DocID17530 rev. 2, table 6 Electrical characteristics (Vdd, Vdd_IO, VIH), Absolute maximum ratings (Vin)",
                   io=rng(1710, 3700), io_over=100),
    "LIS2DH12": volt(rng(1710, 3600), plus(300, 4800), share(0.8),
                     "DocID025056 rev. 6, table 9 Electrical characteristics (Vdd, Vdd_IO, VIH), Absolute maximum ratings (Vin)",
                     io=rng(1710, 3700), io_over=100),
    "SHT3x": volt(rng(2150, 5500), plus(300), share(0.7),
                  "SHT3x-DIS datasheet v7, 2.2 Electrical specifications (VDD, VIH), table 6 Absolute ratings"),
    "AHT20": volt(rng(2200, 5500), plus(300), share(0.7),
                  "AHT20 datasheet v1.0, 5.1 Power pin (2.2-5.5 V), table 6 Absolute maximum ratings, table 7 DC characteristics",
                  notes="Its pull-ups go to its own supply (VDD), says the datasheet."),
    "HDC1080": volt(rng(2700, 5500), upto(6000), share(0.7),
                    "SNAS672A, 7.1 Absolute maximum ratings (SCL, SDA), 7.3 Recommended operating conditions (VDD), 7.5 (VIH)"),
    "SCD4x": volt(rng(2400, 5500), plus(300), share(0.65),
                  "SCD4x datasheet v1.5, table 4 Electrical specifications (VDD, VIH), 2.2 Absolute maximum ratings",
                  notes="VDDH (the IR source) must be on the same voltage as VDD."),
    "BH1750": volt(rng(2400, 3600), None, share(0.7),
                   "No.11046EDT01 rev. D, Operating conditions (Vcc, DVI), Electrical characteristics (VIH1, VIH2)",
                   io=rng(1650, 3600), io_over=0,
                   notes="DVI is its I2C reference (I/O supply), at most Vcc. Below 1.8 V on DVI, high starts at a fixed "
                         "1.26 V. No absolute maximum for SDA/SCL given."),
    "TSL2591": volt(rng(2700, 3600), upto(3800), share(0.7),
                    "ams163.5, figure 6 Absolute maximum ratings (input terminals), figure 7 Recommended operating "
                    "conditions (VDD), Operating characteristics (VIH)"),
    "VL53L0X": volt(rng(2600, 3500), upto(3600), at(1120),
                    "DS11555 rev. 6, table 7 Absolute maximum ratings, table 8 Recommended operating conditions, table 11 Digital I/O",
                    notes="The I2C level is set by the pull-ups: 1.6-1.9 V (the default) or 2.6-3.5 V in 2V8 mode, set by "
                          "software, with high at AVDD."),
    "LSM6DS3TR-C": volt(rng(1710, 3600), plus(300, 4800), share(0.7),
                        "DocID030071 rev. 3, table 4 Electrical characteristics (Vdd, Vdd_IO, VIH), table 9 Absolute "
                        "maximum ratings (Vin)", io=rng(1620, 3700), io_over=100),
    "MPU-6050": volt(rng(2375, 3460), plus(500, of_supply=True), share(0.7),
                     "PS-MPU-6000A-00 rev. 3.1, 6.1 Electrical characteristics (VDD, VLOGIC), 6.3 I2C (VIH), 6.9 "
                     "Absolute maximum ratings (SCL, SDA)", io=rng(1710, 3460), io_over=0,
                     notes="VLOGIC is its I/O supply, at most VDD. The pins' maximum is over VDD, not VLOGIC."),
    "INA219": volt(rng(3000, 5500), plus(300), share(0.7),
                   "SBOS448G, 7.1 Absolute maximum ratings (SCL, SDA), 7.5 Electrical characteristics (VS, VIH)",
                   notes="SCL takes up to VS + 0.3 V; SDA alone takes up to 6 V."),
    "INA226": volt(rng(2700, 5500), plus(300), share(0.7),
                   "SBOS547C, 5.1 Absolute maximum ratings (SCL, SDA), 5.5 Electrical characteristics (VS, VIH)",
                   notes="SCL takes up to VS + 0.3 V; SDA alone takes up to 6 V."),
    "ADS1115": volt(rng(2000, 5500), upto(5500), share(0.7),
                    "SBAS444E, Absolute maximum ratings (digital inputs), Recommended operating conditions (VDD), "
                    "Electrical characteristics (VIH)"),
    "MAX17048": volt(rng(2500, 4500), upto(6000), at(1400),
                     "19-6171 rev. 7, Absolute maximum ratings (all other pins), Electrical characteristics (VDD, VIH)",
                     notes="Its supply is the battery cell. SCL, SDA and ALRT work from -0.3 to 5.5 V."),
    "MCP23017": volt(rng(1800, 5500), plus(600), share(0.8),
                     "DS20001952D, Absolute maximum ratings (all other pins), DC characteristics D001 (VDD), D041 (VIH)"),
    "PCF8574": volt(rng(2500, 6000), plus(500), share(0.7),
                    "SCPS068K, 5.1 Absolute maximum ratings (VI), 5.3 Recommended operating conditions (VCC, VIH)"),
    "DS3231": volt(rng(2300, 5500), upto(6000), share(0.7),
                   "19-5170 rev. 10, Absolute maximum ratings (any pin), Recommended operating conditions (VCC, VIH)",
                   notes="VBAT, the backup cell, is also 2.3-5.5 V."),
    "PCF8563": volt(rng(1800, 5500), upto(6500), share(0.7),
                    "PCF8563 rev. 11.1 (January 2026), table 28 Limiting values (VI), table 29 Static characteristics (VDD, VIH)",
                    notes="1.8 V is with the interface running at 400 kHz; it keeps time from 1.0 V with the interface idle."),
    "AT24C32": volt(rng(1800, 5500), upto(7000), share(0.7),
                    "0336K, Absolute maximum ratings (any pin), DC characteristics (VCC1, VIH)",
                    notes="1.8-5.5 V is the 1.8 V version; others start at 2.5, 2.7 or 4.5 V. Pins rated to 7 V, but the "
                          "chip works only up to 6.25 V."),
    "SSD1306": volt(rng(1650, 3300), plus(300), share(0.8),
                    "SSD1306 rev. 1.1, table 11-1 Maximum ratings (Vin), 12 DC characteristics (VDD, VIH)",
                    notes="VDD is the logic supply; the panel's VCC is 7-15 V. Modules usually add their own regulator."),
    "ICM-20948": volt(rng(1710, 3600), plus(500, of_supply=True), share(0.7),
                      "DS-000189 rev. 1.3, 3.1 and 3.2 Electrical characteristics (VDD, VDDIO, VIH), 3.7 Absolute "
                      "maximum ratings (SCL, SDA)", io=rng(1710, 1950),
                      notes="VDDIO 1.71-1.95 V: its bus runs at 1.8 V, so on a 3.3 V bus it needs a level shifter "
                            "(breakouts usually carry one). The pins' maximum is over VDD, not VDDIO."),
}


def part(name: str, vendor: str, kind: str, datasheet: str, url: str, notes: str = "", *, converter: dict | None = None,
         shifter: dict | None = None) -> dict:
    """A power part or level shifter: no bus of its own, so no buses."""
    return {"name": name, "vendor": vendor, "kind": kind, "category": "power" if converter else "shifter", "buses": [],
            "datasheet": datasheet, "datasheet_url": url, **({"notes": notes} if notes else {}),
            **({"converter": converter} if converter else {}), **({"shifter": shifter} if shifter else {})}


def conv(kind: str, inp: dict, source: str, outputs: list[int] = (), adjustable: dict | None = None,
         dropout: int | None = None, ma: int | None = None) -> dict:
    return {"kind": kind, "input": inp, **({"outputs_mv": list(outputs)} if outputs else {}),
            **({"adjustable": adjustable} if adjustable else {}), **({"dropout_mv": dropout} if dropout is not None else {}),
            **({"max_ma": ma} if ma else {}), "source": source}


def shift(a: dict, b: dict, source: str, gap: int | None = None) -> dict:
    return {"a": a, "b": b, "a_below_b": True, **({"gap_mv": gap} if gap else {}), "source": source}


# Not in yet: MCP1700, XC6206 and ME6211 (their makers' datasheets couldn't be downloaded on 2026-12-13).
POWER_PARTS: list[dict] = [
    part("AP2112", "Diodes Incorporated", "LDO, 600 mA", "Diodes AP2112, DS39724 rev. 2-2 (June 2017)",
         "https://www.diodes.com/assets/Datasheets/AP2112.pdf",
         "Dropout is for the 3.3 V version (max 400 mV at 600 mA). The others need more: 2.5 and 2.6 V max 200 mV, "
         "1.8 V max 700 mV, 1.2 V max 1.3 V, each at 300 mA.",
         converter=conv("ldo", rng(2500, 6000), "Recommended operating conditions (VIN), Ordering information, "
                        "Electrical characteristics AP2112-3.3 (VDROP, IOUT max)",
                        [1200, 1800, 2500, 2600, 3300], dropout=400, ma=600)),
    part("TLV755P", "Texas Instruments", "LDO, 500 mA", "TI TLV755P, SBVS320D (revised September 2024)",
         "https://www.ti.com/lit/ds/symlink/tlv755p.pdf",
         "The outputs are the versions with orderable parts; others from 0.6 to 5.0 V in 50 mV steps on request. "
         "Dropout max 238 mV at 500 mA for 3.3 V and up (DYD package); lower outputs need more (2.5-3.3 V max 325 mV).",
         converter=conv("ldo", rng(1450, 5500), "5.3 Recommended operating conditions (VIN), 5.5 Electrical "
                        "characteristics (VDO at 500 mA), Package option addendum",
                        [700, 750, 900, 1000, 1100, 1200, 1500, 1800, 1850, 1900, 2500, 2800, 2900, 3000, 3200, 3300, 3450],
                        dropout=238, ma=500)),
    part("TPS7A02", "Texas Instruments", "LDO, 200 mA, 25 nA quiescent", "TI TPS7A02, SBVS277C (revised September 2022)",
         "https://www.ti.com/lit/ds/symlink/tps7a02.pdf",
         "The outputs are the versions with orderable parts; other voltages in 50 mV steps on request. Dropout max "
         "310 mV at 200 mA for 3.3 V and up.",
         converter=conv("ldo", rng(1500, 6000), "6.3 Recommended operating conditions (VIN, IOUT), 6.5 Electrical "
                        "characteristics (VDO), Package option addendum",
                        [1000, 1200, 1500, 1800, 1850, 2000, 2200, 2300, 2500, 2800, 3000, 3100, 3300, 3600],
                        dropout=310, ma=200)),
    part("RT9080", "Richtek", "LDO, 600 mA", "Richtek RT9080, DS9080-09 (December 2024)",
         "https://www.richtek.com/assets/product_file/RT9080/DS9080-09.pdf",
         "Fixed outputs from 0.8 to 3.3 V; the ordering table lists 0.8, 2.85 and 3.3 V. Dropout max 530 mV at 600 mA "
         "for 3 V and up, more below (2.5-3 V max 630 mV). 600 mA needs at least 2.3 V in.",
         converter=conv("ldo", rng(1200, 5500), "12 Recommended operating conditions (VIN), 14 Electrical "
                        "characteristics (VDROP at 600 mA), 2 Ordering information",
                        [800, 2850, 3300], dropout=530, ma=600)),
    part("TPS62840", "Texas Instruments", "Buck, 750 mA, 60 nA quiescent", "TI TPS62840, SLVSEC6D (revised March 2020)",
         "https://www.ti.com/lit/ds/symlink/tps62840.pdf",
         "A resistor on VSET picks one of 16 outputs, 1.8-3.3 V. Close to its output it runs at 100 % (the high-side "
         "switch is at most 0.6 Ω), so no dropout figure is given.",
         converter=conv("buck", rng(1800, 6500), "7.3 Recommended operating conditions (VIN), 8.3.4 Output voltage "
                        "selection (table 1), Features (750 mA)",
                        list(range(1800, 3301, 100)), ma=750)),
    part("TPS63020", "Texas Instruments", "Buck-boost, adjustable, 2 A", "TI TPS63020/TPS63021, SLVS916I (revised October 2019)",
         "https://www.ti.com/lit/ds/symlink/tps63020.pdf",
         "2 A at 3.3 V out with more than 2.5 V in; less at lower input or higher output.",
         converter=conv("buck_boost", rng(1800, 5500), "6.3 Recommended operating conditions (VIN), Features "
                        "(output 1.2-5.5 V, 2 A)", adjustable=rng(1200, 5500), ma=2000)),
    part("TPS63021", "Texas Instruments", "Buck-boost, 3.3 V, 2 A", "TI TPS63020/TPS63021, SLVS916I (revised October 2019)",
         "https://www.ti.com/lit/ds/symlink/tps63020.pdf",
         "The fixed 3.3 V version of the TPS63020. 2 A with more than 2.5 V in.",
         converter=conv("buck_boost", rng(1800, 5500), "6.3 Recommended operating conditions (VIN), Device "
                        "information, 6.5 Electrical characteristics (output)", [3300], ma=2000)),
    part("MCP1640", "Microchip", "Boost, adjustable", "Microchip MCP1640/B/C/D, DS20002234D",
         "https://ww1.microchip.com/downloads/en/DeviceDoc/20002234D.pdf",
         "Starts from 0.8 V in and keeps running down to about 0.35 V. The input must stay below the output. 350 mA is "
         "typical (3.3 V in, 5.0 V out), not guaranteed; about 150 mA from 1.2 V in.",
         converter=conv("boost", rng(800, 5500), "Features, Electrical characteristics (start-up voltage, output "
                        "adjust range, output current)", adjustable=rng(2000, 5500), ma=350)),
    part("PCA9306", "Texas Instruments", "I2C level shifter, 2 lines", "TI PCA9306, SCPS113O (revised September 2023)",
         "https://www.ti.com/lit/ds/symlink/pca9306.pdf",
         "The B side (VREF2) must be at least 0.6 V above the A side (VREF1). For open-drain buses (I2C, SMBus).",
         shifter=shift(rng(1200, 4900), rng(1800, 5500), "6.3 Recommended operating conditions, footnote 1 (VREF1, VREF2)",
                       gap=600)),
    part("TXS0102", "Texas Instruments", "Level shifter, 2 lines, auto direction", "TI TXS0102, SCES640L (revised January 2026)",
         "https://www.ti.com/lit/ds/symlink/txs0102.pdf",
         "VCCA at or below VCCB while running; either side may power up first.",
         shifter=shift(rng(1650, 3600), rng(2300, 5500), "5.3 Recommended operating conditions, Pin functions (VCCA, VCCB)")),
    part("TCA9406", "Texas Instruments", "I2C level shifter, 2 lines", "TI TCA9406, SCPS221G (revised November 2018)",
         "https://www.ti.com/lit/ds/symlink/tca9406.pdf",
         "VCCA at or below VCCB, except while powering up.",
         shifter=shift(rng(1650, 3600), rng(2300, 5500), "6.3 Recommended operating conditions, Pin functions (VCCA, VCCB)")),
]
