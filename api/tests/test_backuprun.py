"""The backup runner (backuprun.py) and settings snapshots (snapshot.py).

- Without a database: the triggers and the catch-up after a restart, what a run does (Scratch skipped, the running
  recording left, deleted ones to the bin), the bin's days, keeping 10 snapshots plus the ones before updates, stopping
  within a chunk when a recording starts, the warnings.
- On a real database (TEST_DATABASE_URL, like test_bundle.py): a full backup then an incremental one to a folder, a
  rename that writes only the small part, waiting while a recording runs, deletes to the bin, the snapshot before
  migrations; and the same full + incremental against the throwaway Samba of test_share.py.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from api import backuprun, backups, bundle, main, snapshot
from api.backuprun import Gate, Local, Paused, Runner, State, bin_expired, last_slot, make_plan, next_slot, why_due
from api.share import FolderTarget

UTC = timezone.utc


def ts(*a) -> float:
    return datetime(*a, tzinfo=UTC).timestamp()


def cfg(**k) -> dict:
    c = backuprun.settings_of({"enabled": True, "after_recording": False, **k})
    c["schedule"] = {**c["schedule"], **k.get("schedule", {})}
    return c


# -- the schedule ------------------------------------------------------------------------------------------------
def test_daily_weekly_and_every_n_hours():
    daily = {"every": "daily", "at": "03:00", "tz": "UTC"}
    assert last_slot(daily, ts(2026, 12, 9, 3, 0)) == ts(2026, 12, 9, 3, 0)
    assert last_slot(daily, ts(2026, 12, 9, 2, 59)) == ts(2026, 12, 8, 3, 0)
    assert next_slot(daily, ts(2026, 12, 9, 2, 59)) == ts(2026, 12, 9, 3, 0)
    weekly = {"every": "weekly", "weekday": 0, "at": "22:30", "tz": "UTC"}  # Mondays; 2026-12-07 is one
    assert last_slot(weekly, ts(2026, 12, 9, 12)) == ts(2026, 12, 7, 22, 30)
    assert last_slot(weekly, ts(2026, 12, 7, 22)) == ts(2026, 11, 30, 22, 30)
    assert next_slot(weekly, ts(2026, 12, 9, 12)) == ts(2026, 12, 14, 22, 30)
    hours = {"every": "hours", "hours": 6, "at": "03:00", "tz": "UTC"}
    assert last_slot(hours, ts(2026, 12, 9, 10)) == ts(2026, 12, 9, 9)
    assert last_slot(hours, ts(2026, 12, 9, 1)) == ts(2026, 12, 8, 21)
    assert next_slot(hours, ts(2026, 12, 9, 22)) == ts(2026, 12, 10, 3)
    odd = {"every": "hours", "hours": 5, "at": "03:00", "tz": "UTC"}  # 3, 8, 13, 18, 23, then 3 again
    assert next_slot(odd, ts(2026, 12, 9, 23, 30)) == ts(2026, 12, 10, 3)


def test_the_time_is_the_page_s_time_zone():
    s = {"every": "daily", "at": "03:00", "tz": "Europe/Amsterdam"}  # UTC+1 in December
    assert last_slot(s, ts(2026, 12, 9, 2, 30)) == ts(2026, 12, 9, 2, 0)
    assert last_slot({**s, "tz": "Not/AZone"}, ts(2026, 12, 9, 3, 30)) == ts(2026, 12, 9, 3, 0)  # unknown: UTC


# -- the triggers --------------------------------------------------------------------------------------------------
def test_back_up_now_always_and_nothing_while_switched_off():
    off = backuprun.settings_of({})
    assert why_due(off, {}, ts(2026, 12, 9, 12), [ts(2026, 12, 1)], manual=False) is None
    assert why_due(off, {}, ts(2026, 12, 9, 12), [], manual=True) == "manual"


def test_after_a_recording_5_minutes_after_it_stopped():
    c = cfg(after_recording=True, schedule={"on": False})
    stopped = ts(2026, 12, 9, 12)
    assert why_due(c, {}, stopped + 240, [stopped], False) is None
    assert why_due(c, {}, stopped + 301, [stopped], False) == "after_recording"
    assert why_due(c, {}, stopped + 301, [stopped, stopped + 200], False) is None  # the newest counts
    assert why_due(cfg(schedule={"on": False}), {}, stopped + 999, [stopped], False) is None  # not ticked


def test_on_a_schedule_and_one_catch_up_after_a_restart():
    c = cfg(schedule={"on": True, "every": "daily", "at": "03:00", "tz": "UTC"}, enabled_at=ts(2026, 11, 1))
    st = {"last_slot": ts(2026, 12, 8, 3)}
    assert why_due(c, st, ts(2026, 12, 9, 2, 59), [], False) is None
    assert why_due(c, st, ts(2026, 12, 9, 3, 1), [], False) == "schedule"
    # the api was down for three nights: one run when it's back, not three
    st = {"last_slot": ts(2026, 12, 5, 3)}
    assert why_due(c, st, ts(2026, 12, 8, 17), [], False) == "schedule"
    st["last_slot"] = last_slot(c["schedule"], ts(2026, 12, 8, 17))
    assert why_due(c, st, ts(2026, 12, 8, 17, 5), [], False) is None
    # switched on after today's slot: the first scheduled run is tomorrow's
    c["enabled_at"] = ts(2026, 12, 9, 10)
    assert why_due(c, {}, ts(2026, 12, 9, 11), [], False) is None
    assert why_due(c, {}, ts(2026, 12, 10, 3, 1), [], False) == "schedule"


def test_a_failed_run_is_tried_again_after_15_minutes():
    c = cfg(after_recording=True, schedule={"on": False})
    st = {"failed": {"code": "unreachable", "message": "x"}, "last_try": ts(2026, 12, 9, 12)}
    old = [ts(2026, 12, 1)]
    assert why_due(c, st, ts(2026, 12, 9, 12, 10), old, False) is None
    assert why_due(c, st, ts(2026, 12, 9, 12, 16), old, False) == "after_recording"
    assert why_due(c, st, ts(2026, 12, 9, 12, 16), [], False) == "retry"


def test_the_state_survives_a_restart(tmp_path):
    st = State(tmp_path / "s.json")
    st["last_slot"] = ts(2026, 12, 8, 3)
    st["sessions"]["7"] = {"started": "2026-01-01T10:30:00+00:00", "small": "abc", "where": "recordings"}
    st.save()
    again = State(tmp_path / "s.json")
    assert again["last_slot"] == ts(2026, 12, 8, 3) and again["sessions"]["7"]["small"] == "abc"
    assert why_due(cfg(enabled_at=0), again.v, ts(2026, 12, 9, 3, 5), [], False) == "schedule"
    (tmp_path / "bad.json").write_text("{not json")
    assert State(tmp_path / "bad.json").v == {"sessions": {}, "runs": []}


# -- what a run does -----------------------------------------------------------------------------------------------
T0 = datetime(2026, 1, 1, 10, 30, tzinfo=UTC)


def loc(sid, status="stopped", scratch=False, small="s", start=T0):
    return Local(sid, status, start + timedelta(hours=sid), start + timedelta(hours=sid, minutes=30), scratch, 1000, 0.5, small)


def known(sid, small="s", start=T0, where="recordings"):
    return {"started": (start + timedelta(hours=sid)).isoformat(), "small": small, "where": where}


def test_the_plan_skips_scratch_and_the_running_recording():
    local = {1: loc(1), 2: loc(2, scratch=True), 3: loc(3, status="running"), 4: loc(4, status="interrupted")}
    p = make_plan(local, {"recordings": [], "archive": []}, {})
    assert p.write == [1, 4] and not p.bin


def test_the_plan_moves_deleted_and_scratch_ones_to_the_bin():
    local = {1: loc(1), 2: loc(2, scratch=True)}
    k = {"1": known(1), "2": known(2), "9": known(9)}
    p = make_plan(local, {"recordings": ["1", "2", "9", "notes"], "archive": ["8"]}, k)
    assert sorted(p.bin) == [("archive", "8"), ("recordings", "2"), ("recordings", "9")]
    assert p.write == [] and p.check == [] and p.small == []


def test_the_plan_writes_once_and_then_only_what_changed():
    local = {1: loc(1), 2: loc(2, small="new"), 3: loc(3)}
    k = {"1": known(1), "2": known(2)}
    p = make_plan(local, {"recordings": ["1", "2"]}, k)
    assert p.write == [3] and p.small == [2] and p.check == []
    # an archived one (branch 4) is on the share too: not written again
    p = make_plan(local, {"recordings": ["1", "2"], "archive": ["3"]}, {**k, "3": known(3, where="archive")})
    assert p.write == [] and p.small == [2]


def test_a_bundle_the_state_doesnt_know_is_checked_by_its_start_time():
    """A new database numbers recordings from 1 again: recordings/1 may be another recording than this one's 1."""
    local = {1: loc(1), 2: loc(2)}
    p = make_plan(local, {"recordings": ["1", "2"]}, {"2": known(2, start=T0 - timedelta(days=30))})
    assert p.check == [1, 2] and p.write == []


