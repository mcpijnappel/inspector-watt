"""Clock times of a session's indexes, the api's one conversion.

A session's indexes (and every ts in the database: started_at + index × 10 µs) are on the meter's clock, which runs a
few ppm off the PC's: up to 0.5 s a day. `sessions.clock_points` says which PC time belongs to which index
([[index, unix time], …], written by capture/clockpoints.py). Clock times that are shown go through here; queries on
ts stay on the sample axis.
"""

from __future__ import annotations

from bisect import bisect_right
from datetime import datetime, timezone


def wall_at(s: dict, idx: float) -> float:
    """Unix time of a session index: on the line between the points around it; before the first and after the last
    one, one step is the sample period."""
    points = s.get("clock_points") or [[0, s["started_at"].timestamp()]]
    k = bisect_right(points, idx, key=lambda p: p[0])
    if k == 0 or k == len(points):
        i, t = points[0 if k == 0 else -1]
        return t + (idx - i) * s["sample_period_s"]
    (i0, t0), (i1, t1) = points[k - 1], points[k]
    return t0 + (t1 - t0) * (idx - i0) / (i1 - i0)


def wall_of(s: dict, t: float) -> datetime:
    """The clock time of a moment in the session (seconds since its start, on the sample axis)."""
    return datetime.fromtimestamp(wall_at(s, t / s["sample_period_s"]), timezone.utc)
