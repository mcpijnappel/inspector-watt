"""Restore and import from a backup share (#29, branch 5): Settings → Backups → Restore and import.

Any install's folder on the share can be read (backups.py). From one of them:

- **Restore… Everything:** the settings from a snapshot (the newest, or one picked), then every recording. Bundles in
  recordings/ come back whole; bundles in archive/ come back archived: their rows and summaries only, the state
  archive.py leaves, so zooming in reads the share and Fetch back all works. Recordings keep their own numbers (see
  below). Afterwards this install **takes over** the folder: its backups go on there (Decision 3). On an install that
  isn't empty this replaces it, after its name is typed: everything here is deleted first.
  An archive-only install has no snapshots: only its archived recordings come back, under Scratch (no projects).
- **Restore… Settings only:** a snapshot's tables replace this install's (projects, revisions, boards, library,
  profiles, presets, settings, agent actions). Recordings here stay, linked again to their project, revision and board
  by name, else to Scratch.
- **Restore… Missing recordings:** every recording on the share that isn't here.
- **Import…:** recordings picked one by one, from recordings/, archive/ or bin/ (deleted on that install, a day at most).

"Here" means a recording here with the same start time (to the millisecond): the same recording, whatever its number.

**Session ids.** A restore keeps a recording's own number; an import from another install gives a new one. Why: on
the share a recording is its number and its start time (backuprun.py), and archive/<id> is how an archived recording
finds its files. With its own number back, the restored install's backups find every bundle where it is and write
nothing again, and archived recordings read and fetch back from archive/<id> as before. New numbers would send every
bundle to the bin and write it again. Recordings from this install's own folder (after a take over, the old one's) keep
their number too when it's free here; when it isn't (a recording here has it), they come in whole with a new one.
Afterwards every sequence is set past the highest id, and never lowered.

**What a restore never replaces:** who this install is (settings `install`) and where its share is (`backup_target`):
the share it restores from is the one it carries on with. The table of migrations is this database's own.

**A restore is long.** It's a job in DATA_DIR/restore-state.json that picks up where it was after an api restart: each
recording is one transaction, so one cut off half way starts again. While it runs no recording can start, and backups
and the archive wait. Stop finishes the recording it's on. It never starts while a recording runs, and when one runs
anyway it waits (it writes to the disk).

Agents (MCP) can't restore or import.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import shutil
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal

from fastapi import FastAPI, HTTPException, Request
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from . import backups, bundle, snapshot
from .archive import download
from .backuprun import BIN_NAME, GATE_S, Gate, Paused, Runner, State
from .backups import Backups, folder_of, installs, take_over
from .share import TargetError, clean

log = logging.getLogger("api.restore")

STATE_FILE = "restore-state.json"
KEEP_HERE = ("install", "backup_target")  # settings rows a restore never replaces
SKIP_TABLES = ("schema_migrations",)  # this database's own
WHERES = ("recordings", "archive", "bin")
LIST_TIMEOUT_S = 600.0  # reading every manifest of a big share over WiFi
CACHE_S = 3600.0
ROWS_GROW = 3  # a bundle's rows in the database take about this many times their Parquet size (until compressed)
BATCH = 500
RECORDING_WAITS = "A restore is running: recording waits until it's done (Settings → Backups)."


class RestoreError(Exception):
    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.message, self.status = message, status


# -- reading an install's folder -----------------------------------------------------------------------------------
class Folder:
    """An install's folder on the share, only read (any install's may be: backups.py)."""

    def __init__(self, target, name: str):
        self.t, self.name, self.base = target, name, folder_of(name)

    def _p(self, path: str) -> str:
        c = clean(path)
        return f"{self.base}/{c}" if c else self.base

    def open_read(self, path: str):
        return self.t.open_read(self._p(path))

    def read(self, path: str) -> bytes:
        return self.t.read(self._p(path))

    def list(self, path: str = ""):
        try:
            return self.t.list(self._p(path))
        except TargetError as e:
            if e.code == "not_found":
                return []
            raise


def ms(ts) -> int | None:
    """A start time as whole milliseconds since 1970: what makes two recordings the same one."""
    try:
        t = ts if isinstance(ts, datetime) else datetime.fromisoformat(ts)
        return round(t.timestamp() * 1000)
    except (TypeError, ValueError):
        return None


def item_of(where: str, name: str, m: dict) -> dict:
    """What the page shows of a bundle on the share (from its manifest)."""
    s = m.get("session") or {}
    files = m.get("files") or []
    raw = sum(int(f.get("bytes") or 0) for f in files if str(f.get("path", "")).startswith("raw/"))
    rows = sum(int(f.get("bytes") or 0) for f in files if str(f.get("path", "")).startswith("rows/"))
    hours = float(s.get("n_samples") or 0) * float(s.get("sample_period_s") or 1e-5) / 3600
    deleted = None
    if where == "bin" and (b := BIN_NAME.match(name)):
        deleted = datetime.strptime(b.group(2), "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).isoformat()
    return {"where": where, "name": name, "id": s.get("id"), "title": s.get("name") or f"Recording {s.get('id')}",
            "kind": s.get("kind"), "started_at": s.get("started_at"), "hours": round(hours, 4), "bytes": raw + rows,
            "raw_bytes": raw, "rows_bytes": rows, "board": m.get("board"), "deleted_at": deleted,
            "install": m.get("install")}


def snapshot_of(name: str, meta: dict | None) -> dict:
    at = datetime.strptime(name[:16], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).isoformat()
    meta = meta or {}
    return {"name": name, "at": at, "before_update": name.endswith(snapshot.BEFORE_UPDATE), "why": meta.get("why"),
            "app": (meta.get("app") or {}).get("version"), "schema": (meta.get("app") or {}).get("schema"),
            "rows": sum(int(f.get("rows") or 0) for f in (meta.get("files") or {}).values()) if meta else None}


class Catalog:
    """What's in the install folders, from their manifests (every one is read once; kept while its folder's time is
    the same, an hour at most)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self.cache: dict[tuple, tuple[float, float, Any]] = {}

    def _get(self, key: tuple, mtime: float, read: Callable[[], Any]):
        hit = self.cache.get(key)
        if hit is not None and hit[0] == mtime and self.clock() - hit[1] < CACHE_S:
            return hit[2]
        v = read()
        self.cache[key] = (mtime, self.clock(), v)
        return v

    def scan(self, target, name: str) -> dict:
        """One install folder: its snapshots (newest first) and every finished bundle (blocking)."""
        f = Folder(target, name)
        snaps = []
        for e in f.list(snapshot.FOLDER):
            if e.is_dir and snapshot.NAME.match(e.name):
                meta = self._get((name, "settings", e.name), e.mtime, lambda e=e: _json(f, f"{snapshot.FOLDER}/{e.name}/snapshot.json"))
                snaps.append(snapshot_of(e.name, meta))
        snaps.sort(key=lambda s: s["name"], reverse=True)
        items, unreadable = [], []
        for where in WHERES:
            for e in f.list(where):
                if not e.is_dir or not (BIN_NAME.match(e.name) if where == "bin" else e.name.isdigit()):
                    continue  # a bundle still being written (.part), or something else
                m = self._get((name, where, e.name), e.mtime, lambda e=e, w=where: _json(f, f"{w}/{e.name}/manifest.json"))
                if isinstance(m, dict) and isinstance(m.get("session"), dict):
                    items.append(item_of(where, e.name, m))
                else:
                    unreadable.append(f"{where}/{e.name}")
        return {"snapshots": snaps, "items": items, "unreadable": unreadable}


