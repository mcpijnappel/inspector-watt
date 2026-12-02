"""What isn't stored or is lost says so: bus messages while the disk is (almost) full or the database is away too long,
and stretches of a log while its source was away. And lines that are sent twice are kept once."""

import time
from collections import namedtuple

import pytest
import serial

import capture.recorder as recorder
import capture.sessions as sessions
from capture.lines import LineSplitter
from capture.recorder import SessionConfig
from capture.sources import ExternalSource, SerialPortSource
from capture.store import StoreUnavailable, count_events
from capture.timeline import Timeline
from capture.ringbuffer import RingBuffer
from capture.usb import UsbManager
from test_timeline import P, Bench, Store, until

GB = 2**30
I2C = {"kind": "bus", "id": "analyzer:i2c", "label": "I2C"}


@pytest.fixture
def bench(tmp_path):
    with Bench(tmp_path, ppk2_port="") as b:  # no meter: the count is the PC's clock
        b.svc.apply_streams({"uart": {"use": "main"}})
        yield b


@pytest.fixture
def disk(monkeypatch):
    """The free space on the disk, in GB."""
    class Disk:
        free = 100.0
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(recorder.shutil, "disk_usage", lambda p: usage(0, 0, int(Disk.free * GB)))
    return Disk


def post(b, kinds, t0=None, window=True):
    """A piece the analyzer decoded: 10 messages of each kind, 1 ms apart, and the stretch they're in."""
    a = b.svc.ring.end - 20_000 if t0 is None else t0
    for kind in kinds:
        for k in range(10):
            b.mgr.note_event(kind, a + k * 100, a + k * 100 + 30, module="analyzer:1", label=f"{kind} {k}")
    if window:
        b.mgr.note_event("bus_window", a - 100, a + 2000, module="analyzer:1", label="bus: 10 messages", messages=10)
    return a


def stored(b, kind):
    return b.store.events(kind)


# the disk reserve ------------------------------------------------------------------------------------------------
def test_a_full_disk_stops_bus_messages_and_marks_the_stretch(bench, disk):
    b = bench
    b.mgr.min_free_bytes = 10 * GB
    b.mgr.start_session("t", SessionConfig(), buses=[I2C])
    time.sleep(0.6)
    post(b, ["i2c", "spi"])
    until(lambda: len(stored(b, "bus_window")) == 1)
    assert len(stored(b, "i2c")) == len(stored(b, "spi")) == 10 and "missed" not in stored(b, "bus_window")[0]["data"]
    disk.free = 9.9
    a = post(b, ["i2c", "spi"])
    until(lambda: len(stored(b, "bus_window")) == 2)
    assert len(stored(b, "i2c")) == 10  # none of them
    w = stored(b, "bus_window")[1]
    why = "less than 10 GB was free on the disk"
    assert w["data"] == {"label": f"bus not stored: {why}", "messages": 0, "missed": why, "not_stored": True}
    s0 = b.mgr.active.rec.s0
    assert (w["start_idx"], w["end_idx"], w["module"]) == (a - 100 - s0, a + 2000 - s0, "analyzer:1")
    (low,) = stored(b, "low_disk")
    assert low["data"] == {"skipped": "bus messages"}
    post(b, ["i2c"])  # still full: said once
    until(lambda: len(stored(b, "bus_window")) == 3)
    # everything else goes on: the log, other events, a stretch that had no messages
    b.mgr.note_event("bus_window", b.svc.ring.end - 500, b.svc.ring.end - 400, module="analyzer:1", messages=0, quiet=True)
    b.mgr.note_event("flash", b.svc.ring.end - 100)
    until(lambda: stored(b, "flash"))
    assert stored(b, "bus_window")[3]["data"] == {"messages": 0, "quiet": True} and len(stored(b, "low_disk")) == 1
    disk.free = 20
    post(b, ["i2c"])
    until(lambda: len(stored(b, "i2c")) == 20)
    assert "missed" not in stored(b, "bus_window")[-1]["data"]
    assert count_events(b.store.all("events"))[("analyzer", "bus_window")] == [5, 2]