def test_parts_of_cut_off_bundles_are_finished_or_cleared():
    local = {1: loc(1), 2: loc(2, scratch=True)}
    p = make_plan(local, {"recordings": ["1.part", "2.part", "77.part"]}, {})
    assert p.write == [1] and sorted(p.parts) == ["2.part", "77.part"]


def test_the_bin_keeps_its_days():
    now = ts(2026, 12, 9, 12)
    names = ["4-20261208T120000Z", "5-20261108T120000Z", "6-20261109T130000Z-2", "notes", "7-20261209T115959Z"]
    assert bin_expired(names, 30, now) == ["5-20261108T120000Z"]
    assert sorted(bin_expired(names, 0, now)) == ["4-20261208T120000Z", "5-20261108T120000Z", "6-20261109T130000Z-2",
                                                  "7-20261209T115959Z"]


def test_to_the_bin_is_a_rename_with_the_time(tmp_path):
    own = folder_own(tmp_path)
    own.makedirs("recordings/4/raw")
    own.write("recordings/4/manifest.json", b"{}")
    now = ts(2026, 12, 9, 12)
    assert backuprun.to_bin(own, "recordings", "4", now) == "4-20261209T120000Z"
    own.makedirs("recordings/4")
    assert backuprun.to_bin(own, "recordings", "4", now) == "4-20261209T120000Z-2"
    assert sorted(backuprun.names_in(own, "bin")) == ["4-20261209T120000Z", "4-20261209T120000Z-2"]
    assert own.read("bin/4-20261209T120000Z/manifest.json") == b"{}"


