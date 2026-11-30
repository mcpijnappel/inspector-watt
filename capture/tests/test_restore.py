"""After a dropout of the PPK2, or a restart of capture, the board gets back what it had before: the voltage and on/off
state the app set. A board that was off stays off; what can't be given back is said."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from capture.api import create_app
from capture.config import Config
from capture.instruments import DeviceError
from capture.recorder import SessionConfig
from capture.sessions import SessionManager
from test_timeline import RATE, Bench, Store, running_row, until

BOARD = {"id": 7, "name": "3V3 board", "max_mv": 3600}
OTHER = {"id": 8, "name": "other board", "max_mv": 3600}
NOT_KNOWN = "it isn't known whether the board was on"
NO_VOLTAGE = SessionConfig(kind="detail")


@pytest.fixture
def bench(tmp_path):
    with Bench(tmp_path) as b:
        until(lambda: b.svc.meter.flowing)
        b.svc.set_board(BOARD)
        yield b


def unplug(b):
    b.ppk2.sim.present = False
    until(lambda: not b.ppk2.connected)


def replug(b, done):
    """Back, and long enough for what follows (the look whether it's still powered takes 0.5 s)."""
    b.ppk2.sim.present = True
    until(lambda: b.ppk2.connected)
    until(done)
    time.sleep(0.2)


def noted(b, *kinds):
    """The recording's events about the power; stops it."""
    b.mgr.stop_session()
    return [(e["kind"], e["data"]) for e in b.store.all("events") if e["kind"] in kinds]


ABOUT = ("dut_restore", "dut_not_restored")


def on_at(b, mv):
    b.svc.power.set_voltage(mv)
    b.svc.power.switch(True)


def seen(b):
    """The handler is done: it knows the power, or said it doesn't."""
    return b.svc.power.on is not None or b.svc.power.not_restored is not None


def output(b):
    """What the simulated PPK2 really does."""
    return b.ppk2._ser._dut_on


def sent(b, cmds):
    """Keep what's sent to the PPK2 from its next connection on."""
    opened = b.ppk2._open

    def spy():
        ser = opened()
        write = ser.write
        ser.write = lambda data: (cmds.append(bytes(data)), write(data))[1]
        return ser
    b.ppk2._open = spy


def test_a_recording_without_a_voltage_restores_what_the_board_had(bench):
    b = bench
    on_at(b, 3500)  # in the bench chip, not by the recording
    b.mgr.start_session("t", NO_VOLTAGE)
    unplug(b)
    assert b.svc.power.status()["after_dropout"] == {"on": True, "voltage_mv": 3500, "reason": None}
    replug(b, lambda: seen(b))
    p = b.svc.power.status()
    assert p["on"] and p["voltage_mv"] == 3500 and p["voltage_from"] == "set" and output(b)
    assert p["not_restored"] is None and p["after_dropout"] is None
    assert noted(b, *ABOUT) == [("dut_restore", {"voltage_mv": 3500, "dut_power": True})]


def test_the_voltage_set_last_not_the_recordings(bench):
    b = bench
    b.mgr.start_session("t", SessionConfig(kind="detail", voltage_mv=3300))
    b.svc.power.set_voltage(3400)  # changed while it records
    unplug(b)
    replug(b, lambda: seen(b))
    assert b.svc.power.on and b.svc.power.voltage_mv == 3400


@pytest.mark.parametrize("cfg", [NO_VOLTAGE, SessionConfig(kind="detail", voltage_mv=3300)], ids=["without", "with voltage"])
def test_a_board_that_was_off_stays_off(bench, cfg):
    b = bench
    on_at(b, 3300)
    b.mgr.start_session("t", cfg)
    b.svc.power.switch(False)
    cmds = []
    sent(b, cmds)
    unplug(b)
    replug(b, lambda: seen(b))
    assert b.svc.power.on is False and not output(b)
    assert b.svc.power.voltage_mv == 3300  # ready to switch on at the voltage it had
    assert bytes([0x0C, 1]) not in cmds
    assert noted(b, *ABOUT) == [("dut_restore", {"voltage_mv": 3300, "dut_power": False})]


def test_off_during_the_dropout_sticks(bench):
    b = bench
    b.mgr.start_session("t", SessionConfig(kind="detail", voltage_mv=3300))
    assert b.svc.power.on
    cmds = []
    sent(b, cmds)
    unplug(b)
    with pytest.raises(DeviceError):
        b.svc.power.switch(False)
    assert b.mgr.keeps_off()
    assert b.svc.power.status()["after_dropout"]["on"] is False
    replug(b, lambda: seen(b))
    assert b.svc.power.on is False and not output(b) and bytes([0x0C, 1]) not in cmds


def test_off_while_it_looks_whether_the_board_is_still_on(bench):
    """Between the PPK2 coming back and the restore."""
    b = bench
    on_at(b, 3300)
    b.mgr.start_session("t", NO_VOLTAGE)
    unplug(b)
    look = b.mgr._dut_still_powered
    b.mgr._dut_still_powered = lambda rec, mv: (look(rec, mv), b.svc.power.switch(False))[0]
    replug(b, lambda: seen(b))
    assert b.svc.power.on is False and not output(b)


def test_a_dropout_without_a_recording_restores_nothing(bench):
    b = bench
    on_at(b, 3300)
    unplug(b)
    assert b.svc.power.status()["after_dropout"] is None and not b.mgr.keeps_off()
    b.ppk2.sim.present = True
    until(lambda: b.ppk2.connected and b.svc.power.kept is None)
    assert b.svc.power.on is None and b.svc.power.not_restored is None and not output(b)
    # and a recording after it doesn't take what the board had before for what it has
    b.mgr.start_session("t", NO_VOLTAGE)
    unplug(b)
    replug(b, lambda: seen(b))
    assert b.svc.power.on is None and not output(b)
    assert b.svc.power.status()["not_restored"] == {"after": "dropout", "reason": NOT_KNOWN}
    assert noted(b, *ABOUT) == [("dut_not_restored", {"reason": NOT_KNOWN})]
    assert b.svc.power.not_restored is None  # the recording is over


def test_what_is_said_is_gone_once_the_power_is_set(bench):
    b = bench
    b.mgr.start_session("t", NO_VOLTAGE)
    unplug(b)
    replug(b, lambda: seen(b))
    assert b.svc.power.not_restored
    on_at(b, 3300)
    assert b.svc.power.not_restored is None
    unplug(b)  # and now it's known
    replug(b, lambda: seen(b))
    assert b.svc.power.on


def test_restoring_off(bench):
    b = bench
    on_at(b, 3300)
    b.mgr.start_session("t", SessionConfig(kind="detail", voltage_mv=3300, auto_restore=False))
    unplug(b)
    replug(b, lambda: seen(b))
    assert b.svc.power.on is None and not output(b)
    assert noted(b, *ABOUT) == [
        ("dut_not_restored", {"reason": "restoring is off for this recording"})]


def test_another_board_or_a_lower_limit_meanwhile(bench):
    b = bench
    on_at(b, 3500)
    b.mgr.start_session("t", NO_VOLTAGE)
    unplug(b)
    b.svc.set_board(OTHER)
    replug(b, lambda: seen(b))
    assert b.svc.power.on is None and not output(b)
    assert b.svc.power.not_restored["reason"] == "another board was put on the bench"
    on_at(b, 3500)
    unplug(b)
    b.svc.set_board({**OTHER, "max_mv": 3300})
    replug(b, lambda: seen(b))
    assert b.svc.power.on is None and not output(b)
    assert "3.50 V" in b.svc.power.not_restored["reason"] and "limit of other board" in b.svc.power.not_restored["reason"]


def test_the_board_changed_while_powered_keeps_what_it_has(bench):
    b = bench
    on_at(b, 3300)
    b.svc.set_board(OTHER)
    b.mgr.start_session("t", NO_VOLTAGE)
    unplug(b)
    replug(b, lambda: seen(b))
    assert b.svc.power.on and b.svc.power.voltage_mv == 3300


def test_a_failed_restore_is_said_and_tried_again_at_the_next_replug(bench):
    b = bench
    on_at(b, 3300)
    b.mgr.start_session("t", NO_VOLTAGE)
    unplug(b)
    restore = b.svc.power.restore

    def fails(on, mv=None):
        b.svc.power.restore = restore
        raise DeviceError("PPK2 not connected (gone again)")
    b.svc.power.restore = fails
    replug(b, lambda: seen(b))
    assert b.svc.power.on is None and "gone again" in b.svc.power.not_restored["reason"]
    unplug(b)
    replug(b, lambda: b.svc.power.on)
    assert b.svc.power.voltage_mv == 3300 and b.svc.power.not_restored is None


def test_a_dropout_while_measuring_is_off(bench):
    b = bench
    on_at(b, 3300)
    b.mgr.start_session("t", NO_VOLTAGE)
    b.svc.meter.stop_stream()
    unplug(b)
    replug(b, lambda: seen(b))
    assert b.svc.power.on and output(b) and not b.svc.meter.streaming


def test_a_battery_recording_gets_its_own_voltage_and_keeps_off(bench):
    b = bench
    bat = {"mode": "time", "chemistry": "lipo", "cells": 1, "start_mv": 3500, "cutoff_mv": 3000, "sweep_min": 0.5}
    b.mgr.start_session("t", SessionConfig(kind="detail", battery=bat))
    time.sleep(1.5)
    unplug(b)
    time.sleep(1.0)
    replug(b, lambda: seen(b))
    assert b.svc.power.on and output(b) and 3000 < b.svc.power.voltage_mv < 3490
    b.svc.power.switch(False)
    unplug(b)
    replug(b, lambda: seen(b))
    assert b.svc.power.on is False and not output(b)


def stays_powered(b):
    """Only the link is lost: the PPK2 itself goes on as it was (its other USB port powers it)."""
    ser = b.ppk2._ser
    opened = b.ppk2._open

    def same():
        opened()  # refuses while it's unplugged
        return ser
    b.ppk2._open = same


def test_a_board_that_stayed_on_is_left_alone(bench):
    b = bench
    on_at(b, 3000)  # what the simulator reports
    b.mgr.start_session("t", NO_VOLTAGE)
    stays_powered(b)
    unplug(b)
    cmds = []
    sent(b, cmds)
    replug(b, lambda: seen(b))
    assert b.svc.power.on and b.svc.power.voltage_from == "set" and output(b)
    assert not [c for c in cmds if c[0] in (0x0C, 0x0D, 0x11)]  # nothing that would restart the board
    assert [k for k, _ in noted(b, "dut_kept", *ABOUT)] == ["dut_kept"]


def test_off_during_the_dropout_also_when_the_ppk2_kept_it_on(bench):
    b = bench
    on_at(b, 3000)
    b.mgr.start_session("t", NO_VOLTAGE)
    stays_powered(b)
    unplug(b)
    with pytest.raises(DeviceError):
        b.svc.power.switch(False)
    assert b.ppk2._ser is None
    replug(b, lambda: seen(b))
    assert b.svc.power.on is False and not output(b)


# restarts of capture ------------------------------------------------------------------------------------------
def row(**cfg):
    r = running_row(60.0, 50 * RATE)
    r["config"] = SessionConfig(kind="soak", **cfg).to_dict()
    return r


@pytest.mark.parametrize("plugged", [True, False])
def test_a_restart_restores_what_the_board_had(tmp_path, plugged):
    with Bench(tmp_path) as b:
        until(lambda: b.svc.meter.flowing)
        on_at(b, 3500)
    store = Store(row())  # it sets no voltage itself
    with Bench(tmp_path, store, plugged=plugged) as b:
        until(lambda: b.mgr.active)
        replug(b, lambda: seen(b))
        assert b.svc.power.on and b.svc.power.voltage_mv == 3500 and output(b)
        assert noted(b, *ABOUT) == [("dut_restore", {"voltage_mv": 3500, "dut_power": True})]


@pytest.mark.parametrize("plugged", [True, False])
def test_a_restart_keeps_a_board_off(tmp_path, plugged):
    with Bench(tmp_path) as b:
        until(lambda: b.svc.meter.flowing)
        on_at(b, 3300)
        b.svc.power.switch(False)
    with Bench(tmp_path, Store(row(voltage_mv=3300)), plugged=plugged) as b:
        until(lambda: b.mgr.active)
        replug(b, lambda: seen(b))
        assert b.svc.power.on is False and not output(b)


def test_a_restart_that_lost_what_the_board_had_says_so(tmp_path):
    (tmp_path / "power.json").write_text("{")
    with Bench(tmp_path, Store(row(voltage_mv=3300))) as b:
        until(lambda: b.mgr.active and seen(b))
        assert b.svc.power.on is None and not output(b)
        assert b.svc.power.not_restored == {"after": "restart", "reason": NOT_KNOWN}


def test_a_restart_without_a_recording_forgets(tmp_path):
    with Bench(tmp_path) as b:
        until(lambda: b.svc.meter.flowing)
        on_at(b, 3300)
    kept = json.loads((tmp_path / "power.json").read_text())
    assert kept == {"mv": 3300, "on": True, "board": None}
    with Bench(tmp_path) as b:
        until(lambda: b.svc.meter.flowing and b.svc.power.kept is None)
        assert b.svc.power.on is None and not output(b)
    assert not (tmp_path / "power.json").exists()


def test_a_state_that_cannot_be_kept_leaves_no_older_one(tmp_path):
    with Bench(tmp_path) as b:
        until(lambda: b.svc.meter.flowing)
        on_at(b, 3300)
        (tmp_path / "power.tmp").mkdir()  # the disk is full, as far as it can tell
        b.svc.power.switch(False)
        assert not (tmp_path / "power.json").exists()


# the HTTP side ------------------------------------------------------------------------------------------------
def test_off_over_http_while_the_ppk2_is_away(tmp_path):
    cfg = Config(ppk2_port="sim://", uart_port="", usb_port="", ring_seconds=20, auto_stream=True, data_dir=str(tmp_path),
                 database_url="postgresql://nowhere")
    app = create_app(cfg)
    mgr: SessionManager = app.state.sessions
    mgr.store = Store()
    svc = app.state.svc
    with TestClient(app) as c:
        until(lambda: svc.meter.flowing)
        assert c.post("/power", json={"voltage_mv": 3300, "on": True}).status_code == 200
        svc.ppk2.sim.present = False
        until(lambda: not svc.ppk2.connected)
        assert c.post("/power", json={"on": False}).status_code == 409  # nothing would keep it off: refused as before
        svc.ppk2.sim.present = True
        until(lambda: svc.ppk2.connected and svc.meter.flowing)
        assert c.post("/power", json={"voltage_mv": 3300, "on": True}).status_code == 200
        mgr.start_session("t", NO_VOLTAGE)
        svc.ppk2.sim.present = False
        until(lambda: not svc.ppk2.connected)
        assert c.get("/status").json()["power"]["after_dropout"]["on"] is True
        assert c.post("/power", json={"on": True}).status_code == 409
        r = c.post("/power", json={"on": False})
        assert r.status_code == 200 and r.json()["after_dropout"]["on"] is False
        svc.ppk2.sim.present = True
        until(lambda: svc.power.on is False)
        mgr.stop_session()
        assert [e["data"] for e in mgr.store.events("power_off")] == [{"by": "user"}]
