"""Are the wires on the right channels? Counted on the samples the analyzer streams anyway (GET /check).

I2C: SDA and SCL the wrong way round still give edges and even "messages", so nothing shows it. What does: between a
start (data falls while the clock is high) and the next start or stop (data rises while the clock is high) the clock
ticks 9 times per byte, plus once for that start or stop itself. In the right order every message fits that; with the
wires swapped none does, whatever is sent. Both orders are counted. A verdict comes after MIN_MESSAGES messages that
fit, and "swapped" only when the other order fits and this one doesn't: a false warning is worse than a late one.

- ok        the messages fit the order in the settings
- swapped   they fit the other order
- nonsense  neither: not I2C, a clip that's off, noise
- quiet     nothing changes on the two wires
- checking  not enough seen yet
- off       nothing is read (not streaming; a UART: not used as a log)

A verdict stays while the bus is idle (a board sleeps for minutes), until new messages say otherwise, the wiring in the
settings changes or the stream starts again (clips may have moved).

UART, when it's a log (a bus may well send binary): the share of readable text among its bytes. A wrong speed also shows
as bytes without a stop bit: they aren't readable. "unreadable" only when not even one line's worth of text came: what a
chip's boot loader prints at another speed than the firmware is no reason to warn.
"""

from __future__ import annotations

import logging
import time
from collections import deque

import numpy as np

log = logging.getLogger("analyzer.check")

POLL_S = 0.5
CHUNK = 1 << 17  # samples at once: they fit in the processor's cache
MAX_EDGES = 50_000  # per step, about: a busy bus says enough in a part of its samples
MIN_MESSAGES = 20  # that fit, before it says ok or swapped
FITS = 0.6  # of an order's messages, at least: it's that order (noise breaks some)
FITS_NOT = 0.05  # at most: it isn't
STOPS = 0.25  # of the messages that fit, at least, end in a stop: SPI transfers of 8 bytes (64 ticks: 7 x 9 + 1) don't
NONSENSE_S = 20.0  # what came in that long: longer than any message
NONSENSE_MESSAGES = 100
NONSENSE_EDGES = 2000
QUIET_S = 10.0

READABLE_S = 10.0  # a log's readable text goes by the last so many seconds
JUDGE_S = 5.0  # and not sooner after its first byte: text may follow a boot loader's bytes
MIN_BYTES = 64
READABLE = 0.9  # more of it: readable
UNREADABLE = 0.6  # less, without a run of text this long: not
TEXT_RUN = 16
TEXT = np.zeros(256, dtype=bool)
TEXT[[*range(0x20, 0x7F), 0x09, 0x0A, 0x0D, 0x1B]] = True


class Order:
    """One way round: the messages among the states of the two wires (bit 0 data, bit 1 clock), and how many fit."""

    def __init__(self):
        self._open = False  # in a message
        self._ticks = 0  # the clock's ticks since the last start or stop
        self.clear()

    def clear(self) -> None:
        """Count again (a message that goes on does go on)."""
        self.messages = self.fits = self.stopped = 0

    def cut(self) -> None:
        """Samples are missing here: a message across it can't be counted."""
        self._open = False

    def feed(self, prev: np.ndarray, cur: np.ndarray) -> tuple[int, int]:
        """The states before and after each change. How many messages ended in them, and how many of those fit."""
        tick = np.cumsum((~prev & cur) >> 1 & 1, dtype=np.int64)  # the clock's rises
        # the clock high before and after, so the data changed: a start or a stop
        marks = np.flatnonzero(prev & cur & 2)
        if not len(marks):
            self._ticks += int(tick[-1])
            return 0, 0
        starts = cur[marks] & 1 == 0
        at = tick[marks]
        n = np.diff(at, prepend=0)
        n[0] += self._ticks
        fit = np.concatenate(([self._open], starts[:-1]))  # from a start: a message
        ended = int(np.count_nonzero(fit))
        fit &= (n > 9) & (n % 9 == 1)
        fits = int(np.count_nonzero(fit))
        self.messages += ended
        self.fits += fits
        self.stopped += int(np.count_nonzero(fit & ~starts))
        self._open, self._ticks = bool(starts[-1]), int(tick[-1] - at[-1])
        return ended, fits

    @property
    def share(self) -> float:
        return self.fits / self.messages if self.messages else 0.0


