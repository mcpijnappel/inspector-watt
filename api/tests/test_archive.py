"""The archive (archive.py): room on this computer, the share keeps the full-rate files.

- Without a database: which recordings go first and which never (running, Scratch, Keep), the threshold, which
  archived ones drop their 10 ms summary, reading single minutes out of a bundle, hours left counting what can still be
  archived.
- On a real database (TEST_DATABASE_URL, like test_backuprun.py), to a folder: archiving with backup on (a rename) and
  off (written into archive/ and checked), the rules, zooming below 10 ms from the share and with the share away, Fetch
  back all both ways, a delete to the bin, archiving the oldest N, the automatic pass, the 10 ms -> 1 s step-down (and
  that refreshing the 1 s summary, by its policy or by hand, leaves it as it was), and the same against the throwaway
  Samba of test_share.py.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from api import archive, bundle, main, trace
from api.archive import Rec, oldest, raw_index, read_bundle_raw, threshold, to_step_down
from api.backups import OwnFolder
from api.computer import Computer
from api.share import FolderTarget, TargetError

UTC = timezone.utc
T0 = datetime(2026, 1, 1, 10, 30, tzinfo=UTC)
GB = 2**30


def rec(i, days=0, status="stopped", scratch=False, keep=False, archived=None, raw=GB, hours=1.0):
    t = T0 + timedelta(days=days)
    return Rec(i, f"r{i}", status, t, t + timedelta(hours=hours), hours, scratch, keep, archived, raw)


# -- the rules ---------------------------------------------------------------------------------------------------
def test_the_oldest_go_first_never_running_scratch_or_kept():
    rs = [rec(1, days=5), rec(2, days=1, status="running"), rec(3, days=2, scratch=True), rec(4, days=3, keep=True),
          rec(5, days=0), rec(6, days=4, archived={"at": "x"}), rec(7, days=6, raw=0)]
    assert [r.id for r in oldest(rs)] == [5, 1]
    assert [r.id for r in oldest(rs, need=1)] == [5]  # enough with one
    assert [r.id for r in oldest(rs, n=1)] == [5]
    assert rs[1].why_not() == "It's recording."
    assert "Scratch" in rs[2].why_not() and "Keep" in rs[3].why_not() and "already" in rs[5].why_not()
    assert "no full-rate files" in rs[6].why_not()


def test_the_threshold_is_the_space_to_keep_plus_2_gb_unless_set():
    assert threshold(archive.settings_of({}), 10 * GB) == 12 * GB
    assert threshold(archive.settings_of({"below_gb": 20}), 10 * GB) == 20 * GB


def test_the_oldest_archived_ones_drop_their_10ms_summary_first():
    now = T0 + timedelta(days=30)
    rs = [rec(1, days=3, archived={}), rec(2, days=1, archived={"only_1s": True}), rec(3, days=2, archived={}),
          rec(4, days=29.9, archived={}), rec(5, days=0)]
    assert [r.id for r in to_step_down(rs, 1, now)] == [3]  # the oldest that still has it; not one ended today
    assert [r.id for r in to_step_down(rs, 10 * rs[0].summary_bytes, now)] == [3, 1]


def test_hours_left_counts_what_can_still_be_archived(tmp_path):
    c = Computer(data_dir=str(tmp_path))
    c.disk = (11 * GB, 100 * GB)
    c.min_free_bytes, c.rate_bph = 10 * GB, 1 * GB
    w = next(w for w in c.warnings() if w["id"] == "disk_low")
    assert w["chip"].startswith("Disk: 1") and "archived" not in w["detail"]
    c.archivable_bytes = 2 * GB  # the archive is on: 2 GB more can go
    h = c.disk_left()
    assert h["hours_free"] == pytest.approx(1) and h["hours_left"] == pytest.approx(3)
    w = next(w for w in c.warnings() if w["id"] == "disk_low")
    assert "can still be archived" in w["detail"]
    c.archivable_bytes = 10 * GB
    assert not any(w["id"].startswith("disk") for w in c.warnings())
    c.disk = (9 * GB, 100 * GB)  # below the margin: capture stops writing now, whatever could be archived
    assert any(w["id"] == "disk_full" for w in c.warnings())


# -- single minutes out of a bundle ------------------------------------------------------------------------------
def minute_file(folder, kind, start, n):
    p = folder / bundle.raw_name(kind, start)
    p.parent.mkdir(parents=True, exist_ok=True)
    t = pa.table({"idx": pa.array(np.arange(start, start + n, dtype=np.int64)),
                  "current_a": pa.array((np.arange(start, start + n) % 1000).astype(np.float32)),
                  "logic": pa.array(np.zeros(n, np.uint8))})
    pq.write_table(t, p, compression="zstd", row_group_size=100_000)
    return bundle.raw_name(kind, start)


def test_reading_minutes_from_a_bundle_reads_only_those(tmp_path, monkeypatch):
    home = tmp_path / "inspector-watt" / "bench" / "archive" / "7"
    paths = [minute_file(home, "detail", k * 6_000_000, 6_000_000 if k < 2 else 50_000) for k in range(3)]
    rows = pa.table({"kind": ["detail"] * 3, "start_idx": [0, 6_000_000, 12_000_000],
                     "n_samples": [6_000_000, 6_000_000, 50_000], "path": paths})
    own = OwnFolder(FolderTarget(tmp_path), {"id": "x", "name": "bench"})
    opened = []
    real = own.open_read
    monkeypatch.setattr(own, "open_read", lambda p: (opened.append(p), real(p))[1])
    cur, cov = read_bundle_raw(own, "archive/7", raw_index(rows), 5_999_000, 6_001_000)
    assert cov == 1.0 and np.array_equal(cur, np.arange(5_999_000, 6_001_000) % 1000)  # across the minute boundary
    assert opened == ["archive/7/" + paths[0], "archive/7/" + paths[1]]  # the minutes in view, not the third
    cur, cov = read_bundle_raw(own, "archive/7", raw_index(rows), 12_040_000, 12_060_000)
    assert cov == 0.5  # past the end of the recording


# -- on a real database ------------------------------------------------------------------------------------------
from test_backuprun import T0 as BT0, back_up, made, mine, needs_db, switch_on, to_folder, until  # noqa: E402
from test_backuprun import env  # noqa: E402,F401 (fixture)
from test_bundle import add_raw, data_dir  # noqa: E402,F401 (fixtures)
from test_scratch import api, db_url, sql  # noqa: E402,F401 (fixtures)


@pytest.fixture
def arch(env, monkeypatch):  # noqa: F811
    c, cap, url, share, data_dir = env  # noqa: F811
    a = main.archiver
    monkeypatch.setattr(a.d, "data_dir", data_dir)
    monkeypatch.setattr(a, "queue", [])
    monkeypatch.setattr(a, "_indexes", {})
    monkeypatch.setattr(a, "_reader", None)
    monkeypatch.setattr(archive, "GATE_S", 0.05)
    monkeypatch.setattr(archive, "STEP_PAUSE_S", 0.0)
    free = {"bytes": 1 << 50}
    monkeypatch.setattr(a.d, "disk_free", lambda: free["bytes"])
    return c, cap, url, share, data_dir, free


def archive_on(c, **k):
    r = c.put("/api/archive/settings", json={"enabled": True, **k})
    assert r.status_code == 200, r.text
    return r.json()


def settle(c, timeout=60) -> dict:
    """Wait until the archive has done everything asked of it."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        s = c.get("/api/archive").json()
        if s["busy"] is None and not s["queue"]:
            return s
        time.sleep(0.05)
    raise AssertionError(f"the archive is still busy: {s}")


