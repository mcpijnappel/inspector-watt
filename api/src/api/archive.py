"""The archive (#29, branch 4): room on this computer. A recording's full-rate files leave it; the share keeps them.

What stays here: the recording's row, events, phases, logs, bus messages, and the 10 ms, 1 s, 1 min and 1 h summaries
(and its raw_segments rows, which say which files it had). So the overview, zoom to 10 ms, finding phases again and
Compare keep working. Zooming further reads the minutes in view straight from the share (`read_raw`).

- **The switch** (settings `archive`) is independent of the backup switch (backuprun.py). With backup on a recording's
  bundle is already in recordings/ on the share, so archiving it is a rename to archive/. Without one (backup off, or
  not backed up yet) the bundle is written into archive/ first and read back to check it.
- **When:** only when the free disk drops below a set amount (default: the free space capture keeps, plus 2 GB). The
  oldest recordings go first, until it is 1 GB above that again. And by hand: a recording, a selection, the oldest N.
- **Never** the running recording, Scratch (it never goes to the share), or one marked Keep on this computer
  (`config.keep`). An archived recording is marked in its own config (`config.archived`): no schema change.
- **Never slows a recording.** Renaming on the share and deleting files here may run during one; writing a bundle
  waits for it to end (the automatic pass skips those until then), and so does Fetch back.
- **Still low with everything archived:** the oldest archived recordings drop their 10 ms summary and keep the 1 s
  one (`step_down`). Their 10 ms rows are replaced, an hour at a time, by one row per second with the same min, max,
  sum and count, so a refresh of the 1 s summary (TimescaleDB's policy, or by hand) gives exactly the same rows. The
  database reuses the room rather than giving it back to the disk, so after a step-down the next one waits until the
  free disk has dropped further.
- **Fetch back all** copies the full-rate files back (and the 10 ms rows of a stepped-down one), checking each one.
  With backup on its bundle moves back to recordings/; without, it stays in archive/, so archiving it again only
  drops the files here.
- **Deleting** an archived recording moves its bundle to bin/ like any other (backuprun.py's bin pass).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import shutil
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

import numpy as np
import pyarrow.parquet as pq
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from psycopg.types.json import Jsonb

from . import bundle, trace
from .backuprun import BIN_NAME, GATE_S, Gate, Paused, Runner, bin_expired, low_priority, names_in, same_start
from .backups import OwnFolder
from .share import TargetError

log = logging.getLogger("api.archive")

SETTINGS_KEY = "archive"
DEFAULTS: dict = {"enabled": False, "enabled_at": None, "below_gb": None, "step_down": True}
MARGIN_GB = 2.0  # default threshold: capture's free space to keep plus this
ABOVE_B = 1 << 30  # an automatic pass archives until the disk is this much above the threshold again
TICK_S = 60.0
STEP = timedelta(hours=1)  # a step-down replaces an hour of 10 ms rows per transaction
STEP_PAUSE_S = 0.2
SUMMARY_10MS_BPH = 4.3e6  # the 10 ms summary of an hour of recording on disk, compressed (measured)
STEP_DOWN_AGE = timedelta(days=1)  # well past the 1 s summary's refresh window (6 h) and the compression (1 day)
STEP_AGAIN_B = 256 << 20  # a step-down again only once the disk is this much lower than at the last one
SHARE_TIMEOUT_S = 20.0  # zooming into an archived recording: the share must answer within this
READ_KEEP_S = 60.0  # the share stays connected this long after a view, for the next one
BIN_EVERY_S = 6 * 3600.0  # with backup off, the archive empties the bin's old entries this often
LOG_KEPT = 30
SETTINGS_PAGE = {"href": "#/settings/backups", "label": "Settings → Backups"}
OFF_MESSAGE = "The archive is off: switch it on in Settings → Backups."


def settings_of(v) -> dict:
    return {**DEFAULTS, **(v if isinstance(v, dict) else {})}


def threshold(cfg: dict, min_free: int) -> int:
    """Free disk (bytes) below which the oldest recordings are archived."""
    if cfg.get("below_gb") is not None:
        return int(float(cfg["below_gb"]) * 2**30)
    return int(min_free + MARGIN_GB * 2**30)


class ShareAway(Exception):
    """The share can't be read now: the view says so, and the rest still works."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


# -- what can go -----------------------------------------------------------------------------------------------
@dataclass
class Rec:
    id: int
    name: str
    status: str
    started_at: datetime
    stopped_at: datetime | None
    hours: float
    scratch: bool
    keep: bool
    archived: dict | None
    raw_bytes: int

    @property
    def ended(self) -> datetime:
        return max(self.started_at + timedelta(hours=self.hours), self.stopped_at or self.started_at)

    def why_not(self) -> str | None:
        """Why it can't be archived (None: it can)."""
        if self.archived is not None:
            return "It's archived already."
        if self.status == "running":
            return "It's recording."
        if self.scratch:
            return "Scratch recordings never go to the share: move it to a project first."
        if self.keep:
            return "It's marked Keep on this computer."
        if self.raw_bytes <= 0:
            return "It has no full-rate files to move."
        return None

    @property
    def summary_bytes(self) -> int:
        return int(self.hours * SUMMARY_10MS_BPH)


