"""TimescaleDB access for the capture service (sessions + everything the recorder produces)."""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import storable
from .modules import is_bus_message
from .signals import has_current

log = logging.getLogger(__name__)

COPY_ROWS = 20_000  # bus messages per COPY: each stays well within the statement timeout


class StoreUnavailable(RuntimeError):
    pass


class Store:
    """One connection, serialized with a lock. Reconnects on the next call after a failure."""

    def __init__(self, dsn: str):
        self.dsn = dsn
        self._conn: psycopg.Connection | None = None
        self._lock = threading.Lock()

    def _connection(self) -> psycopg.Connection:
        if self._conn is None or self._conn.closed:
            try:
                # statement_timeout: a hanging query becomes an error (and a retry) instead of blocking recording
                self._conn = psycopg.connect(self.dsn, autocommit=True, row_factory=dict_row, connect_timeout=5,
                                             options="-c statement_timeout=15000")
            except psycopg.OperationalError as e:
                raise StoreUnavailable(f"database not reachable: {e}") from e
        return self._conn

    def _run(self, fn):
        with self._lock:
            try:
                return fn(self._connection())
            except (psycopg.OperationalError, psycopg.InterfaceError) as e:
                if self._conn is not None:
                    self._conn.close()
                self._conn = None
                raise StoreUnavailable(str(e)) from e
            except psycopg.Error as e:  # e.g. a table that the api's migrations still have to make
                raise StoreUnavailable(str(e)) from e

    def ping(self) -> bool:
        try:
            self._run(lambda c: c.execute("SELECT 1"))
            return True
        except StoreUnavailable:
            return False

    def active_board(self) -> dict | None:
        """The board on the bench as capture knows it: {id, name, max_mv} (its voltage limit), which the api keeps
        in settings.bench.device whenever it tells capture (capture knows nothing of projects). None: no board, or
        no limit known (the tracker's own applies). The table comes from the api's migrations, so this can fail
        until the api has started once."""
        return self._run(lambda c: c.execute(
            "SELECT (value->'device'->>'id')::bigint AS id, value->'device'->>'name' AS name, "
            "(value->'device'->>'max_mv')::int AS max_mv FROM settings "
            "WHERE key = 'bench' AND value->'device'->>'max_mv' IS NOT NULL").fetchone())

    def saved_settings(self) -> dict | None:
        """Capture settings saved by the api (settings.capture): they override the environment's defaults."""
        r = self._run(lambda c: c.execute("SELECT value FROM settings WHERE key = 'capture'").fetchone())
        return r["value"] if r else None

    # sessions --------------------------------------------------------------------------------------------
    def create_session(self, name: str, kind: str | None, started_at: datetime, config: dict, notes: str,
                       signals: list[dict]) -> int:
        """signals: what it records (signals.py). Without current its charge is empty, not 0."""
        def q(c):
            return c.execute(
                "INSERT INTO sessions (name, kind, started_at, config, notes, signals, charge_c) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (storable.text(name), kind, started_at, Jsonb(storable.data(config)), storable.text(notes),
                 Jsonb(storable.data(signals)), 0.0 if has_current(signals) else None)).fetchone()["id"]
        return self._run(q)

    def running_session(self) -> dict | None:
        return self._run(lambda c: c.execute("SELECT * FROM sessions WHERE status = 'running'").fetchone())

    def finish_session(self, session_id: int, status: str, stopped_at: datetime) -> None:
        self._run(lambda c: c.execute(
            "UPDATE sessions SET status = %s, stopped_at = %s WHERE id = %s", (status, stopped_at, session_id)))

    def buffer_segments_before(self, session_id: int, idx: int) -> list[dict]:
        return self._run(lambda c: c.execute(
            "SELECT id, path FROM raw_segments WHERE session_id = %s AND kind = 'buffer' AND start_idx + n_samples <= %s",
            (session_id, idx)).fetchall())

    def delete_segments(self, ids: list[int]) -> None:
        self._run(lambda c: c.execute("DELETE FROM raw_segments WHERE id = ANY(%s)", (ids,)))

    # recorder output -------------------------------------------------------------------------------------
    def write_batch(self, session_id: int, batch: dict) -> bool:
        """Write everything the recorder produced in one transaction (all or nothing, so retries are safe). Rows the
        database will never take don't hold up the rest: they're left out, which is logged and marked in the recording.
        False: the session was deleted meanwhile, nothing is written."""
        def q(c: psycopg.Connection):
            try:
                return _Write(c, session_id).batch(batch)
            except Exception as e:
                if not never_accepted(e):
                    raise
                log.error("session %d: the database refuses a batch, storing what it takes of it: %s", session_id, _why(e))
            w = _Write(c, session_id, each=True)
            kept = w.batch(batch)
            for what in w.left_out:
                log.error("session %d: left out: %s", session_id, what)
            return kept
        return self._run(q)


