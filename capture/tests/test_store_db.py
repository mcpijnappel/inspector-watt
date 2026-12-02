"""What capture writes into the real database: bus messages in their own table, the counts that are kept with them, a
session that's deleted meanwhile. Needs TEST_DATABASE_URL (a TimescaleDB server) and MIGRATIONS (the api's migrations,
api/src/api/migrations, which make the schema); CI's migrations job gives both."""

import os
import pickle
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row

from capture import hostclock, store
from capture.config import Config
from capture.recorder import SessionConfig, new_batch
from capture.service import CaptureService
from capture.sessions import SessionManager
from capture.store import COPY_ROWS, Store, StoreUnavailable
from test_timeline import until

URL, MIGRATIONS = os.environ.get("TEST_DATABASE_URL"), os.environ.get("MIGRATIONS")
pytestmark = pytest.mark.skipif(not (URL and MIGRATIONS), reason="needs TEST_DATABASE_URL and MIGRATIONS")
T0 = datetime(2026, 1, 1, 10, 30, tzinfo=timezone.utc)
MSG = {"label": "0x44 R2 \t\\ \"é\"\n", "addr": 0x44, "parts": [{"rw": "R", "addr": 0x44, "bytes": [1, 2]}], "nack": False}


@pytest.fixture
def db():
    name = f"store_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"CREATE DATABASE {name}")
    url = URL.rsplit("/", 1)[0] + "/" + name
    with psycopg.connect(url, autocommit=True) as c:
        for f in sorted(Path(MIGRATIONS).glob("*.sql")):
            with c.transaction():
                c.execute(f.read_text())
    yield url
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"DROP DATABASE {name} WITH (FORCE)")


def sql(url, q, p=None):
    with psycopg.connect(url, autocommit=True, row_factory=dict_row) as c:
        cur = c.execute(q, p)
        return cur.fetchall() if cur.description else None


def ev(kind, idx, module="analyzer:1", data=None, end=30):
    return {"kind": kind, "start_idx": idx, "end_idx": None if end is None else idx + end, "ts": T0 + timedelta(microseconds=idx * 10),
            "end_ts": None, "peak_a": None, "mean_a": None, "charge_c": None, "data": data or {}, "module": module}


def batch(*events):
    return {**new_batch(), "events": list(events)}


def counts(url, sid):
    return {(r["module"], r["kind"]): (r["n"], r["missed"]) for r in sql(url, "SELECT * FROM event_counts WHERE session_id = %s", (sid,))}


def counted(url, sid):
    """The same, really counted."""
    out = {}
    for t in ("events", "bus_messages"):
        missed = "count(*) FILTER (WHERE kind = 'bus_window' AND data ? 'missed')"
        for r in sql(url, f"SELECT coalesce(split_part(module, ':', 1), '') AS m, kind, count(*) AS n, {missed} AS x FROM {t} "
                          "WHERE session_id = %s GROUP BY 1, 2", (sid,)):
            out[r["m"], r["kind"]] = (r["n"], r["x"])
    return out


def test_a_batch_goes_where_it_belongs(db):
    st = Store(db)
    sid = st.create_session("t", "soak", T0, {}, "", [])
    assert st.write_batch(sid, batch(ev("i2c", 12_345_678_901, data=MSG), ev("uart", 5, end=None), ev("bus_window", 0),
                                     ev("bus_window", 9, data={"missed": "x"}), ev("wake", 1, None), ev("i2c", 7, None))) is True
    rows = sql(db, "SELECT * FROM bus_messages ORDER BY start_idx")
    assert [(r["kind"], r["start_idx"], r["end_idx"], r["data"], r["module"]) for r in rows] == [
        ("uart", 5, None, {}, "analyzer:1"), ("i2c", 12_345_678_901, 12_345_678_931, MSG, "analyzer:1")]
    assert rows[1]["ts"] == T0 + timedelta(microseconds=123_456_789_010)  # exact, also far into a long recording
    assert [r["kind"] for r in sql(db, "SELECT kind FROM events ORDER BY id")] == ["bus_window", "bus_window", "wake", "i2c"]
    assert st.write_batch(sid, batch(ev("i2c", 99), ev("wake", 2, None))) is True
    assert counts(db, sid) == counted(db, sid) == {("analyzer", "i2c"): (2, 0), ("analyzer", "uart"): (1, 0), ("analyzer", "bus_window"): (2, 1),
                                                   ("", "wake"): (2, 0), ("", "i2c"): (1, 0)}


