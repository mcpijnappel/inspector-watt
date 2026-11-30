"""End-to-end test of the API against the simulated PPK2 + UART."""

import time

import pytest
from fastapi.testclient import TestClient

from capture import hostclock
from capture.api import create_app
from capture.config import Config


@pytest.fixture
def client():
    cfg = Config(ppk2_port="sim://", uart_port="sim://", ring_seconds=10, max_voltage_mv=4200, auto_stream=False)
    with TestClient(create_app(cfg)) as c:
        deadline = time.time() + 5
        while not c.get("/status").json()["ppk2"]["connected"]:
            assert time.time() < deadline
            time.sleep(0.05)
        yield c


def test_dut_power_requires_voltage_first(client):
    r = client.post("/ppk2/dut", json={"on": True})
    assert r.status_code == 409


def test_voltage_limit(client):
    assert client.post("/ppk2/source", json={"voltage_mv": 4300}).status_code == 409
    assert client.post("/ppk2/source", json={"voltage_mv": 3700}).json()["voltage_mv"] == 3700


def test_stream_and_live(client):
    client.post("/ppk2/source", json={"voltage_mv": 3700})
    client.post("/ppk2/dut", json={"on": True})
    client.post("/ppk2/stream", json={"on": True})
    time.sleep(0.6)
    st = client.get("/status").json()
    assert st["ppk2"]["streaming"] and st["ppk2"]["dut_power"]
    assert st["ppk2"]["stream"]["samples"] > 30_000
    assert st["ppk2"]["stream"]["lost"] == 0

    end = st["buffer"]["end_idx"]
    start = st["timeline"]["since_idx"]  # where the PPK2's samples began (the PC's clock ran before that)
    assert st["timeline"]["clock"] == "meter" and start > 0
    w = client.get("/buffer/window", params={"start": start, "end": end, "points": 100}).json()
    assert w["bin_samples"] > 1 and len(w["max"]) <= 100
    # sim wakes at t=0 for 0.5 s at ~4 mA, radio burst 20 mA at 0.2-0.25 s
    assert max(v for v in w["max"] if v is not None) > 15e-3

    raw = client.get("/buffer/window", params={"start": start, "end": start + 50}).json()
    assert raw["bin_samples"] == 1 and len(raw["current"]) == 50 and None not in raw["current"]

    with client.websocket_connect("/live?bin_us=1000") as ws:
        types = set()
        for _ in range(10):
            msg = ws.receive_json()
            types.add(msg["type"])
            if msg["type"] == "ppk":
                assert msg["bin_samples"] == 100
        assert {"ppk", "status"} <= types

    assert client.get("/sources/uart/lines").status_code == 200
    assert client.get("/sources/nope/lines").status_code == 404
    assert client.get("/uart/lines").status_code == 404  # gone: no old routes
    client.post("/ppk2/stream", json={"on": False})
    assert client.get("/status").json()["ppk2"]["streaming"] is False


def test_stream_resumes_after_replug(client):
    mgr = client.app.state.svc.ppk2
    client.post("/ppk2/stream", json={"on": True})
    time.sleep(0.3)
    mgr._close()  # what an unplug looks like to the reader thread
    time.sleep(0.5)
    deadline = time.time() + 5
    while not mgr.streaming:
        assert time.time() < deadline
        time.sleep(0.05)
    time.sleep(0.3)
    st = client.get("/status").json()["ppk2"]
    assert st["stream"]["reconnects"] == 1 and st["stream"]["lost"] > 0
    assert st["stream"]["stalls"] == 0
    assert st["dut_power"] is None
    # timeline stays continuous: the buffer's end is now
    buf = client.get("/status").json()["buffer"]
    assert abs(buf["end_wall"] - time.time()) < 0.3


