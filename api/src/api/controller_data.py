"""The controller library's built-in entries: MCUs, the modules built on them and the dev boards built on either.

Each table was taken from the maker's own pages on 2026-11-28 and is linked from its entry (`datasheet` names the
document and its version, `datasheet_url` / `url` the copy that was read):

- MCU GPIO features: Espressif's ESP-IDF "GPIO & RTC GPIO" summary tables (v6.1.1, latest for C5 / C61) plus the chip
  datasheets (strapping pins, supply range, LP IO in deep sleep); Nordic's nRF52840 product specification (pin
  assignments, aQFN73); Raspberry Pi's RP2040 / RP2350 pages and pico-sdk board headers. Chips the tracker can't flash
  yet (SAMD21, RA4M1, EFR32MG24, nRF54, STM32C5) list the GPIOs their built-in boards use, with what those boards'
  pages say about them; SAMD21, RA4M1 and STM32C5 get the rest of their GPIOs from their datasheets' pin tables.
- MCU features (peripherals, how many, which pins, deep sleep) and per-GPIO options: chip_features/<mcu>.json, read
  from the makers' datasheets on 2026-12-03, the pick-a-few pin tables spot-checked on 2026-12-04 (with_features()).
- Module pads: the module datasheets' "Pin Definitions" tables.
- Dev boards: the Seeed Studio wiki pin maps (text tables), Espressif's esp-dev-kits user guides (header tables) and
  Raspberry Pi's Pico datasheets.
- Voltages (an MCU's `io`, a board's `rails`): controller_volts, read on 2026-12-13, each with its own `source`.

Only what those pages say is in here. Where a page leaves something out (a battery range, whether a USB port needs
VBUS), the field is left out rather than guessed.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .controller_volts import IO, RAILS

# a pin label on the board -> the default bus function it marks
_LABEL_DEFAULT = {"SDA": "i2c_sda", "SCL": "i2c_scl", "TX": "uart_tx", "RX": "uart_rx", "SCK": "spi_sck",
                  "MISO": "spi_miso", "MOSI": "spi_mosi", "CS": "spi_cs", "USB_D+": "usb_dp", "USB_D-": "usb_dm"}


def gpios(text: str) -> list[dict]:
    """MCU GPIOs from lines "NAME features | adc channel | notes" (features from controllers.CAN)."""
    out = []
    for ln in text.strip().splitlines():
        parts = [p.strip() for p in ln.split("|")]
        name, *can = parts[0].split()
        g: dict = {"name": name}
        if can:
            g["can"] = can
        if len(parts) > 1 and parts[1] not in ("", "-"):
            g["adc"] = parts[1]
        if len(parts) > 2 and parts[2]:
            g["notes"] = parts[2]
        out.append(g)
    return out


def pins(text: str) -> list[dict]:
    """Board pins from lines "PIN GPIO labels | notes" (GPIO "-" for power, ground and reset). Labels such as SDA or
    MISO also give the pin's default bus function."""
    out = []
    for ln in text.strip().splitlines():
        if not ln.strip():
            continue
        main, _, notes = ln.partition("|")
        pin, gpio, *labels = main.split()
        p: dict = {"pin": pin}
        if gpio != "-":
            p["gpio"] = gpio
        if labels:
            p["label"] = " ".join(labels)
            d = [_LABEL_DEFAULT[x] for x in labels if x in _LABEL_DEFAULT]
            if d:
                p["default"] = list(dict.fromkeys(d))
        if notes.strip():
            p["notes"] = notes.strip()
        out.append(p)
    return out


def pads(text: str) -> list[dict]:
    """Module pads from "number:GPIOn" pairs, e.g. "4:4 5:5" (pad 4 = GPIO4)."""
    return [{"pin": n, "gpio": f"GPIO{g}"} for n, g in (x.split(":") for x in text.split())]


def mcu(name: str, vendor: str, family: str, flash_family: str | None, core: str, gpio_text: str, *,
        mv: tuple[int, int] | None, datasheet: str, datasheet_url: str, url: str = "", notes: str = "") -> dict:
    return {"kind": "mcu", "name": name, "vendor": vendor, "family": family, "flash_family": flash_family,
            "core": core, **({"voltage": {"min_mv": mv[0], "max_mv": mv[1]}} if mv else {}),
            "gpios": gpios(gpio_text), "datasheet": datasheet, "datasheet_url": datasheet_url,
            **({"url": url} if url else {}), **({"notes": notes} if notes else {})}


def module(name: str, based_on: str, pad_text: str, *, mv: tuple[int, int] | None, datasheet: str,
           datasheet_url: str, memory: str = "", notes: str = "", vendor: str = "Espressif") -> dict:
    return {"kind": "module", "name": name, "vendor": vendor, "based_on": based_on,
            **({"voltage": {"min_mv": mv[0], "max_mv": mv[1]}} if mv else {}), **({"memory": memory} if memory else {}),
            "pins": pads(pad_text) if pad_text else [], "datasheet": datasheet, "datasheet_url": datasheet_url,
            **({"notes": notes} if notes else {})}


def power(name: str, pin: str = "", lo: int | None = None, hi: int | None = None, charger: bool = False,
          notes: str = "") -> dict:
    return {"name": name, **({"pin": pin} if pin else {}), **({"min_mv": lo} if lo is not None else {}),
            **({"max_mv": hi} if hi is not None else {}), **({"charger": True} if charger else {}),
            **({"notes": notes} if notes else {})}


def usb(connector: str, kind: str, bridge: str = "", needs_vbus: bool | None = None, notes: str = "") -> dict:
    return {"connector": connector, "kind": kind, **({"bridge": bridge} if bridge else {}),
            **({"needs_vbus": needs_vbus} if needs_vbus is not None else {}), **({"notes": notes} if notes else {})}


def part(name: str, gpio: str = "", chip: str = "", bus: str = "", address: int | None = None, notes: str = "") -> dict:
    return {"name": name, **({"gpio": gpio.split()} if gpio else {}), **({"chip": chip} if chip else {}),
            **({"bus": bus} if bus else {}), **({"address": address} if address is not None else {}),
            **({"notes": notes} if notes else {})}


def board(name: str, vendor: str, based_on: str, pin_text: str, *, power_inputs: list[dict], usb_ports: list[dict],
          onboard: list[dict], url: str, doc: str, default_power: str | None = None, footprint: str = "",
          notes: str = "", layout: dict | None = None) -> dict:
    """A dev board; `url` is the maker's pinout page that was read, `doc` its title. `layout`: only for a board whose
    pins don't fit its footprint's layout by name (footprints.py)."""
    return {"kind": "board", "name": name, "vendor": vendor, "based_on": based_on,
            **({"footprint": footprint} if footprint else {}), **({"layout": layout} if layout else {}),
            "pins": pins(pin_text), "power_inputs": power_inputs,
            "usb": usb_ports, **({"flash": {"default_power": default_power}} if default_power else {}),
            "onboard": onboard, "url": url, "datasheet": doc, "datasheet_url": url, **({"notes": notes} if notes else {})}


# MCUs ---------------------------------------------------------------------------------------------------------------
_IDF = "https://docs.espressif.com/projects/esp-idf/en/stable/{}/api-reference/peripherals/gpio.html"
_IDF_LATEST = "https://docs.espressif.com/projects/esp-idf/en/latest/{}/api-reference/peripherals/gpio.html"
_DS = "https://documentation.espressif.com/{}_datasheet_en.pdf"