def _json(f: Folder, path: str):
    try:
        return json.loads(f.read(path))
    except TargetError as e:
        if e.code == "not_found":
            return None
        raise
    except ValueError:
        return None


def summary(info: dict, scan: dict) -> dict:
    """An install folder in the list: install.json, the newest snapshot, and counts and sizes of each kind."""
    by = {w: [i for i in scan["items"] if i["where"] == w] for w in WHERES}
    return {**info, "snapshots": len(scan["snapshots"]), "newest": scan["snapshots"][0] if scan["snapshots"] else None,
            "archive_only": not scan["snapshots"],
            **{w: {"n": len(v), "bytes": sum(i["bytes"] for i in v), "rows_bytes": sum(i["rows_bytes"] for i in v)}
               for w, v in by.items()},
            "unreadable": len(scan["unreadable"])}


# -- the database side ---------------------------------------------------------------------------------------------
async def here_now(conn) -> dict:
    """What this install has that a restore would replace. Empty: no recordings, no project but Scratch, and no library
    entry of its own (the built-in ones, presets, profiles and settings come with every install)."""
    r = await (await conn.execute("""
        SELECT (SELECT count(*) FROM sessions) AS recordings,
               (SELECT count(*) FROM projects WHERE NOT scratch) AS projects,
               (SELECT count(*) FROM chip_types WHERE source <> 'built-in')
             + (SELECT count(*) FROM controller_types WHERE source <> 'built-in') AS library,
               (SELECT count(*) FROM removed_sessions) AS removing,
               (SELECT coalesce(sum(bytes), 0) FROM raw_segments)::bigint AS raw_bytes""")).fetchone()
    return {**r, "empty": r["recordings"] == 0 and r["projects"] == 0 and r["library"] == 0}


def not_empty_words(h: dict) -> str:
    parts = [f"{h[k]} {w if h[k] != 1 else w[:-1]}" for k, w in (("projects", "projects"), ("recordings", "recordings"),
                                                                    ("library", "library entries of its own")) if h[k]]
    if h["library"] == 1:
        parts[-1] = "1 library entry of its own"
    return "This install isn't empty: it has " + _and(parts) + "."


def _and(xs: list[str]) -> str:
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


async def starts_here(conn) -> dict[int, int]:
    """{start in ms: id} of every recording here."""
    rows = await (await conn.execute("SELECT id, started_at FROM sessions")).fetchall()
    return {ms(r["started_at"]): r["id"] for r in rows}


async def in_already(conn, it: dict) -> int | None:
    """The id of this job item's recording when it went in already (a restore that goes on after a restart), else None.
    By its number and start time, or for one that got a new number, the number it had (config.imported.session): two
    recordings that started together are two."""
    start = ms(it["started_at"])
    if it["keep_id"]:
        rows = await (await conn.execute("SELECT id, started_at FROM sessions WHERE id = %s", (it["id"],))).fetchall()
    else:
        rows = await (await conn.execute("SELECT id, started_at FROM sessions WHERE config->'imported'->>'session' = %s",
                                         (str(it["id"]),))).fetchall()
    return next((r["id"] for r in rows if ms(r["started_at"]) == start), None)


