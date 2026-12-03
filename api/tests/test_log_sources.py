"""Serial logs from any source: what each stream is for (streams.py), and a session's logs (session_lines)."""

import asyncio
import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from api import main
from api import resets as reset_finder
from api.phases import find_cycles
from api.streams import StreamsError, check_streams, module_streams, resolve_streams

T0 = datetime(2026, 11, 1, tzinfo=timezone.utc)


def test_resolve_streams_defaults_setting_and_board():
    assert resolve_streams(None, None) == {"uart": {"use": "main"}, "usb": {"use": "off"}}
    # the board's UART speed comes along for the UART
    assert resolve_streams({}, 921600)["uart"] == {"use": "main", "baud": 921600}
    # the setting picks another main log: the default one stays stored, as an extra log
    got = resolve_streams({"usb": {"use": "main"}}, 115200)
    assert got == {"uart": {"use": "extra", "baud": 115200}, "usb": {"use": "main"}}
    assert resolve_streams({"usb": {"use": "main"}, "uart": {"use": "off"}}, None)["uart"] == {"use": "off"}
    # a module's source, by its id
    assert resolve_streams({"analyzer:uart0": {"use": "extra"}}, None)["analyzer:uart0"] == {"use": "extra"}
    # its speed: the setting's, else the board's while it's a log (the board's TX on an analyzer pin)
    board = 230400
    assert resolve_streams({"analyzer:uart0": {"use": "main"}}, board)["analyzer:uart0"] == {"use": "main", "baud": 230400}
    assert resolve_streams({"analyzer:uart0": {"use": "main", "baud": 9600}}, board)["analyzer:uart0"]["baud"] == 9600
    assert resolve_streams({"analyzer:uart0": {"use": "bus"}}, board)["analyzer:uart0"] == {"use": "bus"}  # a GPS
    # no UART adapter: the analyzer's pin is the main log, the adapter's entry just stays as an extra log
    got = resolve_streams({"analyzer:uart0": {"use": "main"}}, None)
    assert got == {"uart": {"use": "extra"}, "usb": {"use": "off"}, "analyzer:uart0": {"use": "main"}}
    assert module_streams(got, "analyzer") == {"uart0": {"use": "main"}}
    # an override that sets only a speed keeps the default use
    assert resolve_streams({"uart": {"baud": 9600}}, 115200)["uart"] == {"use": "main", "baud": 9600}
    assert resolve_streams({"analyzer:uart0": {"baud": 9600}}, None)["analyzer:uart0"] == {"use": "off", "baud": 9600}


def test_check_streams():
    assert check_streams({"uart": {"use": "off", "junk": 1}}) == {"uart": {"use": "off"}}
    assert check_streams({"analyzer:uart0": {"use": "bus", "baud": 9600}}) == {"analyzer:uart0": {"use": "bus", "baud": 9600}}
    for bad in ({"uart": {"use": "loud"}}, {"uart": "main"}, {"uart": {"use": "main"}, "usb": {"use": "main"}},
                {"uart": {"use": "main", "baud": 12}}, {"uart": {"use": "main", "baud": "fast"}},
                {"uart": {"use": "main", "baud": True}}):
        with pytest.raises(StreamsError):
            check_streams(bad)
    assert check_streams({"uart": {"baud": 9600}}, partial=True) == {"uart": {"baud": 9600}}
    for bad in ({"uart": {"baud": 9600}}, {"uart": {}}):
        with pytest.raises(StreamsError):
            check_streams(bad, partial=bad == {"uart": {}})