def test_messages_without_a_stretch_of_their_own_get_one(bench, disk, monkeypatch):
    """The UART as a bus: no bus_window comes with them."""
    b = bench
    b.mgr.min_free_bytes = 10 * GB
    b.mgr.start_session("t", SessionConfig(), buses=[I2C])
    time.sleep(0.5)
    disk.free = 1
    monkeypatch.setattr(recorder, "UNSTORED_WAIT_S", 0.5)
    a = post(b, ["uart"], window=False)
    until(lambda: stored(b, "bus_window"))
    (w,) = stored(b, "bus_window")
    s0 = b.mgr.active.rec.s0
    assert w["data"]["not_stored"] and (w["start_idx"], w["end_idx"]) == (a - s0, a + 900 + 30 - s0)
    # the recording stops meanwhile: nothing is left unmarked, also not what comes in after the stop
    monkeypatch.setattr(recorder, "UNSTORED_WAIT_S", 999)
    post(b, ["uart"], window=False)
    b.mgr.stop_session()
    assert len(stored(b, "bus_window")) == 2
    post(b, ["i2c"], t0=b.mgr._ended.stop_idx - 5000)
    until(lambda: len(stored(b, "bus_window")) == 3)
    assert stored(b, "bus_window")[2]["data"]["not_stored"] and not stored(b, "i2c")


def test_a_database_thats_away_too_long_costs_the_oldest_messages(bench, monkeypatch):
    """The memory isn't filled with them; what's dropped is marked, what's kept goes in when it's back."""
    b = bench
    monkeypatch.setattr(sessions, "MAX_PENDING_BUS", 25)
    b.mgr.start_session("t", SessionConfig(), buses=[I2C])
    time.sleep(0.5)
    real = b.store.write_batch

    def down(sid, batch):
        raise StoreUnavailable("down")
    b.store.write_batch = down
    time.sleep(0.6)
    starts = [post(b, ["i2c"], window=False) for _ in range(6)]
    until(lambda: len([e for e in b.mgr._pending["events"] if e["kind"] == "i2c"]) == 25)
    b.store.write_batch = real
    until(lambda: len(stored(b, "i2c")) == 25)
    (mark,) = stored(b, "bus_window")
    s0 = b.mgr.active.rec.s0
    assert mark["data"]["missed"] == "the database wasn't reachable for too long" and mark["start_idx"] == starts[0] - s0
    assert mark["start_idx"] < mark["end_idx"] <= starts[-1] + 930 - s0
    time.sleep(0.6)
    post(b, ["i2c"])
    until(lambda: len(stored(b, "i2c")) == 35)
    assert len(stored(b, "bus_window")) == 2  # the next outage gets a mark of its own


# a source that was away ---------------------------------------------------------------------------------------------
class FakeSerial:
    """A serial adapter that can be unplugged; `feed` is what comes in."""

    def __init__(self):
        self.there, self.feed = True, b""

    def open(self):
        if not self.there:
            raise OSError("not plugged in")
        return self

    def read(self, n):
        if not self.there:
            raise serial.SerialException("device disconnected")
        if not self.feed:
            time.sleep(0.02)
            return b""
        out, self.feed = self.feed[:n], self.feed[n:]
        return out

    @property
    def in_waiting(self):
        return len(self.feed)

    def close(self):
        pass


@pytest.fixture
def adapter(bench, monkeypatch):
    """The UART adapter of the bench, unplugged and plugged in at will."""
    s, src = FakeSerial(), bench.svc.sources["uart"]
    monkeypatch.setattr("capture.sources.RETRY_S", 0.1)
    monkeypatch.setattr(src, "_open", s.open)
    src._moved = True
    until(lambda: src.connected and src._ser is s)
    return s


