"""Samples the PPK2 never sent (#87): it drops whole buffers when the PC doesn't read them in time, and its sample counter
(mod 64) can't tell. The samples after them come in later than their index says: their time is a gap, counted and
said, so a recording's duration stays its clock time."""

import time

import numpy as np
import pytest

from capture.clocksync import ClockSync
from capture.recorder import SessionConfig

from test_timeline import P, RATE, Bench, until


def run_clock(seconds, drift_ppm=0.0, drops=(), stalls=(), seed=0):
    """A meter whose clock runs drift_ppm slow, read every 20 ms with USB latency, through ClockSync the way the timeline
    does it. drops: (at s, samples) it never sent; stalls: (at s, for s) the PC didn't read, but nothing was lost (it
    reads the backlog, 16384 samples at a time). Returns [(when, missing)] that ClockSync found."""
    rng = np.random.default_rng(seed)
    c = ClockSync()
    c.restart(0.0, 0.0)
    rate = RATE / (1 + drift_ppm * 1e-6)
    drops, stalls = sorted(drops), sorted(stalls)
    sent = got = gap = 0  # sent by the meter so far, received, steps added as gaps
    found = []
    t = 0.0
    while t < seconds:
        t += 0.02
        while stalls and stalls[0][0] <= t:
            t += stalls.pop(0)[1]
        now_sent = int(t * rate)
        while drops and drops[0][0] <= t:
            got -= drops.pop(0)[1]  # never comes
        backlog = now_sent - sent
        while backlog > 0:
            n = min(backlog, 16384)
            sent += n
            got += n
            backlog -= n
            late = 0.001 + abs(rng.normal(0, 0.003))
            arrival = (sent / rate) + late if backlog == 0 else t + late
            missing = c.observe(arrival, got + gap)
            if missing:
                gap += missing
                found.append((arrival, missing))
    return found


@pytest.mark.parametrize("drift", [-11.0, 0.0, 120.0, -150.0])
def test_drift_jitter_and_late_reads_are_not_missing_samples(drift):
    """Clocks that drift apart (well within what crystals do), latency that varies, and reads the PC was late for
    (a backlog, nothing lost): no gap."""
    stalls = [(30 + 40 * k, 0.05 + 0.1 * (k % 5)) for k in range(14)]
    assert run_clock(600, drift_ppm=drift, stalls=stalls) == []


def test_dropped_buffers_become_gaps_of_their_size():
    """About 0.15 % in bursts, as on the Pi with the web UI open: each found within a few seconds, at its size."""
    rng = np.random.default_rng(3)
    drops = [(float(at), int(64 * k)) for at, k in zip(np.sort(rng.uniform(15, 590, 40)), rng.integers(5, 600, 40))]
    found = run_clock(600, drift_ppm=-11.0, drops=drops, stalls=[(100, 0.3), (300, 0.2)])
    total = sum(n for _, n in drops)
    assert sum(n for _, n in found) == pytest.approx(total, rel=0.03)
    for at, n in drops:  # each one: found soon after, unless it was too small to see on its own (then with the next)
        if n * P > 0.002:
            assert any(at <= t <= at + 3.5 for t, _ in found), (at, n)


def test_a_steady_trickle_is_found_above_the_limit():
    """64 samples every 0.2 s (3200 ppm): each too small to see alone, together far beyond what clocks drift."""
    drops = [(5 + 0.2 * k, 64) for k in range(2800)]
    found = run_clock(600, drops=drops)
    total = sum(n for _, n in drops)
    assert sum(n for _, n in found) > 0.9 * total


def missed_gaps(b):
    return [e for e in b.store.events("gap") if e["data"]["reason"] == "samples_missed"]


def test_a_recording_marks_samples_the_ppk2_never_sent(tmp_path):
    with Bench(tmp_path) as b:
        until(lambda: b.svc.meter.flowing)
        b.mgr.start_session("t", SessionConfig(kind="detail"))
        time.sleep(1.5)
        dropped = b.ppk2.drop(6400)  # 64 ms
        time.sleep(4.5)
        dropped += b.ppk2.drop(25_000)  # 250 ms, rounded to whole 64
        time.sleep(4.5)
        b.mgr.stop_session()
        s = b.svc.meter.stats
        assert dropped == 6400 + 24_960
        gaps = missed_gaps(b)
        assert len(gaps) == s.missed_gaps >= 2  # one that spans two checks comes out as two
        assert sum(g["end_idx"] - g["start_idx"] for g in gaps) == s.missed == pytest.approx(dropped, abs=300)
        assert s.lost == 0 and s.gaps == 0 and s.corrupt == 0  # the counter couldn't tell
        n, _, measured = b.store.progress
        wall = (b.store.finished[0][2] - b.store.created[0]).total_seconds()
        assert abs(n * P - wall) < 0.05  # the duration is the clock time again
        assert measured == pytest.approx(n * P - dropped * P, abs=0.06)  # averages leave the gaps out
        assert abs(b.svc.timeline.clock.drift_ppm or 0) < 200 or b.svc.timeline.clock.drift_ppm is None


def test_no_gap_while_nothing_is_dropped(tmp_path):
    with Bench(tmp_path) as b:
        until(lambda: b.svc.meter.flowing)
        b.mgr.start_session("t", SessionConfig(kind="detail"))
        time.sleep(4)
        b.mgr.stop_session()
        assert not missed_gaps(b) and b.svc.meter.stats.missed == 0