def test_stalled_stream_reconnects(client):
    mgr = client.app.state.svc.ppk2
    resumed = []
    mgr.on_resume = lambda start, gap, reason: resumed.append(reason)
    client.post("/ppk2/stream", json={"on": True})
    time.sleep(0.3)
    mgr._ser.stalled = True  # firmware hangs: no data, no error
    deadline = time.time() + 8
    while not resumed:
        assert time.time() < deadline
        time.sleep(0.1)
    st = client.get("/status").json()["ppk2"]
    assert resumed == ["ppk2_stall"] and st["stream"]["stalls"] == 1 and st["streaming"]


def wait_samples(client, more: int, timeout: float = 5.0) -> dict:
    first = client.get("/status").json()["ppk2"]["stream"]["samples"]
    deadline = time.time() + timeout
    while True:
        st = client.get("/status").json()["ppk2"]
        if st["stream"]["samples"] >= first + more:
            return st
        assert time.time() < deadline, "stream stopped advancing"
        time.sleep(0.05)


def test_stream_keeps_going_past_2_pow_32_sim_samples(client):
    mgr = client.app.state.svc.ppk2
    client.post("/ppk2/stream", json={"on": True})
    wait_samples(client, 10_000)
    sim = mgr._ser
    shift = 2**32 - 20_032  # ~0.2 s before the sim's count reaches 2^32; a multiple of 64 keeps the 6-bit counter
    sim._produced += shift  # first: the reader thread then sees nothing due until _t_ref moves too
    sim._t_ref -= shift / 100_000
    st = wait_samples(client, 60_000)
    assert sim._produced > 2**32
    assert st["streaming"] and st["stream"]["errors"] == 0 and st["stream"]["reconnects"] == 0
    assert st["stream"]["lost"] == 0


def test_reader_error_reopens_link(client):
    mgr = client.app.state.svc.ppk2
    resumed = []
    mgr.on_resume = lambda start, gap, reason: resumed.append(reason)
    client.post("/ppk2/stream", json={"on": True})
    wait_samples(client, 10_000)

    def boom(data):
        raise ValueError("decoder bug")

    mgr.decoder.feed = boom  # a reconnect makes a new decoder, so this fails once
    deadline = time.time() + 8
    while not resumed:
        assert time.time() < deadline
        time.sleep(0.1)
    st = wait_samples(client, 10_000)
    assert resumed == ["ppk2_error"] and st["stream"]["errors"] == 1 and st["streaming"]
    assert st["error"] is None and st["stream"]["rate_sps"] > 0


def test_session_requires_database(client):
    # The sim test app has no DATABASE_URL: session endpoints say so instead of failing.
    assert client.post("/sessions", json={"name": "x", "kind": "detail"}).status_code == 503


def test_power_up_skips_commands_when_already_set(client, tmp_path):
    from capture.recorder import SessionConfig, SessionRecorder
    from capture.sessions import SessionManager
    svc = client.app.state.svc
    client.post("/ppk2/source", json={"voltage_mv": 3700})
    client.post("/ppk2/dut", json={"on": True})
    sent = []
    link = svc.ppk2._link
    orig = link.send
    link.send = lambda payload: (sent.append(payload), orig(payload))
    mgr = SessionManager(svc, None, tmp_path, 0)
    rec = SessionRecorder(1, None, 0, 0, SessionConfig(voltage_mv=3700), svc.ring, svc.sources, None, tmp_path, 0)
    mgr._power_up(rec, "power_on")
    assert sent == [] and rec._notes[0]["kind"] == "dut_kept"
    rec2 = SessionRecorder(1, None, 0, 0, SessionConfig(voltage_mv=3300), svc.ring, svc.sources, None, tmp_path, 0)
    mgr._power_up(rec2, "power_on")
    assert len(sent) == 3 and rec2._notes[0]["kind"] == "power_on"  # voltage, source mode, board on


def test_auto_stream_starts_measuring_on_connect():
    cfg = Config(ppk2_port="sim://", uart_port="sim://", ring_seconds=10, auto_stream=True)
    with TestClient(create_app(cfg)) as c:
        deadline = time.time() + 5
        while not c.get("/status").json()["ppk2"]["streaming"]:
            assert time.time() < deadline
            time.sleep(0.05)
        st = c.get("/status").json()["ppk2"]["stream"]
        assert st["reconnects"] == 0


