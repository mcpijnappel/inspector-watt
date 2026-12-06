"""The timeline every signal is placed on: a count of 10 µs steps that runs as long as capture does.

The PC's clock always runs it. While the current meter samples, its samples are the exact steps (one sample = one
step, whatever the two clocks think of each other); when it doesn't (none, unplugged, measuring off), the PC's clock
carries the same count on. The count never goes back, and nothing resets it.

Handovers:
- meter → PC only when the meter has really stopped (disconnected, stopped, silent for the 2 s of the stall check).
  During a short hiccup the count just waits for its samples.
- PC → meter when the meter's stream starts: what it missed is a gap (no data) up to now, then its samples follow.

The PC being suspended is a jump of the count too (hostclock.now includes it), reported as a gap. So are samples the
meter never sent (it dropped them when the PC didn't read them in time, see clocksync.py): SAMPLES_MISSED.

The live buffer (ring) holds the count: its end is the newest step. Clock times: `wall_at` (index → unix time) and
`stamp` (a moment → index) are the only conversions in capture.

Modules send unix times of their own (modules.py, sources.ExternalSource): one that can't be a moment of this machine
(`placeable`) is left out where it comes in, and said in capture's log (`Unplaced`).
"""

from __future__ import annotations

import logging
import math
import threading
import time

import numpy as np

from . import hostclock
from .clocksync import ClockSync
from .ppk2 import SAMPLE_PERIOD_S
from .ringbuffer import RingBuffer

log = logging.getLogger(__name__)

TICK_S = 0.05  # how often the PC's clock moves the count on
SLEPT_S = 0.1  # suspended longer than this since the last look: the PC was asleep
WALL_STEP_S = 1e-3  # the wall clock moved this much against the host clock: it was set (NTP, by hand)

METER, PC = "meter", "pc"
NO_METER = "no_meter"  # why the PC runs the count: the meter wasn't there (yet)
MEASURING_OFF = "measuring_off"
SUSPEND = "suspend"
SAMPLES_MISSED = "samples_missed"  # the meter's samples fell behind the PC's clock: some never came

# A unix time further from now than this can't be a moment of this machine's: a module sent milliseconds or
# microseconds as seconds, or 0 for "not set". Far more than any recording or module run lasts.
PLACEABLE_S = 10 * 365 * 86400
UNPLACED_LOG_S = 60.0  # what a module sends at such times is said in the log at most this often (per module and kind)


def placeable(wall) -> bool:
    """A unix time that a module sent can be placed on the timeline, and a recording can store it: a number (not NaN
    or infinite) within PLACEABLE_S of now."""
    return (isinstance(wall, (int, float)) and not isinstance(wall, bool) and math.isfinite(wall)
            and abs(wall - hostclock.wall()) <= PLACEABLE_S)


