"""api service: history queries over TimescaleDB + Parquet, and a pass-through to the capture service."""

from __future__ import annotations

import asyncio
import contextlib
import bisect
import logging
import math
import re
import os
import secrets
import shutil
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import psycopg
import numpy as np
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field

from . import bundle
from . import chips as chip_library
from . import controllers as controller_library
from . import days
from . import findings as finding
from .busnames import fold_repeats, name_session_bus
from .clocktimes import wall_of
from .migrate import migrate, pending as pending_migrations
from .removal import Removal
from .resources import Resources
from .computer import DISK_WARN_H, Computer, Marker
from . import ota
from . import pins as pin_map
from . import projects
from . import resets as reset_finder
from . import streams as stream_uses
from .agents import AgentAccess, Deletions
from .phases import (SWITCHED, compile_wake, cycle_json, find_cycles, log_coverage, mark_switched, match_counts, mix_current, mix_parts,
                     phase_rows, phase_stats, sleep_rule, snap_time, type_instances, type_kind, type_summary, type_views)
from .signals import CURRENT as CURRENT_SIGNAL, has_current, words
from .trace import MAX_RAW_SAMPLES, SAMPLE_PERIOD_S, TIERS, bin_samples, db_trace, finest_tier, pick_tier, raw_from_files

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://postgres:postgres@db/tracker")
CAPTURE_URL = os.environ.get("CAPTURE_URL", "http://capture:8100")
DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
MCP_URL = os.environ.get("MCP_URL", "http://mcp:8300")
OTA_PORT = int(os.environ.get("OTA_PORT", str(ota.OTA_PORT)))  # Arduino OTA endpoint (UDP); 0 = off
OTA_PUBLIC_PORT = int(os.environ.get("OTA_PUBLIC_PORT", str(OTA_PORT)))  # where compose publishes it (shown in Settings)

log = logging.getLogger("api")
pool = AsyncConnectionPool(DATABASE_URL, open=False, min_size=1, max_size=8,
                           check=AsyncConnectionPool.check_connection,  # survive database restarts
                           kwargs={"row_factory": dict_row, "autocommit": True})
capture = httpx.AsyncClient(base_url=CAPTURE_URL, timeout=10)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await pool.open(wait=True, timeout=60)
    shutil.rmtree(DATA_DIR / "bundles", ignore_errors=True)  # an export, import or backup a restart cut off
    if (todo := await pending_migrations(pool)):  # before an update: the settings to the share first (when ticked)
        log.info("%d migration(s) to run: %s", len(todo), ", ".join(todo))
        await backup_runner.before("before_update")
    await migrate(pool)
    await seed_mcp()
    await setup_api.load()
    if (n := await chip_library.seed(q_one, Jsonb)):
        log.info("sensor library: %d built-in chips added", n)
    if (n := await controller_library.seed(q_one, Jsonb)):
        log.info("controller library: %d built-in entries added or updated", n)
    ota_transport = None
    if OTA_PORT:
        try:
            ota_transport, _ = await ota.start(board_tokens, ota_submit, ota_result, port=OTA_PORT)
            log.info("Arduino OTA endpoint on UDP %d", OTA_PORT)
        except OSError as e:
            log.warning("no Arduino OTA endpoint: UDP %d: %s", OTA_PORT, e)
    sampler = asyncio.create_task(resources.run())
    watcher = asyncio.create_task(watch_computer())
    streams_push = asyncio.create_task(push_streams_when_up())
    remover = asyncio.create_task(removal.run())
    backing_up = asyncio.create_task(backup_runner.run())
    archiving = asyncio.create_task(archiver.run())
    await restorer.resume()
    yield
    if _filling is not None:
        _filling.cancel()
    if restorer.task is not None:
        restorer.task.cancel()
    archiving.cancel()
    backing_up.cancel()
    sampler.cancel()
    watcher.cancel()
    remover.cancel()
    streams_push.cancel()
    if ota_transport:
        ota_transport.close()
    await pool.close()
    await capture.aclose()


app = FastAPI(title="inspector-watt api", lifespan=lifespan)


async def q_all(sql: str, params=None) -> list[dict]:
    async with pool.connection() as conn:
        return await (await conn.execute(sql, params)).fetchall()


async def q_one(sql: str, params=None) -> dict | None:
    rows = await q_all(sql, params)
    return rows[0] if rows else None


# a session's project, revision and controller, by name (they may be gone: the session stays)
# and the phase rules it's read with: its revision's own, else its project's
SESSION_NAMES = ("pj.name AS project_name, rv.name AS revision_name, ct.name AS controller_name, "
                 "(SELECT f.id FROM profiles f WHERE f.project_id = s.project_id AND "
                 "(f.revision_id = s.revision_id OR f.revision_id IS NULL) ORDER BY f.revision_id NULLS LAST LIMIT 1) AS profile_id")
SESSION_JOINS = ("LEFT JOIN projects pj ON pj.id = s.project_id LEFT JOIN revisions rv ON rv.id = s.revision_id "
                 "LEFT JOIN controllers ct ON ct.id = s.controller_id")


def summarize(s: dict) -> dict:
    dur = s["n_samples"] * s["sample_period_s"]
    measured = s["measured_s"]  # not the duration: that counts the gaps too
    return {**s, "duration_s": dur, "recorded": words(s.get("signals")),
            "avg_current_a": s["charge_c"] / measured if measured > 0 and s["charge_c"] is not None else None}


async def get_session(sid: int) -> dict:
    s = await q_one(f"SELECT s.*, {SESSION_NAMES} FROM sessions s {SESSION_JOINS} WHERE s.id = %s", (sid,))
    if s is None:
        raise HTTPException(404, "session not found")
    return summarize(s)


def time_range(s: dict, start_s: float | None, end_s: float | None) -> tuple[float, float]:
    a = max(0.0, start_s or 0.0)
    b = s["duration_s"] if end_s is None else min(end_s, s["duration_s"])
    if b <= a:
        raise HTTPException(400, "empty time range")
    return a, b


async def capture_get(path: str, **params) -> dict | None:
    try:
        r = await capture.get(path, params=params)
        return r.json() if r.status_code == 200 else None
    except httpx.HTTPError:
        return None


@app.get("/api/ready")
async def ready():
    """Answers once the api is up, i.e. after the migrations ran (compose's healthcheck: capture waits for it)."""
    return {"ok": True}


# sessions -------------------------------------------------------------------------------------------------
resources = Resources(prefix=os.environ.get("CGROUP_PREFIX", "pst"))
removal = Removal(lambda: pool, DATA_DIR)


@app.get("/api/health/resources")
async def health_resources(period: int = Query(3600, ge=60, le=86400)):
    """CPU and memory of each service and of the machine: now, and min / avg / max over the period (seconds)."""
    return resources.report(period)


computer = Computer(data_dir=str(DATA_DIR))
computer_marks = Marker(lambda sql, params=None: q_one(sql, params), Jsonb)


async def min_free_bytes() -> int:
    """Capture's disk margin: the free space it keeps (Settings → Storage), in bytes."""
    cap = await capture_get("/settings")
    gb = (cap or {}).get("min_free_gb")
    if gb is None:
        gb = (await get_setting_value("capture") or {}).get("min_free_gb", 10.0)
    return int(float(gb) * 2**30)


async def computer_disk_inputs() -> None:
    """Capture's disk margin, how fast recent recordings wrote detail data (bytes per hour of recording), and with the
    archive on, how much could still be archived (it counts in the hours left)."""
    computer.min_free_bytes = await min_free_bytes()
    computer.archivable_bytes = (await archiver.archivable())[1] if await archiver.enabled() else None
    r = await q_one("""SELECT sum(bytes)::float8 AS b, sum(n_samples)::float8 AS n FROM (
                         SELECT bytes, n_samples FROM raw_segments WHERE kind = 'detail' ORDER BY id DESC LIMIT 500) r""")
    if r and r["n"] and r["n"] * SAMPLE_PERIOD_S >= 300:
        computer.rate_bph = r["b"] / (r["n"] * SAMPLE_PERIOD_S / 3600)


async def watch_computer() -> None:
    """Every second: the computer's readings, and a mark on the running recording while a problem lasts. Every minute:
    the disk margin and rate."""
    try:
        await computer_marks.close_left_open()
    except Exception:  # noqa: BLE001
        log.exception("computer marks: closing the ones left open failed")
    n = 0
    while True:
        try:
            await asyncio.to_thread(computer.tick)
            if n % 60 == 0:
                await computer_disk_inputs()
            await computer_marks.step(computer.marks(), time.time())
        except Exception:  # noqa: BLE001 - a bad read must not stop the watching
            if n % 60 == 0:
                log.exception("computer reading failed")
        n += 1
        await asyncio.sleep(1)


@app.get("/api/health/computer")
async def health_computer():
    """The computer the tracker runs on: power (a Pi), CPU clock and heat throttling, temperature, memory, disk, and
    the warnings that need a person (a better supply, air, disk space), each with what to do."""
    rep = computer.report()
    b = await backup_runner.health()  # the backup warnings ride along: the top bar shows them all as chips
    warnings = rep["warnings"]
    if any(w["id"] in ("disk_low", "disk_full") for w in warnings):
        act = await disk_action(rep["disk"])
        warnings = [{**w, "archive": act} if w["id"] in ("disk_low", "disk_full") else w for w in warnings]
    on = await archiver.enabled()
    return {**rep, "warnings": warnings + b["warnings"], "backup": {**b, "archive": on}}


async def disk_action(disk: dict | None) -> dict | None:
    """Next to the disk warning: "Archive the oldest N recordings (frees about X GB)", N enough to clear it (or all
    that can go). With the archive off it says so (the page links to Settings → Backups)."""
    if not disk:
        return None
    can = archive.oldest(await archiver.recs())
    if not can:
        return None
    need = disk["min_free"] + DISK_WARN_H * disk["rate_bph"] - disk["free"] if disk.get("min_free") is not None else 0
    pick = archive.oldest(can, need=max(1, int(need)))
    return {"on": await archiver.enabled(), "n": len(pick), "bytes": sum(r.raw_bytes for r in pick)}


@app.get("/api/health")
async def health():
    db = await q_one("SELECT 1 AS ok")
    cap = await capture_get("/status")
    return {"db": bool(db), "capture": cap is not None, "mcp": (await mcp_health())["up"]}


# Which modules a session used (modules/<name>/: the logic analyzer decoded its bus): per module, how many of its
# events are bus messages (the bus kinds the modules provide: %(bus_kinds)s), and the stretches it decoded or missed. From
# event_counts, which capture keeps: counting the messages themselves takes seconds when there are millions.
MODULES_USED = """(SELECT jsonb_object_agg(m, jsonb_build_object('messages', n, 'windows', w, 'missed', x)) FROM (
                     SELECT c.module AS m, coalesce(sum(c.n) FILTER (WHERE c.kind = ANY(%(bus_kinds)s)), 0)::bigint AS n,
                            coalesce(sum(c.n - c.missed) FILTER (WHERE c.kind = 'bus_window'), 0)::bigint AS w,
                            coalesce(sum(c.missed) FILTER (WHERE c.kind = 'bus_window'), 0)::bigint AS x
                     FROM event_counts c WHERE c.session_id = s.id AND c.module <> '' GROUP BY 1) u) AS modules"""


@app.get("/api/sessions")
async def list_sessions():
    rows = await q_all(f"""
        SELECT s.*, {SESSION_NAMES}, {MODULES_USED},
               (SELECT coalesce(sum(c.n), 0)::bigint FROM event_counts c WHERE c.session_id = s.id AND c.kind = 'wake') AS wakes,
               (SELECT coalesce(sum(bytes), 0)::bigint FROM raw_segments r WHERE r.session_id = s.id) AS raw_bytes
        FROM sessions s {SESSION_JOINS} ORDER BY s.id DESC""",
        {"bus_kinds": (await bus_sources())[1]})
    out: list[dict] = []
    profiles: dict = {}  # read once for this answer
    for r in rows:
        s = summarize({k: v for k, v in r.items() if k != "clock_points"})
        if not has_current(s):  # no current, so no wakes in it: its cycles count
            s.update(wakes=None, cycles=await count_cycles(s, profiles))
        out.append(s)
    await first_findings(out, profiles)
    return out


# session id -> (what it was counted on, when, the count)
_cycle_counts: dict[int, tuple[tuple, float, int]] = {}
COUNT_AGAIN_S = 30.0  # a running session with a regex rule: its whole log is read again this often


async def count_cycles(s: dict, profiles: dict) -> int:
    """How many cycles the session's log has: the lines its first phase rule finds. profiles: those read so far."""
    pid = s.get("profile_id")
    if pid not in profiles:
        profiles[pid] = await session_profile(s, None)
    prof = profiles[pid]
    if prof is None or not prof["rules"] or main_log(s) is None:
        return 0
    rule = prof["rules"][0]
    key = (prof["id"], prof["updated_at"], s["n_samples"])
    was = _cycle_counts.get(s["id"])
    if was and (was[0] == key or (was[0][:2] == key[:2] and rule["match"] == "regex"
                                  and s["status"] == "running" and time.monotonic() - was[1] < COUNT_AGAIN_S)):
        return was[2]
    if rule["match"] == "regex":  # Python's regexes, not the database's
        rx = re.compile(rule["pattern"])
        n = sum(1 for r in await session_lines(s) if rx.search(r["text"]))
    else:
        n = (await q_one("SELECT count(*) AS n FROM log_lines WHERE session_id = %s AND source = %s AND strpos(text, %s) > 0",
                         (s["id"], main_log(s), rule["pattern"])))["n"]
    _cycle_counts[s["id"]] = (key, time.monotonic(), n)
    return n


@app.get("/api/sessions/{sid}")
async def session_detail(sid: int):
    s = await get_session(sid)
    s["modules"] = (await q_one(f"SELECT {MODULES_USED} FROM sessions s WHERE s.id = %(sid)s",
                                {"sid": sid, "bus_kinds": (await bus_sources())[1]}))["modules"]
    s["events"] = {r["kind"]: r["n"] for r in await q_all(
        "SELECT kind, sum(n)::bigint AS n FROM event_counts WHERE session_id = %s GROUP BY kind", (sid,))}
    s["raw"] = {r["kind"]: {"files": r["files"], "bytes": r["bytes"], "seconds": r["samples"] * SAMPLE_PERIOD_S}
                for r in await q_all(
        "SELECT kind, count(*) AS files, sum(bytes)::bigint AS bytes, sum(n_samples)::bigint AS samples FROM raw_segments "
        "WHERE session_id = %s GROUP BY kind", (sid,))}
    s["battery"] = await session_battery_set(s)
    s["log_sources"] = await log_sources(s)
    main = next((x for x in s["log_sources"] if x["main"]), None)
    s["resets"] = reset_finder.summary(await session_resets(s, main["lines"] if main else 0))
    return s


async def session_battery_set(s: dict) -> dict | None:
    """The battery its estimates use: its revision's now (projects.battery_of), the project's default without one."""
    if s.get("project_id") is None:
        return None
    p = await q_one("SELECT batteries FROM projects WHERE id = %s", (s["project_id"],))
    r = await q_one("SELECT overrides FROM revisions WHERE id = %s AND project_id = %s", (s["revision_id"], s["project_id"]))
    return projects.battery_of(p, r) if p else None


# serial logs (any source: the UART adapter, the board's USB, a module's; see streams.py) ------------------------
SOURCE_LABELS = {"uart": "UART", "usb": "USB"}  # ours; a module's come from its provides


def main_log(s: dict) -> str | None:
    """The session's main log (phases, resets, wake reasons): the source that was main when it started."""
    return (s.get("config") or {}).get("main_log")


async def log_sources(s: dict) -> list[dict]:
    """The serial logs stored with a session: [{id, label, lines, main}], the main log first."""
    counts = await q_all("SELECT source, count(*) AS n FROM log_lines WHERE session_id = %s GROUP BY source", (s["id"],))
    main = main_log(s)
    labels = {f"{p['module']}:{p['id']}": p["label"] for p in await module_api.provides("serial")} if any(
        ":" in r["source"] for r in counts) else {}
    out = [{"id": r["source"], "label": SOURCE_LABELS.get(r["source"]) or labels.get(r["source"]) or r["source"],
            "lines": r["n"], "main": r["source"] == main} for r in counts]
    if main and not any(x["main"] for x in out):
        out.append({"id": main, "label": SOURCE_LABELS.get(main) or labels.get(main) or main, "lines": 0, "main": True})
    return sorted(out, key=lambda x: (not x["main"], x["id"]))


async def session_lines(s: dict, source: str | None = None, *, start_s: float | None = None,
                        end_s: float | None = None, through_s: float | None = None, q: str | None = None,
                        limit: int | None = None) -> list[dict]:
    """One serial log of a session (default: its main log), in order: [{t, sample_idx, wall, text, source}], t in
    session seconds. start_s <= t < end_s (or <= through_s); q: lines containing it (any case)."""
    src = source or main_log(s)
    if src is None:
        return []
    t0 = s["started_at"]
    b = end_s if end_s is not None else through_s
    return await q_all(f"""SELECT extract(epoch FROM ts - %(t0)s)::float8 AS t, sample_idx, wall, text, source FROM log_lines
                           WHERE session_id = %(sid)s AND source = %(src)s
                             AND (%(a)s::timestamptz IS NULL OR ts >= %(a)s)
                             AND (%(b)s::timestamptz IS NULL OR ts {'<' if end_s is not None else '<='} %(b)s)
                             AND (%(q)s::text IS NULL OR text ILIKE '%%' || %(q)s || '%%')
                           ORDER BY ts LIMIT %(limit)s""",
                       {"t0": t0, "sid": s["id"], "src": src, "q": q, "limit": limit,
                        "a": None if start_s is None else t0 + timedelta(seconds=start_s),
                        "b": None if b is None else t0 + timedelta(seconds=b)})