def archive_ids(c, *ids) -> dict:
    r = c.post("/api/archive/sessions", json={"ids": list(ids)})
    assert r.status_code == 200, r.text
    time.sleep(0.1)
    return {**r.json(), "page": settle(c)}


def config(url, sid) -> dict:
    return sql(url, "SELECT config FROM sessions WHERE id = %s", (sid,))[0]["config"]


def files_here(data_dir, sid) -> list:
    d = data_dir / "sessions" / str(sid)
    return sorted(p.name for p in d.rglob("*.parquet")) if d.exists() else []


@needs_db
def test_with_backup_on_archiving_is_a_rename_and_zoom_reads_the_share(arch):
    c, cap, url, share, data_dir, _ = arch
    a = made(url, data_dir, "soak A")
    to_folder(c)
    switch_on(c)
    assert back_up(c)["written"] == 1
    home = mine(share)
    written = (home / "recordings" / str(a) / "manifest.json").stat().st_mtime_ns
    assert c.post("/api/archive/sessions", json={"ids": [a]}).status_code == 409  # the switch is off: it says so
    archive_on(c)
    out = archive_ids(c, a)
    assert out["queued"] == [a] and out["page"]["log"][0]["result"] == "ok", out
    assert not (home / "recordings" / str(a)).exists()
    assert (home / "archive" / str(a) / "manifest.json").stat().st_mtime_ns == written  # moved, not written again
    assert files_here(data_dir, a) == [] and sql(url, "SELECT count(*) AS n FROM raw_segments WHERE session_id = %s", (a,))[0]["n"] == 2
    cfg = config(url, a)["archived"]
    assert cfg["only_1s"] is False and cfg["bytes"] > 0
    # what stays: the overview from the summaries, zooming in from the share (nothing stored here)
    t = c.get(f"/api/sessions/{a}/trace", params={"points": 500}).json()
    assert t["source"] == "db" and t["archived"] is True and t["x"]
    t = c.get(f"/api/sessions/{a}/trace", params={"start_s": 0.5, "end_s": 1.5, "points": 1000}).json()
    assert t["source"] == "share" and t["tier"] == "raw" and t["coverage"] == 1.0 and t["share"] == "ok"
    assert files_here(data_dir, a) == []
    s = c.get("/api/sessions").json()[0]
    assert s["config"]["archived"] and c.get("/api/storage").json()["archived"]["recordings"] == 1
    assert c.get(f"/api/sessions/{a}/export").status_code == 409  # Fetch back first
    # the next backup leaves it where it is
    run = back_up(c)
    assert run["result"] == "ok" and run["written"] == 0 and run["binned"] == 0, run
    assert (home / "archive" / str(a)).exists()
    # fetch back: the files come back, checked, and with backup on its bundle is a backup copy again
    assert c.post(f"/api/sessions/{a}/fetch-back").status_code == 200
    time.sleep(0.1)
    page = settle(c)
    assert page["log"][0]["op"] == "fetch" and page["log"][0]["result"] == "ok", page["log"][0]
    assert len(files_here(data_dir, a)) == 2 and "archived" not in config(url, a)
    assert (home / "recordings" / str(a)).exists() and not (home / "archive" / str(a)).exists()
    t = c.get(f"/api/sessions/{a}/trace", params={"start_s": 0.5, "end_s": 1.5, "points": 1000}).json()
    assert t["source"] == "parquet" and "archived" not in t
    assert c.get(f"/api/sessions/{a}/export").status_code == 200


