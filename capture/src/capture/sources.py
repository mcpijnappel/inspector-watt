"""Serial sources: everything that gives the tracker lines of text (hardware -> signals -> uses).

A source is one serial stream: the UART adapter on the board's debug pins (`uart`), the board's own USB (`usb`, see
usb.py), or a module that decodes one (`analyzer:uart0`, lines pushed in through POST /modules/lines). Each has a
use, decided by the api (PUT /streams; capture never knows about boards):

- main   the session's log: phase rules, resets, wake reasons and the chart markers read it; stored with recordings
- extra  stored with recordings too, in its own tab
- bus    decoded like I2C / SPI (later); not stored as a log
- off    live only

Every line gets the PPK2 sample index of its first byte (Timeline.stamp), so all sources share the current's
timeline. Power and the clock always come from the PPK2.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

import serial

from .clocksync import ClockSync
from .lines import LineLog, LineSplitter, decode_line

log = logging.getLogger(__name__)

USES = ("main", "extra", "bus", "off")
STORED_USES = ("main", "extra")  # stored with recordings
DEFAULT_BAUD = 115200  # a UART's speed until the api says (the board on the bench)
READ_TIMEOUT_S = 0.05
RETRY_S = 1.0


class SourceError(RuntimeError):
    pass


class Timeline:
    """The PPK2 sample clock, which every signal is placed on: a moment (host monotonic time, or unix time on this
    machine's clock) -> PPK2 stream index. None while the PPK2 isn't streaming (there is no timeline then)."""

    def __init__(self, clock: ClockSync, streaming: Callable[[], bool]):
        self.clock = clock
        self._streaming = streaming

    def stamp(self, mono: float | None = None, wall: float | None = None) -> int | None:
        if not self._streaming():
            return None
        if mono is None:
            mono = time.monotonic() if wall is None else time.monotonic() - (time.time() - wall)
        return self.clock.index_at(mono)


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
    """A serial port read all the time (the UART adapter), reopened by itself after a replug."""

    def __init__(self, id: str, label: str, port: str, timeline: Timeline, use: str = "off",
                 baud: int = DEFAULT_BAUD, opener: Callable[[int], object] | None = None):
        super().__init__(id, label, use)
        self.port = port
        self.timeline = timeline
        self.baud = baud
        self.opener = opener  # (baud) -> a fake serial port, for "sim://"
        self.connected = False
        self.error: str | None = None
        self.bytes_read = 0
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
        if self.opener is not None:
            return self.opener(self.baud)
        return serial.Serial(self.port, self.baud, timeout=READ_TIMEOUT_S, exclusive=True)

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
        for mono, wall, raw in lines:
            self.log.add(wall, mono, self.timeline.stamp(mono), decode_line(raw))

    def _run(self) -> None:
        while not self._stop.is_set():
            if self._ser is None:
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
                    self._stop.wait(RETRY_S)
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
            now = time.monotonic()
            if data:
                self.bytes_read += len(data)
                self._emit(self._splitter.feed(data, now, time.time()))
            self._emit(self._splitter.flush_stale(now))

    def set_baud(self, baud: int) -> None:
        if not 300 <= baud <= 12_000_000:
            raise SourceError("baud rate out of range")
        with self._lock:
            if baud != self.baud:
                log.info("%s at %d baud", self.label, baud)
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
        return {"port": self.port, "connected": self.connected, "error": self.error, "baud": self.baud,
                "bytes_read": self.bytes_read}


class ExternalSource(Source):
    """Lines a module decoded itself (the logic analyzer's UART pin, …), pushed in with their unix times on this
    machine's clock (POST /modules/lines)."""

    def __init__(self, id: str, label: str, timeline: Timeline, use: str = "off"):
        super().__init__(id, label, use)
        self.timeline = timeline
        self.last_at: float | None = None  # unix time of the newest line

    def push(self, items: list[dict]) -> dict:
        """items: [{t: unix time of the line's first byte, text}] -> the log, on the PPK2 timeline."""
        untimed = 0
        for it in items:
            t = float(it["t"])
            idx = self.timeline.stamp(wall=t)
            if idx is None:
                untimed += 1
            mono = time.monotonic() - (time.time() - t)
            self.log.add(t, mono, idx, str(it["text"]).rstrip("\r\n"))
            self.last_at = t if self.last_at is None else max(self.last_at, t)
        return {"added": len(items), "untimed": untimed}

    def state(self) -> dict:
        return {"external": True, "last_at": self.last_at}