def test_idle_power_off(monkeypatch):
    from capture.service import IdlePowerOff

    monkeypatch.setattr(IdlePowerOff, "CHECK_S", 0.05)
    cfg = Config(ppk2_port="sim://", uart_port="sim://", ring_seconds=10, max_voltage_mv=4200, auto_stream=False,
                 idle_power_off_s=1)
    with TestClient(create_app(cfg)) as c:
        deadline = time.time() + 5
        while not c.get("/status").json()["ppk2"]["connected"]:
            assert time.time() < deadline
            time.sleep(0.05)
        c.post("/ppk2/source", json={"voltage_mv": 3700})
        assert c.post("/ppk2/dut", json={"on": True}).json()["dut_changed"]["by"] == "user"

        # A viewer polling keeps it on.
        for _ in range(15):
            st = c.get("/status", params={"viewer": True}).json()
            time.sleep(0.1)
        assert st["ppk2"]["dut_power"] is True
        assert 0 < st["idle_power_off"]["in_s"] <= 1

        # Nobody watching: off within a second or so.
        time.sleep(1.4)
        st = c.get("/status").json()
        assert st["ppk2"]["dut_power"] is False
        assert st["ppk2"]["dut_changed"]["by"] == "idle"
        assert st["idle_power_off"]["in_s"] is None


def test_device_limit(client):
    st = client.put("/ppk2/device", json={"id": 7, "name": "3V3 board", "max_mv": 3600}).json()
    assert st["max_voltage_mv"] == 3600 and st["hard_max_mv"] == 4200 and st["device"]["name"] == "3V3 board"
    r = client.post("/ppk2/source", json={"voltage_mv": 3700})
    assert r.status_code == 409 and "3V3 board" in r.json()["detail"]
    assert client.post("/ppk2/source", json={"voltage_mv": 3300}).status_code == 200
    # never above the tracker's limit, whatever the device says
    assert client.put("/ppk2/device", json={"id": 8, "name": "big", "max_mv": 5000}).json()["max_voltage_mv"] == 4200
    # no device: the tracker's limit only
    assert client.put("/ppk2/device", json={}).json()["device"] is None


def test_streams_set_uses_and_speeds(client):
    """The api says what every serial source is for (PUT /streams); the board's UART speed comes with it."""
    st = client.get("/status").json()
    assert st["main_log"] == "uart" and st["sources"]["uart"]["baud"] == 115200  # until the api says
    assert st["sources"]["uart"]["use"] == "main" and st["sources"]["uart"]["label"] == "UART"
    assert "uart" not in st and "usb" not in st  # only as sources
    out = client.put("/streams", json={"uart": {"use": "extra", "baud": 921600}, "usb": {"use": "main"}}).json()
    assert {s["id"]: s["use"] for s in out} == {"uart": "extra", "usb": "main"}
    st = client.get("/status").json()
    assert st["main_log"] == "usb" and st["sources"]["uart"]["baud"] == 921600
    assert st["sources"]["usb"]["menu"] is None and "present" in st["sources"]["usb"]  # the console's own state
    # one main log at most; uses and speeds are checked
    assert client.put("/streams", json={"uart": {"use": "main"}, "usb": {"use": "main"}}).status_code == 409
    assert client.put("/streams", json={"uart": {"use": "loud"}}).status_code == 422
    assert client.put("/streams", json={"uart": {"use": "main", "baud": 7}}).status_code == 422
    # not named: off
    client.put("/streams", json={"uart": {"use": "main"}})
    assert client.get("/status").json()["sources"]["usb"]["use"] == "off"
    assert client.put("/sources/uart/config", json={"baud": 230400}).json()["baud"] == 230400
    assert client.put("/sources/usb/config", json={"baud": 230400}).status_code == 409  # USB has no speed
    assert client.put("/ppk2/device", json={"id": 1, "name": "XIAO", "max_mv": 4200, "uart_baud": 7}).status_code == 200
    assert "uart_baud" not in client.get("/settings").json()["fixed"]


