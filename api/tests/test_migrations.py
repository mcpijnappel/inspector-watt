"""The migrations build the whole schema on an empty database (TEST_DATABASE_URL: an empty TimescaleDB, e.g.
`docker run -d -e POSTGRES_PASSWORD=t -p 5433:5432 timescale/timescaledb:2.30.2-pg18`; CI starts one)."""

import asyncio
import os
from importlib import resources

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
                assert done[0] == "000_schema.sql" and "013_log_lines.sql" in done and "014_controller_library.sql" in done
                assert done[-1] == "027_revision_guide.sql"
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
                # 020 on a database that has recordings: measured_s from their summaries, nothing else changes
                async with c.transaction(force_rollback=True):
                    await q("ALTER TABLE sessions DROP COLUMN measured_s, DROP COLUMN clock_points")
                    await q("UPDATE sessions SET n_samples = 500000, charge_c = 0.002 WHERE id = %s", (sid,))
                    empty = (await (await q("INSERT INTO sessions (name, kind, status, started_at) VALUES "
                                            "('e', 'soak', 'stopped', now()) RETURNING id")).fetchone())["id"]
                    await q("INSERT INTO rollup_10ms (session_id, ts, i_min, i_max, i_sum, n) SELECT %s, now() + "
                            "make_interval(secs => k * 0.01), 0, 1, 1, 1000 - k FROM generate_series(0, 99) k", (sid,))
                    await q((resources.files("api.migrations") / "020_timeline.sql").read_text())
                    got = {r["id"]: r for r in await (await q("SELECT * FROM sessions")).fetchall()}
                    assert abs(got[sid]["measured_s"] - (100_000 - 4950) * 1e-5) < 1e-12
                    assert (got[sid]["n_samples"], got[sid]["charge_c"], got[sid]["clock_points"]) == (500_000, 0.002, [])
                    assert got[empty]["measured_s"] == 0
                # the controller library: the built-ins go in with their based_on links, twice is a no-op
                from psycopg.types.json import Jsonb

                from api import controllers

                async def q_one(sql, p=None):
                    return await (await q(sql, p)).fetchone()
                assert await controllers.seed(q_one, Jsonb) == len(controllers.BUILT_IN)
                assert await controllers.seed(q_one, Jsonb) == 0
                kit = await q_one("SELECT b.name AS module, c.name AS mcu FROM controller_types k JOIN controller_types b "
                                  "ON b.id = k.based_on JOIN controller_types c ON c.id = b.based_on "
                                  "WHERE k.name = 'ESP32-C6-DevKitC-1'")
                assert (kit["module"], kit["mcu"]) == ("ESP32-C6-WROOM-1", "ESP32-C6")
                with pytest.raises(Exception):  # an MCU can't go while something is built on it
                    await q("DELETE FROM controller_types WHERE name = 'ESP32-C6'")
                with pytest.raises(Exception):  # a board needs what it's built on
                    await q("INSERT INTO controller_types (kind, name, body) VALUES ('board', 'x', '{}')")
                # projects (015): devices are gone; a project → revisions → controllers, sessions point at them
                assert (await q_one("SELECT to_regclass('devices') AS t"))["t"] is None
                pid = (await q_one("INSERT INTO projects (name) VALUES ('Garden node') RETURNING id"))["id"]
                rid = (await q_one("INSERT INTO revisions (project_id, name) VALUES (%s, 'Rev A') RETURNING id", (pid,)))["id"]
                with pytest.raises(Exception):  # one current revision per project
                    await q("INSERT INTO revisions (project_id, name) VALUES (%s, 'Rev B')", (pid,))
                await q("INSERT INTO revisions (project_id, name, status) VALUES (%s, 'Rev B', 'old')", (pid,))
                with pytest.raises(Exception):  # names are unique per project, whatever the case
                    await q("INSERT INTO revisions (project_id, name, status) VALUES (%s, 'rev b', 'old')", (pid,))
                xiao = (await q_one("SELECT id FROM controller_types WHERE name = 'XIAO ESP32C6'"))["id"]
                cid = (await q_one("INSERT INTO controllers (revision_id, name, type_id) VALUES (%s, 'C6 #1', %s) "
                                   "RETURNING id", (rid, xiao)))["id"]
                with pytest.raises(Exception):  # a library entry a real board is built on stays
                    await q("DELETE FROM controller_types WHERE id = %s", (xiao,))
                # 016: every board gets its own upload token (and a new one per board), and room for its firmware
                c2 = (await q_one("INSERT INTO controllers (revision_id, name, type_id) VALUES (%s, 'C6 #2', %s) "
                                  "RETURNING id, upload_token, firmware", (rid, xiao)))
                t1 = (await q_one("SELECT upload_token FROM controllers WHERE id = %s", (cid,)))["upload_token"]
                assert len(t1) == 64 and len(c2["upload_token"]) == 64 and t1 != c2["upload_token"] and c2["firmware"] is None
                with pytest.raises(Exception):  # a token says exactly one board
                    await q("UPDATE controllers SET upload_token = %s WHERE id = %s", (t1, c2["id"]))
                await q("UPDATE sessions SET project_id = %s, revision_id = %s, controller_id = %s WHERE id = %s",
                        (pid, rid, cid, sid))
                # capture reads the bench board back from settings.bench.device: the query of capture/store.py active_device
                await q("INSERT INTO settings (key, value) VALUES ('bench', %s)",
                        (Jsonb({"controller_id": cid, "device": {"id": cid, "name": "Garden node · C6 #1", "max_mv": 4200}}),))
                got = await q_one("SELECT (value->'device'->>'id')::bigint AS id, value->'device'->>'name' AS name, "
                                  "(value->'device'->>'max_mv')::int AS max_mv FROM settings "
                                  "WHERE key = 'bench' AND value->'device'->>'max_mv' IS NOT NULL")
                assert got == {"id": cid, "name": "Garden node · C6 #1", "max_mv": 4200}
                # 017: Scratch is there once, with its revision; a board without a library entry needs its own max
                sc = await q_one("SELECT p.id, p.name, (SELECT array_agg(name) FROM revisions WHERE project_id = p.id) AS revs "
                                 "FROM projects p WHERE p.scratch")
                assert (sc["name"], sc["revs"]) == ("Scratch", ["Scratch"])
                assert (await q_one("SELECT scratch FROM projects WHERE id = %s", (pid,)))["scratch"] is False
                with pytest.raises(Exception):  # one Scratch
                    await q("INSERT INTO projects (name, scratch) VALUES ('Scratch 2', true)")
                srid = (await q_one("SELECT id FROM revisions WHERE project_id = %s", (sc["id"],)))["id"]
                with pytest.raises(Exception):
                    await q("INSERT INTO controllers (revision_id, name, type_id) VALUES (%s, 'G', NULL)", (srid,))
                await q("INSERT INTO controllers (revision_id, name, type_id, voltage_mv, max_mv) VALUES (%s, 'G', NULL, 3300, 3600)",
                        (srid,))
                await q("DELETE FROM projects WHERE id = %s", (pid,))  # its revisions and boards go, the session stays
                s = await q_one("SELECT project_id, revision_id, controller_id FROM sessions WHERE id = %s", (sid,))
                assert s == {"project_id": None, "revision_id": None, "controller_id": None}
        finally:
            await pool.close()

    asyncio.run(run())