def test_bench_streams(monkeypatch):
    """The board on the bench decides the stream uses (its project → revision → controller) and the log speed; GET
    /api/streams shows them, a module asks for its own, and the settings key can't be written around it."""
    pushed = []
    bench = {"controller": {"id": 7, "limit_mv": 4200}, "label": "Garden node · C6 #1",
             "settings": {"streams": {"usb": {"use": "main"}}, "log_baud": 230400},
             "from": {"streams": {"usb": "controller"}}, "revision": {"name": "Rev A", "status": "current"}}

    async def recording():
        return False

    async def active_bench():
        return bench

    async def bench_of(cid):
        return bench if cid == 7 else None

    saved = {}

    async def save_setting(key, value):
        saved[key] = value
        return value

    class Capture:
        async def put(self, path, json):
            pushed.append((path, json))
            return type("R", (), {"status_code": 200, "json": lambda self: []})()

    async def capture_get(path, **params):
        if path != "/instruments":
            return []
        return [{"id": sid, "on_bench": True, "port": "x", "provides": [{"kind": "serial", "id": sid, "label": sid}]} for sid in ("uart", "usb")]

    monkeypatch.setattr(main, "defaults", {"known": main.stream_uses.DEFAULT, "pushed": None, "task": None})
    for name, fn in [("recording", recording), ("active_bench", active_bench), ("bench_of", bench_of),
                     ("save_setting", save_setting), ("capture_get", capture_get)]:
        monkeypatch.setattr(main, name, fn)
    monkeypatch.setattr(main, "capture", Capture())
    c = TestClient(main.app)
    r = c.get("/api/streams").json()
    assert r["resolved"] == {"uart": {"use": "extra", "baud": 230400}, "usb": {"use": "main"}}
    assert r["bench"] == "Garden node · C6 #1" and r["from"] == {"usb": "controller"}
    assert c.put("/api/bench", json={"controller_id": 7}).status_code == 200
    assert pushed[0] == ("/bench", {"id": 7, "name": "Garden node · C6 #1", "max_mv": 4200})
    assert pushed[1] == ("/streams", {"uart": {"use": "extra", "baud": 230400}, "usb": {"use": "main"}})
    # kept for capture's own restart (capture/store.py active_device reads settings.bench.device)
    assert saved["bench"] == {"controller_id": 7, "device": {"id": 7, "name": "Garden node · C6 #1", "max_mv": 4200}}
    assert c.put("/api/bench", json={"controller_id": 8}).status_code == 404
    assert c.put("/api/settings/streams", json={"value": {}}).status_code == 409  # on the project
    assert c.put("/api/settings/bench", json={"value": {}}).status_code == 409  # only through /api/bench
    assert c.put("/api/device/streams", json={}).status_code == 409  # not around the api to capture
    assert c.post("/api/device/modules/lines", json={}).status_code == 403  # modules only, through /api/modules
    # a module asks what its own sources are for
    bench["settings"]["streams"] = {"analyzer:uart0": {"use": "main"}}
    assert c.get("/api/modules/analyzer/streams").json() == {"uart0": {"use": "main", "baud": 230400}}
    assert c.get("/api/modules/nope/streams").status_code == 404
    bench["revision"]["status"] = "retired"
    assert c.put("/api/bench", json={"controller_id": 7}).status_code == 409

    async def busy():
        return True

    monkeypatch.setattr(main, "recording", busy)
    assert c.put("/api/bench", json={"controller_id": None}).status_code == 409


class FakeLines:
    """log_lines in memory, answering the queries session_lines makes."""

    def __init__(self, rows):
        self.rows = rows  # (source, t, text)
        self.queries = []

    async def q_all(self, sql, params=None):
        self.queries.append(sql)
        assert "uart_lines" not in sql
        if "log_lines" not in sql:
            return []  # events: no power-ons or flashes here
        if "GROUP BY source" in sql:
            n = {}
            for src, _t, _x in self.rows:
                n[src] = n.get(src, 0) + 1
            return [{"source": k, "n": v} for k, v in n.items()]
        p = params
        a = None if p["a"] is None else (p["a"] - T0).total_seconds()
        b = None if p["b"] is None else (p["b"] - T0).total_seconds()
        upto = re.search(r"ts (<=?) %\(b\)s", sql).group(1)
        out = [{"t": t, "sample_idx": round(t * 1e5), "wall": T0 + timedelta(seconds=t), "text": x, "source": src}
               for src, t, x in sorted(self.rows, key=lambda r: r[1])
               if src == p["src"] and (a is None or t >= a)
               and (b is None or (t <= b if upto == "<=" else t < b))
               and (p["q"] is None or p["q"].lower() in x.lower())]
        return out[: p["limit"]] if p["limit"] is not None else out

    async def q_one(self, sql, params=None):
        return {"n": sum(1 for src, _t, _x in self.rows if src == params[1])}


LOG = [
    ("uart", 1.0, "boot"), ("uart", 5.0, "Guru Meditation Error: Core 0 panic'ed"),
    ("uart", 6.0, "rst:0xc (SW_CPU_RESET),boot:0x8 (SPI_FAST_FLASH_BOOT)"),
    ("uart", 20.0, "rst:0x5 (DSLEEP),boot:0x8"),  # a deep-sleep wake: not a reset
    ("usb", 5.5, "rst:0x1 (POWERON),boot:0x8"),  # in another log: not the main one
    ("usb", 7.0, "usb line"),
]


def session(main_log="uart"):
    return {"id": 3, "started_at": T0, "duration_s": 30.0, "config": {"main_log": main_log}}


