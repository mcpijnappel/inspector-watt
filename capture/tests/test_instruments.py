"""The jobs on the bench (current meter, power) and the instruments that fill them: a bench with a PPK2, and benches C
(no PPK2, logs only) and D (no PPK2, with the analyzer)."""

import time

import pytest
from fastapi.testclient import TestClient

from capture.api import create_app
from capture.config import Config
from capture.instruments import PROVIDE_KINDS, DeviceError
from capture.power import Power
from capture.recorder import SessionConfig
from capture.service import CaptureService
from capture.sessions import SessionError, SessionManager


def wait_for(cond, timeout=8.0):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "waited too long"
        time.sleep(0.02)


@pytest.fixture
def no_ppk2(tmp_path):
    """Benches C and D as capture sees them (the analyzer is a module): PPK2_PORT= (empty), and no UART adapter."""
    cfg = Config(ppk2_port="", uart_port="", usb_port="sim://", ring_seconds=10, data_dir=str(tmp_path))
    with TestClient(create_app(cfg)) as c:
        yield c


def by_id(c) -> dict:
    return {i["id"]: i for i in c.get("/instruments").json()}


def test_an_empty_port_in_the_environment_means_none(monkeypatch):
    """compose passes PPK2_PORT= and USB_PORT= on as empty (UART_PORT did already)."""
    import importlib

    from capture import config
    for k in ("PPK2_PORT", "UART_PORT", "USB_PORT"):
        monkeypatch.setenv(k, "")
    try:
        cfg = importlib.reload(config).Config()
        assert (cfg.ppk2_port, cfg.uart_port, cfg.usb_port) == ("", "", "")
        svc = CaptureService(cfg)
        assert svc.ppk2 is None and svc.sources == {}
        assert [i["on_bench"] for i in svc.instruments()] == [False, False, False]
    finally:
        monkeypatch.undo()
        importlib.reload(config)


def test_a_bench_with_a_ppk2_announces_what_it_provides():
    cfg = Config(ppk2_port="sim://", uart_port="sim://", usb_port="sim://", ring_seconds=10, auto_stream=False)
    with TestClient(create_app(cfg)) as c:
        wait_for(lambda: c.get("/status").json()["meter"]["connected"])
        wait_for(lambda: by_id(c)["uart"]["state"] == "ok")
        got = by_id(c)
        assert list(got) == ["ppk2", "uart", "usb"] and all(i["on_bench"] for i in got.values())
        assert all(p["kind"] in PROVIDE_KINDS for i in got.values() for p in i["provides"])
        kinds = {i: [p["kind"] for p in x["provides"]] for i, x in got.items()}
        assert kinds == {"ppk2": ["current", "power", "pins"], "uart": ["serial"], "usb": ["serial"]}
        power = got["ppk2"]["provides"][1]
        assert power["can_switch"] and power["can_set"]
        # what a source's use is named by is what the instrument says it provides
        assert set(c.get("/status").json()["sources"]) == {"uart", "usb"}
        assert (got["ppk2"]["state"], got["ppk2"]["detail"]) == ("idle", "not measuring")
        assert (got["uart"]["state"], got["uart"]["detail"]) == ("ok", "115200")
        assert (got["usb"]["state"], got["usb"]["detail"]) == ("idle", "closed")
        c.post("/meter/stream", json={"on": True})
        wait_for(lambda: by_id(c)["ppk2"]["detail"] == "100 kS/s")
        assert by_id(c)["ppk2"]["state"] == "ok"
        st = c.get("/status").json()
        assert st["instruments"] == c.get("/instruments").json() and "ppk2" not in st
        p = st["power"]
        assert (p["by"], p["can_switch"], p["can_set"], p["voltage_from"]) == ("ppk2", True, True, "reported")
        assert st["meter"]["id"] == "ppk2" and st["timeline"]["clock"] == "meter"

        c.post("/sim/ppk2", json={"on": False})  # set up, and not there: the only thing that is failing
        wait_for(lambda: by_id(c)["ppk2"]["state"] == "failing")
        got = by_id(c)
        assert got["ppk2"]["detail"] == "offline" and "unplugged" in got["ppk2"]["error"] and got["ppk2"]["on_bench"]
        assert got["uart"]["state"] == "ok" and got["usb"]["state"] == "idle"
        p = c.get("/status").json()["power"]
        assert p["can_switch"] and not p["connected"] and p["on"] is None  # its job, but it doesn't answer


