"""Restore and import from a backup share (restore.py, docs/backups.md "Restore").

- Without a database: what the page shows of a bundle and an install, "empty", reading a snapshot back (checksums,
  newer formats), the 1-day bin.
- On real databases (TEST_DATABASE_URL, like test_backuprun.py): an install backs up to a folder, then a *second*
  database and data folder (a new SD card) restores from it: everything (recordings whole, archived ones archived, the
  settings, the numbers, the sequences, Take over: the next backup writes nothing), an archive-only install, the
  refusal on an install that isn't empty and the replace, settings only, missing recordings, bin items one by one,
  import from another install's folder, resume after a restart, Stop and Go on, agents refused; and the same against
  the throwaway Samba of test_share.py.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import time
import uuid
from datetime import timedelta

import httpx
import pytest

from api import backuprun, backups, bundle, main, restore, snapshot
from api.backuprun import State
from api.restore import Catalog, item_of, ms, not_empty_words, summary

# -- without a database --------------------------------------------------------------------------------------------
M = {"session": {"id": 7, "name": "Soak", "kind": "soak", "started_at": "2026-01-01T10:30:00.123456+00:00",
                 "n_samples": 360_000_000, "sample_period_s": 1e-5},
     "board": {"project": "Garden node", "scratch": False, "revision": "Rev A", "controller": "C6 #1"},
     "files": [{"path": "raw/detail/0000000000000.parquet", "bytes": 1000}, {"path": "rows/events.parquet", "bytes": 20}]}


def test_a_bundle_on_the_share_as_the_page_shows_it():
    i = item_of("recordings", "7", M)
    assert i["id"] == 7 and i["title"] == "Soak" and i["hours"] == 1.0 and i["bytes"] == 1020
    assert i["raw_bytes"] == 1000 and i["rows_bytes"] == 20 and i["deleted_at"] is None and i["board"]["project"] == "Garden node"
    b = item_of("bin", "7-20261209T120000Z", M)
    assert b["deleted_at"].startswith("2026-12-09T12:00:00")
    # the same recording is the same start time, to the millisecond, however it's written
    assert ms("2026-01-01T10:30:00.123456+00:00") == ms("2026-01-01T11:30:00.1234+01:00") != ms("2026-01-01T10:30:00.125+00:00")


def test_an_install_in_the_list_counts_and_sizes_each_kind():
    scan = {"snapshots": [], "unreadable": [], "items": [item_of("archive", "7", M), item_of("archive", "8", M),
                                                         item_of("bin", "9-20261209T120000Z", M)]}
    s = summary({"folder": "pi", "name": "pi", "mine": False}, scan)
    assert s["archive_only"] and s["archive"] == {"n": 2, "bytes": 2040, "rows_bytes": 40} and s["recordings"]["n"] == 0
    assert s["bin"]["n"] == 1 and s["newest"] is None


def test_why_an_install_isnt_empty():
    h = {"projects": 2, "recordings": 1, "library": 0}
    assert not_empty_words(h) == "This install isn't empty: it has 2 projects and 1 recording."
    assert not_empty_words({"projects": 0, "recordings": 0, "library": 1}) == \
        "This install isn't empty: it has 1 library entry of its own."


class Mem:
    """A folder on the share, in memory."""

    def __init__(self, files):
        self.files = files

    def read(self, path):
        from api.share import TargetError
        if path not in self.files:
            raise TargetError("not_found", path)
        return self.files[path]


def snap_files(rows, version=snapshot.VERSION, damage=False):
    data = "".join(json.dumps(r) + "\n" for r in rows).encode()
    meta = {"format": snapshot.FORMAT, "version": version, "app": {"version": "1.4.0", "schema": "025_pins"},
            "files": {"projects.jsonl": {"table": "projects", "rows": len(rows), "bytes": len(data),
                                         "sha256": hashlib.sha256(data).hexdigest()}}}
    name = "20261209T030000Z"
    return name, Mem({f"settings/{name}/snapshot.json": json.dumps(meta).encode(),
                      f"settings/{name}/projects.jsonl": data + (b" " if damage else b"")})


def test_a_snapshot_is_read_back_checked():
    name, f = snap_files([{"id": 3, "name": "Garden node"}])
    meta, tables = snapshot.read(f, name)
    assert tables == {"projects": [{"id": 3, "name": "Garden node"}]} and meta["app"]["version"] == "1.4.0"
    name, f = snap_files([{"id": 3}], damage=True)
    with pytest.raises(snapshot.SnapshotError, match="checksum"):
        snapshot.read(f, name)
    name, f = snap_files([{"id": 3}], version=snapshot.VERSION + 1)
    with pytest.raises(snapshot.SnapshotError, match="newer"):
        snapshot.read(f, name)
    with pytest.raises(snapshot.SnapshotError, match="no snapshot"):
        snapshot.read(f, "../etc")


def test_the_bin_keeps_a_deleted_recording_a_day_at_most():
    assert backuprun.settings_of({})["bin_days"] == 1
    assert backuprun.settings_of({"bin_days": 30})["bin_days"] == 1  # saved before: a day now
    assert backuprun.settings_of({"bin_days": 0})["bin_days"] == 0


# -- on real databases ---------------------------------------------------------------------------------------------
from test_backuprun import T0, made, needs_db, switch_on, until  # noqa: E402
from test_bundle import board  # noqa: E402
from test_scratch import URL, Capture, sql  # noqa: E402


def new_db() -> str:
    import psycopg

    name = f"restore_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"CREATE DATABASE {name}")
    return URL.rsplit("/", 1)[0] + "/" + name


def drop_db(url: str) -> None:
    import psycopg

    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"DROP DATABASE {url.rsplit('/', 1)[1]} WITH (FORCE)")


@pytest.fixture
def benches(tmp_path_factory):
    """Two databases (two SD cards), dropped afterwards."""
    if not URL:
        pytest.skip("needs TEST_DATABASE_URL")
    urls = [new_db(), new_db()]
    yield urls
    for u in urls:
        with contextlib.suppress(Exception):
            drop_db(u)


@contextlib.contextmanager
def tracker(monkeypatch, url, data_dir, share):
    """The api on this database, data folder and share folder (as test_scratch.api and test_backuprun.env do)."""
    from fastapi.testclient import TestClient
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    cap = Capture()
    monkeypatch.setattr(main, "pool", AsyncConnectionPool(url, open=False, kwargs={"row_factory": dict_row, "autocommit": True}))
    monkeypatch.setattr(main, "capture", httpx.AsyncClient(base_url="http://capture", transport=httpx.MockTransport(cap.handler)))
    monkeypatch.setattr(main, "OTA_PORT", 0)

    async def idle():
        await asyncio.Event().wait()
    monkeypatch.setattr(main.resources, "run", idle)
    monkeypatch.setattr(main, "DATA_DIR", data_dir)
    monkeypatch.setattr(main.removal, "data_dir", data_dir)

    real = getattr(main.capture_get, "real", main.capture_get)

    async def capture_get(path, **params):
        return {"min_free_gb": 0.001} if path == "/settings" else await real(path, **params)
    capture_get.real = real
    monkeypatch.setattr(main, "capture_get", capture_get)
    b, r, a, rs = main.backup_share, main.backup_runner, main.archiver, main.restorer
    monkeypatch.setattr(b.d, "backup_dir", share)
    monkeypatch.setattr(b.d, "data_dir", data_dir)
    monkeypatch.setattr(b, "password", backups.Secret(data_dir / "secrets" / "smb-password"))
    monkeypatch.setattr(r.d, "data_dir", data_dir)
    monkeypatch.setattr(r, "state", State(data_dir / backuprun.STATE_FILE))
    monkeypatch.setattr(r, "waiting", [])
    monkeypatch.setattr(r, "phase", "idle")
    monkeypatch.setattr(backuprun, "GATE_S", 0.05)
    monkeypatch.setattr(a.d, "data_dir", data_dir)
    monkeypatch.setattr(a, "queue", [])
    monkeypatch.setattr(a, "_indexes", {})
    monkeypatch.setattr(a, "_reader", None)
    monkeypatch.setattr(a.d, "disk_free", lambda: 1 << 50)
    monkeypatch.setattr(main.archive, "GATE_S", 0.05)
    monkeypatch.setattr(rs.d, "data_dir", data_dir)
    monkeypatch.setattr(rs, "state", State(data_dir / restore.STATE_FILE))
    monkeypatch.setattr(rs, "catalog", Catalog())
    monkeypatch.setattr(rs, "task", None)
    monkeypatch.setattr(rs.d, "disk_free", lambda: 1 << 50)
    monkeypatch.setattr(restore, "GATE_S", 0.05)
    data_dir.mkdir(parents=True, exist_ok=True)
    with TestClient(main.app) as c:
        sql(url, "INSERT INTO settings (key, value) VALUES ('bench', '{\"device\": null, \"controller_id\": null}') "
                 "ON CONFLICT DO NOTHING")
        yield c, cap


def to_folder(c, name):
    r = c.put("/api/backups/share", json={"kind": "folder", "install_name": name})
    assert r.status_code == 200, r.text


def back_up(c) -> dict:
    before = (c.get("/api/backups").json()["runs"] or [{}])[0].get("id")
    assert (r := c.post("/api/backups/run")).status_code == 200, r.text
    return until(lambda: (s := c.get("/api/backups").json())["runs"] and s["runs"][0]["id"] != before and
                 s["phase"] == "idle" and s["runs"][0], timeout=60)


def archive_one(c, sid):
    assert c.put("/api/archive/settings", json={"enabled": True}).status_code == 200
    assert c.post("/api/archive/sessions", json={"ids": [sid]}).status_code == 200
    time.sleep(0.1)
    until(lambda: (s := c.get("/api/archive").json())["busy"] is None and not s["queue"])
    assert (log := c.get("/api/archive").json()["log"][0])["result"] == "ok", log


def restored(c, timeout=60) -> dict:
    """Wait until the restore or import is done: its job."""
    time.sleep(0.05)
    return until(lambda: (s := c.get("/api/restore").json())["job"] and not s["running"] and s["job"], timeout)


def ids(url, q="SELECT id FROM sessions ORDER BY id"):
    return [r["id"] for r in sql(url, q)]


def raw_here(data_dir, sid):
    d = data_dir / "sessions" / str(sid)
    return sorted(p.name for p in d.rglob("*.parquet")) if d.exists() else []


def a_bench(c, url, data_dir, share, monkeypatch, archive=True):
    """Install "bench": a board, a library entry and an agent token of its own, two recordings, one archived, backed up."""
    pid, rev, ctl = board(c)
    sql(url, "UPDATE sessions SET project_id = %s, revision_id = %s, controller_id = %s", (pid, rev, ctl))
    a = made(url, data_dir, "soak A")
    b = made(url, data_dir, "soak B", raw=1, start=T0 + timedelta(days=1))
    sql(url, "UPDATE sessions SET project_id = %s, revision_id = %s, controller_id = %s", (pid, rev, ctl))
    sql(url, "INSERT INTO chip_types (name, body, source) VALUES ('My sensor', '{}', 'you')")
    assert c.post("/api/mcp/tokens", json={"name": "laptop"}).status_code == 200
    to_folder(c, "bench")
    switch_on(c)
    assert back_up(c)["result"] == "ok"
    if archive:
        archive_one(c, a)
    return pid, rev, ctl, a, b


@needs_db
def test_restore_everything_onto_a_new_sd_card(benches, tmp_path, monkeypatch):
    url_a, url_b = benches
    share = tmp_path / "share"
    share.mkdir()
    with tracker(monkeypatch, url_a, tmp_path / "a", share) as (c, _):
        pid, rev, ctl, a, b = a_bench(c, url_a, tmp_path / "a", share, monkeypatch)
        # one more that started with b (b imported twice): it's a recording of its own, so it comes back too. It's from
        # before projects (none): it comes back with none, not in Scratch (the next backup would bin it)
        twin = made(url_a, tmp_path / "a", "soak B again", raw=1, start=T0 + timedelta(days=1))
        sql(url_a, "UPDATE sessions SET project_id = NULL, revision_id = NULL, controller_id = NULL WHERE id = %s", (twin,))
        # findings, in one that's here and in one that was archived before they were added
        for sid in (a, b):
            r = c.post(f"/api/sessions/{sid}/findings", json={"text": f"odd in {sid}", "start_s": 1, "end_s": 2})
            assert r.status_code == 200, r.text
        sql(url_a, "INSERT INTO findings (session_id, hides) VALUES (%s, 'phase:Boot')", (a,))
        found = "SELECT session_id, author, start_idx, end_idx, text, data, hides, created_at FROM findings ORDER BY session_id, hides NULLS FIRST"
        found_a = sql(url_a, found)
        assert back_up(c)["result"] == "ok"
        tokens = [t["name"] for t in c.get("/api/mcp").json()["tokens"]]
        events_a = sql(url_a, "SELECT kind, start_idx, data FROM events WHERE session_id = %s ORDER BY start_idx", (b,))
        logs_a = sql(url_a, "SELECT count(*) AS n FROM log_lines WHERE session_id = %s", (a,))[0]["n"]
    with tracker(monkeypatch, url_b, tmp_path / "b", share) as (c, _):
        to_folder(c, "pi")  # the new SD card's own name; its Test would refuse "bench": it isn't this install's
        me = c.get("/api/backups/share").json()["install"]
        page = c.get("/api/restore/installs").json()
        assert page["here"]["empty"] is True
        bench = next(i for i in page["installs"] if i["folder"] == "bench")
        assert bench["recordings"]["n"] == 2 and bench["archive"]["n"] == 1 and bench["archive"]["bytes"] > 0
        assert bench["snapshots"] >= 1 and not bench["archive_only"] and bench["newest"]["at"]
        detail = c.get("/api/restore/installs/bench").json()
        assert {i["where"] for i in detail["items"]} == {"recordings", "archive"} and not any(i["here"] for i in detail["items"])
        r = c.post("/api/restore", json={"folder": "bench", "mode": "everything"})
        assert r.status_code == 200, r.text
        job = restored(c)
        assert job["result"] == "ok" and job["done"] == 3 and job["archived"] == 1, job
        # the same numbers, the same board, the same settings
        assert ids(url_b) == sorted([a, b, twin])
        s = sql(url_b, "SELECT s.id, s.config, pj.id AS pid, pj.name, s.revision_id, s.controller_id FROM sessions s "
                       "LEFT JOIN projects pj ON pj.id = s.project_id ORDER BY s.id")
        assert [(x["pid"], x["name"], x["revision_id"], x["controller_id"]) for x in s] == \
            [(pid, "Garden node", rev, ctl)] * 2 + [(None, None, None, None)]
        assert "imported" not in s[0]["config"]
        assert [t["name"] for t in c.get("/api/mcp").json()["tokens"]] == tokens
        assert sql(url_b, "SELECT count(*) AS n FROM chip_types WHERE name = 'My sensor'")[0]["n"] == 1
        assert sql(url_b, "SELECT kind, start_idx, data FROM events WHERE session_id = %s ORDER BY start_idx", (b,)) == events_a
        assert len(found_a) == 3 and sql(url_b, found) == found_a
        # whole: its files are here; archived: its rows only, zoom reads the share
        assert len(raw_here(tmp_path / "b", b)) == 1 and raw_here(tmp_path / "b", a) == []
        arch = sql(url_b, "SELECT config FROM sessions WHERE id = %s", (a,))[0]["config"]["archived"]
        assert arch["restored"] is True and arch["only_1s"] is False and arch["bytes"] > 0
        assert sql(url_b, "SELECT count(*) AS n FROM log_lines WHERE session_id = %s", (a,))[0]["n"] == logs_a
        assert sql(url_b, "SELECT count(*) AS n FROM rollup_1s WHERE session_id = %s", (a,))[0]["n"] > 0  # summaries made
        t = c.get(f"/api/sessions/{a}/trace", params={"start_s": 0.5, "end_s": 1.5, "points": 1000}).json()
        assert t["source"] == "share" and t["coverage"] == 1.0
        # Take over: this install carries on in bench's folder, and its next backup writes nothing again
        st = c.get("/api/backups/share").json()["install"]
        assert st == {"id": me["id"], "name": "bench"}
        info = json.loads((share / "inspector-watt" / "bench" / "install.json").read_text())
        assert info["id"] == me["id"] and info["taken_over"]["from"]
        assert not (share / "inspector-watt" / "pi").exists()  # the empty folder it had made of its own
        run = back_up(c)
        assert run["result"] == "ok" and run["written"] == 0 and run["small"] == 0 and run["binned"] == 0, run
        # sequences past the highest id: the next recording gets a new number
        nxt = sql(url_b, "INSERT INTO sessions (name, kind, started_at, status, config) VALUES ('next', 'detail', now(), "
                         "'stopped', '{}') RETURNING id")[0]["id"]
        assert nxt > max(a, b, twin)
        assert sql(url_b, "SELECT nextval('projects_id_seq') AS n")[0]["n"] > pid
        # Fetch back all works on a restored archived one
        assert c.post(f"/api/sessions/{a}/fetch-back").status_code == 200
        time.sleep(0.1)
        until(lambda: (s := c.get("/api/archive").json())["busy"] is None and not s["queue"])
        assert c.get("/api/archive").json()["log"][0]["result"] == "ok" and len(raw_here(tmp_path / "b", a)) == 2


@needs_db
def test_an_archive_only_install_brings_back_its_archived_ones(benches, tmp_path, monkeypatch):
    url_a, url_b = benches
    share = tmp_path / "share"
    share.mkdir()
    with tracker(monkeypatch, url_a, tmp_path / "a", share) as (c, _):
        pid, rev, ctl = board(c)
        a = made(url_a, tmp_path / "a", "soak A")
        sql(url_a, "UPDATE sessions SET project_id = %s, revision_id = %s, controller_id = %s", (pid, rev, ctl))
        to_folder(c, "bench")
        archive_one(c, a)  # backup off: written into archive/, no settings snapshots
    with tracker(monkeypatch, url_b, tmp_path / "b", share) as (c, _):
        to_folder(c, "pi")
        bench = next(i for i in c.get("/api/restore/installs").json()["installs"] if i["folder"] == "bench")
        assert bench["archive_only"] and bench["archive"]["n"] == 1 and bench["snapshots"] == 0
        assert c.post("/api/restore", json={"folder": "bench", "mode": "settings"}).status_code == 409
        assert c.post("/api/restore", json={"folder": "bench", "mode": "everything"}).status_code == 200
        job = restored(c)
        assert job["result"] == "ok" and job["settings"] is None and job["archived"] == 1, job
        s = sql(url_b, "SELECT s.id, s.config, pj.scratch FROM sessions s JOIN projects pj ON pj.id = s.project_id")
        assert [x["id"] for x in s] == [a] and s[0]["scratch"] and s[0]["config"]["archived"]["restored"]
        assert sql(url_b, "SELECT count(*) AS n FROM projects WHERE NOT scratch")[0]["n"] == 0  # no settings came
        t = c.get(f"/api/sessions/{a}/trace", params={"start_s": 0.5, "end_s": 1.5, "points": 1000}).json()
        assert t["source"] == "share"


@needs_db
def test_an_install_that_isnt_empty_is_only_replaced_when_its_name_is_typed(benches, tmp_path, monkeypatch):
    url_a, url_b = benches
    share = tmp_path / "share"
    share.mkdir()
    with tracker(monkeypatch, url_a, tmp_path / "a", share) as (c, _):
        *_, a, b = a_bench(c, url_a, tmp_path / "a", share, monkeypatch, archive=False)
    with tracker(monkeypatch, url_b, tmp_path / "b", share) as (c, _):
        to_folder(c, "pi")
        c.post("/api/projects", json={"name": "Door sensor"})
        mine = made(url_b, tmp_path / "b", "test on the new card", start=T0 - timedelta(days=3))
        here = c.get("/api/restore").json()["here"]
        assert here["empty"] is False and here["projects"] == 1 and here["recordings"] == 1
        r = c.post("/api/restore", json={"folder": "bench", "mode": "everything"})
        assert r.status_code == 409 and "isn't empty" in r.json()["detail"] and "Type bench" in r.json()["detail"]
        assert c.post("/api/restore", json={"folder": "bench", "mode": "everything", "confirm": "pi"}).status_code == 409
        assert ids(url_b) == [mine]  # nothing happened
        r = c.post("/api/restore", json={"folder": "bench", "mode": "everything", "confirm": "Bench"})
        assert r.status_code == 200, r.text
        job = restored(c)
        assert job["result"] == "ok" and job["replace"] and job["done"] == 2, job
        assert ids(url_b) == sorted([a, b])  # its own recording went, bench's came with their numbers
        assert sql(url_b, "SELECT name FROM projects WHERE NOT scratch") == [{"name": "Garden node"}]
        assert raw_here(tmp_path / "b", mine) == [] or mine in (a, b)
        assert sql(url_b, "SELECT count(*) AS n FROM removed_sessions")[0]["n"] == 0


@needs_db
def test_settings_only_and_missing_recordings(benches, tmp_path, monkeypatch):
    url_a, _ = benches
    share = tmp_path / "share"
    share.mkdir()
    with tracker(monkeypatch, url_a, tmp_path / "a", share) as (c, _):
        pid, rev, ctl, a, b = a_bench(c, url_a, tmp_path / "a", share, monkeypatch, archive=False)
        first = c.get("/api/restore/installs/bench").json()["newest"]["name"]
        # a change after the backup: renamed project, a new one; the recordings follow the rename
        body = {k: v for k, v in c.get(f"/api/projects/{pid}").json().items() if k in ("name", "notes", "wake_threshold_ua", "log_baud", "streams")}
        assert c.put(f"/api/projects/{pid}", json={**body, "name": "Garden node v2"}).status_code == 200
        c.post("/api/projects", json={"name": "Door sensor"})
        # settings only, from the snapshot before: the names come back, the recordings stay, linked by name
        r = c.post("/api/restore", json={"folder": "bench", "mode": "settings", "snapshot": first})
        assert r.status_code == 200, r.text
        job = restored(c)
        assert job["result"] == "ok" and job["n"] == 0 and job["settings"]["tables"]["projects"] >= 2, job
        assert sorted(x["name"] for x in sql(url_a, "SELECT name FROM projects")) == ["Garden node", "Scratch"]
        assert ids(url_a) == sorted([a, b])
        # renamed after the snapshot: the recordings' project isn't there by its new name, so they went to Scratch
        assert {x["scratch"] for x in sql(url_a, "SELECT pj.scratch FROM sessions s JOIN projects pj ON pj.id = s.project_id")} == {True}
        assert job["settings"]["to_scratch"] == 2
        assert c.get("/api/backups/share").json()["install"]["name"] == "bench"  # who it is stays
        # missing: a recording whose rows are lost here comes back from this install's own folder, with its number
        for t in bundle.TABLES:
            sql(url_a, f"DELETE FROM {t} WHERE session_id = %s", (b,))
        sql(url_a, "DELETE FROM sessions WHERE id = %s", (b,))
        detail = c.get("/api/restore/installs/bench").json()
        assert [i["here"] for i in detail["items"] if i["id"] == b] == [False]
        assert c.post("/api/restore", json={"folder": "bench", "mode": "missing"}).status_code == 200
        job = restored(c)
        assert job["result"] == "ok" and job["n"] == 1, job
        assert ids(url_a) == sorted([a, b])
        r = c.post("/api/restore", json={"folder": "bench", "mode": "missing"})
        assert r.status_code == 409 and "here already" in r.json()["detail"]


@needs_db
def test_bin_items_one_by_one_and_import_from_another_install(benches, tmp_path, monkeypatch):
    url_a, url_b = benches
    share = tmp_path / "share"
    share.mkdir()
    with tracker(monkeypatch, url_a, tmp_path / "a", share) as (c, _):
        *_, a, b = a_bench(c, url_a, tmp_path / "a", share, monkeypatch, archive=False)
        assert c.delete(f"/api/sessions/{b}").status_code == 200
        home = share / "inspector-watt" / "bench"
        name = until(lambda: [p.name for p in (home / "bin").iterdir()] if (home / "bin").exists() else None)[0]
        detail = c.get("/api/restore/installs/bench").json()
        binned = next(i for i in detail["items"] if i["where"] == "bin")
        assert binned["name"] == name and binned["deleted_at"] and binned["id"] == b and not binned["here"]
        until(lambda: sql(url_a, "SELECT count(*) AS n FROM removed_sessions")[0]["n"] == 0)
        # back from the bin: its own number (free here), and the next backup renames it out of the bin
        r = c.post("/api/restore/import", json={"folder": "bench", "items": [{"where": "bin", "name": name}]})
        assert r.status_code == 200, r.text
        job = restored(c)
        assert job["result"] == "ok" and job["kind"] == "import", job
        assert ids(url_a) == sorted([a, b]) and len(raw_here(tmp_path / "a", b)) == 1
        run = back_up(c)
        assert run["written"] == 0 and (home / "recordings" / str(b)).exists() and not (home / "bin" / name).exists()
    with tracker(monkeypatch, url_b, tmp_path / "b", share) as (c, _):
        to_folder(c, "pi")
        mine = made(url_b, tmp_path / "b", "here first", start=T0 - timedelta(days=3))  # so the numbers clash
        r = c.post("/api/restore/import", json={"folder": "bench", "items": [{"where": "recordings", "name": str(a)}]})
        assert r.status_code == 200, r.text
        job = restored(c)
        assert job["result"] == "ok" and job["done"] == 1, job
        new = [i for i in ids(url_b) if i != mine]
        assert len(new) == 1 and new[0] > mine
        s = sql(url_b, "SELECT s.config, pj.scratch FROM sessions s JOIN projects pj ON pj.id = s.project_id WHERE s.id = %s", new)[0]
        assert s["config"]["imported"]["session"] == a and s["scratch"]  # no Garden node here: Scratch
        assert len(raw_here(tmp_path / "b", new[0])) == 2  # whole
        detail = c.get("/api/restore/installs/bench").json()
        assert [i["here"] for i in detail["items"] if i["id"] == a] == [True]
        r = c.post("/api/restore/import", json={"folder": "bench", "items": [{"where": "recordings", "name": str(a)}]})
        assert r.status_code == 409 and "Here already" in r.json()["detail"]
        r = c.post("/api/restore/import", json={"folder": "bench", "items": [{"where": "recordings", "name": "999"}]})
        assert r.status_code == 404


@needs_db
def test_agents_cant_restore_or_import_and_recording_waits(benches, tmp_path, monkeypatch):
    url_a, _ = benches
    share = tmp_path / "share"
    share.mkdir()
    mcp = {"X-PST-Client": "mcp"}
    with tracker(monkeypatch, url_a, tmp_path / "a", share) as (c, cap):
        to_folder(c, "bench")
        for path, body in (("/api/restore", {"folder": "bench", "mode": "everything"}),
                           ("/api/restore/import", {"folder": "bench", "items": [{"where": "recordings", "name": "1"}]}),
                           ("/api/restore/stop", None), ("/api/restore/go-on", None)):
            r = c.post(path, json=body, headers=mcp)
            assert r.status_code == 403 and "agents" in r.json()["detail"], path
        cap.recording = True
        r = c.post("/api/restore", json={"folder": "bench", "mode": "everything"})
        assert r.status_code == 409 and "recording is running" in r.json()["detail"]


@needs_db
def test_a_restore_goes_on_after_a_restart_and_stops_when_asked(benches, tmp_path, monkeypatch):
    url_a, url_b = benches
    share = tmp_path / "share"
    share.mkdir()
    with tracker(monkeypatch, url_a, tmp_path / "a", share) as (c, _):
        *_, a, b = a_bench(c, url_a, tmp_path / "a", share, monkeypatch, archive=False)
    real = restore.Restorer.run_job

    async def cut_off(self):  # the api stops before it gets anywhere
        await asyncio.Event().wait()
    monkeypatch.setattr(restore.Restorer, "run_job", cut_off)
    with tracker(monkeypatch, url_b, tmp_path / "b", share) as (c, cap):
        to_folder(c, "pi")
        assert c.post("/api/restore", json={"folder": "bench", "mode": "everything"}).status_code == 200
        assert c.get("/api/restore").json()["running"] is True
        assert c.post("/api/sessions", json={}).status_code == 409  # no recording while it restores
        assert c.post("/api/backups/run").status_code == 409
    monkeypatch.setattr(restore.Restorer, "run_job", real)
    state = json.loads((tmp_path / "b" / restore.STATE_FILE).read_text())
    assert state["job"]["result"] is None

    # Stop after the first recording; Go on does the rest
    real_load = restore.Restorer.load_item

    async def one_then_stop(self, folder, it):
        await real_load(self, folder, it)
        self.job["stop"] = True
    monkeypatch.setattr(restore.Restorer, "load_item", one_then_stop)
    with tracker(monkeypatch, url_b, tmp_path / "b", share) as (c, _):  # the api is back: it goes on by itself
        job = restored(c)
        assert job["result"] == "stopped" and job["done"] == 1 and job["n"] == 2, job
        assert json.loads((tmp_path / "b" / restore.STATE_FILE).read_text())["job"]["resumed"] == 1
        monkeypatch.setattr(restore.Restorer, "load_item", real_load)
        assert c.post("/api/restore/go-on").status_code == 200
        job = restored(c)
        assert job["result"] == "ok" and job["done"] == 2, job
        assert ids(url_b) == sorted([a, b])


# -- against the throwaway Samba ---------------------------------------------------------------------------------
from test_share import PASSWORD, samba  # noqa: E402,F401 (fixture)


@needs_db
def test_restore_from_samba(benches, tmp_path, monkeypatch, samba, caplog):  # noqa: F811
    url_a, url_b = benches
    smb = {"kind": "smb", "password": PASSWORD, "smb": {"server": "127.0.0.1", "share": "backups", "folder": "restore",
                                                       "user": "watt", "port": samba["port"]}}
    with tracker(monkeypatch, url_a, tmp_path / "a", tmp_path / "unused") as (c, _):
        pid, rev, ctl = board(c)
        a = made(url_a, tmp_path / "a", "soak A")
        b = made(url_a, tmp_path / "a", "soak B", raw=1, start=T0 + timedelta(days=1))
        sql(url_a, "UPDATE sessions SET project_id = %s, revision_id = %s, controller_id = %s", (pid, rev, ctl))
        assert c.put("/api/backups/share", json={**smb, "install_name": "bench"}).status_code == 200
        switch_on(c)
        assert back_up(c)["result"] == "ok"
        archive_one(c, a)
    with tracker(monkeypatch, url_b, tmp_path / "b", tmp_path / "unused") as (c, _):
        r = c.put("/api/backups/share", json={**smb, "install_name": "pi"})
        assert r.status_code == 200
        page = c.get("/api/restore/installs")
        assert page.status_code == 200 and PASSWORD not in page.text
        assert c.post("/api/restore", json={"folder": "bench", "mode": "everything"}).status_code == 200
        job = restored(c, timeout=120)
        assert job["result"] == "ok" and job["done"] == 2, job
        assert ids(url_b) == sorted([a, b])
        t = c.get(f"/api/sessions/{a}/trace", params={"start_s": 0.5, "end_s": 1.5, "points": 1000}).json()
        assert t["source"] == "share" and t["coverage"] == 1.0
        run = back_up(c)
        assert run["result"] == "ok" and run["written"] == 0, run
        assert PASSWORD not in c.get("/api/restore").text
    assert PASSWORD not in caplog.text
    for f in (tmp_path / "b").glob("*.json"):
        assert PASSWORD not in f.read_text()
