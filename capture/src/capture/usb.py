"""The board's own USB serial port (ESP32 USB-Serial/JTAG), next to the PPK2 and the debug UART.

It is connected through an adapter that blocks the 5 V, so the PPK2 keeps powering the board. The port is kept
closed unless someone asks for it: the firmware counts USB as connected only while the host has the port open and
reads it. Closed, the firmware behaves as if nothing is plugged in (no debug menu, deep sleep allowed). Open, it
shows its debug menu at boot and doesn't deep-sleep, and the port vanishes whenever the board sleeps or resets.

Opening keeps DTR and RTS as the kernel sets them (both on). Clearing them one after the other passes through
RTS on + DTR off, which resets the chip.

It is also a serial source (`usb`, see sources.py). With its use "off" it is the console only, open on demand. With
any other use (a main or extra log) the port is kept open whenever the board's USB is there, so the firmware sees
USB connected all that time.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from typing import Callable

import serial

from . import hostclock
from .instruments import FAILING, IDLE, OK, entry
from .lines import LineSplitter, decode_line
from .sources import Source, SourceError
from .timeline import Timeline

log = logging.getLogger(__name__)

PROVIDES = [{"kind": "serial", "id": "usb", "label": "USB"}]
READ_TIMEOUT_S = 0.05
REFUSED_S = 1.0  # right after the board woke, opening the port can fail for a moment
POLL_S = 0.1  # how often to look for the port while it's wanted but missing (the boot menu waits only ~5 s)
BAUD = 115200  # ignored by USB-Serial/JTAG

# A menu: a title between dashes ("--- DEBUG MENU ---"), then option lines like "  [n]  Continue normally".
MENU_TITLE = re.compile(r"^\s*-{2,}\s*([^-\s].*?)\s*-{2,}\s*$")
MENU_OPTION = re.compile(r"^\s*\[(\S{1,8})\]\s+(.+?)\s*$")
MENU_SEPARATOR = re.compile(r"^\s*-*\s*$")


class UsbError(SourceError):
    pass


class MenuParser:
    """Finds a key menu in the output, so a UI can show it as buttons. It stays up until a key is sent."""

    def __init__(self):
        self.menu: dict | None = None
        self._building: dict | None = None

    def feed(self, text: str, wall: float) -> None:
        m = MENU_TITLE.match(text)
        if m:
            self._building = {"title": m.group(1), "options": [], "at": wall}
            return
        if self._building is None:
            return
        opt = MENU_OPTION.match(text)
        if opt:
            self._building["options"].append({"key": opt.group(1), "label": opt.group(2)})
        elif MENU_SEPARATOR.match(text):
            pass
        else:  # first other line ("Waiting for input..."): the menu is complete
            if self._building["options"]:
                self.menu = {**self._building, "prompt": text.strip()}
            self._building = None

    def clear(self) -> None:
        self.menu = None
        self._building = None


class UsbManager(Source):
    def __init__(self, port: str, sim_factory=None, timeline: Timeline | None = None, use: str = "off",
                 path: Callable[[str], str | None] = lambda port: port or None):
        super().__init__("usb", "USB", use, log_size=5000)
        self.port = port  # a port setting (ports.py), "" = none; it can change while this runs (set_port)
        self.path_of = path  # (port setting) -> what to open now, None: not plugged in
        self._moved = False
        self.sim_factory = sim_factory  # () -> a fake serial port, for "sim://"
        self.timeline = timeline  # None: lines without a stream index
        self.menu = MenuParser()
        self.wanted = False  # someone has the console open
        self.held = False  # flashing: the port belongs to esptool, never open it here
        self.connected = False
        self.error: str | None = None
        self.opened_at: float | None = None
        self._refused_at: float | None = None  # since when the port is there but can't be opened (host time)
        self._ser = None
        self._lock = threading.Lock()
        self._splitter = LineSplitter(byte_time_s=0.0)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="usb", daemon=True)

    # lifecycle -------------------------------------------------------------------------------------------
    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=3)
        self._close()

    def present(self) -> bool:
        """The port exists: the board is powered and awake (it disappears in deep sleep)."""
        path = self.path()
        if path is None:
            return False
        if path.startswith("sim://"):
            return self.sim_factory is not None and self.sim_factory.present
        return os.path.exists(path)

    @property
    def sim(self) -> bool:
        return self.sim_factory is not None

    def path(self) -> str | None:
        """What the port setting means now (None: the port isn't there)."""
        return self.path_of(self.port) if self.port else None

    def shown_port(self) -> str:
        return (self.path() or self.port) if self.port else ""

    def set_port(self, port: str) -> None:
        """Another port, or none (""): closed, and the new one opened when it's wanted."""
        self.port = port
        self.wanted = False
        self._moved = True

    def _open(self):
        path = self.path()
        if path is None:
            raise OSError("not plugged in")
        if path.startswith("sim://"):
            return self.sim_factory.open()
        return serial.Serial(path, BAUD, timeout=READ_TIMEOUT_S, exclusive=True)

    def _close(self) -> None:
        with self._lock:
            if self._ser is not None:
                try:
                    self._ser.close()
                except Exception:
                    pass
            self._ser = None
            self.connected = False
            self.opened_at = None
        self.menu.clear()

    def _emit(self, lines) -> None:
        for t, wall, raw in lines:
            text = decode_line(raw)
            self.log.add(wall, t, self.timeline.stamp(t) if self.timeline else None, text)
            self.menu.feed(text, wall)

    def _refused(self, why: str | None = None) -> None:
        """The port is there, but can't be opened (why; None: no longer): what the board says then is lost. Not the
        moment after the board woke, when it can't be opened yet."""
        if self.timeline is None:
            return
        now = hostclock.now()
        if why is None:
            self._refused_at = None
            self.back(self.timeline)
        elif self._refused_at is None:
            self._refused_at = now
        elif now - self._refused_at >= REFUSED_S:
            self.gone(self.timeline, f"the board's USB couldn't be opened ({why})", self._refused_at)

    @property
    def keep_open(self) -> bool:
        """Open the port whenever the board's USB is there: the console is open, or its lines are used."""
        return self.wanted or self.use != "off"

    def _run(self) -> None:
        while not self._stop.is_set():
            if self._moved:
                self._moved = False
                self._close()
                self.error = None
            if self._ser is None:
                if not self.keep_open or self.held or not self.present():
                    self._refused()  # closed on purpose, or the board sleeps: nothing more is lost
                    self._stop.wait(POLL_S)
                    continue
                try:
                    ser = self._open()
                    with self._lock:
                        self._ser = ser
                        self.connected = True
                        self.opened_at = time.time()
                        self.error = None
                    self._refused()
                    log.info("Board USB opened on %s", self.port)
                except Exception as e:  # vanished again, busy, no permission, ...
                    if self.error != str(e):
                        log.warning("Board USB not available: %s", e)
                    self.error = str(e)
                    self._refused(self.error)
                    self._stop.wait(POLL_S)
                continue
            if not self.keep_open or self.held:
                self._close()
                log.info("Board USB closed")
                continue
            try:
                data = self._ser.read(1)
                if data and self._ser.in_waiting:
                    data += self._ser.read(self._ser.in_waiting)
            except (serial.SerialException, OSError) as e:
                # Normal: the board went to sleep or reset. Reopened as soon as it's back.
                log.info("Board USB gone: %s", e)
                self._close()
                continue
            now = hostclock.now()
            if data:
                self._emit(self._splitter.feed(data, now, hostclock.wall()))
            self._emit(self._splitter.flush_stale(now))

    # commands --------------------------------------------------------------------------------------------
    def set_wanted(self, on: bool) -> None:
        self.wanted = on

    def hold(self) -> None:
        """For flashing: close the port and keep it closed until release()."""
        self.held = True
        deadline = time.monotonic() + 2.0
        while self._ser is not None and time.monotonic() < deadline:
            time.sleep(0.02)
        if self._ser is not None:
            self._close()

    def release(self) -> None:
        self.held = False

    def send(self, text: str, eol: str = "\n") -> int:
        with self._lock:
            if self._ser is None:
                raise UsbError("Board USB is not open" + (" (flashing)" if self.held else ""))
            n = self._ser.write((text + eol).encode())
        self.menu.clear()
        return n

    def state(self) -> dict:
        return {
            "port": self.shown_port(),
            "present": self.present(),
            "wanted": self.wanted,
            "connected": self.connected,
            "held": self.held,
            "error": self.error,
            "opened_at": self.opened_at,
            "menu": self.menu.menu,
        }

    def instrument(self) -> dict:
        """The board's USB, as one of the bench's instruments. Its port disappears while the board deep-sleeps: that's
        not an error, and neither is a closed console."""
        present = self.present()
        if self.error and (self.wanted or (self.keep_open and present)):
            state, detail = FAILING, "console failing" if self.wanted else "can't be opened"
        elif self.held:
            state, detail = OK, "flashing"
        elif self.wanted:
            state, detail = OK, "console open" if present else "console open · asleep"
        elif self.keep_open and present:
            state, detail = OK, "open"  # its lines are used as a log
        else:
            state, detail = IDLE, "closed" if present else "asleep"
        return entry(self.id, "Board USB", self.shown_port(), PROVIDES, state, detail, self.error if state == FAILING else None)
