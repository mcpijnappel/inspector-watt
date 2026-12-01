"""Settings › Instruments in capture: an instrument put on the bench, taken off, or given another port while it runs."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from capture.api import create_app
from capture.config import Config
from capture.instruments import DeviceError
from capture.ports import Finder
from capture.service import CaptureService

FTDI, CH340 = "usb:0403:6001:SIMFTDI1:00", "usb:1a86:7523:@1-4.2:00"
PPK2, BOARD = "usb:1915:c00a:SIMPPK2:01", "usb:303a:1001:02%3A00%3A00%3A00%3A00%3A01:00"


def wait_for(cond, timeout=8.0):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "waited too long"
        time.sleep(0.02)


def cfg(tmp_path, **kw):
    return Config(**{"ppk2_port": "sim://", "uart_port": "sim://", "usb_port": "sim://", "ring_seconds": 10,
                     "data_dir": str(tmp_path), **kw})


@pytest.fixture
def c(tmp_path):
    with TestClient(create_app(cfg(tmp_path))) as c:
        wait_for(lambda: by_id(c)["ppk2"]["state"] == "ok")
        yield c


def by_id(c):
    return {i["id"]: i for i in c.get("/instruments").json()}


def put(c, id, on, port=None, ok=True):
    r = c.put(f"/setup/{id}", json={"on": on, "port": port})
    assert (r.status_code == 200) == ok, r.text
    return r.json()


def setup(c, id):
    return c.get("/setup").json()["instruments"][id]


def test_nothing_set_is_dot_env(c):
    s = c.get("/setup").json()
    assert s["sim"] and [p["node"] for p in s["serial"]] == ["ttyACM0", "ttyACM1", "ttyUSB0", "ttyUSB1", "ttyUSB2"]
    assert len(s["analyzers"]) == 1
    u = s["instruments"]["uart"]
    assert (u["on"], u["set"], u["port"], u["env"], u["env_there"], u["there"]) == (True, False, None, "sim://", True, True)
    assert u["now"]["id"] == FTDI


def test_the_real_benchs_env_stays(tmp_path):
    """UART_PORT= empty, the others by name: nothing is looked for on USB, nothing else is opened."""
    svc = CaptureService(cfg(tmp_path, ppk2_port="/host-dev/ppk2", uart_port="", usb_port="/host-dev/dut-usb",
                             dev_dir=str(tmp_path)))
    assert type(svc.finder) is Finder
    assert [svc.port_of(i) for i in ("ppk2", "uart", "usb")] == ["/host-dev/ppk2", "", "/host-dev/dut-usb"]
    assert svc.ppk2.path(svc.ppk2.port) == "/host-dev/ppk2" and svc.usb.path() == "/host-dev/dut-usb"
    assert set(svc.sources) == {"usb"} and svc.instruments()[1]["on_bench"] is False
    assert not (tmp_path / "instruments.json").exists()


def test_the_uart_adapter_off_and_on_again(c, tmp_path):
    wait_for(lambda: by_id(c)["uart"]["state"] == "ok")
    c.put("/streams", json={"uart": {"use": "main"}, "usb": {"use": "off"}})
    s = put(c, "uart", False)["instruments"]["uart"]
    assert (s["on"], s["set"], s["now"]) == (False, True, None)
    assert by_id(c)["uart"]["state"] == "none" and "uart" not in c.get("/status").json()["sources"]
    assert c.get("/status").json()["main_log"] is None
    seq = c.get("/status").json()
    assert seq["sources"].keys() == {"usb"}
    put(c, "uart", True, CH340)
    wait_for(lambda: by_id(c)["uart"]["state"] == "ok")
    st = c.get("/status").json()
    assert st["main_log"] == "uart"  # its use, as the api said it
    assert setup(c, "uart")["now"]["id"] == CH340
    assert json.loads((tmp_path / "instruments.json").read_text()) == {"uart": {"on": True, "port": CH340}}


def test_its_log_goes_on_after_another_port(c):
    """A page that's open keeps getting the lines: their numbers go on."""
    wait_for(lambda: c.get("/sources/uart/lines").json())
    last = c.get("/sources/uart/lines").json()[-1]["seq"]
    put(c, "uart", True, CH340)
    wait_for(lambda: c.get("/sources/uart/lines", params={"after_seq": last}).json())


def test_another_port_isnt_the_main_log_twice(c):
    put(c, "uart", False)
    c.put("/streams", json={"usb": {"use": "main"}})
    put(c, "uart", True, FTDI)
    st = c.get("/status").json()
    assert st["main_log"] == "usb" and st["sources"]["uart"]["use"] == "off"


def test_on_without_a_port_isnt_broken(c):
    put(c, "uart", True, "")
    i = by_id(c)["uart"]
    assert (i["on_bench"], i["state"], i["detail"], i["error"]) == (True, "idle", "no port picked", None)