_reset_cache: dict[tuple[int, int], list[dict]] = {}


async def session_resets(s: dict, n_lines: int | None = None) -> list[dict]:
    """Unexpected board resets in a session (see resets.py), from its main log. Cached until it has more lines."""
    if n_lines is None:
        n_lines = (await q_one("SELECT count(*) AS n FROM log_lines WHERE session_id = %s AND source = %s",
                               (s["id"], main_log(s))))["n"]
    key = (s["id"], n_lines)
    if key in _reset_cache:
        return _reset_cache[key]
    # Only the resets that aren't deep-sleep wakes, with the 10 s before each, not the whole log.
    rst = [r for r in await session_lines(s, q="rst:0x") if "rst:0x" in r["text"] and "sleep" not in r["text"].lower()]
    lines: list[tuple[float, str]] = []
    seen: set[float] = set()
    for r in rst:
        for x in await session_lines(s, start_s=r["t"] - reset_finder.LOOK_BACK_S, through_s=r["t"]):
            if x["t"] not in seen:
                seen.add(x["t"])
                lines.append((x["t"], x["text"]))
    lines.sort()
    on = [r["t"] for r in await q_all("SELECT start_idx * %s AS t FROM events WHERE session_id = %s "
                                       "AND kind IN ('power_on', 'dut_restore')", (SAMPLE_PERIOD_S, s["id"]))]
    flashes = [(r["t"], r["end_t"]) for r in await q_all(
        "SELECT start_idx * %(p)s AS t, coalesce(end_idx, start_idx) * %(p)s AS end_t FROM events "
        "WHERE session_id = %(sid)s AND kind = 'flash'", {"p": SAMPLE_PERIOD_S, "sid": s["id"]})]
    out = reset_finder.find_resets(lines, on, flashes)
    if len(_reset_cache) > 64:
        _reset_cache.clear()
    _reset_cache[key] = out
    return out


class SessionPatch(BaseModel):
    name: str | None = None
    notes: str | None = None


@app.patch("/api/sessions/{sid}")
async def update_session(sid: int, body: SessionPatch):
    await get_session(sid)
    await q_all("UPDATE sessions SET name = coalesce(%s, name), notes = coalesce(%s, notes) WHERE id = %s RETURNING id",
                (body.name, body.notes, sid))
    return await get_session(sid)


class SessionMove(BaseModel):
    project_id: int
    revision_id: int | None = None  # default: the project's current revision (else its newest)
    controller_id: int | None = None  # one of that revision's; None: not known


@app.post("/api/sessions/{sid}/move")
async def move_session(sid: int, body: SessionMove, request: Request):
    """Move a session to another project, revision and controller (e.g. a Scratch session into the project it turned
    out to be for). Its config keeps what applied when it was recorded. Not a running one; not for agents."""
    if request.headers.get("x-pst-client") == "mcp":
        raise HTTPException(403, "agents can't move sessions between projects")
    s = await get_session(sid)
    if s["status"] == "running":
        raise HTTPException(409, "the session is recording: stop it before moving it")
    if not await q_one("SELECT id FROM projects WHERE id = %s", (body.project_id,)):
        raise HTTPException(404, "no such project")
    revs = await q_all("SELECT id, name, status FROM revisions WHERE project_id = %s", (body.project_id,))
    if body.revision_id is None:
        revs.sort(key=lambda r: (projects.STATUS_ORDER[r["status"]], -r["id"]))
        rev = revs[0] if revs else None
    else:
        rev = next((r for r in revs if r["id"] == body.revision_id), None)
        if rev is None:
            raise HTTPException(404, "no such revision in that project")
    if body.controller_id is not None and (rev is None or not await q_one(
            "SELECT id FROM controllers WHERE id = %s AND revision_id = %s", (body.controller_id, rev["id"]))):
        raise HTTPException(404, f"no such controller in {rev['name'] if rev else 'that project'}")
    await q_all("UPDATE sessions SET project_id = %s, revision_id = %s, controller_id = %s WHERE id = %s RETURNING id",
                (body.project_id, rev["id"] if rev else None, body.controller_id, sid))
    return await get_session(sid)


@app.delete("/api/sessions/{sid}")
async def delete_session(sid: int, request: Request):
    people_only(request, "agents only ask to delete sessions (POST /api/agents/deletions); a person says yes in the web UI")
    s = await get_session(sid)
    if s["status"] == "running":
        raise HTTPException(409, "stop the session first")
    await remove_session(sid)
    return {"deleted": sid}


def people_only(request: Request, why: str) -> None:
    if request.headers.get("x-pst-client") == "mcp":
        raise HTTPException(403, why)


async def remove_session(sid: int) -> None:
    """A session for good: no list shows it from here on; its rows (summaries, logs, events, bus messages) and its files
    are removed in the background (removal.py). Its bundle on the backup share moves to the bin."""
    await removal.remove(sid)
    backup_runner.deleted(sid)


# export and import of one recording as a bundle (bundle.py, docs/bundle.md) ---------------------------------
RECORDING_RUNS = "a recording is running: export and import wait until it has stopped"
import_lock = asyncio.Lock()  # exports and imports on their way are in DATA_DIR/bundles


