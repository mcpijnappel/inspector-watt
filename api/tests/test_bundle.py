"""A recording as a bundle (bundle.py, docs/bundle.md): every table with a session's rows is in it, and export then
import gives the same recording back under a new id. On a real database (TEST_DATABASE_URL, like test_scratch.py)."""

import asyncio
import io
import json
import zipfile
from datetime import timedelta

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from api import bundle, main, removal
from test_removal import MSG, T0, analyzer, recording  # noqa: F401 (fixtures)
from test_scratch import api, db_url, pytestmark, sql  # noqa: F401 (fixtures)


def session_tables(url):
    """Every table or view in the schema with a session_id column, or a foreign key to sessions."""
    named = {r["table_name"] for r in sql(url, "SELECT table_name FROM information_schema.columns "
                                               "WHERE table_schema = 'public' AND column_name = 'session_id'")}
    linked = {r["t"] for r in sql(url, "SELECT conrelid::regclass::text AS t FROM pg_constraint "
                                       "WHERE contype = 'f' AND confrelid = 'sessions'::regclass")}
    return named | linked


def test_every_session_table_is_in_the_bundle(api):
    """A new table with a session's rows has to go into bundle.TABLES (or NOT_IN_BUNDLE, saying why), and be deleted
    with its session (removal.py; events by hand, the ones with a foreign key by cascade)."""
    _c, _cap, url = api
    found = session_tables(url)
    assert found == set(bundle.TABLES) | set(bundle.NOT_IN_BUNDLE), (
        "a table with a session's rows isn't in bundle.TABLES or bundle.NOT_IN_BUNDLE: "
        f"{sorted(found - set(bundle.TABLES) - set(bundle.NOT_IN_BUNDLE))}")
    cascades = {r["t"] for r in sql(url, "SELECT conrelid::regclass::text AS t FROM pg_constraint WHERE contype = 'f' "
                                         "AND confrelid = 'sessions'::regclass AND confdeltype = 'c'")}
    assert set(bundle.TABLES) <= set(removal.TABLES) | {"events"} | cascades
    # and every column type of them can be written
    for t in bundle.TABLES:
        for r in sql(url, "SELECT attname, format_type(atttypid, atttypmod) AS type FROM pg_attribute "
                          "WHERE attrelid = %s::regclass AND attnum > 0 AND NOT attisdropped", (t,)):
            assert r["type"] in bundle.ARROW, (t, r["attname"], r["type"])


# -- helpers ----------------------------------------------------------------------------------------------------
def board(c, project="Garden node", controller="C6 #1"):
    p = c.post("/api/projects", json={"name": project}).json()
    rev = p["revisions"][0]
    xiao = next(t for t in c.get("/api/controllers").json() if t["name"] == "XIAO ESP32C6")
    p = c.post(f"/api/projects/{p['id']}/controllers", json={"revision_id": rev["id"], "name": controller, "type_id": xiao["id"]}).json()
    return p["id"], rev["id"], p["revisions"][0]["controllers"][0]["id"]


def raw_file(data_dir, sid, kind, start, n):
    """A full-rate file as capture writes one (rawstore.py)."""
    rel = f"sessions/{sid}/{kind}/{start:013d}.parquet"
    p = data_dir / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(start)
    t = pa.table({"idx": pa.array(np.arange(start, start + n, dtype=np.int64)),
                  "current_a": pa.array(rng.random(n, dtype=np.float32) * 1e-3),
                  "logic": pa.array(np.zeros(n, np.uint8))})
    pq.write_table(t, p, compression="zstd", row_group_size=100_000)
    return rel, p.stat().st_size


def add_raw(url, data_dir, sid, kind, start, n):
    rel, size = raw_file(data_dir, sid, kind, start, n)
    sql(url, "INSERT INTO raw_segments (session_id, kind, start_idx, n_samples, path, bytes) VALUES (%s, %s, %s, %s, %s, %s)",
        (sid, kind, start, n, rel, size))


SKIP = {"session_id", "id"}


def rows(url, sid, table):
    order = bundle.TABLES[table][0]
    out = sql(url, f"SELECT * FROM {table} WHERE session_id = %s ORDER BY {order}", (sid,))
    return [{k: v for k, v in r.items() if k not in SKIP and not (table == "raw_segments" and k in ("path", "created_at"))}
            for r in out]


def session_row(url, sid):
    s = sql(url, "SELECT * FROM sessions WHERE id = %s", (sid,))[0]
    s["config"] = {k: v for k, v in s["config"].items() if k != "imported"}
    return {k: v for k, v in s.items() if k != "id"}


def no_ids(x):
    """A page without the ids that are new on import (the session's, its events'), nor config (it says imported)."""
    if isinstance(x, list):
        return [no_ids(v) for v in x]
    if isinstance(x, dict):
        return {k: no_ids(v) for k, v in x.items() if k not in ("id", "config")}
    return x