def test_no_uart_adapter():
    """UART_PORT empty: no such source, nothing is the main log until the api picks one."""
    cfg = Config(ppk2_port="sim://", uart_port="", usb_port="sim://", ring_seconds=10, auto_stream=False)
    with TestClient(create_app(cfg)) as c:
        st = c.get("/status").json()
        assert list(st["sources"]) == ["usb"] and st["main_log"] is None
        assert c.get("/sources/uart/lines").status_code == 404
        # the api may still name it (the board's default): kept for a bench that has one, nothing breaks
        assert c.put("/streams", json={"uart": {"use": "main"}, "usb": {"use": "extra"}}).status_code == 200
        assert c.get("/status").json()["main_log"] is None


def test_usb_kept_open_while_its_lines_are_used():
    cfg = Config(ppk2_port="sim://", uart_port="sim://", usb_port="sim://", ring_seconds=10, auto_stream=False)
    with TestClient(create_app(cfg)) as c:
        usb = c.app.state.svc.usb
        time.sleep(0.3)
        assert not usb.connected  # the console only: closed until someone opens it
        c.put("/streams", json={"uart": {"use": "main"}, "usb": {"use": "extra"}})
        deadline = time.time() + 5
        while not usb.connected:
            assert time.time() < deadline
            time.sleep(0.05)
        while not c.get("/sources/usb/lines").json():
            assert time.time() < deadline
            time.sleep(0.05)
        line = c.get("/sources/usb/lines").json()[0]
        assert line["source"] == "usb" and {"seq", "wall", "sample_idx", "text"} <= set(line)
        c.put("/streams", json={"uart": {"use": "main"}, "usb": {"use": "off"}})
        while usb.connected:
            assert time.time() < deadline
            time.sleep(0.05)


def test_lower_limit_switches_dut_off(client):
    client.post("/ppk2/source", json={"voltage_mv": 4000})
    client.post("/ppk2/dut", json={"on": True})
    st = client.put("/ppk2/device", json={"id": 1, "name": "LiFePO4 board", "max_mv": 3650}).json()
    assert st["dut_power"] is False and st["dut_changed"]["by"] == "limit"
    # at or under the limit nothing happens
    client.post("/ppk2/source", json={"voltage_mv": 3300})
    client.post("/ppk2/dut", json={"on": True})
    assert client.put("/ppk2/device", json={"id": 1, "name": "LiFePO4 board", "max_mv": 3600}).json()["dut_power"] is True


def test_settings_change_while_running(monkeypatch):
    from capture.service import IdlePowerOff

    monkeypatch.setattr(IdlePowerOff, "CHECK_S", 0.05)
    cfg = Config(ppk2_port="sim://", uart_port="sim://", ring_seconds=10, max_voltage_mv=4200, auto_stream=False,
                 idle_power_off_s=0)  # off at start: the check still runs, so turning it on later works
    with TestClient(create_app(cfg)) as c:
        deadline = time.time() + 5
        while not c.get("/status").json()["ppk2"]["connected"]:
            assert time.time() < deadline
            time.sleep(0.05)
        s = c.get("/settings").json()
        assert s["idle_power_off_s"] == 0 and s["spike_filter"] is True
        assert s["max_voltage_mv"] == 4200 and s["fixed"]["ring_seconds"] == 10 and s["auto_stream"] is False
        assert s["min_free_gb"] == 10 and s["raw_mantissa_bits"] == 12 and "max_voltage_mv" not in s["fixed"]
        assert c.put("/settings", json={"idle_power_off_s": 100000}).status_code == 422
        c.post("/ppk2/source", json={"voltage_mv": 3700})
        c.post("/ppk2/dut", json={"on": True})
        time.sleep(0.5)
        assert c.get("/status").json()["ppk2"]["dut_power"] is True  # never switched off with 0

        s = c.put("/settings", json={"idle_power_off_s": 1, "spike_filter": False}).json()
        assert s["idle_power_off_s"] == 1 and s["spike_filter"] is False
        assert c.get("/status").json()["ppk2"]["spike_filter"] is False
        time.sleep(1.6)
        st = c.get("/status").json()
        assert st["ppk2"]["dut_power"] is False and st["ppk2"]["dut_changed"]["by"] == "idle"
        assert c.put("/settings", json={}).json()["idle_power_off_s"] == 1  # nothing given: nothing changes