MCUS: list[dict] = [
    mcu("ESP32", "Espressif", "esp32", "esp32", "Xtensa LX6, dual core, 240 MHz, Wi-Fi + Bluetooth", """
GPIO0 pwm adc touch wake strap | ADC2_CH1 | RTC_GPIO11, TOUCH1, boot mode
GPIO1 pwm | - | U0TXD
GPIO2 pwm adc touch wake strap | ADC2_CH2 | RTC_GPIO12, TOUCH2, boot mode
GPIO3 pwm | - | U0RXD
GPIO4 pwm adc touch wake | ADC2_CH0 | RTC_GPIO10, TOUCH0
GPIO5 pwm strap | - | strapping (SDIO timing)
GPIO6 pwm flash | - | SPI flash
GPIO7 pwm flash | - | SPI flash
GPIO8 pwm flash | - | SPI flash
GPIO9 pwm flash | - | SPI flash
GPIO10 pwm flash | - | SPI flash
GPIO11 pwm flash | - | SPI flash
GPIO12 pwm adc touch wake jtag strap | ADC2_CH5 | RTC_GPIO15, TOUCH5, MTDI (flash voltage strapping)
GPIO13 pwm adc touch wake jtag | ADC2_CH4 | RTC_GPIO14, TOUCH4, MTCK
GPIO14 pwm adc touch wake jtag | ADC2_CH6 | RTC_GPIO16, TOUCH6, MTMS
GPIO15 pwm adc touch wake jtag strap | ADC2_CH3 | RTC_GPIO13, TOUCH3, MTDO
GPIO16 pwm | - | PSRAM on WROVER parts, free on WROOM
GPIO17 pwm | - | PSRAM on WROVER parts, free on WROOM
GPIO18 pwm
GPIO19 pwm
GPIO20 pwm | - | only on ESP32-PICO-V3 / PICO-MINI-02
GPIO21 pwm
GPIO22 pwm
GPIO23 pwm
GPIO25 pwm adc dac wake | ADC2_CH8 | RTC_GPIO6, DAC1
GPIO26 pwm adc dac wake | ADC2_CH9 | RTC_GPIO7, DAC2
GPIO27 pwm adc touch wake | ADC2_CH7 | RTC_GPIO17, TOUCH7
GPIO32 pwm adc touch wake xtal | ADC1_CH4 | RTC_GPIO9, TOUCH9, XTAL_32K_P
GPIO33 pwm adc touch wake xtal | ADC1_CH5 | RTC_GPIO8, TOUCH8, XTAL_32K_N
GPIO34 adc wake input_only | ADC1_CH6 | RTC_GPIO4, input only, no pull-up/down
GPIO35 adc wake input_only | ADC1_CH7 | RTC_GPIO5, input only, no pull-up/down
GPIO36 adc wake input_only | ADC1_CH0 | RTC_GPIO0, SENSOR_VP, input only
GPIO37 adc wake input_only | ADC1_CH1 | RTC_GPIO1, input only
GPIO38 adc wake input_only | ADC1_CH2 | RTC_GPIO2, input only
GPIO39 adc wake input_only | ADC1_CH3 | RTC_GPIO3, SENSOR_VN, input only
""", mv=(2300, 3600), datasheet="ESP32 Series Datasheet v5.3; ESP-IDF GPIO summary v6.1.1",
        datasheet_url=_DS.format("esp32"), url=_IDF.format("esp32"),
        notes="ADC2 can't be used while Wi-Fi is on. Deep-sleep wake (ext0/ext1) on the RTC GPIOs. Supply: VDD3P3 "
              "2.3–3.6 V (VDD3P3_CPU from 1.8 V); modules want 3.0–3.6 V."),
    mcu("ESP32-S2", "Espressif", "esp32", "esp32", "Xtensa LX7, single core, 240 MHz, Wi-Fi", """
GPIO0 pwm wake strap | - | RTC_GPIO0, boot mode
GPIO1 pwm adc touch wake | ADC1_CH0 | RTC_GPIO1, TOUCH1
GPIO2 pwm adc touch wake | ADC1_CH1 | RTC_GPIO2, TOUCH2
GPIO3 pwm adc touch wake | ADC1_CH2 | RTC_GPIO3, TOUCH3
GPIO4 pwm adc touch wake | ADC1_CH3 | RTC_GPIO4, TOUCH4
GPIO5 pwm adc touch wake | ADC1_CH4 | RTC_GPIO5, TOUCH5
GPIO6 pwm adc touch wake | ADC1_CH5 | RTC_GPIO6, TOUCH6
GPIO7 pwm adc touch wake | ADC1_CH6 | RTC_GPIO7, TOUCH7
GPIO8 pwm adc touch wake | ADC1_CH7 | RTC_GPIO8, TOUCH8
GPIO9 pwm adc touch wake | ADC1_CH8 | RTC_GPIO9, TOUCH9
GPIO10 pwm adc touch wake | ADC1_CH9 | RTC_GPIO10, TOUCH10
GPIO11 pwm adc touch wake | ADC2_CH0 | RTC_GPIO11, TOUCH11
GPIO12 pwm adc touch wake | ADC2_CH1 | RTC_GPIO12, TOUCH12
GPIO13 pwm adc touch wake | ADC2_CH2 | RTC_GPIO13, TOUCH13
GPIO14 pwm adc touch wake | ADC2_CH3 | RTC_GPIO14, TOUCH14
GPIO15 pwm adc wake xtal | ADC2_CH4 | RTC_GPIO15, XTAL_32K_P
GPIO16 pwm adc wake xtal | ADC2_CH5 | RTC_GPIO16, XTAL_32K_N
GPIO17 pwm adc dac wake | ADC2_CH6 | RTC_GPIO17, DAC1
GPIO18 pwm adc dac wake | ADC2_CH7 | RTC_GPIO18, DAC2
GPIO19 pwm adc wake usb | ADC2_CH8 | RTC_GPIO19, USB D-
GPIO20 pwm adc wake usb | ADC2_CH9 | RTC_GPIO20, USB D+
GPIO21 pwm wake | - | RTC_GPIO21
GPIO26 pwm flash | - | SPI flash / PSRAM
GPIO27 pwm flash | - | SPI flash
GPIO28 pwm flash | - | SPI flash
GPIO29 pwm flash | - | SPI flash
GPIO30 pwm flash | - | SPI flash
GPIO31 pwm flash | - | SPI flash
GPIO32 pwm flash | - | SPI flash
GPIO33 pwm | - | SPIIO4 (octal flash/PSRAM)
GPIO34 pwm | - | SPIIO5 (octal flash/PSRAM)
GPIO35 pwm | - | SPIIO6 (octal flash/PSRAM)
GPIO36 pwm | - | SPIIO7 (octal flash/PSRAM)
GPIO37 pwm | - | SPIDQS (octal flash/PSRAM)
GPIO38 pwm
GPIO39 pwm jtag | - | MTCK
GPIO40 pwm jtag | - | MTDO
GPIO41 pwm jtag | - | MTDI
GPIO42 pwm jtag | - | MTMS
GPIO43 pwm | - | U0TXD
GPIO44 pwm | - | U0RXD
GPIO45 pwm strap | - | VDD_SPI voltage
GPIO46 input_only strap | - | boot mode, input only, fixed pull-down
""", mv=(3000, 3600), datasheet="ESP32-S2 Series Datasheet v1.9; ESP-IDF GPIO summary v6.1.1",
        datasheet_url=_DS.format("esp32-s2"), url=_IDF.format("esp32s2"),
        notes="Deep-sleep wake (ext0/ext1) on RTC GPIO0-21. Native USB OTG (full speed) on GPIO19/20."),
    mcu("ESP32-S3", "Espressif", "esp32", "esp32", "Xtensa LX7, dual core, 240 MHz, Wi-Fi + Bluetooth LE", """
GPIO0 pwm wake strap | - | RTC_GPIO0, boot mode
GPIO1 pwm adc touch wake | ADC1_CH0 | RTC_GPIO1, TOUCH1
GPIO2 pwm adc touch wake | ADC1_CH1 | RTC_GPIO2, TOUCH2
GPIO3 pwm adc touch wake strap | ADC1_CH2 | RTC_GPIO3, TOUCH3, JTAG source
GPIO4 pwm adc touch wake | ADC1_CH3 | RTC_GPIO4, TOUCH4
GPIO5 pwm adc touch wake | ADC1_CH4 | RTC_GPIO5, TOUCH5
GPIO6 pwm adc touch wake | ADC1_CH5 | RTC_GPIO6, TOUCH6
GPIO7 pwm adc touch wake | ADC1_CH6 | RTC_GPIO7, TOUCH7
GPIO8 pwm adc touch wake | ADC1_CH7 | RTC_GPIO8, TOUCH8
GPIO9 pwm adc touch wake | ADC1_CH8 | RTC_GPIO9, TOUCH9
GPIO10 pwm adc touch wake | ADC1_CH9 | RTC_GPIO10, TOUCH10
GPIO11 pwm adc touch wake | ADC2_CH0 | RTC_GPIO11, TOUCH11
GPIO12 pwm adc touch wake | ADC2_CH1 | RTC_GPIO12, TOUCH12
GPIO13 pwm adc touch wake | ADC2_CH2 | RTC_GPIO13, TOUCH13
GPIO14 pwm adc touch wake | ADC2_CH3 | RTC_GPIO14, TOUCH14
GPIO15 pwm adc wake xtal | ADC2_CH4 | RTC_GPIO15, XTAL_32K_P
GPIO16 pwm adc wake xtal | ADC2_CH5 | RTC_GPIO16, XTAL_32K_N
GPIO17 pwm adc wake | ADC2_CH6 | RTC_GPIO17
GPIO18 pwm adc wake | ADC2_CH7 | RTC_GPIO18
GPIO19 pwm adc wake usb jtag | ADC2_CH8 | RTC_GPIO19, USB D- (USB Serial/JTAG)
GPIO20 pwm adc wake usb jtag | ADC2_CH9 | RTC_GPIO20, USB D+ (USB Serial/JTAG)
GPIO21 pwm wake | - | RTC_GPIO21
GPIO26 pwm flash | - | SPI flash / PSRAM
GPIO27 pwm flash | - | SPI flash
GPIO28 pwm flash | - | SPI flash
GPIO29 pwm flash | - | SPI flash
GPIO30 pwm flash | - | SPI flash
GPIO31 pwm flash | - | SPI flash
GPIO32 pwm flash | - | SPI flash
GPIO33 pwm flash | - | octal flash/PSRAM on R8 / R8V parts
GPIO34 pwm flash | - | octal flash/PSRAM on R8 / R8V parts
GPIO35 pwm flash | - | octal flash/PSRAM on R8 / R8V parts
GPIO36 pwm flash | - | octal flash/PSRAM on R8 / R8V parts
GPIO37 pwm flash | - | octal flash/PSRAM on R8 / R8V parts
GPIO38 pwm
GPIO39 pwm jtag | - | MTCK
GPIO40 pwm jtag | - | MTDO
GPIO41 pwm jtag | - | MTDI
GPIO42 pwm jtag | - | MTMS
GPIO43 pwm | - | U0TXD
GPIO44 pwm | - | U0RXD
GPIO45 pwm strap | - | VDD_SPI voltage
GPIO46 pwm strap | - | boot mode
GPIO47 pwm | - | SPICLK_P
GPIO48 pwm | - | SPICLK_N
""", mv=(3000, 3600), datasheet="ESP32-S3 Series Datasheet v2.2; ESP-IDF GPIO summary v6.1.1",
        datasheet_url=_DS.format("esp32-s3"), url=_IDF.format("esp32s3"),
        notes="Deep-sleep wake (ext0/ext1) on RTC GPIO0-21. USB Serial/JTAG and USB OTG on GPIO19/20."),
    mcu("ESP32-C2", "Espressif", "esp32", "esp32", "RISC-V, single core, 120 MHz, Wi-Fi + Bluetooth LE (sold as ESP8684)", """
GPIO0 pwm adc wake | ADC1_CH0 | RTC
GPIO1 pwm adc wake | ADC1_CH1 | RTC
GPIO2 pwm adc wake | ADC1_CH2 | RTC
GPIO3 pwm adc wake | ADC1_CH3 | RTC
GPIO4 pwm adc wake jtag | ADC1_CH4 | RTC, MTMS
GPIO5 pwm wake jtag | - | RTC, MTDI
GPIO6 pwm jtag | - | MTCK
GPIO7 pwm jtag | - | MTDO
GPIO8 pwm strap | - | boot mode
GPIO9 pwm strap | - | boot mode
GPIO10 pwm
GPIO11 pwm flash | - | SPI flash
GPIO12 pwm flash | - | SPI flash
GPIO13 pwm flash | - | SPI flash
GPIO14 pwm flash | - | SPI flash
GPIO15 pwm flash | - | SPI flash
GPIO16 pwm flash | - | SPI flash
GPIO17 pwm flash | - | SPI flash
GPIO18 pwm
GPIO19 pwm | - | U0RXD
GPIO20 pwm | - | U0TXD
""", mv=(3000, 3600), datasheet="ESP8684 Series Datasheet v2.3; ESP-IDF GPIO summary v6.1.1",
        datasheet_url=_DS.format("esp8684"), url=_IDF.format("esp32c2"),
        notes="GPIO0-5 wake from deep sleep. No native USB: flashing goes through UART0."),
    mcu("ESP32-C3", "Espressif", "esp32", "esp32", "RISC-V, single core, 160 MHz, Wi-Fi + Bluetooth LE", """
GPIO0 pwm adc wake xtal | ADC1_CH0 | RTC, XTAL_32K_P
GPIO1 pwm adc wake xtal | ADC1_CH1 | RTC, XTAL_32K_N
GPIO2 pwm adc wake strap | ADC1_CH2 | RTC, boot mode
GPIO3 pwm adc wake | ADC1_CH3 | RTC
GPIO4 pwm adc wake jtag | ADC1_CH4 | RTC, MTMS
GPIO5 pwm adc wake jtag | ADC2_CH0 | RTC, MTDI
GPIO6 pwm jtag | - | MTCK
GPIO7 pwm jtag | - | MTDO
GPIO8 pwm strap | - | boot mode
GPIO9 pwm strap | - | boot mode
GPIO10 pwm
GPIO11 pwm | - | VDD_SPI
GPIO12 pwm flash | - | SPI flash
GPIO13 pwm flash | - | SPI flash
GPIO14 pwm flash | - | SPI flash
GPIO15 pwm flash | - | SPI flash
GPIO16 pwm flash | - | SPI flash
GPIO17 pwm flash | - | SPI flash
GPIO18 pwm usb jtag | - | USB D- (USB Serial/JTAG)
GPIO19 pwm usb jtag | - | USB D+ (USB Serial/JTAG)
GPIO20 pwm | - | U0RXD
GPIO21 pwm | - | U0TXD
""", mv=(3000, 3600), datasheet="ESP32-C3 Series Datasheet v2.5; ESP-IDF GPIO summary v6.1.1",
        datasheet_url=_DS.format("esp32-c3"), url=_IDF.format("esp32c3"),
        notes="GPIO0-5 wake from deep sleep. USB Serial/JTAG on GPIO18/19."),
    mcu("ESP32-C5", "Espressif", "esp32", "esp32", "RISC-V, single core, 240 MHz, dual-band Wi-Fi 6 + Bluetooth LE + 802.15.4", """
GPIO0 pwm wake xtal | - | LP_GPIO0, XTAL_32K_P
GPIO1 pwm adc wake xtal | ADC1_CH0 | LP_GPIO1, XTAL_32K_N
GPIO2 pwm adc wake jtag strap | ADC1_CH1 | LP_GPIO2, MTMS
GPIO3 pwm adc wake jtag strap | ADC1_CH2 | LP_GPIO3, MTDI
GPIO4 pwm adc wake jtag | ADC1_CH3 | LP_GPIO4, MTCK
GPIO5 pwm adc wake jtag | ADC1_CH4 | LP_GPIO5, MTDO
GPIO6 pwm adc wake | ADC1_CH5 | LP_GPIO6
GPIO7 pwm strap | - | strapping
GPIO8 pwm
GPIO9 pwm
GPIO10 pwm
GPIO11 pwm | - | U0TXD
GPIO12 pwm | - | U0RXD
GPIO13 pwm usb jtag | - | USB D- (USB Serial/JTAG)
GPIO14 pwm usb jtag | - | USB D+ (USB Serial/JTAG)
GPIO15 pwm | - | PSRAM chip select on parts with PSRAM
GPIO16 pwm flash | - | SPI flash / PSRAM
GPIO17 pwm flash | - | SPI flash / PSRAM
GPIO18 pwm flash | - | SPI flash / PSRAM
GPIO19 pwm flash | - | SPI flash / PSRAM
GPIO20 pwm flash | - | SPI flash / PSRAM
GPIO21 pwm flash | - | SPI flash / PSRAM
GPIO22 pwm flash | - | SPI flash / PSRAM
GPIO23 pwm
GPIO24 pwm
GPIO25 pwm strap | - | boot mode
GPIO26 pwm strap | - | strapping
GPIO27 pwm strap | - | strapping
GPIO28 pwm strap | - | boot mode
""", mv=(3000, 3600), datasheet="ESP32-C5 Series Datasheet v1.5; ESP-IDF GPIO summary (latest)",
        datasheet_url=_DS.format("esp32-c5"), url=_IDF_LATEST.format("esp32c5"),
        notes="The LP IO pins (LP_GPIO0-6) are powered in deep sleep and can wake the chip (datasheet 2.3.2)."),
    mcu("ESP32-C6", "Espressif", "esp32", "esp32", "RISC-V, 160 MHz + LP core, Wi-Fi 6 + Bluetooth LE + 802.15.4", """
GPIO0 pwm adc wake xtal | ADC1_CH0 | LP_GPIO0, XTAL_32K_P
GPIO1 pwm adc wake xtal | ADC1_CH1 | LP_GPIO1, XTAL_32K_N
GPIO2 pwm adc wake | ADC1_CH2 | LP_GPIO2
GPIO3 pwm adc wake | ADC1_CH3 | LP_GPIO3
GPIO4 pwm adc wake jtag strap | ADC1_CH4 | LP_GPIO4, MTMS
GPIO5 pwm adc wake jtag strap | ADC1_CH5 | LP_GPIO5, MTDI
GPIO6 pwm adc wake jtag | ADC1_CH6 | LP_GPIO6, MTCK
GPIO7 pwm wake jtag | - | LP_GPIO7, MTDO
GPIO8 pwm strap | - | boot mode
GPIO9 pwm strap | - | boot mode
GPIO10 pwm
GPIO11 pwm
GPIO12 pwm usb jtag | - | USB D- (USB Serial/JTAG)
GPIO13 pwm usb jtag | - | USB D+ (USB Serial/JTAG)
GPIO14 pwm | - | not led out without in-package flash
GPIO15 pwm strap | - | JTAG source
GPIO16 pwm | - | U0TXD
GPIO17 pwm | - | U0RXD
GPIO18 pwm | - | SDIO_CMD
GPIO19 pwm | - | SDIO_CLK
GPIO20 pwm | - | SDIO_DATA0
GPIO21 pwm | - | SDIO_DATA1
GPIO22 pwm | - | SDIO_DATA2
GPIO23 pwm | - | SDIO_DATA3
GPIO24 pwm flash | - | SPI flash
GPIO25 pwm flash | - | SPI flash
GPIO26 pwm flash | - | SPI flash
GPIO27 pwm flash | - | SPI flash
GPIO28 pwm flash | - | SPI flash
GPIO29 pwm flash | - | SPI flash
GPIO30 pwm flash | - | SPI flash
""", mv=(3000, 3600), datasheet="ESP32-C6 Series Datasheet v1.6; ESP-IDF GPIO summary and sleep modes v6.1.1",
        datasheet_url=_DS.format("esp32-c6"), url=_IDF.format("esp32c6"),
        notes="Only the LP GPIOs (GPIO0-7) wake the chip from deep sleep (ext1). USB Serial/JTAG on GPIO12/13 works "
              "without VBUS."),
    mcu("ESP32-C61", "Espressif", "esp32", "esp32", "RISC-V, single core, 160 MHz, Wi-Fi 6 + Bluetooth LE", """
GPIO0 pwm wake xtal | - | LP_GPIO0, XTAL_32K_P
GPIO1 pwm adc wake xtal | ADC1_CH0 | LP_GPIO1, XTAL_32K_N
GPIO2 pwm wake | - | LP_GPIO2
GPIO3 pwm adc wake jtag strap | ADC1_CH1 | LP_GPIO3, MTMS
GPIO4 pwm adc wake jtag strap | ADC1_CH2 | LP_GPIO4, MTDI
GPIO5 pwm adc wake jtag | ADC1_CH3 | LP_GPIO5, MTCK
GPIO6 pwm wake jtag | - | LP_GPIO6, MTDO
GPIO7 pwm strap | - | strapping
GPIO8 pwm strap | - | boot mode
GPIO9 pwm strap | - | boot mode
GPIO10 pwm | - | U0RXD
GPIO11 pwm | - | U0TXD
GPIO12 pwm usb jtag | - | USB D- (USB Serial/JTAG)
GPIO13 pwm usb jtag | - | USB D+ (USB Serial/JTAG)
GPIO14 pwm flash | - | SPI flash / PSRAM (SPICS1)
GPIO15 pwm flash | - | SPI flash
GPIO16 pwm flash | - | SPI flash
GPIO17 pwm flash | - | SPI flash
GPIO18 pwm
GPIO19 pwm flash | - | SPI flash
GPIO20 pwm flash | - | SPI flash
GPIO21 pwm flash | - | SPI flash
GPIO22 pwm | - | SDIO_DATA2
GPIO23 pwm | - | SDIO_DATA3
GPIO24 pwm
GPIO25 pwm | - | SDIO_CMD
GPIO26 pwm | - | SDIO_CLK
GPIO27 pwm | - | SDIO_DATA0
GPIO28 pwm | - | SDIO_DATA1
GPIO29 pwm
""", mv=(3000, 3600), datasheet="ESP32-C61 Series Datasheet v2.2; ESP-IDF GPIO summary (latest)",
        datasheet_url=_DS.format("esp32-c61"), url=_IDF_LATEST.format("esp32c61"),
        notes="The LP IO pins (LP_GPIO0-6) are powered in deep sleep and can wake the chip (datasheet LP IO MUX)."),
    mcu("ESP32-H2", "Espressif", "esp32", "esp32", "RISC-V, single core, 96 MHz, Bluetooth LE + 802.15.4 (no Wi-Fi)", """
GPIO0 pwm
GPIO1 pwm adc | ADC1_CH0
GPIO2 pwm adc jtag | ADC1_CH1 | MTMS
GPIO3 pwm adc jtag | ADC1_CH2 | MTDO
GPIO4 pwm adc jtag | ADC1_CH3 | MTCK
GPIO5 pwm adc jtag | ADC1_CH4 | MTDI
GPIO6 pwm
GPIO7 pwm | - | RTC, not led out
GPIO8 pwm wake strap | - | RTC, boot mode
GPIO9 pwm wake strap | - | RTC, boot mode
GPIO10 pwm wake | - | RTC, analog comparator reference
GPIO11 pwm wake | - | RTC, analog comparator input
GPIO12 pwm wake | - | RTC
GPIO13 pwm wake xtal | - | RTC, XTAL_32K_P
GPIO14 pwm wake xtal | - | RTC, XTAL_32K_N
GPIO15 pwm flash | - | SPI flash
GPIO16 pwm flash | - | SPI flash
GPIO17 pwm flash | - | SPI flash
GPIO18 pwm flash | - | SPI flash
GPIO19 pwm flash | - | SPI flash
GPIO20 pwm flash | - | SPI flash
GPIO21 pwm flash | - | SPI flash
GPIO22 pwm
GPIO23 pwm | - | U0RXD
GPIO24 pwm | - | U0TXD
GPIO25 pwm strap | - | strapping
GPIO26 pwm usb jtag | - | USB D- (USB Serial/JTAG)
GPIO27 pwm usb jtag | - | USB D+ (USB Serial/JTAG)
""", mv=(3000, 3600), datasheet="ESP32-H2 Series Datasheet v1.3; ESP-IDF GPIO summary v6.1.1",
        datasheet_url=_DS.format("esp32-h2"), url=_IDF.format("esp32h2"),
        notes="GPIO8-14 wake from deep sleep (GPIO7 isn't led out)."),
]


