"""The controller library's voltages (#102), for the voltage checks in a project's hardware.

- MCU `io`: what a GPIO takes and where it reads high, from the chip datasheets (read 2026-12-13; `source` names the
  tables). Espressif's datasheets give no absolute maximum for GPIOs, only the highest input level (VIH max, VDD +
  0.3 V), which is what is used here. Left out where the datasheet wasn't readable or doesn't say: EFR32MG24 (the
  maker's site refused the download), ESP32-C61 (the datasheet that was served has no DC table), and the read-high
  level of nRF52840, nRF54LM20A and RA4M1.
- Board `rails`: the 3V3 pin's output, from the makers' wiki pages, user guides and schematics (the regulator's part
  number mostly comes from the schematic). `max_ma` only where the maker states a current for the output; where two
  of its documents disagree, the lower one, with the other in the notes. No maker document gave a dropout figure.
"""

from __future__ import annotations


def plus(mv: int, cap: int | None = None) -> dict:
    return {"kind": "supply_plus", "mv": mv, **({"cap_mv": cap} if cap else {})}


def share(r: float) -> dict:
    return {"kind": "ratio", "ratio": r}


def io(pins: dict | None, high: dict | None, source: str, io_supply: tuple[int, int] | None = None) -> dict:
    return {**({"io_supply": {"min_mv": io_supply[0], "max_mv": io_supply[1]}} if io_supply else {}),
            **({"pins_max": pins} if pins else {}), **({"high_from": high} if high else {}), "source": source}


def rail(pin: str, part: str, fed_by: list[str], source: str, ma: int | None = None, notes: str = "") -> dict:
    return {"name": "3V3", "pin": pin, "mv": 3300, **({"part": part} if part else {}), "fed_by": fed_by,
            **({"max_ma": ma} if ma else {}), "source": source, **({"notes": notes} if notes else {})}


def _esp(doc: str) -> dict:
    return io(plus(300), share(0.75), f"{doc}: DC characteristics (VIH 0.75 × VDD, at most VDD + 0.3 V)")


IO: dict[str, dict] = {
    "ESP32": _esp("ESP32 Series Datasheet v5.3"),
    "ESP32-S2": _esp("ESP32-S2 Series Datasheet v1.9"),
    "ESP32-S3": _esp("ESP32-S3 Series Datasheet v2.2"),
    "ESP32-C2": _esp("ESP8684 Series Datasheet v2.3, table 17"),
    "ESP32-C3": _esp("ESP32-C3 Series Datasheet v2.5"),
    "ESP32-C5": _esp("ESP32-C5 Series Datasheet v1.5"),
    "ESP32-C6": _esp("ESP32-C6 Series Datasheet v1.6"),
    "ESP32-H2": _esp("ESP32-H2 Series Datasheet v1.3"),
    "RP2040": io(plus(500), {"kind": "fixed", "mv": 2000},
                 "RP2040 Datasheet release 13: table 643 Absolute maximum ratings (IOVDD + 0.5 V), table 646 Digital IO "
                 "(VIH 2.0 V at IOVDD 3.3 V; 1.7 V at 2.5 V, 0.65 × IOVDD at 1.8 V), Power supply (IOVDD)",
                 io_supply=(1620, 3630)),
    "RP2350": io(plus(500), {"kind": "fixed", "mv": 2000},
                 "RP2350 Datasheet release 9: table 1680 Absolute maximum ratings (standard IO, IOVDD + 0.5 V), table "
                 "1683 Digital IO (VIH 2.0 V at IOVDD 3.3 V), table 1688 Power supply (IOVDD). GPIO0-25 on the A "
                 "package are 5 V tolerant (5.5 V at IOVDD 3.3 V); GPIO26-29 are not",
                 io_supply=(1620, 3630)),
    "nRF52840": io(plus(300, 3900), None,
                   "nRF52840 Product Specification: Absolute maximum ratings (I/O pin voltage VDD + 0.3 V, at most 3.9 V)"),
    "nRF54L15": io(plus(300, 3900), share(0.7),
                   "nRF54L15 Datasheet v1.0: Absolute maximum ratings table 2 (I/O pin voltage), GPIO electrical "
                   "specification (VIH 0.7 × VDD)"),
    "nRF54LM20A": io(plus(300, 3900), None,
                     "nRF54LM20A Datasheet v1.0: Absolute maximum ratings table 2 (I/O pin voltage VDD + 0.3 V, at most 3.9 V)"),
    "SAMD21G18": io(plus(600), share(0.55),
                    "DS40001882L: table 37-2 Absolute maximum ratings (VDD + 0.6 V; VDD + 0.3 V in the 105 °C chapter), "
                    "table 37-15 Normal I/O pins (VIH 0.55 × VDD at 2.7-3.63 V, 0.7 × VDD below 2.7 V)"),
    "RA4M1": io(plus(300), None,
                "R01DS0355EJ0110 rev. 1.10: table 2.1 Absolute maximum ratings (VCC + 0.3 V; P205, P206, P400-P404, "
                "P407 and P408 are 5 V tolerant, up to 6.5 V)"),
    "STM32C5A3": io(plus(4000, 6000), share(0.7),
                    "DS15137 rev. 3: table 15 Voltage characteristics (5 V tolerant pins: VDD + 4.0 V, at most 6.0 V), "
                    "table 48 I/O static characteristics (VIH 0.7 × VDD). PA4 is 3.6 V tolerant only (4.0 V)"),
}