def test_unplugged_is_failing_and_comes_back(c):
    put(c, "uart", True, FTDI)
    wait_for(lambda: by_id(c)["uart"]["state"] == "ok")
    c.post("/sim/ports", json={"node": "ttyUSB0", "plugged": False})
    assert setup(c, "uart")["there"] is False
    put(c, "uart", True, CH340)
    put(c, "uart", True, FTDI)
    wait_for(lambda: by_id(c)["uart"]["state"] == "failing")
    assert by_id(c)["uart"]["error"] == "not plugged in"
    c.post("/sim/ports", json={"node": "ttyUSB0"})
    wait_for(lambda: by_id(c)["uart"]["state"] == "ok")


def test_no_access_is_said(c):
    s = c.post("/sim/ports", json={"node": "ttyUSB0", "access": False}).json()
    assert s["instruments"]["uart"]["now"]["access"] == "refused"
    assert [p["access"] for p in s["serial"] if p["node"] == "ttyUSB0"] == ["refused"]
    c.post("/sim/ports", json={"node": "ttyUSB2", "access": False})
    put(c, "uart", True, "usb:1234:5678:SIM5678:00")
    wait_for(lambda: by_id(c)["uart"]["state"] == "failing")


def test_only_ports_that_were_found(c):
    for bad in ("/dev/ttyACM0", "/host-dev/../etc/passwd", "sim://", "usb:x", "auto"):
        assert c.put("/setup/uart", json={"on": True, "port": bad}).status_code == 409, bad
    put(c, "uart", True, PPK2, ok=False)
    put(c, "ppk2", True, FTDI, ok=False)
    put(c, "analyzer", True, ok=False)
    assert setup(c, "uart")["set"] is False  # nothing of it was kept


def test_one_port_for_one_instrument(c):
    put(c, "uart", True, FTDI)
    r = c.put("/setup/usb", json={"on": True, "port": FTDI})
    assert r.status_code == 409 and "UART adapter" in r.json()["detail"]
    assert setup(c, "usb")["set"] is False


def test_readable_text(c):
    put(c, "uart", True, FTDI)
    wait_for(lambda: c.get("/status").json()["sources"]["uart"]["recent_bytes"])
    assert c.get("/status").json()["sources"]["uart"]["readable"] == 1.0
    src = c.app.state.svc.uart
    from capture import hostclock
    src._recent.clear()
    src._recent.append((hostclock.now(), 100, 20))
    assert src.state()["readable"] == 0.2
    c.put("/sources/uart/config", json={"baud": 9600})  # another speed: counted from here
    assert src.state()["readable"] in (None, 1.0)


# the PPK2 --------------------------------------------------------------------------------------------------
def test_the_ppk2_isnt_taken_off_while_it_powers_the_board(c):
    r = c.put("/setup/ppk2", json={"on": False})
    assert r.status_code == 409 and "isn't known" in r.json()["detail"]
    c.post("/power", json={"voltage_mv": 3700, "on": True})
    r = c.put("/setup/ppk2", json={"on": False})
    assert r.status_code == 409 and "turn it off first" in r.json()["detail"]
    put(c, "ppk2", True, PPK2, ok=False)  # another port neither
    assert by_id(c)["ppk2"]["state"] == "ok" and setup(c, "ppk2")["set"] is False
    assert c.get("/status").json()["power"]["on"] is True
    c.post("/power", json={"on": False})
    put(c, "ppk2", False)
    assert by_id(c)["ppk2"]["state"] == "none"


def test_the_ppk2_off_and_on_again(c, tmp_path):
    c.post("/power", json={"voltage_mv": 3700, "on": True})
    c.post("/power", json={"on": False})
    c.put("/bench", json={"id": 3, "name": "C6", "max_mv": 3600})
    c.put("/settings", json={"spike_filter": False, "idle_power_off_s": 77})
    old = c.app.state.svc.ppk2
    put(c, "ppk2", False)
    wait_for(lambda: not old._thread.is_alive())
    st = c.get("/status").json()
    assert st["meter"] is None and st["power"]["by"] == "other" and not st["power"]["can_switch"]
    assert st["timeline"]["clock"] == "pc" and st["power"]["max_mv"] == 3600
    assert not (tmp_path / "power.json").exists()  # what the board had isn't given back by another PPK2
    with pytest.raises(DeviceError):
        old.power.switch(True)
    put(c, "ppk2", True, PPK2)
    wait_for(lambda: by_id(c)["ppk2"]["state"] == "ok")
    st = c.get("/status").json()
    assert st["power"]["on"] is None and st["power"]["max_mv"] == 3600 and st["power"]["can_set"]
    assert st["meter"]["streaming"] and st["meter"]["spike_filter"] is False
    assert st["timeline"]["clock"] == "meter"
    svc = c.app.state.svc
    assert svc.idle.power is svc.power and svc.idle.after_s == 77
    assert c.post("/power", json={"voltage_mv": 4000}).status_code == 409  # the board's limit holds
    end = c.get("/status").json()["buffer"]["end_idx"]
    time.sleep(0.3)
    assert c.get("/status").json()["buffer"]["end_idx"] > end