def test_session_lines_reads_one_source(monkeypatch):
    db = FakeLines(LOG)
    monkeypatch.setattr(main, "q_all", db.q_all)
    lines = asyncio.run(main.session_lines(session()))
    assert [x["text"] for x in lines][:1] == ["boot"] and {x["source"] for x in lines} == {"uart"}
    assert [x["text"] for x in asyncio.run(main.session_lines(session(), "usb"))] == [LOG[4][2], "usb line"]
    assert asyncio.run(main.session_lines(session("usb")))[-1]["text"] == "usb line"  # the main log by default
    assert asyncio.run(main.session_lines(session(None))) == []  # no main log: nothing
    # the end is exclusive, through_s inclusive
    assert [x["t"] for x in asyncio.run(main.session_lines(session(), start_s=1.0, end_s=6.0))] == [1.0, 5.0]
    assert [x["t"] for x in asyncio.run(main.session_lines(session(), start_s=5.0, through_s=6.0))] == [5.0, 6.0]


def test_resets_and_phases_read_the_main_log_unchanged(monkeypatch):
    """Resets and phase rules get the main log's (t, text) as before: same results as the algorithms on it."""
    db = FakeLines(LOG)
    monkeypatch.setattr(main, "q_all", db.q_all)
    monkeypatch.setattr(main, "q_one", db.q_one)
    main._reset_cache.clear()
    uart = [(t, x) for src, t, x in LOG if src == "uart"]
    got = asyncio.run(main.session_resets(session()))
    # what the reset finder makes of the lines up to 10 s before each non-sleep reset, power-ons and flashes aside
    window = [(t, x) for t, x in uart if 6.0 - reset_finder.LOOK_BACK_S <= t <= 6.0]
    assert got == reset_finder.find_resets(window, [], [])
    assert len(got) == 1 and got[0]["t"] == 6.0  # the USB log's POWERON doesn't count
    rules = [{"name": "Boot", "match": "contains", "pattern": "boot"}]
    assert asyncio.run(main.main_lines(session())) == uart
    a, b = find_cycles(asyncio.run(main.main_lines(session())), rules, 30.0), find_cycles(uart, rules, 30.0)
    assert [c.t for c in a] == [c.t for c in b] and len(a) > 1


def test_session_detail_lists_its_logs(monkeypatch):
    db = FakeLines(LOG)

    async def get_session(sid):
        return {**session(), "n_samples": 0}

    async def q_all(sql, params=None):
        if "log_lines" in sql:
            return await db.q_all(sql, params)
        return []

    async def q_one(sql, params=None):
        if "log_lines" in sql:
            return await db.q_one(sql, params)
        return {"modules": None}

    async def provides(kind=None):
        return []

    monkeypatch.setattr(main, "get_session", get_session)
    monkeypatch.setattr(main, "q_all", q_all)
    monkeypatch.setattr(main, "q_one", q_one)
    monkeypatch.setattr(main.module_api, "provides", provides)
    main._reset_cache.clear()
    s = TestClient(main.app).get("/api/sessions/3").json()
    assert s["log_sources"] == [{"id": "uart", "label": "UART", "lines": 4, "main": True},
                                {"id": "usb", "label": "USB", "lines": 2, "main": False}]
    assert "uart_lines" not in s and s["resets"]["count"] == 1
    r = TestClient(main.app).get("/api/sessions/3/lines", params={"source": "usb", "q": "usb"}).json()
    assert [x["text"] for x in r] == ["usb line"] and r[0]["source"] == "usb"
    assert TestClient(main.app).get("/api/sessions/3/uart").status_code == 404  # gone: no old routes


def test_try_rules_marks_lines_as_the_log_shows_them(monkeypatch):
    """Marks are indices into GET lines from 0 s: a line stamped before the start doesn't count."""
    s = {**session(), "duration_s": 30.0}
    lines = [(-0.5, "rst:0x1 early"), (0.0, "boot"), (1.0, "rst:0x5"), (2.0, "work"), (11.0, "rst:0x5"), (12.0, "sleep")]

    async def get_session(sid):
        return s

    async def main_lines(_):
        return lines
    monkeypatch.setattr(main, "get_session", get_session)
    monkeypatch.setattr(main, "main_lines", main_lines)
    c = TestClient(main.app)
    rules = [{"name": "Boot", "pattern": "rst:0x"}, {"name": "Work", "pattern": "work"}]
    r = c.post("/api/sessions/1/phases/test", json={"rules": rules, "mark_lines": 3})
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["cycles"] == 3 and got["found"] == [3, 1]
    # GET lines shows boot, rst, work, rst, sleep as 0..4: of the first 3, rst (1) and work (2) start phases
    assert got["marks"] == [[1, 0], [2, 1]]
    assert got["missing"] == [[], [[1, -1, -0.5], [3, 3, 11.0]]]
    # without mark_lines (the MCP server, the rules popup): no marks
    assert c.post("/api/sessions/1/phases/test", json={"rules": rules}).json()["marks"] == []