def test_an_unplugged_adapter_leaves_a_gap_in_the_log(bench, adapter):
    b, src = bench, bench.svc.sources["uart"]
    b.mgr.start_session("t", SessionConfig())
    time.sleep(0.5)
    adapter.feed = b"before\nhalf a li"
    until(lambda: len(src.log.after(-1)) >= 1 and src._splitter._buf)
    t0 = b.svc.ring.end
    adapter.there = False
    until(lambda: src.away)
    time.sleep(0.5)
    adapter.feed, adapter.there = b"after\n", True
    until(lambda: src.away is None)
    t1 = b.svc.ring.end
    until(lambda: any(ln[5] == "after" for ln in b.store.all("lines")))
    (g,) = stored(b, "log_gap")
    s0 = b.mgr.active.rec.s0
    assert g["data"] == {"source": "uart", "label": "UART", "reason": "the UART adapter was disconnected"} and g["module"] is None
    assert abs(g["start_idx"] + s0 - t0) < 20_000 and abs(g["end_idx"] + s0 - t1) < 20_000 and g["end_idx"] - g["start_idx"] > 45_000
    # what had come in is there, the gap isn't a line, and the log shows it between them
    assert [ln[5] for ln in b.store.all("lines") if ln[5] in ("before", "half a li", "after") or "missing" in ln[5]] == ["before", "half a li", "after"]
    log = [ln.to_dict() for ln in src.log.after(-1)][-4:]
    assert [(ln["text"], "gap" in ln) for ln in log if "gap" not in ln] == [("before", False), ("half a li", False), ("after", False)]
    assert log[2]["gap"]["reason"] == g["data"]["reason"] and log[2]["sample_idx"] == g["start_idx"] + s0


def test_only_what_is_known_to_be_lost(bench, adapter):
    """Not a quiet log, not another port, not a source that isn't stored, not one that was never there."""
    b, src = bench, bench.svc.sources["uart"]
    b.mgr.start_session("t", SessionConfig())
    time.sleep(0.8)  # quiet
    b.svc.apply_streams({"uart": {"use": "off"}})
    adapter.there = False
    until(lambda: src.error)
    assert src.away is None
    adapter.there = True
    until(lambda: src.connected)
    b.svc.apply_streams({"uart": {"use": "main"}})
    time.sleep(0.2)
    adapter.there = False
    until(lambda: src.away)
    b.svc.apply_streams({"uart": {"use": "off"}})  # not a log any more
    assert src.away is None
    adapter.there = True
    until(lambda: src.connected)
    b.svc.apply_streams({"uart": {"use": "main"}})
    adapter.there = False
    until(lambda: src.away)
    src.set_port("")  # taken off this bench, on purpose
    until(lambda: src.away is None)
    b.mgr.stop_session()
    assert not stored(b, "log_gap")
    never = SerialPortSource("uart", "UART", "/dev/nope", b.svc.timeline, "main")
    never.start()
    time.sleep(0.2)
    assert never.error and never.away is None
    never.stop()


def test_a_recording_that_begins_or_ends_in_a_gap_has_its_part_of_it(bench, adapter):
    b, src = bench, bench.svc.sources["uart"]
    time.sleep(0.2)
    adapter.there = False
    until(lambda: src.away)
    time.sleep(0.3)
    b.mgr.start_session("begins in it", SessionConfig())
    s0 = b.mgr.active.rec.s0
    time.sleep(0.8)
    adapter.there = True
    until(lambda: src.away is None)
    until(lambda: stored(b, "log_gap"))
    (g,) = stored(b, "log_gap")
    assert g["start_idx"] == 0 and 60_000 < g["end_idx"] < b.svc.ring.end - s0 + 10_000
    adapter.there = False
    until(lambda: src.away)
    time.sleep(0.6)
    b.mgr.stop_session()
    g = stored(b, "log_gap")[-1]
    n, _, _ = b.store.progress
    assert g["end_idx"] == n and g["end_idx"] - g["start_idx"] > 40_000 and len(stored(b, "log_gap")) == 2


