"""The USB serial ports (and logic analyzers) plugged into this PC, for choosing an instrument's port (Settings >
Instruments), and what an instrument's port setting means.

A port setting is one of:
- "/host-dev/ppk2", "sim://", …  a path, as .env has them (never from the web UI: it only gives the two below)
- "usb:1a86:7523:<serial>:00"    this adapter, whatever its ttyUSB number is now: kept by its serial number, or by the
                                 USB socket it's in ("@1-2.3") when it has none of its own (or two have the same)
- "auto"                         the one that's recognised by its USB ids (the PPK2, the board's own USB)
- ""                             none

Finding them only reads /sys, and whether one may be opened is asked with access(2): no port is opened (opening a
board's USB can reset it or keep it awake).
"""

from __future__ import annotations

import ctypes
import errno
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

# What is known by its USB ids (vendor, product; None = any). The same list is in host-setup/setup.sh, whose rules give
# access to them (host-setup/standalone.py --check compares the two).
KNOWN = {
    ("1915", "c00a"): ("ppk2", "Nordic PPK2"),
    ("303a", "1001"): ("board", "ESP32 USB-Serial/JTAG"),
    ("2e8a", None): ("board", "RP2040 / RP2350 board"),
    ("1a86", "7523"): ("uart", "CH340"),
    ("1a86", "5523"): ("uart", "CH341"),
    ("1a86", "55d3"): ("uart", "CH343"),
    ("1a86", "55d4"): ("uart", "CH9102"),
    ("10c4", "ea60"): ("uart", "CP210x"),
    ("10c4", "ea70"): ("uart", "CP2105"),
    ("0403", "6001"): ("uart", "FT232R"),
    ("0403", "6010"): ("uart", "FT2232"),
    ("0403", "6011"): ("uart", "FT4232"),
    ("0403", "6014"): ("uart", "FT232H"),
    ("0403", "6015"): ("uart", "FT-X"),
    ("0925", "3881"): ("analyzer", "FX2 logic analyzer"),
    ("1d50", "608c"): ("analyzer", "FX2 logic analyzer (fx2lafw)"),
    ("04b4", "8613"): ("analyzer", "FX2 logic analyzer (blank)"),
}
PPK2_DATA_INTERFACE = "01"  # 03 is a second port, unused
# What an instrument's port may be, by kind: the PPK2 only a PPK2, the UART adapter anything else but a PPK2, …
KIND_OF = {"ppk2": ("ppk2",), "uart": ("uart", "unknown", "board"), "usb": ("board", "unknown", "uart")}
AUTO = "auto"
AUTO_KIND = {"ppk2": "ppk2", "usb": "board"}  # the instruments that can be recognised by themselves
PORT_ID = re.compile(r"^usb:[0-9a-f]{4}:[0-9a-f]{4}:[A-Za-z0-9_.~%@-]{1,200}:[0-9a-f]{2}$")
NOT_A_SERIAL = {"", "0", "0001", "00000000", "0000000000000000"}  # what adapters without one of their own say (CP210x: 0001)
CACHE_S = 0.3  # the board's USB is looked for 10 times a second while it's wanted

OK, REFUSED, BLOCKED, GONE = "ok", "refused", "blocked", "gone"


def known(vendor: str, product: str) -> tuple[str, str]:
    """(kind, name) of USB ids; kind "unknown" for what isn't in the list."""
    return KNOWN.get((vendor, product)) or KNOWN.get((vendor, None)) or ("unknown", "")