RAILS: dict[str, dict] = {
    'XIAO ESP32C3': rail('3V3', 'TLV75733PDBVR', ['Battery pads', '5V pin'],
         'Seeed wiki XIAO_ESP32C3_Getting_Started (Specifications table, Power Pins); schematic XIAO_ESP32C3_v1.3_SCH_260116.pdf (power sheet)', ma=500,
         notes="The wiki's table says 500 mA, its text and the schematic 700 mA."),
    'XIAO ESP32C6': rail('3V3', 'SGM6029CYG/TR', ['Battery pads', '5V pin'],
         'Seeed wiki xiao_esp32c6_getting_started (pin map, Specifications); schematic XIAO_ESP32_C6_v1.0_SCH_260114.pdf (03 Power sheet, rev V1.0)'),
    'XIAO ESP32C5': rail('3V3', 'SGM6029CYG/TR', ['Battery pads', '5V pin'],
         'Seeed wiki xiao_esp32c5_getting_started (pin map, Battery Usage); schematic Seeed_Studio_XIAO_ESP32C5.pdf (03 Power sheet, rev V1.1)',
         notes='Fed through a power mux: USB first, the battery below 4.33 V on USB. A load switch with reverse-current protection sits before the pin.'),
    'XIAO ESP32S3': rail('3V3', 'SGM6029CYG/TR', ['Battery pads', '5V pin'],
         "Seeed wiki xiao_esp32s3_getting_started (Power Pins); schematic 202003751_XIAO ESP32S3_v1.4_SCH_260226.pdf (page 4; its title block reads 'XIAO ESP32-S3-Sense', rev V1.3)", ma=600,
         notes='The wiki says 700 mA; the schematic marks the regulator 600 mA.'),
    'XIAO ESP32S3 Sense': rail('3V3', 'SGM6029CYG/TR', ['Battery pads', '5V pin'],
         'Seeed wiki xiao_esp32s3_getting_started (Power Pins); schematic 202003753_XIAO ESP32S3 Sense_V1.51_SCH_260611.pdf (page 4)', ma=600,
         notes='The wiki says 700 mA; the schematic marks the regulator 600 mA.'),
    'XIAO ESP32S3 Plus': rail('3V3', 'SGM6029CYG/TR', ['Battery pads', '5V pin'],
         'Seeed wiki xiao_esp32s3_getting_started (Power Pins); schematic XIAO_ESP32S3_Plus_V1.1_SCH_260115.pdf (page 4)', ma=600,
         notes='The wiki says 700 mA; the schematic marks the regulator 600 mA.'),
    'XIAO SAMD21': rail('3V3', 'XC6206P332MR', ['5V pin', 'VIN pad'],
         'Seeed wiki Seeeduino-XIAO (pin map, power section); schematic Seeeduino-XIAO-v1.0-SCH-191112.pdf',
         notes='The wiki calls it a DC-DC converter; the schematic shows this LDO.'),
    'XIAO SAMD21 Plus': rail('3V3', 'TPS7A0533PDBZR', ['Battery connector', '5V pin'],
         "schematic 202004620_XIAO-SAMD21Plus_260422.pdf (page 4, 'System 3.3V', rev V1.0); wiki Seeeduino-XIAO (pin map)", ma=200,
         notes='Fed through a power mux: USB first, the battery below 4.33 V on USB.'),
    'XIAO RP2040': rail('3V3', 'RS3236-3.3YUTDN4', ['5V pin'],
         'Seeed wiki XIAO-RP2040 (pin map); schematic Seeed-Studio-XIAO-RP2040-v1.3.pdf (one sheet)'),
    'XIAO RP2040 Plus': rail('3V3', 'RS3236-3.3YUTDN4', ['Battery pads', '5V pin'],
         "Seeed wiki XIAO-RP2040 (pin map, Plus battery text); schematic XIAO_RP2040-Plus_SCH.pdf (page 4 'System 3.3V', rev V1.0)",
         notes='Fed through a power mux: USB first, the battery below 4.33 V on USB.'),
    'XIAO RP2350': rail('3V3', 'SGM6029CYG/TR', ['Battery pads', '5V pin'],
         "Seeed wiki xiao_rp2350_arduino (pin map); schematic Seeed-Studio-XIAO-RP2350-v1.0.pdf (page 4, sheet '/03 Power', 'BUCK DCDC')"),
    'XIAO RA4M1': rail('3V3', 'SGM6029CYG/TR', ['Battery pads', '5V pin'],
         "Seeed wiki getting_started_xiao_ra4m1 (pin map); schematic XIAO RA4M1 V1.01_SCH_PDF_260114 .pdf.pdf (page 4, block '5V->3.3V')"),
    'XIAO MG24': rail('3V3', 'TPS628438YKAR', ['Battery pads', '5V pin'],
         'Seeed wiki xiao_mg24_getting_started (pin map); schematic XIAO_MGM240S_KICAD_Prj.pdf (page 4; the wiki links it for both MG24 and MG24 Sense)',
         notes="The schematic's 'I max = 1A' is on the inductor, not a rating for the pin, so no current is given."),
    'XIAO MG24 Sense': rail('3V3', 'TPS628438YKAR', ['Battery pads', '5V pin'],
         'Seeed wiki xiao_mg24_getting_started (pin map); schematic XIAO_MGM240S_KICAD_Prj.pdf (page 4; the wiki links it for both MG24 and MG24 Sense)',
         notes="The schematic's 'I max = 1A' is on the inductor, not a rating for the pin, so no current is given."),
    'XIAO nRF52840': rail('3V3', 'SGM2040-3.3YUDH4G/TR', ['Battery pads', '5V pin'],
         "Seeed wiki XIAO_BLE (pin map); schematic 260828_XIAO_nRF52840.pdf (rev V1.2) and Seeed_Studio_XIAO_nRF52840_PDF.pdf (rev V1.1), page 3 'System 3.3V'", ma=250),
    'XIAO nRF52840 Sense': rail('3V3', 'SGM2040-3.3YUDH4G/TR', ['Battery pads', '5V pin'],
         "Seeed wiki XIAO_BLE (pin map); schematic 260828_XIAO_nRF52840.pdf (rev V1.2) and Seeed_Studio_XIAO_nRF52840_PDF.pdf (rev V1.1), page 3 'System 3.3V'", ma=250),
    'XIAO nRF52840 Plus': rail('3V3', '', ['Battery pads', '5V pin'],
         'Seeed wiki XIAO_BLE (pin map). The Plus schematic is only offered as a ZIP (Seeed_Studio_XIAO_nRF52840_Plus_SCH_PCB_v1.1.zip), not read',
         notes='Regulator not checked: the Plus schematic comes only as a ZIP.'),
    'XIAO nRF52840 Sense Plus': rail('3V3', '', ['Battery pads', '5V pin'],
         'Seeed wiki XIAO_BLE (pin map). The Plus schematic is only offered as a ZIP (Seeed_Studio_XIAO_nRF52840_Plus_SCH_PCB_v1.1.zip), not read',
         notes='Regulator not checked: the Plus schematic comes only as a ZIP.'),
    'XIAO nRF54L15': rail('3V3', 'TPS628438YKAR', ['5V pin', 'Battery pads'],
         'Seeed wiki xiao_nrf54l15_sense_getting_started (pin map); schematic 202004629_XIAO_nRF54L15_V1.2_SCH_260605.pdf.pdf (page 4)', ma=600,
         notes='Fed through a power mux: USB first, the battery below 4.33 V on USB.'),
    'XIAO nRF54L15 Sense': rail('3V3', 'TPS628438YKAR', ['5V pin', 'Battery pads'],
         'Seeed wiki xiao_nrf54l15_sense_getting_started (pin map); schematic 202004618_XIAO_nRF54L15_Sense_V1.2_SCH_260605.pdf.pdf (page 4)', ma=600,
         notes='Fed through a power mux: USB first, the battery below 4.33 V on USB.'),
    'XIAO nRF54LM20A': rail('3V3', 'TPS628438YKAR', ['VBUS pin', 'Battery pads'],
         'Seeed wiki xiao_nrf54lm20a_getting_started (pin map); schematic XIAO_nRF54LM20A_Schematic.pdf (page 4)', ma=600,
         notes="Runs from the nPM1300 power chip's system output."),
    'XIAO nRF54LM20A Sense': rail('3V3', 'TPS628438YKAR', ['VBUS pin', 'Battery pads'],
         'Seeed wiki xiao_nrf54lm20a_getting_started (pin map); schematic XIAO_nRF54LM20A_Schematic.pdf (page 4)', ma=600,
         notes="Runs from the nPM1300 power chip's system output."),
    'XIAO STM32C5': rail('3V3', 'TPS628438YKAR', ['Battery pads', '5V pin'],
         "Seeed wiki xiao_stm32c5_getting_started (pin map); schematic Seeed-Studio-XIAO-STM32C5-v1.0.pdf (page 4, 'System 3.3V', image-only PDF read by eye)", ma=600,
         notes='Fed through a power mux: USB first, the battery below 4.33 V on USB. The same rail feeds the CAN transceiver.'),
    'ESP32-DevKitC': rail('J2-1', 'AMS1117-3.3', ['Micro-USB port', '5V pin'],
         'ESP-Dev-Kits user guide, ESP32-DevKitC V4 (Description of Components, Power Supply Options); schematic esp32_devkitc_v4_sch.pdf',
         notes="The 3V3 pin is also one of the board's three power inputs: feed it and the regulator is skipped (use one source only)."),
    'ESP32-DevKitM-1': rail('2', 'SGM2212-3.3XKC3G/TR', ['Micro-USB port', '5V pin'],
         'ESP-Dev-Kits user guide, ESP32-DevKitM-1 (Description of Components, Power Supply Options); schematic SCH_ESP32-DEVKITM-1_V1_20200910A.pdf',
         notes="The 3V3 pin is also one of the board's three power inputs: feed it and the regulator is skipped (use one source only)."),
    'ESP32-PICO-KIT-1': rail('J2-18', 'SGM2205-ADJ', ['Micro-USB port', '5V pin'],
         'ESP-Dev-Kits user guide, ESP32-PICO-KIT-1 (Description of Components, Power Supply Options); schematic SCH_ESP32-PICO-KIT-1_V1_0_20200811A.pdf', ma=800,
         notes="The 3V3 pin is also one of the board's three power inputs: feed it and the regulator is skipped (use one source only)."),
    'ESP32-PICO-DevKitM-2': rail('J2-18', 'SGM2205-ADJ', ['Micro-USB port', '5V pin'],
         'ESP-Dev-Kits user guide, ESP32-PICO-DevKitM-2 (Description of Components, Power Supply Options); schematic SCH_ESP32-PICO-DEVKITM-2_V1_0_20200812A.pdf', ma=800,
         notes="The 3V3 pin is also one of the board's three power inputs: feed it and the regulator is skipped (use one source only)."),
    'ESP32-S2-DevKitC-1': rail('3V3', 'SGM2212-3.3XKC3G/TR', ['USB port', '5V pin'],
         'ESP-Dev-Kits user guide, ESP32-S2-DevKitC-1 (Description of Components, Power Supply Options); schematic SCH_ESP32-S2-DEVKITC-1_V1_20220817.pdf',
         notes="The 3V3 pin is also one of the board's three power inputs: feed it and the regulator is skipped (use one source only)."),
    'ESP32-S3-DevKitC-1': rail('3V3', 'SGM2212-3.3XKC3G/TR', ['USB port', '5V pin'],
         'ESP-Dev-Kits user guide, ESP32-S3-DevKitC-1 v1.1 (Description of Components, Power Supply Options); schematic SCH_ESP32-S3-DevKitC-1_V1.1_20221130.pdf',
         notes="The 3V3 pin is also one of the board's three power inputs: feed it and the regulator is skipped (use one source only)."),
    'ESP8684-DevKitM-1': rail('J1-2', 'SGM2212-3.3XKC3G/TR', ['Micro-USB port', '5V pin'],
         'ESP-Dev-Kits user guide, ESP8684-DevKitM-1 v1.1 (Description of Components, Power Supply Options); schematic esp8684-devkitm-1-schematics_V1.1.pdf',
         notes="The 3V3 pin is also one of the board's three power inputs: feed it and the regulator is skipped (use one source only)."),
    'ESP8684-DevKitC-02': rail('J1-2', 'SGM2212-3.3XKC3G/TR', ['Micro-USB port', '5V pin'],
         'ESP-Dev-Kits user guide, ESP8684-DevKitC-02 v1.0 (Description of Components, Power Supply Options); schematic esp8684-devkitc-02-schematics_V1.0.pdf',
         notes="The 3V3 pin is also one of the board's three power inputs: feed it and the regulator is skipped (use one source only)."),
    'ESP32-C3-DevKitC-02': rail('J1-2', 'SGM2212-3.3XKC3G/TR', ['Micro-USB port', '5V pin'],
         'ESP-Dev-Kits user guide, ESP32-C3-DevKitC-02 (Description of Components, Power Supply Options); schematic SCH_ESP32-C3-DEVKITC-02_V1_1_20210126A.pdf',
         notes="The 3V3 pin is also one of the board's three power inputs: feed it and the regulator is skipped (use one source only)."),
    'ESP32-C3-DevKitM-1': rail('J1-2', 'SGM2212-3.3XKC3G/TR', ['Micro-USB port', '5V pin'],
         'ESP-Dev-Kits user guide, ESP32-C3-DevKitM-1 (Description of Components, Power Supply Options); schematic SCH_ESP32-C3-DEVKITM-1_V1_20200915A.pdf',
         notes="The 3V3 pin is also one of the board's three power inputs: feed it and the regulator is skipped (use one source only)."),
    'ESP32-C5-DevKitC-1': rail('J1-1', 'SY8088AAC', ['USB-C ports', '5V pin'],
         'ESP-Dev-Kits user guide, ESP32-C5-DevKitC-1 v1.2 (Description of Components, Power Supply Options); schematic SCH_ESP32-C5-DevkitC-1_V1.2_20250211.pdf',
         notes="A DC-DC converter, not an LDO. The 3V3 pin is also one of the board's three power inputs: feed it and the regulator is skipped (use one source only)."),
    'ESP32-C6-DevKitC-1': rail('J1-1', 'SGM2212-3.3XKC3G/TR', ['USB-C ports', '5V pin'],
         'ESP-Dev-Kits user guide, ESP32-C6-DevKitC-1 v1.2 (Description of Components, Power Supply Options); schematic esp32-c6-devkitc-1-schematics_v1.4.pdf',
         notes="The 3V3 pin is also one of the board's three power inputs: feed it and the regulator is skipped (use one source only)."),
    'ESP32-C6-DevKitM-1': rail('J1-1', 'SGM2212-3.3XKC3G/TR', ['USB-C ports', '5V pin'],
         'ESP-Dev-Kits user guide, ESP32-C6-DevKitM-1 (Description of Components, Power Supply Options); schematic esp32-c6-devkitm-1-schematics.pdf',
         notes="The 3V3 pin is also one of the board's three power inputs: feed it and the regulator is skipped (use one source only)."),
    'ESP32-C61-DevKitC-1': rail('J1-1', 'SGM2212-3.3XKC3G/TR', ['USB-C ports', '5V pin'],
         'ESP-Dev-Kits user guide, ESP32-C61-DevKitC-1 v2.0 (Description of Components, Power Supply Options); schematic esp32-c61-devkitc-1-schematics_v2.0.pdf',
         notes="The 3V3 pin is also one of the board's three power inputs: feed it and the regulator is skipped (use one source only)."),
    'ESP32-H2-DevKitM-1': rail('J1-1', 'SGM2212-3.3XKC3G/TR', ['USB-C to UART port', '5V pin'],
         'ESP-Dev-Kits user guide, ESP32-H2-DevKitM-1 v1.2 (Description of Components, Power Supply Options); schematic esp32-h2-devkitm-1_v1.3_schematics.pdf',
         notes="The 3V3 pin is also one of the board's three power inputs: feed it and the regulator is skipped (use one source only)."),
    'Raspberry Pi Pico': rail('3V3 (36)', 'RT6150', ['VSYS pin', 'VBUS pin'],
         'Raspberry Pi Pico Datasheet, release 22: 3V3 pin description (Pinout section) and section 4.4 Powerchain', ma=300,
         notes="Raspberry Pi recommends keeping the load under 300 mA; what it can give depends on the chip's own load and VSYS."),
    'Raspberry Pi Pico W': rail('3V3 (36)', 'RT6154', ['VSYS pin', 'VBUS pin'],
         'Raspberry Pi Pico W Datasheet, release 8: 3V3 pin description (Pinout section) and section 3.4 Powerchain', ma=300,
         notes="Raspberry Pi recommends keeping the load under 300 mA; what it can give depends on the chip's own load and VSYS."),
    'Raspberry Pi Pico 2': rail('3V3 (36)', 'RT6150', ['VSYS pin', 'VBUS pin'],
         'Raspberry Pi Pico 2 Datasheet, release 5: 3V3 pin description (Pinout section) and section 5.4 Powerchain', ma=300,
         notes="Raspberry Pi recommends keeping the load under 300 mA; what it can give depends on the chip's own load and VSYS."),
    'Raspberry Pi Pico 2 W': rail('3V3 (36)', 'RT6154', ['VSYS pin', 'VBUS pin'],
         'Raspberry Pi Pico 2 W Datasheet, release 3: 3V3 pin description (Pinout section) and section 3.4 Powerchain', ma=300,
         notes="Raspberry Pi recommends keeping the load under 300 mA; what it can give depends on the chip's own load and VSYS."),
}