def test_a_large_number_of_messages(db):
    st = Store(db)
    sid = st.create_session("t", "soak", T0, {}, "", [])
    n = COPY_ROWS * 2 + 7
    t = time.monotonic()
    st.write_batch(sid, batch(*(ev("i2c", k * 160, data=MSG) for k in range(n))))
    assert time.monotonic() - t < 15  # an hour of the worst bus seen is 50 of these
    assert counts(db, sid) == counted(db, sid) == {("analyzer", "i2c"): (n, 0)}
    r = sql(db, "SELECT min(start_idx) AS a, max(start_idx) AS b, count(DISTINCT start_idx) AS d FROM bus_messages")[0]
    assert r == {"a": 0, "b": (n - 1) * 160, "d": n}


def test_nothing_of_a_batch_that_fails_is_counted(db):
    st = Store(db)
    sid = st.create_session("t", "soak", T0, {}, "", [])
    st.write_batch(sid, batch(ev("i2c", 1)))
    with pytest.raises(Exception):
        st.write_batch(sid, batch(ev("i2c", 2), {k: v for k, v in ev("i2c", 3).items() if k != "ts"}))
    assert counts(db, sid) == counted(db, sid) == {("analyzer", "i2c"): (1, 0)}


# rows the database will never take --------------------------------------------------------------------------------
def line(sid, idx, text, source="uart"):
    ts = T0 + timedelta(microseconds=idx * 10)
    return (sid, source, ts, idx, ts, text)


def rollup(sid, k, i_max=2e-3):
    return (sid, T0 + timedelta(milliseconds=10 * k), 1e-6, i_max, 1.5, 1000, 0)


def test_a_nul_in_a_line_costs_that_line_only(db, caplog):
    st = Store(db)
    sid = st.create_session("t", "soak", T0, {}, "", [])
    b = {**batch(ev("wake", 1, None), ev("i2c", 5, data=MSG)), "rollups": [rollup(sid, k) for k in range(5)],
         "lines": [line(sid, 100, "one"), line(sid, 200, "a\0b"), line(sid, 300, "\ud800"), line(sid, 400, "\0", "usb"), line(sid, 500, "five")],
         "segments": [{"kind": "event", "start_idx": 0, "n_samples": 10, "path": "a", "bytes": 1}], "progress": (5000, 0.5, 0.05), "clock": [[0, 1.5]]}
    assert st.write_batch(sid, b) is True
    assert [r["text"] for r in sql(db, "SELECT text FROM log_lines ORDER BY sample_idx")] == ["one", "five"]
    for t, n in (("rollup_10ms", 5), ("raw_segments", 1), ("bus_messages", 1)):
        assert sql(db, f"SELECT count(*) AS n FROM {t}")[0]["n"] == n
    s = sql(db, "SELECT n_samples, clock_points FROM sessions")[0]
    assert s == {"n_samples": 5000, "clock_points": [[0, 1.5]]}
    marks = sql(db, "SELECT * FROM events WHERE kind = 'log_gap' ORDER BY start_idx")
    assert [(m["start_idx"], m["end_idx"], m["data"]["source"]) for m in marks] == [(200, 301, "uart"), (400, 401, "usb")]
    nul = "PostgreSQL text fields cannot contain NUL (0x00) bytes"
    assert [m["data"]["reason"] for m in marks] == [f"2 uart lines can't be stored: {nul}", f"1 usb line can't be stored: {nul}"]
    assert marks[0]["ts"] == T0 + timedelta(milliseconds=2) and marks[0]["module"] is None
    assert counts(db, sid) == counted(db, sid) == {("", "wake"): (1, 0), ("analyzer", "i2c"): (1, 0), ("", "log_gap"): (2, 0)}
    assert f"left out: 2 uart lines can't be stored: {nul}" in caplog.text
    assert st.write_batch(sid, {**batch(), "lines": [line(sid, 600, "on")]}) is True  # the connection is fine


@pytest.mark.parametrize("bad", [{"data": {"x": "\0"}}, {"data": {"x": ["\ud800"]}}, {"data": {"x": float("nan")}},
                                 {"data": {"x": object()}}, {"data": {"x": b"1"}}])
