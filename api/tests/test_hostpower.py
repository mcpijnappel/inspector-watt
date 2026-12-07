"""Restart / shut down from the app (hostpower.py): the request flow against a temp folder and a made-up capture. A
made-up helper takes the request (or doesn't), so nothing here is ever switched off."""

import os
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import hostpower
from api.computer import booted_at

NOW = 1_765_100_000.0


class Capture:
    """capture's /status, /sessions/stop and /power, as httpx sees them; `calls` in order."""

    def __init__(self):
        self.calls: list[tuple[str, dict | None]] = []
        self.down = False
        self.status = {"session": {"active": False}, "flash": None,
                       "power": {"can_switch": True, "on": True}}
        self.stop_code = 200

    async def get(self, path):
        if self.down:
            raise httpx.ConnectError("down")
        assert path == "/status"
        return httpx.Response(200, json=self.status)

    async def post(self, path, json=None):
        if self.down:
            raise httpx.ConnectError("down")
        self.calls.append((path, json))
        if path == "/sessions/stop":
            if self.stop_code != 200:
                return httpx.Response(self.stop_code, json={"detail": "database unreachable"})
            self.status["session"] = {"active": False}
            if json.get("dut_off"):
                self.status["power"]["on"] = False
            return httpx.Response(200, json={"stopped": 7})
        if path == "/power":
            self.status["power"]["on"] = json["on"]
            return httpx.Response(200, json=self.status["power"])
        raise AssertionError(path)

    def recording(self):
        self.status["session"] = {"active": True, "session": {"id": 7, "name": "overnight soak", "duration_s": 8040.0}}


class Bench:
    def __init__(self, tmp: Path, kind="pi", helper=True, takes=True):
        self.dir = tmp / "host-requests"
        self.dir.mkdir()
        if helper:
            (self.dir / "ready").write_text("power-helper 1")
        self.capture = Capture()
        self.taken: list[str] = []  # what the made-up helper took
        self.takes = takes
        self.kind = kind

        async def sleep(_s):
            # the made-up helper: like the real one, it moves the request away before it reads it
            req = self.dir / "request"
            if self.takes and req.exists():
                os.replace(req, self.dir / ".taken")
                self.taken.append((self.dir / ".taken").read_text())
                (self.dir / ".taken").unlink()

        deps = hostpower.Deps(self.capture, lambda: self.kind, clock=lambda: NOW, sleep=sleep)
        self.app = FastAPI()
        self.hp = hostpower.setup(self.app, deps, self.dir)
        self.hp.wait_s = 0.5
        self.client = TestClient(self.app)

    def ask(self, action="poweroff", headers=None, **body):
        return self.client.post("/api/computer/power", json={"action": action, **body}, headers=headers or {})

    def left(self):
        return sorted(p.name for p in self.dir.iterdir())


@pytest.fixture
def b(tmp_path):
    return Bench(tmp_path)


def test_shut_down_switches_the_board_off_then_asks_the_computer(b):
    r = b.ask()
    assert r.status_code == 200, r.text
    assert r.json() == {"action": "poweroff", "name": "the Pi", "stopped": None, "board_off": True}
    assert b.capture.calls == [("/power", {"on": False, "by": "user"})]
    assert b.taken == [f"poweroff {int(NOW)}\n"]
    assert b.left() == ["ready"]  # no request (or temporary file) left behind


def test_restart(b):
    assert b.ask("reboot").status_code == 200
    assert b.taken == [f"reboot {int(NOW)}\n"]


def test_only_these_two_words(b):
    for action in ("halt", "rm -rf /", "", "poweroff\nreboot"):
        assert b.ask(action).status_code == 422
    assert b.taken == [] and b.capture.calls == []


def test_a_running_recording_refuses_unless_it_may_be_stopped(b):
    b.capture.recording()
    r = b.ask()
    assert r.status_code == 409
    assert "Recording #7 is running" in r.json()["detail"]
    assert b.taken == [] and b.capture.calls == []

    r = b.ask(stop_recording=True)
    assert r.status_code == 200, r.text
    assert r.json()["stopped"] == 7
    # stopped first (saved as it is, the board's power off), then the power off for sure, then the request
    assert [c[0] for c in b.capture.calls] == ["/sessions/stop", "/power"]
    assert b.capture.calls[0][1] == {"dut_off": True}
    assert b.taken == [f"poweroff {int(NOW)}\n"]


def test_a_recording_that_wont_stop_stops_everything(b):
    b.capture.recording()
    b.capture.stop_code = 500
    r = b.ask(stop_recording=True)
    assert r.status_code == 502
    assert "nothing was done" in r.json()["detail"]
    assert [c[0] for c in b.capture.calls] == ["/sessions/stop"]
    assert b.taken == [] and b.left() == ["ready"]