@app.get("/api/sessions/{sid}/export")
async def export_session(sid: int):
    """The recording as one zip file, streamed: its full-rate files straight from disk, then its rows."""
    s = await get_session(sid)
    if s["status"] == "running" or await recording():
        raise HTTPException(409, RECORDING_RUNS)
    if (s.get("config") or {}).get("archived"):
        raise HTTPException(409, "Its full-rate files are on the share: Fetch back all first.")
    ex = await bundle.prepare(pool, DATA_DIR, sid, DATA_DIR / "bundles" / f"export-{uuid.uuid4().hex}")
    return StreamingResponse(bundle.zip_stream(pool, DATA_DIR, ex), media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="{bundle.file_name(s)}"'})


@app.post("/api/sessions/import")
async def import_session(request: Request):
    """A recording exported from this or another install (the zip as the request body). It gets a new session id; its
    project, revision and board are matched by name, else it goes under Scratch."""
    if await recording():
        raise HTTPException(409, RECORDING_RUNS)
    if restorer.busy():
        raise HTTPException(409, "a restore or import from the share is running: try again when it's done")
    if import_lock.locked():
        raise HTTPException(409, "another import is running: try again when it's done")
    size = int(request.headers.get("content-length") or 0)
    cap = await capture_get("/settings")
    keep_gb = (cap if isinstance(cap, dict) else {}).get("min_free_gb")
    keep = int((10 if keep_gb is None else float(keep_gb)) * 2**30)
    free = shutil.disk_usage(DATA_DIR).free
    if free - size * 3 // 2 < keep:  # the upload, and the database rows it becomes
        raise HTTPException(507, f"not enough free disk: {size / 2**30:.1f} GB to import, {max(0, free - keep) / 2**30:.1f} GB "
                                 "free above what the app keeps free (Settings → Storage)")
    async with import_lock:
        work = DATA_DIR / "bundles" / f"import-{uuid.uuid4().hex}"
        work.mkdir(parents=True)
        try:
            with open(work / "upload.zip", "wb") as f:
                async for chunk in request.stream():
                    await asyncio.to_thread(f.write, chunk)
            try:
                out = await bundle.import_zip(pool, DATA_DIR, work / "upload.zip", work)
            except bundle.BundleError as e:
                raise HTTPException(422, str(e))
        finally:
            await asyncio.to_thread(shutil.rmtree, work, True)
    s = await get_session(out["id"])
    log.info("session %d imported (%s, from session %s of app %s)", out["id"], out["placed"],
             s["config"]["imported"].get("session"), (out.get("from_app") or {}).get("version"))
    return {**out, **{k: s[k] for k in ("project_id", "project_name", "revision_name", "controller_name")}}


# data -----------------------------------------------------------------------------------------------------
async def live_window(s: dict, i0: int, i1: int, points: int) -> dict | None:
    """Serve [i0, i1) from the capture RAM buffer if this is the running session and the buffer covers it."""
    live = await live_s0(s)
    if live is None:
        return None
    s0, buf = live
    if i0 + s0 < buf["start_idx"] or i1 + s0 > buf["end_idx"]:
        return None
    w = await capture_get("/buffer/window", start=i0 + s0, end=i1 + s0, points=points)
    if w is None:
        return None
    k = w["bin_samples"]
    first = w["start"] - s0
    if k == 1:
        cur = w["current"]
        cols = {"min": cur, "max": cur, "mean": cur}
    else:
        cols = {"min": w["min"], "max": w["max"], "mean": w["mean"]}
    x = ((first + np.arange(len(cols["mean"])) * k) * SAMPLE_PERIOD_S).tolist()
    return {"tier": "raw", "bucket_s": k * SAMPLE_PERIOD_S, "x": x, **cols, "source": "live"}


@app.get("/api/sessions/{sid}/trace")
async def trace(sid: int, start_s: float | None = None, end_s: float | None = None,
                points: int = Query(2000, ge=10, le=20000)):
    """About `points` buckets of min/max/mean current (A) over [start_s, end_s) seconds from session start.
    x = bucket start in seconds. Null values mark gaps. Nothing (tier and source "none") when it has no current."""
    s = await get_session(sid)
    a, b = time_range(s, start_s, end_s)
    if not has_current(s):
        return {"tier": "none", "bucket_s": (b - a) / points, "x": [], "min": [], "max": [], "mean": [], "source": "none",
                "start_s": a, "end_s": b}
    finest = finest_tier(s)
    tier = pick_tier(b - a, points, finest[1])
    archived = (s.get("config") or {}).get("archived")
    extra: dict = {"archived": True, "share": "ok"} if archived else {}
    if tier is None:  # finer than the finest summary per bucket: raw data
        i0, i1 = math.floor(a / SAMPLE_PERIOD_S), math.ceil(b / SAMPLE_PERIOD_S)
        live = await live_window(s, i0, i1, points)
        if live:
            return {**live, "start_s": a, "end_s": b}
        if i1 - i0 <= MAX_RAW_SAMPLES:
            cur, coverage, source = None, 0.0, "parquet"
            if archived:  # the minutes in view, straight from the share (archive.py): nothing is kept here
                try:
                    cur, coverage = await archiver.read_raw(s, i0, i1)
                    source = "share"
                except archive.ShareAway as e:
                    extra = {**extra, "share": "away", "share_message": e.message}
            else:
                async with pool.connection() as conn:
                    cur, coverage = await raw_from_files(conn, DATA_DIR, sid, i0, i1)
            if coverage > 0.5:
                return {**bin_samples(i0, cur, points), "source": source, "coverage": coverage,
                        "start_s": a, "end_s": b, **extra}
        tier = finest  # no raw stored here (e.g. deep sleep in a soak session): best summary we have
        async with pool.connection() as conn:
            out = await db_trace(conn, s, tier, a, b, points)
        return {**out, "source": "db", "raw_available": False, "start_s": a, "end_s": b, **extra}
    async with pool.connection() as conn:
        out = await db_trace(conn, s, tier, a, b, points)
    return {**out, "source": "db", "start_s": a, "end_s": b, **extra}


async def live_s0(s: dict) -> tuple[int, dict] | None:
    """(s0, buffer info) if `s` is the running session, so its recent data can come from the RAM buffer."""
    if s["status"] != "running":
        return None
    st = await capture_get("/status")
    sess = (st or {}).get("session") or {}
    if not sess.get("active") or sess["session"]["id"] != s["id"]:
        return None
    return sess["session"]["s0"], st["buffer"]


EXACT_MAX_SAMPLES = 6_000_000  # 60 s of raw data is read for exact statistics; longer ranges use summaries


@app.get("/api/sessions/{sid}/stats")
async def stats(sid: int, start_s: float | None = None, end_s: float | None = None):
    """Average current, charge, min/max over a range, plus wake statistics.
    Exact (from raw samples) when the range is short enough and raw data exists; otherwise from summaries."""
    s = await get_session(sid)
    a, b = time_range(s, start_s, end_s)
    if not has_current(s):  # the same fields, empty
        return {"start_s": a, "end_s": b, "duration_s": b - a, "mean_a": None, "charge_c": None, "min_a": None,
                "max_a": None, "coverage": 0.0, "exact": False,
                "wakes": dict.fromkeys(("n", "avg_duration_s", "avg_charge_c", "max_peak_a", "charge_c", "charge_share"))}
    t0 = s["started_at"]
    ta, tb = t0 + timedelta(seconds=a), t0 + timedelta(seconds=b)
    w = await q_one("""SELECT count(*) AS n, avg(end_idx - start_idx)::float8 * %s AS avg_duration_s,
                              avg(charge_c) AS avg_charge_c, max(peak_a) AS max_peak_a, sum(charge_c) AS charge_c
                       FROM events WHERE session_id = %s AND kind = 'wake' AND ts >= %s AND ts < %s""",
                    (SAMPLE_PERIOD_S, sid, ta, tb))
    i0, i1 = math.floor(a / SAMPLE_PERIOD_S), math.ceil(b / SAMPLE_PERIOD_S)
    out = None
    if i1 - i0 <= EXACT_MAX_SAMPLES:
        live = await live_s0(s)
        if live and i0 + live[0] >= live[1]["start_idx"] and i1 + live[0] <= live[1]["end_idx"]:
            r = await capture_get("/buffer/stats", start=i0 + live[0], end=i1 + live[0])
            if r and r["mean_a"] is not None:
                out = {"mean_a": r["mean_a"], "charge_c": r["charge_c"], "min_a": r["min_a"], "max_a": r["max_a"],
                       "coverage": 1 - r["lost"] / max(1, i1 - i0), "exact": True}
        if out is None:
            async with pool.connection() as conn:
                cur, coverage = await raw_from_files(conn, DATA_DIR, sid, i0, i1)
            if coverage > 0.999:
                v = cur[~np.isnan(cur)].astype(np.float64)
                if len(v):
                    out = {"mean_a": float(v.mean()), "charge_c": float(v.sum()) * SAMPLE_PERIOD_S,
                           "min_a": float(v.min()), "max_a": float(v.max()), "coverage": coverage, "exact": True}
    if out is None:
        _, _, table, tcol = pick_tier(b - a, 1000) or TIERS[0]
        r = await q_one(f"SELECT sum(i_sum) AS s, sum(n)::bigint AS n, min(i_min) AS mn, max(i_max) AS mx FROM {table} "
                        f"WHERE session_id = %s AND {tcol} >= %s AND {tcol} < %s", (sid, ta, tb))
        n = int(r["n"] or 0)
        out = {"mean_a": float(r["s"]) / n if n else None, "charge_c": float(r["s"] or 0) * SAMPLE_PERIOD_S,
               "min_a": r["mn"], "max_a": r["mx"], "coverage": n * SAMPLE_PERIOD_S / (b - a), "exact": False}
    total = out["charge_c"] or 1
    return {"start_s": a, "end_s": b, "duration_s": b - a, **out,
            "wakes": {**w, "charge_share": (w["charge_c"] or 0) / total}}


@app.get("/api/sessions/{sid}/events")
async def events(sid: int, kind: str | None = None, start_s: float | None = None, end_s: float | None = None,
                 limit: int = Query(1000, le=20000)):
    """The session's own events (wakes, gaps, flashes, log_gap: lines of a log were lost, ...): t in session seconds,
    wall the clock time. Modules' events (the stretches the analyzer decoded) are left out: /bus has them."""
    s = await get_session(sid)
    t0 = s["started_at"]
    a, b = start_s or 0.0, end_s if end_s is not None else s["duration_s"] + 1
    rows = await q_all("""SELECT id, kind, start_idx * %(p)s AS t, end_idx * %(p)s AS end_t, peak_a, mean_a,
                                 charge_c, data
                          FROM events WHERE session_id = %(sid)s AND (%(kind)s::text IS NULL OR kind = %(kind)s)
                            AND module IS NULL AND ts >= %(a)s AND ts < %(b)s ORDER BY start_idx LIMIT %(limit)s""",
                       {"p": SAMPLE_PERIOD_S, "sid": sid, "kind": kind, "limit": limit,
                        "a": t0 + timedelta(seconds=a), "b": t0 + timedelta(seconds=b)})
    if kind in (None, "reset"):
        # Unexpected resets come from the serial log, not the events table.
        rs = [{"id": f"reset-{i}", "kind": "reset", "t": r["t"], "end_t": None, "peak_a": None, "mean_a": None, "charge_c": None,
               "data": {k: r[k] for k in ("label", "chip", "code", "explanation", "panic")}}
              for i, r in enumerate(await session_resets(s)) if a <= r["t"] < b]
        rows = sorted([*rows, *rs], key=lambda e: e["t"])[:limit]
    return [{**r, "wall": wall_of(s, r["t"])} for r in rows]


async def bus_sources() -> tuple[list[str], list[str]]:
    """The modules that decode buses and the bus kinds (their events' kind: i2c, spi, uart), from the modules' provides."""
    bus = await module_api.provides("bus")
    return sorted({p["module"] for p in bus}), sorted({p["id"] for p in bus})


async def bus_rows(s: dict, a_idx: int, b_idx: int, limit: int) -> tuple[list[dict], list[dict]]:
    """A session's bus messages that start in [a_idx, b_idx) (session sample indexes, at most limit + 1) and the
    decoded windows that overlap it. Their ts follow from the indexes: they pick the chunks of the table (by the hour)."""
    sid, t0 = s["id"], s["started_at"]
    mods, kinds = await bus_sources()
    if not kinds:
        return [], []
    msgs = await q_all("""SELECT module, kind, start_idx, end_idx, data FROM bus_messages
                          WHERE session_id = %(sid)s AND split_part(module, ':', 1) = ANY(%(mods)s) AND kind = ANY(%(kinds)s)
                            AND start_idx >= %(a)s AND start_idx < %(b)s AND ts >= %(ta)s AND ts < %(tb)s
                          ORDER BY start_idx LIMIT %(n)s""",
                       {"sid": sid, "mods": mods, "kinds": kinds, "a": a_idx, "b": b_idx, "n": limit + 1,
                        "ta": t0 + timedelta(microseconds=a_idx * 10), "tb": t0 + timedelta(microseconds=b_idx * 10)})
    wins = await q_all("""SELECT start_idx, end_idx, data FROM events
                          WHERE session_id = %(sid)s AND split_part(module, ':', 1) = ANY(%(mods)s) AND kind = 'bus_window'
                            AND start_idx < %(b)s AND coalesce(end_idx, start_idx) > %(a)s ORDER BY start_idx""",
                       {"sid": sid, "mods": mods, "a": a_idx, "b": b_idx})
    return [{"seq": i, **m} for i, m in enumerate(msgs)], [
        {"start_idx": w["start_idx"], "end_idx": w["end_idx"], "messages": w["data"].get("messages", 0),
         **({"missed": w["data"]["missed"]} if w["data"].get("missed") else {}),
         **({"not_stored": True} if w["data"].get("not_stored") else {})} for w in wins]


def idx_range(s: dict, start_s: float | None, end_s: float | None) -> tuple[int, int]:
    a = max(0.0, start_s or 0.0)
    b = s["duration_s"] + 1 if end_s is None else end_s
    return int(a / SAMPLE_PERIOD_S), int(math.ceil(b / SAMPLE_PERIOD_S))


@app.get("/api/sessions/{sid}/bus")
async def session_bus(sid: int, start_s: float | None = None, end_s: float | None = None,
                      limit: int = Query(20000, ge=1, le=50000)):
    """The logic analyzer's messages stored with the session (as the Live page gets them: start_idx is the session's
    sample index) and the stretches it decoded (or missed, and why), for the session page and Compare."""
    s = await get_session(sid)
    a, b = idx_range(s, start_s, end_s)
    msgs, wins = await bus_rows(s, a, b, limit)
    return {"messages": msgs[:limit], "more": len(msgs) > limit, "windows": wins, "revision_id": s.get("revision_id")}


@app.get("/api/sessions/{sid}/bus/named")
async def session_bus_named(sid: int, start_s: float | None = None, end_s: float | None = None, chip: str | None = None,
                            fold: bool = True, limit: int = Query(500, ge=1, le=5000)):
    """For agents: the bus messages named like the Bus panel does (chip from the board's list, register or command
    and readings from the sensor library), repeats folded. chip: only messages of chips whose name, type or place
    contains this."""
    s = await get_session(sid)
    a, b = idx_range(s, start_s, end_s)
    # a little before the range too: where the I2C switch stood when it began
    ctx = int(2.0 / SAMPLE_PERIOD_S)
    raw, wins = await bus_rows(s, max(0, a - ctx), b, 20000)
    events = [{"t": r["start_idx"] * SAMPLE_PERIOD_S, "end_t": None if r["end_idx"] is None else r["end_idx"] * SAMPLE_PERIOD_S,
               "kind": r["kind"], "data": r["data"]} for r in raw[:20000]]
    rev = await q_one("SELECT sensors FROM revisions WHERE id = %s", (s["revision_id"],)) if s.get("revision_id") else None
    chips = projects.bus_chips((rev or {}).get("sensors") or [])
    library = {r["n"]: {**r["body"], "name": r["name"]} for r in await q_all("SELECT lower(name) AS n, name, body FROM chip_types")}
    out = name_session_bus(events, chips, library, fold=False)
    lo = a * SAMPLE_PERIOD_S
    msgs = [m for m in out["messages"] if m["t_s"] >= lo]
    if chip:
        q = chip.lower()
        msgs = [m for m in msgs if q in m["chip"].lower() or q in m.get("type", "").lower() or q in m["at"].lower()]
    shown = fold_repeats(msgs) if fold else msgs
    wins = [w for w in wins if w["end_idx"] is None or w["end_idx"] > a]
    return {"session": {"id": sid, "name": s["name"], "board": board_label(s)},
            "range": {"start_s": round(lo, 4), "end_s": round(min(b * SAMPLE_PERIOD_S, s["duration_s"]), 4)},
            "decoded": {"windows": len(wins), "missed": [{"start_s": round(w["start_idx"] * SAMPLE_PERIOD_S, 3),
                                                          "why": w["missed"]} for w in wins if w.get("missed")][:20]},
            "switches": out["switches"], "board_chips": chips,
            "messages": shown[:limit], "shown": min(limit, len(shown)), "more": len(shown) > limit or len(raw) > 20000}


@app.get("/api/sessions/{sid}/lines")
async def lines(sid: int, source: str | None = None, start_s: float | None = None, end_s: float | None = None,
                q: str | None = None, limit: int = Query(1000, le=20000)):
    """One serial log of the session (source: its id, see log_sources in the session; default: the main log)."""
    s = await get_session(sid)
    return await session_lines(s, source, start_s=start_s or 0.0,
                               end_s=end_s if end_s is not None else s["duration_s"] + 1, q=q, limit=limit)


# presets and last settings (record menu) ------------------------------------------------------------------
def form_from_config(c: dict) -> dict:
    """Session config as stored by capture -> the fields of POST /api/sessions."""
    out = {"kind": c.get("kind"), "voltage_mv": c.get("voltage_mv"), "dut_power": c.get("dut_power", True),
           "auto_restore": c.get("auto_restore", True), "uart_baud": c.get("uart_baud"),
           "raw_buffer_hours": c.get("raw_buffer_hours", 0), "max_duration_s": c.get("max_duration_s"),
           "battery": c.get("battery")}
    for src, dst, k in (("wake_threshold_a", "wake_threshold_ua", 1e6), ("hold_s", "hold_ms", 1e3),
                        ("pre_s", "pre_ms", 1e3), ("post_s", "post_ms", 1e3)):
        if c.get(src) is not None:
            out[dst] = round(c[src] * k, 3)
    return out


@app.get("/api/last-session-config")
async def last_config():
    """Settings of the last session with current of the board on the bench, with the wake threshold and log speed that
    apply to it now (its project's, or its revision's or own); its project's defaults if it has none yet. (A recording
    without current has no settings to repeat.)"""
    b = await active_bench()
    if b:
        s = await q_one("SELECT name, config FROM sessions WHERE controller_id = %s AND signals @> %s "
                        "ORDER BY id DESC LIMIT 1", (b["controller"]["id"], Jsonb(CURRENT_SIGNAL)))
        own = {"wake_threshold_ua": b["settings"]["wake_threshold_ua"],
               "uart_baud": (await resolved_streams(b)).get("uart", {}).get("baud")}
        if s is None:
            return {"name": None, "config": {"voltage_mv": b["controller"]["voltage_mv"], "dut_power": True, **own}}
        return {"name": s["name"], "config": {**form_from_config(s["config"]), **own}}
    else:
        s = await q_one("SELECT name, config FROM sessions WHERE signals @> %s ORDER BY id DESC LIMIT 1", (Jsonb(CURRENT_SIGNAL),))
    return None if s is None else {"name": s["name"], "config": form_from_config(s["config"])}


class PresetIn(BaseModel):
    name: str
    config: dict


@app.get("/api/presets")
async def list_presets():
    return await q_all("SELECT id, name, config FROM presets ORDER BY id")


@app.post("/api/presets")
async def save_preset(body: PresetIn):
    """Create, or replace the preset with the same name."""
    return await q_one("INSERT INTO presets (name, config) VALUES (%s, %s) ON CONFLICT (name) "
                       "DO UPDATE SET config = EXCLUDED.config RETURNING id, name, config",
                       (body.name, Jsonb(body.config)))


@app.delete("/api/presets/{pid}")
async def delete_preset(pid: int):
    await q_all("DELETE FROM presets WHERE id = %s RETURNING id", (pid,))
    return {"deleted": pid}


# phase rules ------------------------------------------------------------------------------------------------
class RuleIn(BaseModel):
    name: str
    color: str = "#8b949e"
    match: str = "contains"
    pattern: str
    snap: bool = False


class TypeEndIn(BaseModel):
    phase: str
    include: bool = False


class TypeIn(BaseModel):
    """A cycle type: begins at a phase, optionally ends at one, and must have / may not have some phases."""
    name: str = Field(min_length=1, max_length=60)
    begin: str
    end: TypeEndIn | None = None
    must: list[str] = []
    exclude: list[str] = []
    woken_by: list[str] = []  # only cycles that begin in a wake with one of these wake reasons


class ProfileIn(BaseModel):
    """A preset in the Library, or a project's (or revision's) own rules: those have no name of their own."""
    name: str | None = Field(None, max_length=100)
    rules: list[RuleIn] | None = None
    types: list[TypeIn] | None = None
    # Regex for the log line that says what woke the board; its first group is the reason. "" = the default.
    wake_pattern: str | None = Field(None, max_length=300)


def check_wake(pattern: str | None) -> str | None:
    if not pattern:
        return pattern
    try:
        rx = re.compile(pattern)
    except re.error as e:
        raise HTTPException(422, f"wake reason line: {e}") from e
    if rx.groups < 1:
        raise HTTPException(422, "wake reason line: put the reason in brackets, e.g. Wake source: (.+)")
    return pattern


def check_rules(rules: list[RuleIn]) -> list[dict]:
    out = []
    for r in rules:
        if r.match not in ("contains", "regex"):
            raise HTTPException(422, f"rule '{r.name}': match must be 'contains' or 'regex'")
        if not r.pattern:
            raise HTTPException(422, f"rule '{r.name}': empty pattern")
        if r.match == "regex":
            try:
                re.compile(r.pattern)
            except re.error as e:
                raise HTTPException(422, f"rule '{r.name}': {e}") from e
        out.append(r.model_dump())
    return out


def check_types(types: list[TypeIn], rules: list[dict]) -> list[dict]:
    names = {r["name"] for r in rules}
    seen: set[str] = set()
    out = []
    for t in types:
        name = t.name.strip()
        if name in seen:
            raise HTTPException(422, f"two cycle types are called '{name}'")
        seen.add(name)
        used = [t.begin, *t.must, *t.exclude] + ([t.end.phase] if t.end else [])
        unknown = [n for n in used if n not in names]
        if unknown:
            raise HTTPException(422, f"cycle type '{name}': no phase called '{unknown[0]}'")
        if t.end and t.end.phase == t.begin:
            raise HTTPException(422, f"cycle type '{name}': it can't end at the phase it begins at")
        if set(t.must) & set(t.exclude):
            raise HTTPException(422, f"cycle type '{name}': a phase can't be both required and excluded")
        out.append({**t.model_dump(), "name": name})
    return out


# A preset (no project) has a name; a project's rules are called after it, a revision's own after both.
PROFILES = ("SELECT f.id, CASE WHEN f.project_id IS NULL THEN f.name ELSE concat_ws(' ', p.name, r.name) END AS name, "
            "f.rules, f.types, f.wake_pattern, f.updated_at, f.project_id, f.revision_id, p.name AS project_name, "
            "r.name AS revision_name FROM profiles f LEFT JOIN projects p ON p.id = f.project_id "
            "LEFT JOIN revisions r ON r.id = f.revision_id")


async def get_profile(pid: int) -> dict:
    p = await q_one(f"{PROFILES} WHERE f.id = %s", (pid,))
    if p is None:
        raise HTTPException(404, "profile not found")
    return p


@app.get("/api/profiles")
async def list_profiles():
    """The Library's presets (project_id null) and the projects' and revisions' own rules."""
    return await q_all(f"{PROFILES} ORDER BY f.project_id NULLS FIRST, f.revision_id NULLS FIRST, f.id")


NAME_TAKEN = "a profile with that name exists"


@app.post("/api/profiles")
async def create_profile(body: ProfileIn):
    """A new preset in the Library."""
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(422, "name required")
    rules = check_rules(body.rules or [])
    types = check_types(body.types or [], rules)
    try:
        r = await q_one("INSERT INTO profiles (name, rules, types, wake_pattern) VALUES (%s, %s, %s, %s) RETURNING id",
                        (name, Jsonb(rules), Jsonb(types), check_wake(body.wake_pattern) or None))
    except psycopg.errors.UniqueViolation as e:
        raise HTTPException(409, NAME_TAKEN) from e
    return await get_profile(r["id"])


@app.put("/api/profiles/{pid}")
async def update_profile(pid: int, body: ProfileIn):
    """Change a preset (which touches no project), or a project's or revision's own rules (its sessions are read with
    them at once)."""
    cur = await get_profile(pid)
    name = (body.name or "").strip() or None
    if cur["project_id"] is not None:
        if name is not None and name != cur["name"]:
            raise HTTPException(422, f"these are {cur['name']}'s own rules: only a preset in the Library has a name")
        name = None
    rules = None if body.rules is None else check_rules(body.rules)
    types = None
    if body.types is not None:
        types = check_types(body.types, rules if rules is not None else cur["rules"])
    elif rules is not None:
        # Rules changed without types: keep the types whose phases still exist.
        names = {r["name"] for r in rules}
        types = [t for t in cur["types"] if {t["begin"], *t.get("must", []), *t.get("exclude", []),
                                             *([t["end"]["phase"]] if t.get("end") else [])} <= names]
    wake_set = body.wake_pattern is not None
    try:
        await q_one("UPDATE profiles SET name = coalesce(%s, name), rules = coalesce(%s, rules), "
                    "types = coalesce(%s, types), wake_pattern = CASE WHEN %s THEN %s ELSE wake_pattern END, "
                    "updated_at = now() WHERE id = %s RETURNING id",
                    (name, None if rules is None else Jsonb(rules), None if types is None else Jsonb(types),
                     wake_set, check_wake(body.wake_pattern) or None, pid))
    except psycopg.errors.UniqueViolation as e:
        raise HTTPException(409, NAME_TAKEN) from e
    return await get_profile(pid)


@app.delete("/api/profiles/{pid}")
async def delete_profile(pid: int):
    """A preset goes, which touches no project. A project's or revision's own rules don't go here: a project always
    has rules, and a revision goes back to its project's with DELETE /api/revisions/{id}/rules."""
    p = await get_profile(pid)
    if p["project_id"] is not None:
        raise HTTPException(409, f"these are {p['name']}'s own rules: only a preset in the Library can be deleted")
    await q_all("DELETE FROM profiles WHERE id = %s RETURNING id", (pid,))
    return {"deleted": pid}


async def session_profile(s: dict, profile_id: int | None) -> dict | None:
    """The rules a session is read with: its revision's own, else its project's (or the ones asked for)."""
    pid = profile_id or s.get("profile_id")
    p = await q_one(f"{PROFILES} WHERE f.id = %s", (pid,)) if pid else None
    # One without a project (from before there were projects): the first preset, Default unless it went.
    return p or await q_one(f"{PROFILES} WHERE f.project_id IS NULL ORDER BY f.id LIMIT 1")


async def main_lines(s: dict) -> list[tuple[float, str]]:
    """The whole main log as (t, text), what the phase rules read."""
    return [(r["t"], r["text"]) for r in await session_lines(s)]


_phase_cache: dict[tuple, tuple[dict, list]] = {}
_working: dict[tuple, asyncio.Task] = {}  # what's being worked out now


async def once(key: tuple, work):
    """work() for everyone who asks for the same at the same moment (a page's calls, two open pages). shield: when one of
    them is broken off, the others still get their answer."""
    task = _working.get(key)
    if task is None:
        task = _working[key] = asyncio.create_task(work())
        task.add_done_callback(lambda _: _working.pop(key, None))
    return await asyncio.shield(task)


@app.get("/api/sessions/{sid}/phases")
async def session_phases(sid: int, profile_id: int | None = None):
    """Cycles and phases of a session (from its profile's rules), with charge per phase, averages and the cycles
    of each cycle type."""
    return (await phases_and_cycles(sid, profile_id))[0]


async def phases_and_cycles(sid: int, profile_id: int | None = None) -> tuple[dict, list]:
    s = await get_session(sid)
    prof = await session_profile(s, profile_id)
    if prof is None:
        return {"profile": None, "cycles": [], "types": [], "stats": [], "sleep_rule": -1}, []
    key = (sid, prof["id"], prof["updated_at"], s["n_samples"])
    return _phase_cache.get(key) or await once(("phases", *key), lambda: work_out_phases(s, prof, key))


async def work_out_phases(s: dict, prof: dict, key: tuple) -> tuple[dict, list]:
    sid, rules = s["id"], prof["rules"]
    cycles = find_cycles(await main_lines(s), rules, s["duration_s"], compile_wake(prof.get("wake_pattern")))
    if has_current(s):
        # Snap boundaries of rules that ask for it onto the nearest current step (raw data).
        async with pool.connection() as conn:
            for c in cycles:
                for i, p in enumerate(c.phases):
                    if not rules[p.rule].get("snap") or i == 0:
                        continue
                    a = max(0.0, p.t - 0.02)
                    i0, i1 = round(a / SAMPLE_PERIOD_S), round((p.t + 0.02) / SAMPLE_PERIOD_S)
                    cur, cov = await raw_from_files(conn, DATA_DIR, sid, i0, i1)
                    t = snap_time(cur, i0 * SAMPLE_PERIOD_S, p.t) if cov > 0.8 else None
                    if t is not None and c.phases[i - 1].t < t < p.end_t:
                        p.t = t
                        c.phases[i - 1].end_t = t
    await measure_phases(s, cycles)
    out = {
        "profile": {"id": prof["id"], "name": prof["name"], "project_id": prof["project_id"],
                    "revision_id": prof["revision_id"], "rules": rules, "types": prof["types"],
                    "wake_pattern": prof.get("wake_pattern")},
        "cycles": [cycle_json(i, c) for i, c in enumerate(cycles)],
        "types": types_json(cycles, rules, prof["types"]),
    }
    # The numbers the pages show, from the same code as the cycles and battery endpoints (and so the MCP tools):
    # per type (All wakes first, then the profile's types in order) and the sleep phase.
    views = type_views(cycles, rules, prof["types"], has_current(s))
    out["stats"] = [type_summary(v, rules) for v in views]
    out["sleep_rule"] = sleep_rule(views[0], len(rules))
    if len(_phase_cache) > 32:
        _phase_cache.clear()
    _phase_cache[key] = (out, cycles)
    return out, cycles


async def measure_phases(s: dict, cycles: list) -> None:
    """The charge of every phase and how much of it was recorded; without current only the latter, from the gaps. And
    whether the board's power was switched in it."""
    sw = await q_all("SELECT start_idx, kind FROM events WHERE session_id = %s AND kind = ANY(%s)", (s["id"], list(SWITCHED)))
    mark_switched(cycles, [(e["start_idx"] * SAMPLE_PERIOD_S, e["kind"]) for e in sw])
    if has_current(s):
        async with pool.connection() as conn:
            await phase_stats(conn, s, cycles)
        return
    gaps = await q_all("SELECT start_idx, end_idx FROM events WHERE session_id = %s AND end_idx IS NOT NULL "
                       "AND (kind = 'gap' OR kind = 'log_gap' AND data->>'source' = %s) ORDER BY start_idx", (s["id"], main_log(s)))
    log_coverage(cycles, [(g["start_idx"] * SAMPLE_PERIOD_S, g["end_idx"] * SAMPLE_PERIOD_S) for g in gaps])


def types_json(cycles, rules: list[dict], types: list[dict]) -> list[dict]:
    """Per cycle type: kind and its cycles as [start, end) indices into the flat phase list."""
    return [{"name": t["name"], "kind": type_kind(t, rules), **type_instances(cycles, rules, t)} for t in types]


class RulesTestIn(BaseModel):
    rules: list[RuleIn]
    wake_pattern: str | None = None
    # the log shows the first this many lines of GET lines (from 0 s): mark which of them start a phase
    mark_lines: int = Field(0, ge=0, le=20000)


@app.post("/api/sessions/{sid}/phases/test")
async def test_rules(sid: int, body: RulesTestIn):
    """How many cycles each rule matches in this session (no charge calculation; for the rule editor). With mark_lines:
    which of the log's first lines start a phase, and per rule the cycles it wasn't found in. A line is its index in
    the main log as GET lines returns it from 0 s (lines stamped before the start don't count)."""
    s = await get_session(sid)
    rules = check_rules(body.rules)
    lines = await main_lines(s)
    before = bisect.bisect_left(lines, 0.0, key=lambda x: x[0])
    out = match_counts(lines, rules, s["duration_s"], compile_wake(check_wake(body.wake_pattern)), before + body.mark_lines)
    out["marks"] = [[i - before, k] for i, k in out["marks"] if i >= before]
    out["missing"] = [[[c, i - before, t] for c, i, t in m] for m in out["missing"]]
    return out


async def session_views(sid: int) -> tuple[dict, list, list[dict]]:
    res, cycles = await phases_and_cycles(sid)
    if res["profile"] is None or not res["profile"]["rules"]:
        raise HTTPException(404, "this session has no phase rules")
    return res, cycles, type_views(cycles, res["profile"]["rules"], res["profile"]["types"], has_current(await get_session(sid)))


def pick_view(views: list[dict], name: str | None) -> dict:
    if not name or name == "All wakes":
        return views[0]
    for v in views[1:]:
        if v["name"] == name:
            return v
    raise HTTPException(404, f"no cycle type '{name}' (types: {', '.join(v['name'] for v in views[1:]) or 'none'})")


@app.get("/api/sessions/{sid}/cycles")
async def session_cycles(sid: int, type: str | None = None, index: int | None = None):
    """Per cycle type (all wakes first): counts, typical duration and charge, per-phase table, unusual cycles.
    With `index`: that one cycle of the type (or of all wakes), with its phases and log lines."""
    res, cycles, views = await session_views(sid)
    rules = res["profile"]["rules"]
    if index is None:
        vs = [pick_view(views, type)] if type else views
        return {"session_id": sid, "profile": res["profile"]["name"], "types": [type_summary(v, rules) for v in vs]}
    v = pick_view(views, type)
    if not 0 <= index < len(v["insts"]):
        raise HTTPException(404, f"{v['name'] or 'All wakes'} has {len(v['insts'])} cycles (index from 0)")
    x = v["insts"][index]
    s = await get_session(sid)
    lines = [{"t": r["t"], "text": r["text"]} for r in await session_lines(s, start_s=x.t0, end_s=x.t1, limit=300)]
    return {
        "session_id": sid, "type": v["name"] or "All wakes", "index": index, "start_s": x.t0, "end_s": x.t1,
        "duration_s": x.dur, "charge_c": x.charge,
        "mean_a": x.charge / x.dur if x.dur > 0 and x.charge is not None else None,
        "complete": x.ok, "wakes": [x.phases[0][1], x.phases[-1][1]], "woken_by": x.wake,
        "phases": [{"phase": rules[p.rule]["name"], "start_s": p.t, "duration_s": p.end_t - p.t, "charge_c": p.charge_c,
                    "mean_a": p.mean_a, "peak_a": p.peak_a, "coverage": p.coverage} for p, _ in x.phases],
        "log": lines, "log_capped": len(lines) >= 300,
    }


@app.get("/api/sessions/{sid}/battery")
async def session_battery(sid: int, capacity_mah: float = Query(1000, gt=0), sleep_s: float | None = Query(None, gt=0),
                          without: list[str] = Query([]), type: str | None = None, every: float | None = Query(None, ge=1)):
    """Battery life from the measured mix of wakes, and a what-if: another sleep time, phases gone, a whole-wake type
    every N wakes. Ignores self-discharge and the cut-off voltage."""
    res, _cycles, views = await session_views(sid)
    rules = res["profile"]["rules"]
    names = [r["name"] for r in rules]
    unknown = [w for w in without if w not in names]
    if unknown:
        raise HTTPException(422, f"no phase called '{unknown[0]}'")
    parts = mix_parts(views)
    if type and not any(v["name"] == type for v in parts):
        wake_types = [v["name"] for v in views[1:] if v["kind"] == "wake" and not v["error"]]
        raise HTTPException(422, f"'{type}' every N wakes needs whole-wake types that split the wakes one-to-one. "
                                 + (f"These whole-wake types overlap or miss wakes: {', '.join(wake_types)}." if wake_types
                                    else "This profile has no whole-wake types (types that begin at the first phase without an end)."))
    if not has_current(await get_session(sid)):  # the same fields, empty
        return {"session_id": sid, "capacity_mah": capacity_mah, "measured": None, "what_if": None,
                "mix": [{"type": v["name"] or "All wakes", "wakes": n, "one_in": None, "charge_c": None}
                        for v in parts for n in [sum(x.ok for x in v["insts"])]],
                "sleep": {"phase": None, "rule": -1, "mean_a": None, "duration_s": None},
                "note": "No battery life: this session recorded no current."}
    sleep = sleep_rule(views[0], len(rules))
    rows = phase_rows([x for x in views[0]["insts"] if x.ok], len(rules))
    sleep_a = rows[sleep]["mean_a"] if sleep >= 0 else 0.0

    def life(a: float | None) -> dict | None:
        return None if not a else {"mean_a": a, "hours": capacity_mah / (a * 1000), "days": capacity_mah / (a * 1000) / 24}

    now = mix_current(parts, len(rules), sleep, sleep_a or 0.0)
    skip = tuple(names.index(w) for w in without)
    changed = sleep_s is not None or skip or (type and every)
    usable = [[x for x in v["insts"] if x.ok] for v in parts]
    n_all = sum(len(xs) for xs in usable)
    return {
        "session_id": sid, "capacity_mah": capacity_mah,
        "measured": life(now),
        "what_if": life(mix_current(parts, len(rules), sleep, sleep_a or 0.0, sleep_s, skip, type, every)) if changed else None,
        "mix": [{"type": v["name"] or "All wakes", "wakes": len(xs), "one_in": n_all / len(xs) if xs else None,
                 "charge_c": sum(x.charge for x in xs) / len(xs) if xs else None} for v, xs in zip(parts, usable)],
        "sleep": {"phase": names[sleep] if sleep >= 0 else None, "rule": sleep, "mean_a": sleep_a,
                  "duration_s": rows[sleep]["duration_s"] if sleep >= 0 else None},
        "note": "From the real mix of complete wakes. Ignores self-discharge and the cut-off voltage.",
    }


class TypesTestIn(BaseModel):
    types: list[TypeIn]
    rules: list[RuleIn] | None = None  # on these phase rules (not saved yet) instead of the session's
    wake_pattern: str | None = None


@app.post("/api/sessions/{sid}/types/test")
async def test_types(sid: int, body: TypesTestIn):
    """Cycle types (not saved yet) on this session's phases, from its saved phase rules or the ones given (for the
    type editor)."""
    if body.rules is not None:
        s = await get_session(sid)
        rules = check_rules(body.rules)
        wake = compile_wake(check_wake(body.wake_pattern))
        key = (sid, tuple((r["pattern"], r["match"]) for r in rules), body.wake_pattern, s["n_samples"])
        cycles = _phase_cache.get(key, (None, None))[1]  # kept while the types are edited: only the rules change it
        if cycles is None:
            cycles = find_cycles(await main_lines(s), rules, s["duration_s"], wake)
            await measure_phases(s, cycles)  # which cycles have gaps
            if len(_phase_cache) > 32:
                _phase_cache.clear()
            _phase_cache[key] = ({}, cycles)
    else:
        res, cycles = await phases_and_cycles(sid)
        if res["profile"] is None:
            return []
        rules = res["profile"]["rules"]
    out = []
    for t in body.types:
        d = {**t.model_dump(), "name": t.name.strip()}
        out.append({"name": d["name"], "kind": type_kind(d, rules), **type_instances(cycles, rules, d)})
    return out


# the bench: which project's controller is being measured (projects.py) -----------------------------------------
async def bench_id() -> int | None:
    v = await get_setting_value("bench")
    return v.get("controller_id") if isinstance(v, dict) else None


async def bench_of(cid: int | None) -> dict | None:
    """A controller as the bench sees it: project, revision, library entry, the settings that apply (and where from),
    its voltage limit, and its label "Project · controller"."""
    if cid is None:
        return None
    c = await q_one(f"SELECT {projects.C_COLS} FROM controllers WHERE id = %s", (cid,))
    if c is None:
        return None
    r = await q_one(f"SELECT {projects.R_COLS} FROM revisions WHERE id = %s", (c["revision_id"],))
    p = await q_one(f"SELECT {projects.P_COLS} FROM projects WHERE id = %s", (r["project_id"],))
    types, by_name = await projects.library_rows(q_all)
    v = projects.controller_view(c, projects.type_of(types, c["type_id"]), by_name, p, r)
    return {"controller": {k: v[k] for k in ("id", "name", "power_input", "voltage_mv", "max_mv", "limit_mv", "notes",
                                             "inputs", "type", "firmware")},
            "revision": {k: r[k] for k in ("id", "name", "status")},
            "project": {"id": p["id"], "name": p["name"], "scratch": bool(p.get("scratch"))},
            "settings": v["settings"], "from": v["from"], "battery": projects.battery_of(p, r),
            "label": f"{p['name']} · {c['name']}"}


async def active_bench() -> dict | None:
    return await bench_of(await bench_id())


def bench_snapshot(b: dict) -> dict:
    """What a session keeps of the bench it started on (config.bench): names and the settings used."""
    c = b["controller"]
    return {"project": b["project"]["name"], "revision": b["revision"]["name"], "controller": c["name"],
            "controller_type": c["type"]["name"], "mcu": c["type"]["mcu"], "power_input": c["power_input"],
            "voltage_mv": c["voltage_mv"], "max_mv": c["limit_mv"], **{k: b["settings"][k] for k in
                                                                       ("wake_threshold_ua", "log_baud", "streams")}}


async def push_bench(b: dict | None) -> dict:
    """Tell capture what's on the bench: its voltage limit (capture knows nothing of projects; no limit known = the
    tracker's own), and what its serial streams are for (the log UART at its speed)."""
    body = {"id": b["controller"]["id"], "name": b["label"], "max_mv": b["controller"]["limit_mv"]} if b else {}
    try:
        r = await capture.put("/bench", json=body)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"capture service unreachable: {e}") from e
    if r.status_code != 200:
        raise HTTPException(r.status_code, r.text)
    await push_streams(bench=b)
    # what's on the bench, and what capture was told about it: capture reads it back after its own restart
    await save_setting("bench", {"controller_id": b["controller"]["id"] if b else None, "device": body or None})
    return r.json()