def test_power_sets_the_voltage_before_it_switches():
    cfg = Config(ppk2_port="sim://", uart_port="", usb_port="", ring_seconds=10, auto_stream=False)
    with TestClient(create_app(cfg)) as c:
        svc = c.app.state.svc
        wait_for(lambda: svc.ppk2.connected)
        sent = []
        link = svc.ppk2._link
        orig = link.send
        link.send = lambda payload: (sent.append(payload[0]), orig(payload))
        r = c.post("/power", json={"voltage_mv": 3700, "on": True, "by": "agent"}).json()
        assert len(sent) == 3 and r["on"] and r["voltage_mv"] == 3700 and r["voltage_from"] == "set"
        assert r["mode"] == "source" and r["changed"]["by"] == "agent"
        # an upload that switches the bench turns it off first
        assert c.post("/power", json={"on": False, "by": "flash"}).json()["changed"]["by"] == "flash"
        assert c.post("/power", json={}).status_code == 422
        assert c.post("/power", json={"on": False, "voltage_mv": 3700}).status_code == 422
        assert c.post("/power", json={"voltage_mv": 4300, "on": True}).status_code == 409  # above the limit:
        assert c.get("/status").json()["power"]["on"] is False  # and then nothing is switched on
        for old in ("/ppk2/source", "/ppk2/dut", "/ppk2/stream", "/ppk2/spike-filter"):
            assert c.post(old, json={"on": True}).status_code == 404  # gone, no aliases
        assert c.put("/ppk2/device", json={}).status_code == 404 and c.get("/ppk2/metadata").status_code == 404
        assert c.get("/meter/metadata").json()["parsed"]


def test_bench_without_a_ppk2_starts_and_isnt_broken(no_ppk2):
    c = no_ppk2
    st = c.get("/status").json()
    assert st["meter"] is None
    p = st["power"]
    assert (p["by"], p["can_switch"], p["can_set"], p["on"], p["voltage_mv"], p["voltage_from"]) == \
        ("other", False, False, None, None, None)
    assert st["timeline"]["clock"] == "pc" and st["idle_power_off"]["in_s"] is None
    got = by_id(c)
    assert not got["ppk2"]["on_bench"] and not got["uart"]["on_bench"] and got["usb"]["on_bench"]
    assert got["ppk2"]["state"] == got["uart"]["state"] == "none" and got["ppk2"]["error"] is None
    assert not [i for i in got.values() if i["state"] == "failing"]
    assert c.app.state.svc.ring._cur is None  # no live buffer in memory
    assert c.post("/sim/ppk2", json={"on": True}).status_code == 404  # nothing to plug in
    time.sleep(0.3)
    assert c.get("/status").json()["buffer"]["end_idx"] > st["buffer"]["end_idx"]  # the timeline runs


def test_no_ppk2_refuses_in_plain_words(no_ppk2):
    c = no_ppk2
    for body in ({"on": True}, {"on": False}, {"voltage_mv": 3700}, {"voltage_mv": 3700, "on": True}):
        r = c.post("/power", json=body)
        assert r.status_code == 409 and "nothing on this bench" in r.json()["detail"] and "PPK2" not in r.json()["detail"]
    for on in (True, False):
        r = c.post("/meter/stream", json={"on": on})
        assert r.status_code == 409 and "no current meter on this bench" in r.json()["detail"]
    assert c.get("/meter/metadata").status_code == 409
    # the settings that need one are kept for when there is one
    s = c.put("/settings", json={"spike_filter": False, "auto_stream": False, "max_voltage_mv": 3600}).json()
    assert (s["spike_filter"], s["auto_stream"], s["max_voltage_mv"]) == (False, False, 3600)
    assert s["fixed"]["ppk2_port"] == ""
    # the board on the bench keeps its limit
    assert c.put("/bench", json={"id": 7, "name": "3V3 board", "max_mv": 3500}).json()["max_mv"] == 3500


def test_no_ppk2_still_gets_its_logs(no_ppk2):
    c = no_ppk2
    c.put("/streams", json={"usb": {"use": "main"}})  # bench C: the board's USB
    wait_for(lambda: c.get("/sources/usb/lines").json())
    st = c.get("/status").json()
    assert st["main_log"] == "usb" and by_id(c)["usb"]["detail"] == "open" and by_id(c)["usb"]["state"] == "ok"
    ln = c.get("/sources/usb/lines").json()[0]
    assert abs((st["buffer"]["end_idx"] - ln["sample_idx"]) * 1e-5 - (time.time() - ln["wall"])) < 1.0  # it has a place
    # bench D: lines and bus messages a module decodes
    c.put("/streams", json={"analyzer:uart0": {"use": "main"}})
    c.post("/modules/lines", json={"source": "analyzer:uart0", "lines": [{"t": time.time(), "text": "boot"}]})
    r = c.post("/modules/events", json={"module": "analyzer:1", "items": [{"kind": "i2c", "t": time.time()}]}).json()
    assert r["live"] == 1 and r["skipped"] == 0
    st = c.get("/status").json()
    assert st["main_log"] == "analyzer:uart0" and c.get("/sources/analyzer:uart0/lines").json()[0]["text"] == "boot"