def test_save_from_live_has_the_gaps_that_reach_into_it(tmp_path):
    with Bench(tmp_path, ppk2_port="") as b:
        b.svc.apply_streams({"uart": {"use": "main"}, "analyzer:uart0": {"use": "extra"}})
        src = b.svc.external("analyzer:uart0")
        tl = b.svc.timeline
        time.sleep(2.2)
        end = b.svc.ring.end
        a = end - 200_000
        w = lambda idx: tl.wall_at(idx)  # noqa: E731
        src.push([{"t": w(a - 50_000), "end_t": w(a + 20_000), "gap": "one"}, {"t": w(a + 30_000), "text": "a line"},
                  {"t": w(a + 60_000), "end_t": w(a + 70_000), "gap": "two"}, {"t": w(a + 180_000), "end_t": w(a + 260_000), "gap": "three"},
                  {"t": w(a - 90_000), "end_t": w(a - 80_000), "gap": "before it"}])
        b.mgr.save_range("piece", a, end, without_current=True)
        got = [(e["start_idx"], e["end_idx"], e["data"]["reason"]) for e in stored(b, "log_gap")]
        assert [(round(x, -2), round(y, -2), r) for x, y, r in got] == [(0, 20_000, "one"), (60_000, 70_000, "two"), (180_000, 200_000, "three")]
        assert "a line" in [ln[5] for ln in b.store.all("lines")]
        assert not any("missing" in ln[5] for ln in b.store.all("lines"))


def test_capture_restarts_while_a_source_is_away(tmp_path):
    with Bench(tmp_path, ppk2_port="") as b:
        b.svc.apply_streams({"uart": {"use": "main"}, "analyzer:uart0": {"use": "extra"}})
        src = b.svc.external("analyzer:uart0", "Pin UART")
        b.mgr.start_session("t", SessionConfig())
        time.sleep(0.6)
        src.push([], "r1", 0, {"since": b.svc.timeline.wall_at(b.svc.ring.end), "reason": "the analyzer stopped streaming"}, None)
        time.sleep(0.6)
        store = b.store
    (g,) = store.events("log_gap")  # written as it shut down
    n, _, _ = store.progress
    assert g["data"]["label"] == "Pin UART" and g["end_idx"] == n and g["end_idx"] - g["start_idx"] > 40_000


# the module's lines: sent again, restarted, away ---------------------------------------------------------------------
@pytest.fixture
def ext():
    tl = Timeline(RingBuffer(100_000))
    return ExternalSource("analyzer:uart0", "Pin UART", tl, "main")


def texts(src):
    return [ln.gap["reason"] if ln.gap else ln.text for ln in src.log.after(-1)]


def test_lines_sent_again_are_kept_once(ext):
    t = time.time()
    items = [{"t": t + k, "text": f"line {k}"} for k in range(6)]
    ext.push(items[:3], "r1", 0)
    ext.push(items[:3], "r1", 0)  # the answer got lost: the same again
    ext.push(items[1:5], "r1", 1)  # and again, with what came in meanwhile
    ext.push(items[5:], "r1", 5)
    assert texts(ext) == [f"line {k}" for k in range(6)]
    ext.push(items[:1], "r2", 0)  # another run of the module: its own numbers
    assert texts(ext)[-1] == "line 0"
    ext.push([{"t": t, "text": "no run"}])  # as a module sends that doesn't number them
    ext.push([{"t": t, "text": "no run"}])
    assert texts(ext)[-2:] == ["no run", "no run"]