@needs_db
def test_with_backup_off_the_bundle_is_written_into_archive_and_stays(arch):
    c, cap, url, share, data_dir, _ = arch
    a = made(url, data_dir, "soak A")
    to_folder(c)
    archive_on(c)
    out = archive_ids(c, a)
    assert out["page"]["log"][0]["result"] == "ok", out
    home = mine(share)
    m = bundle.check_folder(home / "archive" / str(a))  # whole, every checksum right
    assert len([f for f in m["files"] if f["path"].startswith("raw/")]) == 2
    assert not (home / "recordings").exists() and files_here(data_dir, a) == []
    t = c.get(f"/api/sessions/{a}/trace", params={"start_s": 0, "end_s": 2, "points": 1000}).json()
    assert t["source"] == "share" and t["coverage"] > 0.7
    c.post(f"/api/sessions/{a}/fetch-back")
    time.sleep(0.1)
    assert settle(c)["log"][0]["result"] == "ok"
    assert len(files_here(data_dir, a)) == 2
    assert (home / "archive" / str(a)).exists()  # backup off: it stays there
    stamp = (home / "archive" / str(a) / "manifest.json").stat().st_mtime_ns
    out = archive_ids(c, a)  # again: only the files here go
    assert out["page"]["log"][0]["result"] == "ok" and files_here(data_dir, a) == []
    assert (home / "archive" / str(a) / "manifest.json").stat().st_mtime_ns == stamp


