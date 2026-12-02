"""Deleting a session: its row leaves `sessions` at once, so it's in no list any more; the rest goes in the background.

A large recording has millions of rows and gigabytes of files: minutes of work. What's still to be done is a row in
removed_sessions (migration 022) until everything is gone, so a restart in the middle goes on with it. Every step can
be done twice. Session ids are never used again, so what isn't removed yet is never anyone else's.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg

log = logging.getLogger("api.removal")

RETRY_S = 60.0
STEP = timedelta(days=1)  # rows are deleted a day at a time: short transactions, and few chunks in each
MARGIN = timedelta(hours=1)  # a message can start a little before its recording, or end after it
TABLES = ("bus_messages", "rollup_10ms", "log_lines")  # hypertables, by ts


class Removal:
    def __init__(self, pool, data_dir: Path):
        self._pool = pool  # () -> the pool
        self.data_dir = data_dir
        self._wake: asyncio.Event | None = None

    async def remove(self, sid: int) -> None:
        """This session is gone for everyone from here on (None of its rows may be written any more: capture checks
        that its row is there, and keeps it from being deleted while it writes)."""
        async with self._pool().connection() as conn, conn.transaction():
            await conn.execute(
                "INSERT INTO removed_sessions (session_id, name, started_at, ended_at) "
                "SELECT id, name, started_at, greatest(started_at + make_interval(secs => n_samples * sample_period_s), "
                "stopped_at, started_at) FROM sessions WHERE id = %s ON CONFLICT DO NOTHING", (sid,))
            await conn.execute("DELETE FROM sessions WHERE id = %s", (sid,))  # cascades its counts and raw segment list
        self.kick()

    def kick(self) -> None:
        if self._wake is not None:
            self._wake.set()

    async def waiting(self) -> int:
        """How many deleted sessions aren't completely gone yet."""
        async with self._pool().connection() as conn:
            return (await (await conn.execute("SELECT count(*) AS n FROM removed_sessions")).fetchone())["n"]

    async def run(self) -> None:
        self._wake = asyncio.Event()
        while True:
            self._wake.clear()
            try:
                done = await self.work()
            except (psycopg.Error, OSError) as e:
                log.warning("removing deleted sessions: %s (again in %.0f s)", e, RETRY_S)
                done = False
            except Exception:
                log.exception("removing deleted sessions")
                done = False
            try:
                await asyncio.wait_for(self._wake.wait(), None if done else RETRY_S)
            except asyncio.TimeoutError:
                pass

    async def work(self) -> bool:
        """Remove what's left of every deleted session. False: something couldn't be, later again."""
        async with self._pool().connection() as conn:
            rows = await (await conn.execute("SELECT * FROM removed_sessions ORDER BY removed_at")).fetchall()
        failed = None
        for r in rows:
            try:
                await self._remove_rest(r["session_id"], r["started_at"], r["ended_at"])
            except Exception as e:  # one that can't go (a file of someone else's) doesn't hold up the others
                log.warning("session %d: not all of it could be removed: %s", r["session_id"], e)
                failed = e
        return failed is None

    async def _remove_rest(self, sid: int, started_at: datetime, ended_at: datetime) -> None:
        t0 = datetime.now(timezone.utc)
        for table in TABLES:
            a, end = started_at - MARGIN, ended_at + MARGIN
            while a < end:
                b = min(a + STEP, end)
                await self._delete(table, sid, a, b)
                a = b
        await self._delete("events", sid, None, None)
        folder = self.data_dir / "sessions" / str(sid)
        if folder.exists():
            await asyncio.to_thread(shutil.rmtree, folder)
        async with self._pool().connection() as conn:
            await conn.execute("DELETE FROM removed_sessions WHERE session_id = %s", (sid,))
        log.info("session %d: all of it is removed (%.1f s)", sid, (datetime.now(timezone.utc) - t0).total_seconds())

    async def _delete(self, table: str, sid: int, a: datetime | None, b: datetime | None) -> None:
        async with self._pool().connection() as conn, conn.transaction():
            # Whole compressed batches of the session go without being unpacked; if one does have to be, however many.
            await conn.execute("SET LOCAL timescaledb.max_tuples_decompressed_per_dml_transaction = 0")
            when = "" if a is None else " AND ts >= %(a)s AND ts < %(b)s"
            await conn.execute(f"DELETE FROM {table} WHERE session_id = %(sid)s{when}", {"sid": sid, "a": a, "b": b})