def _range(prefix: str, a: int, b: int, can: str) -> str:
    return "\n".join(f"{prefix}{i} {can}" for i in range(a, b + 1))


_RP_ADC = """
GPIO26 pwm wake adc | ADC0
GPIO27 pwm wake adc | ADC1
GPIO28 pwm wake adc | ADC2
GPIO29 pwm wake adc | ADC3"""
_NRF52840 = "https://docs.nordicsemi.com/bundle/ps_nrf52840/page/pin.html"
_FULL_TABLE = ("Every GPIO of the chip, from the datasheet's pin table ({}); what the XIAO's pins say about them is in "
               "the notes. The tracker can't flash this chip yet.")
_NO_TABLE = ("Only the GPIOs the built-in boards use are listed, with what those boards' pages say about them; the full "
             "pin table isn't in the library yet. The tracker can't flash this chip yet.")

MCUS += [
    mcu("RP2040", "Raspberry Pi", "rp2", "rp2", "Arm Cortex-M0+, dual core, 133 MHz, USB 1.1",
        _range("GPIO", 0, 25, "pwm wake") + _RP_ADC, mv=None,
        datasheet="RP2040 Datasheet (release 13); Raspberry Pi microcontroller documentation; pico-sdk board headers",
        datasheet_url="https://datasheets.raspberrypi.com/rp2040/rp2040-datasheet.pdf",
        url="https://www.raspberrypi.com/documentation/microcontrollers/silicon.html",
        notes="30 GPIOs, 4 of them analogue inputs (GPIO26-29 = ADC0-3). Every GPIO can be a PWM output and can wake "
              "the chip from DORMANT. USB and SWD have their own pins."),
    mcu("RP2350", "Raspberry Pi", "rp2", "rp2", "Arm Cortex-M33 or Hazard3 RISC-V, dual core, 150 MHz, USB 1.1",
        _range("GPIO", 0, 25, "pwm wake") + _RP_ADC, mv=None,
        datasheet="RP2350 Datasheet (release 9); Raspberry Pi microcontroller documentation; pico-sdk board headers",
        datasheet_url="https://datasheets.raspberrypi.com/rp2350/rp2350-datasheet.pdf",
        url="https://www.raspberrypi.com/documentation/microcontrollers/silicon.html",
        notes="The RP2350A (QFN-60, 30 GPIOs, ADC on GPIO26-29), as on the XIAO RP2350 and Pico 2. The RP2350B "
              "(QFN-80, 48 GPIOs) isn't in the library yet."),
    mcu("nRF52840", "Nordic Semiconductor", "nrf52", None, "Arm Cortex-M4F, 64 MHz, Bluetooth LE + 802.15.4, USB", """
P0.00 pwm wake xtal | - | XL1 (32.768 kHz crystal)
P0.01 pwm wake xtal | - | XL2 (32.768 kHz crystal)
P0.02 pwm wake adc | AIN0 | low frequency I/O only
P0.03 pwm wake adc | AIN1 | low frequency I/O only
P0.04 pwm wake adc | AIN2
P0.05 pwm wake adc | AIN3
P0.06 pwm wake
P0.07 pwm wake | - | TRACECLK
P0.08 pwm wake
P0.09 pwm wake nfc | - | NFC1, low frequency I/O only
P0.10 pwm wake nfc | - | NFC2, low frequency I/O only
P0.11 pwm wake | - | TRACEDATA2
P0.12 pwm wake | - | TRACEDATA1
""" + "\n".join(f"P0.{i} pwm wake" for i in range(13, 18)) + """
P0.18 pwm wake reset | - | nRESET (configurable), QSPI CSN
P0.19 pwm wake | - | QSPI SCK
P0.20 pwm wake
P0.21 pwm wake | - | QSPI
P0.22 pwm wake | - | QSPI
P0.23 pwm wake | - | QSPI
P0.24 pwm wake
P0.25 pwm wake
P0.26 pwm wake
P0.27 pwm wake
P0.28 pwm wake adc | AIN4 | low frequency I/O only
P0.29 pwm wake adc | AIN5 | low frequency I/O only
P0.30 pwm wake adc | AIN6 | low frequency I/O only
P0.31 pwm wake adc | AIN7 | low frequency I/O only
P1.00 pwm wake | - | TRACEDATA0 / SWO, QSPI
""" + "\n".join(f"P1.0{i} pwm wake | - | low frequency I/O only" for i in range(1, 8)) + """
P1.08 pwm wake
P1.09 pwm wake | - | TRACEDATA3
""" + "\n".join(f"P1.{i} pwm wake | - | low frequency I/O only" for i in range(10, 16)),
        mv=(1700, 3600), datasheet="nRF52840 Product Specification: pin assignments (aQFN73), GPIO, recommended "
                                   "operating conditions", datasheet_url=_NRF52840,
        notes="VDD 1.7–3.6 V; VDDH 2.5–5.5 V; the USB needs VBUS (4.35–5.5 V). Any pin can be mapped to a peripheral, "
              "and every pin can wake the chip from System OFF (GPIO DETECT). SWDIO / SWDCLK have their own pins. "
              "The tracker can't flash this chip yet."),
    mcu("nRF54L15", "Nordic Semiconductor", "nrf54", None, "Arm Cortex-M33, 128 MHz, Bluetooth LE + 802.15.4, no USB", """
P0.00 | - | user button on XIAO nRF54L15
P0.03
P0.04
P1.02 nfc | - | NFC1
P1.03 nfc | - | NFC2
P1.04 adc | AIN0
P1.05 adc | AIN1
P1.06 adc | AIN2
P1.07 adc | AIN3
P1.10
P1.11
P1.14 adc | AIN7
P2.00
P2.01
P2.02
P2.03
P2.04
P2.05
P2.06
P2.07
P2.08
P2.09
P2.10
""", mv=None, datasheet="nRF54L15 Datasheet v1.0 (features, in part); Seeed Studio XIAO nRF54L15(Sense) pin map",
        datasheet_url="https://docs.nordicsemi.com/bundle/ps_nrf54l15/page/keyfeatures_html5.html",
        url="https://wiki.seeedstudio.com/xiao_nrf54l15_sense_getting_started/", notes=_NO_TABLE),
    mcu("nRF54LM20A", "Nordic Semiconductor", "nrf54", None, "Arm Cortex-M33, 128 MHz, Bluetooth LE + 802.15.4, USB", """
P0.04 | - | GRTC
P0.05 | - | GRTC
P0.06
P0.07
P0.08
P0.09
P1.00 adc | AIN0
P1.01 nfc | - | NFC
P1.02 nfc | - | NFC
P1.03 adc | AIN7
P1.04
P1.05
P1.06
P1.07
P1.08
P1.09
P1.13
P1.14
P1.17
P1.18
P1.22
P1.23
P1.24
P1.29 adc | AIN3
P1.30 adc | AIN2
P1.31 adc | AIN1
P3.12
""", mv=None, datasheet="nRF54LM20A Datasheet v1.0 (pins, in part); Seeed Studio XIAO nRF54LM20A pin map",
        datasheet_url="https://docs.nordicsemi.com/bundle/ps_nrf54lm20a/page/keyfeatures_html5.html",
        url="https://wiki.seeedstudio.com/xiao_nrf54lm20a_getting_started/", notes=_NO_TABLE),
    mcu("SAMD21G18", "Microchip", "samd21", None, "Arm Cortex-M0+, 48 MHz, USB", """
PA02 adc dac | AIN0 | A0, DAC
PA04 adc | - | A1
PA05
PA06
PA07
PA08
PA09
PA10 adc | - | A2
PA11 adc | - | A3
PA12
PA13
PA14
PA15
PA16
PA17
PA18
PA19
PA20
PA21
PA23
PA27
PA28
PA30 swd | - | SWCLK
PA31 swd | - | SWDIO
PB02
PB03 adc | AIN11
PB08
PB09
PB10
PB11
PB22
PB23
""", mv=None, datasheet="SAM D21/DA1 Family Data Sheet DS40001882L; Seeed Studio XIAO SAMD21 pin map",
        datasheet_url="https://ww1.microchip.com/downloads/aemDocuments/documents/MCU32/ProductDocuments/DataSheets/"
                      "SAM-D21-DA1-Family-Data-Sheet-DS40001882.pdf",
        url="https://wiki.seeedstudio.com/Seeeduino-XIAO/", notes=_FULL_TABLE.format("Table 7-1, the 48-pin SAMD21G")),
    mcu("RA4M1", "Renesas", "ra4m1", None, "Arm Cortex-M4F, 48 MHz, USB (R7FA4M1AB3CNE)", """
P000 adc | AN000
P001 adc | AN001
P002 adc | AN002
P011 | - | user LED on XIAO RA4M1
P012
P013
P014 adc | AN009
P015 adc | - | battery voltage on XIAO RA4M1
P100 adc | - | ADC (per the XIAO pin map)
P101 adc | AN021
P102 adc | AN020
P103 adc | AN019
P104
P109
P110
P111
P112
P201 strap | - | boot mode
P206
P301
P302
P400
P408
P409
P500
""", mv=None, datasheet="RA4M1 Group Datasheet R01DS0355EJ0110 Rev.1.10; Seeed Studio XIAO RA4M1 pin map",
        datasheet_url="https://www.renesas.com/en/document/dst/ra4m1-group-datasheet",
        url="https://wiki.seeedstudio.com/getting_started_xiao_ra4m1/", notes=_FULL_TABLE.format("§1.7, the QFN48")),
    mcu("EFR32MG24", "Silicon Labs", "efr32", None, "Arm Cortex-M33, 78 MHz, Bluetooth LE + 802.15.4 (Matter, Thread, Zigbee)", """
PA00 adc
PA03 adc
PA04 adc
PA05 adc
PA06
PA07
PA08 adc
PA09 adc
PB00 adc
PB01 adc
PB02 adc
PB03 adc
PB04
PB05
PC00 adc
PC01 adc
PC02 adc
PC03 adc
PC04 adc
PC05 adc
PC06 adc
PC07 adc
PD02 adc
PD03
PD04 adc | - | battery voltage on XIAO MG24
""", mv=None, datasheet="Seeed Studio XIAO MG24 pin map",
        datasheet_url="https://wiki.seeedstudio.com/xiao_mg24_getting_started/", notes=_NO_TABLE),
    mcu("STM32C5A3", "STMicroelectronics", "stm32", None, "Arm Cortex-M33, USB (STM32C5A3CG on XIAO STM32C5)", """
PA0 adc | - | A0
PA1 adc | - | A1
PA2 adc | - | A2
PA3 adc | - | A3
PA4 adc | - | battery voltage on XIAO STM32C5
PA8 pwm | - | IMU heater PWM on XIAO STM32C5
PA9
PA10
PA11 usb | - | USB D-
PA12 usb | - | USB D+
PA13 swd | - | SWDIO
PA14 swd | - | SWCLK
PA15
PB0
PB3
PB4
PB5
PB6
PB7
PB8
PB9
PB12
PB13
PB14
PB15
PC13
PE2
""", mv=None, datasheet="STM32C5Axxx Datasheet DS15137 Rev 3; Seeed Studio XIAO STM32C5 pin map",
        datasheet_url="https://www.st.com/resource/en/datasheet/stm32c5a3cg.pdf",
        url="https://wiki.seeedstudio.com/xiao_stm32c5_getting_started/",
        notes=_FULL_TABLE.format("Tables 13 and 14, the 48-pin package") + " No Ethernet or trace port on 48 pins."),
]


# MCU features -------------------------------------------------------------------------------------------------------
_FEATURES = Path(__file__).with_name("chip_features")
_ADC_OPTION = re.compile(r"^(?:ADC )?(AIN\d+|AN\d{3}|ADC\d_IN\d+)$")  # SAMD21 "ADC AIN0", RA4M1 AN000, STM32 ADC1_IN0
_DAC_OPTION = re.compile(r"^(DAC VOUT|DA\d|DAC\d_OUT\d)$")


def _natural(name: str) -> list:
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", name)]


def with_features(m: dict) -> dict:
    """An MCU with its feature list and per-GPIO options from chip_features/<name>.json. GPIOs the options name that
    the MCU doesn't list yet are added (the chip page shows the whole chip, not only what the built-in boards use),
    a GPIO whose options name an ADC channel or a DAC output gets that flag, and what the data couldn't confirm
    ("gaps") goes in the notes."""
    f = _FEATURES / f"{m['name'].lower()}.json"
    if not f.exists():
        return m
    d = json.loads(f.read_text())
    options: dict[str, list[str]] = d.get("gpio_options") or {}
    gpios = {g["name"]: dict(g) for g in m["gpios"]}
    added = [n for n in options if n not in gpios]
    for n in added:
        gpios[n] = {"name": n}
    for n, opts in options.items():
        g = gpios[n]
        g["options"] = opts
        parts = [x.strip() for o in opts for x in o.split("/")]
        adc = next((a.group(1) for a in map(_ADC_OPTION.match, parts) if a), None)
        if adc and not g.get("adc"):
            g["adc"] = adc
            g["can"] = [*g.get("can", []), *([] if "adc" in g.get("can", []) else ["adc"])]
        if any(map(_DAC_OPTION.match, parts)) and "dac" not in g.get("can", []):
            g["can"] = [*g.get("can", []), "dac"]
    out = {**m, "gpios": sorted(gpios.values(), key=lambda g: _natural(g["name"])) if added else list(gpios.values())}
    if d.get("features"):
        out["features"] = d["features"]
    if d.get("gaps"):
        out["notes"] = f"{m.get('notes', '')}\n\nFeature list incomplete: {' '.join(d['gaps'])}".strip()
    return out


