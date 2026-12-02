"""UART on one analyzer pin: decoded in Python from the stream's ring buffer, all the time (not around wakes).

The board's TX (or a GPS, …) on one channel, 8N1: the line idles high, a byte starts with a falling edge (the start
bit), then 8 data bits (lowest first) and a high stop bit. Each bit is read in its middle. A start bit that is high
again in its middle is a glitch, a byte whose stop bit is low a framing error (the board lost power, a break, the
wrong speed): both are counted, not kept.

The decoder is stateful: it remembers where it got to (an absolute sample number in the ring), the line's level and
the samples of a byte that isn't all there yet, so a byte across the end of one chunk is read whole with the next,
never lost or doubled. The Framer
then makes lines (a log: up to a newline) or frames (a bus: up to a newline or a quiet gap) out of the bytes; a
partial line waits for the next chunk too.

Numpy does the per-sample work (the pin's bit, the falling edges); Python only touches each byte, so a busy line at
115200 baud is a few thousand iterations a second.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

MIN_SAMPLES_PER_BIT = 4  # below this a bit's middle can't be found reliably: refuse the speed
MAX_LINE = 4000  # a log line (or bus frame) is cut here (capture takes up to 4096 characters)
LOG_IDLE_S = 0.5  # a partial log line is sent anyway after this long without a byte (like capture's UART)
BUS_GAP_BYTES = 20  # a bus frame ends after this many byte times without a byte


class UartError(ValueError):
    pass


def check_speed(rate: int, baud: int) -> None:
    if not 300 <= baud <= 12_000_000:
        raise UartError(f"UART speed {baud} baud out of range")
    if rate / baud < MIN_SAMPLES_PER_BIT:
        raise UartError(f"UART at {baud} baud needs a sample rate of at least {MIN_SAMPLES_PER_BIT * baud / 1e6:.3g} MHz")


@dataclass
class Byte:
    start: int  # absolute sample number of the start bit's falling edge
    end: int  # of the end of the stop bit
    value: int


class Decoder:
    """8N1 bytes on one channel, fed the samples in order, chunk by chunk (whatever is new in the ring)."""

    def __init__(self, rate: int, baud: int, channel: int):
        check_speed(rate, baud)
        self.rate, self.baud, self.channel = rate, baud, channel
        self.bit = rate / baud  # samples per bit
        # where each bit's middle is, from the falling edge: start bit, 8 data bits, stop bit
        self._mid = [int(round((k + 0.5) * self.bit)) for k in range(10)]
        self._need = self._mid[-1] + 1  # samples one byte needs to be read, from its edge
        self._len = int(round(10 * self.bit))
        self.end: int | None = None  # the next sample it expects (None: wherever the data starts)
        self.level = 1  # the line's level just before the tail (idle: high)
        self._tail = b""  # samples of a byte not all here yet, from its falling edge: read with the next chunk
        self.counts = {"bytes": 0, "framing": 0, "glitches": 0, "gaps": 0}

    @property
    def pos(self) -> int | None:
        """Decoded up to here: the line is known to be idle (or in the middle of nothing) before it."""
        return None if self.end is None else self.end - len(self._tail)

    def reset(self, end: int | None = None) -> None:
        """Start again (a new stream, data was lost): from sample `end`, line assumed idle."""
        self.end, self.level, self._tail = end, 1, b""

    def feed(self, first: int, data: bytes) -> list[Byte]:
        """Samples from absolute number `first` on. What was fed before is skipped; if data starts after where the
        last chunk ended, what's in between was lost (the ring overran): start again there."""
        if not data:
            return []
        if self.end is None:
            self.end = first
        if first > self.end:
            self.counts["gaps"] += 1
            self.reset(first)
        skip = self.end - first
        if skip >= len(data):
            return []
        work = self._tail + data[skip:] if self._tail else data[skip:]
        base = self.end - len(self._tail)
        self.end = first + len(data)
        samples = np.frombuffer(work, dtype=np.uint8)
        bits = (samples >> self.channel) & 1
        n = len(bits)
        prev = np.empty(n, dtype=np.uint8)
        prev[0] = self.level
        prev[1:] = bits[:-1]
        falls = np.flatnonzero((prev == 1) & (bits == 0))
        out: list[Byte] = []
        self._tail = b""
        if len(falls):
            b = bits.tobytes()  # fast single-sample reads in the loop
            mid, need = self._mid, self._need
            k = 0
            while k < len(falls):
                f = int(falls[k])
                if f + need > n:  # this byte isn't all here yet: read it with the next chunk, from its edge
                    self._tail, self.level = work[f:], 1
                    return out
                if b[f + mid[0]]:  # high again in the start bit's middle: a glitch
                    self.counts["glitches"] += 1
                    k += 1
                    continue
                v = 0
                for j in range(8):
                    v |= b[f + mid[1 + j]] << j
                if b[f + mid[9]]:
                    out.append(Byte(base + f, base + f + self._len, v))
                    self.counts["bytes"] += 1
                else:
                    self.counts["framing"] += 1
                # the next start bit can only fall after the stop bit's middle
                k = int(np.searchsorted(falls, f + mid[9], side="left"))
        self.level = int(bits[-1])
        return out


@dataclass
class Frame:
    start: int  # sample of the first byte's start bit
    end: int  # of the last byte's end
    data: bytes


class Framer:
    """Bytes -> lines (a log) or frames (a bus). A newline ends one; so does `max_len`; and a quiet gap of `gap`
    samples after the last byte. The bytes of an unfinished one wait for the next chunk."""

    def __init__(self, gap: int, max_len: int = MAX_LINE):
        self.gap = gap
        self.max_len = max_len
        self._buf = bytearray()
        self._start = 0
        self._end = 0

    @classmethod
    def for_log(cls, rate: int) -> Framer:
        return cls(int(LOG_IDLE_S * rate))

    @classmethod
    def for_bus(cls, rate: int, baud: int) -> Framer:
        return cls(int(BUS_GAP_BYTES * 10 * rate / baud))

    def clear(self) -> None:
        self._buf.clear()

    def cut(self) -> list[Frame]:
        """What's read of an unfinished one: the rest won't come (the stream stopped)."""
        return [self._take()] if self._buf else []

    @property
    def pending(self) -> int:
        return len(self._buf)

    @property
    def start(self) -> int:
        """Sample of the first byte of the unfinished one."""
        return self._start

    def _take(self) -> Frame:
        f = Frame(self._start, self._end, bytes(self._buf))
        self._buf.clear()
        return f

    def feed(self, data: list[Byte], upto: int) -> list[Frame]:
        """New bytes, and how far the line has been read (a gap up to there ends the open frame)."""
        out = []
        for byte in data:
            if self._buf and byte.start - self._end >= self.gap:
                out.append(self._take())
            if not self._buf:
                self._start = byte.start
            self._buf.append(byte.value)
            self._end = byte.end
            if byte.value == 0x0A or len(self._buf) >= self.max_len:
                out.append(self._take())
        if self._buf and upto - self._end >= self.gap:
            out.append(self._take())
        return out


def line_text(data: bytes) -> str:
    # a NUL (a wrong speed is full of them) can't be stored as text in the database, and the recording would stop there
    return data.decode("utf-8", "replace").rstrip("\r\n").replace("\0", "\ufffd")
