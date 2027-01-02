"""Backing up to the share (#29, branch 3): the runner, an api background task.

What it writes, in this install's folder on the share (backups.py, docs/backups.md):

    settings/<time>/        a settings snapshot (snapshot.py), when the settings changed since the last one
    recordings/<id>/        a bundle per recording (bundle.py), written once
    bin/<id>-<time>/        a recording deleted on the computer; kept a day (`bin_days`: 1, or 0: not kept)

- **Scratch never goes to the share**, and neither does the running recording: it goes once it has stopped.
- **When:** the ticks in Settings → Backups: after each recording (5 min after it stops), on a schedule (daily, weekly
  or every N hours, at a set time), before an update (a settings snapshot when the api starts with migrations to
  run, before it runs them) or a restart from the app; and Back up now.
- **Never slows a recording.** A backup that comes due while one runs waits for it to end; one that's writing stops
  within a chunk when a recording starts, and goes on where it was once it has ended. Files are read at low priority
  (nice 19, idle I/O class) in a thread of its own.
- **Picks up where it was.** What's on the share is in DATA_DIR/backup-state.json, checked against the share's own
  listing at every run: a bundle cut off half way (`recordings/<id>.part/`) is finished, its whole files kept.
- **Written once.** A recording renamed or moved, or whose events or findings changed, gets only its small part
  written again: manifest.json and the rows of SMALL_TABLES. A recording's identity on the share is its id *and* its
  start time, so a new database that numbers recordings from 1 again never mixes them up.
- **The bin.** A recording deleted on the computer (or moved to Scratch) has its bundle moved to bin/: a rename, also
  while recording. After a day (`bin_days` 1; 0: at once) it's deleted: the bin is the only thing the app ever
  empties. It's there to undo a delete, say one an agent made; it's no history (a delete is a delete).
- **Last runs**, the warnings (overdue, share unreachable or login refused, share nearly full, backup failed) for the
  top bar and Settings → Health, and the endpoints for Settings → Backups.
"""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import hashlib
import json
import logging
import os
import platform
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import bundle, snapshot
from .backups import Backups, OwnFolder, claim
from .share import TargetError

log = logging.getLogger("api.backuprun")

SETTINGS_KEY = "backup"
STATE_FILE = "backup-state.json"
AFTER_STOP_S = 300.0  # after a recording: this long after it stopped (another one may follow)
RETRY_S = 900.0  # a run that failed (the share away, a login refused, …) is tried again after this
TICK_S = 30.0
GATE_S = 2.0  # while a run writes, how often it asks whether a recording started
RUNS_KEPT = 20
SMALL_TABLES = ("events", "event_counts", "findings")  # what's written again when a recording changes after its bundle
ROWS_PER_HOUR = 6_000_000  # the database rows of an hour of recording in a bundle, about (for the space needed)
SNAPSHOT_BYTES = 2 << 20
FULL_MARGIN = 64 << 20  # a bundle isn't started with less than its size plus this free on the share
BEFORE_TIMEOUT_S = 60.0  # a snapshot before an update or a restart never holds it up longer
REACH_CODES = {"unreachable", "login", "no_share", "no_smb3", "not_set_up"}
BIN_NAME = re.compile(r"^(\d+)-(\d{8}T\d{6}Z)(?:-\d+)?$")
SETTINGS_PAGE = {"href": "#/settings/backups", "label": "Settings → Backups"}

DEFAULTS: dict = {
    "enabled": False, "enabled_at": None, "after_recording": True,
    "schedule": {"on": True, "every": "daily", "hours": 6, "weekday": 0, "at": "03:00", "tz": "UTC"},
    "before_update": True, "bin_days": 1, "overdue_days": 2,
}


BIN_DAYS_MAX = 1  # the bin keeps a deleted recording a day at most (settings saved with more read as 1)


def settings_of(v) -> dict:
    v = v if isinstance(v, dict) else {}
    out = {**DEFAULTS, **v, "schedule": {**DEFAULTS["schedule"], **(v.get("schedule") or {})}}
    out["bin_days"] = min(BIN_DAYS_MAX, max(0, int(out["bin_days"] or 0)))
    return out


# -- the schedule ----------------------------------------------------------------------------------------------
def zone(name: str):
    try:
        return ZoneInfo(name or "UTC")
    except (ValueError, KeyError, OSError):
        return timezone.utc


def _at(s: dict) -> tuple[int, int]:
    h, m = (s.get("at") or "03:00").split(":")
    return int(h), int(m)


def last_slot(s: dict, now: float) -> float:
    """The newest time the schedule was due at, at or before `now` (Unix time)."""
    t = datetime.fromtimestamp(now, zone(s.get("tz")))
    hh, mm = _at(s)
    day = t.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if s.get("every") == "weekly":
        c = day - timedelta(days=(t.weekday() - int(s.get("weekday") or 0)) % 7)
        return (c if c <= t else c - timedelta(days=7)).timestamp()
    if day > t:
        day -= timedelta(days=1)
    if s.get("every") == "hours":
        n = max(1, int(s.get("hours") or 1))
        k = int((t - day) / timedelta(hours=n))
        return (day + timedelta(hours=k * n)).timestamp()
    return day.timestamp()


