"""Maps host time (hostclock.now) onto the current meter's sample clock, and notices samples that never came.

Every read of the meter gives (arrival time, index of the last sample). USB latency only ever makes data arrive
late, so the smallest "arrival - index * period" seen over a sliding window is the best estimate of when
sample 0 happened. The window lets the estimate follow slow drift between the meter's and the host's clocks.

Samples that never came: the meter drops whole buffers of its own when the PC doesn't read them in time. A PPK2's
sample counter wraps every 64 samples, so it can't tell when a multiple of 64 is gone. But the samples after it come
in that much later than their index says: the smallest lateness of each CHECK_S jumps up and stays up. Two clocks
can't drift apart faster than LIMIT_PPM, so a jump beyond that (and SLACK_S) is samples missing. The caller makes them
a gap, so what comes after sits where the PC's clock says.

Only the timeline (timeline.py) uses it, while the meter samples.
"""

from __future__ import annotations

import math
from collections import deque

from .ppk2 import SAMPLE_PERIOD_S

HOLD_S = 1.0  # after a start, the estimate from before it counts this long (the first read can be tens of ms late)

# Samples that never came. The PPK2's own clock was −11 ppm from the PC's; two crystals don't drift apart this fast.
LIMIT_PPM = 200.0
CHECK_S = 1.0  # each check: the read that came in soonest in this long
SLACK_S = 1e-3  # what the soonest read of a check may vary by


class ClockSync:
    def __init__(self, window_s: float = 10.0):
        self.window_s = window_s
        self.offset: float | None = None  # host time of sample 0 (None before the first read)
        self._win: deque[tuple[float, float]] = deque()  # (arrival, offset), offsets increasing (monotonic deque)
        self._start: float | None = None  # arrival time of the first read
        self._first_offset: float | None = None  # best offset during the first window (drift reference)
        self._reset_check()

    def restart(self, t: float, offset: float) -> None:
        """The meter starts at host time t, on a count whose index 0 was at `offset`."""
        self._win = deque([(t - self.window_s + HOLD_S, offset)])
        self._start = self._first_offset = None
        self.offset = offset
        self._reset_check()

    def observe(self, arrival: float, end_idx: int) -> int:
        """A read that came in at `arrival`, its last sample at index end_idx - 1. Returns how many samples never came
        before it (0: none): the caller adds that many steps without data before the next read."""
        offset = arrival - end_idx * SAMPLE_PERIOD_S
        missing = self._check(arrival, offset)
        offset -= missing * SAMPLE_PERIOD_S  # where it is once the gap is in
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
        return missing

    @property
    def drift_ppm(self) -> float | None:
        """How much the meter's clock runs slow (+) or fast (-) versus the host, since the stream started."""
        if self._start is None or not self._win:
            return None
        elapsed = self._win[-1][0] - self._start
        if elapsed < 3 * self.window_s:
            return None
        return (self.offset - self._first_offset) / elapsed * 1e6

    # samples that never came ---------------------------------------------------------------------------------
    def _reset_check(self) -> None:
        self._check_end: float | None = None  # this check ends at
        self._check_min = math.inf  # the smallest offset in it
        self._base: float | None = None  # what the smallest offset of a check should be (at most), at _base_t
        self._base_t = 0.0
        self._behind: float | None = None  # the last check was behind by this (its smallest offset); one more to be sure

    def _check(self, arrival: float, offset: float) -> int:
        missing = 0
        if self._check_end is not None and arrival >= self._check_end:
            missing = self._judge(self._check_min, self._check_end)
            self._check_end = None
        if self._check_end is None:
            self._check_end, self._check_min = arrival + CHECK_S, math.inf
        self._check_min = min(self._check_min, offset - missing * SAMPLE_PERIOD_S)
        return missing

    def _judge(self, smallest: float, t: float) -> int:
        """A check ended at t: samples missing (0: none)."""
        if self._base is None:
            self._base, self._base_t = smallest, t
            return 0
        allowed = self._base + LIMIT_PPM * 1e-6 * (t - self._base_t)
        if smallest <= allowed + SLACK_S:  # on time: follows the reads down at once, up only as fast as clocks drift
            self._base, self._base_t, self._behind = min(smallest, allowed), t, None
            return 0
        if self._behind is None:  # one check of only late reads: wait for the next one
            self._behind = smallest
            return 0
        missing = round((min(smallest, self._behind) - allowed) / SAMPLE_PERIOD_S)
        self._base, self._base_t, self._behind = allowed, t, None
        return max(0, missing)
