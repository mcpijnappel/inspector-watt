"""Serial log lines (any source: the UART adapter, the board's USB, a module): line splitting, timestamping and a
thread-safe log of recent lines."""

from __future__ import annotations

import itertools
import threading
from collections import deque
from dataclasses import dataclass

from . import storable


@dataclass
class LogLine:
    source: str  # the source id ("uart", "usb", "analyzer:uart0")
    seq: int
    wall: float  # unix time of the line's first byte
    at: float  # host time (hostclock.now) of the line's first byte
    sample_idx: int | None  # timeline index at that moment (None: a source without a timeline)
    text: str
    gap: dict | None = None  # not a line: from sample_idx to gap["end_idx"] lines were lost, gap["reason"] says why

    def to_dict(self) -> dict:
        return {"source": self.source, "seq": self.seq, "wall": self.wall, "sample_idx": self.sample_idx, "text": self.text,
                **({"gap": self.gap} if self.gap else {})}


class LineSplitter:
    """Splits a byte stream into lines. Each line is stamped with the time its first byte came in.

    One read returns many bytes at once; the read time is when the *last* byte arrived. Earlier bytes are
    back-dated by the byte time (a UART: 10 bits / baud), so lines in one read get their own timestamps.
    A partial line is emitted anyway after `idle_s` without new bytes, or when it reaches `max_len`."""

    def __init__(self, idle_s: float = 0.5, max_len: int = 4096, byte_time_s: float = 0.0):
        self.idle_s = idle_s
        self.byte_time_s = byte_time_s
        self.max_len = max_len
        self._buf = bytearray()
        self._t_first: tuple[float, float] | None = None  # (host time, wall) of first byte in _buf
        self._t_last = 0.0

    def feed(self, data: bytes, at: float, wall: float) -> list[tuple[float, float, bytes]]:
        out = []
        if data:
            self._t_last = at
        pos = 0
        for chunk in data.splitlines(keepends=True):
            if not self._buf:
                back = (len(data) - 1 - pos) * self.byte_time_s
                self._t_first = (at - back, wall - back)
            pos += len(chunk)
            self._buf += chunk
            if self._buf.endswith(b"\n") or len(self._buf) >= self.max_len:
                out.append((*self._t_first, bytes(self._buf)))
                self._buf.clear()
        return out

    def flush_stale(self, at: float) -> list[tuple[float, float, bytes]]:
        if self._buf and at - self._t_last >= self.idle_s:
            line = (*self._t_first, bytes(self._buf))
            self._buf.clear()
            return [line]
        return []

    def flush(self) -> list[tuple[float, float, bytes]]:
        """What came in of a line that won't go on (the port is gone)."""
        out = [(*self._t_first, bytes(self._buf))] if self._buf else []
        self._buf.clear()
        return out


def decode_line(raw: bytes) -> str:
    return raw.decode("utf-8", "replace").rstrip("\r\n")


class LineLog:
    """Bounded log of one source's recent lines; readers poll with the last sequence number they saw. The lines of
    every source come in here: what the database can't hold is replaced (Live shows what a recording has)."""

    def __init__(self, source: str, maxlen: int = 20000):
        self.source = source
        self._lines: deque[LogLine] = deque(maxlen=maxlen)
        self._next_seq = 0
        self._lock = threading.Lock()

    @property
    def last_seq(self) -> int:
        return self._next_seq - 1

    def add(self, wall: float, at: float, sample_idx: int | None, text: str) -> LogLine:
        with self._lock:
            line = LogLine(self.source, self._next_seq, wall, at, sample_idx, storable.text(text))
            self._lines.append(line)
            self._next_seq += 1
            return line

    def add_gap(self, wall: float, at: float, start_idx: int, end_idx: int, reason: str) -> None:
        """Lines of this stretch were lost (the source was away): an entry of its own, where the stretch begins."""
        with self._lock:
            reason = storable.text(reason)
            text = f"[{(end_idx - start_idx) * 1e-5:.2f} s of the log are missing: {reason}]"
            self._lines.append(LogLine(self.source, self._next_seq, wall, at, start_idx, text, {"end_idx": end_idx, "reason": reason}))
            self._next_seq += 1

    def gaps_in(self, start: int, end: int) -> list[LogLine]:
        """The gaps that overlap timeline indices [start, end)."""
        with self._lock:
            return [ln for ln in self._lines if ln.gap and ln.sample_idx < end and ln.gap["end_idx"] > start]

    def seq_before(self, sample_idx: int) -> int:
        """Sequence number of the last line that arrived before timeline index `sample_idx`."""
        with self._lock:
            for line in reversed(self._lines):
                if not line.gap and line.sample_idx is not None and line.sample_idx < sample_idx:
                    return line.seq
            return (self._lines[0].seq - 1) if self._lines else self._next_seq - 1

    def any_in(self, start: int, end: int) -> bool:
        """A line that came in during timeline indices [start, end)?"""
        with self._lock:
            return any(not ln.gap and ln.sample_idx is not None and start <= ln.sample_idx < end for ln in self._lines)

    def after(self, seq: int, limit: int = 1000) -> list[LogLine]:
        with self._lock:
            if not self._lines:
                return []
            first = self._lines[0].seq
            start = max(0, seq + 1 - first)
            return list(itertools.islice(self._lines, start, start + limit))