MCUS = [with_features(m) for m in MCUS]


# modules ------------------------------------------------------------------------------------------------------------
MODULES: list[dict] = [
    module("ESP32-WROOM-32E", "ESP32", "4:36 5:39 6:34 7:35 8:32 9:33 10:25 11:26 12:27 13:14 14:12 16:13 23:15 24:2 "
           "25:0 26:4 27:16 28:17 29:5 30:18 31:19 33:21 34:3 35:1 36:22 37:23", mv=(3000, 3600),
           memory="4, 8 or 16 MB flash; optional 2 MB PSRAM",
           datasheet="ESP32-WROOM-32E & ESP32-WROOM-32UE Datasheet v2.1",
           datasheet_url=_DS.format("esp32-wroom-32e_esp32-wroom-32ue"),
           notes="WROOM-32UE: the same with an antenna connector. Pads 17-22 are the flash bus (GPIO6-11)."),
    module("ESP32-WROVER-E", "ESP32", "4:36 5:39 6:34 7:35 8:32 9:33 10:25 11:26 12:27 13:14 14:12 16:13 23:15 24:2 "
           "25:0 26:4 29:5 30:18 31:19 33:21 34:3 35:1 36:22 37:23", mv=(3000, 3600),
           memory="4, 8 or 16 MB flash + 2 or 8 MB PSRAM",
           datasheet="ESP32-WROVER-E & ESP32-WROVER-IE Datasheet v2.4",
           datasheet_url=_DS.format("esp32-wrover-e_esp32-wrover-ie"),
           notes="WROVER-IE: the same with an antenna connector. GPIO16/17 drive the PSRAM, so they aren't on pads."),
    module("ESP32-MINI-1", "ESP32", "4:36 5:37 6:38 7:39 9:34 10:35 11:32 12:33 13:25 14:26 15:27 16:14 17:12 18:13 "
           "19:15 20:2 21:0 22:4 25:9 26:10 29:5 30:18 31:23 32:19 33:22 34:21 35:3 36:1", mv=(3000, 3600),
           memory="4 MB flash in the chip package", datasheet="ESP32-MINI-1 & ESP32-MINI-1U Datasheet v1.8",
           datasheet_url=_DS.format("esp32-mini-1"), notes="MINI-1U: the same with an antenna connector."),
    module("ESP32-PICO-MINI-02", "ESP32", "4:36 5:37 6:38 7:39 9:34 10:35 12:32 13:33 15:25 16:26 17:27 18:14 19:12 "
           "20:13 21:15 22:2 23:0 24:4 26:20 27:7 28:8 29:5 30:3 31:1 33:19 34:22 35:21", mv=(3000, 3600),
           memory="8 MB flash + 2 MB PSRAM", datasheet="ESP32-PICO-MINI-02 & ESP32-PICO-MINI-02U Datasheet v1.8",
           datasheet_url=_DS.format("esp32-pico-mini-02"), notes="PICO-MINI-02U: the same with an antenna connector."),
    module("ESP32-PICO-V3", "ESP32", "", mv=(3000, 3600), memory="4 MB flash in the package",
           datasheet="ESP32-PICO Series Datasheet v1.5", datasheet_url=_DS.format("esp32-pico-v3"),
           notes="A system in package (chip, crystal, flash and passives in one part), not a module with pads; its "
                 "pins are the chip's."),
    module("ESP32-S2-SOLO-2", "ESP32-S2", "4:4 5:5 6:6 7:7 8:15 9:16 10:17 11:18 12:8 13:19 14:20 15:3 16:46 17:9 "
           "18:10 19:11 20:12 21:13 22:14 23:21 24:33 25:34 26:45 27:0 28:35 29:36 30:37 31:38 32:39 33:40 34:41 "
           "35:42 36:44 37:43 38:2 39:1", mv=(3000, 3600), memory="4 MB flash; optional 2 MB PSRAM",
           datasheet="ESP32-S2-SOLO-2 & ESP32-S2-SOLO-2U Datasheet v1.4",
           datasheet_url=_DS.format("esp32-s2-solo-2_esp32-s2-solo-2u"),
           notes="SOLO-2U: the same with an antenna connector."),
    module("ESP32-S2-MINI-2", "ESP32-S2", "4:0 5:1 6:2 7:3 8:4 9:5 10:6 11:7 12:8 13:9 14:10 15:11 16:12 17:13 18:14 "
           "19:15 20:16 21:17 22:18 23:19 24:20 25:21 28:33 29:34 31:35 32:36 33:37 34:38 35:39 36:40 37:41 38:42 "
           "39:43 40:44 41:45 44:46", mv=(3000, 3600), memory="4 MB flash; optional 2 MB PSRAM",
           datasheet="ESP32-S2-MINI-2 & ESP32-S2-MINI-2U Datasheet v1.4",
           datasheet_url=_DS.format("esp32-s2-mini-2_esp32-s2-mini-2u"),
           notes="MINI-2U: the same with an antenna connector."),
    module("ESP32-S3-WROOM-1", "ESP32-S3", "4:4 5:5 6:6 7:7 8:15 9:16 10:17 11:18 12:8 13:19 14:20 15:3 16:46 17:9 "
           "18:10 19:11 20:12 21:13 22:14 23:21 24:47 25:48 26:45 27:0 28:35 29:36 30:37 31:38 32:39 33:40 34:41 "
           "35:42 36:44 37:43 38:2 39:1", mv=(3000, 3600), memory="up to 16 MB flash; optional quad or octal PSRAM",
           datasheet="ESP32-S3-WROOM-1 & ESP32-S3-WROOM-1U Datasheet v1.8",
           datasheet_url=_DS.format("esp32-s3-wroom-1_wroom-1u"),
           notes="WROOM-1U: the same with an antenna connector. With octal PSRAM (R8 / R16V parts) GPIO35-37 are "
                 "used inside the module."),
    module("ESP32-S3-MINI-1", "ESP32-S3", "4:0 5:1 6:2 7:3 8:4 9:5 10:6 11:7 12:8 13:9 14:10 15:11 16:12 17:13 18:14 "
           "19:15 20:16 21:17 22:18 23:19 24:20 25:21 27:47 28:33 29:34 30:48 31:35 32:36 33:37 34:38 35:39 36:40 "
           "37:41 38:42 39:43 40:44 41:45 44:46", mv=(3000, 3600), memory="flash (and PSRAM on some parts) in the "
           "chip package", datasheet="ESP32-S3-MINI-1 & ESP32-S3-MINI-1U Datasheet v1.7",
           datasheet_url=_DS.format("esp32-s3-mini-1_mini-1u"), notes="MINI-1U: the same with an antenna connector."),
    module("ESP8684-MINI-1", "ESP32-C2", "5:2 6:3 12:0 13:1 16:10 18:4 19:5 20:6 21:7 22:8 23:9 26:18 30:19 31:20",
           mv=(3000, 3600), memory="2 or 4 MB flash in the chip package",
           datasheet="ESP8684-MINI-1 & ESP8684-MINI-1U Datasheet v1.1",
           datasheet_url=_DS.format("esp8684-mini-1_mini-1u"), notes="MINI-1U: the same with an antenna connector."),
    module("ESP8684-WROOM-02C", "ESP32-C2", "", mv=None, memory="4 MB flash in the chip package",
           datasheet="ESP8684-DevKitC-02 v1.0 user guide (names the module)",
           datasheet_url="https://docs.espressif.com/projects/esp-dev-kits/en/latest/esp32c2/esp8684-devkitc-02/user_guide.html",
           notes="WROOM-02UC: the same with an antenna connector. Its datasheet couldn't be read when the library was "
                 "made, so the pads aren't in yet."),
    module("ESP32-C3-WROOM-02", "ESP32-C3", "3:4 4:5 5:6 6:7 7:8 8:9 10:10 11:20 12:21 13:18 14:19 15:3 16:2 17:1 18:0",
           mv=(3000, 3600), memory="4 MB flash", datasheet="ESP32-C3-WROOM-02 & ESP32-C3-WROOM-02U Datasheet v1.7",
           datasheet_url=_DS.format("esp32-c3-wroom-02"), notes="WROOM-02U: the same with an antenna connector."),
    module("ESP32-C3-MINI-1", "ESP32-C3", "5:2 6:3 12:0 13:1 16:10 18:4 19:5 20:6 21:7 22:8 23:9 26:18 27:19 30:20 "
           "31:21", mv=(3000, 3600), memory="4 MB flash in the chip package",
           datasheet="ESP32-C3-MINI-1 & ESP32-C3-MINI-1U Datasheet v2.2", datasheet_url=_DS.format("esp32-c3-mini-1"),
           notes="MINI-1U: the same with an antenna connector."),
    module("ESP32-C5-WROOM-1", "ESP32-C5", "4:2 5:3 6:0 7:1 8:6 9:7 10:8 11:9 12:10 13:13 14:14 15:28 16:5 17:4 18:27 "
           "19:15 21:23 23:24 24:12 25:11 26:25 27:26", mv=(3000, 3600), memory="up to 16 MB flash; optional PSRAM",
           datasheet="ESP32-C5-WROOM-1 & ESP32-C5-WROOM-1U Datasheet v1.3",
           datasheet_url=_DS.format("esp32-c5-wroom-1_wroom-1u"),
           notes="WROOM-1U: the same with an antenna connector. With PSRAM, GPIO15 is used inside the module."),
    module("ESP32-C6-WROOM-1", "ESP32-C6", "4:4 5:5 6:6 7:7 8:0 9:1 10:8 11:10 12:11 13:12 14:13 15:9 16:18 17:19 "
           "18:20 19:21 20:22 21:23 23:15 24:17 25:16 26:3 27:2", mv=(3000, 3600), memory="4, 8 or 16 MB flash",
           datasheet="ESP32-C6-WROOM-1 & ESP32-C6-WROOM-1U Datasheet v1.4",
           datasheet_url=_DS.format("esp32-c6-wroom-1_wroom-1u"), notes="WROOM-1U: the same with an antenna connector."),
    module("ESP32-C6-MINI-1", "ESP32-C6", "5:2 6:3 9:4 10:5 12:0 13:1 15:6 16:7 17:12 18:13 19:14 20:15 22:8 23:9 "
           "24:18 25:19 26:20 27:21 28:22 29:23 30:17 31:16", mv=(3000, 3600), memory="4 MB flash in the chip package",
           datasheet="ESP32-C6-MINI-1 & ESP32-C6-MINI-1U Datasheet v1.5",
           datasheet_url=_DS.format("esp32-c6-mini-1_mini-1u"), notes="MINI-1U: the same with an antenna connector."),
    module("ESP32-C61-WROOM-1", "ESP32-C61", "4:4 5:5 6:6 7:7 8:0 9:1 10:8 11:29 12:14 13:12 14:13 15:9 16:25 17:26 "
           "18:27 19:28 20:22 21:23 23:24 24:10 25:11 26:3 27:2", mv=(3000, 3600), memory="8 MB flash + 2 MB PSRAM",
           datasheet="ESP32-C61-WROOM-1 & ESP32-C61-WROOM-1U Datasheet v1.1",
           datasheet_url=_DS.format("esp32-c61-wroom-1_wroom-1u"),
           notes="WROOM-1U: the same with an antenna connector. With PSRAM, GPIO14 (pad 12) is the PSRAM chip select."),
    module("ESP32-H2-MINI-1", "ESP32-H2", "5:2 6:3 9:0 10:1 12:13 13:14 16:12 18:4 19:5 20:10 21:11 22:8 23:9 24:22 "
           "25:25 26:26 27:27 30:23 31:24", mv=(3000, 3600), memory="2 or 4 MB flash in the chip package",
           datasheet="ESP32-H2-MINI-1 & ESP32-H2-MINI-1U Datasheet v1.6",
           datasheet_url=_DS.format("esp32-h2-mini-1_mini-1u"), notes="MINI-1U: the same with an antenna connector."),
]


# dev boards ---------------------------------------------------------------------------------------------------------
_SEEED = "https://wiki.seeedstudio.com/"
_LIPO = ("3.7 V single-cell Li-ion / LiPo (Seeed); 4.2 V is a full charge of the cell the charger is for, the highest "
         "voltage to put on the pads")
_V3 = "Seeed calls it the regulator's 3.3 V output; feeding it bypasses the regulator"
_ESP_USB = usb("USB-C", "native", needs_vbus=False,
               notes="The chip's own USB Serial/JTAG (Seeed: the MG24 is the only XIAO with a serial port chip); it "
                     "runs from the 3.3 V supply, so it works without 5 V on the cable.")
_XIAO_ESP_POWER = [power("Battery pads", "BAT+ / BAT− (back)", None, 4200, True, _LIPO),
                   power("5V pin", "5V", 5000, 5000, notes="VBUS from USB-C; as an input, only through a diode"),
                   power("3V3 pin", "3V3", 3000, 3600, notes=_V3 + "; ESP32 range 3.0–3.6 V")]


def _xiao_esp_onboard(led: str, boot: str, *more: dict) -> list[dict]:
    return [*([part("User LED", led, bus="gpio")] if led else []), part("BOOT button", boot, bus="gpio", notes="strapping pin"),
            part("RESET button", notes="EN / CHIP_PU"), part("Charge LED", notes="red, driven by the charger"),
            *more]


XIAO_ESP32C3 = board("XIAO ESP32C3", "Seeed Studio", "ESP32-C3", """
D0 GPIO2 A0
D1 GPIO3 A1
D2 GPIO4 A2
D3 GPIO5 A3
D4 GPIO6 SDA
D5 GPIO7 SCL
D6 GPIO21 TX
D7 GPIO20 RX
D8 GPIO8 SCK
D9 GPIO9 MISO
D10 GPIO10 MOSI
5V - VBUS
3V3 - 3V3_OUT
""", power_inputs=_XIAO_ESP_POWER, usb_ports=[_ESP_USB],
    onboard=_xiao_esp_onboard("", "GPIO9", part("Antenna connector", notes="U.FL, external antenna")),
    url=_SEEED + "XIAO_ESP32C3_Getting_Started/", doc="Getting Started with Seeed Studio XIAO ESP32C3",
    default_power="ppk2", footprint="XIAO",
    notes="No user LED. The battery voltage needs your own divider (Seeed: 2 × 200 kΩ to A0). Charge current "
          "380 mA fast / 40 mA trickle.")

XIAO_ESP32C6 = board("XIAO ESP32C6", "Seeed Studio", "ESP32-C6", """
D0 GPIO0 A0
D1 GPIO1 A1
D2 GPIO2 A2
D3 GPIO21
D4 GPIO22 SDA
D5 GPIO23 SCL
D6 GPIO16 TX
D7 GPIO17 RX
D8 GPIO19 SCK
D9 GPIO20 MISO
D10 GPIO18 MOSI
MTDO GPIO7 JTAG | pad on the back
MTDI GPIO5 JTAG | pad on the back
MTCK GPIO6 JTAG | pad on the back
MTMS GPIO4 JTAG | pad on the back
5V - VBUS
3V3 - 3V3_OUT
""", power_inputs=[power("Battery pads", "BAT+ / BAT− (back)", None, 4200, True,
                         _LIPO + ". On battery the 5V pin carries no voltage."), *_XIAO_ESP_POWER[1:]],
    usb_ports=[_ESP_USB],
    onboard=_xiao_esp_onboard("GPIO15", "GPIO9",
                              part("RF switch power", "GPIO3", bus="gpio", notes="set low to power the RF switch"),
                              part("Antenna select", "GPIO14", bus="gpio",
                                   notes="low = ceramic antenna on the board (default), high = U.FL connector")),
    url=_SEEED + "xiao_esp32c6_getting_started/", doc="Getting Started with Seeed Studio XIAO ESP32C6",
    default_power="ppk2", footprint="XIAO",
    notes="The battery voltage needs your own divider (Seeed: 2 × 200 kΩ to A0).")

