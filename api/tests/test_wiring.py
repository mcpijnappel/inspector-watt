"""How the bench is wired, and whether that looks right: shown as "ch 1" (stored as D1), and kept with every recording and
every saved piece of the live buffer (config.bench.wiring), with what changed while it ran."""

import asyncio

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import main, modules
from test_instruments import PROVIDES, SETTINGS
from test_scratch import URL, api, db_url, new_session, sql  # noqa: F401 (fixtures)

needs_db = pytest.mark.skipif(not URL, reason="needs TEST_DATABASE_URL (a TimescaleDB server)")

I2C = {"state": "swapped", "sda": "D1", "scl": "D0", "fits": 22, "messages": 22, "seen": 3, "need": 20, "idle_s": 0.1}
WIRED = {"i2c_sda": "D1", "i2c_scl": "D0", "uart0_rx": "D2"}
CHANNELS = [{"channel": "D1", "signal": "i2c_sda", "label": "I2C_SDA"}, {"channel": "D0", "signal": "i2c_scl", "label": "I2C_SCL"},
            {"channel": "D2", "signal": "uart0_rx", "label": "UART0_RX"}]


class Analyzer:
    """The module's container, as the api reaches it."""

    def __init__(self):
        self.up = True
        self.settings = [{**s, "choices": ["off", *(f"D{i}" for i in range(8))], "default": "off"} for s in SETTINGS]
        self.settings.append({"key": "enabled", "type": "bool", "default": True})
        self.check = {"i2c": I2C}
        self.slow = False

    def handler(self, req: httpx.Request) -> httpx.Response:
        if not self.up:
            raise httpx.ConnectError("no such host")
        if req.url.path == "/check":
            if self.slow:
                raise httpx.ReadTimeout("slow")
            return httpx.Response(200 if self.check is not None else 404, json=self.check)
        if req.url.path == "/module":
            return httpx.Response(200, json={"name": "analyzer", "title": "Logic analyzer", "settings": self.settings,
                                             "health": {"ok": True}, "provides": PROVIDES})
        return httpx.Response(200, json={})


@pytest.fixture
def bench(monkeypatch):
    """modules.setup() on a made-up module."""
    mod, saved, wired = Analyzer(), {"module.analyzer": dict(WIRED)}, []
    real = httpx.AsyncClient

    async def get_setting(key):
        return saved.get(key)

    async def save_setting(key, value):
        saved[key] = value

    async def on_wired(channels):
        wired.append(channels)
    monkeypatch.setattr(modules, "DESCRIBE_TTL_S", 0)
    monkeypatch.setattr(modules, "MISSING_TTL_S", 0)
    with monkeypatch.context() as m:
        m.setattr(modules.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(mod.handler), **kw))
        app = FastAPI()
        a = modules.setup(app, None, get_setting, save_setting)
    a.on_wired = on_wired
    return mod, a, TestClient(app), wired


def test_channels_are_shown_as_the_analyzer_has_them():
    about = {"settings": SETTINGS, "values": WIRED}
    assert modules.shown(about, modules.wiring_of(about, "i2c")) == "ch 1, ch 0"
    assert modules.shown({"settings": [], "values": {}}, ["D1"]) == "D1"  # a module that has no other words for it
    assert modules.channels_of(about) == CHANNELS


def test_the_benchs_wiring(bench):
    mod, a, c, _ = bench
    now = lambda: asyncio.run(a.wiring())  # noqa: E731
    assert now() == {"channels": CHANNELS, "check": {"i2c": I2C}}
    assert c.get("/api/modules/analyzer/check").json() == {"i2c": I2C}  # passed on, for the app
    for slow, check in ((True, None), (False, None)):  # it doesn't answer in time; it's older than the check
        mod.slow, mod.check = slow, check
        assert now() == {"channels": CHANNELS, "check": {}}
    c.put("/api/modules/analyzer/settings", json={"enabled": False})
    assert now() is None
    c.put("/api/modules/analyzer/settings", json={"enabled": True, **dict.fromkeys(WIRED, "off")})
    assert now() is None
    mod.up = False
    assert now() is None


def test_a_change_of_the_wiring_is_told(bench):
    _mod, _a, c, wired = bench
    c.put("/api/modules/analyzer/settings", json={"enabled": True})
    c.put("/api/modules/analyzer/settings", json=WIRED)  # the same
    assert wired == []
    assert c.put("/api/modules/analyzer/settings", json={"i2c_sda": "D0", "i2c_scl": "D1"}).json()["i2c_sda"] == "D0"  # Swap
    assert wired == [[{**CHANNELS[0], "channel": "D0"}, {**CHANNELS[1], "channel": "D1"}, CHANNELS[2]]]


@needs_db
def test_recordings_keep_it(api, monkeypatch):  # noqa: F811
    c, cap, url = api
    wiring = {"channels": CHANNELS, "check": {"i2c": I2C}}

    async def now():
        return wiring
    monkeypatch.setattr(main.module_api, "wiring", now)
    board = c.post("/api/scratch/board", json={"type_id": None, "voltage_mv": 3300, "max_mv": 3600}).json()
    c.put("/api/bench", json={"controller_id": board["id"]})
    of = lambda sid: sql(url, "SELECT config FROM sessions WHERE id = %s", (sid,))[0]["config"]["bench"]  # noqa: E731
    for path in ("/api/sessions", "/api/device/sessions/save-buffer"):
        cap.session_id = new_session(url)
        assert c.post(path, json={"name": "t", "start_idx": 0, "end_idx": 10}).status_code == 200
        clips = [{"channel": x["channel"], "signal": x["signal"], "at": None} for x in CHANNELS]  # Scratch: no pin map
        assert of(cap.session_id)["wiring"] == {**wiring, "clips": clips} and of(cap.session_id)["project"] == "Scratch"
    saved = cap.session_id
    # changed while one runs: it keeps both
    cap.session_id = sid = new_session(url, status="running")
    c.post("/api/sessions", json={"name": "t"})
    running = {"session": {"active": True, "session": {"id": sid}}, "power": {}}

    async def status(path, **kw):
        return running
    monkeypatch.setattr(main, "capture_get", status)
    changed = lambda channels: c.portal.call(main.wiring_changed, channels)  # noqa: E731
    changed(CHANNELS[2:])
    changed(CHANNELS)
    w = of(sid)["wiring"]
    assert w["channels"] == CHANNELS and w["check"] == {"i2c": I2C}
    assert [x["channels"] for x in w["changes"]] == [CHANNELS[2:], CHANNELS] and w["changes"][0]["t"] <= w["changes"][1]["t"]
    # nothing runs, or it's a recording from before this: nothing is added
    running["session"]["active"] = False
    changed(CHANNELS)
    assert "changes" not in of(saved)["wiring"] and len(of(sid)["wiring"]["changes"]) == 2
    sql(url, "UPDATE sessions SET config = '{}' WHERE id = %s", (saved,))
    running["session"] = {"active": True, "session": {"id": saved}}
    changed(CHANNELS)
    assert sql(url, "SELECT config FROM sessions WHERE id = %s", (saved,))[0]["config"] == {}
    running["session"]["session"] = None
    changed(CHANNELS)  # no session to add it to: the setting is changed all the same

    async def broken():
        raise RuntimeError("module gone")
    monkeypatch.setattr(main.module_api, "wiring", broken)  # never keeps a recording from starting
    cap.session_id = new_session(url)
    assert c.post("/api/sessions", json={"name": "t"}).status_code == 200
    assert "wiring" not in of(cap.session_id)