def next_slot(s: dict, now: float) -> float:
    """The next time the schedule is due, after `now`."""
    tz = zone(s.get("tz"))
    last = datetime.fromtimestamp(last_slot(s, now), tz)
    if s.get("every") == "weekly":
        return (last + timedelta(days=7)).timestamp()
    if s.get("every") == "hours":
        hh, mm = _at(s)
        n = max(1, int(s.get("hours") or 1))
        anchor = last.replace(hour=hh, minute=mm)
        if anchor > last:
            anchor -= timedelta(days=1)
        return min(last + timedelta(hours=n), anchor + timedelta(days=1)).timestamp()
    return (last + timedelta(days=1)).timestamp()


def why_due(cfg: dict, st: dict, now: float, waiting_since: list[float], manual: bool) -> str | None:
    """Which trigger a run is due for now, or None. `waiting_since`: when each recording that has no bundle on the
    share yet stopped (Unix time)."""
    if manual:
        return "manual"
    if not cfg["enabled"]:
        return None
    if st.get("failed") and now - (st.get("last_try") or 0) < RETRY_S:
        return None
    if cfg["after_recording"] and waiting_since and max(waiting_since) + AFTER_STOP_S <= now:
        return "after_recording"
    if cfg["schedule"]["on"] and (st.get("last_slot") or 0) < last_slot(cfg["schedule"], now) and \
            last_slot(cfg["schedule"], now) >= (cfg.get("enabled_at") or 0):
        return "schedule"
    if st.get("failed"):
        return "retry"
    return None


# -- what a run does -------------------------------------------------------------------------------------------
@dataclass
class Local:
    """A recording on this computer, as the runner sees it."""
    id: int
    status: str
    started_at: datetime
    stopped_at: datetime | None
    scratch: bool
    raw_bytes: int
    hours: float
    small: str | None = None  # a digest of its small part: the row, its board's names, its events, its findings
    archived: bool = False  # its full-rate files are only on the share (archive.py)

    @property
    def eligible(self) -> bool:
        return self.status != "running" and not self.scratch

    @property
    def size(self) -> int:
        return self.raw_bytes + int(self.hours * ROWS_PER_HOUR)


@dataclass
class Plan:
    bin: list[tuple[str, str]]  # (folder, name): bundles whose recording isn't on this computer (or is Scratch)
    check: list[int]  # on the share, but whose? the manifest's start time says
    write: list[int]  # no bundle on the share yet
    small: list[int]  # on the share, changed since
    parts: list[str]  # recordings/<id>.part/ that aren't going to be finished


def same_start(a, b: datetime) -> bool:
    try:
        x = a if isinstance(a, datetime) else datetime.fromisoformat(a)
        return abs((x - b).total_seconds()) < 1e-3
    except (TypeError, ValueError):
        return False


def make_plan(local: dict[int, Local], share: dict[str, list[str]], known: dict[str, dict]) -> Plan:
    """What a run does, from the recordings here, the share's listing ({"recordings": [names], "archive": […]}) and
    what the state says it wrote."""
    p = Plan([], [], [], [], [])
    present: set[int] = set()
    for folder in ("recordings", "archive"):
        for name in share.get(folder, []):
            if not name.isdigit():
                continue
            sid = int(name)
            s = local.get(sid)
            # an archived one moved to Scratch afterwards keeps its bundle: it's the only copy of its full-rate files
            if s is None or (s.scratch and not s.archived):
                p.bin.append((folder, name))
                continue
            k = known.get(name)
            if k is None or not same_start(k.get("started"), s.started_at) or k.get("where") != folder:
                p.check.append(sid)
            elif s.eligible and s.small is not None and k.get("small") != s.small:
                p.small.append(sid)
            present.add(sid)
    # an archived one whose bundle is gone from the share can't be written again: its full-rate files aren't here
    p.write = sorted(sid for sid, s in local.items() if s.eligible and not s.archived and sid not in present)
    p.parts = [n for n in share.get("recordings", []) if n.endswith(".part") and
               (not n[:-5].isdigit() or int(n[:-5]) not in p.write)]
    p.check.sort()
    p.small.sort()
    return p