def test_voltage_limit_is_a_setting(client):
    client.post("/ppk2/source", json={"voltage_mv": 4000})
    client.post("/ppk2/dut", json={"on": True})
    s = client.put("/settings", json={"max_voltage_mv": 3600}).json()
    assert s["max_voltage_mv"] == 3600
    st = client.get("/status").json()["ppk2"]
    assert st["hard_max_mv"] == 3600 and st["max_voltage_mv"] == 3600
    assert st["dut_power"] is False and st["dut_changed"]["by"] == "limit"  # 4.0 V was above the new limit
    r = client.post("/ppk2/source", json={"voltage_mv": 3700})
    assert r.status_code == 409 and "the tracker's limit" in r.json()["detail"]
    assert client.put("/settings", json={"max_voltage_mv": 5100}).status_code == 422
    # a device's own limit still counts, under the tracker's
    assert client.put("/ppk2/device", json={"id": 1, "name": "b", "max_mv": 3300}).json()["max_voltage_mv"] == 3300
    s = client.put("/settings", json={"auto_stream": True, "min_free_gb": 20, "raw_mantissa_bits": 16}).json()
    assert s["auto_stream"] is True


def test_module_events_on_the_timeline(client):
    t = time.time()
    r = client.post("/modules/events", json={"module": "analyzer:1", "items": [{"kind": "i2c", "t": t}]}).json()
    assert r == {"live": 1, "recorded": 0, "skipped": 0}  # not measuring: the PC's clock runs the timeline
    (ev,) = client.get("/modules/events/live").json()
    buf = client.get("/status").json()["buffer"]
    assert abs(buf["end_wall"] - (buf["end_idx"] - ev["start_idx"]) * 1e-5 - t) < 1e-3
    client.post("/ppk2/stream", json={"on": True})
    wait_samples(client, 1000)
    t = time.time()
    items = [{"kind": "i2c", "t": t - 0.01, "end_t": t - 0.009, "data": {"addr": "0x44", "read": 6}},
             {"kind": "i2c", "t": t - 0.21, "data": {"addr": "0x44", "read": 2}}]
    r = client.post("/modules/events", json={"module": "analyzer:1", "items": items}).json()
    assert r == {"live": 2, "recorded": 0, "skipped": 0}  # no database here: Live only
    live = client.get("/modules/events/live", params={"module": "analyzer", "after_seq": ev["seq"]}).json()
    end = client.get("/status").json()["buffer"]["end_idx"]
    assert len(live) == 2 and live[0]["data"]["addr"] == "0x44" and live[0]["module"] == "analyzer:1"
    # Times become stream indexes on the stream's own clock: spacing exact (10 µs per sample), 1 ms = 100 samples
    # (each time is converted on its own, microseconds apart: a sample either way)
    assert abs(live[0]["end_idx"] - live[0]["start_idx"] - 100) <= 2
    assert abs(live[0]["start_idx"] - live[1]["start_idx"] - 20_000) <= 2  # 0.2 s apart
    # and placed near "now": the samples so far arrive in chunks, and the simulated PPK2 can fall behind the clock
    # on a busy machine (a real one doesn't), so a generous window
    assert -50_000 < live[0]["start_idx"] - end < 300_000
    assert client.get("/modules/events/live", params={"after_seq": live[-1]["seq"]}).json() == []
    # for a recording only (the Live list has them from live decoding): not in the Live list
    r = client.post("/modules/events", json={"module": "analyzer:1", "items": items, "live": False}).json()
    assert r == {"live": 0, "recorded": 0, "skipped": 0}
    assert client.get("/modules/events/live", params={"after_seq": live[-1]["seq"]}).json() == []
    assert client.post("/modules/events", json={"module": "Bad Name", "items": []}).status_code == 422