def test_an_unplugged_ppk2_can_be_taken_off(c):
    c.post("/power", json={"voltage_mv": 3700, "on": True})
    c.post("/sim/ppk2", json={"on": False})
    wait_for(lambda: by_id(c)["ppk2"]["state"] == "failing")
    assert setup(c, "ppk2")["there"] is False
    put(c, "ppk2", False)
    assert by_id(c)["ppk2"]["state"] == "none" and c.app.state.svc.power.kept is None


def test_the_same_setting_again_touches_nothing(c):
    c.post("/power", json={"voltage_mv": 3700, "on": True})
    before = c.app.state.svc.ppk2
    put(c, "ppk2", True)  # as .env has it: also while it powers the board
    assert c.app.state.svc.ppk2 is before and setup(c, "ppk2")["set"] is True
    assert c.get("/status").json()["power"]["on"] is True


def test_not_while_an_upload_runs(c, monkeypatch):
    f = c.app.state.flasher
    monkeypatch.setattr(type(f), "busy", property(lambda self: True))
    for id in ("ppk2", "uart", "usb"):
        r = c.put(f"/setup/{id}", json={"on": False})
        assert r.status_code == 409 and "upload" in r.json()["detail"]


def test_the_boards_usb(c):
    put(c, "usb", False)
    assert by_id(c)["usb"]["state"] == "none" and "usb" not in c.get("/status").json()["sources"]
    put(c, "usb", True, "auto")
    assert setup(c, "usb")["now"]["id"] == BOARD
    c.post("/sim/usb", json={"on": False})
    assert setup(c, "usb")["there"] is False and by_id(c)["usb"]["detail"] == "asleep"
    c.post("/sim/usb", json={"on": True})
    c.post("/usb/open", json={"on": True})
    wait_for(lambda: c.get("/usb").json()["connected"])
    put(c, "usb", True, BOARD)  # another setting closes the console
    wait_for(lambda: not c.get("/usb").json()["connected"])
    assert c.get("/usb").json()["wanted"] is False


# kept ------------------------------------------------------------------------------------------------------
def test_kept_across_a_restart(tmp_path):
    with TestClient(create_app(cfg(tmp_path))) as c:
        put(c, "uart", True, CH340)
        put(c, "usb", False)
    with TestClient(create_app(cfg(tmp_path))) as c:
        assert setup(c, "uart")["port"] == CH340 and setup(c, "usb")["on"] is False
        assert setup(c, "ppk2")["set"] is False
        assert set(c.get("/status").json()["sources"]) == {"uart"}


@pytest.mark.parametrize("text", ["", "{", "[]", '{"uart": 1}', '{"uart": {"on": true}}',
                                  '{"uart": {"on": true, "port": "/dev/ttyACM0"}}', '{"ppk2": {"on": true, "port": 5}}'])
def test_a_broken_file_is_dot_env(tmp_path, text):
    (tmp_path / "instruments.json").write_text(text)
    svc = CaptureService(cfg(tmp_path))
    assert svc.setup == {} and svc.port_of("uart") == "sim://"


def test_a_saved_setting_wins_over_dot_env(tmp_path):
    (tmp_path / "instruments.json").write_text('{"ppk2": {"on": false, "port": null}}')
    svc = CaptureService(cfg(tmp_path))
    assert svc.ppk2 is None and svc.power.can_switch is False
    svc = CaptureService(cfg(tmp_path, ppk2_port=""))
    assert svc.ppk2 is None and svc.finder.sim


# recordings ------------------------------------------------------------------------------------------------
class FakeStore:
    row = None

    def ping(self):
        return True

    def running_session(self):
        return self.row


def test_not_while_recording(tmp_path):
    from types import SimpleNamespace

    from capture.sessions import SessionError, SessionManager
    svc = CaptureService(cfg(tmp_path))
    mgr = SessionManager(svc, FakeStore(), tmp_path, 0)
    with pytest.raises(SessionError, match="just started"):  # a recording may still be resumed
        mgr.while_idle(lambda: svc.set_instrument("uart", False))
    assert mgr._try_recover()
    mgr._recovered = True
    mgr.while_idle(lambda: svc.set_instrument("uart", False))
    assert svc.port_of("uart") == ""
    mgr.active = SimpleNamespace(id=7)
    with pytest.raises(SessionError, match="recording"):
        mgr.while_idle(lambda: svc.set_instrument("uart", True, FTDI))
    assert svc.port_of("uart") == ""


def test_a_recording_follows_the_ppk2_that_was_put_on_the_bench(tmp_path):
    from capture.sessions import SessionManager
    svc = CaptureService(cfg(tmp_path, ppk2_port="", uart_port="sim://"))
    mgr = SessionManager(svc, FakeStore(), tmp_path, 0)
    svc.set_instrument("ppk2", True, "auto")
    assert svc.ppk2.meter is svc.meter and svc.meter.on_resume == mgr._on_meter_resume
    assert svc.power.outlook == mgr._outlook and svc.idle.power is svc.power
    svc.set_instrument("ppk2", False)
    assert svc.meter.present is False and svc.power.outlook == mgr._outlook