def bin_expired(names: list[str], days: int, now: float) -> list[str]:
    """The bin's entries older than `days` (0: all of them)."""
    out = []
    for n in names:
        m = BIN_NAME.match(n)
        if not m:
            continue
        at = datetime.strptime(m.group(2), "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).timestamp()
        if now - at >= days * 86400:
            out.append(n)
    return out


# -- reading and writing at low priority -----------------------------------------------------------------------
IOPRIO_SET = {"x86_64": 251, "aarch64": 30, "armv7l": 314, "armv6l": 314, "i686": 289}


def low_priority() -> None:
    """This thread: nice 19 and the idle I/O class, so a backup reads only what nobody else wants to (best effort:
    raising one's own niceness needs no rights; ioprio_set may not be there)."""
    tid = threading.get_native_id()
    with contextlib.suppress(OSError, AttributeError):
        os.setpriority(os.PRIO_PROCESS, tid, 19)
    nr = IOPRIO_SET.get(platform.machine())
    if nr is not None:
        with contextlib.suppress(Exception):
            ctypes.CDLL(None, use_errno=True).syscall(nr, 1, tid, 3 << 13)  # IOPRIO_WHO_PROCESS, class IDLE


class Paused(Exception):
    """A recording started: the bundle stops here, and goes on once it has ended."""


class Gate:
    """Is a recording running? Read by the copying thread at every chunk."""

    def __init__(self):
        self.blocked = False

    def check(self) -> None:
        if self.blocked:
            raise Paused()


CHUNK = 4 << 20


def upload(own: OwnFolder, src: Path, dst: str, gate: Gate, progress: dict) -> tuple[str, int]:
    """One file to the share, its sha256 taken on the way. Stops (Paused) within a chunk when a recording starts."""
    sha, size = hashlib.sha256(), 0
    with open(src, "rb") as f, own.open_write(dst) as out:
        while True:
            gate.check()
            chunk = f.read(CHUNK)
            if not chunk:
                break
            sha.update(chunk)
            out.write(chunk)
            size += len(chunk)
            progress["done"] = progress.get("done", 0) + len(chunk)
    return sha.hexdigest(), size


def local_sha(src: Path, gate: Gate) -> tuple[str, int]:
    sha, size = hashlib.sha256(), 0
    with open(src, "rb") as f:
        while True:
            gate.check()
            chunk = f.read(CHUNK)
            if not chunk:
                break
            sha.update(chunk)
            size += len(chunk)
    return sha.hexdigest(), size


def remote_sizes(own: OwnFolder, part: str) -> dict[str, int]:
    """The raw files already in a bundle that was cut off: {raw/<kind>/<file>: size}. They're whole (a file appears
    under its name only once written), and raw files never change, so they're kept."""
    out: dict[str, int] = {}
    try:
        kinds = [e.name for e in own.list(f"{part}/raw") if e.is_dir]
    except TargetError as e:
        if e.code == "not_found":
            return out
        raise
    for k in kinds:
        for e in own.list(f"{part}/raw/{k}"):
            if not e.is_dir and not e.name.endswith(".part"):
                out[f"raw/{k}/{e.name}"] = e.size
    return out


def names_in(own: OwnFolder, folder: str) -> list[str]:
    try:
        return [e.name for e in own.list(folder) if e.is_dir]
    except TargetError as e:
        if e.code == "not_found":
            return []
        raise


def started_on_share(own: OwnFolder, folder: str):
    """The recording's start time in a bundle's manifest (None: no readable manifest)."""
    try:
        m = json.loads(own.read(f"{folder}/manifest.json"))
        return datetime.fromisoformat(m["session"]["started_at"])
    except TargetError as e:
        if e.code == "not_found":
            return None
        raise
    except (ValueError, KeyError, TypeError):
        return None


def stamp(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def to_bin(own: OwnFolder, folder: str, name: str, now: float) -> str:
    """recordings/<id> -> bin/<id>-<time> (a rename: nothing is copied)."""
    own.makedirs("bin")
    base = f"{name}-{stamp(now)}"
    dst, n = base, 1
    while own.exists(f"bin/{dst}"):
        n += 1
        dst = f"{base}-{n}"
    own.rename(f"{folder}/{name}", f"bin/{dst}")
    return dst


# -- the state on this computer --------------------------------------------------------------------------------
class State:
    """DATA_DIR/backup-state.json: what's on the share, the last runs, when the next one is due."""

    def __init__(self, path: Path):
        self.path = path
        try:
            self.v = json.loads(path.read_text())
            if not isinstance(self.v, dict):
                raise ValueError
        except (OSError, ValueError):
            self.v = {}
        self.v.setdefault("sessions", {})
        self.v.setdefault("runs", [])

    def save(self) -> None:
        tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}")
        tmp.write_text(json.dumps(self.v, indent=1, default=str))
        os.replace(tmp, self.path)

    def __getitem__(self, k):
        return self.v.get(k)

    def get(self, k, d=None):
        return self.v.get(k, d)

    def __setitem__(self, k, val):
        self.v[k] = val


# -- the runner ------------------------------------------------------------------------------------------------
@dataclass
class Deps:
    pool: Callable[[], Any]  # the database pool
    data_dir: Path
    share: Backups  # where the backups go (the share part, backups.py)
    get_setting: Callable[[str], Awaitable[Any]]
    save_setting: Callable[[str, Any], Awaitable[Any]]
    recording: Callable[[], Awaitable[bool]]
    clock: Callable[[], float] = time.time


class Runner:
    def __init__(self, deps: Deps):
        self.d = deps
        self.state = State(deps.data_dir / STATE_FILE)
        self.io_pool = ThreadPoolExecutor(1, thread_name_prefix="backup", initializer=low_priority)
        self.gate = Gate()
        self.phase: str = "idle"  # idle | waiting | running
        self.trigger: str | None = None
        self.progress: dict = {}
        self.manual = False
        self.bin_soon = False
        self._wake: asyncio.Event | None = None
        self._busy = asyncio.Lock()
        self.waiting: list[Local] = []  # recordings without a bundle on the share (from the last look)
        self.archive_on: Callable[[], Awaitable[bool]] | None = None  # archive.py: deletes go to the bin then too
        self.touching: int | None = None  # the recording whose bundle a run is writing now (archive leaves it alone)
        self.hold: Callable[[], bool] = lambda: False  # restore.py: while it restores, nothing is backed up

    # helpers --------------------------------------------------------------------------------------------------
    async def io(self, fn, *a):
        return await asyncio.get_running_loop().run_in_executor(self.io_pool, lambda: fn(*a))

    async def settings(self) -> dict:
        return settings_of(await self.d.get_setting(SETTINGS_KEY))

    def kick(self) -> None:
        if self._wake is not None:
            self._wake.set()

    async def local(self, small: bool = False) -> dict[int, Local]:
        """Every recording here (with the digest of its small part when asked: that counts its events and findings)."""
        dig = """md5(to_jsonb(s)::text || '|' || coalesce(pj.name, '') || '|' || coalesce(rv.name, '') || '|' ||
                 coalesce(ct.name, '') || '|' || (SELECT count(*) || ':' || coalesce(max(e.id), 0) FROM events e
                 WHERE e.session_id = s.id) || '|' || (SELECT coalesce(sum(c.n), 0) FROM event_counts c
                 WHERE c.session_id = s.id) || coalesce((SELECT '|' || count(*) || ':' || sum(f.id) || ':' || extract(epoch FROM max(f.updated_at))
                 FROM findings f WHERE f.session_id = s.id HAVING count(*) > 0), ''))""" if small else "NULL"
        async with self.d.pool().connection() as conn:
            rows = await (await conn.execute(f"""
                SELECT s.id, s.status, s.started_at, s.stopped_at, coalesce(pj.scratch, false) AS scratch,
                       s.config ? 'archived' AS archived,
                       s.n_samples * s.sample_period_s / 3600.0 AS hours, {dig} AS small,
                       (SELECT coalesce(sum(r.bytes), 0) FROM raw_segments r WHERE r.session_id = s.id)::bigint AS raw_bytes
                FROM sessions s LEFT JOIN projects pj ON pj.id = s.project_id
                LEFT JOIN revisions rv ON rv.id = s.revision_id LEFT JOIN controllers ct ON ct.id = s.controller_id
                ORDER BY s.id""")).fetchall()
        return {r["id"]: Local(r["id"], r["status"], r["started_at"], r["stopped_at"], r["scratch"], int(r["raw_bytes"]),
                               float(r["hours"] or 0), r["small"], bool(r["archived"])) for r in rows}

    async def target_key(self) -> tuple[dict, str]:
        t, me = await self.d.share.saved_target(), await self.d.share.install()
        tg = self.d.share.make(t) if t["kind"] != "none" else None
        return me, (f"{tg.where()}|{me['name']}" if tg else "")

    def known(self, key: str) -> dict:
        """What the state says is on this share (another share or name: nothing)."""
        if self.state["target"] != key:
            self.state["target"] = key
            self.state["sessions"] = {}
            self.state["snapshot"] = None
        return self.state["sessions"]

    async def look(self) -> None:
        """Which recordings have no bundle on the share yet (as the state knows it)."""
        _, key = await self.target_key()
        known = self.known(key)
        local = await self.local()
        self.waiting = [s for s in local.values() if s.eligible and not s.archived and not same_start(
            (known.get(str(s.id)) or {}).get("started"), s.started_at)]

    # the loop -------------------------------------------------------------------------------------------------
    async def run(self) -> None:
        self._wake = asyncio.Event()
        while True:
            self._wake.clear()
            try:
                await self.step()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - the loop must go on
                log.exception("backup runner")
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._wake.wait(), TICK_S)

    async def step(self) -> None:
        if self.hold():
            return
        cfg = await self.settings()
        if self.bin_soon:
            self.bin_soon = False
            if cfg["enabled"] or (self.archive_on is not None and await self.archive_on()):
                await self.bin_pass()
        t = (await self.d.share.saved_target())["kind"]
        if t == "none":
            self.manual = False
            return
        await self.look()
        now = self.d.clock()
        why = why_due(cfg, self.state.v, now, [(s.stopped_at or s.started_at).timestamp() for s in self.waiting],
                      self.manual)
        if why:
            self.manual = False
            await self.backup(why)

    def request(self) -> None:
        """Back up now."""
        self.manual = True
        self.kick()

    def deleted(self, sid: int) -> None:
        """A recording was deleted here: its bundle goes to the bin (now, when the share can be reached)."""
        self.bin_soon = True
        self.kick()

    # a run ----------------------------------------------------------------------------------------------------
    async def _watch(self) -> None:
        while True:
            try:
                self.gate.blocked = await self.d.recording()
            except Exception:  # noqa: BLE001
                self.gate.blocked = False
            await asyncio.sleep(GATE_S)

    async def _free_of_recordings(self, run: dict) -> None:
        """Wait while a recording runs (status: waiting)."""
        if not self.gate.blocked:
            return
        t0 = self.d.clock()
        self.phase = "waiting"
        while self.gate.blocked:
            await asyncio.sleep(GATE_S)
        self.phase = "running"
        run["waited_s"] = run.get("waited_s", 0) + self.d.clock() - t0

    async def connect(self) -> tuple[Any, OwnFolder, dict, str]:
        t, me = await self.d.share.saved_target(), await self.d.share.install()
        if t["kind"] == "none":
            raise TargetError("not_set_up", "No share is set up: pick one in Settings → Backups.")
        tg = self.d.share.make(t)
        key = f"{tg.where()}|{me['name']}"
        try:
            own = await self.io(claim, tg, me, bundle.APP_VERSION)
        except BaseException:
            await self.io(tg.close)
            raise
        return tg, own, me, key

    async def backup(self, trigger: str) -> dict:
        """One run: a settings snapshot, the bundles that aren't on the share, the small parts that changed, the bin."""
        async with self._busy:
            return await self._backup(trigger)

    async def _backup(self, trigger: str) -> dict:
        now = self.d.clock()
        cfg = await self.settings()
        run: dict = {"id": uuid.uuid4().hex[:8], "started": now, "finished": None, "trigger": trigger, "result": None,
                     "bytes": 0, "written": 0, "small": 0, "binned": 0, "expired": 0, "snapshot": None, "waited_s": 0.0,
                     "errors": [], "error": None}
        slot = last_slot(cfg["schedule"], now)
        self.phase, self.trigger, self.progress = "running", trigger, {}
        self.gate.blocked = await self.d.recording()
        watcher = asyncio.create_task(self._watch())
        tg = None
        try:
            await self._free_of_recordings(run)
            tg, own, me, key = await self.connect()
            known = self.known(key)
            space = await self.io(own.free)
            free = space.free
            self.state["share"] = {"free": space.free, "total": space.total, "at": self.d.clock()}

            # the settings
            self.progress = {"step": "snapshot"}
            run["snapshot"] = await self._snapshot(own, me, "backup", before_update=False)

            # the recordings
            local = await self.local(small=True)
            listing = {f: await self.io(names_in, own, f) for f in ("recordings", "archive")}
            plan = make_plan(local, listing, known)
            for folder, name in plan.bin:
                await self._bin(own, folder, name, run)
            for sid in plan.check:
                folder = "archive" if str(sid) in listing["archive"] else "recordings"
                started = await self.io(started_on_share, own, f"{folder}/{sid}")
                if started is not None and same_start(started, local[sid].started_at):
                    known[str(sid)] = {"started": local[sid].started_at.isoformat(), "small": None, "where": folder,
                                       "bytes": (known.get(str(sid)) or {}).get("bytes")}
                    if local[sid].eligible:
                        plan.small.append(sid)
                else:
                    await self._bin(own, folder, str(sid), run)
                    if local[sid].eligible:
                        plan.write.append(sid)
            for name in plan.parts:
                await self.io(own.delete_tree, f"recordings/{name}")
            # the bin: what's past its days goes first (it makes room)
            self.progress = {"step": "bin"}
            for name in bin_expired(await self.io(names_in, own, "bin"), int(cfg["bin_days"]), self.d.clock()):
                await self.io(own.delete_tree, f"bin/{name}")
                run["expired"] += 1
            if run["expired"] or run["binned"]:
                free = (await self.io(own.free)).free
            for sid in sorted(set(plan.small)):
                self.progress = {"step": "small", "id": sid}
                self.touching = sid
                await self._free_of_recordings(run)
                try:
                    run["bytes"] += await self._small(own, local[sid], known)
                    run["small"] += 1
                except TargetError:
                    raise
                except Exception as e:  # noqa: BLE001
                    log.exception("backup: recording %d's small part", sid)
                    run["errors"].append({"id": sid, "message": f"{type(e).__name__}: {e}"[:300]})

            todo = sorted(set(plan.write))
            need = sum(local[s].size for s in todo)
            self.progress = {"step": "recordings", "n": 0, "of": len(todo), "done": 0, "total": need}
            for i, sid in enumerate(todo):
                s = local[sid]
                self.progress.update(n=i + 1, id=sid)
                self.touching = sid
                if free < s.size + FULL_MARGIN:
                    raise TargetError("full", f"The share has {free / 1e9:.1f} GB free, and the next recording "
                                              f"(#{sid}) needs about {s.size / 1e9:.1f} GB.")
                try:
                    written = await self._recording(own, s, run, known)
                except TargetError:
                    raise
                except Exception as e:  # noqa: BLE001 - one recording that can't be read doesn't stop the others
                    log.exception("backup: recording %d", sid)
                    run["errors"].append({"id": sid, "message": f"{type(e).__name__}: {e}"[:300]})
                    continue
                free -= written
                run["bytes"] += written
                self.state.save()
            space = await self.io(own.free)
            self.state["share"] = {"free": space.free, "total": space.total, "at": self.d.clock()}
            await self.io(own.record_run)
            await self.look()  # what's still waiting, for the page
            run["result"] = "partial" if run["errors"] else "ok"
        except Paused:
            run["result"], run["error"] = "failed", {"code": "other", "message": "A recording started."}
        except TargetError as e:
            run["result"], run["error"] = "failed", {"code": e.code, "message": e.message}
            if e.code == "full":
                self.state["share_full"] = True
        except asyncio.CancelledError:
            self.gate.blocked = True  # the copying thread stops at its next chunk
            run["result"], run["error"] = "failed", {"code": "stopped", "message": "The api stopped during the backup."}
            raise
        except Exception as e:  # noqa: BLE001
            log.exception("backup run")
            run["result"], run["error"] = "failed", {"code": "other", "message": f"{type(e).__name__}: {e}"[:300]}
        finally:
            self.touching = None
            watcher.cancel()
            if tg is not None:
                with contextlib.suppress(Exception):
                    await self.io(tg.close)
            self._finish(run, slot)
        return run

    def _finish(self, run: dict, slot: float | None) -> None:
        run["finished"] = self.d.clock()
        self.state["last_try"] = run["started"]
        if run["result"] == "ok":
            self.state["last_good"] = run["finished"]
            self.state["failed"] = None
            self.state["share_full"] = False
            if slot is not None:
                self.state["last_slot"] = max(self.state.get("last_slot") or 0, slot)
        else:
            self.state["failed"] = run["error"] or {"code": "partial", "message": f"{len(run['errors'])} recording(s) "
                                                                                 "couldn't be backed up."}
        self.state["runs"] = ([run] + self.state["runs"])[:RUNS_KEPT]
        self.state.save()
        self.phase, self.trigger, self.progress = "idle", None, {}
        log.info("backup (%s): %s, %d recording(s), %.1f MB, %.0f s%s", run["trigger"], run["result"], run["written"],
                 run["bytes"] / 1e6, run["finished"] - run["started"],
                 f": {run['error']['message']}" if run["error"] else "")

    async def _snapshot(self, own: OwnFolder, me: dict, why: str, before_update: bool) -> str | None:
        """A settings snapshot when they changed since the last one on the share (always before an update). Its name."""
        snap = await snapshot.take(self.d.pool())
        last = self.state["snapshot"] or {}
        names = await self.io(snapshot.listed, own)
        if not before_update and last.get("digest") == snap.digest and last.get("name") in names:
            return None
        try:
            async with self.d.pool().connection() as conn:
                app = await bundle.app_info(conn)
        except Exception:  # noqa: BLE001 - a database from before schema_migrations: still worth keeping
            app = {"version": bundle.APP_VERSION, "git": bundle.APP_GIT or None, "schema": None}
        at = datetime.fromtimestamp(self.d.clock(), timezone.utc)
        name = await self.io(snapshot.write, own, snap, app, me, why, at, before_update)
        await self.io(snapshot.prune, own)
        self.state["snapshot"] = {"digest": snap.digest, "name": name}
        self.state.save()
        return name

    async def _bin(self, own: OwnFolder, folder: str, name: str, run: dict | None) -> None:
        dst = await self.io(to_bin, own, folder, name, self.d.clock())
        self.state["sessions"].pop(name, None)
        cfg = await self.settings()
        if int(cfg["bin_days"]) == 0:
            await self.io(own.delete_tree, f"bin/{dst}")
        if run is not None:
            run["binned"] += 1
        log.info("backup: %s/%s moved to the bin (%s)", folder, name, dst)

    async def _recording(self, own: OwnFolder, s: Local, run: dict, known: dict) -> int:
        """A recording's bundle into recordings/<id>/: back out of the bin when it's there, else written (and resumed
        after a recording started in the middle). Its size on the share."""
        back = await self._from_bin(own, s)
        if back is not None:
            known[str(s.id)] = {"started": s.started_at.isoformat(), "small": None, "where": "recordings", "bytes": back}
            run["small"] += 1
            return await self._small(own, s, known)
        while True:
            await self._free_of_recordings(run)
            try:
                m = await self._write_bundle(own, s)
                break
            except Paused:
                continue
        known[str(s.id)] = {"started": s.started_at.isoformat(), "small": s.small, "where": "recordings",
                            "bytes": m["bytes"], "at": self.d.clock()}
        run["written"] += 1
        return m["bytes"]

    async def _from_bin(self, own: OwnFolder, s: Local) -> int | None:
        """A bundle of this very recording in the bin (it was moved to Scratch and back): renamed back."""
        for name in sorted((n for n in await self.io(names_in, own, "bin") if n.startswith(f"{s.id}-")), reverse=True):
            if not BIN_NAME.match(name):
                continue
            started = await self.io(started_on_share, own, f"bin/{name}")
            if started is not None and same_start(started, s.started_at):
                await self.io(own.rename, f"bin/{name}", f"recordings/{s.id}")
                log.info("backup: recording %d back from the bin (%s)", s.id, name)
                return 0
        return None

    async def _write_bundle(self, own: OwnFolder, s: Local, folder: str = "recordings", gate: Gate | None = None,
                            progress: dict | None = None) -> dict:
        """The bundle into <folder>/<id>.part, then renamed to <folder>/<id> (recordings/, or archive/ when archive.py
        writes it with backup off). Resumes a .part cut off before; stops (Paused) within a chunk when `gate` says."""
        gate = gate or self.gate
        progress = self.progress if progress is None else progress
        dest, part = f"{folder}/{s.id}", f"{folder}/{s.id}.part"
        staging = self.d.data_dir / "bundles" / f"backup-{uuid.uuid4().hex}"
        pool = self.d.pool()
        ex = await bundle.prepare(pool, self.d.data_dir, s.id, staging)
        try:
            await self.io(own.makedirs, part)
            have = await self.io(remote_sizes, own, part)
            made: set[str] = set()
            async with contextlib.aclosing(bundle.members(pool, self.d.data_dir, ex)) as files:
                async for name, path in files:
                    gate.check()
                    sub = name.rpartition("/")[0]
                    if name in have and have[name] == path.stat().st_size:
                        sha, size = await self.io(local_sha, path, gate)
                        progress["done"] = progress.get("done", 0) + size
                    else:
                        if sub not in made:
                            await self.io(own.makedirs, f"{part}/{sub}")
                            made.add(sub)
                        sha, size = await self.io(upload, own, path, f"{part}/{name}", gate, progress)
                    ex.files.append({"path": name, "bytes": size, "sha256": sha})
            m = bundle.manifest(ex)
            await self.io(own.write, f"{part}/manifest.json", m)
            await self.io(own.rename, part, dest)
            log.info("backup: recording %d written to %s/ (%.1f MB)", s.id, folder, json.loads(m)["bytes"] / 1e6)
            return json.loads(m)
        finally:
            await asyncio.to_thread(shutil.rmtree, staging, True)

    async def _small(self, own: OwnFolder, s: Local, known: dict) -> int:
        """manifest.json and the SMALL_TABLES of a recording's bundle, again. Bytes written."""
        k = known[str(s.id)]
        base = f"{k.get('where') or 'recordings'}/{s.id}"
        m = json.loads(await self.io(own.read, f"{base}/manifest.json"))
        staging = self.d.data_dir / "bundles" / f"backup-{uuid.uuid4().hex}"
        pool = self.d.pool()
        written = 0
        try:
            ex = await bundle.prepare(pool, self.d.data_dir, s.id, staging)
            files = {f["path"]: f for f in m.get("files", [])}
            for table in SMALL_TABLES:
                path = await bundle.write_table(pool, ex, table)
                name = f"rows/{table}.parquet"
                await self.io(own.makedirs, f"{base}/rows")
                sha, size = await self.io(upload, own, path, f"{base}/{name}", Gate(), {})
                files[name] = {"path": name, "bytes": size, "sha256": sha}
                m.setdefault("tables", {})[table] = ex.tables[table]
                written += size
            m.update(session=ex.head["session"], board=ex.head["board"],
                     updated_at=datetime.fromtimestamp(self.d.clock(), timezone.utc).isoformat(timespec="seconds"))
            m["files"] = list(files.values())
            m["bytes"] = sum(f["bytes"] for f in m["files"])
            data = json.dumps(m, indent=1, ensure_ascii=False).encode()
            await self.io(own.write, f"{base}/manifest.json", data)
            written += len(data)
        finally:
            await asyncio.to_thread(shutil.rmtree, staging, True)
        k.update(small=s.small, bytes=m["bytes"], at=self.d.clock())
        self.state.save()
        return written

    async def bin_pass(self) -> None:
        """Only the bin moves: bundles whose recording was deleted here. A few renames, so also while recording."""
        async with self._busy:
            tg = None
            try:
                tg, own, _, key = await self.connect()
                local = await self.local()
                self.known(key)
                for folder in ("recordings", "archive"):
                    for name in await self.io(names_in, own, folder):
                        if name.isdigit() and (int(name) not in local or (local[int(name)].scratch and
                                                                          not local[int(name)].archived)):
                            await self._bin(own, folder, name, None)
                self.state.save()
            except TargetError as e:
                log.info("backup: the bin waits for the next run (%s)", e.message)
            finally:
                if tg is not None:
                    with contextlib.suppress(Exception):
                        await self.io(tg.close)

    # before an update or a restart ----------------------------------------------------------------------------
    async def before(self, why: str) -> dict | None:
        """A settings snapshot before an update (migrations to run) or a restart from the app, when backups and that
        tick are on. Never takes longer than BEFORE_TIMEOUT_S, never raises: what's next goes on regardless."""
        try:
            cfg = await self.settings()
            if not (cfg["enabled"] and cfg["before_update"]):
                return None
            if (await self.d.share.saved_target())["kind"] == "none":
                return None
        except Exception as e:  # noqa: BLE001 - e.g. a database from before the settings table
            log.info("backup before %s: skipped (%s)", why, e)
            return None
        return await self._before(why)

    async def _before(self, why: str) -> dict:
        now = self.d.clock()
        run: dict = {"id": uuid.uuid4().hex[:8], "started": now, "finished": None, "trigger": why, "result": None,
                     "bytes": 0, "written": 0, "small": 0, "binned": 0, "expired": 0, "snapshot": None, "waited_s": 0.0,
                     "errors": [], "error": None}
        tg = None
        try:
            async def go():
                nonlocal tg
                tg, own, me, key = await self.connect()
                self.known(key)
                run["snapshot"] = await self._snapshot(own, me, why, before_update=why == "before_update")
                await self.io(own.record_run)
            await asyncio.wait_for(go(), BEFORE_TIMEOUT_S)
            run["result"] = "ok"
        except TargetError as e:
            run["result"], run["error"] = "failed", {"code": e.code, "message": e.message}
        except (asyncio.TimeoutError, TimeoutError):
            run["result"], run["error"] = "failed", {"code": "unreachable", "message": "The share didn't answer in time."}
        except Exception as e:  # noqa: BLE001
            log.exception("backup before %s", why)
            run["result"], run["error"] = "failed", {"code": "other", "message": f"{type(e).__name__}: {e}"[:300]}
        finally:
            if tg is not None:
                with contextlib.suppress(Exception):
                    await self.io(tg.close)
        # a snapshot alone isn't a whole backup: it doesn't count as the last good one, but its failure shows
        run["finished"] = self.d.clock()
        self.state["runs"] = ([run] + self.state["runs"])[:RUNS_KEPT]
        if run["result"] != "ok":
            self.state["failed"], self.state["last_try"] = run["error"], run["started"]
        self.state.save()
        log.info("backup before %s: %s%s", why, run["result"], f": {run['error']['message']}" if run["error"] else "")
        return run

    # what the page and the top bar show -----------------------------------------------------------------------
    def pending(self) -> dict:
        return {"recordings": len(self.waiting), "bytes": sum(s.size for s in self.waiting)}

    def warnings(self, cfg: dict, now: float) -> list[dict]:
        """The backup warnings that are active now, shaped like the computer's (computer.py): {id, level, chip, title,
        detail, todo, banner, since, link}."""
        if not cfg["enabled"]:
            return []
        out: list[dict] = []
        st = self.state
        failed = st["failed"] or None
        code = (failed or {}).get("code")
        last_good = st["last_good"]
        since = last_good or cfg.get("enabled_at")
        days = int(cfg["overdue_days"])
        w = lambda **k: {"level": "warning", "banner": None, "since": None, "link": SETTINGS_PAGE, **k}  # noqa: E731
        if code in REACH_CODES:
            login = code == "login"
            out.append(w(id="backup_share", chip="Share: login refused" if login else "Share unreachable",
                         title="The share refused the login" if login else "The backup share can't be reached",
                         detail=f"{failed['message']} The app tries again every {int(RETRY_S // 60)} minutes.",
                         todo="Check the user and password in Settings → Backups, then Test." if login else
                         "Check that the NAS (or the disk) is on and reachable, then Test in Settings → Backups."))
        need = self.pending()["bytes"] + SNAPSHOT_BYTES
        share = st["share"] or {}
        if st["share_full"] or (share.get("free") is not None and share["free"] < need + FULL_MARGIN):
            out.append(w(id="backup_full", chip="Share nearly full",
                         title="The share has less room than the next backup needs",
                         detail=f"{(share.get('free') or 0) / 1e9:.1f} GB free; the next backup needs about "
                                f"{need / 1e9:.1f} GB.",
                         todo="Make room on the share, or give the NAS a bigger disk." + (
                             " Recordings you delete here stay there for a day." if cfg["bin_days"] else "")))
        if failed and code not in REACH_CODES and code != "full":
            out.append(w(id="backup_failed", chip="Backup failed", title="The last backup failed",
                         detail=failed.get("message") or "",
                         todo="The reason is in Settings → Backups, under Last runs."))
        if since is not None and now - since > days * 86400:
            out.append(w(id="backup_overdue", chip="Backup overdue",
                         title=f"No good backup for more than {days} {'day' if days == 1 else 'days'}",
                         detail="The last good one was " + (_ago(now - last_good) if last_good else "never") + ".",
                         todo="Back up now in Settings → Backups; if it fails, the reason is there under Last runs.",
                         since=None))
        return out

    async def health(self) -> dict:
        """For the top bar and Settings → Health: {enabled, phase, last_good, failed, warnings}."""
        try:
            cfg = await self.settings()
        except Exception:  # noqa: BLE001 - never breaks the computer's report
            return {"enabled": False, "phase": self.phase, "last_good": None, "failed": None, "bin_days": 0,
                    "warnings": []}
        return {"enabled": cfg["enabled"], "phase": self.phase, "last_good": self.state["last_good"],
                "failed": self.state["failed"], "bin_days": cfg["bin_days"], "warnings": self.warnings(cfg, self.d.clock())}

    async def report(self) -> dict:
        cfg = await self.settings()
        now = self.d.clock()
        nxt = None
        if cfg["enabled"]:
            cands = []
            if cfg["schedule"]["on"]:
                cands.append((next_slot(cfg["schedule"], now), "schedule"))
            if cfg["after_recording"] and self.waiting:
                cands.append((max((s.stopped_at or s.started_at).timestamp() for s in self.waiting) + AFTER_STOP_S,
                              "after_recording"))
            if self.state["failed"]:
                cands.append(((self.state["last_try"] or now) + RETRY_S, "retry"))
            if cands:
                at, why = min(cands)
                nxt = {"at": max(at, now), "why": why}
        return {
            "settings": cfg,
            "phase": self.phase, "trigger": self.trigger, "progress": self.progress,
            "recording": self.gate.blocked,
            "next": nxt,
            "last_good": self.state["last_good"],
            "pending": self.pending(),
            "share": self.state["share"],
            "runs": self.state["runs"],
            "warnings": self.warnings(cfg, now),
        }