# -- snapshots -----------------------------------------------------------------------------------------------------
def folder_own(tmp_path):
    root = tmp_path / "share"
    root.mkdir(exist_ok=True)
    return backups.claim(FolderTarget(root), {"id": "me", "name": "bench"}, "test")


def test_ten_snapshots_are_kept_plus_every_one_before_an_update(tmp_path):
    own = folder_own(tmp_path)
    snap = snapshot.Snapshot({"settings": b'{"key": "a"}\n'}, {"settings": 1})
    t0 = datetime(2026, 12, 1, tzinfo=UTC)
    for i in range(13):
        snapshot.write(own, snap, {"version": "t"}, {"id": "me"}, "backup", t0 + timedelta(hours=i), before_update=i in (2, 5))
    own.makedirs("settings/20261201T000000Z.part")  # one that was cut off
    gone = snapshot.prune(own)
    left = snapshot.listed(own)
    assert len([n for n in left if not n.endswith("-before-update")]) == 10
    assert "20261201T020000Z-before-update" in left and "20261201T050000Z-before-update" in left
    assert "20261201T000000Z" not in left and "20261201T120000Z" in left and "20261201T000000Z.part" in gone
    m = json.loads(own.read(f"settings/{left[-1]}/snapshot.json"))
    assert m["format"] == "inspector-watt-settings" and m["files"]["settings.jsonl"]["rows"] == 1
    assert own.read(f"settings/{left[-1]}/settings.jsonl") == b'{"key": "a"}\n'


def test_the_same_settings_give_the_same_digest():
    a = snapshot.Snapshot({"x": b"1\n", "y": b"2\n"})
    b = snapshot.Snapshot({"y": b"2\n", "x": b"1\n"})
    assert a.digest == b.digest != snapshot.Snapshot({"x": b"1\n", "y": b"3\n"}).digest