def test_refused_while_firmware_is_flashing(b):
    for status in ("flashing", "waiting_wake", "waiting_bench", "queued"):
        b.capture.status["flash"] = {"id": 3, "status": status}
        r = b.ask(stop_recording=True)
        assert r.status_code == 409
        assert "Firmware is being flashed" in r.json()["detail"]
    assert b.taken == [] and b.capture.calls == []
    b.capture.status["flash"] = {"id": 3, "status": "done"}
    assert b.ask().status_code == 200


def test_board_power_left_alone_when_off_or_not_switchable(b):
    b.capture.status["power"] = {"can_switch": True, "on": False}
    assert b.ask().json()["board_off"] is None
    b.capture.status["power"] = {"can_switch": False, "on": None}  # powered by something else
    assert b.ask().json()["board_off"] is None
    assert b.capture.calls == []
    assert len(b.taken) == 2


def test_capture_down_still_shuts_down(b):
    """Nothing can be recording or flashing when capture doesn't answer, and a restart is just what may help then."""
    b.capture.down = True
    r = b.ask("reboot")
    assert r.status_code == 200
    assert r.json()["board_off"] is None
    assert b.taken == [f"reboot {int(NOW)}\n"]


def test_not_set_up_shows_the_command(tmp_path):
    b = Bench(tmp_path, kind="x86", helper=False)
    s = b.client.get("/api/computer/power").json()
    assert s["ready"] is False and s["why"] == "missing"
    assert s["setup"] == "sudo sh setup.sh power" and s["name"] == "this computer"
    r = b.ask()
    assert r.status_code == 409
    assert r.json()["detail"] == "Set up once on this computer: sudo sh setup.sh power"
    assert b.capture.calls == [] and b.left() == []


def test_some_other_ready_file_is_not_the_helper(tmp_path):
    b = Bench(tmp_path, helper=False)
    (b.dir / "ready").write_text("hello")
    assert b.client.get("/api/computer/power").json()["why"] == "missing"


@pytest.mark.skipif(os.geteuid() == 0, reason="root may write anywhere")
def test_set_up_but_not_writable(b):
    b.dir.chmod(0o555)
    try:
        s = b.client.get("/api/computer/power").json()
        assert (s["ready"], s["why"]) == (False, "no_write")
        r = b.ask()
        assert r.status_code == 409 and "may not write" in r.json()["detail"]
        assert b.capture.calls == []
    finally:
        b.dir.chmod(0o755)


def test_a_request_nobody_takes_is_taken_back(tmp_path):
    b = Bench(tmp_path, takes=False)
    r = b.ask()
    assert r.status_code == 503
    assert "didn't take the request" in r.json()["detail"]
    assert b.left() == ["ready"]  # it doesn't lie there for the next boot


def test_state_names_the_recording_and_the_flash(b):
    b.capture.recording()
    s = b.client.get("/api/computer/power").json()
    assert s["ready"] is True and s["name"] == "the Pi" and s["kind"] == "pi"
    assert s["recording"] == {"id": 7, "name": "overnight soak", "duration_s": 8040.0}
    assert s["flashing"] is None
    b.capture.status["flash"] = {"id": 1, "status": "flashing"}
    assert b.client.get("/api/computer/power").json()["flashing"] == "flashing"


def test_agents_may_not(b):
    r = b.ask(headers={"x-pst-client": "mcp"})
    assert r.status_code == 403
    assert b.taken == [] and b.capture.calls == []


def test_main_has_it():
    from api import main

    paths = {(r.path, m) for r in main.app.routes for m in getattr(r, "methods", ())}
    assert ("/api/computer/power", "POST") in paths and ("/api/computer/power", "GET") in paths


def test_boot_time(tmp_path):
    (tmp_path / "stat").write_text("cpu  1 2 3\nbtime 1765000000\nprocesses 5\n")
    assert booted_at(tmp_path) == 1765000000.0
    assert booted_at(tmp_path / "nope") is None


def test_waits_for_the_helper(tmp_path):
    """The helper takes a moment: the api waits for it, and doesn't answer before."""
    b = Bench(tmp_path, takes=False)
    n = {"sleeps": 0}
    orig = b.hp.d.sleep

    async def slow(s):
        n["sleeps"] += 1
        if n["sleeps"] == 3:
            b.takes = True
        await orig(s)

    b.hp.d.sleep = slow
    assert b.ask().status_code == 200
    assert n["sleeps"] == 3 and len(b.taken) == 1