def access(path: str) -> str:
    """May this process open it? ok, refused (the file's rights: the host's udev rule), blocked (the container's device
    rules) or gone. Without opening it."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.access(os.fsencode(path), os.R_OK | os.W_OK) == 0:
        return OK
    e = ctypes.get_errno()
    return BLOCKED if e == errno.EPERM else GONE if e in (errno.ENOENT, errno.ENOTDIR, errno.ENODEV) else REFUSED


@dataclass(frozen=True)
class Port:
    id: str  # "usb:…", what a port setting keeps
    kind: str  # ppk2 | board | uart | analyzer | unknown
    name: str
    vendor: str
    product: str
    serial: str | None  # None: it has none of its own
    socket: str  # the USB socket it's in: "1-2.3"
    path: str  # what to open
    access: str = OK

    @property
    def node(self) -> str:
        return os.path.basename(self.path)

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "name": self.name, "ids": f"{self.vendor}:{self.product}",
                "serial": self.serial, "socket": self.socket, "node": self.node, "access": self.access,
                "by": "socket" if ":@" in self.id else "serial"}


def port_id(vendor: str, product: str, serial: str | None, socket: str, interface: str) -> str:
    who = quote(serial, safe="") if serial else f"@{socket}"
    return f"usb:{vendor}:{product}:{who}:{interface}"


def _read(p: Path) -> str:
    try:
        return p.read_text(errors="replace").strip()
    except OSError:
        return ""


class Finder:
    """What's plugged in, from /sys."""

    sim = False

    def __init__(self, dev: str = "/dev", sys_root: str = "/sys", usb_root: str = "/dev/bus/usb"):
        self.dev, self.sys, self.usb_root = dev, Path(sys_root), usb_root
        self._lock = threading.Lock()
        self._cached: tuple[float, list[Port]] = (0.0, [])

    # what's there ------------------------------------------------------------------------------------------
    def serial(self) -> list[Port]:
        with self._lock:
            at, ports = self._cached
            if time.monotonic() - at > CACHE_S:
                ports = self._look()
                self._cached = (time.monotonic(), ports)
            return ports

    def _look(self) -> list[Port]:
        found = []
        for tty in sorted([*self.sys.glob("class/tty/ttyACM*"), *self.sys.glob("class/tty/ttyUSB*")],
                          key=lambda p: (p.name[:6], int(re.sub(r"\D", "", p.name) or 0))):
            d = Path(os.path.realpath(tty / "device"))
            while d != d.parent and not (d / "bInterfaceNumber").exists():  # ttyUSB*: one level above its port
                d = d.parent
            interface, usb = _read(d / "bInterfaceNumber"), d.parent
            vendor, product = _read(usb / "idVendor"), _read(usb / "idProduct")
            if not (interface and vendor and product):
                continue
            kind, name = known(vendor, product)
            if kind == "ppk2" and interface != PPK2_DATA_INTERFACE:
                continue
            serial = _read(usb / "serial")
            found.append((Port("", kind, _read(usb / "product") or name or "USB serial port", vendor, product,
                               None if serial in NOT_A_SERIAL else serial, usb.name, f"{self.dev}/{tty.name}"), interface))
        same = [(p.vendor, p.product, p.serial, i) for p, i in found]
        out = []
        for p, i in found:
            own = p.serial if p.serial and same.count((p.vendor, p.product, p.serial, i)) == 1 else None
            out.append(Port(port_id(p.vendor, p.product, own, p.socket, i), p.kind, p.name, p.vendor, p.product, own,
                            p.socket, p.path))
        return out

    def analyzers(self) -> list[Port]:
        """Logic analyzers: raw USB devices, opened by their module (access is what this container may do; the module's
        runs as the same user with the same rule)."""
        out = []
        for d in sorted(self.sys.glob("bus/usb/devices/*")):
            vendor, product = _read(d / "idVendor"), _read(d / "idProduct")
            kind, name = known(vendor, product)
            if kind == "analyzer":
                try:
                    path = f"{self.usb_root}/{int(_read(d / 'busnum')):03d}/{int(_read(d / 'devnum')):03d}"
                except ValueError:
                    continue
                out.append(Port(port_id(vendor, product, None, d.name, "00"), kind, name, vendor, product, None, d.name, path))
        return out

    def access(self, p: Port) -> str:
        return access(p.path)

    def listed(self, ports: list[Port]) -> list[dict]:
        return [{**p.to_dict(), "access": self.access(p)} for p in ports]

    # a port setting ----------------------------------------------------------------------------------------
    def find(self, instrument: str, port: str) -> Port | None:
        """The plugged-in port a setting means now, if it's one that's found on USB."""
        if port == AUTO:
            return next((p for p in self.serial() if p.kind == AUTO_KIND.get(instrument)), None)
        if port.startswith("usb:"):
            ports = self.serial()
            hit = next((p for p in ports if p.id == port), None)
            v, product, who, i = port.split(":")[1:]
            if hit is None and who.startswith("@"):  # kept by its socket when it had a twin; alone it goes by its serial
                hit = next((p for p in ports if (p.vendor, p.product, p.socket) == (v, product, who[1:])
                            and p.id.endswith(f":{i}")), None)
            return hit  # by a serial number that two have now: neither, until one is picked
        real = os.path.realpath(port) if port and "://" not in port else None
        return next((p for p in self.serial() if real in (p.path, os.path.realpath(p.path))), None) if real else None

    def path(self, instrument: str, port: str) -> str | None:
        """What to open for a setting; None: not plugged in (a path is opened as it is)."""
        if port == AUTO or port.startswith("usb:"):
            p = self.find(instrument, port)
            return p.path if p else None
        return port or None


class SimFinder(Finder):
    """A bench on simulated devices: made-up ports, and never a real one, so nothing on this PC can be picked."""

    sim = True

    def __init__(self):
        super().__init__()
        self.unplugged: set[str] = set()  # POST /sim/ports
        self.refused: set[str] = set()
        self.there: dict[str, object] = {}  # node -> () -> the simulated device is plugged in (service.py)

    def serial(self) -> list[Port]:
        made_up = [
            ("ppk2", "PPK2", "1915", "c00a", "SIMPPK2", "1-1", "ttyACM0", "01"),
            ("board", "USB JTAG/serial debug unit", "303a", "1001", "02:00:00:00:00:01", "1-2", "ttyACM1", "00"),
            ("uart", "FT232R USB UART", "0403", "6001", "SIMFTDI1", "1-3", "ttyUSB0", "00"),
            ("uart", "USB Serial", "1a86", "7523", None, "1-4.2", "ttyUSB1", "00"),
            ("unknown", "Some adapter", "1234", "5678", "SIM5678", "1-5", "ttyUSB2", "00"),
        ]
        return [Port(port_id(v, p, s, sock, i), k, n, v, p, s, sock, f"/sim-dev/{node}")
                for k, n, v, p, s, sock, node, i in made_up if node not in self.unplugged and self.there.get(node, lambda: True)()]

    def analyzers(self) -> list[Port]:
        p = Port(port_id("1d50", "608c", None, "1-6", "00"), "analyzer", "FX2 logic analyzer (fx2lafw)", "1d50", "608c",
                 None, "1-6", "/sim-dev/fx2")
        return [] if p.node in self.unplugged else [p]

    def access(self, p: Port) -> str:
        return REFUSED if p.node in self.refused else OK

    def find(self, instrument: str, port: str) -> Port | None:
        if port == "sim://":  # .env's: one of the made-up ones
            port = AUTO if instrument in AUTO_KIND else port_id("0403", "6001", "SIMFTDI1", "1-3", "00")
        return super().find(instrument, port)

    def path(self, instrument: str, port: str) -> str | None:
        if port == "sim://":
            return port
        p = self.find(instrument, port) if port else None
        if p and p.node in self.refused:
            return p.path  # there's no such file: opening it fails
        return "sim://" if p else None