# -- never slows a recording ---------------------------------------------------------------------------------------
def test_a_file_stops_within_a_chunk_when_a_recording_starts(tmp_path, monkeypatch):
    own = folder_own(tmp_path)
    src = tmp_path / "big.bin"
    src.write_bytes(os.urandom(3 * 1024 * 1024))
    monkeypatch.setattr(backuprun, "CHUNK", 1024 * 1024)
    gate, progress = Gate(), {}

    class Slow:
        """The gate closes after the first chunk."""
        def __init__(self, f):
            self.f, self.n = f, 0

        def read(self, n):
            self.n += 1
            if self.n == 2:
                gate.blocked = True
            return self.f.read(n)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.f.close()
    real_open = open
    monkeypatch.setattr("builtins.open", lambda p, m="r", *a, **k: Slow(real_open(p, m)) if Path(p) == src else real_open(p, m, *a, **k))
    own.makedirs("recordings/1.part/raw/detail")
    with pytest.raises(Paused):
        backuprun.upload(own, src, "recordings/1.part/raw/detail/a.parquet", gate, progress)
    monkeypatch.undo()
    assert not own.exists("recordings/1.part/raw/detail/a.parquet")  # nothing half written
    assert backuprun.remote_sizes(own, "recordings/1.part") == {}
    gate.blocked = False
    sha, size = backuprun.upload(own, src, "recordings/1.part/raw/detail/a.parquet", gate, progress)
    assert size == 3 * 1024 * 1024 and backuprun.remote_sizes(own, "recordings/1.part") == {"raw/detail/a.parquet": size}
    assert backuprun.local_sha(src, gate) == (sha, size)


def test_backup_reads_at_low_priority():
    r = Runner(backuprun.Deps(None, Path("/nonexistent"), None, None, None, None))
    nice = r.io_pool.submit(lambda: os.getpriority(os.PRIO_PROCESS, 0)).result()
    assert nice == 19 and os.getpriority(os.PRIO_PROCESS, 0) != 19  # only the backup's own thread


# -- the warnings --------------------------------------------------------------------------------------------------
def runner(tmp_path) -> Runner:
    return Runner(backuprun.Deps(None, tmp_path, None, None, None, None, clock=lambda: ts(2026, 12, 9, 12)))


def ids(ws):
    return sorted(w["id"] for w in ws)


def test_no_warnings_while_switched_off_or_fine(tmp_path):
    r = runner(tmp_path)
    now = ts(2026, 12, 9, 12)
    assert r.warnings(backuprun.settings_of({"enabled": False}), now) == []
    r.state["last_good"] = now - 3600
    r.state["share"] = {"free": 500e9, "total": 1e12}
    assert r.warnings(cfg(enabled_at=now - 86400 * 9), now) == []


def test_overdue_after_two_days(tmp_path):
    r = runner(tmp_path)
    now = ts(2026, 12, 9, 12)
    r.state["last_good"] = now - 86400 * 2 - 60
    w = r.warnings(cfg(), now)
    assert ids(w) == ["backup_overdue"] and "2 days ago" in w[0]["detail"]
    assert w[0]["link"]["href"] == "#/settings/backups" and w[0]["todo"]
    assert r.warnings(cfg(overdue_days=3), now) == []
    r.state["last_good"] = None  # never: counts from when it was switched on
    assert ids(r.warnings(cfg(enabled_at=now - 86400 * 3), now)) == ["backup_overdue"]
    assert r.warnings(cfg(enabled_at=now - 3600), now) == []


def test_share_unreachable_or_login_refused(tmp_path):
    r = runner(tmp_path)
    now = ts(2026, 12, 9, 12)
    r.state["last_good"] = now
    r.state["failed"] = {"code": "unreachable", "message": "Can't reach nas (port 445)."}
    w = r.warnings(cfg(), now)
    assert ids(w) == ["backup_share"] and w[0]["chip"] == "Share unreachable" and "15 minutes" in w[0]["detail"]
    r.state["failed"] = {"code": "login", "message": "refused"}
    w = r.warnings(cfg(), now)
    assert w[0]["chip"] == "Share: login refused" and "password" in w[0]["todo"]


def test_share_nearly_full(tmp_path):
    r = runner(tmp_path)
    now = ts(2026, 12, 9, 12)
    r.state["last_good"] = now
    r.waiting = [Local(5, "stopped", T0, T0, False, 3_000_000_000, 1.0)]
    r.state["share"] = {"free": 2_000_000_000, "total": 4e12}
    w = r.warnings(cfg(), now)
    assert ids(w) == ["backup_full"] and "2.0 GB free" in w[0]["detail"]
    r.state["share"] = {"free": 9e12, "total": 1e13}
    assert r.warnings(cfg(), now) == []
    r.state["share_full"] = True  # a run stopped at full
    assert ids(r.warnings(cfg(), now)) == ["backup_full"]