async def table_info(conn, tables: list[str]) -> tuple[list[str], dict[str, list[tuple[str, str]]]]:
    """The tables in the order their rows can go in (a table after the ones it points to), and each one's columns
    that point to itself: {table: [(column, the column it points to)]}."""
    fks = await (await conn.execute("""
        SELECT c.conrelid::regclass::text AS child, c.confrelid::regclass::text AS parent, a.attname AS col,
               b.attname AS ref
        FROM pg_constraint c JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
        JOIN pg_attribute b ON b.attrelid = c.confrelid AND b.attnum = c.confkey[1]
        WHERE c.contype = 'f' AND c.conrelid::regclass::text = ANY (%s) AND c.confrelid::regclass::text = ANY (%s)""",
                                    (tables, tables))).fetchall()
    selfs: dict[str, list[tuple[str, str]]] = {}
    needs: dict[str, set[str]] = {t: set() for t in tables}
    for r in fks:
        if r["child"] == r["parent"]:
            selfs.setdefault(r["child"], []).append((r["col"], r["ref"]))
        else:
            needs[r["child"]].add(r["parent"])
    order: list[str] = []
    while needs:
        ready = sorted(t for t, n in needs.items() if not (n - set(order)))
        if not ready:  # a loop between tables: what's left, as it comes (it never happens in this schema)
            ready = sorted(needs)
        for t in ready:
            order.append(t)
            needs.pop(t)
    return order, selfs


def parents_first(rows: list[dict], links: list[tuple[str, str]]) -> list[dict]:
    """Rows of a table that points to itself (a library entry based on another), each after the ones it points to."""
    out, placed, left = [], set(), list(rows)
    while left:
        ready = [r for r in left if all(r.get(c) is None or (ref, r.get(c)) in placed or
                                        not any(x.get(ref) == r.get(c) for x in rows) for c, ref in links)]
        if not ready:  # a loop: what's left, as it comes (the database refuses it if it's wrong)
            ready = left
        for r in ready:
            out.append(r)
            placed.update((ref, r.get(ref)) for _, ref in links)
        left = [r for r in left if not any(r is x for x in ready)]
    return out


async def delete_all(conn, t: str, links: list[tuple[str, str]]) -> None:
    """Every row of a table; one that points to itself a row at a time from the ones nobody points to."""
    if not links:
        await conn.execute(f'DELETE FROM "{t}"')
        return
    while True:
        cond = " AND ".join(f'NOT EXISTS (SELECT 1 FROM "{t}" x WHERE x."{c}" = "{t}"."{ref}")' for c, ref in links)
        n = (await conn.execute(f'DELETE FROM "{t}" WHERE {cond}')).rowcount
        if n == 0:
            await conn.execute(f'DELETE FROM "{t}"')  # what's left (a loop): the database says if it can't
            return


async def insertable(conn, table: str) -> list[str]:
    rows = await (await conn.execute(
        "SELECT attname FROM pg_attribute WHERE attrelid = %s::regclass AND attnum > 0 AND NOT attisdropped "
        "AND attgenerated = '' ORDER BY attnum", (table,))).fetchall()
    return [r["attname"] for r in rows]


