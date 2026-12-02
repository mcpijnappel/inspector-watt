"""Sessions without current: their phases and cycles come from the log alone, and everything about current is empty,
never 0. The pure parts, then on a real database (TEST_DATABASE_URL, like test_scratch.py) with migration 021 on one that
has recordings."""

import asyncio
from importlib import resources

import httpx
import pytest
from psycopg.types.json import Jsonb

from api import main
from api.main import summarize
from api.phases import compile_wake, cycle_json, find_cycles, is_complete, log_coverage, sleep_rule, type_instances, type_summary, type_views
from api.signals import has_current, words
from test_instruments import PROVIDES, about, own
from test_phases import LINES, RULES
from test_scratch import api, db_url, pytestmark as needs_db, sql  # noqa: F401 (fixtures)

PPK2 = {"kind": "current", "id": "ppk2", "label": "PPK2"}
UART = {"kind": "serial", "id": "uart", "label": "UART"}
USB = {"kind": "serial", "id": "usb", "label": "USB"}
I2C = {"kind": "bus", "id": "analyzer:i2c", "label": "I2C"}


def test_what_was_recorded_in_words():
    assert words([PPK2, UART, I2C]) == ["current", "log", "I2C"]
    assert words([UART, USB, I2C, {"kind": "bus", "id": "analyzer:spi", "label": "SPI"}]) == ["2 logs", "I2C", "SPI"]
    assert words([{"kind": "voltage", "id": "demo:vbat", "label": "Battery"}, PPK2]) == ["current", "voltage"]  # fits F
    assert words([]) == words(None) == []
    assert has_current({"signals": [UART, PPK2]}) and has_current({}) and not has_current({"signals": [UART]})


def test_the_summary_is_empty_not_0():
    s = summarize({"n_samples": 60_000_000, "sample_period_s": 1e-5, "charge_c": None, "measured_s": 0.0, "signals": [UART]})
    assert (s["duration_s"], s["avg_current_a"], s["charge_c"], s["recorded"]) == (600, None, None, ["log"])


def cycles(gaps=()):
    got = find_cycles(LINES, RULES, 160.0, compile_wake(None))
    log_coverage(got, list(gaps))
    return got


def test_cycles_from_the_log_alone():
    got = cycles()
    # the same phases, boundaries and wake reasons as with current; every charge is empty
    assert [(c.t, c.end_t, c.closed) for c in got] == [(c.t, c.end_t, c.closed) for c in find_cycles(LINES, RULES, 160.0)]
    assert all((p.charge_c, p.mean_a, p.peak_a, p.coverage) == (None, None, None, 1.0) for c in got for p in c.phases)
    j = cycle_json(0, got[0])
    assert j["complete"] and j["charge_c"] is None and j["mean_a"] is None and j["phases"][0][3:] == [None, None, None, 1.0]
    assert [is_complete(c) for c in got] == [True, True, False]  # the last one hasn't ended
    views = type_views(got, RULES, [{"name": "With WiFi", "begin": "Boot", "must": ["WiFi"]}], charged=False)
    s = type_summary(views[0], RULES)
    assert (s["cycles"], s["usable"]) == (3, 2)
    assert s["duration_s"]["mean"] == pytest.approx((77.3 + 77.7) / 2)
    assert s["charge_c"] == {"mean": None, "typical": None, "p10": None, "p90": None} and s["mean_a"] is None
    assert all(p["charge_per_cycle_c"] is None and p["mean_a"] is None and p["share"] is None for p in s["phases"])
    assert sum(p["time_share"] for p in s["phases"]) == pytest.approx(1.0)
    assert type_summary(views[1], RULES)["usable"] == 2
    assert sleep_rule(views[0], len(RULES)) == -1  # not guessed: it's the phase with the lowest current
    # nothing usable: empty as well
    s = type_summary(type_views(got[2:], RULES, [], charged=False)[0], RULES)
    assert s["usable"] == 0 and s["typical_index"] is None and all(p["charge_per_cycle_c"] is None for p in s["phases"])


def wakes(*lengths):
    lines, t = [], 0.0
    for d in lengths:
        lines += [(t, "rst:0x5"), (t + 1, "Going to deep sleep")]
        t += d
    got = find_cycles([*lines, (t, "rst:0x5")], RULES, t + 1)
    log_coverage(got, [])
    return got