def export(c, sid):
    r = c.get(f"/api/sessions/{sid}/export")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/zip" and "attachment" in r.headers["content-disposition"]
    return r.content


def import_(c, data):
    return c.post("/api/sessions/import", content=data, headers={"content-type": "application/zip"})


def refresh(url):
    for v in ("rollup_1s", "rollup_1m", "rollup_1h"):
        sql(url, f"CALL refresh_continuous_aggregate('{v}', NULL, NULL, options => '{{\"buckets_per_batch\": 0}}')")


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    monkeypatch.setattr(main.removal, "data_dir", tmp_path)
    real = main.capture_get

    async def capture_get(path, **params):
        return {"min_free_gb": 0.001} if path == "/settings" else await real(path, **params)
    monkeypatch.setattr(main, "capture_get", capture_get)
    return tmp_path


# -- round trips ------------------------------------------------------------------------------------------------
def test_a_recording_with_bus_messages_comes_back_the_same(api, analyzer, data_dir):  # noqa: F811
    c, _cap, url = api
    pid, rid, cid = board(c)
    sid = recording(url, n=2000, every_s=0.5)
    sql(url, "UPDATE sessions SET project_id = %s, revision_id = %s, controller_id = %s, notes = 'ünïcode, \"quoted\"', "
             "charge_c = 0.125, measured_s = 7199.5, clock_points = '[[0, 1.5]]' WHERE id = %s", (pid, rid, cid, sid))
    sql(url, "INSERT INTO log_lines (session_id, source, ts, sample_idx, wall, text) VALUES (%s, 'usb', %s, NULL, %s, "
             "E'tab\\there, back\\\\slash, newline\\nnext')", (sid, T0, T0))
    sql(url, "INSERT INTO events (session_id, kind, start_idx, end_idx, ts, end_ts, peak_a, mean_a, charge_c, data) VALUES "
             "(%s, 'wake', 200, 300, %s, %s, 0.0123, 1.5e-7, 3.3e-9, %s)", (sid, T0, T0, json.dumps({"why": "timer", "n": [1, 2.5]})))
    sql(url, "INSERT INTO findings (session_id, start_idx, end_idx, text, data) VALUES (%s, 200, 300, 'odd, \"quoted\"', '{\"mean_a\": 1.5e-7}')", (sid,))
    sql(url, "INSERT INTO findings (session_id, hides) VALUES (%s, 'phase:Upload')", (sid,))
    for k in range(3):
        add_raw(url, data_dir, sid, "detail", k * 6_000_000, 6_000_000 if k < 2 else 123_456)
    add_raw(url, data_dir, sid, "event", 50_000_000, 70_000)

    refresh(url)  # the summaries are made up to its end: an import's rows there show only once the import makes them
    data = export(c, sid)
    zf = zipfile.ZipFile(io.BytesIO(data))
    names = zf.namelist()
    assert names[-1] == "manifest.json" and all(zi.compress_type == zipfile.ZIP_STORED for zi in zf.infolist())
    m = json.loads(zf.read("manifest.json"))
    assert m["format"] == bundle.FORMAT and m["version"] == 1 and m["app"]["schema"]
    assert m["board"] == {"project": "Garden node", "scratch": False, "revision": "Rev A", "controller": "C6 #1"}
    assert m["session"]["id"] == sid and "project_id" not in m["session"]
    assert {f["path"] for f in m["files"]} == set(names) - {"manifest.json"}
    assert "raw/detail/0000006000000.parquet" in names and m["tables"]["bus_messages"]["rows"] == 2000
    assert m["bytes"] == sum(f["bytes"] for f in m["files"])
    assert not list((data_dir / "bundles").iterdir())  # nothing left behind

    r = import_(c, data)
    assert r.status_code == 200, r.text
    new = r.json()
    assert new["id"] > sid and new["placed"] == "matched" and new["controller_name"] == "C6 #1"
    nid = new["id"]
    assert session_row(url, nid) == session_row(url, sid) | {"status": "stopped"}
    imp = sql(url, "SELECT config->'imported' AS i FROM sessions WHERE id = %s", (nid,))[0]["i"]
    assert imp["session"] == sid and imp["placed"] == "matched"
    for table in bundle.TABLES:
        assert rows(url, nid, table) == rows(url, sid, table), table
    paths = [r["path"] for r in sql(url, "SELECT path FROM raw_segments WHERE session_id = %s ORDER BY start_idx", (nid,))]
    assert paths[0] == f"sessions/{nid}/detail/0000000000000.parquet"
    for p in paths:
        assert (data_dir / p).read_bytes() == (data_dir / p.replace(f"sessions/{nid}/", f"sessions/{sid}/")).read_bytes()
    for v in ("rollup_1s", "rollup_1m", "rollup_1h"):
        a = sql(url, f"SELECT bucket, i_min, i_max, i_sum, n FROM {v} WHERE session_id = %s ORDER BY bucket", (sid,))
        b = sql(url, f"SELECT bucket, i_min, i_max, i_sum, n FROM {v} WHERE session_id = %s ORDER BY bucket", (nid,))
        assert a == b and a, v
    # the pages read it like the original
    for path in ("", "/bus", "/events", "/lines", "/phases"):
        a, b = (no_ids(c.get(f"/api/sessions/{x}{path}").json()) for x in (sid, nid))
        assert a == b, path
    tr = c.get(f"/api/sessions/{nid}/trace", params={"start_s": 60, "end_s": 61}).json()
    assert tr["tier"] == "raw" and tr == c.get(f"/api/sessions/{sid}/trace", params={"start_s": 60, "end_s": 61}).json()
    # and it goes again: an import of an import (a new id each time)
    again = import_(c, export(c, nid)).json()
    assert again["id"] > nid and rows(url, again["id"], "bus_messages") == rows(url, sid, "bus_messages")


