"""Bus messages in their own table, the counts that are kept, and deleting a session in the background: on a real
database (TEST_DATABASE_URL, like test_scratch.py)."""

import asyncio
import time
from datetime import datetime, timedelta, timezone
from importlib import resources

import psycopg
import pytest
from psycopg.types.json import Jsonb

from api import main
from api.removal import Removal
from test_scratch import api, db_url, new_session, pytestmark, sql  # noqa: F401 (fixtures)

T0 = datetime(2026, 1, 1, 10, 30, tzinfo=timezone.utc)
MSG = {"label": "0x44 R6", "addr": 0x44, "parts": [{"rw": "R", "addr": 0x44, "bytes": [1, 2, 3]}], "nack": False}


def recording(url, name="bus", hours=2.0, every_s=0.0, n=0, start=T0):
    """A session as capture writes one: summaries, a log, events and n messages every every_s seconds."""
    # The data is dated in the past, so TimescaleDB's compression job would compress it at any moment: it races the
    # tests' own compress_chunk ("already compressed") and deadlocks with the background delete. The tests compress
    # what they need themselves.
    sql(url, "SELECT alter_job(job_id, scheduled => false) FROM timescaledb_information.jobs WHERE proc_name = 'policy_compression'")
    sid = sql(url, "INSERT INTO sessions (name, kind, status, started_at, stopped_at, n_samples, config) VALUES "
                   "(%s, 'soak', 'stopped', %s, %s, %s, '{\"main_log\": \"uart\"}') RETURNING id",
              (name, start, start + timedelta(hours=hours), int(hours * 3600 * 1e5)))[0]["id"]
    sql(url, "INSERT INTO rollup_10ms (session_id, ts, i_min, i_max, i_sum, n) SELECT %s, %s + make_interval(secs => k), 0, 1, 1, 1000 "
             "FROM generate_series(0, %s) k", (sid, start, int(hours * 3600) - 1))
    sql(url, "INSERT INTO log_lines (session_id, source, ts, sample_idx, wall, text) SELECT %s, 'uart', %s + make_interval(secs => k), "
             "k * 100000, %s, 'line' FROM generate_series(0, 99) k", (sid, start, start))
    sql(url, "INSERT INTO events (session_id, kind, start_idx, end_idx, ts, data, module) VALUES (%s, 'wake', 1, 2, %s, '{}', NULL), "
             "(%s, 'bus_window', 0, 400000, %s, '{\"messages\": 5}', 'analyzer:1'), "
             "(%s, 'bus_window', 400000, 500000, %s, '{\"missed\": \"unplugged\"}', 'analyzer:1')", (sid, start) * 3)
    if n:
        sql(url, "INSERT INTO bus_messages (session_id, ts, module, kind, start_idx, end_idx, data) SELECT %s, "
                 "%s + k * 10 * %s * interval '1 microsecond', 'analyzer:1', 'i2c', k * %s, k * %s + 30, %s FROM generate_series(0::bigint, %s - 1) k",
            (sid, start, int(every_s * 1e5), int(every_s * 1e5), int(every_s * 1e5), Jsonb(MSG), n))
    sql(url, "INSERT INTO event_counts VALUES (%s, '', 'wake', 1, 0), (%s, 'analyzer', 'bus_window', 2, 1), (%s, 'analyzer', 'i2c', %s, 0)",
        (sid, sid, sid, n))
    return sid


def rows_of(url, sid):
    return {t: sql(url, f"SELECT count(*) AS n FROM {t} WHERE session_id = %s", (sid,))[0]["n"]
            for t in ("bus_messages", "rollup_10ms", "log_lines", "events", "raw_segments", "event_counts")}