async def bench_changed(cid: int | None) -> None:
    """The bench controller's project, revision or own settings changed: a new limit and stream uses apply now."""
    await push_bench(await bench_of(cid))


# serial streams: what each is for (streams.py) -------------------------------------------------------------
CURRENT = object()  # resolved_streams(): the one on the bench


async def resolved_streams(bench=CURRENT) -> dict:
    """The bench's stream uses (project → revision → controller) at its log speed; nothing on the bench: defaults."""
    b = await active_bench() if bench is CURRENT else bench
    default = await default_streams()
    if b is None:
        return stream_uses.resolve_streams(None, None, default)
    return stream_uses.resolve_streams(b["settings"]["streams"], b["settings"]["log_baud"], default)


# The bench's default uses (default_streams): as last worked out, and as capture was last told.
defaults: dict = {"known": stream_uses.DEFAULT, "pushed": None, "task": None}


async def default_streams(own: list[dict] | None = None) -> dict:
    """(own: capture's instruments, if just read.) The stream uses on this bench until the project sets its own, by what's there (streams.py). They change when an
    instrument comes or goes (the analyzer's UART pin gets wired): capture is told then."""
    own = own or await capture_get("/instruments")
    if own is None:  # not answering now: as it was
        return defaults["known"]
    serial = [p["id"] for i in own if i["on_bench"] and i["port"] for p in i["provides"] if p["kind"] == "serial"]
    mods = await module_api.provides()
    serial += [f"{p['module']}:{p['id']}" for p in mods if p["kind"] == "serial" and module_api.there(p["module"])
               and not setup_api.off(p["module"])]
    metered = any(p["kind"] == "current" for i in own if i["on_bench"] for p in i["provides"])
    defaults["known"] = got = stream_uses.default_streams(serial, metered)
    if defaults["pushed"] not in (None, got) and (defaults["task"] is None or defaults["task"].done()):
        defaults["task"] = asyncio.create_task(push_new_defaults())
    return got


async def push_new_defaults() -> None:
    """Not while recording: what a recording stores doesn't change under it (the next look tries again)."""
    try:
        if not await recording():
            await push_streams()
    except Exception as e:  # capture unreachable, …: the next look tries again
        log.warning("could not tell capture the bench's new stream uses: %s", e)


async def push_streams(bench=CURRENT) -> list[dict]:
    """Tell capture what every serial source is for (PUT /streams), as resolve_streams() says (bench: about to be
    on the bench)."""
    uses, default = await resolved_streams(bench), defaults["known"]
    try:
        r = await capture.put("/streams", json=uses)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"capture service unreachable: {e}") from e
    if r.status_code != 200:
        raise HTTPException(r.status_code, r.text)
    defaults["pushed"] = default
    return r.json()


async def push_streams_when_up() -> None:
    """At startup: capture starts after the api (it waits for the migrations), so tell it once it answers. It keeps
    the last uses itself across its own restarts."""
    for _ in range(120):
        try:
            await setup_api.push()  # first: the streams are for the sources it makes
            await push_bench(await active_bench())
            return
        except Exception:
            await asyncio.sleep(2)
    log.warning("could not tell capture the bench and its stream uses")


OUR_SOURCES = {"uart": ("UART adapter", True), "usb": ("Board USB", False)}  # label, has a speed to set


def port_text(port: str | None) -> str:
    return "simulated" if (port or "").startswith("sim://") else (port or "")