def never_accepted(e: Exception) -> bool:
    """The database refuses what's written, and always will (not one that's away, busy, full or not migrated yet)."""
    if isinstance(e, psycopg.Error):  # class 54: too large
        return isinstance(e, (psycopg.DataError, psycopg.IntegrityError)) or (e.sqlstate or "").startswith("54")
    return isinstance(e, (ValueError, TypeError, OverflowError))  # it can't even be sent


def _why(e: Exception) -> str:
    said = e.diag.message_primary if isinstance(e, psycopg.Error) else None
    return storable.text((said or str(e)).partition("\n")[0])[:200]


def _event_row(ev: dict) -> tuple:
    return ev["ts"], ev["start_idx"], ev["end_idx"]


class _Write:
    """One batch, in one transaction. each: rows that are refused are left out, and don't fail the batch."""

    def __init__(self, c: psycopg.Connection, session_id: int, each: bool = False):
        self.c = c
        self.sid = session_id
        self.each = each
        self.left_out: list[str] = []
        self.marks: list[dict] = []  # events that say what was left out

    def batch(self, batch: dict) -> bool:
        with self.c.transaction(), self.c.cursor() as self.cur:
            # Locked until this is written, so it can't be deleted in between (its rows would stay behind).
            r = self.cur.execute("SELECT started_at FROM sessions WHERE id = %s FOR KEY SHARE", (self.sid,)).fetchone()
            if r is None:
                return False
            self.started_at = r["started_at"]
            events = [ev for ev in batch["events"] if not is_bus_message(ev)]
            bus = [ev for ev in batch["events"] if is_bus_message(ev)]
            self._put("summaries", batch["rollups"], self._rollups, lambda rows, why: self._mark(
                "gap", rows[0][1], self._idx(rows[0][1]), self._idx(rows[-1][1]) + 1000, reason=why))
            self._put("lines", batch.get("lines") or [], self._lines, lambda rows, why: self._mark(
                "log_gap", rows[0][2], self._idx(rows[0][2]), self._idx(rows[-1][2]) + 1,
                source=rows[0][1], label=rows[0][1], reason=why), key=lambda r: r[1])
            stored = self._put("events", events, self._events, lambda rows, why: self._mark(
                "not_stored", *_event_row(rows[0]), reason=why), key=lambda ev: ev["kind"], several=False)
            stored += self._put("bus messages", bus, self._bus, lambda rows, why: self._mark(
                "bus_window", *_event_row(rows[0])[:2], rows[-1]["end_idx"] or rows[-1]["start_idx"] + 1,
                module=rows[0]["module"], label=f"bus not stored: {why}", messages=0, missed=why, not_stored=True),
                key=lambda ev: ev["module"])
            self._put("raw data files", batch["segments"], self._segments, lambda rows, why: self._mark(
                "not_stored", self._ts(rows[0]["start_idx"]), rows[0]["start_idx"],
                rows[0]["start_idx"] + rows[0]["n_samples"], reason=why), several=False)
            stored += self._put("marks", self.marks, self._events, lambda rows, why: None)
            counts = count_events(stored)
            self._put("counts", list(counts.items()), self._counts, lambda rows, why: None)
            if batch["progress"] is not None:
                self._put("progress", [batch["progress"]], self._progress, lambda rows, why: None)
            if batch.get("clock") is not None:
                self._put("clock points", [batch["clock"]], self._clock, lambda rows, why: None)
        return True

    def _put(self, what: str, rows: list, insert, mark, key=lambda r: None, several: bool = True) -> list:
        """Insert the rows and give back those that went in. mark: an event for each run of rows with the same key that were
        left out (several: False: for each of them)."""
        if not rows:
            return []
        if not self.each:
            insert(rows)
            return list(rows)
        out = self._put_each(rows, insert)  # [(position, reason)], in order
        runs: list[list[int]] = []
        for pos, why in out:
            if several and runs and runs[-1][-1] == pos - 1 and key(rows[pos - 1]) == key(rows[pos]):
                runs[-1].append(pos)
            else:
                runs.append([pos])
        reasons = dict(out)
        for run in runs:
            n = len(run)
            name = " ".join(str(x) for x in (n, key(rows[run[0]]), what if n > 1 else _ONE[what]) if x is not None)
            why = f"{name} can't be stored: {reasons[run[0]]}"
            self.left_out.append(why)
            try:
                mark(rows[run[0]:run[-1] + 1], why)
            except Exception as e:  # what's wrong with it is its time: only the log says so
                log.warning("session %d: no mark for it in the recording: %s", self.sid, e)
        return [r for i, r in enumerate(rows) if i not in reasons]

    def _put_each(self, rows: list, insert, at: int = 0) -> list[tuple[int, str]]:
        """Insert what can be inserted: halves of what's refused, down to single rows. Gives back those, and why."""
        try:
            with self.c.transaction():  # a savepoint
                insert(rows)
            return []
        except Exception as e:
            if not never_accepted(e):
                raise
            if len(rows) == 1:
                return [(at, _why(e))]
        half = len(rows) // 2
        return self._put_each(rows[:half], insert, at) + self._put_each(rows[half:], insert, at + half)

    def _idx(self, ts: datetime) -> int:
        return (ts - self.started_at) // timedelta(microseconds=10)

    def _ts(self, idx: int) -> datetime:
        return self.started_at + timedelta(microseconds=idx * 10)

    def _mark(self, kind: str, ts: datetime, start: int, end: int | None, module: str | None = None, **data) -> None:
        self.marks.append({"kind": kind, "start_idx": start, "end_idx": end, "ts": ts,
                           "end_ts": None if end is None else self._ts(end),
                           "peak_a": None, "mean_a": None, "charge_c": None, "data": data, "module": module})

    def _rollups(self, rows: list[tuple]) -> None:
        self.cur.executemany("INSERT INTO rollup_10ms (session_id, ts, i_min, i_max, i_sum, n, logic) "
                             "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING", rows)

    def _lines(self, rows: list[tuple]) -> None:
        self.cur.executemany("INSERT INTO log_lines (session_id, source, ts, sample_idx, wall, text) "
                             "VALUES (%s, %s, %s, %s, %s, %s)", rows)

    def _events(self, rows: list[dict]) -> None:
        for ev in rows:
            self.cur.execute(
                "INSERT INTO events (session_id, kind, start_idx, end_idx, ts, end_ts, peak_a, mean_a, "
                "charge_c, data, module) VALUES (%(session_id)s, %(kind)s, %(start_idx)s, %(end_idx)s, %(ts)s, "
                "%(end_ts)s, %(peak_a)s, %(mean_a)s, %(charge_c)s, %(data)s, %(module)s)",
                {**ev, "session_id": self.sid, "data": Jsonb(ev.get("data", {})), "module": ev.get("module")})

    def _bus(self, rows: list[dict]) -> None:
        for i in range(0, len(rows), COPY_ROWS):
            with self.cur.copy("COPY bus_messages (session_id, ts, module, kind, start_idx, end_idx, data) FROM STDIN") as copy:
                copy.set_types(["int8", "timestamptz", "text", "text", "int8", "int8", "jsonb"])
                for ev in rows[i:i + COPY_ROWS]:
                    copy.write_row((self.sid, ev["ts"], ev["module"], ev["kind"], ev["start_idx"], ev["end_idx"],
                                    Jsonb(ev["data"])))

    def _counts(self, rows: list[tuple]) -> None:
        self.cur.executemany(
            "INSERT INTO event_counts AS c (session_id, module, kind, n, missed) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (session_id, module, kind) DO UPDATE SET n = c.n + excluded.n, missed = c.missed + excluded.missed",
            [(self.sid, module, kind, n, missed) for (module, kind), (n, missed) in rows])

    def _segments(self, rows: list[dict]) -> None:
        for seg in rows:
            self.cur.execute(
                "INSERT INTO raw_segments (session_id, kind, start_idx, n_samples, path, bytes) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (self.sid, seg["kind"], seg["start_idx"], seg["n_samples"], seg["path"], seg["bytes"]))

    def _progress(self, rows: list[tuple]) -> None:
        for n_samples, charge, *measured in rows:  # no measured in a spool file of before measured_s
            self.cur.execute("UPDATE sessions SET n_samples = %s, charge_c = %s, measured_s = coalesce(%s, measured_s) "
                             "WHERE id = %s", (n_samples, charge, measured[0] if measured else None, self.sid))

    def _clock(self, rows: list[list]) -> None:
        for points in rows:
            self.cur.execute("UPDATE sessions SET clock_points = %s WHERE id = %s", (Jsonb(points), self.sid))


_ONE = {"summaries": "summary", "lines": "line", "events": "event", "bus messages": "bus message",
        "raw data files": "raw data file", "marks": "mark", "counts": "count", "progress": "progress", "clock points": "clock points"}


def count_events(events: list[dict]) -> dict[tuple[str, str], list[int]]:
    """{(module, kind): [how many, of them missed stretches]}, as event_counts keeps them."""
    out: dict[tuple[str, str], list[int]] = {}
    for ev in events:
        n = out.setdefault(((ev.get("module") or "").split(":")[0], ev["kind"]), [0, 0])
        n[0] += 1
        n[1] += ev["kind"] == "bus_window" and "missed" in (ev.get("data") or {})
    return out
