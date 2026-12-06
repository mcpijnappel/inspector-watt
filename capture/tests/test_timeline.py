"""The timeline always runs: the PC's clock carries the count when the PPK2 doesn't, and nothing resets it."""

import threading
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from capture import hostclock
from capture.clockpoints import TOLERANCE_S, ClockPoints
from capture.config import Config
from capture.recorder import SessionConfig
from capture.ringbuffer import RingBuffer
from capture.instruments import DeviceError
from capture.service import CaptureService
from capture.sessions import SessionError, SessionManager
from capture.timeline import Timeline

RATE = 100_000
P = 1e-5


class Store:
    """What capture's database calls give back, and what it wrote."""

    def __init__(self, running=None):
        self.running = running
        self.batches, self.finished, self.created = [], [], []

    def ping(self):
        return True

    def saved_settings(self):
        return None

    def active_board(self):
        return None

    def running_session(self):
        return self.running

    def create_session(self, name, kind, started_at, config, notes, signals):
        self.created.append(started_at)
        return 7

    def finish_session(self, sid, status, stopped_at):
        self.finished.append((sid, status, stopped_at))

    def write_batch(self, sid, batch):
        self.batches.append(batch)

    def all(self, key):
        return [x for b in self.batches for x in b[key]]

    def events(self, kind):
        return [e for e in self.all("events") if e["kind"] == kind]

    @property
    def progress(self):
        return [b["progress"] for b in self.batches if b["progress"]][-1]

    @property
    def clock(self):
        return [b["clock"] for b in self.batches if b["clock"]][-1]


def until(cond, timeout=8.0):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "waited too long"
        time.sleep(0.02)


class Bench:
    def __init__(self, tmp_path, store=None, ppk2_port="sim://", auto_stream=True, plugged=True):
        self.svc = CaptureService(Config(ppk2_port=ppk2_port, uart_port="sim://", usb_port="", ring_seconds=20,
                                         auto_stream=auto_stream, data_dir=str(tmp_path)))
        if self.svc.ppk2 is not None and self.svc.ppk2.sim is not None:
            self.svc.ppk2.sim.present = plugged
        self.store = store or Store()
        self.mgr = SessionManager(self.svc, self.store, tmp_path, 0)
        self.ends = []  # the ring's end, over and over: the count
        self._stop = threading.Event()
        self._watch = threading.Thread(target=self._look, daemon=True)

    def _look(self):
        while not self._stop.wait(0.005):
            self.ends.append(self.svc.ring.end)

    def __enter__(self):
        self.svc.start()
        self.mgr.start()
        self._watch.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._watch.join()
        self.mgr.shutdown()
        self.svc.stop()
        if not any(exc):
            assert all(b >= a for a, b in zip(self.ends, self.ends[1:])), "the count went back"

    @property
    def ppk2(self):
        return self.svc.ppk2

    def duration(self):
        return self.mgr.status()["session"]["duration_s"]


@pytest.fixture
def bench(tmp_path):
    with Bench(tmp_path) as b:
        until(lambda: b.svc.meter.flowing)
        yield b


def rec_lines(b):
    """(t on the session's axis from its index, t of the PC when it came in) of the stored lines."""
    t0 = b.store.created[0] if b.store.created else b.store.running["started_at"]
    return [(ln[3] * P, (ln[4] - t0).total_seconds()) for ln in b.store.all("lines")]