async def stream_sources() -> list[dict]:
    """The serial sources and buses this bench has, for the Logs and buses tab: [{id, kind serial | bus, label,
    module?, comes_from, present, speed (it has one to set), status}]. Ours (the UART adapter, the board's USB) and
    every module's provides; status: capture's (a serial source) or the module's health (a bus). A module's UART used
    as a bus is its serial source with the use "bus", so its bus entry for it (kind uart) isn't a row of its own."""
    caps = {x["id"]: x for x in (await capture_get("/sources") or [])}
    out = []
    for sid, (label, speed) in OUR_SOURCES.items():
        st = caps.get(sid)
        if sid == "uart":
            where = port_text(st["port"]) if st else "no UART adapter set up (Settings › Instruments)"
        else:
            where = f"the board's own USB · {port_text(st['port'])}" if st and st.get("port") else "no USB port set up (Settings › Instruments)"
        out.append({"id": sid, "kind": "serial", "label": label, "module": None, "comes_from": where,
                    "present": st is not None, "speed": speed, "status": st})
    abouts: dict[str, dict] = {}
    for kind in ("serial", "bus"):
        for pr in await module_api.provides(kind):
            if kind == "bus" and pr["id"] == "uart":
                continue
            name = pr["module"]
            if name not in abouts:
                abouts[name] = await module_api.about(name)
            a = abouts[name]
            sid = f"{name}:{pr['id']}"
            pins = modules.wiring_of(a, pr["id"])
            where = (f"{a['title']} {modules.shown(a, pins)}" if pins
                     else f"{a['title']}, not wired (Settings → Modules)")
            out.append({"id": sid, "kind": kind, "label": pr["label"], "module": name, "comes_from": where,
                        "present": a["installed"], "speed": kind == "serial",
                        "status": caps.get(sid) if kind == "serial" else {"health": a["health"], "wired": bool(pins)}})
    return out


@app.get("/api/streams")
async def get_streams():
    """What every serial source is for with the board on the bench (set on its project, revision or controller), and
    the sources capture has now (with their use)."""
    b = await active_bench()
    return {"bench": b["label"] if b else None, "set": b["settings"]["streams"] if b else {},
            "from": b["from"]["streams"] if b else {}, "resolved": await resolved_streams(b),
            "sources": await capture_get("/sources")}


async def recording() -> bool:
    st = await capture_get("/status")
    return bool(((st or {}).get("session") or {}).get("active"))


@app.get("/api/instruments")
async def list_instruments():
    """The instruments, one list for the bench chip and its menu, Live, Settings and agents: capture's (the PPK2, the
    UART adapter, the board's USB) and the modules. Each: id, label, module (null: capture's own), on_bench, state (ok |
    idle | failing | none: not on this bench), detail (in a few words), error, port, and the signals it provides
    [{kind: serial | bus | pins | current | voltage | power, id, label; power also: can_switch, can_set}]."""
    own = await capture_get("/instruments")
    if own is None:
        raise HTTPException(502, "capture service unreachable")
    mods = await module_api.instruments()
    await default_streams(own)  # an instrument that came or went can change what's the main log
    return own + [m if not setup_api.off(m["id"]) else
                  {**m, "on_bench": False, "state": "none", "detail": "not on this bench", "error": None} for m in mods]


async def new_bench() -> bool:
    """A new install: nothing recorded, no project of one's own, no board on the bench."""
    r = await q_one("SELECT NOT EXISTS (SELECT 1 FROM sessions) AND NOT EXISTS (SELECT 1 FROM projects WHERE NOT scratch) AS new")
    return bool(r and r["new"]) and await bench_id() is None


@app.get("/api/bench")
async def get_bench():
    return await active_bench()


class BenchIn(BaseModel):
    controller_id: int | None


@app.put("/api/bench")
async def set_bench(body: BenchIn):
    """Put a project's controller on the bench (None: nothing). Not while recording, not a retired revision's. The
    web UI switches a powered board off first (the next one may not take its voltage)."""
    if await recording():
        raise HTTPException(409, "a session is recording: stop it before changing the board on the bench")
    b = None
    if body.controller_id is not None:
        b = await bench_of(body.controller_id)
        if b is None:
            raise HTTPException(404, "no such controller")
        if b["revision"]["status"] == "retired":
            raise HTTPException(409, f"{b['revision']['name']} is retired: its boards can't go on the bench")
    await push_bench(b)  # first capture: if it refuses, nothing changes (it saves the setting)
    return b


def board_label(s: dict) -> str | None:
    """A session's board, for people: "Project · controller" (what's left of it)."""
    return " · ".join(x for x in (s.get("project_name"), s.get("controller_name")) if x) or None


# days on a charge (days.py): which session of a controller counts, and what it says ------------------------
_lives: dict[tuple, dict | None] = {}  # (session, its start, its rules, its samples) -> days.life_of(); small, so kept for many
_versions: dict[tuple, str | None] = {}  # (session, its start, its samples) -> what its log says it runs


async def read_life(s: dict, prof: dict) -> dict | None:
    res, cycles = await phases_and_cycles(s["id"])
    return days.life_of(type_views(cycles, prof["rules"], prof["types"], True), prof["rules"]) if res["stats"] else None


async def session_life(s: dict) -> dict | None:
    """What a session's complete wakes say (days.life_of), or None without one."""
    prof = await session_profile(s, None)
    if prof is None or not prof["rules"] or not has_current(s):
        return None
    key = (s["id"], s["started_at"], prof["id"], prof["updated_at"], s["n_samples"])
    if key not in _lives:
        life = await once(("life", *key), lambda: read_life(s, prof))
        if s.get("status") == "running":  # it has more samples the next time
            return life
        if len(_lives) > 2000:
            _lives.clear()
        _lives[key] = life
        return life
    return _lives[key]


async def session_version(s: dict) -> str | None:
    """The firmware version a session ran: what its main log says, else what the tracker had flashed."""
    key = (s["id"], s["started_at"], s["n_samples"])
    if key not in _versions:
        lines = [] if main_log(s) is None else await q_all(
            "SELECT DISTINCT text FROM log_lines WHERE session_id = %s AND source = %s AND text ~* %s LIMIT 200",
            (s["id"], main_log(s), days.VERSION_SQL))
        if len(_versions) > 5000:
            _versions.clear()
        _versions[key] = days.log_version([r["text"] for r in lines])
    return _versions[key] or days.flashed_version((s.get("config") or {}).get("firmware"))


async def measured_sessions(cid: int) -> list[dict]:
    """A controller's finished sessions with current, newest first."""
    return [summarize(s) for s in await q_all(
        f"SELECT s.*, {SESSION_NAMES} FROM sessions s {SESSION_JOINS} WHERE s.controller_id = %s AND s.signals @> %s "
        "AND s.status <> 'running' ORDER BY s.id DESC", (cid, Jsonb(CURRENT_SIGNAL)))]


def pinned_of(c: dict, sessions: list[dict]) -> dict | None:
    """The session a person picked for a controller's days, if it's still one of its own."""
    at = c.get("days_pin")
    return next((s for s in sessions if at and abs((s["started_at"] - at).total_seconds()) < 0.001), None)


async def pick_session(sessions: list[dict], tries: int) -> tuple[dict | None, dict | None, int | None]:
    """(the session that counts, its life, looked) out of these, newest first: the newest in which the board slept, else
    the newest with a complete wake, else the newest with an average (life None: the whole recording's). looked: how many
    were looked through when none of those had sleep and there are more."""
    awake = None
    for s in sessions[:tries]:
        life = await session_life(s)
        if life and life["sleep_phase"] is not None:
            return s, life, None
        if life and awake is None:
            awake = s, life
    looked = tries if len(sessions) > tries else None
    if awake:
        return *awake, looked
    return next((s for s in sessions if s["avg_current_a"] and s["avg_current_a"] > 0), None), None, looked


async def counted_session(c: dict, sessions: list[dict]) -> tuple[dict | None, dict | None, int | None]:
    """The session a controller's days come from: the pinned one, else pick_session's."""
    pin = pinned_of(c, sessions)
    return (pin, await session_life(pin), None) if pin else await pick_session(sessions, days.TRIES)


async def project_overview(rev: dict, capacity_mah: float | None) -> dict:
    """Per controller of a revision what its days on a charge come from (counted_session): sleep and average current,
    charge per wake, the phases' shares, battery life (None without a capacity) now and when it wakes less often;
    `newer`: its last session, when that's another one. And its parts on the bus as the newest recording with decoded
    I2C saw them (with a bus module)."""
    out = []
    for c in rev["controllers"]:
        row = {"id": c["id"], "name": c["name"], "type": c["type"]["name"], "on_bench": c.get("on_bench", False),
               "firmware": c.get("firmware"),
               "sessions": c.get("sessions", 0), "session": None, "newer": None}
        newest = c.get("last_session")
        sessions = await measured_sessions(c["id"]) if newest else []
        s, life, looked = await counted_session(c, sessions)
        if newest and (s is None or s["id"] != newest["id"]):
            n = await get_session(newest["id"])
            row["newer"] = {k: newest[k] for k in ("id", "name", "started_at")}
            if n["status"] == "running" or not has_current(n):
                row["newer"]["why"] = "running" if n["status"] == "running" else "no_current"
            elif s and pinned_of(c, sessions):
                row["newer"]["why"] = "pinned"
            else:
                other = await session_life(n)
                row["newer"] |= {"why": "no_sleep", "wakes": other["wakes"], "sleep_wakes": other["sleep_wakes"]} if other else {"why": "no_wake"}
        if s:
            mean = life["mean_a"] if life else s["avg_current_a"]
            prof = await session_profile(s, None)
            row["session"] = {"id": s["id"], "name": s["name"], "started_at": s["started_at"], "duration_s": s["duration_s"],
                              "avg_a": mean, "status": s["status"], "voltage_mv": (s["config"] or {}).get("voltage_mv"),
                              "profile": prof["name"] if prof and prof["rules"] else None,
                              "how": "wakes" if life else "whole", "looked": looked,
                              "slept": life["sleep_phase"] is not None if life else None, "pinned": pinned_of(c, sessions) is not None,
                              "version": await session_version(s), "battery_days": days.days(capacity_mah, mean),
                              **{k: (life or {}).get(k) for k in ("sleep_a", "sleep_phase", "sleep_wakes", "wake_c", "wakes", "every_s")},
                              "blocks": (life or {}).get("blocks", []),
                              "options": [{**o, "days": days.days(capacity_mah, o["mean_a"])} for o in (life or {}).get("options", [])],
                              "findings": [{k: v for k, v in f.items() if k != "times"}
                                           for f in (await findings_of(s, sessions))["findings"]]}
        out.append(row)
    return {"controllers": out, "sensors": await sensors_seen(rev)}


async def firmware_lives(c: dict, capacity_mah: float | None) -> dict:
    """Battery life per firmware version of one controller, oldest first: each from the session that would count if it
    were the only version (pick_session), the headline's version from the headline's session. `slept` False: the board didn't
    sleep in it, so it says nothing next to the others. A version without a complete wake has no numbers, unless the controller's
    own come from a whole recording too. `unknown`: sessions whose version isn't known."""
    sessions = await measured_sessions(c["id"])
    head, head_life, head_looked = await counted_session(c, sessions)
    groups: dict[str, list[dict]] = {}
    unknown = 0
    for s in sessions:
        v = await session_version(s)
        if v is None:
            unknown += 1
        elif v in groups or len(groups) < days.VERSIONS:
            groups.setdefault(v, []).append(s)
    out = []
    for v, mine in groups.items():
        if head and any(s["id"] == head["id"] for s in mine):
            s, life, looked = head, head_life, head_looked
        else:
            s, life, looked = await pick_session(mine, days.TRIES_PER_VERSION)
            if life is None and head_life is not None:
                s = None
        mean = (life["mean_a"] if life else s["avg_current_a"]) if s else None
        out.append({"version": v, "sessions": len(mine), "mean_a": mean, "days": days.days(capacity_mah, mean),
                    "wakes": life["wakes"] if life else None, "sleep_wakes": life["sleep_wakes"] if life else None,
                    "slept": life["sleep_phase"] is not None if life else None, "looked": looked, "current": bool(s and head and s["id"] == head["id"]),
                    "session": {k: s[k] for k in ("id", "name", "started_at")} if s else None})
    return {"versions": out[::-1], "unknown": unknown}


# findings (findings.py): what stands out in a session, and what people wrote about it -----------------------
_facts: dict[tuple, dict] = {}  # what the app finds in a finished session by itself: {resets, phase, warnings, others, slept, spans}
_filling: asyncio.Task | None = None  # the facts of the sessions in the list, one after the other
_failed: set[tuple] = set()  # the list doesn't try these again; the session's own page does


def facts_key(s: dict, prof: dict | None) -> tuple:
    return s["id"], s["started_at"], prof and prof["id"], prof and prof["updated_at"], s["n_samples"]


async def session_facts(s: dict) -> dict:
    """What the app finds in a session without looking at others. Kept once it's finished."""
    prof = await session_profile(s, None)
    key = facts_key(s, prof)
    if key in _facts:
        return _facts[key]
    facts = await once(("facts", *key), lambda: read_facts(s))
    if s["status"] != "running":
        if len(_facts) > 1000:
            _facts.clear()
        _facts[key] = facts
    return facts


async def read_facts(s: dict) -> dict:
    _res, cycles = await phases_and_cycles(s["id"])
    spans = finding.spans_of(cycles)
    life = await session_life(s)
    loud = [] if main_log(s) is None else await q_all(
        "SELECT extract(epoch FROM ts - %s)::float8 AS t, text FROM log_lines WHERE session_id = %s AND source = %s AND text ~ %s ORDER BY ts",
        (s["started_at"], s["id"], main_log(s), finding.LEVEL_SQL))
    found = await session_resets(s)
    warnings, others = finding.warnings([(r["t"], r["text"]) for r in loud], spans)
    return {"resets": finding.resets(found, reset_finder.group(found), spans), "phase": finding.most_charge(life),
            "warnings": warnings, "others": others, "slept": finding.slept(life), "wakes": life["wakes"] if life else 0, "spans": spans}


async def sleep_before(s: dict, mine: dict | None, sessions: list[dict] | None = None) -> dict | None:
    """The sleep current next to the last session before this one in which the same controller slept. sessions: the
    controller's, if they were read already."""
    if mine is None or s.get("controller_id") is None:
        return None
    if sessions is None:
        sessions = await measured_sessions(s["controller_id"])
    before = sorted((x for x in sessions if x["started_at"] < s["started_at"]), key=lambda x: x["started_at"], reverse=True)
    for x in before[:days.TRIES]:
        if (was := finding.slept(await session_life(x))):
            return sleep_finding(s, mine, was, x)
    return None


def sleep_finding(s: dict, mine: dict, was: dict, x: dict) -> dict | None:
    f = finding.sleep_change(mine, was, {k: x[k] for k in ("id", "name", "started_at")} | {"voltage_mv": (x["config"] or {}).get("voltage_mv")})
    return f and {**f, "voltage_mv": (s["config"] or {}).get("voltage_mv")}


async def findings_of(s: dict, sessions: list[dict] | None = None) -> dict:
    """A session's findings in order, the hidden ones, how many more warnings came often (`others`), and what there was
    to find them in (`wakes`: complete ones with their charge; `rules`: it has phase rules)."""
    facts = await session_facts(s)
    rows = await q_all("SELECT * FROM findings WHERE session_id = %s ORDER BY start_idx, id", (s["id"],))
    mine = [finding.own(r, SAMPLE_PERIOD_S, facts["spans"]) for r in rows if r["hides"] is None]
    shown, hidden = finding.in_order(
        mine, [facts["resets"], facts["phase"], *facts["warnings"], await sleep_before(s, facts["slept"], sessions)],
        {r["hides"] for r in rows if r["hides"]})
    prof = await session_profile(s, None)
    return {"findings": shown, "hidden": hidden, "others": facts["others"], "wakes": facts["wakes"], "rules": bool(prof and prof["rules"])}


async def first_findings(sessions: list[dict], profiles: dict) -> None:
    """The first finding of every session in the list, as `finding`. What isn't worked out yet is left out (None) and
    worked out in the background, so the list never waits for it."""
    global _filling
    rows: dict[int, list[dict]] = {}
    for r in await q_all("SELECT * FROM findings ORDER BY start_idx, id"):
        rows.setdefault(r["session_id"], []).append(r)
    known: dict[int, dict] = {}
    todo = []
    for s in sessions:
        pid = s.get("profile_id")
        if pid not in profiles:
            profiles[pid] = await session_profile(s, None)
        if s["status"] == "running":
            continue
        key = facts_key(s, profiles[pid])
        if key in _facts:
            known[s["id"]] = _facts[key]
        elif key not in _failed:
            todo.append((key, s))
    for s in sessions:
        mine = rows.get(s["id"], [])
        s["finding"] = None
        if (r := next((r for r in mine if r["hides"] is None), None)):
            s["finding"] = finding.own(r, SAMPLE_PERIOD_S, [])
        elif (facts := known.get(s["id"])):
            hidden = {r["hides"] for r in mine}
            shown, _ = finding.in_order([], [facts["resets"], facts["phase"], *facts["warnings"]], hidden)
            if not shown and facts["slept"] and s["controller_id"] is not None:
                before = [x for x in sessions if x["controller_id"] == s["controller_id"] and x["started_at"] < s["started_at"]
                          and x["status"] != "running" and has_current(x)]
                for x in sorted(before, key=lambda x: x["started_at"], reverse=True):
                    if x["id"] not in known:
                        break  # not known yet which one it is
                    if (was := known[x["id"]]["slept"]):
                        shown, _ = finding.in_order([], [sleep_finding(s, facts["slept"], was, x)], hidden)
                        break
            s["finding"] = {k: v for k, v in shown[0].items() if k != "times"} if shown else None
    if todo and (_filling is None or _filling.done()):
        _filling = asyncio.create_task(fill_facts(todo))


async def fill_facts(todo: list[tuple[tuple, dict]]) -> None:
    """One session at a time, with as long a pause as it took: a recording or an open page comes first."""
    for key, s in todo:
        t0 = time.monotonic()
        try:
            await session_facts(s)
        except HTTPException:  # deleted in the meantime
            continue
        except Exception as e:
            log.warning("findings of session %d: %s", s["id"], e)
            _failed.add(key)
        await asyncio.sleep(min(2.0, time.monotonic() - t0))