def test_the_typical_and_the_unusual_cycle_go_by_duration():
    s = type_summary(type_views(wakes(60, 61, 62, 63, 64, 200), RULES, [], charged=False)[0], RULES)
    assert s["typical_index"] == 3
    (u,) = s["unusual"]
    assert (u["index"], u["charge_c"]) == (5, None) and u["duration_s"] == pytest.approx(200)


def test_complete_looks_at_the_log_not_the_current():
    """What the log missed (the PC asleep, capture restarting) makes a cycle incomplete; nothing else does."""
    got = cycles([(30.0, 60.0)])  # in the first cycle's sleep
    assert [is_complete(c) for c in got] == [False, True, False] and got[0].phases[3].coverage == pytest.approx(1 - 30 / 59.5)
    assert type_instances(got, RULES, {"name": "t", "begin": "Boot"})["gaps"] == 1
    assert [is_complete(c) for c in cycles([(160.0, 200.0)])] == [True, True, False]


def test_the_buses_a_recording_stores(monkeypatch):
    class Mods:
        there = staticmethod(lambda name: True)
        vals = {}
        on = True

        async def instruments(self):
            return [{"id": "analyzer", "on_bench": self.on, "provides": PROVIDES}]

        async def about(self, name):
            return about(**self.vals)

        async def provides(self, kind=None):
            return []
    mods = Mods()
    uses = {}

    async def resolved(bench=None):
        return uses
    monkeypatch.setattr(main, "module_api", mods)
    monkeypatch.setattr(main, "resolved_streams", resolved)

    def got(**vals):
        mods.vals = vals
        return [b["id"] for b in asyncio.run(main.recorded_buses())]
    assert got() == []  # nothing wired
    assert got(i2c_sda="D0", i2c_scl="D1") == ["analyzer:i2c"]
    assert got(i2c_sda="D0", i2c_scl="D1", record="off") == []  # it doesn't decode in recordings
    assert got(i2c_sda="D0", i2c_scl="D1", enabled=False) == []
    assert got(i2c_sda="D0", spi_clk="D2", spi_mosi="D3") == ["analyzer:spi"]
    uses["analyzer:uart0"] = {"use": "bus"}
    assert got(uart0_rx="D7", record="off") == ["analyzer:uart"]  # its frames are decoded all the time
    uses["analyzer:uart0"] = {"use": "main"}
    assert got(uart0_rx="D7") == []  # a log
    mods.on = False
    assert got(i2c_sda="D0", i2c_scl="D1") == []

    async def broken():
        raise RuntimeError("module gone")
    mods.instruments = broken
    assert got(i2c_sda="D0", i2c_scl="D1") == []  # never keeps a recording from starting


def test_what_a_recording_started_now_would_store(monkeypatch):
    status = {"meter": None, "sources": {"usb": {"id": "usb", "label": "USB", "use": "extra"}, "x": {"id": "x", "label": "X", "use": "off"},
                                         "uart": {"id": "uart", "label": "UART", "use": "main"}}}

    async def get(path, **kw):
        return status

    async def buses():
        return [{"id": "analyzer:i2c", "label": "I2C"}]
    monkeypatch.setattr(main, "capture_get", get)
    monkeypatch.setattr(main, "recorded_buses", buses)
    assert asyncio.run(main.record_signals()) == {"meter": "none", "signals": [UART, USB, I2C], "recorded": ["2 logs", "I2C"]}
    status["meter"] = {"id": "ppk2", "label": "PPK2", "connected": False}
    assert asyncio.run(main.record_signals())["meter"] == "offline"
    status["meter"]["connected"] = True
    r = asyncio.run(main.record_signals())
    assert (r["meter"], r["signals"][0], r["recorded"]) == ("ready", PPK2, ["current", "2 logs", "I2C"])