def oldest(recs: list[Rec], need: int | None = None, n: int | None = None) -> list[Rec]:
    """The oldest recordings that can be archived: as many as free `need` bytes, or `n` of them (None: all)."""
    out, freed = [], 0
    for r in sorted(recs, key=lambda r: (r.started_at, r.id)):
        if r.why_not() is not None:
            continue
        if (need is not None and freed >= need) or (n is not None and len(out) >= n):
            break
        out.append(r)
        freed += r.raw_bytes
    return out


def to_step_down(recs: list[Rec], need: int, now: datetime) -> list[Rec]:
    """The oldest archived recordings that still have their 10 ms summary, as many as free about `need` bytes."""
    out, freed = [], 0
    for r in sorted(recs, key=lambda r: (r.started_at, r.id)):
        if freed >= need:
            break
        if r.archived is None or r.archived.get("only_1s") is True or r.ended > now - STEP_DOWN_AGE:
            continue
        out.append(r)
        freed += r.summary_bytes
    return out


def raw_index(table) -> list[tuple[str, int, int]]:
    """A bundle's rows/raw_segments as (path in the bundle, start_idx, n_samples), in order."""
    d = table.to_pydict()
    return sorted(zip(d["path"], d["start_idx"], d["n_samples"]), key=lambda x: x[1])


def read_bundle_raw(own: OwnFolder, base: str, index: list[tuple[str, int, int]], i0: int, i1: int) -> tuple[np.ndarray, float]:
    """Samples [i0, i1) from an archived bundle: only the minute files in view, and in them only the 1 s row groups
    that overlap (Parquet seeks to them)."""
    out = np.full(i1 - i0, np.nan, np.float32)
    covered = np.zeros(i1 - i0, bool)
    for path, start, n in index:
        if start >= i1 or start + n <= i0:
            continue
        with own.open_read(f"{base}/{path}") as f:
            trace.read_range(pq.ParquetFile(f), start, i0, i1, out, covered)
    return out, float(covered.mean()) if len(covered) else 0.0


def check_remote(own: OwnFolder, base: str, m: dict, gate: Gate | None = None) -> None:
    """Read every file of a bundle on the share back and compare it with its manifest (the only copy, soon)."""
    for f in m["files"]:
        sha, size = hashlib.sha256(), 0
        with own.open_read(f"{base}/{f['path']}") as src:
            while True:
                if gate is not None:
                    gate.check()
                chunk = src.read(4 << 20)
                if not chunk:
                    break
                sha.update(chunk)
                size += len(chunk)
        if size != f["bytes"] or sha.hexdigest() != f["sha256"]:
            raise TargetError("other", f"{base}/{f['path']} on the share doesn't match its checksum")


def listed_whole(own: OwnFolder, base: str, m: dict) -> None:
    """A bundle that was written (and checked) by a backup: every file is there, at its size."""
    have: dict[str, int] = {}
    for sub in {f["path"].rpartition("/")[0] for f in m["files"]}:
        for e in own.list(f"{base}/{sub}"):
            have[f"{sub}/{e.name}"] = e.size
    for f in m["files"]:
        if have.get(f["path"]) != f["bytes"]:
            raise TargetError("other", f"{base}/{f['path']} is missing on the share or has the wrong size")