def test_backup_failed_says_where_the_reason_is(tmp_path):
    r = runner(tmp_path)
    now = ts(2026, 12, 9, 12)
    r.state["last_good"] = now
    r.state["failed"] = {"code": "partial", "message": "1 recording(s) couldn't be backed up."}
    w = r.warnings(cfg(), now)
    assert ids(w) == ["backup_failed"] and "Settings → Backups" in w[0]["todo"]
    assert all("level" in x and "chip" in x and "title" in x for x in w)


# -- on a real database ------------------------------------------------------------------------------------------
from test_bundle import add_raw, board, data_dir  # noqa: E402,F401 (fixtures)
from test_removal import recording  # noqa: E402
from test_scratch import api, db_url, sql  # noqa: E402,F401 (fixtures)

needs_db = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="needs TEST_DATABASE_URL (a TimescaleDB server)")


@pytest.fixture
def env(api, data_dir, tmp_path_factory, monkeypatch):  # noqa: F811
    c, cap, url = api
    share = tmp_path_factory.mktemp("share")
    b, r = main.backup_share, main.backup_runner
    monkeypatch.setattr(b.d, "backup_dir", share)
    monkeypatch.setattr(b.d, "data_dir", data_dir)
    monkeypatch.setattr(b, "password", backups.Secret(data_dir / "secrets" / "smb-password"))
    monkeypatch.setattr(r.d, "data_dir", data_dir)
    monkeypatch.setattr(r, "state", State(data_dir / backuprun.STATE_FILE))
    monkeypatch.setattr(r, "waiting", [])
    monkeypatch.setattr(backuprun, "GATE_S", 0.05)
    # the bench row is made by a task at startup, seconds later: made now, so the first snapshot already has it
    sql(url, "INSERT INTO settings (key, value) VALUES ('bench', '{\"device\": null, \"controller_id\": null}') "
             "ON CONFLICT DO NOTHING")
    return c, cap, url, share, data_dir