class I2cCheck:
    """The two wires as the settings have them (here), and the other way round (other)."""

    def __init__(self, sda: int, scl: int):
        self.sda, self.scl = sda, scl
        self.state: str | None = None  # ok | swapped | nonsense
        self.said: dict | None = None  # what the verdict goes by
        self.last_edge: float | None = None
        self.end: int | None = None  # the next sample it expects
        self._mask = np.uint8(1 << sda | 1 << scl)
        x = np.arange(256, dtype=np.uint8)
        self._state = (x >> sda & 1) | (x >> scl & 1) << 1  # a sample's state, as Order takes it
        self._swap = np.array([0, 2, 1, 3], dtype=np.uint8)
        self._last = np.uint8(0)  # the two wires at the last sample
        self.here, self.other = Order(), Order()
        self._window(None)

    def _window(self, since: float | None) -> None:
        self._since, self._edges = since, 0
        self._seen = [[0, 0], [0, 0]]  # messages and fits: here, other

    def feed(self, first: int, data: bytes, now: float) -> int:
        """Samples from absolute number `first` on. Returns how many changes there were on the two wires."""
        if not data:
            return 0
        x = np.frombuffer(data, dtype=np.uint8) & self._mask
        if first != self.end:  # new here, or samples in between are gone or were skipped
            self.here.cut()
            self.other.cut()
            self._last = x[0]
        self.end = first + len(x)
        i = np.flatnonzero(x[1:] != x[:-1])
        raw = np.concatenate(([self._last], x[:1], x[i + 1])) if x[0] != self._last else np.concatenate((x[:1], x[i + 1]))
        self._last = x[-1]
        if len(raw) < 2:
            return 0
        if self._since is None or now - self._since > NONSENSE_S:
            self._nonsense(now)
        states = self._state[raw]
        swapped = self._swap[states]
        for k, (o, s) in enumerate(((self.here, states), (self.other, swapped))):
            for j, n in enumerate(o.feed(s[:-1], s[1:])):
                self._seen[k][j] += n
        self._edges += len(raw) - 1
        self.last_edge = now
        self._decide(now)
        return len(raw) - 1

    def _decide(self, now: float) -> None:
        a, b = self.here, self.other
        if max(a.fits, b.fits) < MIN_MESSAGES:
            return
        if a.share >= FITS and b.share <= FITS_NOT:
            self._say("ok", a)
        elif b.share >= FITS and a.share <= FITS_NOT and a.messages >= MIN_MESSAGES and b.stopped >= STOPS * b.fits:
            self._say("swapped", b)
        a.clear()  # not clear (the clips were just moved, a lot of noise): count again
        b.clear()

    def _nonsense(self, now: float) -> None:
        """The end of a window of time: was there a lot in it that fits neither order?"""
        (na, fa), (nb, fb) = self._seen
        if (na + nb >= NONSENSE_MESSAGES or self._edges >= NONSENSE_EDGES) and fa <= FITS_NOT * na and fb <= FITS_NOT * nb:
            self._say("nonsense", self.here)
            self.here.clear()
            self.other.clear()
        self._window(now)

    def _say(self, state: str, by: Order) -> None:
        if state != self.state:
            log.log(logging.INFO if state == "ok" else logging.WARNING,
                    "I2C, SDA on ch %d and SCL on ch %d: %s", self.sda, self.scl, state)
        self.state, self.said = state, {"fits": by.fits, "messages": by.messages}

    def result(self, now: float) -> dict:
        idle = None if self.last_edge is None else now - self.last_edge
        quiet = idle is None or idle > QUIET_S
        state = self.state or ("quiet" if quiet else "checking")
        if state == "nonsense" and quiet:
            state = "quiet"  # only true while it lasts
        said = self.said if state == self.state else None
        return i2c_result(state, self.sda, self.scl, **(said or {}), seen=max(self.here.fits, self.other.fits),
                          idle_s=None if idle is None else round(idle, 1))


