"""GET /api/instruments (capture's and the modules' in one list), and what the main log is on a bench until the project
sets its own uses."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from api import main, modules, projects, streams
from api.modules import check_provides, instrument


def own(ppk2=True, uart=True, usb=True) -> list[dict]:
    """capture's GET /instruments."""
    def one(id, on, provides):
        return {"id": id, "label": id, "module": None, "on_bench": on, "state": "ok" if on else "none", "detail": "",
                "error": None, "port": "sim://" if on else None, "provides": provides}
    return [one("ppk2", ppk2, [{"kind": "current", "id": "current", "label": "Current"},
                               {"kind": "power", "id": "power", "label": "Power", "can_switch": True, "can_set": True}]),
            one("uart", uart, [{"kind": "serial", "id": "uart", "label": "UART"}]),
            one("usb", usb, [{"kind": "serial", "id": "usb", "label": "USB"}])]


SETTINGS = [{"key": k, "type": "choice", "group": "wiring", "label": k.upper(),
             "choice_labels": {f"D{i}": f"ch {i}" for i in range(8)}} for k in ("i2c_sda", "i2c_scl", "spi_clk", "spi_mosi", "uart0_rx")]
OFF = {s["key"]: "off" for s in SETTINGS}
PROVIDES = [{"kind": "bus", "id": "i2c", "label": "I2C"}, {"kind": "bus", "id": "spi", "label": "SPI"},
            {"kind": "serial", "id": "uart0", "label": "UART on the analyzer"}, {"kind": "bus", "id": "uart", "label": "UART"}]


def about(**values):
    return {"title": "Logic analyzer", "settings": SETTINGS, "values": {**OFF, "enabled": True, **values}}


def test_provides_the_same_for_every_instrument():
    got = check_provides([{"kind": "current", "id": "current"}, {"kind": "voltage", "id": "vbat", "label": "Battery"},
                          {"kind": "power", "id": "out", "can_switch": True, "extra": 1}, {"kind": "pins", "id": "p"},
                          {"kind": "volts", "id": "x"}])
    assert got == [{"kind": "current", "id": "current", "label": "current"},
                   {"kind": "voltage", "id": "vbat", "label": "Battery"},
                   {"kind": "power", "id": "out", "label": "out", "can_switch": True, "can_set": False},
                   {"kind": "pins", "id": "p", "label": "p"}]


def test_a_module_as_an_instrument():
    up = {"health": {"ok": True, "detail": "streaming"}}

    def state(d, err=None, **values):
        i = instrument("analyzer", d, err, PROVIDES, about(**values))
        return i["on_bench"], i["state"], i["detail"], i["error"]
    # its container isn't part of this stack: not on this bench, not broken
    assert state(None, "not installed") == (False, "none", "not on this bench", None)
    assert state(None, "not answering: ReadTimeout") == (True, "failing", "not answering", "not answering: ReadTimeout")
    assert state({"health": {"ok": False, "detail": "no analyzer"}}) == (True, "failing", "offline", "no analyzer")
    assert state(up, enabled=False) == (True, "idle", "switched off", None)
    assert state(up) == (True, "ok", "nothing wired", None)
    assert state(up, uart0_rx="D7")[2] == "UART on ch 7"
    assert state(up, uart0_rx="D2", i2c_sda="D0", i2c_scl="D1")[2] == "UART on ch 2 · I2C"
    assert state(up, i2c_sda="D0", spi_clk="D3", spi_mosi="D4")[2] == "SPI"
    i = instrument("analyzer", up, None, PROVIDES, about())
    assert i["id"] == i["module"] == "analyzer" and i["label"] == "Logic analyzer" and i["provides"] == PROVIDES


@pytest.mark.parametrize("serial, metered, expected", [
    (["uart", "usb"], True, "uart"), (["uart", "usb", "analyzer:uart0"], False, "uart"),
    (["usb", "analyzer:uart0"], True, "analyzer:uart0"),  # no adapter: the analyzer's pin
    (["usb", "analyzer:uart0"], False, "analyzer:uart0"),
    (["usb"], False, "usb"),  # bench C: the only log there is
    (["usb"], True, None),  # not while a current is measured: an open USB keeps the board out of deep sleep
    ([], False, None),
])
def test_the_default_main_log_is_one_that_is_there(serial, metered, expected):
    d = streams.default_streams(serial, metered)
    assert [sid for sid, v in d.items() if v["use"] == "main"] == ([expected] if expected else [])
    got = streams.resolve_streams({}, 115200, d)
    assert [sid for sid, v in got.items() if v["use"] == "main"] == ([expected] if expected else [])
    assert all(sid in serial or v["use"] == "off" for sid, v in got.items())