@needs_db
def test_never_running_scratch_or_kept(arch):
    c, cap, url, share, data_dir, _ = arch
    running = made(url, data_dir, "now")
    sql(url, "UPDATE sessions SET status = 'running' WHERE id = %s", (running,))
    scratch = made(url, data_dir, "try-out", scratch=True)
    kept = made(url, data_dir, "golden run")
    to_folder(c)
    archive_on(c)
    assert c.put(f"/api/sessions/{kept}/keep", json={"keep": True}).status_code == 200
    assert config(url, kept)["keep"] is True
    out = archive_ids(c, running, scratch, kept)
    assert out["queued"] == [] and {r["id"]: r["why"] for r in out["refused"]} == {
        running: "It's recording.", scratch: "Scratch recordings never go to the share: move it to a project first.",
        kept: "It's marked Keep on this computer."}
    assert c.post("/api/archive/oldest", json={"n": 5}).json()["queued"] == []
    assert c.put(f"/api/sessions/{kept}/keep", json={"keep": False}).status_code == 200
    assert c.post("/api/archive/oldest", json={"n": 5}).json()["queued"] == [kept]
    settle(c)
    assert config(url, kept)["archived"] and len(files_here(data_dir, running)) == 2
    assert c.put(f"/api/sessions/{kept}/keep", json={"keep": True}, headers={"x-pst-client": "mcp"}).status_code == 403


@needs_db
def test_zooming_while_the_share_is_away_says_so_and_the_rest_works(arch, monkeypatch):
    c, cap, url, share, data_dir, _ = arch
    a = made(url, data_dir, "soak A")
    to_folder(c)
    archive_on(c)
    archive_ids(c, a)

    def away(self, path):
        raise TargetError("unreachable", "The NAS can't be reached.")
    monkeypatch.setattr(OwnFolder, "open_read", away)
    monkeypatch.setattr(main.archiver, "_reader", None)
    t = c.get(f"/api/sessions/{a}/trace", params={"start_s": 0.5, "end_s": 1.5, "points": 1000}).json()
    assert t["share"] == "away" and "can't be reached" in t["share_message"]
    assert t["source"] == "db" and t["raw_available"] is False  # the 10 ms summary instead
    assert c.get(f"/api/sessions/{a}/trace", params={"points": 500}).json()["x"]  # the overview as ever
    assert c.get(f"/api/sessions/{a}/stats").status_code == 200


@needs_db
def test_deleting_an_archived_one_moves_its_bundle_to_the_bin(arch):
    c, cap, url, share, data_dir, _ = arch
    a = made(url, data_dir, "soak A")
    to_folder(c)
    archive_on(c)  # backup stays off
    archive_ids(c, a)
    home = mine(share)
    assert c.delete(f"/api/sessions/{a}").status_code == 200
    until(lambda: (home / "bin").exists() and any((home / "bin").iterdir()))
    assert not (home / "archive" / str(a)).exists()
    assert next((home / "bin").iterdir()).name.startswith(f"{a}-")


@needs_db
def test_an_archived_one_moved_to_scratch_keeps_its_only_copy(arch):
    c, cap, url, share, data_dir, _ = arch
    a = made(url, data_dir, "soak A")
    to_folder(c)
    switch_on(c)
    archive_on(c)
    archive_ids(c, a)
    sql(url, "UPDATE sessions SET project_id = (SELECT id FROM projects WHERE scratch) WHERE id = %s", (a,))
    run = back_up(c)
    assert run["binned"] == 0 and (mine(share) / "archive" / str(a)).exists()