def test_events_and_bus_messages_jsonb_cant_hold(db, bad):
    st = Store(db)
    sid = st.create_session("t", "soak", T0, {}, "", [])
    assert st.write_batch(sid, batch(
        ev("wake", 1, None), {**ev("flash", 2, None), **bad}, ev("wake", 3, None),
        ev("i2c", 10), {**ev("i2c", 20), **bad}, {**ev("i2c", 30), **bad}, ev("i2c", 40), {**ev("spi", 50, end=None), **bad}))
    assert [r["start_idx"] for r in sql(db, "SELECT start_idx FROM bus_messages ORDER BY 1")] == [10, 40]
    rows = sql(db, "SELECT kind, start_idx, end_idx, module, data FROM events ORDER BY start_idx, id")
    assert [(r["kind"], r["start_idx"], r["end_idx"], r["module"]) for r in rows] == [
        ("wake", 1, 31, None), ("not_stored", 2, 32, None), ("wake", 3, 33, None),
        ("bus_window", 20, 60, "analyzer:1"), ("bus_window", 50, 51, "analyzer:1")]
    assert rows[1]["data"]["reason"].startswith("1 flash event can't be stored: ")
    w = rows[3]["data"]
    assert w["missed"].startswith("2 analyzer:1 bus messages can't be stored: ") and w["not_stored"] is True and w["messages"] == 0
    assert counts(db, sid) == counted(db, sid)
    assert counts(db, sid)["analyzer", "bus_window"] == (2, 2)


def test_other_rows_that_are_refused(db):
    st = Store(db)
    sid = st.create_session("t", "soak", T0, {}, "", [])
    huge = os.urandom(20_000).hex()  # doesn't fit in an index: an OperationalError, but not one that passes
    assert st.write_batch(sid, {
        **batch({**ev("wake", 1, None), "peak_a": 1e300}, ev("wake", 2, None), {**ev("i2c", 3), "start_idx": 2**70}, ev("i2c", 4),
                {**ev("i2c", 5), "ts": "not a time"}),
        "rollups": [rollup(sid, k, 1e300 if k in (3, 4) else 1.0) for k in range(8)],
        "lines": [line(sid, 1, "kept"), line(sid, 2, "x", huge)],
        "segments": [{"kind": k, "start_idx": 0, "n_samples": 10, "path": k, "bytes": 1} for k in ("event", "nonsense")],
        "progress": (2**70, 0.0, 0.0), "clock": [[0, float("nan")]]})
    for t, n in (("rollup_10ms", 6), ("log_lines", 1), ("bus_messages", 1), ("raw_segments", 1)):
        assert sql(db, f"SELECT count(*) AS n FROM {t}")[0]["n"] == n
    (g,) = sql(db, "SELECT start_idx, end_idx, data FROM events WHERE kind = 'gap'")
    assert (g["start_idx"], g["end_idx"]) == (3000, 5000) and g["data"]["reason"].startswith("2 summaries can't be stored: ")
    said = [r["data"]["reason"] for r in sql(db, "SELECT data FROM events WHERE kind = 'not_stored' ORDER BY id")]
    assert said[0].startswith("1 wake event can't") and said[1].startswith("1 raw data file can't")
    assert counts(db, sid) == counted(db, sid)


def test_many_refused_rows_in_a_large_batch(db):
    st = Store(db)
    sid = st.create_session("t", "soak", T0, {}, "", [])
    n = 20_000
    t = time.monotonic()
    st.write_batch(sid, {**batch(*(ev("i2c", k * 160, data={"x": "\0"} if k % 200 == 7 else MSG) for k in range(n))),
                         "lines": [line(sid, k, "\0" if k % 100 == 3 else "fine") for k in range(5000)]})
    assert time.monotonic() - t < 15
    assert sql(db, "SELECT count(*) AS n FROM bus_messages")[0]["n"] == n - 100
    assert sql(db, "SELECT count(*) AS n FROM log_lines")[0]["n"] == 4950
    assert counts(db, sid) == counted(db, sid)


def test_a_database_thats_away_is_not_a_refusal(db, monkeypatch):
    """Nothing is dropped, also when it goes away while the refused rows are being looked for, or isn't migrated yet."""
    st = Store(db)
    sid = st.create_session("t", "soak", T0, {}, "", [])
    b = {**batch(ev("wake", 1, None)), "lines": [line(sid, 1, "fine"), line(sid, 2, "\0")]}
    real = store._Write._put_each

    def away(self, rows, insert, at=0):
        sql(db, "SELECT pg_terminate_backend(%s)", (self.c.info.backend_pid,))
        return real(self, rows, insert, at)
    monkeypatch.setattr(store._Write, "_put_each", away)
    with pytest.raises(StoreUnavailable):
        st.write_batch(sid, b)
    monkeypatch.undo()
    assert not counted(db, sid) and not sql(db, "SELECT 1 FROM log_lines")
    sql(db, "ALTER TABLE log_lines RENAME TO later")
    with pytest.raises(StoreUnavailable):
        st.write_batch(sid, b)
    sql(db, "ALTER TABLE later RENAME TO log_lines")
    assert not counted(db, sid)
    assert st.write_batch(sid, b) is True
    assert [r["text"] for r in sql(db, "SELECT text FROM log_lines")] == ["fine"]