XIAO_ESP32C5 = board("XIAO ESP32C5", "Seeed Studio", "ESP32-C5", """
D0 GPIO1 A0
D1 GPIO0
D2 GPIO25
D3 GPIO7
D4 GPIO23 SDA
D5 GPIO24 SCL
D6 GPIO11 TX
D7 GPIO12 RX
D8 GPIO8 SCK
D9 GPIO9 MISO
D10 GPIO10 MOSI
MTDO GPIO5 JTAG | pad on the back
MTDI GPIO3 JTAG | pad on the back
MTCK GPIO4 JTAG | pad on the back
MTMS GPIO2 JTAG | pad on the back
5V - VBUS
3V3 - 3V3_OUT
""", power_inputs=_XIAO_ESP_POWER, usb_ports=[_ESP_USB],
    onboard=_xiao_esp_onboard("GPIO27", "GPIO28",
                              part("Battery voltage", "GPIO6 GPIO26", "TPS22916", "analog",
                                   notes="GPIO26 high switches the 2 × 100 kΩ divider on, GPIO6 reads half the battery voltage"),
                              part("Battery charger", chip="SGM40567"),
                              part("Antenna connector", notes="U.FL, external antenna")),
    url=_SEEED + "xiao_esp32c5_getting_started/", doc="Getting Started with Seeed Studio XIAO ESP32-C5",
    default_power="ppk2", footprint="XIAO", notes="Seeed advises against using the JTAG pads as wake sources.")

_S3_PINS = """
D0 GPIO1 A0 TOUCH1
D1 GPIO2 A1 TOUCH2
D2 GPIO3 A2 TOUCH3
D3 GPIO4 A3 TOUCH4
D4 GPIO5 SDA TOUCH5
D5 GPIO6 SCL TOUCH6
D6 GPIO43 TX
D7 GPIO44 RX
D8 GPIO7 SCK TOUCH7
D9 GPIO8 MISO TOUCH8
D10 GPIO9 MOSI TOUCH9
"""
_S3_ONBOARD = [part("User LED", "GPIO21", bus="gpio", notes="orange, active low"),
               part("BOOT button", "GPIO0", bus="gpio", notes="strapping pin"),
               part("RESET button", notes="CHIP_PU"), part("Charge LED", notes="red, driven by the charger")]
_S3_NOTE = ("The ESP32-S3R8 has 8 MB PSRAM in the package (GPIO33-37 are used for it). No GPIO measures the battery "
            "on this board.")

XIAO_ESP32S3 = board("XIAO ESP32S3", "Seeed Studio", "ESP32-S3", _S3_PINS + """
D11 GPIO42 TOUCH12 | MTMS; Seeed: no ADC
D12 GPIO41 TOUCH13 | MTDI; Seeed: no ADC
5V - VBUS
3V3 - 3V3_OUT
""", power_inputs=_XIAO_ESP_POWER, usb_ports=[_ESP_USB], onboard=_S3_ONBOARD,
    url=_SEEED + "xiao_esp32s3_getting_started/", doc="Getting Started with Seeed Studio XIAO ESP32-S3 Series",
    default_power="ppk2", footprint="XIAO", notes=_S3_NOTE)

XIAO_ESP32S3_SENSE = board("XIAO ESP32S3 Sense", "Seeed Studio", "ESP32-S3", _S3_PINS + """
D11 GPIO42 TOUCH12 | also the microphone clock
D12 GPIO41 TOUCH13 | also the microphone data
5V - VBUS
3V3 - 3V3_OUT
""", power_inputs=_XIAO_ESP_POWER, usb_ports=[_ESP_USB],
    onboard=[*_S3_ONBOARD,
             part("Camera (DVP)", "GPIO10 GPIO11 GPIO12 GPIO13 GPIO14 GPIO15 GPIO16 GPIO17 GPIO18 GPIO38 GPIO47 GPIO48",
                  "OV5640", "dvp", notes="on the Sense board: XCLK GPIO10, PCLK GPIO13, VSYNC GPIO38, HREF GPIO47, "
                                         "Y2-Y9 GPIO15 17 18 16 14 12 11 48; OV3660 and OV2640 fit too"),
             part("Camera control (SCCB)", "GPIO40 GPIO39", "OV5640", "i2c", notes="SDA GPIO40, SCL GPIO39"),
             part("PDM microphone", "GPIO42 GPIO41", bus="pdm", notes="CLK GPIO42 (D11), DATA GPIO41 (D12)"),
             part("microSD card", "GPIO21 GPIO7 GPIO8 GPIO9", bus="spi",
                  notes="CS GPIO21 (also the user LED), SCK D8, MISO D9, MOSI D10")],
    url=_SEEED + "xiao_esp32s3_getting_started/", doc="Getting Started with Seeed Studio XIAO ESP32-S3 Series",
    default_power="ppk2", footprint="XIAO",
    notes=_S3_NOTE + " The camera, microphone and microSD slot are on the Sense board on the B2B connector.")

XIAO_ESP32S3_PLUS = board("XIAO ESP32S3 Plus", "Seeed Studio", "ESP32-S3", """
D0 GPIO1 A0
D1 GPIO2 A1
D2 GPIO3 A2
D3 GPIO4 A3
D4 GPIO5 SDA
D5 GPIO6 SCL
D6 GPIO43 TX
D7 GPIO44 RX
D8 GPIO7 SCK
D9 GPIO8 MISO
D10 GPIO9 MOSI
D11 GPIO38
D12 GPIO39
D13 GPIO40
D14 GPIO41 | Seeed: no ADC
D15 GPIO42 | Seeed: no ADC
D16 GPIO10 | also the battery voltage (ADC_BAT)
D17 GPIO13
D18 GPIO12
D19 GPIO11
5V - VBUS
3V3 - 3V3_OUT
""", power_inputs=_XIAO_ESP_POWER, usb_ports=[_ESP_USB],
    onboard=[*_S3_ONBOARD[:4], part("Battery voltage", "GPIO10", bus="analog", notes="ADC_BAT, shared with D16")],
    url=_SEEED + "xiao_esp32s3_getting_started/", doc="Getting Started with Seeed Studio XIAO ESP32-S3 Series",
    default_power="ppk2", footprint="XIAO Plus",
    notes="The ESP32-S3R8 has 8 MB PSRAM in the package. D11-D19 are the Plus's extra pins.")

_SAMD_PINS = """
D0 PA02 A0 DAC
D1 PA04 A1
D2 PA10 A2
D3 PA11 A3
D4 PA08 SDA
D5 PA09 SCL
D6 PB08 TX
D7 PB09 RX
D8 PA07 SCK
D9 PA05 MISO
D10 PA06 MOSI
SWDIO PA31 | pad on the back
SWCLK PA30 | pad on the back
5V - VBUS
3V3 - 3V3_OUT
"""
_NO_FLASH_USB = usb("USB-C", "native", notes="the chip's own USB (Seeed: the MG24 is the only XIAO with a serial port chip)")

XIAO_SAMD21 = board("XIAO SAMD21", "Seeed Studio", "SAMD21G18", _SAMD_PINS,
    power_inputs=[power("5V pin", "5V", 5000, 5000, notes="VBUS from USB-C"),
                  power("VIN pad", "VIN / GND (back)", notes="Seeed: not meant for a battery directly"),
                  power("3V3 pin", "3V3", notes=_V3)],
    usb_ports=[_NO_FLASH_USB],
    onboard=[part("User LED", "PA17", bus="gpio", notes="active low"), part("TX LED", "PA19", bus="gpio", notes="active low"),
             part("RX LED", "PA18", bus="gpio", notes="active low"), part("Power LED", notes="green"),
             part("RESET pads", notes="short twice for the boot loader")],
    url=_SEEED + "Seeeduino-XIAO/", doc="Getting Started with Seeed Studio XIAO SAMD21 Series", footprint="XIAO",
    notes="No battery charger.")

XIAO_SAMD21_PLUS = board("XIAO SAMD21 Plus", "Seeed Studio", "SAMD21G18", _SAMD_PINS + """
D12 PA28
D13 PA17 SCL1
D14 PA16 SDA1
D15 PA15
D16 PA14
D17 PA13
D18 PA12
D19 PA19 I2S_SD
D20 PA20 I2S_SCK
D21 PA21 I2S_WS
D22 PB10
D23 PB11
D24 PB23
D25 PA23
D26 PB02 | Seeed's pin map also names PB02 the battery enable
D27 PA18
""", power_inputs=[power("Battery connector", "BAT (back)", None, 4200, True, _LIPO + "; charger SGM40567, about 200 mA"),
                   power("5V pin", "5V", 5000, 5000, notes="VBUS from USB-C"), power("3V3 pin", "3V3", notes=_V3)],
    usb_ports=[_NO_FLASH_USB],
    onboard=[part("RGB LED", "PA27", "WS2812B", "gpio", notes="Seeed's example powers it from D11"),
             part("User button", "PB22", bus="gpio", notes="active low"),
             part("Battery voltage", "PB02 PB03", "TPS22916", "analog",
                  notes="PB02 high switches the divider on, PB03 (AIN11) reads half the battery voltage"),
             part("Battery charger", chip="SGM40567"), part("RESET button"), part("BOOT button"),
             part("Charge LED", notes="driven by the charger")],
    url=_SEEED + "Seeeduino-XIAO/", doc="Getting Started with Seeed Studio XIAO SAMD21 Series", footprint="XIAO Plus")

_RP2040_PINS = """
D0 GPIO26 A0
D1 GPIO27 A1
D2 GPIO28 A2
D3 GPIO29 A3
D4 GPIO6 SDA
D5 GPIO7 SCL
D6 GPIO0 TX
D7 GPIO1 RX
D8 GPIO2 SCK
D9 GPIO4 MISO
D10 GPIO3 MOSI
5V - VBUS
3V3 - 3V3_OUT
"""
_RP_USB = usb("USB-C", "native", notes="the RP2040's own USB 1.1")

XIAO_RP2040 = board("XIAO RP2040", "Seeed Studio", "RP2040", _RP2040_PINS,
    power_inputs=[power("5V pin", "5V", 5000, 5000, notes="VBUS from USB-C"), power("3V3 pin", "3V3", notes=_V3)],
    usb_ports=[_RP_USB],
    onboard=[part("User LED, red", "GPIO17", bus="gpio", notes="active low"),
             part("User LED, green", "GPIO16", bus="gpio", notes="active low"),
             part("User LED, blue", "GPIO25", bus="gpio", notes="active low (Seeed's table calls this row USER_LED_G)"),
             part("RGB LED", "GPIO12 GPIO11", "WS2812", "gpio", notes="data GPIO12, power GPIO11 (pico-sdk seeed_xiao_rp2040.h)"),
             part("RESET button", notes="R"), part("BOOT button", notes="B, hold for the boot loader")],
    url=_SEEED + "XIAO-RP2040/", doc="Getting Started with Seeed Studio XIAO RP2040 Series", default_power="usb",
    footprint="XIAO", notes="No battery pads and no charger: power it from USB or the 3V3 pin.")

XIAO_RP2040_PLUS = board("XIAO RP2040 Plus", "Seeed Studio", "RP2040", _RP2040_PINS + """
D12 GPIO18
D13 GPIO21 SCL1
D14 GPIO20 SDA1
D15 GPIO19
D16 GPIO22
D17 GPIO23
D19 GPIO5
D20 GPIO13
D21 GPIO14
D22 GPIO15
D23 GPIO16
D24 GPIO17
D25 GPIO10
D26 GPIO9
D27 GPIO8
USB_D+ - | USB pad
USB_D- - | USB pad
""", power_inputs=[power("Battery pads", "BAT+ / BAT− (back)", 3700, 4200, True, "Seeed: 3.7–4.2 V; charger SGM40567"),
                   power("5V pin", "5V", 5000, 5000, notes="VBUS from USB-C"), power("3V3 pin", "3V3", notes=_V3)],
    usb_ports=[_RP_USB],
    onboard=[part("User LED", "GPIO25", bus="gpio"), part("RGB LED", "GPIO12 GPIO11", "WS2812B", "gpio",
                                                           notes="data GPIO12, power GPIO11"),
             part("Battery voltage", "GPIO24 GPIO29", "TPS22916", "analog",
                  notes="GPIO24 switches the 10 k / 10 k divider on, A3 (GPIO29) reads half the battery voltage"),
             part("Battery charger", chip="SGM40567"), part("RESET button"), part("BOOT button"),
             part("Charge LED", notes="driven by the charger")],
    url=_SEEED + "XIAO-RP2040/", doc="Getting Started with Seeed Studio XIAO RP2040 Series", default_power="usb",
    footprint="XIAO Plus")

XIAO_RP2350 = board("XIAO RP2350", "Seeed Studio", "RP2350", """
D0 GPIO26 A0
D1 GPIO27 A1
D2 GPIO28 A2
D3 GPIO5 CS
D4 GPIO6 SDA | I2C1
D5 GPIO7 SCL | I2C1
D6 GPIO0 TX
D7 GPIO1 RX
D8 GPIO2 SCK
D9 GPIO4 MISO
D10 GPIO3 MOSI
D11 GPIO21 RX1 | pad on the back
D12 GPIO20 TX1 | pad on the back
D13 GPIO17 I2C0_SCL | pad on the back
D14 GPIO16 I2C0_SDA | pad on the back
D15 GPIO11 SPI1_MOSI | pad on the back
D16 GPIO12 SPI1_MISO | pad on the back
D17 GPIO10 SPI1_SCK | pad on the back
D18 GPIO9 SPI1_CS | pad on the back
5V - VBUS
3V3 - 3V3_OUT
""", power_inputs=[power("Battery pads", "BAT (back)", None, 4200, True, _LIPO),
                   power("5V pin", "5V", 5000, 5000, notes="VBUS from USB-C"), power("3V3 pin", "3V3", notes=_V3)],
    usb_ports=[usb("USB-C", "native", notes="the RP2350's own USB 1.1")],
    onboard=[part("User LED", "GPIO25", bus="gpio", notes="yellow, active low"),
             part("RGB LED", "GPIO22 GPIO23", "WS2812", "gpio", notes="data GPIO22, power GPIO23 (set high)"),
             part("Battery voltage", "GPIO19 GPIO29", bus="analog",
                  notes="GPIO19 high enables the 2:1 divider, GPIO29 (A3) reads half the battery voltage"),
             part("RESET button"), part("BOOT button"), part("Charge LED", notes="red, NCHG")],
    url=_SEEED + "xiao_rp2350_arduino/", doc="Seeed Studio XIAO RP2350 with Arduino (pin map)", default_power="usb",
    footprint="XIAO", notes="Seeed: the pin fix needs arduino-pico 4.2.0 or later.")