# bug 1 --------------------------------------------------------------------------------------------------------
def test_measuring_off_and_on_during_a_recording(bench):
    """It went on at its old position only after the PPK2 had measured for as long as before; nothing marked the gap."""
    b = bench
    time.sleep(1.5)  # measured for a while before the recording: that's how long it used to stand still
    b.mgr.start_session("t", SessionConfig(kind="detail"))
    time.sleep(1.5)
    b.svc.meter.stop_stream()
    time.sleep(0.3)
    d0 = b.duration()
    time.sleep(1.2)
    assert b.duration() - d0 > 0.6  # it keeps growing while measuring is off (the recorder ticks every 0.5 s)
    assert b.mgr.status()["session"]["lag_s"] >= 0
    b.svc.meter.start_stream()
    until(lambda: b.svc.meter.flowing)
    d1 = b.duration()
    time.sleep(1.5)
    assert b.duration() - d1 > 0.9 and b.mgr.status()["session"]["lag_s"] >= 0
    b.mgr.stop_session()
    n, charge, measured = b.store.progress
    (gap,) = b.store.events("gap")
    gap_s = (gap["end_idx"] - gap["start_idx"]) * P
    assert gap["data"] == {"reason": "measuring_off"} and 1.3 < gap_s < 2.2
    assert [(e["data"]["clock"], e["data"]["reason"]) for e in b.store.events("clock")] == [
        ("pc", "measuring_off"), ("meter", "measuring_off")]
    # all of it is there: what was recorded, the gap, and what came after; the average is of what was measured
    assert abs(n * P - measured - gap_s) < 0.15 and measured > 2.5
    wall = (b.store.finished[0][2] - b.store.created[0]).total_seconds()
    assert abs(n * P - wall) < 0.05
    rolled = sorted(round((r[1] - b.store.created[0]).total_seconds() * RATE) for r in b.store.all("rollups"))
    assert rolled[0] == 0 and rolled[-1] > gap["end_idx"]
    assert not [i for i in rolled if gap["start_idx"] < i < gap["end_idx"] - 1000]
    # the board's power wasn't touched by it
    assert not b.store.events("dut_restore") and not b.store.events("dut_kept")


# handovers ----------------------------------------------------------------------------------------------------
def test_ppk2_gone_and_back_during_a_recording(bench):
    b = bench
    b.mgr.start_session("t", SessionConfig(kind="soak", voltage_mv=3300))
    time.sleep(1.2)
    b.ppk2.sim.present = False
    until(lambda: not b.ppk2.connected)
    assert b.svc.timeline.status()["clock"] == "pc"
    d0 = b.duration()
    time.sleep(2.6)
    assert b.duration() - d0 > 1.9
    b.ppk2.sim.present = True
    until(lambda: b.ppk2.connected and b.svc.meter.flowing)
    until(lambda: b.svc.power.on)  # the session's voltage and power are back
    time.sleep(0.7)
    b.mgr.stop_session()
    (gap,) = b.store.events("gap")
    gap_s = (gap["end_idx"] - gap["start_idx"]) * P
    assert gap["data"] == {"reason": "ppk2_reconnect"} and gap_s > 2.5
    assert [e["data"]["clock"] for e in b.store.events("clock")] == ["pc", "meter"]
    assert len(b.store.events("dut_restore")) == 1
    n, _, measured = b.store.progress
    assert abs(n * P - measured - gap_s) < 0.15
    # every line has its place, also the ones from during the dropout, and it's the moment it came in
    lines = rec_lines(b)
    assert len(lines) >= 2 and any(gap["start_idx"] * P < t < gap["end_idx"] * P for t, _ in lines)
    assert all(abs(t - came) < 0.05 for t, came in lines), lines


def test_a_recording_can_end_while_the_ppk2_is_gone(bench):
    b = bench
    b.mgr.start_session("t", SessionConfig(kind="detail"))
    time.sleep(1.0)
    b.ppk2.sim.present = False
    until(lambda: not b.ppk2.connected)
    time.sleep(1.0)
    b.mgr.stop_session(dut_off=True)
    (gap,) = b.store.events("gap")
    assert gap["data"] == {"reason": "ppk2_reconnect"} and gap["end_idx"] == b.store.progress[0]
    assert b.store.finished[0][:2] == (7, "stopped")


def test_short_hiccup_is_not_a_handover(bench):
    """Data that comes late, within the 2 s before the PPK2 counts as hung: the count waits for it."""
    b = bench
    b.mgr.start_session("t", SessionConfig(kind="soak"))
    time.sleep(0.8)
    sim = b.ppk2._ser
    sim.stalled = True
    time.sleep(0.3)
    end = b.svc.ring.end
    time.sleep(0.6)
    assert b.svc.ring.end == end and b.svc.timeline.status()["clock"] == "meter"
    assert abs((b.svc.timeline.stamp() - end) * P - 0.75) < 0.35  # lines get their place meanwhile
    sim.stalled = False
    until(lambda: b.svc.ring.end - end > 0.9 * RATE)
    time.sleep(0.6)
    b.mgr.stop_session()
    assert not b.store.events("gap") and not b.store.events("clock")
    assert b.svc.meter.stats.lost == 0 and b.store.progress[2] == pytest.approx(b.store.progress[0] * P)