def test_a_session_s_name_and_notes(db):
    st = Store(db)
    st.create_session("a\0", "soak", T0, {"main_log": "\0"}, "\ud800", [{"kind": "bus", "id": "x", "label": "\0"}])
    s = sql(db, "SELECT name, notes, config, signals FROM sessions")[0]
    assert s == {"name": "a\ufffd", "notes": "\ufffd", "config": {"main_log": "\ufffd"}, "signals": [{"kind": "bus", "id": "x", "label": "\ufffd"}]}


def test_a_recording_goes_on_with_nuls_in_its_log(db, tmp_path):
    with Bench(db, tmp_path) as b:
        b.mgr.start_session("t", SessionConfig(), buses=[{"kind": "bus", "id": "analyzer:i2c", "label": "I2C"}])
        sid = b.mgr.active.id
        src = b.svc.sources["uart"]
        src._emit([(hostclock.now(), time.time(), b"x\0y\0\r\n")])
        has = lambda t: sql(db, "SELECT 1 FROM log_lines WHERE session_id = %s AND text = %s", (sid, t))
        until(lambda: has("x\ufffdy\ufffd"))
        # one that gets past that: only it is lost, and the recording says so
        src.log.add(time.time(), hostclock.now(), b.svc.ring.end, "z").text = "z\0"
        src.log.add(time.time(), hostclock.now(), b.svc.ring.end, "after")
        until(lambda: has("after"))
        assert b.mgr._thread.is_alive() and b.mgr.db_ok
        (g,) = sql(db, "SELECT data FROM events WHERE session_id = %s AND kind = 'log_gap'", (sid,))
        assert g["data"]["reason"].startswith("1 uart line can't be stored: ")
        assert b.mgr.status()["session"]["lag_s"] < 2
        assert b.mgr.stop_session() == {"stopped": sid}
    assert sql(db, "SELECT status FROM sessions")[0]["status"] == "stopped"
    assert not list((tmp_path / "spool").glob("*")) and counts(db, sid) == counted(db, sid)


def test_a_spool_file_with_a_nul_goes_in(db, tmp_path):
    st = Store(db)
    sid = st.create_session("t", "soak", T0, {}, "", [])
    st.finish_session(sid, "stopped", T0)
    with Bench(db, tmp_path) as b:
        b.mgr._spool(sid, {**batch(ev("wake", 1, None)), "lines": [line(sid, 1, "\0"), line(sid, 2, "fine")]})
        until(lambda: not list((tmp_path / "spool").glob("*.pkl")), 15)
        assert b.mgr._thread.is_alive()
    assert [r["text"] for r in sql(db, "SELECT text FROM log_lines")] == ["fine"]


def test_a_deleted_session_takes_nothing_more(db):
    st = Store(db)
    sid = st.create_session("t", "soak", T0, {}, "", [])
    st.write_batch(sid, batch(ev("i2c", 1)))
    sql(db, "DELETE FROM sessions WHERE id = %s", (sid,))
    assert st.write_batch(sid, {**batch(ev("i2c", 2), ev("wake", 2, None)), "progress": (100, 0.0, 0.0)}) is False
    assert sql(db, "SELECT count(*) AS n FROM bus_messages")[0]["n"] == 1 and not counts(db, sid)
    # deleted while a batch is being written: the delete waits, then it's all there for the removal to find
    sid = st.create_session("t2", "soak", T0, {}, "", [])
    t = threading.Thread(target=st.write_batch, args=(sid, batch(*(ev("i2c", k, data=MSG) for k in range(30_000)))))
    t.start()
    time.sleep(0.2)
    sql(db, "DELETE FROM sessions WHERE id = %s", (sid,))
    n = sql(db, "SELECT count(*) AS n FROM bus_messages WHERE session_id = %s", (sid,))[0]["n"]
    t.join()
    assert sql(db, "SELECT count(*) AS n FROM bus_messages WHERE session_id = %s", (sid,))[0]["n"] == n  # none after the delete