PEOPLE_FIND = "agents can't change findings"


class FindingIn(BaseModel):
    text: str = Field(min_length=1, max_length=finding.TEXT_MAX)
    start_s: float = Field(ge=0, allow_inf_nan=False)
    end_s: float = Field(ge=0, allow_inf_nan=False)


class FindingPatch(BaseModel):
    text: str | None = Field(None, min_length=1, max_length=finding.TEXT_MAX)
    start_s: float | None = Field(None, ge=0, allow_inf_nan=False)
    end_s: float | None = Field(None, ge=0, allow_inf_nan=False)


class FindingHide(BaseModel):
    key: str = Field(min_length=1, max_length=200)
    hidden: bool = True


def finding_text(text: str) -> str:
    said = " ".join(text.split())
    if not said:
        raise HTTPException(422, "a finding needs a sentence")
    return said


async def finding_place(s: dict, start_s: float, end_s: float) -> tuple[int, int, Jsonb]:
    """The piece in sample indexes, and what was measured there: kept with the finding, as the full-rate data may go."""
    a, b = time_range(s, start_s, end_s)
    m = await stats(s["id"], a, b)
    return round(a / SAMPLE_PERIOD_S), round(b / SAMPLE_PERIOD_S), Jsonb({k: m[k] for k in ("mean_a", "charge_c", "coverage", "exact")})


@app.get("/api/sessions/{sid}/findings")
async def session_findings(sid: int):
    """What stands out in a session: people's own first, then the app's (findings.py), each with where it is."""
    return await findings_of(await get_session(sid))


@app.post("/api/sessions/{sid}/findings")
async def add_finding(sid: int, body: FindingIn, request: Request):
    people_only(request, PEOPLE_FIND)
    s = await get_session(sid)
    text = finding_text(body.text)
    a, b, data = await finding_place(s, body.start_s, body.end_s)
    r = await q_one("INSERT INTO findings (session_id, start_idx, end_idx, text, data) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                    (sid, a, b, text, data))
    return {"id": r["id"], **await findings_of(s)}


@app.patch("/api/sessions/{sid}/findings/{fid:int}")
async def change_finding(sid: int, fid: int, body: FindingPatch, request: Request):
    people_only(request, PEOPLE_FIND)
    s = await get_session(sid)
    if not await q_one("SELECT id FROM findings WHERE id = %s AND session_id = %s AND hides IS NULL", (fid, sid)):
        raise HTTPException(404, "no such finding in this session")
    if (body.start_s is None) != (body.end_s is None):
        raise HTTPException(422, "a piece needs its start and its end")
    text = None if body.text is None else finding_text(body.text)
    a, b, data = await finding_place(s, body.start_s, body.end_s) if body.start_s is not None else (None, None, None)
    await q_one("UPDATE findings SET text = coalesce(%s, text), start_idx = coalesce(%s, start_idx), end_idx = coalesce(%s, end_idx), "
                "data = coalesce(%s, data), updated_at = now() WHERE id = %s RETURNING id", (text, a, b, data, fid))
    return await findings_of(s)


@app.delete("/api/sessions/{sid}/findings/{fid:int}")
async def delete_finding(sid: int, fid: int, request: Request):
    people_only(request, PEOPLE_FIND)
    s = await get_session(sid)
    if not await q_one("DELETE FROM findings WHERE id = %s AND session_id = %s AND hides IS NULL RETURNING id", (fid, sid)):
        raise HTTPException(404, "no such finding in this session")
    return await findings_of(s)


@app.put("/api/sessions/{sid}/findings/hidden")
async def hide_finding(sid: int, body: FindingHide, request: Request):
    """Hide a finding of the app in this session, or show it again."""
    people_only(request, PEOPLE_FIND)
    s = await get_session(sid)
    if not body.hidden:
        await q_one("DELETE FROM findings WHERE session_id = %s AND hides = %s RETURNING id", (sid, body.key))
    else:
        now = await findings_of(s)
        if not any(f["key"] == body.key and f["kind"] != "own" for f in (*now["findings"], *now["hidden"])):
            raise HTTPException(404, "the app has no such finding in this session")
        await q_one("INSERT INTO findings (session_id, hides) VALUES (%s, %s) ON CONFLICT DO NOTHING RETURNING id", (sid, body.key))
    return await findings_of(s)


def sensor_at(s: dict) -> str | None:
    """A part's place as the named bus messages write it ("m:0x44", "port 2:0x10", "spi")."""
    if s.get("bus") == "i2c" and s.get("address") is not None:  # a level shifter has none
        return f"m:0x{s['address']:02X}" if s.get("port") is None else f"port {s['port']}:0x{s['address']:02X}"
    return "spi" if s.get("bus") == "spi" else None


async def sensors_seen(rev: dict) -> dict | None:
    """Which of the revision's bus parts answered in the last minutes of its newest recording with decoded I2C/SPI,
    and their last readings: per part id {state: answered | no_answer | not_seen, values?}. None without a bus module
    or such a recording."""
    mods, kinds = await bus_sources()
    kinds = [k for k in kinds if k in ("i2c", "spi")]  # not a UART pin's frames
    if not kinds or not any(sensor_at(x) for x in rev["sensors"]):
        return None
    r = await q_one("SELECT s.id FROM sessions s WHERE s.revision_id = %s AND EXISTS (SELECT 1 FROM event_counts c WHERE "
                    "c.session_id = s.id AND c.kind = ANY(%s) AND c.n > 0) ORDER BY s.id DESC LIMIT 1", (rev["id"], kinds))
    if r is None:
        return None
    s = await get_session(r["id"])
    got = await session_bus_named(r["id"], start_s=max(0.0, s["duration_s"] - 300), end_s=None, chip=None, fold=False, limit=5000)
    msgs = got["messages"]
    out = {}
    for part in rev["sensors"]:
        at = sensor_at(part)
        if at is None:
            continue
        mine = [m for m in msgs if m["at"] == at or (part.get("port") is not None and m["at"] == f"port ?:0x{part['address']:02X}")]
        ok = [m for m in mine if not m.get("nack") and m.get("answered", True)]
        vals = next((m["values"] for m in reversed(ok) if m.get("values")), None)
        out[part["id"]] = {"state": "answered" if ok else "no_answer" if mine else "not_seen", **({"values": vals} if vals else {})}
    return {"session": {"id": s["id"], "name": s["name"], "controller": s.get("controller_name")}, "parts": out}


# settings ---------------------------------------------------------------------------------------------------
class SettingIn(BaseModel):
    value: dict | list | str | int | float | bool | None


@app.get("/api/settings/{key}")
async def get_setting(key: str):
    r = await q_one("SELECT value FROM settings WHERE key = %s", (key,))
    return None if r is None else r["value"]


# Settings with their own endpoints (validated, pushed to capture / the MCP server).
OWN_ENDPOINT = {"backup": "/api/backups/settings", "backup_target": "/api/backups/share", "install": "/api/backups/share", "bench": "/api/bench", "clips": "/api/bench/wiring/moved", "capture": "/api/measurement", "mcp": "/api/mcp", "flash": "/api/flash/boards/{id}/token",
                "streams": "/api/projects/{id} (streams)", "instruments": "/api/setup"}


@app.put("/api/settings/{key}")
async def put_setting(key: str, body: SettingIn):
    if key in OWN_ENDPOINT:
        raise HTTPException(409, f"use {OWN_ENDPOINT[key]} for '{key}'")
    return await save_setting(key, body.value)


async def save_setting(key: str, value) -> dict:
    r = await q_one("INSERT INTO settings (key, value) VALUES (%s, %s) ON CONFLICT (key) "
                    "DO UPDATE SET value = EXCLUDED.value, updated_at = now() RETURNING value",
                    (key, Jsonb(value)))
    return r["value"]


async def get_setting_value(key: str):
    r = await q_one("SELECT value FROM settings WHERE key = %s", (key,))
    return None if r is None else r["value"]


# settings page: measurement, storage, agents ----------------------------------------------------------------
class MeasurementIn(BaseModel):
    idle_power_off_s: int | None = Field(None, ge=0, le=86400)
    spike_filter: bool | None = None
    auto_stream: bool | None = None  # start measuring when the PPK2 connects
    min_free_gb: float | None = Field(None, ge=1, le=10000)  # stop writing raw data below this much free disk
    raw_mantissa_bits: int | None = Field(None, ge=8, le=23)  # raw precision of new recordings; 23 = lossless
    flash_when_asleep: str | None = Field(None, pattern="^(wait|always|cycle)$")
    flash_wake_wait_s: float | None = Field(None, ge=5, le=3600)


@app.get("/api/measurement")
async def get_measurement():
    """Capture settings (changeable here, the voltage limit only through PUT /api/measurement/max-voltage), and the
    ones fixed in .env."""
    s = await capture_get("/settings")
    if s is None:
        raise HTTPException(502, "capture service unreachable")
    return s


@app.put("/api/measurement")
async def put_measurement(body: MeasurementIn):
    """Apply in capture now, and keep them (capture loads them again when it starts)."""
    return await apply_capture_settings(body.model_dump(exclude_none=True))


class MaxVoltageIn(BaseModel):
    max_voltage_mv: int = Field(ge=800, le=5000)  # the PPK2 goes to 5 V


@app.put("/api/measurement/max-voltage")
async def put_max_voltage(body: MaxVoltageIn, request: Request):
    """The tracker's voltage limit: nothing goes above it, whatever a device says. Set in the web UI (which asks
    for a confirmation first), never by an agent: the MCP server's requests are refused here, also if its own
    allow list ever let this through. A board powered above a lower limit is switched off."""
    if request.headers.get("x-pst-client") == "mcp":
        raise HTTPException(403, "the voltage limit is changed in the web UI only, not by agents")
    return await apply_capture_settings({"max_voltage_mv": body.max_voltage_mv})


async def apply_capture_settings(change: dict) -> dict:
    try:
        r = await capture.put("/settings", json=change)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"capture service unreachable: {e}") from e
    if r.status_code != 200:
        raise HTTPException(r.status_code, r.text)
    await save_setting("capture", {**(await get_setting_value("capture") or {}), **change})
    return r.json()


@app.get("/api/storage")
async def storage():
    """Disk space, database size and raw data per session (largest first)."""
    du = shutil.disk_usage(DATA_DIR)
    db = await q_one("SELECT pg_database_size(current_database()) AS bytes")
    rows = await q_all("""
        SELECT s.id, s.name, s.kind, s.status, s.started_at, s.n_samples * s.sample_period_s AS duration_s,
               coalesce(sum(r.bytes), 0)::bigint AS raw_bytes, count(r.session_id) AS raw_files,
               s.config ? 'archived' AS archived, coalesce(s.config -> 'archived' -> 'only_1s' = 'true'::jsonb, false) AS only_1s,
               coalesce(sum(r.n_samples), 0)::bigint * s.sample_period_s AS raw_seconds,
               array_remove(array_agg(DISTINCT r.kind), NULL) AS raw_kinds
        FROM sessions s LEFT JOIN raw_segments r ON r.session_id = s.id
        GROUP BY s.id ORDER BY raw_bytes DESC, s.id DESC""")
    here = [r for r in rows if not r["archived"]]
    gone = [r for r in rows if r["archived"]]
    cap = await capture_get("/settings")
    return {
        "disk": {"total_bytes": du.total, "free_bytes": du.free, "used_bytes": du.used},
        "database_bytes": db["bytes"] if db else None,
        "raw_bytes": sum(r["raw_bytes"] for r in here),  # on this computer: an archived one's are on the share
        "archived": {"recordings": len(gone), "bytes": sum(r["raw_bytes"] for r in gone),
                     "only_1s": sum(1 for r in gone if r["only_1s"]), "on": await archiver.enabled()},
        "min_free_gb": (cap or {}).get("min_free_gb"),
        "removing": await removal.waiting(),  # deleted sessions whose data isn't all gone yet
        "sessions": rows,
    }


async def mcp_settings() -> dict:
    """{lan, hardware, library, delete, tokens: [{id, name, token, created}]}. An older single "token" becomes the token "default"."""
    m = {"lan": False, "hardware": False, "library": False, "delete": False, **(await get_setting_value("mcp") or {})}
    tokens = m.get("tokens")
    if tokens is None:
        tokens = [{"id": 1, "name": "default", "token": m["token"], "created": None}] if m.get("token") else []
    m.pop("token", None)
    return {**m, "tokens": tokens}


async def save_mcp(m: dict) -> None:
    await save_setting("mcp", {"lan": m["lan"], "hardware": m["hardware"], "library": m.get("library", False),
                               "delete": m.get("delete", False), "tokens": m["tokens"]})


def new_token(tokens: list[dict], name: str) -> dict:
    t = {"id": max((x["id"] for x in tokens), default=0) + 1, "name": name, "token": secrets.token_urlsafe(32),
         "created": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    tokens.append(t)
    return t


async def seed_mcp() -> None:
    """Once: MCP access over the LAN from MCP_TOKEN in .env (later changed in Settings → Agents)."""
    if await get_setting_value("mcp") is None:
        token = os.environ.get("MCP_TOKEN") or None
        await save_setting("mcp", {"lan": bool(token), "hardware": False,
                                   "tokens": [{"id": 1, "name": "default", "token": token, "created": None}] if token else []})


async def mcp_health() -> dict:
    try:
        async with httpx.AsyncClient(timeout=3) as c:
            r = await c.get(f"{MCP_URL}/health")
        if r.status_code == 200:
            return {"up": True, **r.json()}
        return {"up": False, "error": f"status {r.status_code}"}
    except httpx.HTTPError as e:
        return {"up": False, "error": str(e) or type(e).__name__}


@app.get("/api/mcp/auth")
async def mcp_auth():
    """For the MCP server's LAN gate: LAN on/off, hardware and deleting sessions on/off, and the named tokens.
    (Anyone who can open the web UI can see this, like the rest of Settings.)"""
    m = await mcp_settings()
    return {"lan": m["lan"], "hardware": m["hardware"], "delete": m["delete"], "tokens": [{"name": t["name"], "token": t["token"]} for t in m["tokens"]]}


@app.get("/api/mcp")
async def mcp_status():
    return {**await mcp_settings(), "server": await mcp_health()}


class McpIn(BaseModel):
    lan: bool | None = None
    hardware: bool | None = None
    library: bool | None = None  # agents may edit the sensor library and boards' chip lists
    delete: bool | None = None  # agents may ask to delete recorded sessions; a person says yes each time


@app.put("/api/mcp")
async def mcp_set(body: McpIn, request: Request):
    """LAN access (with tokens) and what agents may do; each only when given. People only."""
    people_only(request, "agents don't change what agents may do")
    m = await mcp_settings()
    if body.lan is not None:
        m["lan"] = body.lan
    if body.hardware is not None:
        m["hardware"] = body.hardware
    if body.library is not None:
        m["library"] = body.library
    if body.delete is not None:
        m["delete"] = body.delete
    if m["lan"] and not m["tokens"]:
        new_token(m["tokens"], "default")
    await save_mcp(m)
    if not m["hardware"]:
        agent_access.revoke()  # switched off: every session's allow ends now
    if not m["delete"]:
        deletions.cancel()
    return await mcp_status()


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)


@app.post("/api/mcp/tokens")
async def mcp_add_token(body: TokenIn):
    """A new named token for one machine or agent (e.g. "laptop")."""
    m = await mcp_settings()
    name = body.name.strip()
    if any(t["name"].lower() == name.lower() for t in m["tokens"]):
        raise HTTPException(409, f"there's already a token called '{name}'")
    new_token(m["tokens"], name)
    await save_mcp(m)
    return await mcp_status()