def gone(url, sid, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not sql(url, "SELECT 1 FROM removed_sessions WHERE session_id = %s", (sid,)):
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def analyzer(monkeypatch):
    """The bus kinds come from the modules' provides (its container isn't there in a test)."""
    async def bus_sources():
        return ["analyzer"], ["i2c", "spi", "uart"]
    monkeypatch.setattr(main, "bus_sources", bus_sources)


def test_022_on_a_database_with_recordings(db_url, monkeypatch):
    """Nothing is lost or counted differently; the old messages stay where they are until they're moved."""
    from api import migrate as mig
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    class Until:
        def __init__(self, last):
            self.last = last

        def files(self, _pkg):
            class Dir:
                def iterdir(_s):
                    return [f for f in resources.files("api.migrations").iterdir() if f.name.endswith(".sql") and f.name < self.last]
            return Dir()

    async def run():
        pool = AsyncConnectionPool(db_url, open=False, kwargs={"row_factory": dict_row, "autocommit": True})
        await pool.open(wait=True)
        try:
            monkeypatch.setattr(mig, "resources", Until("022"))
            await mig.migrate(pool)
            sid = new_session(db_url)
            for kind, module, data in (("wake", None, {}), ("wake", None, {}), ("i2c", "analyzer:1", MSG), ("i2c", "analyzer:2", MSG),
                                       ("uart", "analyzer:1", {"text": "x"}), ("bus_window", "analyzer:1", {"messages": 2}),
                                       ("bus_window", "analyzer:1", {"missed": "unplugged"})):
                sql(db_url, "INSERT INTO events (session_id, kind, start_idx, ts, data, module) VALUES (%s, %s, 5, now(), %s, %s)",
                    (sid, kind, Jsonb(data), module))
            before = sql(db_url, "SELECT * FROM events ORDER BY id")
            empty = new_session(db_url)
            monkeypatch.setattr(mig, "resources", Until("999"))
            await mig.migrate(pool)
            assert sql(db_url, "SELECT * FROM events ORDER BY id") == before
            got = sql(db_url, "SELECT module, kind, n, missed FROM event_counts WHERE session_id = %s ORDER BY 1, 2", (sid,))
            assert [tuple(r.values()) for r in got] == [("", "wake", 2, 0), ("analyzer", "bus_window", 2, 1), ("analyzer", "i2c", 2, 0),
                                                        ("analyzer", "uart", 1, 0)]
            assert not sql(db_url, "SELECT 1 FROM event_counts WHERE session_id = %s", (empty,))
            assert sql(db_url, "SELECT count(*) AS n FROM sessions")[0]["n"] == 2
            jobs = sql(db_url, "SELECT config FROM timescaledb_information.jobs WHERE hypertable_name = 'bus_messages'")
            assert len(jobs) == 1 and jobs[0]["config"]["compress_after"] == "00:10:00"
        finally:
            await pool.close()
    asyncio.run(run())


def test_counts_and_messages_on_the_pages(api, analyzer):
    c, _cap, url = api
    sid = recording(url, n=1000, every_s=0.5)
    (s,) = [x for x in c.get("/api/sessions").json() if x["id"] == sid]
    assert s["modules"] == {"analyzer": {"messages": 1000, "windows": 1, "missed": 1}} and s["wakes"] == 1
    d = c.get(f"/api/sessions/{sid}").json()
    assert d["events"] == {"wake": 1, "bus_window": 2, "i2c": 1000} and d["modules"] == s["modules"]
    # exact: every message has the index and the time it was stored with; a range is [a, b)
    b = c.get(f"/api/sessions/{sid}/bus", params={"start_s": 10, "end_s": 20}).json()
    assert [m["start_idx"] for m in b["messages"]] == [k * 50_000 for k in range(20, 40)] and not b["more"]
    assert b["messages"][0]["end_idx"] == 20 * 50_000 + 30 and b["messages"][0]["data"] == MSG
    b = c.get(f"/api/sessions/{sid}/bus", params={"limit": 10}).json()
    assert b["more"] and [m["seq"] for m in b["messages"]] == list(range(10)) and b["windows"][1]["missed"] == "unplugged"
    assert c.get(f"/api/sessions/{sid}/bus/named", params={"start_s": 10, "end_s": 20}).json()["messages"]
    assert [e["kind"] for e in c.get(f"/api/sessions/{sid}/events").json()] == ["wake"]
    # the same after its chunk was compressed, and with messages that came in later
    sql(url, "SELECT compress_chunk(c, if_not_compressed => true) FROM show_chunks('bus_messages') c")
    sql(url, "INSERT INTO bus_messages VALUES (%s, %s, 'analyzer:1', 'spi', 1025000, 1025010, '{}')", (sid, T0 + timedelta(seconds=10.25)))
    b = c.get(f"/api/sessions/{sid}/bus", params={"start_s": 10, "end_s": 11}).json()
    assert [(m["kind"], m["start_idx"]) for m in b["messages"]] == [("i2c", 1_000_000), ("spi", 1_025_000), ("i2c", 1_050_000)]


def test_a_session_with_its_messages_still_in_events(api, analyzer):
    """From before 022, not moved yet: its counts are right and no page breaks, the messages themselves aren't shown."""
    c, _cap, url = api
    sid = recording(url)
    sql(url, "INSERT INTO events (session_id, kind, start_idx, ts, data, module) SELECT %s, 'i2c', k, %s, %s, 'analyzer:1' "
             "FROM generate_series(1, 500) k", (sid, T0, Jsonb(MSG)))
    sql(url, "UPDATE event_counts SET n = 500 WHERE session_id = %s AND kind = 'i2c'", (sid,))
    assert c.get(f"/api/sessions/{sid}").json()["modules"]["analyzer"]["messages"] == 500
    for path in ("", "/bus", "/bus/named", "/events", "/phases", "/lines"):
        assert c.get(f"/api/sessions/{sid}{path}").status_code == 200, path
    assert c.get("/api/sessions").status_code == 200
    assert c.delete(f"/api/sessions/{sid}").status_code == 200 and gone(url, sid) and not any(rows_of(url, sid).values())


def test_a_deleted_session_is_gone_at_once_and_its_data_soon(api, analyzer, tmp_path, monkeypatch):
    c, _cap, url = api
    monkeypatch.setattr(main.removal, "data_dir", tmp_path)
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    keep, sid = recording(url, "keep", n=2000, every_s=0.5), recording(url, "away", n=2000, every_s=0.5)  # in the same chunks
    sql(url, "INSERT INTO raw_segments (session_id, kind, start_idx, n_samples, path, bytes) VALUES (%s, 'event', 0, 1, 'x', 1)", (sid,))
    for s in (keep, sid):
        (tmp_path / "sessions" / str(s)).mkdir(parents=True)
        (tmp_path / "sessions" / str(s) / "a.parquet").write_bytes(b"x")
    before = rows_of(url, keep)
    assert c.delete(f"/api/sessions/{sid}").json() == {"deleted": sid}
    for path in ("", "/bus", "/events", "/trace", "/stats", "/phases"):
        assert c.get(f"/api/sessions/{sid}{path}").status_code == 404
    assert [x["id"] for x in c.get("/api/sessions").json()] == [keep]
    assert [x["id"] for x in c.get("/api/storage").json()["sessions"]] == [keep]
    assert gone(url, sid) and c.get("/api/storage").json()["removing"] == 0
    assert not any(rows_of(url, sid).values()) and not (tmp_path / "sessions" / str(sid)).exists()
    assert rows_of(url, keep) == before and (tmp_path / "sessions" / str(keep) / "a.parquet").exists()
    assert c.delete(f"/api/sessions/{sid}").status_code == 404
    assert c.delete(f"/api/sessions/{new_session(url, status='running')}").status_code == 409


def test_a_restart_in_the_middle_goes_on_with_it(api, tmp_path, monkeypatch):
    c, _cap, url = api
    monkeypatch.setattr(main.removal, "data_dir", tmp_path)
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    sid = recording(url, hours=50, n=5000, every_s=30.0)  # more than two days: several steps per table
    (tmp_path / "sessions" / str(sid)).mkdir(parents=True)
    calls, real = [], Removal._delete

    async def killed(self, table, s, a, b):
        if len(calls) == 4:  # two steps into the summaries
            raise psycopg.OperationalError("the database went away")
        calls.append(table)
        await real(self, table, s, a, b)
    monkeypatch.setattr(Removal, "_delete", killed)
    assert c.delete(f"/api/sessions/{sid}").status_code == 200
    end = time.monotonic() + 10
    while len(calls) < 4 and time.monotonic() < end:
        time.sleep(0.02)
    time.sleep(0.2)
    left = rows_of(url, sid)
    assert left["bus_messages"] == 0 and left["rollup_10ms"] > 0 and left["events"] > 0  # half of it is gone
    assert c.get("/api/storage").json()["removing"] == 1 and c.get("/api/sessions").json() == []
    assert (tmp_path / "sessions" / str(sid)).exists()
    # a new api process: it goes on by itself
    monkeypatch.setattr(Removal, "_delete", real)

    async def restarted():
        from psycopg.rows import dict_row
        from psycopg_pool import AsyncConnectionPool
        async with AsyncConnectionPool(url, kwargs={"row_factory": dict_row, "autocommit": True}) as pool:
            r = Removal(lambda: pool, tmp_path)
            assert await r.work() and await r.waiting() == 0
            assert await r.work()  # nothing left to do
    asyncio.run(restarted())
    assert not any(rows_of(url, sid).values()) and not (tmp_path / "sessions" / str(sid)).exists()


def test_files_that_cant_go_keep_it_waiting_but_not_the_others(api, tmp_path, monkeypatch):
    c, _cap, url = api
    monkeypatch.setattr(main.removal, "data_dir", tmp_path)
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    import api.removal as rm
    stuck, other = recording(url, "stuck"), recording(url, "other")
    for s in (stuck, other):
        (tmp_path / "sessions" / str(s)).mkdir(parents=True)
    real = rm.shutil.rmtree

    def rmtree(p, *a, **kw):
        if p.name == str(stuck):
            raise PermissionError("not yours")
        real(p, *a, **kw)
    monkeypatch.setattr(rm.shutil, "rmtree", rmtree)
    for s in (stuck, other):
        assert c.delete(f"/api/sessions/{s}").status_code == 200
    assert gone(url, other) and c.get("/api/storage").json()["removing"] == 1
    assert not (tmp_path / "sessions" / str(other)).exists()


def test_deleting_a_project_with_its_sessions(api):
    c, _cap, url = api
    p = c.post("/api/projects", json={"name": "Gone"}).json()
    sids = [recording(url, f"s{k}") for k in range(3)]
    sql(url, "UPDATE sessions SET project_id = %s WHERE id = ANY(%s)", (p["id"], sids))
    assert c.delete(f"/api/projects/{p['id']}?sessions=delete").json()["sessions_deleted"] == 3
    assert c.get("/api/sessions").json() == [] and all(gone(url, s) for s in sids)


def test_a_large_number_of_messages(api, analyzer):
    """300,000 over three hours, two of them compressed: pages are quick, and deleting answers at once."""
    c, _cap, url = api
    sid = recording(url, hours=3, n=300_000, every_s=0.036)
    sql(url, "SELECT compress_chunk(c, if_not_compressed => true) FROM show_chunks('bus_messages', older_than => %s::timestamptz) c", (T0 + timedelta(hours=2),))
    sql(url, "ANALYZE bus_messages")

    def timed(path, **params):
        t = time.monotonic()
        r = c.get(path, params=params)
        assert r.status_code == 200
        return r.json(), time.monotonic() - t
    _, t_list = timed("/api/sessions")
    d, t_one = timed(f"/api/sessions/{sid}")
    b, t_bus = timed(f"/api/sessions/{sid}/bus", start_s=9000, end_s=9036)
    first, t_first = timed(f"/api/sessions/{sid}/bus")
    assert d["modules"]["analyzer"]["messages"] == 300_000 and len(b["messages"]) == 1000 and len(first["messages"]) == 20000
    assert max(t_list, t_one) < 1 and t_bus < 2 and t_first < 5, (t_list, t_one, t_bus, t_first)
    t = time.monotonic()
    assert c.delete(f"/api/sessions/{sid}").status_code == 200
    assert time.monotonic() - t < 2
    assert c.get("/api/sessions").json() == [] and gone(url, sid, 60) and not any(rows_of(url, sid).values())


def test_a_log_gap_counts_as_missing_in_a_session_without_current(api):
    """Its cycles come from the log alone: one with lines missing isn't complete (another log's gap doesn't matter)."""
    c, _cap, url = api
    sid = recording(url, hours=0.1)
    sql(url, "UPDATE sessions SET signals = '[{\"kind\": \"serial\", \"id\": \"uart\", \"label\": \"UART\"}]', charge_c = NULL WHERE id = %s", (sid,))
    for a, source in ((10, "usb"), (20, "uart")):
        sql(url, "INSERT INTO events (session_id, kind, start_idx, end_idx, ts, data) VALUES (%s, 'log_gap', %s, %s, %s, %s)",
            (sid, a * 100_000, (a + 5) * 100_000, T0 + timedelta(seconds=a), Jsonb({"source": source, "label": "x", "reason": "away"})))
    from types import SimpleNamespace
    ph = SimpleNamespace(t=8.0, end_t=28.0, coverage=None, charge_c=1, mean_a=1, peak_a=1, switched=False, usable=True)
    cyc = SimpleNamespace(phases=[ph], closed=True)

    async def run():
        from psycopg.rows import dict_row
        from psycopg_pool import AsyncConnectionPool
        async with AsyncConnectionPool(url, kwargs={"row_factory": dict_row, "autocommit": True}) as pool:
            old, main.pool = main.pool, pool
            try:
                await main.measure_phases(await main.get_session(sid), [cyc])
            finally:
                main.pool = old
    asyncio.run(run())
    assert ph.coverage == pytest.approx(0.75)
    ev = c.get(f"/api/sessions/{sid}/events", params={"kind": "log_gap"}).json()
    assert [(round(e["t"], 6), round(e["end_t"], 6), e["data"]["source"]) for e in ev] == [(10, 15, "usb"), (20, 25, "uart")]


def test_an_agent_asks_and_a_person_deletes(api, tmp_path, monkeypatch):
    c, _cap, url = api
    monkeypatch.setattr(main.removal, "data_dir", tmp_path)
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    monkeypatch.setattr(main, "deletions", main.Deletions())
    a, b, keep, rec = recording(url, "a"), recording(url, "b"), recording(url, "keep"), new_session(url, "now", status="running")
    for s, n in ((a, 3000), (b, 500), (keep, 10)):
        (tmp_path / "sessions" / str(s) / "raw").mkdir(parents=True)
        (tmp_path / "sessions" / str(s) / "raw" / "a.parquet").write_bytes(b"x" * n)
    who = {"session": "agent-session-1", "client": "claude-code 2.1", "host": "this machine"}
    agent = {"x-pst-client": "mcp"}

    def ask(*ids):
        return c.post("/api/agents/deletions", json={**who, "session_ids": list(ids)}, headers=agent)
    assert ask(a).status_code == 403  # off until switched on, and never by an agent
    assert c.put("/api/mcp", json={"delete": True}, headers=agent).status_code == 403
    assert c.put("/api/mcp", json={"delete": True}).json()["delete"] is True
    assert c.get("/api/mcp/auth").json()["delete"] is True and c.get("/api/mcp/auth").json()["hardware"] is False
    r = ask(rec, 9999)
    assert r.status_code == 409 and f"#{rec} now: it's still recording" in r.json()["detail"] and "#9999: no such session" in r.json()["detail"]

    # no: everything stays
    q = ask(a, keep).json()
    assert c.get("/api/agents").json()["deletions"][0]["id"] == q["id"]
    assert ask(b).status_code == 409  # one list at a time
    assert c.post(f"/api/agents/deletions/{q['id']}/answer", json={"allow": True}, headers=agent).status_code == 403
    assert c.delete(f"/api/sessions/{a}", headers=agent).status_code == 403
    assert c.post(f"/api/agents/deletions/{q['id']}/answer", json={"allow": False}).json()["status"] == "denied"
    assert {x["id"] for x in c.get("/api/sessions").json()} == {a, b, keep, rec}

    # yes: that list, without the one that records, or that started or went meanwhile
    q = ask(a, rec, b, a, keep).json()
    assert [(s["id"], s["name"], s["bytes"]) for s in q["sessions"]] == [(a, "a", 3000), (b, "b", 500), (keep, "keep", 10)]
    assert [x["id"] for x in q["refused"]] == [rec]
    sql(url, "UPDATE sessions SET status = 'stopped' WHERE id = %s", (rec,))  # one at a time can run
    sql(url, "UPDATE sessions SET status = 'running' WHERE id = %s", (keep,))
    d = c.post(f"/api/agents/deletions/{q['id']}/answer", json={"allow": True}).json()
    assert d["status"] == "done" and [x["id"] for x in d["deleted"]] == [a, b] and d["freed_bytes"] == 3500
    assert [x["id"] for x in d["refused"]] == [rec, keep]
    assert c.post(f"/api/agents/deletions/{q['id']}/answer", json={"allow": True}).status_code == 409
    assert gone(url, a) and gone(url, b) and not (tmp_path / "sessions" / str(a)).exists()
    assert c.get(f"/api/agents/deletions/{q['id']}").json()["removing"] == 0
    assert {x["id"] for x in c.get("/api/sessions").json()} == {keep, rec}
    log = c.get("/api/agents/actions").json()
    assert [(x["tool"], x["result"]) for x in log] == [("delete_sessions", "ok"), ("delete_sessions", "denied")]
    assert f"#{a} a, #{b} b" in log[0]["detail"]

    # switched off while it waits: too late to say yes
    sql(url, "UPDATE sessions SET status = 'stopped' WHERE id = %s", (keep,))
    q = ask(keep).json()
    c.put("/api/mcp", json={"delete": False})
    assert c.post(f"/api/agents/deletions/{q['id']}/answer", json={"allow": True}).status_code == 409
    assert c.get(f"/api/sessions/{keep}").status_code == 200