async def put_tables(conn, tables: dict[str, list[dict]]) -> dict[str, int]:
    """A snapshot's tables in place of this install's (in the caller's transaction). Tables this install doesn't have
    are left out, and so are columns; a column the snapshot doesn't have gets its default. Rows of `settings` that say
    who this install is and where its share is stay. {table: rows}"""
    have = await (await conn.execute(
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')")).fetchall()
    names = [t for t in tables if t in {r["relname"] for r in have} and t not in SKIP_TABLES and t != "sessions"]
    order, selfs = await table_info(conn, names)
    for t in reversed(order):  # rows that point at others go first
        if t == "settings":
            await conn.execute("DELETE FROM settings WHERE key <> ALL (%s)", (list(KEEP_HERE),))
        else:
            await delete_all(conn, t, selfs.get(t, []))
    out = {}
    for t in order:
        rows = tables[t]
        if t == "settings":
            rows = [r for r in rows if r.get("key") not in KEEP_HERE]
        if selfs.get(t):
            rows = parents_first(rows, selfs[t])
        cols = ", ".join(f'"{c}"' for c in await insertable(conn, t) if any(c in r for r in rows))
        for i in range(0, len(rows), BATCH):
            # WITH ORDINALITY: in the order given (a row after the one it points to)
            await conn.execute(f'INSERT INTO "{t}" ({cols}) SELECT {cols} FROM jsonb_populate_recordset(NULL::"{t}", %s) '
                               "WITH ORDINALITY AS j ORDER BY j.ordinality", (Jsonb(rows[i:i + BATCH]),))
        out[t] = len(rows)
    return out


async def set_sequences(conn, at_least: dict[str, int] | None = None) -> None:
    """Every sequence of a table in public past the highest id in it (and past `at_least`), never lowered."""
    rows = await (await conn.execute("""
        SELECT seq.relname AS seq, t.relname AS tbl, a.attname AS col FROM pg_class seq
        JOIN pg_depend d ON d.objid = seq.oid AND d.deptype IN ('a', 'i') JOIN pg_class t ON t.oid = d.refobjid
        JOIN pg_namespace n ON n.oid = t.relnamespace JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = d.refobjsubid
        WHERE seq.relkind = 'S' AND n.nspname = 'public'""")).fetchall()
    for r in rows:
        top = (await (await conn.execute(f'SELECT coalesce(max("{r["col"]}"), 0)::bigint AS m FROM "{r["tbl"]}"')).fetchone())["m"]
        cur = (await (await conn.execute(f'SELECT last_value, is_called FROM "{r["seq"]}"')).fetchone())
        used = cur["last_value"] if cur["is_called"] else cur["last_value"] - 1
        v = max(int(top), int(used), int((at_least or {}).get(r["tbl"], 0)))
        if v >= 1 and v != used:
            await conn.execute("SELECT setval(%s, %s, true)", (r["seq"], v))


# -- the job -------------------------------------------------------------------------------------------------------
@dataclass
class Deps:
    pool: Callable[[], Any]
    data_dir: Path
    share: Backups
    runner: Runner
    archiver: Any  # archive.Archiver
    removal: Any  # removal.Removal
    recording: Callable[[], Awaitable[bool]]
    min_free: Callable[[], Awaitable[int]]
    after_settings: Callable[[], Awaitable[None]]  # main.py: tell capture and the rest what the restored settings say
    disk_free: Callable[[], int] | None = None
    clock: Callable[[], float] = time.time


class Restorer:
    def __init__(self, deps: Deps):
        self.d = deps
        self.state = State(deps.data_dir / STATE_FILE)
        self.catalog = Catalog()
        self.task: asyncio.Task | None = None
        self.gate = Gate()
        self.progress: dict = {}
        deps.runner.hold = self.busy
        deps.archiver.hold = self.busy

    # helpers --------------------------------------------------------------------------------------------------
    @property
    def job(self) -> dict | None:
        return self.state["job"]

    def busy(self) -> bool:
        j = self.job
        return bool(j) and j.get("result") is None

    def save(self) -> None:
        self.state.save()

    def disk_free(self) -> int:
        return self.d.disk_free() if self.d.disk_free is not None else shutil.disk_usage(self.d.data_dir).free

    async def target(self):
        t = await self.d.share.saved_target()
        if t["kind"] == "none":
            raise RestoreError("No share is set up: pick it above and Save it first.")
        try:
            return self.d.share.make(t)
        except TargetError as e:
            raise RestoreError(e.message, 422) from None

    async def blocking(self, fn, *a, timeout: float = LIST_TIMEOUT_S):
        try:
            return await asyncio.wait_for(asyncio.to_thread(fn, *a), timeout)
        except TimeoutError:
            raise RestoreError("The share didn't answer in time.", 504) from None
        except TargetError as e:
            raise RestoreError(e.message, 502) from None

    async def here(self) -> dict:
        """here_now, plus the room there is above the space to keep and whether a recording runs (for the page)."""
        async with self.d.pool().connection() as conn:
            h = await here_now(conn)
        return {**h, "free": max(0, self.disk_free() - await self.d.min_free()), "recording": await self.d.recording()}

    # what the page reads ----------------------------------------------------------------------------------------
    async def list_installs(self) -> dict:
        """Every install folder on the share with its counts and sizes (every manifest read once, then kept)."""
        tg = await self.target()
        me = await self.d.share.install()

        def go():
            try:
                out = []
                for info in installs(tg, me["id"]):
                    out.append(summary(info, self.catalog.scan(tg, info["folder"])))
                return out
            finally:
                tg.close()
        found = await self.blocking(go)
        return {"where": tg.where(), "base": backups.BASE, "installs": found, "here": await self.here(), "me": me}

    async def scan(self, folder: str) -> tuple[dict, dict]:
        """One install folder: (its install.json as installs() gives it, its scan)."""
        tg = await self.target()
        me = await self.d.share.install()
        clean(folder)

        def go():
            try:
                info = next((i for i in installs(tg, me["id"]) if i["folder"] == folder), None)
                if info is None:
                    raise RestoreError(f"There's no install folder {backups.BASE}/{folder} on the share.", 404)
                return info, self.catalog.scan(tg, folder)
            finally:
                tg.close()
        return await self.blocking(go)

    async def install_detail(self, folder: str) -> dict:
        """One install folder for the dialog and the picker: its snapshots and recordings, each marked when it's here."""
        info, sc = await self.scan(folder)
        async with self.d.pool().connection() as conn:
            starts = await starts_here(conn)
        items = [{**i, "here": ms(i["started_at"]) in starts} for i in sc["items"]]
        items.sort(key=lambda i: (i["started_at"] or ""), reverse=True)
        return {**summary(info, sc), "snapshots_list": sc["snapshots"], "items": items, "unreadable_list": sc["unreadable"],
                "here": await self.here()}

    def report(self) -> dict:
        j = self.job
        out = None
        if j:
            items = j.get("items") or []
            out = {k: j.get(k) for k in ("id", "kind", "mode", "folder", "snapshot", "replace", "started", "finished",
                                         "result", "error", "stop", "step", "settings", "taken_over", "cleared")}
            out.update(n=len(items), done=sum(1 for i in items if i.get("state") == "done"),
                       failed=[{k: i.get(k) for k in ("name", "where", "title", "message")} for i in items if i.get("state") == "failed"],
                       skipped=[{k: i.get(k) for k in ("name", "where", "title", "message")} for i in items if i.get("state") == "skipped"],
                       total_bytes=sum(i["need"] for i in items),
                       done_bytes=sum(i["need"] for i in items if i.get("state") in ("done", "failed", "skipped")),
                       archived=sum(1 for i in items if i.get("as_archived") and i.get("state") == "done"),
                       progress=self.progress if out["result"] is None else {})
        return {"job": out, "running": self.busy()}

    # starting ---------------------------------------------------------------------------------------------------
    async def check_can_start(self) -> None:
        if self.busy():
            raise RestoreError("A restore or import is running already.")
        if await self.d.recording():
            raise RestoreError("A recording is running: restore and import wait until it has stopped.")
        if self.d.runner.phase != "idle":
            raise RestoreError("A backup is running: wait until it's done.")
        if self.d.archiver.current is not None:
            raise RestoreError("The archive is busy with a recording: wait until it's done.")

    async def plan(self, folder: str, mode: str, snap: str | None, confirm: str | None, picked: list[tuple[str, str]] | None
                   ) -> dict:
        """The job a request asks for, checked against the share and this install. Raises RestoreError."""
        await self.check_can_start()
        info, sc = await self.scan(folder)
        me = await self.d.share.install()
        here = await self.here()
        own = info["mine"] or mode == "everything"  # a full restore takes the folder over
        async with self.d.pool().connection() as conn:
            starts = {} if mode == "everything" else await starts_here(conn)
            ids_here = {r["id"] for r in await (await conn.execute("SELECT id FROM sessions")).fetchall()} \
                if mode != "everything" else set()
        replace = False
        if mode == "everything":
            if not here["empty"]:
                if (confirm or "").strip().lower() != folder.lower():
                    raise RestoreError(f"{not_empty_words(here)} Type {folder} to replace it with what's on the share.")
                replace = True
        snaps = {s["name"]: s for s in sc["snapshots"]}
        if mode in ("everything", "settings"):
            if snap is None and sc["snapshots"]:
                snap = sc["snapshots"][0]["name"]
            if mode == "settings" and snap is None:
                raise RestoreError(f"{folder} has no settings snapshots on the share (its backups were off).")
            if snap is not None and snap not in snaps:
                raise RestoreError(f"There's no snapshot {snap} in {folder}'s folder.", 404)
        else:
            snap = None
        if mode == "everything":
            chosen = [i for i in sc["items"] if i["where"] in ("archive", "recordings")]
        elif mode == "missing":
            chosen = [i for i in sc["items"] if i["where"] in ("archive", "recordings") and ms(i["started_at"]) not in starts]
        elif mode == "import":
            by = {(i["where"], i["name"]): i for i in sc["items"]}
            missing = [f"{w}/{n}" for w, n in picked or [] if (w, n) not in by]
            if missing:
                raise RestoreError(f"Not on the share (any more): {', '.join(missing)}. Read the share again.", 404)
            chosen = [by[p] for p in dict.fromkeys(picked or [])]
            there = [i["title"] for i in chosen if ms(i["started_at"]) in starts]
            if there:
                raise RestoreError(f"Here already: {', '.join(there)}.")
        else:
            chosen = []
        # a recording once, when the share has it twice (its bundle and a bin copy: the bundle). It's known by its number
        # and start time, as backuprun.py knows it: two recordings that started together (an import twice) are two.
        items, seen = [], set()
        for i in sorted(chosen, key=lambda i: (WHERES.index(i["where"]), i["name"])):
            k = (i["id"] if isinstance(i["id"], int) else i["name"], ms(i["started_at"]))
            if k in seen:
                continue
            seen.add(k)
            keep = own and isinstance(i["id"], int) and i["id"] not in ids_here
            as_archived = keep and i["where"] == "archive"
            if keep:
                ids_here.add(i["id"])
            need = i["rows_bytes"] * ROWS_GROW + (0 if as_archived else i["raw_bytes"])
            items.append({"where": i["where"], "name": i["name"], "title": i["title"], "id": i["id"],
                          "started_at": i["started_at"], "keep_id": keep, "as_archived": as_archived, "need": need,
                          "bytes": i["bytes"], "state": None})
        items.sort(key=lambda i: (not i["as_archived"], i["started_at"] or ""))  # archived first: quick
        if mode != "settings" and not items and not snap:
            raise RestoreError("Nothing to restore: every recording there is here already." if mode == "missing" else
                               f"{folder}'s folder has no recordings or settings to restore.")
        need = sum(i["need"] for i in items)
        free = self.disk_free() - await self.d.min_free() + (here["raw_bytes"] if replace else 0)
        if need > free:
            raise RestoreError(f"Not enough room here: it needs about {need / 1e9:.1f} GB, and {max(0, free) / 1e9:.1f} GB "
                               "is free above the space to keep (Settings → Storage).", 507)
        return {"id": uuid.uuid4().hex[:8], "kind": "import" if mode == "import" else "restore", "mode": mode,
                "folder": folder, "snapshot": snap, "replace": replace, "own": info["mine"], "me": me,
                "started": self.d.clock(), "finished": None, "result": None, "error": None, "stop": False, "step": None,
                "cleared": False, "settings": None, "taken_over": False, "items": items}

    async def start(self, job: dict) -> dict:
        self.state["job"] = job
        self.save()
        log.info("%s from %s (%s): %d recording(s)%s%s", job["kind"], job["folder"], job["mode"], len(job["items"]),
                 f", settings {job['snapshot']}" if job["snapshot"] else "", ", replacing this install" if job["replace"] else "")
        self.task = asyncio.create_task(self.run_job())
        return self.report()

    async def resume(self) -> None:
        """At the api's start: a restore that was running goes on where it was."""
        await asyncio.to_thread(shutil.rmtree, self.d.data_dir / "bundles" / "restore", True)
        if self.busy():
            log.info("restore %s: going on after a restart", self.job["id"])
            self.job["resumed"] = (self.job.get("resumed") or 0) + 1
            self.save()
            self.task = asyncio.create_task(self.run_job())

    def stop(self) -> None:
        if self.busy():
            self.job["stop"] = True
            self.save()

    async def go_on(self) -> dict:
        """A restore that stopped or failed (the share was away, the disk full) goes on where it was: what's in stays,
        the recordings that failed are tried again."""
        j = self.job
        if not j or j.get("result") not in ("stopped", "failed", "partial"):
            raise RestoreError("There's no stopped restore to go on with.")
        await self.check_can_start()
        for it in j["items"]:
            if it.get("state") == "failed":
                it.update(state=None, message=None)
        j.update(result=None, error=None, stop=False, finished=None)
        return await self.start(j)

    # running ----------------------------------------------------------------------------------------------------
    async def _watch(self) -> None:
        while True:
            try:
                self.gate.blocked = await self.d.recording()
            except Exception:  # noqa: BLE001
                self.gate.blocked = False
            await asyncio.sleep(GATE_S)

    async def _free_of_recordings(self) -> None:
        while self.gate.blocked:
            self.progress["waiting"] = True
            await asyncio.sleep(GATE_S)
        self.progress.pop("waiting", None)

    async def run_job(self) -> None:
        j = self.job
        watcher = asyncio.create_task(self._watch())
        tg = None
        try:
            async with self.d.runner._busy:  # a backup that was writing finishes first; none starts meanwhile
                while self.d.archiver.current is not None:
                    await asyncio.sleep(GATE_S)
                self.gate.blocked = await self.d.recording()
                tg = await self.target()
                await asyncio.to_thread(tg.connect)
                folder = Folder(tg, j["folder"])
                if j["replace"] and not j["cleared"]:
                    j["step"] = "clearing"
                    self.save()
                    await self.clear_here(bool(j["snapshot"]))
                    j["cleared"] = True
                    self.save()
                await self.wait_removals()
                kept = [i["id"] for i in j["items"] if i["keep_id"]]
                if kept:  # a recording that starts meanwhile (capture) can't take a number a restored one has
                    async with self.d.pool().connection() as conn:
                        await set_sequences(conn, {"sessions": max(kept)})
                if j["snapshot"] and j["settings"] is None:
                    j["step"] = "settings"
                    self.progress = {"step": "settings"}
                    self.save()
                    j["settings"] = await self.restore_settings(folder, j["snapshot"], relink=j["mode"] == "settings")
                    self.save()
                    try:
                        await self.d.after_settings()
                    except Exception:  # noqa: BLE001 - capture away: it reads them itself when it starts
                        log.exception("restore: telling the services about the restored settings")
                if j["mode"] == "everything" and not j["taken_over"]:
                    await self.take_over(tg, j["folder"])
                    j["taken_over"] = True
                    self.save()
                j["step"] = "recordings"
                self.save()
                todo = [i for i in j["items"] if i["state"] is None]
                for n, it in enumerate(todo):
                    if j["stop"]:
                        break
                    self.progress = {"step": "recordings", "name": it["title"], "where": it["where"], "done": 0,
                                     "total": it["need"]}
                    await self.load_item(folder, it)
                    self.save()
                async with self.d.pool().connection() as conn:
                    await set_sequences(conn)
                await self.tell_runner(j)
            failed = [i for i in j["items"] if i["state"] == "failed"]
            j["result"] = "stopped" if j["stop"] and any(i["state"] is None for i in j["items"]) else \
                "partial" if failed else "ok"
        except asyncio.CancelledError:
            log.info("restore %s: the api stops; it goes on when it's back", j["id"])
            raise
        except (RestoreError, TargetError, snapshot.SnapshotError, bundle.BundleError) as e:
            j["result"], j["error"] = "failed", getattr(e, "message", None) or str(e)
        except Exception as e:  # noqa: BLE001
            log.exception("restore %s", j["id"])
            j["result"], j["error"] = "failed", f"{type(e).__name__}: {e}"[:300]
        finally:
            watcher.cancel()
            if tg is not None:
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(tg.close)
            await asyncio.to_thread(shutil.rmtree, self.d.data_dir / "bundles" / "restore", True)
            if j.get("result") is not None:
                j["finished"] = self.d.clock()
                self.progress = {}
                self.d.runner.kick()
                self.d.archiver.kick()
            self.save()
        log.info("%s from %s: %s, %d of %d recording(s)%s", j["kind"], j["folder"], j["result"],
                 sum(1 for i in j["items"] if i["state"] == "done"), len(j["items"]), f": {j['error']}" if j["error"] else "")

    async def wait_removals(self) -> None:
        """Deleted recordings whose rows aren't all gone yet (removal.py) go now: a restored recording may get the number
        one of them had."""
        if await self.d.removal.waiting():
            await self.d.removal.work()

    async def clear_here(self, with_settings: bool) -> None:
        """Replace: every recording here goes for good, now (rows, files and summaries); without a snapshot to restore,
        every project but Scratch too."""
        async with self.d.pool().connection() as conn:
            rows = await (await conn.execute("SELECT id FROM sessions ORDER BY id")).fetchall()
        spans = []
        async with self.d.pool().connection() as conn, conn.transaction():  # as removal.remove, but done here, now
            await conn.execute(
                "INSERT INTO removed_sessions (session_id, name, started_at, ended_at) "
                "SELECT id, name, started_at, greatest(started_at + make_interval(secs => n_samples * sample_period_s), "
                "stopped_at, started_at) FROM sessions ON CONFLICT DO NOTHING")
            await conn.execute("DELETE FROM sessions")
        async with self.d.pool().connection() as conn:
            gone = await (await conn.execute("SELECT * FROM removed_sessions")).fetchall()
        for g in gone:
            with contextlib.suppress(FileNotFoundError):  # the background removal may be at the same one
                await self.d.removal._remove_rest(g["session_id"], g["started_at"], g["ended_at"])
            async with self.d.pool().connection() as conn:
                await conn.execute("DELETE FROM removed_sessions WHERE session_id = %s", (g["session_id"],))
            spans.append((g["started_at"] - bundle.MARGIN, g["ended_at"] + bundle.MARGIN))
        for a, b in spans:  # their 1 s, 1 min and 1 h summaries too (the policy only refreshes the last hours)
            await bundle.refresh_rollups(self.d.pool(), a, b)
        await asyncio.to_thread(shutil.rmtree, self.d.data_dir / "sessions", True)
        if not with_settings:
            async with self.d.pool().connection() as conn:
                await conn.execute("DELETE FROM projects WHERE NOT scratch")
        log.info("restore: this install's %d recording(s) deleted to replace it", len(rows))

    async def restore_settings(self, folder: Folder, name: str, relink: bool) -> dict:
        meta, tables = await asyncio.to_thread(snapshot.read, folder, name)
        async with self.d.pool().connection() as conn:
            ours = (await bundle.app_info(conn))["schema"] or ""
        theirs = (meta.get("app") or {}).get("schema") or ""
        if theirs and ours and theirs > ours:
            raise RestoreError(f"Snapshot {name} is from a newer Inspector Watt (database {theirs}; this one is at {ours}). "
                               "Update this install first, then restore.")
        async with self.d.pool().connection() as conn, conn.transaction():
            boards = []
            if relink:  # recordings here stay: their project, revision and board by name, before they're replaced
                boards = await (await conn.execute(
                    "SELECT s.id, pj.name AS project, pj.scratch, rv.name AS revision, ct.name AS controller FROM sessions s "
                    "LEFT JOIN projects pj ON pj.id = s.project_id LEFT JOIN revisions rv ON rv.id = s.revision_id "
                    "LEFT JOIN controllers ct ON ct.id = s.controller_id")).fetchall()
            counts = await put_tables(conn, tables)
            moved = 0
            for b in boards:
                if b["project"] is None:  # one from before projects: it had none, and keeps none
                    continue
                ids, where = await bundle.place(conn, dict(b))
                await conn.execute("UPDATE sessions SET project_id = %s, revision_id = %s, controller_id = %s WHERE id = %s",
                                   (ids["project_id"], ids["revision_id"], ids["controller_id"], b["id"]))
                moved += where["placed"] == "scratch" and not b["scratch"]
            await set_sequences(conn)
        log.info("restore: settings from %s (%s), %d table(s)%s", name, (meta.get("app") or {}).get("version"), len(counts),
                 f", {moved} recording(s) to Scratch" if moved else "")
        return {"tables": counts, "to_scratch": moved, "app": (meta.get("app") or {}).get("version")}

    async def take_over(self, tg, name: str) -> None:
        """This install carries on in the folder it was restored from (Decision 3)."""
        me = await self.d.share.install()
        old = me["name"]
        await asyncio.to_thread(take_over, tg, me, bundle.APP_VERSION, name)
        await self.d.share.d.save_setting(backups.INSTALL_KEY, {**me, "name": name})
        if old != name:  # the folder this install had made of its own, when it holds nothing but its install.json
            with contextlib.suppress(TargetError):
                f = Folder(tg, old)
                info = backups.read_install(tg, old)
                if info and info.get("id") == me["id"] and [e.name for e in f.list()] == [backups.INSTALL_JSON]:
                    await asyncio.to_thread(tg.delete_tree, folder_of(old))
        log.info("restore: this install takes over %s/%s on the share", backups.BASE, name)

    async def load_item(self, folder: Folder, it: dict) -> None:
        """One recording from the share (whole, or archived: its rows only). Sets its state."""
        base = f"{it['where']}/{it['name']}"
        staging = self.d.data_dir / "bundles" / "restore" / it["name"]
        try:
            async with self.d.pool().connection() as conn:
                there = await in_already(conn, it)
            if there is not None:  # in already (the api stopped right after it went in)
                it.update(state="done", here_id=there)
                return
            if it["keep_id"] and not await self._free_id(it["id"]):
                it.update(keep_id=False, as_archived=False)  # someone took the number meanwhile: whole, a new one
            await self._free_of_recordings()
            free = self.disk_free() - await self.d.min_free()
            if it["need"] > free:
                raise RestoreError(f"Not enough room here for {it['title']}: it needs about {it['need'] / 1e9:.1f} GB.", 507)
            if it["keep_id"]:
                await asyncio.to_thread(shutil.rmtree, self.d.data_dir / "sessions" / str(it["id"]), True)
            await asyncio.to_thread(shutil.rmtree, staging, True)
            m = bundle.check_manifest(json.loads(await asyncio.to_thread(folder.read, f"{base}/manifest.json")))
            files = [f for f in m["files"] if not it["as_archived"] or f["path"].startswith("rows/")]
            for f in files:
                while True:
                    await self._free_of_recordings()
                    try:
                        await asyncio.to_thread(download, folder, f"{base}/{f['path']}", staging / f["path"], f,
                                                self.gate, self.progress)
                        break
                    except Paused:
                        continue
            out = await bundle.load(self.d.pool(), self.d.data_dir, staging, m, sid=it["id"] if it["keep_id"] else None,
                                    archived=it["as_archived"])
            it.update(state="done", here_id=out["id"], placed=out.get("placed"))
        except (RestoreError, TargetError, bundle.BundleError) as e:
            msg = getattr(e, "message", None) or str(e)
            log.warning("restore: %s: %s", base, msg)
            it.update(state="failed", message=msg)
            if isinstance(e, TargetError) and e.code in ("unreachable", "login", "no_share"):
                raise  # the share is gone: the whole job stops (it goes on from here when restored again)
            if isinstance(e, RestoreError) and e.status == 507:
                raise
        except Exception as e:  # noqa: BLE001 - one bundle that can't be read doesn't stop the others
            log.exception("restore: %s", base)
            it.update(state="failed", message=f"{type(e).__name__}: {e}"[:300])
        finally:
            await asyncio.to_thread(shutil.rmtree, staging, True)

    async def _free_id(self, sid: int) -> bool:
        async with self.d.pool().connection() as conn:
            return await (await conn.execute("SELECT 1 FROM sessions WHERE id = %s", (sid,))).fetchone() is None

    async def tell_runner(self, j: dict) -> None:
        """Recordings restored with their own number from this install's folder are on the share where they are: the
        backup runner's state says so, so its next run writes none of them again."""
        me, key = await self.d.runner.target_key()
        if not key or j["folder"] != me["name"]:
            return
        known = self.d.runner.known(key)
        local = await self.d.runner.local(small=True)
        for it in j["items"]:
            s = local.get(it.get("here_id"))
            if it["state"] != "done" or not it["keep_id"] or it["where"] == "bin" or s is None:
                continue
            known[str(s.id)] = {"started": s.started_at.isoformat(), "small": s.small,
                                "where": "archive" if it["as_archived"] else "recordings", "bytes": it["bytes"],
                                "at": self.d.clock()}
        self.d.runner.state.save()


# -- the api -------------------------------------------------------------------------------------------------------
class RestoreIn(BaseModel):
    folder: str = Field(..., min_length=1, max_length=80)
    mode: Literal["everything", "settings", "missing"]
    snapshot: str | None = Field(None, max_length=40)
    confirm: str | None = Field(None, max_length=80)  # the folder's name, to replace an install that isn't empty


class PickIn(BaseModel):
    where: Literal["recordings", "archive", "bin"]
    name: str = Field(..., min_length=1, max_length=60)


class ImportIn(BaseModel):
    folder: str = Field(..., min_length=1, max_length=80)
    items: list[PickIn] = Field(..., min_length=1, max_length=10000)


def _people_only(request: Request) -> None:
    if request.headers.get("x-pst-client") == "mcp":
        raise HTTPException(403, "agents don't restore or import from the backup share")


def _http(e: RestoreError) -> HTTPException:
    return HTTPException(e.status, e.message)


def setup(app: FastAPI, deps: Deps) -> Restorer:
    r = Restorer(deps)

    @app.get("/api/restore")
    async def restore_state():
        """The restore or import running now, or the last one: {job {kind, mode, folder, snapshot, replace, step, result,
        error, n, done, failed, skipped, total_bytes, done_bytes, progress {step, name, done, total, waiting}}, running},
        and what this install has (here {empty, projects, recordings, library})."""
        return {**r.report(), "here": await r.here()}

    @app.get("/api/restore/installs")
    async def restore_installs():
        """Every install folder on the share: install.json, snapshots (count, newest), and count and bytes of what's in
        recordings/, archive/ and bin/. Reads every manifest the first time: it can take a while."""
        try:
            return await r.list_installs()
        except RestoreError as e:
            raise _http(e) from None

    @app.get("/api/restore/installs/{folder}")
    async def restore_install(folder: str):
        """One install folder: its summary, every snapshot (newest first) and every recording, each marked `here` when a
        recording with the same start time is on this install."""
        try:
            return await r.install_detail(folder)
        except (RestoreError, TargetError) as e:
            raise HTTPException(getattr(e, "status", 422), e.message) from None

    @app.post("/api/restore")
    async def restore_start(body: RestoreIn, request: Request):
        """Restore from an install folder: everything (settings, then every recording; this install then takes the
        folder over; on an install that isn't empty only with confirm = the folder's name, and it replaces it),
        settings only, or the missing recordings. Runs in the background: GET /api/restore."""
        _people_only(request)
        try:
            return await r.start(await r.plan(body.folder, body.mode, body.snapshot, body.confirm, None))
        except (RestoreError, TargetError) as e:
            raise HTTPException(getattr(e, "status", 422), e.message) from None

    @app.post("/api/restore/import")
    async def restore_import(body: ImportIn, request: Request):
        """Import recordings picked from an install folder (recordings/, archive/ or bin/). From another install's folder
        they come whole with new numbers, under the project with the same name, else Scratch."""
        _people_only(request)
        try:
            return await r.start(await r.plan(body.folder, "import", None, None, [(i.where, i.name) for i in body.items]))
        except (RestoreError, TargetError) as e:
            raise HTTPException(getattr(e, "status", 422), e.message) from None

    @app.post("/api/restore/go-on")
    async def restore_go_on(request: Request):
        """Go on with a restore or import that stopped or failed, where it was."""
        _people_only(request)
        try:
            return await r.go_on()
        except RestoreError as e:
            raise _http(e) from None

    @app.post("/api/restore/stop")
    async def restore_stop(request: Request):
        """Stop after the recording it's on: what's in stays."""
        _people_only(request)
        if not r.busy():
            raise HTTPException(409, "No restore is running.")
        r.stop()
        return r.report()

    return r