def test_a_recording_without_current_goes_under_scratch_when_its_project_isnt_here(api, data_dir):
    c, _cap, url = api
    pid, rid, cid = board(c, "Weather node")
    sid = sql(url, "INSERT INTO sessions (name, kind, status, started_at, stopped_at, n_samples, charge_c, config, signals, "
                   "project_id, revision_id, controller_id) VALUES ('log only', NULL, 'stopped', %s, %s, 0, NULL, "
                   "'{\"main_log\": \"usb\"}', '[{\"kind\": \"serial\", \"id\": \"usb\", \"label\": \"USB\"}]', %s, %s, %s) RETURNING id",
              (T0, T0 + timedelta(minutes=5), pid, rid, cid))[0]["id"]
    sql(url, "INSERT INTO log_lines (session_id, source, ts, sample_idx, wall, text) SELECT %s, 'usb', %s + make_interval(secs => k), "
             "NULL, %s, 'line ' || k FROM generate_series(0, 299) k", (sid, T0, T0))
    data = export(c, sid)
    m = json.loads(zipfile.ZipFile(io.BytesIO(data)).read("manifest.json"))
    assert not [f for f in m["files"] if f["path"].startswith("raw/")] and m["tables"]["rollup_10ms"]["rows"] == 0
    sql(url, "UPDATE projects SET name = 'Renamed' WHERE id = %s", (pid,))
    new = import_(c, data).json()
    assert new["placed"] == "scratch" and new["missing"] == "project" and new["project_name"] == "Scratch"
    assert new["controller_name"] is None
    for table in bundle.TABLES:
        assert rows(url, new["id"], table) == rows(url, sid, table), table
    s = c.get(f"/api/sessions/{new['id']}").json()
    assert s["kind"] is None and s["charge_c"] is None and s["recorded"] == c.get(f"/api/sessions/{sid}").json()["recorded"]
    # its board isn't here either (the project is back, the controller has another name): Scratch too
    sql(url, "UPDATE projects SET name = 'Weather node' WHERE id = %s", (pid,))
    sql(url, "UPDATE controllers SET name = 'Other' WHERE id = %s", (cid,))
    assert import_(c, data).json() | {"id": 0} == new | {"id": 0, "missing": "board"}


def test_a_scratch_recording_goes_to_scratch(api, data_dir):
    c, _cap, url = api
    sid = recording(url, hours=0.05)
    sql(url, "UPDATE sessions SET project_id = (SELECT id FROM projects WHERE scratch), "
             "revision_id = (SELECT r.id FROM revisions r JOIN projects p ON p.id = r.project_id WHERE p.scratch) WHERE id = %s", (sid,))
    m = json.loads(zipfile.ZipFile(io.BytesIO(data := export(c, sid))).read("manifest.json"))
    assert m["board"]["scratch"] is True and m["board"]["controller"] is None
    sql(url, "UPDATE projects SET name = 'Scratch (built in)' WHERE scratch")  # the name doesn't matter
    new = import_(c, data).json()
    assert new["placed"] == "scratch" and "missing" not in new and new["revision_name"] == "Scratch"