XIAO_RA4M1 = board("XIAO RA4M1", "Seeed Studio", "RA4M1", """
D0 P014 A0
D1 P000 A1
D2 P001 A2
D3 P002 A3
D4 P206 SDA
D5 P100 SCL
D6 P302 TX
D7 P301 RX
D8 P111 SCK
D9 P110 MISO
D10 P109 MOSI
D11 P408 RX9 | pad on the back
D12 P409 TX9 | pad on the back
D13 P013 | pad on the back
D14 P012 | pad on the back
D15 P101 | pad on the back
D16 P104 | pad on the back
D17 P102 | pad on the back
D18 P103 | pad on the back
5V - VBUS
3V3 - 3V3_OUT
""", power_inputs=[power("Battery pads", "BAT (back)", None, 4200, True, _LIPO),
                   power("5V pin", "5V", 5000, 5000, notes="VBUS from USB-C"), power("3V3 pin", "3V3", notes=_V3)],
    usb_ports=[_NO_FLASH_USB],
    onboard=[part("User LED", "P011", bus="gpio", notes="yellow, active low"),
             part("RGB LED", "P112 P500", bus="gpio", notes="data P112, power P500 (set high)"),
             part("BOOT button", "P201", bus="gpio"), part("RESET button"),
             part("Battery voltage", "P015 P400", bus="analog", notes="P400 enables the reading, P015 reads half the battery voltage"),
             part("Charge LED", notes="red")],
    url=_SEEED + "getting_started_xiao_ra4m1/", doc="Getting Started with Seeed Studio XIAO RA4M1", footprint="XIAO")

_MG24_PINS = """
D0 PC00 A0
D1 PC01 A1
D2 PC02 A2
D3 PC03 A3
D4 PC04 SDA
D5 PC05 SCL
D6 PC06 TX
D7 PC07 RX
D8 PA03 SCK
D9 PA04 MISO
D10 PA05 MOSI
D11 PA09 | to the SAMD11 serial bridge (SAMD11_TX)
D12 PA08 | to the SAMD11 serial bridge (SAMD11_RX)
D13 PB02 | pad on the back
D14 PB03 | pad on the back
D15 PB00 MOSI1 | pad on the back
D16 PB01 MISO1 | pad on the back
D17 PA00 SCK1 | pad on the back
D18 PD02 CS | pad on the back
5V - VBUS
3V3 - 3V3_OUT
"""
_MG24_ONBOARD = [part("User LED", "PA07", bus="gpio", notes="yellow"),
                 part("Battery voltage", "PD03 PD04", bus="analog", notes="Seeed's example sets PD03 high, then reads PD04 (half the battery voltage)"),
                 part("RF switch power", "PB05", bus="gpio"), part("Antenna select", "PB04", bus="gpio", notes="ceramic or U.FL"),
                 part("Flash, 4 MB", "PA06 PA03 PA04 PA05", bus="spi", notes="CS PA06, shares SCK/MISO/MOSI with D8-D10"),
                 part("RESET button"), part("Charge LED", notes="red")]
_MG24_USB = usb("USB-C", "bridge", "SAMD11", notes="Seeed: the only XIAO with a serial port chip; UART on PA08/PA09")

XIAO_MG24 = board("XIAO MG24", "Seeed Studio", "EFR32MG24", _MG24_PINS,
    power_inputs=[power("Battery pads", "BAT (back)", None, 4200, True, _LIPO),
                  power("5V pin", "5V", 5000, 5000, notes="VBUS from USB-C; as an input, only through a diode"),
                  power("3V3 pin", "3V3", notes=_V3)],
    usb_ports=[_MG24_USB], onboard=_MG24_ONBOARD,
    url=_SEEED + "xiao_mg24_getting_started/", doc="Getting Started with Seeed Studio XIAO MG24", footprint="XIAO")

XIAO_MG24_SENSE = board("XIAO MG24 Sense", "Seeed Studio", "EFR32MG24", _MG24_PINS,
    power_inputs=XIAO_MG24["power_inputs"], usb_ports=[_MG24_USB],
    onboard=[*_MG24_ONBOARD, part("IMU, 6-axis", "PB01", notes="Seeed's example: PB1 powers it (part not named)"),
             part("Analog microphone", "PB00", bus="analog", notes="Seeed's example: PB0 (shared with D15)")],
    url=_SEEED + "xiao_mg24_getting_started/", doc="Getting Started with Seeed Studio XIAO MG24", footprint="XIAO")

_NRF52_PINS = """
D0 P0.02 A0
D1 P0.03 A1
D2 P0.28 A2
D3 P0.29 A3
D4 P0.04 SDA
D5 P0.05 SCL
D6 P1.11 TX
D7 P1.12 RX
D8 P1.13 SCK
D9 P1.14 MISO
D10 P1.15 MOSI
"""
_NRF52_TAIL = """
NFC1 P0.09 | pad on the back
NFC2 P0.10 | pad on the back
RESET P0.18 | pad on the back
5V - VBUS
3V3 - 3V3_OUT
"""
_NRF52_PLUS = """
D11 P0.15 I2S_SD
D12 P0.19 I2S_SCK
D13 P1.01 I2S_WS
D14 P0.09 RX1 NFC1
D15 P0.10 TX1 NFC2
D16 P0.31 | battery voltage (AIN7)
D17 P1.03 SCK1
D18 P1.05 MISO1
D19 P1.07 MOSI1
RESET P0.18
5V - VBUS
3V3 - 3V3_OUT
"""
_NRF52_ONBOARD = [part("RGB LED", "P0.26 P0.30 P0.06", bus="gpio", notes="red P0.26, green P0.30, blue P0.06; common anode, on when low"),
                  part("Charge LED", "P0.17", "BQ25101", "gpio", notes="low while charging"),
                  part("Battery voltage", "P0.14 P0.31", bus="analog", notes="keep P0.14 low to read; P0.31 (AIN7) reads the divided battery voltage"),
                  part("Charge current", "P0.13", bus="gpio", notes="input (high-Z) = 50 mA, driven low = 100 mA"),
                  part("Battery charger", chip="BQ25101"), part("QSPI flash, 2 MB", chip="P25Q16H", bus="qspi"),
                  part("RESET button")]
_NRF52_SENSE = [part("IMU, 6-axis", "P1.08 P0.11", "LSM6DS3TR-C", "i2c", notes="power P1.08, interrupt P0.11"),
                part("PDM microphone", "P0.16 P1.00", bus="pdm", notes="DATA P0.16, CLK P1.00")]
_NRF52_POWER = [power("Battery pads", "BAT (back)", None, 4200, True, _LIPO + "; charger BQ25101"),
                power("5V pin", "5V", 5000, 5000, notes="VBUS from USB-C"), power("3V3 pin", "3V3", notes=_V3)]
_NRF52_USB = usb("USB-C", "native", needs_vbus=True,
                 notes="the nRF52840's USB runs from VBUS (4.35–5.5 V), so it doesn't enumerate without 5 V")
_BLE = _SEEED + "XIAO_BLE/"
_BLE_DOC = "Getting Started with Seeed Studio XIAO nRF52840 Series"

XIAO_NRF52840 = board("XIAO nRF52840", "Seeed Studio", "nRF52840", _NRF52_PINS + _NRF52_TAIL,
    power_inputs=_NRF52_POWER, usb_ports=[_NRF52_USB], onboard=_NRF52_ONBOARD, url=_BLE, doc=_BLE_DOC, footprint="XIAO")
XIAO_NRF52840_SENSE = board("XIAO nRF52840 Sense", "Seeed Studio", "nRF52840", _NRF52_PINS + _NRF52_TAIL,
    power_inputs=_NRF52_POWER, usb_ports=[_NRF52_USB], onboard=[*_NRF52_ONBOARD, *_NRF52_SENSE], url=_BLE,
    doc=_BLE_DOC, footprint="XIAO")
XIAO_NRF52840_PLUS = board("XIAO nRF52840 Plus", "Seeed Studio", "nRF52840", _NRF52_PINS + _NRF52_PLUS,
    power_inputs=_NRF52_POWER, usb_ports=[_NRF52_USB], onboard=_NRF52_ONBOARD, url=_BLE, doc=_BLE_DOC,
    footprint="XIAO Plus", notes="NFC1/NFC2 are D14/D15 here.")
XIAO_NRF52840_SENSE_PLUS = board("XIAO nRF52840 Sense Plus", "Seeed Studio", "nRF52840", _NRF52_PINS + _NRF52_PLUS,
    power_inputs=_NRF52_POWER, usb_ports=[_NRF52_USB], onboard=[*_NRF52_ONBOARD, *_NRF52_SENSE], url=_BLE,
    doc=_BLE_DOC, footprint="XIAO Plus", notes="NFC1/NFC2 are D14/D15 here.")

_L15_PINS = """
D0 P1.04 A0
D1 P1.05 A1
D2 P1.06 A2
D3 P1.07 A3
D4 P1.10 SDA
D5 P1.11 SCL
D6 P2.08 TX
D7 P2.07 RX
D8 P2.01 SCK
D9 P2.04 MISO
D10 P2.02 MOSI
D11 P0.03 I2C1_SCL | pad on the back
D12 P0.04 I2C1_SDA | pad on the back
D13 P2.10 | pad on the back
D14 P2.09 | pad on the back
D15 P2.06 | pad on the back
NFC1 P1.02 | pad on the back
NFC2 P1.03 | pad on the back
5V - VBUS
3V3 - 3V3_OUT
"""
_L15_ONBOARD = [part("User LED", "P2.00", bus="gpio"), part("User button", "P0.00", bus="gpio"),
                part("RF switch power", "P2.03", bus="gpio"), part("Antenna select", "P2.05", bus="gpio"),
                part("Battery voltage", "P1.14", bus="analog", notes="AIN7"),
                part("Debug probe", chip="SAMD11", notes="USB to SWD for the nRF54L15; its own SWD pads PA30/PA31 on the back"),
                part("RESET button"), part("Charge LED", notes="red")]
_L15_POWER = [power("5V pin", "5V", 3700, 5000, notes="Seeed: supply 3.7 to 5 V"),
              power("Battery pads", "BAT (back)", None, 4200, True, _LIPO), power("3V3 pin", "3V3", notes=_V3)]
_L15_USB = usb("USB-C", "bridge", "SAMD11", notes="the nRF54L15 has no USB of its own; the SAMD11 on the board talks to it over SWD")
_L15 = _SEEED + "xiao_nrf54l15_sense_getting_started/"

XIAO_NRF54L15 = board("XIAO nRF54L15", "Seeed Studio", "nRF54L15", _L15_PINS, power_inputs=_L15_POWER,
    usb_ports=[_L15_USB], onboard=_L15_ONBOARD, url=_L15, doc="Seeed Studio XIAO nRF54L15(Sense)", footprint="XIAO")
XIAO_NRF54L15_SENSE = board("XIAO nRF54L15 Sense", "Seeed Studio", "nRF54L15", _L15_PINS, power_inputs=_L15_POWER,
    usb_ports=[_L15_USB], onboard=[*_L15_ONBOARD, part("IMU, 6-axis", chip="LSM6DS3TR-C", notes="pins not on Seeed's page"),
                                   part("Microphone", chip="MSM261DGT006", notes="pins not on Seeed's page")],
    url=_L15, doc="Seeed Studio XIAO nRF54L15(Sense)", footprint="XIAO")

_LM20_PINS = """
A0 P1.00 A0
A1 P1.31 A1
A2 P1.30 A2
A3 P1.29 A3
SDA P1.03 SDA | Seeed also lists A7 on P1.03
SCL P1.07 SCL
TX P1.08 TX
RX P1.09 RX
SCK P1.04 SCK
MISO P1.05 MISO
MOSI P1.06 MOSI
NFC P1.02 | with P1.01
VBUS - 5V
3V3 - 3V3_OUT
BAT+ - | battery, watched by the nPM1300
"""
_LM20_ONBOARD = [part("RGB LED", "P1.22 P1.24 P1.23", bus="gpio", notes="red P1.22, green P1.24, blue P1.23"),
                 part("User button", "P0.09", bus="gpio"),
                 part("PMIC and charger", "P1.18 P1.17", "nPM1300", "i2c", notes="its own I2C: SDA P1.18, SCL P1.17"),
                 part("Flash, 8 MB"), part("Debug co-processor", chip="SAMD11"), part("RESET button")]
_LM20 = _SEEED + "xiao_nrf54lm20a_getting_started/"
_LM20_POWER = [power("Battery pads", "BAT+ / BAT−", None, 4200, True, _LIPO + "; the nPM1300 charges it"),
               power("VBUS pin", "VBUS", 5000, 5000, notes="from USB-C"), power("3V3 pin", "3V3", notes=_V3)]
_LM20_USB = usb("USB-C", "", notes="Seeed's page doesn't say whether it goes to the chip's USB or the SAMD11")
# Seeed's front pinout of the nRF54LM20A: the XIAO's 14 pins in the usual places (A0-A3, SDA, SCL, TX at D0-D6; RX,
# SCK, MISO, MOSI at D7-D10), named as Seeed's pin table names them
_LM20_LAYOUT = {"left": "A0 A1 A2 A3 SDA SCL TX".split(), "right": "VBUS GND 3V3 MOSI MISO SCK RX".split(), "usb": "top"}

XIAO_NRF54LM20A = board("XIAO nRF54LM20A", "Seeed Studio", "nRF54LM20A", _LM20_PINS, power_inputs=_LM20_POWER,
    usb_ports=[_LM20_USB], onboard=_LM20_ONBOARD, url=_LM20, doc="Getting Started with XIAO nRF54LM20A Sense",
    footprint="XIAO", layout=_LM20_LAYOUT)
XIAO_NRF54LM20A_SENSE = board("XIAO nRF54LM20A Sense", "Seeed Studio", "nRF54LM20A", _LM20_PINS,
    power_inputs=_LM20_POWER, usb_ports=[_LM20_USB],
    onboard=[*_LM20_ONBOARD, part("IMU, 6-axis", "P0.08 P0.07 P3.12 P0.06", "LSM6DS3TR-C", "i2c",
                                  notes="SDA P0.08, SCL P0.07, CS P3.12, INT1 P0.06"),
             part("Microphone", "P1.14 P1.13", "MSM261DGT006", "pdm", notes="DATA P1.14, CLK P1.13")],
    url=_LM20, doc="Getting Started with XIAO nRF54LM20A Sense", footprint="XIAO", layout=_LM20_LAYOUT)