# on a real database ----------------------------------------------------------------------------------------------
@needs_db
def test_the_migration_on_a_database_with_recordings(db_url, monkeypatch):  # noqa: F811
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    from api import migrate

    real = resources.files("api.migrations")

    class Until020:
        def iterdir(self):
            return [f for f in real.iterdir() if f.name < "021"]

    async def up():
        pool = AsyncConnectionPool(db_url, open=False, kwargs={"row_factory": dict_row, "autocommit": True})
        await pool.open(wait=True, timeout=30)
        try:
            await migrate.migrate(pool)
        finally:
            await pool.close()

    with monkeypatch.context() as m:
        m.setattr(migrate.resources, "files", lambda _pkg: Until020())
        asyncio.run(up())
    q = lambda s, p=None: sql(db_url, s, p)  # noqa: E731
    ins = ("INSERT INTO sessions (name, kind, status, started_at, charge_c, measured_s, n_samples, config) "
           "VALUES (%s, %s, %s, now(), %s, %s, %s, %s) RETURNING id")
    full = q(ins, ("full", "soak", "stopped", 0.48, 240.0, 60_000_000, Jsonb({"main_log": "usb"})))[0]["id"]
    bare = q(ins, ("bare", "detail", "running", 0.0, 0.0, 0, Jsonb({})))[0]["id"]
    for src in ("uart", "usb", "analyzer:uart0", "uart"):
        q("INSERT INTO log_lines (session_id, source, ts, wall, text) VALUES (%s, %s, now(), now(), 'x')", (full, src))
    for kind, module in (("i2c", "analyzer:1"), ("i2c", "analyzer:1"), ("bus_window", "analyzer:1"), ("wake", None)):
        q("INSERT INTO events (session_id, kind, module, start_idx, ts) VALUES (%s, %s, %s, 1, now())", (full, kind, module))
    before = {r["id"]: r for r in q("SELECT * FROM sessions")}
    asyncio.run(up())
    asyncio.run(up())  # again: nothing left to do

    after = {r["id"]: r for r in q("SELECT * FROM sessions")}
    sig = {i: r.pop("signals") for i, r in after.items()}
    assert after == before  # only adds
    assert sig[bare] == [PPK2]
    assert sig[full] == [PPK2, USB, {"kind": "serial", "id": "analyzer:uart0", "label": "analyzer:uart0"}, UART, I2C]
    # what a capture from before 021 stores (an older image): still a recording with current
    old = q("INSERT INTO sessions (name, kind, started_at, status) VALUES ('old', 'soak', now(), 'stopped') RETURNING id, signals, charge_c")[0]
    assert (old["signals"], old["charge_c"]) == ([PPK2], 0)
    # and what the new one stores without current (capture/store.py)
    new = q("INSERT INTO sessions (name, kind, started_at, config, notes, signals, charge_c, status) VALUES "
            "('n', NULL, now(), '{}', '', %s, NULL, 'stopped') RETURNING *", (Jsonb([UART]),))[0]
    assert (new["kind"], new["charge_c"], new["measured_s"]) == (None, None, 0)
    with pytest.raises(Exception):
        q("INSERT INTO sessions (name, kind, started_at) VALUES ('x', 'else', now())")
    assert [r["id"] for r in q("SELECT id FROM sessions WHERE signals @> '[{\"kind\": \"current\"}]' ORDER BY id")] == [full, bare, old["id"]]


def add_session(url, proj, kind, signals, lines, duration_s, **kw):
    """A session of a board, with its main log's lines [(t, text)]."""
    sid = sql(url, "INSERT INTO sessions (name, kind, status, started_at, n_samples, charge_c, measured_s, config, signals, project_id, "
                   "revision_id, controller_id) VALUES (%s, %s, 'stopped', '2026-11-30T10:00:00Z', %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
              (kw.get("name", "s"), kind, round(duration_s * 1e5), kw.get("charge_c"), kw.get("measured_s", 0.0),
               Jsonb({"main_log": "uart", **kw.get("config", {})}), Jsonb(signals), *proj))[0]["id"]
    for t, text in lines:
        sql(url, "INSERT INTO log_lines (session_id, source, ts, sample_idx, wall, text) VALUES (%s, 'uart', "
                 "'2026-11-30T10:00:00Z'::timestamptz + make_interval(secs => %s), %s, now(), %s)", (sid, t, round(t * 1e5), text))
    return sid


NODE = [("rst:0x5 (SLEEP_WAKEUP)", 0), ("Wake source: Timer", 0.1), ("Connecting to WiFi (attempt 1/3)", 2), ("Going to deep sleep", 6)]
LOG = [(60 * k + t, text) for k in range(6) for text, t in NODE] + [(130.0, "rst:0xf (BROWNOUT_RST)")]