def test_a_folder_bundle_and_a_long_raw_file(api, data_dir, tmp_path):
    """The same bundle as a folder (what backups will write); a raw file over a minute (older capture) is split."""
    c, _cap, url = api
    sid = recording(url, hours=0.1)
    add_raw(url, data_dir, sid, "detail", 0, 15_000_000)

    async def run():
        from psycopg.rows import dict_row
        from psycopg_pool import AsyncConnectionPool
        async with AsyncConnectionPool(url, kwargs={"row_factory": dict_row, "autocommit": True}) as pool:
            ex = await bundle.prepare(pool, data_dir, sid, tmp_path / "staging")
            return await bundle.write_folder(pool, data_dir, ex, tmp_path / "out")
    m = asyncio.run(run())
    out = tmp_path / "out"
    assert bundle.check_folder(out) == m and not (tmp_path / "staging").exists()
    raw = sorted(p.relative_to(out).as_posix() for p in (out / "raw").rglob("*.parquet"))
    assert raw == ["raw/detail/0000000000000.parquet", "raw/detail/0000006000000.parquet", "raw/detail/0000012000000.parquet"]
    t = pq.read_table(out / "rows" / "raw_segments.parquet").to_pylist()
    assert [(r["start_idx"], r["n_samples"], r["path"]) for r in t] == [(0, 6_000_000, raw[0]), (6_000_000, 6_000_000, raw[1]),
                                                                       (12_000_000, 3_000_000, raw[2])]
    whole = pq.read_table(data_dir / f"sessions/{sid}/detail/0000000000000.parquet")
    parts = pa.concat_tables([pq.read_table(out / p) for p in raw])
    assert parts.equals(whole)
    # one minute on its own, and a damaged file is found
    assert pq.ParquetFile(out / raw[1]).metadata.num_rows == 6_000_000
    with open(out / raw[2], "r+b") as f:
        f.seek(100)
        f.write(b"\0")
    with pytest.raises(bundle.BundleError, match="checksum"):
        bundle.check_folder(out)


# -- refusals ---------------------------------------------------------------------------------------------------
def rezip(data, change=None, damage=None):
    src = zipfile.ZipFile(io.BytesIO(data))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as out:
        for i in src.infolist():
            b = src.read(i)
            if i.filename == "manifest.json" and change:
                m = json.loads(b)
                change(m)
                b = json.dumps(m).encode()
            if i.filename == damage:
                b = b[:-1] + bytes([b[-1] ^ 1])
            out.writestr(i.filename, b)
    return buf.getvalue()


def test_what_import_refuses(api, data_dir):
    c, cap, url = api
    sid = recording(url, hours=0.05)
    data = export(c, sid)
    n = len(sql(url, "SELECT id FROM sessions"))

    def newer(m):
        m["version"] = 2
    r = import_(c, rezip(data, newer))
    assert r.status_code == 422 and "newer Inspector Watt" in r.json()["detail"] and "Update this install" in r.json()["detail"]
    r = import_(c, rezip(data, damage="rows/log_lines.parquet"))
    assert r.status_code == 422 and "rows/log_lines.parquet doesn't match its checksum" in r.json()["detail"]
    r = import_(c, b"not a zip at all")
    assert r.status_code == 422 and "isn't a zip file" in r.json()["detail"]
    r = import_(c, data[: len(data) // 2])
    assert r.status_code == 422

    def other(m):
        m["format"] = "something-else"
    assert "isn't a recording exported from Inspector Watt" in import_(c, rezip(data, other)).json()["detail"]

    def escape(m):
        m["files"][0]["path"] = "../../etc/passwd"
    assert "isn't allowed" in import_(c, rezip(data, escape)).json()["detail"]
    assert len(sql(url, "SELECT id FROM sessions")) == n  # nothing was added
    assert not list((data_dir / "sessions").glob("*")) or all(int(p.name) <= sid for p in (data_dir / "sessions").iterdir())
    assert not list((data_dir / "bundles").iterdir())
    # while a recording runs neither goes
    cap.recording = True
    assert c.get(f"/api/sessions/{sid}/export").status_code == 409
    r = import_(c, data)
    assert r.status_code == 409 and "recording is running" in r.json()["detail"]
    cap.recording = False
    assert c.get("/api/sessions/999999/export").status_code == 404
    assert import_(c, data).status_code == 200


def test_a_failed_import_leaves_nothing(api, data_dir, monkeypatch):
    c, _cap, url = api
    sid = recording(url, hours=0.05)
    add_raw(url, data_dir, sid, "detail", 0, 1000)
    data = export(c, sid)
    before = sql(url, "SELECT count(*) AS n FROM sessions")[0]["n"]
    real = bundle._load_table

    async def broken(conn, nid, path, table, moved):
        if table == "rollup_10ms":
            raise RuntimeError("the database went away")
        await real(conn, nid, path, table, moved)
    monkeypatch.setattr(bundle, "_load_table", broken)
    with pytest.raises(RuntimeError):
        import_(c, data)
    assert sql(url, "SELECT count(*) AS n FROM sessions")[0]["n"] == before
    assert sorted(p.name for p in (data_dir / "sessions").iterdir()) == [str(sid)]
    assert not sql(url, "SELECT 1 FROM log_lines WHERE session_id <> %s", (sid,))