@needs_db
def test_the_disk_warning_offers_the_oldest_and_the_automatic_pass(arch, monkeypatch):
    c, cap, url, share, data_dir, free = arch
    old = made(url, data_dir, "old", start=BT0)
    mid = made(url, data_dir, "mid", start=BT0 + timedelta(days=1))
    new = made(url, data_dir, "new", start=BT0 + timedelta(days=2))
    size = sql(url, "SELECT sum(bytes)::bigint AS b FROM raw_segments WHERE session_id = %s", (old,))[0]["b"]
    to_folder(c)
    comp = main.computer
    monkeypatch.setattr(comp, "read_disk", lambda: None)
    monkeypatch.setattr(comp, "disk", (10 * GB + size // 2, 100 * GB))
    monkeypatch.setattr(comp, "min_free_bytes", 10 * GB)
    monkeypatch.setattr(comp, "rate_bph", 100 * size)  # so the warning needs about two recordings' room
    monkeypatch.setattr(comp, "archivable_bytes", None)
    w = next(w for w in c.get("/api/health/computer").json()["warnings"] if w["id"] == "disk_low")
    assert w["archive"]["on"] is False and w["archive"]["n"] >= 1  # the page says the archive is off
    archive_on(c, below_gb=None)
    w = next(w for w in c.get("/api/health/computer").json()["warnings"] if w["id"] == "disk_low")
    assert w["archive"]["on"] is True
    r = c.post("/api/archive/oldest", json={"n": 2}).json()
    assert r["queued"] == [old, mid] and r["bytes"] == 2 * size
    settle(c)
    assert files_here(data_dir, new) and not files_here(data_dir, old) and not files_here(data_dir, mid)
    # automatic: below the threshold the oldest goes, until it's 1 GB above it again
    s = c.get("/api/archive").json()
    free["bytes"] = s["below"] - 1
    archive_on(c)  # saving kicks the archive
    until(lambda: "archived" in config(url, new))


@needs_db
def test_the_automatic_pass_waits_with_writing_while_recording(arch):
    c, cap, url, share, data_dir, free = arch
    a = made(url, data_dir, "a")
    to_folder(c)
    cap.recording = True
    until(lambda: main.archiver.gate.blocked)
    free["bytes"] = 1
    archive_on(c)
    time.sleep(0.5)
    page = settle(c)
    assert "archived" not in config(url, a) and not (mine(share) / "archive" / str(a)).exists()
    assert page["log"][0]["result"] == "skipped" and "ended" in page["log"][0]["message"]
    cap.recording = False
    until(lambda: not main.archiver.gate.blocked)
    main.archiver.kick()
    until(lambda: "archived" in config(url, a))


def fine_recording(url, data_dir, minutes=90, start=BT0):
    """A recording with a real 10 ms summary (one row every 10 ms, values that vary) and one raw file."""
    sid = made(url, data_dir, "fine", hours=minutes / 60, raw=1, start=start)
    sql(url, "DELETE FROM rollup_10ms WHERE session_id = %s", (sid,))
    sql(url, "INSERT INTO rollup_10ms (session_id, ts, i_min, i_max, i_sum, n, logic) SELECT %s, %s + k * interval '10 ms', "
             "(k %% 7) * 1e-6, (k %% 13) * 1e-3, (k %% 101) * 1e-4, 1000 - (k %% 3), (k %% 4)::smallint "
             "FROM generate_series(0, %s) k", (sid, start, minutes * 6000 - 1))
    return sid


def one_s(url, sid):
    """The 1 s summary, its sums rounded (adding up in another order can change the last bit)."""
    return [{**r, "i_sum": round(r["i_sum"], 9)} for r in sql(
        url, "SELECT bucket, i_min, i_max, i_sum, n, logic FROM rollup_1s WHERE session_id = %s ORDER BY bucket", (sid,))]


def refresh(url, a, b):
    sql(url, "CALL refresh_continuous_aggregate('rollup_1s', %s::timestamptz, %s::timestamptz)", (a, b))


@needs_db
def test_the_step_down_keeps_the_1s_summary_through_a_refresh(arch):
    c, cap, url, share, data_dir, free = arch
    sid = fine_recording(url, data_dir)
    a, b = BT0 - timedelta(hours=2), BT0 + timedelta(hours=4)
    refresh(url, a, b)
    sql(url, "SELECT compress_chunk(c, true) FROM show_chunks('rollup_10ms') c")  # as it is after a day
    before = one_s(url, sid)
    assert len(before) == 90 * 60
    at = f"/api/sessions/{sid}/findings"
    own = c.post(at, json={"text": "before it went", "start_s": 100, "end_s": 110}).json()["findings"][0]
    assert own["mean_a"] is not None
    to_folder(c)
    archive_on(c, step_down=True)
    archive_ids(c, sid)
    free["bytes"] = 1  # nothing left to archive and still low: the step-down
    archive_on(c, step_down=True)
    until(lambda: config(url, sid)["archived"]["only_1s"] is True)
    assert sql(url, "SELECT count(*) AS n FROM rollup_10ms WHERE session_id = %s", (sid,))[0]["n"] == 90 * 60
    assert one_s(url, sid) == before
    refresh(url, a, b)  # by hand, over all of it: the same rows
    assert one_s(url, sid) == before
    sql(url, "CALL refresh_continuous_aggregate('rollup_1m', %s::timestamptz, %s::timestamptz)", (a, b))
    assert sql(url, "SELECT sum(i_sum) AS s FROM rollup_1m WHERE session_id = %s", (sid,))[0]["s"] == \
        pytest.approx(sum(r["i_sum"] for r in before))
    # it starts at 1 s now: a 20 s view gets 1 s buckets, not dots 1 s apart
    t = c.get(f"/api/sessions/{sid}/trace", params={"start_s": 100, "end_s": 400, "points": 1000}).json()
    assert t["tier"] == "1s" and t["source"] == "db"
    # a finding keeps what was measured when it was written; a new one is measured from what's left
    assert c.get(at).json()["findings"] == [own]
    new = next(f for f in c.post(at, json={"text": "after", "start_s": 200, "end_s": 210}).json()["findings"] if f["text"] == "after")
    assert new["mean_a"] == pytest.approx(own["mean_a"], rel=0.02) and new["t"] == pytest.approx(200)
    # the next pass doesn't step down again while the room is being reused
    c.put("/api/archive/settings", json={"enabled": True, "step_down": True})
    assert settle(c)["log"][0]["op"] == "step_down"
    # Fetch back all brings the 10 ms rows back
    free["bytes"] = 1 << 50
    c.post(f"/api/sessions/{sid}/fetch-back")
    time.sleep(0.1)
    assert (got := settle(c)["log"][0])["result"] == "ok", got
    assert sql(url, "SELECT count(*) AS n FROM rollup_10ms WHERE session_id = %s", (sid,))[0]["n"] == 90 * 6000
    refresh(url, a, b)
    assert one_s(url, sid) == before


# -- against the throwaway Samba ---------------------------------------------------------------------------------
from test_share import PASSWORD, samba  # noqa: E402,F401 (fixture)


@needs_db
def test_archive_and_zoom_on_samba(arch, samba):  # noqa: F811
    c, cap, url, share, data_dir, _ = arch
    a = made(url, data_dir, "soak A")
    r = c.put("/api/backups/share", json={"kind": "smb", "install_name": "bench", "password": PASSWORD,
                                          "smb": {"server": "127.0.0.1", "share": "backups", "folder": "lab", "user": "watt",
                                                  "port": samba["port"]}})
    assert r.status_code == 200, r.text
    archive_on(c)
    assert archive_ids(c, a)["page"]["log"][0]["result"] == "ok"
    home = samba["root"] / "share" / "lab" / "inspector-watt" / "bench"
    bundle.check_folder(home / "archive" / str(a))
    t = c.get(f"/api/sessions/{a}/trace", params={"start_s": 0.5, "end_s": 1.5, "points": 1000}).json()
    assert t["source"] == "share" and t["coverage"] == 1.0
    c.post(f"/api/sessions/{a}/fetch-back")
    time.sleep(0.1)
    assert settle(c)["log"][0]["result"] == "ok" and len(files_here(data_dir, a)) == 2