def test_a_stall_hands_over_after_2_s(bench):
    b = bench
    b.mgr.start_session("t", SessionConfig(kind="soak"))
    time.sleep(0.6)
    b.ppk2._ser.stalled = True
    until(lambda: b.svc.timeline.status()["clock"] == "pc")
    until(lambda: b.ppk2.connected and b.svc.meter.flowing)
    time.sleep(0.6)
    b.mgr.stop_session()
    (gap,) = b.store.events("gap")
    assert gap["data"] == {"reason": "ppk2_stall"} and (gap["end_idx"] - gap["start_idx"]) * P > 1.9


def test_handover_keeps_the_count_and_the_moments():
    """PPK2 → PC → PPK2, on made-up times and a PPK2 clock that runs 100 ppm slow (more than a real one; beyond 200 ppm
    it would look like samples that never came, see test_missed_samples): the count goes on where it was, and a
    moment keeps its place across each handover."""
    ring = RingBuffer(10 * RATE)
    now = [100.0]
    real, hostclock.now = hostclock.now, lambda: now[0]
    try:
        tl = Timeline(ring)
        seen = []
        tl.on_handover = lambda *a: seen.append(a)
        now[0] += 3.0
        tl.tick()
        assert ring.end == 3 * RATE and ring.data_end == 0  # the PC's clock, from the start
        now[0] += 0.02  # the meter starts between two ticks: the count is up to now first
        assert tl.meter_started() == (0, 302_000, "no_meter") and ring.end == 302_000
        for k in range(240):  # 12 s, in which it gives 11.9988 s of samples, each read 5 ms late
            now[0] += 0.05
            n = 4999 + k % 2
            assert tl.meter_samples(np.zeros(n, np.float32), np.zeros(n, np.uint8), now[0] + 0.005) == 0
        assert ring.end == 302_000 + 1_199_880  # its samples are the steps, whatever the PC's clock thinks
        here = tl.stamp()
        assert abs(here - ring.end) < 0.25 * RATE  # the estimate's window is 10 s
        now[0] += 0.4  # quiet: the count waits, a moment still has its place
        tl.tick()
        assert ring.end == 1_501_880 and abs(tl.stamp() - here - 40_000) <= 1
        before = tl.stamp()
        tl.meter_stopped("ppk2_reconnect")
        assert tl.stamp() == before and ring.end == before  # the PC carries on from the meter's count
        for _ in range(40):
            now[0] += 0.05
            tl.tick()
            assert tl.stamp() > before and ring.end == tl.stamp()
            before = tl.stamp()
        assert tl.meter_samples(np.zeros(5, np.float32), np.zeros(5, np.uint8), now[0]) is None  # too late: dropped
        since, n, reason = tl.meter_started()
        assert since == 1_501_880 and since + n == ring.end == before and reason == "ppk2_reconnect"
        assert tl.stamp() == before
        assert [(s[0], s[3]) for s in seen] == [("meter", "no_meter"), ("pc", "ppk2_reconnect"), ("meter", "ppk2_reconnect")]
    finally:
        hostclock.now = real


# suspend and a clock that's set ---------------------------------------------------------------------------------
def sleep_for(monkeypatch, seconds):
    """What a suspend of the PC looks like afterwards: CLOCK_BOOTTIME (and the wall clock) counted it, the monotonic
    clock didn't."""
    boot, wall = hostclock.boot, hostclock.wall
    monkeypatch.setattr(hostclock, "boot", lambda: boot() + seconds)
    monkeypatch.setattr(hostclock, "wall", lambda: wall() + seconds)