@pytest.fixture
def node(api):  # noqa: F811
    c, cap, url = api
    p = c.post("/api/projects", json={"name": "Garden node"}).json()
    t = sql(url, "SELECT id FROM controller_types WHERE kind = 'board' ORDER BY id LIMIT 1")[0]["id"]
    p = c.post(f"/api/projects/{p['id']}/controllers", json={"revision_id": p["revisions"][0]["id"], "name": "C6 #1", "type_id": t,
                                                              "voltage_mv": 3300}).json()
    rules = [RULES[0], RULES[1], RULES[3]]
    c.put(f"/api/profiles/{p['profile_id']}", json={"rules": rules, "types": [{"name": "WiFi wake", "begin": "Boot", "must": ["WiFi"]}]})
    return c, cap, url, (p["id"], p["revisions"][0]["id"], p["revisions"][0]["controllers"][0]["id"])


@needs_db
def test_a_session_without_current_through_the_api(node):
    c, _cap, url, proj = node
    sid = add_session(url, proj, None, [UART, I2C], sorted(LOG), 330.0)
    for kind, module, a in (("i2c", "analyzer:1", 100), ("flash", None, 13_500_000), ("clock", None, 0)):
        sql(url, "INSERT INTO events (session_id, kind, module, start_idx, end_idx, ts, data) VALUES (%s, %s, %s, %s, %s, "
                 "'2026-11-30T10:02:15Z', '{}')", (sid, kind, module, a, a + 10))

    # the list: what was recorded, its cycles instead of wakes
    (s,) = c.get("/api/sessions").json()
    assert (s["kind"], s["charge_c"], s["avg_current_a"], s["wakes"], s["recorded"]) == (None, None, None, None, ["log", "I2C"])
    assert s["cycles"] == 7 and s["duration_s"] == 330
    assert c.get("/api/sessions").json()[0]["cycles"] == 7  # kept

    # itself, its log and its resets
    d = c.get(f"/api/sessions/{sid}").json()
    assert d["signals"] == [UART, I2C] and d["charge_c"] is None and d["raw"] == {}
    assert d["resets"]["count"] == 1 and d["resets"]["groups"][0]["label"] == "brownout"
    assert [x["t"] for x in c.get(f"/api/sessions/{sid}/lines", params={"q": "brownout"}).json()] == [130]
    assert {e["kind"] for e in c.get(f"/api/sessions/{sid}/events").json()} == {"flash", "clock", "reset"}

    # phases, cycles, the typical one
    ph = c.get(f"/api/sessions/{sid}/phases").json()
    assert len(ph["cycles"]) == 7 and ph["sleep_rule"] == -1
    assert [x["complete"] for x in ph["cycles"]] == [True] * 6 + [False] and ph["cycles"][0]["wake"] == "Timer"
    assert all(x["charge_c"] is None and x["mean_a"] is None for x in ph["cycles"])
    allw = ph["stats"][0]
    assert allw["usable"] == 6 and allw["duration_s"]["typical"] == pytest.approx(60, abs=0.01) and allw["charge_c"]["mean"] is None
    cyc = c.get(f"/api/sessions/{sid}/cycles").json()
    assert [t["type"] for t in cyc["types"]] == ["All wakes", "WiFi wake"] and cyc["types"][1]["usable"] == 5
    one = c.get(f"/api/sessions/{sid}/cycles", params={"index": 1}).json()
    assert (one["charge_c"], one["mean_a"], one["woken_by"]) == (None, None, "Timer") and one["duration_s"] == pytest.approx(60)
    assert [p["phase"] for p in one["phases"]] == ["Boot", "WiFi", "Sleep"] and len(one["log"]) == 4
    t = c.post(f"/api/sessions/{sid}/types/test", json={"types": [{"name": "x", "begin": "WiFi"}], "rules": [RULES[0], RULES[1]]}).json()
    assert len(t[0]["instances"]) == 5

    # everything about current: the same fields, empty
    for q in ({}, {"start_s": 10, "end_s": 20}, {"start_s": 10, "end_s": 10.01}):
        st = c.get(f"/api/sessions/{sid}/stats", params=q).json()
        assert [st[k] for k in ("mean_a", "charge_c", "min_a", "max_a")] == [None] * 4 and set(st["wakes"].values()) == {None}
        tr = c.get(f"/api/sessions/{sid}/trace", params=q).json()
        assert (tr["x"], tr["mean"], tr["source"]) == ([], [], "none")
    bat = c.get(f"/api/sessions/{sid}/battery", params={"sleep_s": 600}).json()
    assert (bat["measured"], bat["what_if"], bat["sleep"]["mean_a"]) == (None, None, None) and "no current" in bat["note"]

    # a stretch the log missed: that cycle isn't complete
    sql(url, "INSERT INTO events (session_id, kind, start_idx, end_idx, ts, data) VALUES (%s, 'gap', 2000000, 4000000, now(), "
             "'{\"reason\": \"suspend\"}')", (sid,))
    main._phase_cache.clear()
    assert [x["complete"] for x in c.get(f"/api/sessions/{sid}/phases").json()["cycles"]] == [False] + [True] * 5 + [False]