def test_live_without_a_meter(no_ppk2):
    """The WebSocket says what the bench has; the bins are empty, the index moves."""
    with no_ppk2.websocket_connect("/live?bin_us=1000") as ws:
        seen = {}
        while not {"status", "current"} <= set(seen):
            m = ws.receive_json()
            seen[m["type"]] = m
    assert seen["status"]["meter"] is None and seen["status"]["power"]["by"] == "other"
    assert {i["id"] for i in seen["status"]["instruments"]} == {"ppk2", "uart", "usb"}
    assert set(seen["current"]["mean"]) == {None}


class FakeStore:
    def ping(self):
        return True

    def running_session(self):
        return self.row

    row = None


def test_recording_without_a_meter_is_refused_for_now(tmp_path):
    svc = CaptureService(Config(ppk2_port="", uart_port="", usb_port="", ring_seconds=10, data_dir=str(tmp_path)))
    mgr = SessionManager(svc, FakeStore(), tmp_path, 0)
    with pytest.raises(SessionError, match="no current meter on this bench"):
        mgr.start_session("t", SessionConfig(voltage_mv=3700))
    with pytest.raises(SessionError, match="no current meter on this bench"):
        mgr.save_range("t", 0, 100_000)
    assert mgr.active is None and mgr._try_recover()


def test_an_interrupted_recording_resumes_at_once_when_the_meter_is_gone_for_good(tmp_path):
    """PPK2_PORT= was set while a recording ran: it resumes (and can be stopped) without waiting for a PPK2."""
    from datetime import datetime, timezone
    svc = CaptureService(Config(ppk2_port="", uart_port="", usb_port="", ring_seconds=10, data_dir=str(tmp_path)))
    store = FakeStore()
    store.row = {"id": 7, "name": "t", "kind": "soak", "charge_c": 0.5, "measured_s": 1.0, "n_samples": 100_000,
                 "started_at": datetime.fromtimestamp(time.time() - 5, timezone.utc), "clock_points": [],
                 "config": SessionConfig(kind="soak", voltage_mv=3300).to_dict()}
    mgr = SessionManager(svc, store, tmp_path, 0)
    assert mgr._try_recover() and mgr.status()["session"]["id"] == 7


def test_power_job_without_an_instrument():
    p = Power(4200)
    p.set_board({"id": 1, "name": "b", "max_mv": 3600})
    assert p.max_mv == 3600 and not p.source_on
    p.set_hard_max(3300)  # nothing to switch off: no error either
    assert p.max_mv == 3300
    for call in (lambda: p.set_voltage(3000), lambda: p.adjust_voltage(3000), lambda: p.adopt(3000, True),
                 lambda: p.switch(True), lambda: p.switch(False)):
        with pytest.raises(DeviceError, match="nothing on this bench"):
            call()


def flash_body(**extra):
    import base64
    return {"chip": "esp32c6", "images": [{"offset": 0x10000, "data_b64": base64.b64encode(b"app!" * 100).decode()}], **extra}


def job_done(c, jid):
    wait_for(lambda: c.get(f"/flash/{jid}").json()["status"] in ("done", "failed"))
    return c.get(f"/flash/{jid}").json()


def test_uploads_without_anything_that_switches_the_power(no_ppk2):
    """The esp32's default power (ppk2) on a bench without one: flashes when the board is there; else it waits for a wake
    and says in plain words that nothing can power-cycle it."""
    c = no_ppk2
    svc = c.app.state.svc
    assert job_done(c, c.post("/flash", json=flash_body()).json()["id"])["status"] == "done"
    svc.usb.sim_factory.present = False  # asleep
    svc.flash_wake_wait_s = 0.5
    j = c.post("/flash", json=flash_body(when_asleep="cycle")).json()
    wait_for(lambda: c.get(f"/flash/{j['id']}").json()["status"] == "waiting_wake")
    assert c.post(f"/flash/{j['id']}/now").status_code == 409
    j = job_done(c, j["id"])
    assert j["status"] == "failed" and "press reset" in j["error"] and not j["power_cycled"]
    assert "PPK2" not in j["error"] and not any("power-cycling" in ln for ln in j["log"])


def test_uploads_without_a_board_usb():
    with TestClient(create_app(Config(ppk2_port="", uart_port="sim://", usb_port="", ring_seconds=10))) as c:
        r = c.post("/flash", json=flash_body())
        assert r.status_code == 409 and "no board USB" in r.json()["detail"]