def i2c_result(state: str, sda: int, scl: int, fits: int | None = None, messages: int | None = None, seen: int = 0,
               idle_s: float | None = None) -> dict:
    """fits of messages: what the verdict goes by. seen: how many count towards the next one. idle_s: since the wires
    last changed."""
    return {"state": state, "sda": f"D{sda}", "scl": f"D{scl}", "fits": fits, "messages": messages, "seen": seen,
            "need": MIN_MESSAGES, "idle_s": idle_s}


class TextCheck:
    """Readable text among a UART's last bytes."""

    def __init__(self):
        self.clear()

    def clear(self) -> None:
        self.state: str | None = None  # ok | unreadable
        self._recent: deque[tuple[float, int, int]] = deque()  # (when, bytes, of them text)
        self._run = 0  # text bytes in a row, up to now
        self._line: float | None = None  # when there was a long run of them last

    def feed(self, data: bytes, broken: int, now: float) -> None:
        """What was read of it since the last time, and how many more bytes had no stop bit."""
        if data or broken:
            text = TEXT[np.frombuffer(data, dtype=np.uint8)]
            self._recent.append((now, len(data) + broken, int(np.count_nonzero(text))))
            for ok in text.tolist():
                self._run = self._run + 1 if ok else 0
                if self._run >= TEXT_RUN:
                    self._line = now
        got, text_n = self.recent(now)
        if got >= MIN_BYTES:
            share = text_n / got
            if share > READABLE:
                self.state = "ok"
            elif self._line is not None and now - self._line <= READABLE_S:
                self.state = "ok"
            elif share < UNREADABLE and now - self._recent[0][0] >= JUDGE_S:
                self.state = "unreadable"

    def recent(self, now: float) -> tuple[int, int]:
        while self._recent and self._recent[0][0] < now - READABLE_S:
            self._recent.popleft()
        return sum(n for _, n, _ in self._recent), sum(t for _, _, t in self._recent)

    def result(self, now: float) -> dict:
        got, text = self.recent(now)
        return {"state": self.state or ("checking" if got else "quiet"), "recent_bytes": got,
                "readable": round(text / got, 3) if got else None}


class Checker:
    """Reads the analyzer's ring next to the decoders, and knows when what was counted isn't true any more."""

    def __init__(self, analyzer, clock=time.monotonic):
        self.a = analyzer
        self.clock = clock
        self.poll_s = POLL_S
        self.i2c: I2cCheck | None = None
        self._key = None  # what it was made for (the stream, its run, the wiring)
        self._pos = 0  # the next sample to look at

    def wiring(self) -> tuple[int, int] | None:
        sda, scl = self.a.values.get("i2c_sda", "off"), self.a.values.get("i2c_scl", "off")
        return None if "off" in (sda, scl) else (int(sda[1:]), int(scl[1:]))

    def step(self) -> None:
        s, w = self.a.streamer, self.wiring()
        if s is None or not s.running or w is None or not self.a.values.get("enabled", True):
            self.i2c = self._key = None
            return
        key = (id(s), getattr(s, "restarts", 0), s.rate, w)
        if key != self._key:
            # from now on: what's in the buffer can be from before the clips were moved
            self.i2c, self._key, self._pos = I2cCheck(*w), key, s.ring.end
        end, edges = s.ring.end, 0
        while self._pos < end and edges < MAX_EDGES:
            first, data = s.ring.read(self._pos, min(end, self._pos + CHUNK))
            if not data:
                break
            edges += self.i2c.feed(first, data, self.clock())
            self._pos = first + len(data)
        self._pos = end  # a very busy bus: the rest is skipped

    def result(self) -> dict:
        """Per bus that's wired: {state, …}."""
        out = {}
        w, now, c = self.wiring(), self.clock(), self.i2c
        if w is not None:
            s = self.a.streamer
            reading = s is not None and s.running and self.a.values.get("enabled", True)
            out["i2c"] = (i2c_result("off", *w) if not reading else
                          c.result(now) if c is not None and (c.sda, c.scl) == w else i2c_result("checking", *w))
        u = self.a.uart
        if u.pin != "off":
            on = u.decoder is not None and u.use in ("main", "extra")
            out["uart0"] = {"pin": u.pin, "use": u.use, "baud": u.baud,
                            **(u.text.result(u.clock()) if on else {"state": "off", "recent_bytes": 0, "readable": None})}
        return out