def test_suspend_while_the_ppk2_measures(bench, monkeypatch):
    b = bench
    b.mgr.start_session("t", SessionConfig(kind="soak"))
    time.sleep(1.0)
    sleep_for(monkeypatch, 30.0)
    time.sleep(1.2)
    b.mgr.stop_session()
    gaps = [e for e in b.store.events("gap") if e["data"]["reason"] == "suspend"]
    assert len(gaps) == 1 and abs((gaps[0]["end_idx"] - gaps[0]["start_idx"]) * P - 30) < 0.3
    assert not b.store.events("clock")  # the PPK2 stayed the clock
    n, _, measured = b.store.progress
    assert n * P > 31.5 and 1.0 < measured < 3.5
    wall = (b.store.finished[0][2] - b.store.created[0]).total_seconds()
    assert abs(n * P - wall) < 0.1  # what comes after it sits where the clock says
    assert b.svc.timeline.status()["suspends"] == 1 and b.svc.meter.stats.reconnects == 0


def test_suspend_while_the_pc_is_the_clock(bench, monkeypatch):
    b = bench
    b.mgr.start_session("t", SessionConfig(kind="soak"))
    b.svc.meter.stop_stream()
    time.sleep(0.6)
    sleep_for(monkeypatch, 12.0)
    time.sleep(0.8)
    b.mgr.stop_session()
    by = {e["data"]["reason"]: (e["end_idx"] - e["start_idx"]) * P for e in b.store.events("gap")}
    assert set(by) == {"suspend", "measuring_off"} and abs(by["suspend"] - 12) < 0.3 and by["measuring_off"] > 13


def test_a_clock_that_is_set_is_no_gap(bench, monkeypatch):
    b = bench
    b.mgr.start_session("t", SessionConfig(kind="soak"))
    time.sleep(1.0)
    d0, w0 = b.svc.ring.end, b.svc.timeline.wall_at(b.svc.ring.end)
    wall = hostclock.wall
    monkeypatch.setattr(hostclock, "wall", lambda: wall() + 3600)
    time.sleep(1.2)
    end = b.svc.ring.end
    assert (end - d0) * P < 2.5  # the count doesn't jump
    assert abs(b.svc.timeline.wall_at(end) - w0 - 3600 - (end - d0) * P) < 0.05  # clock times follow
    b.mgr.stop_session()
    assert not b.store.events("gap") and b.svc.timeline.status()["suspends"] == 0
    # the recording knows both sides of the step
    pts = ClockPoints(b.store.clock)
    s0 = b.store.created[0].timestamp()
    assert abs(pts.wall_at(50_000) - s0 - 0.5) < 0.01
    n = b.store.progress[0]
    assert abs(pts.wall_at(n) - s0 - 3600 - n * P) < 0.01
    assert abs((b.store.finished[0][2] - b.store.created[0]).total_seconds() - 3600 - n * P) < 0.05


# no PPK2 at all -------------------------------------------------------------------------------------------------
def test_without_a_ppk2_the_timeline_runs(tmp_path):
    with Bench(tmp_path, ppk2_port="/dev/no-such-ppk2") as b:
        until(lambda: b.svc.sources["uart"].log.last_seq >= 0)
        time.sleep(0.5)
        assert b.svc.ring._cur is None  # no live buffer in memory
        assert abs((b.svc.timeline.stamp() - b.svc.ring.end) * P) < 0.3
        for ln in b.svc.sources["uart"].log.after(-1):
            assert abs(b.svc.timeline.wall_at(ln.sample_idx) - ln.wall) < 2e-3
        b.svc.external("analyzer:uart0").push([{"t": time.time(), "text": "hi"}])
        (ln,) = b.svc.sources["analyzer:uart0"].log.after(-1)
        assert abs(b.svc.timeline.wall_at(ln.sample_idx) - ln.wall) < 1e-3
        # recording and saving still need current (until there are recordings without it)
        with pytest.raises(SessionError):
            b.mgr.start_session("t", SessionConfig())
        with pytest.raises(SessionError, match="nothing was measured"):
            b.mgr.save_range("t", b.svc.ring.end - 30_000, b.svc.ring.end)
        with pytest.raises(DeviceError):
            b.svc.meter.stop_stream()


def running_row(started_ago_s, n_samples, points_ago=None, ppm=0.0):
    t = time.time()
    start = datetime.fromtimestamp(t - started_ago_s, timezone.utc)
    pts = [[0, start.timestamp()]]
    if points_ago is not None:
        idx = round((started_ago_s - points_ago) * RATE * (1 + ppm * 1e-6))
        pts.append([idx, t - points_ago])
    return {"id": 7, "name": "t", "kind": "soak", "started_at": start, "n_samples": n_samples, "charge_c": 0.5,
            "signals": [{"kind": "current", "id": "ppk2", "label": "PPK2"}],
            "measured_s": 10.0, "config": SessionConfig(kind="soak", voltage_mv=3300).to_dict(), "clock_points": pts}