def test_default_uses_keep_to_what_the_project_sets():
    d = streams.default_streams(["usb", "analyzer:uart0"], True)
    # the board's log speed goes to the analyzer's pin, as it would to an adapter
    assert streams.resolve_streams({}, 9600, d)["analyzer:uart0"] == {"use": "main", "baud": 9600}
    # another main log that's set makes the default one an extra log
    got = streams.resolve_streams({"usb": {"use": "main"}}, None, d)
    assert got == {"usb": {"use": "main"}, "analyzer:uart0": {"use": "extra"}}
    # with everything there it's what it always was
    assert streams.resolve_streams({}, 115200, streams.default_streams(["uart", "usb"], True)) == streams.resolve_streams({}, 115200)
    # and the Logs and buses tab shows the same
    p = {"id": 1, "name": "p", "streams": {}, "log_baud": 115200, "wake_threshold_ua": 500}
    r = {"id": 2, "name": "Rev A", "overrides": {}}
    (proj, rev) = projects.streams_view(p, r, [], d)
    assert proj["streams"]["analyzer:uart0"]["use"] == "main" and proj["from"]["analyzer:uart0"] == "default"


class Bench:
    """Capture and the modules, as the api sees them."""

    def __init__(self, monkeypatch, instruments):
        self.own = instruments
        self.provided = []
        self.there = True
        self.busy = False
        self.pushed = []
        monkeypatch.setattr(main, "defaults", {"known": streams.DEFAULT, "pushed": None, "task": None})

        async def capture_get(path, **params):
            return self.own if path == "/instruments" else []

        async def provides(kind=None):
            return [{**p, "module": "analyzer"} for p in self.provided if kind is None or p["kind"] == kind]

        async def mods():
            return [instrument("analyzer", {"health": {"ok": True}}, None, self.provided, about(uart0_rx="D7"))]

        async def active_bench():
            return {"controller": {"id": 7, "limit_mv": 4200}, "settings": {"streams": {}, "log_baud": 115200}}

        async def recording():
            return self.busy

        class Capture:
            async def put(_self, path, json):
                assert path == "/streams"
                self.pushed.append(json)
                return type("R", (), {"status_code": 200, "json": lambda self: []})()

        for name, fn in [("capture_get", capture_get), ("active_bench", active_bench), ("recording", recording),
                         ("capture", Capture())]:
            monkeypatch.setattr(main, name, fn)
        for name, fn in [("provides", provides), ("instruments", mods), ("there", lambda name: self.there)]:
            monkeypatch.setattr(main.module_api, name, fn)


def test_one_list_of_instruments(monkeypatch):
    b = Bench(monkeypatch, own(ppk2=False, uart=False))
    b.provided = PROVIDES
    got = TestClient(main.app).get("/api/instruments").json()
    assert [i["id"] for i in got] == ["ppk2", "uart", "usb", "analyzer"]
    assert [i["on_bench"] for i in got] == [False, False, True, True]
    assert all(set(i) == {"id", "label", "module", "on_bench", "state", "detail", "error", "port", "provides"} for i in got)
    b.own = None
    assert TestClient(main.app).get("/api/instruments").status_code == 502


def test_capture_is_told_when_the_main_log_changes(monkeypatch):
    b = Bench(monkeypatch, own(ppk2=False, uart=False))

    async def look():
        await main.list_instruments()
        if main.defaults["task"]:
            await main.defaults["task"]
        return b.pushed[-1] if b.pushed else None

    async def run():
        assert await look() is None  # nothing pushed yet (the start does that): nothing to correct
        await main.push_streams()
        assert b.pushed == [{"usb": {"use": "main"}, "uart": {"use": "off", "baud": 115200}}]
        await look()
        assert len(b.pushed) == 1  # as it was
        b.provided = PROVIDES  # the analyzer's UART pin gets wired
        b.busy = True
        await look()
        assert len(b.pushed) == 1  # not under a recording
        b.busy = False
        assert (await look())["analyzer:uart0"] == {"use": "main", "baud": 115200}
        n = len(b.pushed)
        b.own = None  # capture restarts: the analyzer still gets the uses it had
        assert (await main.resolved_streams())["analyzer:uart0"]["use"] == "main"
        b.own = own(ppk2=False, uart=False)
        await look()
        assert len(b.pushed) == n
        b.there = False  # the module left this bench
        assert (await look())["usb"] == {"use": "main"}
        b.own = own(ppk2=True, uart=False)  # PPK2_PORT was set
        assert [v["use"] for v in (await look()).values()] == ["off", "off"]
        b.own = own(ppk2=True, uart=True)  # and UART_PORT
        assert (await look())["uart"] == {"use": "main", "baud": 115200}
    asyncio.run(run())


def test_a_module_that_restarts_is_still_there(monkeypatch):
    """Its container is gone for a moment: the main log doesn't jump to another source meanwhile."""
    import httpx
    from fastapi import FastAPI

    async def none(*_a):
        return None

    async def fake_get(self, url, **kw):
        if not up["on"]:
            raise httpx.ConnectError("no such host")
        return httpx.Response(200, json={"name": "analyzer", "provides": PROVIDES}, request=httpx.Request("GET", url))

    up, clock = {"on": True}, {"t": 1000.0}
    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    monkeypatch.setattr(modules.time, "monotonic", lambda: clock["t"])
    api = modules.setup(FastAPI(), None, none, none)
    assert api.there("analyzer")  # the api just started: it may be coming up
    clock["t"] += 200
    assert not api.there("analyzer")
    asyncio.run(api.instruments())
    assert api.there("analyzer")
    up["on"] = False
    clock["t"] += 60
    asyncio.run(api.instruments())
    assert api.there("analyzer")
    clock["t"] += 100
    asyncio.run(api.instruments())
    assert not api.there("analyzer")
