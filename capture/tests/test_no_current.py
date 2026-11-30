"""Recordings without current (benches C and D, and a PPK2 that isn't connected): they store the signals they have, what
they store is fixed at their start, and their charge is empty, never 0."""

import time
from datetime import datetime, timezone

import numpy as np
import pytest
from fastapi.testclient import TestClient

from capture import hostclock
from capture.api import create_app
from capture.config import Config
from capture.recorder import SessionConfig
from capture.service import CaptureService
from capture.sessions import SessionError, SessionManager
from test_timeline import P, Bench, Store, sleep_for, until

I2C = {"kind": "bus", "id": "analyzer:i2c", "label": "I2C"}
UART = {"kind": "serial", "id": "uart", "label": "UART"}
CURRENT = {"kind": "current", "id": "ppk2", "label": "PPK2"}


class SignalStore(Store):
    def create_session(self, name, kind, started_at, config, notes, signals):
        self.kind, self.config, self.signals = kind, config, signals
        return super().create_session(name, kind, started_at, config, notes, signals)

    def events_all(self):
        return [(e["kind"], e["data"]) for e in self.all("events")]


def bench(tmp_path, ppk2_port="", **kw):
    return Bench(tmp_path, kw.pop("store", SignalStore()), ppk2_port=ppk2_port, **kw)


def files(tmp_path):
    return list(tmp_path.rglob("*.parquet"))


def without_current(b, tmp_path):
    """Nothing about current was stored."""
    assert not b.store.all("rollups") and not b.store.all("segments") and not files(tmp_path)
    assert not b.store.events("wake")
    n, charge, measured = b.store.progress
    assert charge is None and measured == 0.0
    return n * P


def test_bench_c_records_its_log(tmp_path):
    with bench(tmp_path) as b:
        b.mgr.start_session("c", SessionConfig(kind="detail", voltage_mv=3700, raw_buffer_hours=1, battery=None), "note")
        time.sleep(2.6)
        st = b.mgr.status()["session"]
        assert st["kind"] is None and st["charge_c"] is None and st["signals"] == [UART] and not st["awake"]
        assert 1.5 < st["duration_s"] < 3.5 and st["battery"] is None
        b.mgr.stop_session()
        assert b.store.kind is None and b.store.signals == [UART]
        # nothing about current in what it was recorded with
        assert b.store.config == {"kind": None, "uart_baud": None, "main_log": "uart", "max_duration_s": None}
        dur = without_current(b, tmp_path)
        assert abs(dur - (b.store.finished[0][2] - b.store.created[0]).total_seconds()) < 0.05
        assert b.svc.ring._cur is None  # no live buffer in memory
        lines = b.store.all("lines")
        assert lines and all(ln[3] is not None and 0 <= ln[3] * P <= dur + 0.6 for ln in lines)
        # it says which clock it had, and nothing else happened
        assert b.store.events_all() == [("clock", {"clock": "pc", "reason": "no_meter"})]


def test_bench_d_records_bus_messages(tmp_path):
    with bench(tmp_path) as b:
        b.mgr.start_session("d", SessionConfig(kind=None), buses=[I2C])
        assert b.store.signals == [UART, I2C]
        feed = b.mgr.wake_feed()
        assert feed["recording"]["current"] is False and feed["wakes"] == [] and feed["open_start_t"] is None
        time.sleep(0.3)
        assert b.mgr.note_event("i2c", b.svc.ring.end - 100, b.svc.ring.end - 50, module="analyzer:1", label="0x44")
        time.sleep(0.6)
        b.mgr.stop_session()
        # the analyzer decodes the last piece after the stop: still stored
        assert b.mgr.note_event("i2c", b.mgr._ended.stop_idx - 100, None, module="analyzer:1", label="late")
        b.mgr._flush_late()
        assert [e["data"]["label"] for e in b.store.events("i2c")] == ["0x44", "late"]
        without_current(b, tmp_path)


def test_nothing_to_record_is_refused(tmp_path):
    with bench(tmp_path) as b:
        b.svc.apply_streams({"uart": {"use": "off"}}, save=False)
        with pytest.raises(SessionError, match="nothing to record"):
            b.mgr.start_session("t", SessionConfig())
        b.mgr.start_session("t", SessionConfig(), buses=[I2C])  # a bus alone is something
        b.mgr.stop_session()
        assert b.store.signals == [I2C]


def test_it_stops_by_itself(tmp_path):
    with bench(tmp_path) as b:
        b.mgr.start_session("t", SessionConfig(max_duration_s=1.0))
        until(lambda: b.mgr.active is None, 4.0)
        assert 0.9 < without_current(b, tmp_path) < 2.2


