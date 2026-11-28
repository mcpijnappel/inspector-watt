"""The migrations build the whole schema on an empty database (TEST_DATABASE_URL: an empty TimescaleDB, e.g.
`docker run -d -e POSTGRES_PASSWORD=t -p 5433:5432 timescale/timescaledb:2.30.2-pg18`; CI starts one)."""

import asyncio
import os

import pytest

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="needs TEST_DATABASE_URL (an empty TimescaleDB)")


def test_migrations_build_on_an_empty_database():
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    from api.migrate import migrate

    async def run():
        pool = AsyncConnectionPool(URL, open=False, kwargs={"row_factory": dict_row, "autocommit": True})
        await pool.open(wait=True, timeout=30)
        try:
            async with pool.connection() as c:
                for t in ("log_lines", "uart_lines", "sessions", "schema_migrations"):
                    assert (await (await c.execute("SELECT to_regclass(%s) AS t", (t,))).fetchone())["t"] is None, \
                        "the database must be empty"
            await migrate(pool)
            await migrate(pool)  # again: nothing left to do
            async with pool.connection() as c:
                q = lambda sql, p=None: c.execute(sql, p)  # noqa: E731
                done = [r["version"] for r in await (await q("SELECT version FROM schema_migrations ORDER BY 1")).fetchall()]
                assert done[0] == "000_schema.sql" and "013_log_lines.sql" in done
                assert (await (await q("SELECT to_regclass('uart_lines') AS t")).fetchone())["t"] is None
                cols = [r["column_name"] for r in await (await q(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = 'log_lines' "
                    "ORDER BY ordinal_position")).fetchall()]
                assert cols == ["session_id", "source", "ts", "sample_idx", "wall", "text"]
                assert (await (await q("SELECT count(*) AS n FROM timescaledb_information.hypertables "
                                       "WHERE hypertable_name = 'log_lines'")).fetchone())["n"] == 1
                # what capture writes, and what the api reads back
                sid = (await (await q("INSERT INTO sessions (name, kind, started_at, config) VALUES "
                                      "('t', 'soak', now(), '{\"main_log\": \"uart\"}') RETURNING id")).fetchone())["id"]
                await q("INSERT INTO log_lines (session_id, source, ts, sample_idx, wall, text) VALUES "
                        "(%s, 'uart', now(), 5, now(), 'a'), (%s, 'usb', now(), NULL, now(), 'b')", (sid, sid))
                n = await (await q("SELECT source, count(*) AS n FROM log_lines WHERE session_id = %s GROUP BY source "
                                   "ORDER BY 1", (sid,))).fetchall()
                assert [(r["source"], r["n"]) for r in n] == [("uart", 1), ("usb", 1)]
        finally:
            await pool.close()

    asyncio.run(run())
