"""Serial sources: everything that gives the tracker lines of text (hardware -> signals -> uses).

A source is one serial stream: the UART adapter on the board's debug pins (`uart`), the board's own USB (`usb`, see
usb.py), or a module that decodes one (`analyzer:uart0`, lines pushed in through POST /modules/lines). Each has a
use, decided by the api (PUT /streams; capture never knows about boards):

- main   the session's log: phase rules, resets, wake reasons and the chart markers read it; stored with recordings
- extra  stored with recordings too, in its own tab
- bus    decoded like I2C / SPI (later); not stored as a log
- off    live only

Every line gets the timeline index of its first byte (timeline.py, Timeline.stamp), so all sources share the
current's timeline, also while no current is measured.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from typing import Callable

import serial

from . import hostclock
from .instruments import FAILING, OK, entry
from .lines import LineLog, LineSplitter, decode_line
from .sim import SimUartSerial
from .timeline import Timeline

log = logging.getLogger(__name__)

USES = ("main", "extra", "bus", "off")
STORED_USES = ("main", "extra")  # stored with recordings
DEFAULT_BAUD = 115200  # a UART's speed until the api says (the board on the bench)
READ_TIMEOUT_S = 0.05
RETRY_S = 1.0
READABLE_S = 10.0  # whether what comes in is readable text goes by the last so many seconds
_TEXT = bytes([*range(0x20, 0x7F), 0x09, 0x0A, 0x0D, 0x1B])


class SourceError(RuntimeError):
    pass


class Source:
    """One serial stream and its log. Subclasses read their port (or are fed) and add lines to self.log."""

    kind = "serial"

    def __init__(self, id: str, label: str, use: str = "off", log_size: int = 20000):
        self.id = id
        self.label = label
        self.use = check_use(use)
        self.log = LineLog(id, maxlen=log_size)

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def set_use(self, use: str) -> None:
        self.use = check_use(use)

    def send(self, text: str, eol: str = "\n") -> int:
        raise SourceError(f"{self.label} can't send")

    def set_baud(self, baud: int) -> None:
        raise SourceError(f"{self.label} has no speed to set")

    def state(self) -> dict:
        """What this kind of source adds to its status (port, connected, …)."""
        return {}

    def status(self) -> dict:
        return {"id": self.id, "kind": self.kind, "label": self.label, "use": self.use,
                "lines": self.log.last_seq + 1, **self.state()}


def check_use(use: str) -> str:
    if use not in USES:
        raise SourceError(f"use must be one of {', '.join(USES)}")
    return use


class SerialPortSource(Source):
    """A serial port read all the time (the UART adapter), reopened by itself after a replug. Its port is a setting
    (ports.py; "" = none), which can change while it runs."""

    def __init__(self, id: str, label: str, port: str, timeline: Timeline, use: str = "off",
                 baud: int = DEFAULT_BAUD, path: Callable[[str], str | None] = lambda port: port or None):
        super().__init__(id, label, use)
        self.port = port
        self.path = path  # (port setting) -> what to open now ("sim://": the simulator), None: not plugged in
        self.timeline = timeline
        self.baud = baud
        self.connected = False
        self.error: str | None = None
        self.bytes_read = 0
        self._recent: deque[tuple[float, int, int]] = deque()  # (when, bytes, of which text)
        self._moved = False  # another port was set
        self._ser = None
        self._lock = threading.Lock()
        self._splitter = LineSplitter(byte_time_s=10 / baud)  # 8N1 = 10 bits per byte
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name=f"source-{id}", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=3)
        self._close()

    def _open(self):
        path = self.path(self.port)
        if path is None:
            raise OSError("not plugged in")
        if path.startswith("sim://"):
            return SimUartSerial(self.baud, timeout=READ_TIMEOUT_S)
        return serial.Serial(path, self.baud, timeout=READ_TIMEOUT_S, exclusive=True)

    def set_port(self, port: str) -> None:
        """Another port, or none (""): closed, and the new one opened by the reader thread."""
        with self._lock:
            self.port = port
            self._moved = True

    def _close(self) -> None:
        with self._lock:
            if self._ser is not None:
                try:
                    self._ser.close()
                except Exception:
                    pass
            self._ser = None
            self.connected = False

    def _emit(self, lines) -> None:
        for t, wall, raw in lines:
            self.log.add(wall, t, self.timeline.stamp(t), decode_line(raw))

    def _run(self) -> None:
        while not self._stop.is_set():
            if self._moved:
                self._moved = False
                self._close()
                self.error, self.bytes_read = None, 0
                self._recent.clear()
            if self._ser is None:
                if not self.port:
                    self._stop.wait(READ_TIMEOUT_S)
                    continue
                try:
                    ser = self._open()
                    with self._lock:
                        self._ser = ser
                        self.connected = True
                        self.error = None
                    log.info("%s connected on %s @ %d baud", self.label, self.port, self.baud)
                except Exception as e:
                    if self.error != str(e):
                        log.warning("%s not available: %s", self.label, e)
                    self.error = str(e)
                    for _ in range(int(RETRY_S / READ_TIMEOUT_S)):
                        if self._moved or self._stop.wait(READ_TIMEOUT_S):
                            break
                continue
            try:
                # Block for the first byte only, then take whatever else is waiting: returns right after data
                # arrives instead of after the full timeout, which keeps timestamps tight.
                data = self._ser.read(1)
                if data and self._ser.in_waiting:
                    data += self._ser.read(self._ser.in_waiting)
            except (serial.SerialException, OSError) as e:
                log.warning("%s disconnected: %s", self.label, e)
                self.error = f"disconnected: {e}"
                self._close()
                continue
            now = hostclock.now()
            if data:
                self.bytes_read += len(data)
                self._recent.append((now, len(data), len(data) - len(data.translate(None, _TEXT))))
                self._emit(self._splitter.feed(data, now, hostclock.wall()))
            self._emit(self._splitter.flush_stale(now))

    def set_baud(self, baud: int) -> None:
        if not 300 <= baud <= 12_000_000:
            raise SourceError("baud rate out of range")
        with self._lock:
            if baud != self.baud:
                log.info("%s at %d baud", self.label, baud)
                self._recent.clear()
            self.baud = baud
            self._splitter.byte_time_s = 10 / baud
            if self._ser is not None:
                self._ser.baudrate = baud

    def send(self, text: str, eol: str = "\n") -> int:
        with self._lock:
            if self._ser is None:
                raise SourceError(f"{self.label} not connected ({self.error or 'connecting'})")
            return self._ser.write((text + eol).encode())

    def state(self) -> dict:
        n, text = self.recent()
        return {"port": self.shown_port(), "connected": self.connected, "error": self.error, "baud": self.baud,
                "bytes_read": self.bytes_read, "recent_bytes": n, "readable": round(text / n, 3) if n else None}

    def recent(self) -> tuple[int, int]:
        """Bytes of the last READABLE_S, and how many of them are text: at a wrong speed few are."""
        end = hostclock.now() - READABLE_S
        got = [(n, t) for at, n, t in list(self._recent) if at >= end]
        while self._recent and self._recent[0][0] < end:
            self._recent.popleft()
        return sum(n for n, _ in got), sum(t for _, t in got)

    def shown_port(self) -> str:
        return (self.path(self.port) or self.port) if self.port else ""

    def instrument(self) -> dict:
        """The UART adapter, as one of the bench's instruments."""
        state, detail = (OK, str(self.baud)) if self.connected else (FAILING, "offline")
        return entry(self.id, "UART adapter", self.shown_port(), UART_PROVIDES, state, detail, None if self.connected else self.error)


UART_PROVIDES = [{"kind": "serial", "id": "uart", "label": "UART"}]


def no_uart(on: bool = False) -> dict:
    """Its entry in the list of instruments on a bench without an adapter (on: its port isn't picked yet)."""
    return entry("uart", "UART adapter", "", UART_PROVIDES, on=on)


class ExternalSource(Source):
    """Lines a module decoded itself (the logic analyzer's UART pin, …), pushed in with their unix times on this
    machine's clock (POST /modules/lines)."""

    def __init__(self, id: str, label: str, timeline: Timeline, use: str = "off"):
        super().__init__(id, label, use)
        self.timeline = timeline
        self.last_at: float | None = None  # unix time of the newest line

    def push(self, items: list[dict]) -> dict:
        """items: [{t: unix time of the line's first byte, text}] -> the log, on the timeline."""
        for it in items:
            t = float(it["t"])
            self.log.add(t, self.timeline.time_of(t), self.timeline.stamp(wall=t), str(it["text"]).rstrip("\r\n"))
            self.last_at = t if self.last_at is None else max(self.last_at, t)
        return {"added": len(items)}

    def state(self) -> dict:
        return {"external": True, "last_at": self.last_at}