class Unplaced:
    """Says in capture's log what a module sent at a time that can't be placed (and was left out): right away, then at
    most once every UNPLACED_LOG_S per module and kind, with how many since (a module with that bug sends them all the
    time)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._since: dict[tuple[str, str], tuple[float, int]] = {}  # (who, what) -> (logged at, left out since)

    def note(self, who: str, what: str, n: int, example) -> None:
        """who: the module ("analyzer:1"); what: what happened to them ("events left out"); n: how many."""
        if n <= 0:
            return
        now = time.monotonic()
        with self._lock:
            at, count = self._since.get((who, what), (None, 0))
            count += n
            if at is not None and now - at < UNPLACED_LOG_S:
                self._since[who, what] = (at, count)
                return
            self._since[who, what] = (now, 0)
        log.warning("%s: %s: %d%s, at a time that can't be placed on the timeline (e.g. %r: not a number, or more than "
                    "%d years from now)", who, what, count, "" if at is None else f" in the last {now - at:.0f} s",
                    example, PLACEABLE_S // (365 * 86400))


unplaced = Unplaced()


class Timeline:
    def __init__(self, ring: RingBuffer, clock: ClockSync | None = None):
        self.ring = ring
        self.clock = clock or ClockSync()
        self._lock = threading.RLock()
        self._metered = False  # the meter's samples are the steps now
        self._pc_offset = hostclock.now() - ring.end * SAMPLE_PERIOD_S  # host time of step 0, on the PC's clock
        self._since = ring.end  # index where the clock in use took over
        self._reason = NO_METER
        self._wall_off: float | None = None
        self._slept = hostclock.slept()
        self.suspends = 0
        self.on_handover = None  # callback(to, idx, since_idx, reason): the count was handed to "meter" or "pc" at idx;
        # since_idx: where the one before took over. Called from the meter's reader thread too: it must not wait.
        self.on_gap = None  # callback(start_idx, end_idx, reason): steps without data that isn't a handover (suspend)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="timeline", daemon=True)

    # lifecycle -------------------------------------------------------------------------------------------
    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=3)

    def _run(self) -> None:
        while not self._stop.wait(TICK_S):
            try:
                self.tick()
            except Exception:  # must not end this thread: the count would stand still with no sign of it
                log.exception("timeline tick failed")

    def tick(self) -> None:
        """The PC's clock moves the count up to now (nothing to do while the meter does)."""
        with self._lock:
            gap = self._advance(hostclock.now())
        self._emit_gap(gap)

    # moments and indexes ---------------------------------------------------------------------------------
    @property
    def metered(self) -> bool:
        return self._metered

    @property
    def offset(self) -> float:
        """Host time of step 0, as the clock in use has it."""
        off = self.clock.offset if self._metered else None
        return self._pc_offset if off is None else off

    def index_at(self, t: float) -> int:
        """Step of a host time (hostclock.now)."""
        return int(round((t - self.offset) / SAMPLE_PERIOD_S))

    def stamp(self, t: float | None = None, wall: float | None = None) -> int:
        """Step of a moment: a host time, a unix time on this machine's clock, or now."""
        if t is None:
            t = hostclock.now() if wall is None else self.time_of(wall)
        return self.index_at(t)

    def wall_at(self, idx: int) -> float:
        """Unix time of a step."""
        return self.wall_of(self.offset + idx * SAMPLE_PERIOD_S)

    def wall_offset(self) -> float:
        """Unix time minus host time. Reading both clocks afresh for every conversion gives each result the jitter
        between the reads, so the same step would get a slightly different unix time each time it's asked for. So
        it's held, and only replaced when the wall clock was set."""
        now = hostclock.wall_offset()
        if self._wall_off is None or abs(now - self._wall_off) > WALL_STEP_S:
            self._wall_off = now
        return self._wall_off

    def wall_of(self, t: float) -> float:
        """Unix time of a host time."""
        return t + self.wall_offset()

    def time_of(self, wall: float) -> float:
        """Host time of a unix time."""
        return wall - self.wall_offset()

    # the PC's clock ----------------------------------------------------------------------------------------
    def _has_slept(self) -> bool:
        """The PC was suspended since the last look."""
        s = hostclock.slept()
        if s is None:
            return False
        before, self._slept = self._slept, s
        if before is None or s - before <= SLEPT_S:
            return False
        self.suspends += 1
        log.warning("the PC was suspended for %.1f s", s - before)
        return True

    def _advance(self, now: float) -> tuple[int, int] | None:
        """With the lock held, the PC being the clock: move the count up to now. The steps it was suspended for."""
        if self._metered:
            return None
        slept = self._has_slept()
        a = self.ring.end
        self.ring.skip(self.index_at(now) - a)  # never back: a negative skip does nothing
        return (a, self.ring.end) if slept and self.ring.end > a else None

    def _emit_gap(self, gap: tuple[int, int] | None, reason: str = SUSPEND) -> None:
        if gap and self.on_gap:
            self.on_gap(*gap, reason)

    # the meter ---------------------------------------------------------------------------------------------
    def meter_started(self) -> tuple[int, int, str]:
        """The meter's stream starts: the count is its samples from now on. Returns the steps it missed (first index,
        how many) and why."""
        with self._lock:
            if self._metered:
                return self.ring.end, 0, self._reason
            now = hostclock.now()
            slept = self._advance(now)
            since, idx, reason = self._since, self.ring.end, self._reason
            self.clock.restart(now, self._pc_offset)
            self._metered, self._since = True, idx
        self._emit_gap(slept)
        if self.on_handover:
            self.on_handover(METER, idx, since, reason)
        return since, idx - since, reason

    def meter_woke(self, arrival: float, n: int) -> int:
        """Before adding n samples that came in at `arrival`: if the PC was suspended meanwhile, the steps it missed
        become a gap (how many; 0 = not suspended). The meter's counter can't tell: it wraps every 64 samples."""
        with self._lock:
            if not self._metered or not self._has_slept():
                return 0
            a = self.ring.end
            self.ring.skip(self.index_at(arrival) - n - a)
            gap = (a, self.ring.end)
        if gap[1] > gap[0]:
            self._emit_gap(gap)
        return gap[1] - gap[0]

    def meter_samples(self, current: np.ndarray, logic: np.ndarray, arrival: float) -> int | None:
        """Samples that came in at `arrival`. Returns how many steps before them had no samples (0: none): they fell
        behind the PC's clock, so some never came, and that many steps are a gap after them. None: the meter isn't the
        clock (it was just stopped), they're dropped."""
        with self._lock:
            if not self._metered:
                return None
            self.ring.append(current, logic)
            missed = self.clock.observe(arrival, self.ring.end)
            if missed:
                a = self.ring.end
                self.ring.skip(missed)
        if missed:
            self._emit_gap((a, a + missed), SAMPLES_MISSED)
        return missed

    def meter_stopped(self, reason: str) -> None:
        """The meter has really stopped: the PC's clock carries the count on."""
        with self._lock:
            if not self._metered:
                return
            end = self.ring.end
            self._pc_offset = self.offset
            self._metered, self._since, self._reason = False, end, reason
            slept = self._advance(hostclock.now())
        log.info("the PC's clock carries the timeline on (%s)", reason)
        if self.on_handover:
            self.on_handover(PC, end, end, reason)
        self._emit_gap(slept)

    def missing(self) -> tuple[int, str] | None:
        """(since which index, why) the meter gives no samples, or None while it does."""
        with self._lock:
            return None if self._metered else (self._since, self._reason)

    def status(self) -> dict:
        with self._lock:
            return {"clock": METER if self._metered else PC, "since_idx": self._since,
                    "reason": None if self._metered else self._reason, "suspends": self.suspends}
