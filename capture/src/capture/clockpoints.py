"""Which clock time belongs to which index of a recording (sessions.clock_points).

The index is exact on the meter's clock, which runs a few ppm off the PC's (0.5 s a day), so "start + index × 10 µs"
drifts away from the clock. Once a minute the recording notes the PC's time of an index. Only the points that are
needed to give every one of them back within TOLERANCE_S by straight lines are kept: the two clocks drift apart
steadily, so a week is a few KB instead of 10 000 points.

A clock time between two points lies on the line between them; before the first and after the last one step is 10 µs.
The api reads them the same way (api/clocktimes.py).
"""

from __future__ import annotations

from bisect import bisect_right

from .ppk2 import SAMPLE_PERIOD_S

TOLERANCE_S = 0.5e-3


class ClockPoints:
    def __init__(self, points: list[list] | None = None):
        self.points: list[list] = [[int(i), float(t)] for i, t in points or []]  # [session index, unix time]
        self._new_line()

    def _new_line(self) -> None:
        """What comes next starts a new line at the last point."""
        self._anchor = self.points[-1] if self.points else None
        self._open = False  # the last point is the end of a line that may still grow
        self._lo, self._hi = float("-inf"), float("inf")  # slopes that pass every point of it within TOLERANCE_S

    def add(self, idx: int, wall: float) -> None:
        wall = round(wall, 6)
        if self.points and idx <= self.points[-1][0]:
            return
        if self._open and not self._fits(idx, wall):
            self._new_line()
        if self._open:
            self.points[-1] = [idx, wall]
        else:
            self.points.append([idx, wall])
            self._open = self._anchor is not None
        if self._anchor is None:  # the very first one
            self._anchor = self.points[-1]
        else:
            lo, hi = self._slopes(idx, wall)
            self._lo, self._hi = max(self._lo, lo), min(self._hi, hi)

    def step(self, idx: int, before: float, after: float) -> None:
        """The PC's clock was set: idx had the time `before`, what follows goes on from `after`."""
        self.add(idx, before)
        self._new_line()
        self.add(idx + 1, after + SAMPLE_PERIOD_S)
        self._new_line()

    def _slopes(self, idx: int, wall: float) -> tuple[float, float]:
        n, dt = idx - self._anchor[0], wall - self._anchor[1]
        return (dt - TOLERANCE_S) / n, (dt + TOLERANCE_S) / n

    def _fits(self, idx: int, wall: float) -> bool:
        return self._lo <= (wall - self._anchor[1]) / (idx - self._anchor[0]) <= self._hi

    def wall_at(self, idx: int) -> float | None:
        """Unix time of a session index."""
        return wall_at(self.points, idx)


def wall_at(points: list[list], idx: int) -> float | None:
    if not points:
        return None
    k = bisect_right(points, idx, key=lambda p: p[0])
    if k == 0 or k == len(points):
        i, t = points[0 if k == 0 else -1]
        return t + (idx - i) * SAMPLE_PERIOD_S
    (i0, t0), (i1, t1) = points[k - 1], points[k]
    return t0 + (t1 - t0) * (idx - i0) / (i1 - i0)