def test_a_recording_interrupted_by_a_restart_resumes_and_ends_without_a_ppk2(tmp_path):
    store = Store(running_row(60.0, 50 * RATE))
    with Bench(tmp_path, store, plugged=False) as b:
        until(lambda: b.mgr.active, 3)
        time.sleep(2.6)
        st = b.mgr.status()["session"]
        assert 62 < st["duration_s"] < 66 and st["measured_s"] == 10.0 and st["charge_c"] == 0.5
        assert b.mgr.stop_session() == {"stopped": 7}
    gaps = {e["data"]["reason"]: (e["start_idx"], e["end_idx"]) for e in store.events("gap")}
    assert set(gaps) == {"capture_restart", "no_meter"}
    assert gaps["capture_restart"][0] == 50 * RATE and gaps["capture_restart"][1] == gaps["no_meter"][0]
    assert gaps["no_meter"][1] == store.progress[0] and store.finished[0][:2] == (7, "stopped")
    assert not store.all("rollups") and not store.all("segments") and not (tmp_path / "sessions").exists()
    lines = rec_lines(b)
    assert lines and all(abs(t - came) < 0.05 for t, came in lines)


def test_a_ppk2_that_comes_back_after_the_restart_is_recorded_again(tmp_path):
    (tmp_path / "power.json").write_text('{"mv": 3300, "on": true, "board": null}')  # what the board had
    store = Store(running_row(60.0, 50 * RATE))
    with Bench(tmp_path, store, plugged=False, auto_stream=False) as b:  # the recording makes it measure
        until(lambda: b.mgr.active, 3)
        time.sleep(0.8)
        b.ppk2.sim.present = True
        until(lambda: b.svc.power.on)
        time.sleep(0.7)
        b.mgr.stop_session()
    assert [e["data"]["clock"] for e in store.events("clock")] == ["pc", "meter"]
    gaps = {e["data"]["reason"]: (e["start_idx"], e["end_idx"]) for e in store.events("gap")}
    assert set(gaps) == {"capture_restart", "no_meter"}
    assert gaps["capture_restart"][1] == gaps["no_meter"][0] < gaps["no_meter"][1] < store.progress[0]
    assert len(store.events("dut_restore")) == 1
    assert store.progress[2] > 10.3  # measured_s goes on from before


def test_a_restart_with_the_ppk2_there_is_as_before(tmp_path):
    (tmp_path / "power.json").write_text('{"mv": 3300, "on": true, "board": null}')
    store = Store(running_row(60.0, 50 * RATE))
    with Bench(tmp_path, store) as b:
        until(lambda: b.mgr.active)
        time.sleep(1.3)
        b.mgr.stop_session()
    (gap,) = store.events("gap")
    assert gap["data"] == {"reason": "capture_restart"} and not store.events("clock")
    assert len(store.events("dut_restore")) == 1 and store.progress[2] > 10.5


def test_resume_goes_on_from_the_newest_clock_point(tmp_path):
    """After days the PPK2's count is off the clock (here 60 ppm, 6 s in a day): the place is taken from the last
    minute, not from the start, or the recording would jump by that much."""
    row = running_row(100_000.0, 0, points_ago=30.0, ppm=60.0)
    row["n_samples"] = row["clock_points"][1][0] + 20 * RATE
    store = Store(row)
    with Bench(tmp_path, store, plugged=False) as b:
        until(lambda: b.mgr.active, 3)
        time.sleep(0.7)
        b.mgr.stop_session()
    gap = next(e for e in store.events("gap") if e["data"]["reason"] == "capture_restart")
    assert 9 < (gap["end_idx"] - gap["start_idx"]) * P < 14
    # a clock set back while capture was down never takes the recording back
    row = running_row(100.0, 500 * RATE)
    store = Store(row)
    with Bench(tmp_path, store, plugged=False) as b:
        until(lambda: b.mgr.active, 3)
        time.sleep(0.7)
        b.mgr.stop_session()
    assert store.progress[0] >= 500 * RATE and store.clock[-1][0] >= 500 * RATE