@needs_db
def test_the_cycle_count_follows_the_rules(node):
    c, _cap, url, proj = node
    add_session(url, proj, None, [UART], LOG, 330.0)
    pid = c.get(f"/api/projects/{proj[0]}").json()["profile_id"]
    n = lambda: c.get("/api/sessions").json()[0]["cycles"]  # noqa: E731
    assert n() == 7
    c.put(f"/api/profiles/{pid}", json={"rules": [{**RULES[0], "match": "regex", "pattern": r"(?i)RST:0x5\b"}], "types": []})
    assert n() == 6
    c.put(f"/api/profiles/{pid}", json={"rules": [{**RULES[0], "pattern": "100 % not there"}], "types": []})
    assert n() == 0
    c.put(f"/api/profiles/{pid}", json={"rules": [], "types": []})
    assert n() == 0


@needs_db
def test_a_cycle_with_the_power_switched_in_it_is_not_averaged(node):
    c, _cap, url, proj = node
    sid = add_session(url, proj, None, [UART], LOG, 330.0)  # cycles start at 0, 60, 120, 130 (a brownout), 180, ...
    other = add_session(url, proj, None, [UART], LOG, 330.0)
    full = add_session(url, proj, "soak", [PPK2, UART], LOG, 330.0, charge_c=0.33, measured_s=330.0)
    for s in (sid, full):
        for kind, t in (("power_off", 190.0), ("power_on", 239.97), ("wake", 70.0)):
            sql(url, "INSERT INTO events (session_id, kind, start_idx, ts) VALUES (%s, %s, %s, now())", (s, kind, round(t * 1e5)))
    look = lambda i: [(x["t"], x["complete"]) for x in c.get(f"/api/sessions/{i}/phases").json()["cycles"]]  # noqa: E731
    assert look(sid) == [(0, True), (60, True), (120, True), (130, True), (180, False), (240, True), (300, False)]
    assert look(other)[4] == (180, True)
    s = c.get(f"/api/sessions/{sid}/cycles").json()["types"]
    assert (s[0]["cycles"], s[0]["usable"]) == (7, 5) and s[1]["skipped"]["gaps"] == 1
    sql(url, "INSERT INTO rollup_10ms (session_id, ts, i_min, i_max, i_sum, n, logic) SELECT %s, '2026-11-30T10:00:00Z'::timestamptz "
             "+ make_interval(secs => k * 0.01), 0.001, 0.001, 1.0, 1000, 0 FROM generate_series(0, 32999) k", (full,))
    sql(url, "CALL refresh_continuous_aggregate('rollup_1s', NULL, NULL)")
    assert look(full) == look(sid)


@needs_db
def test_the_overview_takes_its_numbers_from_the_last_session_with_current(node):
    c, _cap, url, proj = node
    row = lambda: c.get(f"/api/projects/{proj[0]}/overview").json()["controllers"][0]  # noqa: E731
    assert row()["session"] is None and row()["newer"] is None
    usb = add_session(url, proj, None, [UART], LOG, 330.0, name="on USB")
    r = row()
    assert r["session"] is None and r["newer"]["id"] == usb  # only one without
    cur = add_session(url, proj, "soak", [PPK2, UART], LOG, 330.0, name="soak", charge_c=0.33, measured_s=330.0)
    r = row()
    assert (r["session"]["id"], r["session"]["avg_a"], r["newer"]) == (cur, 0.001, None)
    new = add_session(url, proj, None, [UART], LOG, 330.0, name="on USB again")
    r = row()
    assert (r["session"]["id"], r["newer"]["id"], r["newer"]["name"]) == (cur, new, "on USB again")