def test_the_ppk2_is_set_up_but_not_connected(tmp_path):
    """It has to be asked for; the PPK2 that's plugged in later isn't recorded, and isn't touched."""
    with bench(tmp_path, "sim://", plugged=False) as b:
        until(lambda: b.svc.meter.error)
        with pytest.raises(Exception, match="PPK2 not connected"):
            b.mgr.start_session("t", SessionConfig(voltage_mv=3300))
        assert b.mgr.active is None
        b.mgr.start_session("t", SessionConfig(voltage_mv=3300, kind="soak"), without_current=True)
        time.sleep(1.0)
        b.ppk2.sim.present = True
        until(lambda: b.svc.meter.flowing, 5.0)
        time.sleep(1.5)  # measuring, in the middle of the recording
        assert b.svc.timeline.metered and b.mgr.status()["session"]["charge_c"] is None
        assert b.svc.power.voltage_from != "set" and not b.svc.power.on  # its power wasn't touched
        b.svc.ppk2.sim.present = False
        until(lambda: not b.svc.timeline.metered)
        time.sleep(0.6)
        b.mgr.stop_session()
        assert b.store.signals == [UART]
        without_current(b, tmp_path)
        assert b.store.events_all() == [("clock", {"clock": "pc", "reason": "no_meter"}),
                                        ("clock", {"clock": "meter", "reason": "no_meter"}),
                                        ("clock", {"clock": "pc", "reason": "ppk2_reconnect"})]  # no gap in what it records


def test_a_meter_that_drops_out_leaves_a_gap(tmp_path):
    """With current it's what it was (test_timeline has the rest): its signals stay, and the part without is a gap."""
    with bench(tmp_path, "sim://") as b:
        until(lambda: b.svc.meter.flowing)
        b.mgr.start_session("t", SessionConfig(kind="detail"), buses=[I2C])
        assert b.store.signals == [CURRENT, UART, I2C] and b.mgr.wake_feed()["recording"]["current"] is True
        time.sleep(1.0)
        b.ppk2.sim.present = False
        until(lambda: not b.svc.timeline.metered)
        time.sleep(1.0)
        b.mgr.stop_session()
        n, charge, measured = b.store.progress
        assert charge > 0 and 0.5 < measured < n * P - 0.8 and len(b.store.events("gap")) == 1
        assert b.store.all("rollups") and files(tmp_path)


def test_suspend_is_a_gap_in_the_log(tmp_path, monkeypatch):
    with bench(tmp_path) as b:
        b.mgr.start_session("t", SessionConfig())
        time.sleep(0.8)
        sleep_for(monkeypatch, 20.0)
        time.sleep(0.8)
        b.mgr.stop_session()
        (gap,) = b.store.events("gap")
        assert gap["data"]["reason"] == "suspend" and abs((gap["end_idx"] - gap["start_idx"]) * P - 20) < 0.3
        assert without_current(b, tmp_path) > 21


def row(seconds_ago, signals, **kw):
    return {"id": 7, "name": "t", "kind": None, "started_at": datetime.fromtimestamp(hostclock.wall() - seconds_ago, timezone.utc),
            "n_samples": 300_000, "charge_c": None, "measured_s": 0.0, "clock_points": [], "signals": signals,
            "config": SessionConfig(kind=None, main_log="uart").to_dict(), **kw}


@pytest.mark.parametrize("port", ["", "sim://"])
def test_a_restart_goes_on_without_current(tmp_path, port):
    """Also on a bench that has a PPK2, connected or not: what it records was fixed at its start."""
    store = SignalStore(row(5.0, [UART]))
    with bench(tmp_path, port, store=store) as b:
        until(lambda: b.mgr.active is not None, 3.0)  # doesn't wait for a PPK2
        if port:
            until(lambda: b.svc.meter.flowing)
        time.sleep(1.2)
        st = b.mgr.status()["session"]
        assert st["kind"] is None and st["charge_c"] is None and st["signals"] == [UART] and st["duration_s"] > 5
        b.mgr.stop_session()
        (gap,) = store.events("gap")
        assert gap["data"]["reason"] == "capture_restart" and gap["start_idx"] == 300_000
        without_current(b, tmp_path)
        assert not b.store.events("dut_kept") and not b.store.events("dut_restore")
        if port:
            assert b.svc.power.voltage_from != "set"


def test_a_row_from_before_signals_has_current(tmp_path):
    """The database not migrated yet: the recording resumes as it always did."""
    r = row(5.0, None, kind="soak", charge_c=0.5, config=SessionConfig(kind="soak").to_dict())
    del r["signals"]
    store = SignalStore(r)
    with bench(tmp_path, "sim://", store=store) as b:
        until(lambda: b.mgr.active is not None, 12.0)
        st = b.mgr.status()["session"]
        assert st["signals"] == [CURRENT] and st["charge_c"] >= 0.5 and st["kind"] == "soak"
        b.mgr.stop_session()


