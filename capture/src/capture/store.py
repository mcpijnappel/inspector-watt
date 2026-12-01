"""TimescaleDB access for the capture service (sessions + everything the recorder produces)."""

from __future__ import annotations

import logging
import threading
from datetime import datetime

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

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
            except psycopg.OperationalError as e:
                if self._conn is not None:
                    self._conn.close()
                self._conn = None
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
                (name, kind, started_at, Jsonb(config), notes, Jsonb(signals),
                 0.0 if has_current(signals) else None)).fetchone()["id"]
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
        """Write everything the recorder produced in one transaction (all or nothing, so retries are safe). False: the
        session was deleted meanwhile, nothing is written."""
        def q(c: psycopg.Connection):
            with c.transaction(), c.cursor() as cur:
                # Locked until this is written, so it can't be deleted in between (its rows would stay behind).
                if cur.execute("SELECT 1 FROM sessions WHERE id = %s FOR KEY SHARE", (session_id,)).fetchone() is None:
                    return False
                if batch["rollups"]:
                    cur.executemany(
                        "INSERT INTO rollup_10ms (session_id, ts, i_min, i_max, i_sum, n, logic) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING", batch["rollups"])
                if batch.get("lines"):
                    cur.executemany(
                        "INSERT INTO log_lines (session_id, source, ts, sample_idx, wall, text) "
                        "VALUES (%s, %s, %s, %s, %s, %s)", batch["lines"])
                bus = [ev for ev in batch["events"] if is_bus_message(ev)]
                for ev in batch["events"]:
                    if is_bus_message(ev):
                        continue
                    cur.execute(
                        "INSERT INTO events (session_id, kind, start_idx, end_idx, ts, end_ts, peak_a, mean_a, "
                        "charge_c, data, module) VALUES (%(session_id)s, %(kind)s, %(start_idx)s, %(end_idx)s, %(ts)s, "
                        "%(end_ts)s, %(peak_a)s, %(mean_a)s, %(charge_c)s, %(data)s, %(module)s)",
                        {**ev, "session_id": session_id, "data": Jsonb(ev.get("data", {})), "module": ev.get("module")})
                for i in range(0, len(bus), COPY_ROWS):
                    with cur.copy("COPY bus_messages (session_id, ts, module, kind, start_idx, end_idx, data) FROM STDIN") as copy:
                        copy.set_types(["int8", "timestamptz", "text", "text", "int8", "int8", "jsonb"])
                        for ev in bus[i:i + COPY_ROWS]:
                            copy.write_row((session_id, ev["ts"], ev["module"], ev["kind"], ev["start_idx"], ev["end_idx"],
                                            Jsonb(ev["data"])))
                counts = count_events(batch["events"])
                if counts:
                    cur.executemany(
                        "INSERT INTO event_counts AS c (session_id, module, kind, n, missed) VALUES (%s, %s, %s, %s, %s) "
                        "ON CONFLICT (session_id, module, kind) DO UPDATE SET n = c.n + excluded.n, missed = c.missed + excluded.missed",
                        [(session_id, module, kind, n, missed) for (module, kind), (n, missed) in counts.items()])
                for seg in batch["segments"]:
                    cur.execute(
                        "INSERT INTO raw_segments (session_id, kind, start_idx, n_samples, path, bytes) "
                        "VALUES (%s, %s, %s, %s, %s, %s)",
                        (session_id, seg["kind"], seg["start_idx"], seg["n_samples"], seg["path"], seg["bytes"]))
                if batch["progress"] is not None:
                    n_samples, charge, *measured = batch["progress"]  # none in a spool file of before measured_s
                    cur.execute("UPDATE sessions SET n_samples = %s, charge_c = %s, measured_s = coalesce(%s, measured_s) "
                                "WHERE id = %s", (n_samples, charge, measured[0] if measured else None, session_id))
                if batch.get("clock") is not None:
                    cur.execute("UPDATE sessions SET clock_points = %s WHERE id = %s", (Jsonb(batch["clock"]), session_id))
                return True
        return self._run(q)


def count_events(events: list[dict]) -> dict[tuple[str, str], list[int]]:
    """{(module, kind): [how many, of them missed stretches]}, as event_counts keeps them."""
    out: dict[tuple[str, str], list[int]] = {}
    for ev in events:
        n = out.setdefault(((ev.get("module") or "").split(":")[0], ev["kind"]), [0, 0])
        n[0] += 1
        n[1] += ev["kind"] == "bus_window" and "missed" in (ev.get("data") or {})
    return out