XIAO_STM32C5 = board("XIAO STM32C5", "Seeed Studio", "STM32C5A3", """
D0 PA0 A0
D1 PA1 A1
D2 PA2 A2
D3 PA3 A3
D4 PB7 SDA
D5 PB6 SCL
D6 PA9 TX
D7 PA10 RX
D8 PE2 SCK
D9 PB0 MISO
D10 PB15 MOSI
D11 PB8 FDCAN1_RX
D12 PB9 FDCAN1_TX
D13 PB5 FDCAN2_RX
D14 PB13 FDCAN2_TX
D15 PB14 CAN_STB
CAN_H - | CAN FD transceiver
CAN_L - | CAN FD transceiver
SWDIO PA13 | pad on the back
SWCLK PA14 | pad on the back
5V - VBUS
3V3 - 3V3_OUT
""", power_inputs=[power("Battery pads", "BAT+ / BAT−", 3700, 4200, True, "Seeed: 3.7–4.2 V Li-ion, charger on the board"),
                   power("5V pin", "VBUS", 5000, 5000, notes="from USB-C"), power("3V3 pin", "3V3", notes=_V3)],
    usb_ports=[usb("USB-C", "native", notes="USB 2.0 full speed on PA11/PA12")],
    onboard=[part("User LED", "PB12", bus="gpio", notes="green, active low"),
             part("IMU, 6-axis", "PB4 PB3 PC13 PA8", "LSM6DS3TR-C", "i2c", notes="I2C2: SDA PB4, SCL PB3; INT1 PC13; heater PWM PA8"),
             part("CAN FD transceiver", "PB14", "TCAN3403", "gpio", notes="standby on PB14; 120 Ω termination on JP1"),
             part("Battery voltage", "PA15 PA4", "TPS22916", "analog", notes="PA15 switches the 10 k / 10 k divider on, PA4 reads half"),
             part("Flash, 16 MB"), part("BOOT button", notes="BOOT0"), part("RESET button"), part("Charge LED", notes="red")],
    url=_SEEED + "xiao_stm32c5_getting_started/", doc="Getting Started with XIAO STM32C5", footprint="XIAO")

XIAO = [XIAO_SAMD21, XIAO_SAMD21_PLUS, XIAO_RP2040, XIAO_RP2040_PLUS, XIAO_RP2350, XIAO_ESP32C3, XIAO_ESP32C5,
        XIAO_ESP32C6, XIAO_ESP32S3, XIAO_ESP32S3_SENSE, XIAO_ESP32S3_PLUS, XIAO_NRF52840, XIAO_NRF52840_SENSE,
        XIAO_NRF52840_PLUS, XIAO_NRF52840_SENSE_PLUS, XIAO_NRF54L15, XIAO_NRF54L15_SENSE, XIAO_NRF54LM20A,
        XIAO_NRF54LM20A_SENSE, XIAO_RA4M1, XIAO_MG24, XIAO_MG24_SENSE, XIAO_STM32C5]


_KITS = "https://docs.espressif.com/projects/esp-dev-kits/en/latest/"
_BRIDGE = "USB-to-UART bridge, up to 3 Mbps (the guide doesn't name the chip)"


def _kit_power(usb_name: str = "USB port", v3_pin: str = "3V3", v5_pin: str = "5V") -> list[dict]:
    return [power(usb_name, notes="the default supply"), power("5V pin", v5_pin, 5000, 5000, notes="into the 5 V to 3.3 V regulator"),
            power("3V3 pin", v3_pin, 3000, 3600, notes="straight to the module (its range 3.0–3.6 V)")]


def _kit_parts(*more: dict, boot: str = "") -> list[dict]:
    return [*more, part("BOOT button", boot, bus="gpio" if boot else "", notes="hold, then press RESET, for download mode"),
            part("RESET button", notes="EN"), part("Power LED")]


def kit(name: str, based_on: str, pin_text: str, path: str, doc: str, *, usb_ports: list[dict], onboard: list[dict],
        power_inputs: list[dict] | None = None, notes: str = "") -> dict:
    # each kit's headers differ, so its footprint is its own name (footprints.DEVKITS)
    return board(name, "Espressif", based_on, pin_text, power_inputs=power_inputs or _kit_power(), usb_ports=usb_ports,
                 onboard=onboard, url=_KITS + path, doc=doc, default_power="ppk2", footprint=name, notes=notes)


_MICRO_BRIDGE = usb("Micro-USB", "bridge", notes=_BRIDGE)
_C_BRIDGE = usb("USB-C", "bridge", notes=_BRIDGE)


def _native(connector: str, pins_: str) -> dict:
    return usb(connector, "native", needs_vbus=False, notes=f"the chip's own USB ({pins_}); flashing, JTAG, USB devices")


_DEVKITC_PINS = """
J2-1 - 3V3
J2-2 - EN
J2-3 GPIO36 VP
J2-4 GPIO39 VN
J2-5 GPIO34 IO34
J2-6 GPIO35 IO35
J2-7 GPIO32 IO32
J2-8 GPIO33 IO33
J2-9 GPIO25 IO25
J2-10 GPIO26 IO26
J2-11 GPIO27 IO27
J2-12 GPIO14 IO14
J2-13 GPIO12 IO12
J2-15 GPIO13 IO13
J2-16 GPIO9 D2 | the module's flash: don't use
J2-17 GPIO10 D3 | the module's flash: don't use
J2-18 GPIO11 CMD | the module's flash: don't use
J2-19 - 5V
J3-2 GPIO23 IO23
J3-3 GPIO22 IO22
J3-4 GPIO1 TX
J3-5 GPIO3 RX
J3-6 GPIO21 IO21
J3-8 GPIO19 IO19
J3-9 GPIO18 IO18
J3-10 GPIO5 IO5
J3-11 GPIO17 IO17 | not on WROVER boards (PSRAM)
J3-12 GPIO16 IO16 | not on WROVER boards (PSRAM)
J3-13 GPIO4 IO4
J3-14 GPIO0 IO0 | BOOT button
J3-15 GPIO2 IO2
J3-16 GPIO15 IO15
J3-17 GPIO8 D1 | the module's flash: don't use
J3-18 GPIO7 D0 | the module's flash: don't use
J3-19 GPIO6 CLK | the module's flash: don't use
"""

_PICO_KIT_PINS = """
J2-1 GPIO20 IO20
J2-2 GPIO21 IO21
J2-3 GPIO22 IO22
J2-4 GPIO19 IO19
J2-5 GPIO8 IO8
J2-6 GPIO7 IO7
J2-7 GPIO5 IO5
J2-8 GPIO10 IO10
J2-9 GPIO9 IO9
J2-10 GPIO3 RX | to the USB bridge
J2-11 GPIO1 TX | to the USB bridge
J2-12 GPIO35 IO35
J2-13 GPIO34 IO34
J2-14 GPIO38 IO38
J2-15 GPIO37 IO37
J2-16 - EN
J2-18 - 3V3
J3-2 GPIO36 SENSOR_VP
J3-3 GPIO39 SENSOR_VN
J3-4 GPIO25 IO25
J3-5 GPIO26 IO26
J3-6 GPIO32 IO32
J3-7 GPIO33 IO33
J3-8 GPIO27 IO27
J3-9 GPIO14 IO14
J3-10 GPIO12 IO12 | MTDI: pull down at power-up (3.3 V flash)
J3-11 GPIO13 IO13
J3-12 GPIO15 IO15
J3-13 GPIO2 IO2
J3-14 GPIO4 IO4
J3-15 GPIO0 IO0
J3-16 - 3V3
J3-18 - 5V
"""

_S_PINS = """
J1-1 - 3V3
J1-3 - RST
J1-4 GPIO4 4
J1-5 GPIO5 5
J1-6 GPIO6 6
J1-7 GPIO7 7
J1-8 GPIO15 15
J1-9 GPIO16 16
J1-10 GPIO17 17
J1-11 GPIO18 18
J1-12 GPIO8 8
J1-13 GPIO3 3
J1-14 GPIO46 46
J1-15 GPIO9 9
J1-16 GPIO10 10
J1-17 GPIO11 11
J1-18 GPIO12 12
J1-19 GPIO13 13
J1-20 GPIO14 14
J1-21 - 5V
J3-2 GPIO43 TX
J3-3 GPIO44 RX
J3-4 GPIO1 1
J3-5 GPIO2 2
J3-6 GPIO42 42
J3-7 GPIO41 41
J3-8 GPIO40 40
J3-9 GPIO39 39
J3-10 GPIO38 38
J3-11 GPIO37 37
J3-12 GPIO36 36
J3-13 GPIO35 35
J3-14 GPIO0 0
J3-15 GPIO45 45
"""