@app.post("/api/mcp/tokens/{tid:int}/renew")
async def mcp_renew_token(tid: int):
    """A new value for one token: the machines using it need the new one; the old one stops working within seconds."""
    m = await mcp_settings()
    t = next((t for t in m["tokens"] if t["id"] == tid), None)
    if t is None:
        raise HTTPException(404, "no such token")
    t["token"] = secrets.token_urlsafe(32)
    t["created"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    await save_mcp(m)
    return await mcp_status()


@app.delete("/api/mcp/tokens/{tid:int}")
async def mcp_delete_token(tid: int):
    m = await mcp_settings()
    m["tokens"] = [t for t in m["tokens"] if t["id"] != tid]
    await save_mcp(m)
    return await mcp_status()


# hardware control by agents (MCP) ---------------------------------------------------------------------------
# The MCP server asks here before each hardware call; a person answers in the web UI. See agents.py.
agent_access = AgentAccess()


class AgentAskIn(BaseModel):
    session: str = Field(min_length=8, max_length=128)
    client: str = Field("", max_length=200)
    host: str = Field("", max_length=200)
    via: str = Field("local", pattern="^(local|lan)$")
    tool: str = Field(min_length=1, max_length=60)
    args: dict = {}


class AnswerIn(BaseModel):
    allow: bool


class RevokeIn(BaseModel):
    session: str | None = None


class AgentActionIn(BaseModel):
    session: str = Field(max_length=128)
    client: str = Field("", max_length=200)
    host: str = Field("", max_length=200)
    tool: str = Field(max_length=60)
    args: dict = {}
    result: str = Field(pattern="^(ok|error|denied)$")
    detail: str | None = Field(None, max_length=2000)


@app.get("/api/agents")
async def agents_state():
    """For the web UI: is hardware control on, requests waiting for an answer (to control the hardware, to delete
    sessions), agent sessions that are allowed."""
    m = await mcp_settings()
    return {"hardware": m["hardware"], "lan": m["lan"], **agent_access.state(), "deletions": deletions.pending()}


@app.post("/api/agents/requests")
async def agent_ask(body: AgentAskIn):
    """From the MCP server, before a hardware call: allowed, denied, or pending (a person decides in the web UI)."""
    if not (await mcp_settings())["hardware"]:
        raise HTTPException(403, "hardware control by agents is off (Settings → Agents)")
    return agent_access.ask(body.session, body.client, body.host, body.via, body.tool, body.args)


@app.get("/api/agents/requests/{rid:int}")
async def agent_request(rid: int):
    r = agent_access.request(rid)
    if r is None:
        raise HTTPException(404, "no such request")
    return r


@app.post("/api/agents/requests/{rid:int}/answer")
async def agent_answer(rid: int, body: AnswerIn, request: Request):
    """From the web UI: allow this agent session to control the hardware, or deny it."""
    people_only(request, "a person answers this in the web UI")
    if body.allow and not (await mcp_settings())["hardware"]:
        raise HTTPException(409, "hardware control by agents is off")
    try:
        return agent_access.answer(rid, body.allow)
    except KeyError:
        raise HTTPException(404, "no such request") from None
    except ValueError as e:
        raise HTTPException(409, str(e)) from None


@app.post("/api/agents/revoke")
async def agent_revoke(body: RevokeIn):
    """End one session's allow (session) or all of them (no session)."""
    return {"revoked": agent_access.revoke(body.session)}


@app.post("/api/agents/actions")
async def agent_action(body: AgentActionIn):
    """From the MCP server: what an agent did (or tried), for the log in Settings → Agents."""
    await log_agent_action(body)
    return {"ok": True}


async def log_agent_action(body: AgentActionIn) -> None:
    await q_all("INSERT INTO agent_actions (session, client, host, tool, args, result, detail) VALUES (%s, %s, %s, %s, %s, %s, %s) "
                "RETURNING id", (body.session, body.client, body.host, body.tool, Jsonb(body.args), body.result, body.detail))


@app.get("/api/agents/actions")
async def agent_actions(limit: int = Query(50, ge=1, le=500)):
    return await q_all("SELECT id, at, session, client, host, tool, args, result, detail FROM agent_actions ORDER BY at DESC LIMIT %s", (limit,))


# deleting recorded sessions, asked by an agent ---------------------------------------------------------------
# The MCP server only asks. The web UI shows what would go, by name, and a person says yes or no, every time; the api
# then deletes exactly that list.
deletions = Deletions()


class DeletionIn(BaseModel):
    session: str = Field(min_length=8, max_length=128)
    client: str = Field("", max_length=200)
    host: str = Field("", max_length=200)
    via: str = Field("local", pattern="^(local|lan)$")
    session_ids: list[int] = Field(min_length=1, max_length=50)


RECORDING_NOW = "it's still recording: stop it first"


def folder_bytes(sid: int) -> int:
    """What a session's files take on this computer (an archived one's are on the share)."""
    n = 0
    for f in (DATA_DIR / "sessions" / str(sid)).rglob("*"):
        try:
            if f.is_file():
                n += f.stat().st_size
        except OSError:  # gone meanwhile
            pass
    return n


@app.post("/api/agents/deletions")
async def deletion_ask(body: DeletionIn):
    """From the MCP server: an agent wants these sessions gone. Pending until a person answers in the web UI. One that
    records or doesn't exist is refused here and isn't part of the question; 409 when that leaves none."""
    if not (await mcp_settings())["delete"]:
        raise HTTPException(403, "deleting sessions by agents is off (Settings → Agents)")
    ids = list(dict.fromkeys(body.session_ids))
    rows = await q_all("""
        SELECT s.id, s.name, s.status, s.started_at, s.n_samples * s.sample_period_s AS duration_s, s.project_id, p.name AS project,
               coalesce(p.scratch, false) AS scratch, coalesce(s.config -> 'keep' = 'true'::jsonb, false) AS kept,
               s.config ? 'archived' AS archived
        FROM sessions s LEFT JOIN projects p ON p.id = s.project_id WHERE s.id = ANY(%s)""", (ids,))
    by_id = {r["id"]: r for r in rows}
    go, refused = [], []
    for sid in ids:
        r = by_id.get(sid)
        if r is None:
            refused.append({"id": sid, "name": None, "why": "no such session"})
        elif r["status"] == "running":
            refused.append({"id": sid, "name": r["name"], "why": RECORDING_NOW})
        else:
            go.append({k: r[k] for k in ("id", "name", "duration_s", "project_id", "project", "scratch", "kept", "archived")}
                      | {"started_at": r["started_at"].isoformat(), "bytes": await asyncio.to_thread(folder_bytes, sid)})
    if not go:
        raise HTTPException(409, "none of these can be deleted: " + "; ".join(
            f"#{x['id']}{' ' + x['name'] if x['name'] else ''}: {x['why']}" for x in refused))
    try:
        return deletions.ask(body.session, body.client, body.host, body.via, go, refused).to_dict()
    except ValueError as e:
        raise HTTPException(409, str(e)) from None


@app.get("/api/agents/deletions/{did:int}")
async def deletion_get(did: int):
    """The answer, and once it's yes what was deleted; removing: how many of those still have data being removed."""
    try:
        d = deletions.get(did)
    except KeyError:
        raise HTTPException(404, "no such request") from None
    left = await q_one("SELECT count(*) AS n FROM removed_sessions WHERE session_id = ANY(%s)", ([x["id"] for x in d.deleted],))
    return d.to_dict() | {"removing": left["n"]}


@app.post("/api/agents/deletions/{did:int}/answer")
async def deletion_answer(did: int, body: AnswerIn, request: Request):
    """From the web UI: delete exactly these sessions, or keep them all."""
    people_only(request, "a person answers this in the web UI")
    if body.allow and not (await mcp_settings())["delete"]:
        raise HTTPException(409, "deleting sessions by agents is off")
    try:
        d = deletions.answer(did, body.allow)
    except KeyError:
        raise HTTPException(404, "no such request") from None
    except ValueError as e:
        raise HTTPException(409, str(e)) from None
    result, detail = "denied", f"kept: {named(d.sessions)}"
    if body.allow:
        try:
            for s in d.sessions:
                now = await q_one("SELECT status FROM sessions WHERE id = %s", (s["id"],))
                if now is None or now["status"] == "running":  # changed while the question was open
                    d.refused.append({"id": s["id"], "name": s["name"], "why": RECORDING_NOW if now else "already gone"})
                    continue
                size = await asyncio.to_thread(folder_bytes, s["id"])
                await remove_session(s["id"])
                d.deleted.append({"id": s["id"], "name": s["name"], "bytes": size})
        finally:  # whatever happened: the agent hears what did go
            d.status = "done"
        result = "ok" if d.deleted else "error"
        detail = f"deleted {named(d.deleted)}: {sum(x['bytes'] for x in d.deleted) / 1e6:.0f} MB of files" if d.deleted else "none could be deleted"
    await log_agent_action(AgentActionIn(session=d.session, client=d.client, host=d.host, tool="delete_sessions",
                                         args={"session_ids": [s["id"] for s in d.sessions]}, result=result, detail=detail[:2000]))
    return d.to_dict()


def named(sessions: list[dict]) -> str:
    return ", ".join(f"#{s['id']} {s['name']}" for s in sessions)


# capture pass-through (device control, session start/stop) ------------------------------------------------
@app.post("/api/sessions")
async def start_session(request: Request):
    """Start via the capture service, then link the board on the bench (project, revision, controller, and in
    config.bench what applied, in config.firmware what the tracker last flashed on it)."""
    body = await request.json()
    no_restore_running()
    b = await need_bench()
    body["buses"] = await recorded_buses()
    try:
        r = await capture.post("/sessions", json=body)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"capture service unreachable: {e}") from e
    if r.status_code == 200:
        sid = ((r.json() or {}).get("session") or {}).get("id")
        if sid is not None:
            await link_session(sid, b)
    return Response(r.content, r.status_code, media_type=r.headers.get("content-type"))


async def recorded_buses() -> list[dict]:
    """buses_decoded(), or none when that can't be told: it must never keep a recording from starting."""
    try:
        return await buses_decoded()
    except Exception as e:
        log.warning("could not tell which buses are stored with a recording: %s", e)
        return []


async def buses_decoded() -> list[dict]:
    """The buses that are stored with a recording started now: [{id, label}]. A bus a module on this bench decodes: its
    pins are wired, and it decodes in recordings (the module's `record` setting); its UART pin when that's used as one."""
    out = []
    uses = await resolved_streams()
    for m in await module_api.instruments():
        buses = [p for p in m["provides"] if p["kind"] == "bus"]
        if not m["on_bench"] or not buses:
            continue
        a = await module_api.about(m["id"])
        if a["values"].get("enabled") is False:
            continue
        for p in buses:
            if p["id"] == "uart":
                on = any(v["use"] == "bus" and modules.wiring_of(a, sid.split(":", 1)[1])
                         for sid, v in uses.items() if sid.startswith(f"{m['id']}:"))
            else:
                on = len(modules.wiring_of(a, p["id"])) > 1 and a["values"].get("record") != "off"
            if on:
                out.append({"id": f"{m['id']}:{p['id']}", "label": p["label"]})
    return out


@app.get("/api/record/signals")
async def record_signals():
    """What a recording started now would store: {meter: ready | offline | none, signals, recorded (in words)}. Without a
    meter that's ready there's no current in it; a bench that has one (offline) has to ask for that (without_current)."""
    st = await capture_get("/status")
    if st is None:
        raise HTTPException(502, "capture service unreachable")
    m = st.get("meter")
    sig = [{"kind": "current", "id": m["id"], "label": m["label"]}] if m and m["connected"] else []
    logs = [x for x in (st.get("sources") or {}).values() if x["use"] in ("main", "extra")]
    sig += [{"kind": "serial", "id": x["id"], "label": x["label"]} for x in sorted(logs, key=lambda x: x["use"] != "main")]
    sig += [{"kind": "bus", **b} for b in await recorded_buses()]
    return {"meter": "none" if not m else "ready" if m["connected"] else "offline", "signals": sig, "recorded": words(sig)}


LIVE_LINES = 5000  # of the main log, for the live phases


@app.get("/api/live/cycles")
async def live_cycles():
    """The phases and cycles in the live buffer (the last minutes), from the main log and the bench project's phase
    rules, in stream seconds (timeline index x 10 µs): what Live shows without current. The last cycle isn't closed: it
    goes on. last_cycle_s: how long the newest finished one took; lines_per_min: log lines in the last minute."""
    st = await capture_get("/status")
    if st is None:
        raise HTTPException(502, "capture service unreachable")
    main, buf = st.get("main_log"), st["buffer"]
    total = ((st.get("sources") or {}).get(main) or {}).get("lines") or 0
    got = await capture_get(f"/sources/{main}/lines", after_seq=max(-1, total - 1 - LIVE_LINES), limit=LIVE_LINES) if total else []
    lines = [(x["sample_idx"] * SAMPLE_PERIOD_S, x["text"]) for x in got or []
             if x["sample_idx"] is not None and x["sample_idx"] >= buf["start_idx"] and not x.get("gap")]
    end = buf["end_idx"] * SAMPLE_PERIOD_S
    b = await active_bench()
    prof = await q_one(f"{PROFILES} WHERE f.id = %s", (b["settings"]["profile_id"],)) if b else None
    rules = prof["rules"] if prof else []
    cycles = find_cycles(sorted(lines), rules, end, compile_wake(prof["wake_pattern"])) if prof else []
    closed = [c for c in cycles if c.closed]
    return {"profile": {"id": prof["id"], "name": prof["name"]} if prof else None,
            "rules": [{"name": r["name"], "color": r["color"]} for r in rules],
            "cycles": [{"t": c.t, "end_t": c.end_t, "closed": c.closed, "wake": c.wake,
                        "phases": [[p.rule, p.t, p.end_t] for p in c.phases]} for c in cycles],
            "last_cycle_s": closed[-1].end_t - closed[-1].t if closed else None,
            "lines_per_min": sum(1 for t, _ in lines if t >= end - 60), "end_s": end}


NO_BENCH = ("nothing is on the bench: put a board on the bench first, one of a project's controllers, or a board in "
            "Scratch for a quick test, so the session knows its project")


async def need_bench() -> dict:
    """Recording needs a board on the bench: a session always knows its project (Scratch for a quick test)."""
    b = await active_bench()
    if b is None:
        raise HTTPException(409, NO_BENCH)
    return b


async def wiring_now() -> dict | None:
    """The bench's wiring and what the check of it says (modules.py), or None: it must never keep a recording from starting."""
    try:
        return await module_api.wiring()
    except Exception as e:
        log.warning("could not tell how the bench is wired: %s", e)
        return None


async def wiring_changed(channels: list[dict]) -> None:
    """A channel reads another signal now: a recording that runs keeps what it started with, and the moment it changed."""
    try:
        s = ((await capture_get("/status")) or {}).get("session") or {}
        if s.get("active"):
            await q_all("UPDATE sessions SET config = jsonb_set(config, '{bench,wiring,changes}', "
                        "coalesce(config #> '{bench,wiring,changes}', '[]') || %s) "
                        "WHERE id = %s AND config #> '{bench,wiring}' IS NOT NULL RETURNING id",
                        (Jsonb([{"t": time.time(), "channels": channels}]), s["session"]["id"]))
    except Exception as e:  # the setting itself is changed
        log.warning("could not store the new wiring with the recording: %s", e)


async def bench_wiring(w: dict | None, b: dict | None, store: bool = True, moved: bool = False) -> dict:
    """The clip list for the board on the bench (pins.clip_list) from the bench's wiring w (wiring_now()). Where each
    signal's clip sits is remembered (settings `clips`), so a board or map that puts it elsewhere says "move" until
    "Moved" (moved) or the bus decodes."""
    pmap, where, layout = None, None, True
    if b and not b["project"]["scratch"]:
        r = await q_one("SELECT pins FROM revisions WHERE id = %s", (b["revision"]["id"],))
        pmap, where = (r or {}).get("pins") or {}, b["revision"]["name"]
        layout = b["controller"]["type"]["kind"] in ("board", "generic")
    if not w:
        return {"analyzer": False, "board": b["label"] if b else None, "revision": where, "clips": [], "ground": None,
                "moves": [], "checks": [], "check": {}}
    positions = await get_setting_value(CLIPS_KEY) or {}
    if moved:
        done = pin_map.moved(pin_map.clip_list(w["channels"], w.get("check"), pmap, where, positions, time.time(), layout))
        positions = done
        await save_setting(CLIPS_KEY, done)
    out = pin_map.clip_list(w["channels"], w.get("check"), pmap, where, positions, time.time(), layout)
    if store and out["positions"] != positions:
        await save_setting(CLIPS_KEY, out["positions"])
    del out["positions"]
    return {"analyzer": True, "board": b["label"] if b else None, "revision": where, **out, "check": w.get("check") or {}}


CLIPS_KEY = "clips"  # where each signal's clip was last known to sit: {at: {signal: "D4"}, seen: {signal: t}}


@app.get("/api/bench/wiring")
async def get_bench_wiring():
    """The clip list for the board on the bench: per channel of the logic analyzer (its own settings; they never move to
    a project) the signal it reads, where its clip goes (the revision's outside point for that signal when there is
    one, else the pin), what the check of the wires says it reads, and which clips to move since the last board or map;
    plus the bench checks (a channel whose signal the revision lacks, swapped or unreadable wires). Nothing is blocked."""
    return await bench_wiring(await wiring_now(), await active_bench())


@app.post("/api/bench/wiring/moved")
async def bench_clips_moved():
    """The clips were moved where the list says: no more "move" for them."""
    return await bench_wiring(await wiring_now(), await active_bench(), moved=True)


async def link_session(sid: int, b: dict) -> None:
    """A new session belongs to the board on the bench: its project, revision and controller (its phase rules come
    from there), in config.bench what applied (and in its wiring, how the bench is wired, where each clip went and
    whether that looked right) and in config.firmware what the tracker last flashed on it."""
    w = await wiring_now()
    if w:
        try:
            cl = await bench_wiring(w, b, store=False)
            w = {**w, "clips": [{k: c[k] for k in ("channel", "signal", "at")} for c in cl["clips"]]}
        except Exception as e:  # never keeps a recording from starting
            log.warning("could not work out the clip list: %s", e)
    await q_all("UPDATE sessions SET project_id = %s, revision_id = %s, controller_id = %s, config = config || %s "
                "WHERE id = %s RETURNING id",
                (b["project"]["id"], b["revision"]["id"], b["controller"]["id"],
                 Jsonb({"bench": bench_snapshot(b) | ({"wiring": w} if w else {}), "firmware": b["controller"]["firmware"]}), sid))


@app.post("/api/device/sessions/save-buffer")
async def save_buffer(request: Request):
    """Keep a piece of the live buffer as a session (capture's save-buffer), linked to the board on the bench like a
    recording; refused with nothing on the bench."""
    no_restore_running()
    b = await need_bench()
    try:
        r = await capture.post("/sessions/save-buffer", json=await request.json())
    except httpx.HTTPError as e:
        raise HTTPException(502, f"capture service unreachable: {e}") from e
    if r.status_code == 200 and (sid := (r.json() or {}).get("saved")) is not None:
        await link_session(sid, b)
    return Response(r.content, r.status_code, media_type=r.headers.get("content-type"))


