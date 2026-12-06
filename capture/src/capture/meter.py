"""The bench's current meter: the job. `Meter` itself is a bench without one; a driver (PPK2Meter) fills it.

A driver gives its samples to the timeline (Timeline.meter_started / meter_samples / meter_stopped), one per 10 µs step:
a faster meter averages down to it, a slower one fills the steps it covers.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass

from .instruments import DeviceError

NO_METER = "there is no current meter on this bench"


@dataclass
class StreamStats:
    samples: int = 0
    lost: int = 0
    gaps: int = 0
    corrupt: int = 0
    dropped_bytes: int = 0
    reconnects: int = 0  # times the stream resumed after the meter was replugged or stalled
    stalls: int = 0  # times the meter stopped sending data while still connected
    errors: int = 0  # times reading or decoding raised something unexpected; the link is reopened
    # samples the meter never sent, which its counter can't tell (whole buffers dropped when the PC didn't read them in
    # time): their time is a gap on the timeline (clocksync.py)
    missed: int = 0
    missed_gaps: int = 0
    bytes_read: int = 0
    decode_s: float = 0.0
    started_mono: float | None = None

    def to_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if k != "started_mono"}


class RateMeter:
    """Samples per second over the last few seconds of host time."""

    def __init__(self, window_s: float = 5.0):
        self.window_s = window_s
        self._pts: deque[tuple[float, int]] = deque()

    def add(self, t: float, total: int) -> None:
        self._pts.append((t, total))
        while self._pts and t - self._pts[0][0] > self.window_s:
            self._pts.popleft()

    def rate(self, now: float | None = None) -> float | None:
        if len(self._pts) < 2:
            return None
        (t0, n0), (t1, n1) = self._pts[0], self._pts[-1]
        if (time.monotonic() if now is None else now) - t1 > self.window_s:
            return 0.0  # no data for a whole window: don't keep showing the last rate
        return (n1 - n0) / (t1 - t0) if t1 > t0 else None

    def reset(self) -> None:
        self._pts.clear()


class Meter:
    """No current meter on this bench."""

    id: str | None = None  # the instrument's
    label: str | None = None  # the instrument's name; None: there is no meter
    connected = False
    streaming = False
    flowing = False  # samples came in since the stream started
    error: str | None = None
    auto_stream = True  # start measuring when the meter connects (a setting)
    spike_filter = True  # a setting
    # callback(gap_start_idx, gap_samples, reason) after the meter was (re)connected, and its stream started if it
    # should measure
    on_resume = None

    @property
    def present(self) -> bool:
        """There is a meter on this bench (connected or not)."""
        return self.label is not None

    def start_stream(self) -> None:
        raise DeviceError(NO_METER)

    def stop_stream(self) -> None:
        raise DeviceError(NO_METER)

    def want_stream(self) -> None:
        """Measure as soon as the meter is there (a recording waits for it)."""

    def set_spike_filter(self, on: bool) -> None:
        self.spike_filter = on

    def metadata(self) -> dict:
        raise DeviceError(NO_METER)

    def status(self) -> dict | None:
        return None