@needs_db
def test_the_last_settings_come_from_one_with_current(node):
    c, _cap, url, proj = node
    assert c.put("/api/bench", json={"controller_id": proj[2]}).status_code == 200
    assert c.get("/api/last-session-config").json()["name"] is None
    add_session(url, proj, None, [UART], [], 10.0, name="on USB")
    assert c.get("/api/last-session-config").json()["name"] is None
    add_session(url, proj, "soak", [PPK2], [], 10.0, name="soak", charge_c=0.0, config={"kind": "soak", "voltage_mv": 3000})
    add_session(url, proj, None, [UART], [], 10.0, name="on USB again")
    got = c.get("/api/last-session-config").json()
    assert (got["name"], got["config"]["voltage_mv"]) == ("soak", 3000)
    # the wake threshold and log speed are the ones that apply now, whatever that session had
    sql(url, "UPDATE sessions SET config = %s WHERE name = 'soak'",
        (Jsonb({"kind": "soak", "voltage_mv": 3000, "wake_threshold_a": 500e-6, "uart_baud": 9600, "auto_restore": False}),))
    look = lambda: [c.get("/api/last-session-config").json()["config"][k]  # noqa: E731
                    for k in ("wake_threshold_ua", "uart_baud", "voltage_mv", "auto_restore")]
    assert look() == [5000, 115200, 3000, False]
    sql(url, "UPDATE revisions SET overrides = %s", (Jsonb({"wake_threshold_ua": 800.0, "log_baud": 57600}),))
    assert look() == [800, 57600, 3000, False]
    sql(url, "UPDATE controllers SET overrides = %s", (Jsonb({"wake_threshold_ua": 70.0, "streams": {"uart": {"baud": 38400}}}),))
    assert look() == [70, 38400, 3000, False]
    sql(url, "UPDATE settings SET value = '{}' WHERE key = 'bench'")
    assert c.get("/api/last-session-config").json()["name"] == "soak"


@needs_db
def test_starting_one_says_which_buses_it_stores(node, monkeypatch):
    c, cap, url, proj = node
    c.put("/api/bench", json={"controller_id": proj[2]})
    cap.session_id = add_session(url, proj, None, [UART], [], 1.0)

    async def buses():
        return [{"id": "analyzer:i2c", "label": "I2C"}]
    monkeypatch.setattr(main, "recorded_buses", buses)
    assert c.post("/api/sessions", json={"name": "t", "without_current": True, "buses": [{"id": "x", "label": "made up"}]}).status_code == 200
    import json
    body = json.loads([b for m, p, b in cap.calls if (m, p) == ("POST", "/sessions")][-1])
    assert body == {"name": "t", "without_current": True, "buses": [{"id": "analyzer:i2c", "label": "I2C"}]}
    c.post("/api/device/sessions/save-buffer", json={"name": "s", "start_idx": 0, "end_idx": 1, "without_current": True})
    assert json.loads(cap.calls[-1][2] if cap.calls[-1][1] == "/sessions/save-buffer" else
                      [b for m, p, b in cap.calls if p == "/sessions/save-buffer"][-1])["without_current"] is True


@needs_db
def test_the_live_cycles(node, monkeypatch):
    c, _cap, _url, proj = node
    c.put("/api/bench", json={"controller_id": proj[2]})
    lines = [{"seq": i, "sample_idx": round((1000 + t) * 1e5), "text": x} for i, (t, x) in enumerate(sorted(LOG)[:-2])]
    st = {"main_log": "uart", "sources": {"uart": {"lines": len(lines)}}, "buffer": {"start_idx": 106_000_000, "end_idx": 133_500_000}}

    async def get(path, **kw):
        return st if path == "/status" else lines if path == "/sources/uart/lines" else None
    monkeypatch.setattr(main, "capture_get", get)
    r = c.get("/api/live/cycles").json()
    assert [x["t"] for x in r["cycles"]] == [1060, 1120, 1130, 1180, 1240, 1300]  # what's still in the buffer
    assert r["last_cycle_s"] == pytest.approx(60) and not r["cycles"][-1]["closed"] and r["cycles"][-1]["end_t"] == 1335
    assert [p[0] for p in r["cycles"][0]["phases"]] == [0, 1, 2] and r["cycles"][0]["wake"] == "Timer"
    assert [x["name"] for x in r["rules"]] == ["Boot", "WiFi", "Sleep"] and r["lines_per_min"] == sum(1 for x in lines if x["sample_idx"] >= 127_500_000)
    st["main_log"] = None
    r = c.get("/api/live/cycles").json()
    assert (r["cycles"], r["last_cycle_s"], r["lines_per_min"]) == ([], None, 0)
    monkeypatch.setattr(main, "bench_id", lambda: asyncio.sleep(0))  # nothing on the bench: no rules
    assert c.get("/api/live/cycles").json()["profile"] is None
