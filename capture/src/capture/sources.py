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

A source that was away (the adapter unplugged, the analyzer off USB) says which stretch of its log is missing: an
entry in the log (LineLog.add_gap), a log_gap event in a recording. Only what is known to be lost: not a quiet log, not a
source that was never there or isn't stored, not a board that sleeps, and not a port closed on purpose.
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
from .timeline import Timeline, placeable, unplaced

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
        self.away: tuple[int, float, float, str] | None = None  # now: since which index, wall and host time, and why

    def gone(self, timeline: Timeline, reason: str, at: float | None = None) -> None:
        """What comes from now on (or from host time `at` on) is lost."""
        if self.away is None and self.use in STORED_USES:
            at = hostclock.now() if at is None else at
            self.away = (timeline.stamp(at), timeline.wall_of(at), at, reason)

    def back(self, timeline: Timeline, at: float | None = None) -> None:
        """It's read again: what it missed goes into the log, as a gap."""
        if self.away is not None:
            (idx, wall, host, reason), self.away = self.away, None
            end = timeline.stamp(at)
            if end > idx:
                self.log.add_gap(wall, host, idx, end, reason)

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def set_use(self, use: str) -> None:
        self.use = check_use(use)
        if self.use not in STORED_USES:
            self.away = None  # not a log any more: nothing of it is lost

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
                self.away = None  # another port: on purpose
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
                    self.back(self.timeline)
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
                self._emit(self._splitter.flush())
                self.gone(self.timeline, f"the {self.label} adapter was disconnected")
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


def unplaceable(*times) -> list:
    """Those of the times (None: not given) that can't be placed on the timeline."""
    return [t for t in times if t is not None and not placeable(t)]


_UNKNOWN = {}  # a reading at times that can't be placed: as if it wasn't sent (not: "it doesn't read it")


class ExternalSource(Source):
    """Lines a module decoded itself (the logic analyzer's UART pin, …), pushed in with their unix times on this
    machine's clock (POST /modules/lines)."""

    def __init__(self, id: str, label: str, timeline: Timeline, use: str = "off"):
        super().__init__(id, label, use)
        self.timeline = timeline
        self.last_at: float | None = None  # unix time of the newest line
        self._run: str | None = None  # the module's run (it makes one up when it starts) and which items of it came in
        self._next = 0
        self._upto: float | None = None  # how far it has read (unix time)

    def push(self, items: list[dict], run: str | None = None, first: int = 0, away: dict | None = None,
             reading: dict | None = None) -> dict:
        """items: [{t: unix time of the line's first byte, text}] -> the log, on the timeline. One with `gap` (why) isn't
        a line: what came from t to end_t is lost. run, first: the module's run and the number of the first item in it,
        so items that are sent again after an answer that got lost aren't added twice. away: {since, reason} while the
        module can't read it at all. reading: {since, upto} of this run; another run going on later than the one before
        got to has missed what's in between. None: it isn't reading it, on purpose. A time that can't be placed
        (timeline.placeable) leaves its item out, makes the away start now and the reading as if it wasn't sent; the
        rest is taken, and capture's log says so."""
        if reading is not None and not self._placed(reading["since"], reading.get("upto"), what="readings ignored"):
            reading = _UNKNOWN
        if run is not None:
            if run != self._run:
                if reading and reading is not _UNKNOWN and self._upto is not None and self.use in STORED_USES:
                    self._gap(self._upto, reading["since"], "the module that reads it was restarted")
                self._run, self._next, self._upto = run, 0, None
            items, first = items[max(0, self._next - first):], max(first, self._next)
            self._next = max(self._next, first + len(items))
        if items or away is None:
            self.away = None
        wrong = []
        for it in items:
            bad = unplaceable(it["t"], (it.get("end_t") or None) if it.get("gap") else None)
            if bad:
                wrong.append(bad[0])
                continue
            t = float(it["t"])
            if it.get("gap"):
                self._gap(t, float(it["end_t"] or t), str(it["gap"]))
                continue
            self.log.add(t, self.timeline.time_of(t), self.timeline.stamp(wall=t), str(it["text"]).rstrip("\r\n"))
            self.last_at = t if self.last_at is None else max(self.last_at, t)
        if away is not None:
            since = away["since"]
            at = self.timeline.time_of(float(since)) if self._placed(since, what="away from now instead") else None
            self.gone(self.timeline, str(away["reason"]), at)
        if reading is None:
            self._upto = None
        elif reading is not _UNKNOWN and reading["upto"] is not None:
            self._upto = reading["upto"]
        unplaced.note(self.id, "lines left out", len(wrong), wrong and wrong[0])
        return {"added": len(items) - len(wrong), "skipped": len(wrong)}

    def _placed(self, *times, what: str) -> bool:
        """The times (None: not given) can be placed on the timeline; if not, capture's log says what happens instead."""
        bad = unplaceable(*times)
        unplaced.note(self.id, what, 1 if bad else 0, bad and bad[0])
        return not bad

    def set_use(self, use: str) -> None:
        super().set_use(use)
        if use not in STORED_USES:
            self._upto = None  # not read as a log any more, on purpose

    def _gap(self, t: float, end_t: float, reason: str) -> None:
        """What came between two unix times is lost."""
        a, b = self.timeline.stamp(wall=t), self.timeline.stamp(wall=end_t)
        if b > a:
            self.log.add_gap(t, self.timeline.time_of(t), a, b, reason)

    def state(self) -> dict:
        return {"external": True, "last_at": self.last_at}