# saving the live buffer -------------------------------------------------------------------------------------------
def test_save_what_was_live_without_a_meter(tmp_path):
    svc = CaptureService(Config(ppk2_port="", uart_port="sim://", usb_port="", ring_seconds=10))
    store = SignalStore()
    mgr = SessionManager(svc, store, tmp_path, 0)
    svc.ring.skip(500_000)
    for idx, text in [(50_000, "before"), (150_000, "inside"), (450_000, "after")]:
        svc.sources["uart"].log.add(0, 0, idx, text)
    out = mgr.save_range("kept", 100_000, 400_000)
    assert out["duration_s"] == pytest.approx(3.0)
    assert store.kind is None and store.signals == [UART] and store.config["saved_from_buffer"]
    assert [ln[5] for ln in store.all("lines")] == ["inside"] and store.progress == (300_000, None, 0.0)
    assert not store.all("rollups") and not files(tmp_path)
    with pytest.raises(SessionError, match="no log line"):
        mgr.save_range("empty", 200_000, 400_000)


def test_save_from_a_bench_whose_ppk2_measured_nothing(tmp_path):
    svc = CaptureService(Config(ppk2_port="sim://", uart_port="sim://", usb_port="", ring_seconds=10))
    store = SignalStore()
    mgr = SessionManager(svc, store, tmp_path, 0)
    svc.ring.append(np.full(300_000, 2e-3, np.float32), np.zeros(300_000, np.uint8))
    svc.ring.skip(300_000)
    svc.sources["uart"].log.add(0, 0, 450_000, "during the dropout")
    with pytest.raises(SessionError, match="nothing was measured"):
        mgr.save_range("t", 400_000, 600_000)
    mgr.save_range("t", 400_000, 600_000, without_current=True)
    assert store.signals == [UART] and store.kind is None and store.progress == (200_000, None, 0.0)
    mgr.save_range("t", 100_000, 600_000, without_current=True)  # there is current in it: stored as ever
    assert store.signals == [CURRENT, UART] and store.kind == "detail" and store.progress[2] == pytest.approx(2.0)


# the routes, and uploads ---------------------------------------------------------------------------------------------
@pytest.fixture
def client(tmp_path):
    cfg = Config(ppk2_port="", uart_port="sim://", usb_port="sim://", ring_seconds=10, data_dir=str(tmp_path),
                 database_url="postgresql://nowhere/x")
    import capture.api as api
    real, api.Store = api.Store, lambda url: SignalStore()
    try:
        with TestClient(create_app(cfg)) as c:
            yield c
    finally:
        api.Store = real


def test_the_form_without_current_is_a_name_and_when_to_stop(client):
    c = client
    r = c.post("/sessions", json={"name": "t", "notes": "n", "max_duration_s": 60, "buses": [{"id": "analyzer:i2c", "label": "I2C"}]})
    assert r.status_code == 200, r.text
    s = r.json()["session"]
    assert s["signals"] == [UART, I2C] and s["kind"] is None and s["config"]["max_duration_s"] == 60
    assert c.get("/status").json()["session"]["session"]["signals"] == [UART, I2C]
    assert c.get("/modules/recording").json()["recording"]["current"] is False
    assert c.post("/sessions", json={"name": "t"}).status_code == 409  # one at a time
    assert c.post("/sessions/stop", json={"dut_off": True}).status_code == 200  # nothing to switch off: no error
    time.sleep(2.2)
    end = c.get("/status").json()["buffer"]["end_idx"]
    assert c.post("/sessions/save-buffer", json={"name": "s", "start_idx": 0, "end_idx": end}).status_code == 200


def test_an_upload_waits_for_a_wake_while_recording_without_current(client):
    """Nothing here can power-cycle the board: the upload waits for its next wake, and the recording marks the flash."""
    import base64
    c = client
    svc = c.app.state.svc
    svc.usb.sim_factory.present = False  # asleep
    c.post("/sessions", json={"name": "t"})
    j = c.post("/flash", json={"chip": "esp32c6", "on_recording": "keep", "when_asleep": "wait",
                               "images": [{"offset": 0x10000, "data_b64": base64.b64encode(b"app!" * 100).decode()}]}).json()
    until(lambda: c.get(f"/flash/{j['id']}").json()["status"] == "waiting_wake")
    time.sleep(0.5)
    svc.usb.sim_factory.present = True  # it woke
    until(lambda: c.get(f"/flash/{j['id']}").json()["status"] == "done")
    j = c.get(f"/flash/{j['id']}").json()
    assert j["session_id"] == 7 and not j["power_cycled"] and any("press reset" in ln for ln in j["log"])
    assert c.get("/status").json()["session"]["active"]  # the recording went on
    c.post("/sessions/stop", json={})
    (flash,) = c.app.state.sessions.store.events("flash")
    assert flash["data"]["result"] == "ok" and flash["start_idx"] > 0