def download(own: OwnFolder, src: str, dst: Path, want: dict | None, gate: Gate | None, progress: dict) -> None:
    """A file from the share to dst (via dst.part), checked against its manifest entry."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")
    sha, size = hashlib.sha256(), 0
    with own.open_read(src) as f, open(tmp, "wb") as out:
        while True:
            if gate is not None:
                gate.check()
            chunk = f.read(4 << 20)
            if not chunk:
                break
            sha.update(chunk)
            out.write(chunk)
            size += len(chunk)
            progress["done"] = progress.get("done", 0) + len(chunk)
    if want is not None and (size != want["bytes"] or sha.hexdigest() != want["sha256"]):
        tmp.unlink(missing_ok=True)
        raise TargetError("other", f"{src} on the share doesn't match its checksum")
    tmp.replace(dst)


# -- the archiver ------------------------------------------------------------------------------------------------
@dataclass
class Deps:
    pool: Callable[[], Any]
    data_dir: Path
    runner: Runner  # the backup runner: its share connection, its state of what's where, its bin
    get_setting: Callable[[str], Awaitable[Any]]
    save_setting: Callable[[str, Any], Awaitable[Any]]
    recording: Callable[[], Awaitable[bool]]
    min_free: Callable[[], Awaitable[int]]  # capture's free space to keep (bytes)
    disk_free: Callable[[], int] | None = None
    clock: Callable[[], float] = time.time


class Archiver:
    def __init__(self, deps: Deps):
        self.d = deps
        self.r = deps.runner
        self.io_pool = ThreadPoolExecutor(1, thread_name_prefix="archive", initializer=low_priority)
        self.read_pool = ThreadPoolExecutor(1, thread_name_prefix="archive-read")  # zooming: not at low priority
        self.queue: list[tuple[str, int]] = []  # ("archive" | "fetch", id), by hand
        self.current: dict | None = None
        self.gate = Gate()
        self._wake: asyncio.Event | None = None
        self._indexes: dict[tuple[int, str], list] = {}  # (id, started) -> its bundle's raw files (small)
        self._reader: tuple[Any, OwnFolder, float] | None = None  # (target, own folder, last used)
        self._bin_at = 0.0
        self.r.archive_on = self.enabled
        self.hold: Callable[[], bool] = lambda: False  # restore.py: while it restores, nothing is archived

    # helpers --------------------------------------------------------------------------------------------------
    async def io(self, fn, *a):
        return await asyncio.get_running_loop().run_in_executor(self.io_pool, lambda: fn(*a))

    async def settings(self) -> dict:
        return settings_of(await self.d.get_setting(SETTINGS_KEY))

    async def enabled(self) -> bool:
        return bool((await self.settings())["enabled"])

    def kick(self) -> None:
        if self._wake is not None:
            self._wake.set()

    def disk_free(self) -> int:
        if self.d.disk_free is not None:
            return self.d.disk_free()
        return shutil.disk_usage(self.d.data_dir).free

    @property
    def state(self) -> dict:
        """Kept in the backup runner's state file (backup-state.json), next to what's where on the share."""
        return self.r.state.v.setdefault("archive", {"log": []})

    def note(self, op: str, rec: Rec | int, result: str, message: str = "", trigger: str = "manual", bytes_: int = 0):
        sid = rec if isinstance(rec, int) else rec.id
        name = None if isinstance(rec, int) else rec.name
        self.state["log"] = ([{"at": self.d.clock(), "op": op, "id": sid, "name": name, "result": result,
                               "message": message, "trigger": trigger, "bytes": bytes_}] + self.state["log"])[:LOG_KEPT]
        self.r.state.save()

    async def recs(self, ids: list[int] | None = None) -> list[Rec]:
        where = "WHERE s.id = ANY(%(ids)s)" if ids is not None else ""
        async with self.d.pool().connection() as conn:
            rows = await (await conn.execute(f"""
                SELECT s.id, s.name, s.status, s.started_at, s.stopped_at, coalesce(pj.scratch, false) AS scratch,
                       s.n_samples * s.sample_period_s / 3600.0 AS hours, s.config -> 'archived' AS archived,
                       coalesce(s.config -> 'keep' = 'true'::jsonb, false) AS keep,
                       (SELECT coalesce(sum(r.bytes), 0) FROM raw_segments r WHERE r.session_id = s.id)::bigint AS raw_bytes
                FROM sessions s LEFT JOIN projects pj ON pj.id = s.project_id {where}
                ORDER BY s.started_at, s.id""", {"ids": ids})).fetchall()
        return [Rec(r["id"], r["name"], r["status"], r["started_at"], r["stopped_at"], float(r["hours"] or 0), r["scratch"],
                    r["keep"], r["archived"], int(r["raw_bytes"])) for r in rows]

    async def rec(self, sid: int) -> Rec:
        got = await self.recs([sid])
        if not got:
            raise HTTPException(404, "session not found")
        return got[0]

    async def _watch(self) -> None:
        while True:
            try:
                self.gate.blocked = await self.d.recording()
            except Exception:  # noqa: BLE001
                self.gate.blocked = False
            await asyncio.sleep(GATE_S)

    async def _free_of_recordings(self) -> None:
        while self.gate.blocked:
            if self.current is not None:
                self.current["step"] = "waiting"
            await asyncio.sleep(GATE_S)

    # the loop -------------------------------------------------------------------------------------------------
    async def run(self) -> None:
        self._wake = asyncio.Event()
        watcher = asyncio.create_task(self._watch())
        try:
            with contextlib.suppress(Exception):
                await self.drop_leftovers()
            while True:
                self._wake.clear()
                try:
                    await self.step()
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001 - the loop must go on
                    log.exception("archive")
                self._close_reader(idle_only=True)
                if not self.queue:
                    with contextlib.suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(self._wake.wait(), TICK_S)
        finally:
            watcher.cancel()

    async def step(self) -> None:
        if self.hold():
            return
        while self.queue:
            op, sid = self.queue[0]
            try:
                if op == "fetch":
                    await self.fetch_back(sid)
                else:
                    await self.archive(sid, "manual")
            finally:
                self.queue.pop(0)
        cfg = await self.settings()
        if cfg["enabled"] and (await self.r.d.share.saved_target())["kind"] != "none":
            await self.auto(cfg)
            if self.d.clock() - self._bin_at > BIN_EVERY_S and not (await self.r.settings())["enabled"]:
                self._bin_at = self.d.clock()
                await self.empty_bin()

    def request(self, op: str, ids: list[int]) -> list[int]:
        added = []
        for sid in ids:
            if (op, sid) not in self.queue and not (self.current and self.current.get("id") == sid):
                self.queue.append((op, sid))
                added.append(sid)
        self.kick()
        return added

    # one recording to the share ---------------------------------------------------------------------------------
    async def archive(self, sid: int, trigger: str, wait: bool = True) -> bool:
        """Archive one recording (the same step by hand and automatic). False: it didn't (the log says why). With
        wait=False a bundle that has to be written while a recording runs is skipped instead of waited for."""
        try:
            rec = await self.rec(sid)
        except HTTPException:
            return False
        why = rec.why_not()
        if why:
            self.note("archive", rec, "skipped", why, trigger)
            return False
        if not await self.enabled():
            self.note("archive", rec, "skipped", OFF_MESSAGE, trigger)
            return False
        if self.r.touching == sid:
            self.note("archive", rec, "skipped", "A backup is writing it right now: it's archived after that.", trigger)
            return False
        self.current = {"op": "archive", "id": sid, "name": rec.name, "step": "looking", "done": 0, "total": rec.raw_bytes}
        tg = None
        try:
            tg, own, me, key = await self.r.connect()
            known = self.r.known(key)
            where = await self._locate(own, rec)
            if where == "recordings":  # backed up: a rename on the share
                self.current["step"] = "checking"
                m = await self._manifest(own, f"recordings/{sid}")
                await self.io(listed_whole, own, f"recordings/{sid}", m)
                self.current["step"] = "renaming"
                await self.io(own.makedirs, "archive")
                await self.io(own.rename, f"recordings/{sid}", f"archive/{sid}")
            elif where == "archive":  # fetched back with backup off: the bundle stayed there
                m = await self._manifest(own, f"archive/{sid}")
                await self.io(listed_whole, own, f"archive/{sid}", m)
            else:  # not on the share yet: written into archive/ and read back, once no recording runs
                if self.gate.blocked and not wait:
                    self.note("archive", rec, "skipped", "It's written to the share once the recording has ended.",
                              trigger)
                    return False
                m = await self._write(own, rec)
                self.current["step"] = "checking"
                self.current["done"] = 0
                await self.io(check_remote, own, f"archive/{sid}", m, None)
            known[str(sid)] = {**(known.get(str(sid)) or {}), "started": rec.started_at.isoformat(), "where": "archive",
                               "bytes": m.get("bytes"), "at": self.d.clock()}
            if where is None:
                known[str(sid)]["small"] = None
            self.r.state.save()
            self.current["step"] = "dropping"
            async with self.d.pool().connection() as conn:
                await conn.execute(
                    "UPDATE sessions SET config = config || jsonb_build_object('archived', %s::jsonb) WHERE id = %s",
                    (Jsonb({"at": datetime.fromtimestamp(self.d.clock(), timezone.utc).isoformat(timespec="seconds"),
                            "bytes": rec.raw_bytes, "only_1s": False}), sid))
            await self.drop_local(sid)
            log.info("archive (%s): recording %d archived, %.1f MB freed (%s)", trigger, sid, rec.raw_bytes / 1e6,
                     {"recordings": "renamed", "archive": "was there", None: "written"}[where])
            self.note("archive", rec, "ok", "", trigger, rec.raw_bytes)
            return True
        except TargetError as e:
            self.note("archive", rec, "failed", e.message, trigger)
            return False
        except Paused:
            self.note("archive", rec, "skipped", "A recording started: it's written to the share once it has ended.",
                      trigger)
            return False
        except Exception as e:  # noqa: BLE001
            log.exception("archive: recording %d", sid)
            self.note("archive", rec, "failed", f"{type(e).__name__}: {e}"[:300], trigger)
            return False
        finally:
            self.current = None
            if tg is not None:
                with contextlib.suppress(Exception):
                    await self.io(tg.close)

    async def _locate(self, own: OwnFolder, rec) -> str | None:
        """Where this very recording's bundle is on the share: "recordings", "archive" or None. A bundle under its
        number that is another recording's (another database's) goes to the bin first."""
        for folder in ("archive", "recordings"):
            if str(rec.id) not in await self.io(names_in, own, folder):
                continue
            started = await self.io(_started, own, f"{folder}/{rec.id}")
            if started is not None and same_start(started, rec.started_at):
                return folder
            await self.r._bin(own, folder, str(rec.id), None)
        return None

    async def _manifest(self, own: OwnFolder, base: str) -> dict:
        try:
            return bundle.check_manifest(json.loads(await self.io(own.read, f"{base}/manifest.json")))
        except (ValueError, bundle.BundleError) as e:
            raise TargetError("other", f"{base}/manifest.json on the share can't be read: {e}") from None

    async def _write(self, own: OwnFolder, rec: Rec) -> dict:
        """Its bundle into archive/<id>, as a backup writes one, once no recording runs (another backup or archive
        doesn't write at the same time)."""
        local = (await self.r.local()).get(rec.id)
        if local is None:
            raise TargetError("other", "the recording is gone")
        async with self.r._busy:
            self.r.touching = rec.id
            try:
                while True:
                    await self._free_of_recordings()
                    self.current["step"] = "writing"
                    try:
                        return await self.r._write_bundle(own, local, "archive", self.gate, self.current)
                    except Paused:
                        continue
            finally:
                self.r.touching = None

    async def drop_local(self, sid: int) -> int:
        """Its full-rate files off this computer (its raw_segments rows stay: they say what it had). Bytes freed."""
        async with self.d.pool().connection() as conn:
            rows = await (await conn.execute("SELECT path FROM raw_segments WHERE session_id = %s", (sid,))).fetchall()

        def drop() -> int:
            n = 0
            for r in rows:
                p = self.d.data_dir / r["path"]
                with contextlib.suppress(FileNotFoundError):
                    n += p.stat().st_size
                    p.unlink()
            shutil.rmtree(self.d.data_dir / "sessions" / str(sid), ignore_errors=True)  # and a fetch cut off half way
            trace._parquet.cache_clear()  # it holds files open: their room would stay taken
            return n
        return await asyncio.to_thread(drop)

    async def drop_leftovers(self) -> None:
        """Archived recordings whose files are still here (the api stopped half way): dropped now."""
        async with self.d.pool().connection() as conn:
            rows = await (await conn.execute("SELECT id FROM sessions WHERE config ? 'archived'")).fetchall()
        for r in rows:
            if (self.d.data_dir / "sessions" / str(r["id"])).exists():
                await self.drop_local(r["id"])
                log.info("archive: recording %d's files left here are dropped", r["id"])

    # automatic ----------------------------------------------------------------------------------------------------
    async def auto(self, cfg: dict) -> None:
        """Below the threshold: the oldest recordings, until 1 GB above it; then, with all of them archived, the 10 ms
        summary of the oldest archived ones."""
        free = self.disk_free()
        below = threshold(cfg, await self.d.min_free())
        if free >= below:
            self.state.pop("step_free", None)
            return
        need = below + ABOVE_B - free
        recs = await self.recs()
        waiting = False
        for r in oldest(recs):
            if need <= 0:
                break
            if self.queue:  # a person asked for something: that first
                return
            if await self.archive(r.id, "auto", wait=False):
                need -= r.raw_bytes
            elif self.gate.blocked:
                waiting = True
        if need <= 0 or waiting or not cfg["step_down"]:
            return
        last = self.state.get("step_free")
        if last is not None and free > last - STEP_AGAIN_B:
            return  # the last step-down's room is being reused inside the database first
        now = datetime.fromtimestamp(self.d.clock(), timezone.utc)
        done = False
        for r in to_step_down(await self.recs(), need, now):
            if self.queue:
                return
            await self.step_down(r)
            done = True
        if done:
            self.state["step_free"] = free
            self.r.state.save()

    async def step_down(self, rec: Rec, trigger: str = "auto") -> None:
        """Its 10 ms summary becomes a 1 s one, an hour at a time (one transaction each, so a recording going on at
        the same time never waits long). Each hour can be done twice: a 1 s row stays the same."""
        sid = rec.id
        self.current = {"op": "step_down", "id": sid, "name": rec.name, "step": "summary", "done": 0, "total": 0}
        try:
            async with self.d.pool().connection() as conn:
                await conn.execute("UPDATE sessions SET config = jsonb_set(config, '{archived,only_1s}', '\"started\"') "
                                   "WHERE id = %s AND config ? 'archived'", (sid,))
            a, b = bundle.MARGIN, bundle.MARGIN
            t, end = rec.started_at - a, rec.ended + b
            t = t.replace(minute=0, second=0, microsecond=0)
            self.current["total"] = int((end - t) / STEP) + 1
            while t < end:
                await step_down_hour(self.d.pool(), sid, t, t + STEP)
                t += STEP
                self.current["done"] += 1
                await asyncio.sleep(STEP_PAUSE_S)
            async with self.d.pool().connection() as conn:
                await conn.execute("UPDATE sessions SET config = jsonb_set(config, '{archived,only_1s}', 'true') "
                                   "WHERE id = %s AND config ? 'archived'", (sid,))
            log.info("archive: recording %d keeps its 1 s summary only (about %.1f MB)", sid, rec.summary_bytes / 1e6)
            self.note("step_down", rec, "ok", "", trigger, rec.summary_bytes)
        finally:
            self.current = None

    async def empty_bin(self) -> None:
        """With backup off the archive empties the bin's old entries (an archived recording deleted here)."""
        days = int((await self.r.settings())["bin_days"])
        tg = None
        try:
            tg, own, _, _ = await self.r.connect()
            for name in bin_expired(await self.io(names_in, own, "bin"), days, self.d.clock()):
                if BIN_NAME.match(name):
                    await self.io(own.delete_tree, f"bin/{name}")
        except TargetError as e:
            log.info("archive: the bin waits (%s)", e.message)
        finally:
            if tg is not None:
                with contextlib.suppress(Exception):
                    await self.io(tg.close)

    # fetch back ---------------------------------------------------------------------------------------------------
    async def fetch_back(self, sid: int) -> bool:
        """The whole recording back on this computer. Waits while a recording runs (it writes to the disk)."""
        try:
            rec = await self.rec(sid)
        except HTTPException:
            return False
        if rec.archived is None:
            self.note("fetch", rec, "skipped", "It isn't archived.")
            return False
        self.current = {"op": "fetch", "id": sid, "name": rec.name, "step": "looking", "done": 0,
                        "total": int(rec.archived.get("bytes") or rec.raw_bytes)}
        tg = None
        staging = self.d.data_dir / "bundles" / f"fetch-{uuid.uuid4().hex}"
        try:
            await self._free_of_recordings()
            tg, own, me, key = await self.r.connect()
            known = self.r.known(key)
            where = await self._locate(own, rec)
            if where is None:
                raise TargetError("not_found", f"Its bundle isn't on the share (archive/{sid}).")
            base = f"{where}/{sid}"
            m = await self._manifest(own, base)
            files = {f["path"]: f for f in m["files"]}
            raw = [f for f in m["files"] if f["path"].startswith("raw/")]
            need = sum(f["bytes"] for f in raw)
            self.current["total"] = need
            free, keep = self.disk_free(), await self.d.min_free()
            if free - need < keep:
                raise TargetError("full", f"Not enough room here: it needs {need / 1e9:.1f} GB, and only "
                                          f"{max(0, free - keep) / 1e9:.1f} GB is free above the space to keep.")
            self.current["step"] = "copying"
            tables = ["raw_segments"] + (["rollup_10ms"] if rec.archived.get("only_1s") else [])
            for t in tables:
                p = m["tables"][t]["path"]
                await self.io(download, own, f"{base}/{p}", staging / p, files.get(p), None, {})
            moved: dict[str, str] = {}
            for f in raw:
                _, kind, name = f["path"].split("/")
                rel = f"sessions/{sid}/{kind}/{name}"
                while True:
                    await self._free_of_recordings()
                    try:
                        await self.io(download, own, f"{base}/{f['path']}", self.d.data_dir / rel, f, self.gate, self.current)
                        break
                    except Paused:
                        continue
                moved[f["path"]] = rel
            self.current["step"] = "rows"
            async with self.d.pool().connection() as conn, conn.transaction():
                await conn.execute("DELETE FROM raw_segments WHERE session_id = %s", (sid,))
                await bundle._load_table(conn, sid, staging / m["tables"]["raw_segments"]["path"], "raw_segments", moved)
            if "rollup_10ms" in tables:
                await restore_10ms(self.d.pool(), sid, rec, staging / m["tables"]["rollup_10ms"]["path"])
            async with self.d.pool().connection() as conn:
                await conn.execute("UPDATE sessions SET config = config - 'archived' WHERE id = %s", (sid,))
            if where == "archive" and (await self.r.settings())["enabled"]:
                await self.io(own.makedirs, "recordings")
                await self.io(own.rename, f"archive/{sid}", f"recordings/{sid}")
                where = "recordings"
            known[str(sid)] = {**(known.get(str(sid)) or {}), "started": rec.started_at.isoformat(), "where": where}
            self.r.state.save()
            log.info("archive: recording %d fetched back (%.1f MB); its bundle is in %s/", sid, need / 1e6, where)
            self.note("fetch", rec, "ok", "", "manual", need)
            return True
        except TargetError as e:
            self.note("fetch", rec, "failed", e.message)
            return False
        except Exception as e:  # noqa: BLE001
            log.exception("fetch back: recording %d", sid)
            self.note("fetch", rec, "failed", f"{type(e).__name__}: {e}"[:300])
            return False
        finally:
            self.current = None
            await asyncio.to_thread(shutil.rmtree, staging, True)
            if tg is not None:
                with contextlib.suppress(Exception):
                    await self.io(tg.close)

    # zooming in on an archived recording -------------------------------------------------------------------------
    def _close_reader(self, idle_only: bool = False) -> None:
        if self._reader is not None and (not idle_only or self.d.clock() - self._reader[2] > READ_KEEP_S):
            tg = self._reader[0]
            self._reader = None

            def close():
                with contextlib.suppress(Exception):
                    tg.close()
            self.read_pool.submit(close)

    def _reader_for(self, t: dict, me: dict) -> OwnFolder:
        """This install's folder on the share, only read (runs in read_pool). Kept open a minute for the next view."""
        if self._reader is not None:
            tg, own, _ = self._reader
            self._reader = (tg, own, self.d.clock())
            return own
        tg = self.r.d.share.make(t)
        tg.connect()
        own = OwnFolder(tg, me)
        self._reader = (tg, own, self.d.clock())
        return own

    async def read_raw(self, s: dict, i0: int, i1: int) -> tuple[np.ndarray, float]:
        """Samples [i0, i1) of an archived recording, from its bundle on the share (nothing is stored here). Raises
        ShareAway when the share can't be read now."""
        t, me = await self.r.d.share.saved_target(), await self.r.d.share.install()
        if t["kind"] == "none":
            raise ShareAway("No share is set up any more (Settings → Backups).")
        key = (s["id"], s["started_at"].isoformat())
        base = f"archive/{s['id']}"
        loop = asyncio.get_running_loop()

        def go():
            own = self._reader_for(t, me)
            idx = self._indexes.get(key)
            if idx is None:
                with own.open_read(f"{base}/rows/raw_segments.parquet") as f:
                    idx = raw_index(pq.read_table(f, columns=["path", "start_idx", "n_samples"]))
                if len(self._indexes) > 64:
                    self._indexes.clear()
                self._indexes[key] = idx
            return read_bundle_raw(own, base, idx, i0, i1)
        try:
            return await asyncio.wait_for(loop.run_in_executor(self.read_pool, go), SHARE_TIMEOUT_S)
        except TargetError as e:
            self._close_reader()
            raise ShareAway(e.message) from None
        except (asyncio.TimeoutError, TimeoutError):
            self._close_reader()
            raise ShareAway(f"The share didn't answer within {int(SHARE_TIMEOUT_S)} s.") from None
        except OSError as e:
            self._close_reader()
            raise ShareAway(f"The share can't be read: {e}") from None

    # what pages show -----------------------------------------------------------------------------------------------
    async def archivable(self) -> tuple[int, int]:
        """(recordings, bytes) that could still be archived."""
        can = oldest(await self.recs())
        return len(can), sum(r.raw_bytes for r in can)

    async def report(self) -> dict:
        cfg = await self.settings()
        min_free = await self.d.min_free()
        recs = await self.recs()
        arch = [r for r in recs if r.archived is not None]
        can = oldest(recs)
        return {
            "settings": cfg,
            "below": threshold(cfg, min_free), "default_below": threshold({**cfg, "below_gb": None}, min_free),
            "min_free": min_free, "free": self.disk_free(),
            "busy": self.current, "queue": [{"op": op, "id": sid} for op, sid in self.queue],
            "archived": {"recordings": len(arch), "bytes": sum(int(r.archived.get("bytes") or r.raw_bytes) for r in arch),
                         "only_1s": sum(1 for r in arch if r.archived.get("only_1s") is True)},
            "archivable": {"recordings": len(can), "bytes": sum(r.raw_bytes for r in can)},
            "backup": (await self.r.settings())["enabled"],
            "log": self.state["log"],
        }


async def step_down_hour(pool, sid: int, a: datetime, b: datetime) -> None:
    """[a, b) of a recording's 10 ms rows -> one row a second, with the same min, max, sum, count and logic: what the 1 s
    summary is made of, so refreshing it changes nothing."""
    async with pool.connection() as conn, conn.transaction():
        await conn.execute("SET LOCAL timescaledb.max_tuples_decompressed_per_dml_transaction = 0")
        await conn.execute(
            "CREATE TEMP TABLE coarse ON COMMIT DROP AS SELECT time_bucket(INTERVAL '1 second', ts) AS ts, "
            "min(i_min) AS i_min, max(i_max) AS i_max, sum(i_sum) AS i_sum, sum(n)::integer AS n, "
            "bit_or(logic)::smallint AS logic FROM rollup_10ms WHERE session_id = %s AND ts >= %s AND ts < %s GROUP BY 1",
            (sid, a, b))
        await conn.execute("DELETE FROM rollup_10ms WHERE session_id = %s AND ts >= %s AND ts < %s", (sid, a, b))
        await conn.execute("INSERT INTO rollup_10ms (session_id, ts, i_min, i_max, i_sum, n, logic) "
                           "SELECT %s, ts, i_min, i_max, i_sum, n, logic FROM coarse", (sid,))


async def restore_10ms(pool, sid: int, rec: Rec, path: Path) -> None:
    """A fetched-back recording that kept only its 1 s summary gets its 10 ms rows back from the bundle."""
    a, b = rec.started_at - bundle.MARGIN, rec.ended + bundle.MARGIN
    async with pool.connection() as conn, conn.transaction():
        await conn.execute("SET LOCAL timescaledb.max_tuples_decompressed_per_dml_transaction = 0")
        await conn.execute("DELETE FROM rollup_10ms WHERE session_id = %s AND ts >= %s AND ts < %s", (sid, a, b))
        await bundle._load_table(conn, sid, path, "rollup_10ms", {})


def _started(own: OwnFolder, base: str):
    from .backuprun import started_on_share  # noqa: PLC0415
    return started_on_share(own, base)


# -- the api -------------------------------------------------------------------------------------------------------
class ArchiveIn(BaseModel):
    enabled: bool
    below_gb: float | None = Field(None, ge=1, le=100000)
    step_down: bool = True


class IdsIn(BaseModel):
    ids: list[int] = Field(..., min_length=1, max_length=10000)


class OldestIn(BaseModel):
    n: int = Field(..., ge=1, le=10000)


class KeepIn(BaseModel):
    keep: bool


def _people_only(request: Request) -> None:
    if request.headers.get("x-pst-client") == "mcp":
        raise HTTPException(403, "agents don't archive or fetch back recordings")


def setup(app: FastAPI, deps: Deps) -> Archiver:
    a = Archiver(deps)

    async def need_on() -> None:
        if not await a.enabled():
            raise HTTPException(409, OFF_MESSAGE)

    @app.get("/api/archive")
    async def archive_state():
        """The archive: {settings, below (bytes of free disk it starts at), default_below, min_free, free, busy {op, id,
        step, done, total}, queue, archived {recordings, bytes, only_1s}, archivable {recordings, bytes}, backup (is
        backup on), log [newest first]}."""
        return await a.report()

    @app.put("/api/archive/settings")
    async def archive_save(body: ArchiveIn, request: Request):
        """The archive switch, where it starts (below_gb; None: the free space to keep plus 2 GB) and the step-down tick.
        Switching it on needs a share."""
        _people_only(request)
        old = await a.settings()
        if body.enabled and (await deps.runner.d.share.saved_target())["kind"] == "none":
            raise HTTPException(409, "Pick a network share or a folder on this computer first, and Save it.")
        v = body.model_dump()
        v["enabled_at"] = (old.get("enabled_at") if old["enabled"] else deps.clock()) if v["enabled"] else None
        await deps.save_setting(SETTINGS_KEY, v)
        a.kick()
        return await a.report()

    @app.post("/api/archive/sessions")
    async def archive_these(body: IdsIn, request: Request):
        """Archive these recordings (in the background, oldest first). {queued, refused [{id, why}], bytes}."""
        _people_only(request)
        await need_on()
        recs = {r.id: r for r in await a.recs(body.ids)}
        refused = [{"id": i, "why": "No such recording."} for i in body.ids if i not in recs]
        ok = []
        for r in sorted(recs.values(), key=lambda r: (r.started_at, r.id)):
            why = r.why_not()
            (refused.append({"id": r.id, "why": why}) if why else ok.append(r))
        a.request("archive", [r.id for r in ok])
        return {"queued": [r.id for r in ok], "refused": refused, "bytes": sum(r.raw_bytes for r in ok)}

    @app.post("/api/archive/oldest")
    async def archive_oldest(body: OldestIn, request: Request):
        """Archive the oldest N recordings that can be (next to the disk warning)."""
        _people_only(request)
        await need_on()
        ok = oldest(await a.recs(), n=body.n)
        a.request("archive", [r.id for r in ok])
        return {"queued": [r.id for r in ok], "refused": [], "bytes": sum(r.raw_bytes for r in ok)}

    @app.post("/api/sessions/{sid}/fetch-back")
    async def fetch_back(sid: int, request: Request):
        """Fetch back all: the recording's full-rate files (and 10 ms summary) come back from the share. Also with the
        archive switch off; waits while a recording runs."""
        _people_only(request)
        r = await a.rec(sid)
        if r.archived is None:
            raise HTTPException(409, "It isn't archived.")
        if (await deps.runner.d.share.saved_target())["kind"] == "none":
            raise HTTPException(409, "No share is set up: pick it again in Settings → Backups.")
        a.request("fetch", [sid])
        return {"queued": [sid]}

    @app.put("/api/sessions/{sid}/keep")
    async def keep(sid: int, body: KeepIn, request: Request):
        """Keep on this computer: never archived, by hand or when the disk is low."""
        _people_only(request)
        r = await a.rec(sid)
        async with deps.pool().connection() as conn:
            if body.keep:
                await conn.execute("UPDATE sessions SET config = config || '{\"keep\": true}' WHERE id = %s", (sid,))
            else:
                await conn.execute("UPDATE sessions SET config = config - 'keep' WHERE id = %s", (sid,))
        a.queue = [q for q in a.queue if not (body.keep and q == ("archive", sid))]
        return {"id": r.id, "keep": body.keep}

    return a