class Bench:
    """Capture without a meter, on the real database. down(): it can't be reached."""

    def __init__(self, url, tmp_path):
        self.svc = CaptureService(Config(ppk2_port="", uart_port="sim://", usb_port="", ring_seconds=20, data_dir=str(tmp_path)))
        self.svc.apply_streams({"uart": {"use": "main"}})
        self.store = Store(url)
        self.mgr = SessionManager(self.svc, self.store, tmp_path, 0)
        self.url, self.sent = url, 0

    def __enter__(self):
        self.svc.start()
        self.mgr.start()
        until(lambda: self.mgr._recovered)
        return self

    def __exit__(self, *exc):
        self.mgr.shutdown()
        self.svc.stop()

    def down(self, yes):
        self.store.dsn = "postgresql://nobody@127.0.0.1:1/none" if yes else self.url
        with self.store._lock:
            if self.store._conn is not None:
                self.store._conn.close()

    def post(self, n=50):
        a = self.svc.ring.end - 10_000
        for k in range(n):
            assert self.mgr.note_event("i2c", a + k * 10, a + k * 10 + 5, module="analyzer:1", **MSG)
        assert self.mgr.note_event("bus_window", a, a + 10_000, module="analyzer:1", messages=n)
        self.sent += n


def test_counts_survive_a_database_outage_a_restart_and_the_spool(db, tmp_path):
    with Bench(db, tmp_path) as b:
        b.mgr.start_session("t", SessionConfig(), buses=[{"kind": "bus", "id": "analyzer:i2c", "label": "I2C"}])
        sid = b.mgr.active.id
        time.sleep(0.6)
        b.post()
        until(lambda: counts(db, sid).get(("analyzer", "i2c")) == (50, 0))
        b.down(True)  # the database goes away for a moment
        b.post()
        time.sleep(1.2)
        assert not b.mgr.db_ok
        b.down(False)
        until(lambda: counts(db, sid).get(("analyzer", "i2c")) == (100, 0))
        b.down(True)  # and it's away while capture stops: what's left goes to the spool
        b.post()
        time.sleep(0.6)
    (spooled,) = (tmp_path / "spool").glob("*.pkl")
    assert sum(e["kind"] == "i2c" for e in pickle.loads(spooled.read_bytes())[1]["events"]) == 50
    with Bench(db, tmp_path) as b:  # the next capture: the recording goes on, the spool goes in
        until(lambda: b.mgr.active and b.mgr.active.id == sid)
        until(lambda: not list((tmp_path / "spool").glob("*.pkl")), 15)
        b.post()
        until(lambda: counts(db, sid).get(("analyzer", "i2c")) == (200, 0))
        b.mgr.stop_session()
        b.mgr.note_event("i2c", b.mgr._ended.stop_idx - 100, None, module="analyzer:1")  # decoded after the stop
        until(lambda: counts(db, sid).get(("analyzer", "i2c")) == (201, 0))
    assert counts(db, sid) == counted(db, sid) and counts(db, sid)["", "gap"][0] == 1


def test_save_from_live_counts_what_it_stored(db, tmp_path):
    with Bench(db, tmp_path) as b:
        until(lambda: b.svc.sources["uart"].log.last_seq >= 1)
        time.sleep(0.5)
        end = b.svc.ring.end
        src = b.svc.sources["uart"]
        src.log.add_gap(time.time(), 0.0, end - 50_000, end - 20_000, "the UART adapter was disconnected")
        sid = b.mgr.save_range("piece", end - 150_000, end, without_current=True)["saved"]
    assert counts(db, sid) == counted(db, sid) == {("", "log_gap"): (1, 0)}


def test_a_spool_file_of_a_session_that_was_deleted_goes(db, tmp_path):
    st = Store(db)
    sid = st.create_session("t", "soak", T0, {}, "", [])
    st.finish_session(sid, "stopped", T0)
    with Bench(db, tmp_path) as b:
        sql(db, "DELETE FROM sessions WHERE id = %s", (sid,))
        b.mgr._spool(sid, batch(ev("i2c", 1)))
        until(lambda: not list((tmp_path / "spool").glob("*.pkl")), 15)
        assert b.mgr._thread.is_alive()
    assert not counted(db, sid)


def test_a_store_that_cant_connect_says_so():
    with pytest.raises(StoreUnavailable):
        Store("postgresql://nobody@127.0.0.1:1/none").write_batch(1, new_batch())