def switch_on(c, **k):
    body = {"enabled": True, "after_recording": False, "schedule": {"on": False}, "before_update": True, **k}
    r = c.put("/api/backups/settings", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def to_folder(c, name="bench"):
    r = c.put("/api/backups/share", json={"kind": "folder", "install_name": name})
    assert r.status_code == 200, r.text


def back_up(c, timeout=60) -> dict:
    before = (c.get("/api/backups").json()["runs"] or [{}])[0].get("id")
    r = c.post("/api/backups/run")
    assert r.status_code == 200, r.text
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        s = c.get("/api/backups").json()
        if s["runs"] and s["runs"][0]["id"] != before and s["phase"] == "idle":
            return s["runs"][0]
        time.sleep(0.05)
    raise AssertionError(f"no backup ran: {s}")


def until(fn, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if (v := fn()):
            return v
        time.sleep(0.05)
    raise AssertionError("timed out")


def made(url, data_dir, name, hours=0.5, raw=2, scratch=False, start=None):
    sid = recording(url, name=name, hours=hours, start=start or T0)
    for i in range(raw):
        add_raw(url, data_dir, sid, "detail", i * 150_000, 150_000)
    if scratch:
        sql(url, "UPDATE sessions SET project_id = (SELECT id FROM projects WHERE scratch) WHERE id = %s", (sid,))
    return sid


def mine(share: Path, name="bench") -> Path:
    return share / "inspector-watt" / name


@needs_db
def test_a_full_backup_then_an_incremental_one_to_a_folder(env):
    c, cap, url, share, data_dir = env
    a = made(url, data_dir, "soak A")
    b = made(url, data_dir, "soak B", raw=1)
    s = made(url, data_dir, "try-out", scratch=True)
    to_folder(c)
    switch_on(c)
    run = back_up(c)
    assert run["result"] == "ok", run
    assert run["written"] == 2 and run["snapshot"] and run["bytes"] > 0
    home = mine(share)
    assert sorted(p.name for p in (home / "recordings").iterdir()) == sorted([str(a), str(b)])  # Scratch never
    assert not (home / "recordings" / str(s)).exists()
    m = bundle.check_folder(home / "recordings" / str(a))  # every file there, checksums right
    assert m["session"]["name"] == "soak A" and len([f for f in m["files"] if f["path"].startswith("raw/")]) == 2
    snap = home / "settings" / run["snapshot"]
    files = {p.name for p in snap.iterdir()}
    assert {"snapshot.json", "settings.jsonl", "projects.jsonl"} <= files
    assert not ({"sessions.jsonl", "events.jsonl", "rollup_10ms.jsonl", "raw_segments.jsonl"} & files)  # a recording's
    settings = [json.loads(x) for x in (snap / "settings.jsonl").read_text().splitlines()]
    assert any(x["key"] == "backup" and x["value"]["enabled"] for x in settings)
    assert json.loads((home / "install.json").read_text())["last_run"]
    raw = next((home / "recordings" / str(a) / "raw" / "detail").iterdir())
    mtime = raw.stat().st_mtime_ns

    # again: nothing new, nothing written
    run = back_up(c)
    assert run["result"] == "ok" and run["written"] == 0 and run["small"] == 0 and run["snapshot"] is None

    # a rename writes only the small part; a new recording only its own bundle
    assert c.patch(f"/api/sessions/{a}", json={"name": "soak A, 24 h"}).status_code == 200
    d = made(url, data_dir, "soak D", raw=1, start=T0 + timedelta(days=1))
    run = back_up(c)
    assert run["result"] == "ok" and run["written"] == 1 and run["small"] == 1, run
    assert raw.stat().st_mtime_ns == mtime
    m = bundle.check_folder(home / "recordings" / str(a))
    assert m["session"]["name"] == "soak A, 24 h" and m["updated_at"]
    assert (home / "recordings" / str(d) / "manifest.json").exists()

    # a finding too: added, changed, and gone again
    f = c.post(f"/api/sessions/{a}/findings", json={"text": "odd", "start_s": 0, "end_s": 1}).json()["findings"][0]
    assert back_up(c)["small"] == 1 and back_up(c)["small"] == 0
    m = bundle.check_folder(home / "recordings" / str(a))
    assert m["tables"]["findings"]["rows"] == 1 and m["session"]["name"] == "soak A, 24 h"
    c.patch(f"/api/sessions/{a}/findings/{f['id']}", json={"text": "odder"})
    assert back_up(c)["small"] == 1
    c.delete(f"/api/sessions/{a}/findings/{f['id']}")
    assert back_up(c)["small"] == 1
    assert bundle.check_folder(home / "recordings" / str(a))["tables"]["findings"]["rows"] == 0
    page = c.get("/api/backups").json()
    assert page["pending"] == {"recordings": 0, "bytes": 0} and page["last_good"] and page["warnings"] == []
    assert [r["trigger"] for r in page["runs"]] == ["manual"] * 7


@needs_db
def test_deleted_ones_go_to_the_bin_and_scratch_ones_too(env):
    c, cap, url, share, data_dir = env
    a = made(url, data_dir, "a", raw=1)
    b = made(url, data_dir, "b", raw=1)
    to_folder(c)
    switch_on(c)
    assert back_up(c)["written"] == 2
    home = mine(share)
    assert c.delete(f"/api/sessions/{b}").status_code == 200
    binned = until(lambda: [p.name for p in (home / "bin").iterdir()] if (home / "bin").exists() else None)
    assert len(binned) == 1 and binned[0].startswith(f"{b}-") and not (home / "recordings" / str(b)).exists()
    assert (home / "bin" / binned[0] / "manifest.json").exists()  # moved whole: it can be restored
    # moved to Scratch: off the share (into the bin); back into a project: out of the bin again, not written anew
    scratch = sql(url, "SELECT id FROM projects WHERE scratch")[0]["id"]
    sql(url, "UPDATE sessions SET project_id = %s WHERE id = %s", (scratch, a))
    run = back_up(c)
    assert run["binned"] == 1 and not (home / "recordings" / str(a)).exists()
    pid, rev, _ctl = board(c)
    assert c.post(f"/api/sessions/{a}/move", json={"project_id": pid}).status_code == 200
    run = back_up(c)
    assert run["written"] == 0 and run["small"] == 1 and (home / "recordings" / str(a)).exists()
    assert bundle.check_folder(home / "recordings" / str(a))["board"]["project"] == "Garden node"
    # a bin of 0 days is a pure mirror
    switch_on(c, bin_days=0)
    run = back_up(c)
    assert run["expired"] == 1 and list((home / "bin").iterdir()) == []


@needs_db
def test_another_recording_with_the_same_number_isnt_mixed_up(env):
    """A fresh database numbers recordings from 1 again: the old bundle goes to the bin, the new one is written."""
    c, cap, url, share, data_dir = env
    a = made(url, data_dir, "old", raw=1)
    to_folder(c)
    switch_on(c)
    back_up(c)
    main.backup_runner.state["sessions"].clear()  # as with a new database: the state knows nothing
    sql(url, "UPDATE sessions SET started_at = started_at + interval '3 days', name = 'new' WHERE id = %s", (a,))
    run = back_up(c)
    assert run["binned"] == 1 and run["written"] == 1, run
    assert bundle.check_folder(mine(share) / "recordings" / str(a))["session"]["name"] == "new"
    # and when the state was only lost (a new data folder), the bundle on the share is taken as it is
    main.backup_runner.state["sessions"].clear()
    run = back_up(c)
    assert run["binned"] == 0 and run["written"] == 0 and run["small"] == 1


@needs_db
def test_a_backup_waits_while_a_recording_runs(env):
    c, cap, url, share, data_dir = env
    made(url, data_dir, "a", raw=1)
    to_folder(c)
    switch_on(c)
    cap.recording = True
    assert c.post("/api/backups/run").status_code == 200
    until(lambda: c.get("/api/backups").json()["phase"] == "waiting")
    time.sleep(0.3)
    assert not (mine(share) / "recordings").exists()  # nothing written while it records
    assert c.post("/api/backups/run").status_code == 409  # one at a time
    cap.recording = False
    run = until(lambda: (s := c.get("/api/backups").json())["phase"] == "idle" and s["runs"] and s["runs"][0])
    assert run["result"] == "ok" and run["written"] == 1 and run["waited_s"] > 0.2


@needs_db
def test_after_a_recording_the_runner_starts_by_itself(env, monkeypatch):
    c, cap, url, share, data_dir = env
    monkeypatch.setattr(backuprun, "AFTER_STOP_S", 0.0)
    a = made(url, data_dir, "a", raw=1)
    to_folder(c)
    switch_on(c, after_recording=True)  # saving kicks the runner: the recording stopped long ago
    run = until(lambda: (s := c.get("/api/backups").json())["phase"] == "idle" and s["runs"] and s["runs"][0])
    assert run["trigger"] == "after_recording" and run["written"] == 1
    assert (mine(share) / "recordings" / str(a)).exists()


@needs_db
def test_the_settings_and_agents(env):
    c, cap, url, share, data_dir = env
    r = c.put("/api/backups/settings", json={"enabled": True})
    assert r.status_code == 409 and "share" in r.json()["detail"]  # a share first
    to_folder(c)
    page = switch_on(c, schedule={"on": True, "every": "weekly", "weekday": 4, "at": "21:15", "tz": "Europe/Amsterdam"})
    assert page["settings"]["schedule"]["every"] == "weekly" and page["settings"]["enabled_at"]
    assert page["next"]["why"] == "schedule"
    assert c.put("/api/backups/settings", json={"enabled": True, "schedule": {"at": "25:00"}}).status_code == 422
    assert c.put("/api/settings/backup", json={"value": {"enabled": False}}).status_code == 409
    mcp = {"x-pst-client": "mcp"}
    assert c.put("/api/backups/settings", json={"enabled": False}, headers=mcp).status_code == 403
    assert c.post("/api/backups/run", headers=mcp).status_code == 403
    # the warnings ride along with the computer's: chips in the top bar, a line in Health
    main.backup_runner.state["failed"] = {"code": "login", "message": "refused"}
    h = c.get("/api/health/computer").json()
    assert "backup_share" in [w["id"] for w in h["warnings"]] and h["backup"]["enabled"]


@needs_db
def test_a_snapshot_before_migrations_run(db_url, data_dir, tmp_path_factory, monkeypatch):  # noqa: F811
    """The api starts with a migration to run: the settings go to the share first, then it runs."""
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool
    from fastapi.testclient import TestClient

    from api import migrate
    from test_scratch import Capture

    async def migrated():
        p = AsyncConnectionPool(db_url, open=False, kwargs={"row_factory": dict_row, "autocommit": True})
        await p.open(wait=True)
        await migrate.migrate(p)
        await p.close()
    asyncio.run(migrated())
    share = tmp_path_factory.mktemp("share")
    install = {"id": str(uuid.uuid4()), "name": "bench"}
    for k, v in (("install", install), ("backup_target", {"kind": "folder"}),
                 ("backup", {"enabled": True, "before_update": True, "schedule": {"on": False}, "after_recording": False})):
        sql(db_url, "INSERT INTO settings (key, value) VALUES (%s, %s::jsonb)", (k, json.dumps(v)))
    assert asyncio.run(_pending(db_url)) == []

    class Fake:
        name = "999_before_update_test.sql"

        def read_text(self):
            return "CREATE TABLE before_update_test (x int);"
    real = migrate._files
    monkeypatch.setattr(migrate, "_files", lambda: [*real(), Fake()])
    assert asyncio.run(_pending(db_url)) == ["999_before_update_test.sql"]

    cap = Capture()
    monkeypatch.setattr(main, "pool", AsyncConnectionPool(db_url, open=False, kwargs={"row_factory": dict_row, "autocommit": True}))
    monkeypatch.setattr(main, "capture", httpx.AsyncClient(base_url="http://capture", transport=httpx.MockTransport(cap.handler)))
    monkeypatch.setattr(main, "OTA_PORT", 0)
    monkeypatch.setattr(main.backup_share.d, "backup_dir", share)
    monkeypatch.setattr(main.backup_runner.d, "data_dir", data_dir)
    monkeypatch.setattr(main.backup_runner, "state", State(data_dir / backuprun.STATE_FILE))

    async def idle():
        await asyncio.Event().wait()
    monkeypatch.setattr(main.resources, "run", idle)
    with TestClient(main.app) as c:
        runs = c.get("/api/backups").json()["runs"]
    assert runs[0]["trigger"] == "before_update" and runs[0]["result"] == "ok", runs
    snaps = sorted((mine(share) / "settings").iterdir())
    assert [p.name.endswith("-before-update") for p in snaps] == [True]
    files = {p.name for p in snaps[0].iterdir()}
    assert "before_update_test.jsonl" not in files and "settings.jsonl" in files  # written before the migration
    assert sql(db_url, "SELECT to_regclass('before_update_test') AS t")[0]["t"] is not None  # and then it ran


async def _pending(url):
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    from api import migrate

    p = AsyncConnectionPool(url, open=False, kwargs={"row_factory": dict_row, "autocommit": True})
    await p.open(wait=True)
    try:
        return await migrate.pending(p)
    finally:
        await p.close()


# -- against the throwaway Samba ---------------------------------------------------------------------------------
from test_share import PASSWORD, samba  # noqa: E402,F401 (fixture)


@needs_db
def test_a_full_backup_then_an_incremental_one_to_samba(env, samba):  # noqa: F811
    c, cap, url, share, data_dir = env
    a = made(url, data_dir, "soak A")
    b = made(url, data_dir, "soak B", raw=1)
    r = c.put("/api/backups/share", json={"kind": "smb", "install_name": "bench", "password": PASSWORD,
                                          "smb": {"server": "127.0.0.1", "share": "backups", "folder": "lab", "user": "watt",
                                                  "port": samba["port"]}})
    assert r.status_code == 200, r.text
    switch_on(c)
    run = back_up(c)
    assert run["result"] == "ok" and run["written"] == 2, run
    home = samba["root"] / "share" / "lab" / "inspector-watt" / "bench"
    for sid in (a, b):
        bundle.check_folder(home / "recordings" / str(sid))
    assert (home / "settings" / run["snapshot"] / "snapshot.json").exists()
    assert c.patch(f"/api/sessions/{b}", json={"notes": "after the firmware fix"}).status_code == 200
    run = back_up(c)
    assert run["result"] == "ok" and run["written"] == 0 and run["small"] == 1, run
    assert bundle.check_folder(home / "recordings" / str(b))["session"]["notes"] == "after the firmware fix"
    assert c.delete(f"/api/sessions/{a}").status_code == 200
    until(lambda: (home / "bin").exists() and any((home / "bin").iterdir()))
    assert not (home / "recordings" / str(a)).exists()
    page = c.get("/api/backups").json()
    assert page["share"]["free"] > 0 and page["warnings"] == []