def _ago(s: float) -> str:
    if s < 3600:
        return f"{max(1, round(s / 60))} min ago"
    if s < 2 * 86400:
        return f"{round(s / 3600)} h ago"
    return f"{round(s / 86400)} days ago"


# -- the api ---------------------------------------------------------------------------------------------------
class ScheduleIn(BaseModel):
    on: bool = True
    every: Literal["daily", "weekly", "hours"] = "daily"
    hours: int = Field(6, ge=1, le=24)
    weekday: int = Field(0, ge=0, le=6)  # Monday = 0
    at: str = Field("03:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    tz: str = Field("UTC", max_length=64)


class BackupIn(BaseModel):
    enabled: bool
    after_recording: bool = True
    schedule: ScheduleIn = ScheduleIn()
    before_update: bool = True
    bin_days: int = Field(1, ge=0, le=BIN_DAYS_MAX)  # keep a deleted recording's bundle a day (1) or not (0)
    overdue_days: int = Field(2, ge=1, le=365)


def _people_only(request: Request) -> None:
    if request.headers.get("x-pst-client") == "mcp":
        raise HTTPException(403, "agents don't change or start backups")


def setup(app: FastAPI, deps: Deps) -> Runner:
    r = Runner(deps)

    @app.get("/api/backups")
    async def backups_state():
        """Backing up: {settings, phase (idle | waiting: for a recording to end | running), trigger, progress, next {at,
        why}, last_good, pending {recordings, bytes}, share {free, total, at}, runs [newest first], warnings}."""
        return await r.report()

    @app.put("/api/backups/settings")
    async def backups_save(body: BackupIn, request: Request):
        """The backup switch and its ticks. Switching it on needs a share."""
        _people_only(request)
        old = await r.settings()
        v = body.model_dump()
        v["schedule"]["tz"] = v["schedule"]["tz"] if zone(v["schedule"]["tz"]) is not timezone.utc else "UTC"
        if v["enabled"] and (await deps.share.saved_target())["kind"] == "none":
            raise HTTPException(409, "Pick a network share or a folder on this computer first, and Save it.")
        v["enabled_at"] = (old.get("enabled_at") if old["enabled"] else deps.clock()) if v["enabled"] else None
        await deps.save_setting(SETTINGS_KEY, v)
        r.kick()
        return await r.report()

    @app.post("/api/backups/run")
    async def backups_run(request: Request):
        """Back up now (it waits while a recording runs)."""
        _people_only(request)
        if (await deps.share.saved_target())["kind"] == "none":
            raise HTTPException(409, "Pick a network share or a folder on this computer first, and Save it.")
        if r.phase != "idle":
            raise HTTPException(409, "A backup is running already.")
        if r.hold():
            raise HTTPException(409, "A restore is running: backups wait until it's done.")
        r.request()
        return {"requested": True}

    return r

