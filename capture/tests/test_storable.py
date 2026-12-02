"""What the database's text and jsonb can't hold (a NUL from a UART at a wrong speed) is replaced where it comes in, and a
batch that can't be written doesn't stop the recording."""

import time

import pytest

from capture import storable
from capture.lines import LineLog
from capture.modules import ModuleEvents
from capture.recorder import SessionConfig, new_batch
from capture.sessions import NotWritten
from capture.sources import ExternalSource, SerialPortSource
from capture.timeline import Timeline
from capture.ringbuffer import RingBuffer
from capture.usb import UsbManager
from test_timeline import Bench, until

NAN, INF = float("nan"), float("inf")
BAD, GOOD = "a\0b\ud800c\udfff\0", "a�b�c��"


def test_what_postgres_cant_hold():
    assert storable.text(BAD) == GOOD
    assert storable.text("gewoon é 😀 \x01\x1b[0m\t") == "gewoon é 😀 \x01\x1b[0m\t"  # everything else stays
    assert storable.data({BAD: [BAD, {"x": (1, BAD)}], "n": None, "b": True, "i": 2**40, "f": 1.5, "bad": [NAN, INF, -INF]}) == {
        GOOD: [GOOD, {"x": [1, GOOD]}], "n": None, "b": True, "i": 2**40, "f": 1.5, "bad": [None, None, None]}


def test_every_source_s_lines(tmp_path):
    timeline = Timeline(RingBuffer(100_000))
    uart = SerialPortSource("uart", "UART adapter", "", timeline)
    uart._emit([(0.0, 0.0, b"\0a\0\r\n"), (0.0, 0.0, b"\xe9\0\n")])
    assert [ln.text for ln in uart.log.after(-1)] == ["�a�", "��"]
    usb = UsbManager("", timeline)
    usb._emit([(0.0, 0.0, b"a\0\r\n")])
    assert [ln.text for ln in usb.log.after(-1)] == ["a�"]
    mod = ExternalSource("analyzer:uart0", "UART", timeline, "main")
    now = time.time()
    mod.push([{"t": now, "text": BAD + "\r\n"}, {"t": now - 0.2, "end_t": now - 0.1, "text": "", "gap": BAD}])
    line, gap = mod.log.after(-1)
    assert line.text == GOOD and gap.gap["reason"] == GOOD and "\0" not in gap.text


def test_a_lines_log_takes_any_text():
    log = LineLog("x")
    assert log.add(0, 0, 0, "\0").text == "�"


def test_module_events_on_live_and_in_the_recording():
    noted = []

    class Sessions:
        def note_event(self, kind, start, end=None, *, module=None, **data):
            noted.append(data)
            return True
    ev = ModuleEvents(Timeline(RingBuffer(100_000)), Sessions())
    ev.add("analyzer:1", [{"kind": "i2c", "t": time.time(), "data": {"label": BAD, "v": NAN}}])
    assert noted == [{"label": GOOD, "v": None}] and ev.live()[0]["data"] == noted[0]


def test_the_recorder_s_own_events(tmp_path):
    with Bench(tmp_path, ppk2_port="") as b:
        b.svc.apply_streams({"uart": {"use": "main"}})
        b.mgr.start_session("t", SessionConfig())
        b.mgr.note_event("flash", b.svc.ring.end, project=BAD, size=NAN)  # comes with the upload, from another PC
        until(lambda: b.store.events("flash"))
        assert b.store.events("flash")[0]["data"] == {"project": GOOD, "size": None}


def test_a_batch_that_cant_be_written_is_kept_and_the_recording_goes_on(tmp_path):
    """Whatever the reason: the thread that records goes on, Stop works, and the batch goes to the spool."""
    with Bench(tmp_path, ppk2_port="") as b:
        b.svc.apply_streams({"uart": {"use": "main"}})
        b.mgr.start_session("t", SessionConfig())
        until(lambda: b.mgr.db_ok)
        real = b.store.write_batch

        def broken(sid, batch):
            raise KeyError("start_idx")
        b.store.write_batch = broken
        until(lambda: not b.mgr.db_ok)
        b.mgr.note_event("flash", b.svc.ring.end)
        time.sleep(1.2)
        assert b.mgr._thread.is_alive() and "start_idx" in b.mgr.last_error
        assert b.mgr.status()["session"]["lag_s"] < 2
        b.store.write_batch = real
        until(lambda: b.store.events("flash"))
        assert b.mgr.db_ok and b.mgr.last_error is None
        b.store.write_batch = broken
        sid = b.mgr.active.id
        assert b.mgr.stop_session() == {"stopped": sid}
        b.mgr._flush_late(final=True)
        assert list(b.mgr.spool_dir.glob(f"session-{sid}-*.pkl"))
        assert b.mgr._thread.is_alive()


def test_a_spool_file_that_cant_be_written_doesnt_hold_up_the_others(tmp_path):
    with Bench(tmp_path, ppk2_port="") as b:
        b.mgr._last_spool_check = time.monotonic() + 1000  # only here
        wrote = []

        def write(sid, batch):
            if sid == 1:
                raise KeyError("x")
            wrote.append(sid)
            return True
        b.store.write_batch = write
        b.mgr._spool(1, new_batch())
        b.mgr._spool(2, new_batch())
        b.mgr._replay_spool()
        assert wrote == [2] and [p.name.split("-")[1] for p in b.mgr.spool_dir.glob("*.pkl")] == ["1"]
        with pytest.raises(NotWritten):
            b.mgr._store_batch(1, new_batch())


def test_a_step_that_fails_doesnt_end_the_thread(tmp_path, monkeypatch):
    with Bench(tmp_path, ppk2_port="") as b:
        n = []

        def fails():
            n.append(1)
            raise OSError("no")
        monkeypatch.setattr(b.mgr, "_flush_late", fails)
        until(lambda: len(n) >= 2)
        assert b.mgr._thread.is_alive()
        monkeypatch.undo()