# storage ----------------------------------------------------------------------------------------------------------
def test_no_file_for_a_stretch_without_current(tmp_path):
    svc = CaptureService(Config(ppk2_port="sim://", uart_port="", usb_port="", ring_seconds=300))
    mgr = SessionManager(svc, Store(), tmp_path, 0)
    rec = mgr._recorder(7, datetime(2026, 1, 1, tzinfo=timezone.utc), 0, 0, SessionConfig(kind="detail"))
    rec.missing = lambda: None
    segs = []
    for part in (30, None, None, None, None, 40):  # x 30 s or 40 s of current, 4 × 40 s without
        n = (part or 40) * RATE
        svc.ring.append(np.full(n, 1e-3, np.float32), np.zeros(n, np.uint8)) if part else svc.ring.skip(n)
        segs += rec.tick()["segments"]
    segs += rec.tick(final=True)["segments"]
    assert [(s["start_idx"] // RATE, s["n_samples"] // RATE) for s in segs] == [(0, 60), (180, 50)]  # 60-180: nothing
    assert rec.measured_s == pytest.approx(70) and rec.processed_samples == 230 * RATE
    assert rec.charge_c / rec.measured_s == pytest.approx(1e-3, rel=1e-6)


# clock points -----------------------------------------------------------------------------------------------------
def test_clock_points_keep_few_and_give_back_every_minute():
    rng = np.random.default_rng(3)
    pts, want = ClockPoints(), []
    for k in range(7 * 1440):  # a week, once a minute: -5.4 ppm with a slow wander, ±0.1 ms of noise
        idx = k * 60 * RATE
        wall = 1.8e9 + idx * P * (1 - 5.4e-6) + 2e-3 * np.sin(k / 400) + rng.normal(0, 5e-5)
        pts.add(idx, wall)
        want.append((idx, wall))
    assert len(pts.points) < 200  # a few KB
    back = ClockPoints(pts.points)
    assert max(abs(back.wall_at(i) - w) for i, w in want) <= TOLERANCE_S + 2e-6
    assert abs(back.wall_at(want[-1][0]) - (1.8e9 + want[-1][0] * P)) > 3  # 3 s a week: what it's for
    more = ClockPoints(pts.points)  # after a restart of capture it goes on
    more.add(want[-1][0] + 6_000_000, want[-1][1] + 60)
    assert more.points[: len(pts.points)] == pts.points and len(more.points) == len(pts.points) + 1
    more.add(5, 1.0)  # never back
    assert len(more.points) == len(pts.points) + 1


def test_clock_points_a_step_stays_a_step():
    pts = ClockPoints()
    pts.add(0, 1000.0)
    pts.add(6_000_000, 1060.0)
    pts.step(8_000_000, 1080.0, 500.0)  # set back
    pts.add(12_000_000, 540.0)
    assert pts.wall_at(7_000_000) == pytest.approx(1070.0, abs=1e-3)
    assert pts.wall_at(8_000_000) == pytest.approx(1080.0, abs=1e-3)
    assert pts.wall_at(8_000_001) == pytest.approx(500.00001, abs=1e-3)
    assert pts.wall_at(13_000_000) == pytest.approx(550.0, abs=1e-3)
    assert ClockPoints().wall_at(3) is None


def test_a_minute_of_clock_points_reaches_the_database(bench, monkeypatch):
    import capture.sessions as sessions
    monkeypatch.setattr(sessions, "CLOCK_POINT_EVERY_S", 0.2)
    b = bench
    b.mgr.start_session("t", SessionConfig(kind="soak"))
    time.sleep(1.3)
    assert len(b.store.clock) >= 2 and b.store.clock[0] == [0, round(b.store.created[0].timestamp(), 6)]
    b.mgr.stop_session()
    n = b.store.progress[0]
    assert b.store.clock[-1][0] >= n - 1000
    stopped = b.store.created[0] + timedelta(seconds=n * P)
    assert abs((b.store.finished[0][2] - stopped).total_seconds()) < 0.02