def test_a_restart_of_the_module_is_a_gap(ext):
    t = time.time() - 60
    ext.push([{"t": t, "text": "a"}], "r1", 0, None, {"since": t - 5, "upto": t + 1})
    ext.push([], "r1", 1, None, {"since": t - 5, "upto": t + 8})  # quiet, but read up to there
    ext.push([{"t": t + 13, "text": "b"}], "r2", 0, None, {"since": t + 12, "upto": t + 14})
    (g,) = [ln for ln in ext.log.after(-1) if ln.gap]
    assert texts(ext) == ["a", "the module that reads it was restarted", "b"] and g.wall == t + 8
    assert (g.gap["end_idx"] - g.sample_idx) * P == pytest.approx(4, abs=0.01)
    # it wasn't read before, on purpose: switched off, or not stored
    ext.push([], "r2", 1, None, None)
    ext.push([], "r3", 0, None, {"since": t + 30, "upto": t + 31})
    ext.set_use("off")
    ext.set_use("main")
    ext.push([], "r4", 0, None, {"since": t + 40, "upto": t + 41})
    assert len(texts(ext)) == 3


def test_away_until_the_lines_come_again(ext):
    t = time.time() - 60
    ext.push([], "r1", 0, {"since": t, "reason": "the analyzer stopped streaming"}, {"since": t - 5, "upto": t})
    assert ext.away[3] == "the analyzer stopped streaming" and texts(ext) == []
    ext.push([{"t": t, "end_t": t + 6, "gap": "the analyzer stopped streaming"}, {"t": t + 7, "text": "back"}], "r1", 0, None, {"since": t - 5, "upto": t + 8})
    assert ext.away is None and texts(ext) == ["the analyzer stopped streaming", "back"]
    ext.push([], "r1", 2, {"since": t + 9, "reason": "again"}, {"since": t - 5, "upto": t + 9})
    ext.push([], "r1", 2, None, None)  # switched off meanwhile: not a loss
    assert ext.away is None and len(texts(ext)) == 2


# the board's USB -----------------------------------------------------------------------------------------------------
def test_usb_marks_only_a_port_that_is_there_and_cant_be_opened(monkeypatch, tmp_path):
    monkeypatch.setattr("capture.usb.REFUSED_S", 0.2)
    tl = Timeline(RingBuffer(100_000))
    port = tmp_path / "ttyACM9"
    usb = UsbManager(str(port), timeline=tl, use="main")
    fails = [True]
    fake = FakeSerial()

    def opened():
        if fails[0]:
            raise OSError("Permission denied")
        return fake.open()
    monkeypatch.setattr(usb, "_open", opened)
    usb.start()
    try:
        time.sleep(0.4)  # not there: the board sleeps
        assert usb.away is None and not usb.log.after(-1)
        port.touch()
        until(lambda: usb.away)
        assert usb.away[3] == "the board's USB couldn't be opened (Permission denied)"
        fails[0] = False
        until(lambda: usb.connected)
        (ln,) = usb.log.after(-1)
        assert ln.gap and (ln.gap["end_idx"] - ln.sample_idx) * P > 0.15
        # the board sleeps or resets, the console is closed on purpose, flashing: none of them is a loss
        fake.there = False
        until(lambda: not usb.connected)
        port.unlink()
        fake.there = True
        time.sleep(0.4)
        port.touch()
        until(lambda: usb.connected)
        usb.hold()
        time.sleep(0.4)
        usb.release()
        until(lambda: usb.connected)
        usb.set_use("off")
        until(lambda: not usb.connected)
        time.sleep(0.4)
        assert usb.away is None and len(usb.log.after(-1)) == 1
    finally:
        usb.stop()


def test_the_splitter_gives_up_what_it_has():
    s = LineSplitter()
    assert s.flush() == []
    s.feed(b"half", 1.0, 2.0)
    assert s.flush() == [(1.0, 2.0, b"half")] and s.flush() == []


# a session that was deleted -------------------------------------------------------------------------------------------
def test_whats_left_for_a_deleted_session_is_dropped(tmp_path):
    class Deleted(Store):
        def write_batch(self, sid, batch):
            return False
    from capture.recorder import new_batch
    with Bench(tmp_path, Deleted(), ppk2_port="") as b:
        b.mgr._spool(3, new_batch())
        until(lambda: not list(b.mgr.spool_dir.glob("*.pkl")), 15)
        assert not b.store.batches and b.mgr._thread.is_alive()
