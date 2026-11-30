"""The PC's clocks.

`now()` is the one host clock capture measures with: CLOCK_BOOTTIME, which is time.monotonic() plus the time the PC
was suspended. So it never jumps, also not when the wall clock is set (NTP, by hand), and a suspended PC doesn't make
what comes after it sit too early. `slept()` is how long the PC was suspended, to notice it.
"""

from __future__ import annotations

import time

READ_S = 0.005  # two clocks read further apart than this: the thread was interrupted in between, don't compare them


def boot() -> float:
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def mono() -> float:
    return time.monotonic()


def wall() -> float:
    return time.time()


def now() -> float:
    return boot()


def slept() -> float | None:
    """Seconds this PC has been suspended so far (within READ_S), or None if it couldn't be read well just now."""
    m0 = mono()
    b = boot()
    return b - m0 if mono() - m0 < READ_S else None


def wall_offset() -> float:
    """Unix time minus now(), from the best of a few reads."""
    best, width = 0.0, float("inf")
    for _ in range(5):
        b0 = boot()
        w = wall()
        b1 = boot()
        if b1 - b0 < width:
            best, width = w - (b0 + b1) / 2, b1 - b0
        if width < 20e-6:
            break
    return best