def test_module_lines_on_the_same_clock_as_the_uart(client):
    """A module's lines (POST /modules/lines, unix times) get stream indexes the way the UART's lines do: one
    Timeline.stamp, on the one timeline."""
    svc = client.app.state.svc
    r = client.post("/modules/lines", json={"source": "analyzer:uart0", "label": "Analyzer UART",
                                            "lines": [{"t": time.time(), "text": "early\r\n"}]}).json()
    assert r == {"added": 1}  # not measuring: the PC's clock runs the timeline
    client.post("/ppk2/stream", json={"on": True})
    wait_samples(client, 1000)
    t = time.time()
    now = hostclock.now()
    assert client.post("/modules/lines", json={"source": "analyzer:uart0", "lines": [
        {"t": t - 0.2, "text": "a"}, {"t": t, "text": "b"}]}).json() == {"added": 2}
    lines = client.get("/sources/analyzer:uart0/lines").json()
    assert [ln["text"] for ln in lines] == ["early", "a", "b"] and lines[0]["sample_idx"] > 0
    assert all(ln["source"] == "analyzer:uart0" for ln in lines)
    assert abs(lines[2]["sample_idx"] - lines[1]["sample_idx"] - 20_000) <= 2  # 0.2 s apart, 10 µs per sample
    # the same moment as a UART line would get it (its reader stamps host monotonic time)
    assert abs(lines[2]["sample_idx"] - svc.timeline.stamp(now)) <= 100
    st = client.get("/status").json()["sources"]["analyzer:uart0"]
    assert st["label"] == "Analyzer UART" and st["use"] == "off" and st["lines"] == 3
    # its use comes from the api like any source's
    client.put("/streams", json={"uart": {"use": "main"}, "analyzer:uart0": {"use": "extra"}})
    assert client.get("/status").json()["sources"]["analyzer:uart0"]["use"] == "extra"
    assert client.post("/modules/lines", json={"source": "uart", "lines": []}).status_code == 422  # not a module's
    assert client.post("/sources/analyzer:uart0/send", json={"text": "x"}).status_code == 409  # can't send


def test_live_sends_lines_per_source(client):
    client.put("/streams", json={"uart": {"use": "main"}, "analyzer:uart0": {"use": "extra", "label": "Pin"}})
    with client.websocket_connect("/live?bin_us=1000") as ws:
        client.post("/modules/lines", json={"source": "analyzer:uart0", "lines": [{"t": time.time(), "text": "hi"}]})
        got, status = None, None
        for _ in range(100):
            m = ws.receive_json()
            if m["type"] == "lines" and m["source"] == "analyzer:uart0":
                got = m
            if m["type"] == "status":
                status = m
            if got and status:
                break
        assert got["lines"][0]["text"] == "hi" and got["lines"][0]["source"] == "analyzer:uart0"
        assert status["main_log"] == "uart" and status["sources"]["analyzer:uart0"]["label"] == "Pin"
        assert "uart" not in status and "usb" not in status


def test_a_module_source_made_by_streams_takes_the_modules_label(client):
    """PUT /streams can name a module's source before its first lines: it gets the label the module gives then."""
    client.put("/streams", json={"analyzer:uart0": {"use": "main"}})
    assert client.get("/status").json()["sources"]["analyzer:uart0"]["label"] == "analyzer:uart0"
    client.post("/modules/lines", json={"source": "analyzer:uart0", "label": "UART on the analyzer",
                                        "lines": [{"t": time.time(), "text": "boot"}]})
    st = client.get("/status").json()
    assert st["sources"]["analyzer:uart0"]["label"] == "UART on the analyzer" and st["main_log"] == "analyzer:uart0"
