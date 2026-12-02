"""Maps host time (hostclock.now) onto the current meter's sample clock.

Every read of the meter gives (arrival time, index of the last sample). USB latency only ever makes data arrive
late, so the smallest "arrival - index * period" seen over a sliding window is the best estimate of when
sample 0 happened. The window lets the estimate follow slow drift between the meter's and the host's clocks.

Only the timeline (timeline.py) uses it, while the meter samples.
"""

from __future__ import annotations

from collections import deque

from .ppk2 import SAMPLE_PERIOD_S

HOLD_S = 1.0  # after a start, the estimate from before it counts this long (the first read can be tens of ms late)


class ClockSync:
    def __init__(self, window_s: float = 10.0):
        self.window_s = window_s
        self.offset: float | None = None  # host time of sample 0 (None before the first read)
        self._win: deque[tuple[float, float]] = deque()  # (arrival, offset), offsets increasing (monotonic deque)
        self._start: float | None = None  # arrival time of the first read
        self._first_offset: float | None = None  # best offset during the first window (drift reference)

    def restart(self, t: float, offset: float) -> None:
        """The meter starts at host time t, on a count whose index 0 was at `offset`."""
        self._win = deque([(t - self.window_s + HOLD_S, offset)])
        self._start = self._first_offset = None
        self.offset = offset

    def observe(self, arrival: float, end_idx: int) -> None:
        offset = arrival - end_idx * SAMPLE_PERIOD_S
        while self._win and self._win[-1][1] >= offset:
            self._win.pop()
        self._win.append((arrival, offset))
        while self._win and arrival - self._win[0][0] > self.window_s:
            self._win.popleft()
        if self._start is None:
            self._start = arrival
        if arrival - self._start <= self.window_s:
            self._first_offset = self._win[0][1]
        self.offset = self._win[0][1]  # last: other threads read it

    @property
    def drift_ppm(self) -> float | None:
        """How much the meter's clock runs slow (+) or fast (-) versus the host, since the stream started."""
        if self._start is None or not self._win:
            return None
        elapsed = self._win[-1][0] - self._start
        if elapsed < 3 * self.window_s:
            return None
        return (self.offset - self._first_offset) / elapsed * 1e6