DEVKITS = [
    kit("ESP32-DevKitC", "ESP32-WROOM-32E", _DEVKITC_PINS, "esp32/esp32-devkitc/user_guide.html", "ESP32-DevKitC V4 user guide",
        usb_ports=[_MICRO_BRIDGE], onboard=_kit_parts(boot="GPIO0"),
        power_inputs=_kit_power("Micro-USB port", "J2-1", "J2-19"),
        notes="Also sold with WROOM-32UE, WROVER-E or WROVER-IE. Power it from one source only."),
    kit("ESP32-DevKitM-1", "ESP32-MINI-1", """
2 - 3V3
3 GPIO36 I36
4 GPIO37 I37
5 GPIO38 I38
6 GPIO39 I39
7 - RST
8 GPIO34 I34
9 GPIO35 I35
10 GPIO32 IO32
11 GPIO33 IO33
12 GPIO25 IO25
13 GPIO26 IO26
14 GPIO27 IO27
15 GPIO14 IO14
16 - 5V
18 GPIO12 IO12
19 GPIO13 IO13
20 GPIO15 IO15
21 GPIO2 IO2
22 GPIO0 IO0
23 GPIO4 IO4
24 GPIO9 IO9
25 GPIO10 IO10
26 GPIO5 IO5
27 GPIO18 IO18
28 GPIO23 IO23
29 GPIO19 IO19
30 GPIO22 IO22
31 GPIO21 IO21
32 GPIO3 RX
33 GPIO1 TX
""", "esp32/esp32-devkitm-1/user_guide.html", "ESP32-DevKitM-1 user guide", usb_ports=[_MICRO_BRIDGE],
        onboard=_kit_parts(), power_inputs=_kit_power("Micro-USB port", "2", "16"),
        notes="One header, pins 1-34. Strapping pins: MTDI, GPIO0, GPIO2, MTDO, GPIO5. Boards from before "
              "2 December 2021 may have a single-core module."),
    kit("ESP32-PICO-KIT-1", "ESP32-PICO-V3", _PICO_KIT_PINS, "esp32/esp32-pico-kit-1/user_guide.html",
        "ESP32-PICO-KIT-1 user guide", usb_ports=[usb("Micro-USB", "bridge", "CP2102N", notes="up to 3 Mbps")],
        onboard=_kit_parts(), power_inputs=_kit_power("Micro-USB port", "J2-18", "J3-18")),
    kit("ESP32-PICO-DevKitM-2", "ESP32-PICO-MINI-02", "\n".join(l for l in _PICO_KIT_PINS.splitlines()
                                                                 if not l.startswith(("J2-8 ", "J2-9 "))),
        "esp32/esp32-pico-devkitm-2/user_guide.html", "ESP32-PICO-DevKitM-2 user guide",
        usb_ports=[usb("Micro-USB", "bridge", "CP2102N", notes="up to 3 Mbps")], onboard=_kit_parts(),
        power_inputs=_kit_power("Micro-USB port", "J2-18", "J3-18"),
        notes="J2-8 and J2-9 are not connected. Also sold with PICO-MINI-02U."),
    kit("ESP32-S2-DevKitC-1", "ESP32-S2-SOLO-2", _S_PINS.replace("J1-11 GPIO18 18", "J1-11 GPIO18 18 | RGB LED") + """
J3-16 GPIO34 34
J3-17 GPIO33 33
J3-18 GPIO21 21
J3-19 GPIO20 USB_D+
J3-20 GPIO19 USB_D-
""", "esp32s2/esp32-s2-devkitc-1/user_guide.html", "ESP32-S2-DevKitC-1 user guide",
        usb_ports=[_MICRO_BRIDGE, usb("USB", "native", notes="the ESP32-S2's own full-speed USB OTG (GPIO19/20)")],
        onboard=_kit_parts(part("RGB LED", "GPIO18", bus="gpio", notes="addressable")),
        notes="Also sold with SOLO-2U. GPIO18 has no pull-up on SOLO-2 boards."),
    kit("ESP32-S3-DevKitC-1", "ESP32-S3-WROOM-1", _S_PINS.replace("J3-10 GPIO38 38", "J3-10 GPIO38 38 | RGB LED (v1.1)")
        .replace("J3-11 GPIO37 37", "J3-11 GPIO37 37 | used inside octal-PSRAM modules")
        .replace("J3-12 GPIO36 36", "J3-12 GPIO36 36 | used inside octal-PSRAM modules")
        .replace("J3-13 GPIO35 35", "J3-13 GPIO35 35 | used inside octal-PSRAM modules") + """
J3-16 GPIO48 48
J3-17 GPIO47 47
J3-18 GPIO21 21
J3-19 GPIO20 USB_D+
J3-20 GPIO19 USB_D-
""", "esp32s3/esp32-s3-devkitc-1/user_guide_v1.1.html", "ESP32-S3-DevKitC-1 v1.1 user guide",
        usb_ports=[_MICRO_BRIDGE, usb("USB", "native", needs_vbus=False, notes="the ESP32-S3's own USB (GPIO19/20)")],
        onboard=_kit_parts(part("RGB LED", "GPIO38", bus="gpio", notes="addressable; GPIO48 on v1.0 boards")),
        notes="Also sold with WROOM-1U or WROOM-2."),
    kit("ESP8684-DevKitM-1", "ESP8684-MINI-1", """
J1-2 - 3V3
J1-4 GPIO2 2
J1-5 GPIO3 3
J1-7 - RST
J1-9 GPIO0 0 | red LED
J1-10 GPIO1 1 | green LED
J1-11 GPIO10 10
J1-13 - 5V
J3-2 GPIO20 TX
J3-3 GPIO19 RX
J3-5 GPIO9 9
J3-6 GPIO8 8 | blue LED
J3-8 GPIO7 7
J3-9 GPIO6 6
J3-10 GPIO5 5
J3-11 GPIO4 4
J3-13 GPIO18 18
""", "esp32c2/esp8684-devkitm-1/user_guide.html", "ESP8684-DevKitM-1 v1.1 user guide",
        usb_ports=[_MICRO_BRIDGE], power_inputs=_kit_power("Micro-USB port", "J1-2", "J1-13"),
        onboard=_kit_parts(part("RGB LED", "GPIO0 GPIO1 GPIO8", bus="gpio", notes="red GPIO0, green GPIO1, blue GPIO8 (v1.1; v1.0 had an addressable LED on GPIO8)"))),
    kit("ESP8684-DevKitC-02", "ESP8684-WROOM-02C", """
J1-2 - 3V3
J1-4 - RST
J1-6 GPIO4 4
J1-7 GPIO5 5
J1-8 GPIO6 6
J1-9 GPIO7 7
J1-11 GPIO8 8 | blue LED
J1-12 GPIO9 9
J1-13 - 5V
J3-2 GPIO0 0 | red LED
J3-3 GPIO1 1 | green LED
J3-4 GPIO2 2
J3-5 GPIO3 3
J3-7 GPIO10 10
J3-9 GPIO19 RX
J3-10 GPIO20 TX
J3-12 GPIO18 18
""", "esp32c2/esp8684-devkitc-02/user_guide.html", "ESP8684-DevKitC-02 v1.0 user guide",
        usb_ports=[_MICRO_BRIDGE], power_inputs=_kit_power("Micro-USB port", "J1-2", "J1-13"),
        onboard=_kit_parts(part("RGB LED", "GPIO0 GPIO1 GPIO8", bus="gpio", notes="red GPIO0, green GPIO1, blue GPIO8"))),
    kit("ESP32-C3-DevKitC-02", "ESP32-C3-WROOM-02", """
J1-2 - 3V3
J1-4 - RST
J1-6 GPIO4 4
J1-7 GPIO5 5
J1-8 GPIO6 6
J1-9 GPIO7 7
J1-11 GPIO8 8 | RGB LED
J1-12 GPIO9 9
J1-13 - 5V
J3-2 GPIO0 0
J3-3 GPIO1 1
J3-4 GPIO2 2
J3-5 GPIO3 3
J3-7 GPIO10 10
J3-9 GPIO20 RX
J3-10 GPIO21 TX
J3-12 GPIO18 USB_D-
J3-13 GPIO19 USB_D+
""", "esp32c3/esp32-c3-devkitc-02/user_guide.html", "ESP32-C3-DevKitC-02 user guide",
        usb_ports=[_MICRO_BRIDGE], power_inputs=_kit_power("Micro-USB port", "J1-2", "J1-13"),
        onboard=_kit_parts(part("RGB LED", "GPIO8", bus="gpio", notes="addressable")),
        notes="End of life. Also sold with WROOM-02U."),
    kit("ESP32-C3-DevKitM-1", "ESP32-C3-MINI-1", """
J1-2 - 3V3
J1-4 GPIO2 IO2
J1-5 GPIO3 IO3
J1-7 - RST
J1-9 GPIO0 IO0
J1-10 GPIO1 IO1
J1-11 GPIO10 IO10
J1-13 - 5V
J3-2 GPIO21 TX
J3-3 GPIO20 RX
J3-5 GPIO9 IO9
J3-6 GPIO8 IO8 | RGB LED
J3-8 GPIO7 IO7
J3-9 GPIO6 IO6
J3-10 GPIO5 IO5
J3-11 GPIO4 IO4
J3-13 GPIO18 USB_D-
J3-14 GPIO19 USB_D+
""", "esp32c3/esp32-c3-devkitm-1/user_guide.html", "ESP32-C3-DevKitM-1 user guide",
        usb_ports=[_MICRO_BRIDGE], power_inputs=_kit_power("Micro-USB port", "J1-2", "J1-13"),
        onboard=_kit_parts(part("RGB LED", "GPIO8", bus="gpio", notes="addressable")),
        notes="Also sold with MINI-1U."),
    kit("ESP32-C5-DevKitC-1", "ESP32-C5-WROOM-1", """
J1-1 - 3V3
J1-2 - RST
J1-3 GPIO2 2
J1-4 GPIO3 3
J1-5 GPIO0 0
J1-6 GPIO1 1
J1-7 GPIO6 6
J1-8 GPIO7 7
J1-9 GPIO8 8
J1-10 GPIO9 9
J1-11 GPIO10 10
J1-12 GPIO26 26
J1-13 GPIO25 25
J1-14 - 5V
J3-2 GPIO11 TX
J3-3 GPIO12 RX
J3-4 GPIO24 24
J3-5 GPIO23 23
J3-6 GPIO15 15 | not connected on boards with PSRAM
J3-7 GPIO27 27 | RGB LED
J3-8 GPIO4 4
J3-9 GPIO5 5
J3-11 GPIO28 28
J3-13 GPIO14 USB_D+
J3-14 GPIO13 USB_D-
""", "esp32c5/esp32-c5-devkitc-1/user_guide.html", "ESP32-C5-DevKitC-1 v1.2 user guide",
        usb_ports=[_C_BRIDGE, _native("USB-C", "GPIO13/14")], power_inputs=_kit_power("USB-C ports", "J1-1", "J1-14"),
        onboard=_kit_parts(part("RGB LED", "GPIO27", bus="gpio", notes="addressable"),
                           part("J5 jumper", notes="take it off to measure the module's current")),
        notes="v1.2 header (PW-2025-04-0446 and later); v1.1 boards differ. Also sold with WROOM-1U."),
    kit("ESP32-C6-DevKitC-1", "ESP32-C6-WROOM-1", """
J1-1 - 3V3
J1-2 - RST
J1-3 GPIO4 4
J1-4 GPIO5 5
J1-5 GPIO6 6
J1-6 GPIO7 7
J1-7 GPIO0 0
J1-8 GPIO1 1
J1-9 GPIO8 8 | RGB LED
J1-10 GPIO10 10
J1-11 GPIO11 11
J1-12 GPIO2 2
J1-13 GPIO3 3
J1-14 - 5V
J3-2 GPIO16 TX
J3-3 GPIO17 RX
J3-4 GPIO15 15
J3-5 GPIO23 23
J3-6 GPIO22 22
J3-7 GPIO21 21
J3-8 GPIO20 20
J3-9 GPIO19 19
J3-10 GPIO18 18
J3-11 GPIO9 9
J3-13 GPIO13 USB_D+
J3-14 GPIO12 USB_D-
""", "esp32c6/esp32-c6-devkitc-1/user_guide.html", "ESP32-C6-DevKitC-1 v1.2 user guide",
        usb_ports=[_C_BRIDGE, _native("USB-C", "GPIO12/13")], power_inputs=_kit_power("USB-C ports", "J1-1", "J1-14"),
        onboard=_kit_parts(part("RGB LED", "GPIO8", bus="gpio", notes="addressable"),
                           part("J5 jumper", notes="take it off to measure the module's current")),
        notes="Also sold with WROOM-1U."),
    kit("ESP32-C6-DevKitM-1", "ESP32-C6-MINI-1", """
J1-1 - 3V3
J1-2 - RST
J1-3 GPIO2 2
J1-4 GPIO3 3
J1-5 GPIO4 4
J1-6 GPIO5 5
J1-7 GPIO0 0
J1-8 GPIO1 1
J1-9 GPIO8 8 | RGB LED
J1-10 GPIO6 6
J1-11 GPIO7 7
J1-12 GPIO14 14
J1-14 - 5V
J3-2 GPIO16 TX
J3-3 GPIO17 RX
J3-4 GPIO23 23
J3-5 GPIO22 22
J3-6 GPIO21 21
J3-7 GPIO20 20
J3-8 GPIO19 19
J3-9 GPIO18 18
J3-10 GPIO15 15
J3-11 GPIO9 9
J3-13 GPIO13 USB_D+
J3-14 GPIO12 USB_D-
""", "esp32c6/esp32-c6-devkitm-1/user_guide.html", "ESP32-C6-DevKitM-1 user guide",
        usb_ports=[_C_BRIDGE, _native("USB-C", "GPIO12/13")], power_inputs=_kit_power("USB-C ports", "J1-1", "J1-14"),
        onboard=_kit_parts(part("RGB LED", "GPIO8", bus="gpio", notes="addressable"),
                           part("J5 jumper", notes="take it off to measure the module's current")),
        notes="Also sold with MINI-1U."),
    kit("ESP32-C61-DevKitC-1", "ESP32-C61-WROOM-1", """
J1-1 - 3V3
J1-2 - RST
J1-3 GPIO4 4
J1-4 GPIO5 5
J1-5 GPIO6 6
J1-6 GPIO7 7
J1-7 GPIO0 0
J1-8 GPIO1 1
J1-9 GPIO8 8 | RGB LED
J1-10 GPIO29 29
J1-12 GPIO2 2
J1-13 GPIO3 3
J1-14 - 5V
J3-2 GPIO11 TX
J3-3 GPIO10 RX
J3-4 GPIO24 24
J3-5 GPIO23 23
J3-6 GPIO22 22
J3-7 GPIO28 28
J3-8 GPIO27 27
J3-9 GPIO26 26
J3-10 GPIO25 25
J3-11 GPIO9 9
J3-13 GPIO13 USB_D+
J3-14 GPIO12 USB_D-
""", "esp32c61/esp32-c61-devkitc-1/user_guide.html", "ESP32-C61-DevKitC-1 v2.0 user guide",
        usb_ports=[_C_BRIDGE, _native("USB-C", "GPIO12/13")], power_inputs=_kit_power("USB-C ports", "J1-1", "J1-14"),
        onboard=_kit_parts(part("RGB LED", "GPIO8", bus="gpio", notes="addressable"),
                           part("J5 jumper", notes="take it off to measure the module's current")),
        notes="J1-11 is GPIO14 only without PSRAM (this module has PSRAM). Espressif: flashing over the native USB "
              "port isn't fully supported in software yet. Needs 0.5 A at 5 V."),
    kit("ESP32-H2-DevKitM-1", "ESP32-H2-MINI-1", """
J1-1 - 3V3
J1-2 - RST
J1-3 GPIO0 0
J1-4 GPIO1 1
J1-5 GPIO2 2
J1-6 GPIO3 3
J1-7 GPIO13 13 | the 32.768 kHz crystal, when fitted
J1-8 GPIO14 14 | the 32.768 kHz crystal, when fitted
J1-9 GPIO4 4
J1-10 GPIO5 5
J1-12 - VBAT
J1-14 - 5V
J3-2 GPIO24 TX
J3-3 GPIO23 RX
J3-4 GPIO10 10
J3-5 GPIO11 11
J3-6 GPIO25 25
J3-7 GPIO12 12
J3-8 GPIO8 8 | RGB LED
J3-9 GPIO22 22
J3-11 GPIO9 9 | BOOT
J3-13 GPIO27 USB_D+
J3-14 GPIO26 USB_D-
""", "esp32h2/esp32-h2-devkitm-1/user_guide.html", "ESP32-H2-DevKitM-1 v1.2 user guide",
        usb_ports=[_C_BRIDGE, _native("USB-C", "GPIO26/27")],
        power_inputs=[*_kit_power("USB-C to UART port", "J1-1", "J1-14"),
                      power("VBAT pin", "J1-12", notes="3.3 V supply or a battery")],
        onboard=_kit_parts(part("RGB LED", "GPIO8", bus="gpio", notes="addressable"),
                           part("32.768 kHz crystal", "GPIO13 GPIO14", notes="not on boards before PW-2024-02-0362"),
                           part("J5 jumper", notes="take it off to measure the module's current"), boot="GPIO9"),
        notes="Also sold with MINI-1U."),
]

_PICO_PINS = """
GP0 GPIO0 TX | pin 1
GP1 GPIO1 RX | pin 2
GP2 GPIO2 | pin 4
GP3 GPIO3 | pin 5
GP4 GPIO4 SDA | pin 6
GP5 GPIO5 SCL | pin 7
GP6 GPIO6 | pin 9
GP7 GPIO7 | pin 10
GP8 GPIO8 | pin 11
GP9 GPIO9 | pin 12
GP10 GPIO10 | pin 14
GP11 GPIO11 | pin 15
GP12 GPIO12 | pin 16
GP13 GPIO13 | pin 17
GP14 GPIO14 | pin 19
GP15 GPIO15 | pin 20
GP16 GPIO16 MISO | pin 21
GP17 GPIO17 CS | pin 22
GP18 GPIO18 SCK | pin 24
GP19 GPIO19 MOSI | pin 25
GP20 GPIO20 | pin 26
GP21 GPIO21 | pin 27
GP22 GPIO22 | pin 29
RUN - | pin 30, reset
GP26 GPIO26 A0 | pin 31
GP27 GPIO27 A1 | pin 32
AGND - | pin 33
GP28 GPIO28 A2 | pin 34
ADC_VREF - | pin 35
3V3 - 3V3_OUT | pin 36
3V3_EN - | pin 37, low turns the 3.3 V off
VSYS - | pin 39
VBUS - | pin 40
"""
_PICO_POWER = [power("VSYS pin", "VSYS (39)", 1800, 5500, notes="into the board's buck-boost regulator"),
               power("VBUS pin", "VBUS (40)", 5000, 5000, notes="Micro-USB 5 V"),
               power("3V3 pin", "3V3 (36)", notes="the regulator's output; turn the regulator off with 3V3_EN first")]
_PICO_PARTS = [part("User LED", "GPIO25", bus="gpio"), part("SMPS power save", "GPIO23", bus="gpio"),
               part("VBUS sense", "GPIO24", bus="gpio"), part("VSYS / 3", "GPIO29", bus="analog", notes="ADC3"),
               part("BOOTSEL button", notes="hold while plugging in for the USB boot loader")]
_PICO_W_PARTS = [part("Wireless chip", "GPIO23 GPIO24 GPIO25 GPIO29", "CYW43439", "spi",
                      notes="REG_ON GPIO23, DATA GPIO24, CS GPIO25, CLK GPIO29 (also the VSYS / 3 ADC)"),
                 part("User LED", notes="on the wireless chip's WL_GPIO0"),
                 part("VBUS sense", notes="the wireless chip's WL_GPIO2"),
                 part("BOOTSEL button", notes="hold while plugging in for the USB boot loader")]
_PICO_USB = usb("Micro-USB", "native", notes="the chip's own USB 1.1")
_RPI = "https://www.raspberrypi.com/documentation/microcontrollers/pico-series.html"


def _pico(name: str, chip: str, onboard: list[dict], doc: str, url: str) -> dict:
    return board(name, "Raspberry Pi", chip, _PICO_PINS, power_inputs=_PICO_POWER, usb_ports=[_PICO_USB],
                 onboard=onboard, url=url, doc=doc, default_power="usb", footprint="Pico",
                 notes="Default buses from the pico-sdk board header: UART0 GP0/GP1, I2C0 GP4/GP5, SPI0 GP16-GP19. "
                       "Header pin numbers are in the notes; GND pins are left out.")


PICOS = [
    _pico("Raspberry Pi Pico", "RP2040", _PICO_PARTS, "Raspberry Pi Pico documentation (pico-series.html); pico.h", _RPI),
    _pico("Raspberry Pi Pico W", "RP2040", _PICO_W_PARTS, "Raspberry Pi Pico documentation (pico-series.html); pico_w.h", _RPI),
    _pico("Raspberry Pi Pico 2", "RP2350", _PICO_PARTS, "Raspberry Pi Pico 2 Datasheet, release 5 (03/07/2026)",
          "https://datasheets.raspberrypi.com/pico/pico-2-datasheet.pdf"),
    _pico("Raspberry Pi Pico 2 W", "RP2350", _PICO_W_PARTS, "Raspberry Pi Pico 2 W Datasheet, release 3",
          "https://datasheets.raspberrypi.com/picow/pico-2-w-datasheet.pdf"),
]

BUILT_IN: list[dict] = [*MCUS, *MODULES, *XIAO, *DEVKITS, *PICOS]
for _e in BUILT_IN:  # the voltages (#102): an MCU's GPIOs, a board's 3V3 output (controller_volts)
    if _e["kind"] == "mcu" and _e["name"] in IO:
        _e["io"] = IO[_e["name"]]
    if _e["kind"] == "board" and _e["name"] in RAILS:
        _e["rails"] = [RAILS[_e["name"]]]