@app.post("/api/sessions/stop")
async def stop_session(request: Request):
    return await forward(request, "/sessions/stop")


@app.api_route("/api/device/{path:path}", methods=["GET", "POST", "PUT"])
async def device(path: str, request: Request):
    """Everything the capture service offers: status, instruments, power, meter/*, sources/*, usb/*, buffer/*, sessions/current.
    Flashing only through /api/flash, which checks the token."""
    if path.startswith("flash") and request.method != "GET":
        raise HTTPException(403, "flash through /api/flash")
    if path.startswith("sessions") and request.method != "GET":
        raise HTTPException(403, "record through /api/sessions (it links the session to the board on the bench)")
    if path.startswith("setup") and request.method != "GET":
        raise HTTPException(403, "the instruments are set up through /api/setup")
    if path == "streams":
        raise HTTPException(409, "the stream uses are set on the bench board's project, revision or controller (/api/projects)")
    if path.startswith("modules/") and request.method != "GET":
        raise HTTPException(403, "modules send through /api/modules")
    return await forward(request, "/" + path)


# firmware flashing (uploads from PlatformIO) --------------------------------------------------------------
# Each board (a project's controller) has its own upload token, which is also its Arduino OTA password: the token
# says which board an upload is for. Its chip is checked against the board's MCU (capture does that), and an upload
# for a board that isn't on the bench waits for the switch-the-bench question (capture's waiting_bench): answered in
# the web UI or the upload script (custom_tracker_switch_bench = ask), or ahead of time (yes / no). The api does the
# switch, never MCP. A retired revision's tokens don't work.
SWITCH_BENCH = ("yes", "no", "ask")
WATCH_S = 1.0  # how often an upload's watcher looks at its job
AUTO_RETRY_S = 5.0  # switch_bench = yes and the switch was refused (e.g. a recording started): try again after


async def board_tokens() -> list[tuple[str, int]]:
    """[(upload token, controller id)] of every board whose revision isn't retired."""
    rows = await q_all("SELECT c.id, c.upload_token FROM controllers c JOIN revisions r ON r.id = c.revision_id "
                       "WHERE r.status <> 'retired' ORDER BY c.id")
    return [(r["upload_token"], r["id"]) for r in rows if r["upload_token"]]


def token_board(tokens: list[tuple[str, int]], given: str) -> int | None:
    """The board whose token this is (compared in constant time against every one)."""
    found = None
    for token, cid in tokens:
        if secrets.compare_digest(given.encode(), token.encode()) and found is None:
            found = cid
    return found


async def check_flash_token(request: Request) -> int:
    """The board an upload is for, by its token (Authorization: Bearer <the board's upload token>)."""
    given = request.headers.get("authorization", "")
    cid = token_board(await board_tokens(), given[7:]) if given.startswith("Bearer ") else None
    if cid is None:
        raise HTTPException(401, "upload token missing or wrong: each board has its own (Projects › the project › "
                                 "Controllers, or Settings › Firmware upload); Authorization: Bearer <token>")
    return cid


def mcu_chip(mcu: str | None) -> str:
    """The chip name the flash backends use for a library MCU ("ESP32-C6" → "esp32c6", "RP2040" → "rp2040")."""
    return re.sub(r"[^a-z0-9]", "", (mcu or "").lower())


def board_info(b: dict) -> dict:
    """What capture gets to know about the board an upload is for (it checks the upload's chip against it)."""
    t = b["controller"]["type"]
    return {"controller_id": b["controller"]["id"], "label": b["label"], "name": b["controller"]["name"],
            "mcu": t["mcu"], "family": t["flash_family"], "chip": mcu_chip(t["mcu"]) if t["flash_family"] else ""}


async def start_flash(body: dict, cid: int, switch: str = "ask") -> httpx.Response:
    """Hand an upload for board cid to capture: with the board it's for, and, when that's not the board on the
    bench, the bench question (switch: yes | ask; no = refused here). Then watch it (watch_flash)."""
    if switch not in SWITCH_BENCH:
        raise HTTPException(422, "switch_bench must be yes, no or ask")
    b = await bench_of(cid)
    if b is None:
        raise HTTPException(401, "this upload token's board is gone")
    if b["revision"]["status"] == "retired":
        raise HTTPException(409, f"{b['revision']['name']} is retired: its boards' upload tokens don't work")
    now = await bench_id()
    body = {**body, "board": board_info(b), "bench": None}
    if now != cid:
        cur = await bench_of(now)
        if switch == "no":
            raise HTTPException(409, f"this upload is for {b['label']}, but the bench has {cur['label'] if cur else 'no board'}: "
                                     "put it on the bench and upload again (custom_tracker_switch_bench = no)")
        body["bench"] = {"switch": switch, "from": cur["label"] if cur else None}
    try:
        r = await capture.post("/flash", json=body, timeout=60)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"capture service unreachable: {e}") from e
    if r.status_code == 200:
        task = asyncio.create_task(watch_flash(r.json()["id"], cid))
        watchers.add(task)
        task.add_done_callback(watchers.discard)
    return r


watchers: set[asyncio.Task] = set()


async def watch_flash(job_id: int, cid: int) -> None:
    """Follow an upload until it ends: switch the bench when it waits for that and the upload said yes, and store
    what was flashed on the board once it's done (the controller's last firmware)."""
    next_try = 0.0
    while True:
        await asyncio.sleep(WATCH_S)
        try:
            r = await capture.get(f"/flash/{job_id}", params={"after": 1 << 30})
        except httpx.HTTPError:
            continue
        if r.status_code == 404:
            return  # capture restarted: the job is gone
        j = r.json()
        q = j.get("question") or {}
        if j["status"] == "waiting_bench" and q.get("auto") and time.monotonic() >= next_try:
            try:
                await switch_bench_for(j)
            except HTTPException as e:
                log.warning("upload %d: can't switch the bench yet: %s", job_id, e.detail)
                next_try = time.monotonic() + AUTO_RETRY_S
        if j["status"] in ("done", "failed", "cancelled"):
            if j["status"] == "done":
                await save_firmware(cid, j)
            return


async def save_firmware(cid: int, job: dict) -> None:
    m = job.get("meta") or {}
    fw = {**{k: m.get(k) for k in ("project", "env", "version", "git", "source", "host")},
          "at": datetime.fromtimestamp(job.get("finished") or time.time(), timezone.utc).isoformat(),
          "chip": job.get("chip") or None, "mac": job.get("mac"), "job": job["id"]}
    await q_all("UPDATE controllers SET firmware = %s WHERE id = %s RETURNING id", (Jsonb(fw), cid))


async def switch_bench_for(job: dict) -> dict:
    """Put the board an upload waits for on the bench (as the bench menu does: a powered board is switched off
    first; not while recording), then tell capture to go on."""
    if job.get("status") != "waiting_bench":
        raise HTTPException(409, "this upload isn't waiting for the bench")
    cid = (job.get("board") or {}).get("controller_id")
    if await recording():
        raise HTTPException(409, "a session is recording: stop it before the bench can change")
    if await bench_id() != cid:
        b = await bench_of(cid)
        if b is None:
            raise HTTPException(404, "the board this upload is for is gone")
        if b["revision"]["status"] == "retired":
            raise HTTPException(409, f"{b['revision']['name']} is retired: its boards can't go on the bench")
        st = await capture_get("/status")
        if ((st or {}).get("power") or {}).get("on"):
            try:
                r = await capture.post("/power", json={"on": False, "by": "flash"})
            except httpx.HTTPError as e:
                raise HTTPException(502, f"capture service unreachable: {e}") from e
            if r.status_code != 200:  # still powered: the next board may not take its voltage
                raise HTTPException(r.status_code, r.text)
        await push_bench(b)
    try:
        r = await capture.post(f"/flash/{job['id']}/answer", json={"choice": "switch"})
    except httpx.HTTPError as e:
        raise HTTPException(502, f"capture service unreachable: {e}") from e
    if r.status_code != 200:
        raise HTTPException(r.status_code, (r.json() or {}).get("detail", r.text))
    return r.json()


async def flash_boards() -> list[dict]:
    """Every board with its upload token and the firmware on it, for Settings › Firmware upload (retired ones too,
    marked: their tokens don't work)."""
    rows = await q_all("SELECT c.id, c.name, c.upload_token, c.firmware, c.type_id, r.id AS revision_id, "
                       "r.name AS revision, r.status, p.id AS project_id, p.name AS project "
                       "FROM controllers c JOIN revisions r ON r.id = c.revision_id JOIN projects p ON p.id = r.project_id "
                       "ORDER BY lower(p.name), (r.status = 'retired'), r.id DESC, c.id")
    types, by_name = await projects.library_rows(q_all)
    bid = await bench_id()
    out = []
    for r in rows:
        t = projects.type_info(projects.type_of(types, r["type_id"]), by_name)
        out.append({"controller_id": r["id"], "name": r["name"], "token": r["upload_token"], "firmware": r["firmware"],
                    "project_id": r["project_id"], "project": r["project"], "revision_id": r["revision_id"],
                    "revision": r["revision"], "retired": r["status"] == "retired", "type": t["name"],
                    "mcu": t["mcu"], "flash_family": t["flash_family"], "default_power": t["default_power"],
                    "on_bench": r["id"] == bid, "label": f"{r['project']} · {r['name']}"})
    return out


@app.get("/api/flash/settings")
async def get_flash_settings():
    """Each board's upload token (anyone who can open the web UI can see them, like the MCP tokens) and the OTA
    port."""
    return {"boards": await flash_boards(), "ota_port": OTA_PUBLIC_PORT if OTA_PORT else None}


@app.post("/api/flash/boards/{cid:int}/token")
async def new_flash_token(cid: int):
    """A new upload token for one board; the old one stops working at once."""
    r = await q_one("UPDATE controllers SET upload_token = %s, updated_at = now() WHERE id = %s RETURNING id",
                    (secrets.token_urlsafe(24), cid))
    if r is None:
        raise HTTPException(404, "no such controller")
    return next(b for b in await flash_boards() if b["controller_id"] == cid)


async def ota_submit(image: bytes, ip: str, cid: int) -> int | None:
    """An Arduino OTA upload: its app image as a flash job like any upload, for the board whose token was the
    password (recording and bench questions in the web UI only: espota can't ask)."""
    try:
        r = await start_flash(ota.app_only_job(image, ip), cid, "ask")
    except HTTPException as e:
        log.warning("OTA upload from %s refused: %s", ip, e.detail)
        return None
    if r.status_code != 200:
        log.warning("OTA upload from %s refused: %s", ip, r.text[:200])
        return None
    return r.json()["id"]


async def ota_result(job_id: int) -> bool:
    """Wait for the OTA upload's flash job: True once flashed (or queued until the recording stops)."""
    try:
        while True:
            await asyncio.sleep(ota.POLL_S)
            j = (await capture.get(f"/flash/{job_id}", params={"after": 1 << 30})).json()
            if j["status"] == "waiting_recording":
                return True  # queued until the recording stops: the web UI shows the result
            if j["status"] in ("done", "failed", "cancelled"):
                if j["status"] != "done":
                    log.warning("OTA flash job %d %s: %s", job_id, j["status"], j.get("error"))
                return j["status"] == "done"
    except httpx.HTTPError as e:
        log.warning("OTA flash job %d: capture unreachable: %s", job_id, e)
        return False


@app.post("/api/flash")
async def flash(request: Request):
    """Start a flash: {images: [{offset, data_b64}], chip, flash_mode, flash_freq, flash_size, on_recording,
    switch_bench (yes | no | ask), meta}, with the board's upload token. Returns the job; follow it with
    GET /api/flash/{id}?after=<lines seen>."""
    cid = await check_flash_token(request)
    try:
        body = await request.json()
    except ValueError as e:
        raise HTTPException(422, "the upload isn't JSON") from e
    if not isinstance(body, dict):
        raise HTTPException(422, "the upload isn't a JSON object")
    body.pop("board", None)  # the api says which board, from the token
    body.pop("bench", None)
    r = await start_flash(body, cid, body.pop("switch_bench", None) or "ask")
    return Response(r.content, r.status_code, media_type=r.headers.get("content-type"))


@app.get("/api/flash")
async def flash_latest(request: Request):
    return await forward(request, "/flash")


@app.get("/api/flash/jobs")
async def flash_jobs(request: Request):
    """The last uploads since capture started, newest first (each with the board it was for)."""
    return await forward(request, "/flash/jobs")


@app.get("/api/flash/{job_id:int}")
async def flash_job(job_id: int, request: Request):
    return await forward(request, f"/flash/{job_id}")


@app.post("/api/flash/{job_id:int}/cancel")
async def flash_cancel(job_id: int, request: Request):
    """Cancel an upload that's still waiting (from the UI)."""
    return await forward(request, f"/flash/{job_id}/cancel")


@app.post("/api/flash/{job_id:int}/now")
async def flash_now(job_id: int, request: Request):
    """Waiting for the board to wake: power-cycle it now (from the UI)."""
    return await forward(request, f"/flash/{job_id}/now")


class FlashChoiceIn(BaseModel):
    choice: str


@app.post("/api/flash/{job_id:int}/answer")
async def flash_answer(job_id: int, body: FlashChoiceIn, request: Request):
    """The recording question {choice: keep|stop|after|cancel}, or the bench question {choice: switch|cancel}: switch
    puts the upload's board on the bench, then it flashes. From the UI or the upload script; never from an agent."""
    if body.choice == "switch":
        if request.headers.get("x-pst-client") == "mcp":
            raise HTTPException(403, "agents don't switch the bench for an upload")
        r = await capture.get(f"/flash/{job_id}", params={"after": 1 << 30})
        if r.status_code != 200:
            raise HTTPException(r.status_code, (r.json() or {}).get("detail", r.text))
        return await switch_bench_for(r.json())
    return await forward(request, f"/flash/{job_id}/answer")


async def forward(request: Request, path: str) -> Response:
    try:
        r = await capture.request(request.method, path, params=request.query_params,
                                  content=await request.body(), headers={"content-type": "application/json"})
    except httpx.HTTPError as e:
        raise HTTPException(502, f"capture service unreachable: {e}") from e
    return Response(r.content, r.status_code, media_type=r.headers.get("content-type"))



# modules (modules/<name>/: the logic analyzer, …) -----------------------------------------------------------
from . import archive, backuprun, backups, hostpower, modules, restore, setup  # noqa: E402 (they need the helpers above)

host_power = hostpower.setup(app, hostpower.Deps(capture, lambda: computer.machine["kind"],
                                                 before=lambda action: backup_runner.before(f"before_{action}")))
backup_share = backups.setup(app, backups.Deps(lambda k: get_setting_value(k), lambda k, v: save_setting(k, v),
                                               lambda: computer.machine["kind"], DATA_DIR,
                                               Path(os.environ.get("BACKUP_DIR", "/backup")), bundle.APP_VERSION,
                                               os.environ.get("BACKUP_HOST_DIR")))
backup_runner = backuprun.setup(app, backuprun.Deps(lambda: pool, DATA_DIR, backup_share, lambda k: get_setting_value(k),
                                                    lambda k, v: save_setting(k, v), lambda: recording()))
archiver = archive.setup(app, archive.Deps(lambda: pool, DATA_DIR, backup_runner, lambda k: get_setting_value(k),
                                           lambda k, v: save_setting(k, v), lambda: recording(), lambda: min_free_bytes()))


async def after_settings_restored() -> None:
    """A restore put back the settings tables (restore.py): what the api keeps of them, and what capture and the bench
    were told, again (as at the api's start)."""
    await setup_api.load()
    await seed_mcp()
    await chip_library.seed(q_one, Jsonb)
    await controller_library.seed(q_one, Jsonb)
    cap = await get_setting_value("capture")
    if isinstance(cap, dict) and cap:
        with contextlib.suppress(Exception):
            await apply_capture_settings(cap)
    with contextlib.suppress(Exception):
        await setup_api.push()
        await push_bench(await active_bench())


restorer = restore.setup(app, restore.Deps(lambda: pool, DATA_DIR, backup_share, backup_runner, archiver, removal,
                                           lambda: recording(), lambda: min_free_bytes(), after_settings_restored))


def no_restore_running() -> None:
    if restorer.busy():
        raise HTTPException(409, restore.RECORDING_WAITS)

module_api = modules.setup(app, capture, get_setting_value, save_setting, streams=lambda: resolved_streams())
setup_api = setup.Setup(app, setup.Deps(capture, lambda k: get_setting_value(k), lambda k, v: save_setting(k, v),
                                        lambda: list_instruments(), lambda: recording(), module_api,
                                        lambda name, values: module_api.set(name, values), lambda: new_bench(),
                                        lambda: push_streams()))
module_api.on_enabled = setup_api.module_switched
module_api.on_wired = wiring_changed
# through lambdas, so tests can swap the database functions
chip_library.setup(app, lambda *a: q_one(*a), lambda *a: q_all(*a), lambda: mcp_settings(), Jsonb)
controller_library.setup(app, lambda *a: q_one(*a), lambda *a: q_all(*a), lambda: mcp_settings(), Jsonb)
projects.setup(app, projects.Deps(lambda *a: q_one(*a), lambda *a: q_all(*a), Jsonb, lambda: mcp_settings(),
                                  lambda: bench_id(), lambda cid: bench_changed(cid), lambda: recording(),
                                  lambda r, cap: project_overview(r, cap), lambda: stream_sources(), lambda: default_streams(),
                                  lambda sid: remove_session(sid), lambda c, cap: firmware_lives(c, cap)))
