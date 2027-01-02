"""A recording as a bundle (format v1, docs/bundle.md): everything needed to open it again on another install.

A bundle is a folder:

    manifest.json                 format, versions, the session row, its board's names, every file's size and sha256
    rows/<table>.parquet          the session's rows of every table in TABLES (without session_id)
    raw/<kind>/<start>.parquet    the full-rate files as capture wrote them, at most a minute each

It's a folder so a single minute can be read on its own (archive, later). Through the browser it travels as one zip
of that folder (stored, not compressed: Parquet is already), manifest.json last, so it can be streamed in one pass:
nothing is built in memory, and the raw files are read straight from where capture keeps them.

Import always gives the recording a new session id. Its project, revision and board are matched by name; when one of
them isn't here, it goes under Scratch. The checksums are checked, and a newer format version is refused.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import os
import queue
import re
import shutil
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import AsyncIterator

import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq
from psycopg.types.json import Jsonb

log = logging.getLogger("api.bundle")

FORMAT = "inspector-watt-recording"
VERSION = 1
APP_VERSION = os.environ.get("APP_VERSION", "dev")  # the image's (Dockerfile)
APP_GIT = os.environ.get("APP_GIT", "")

# Every table that holds a session's rows (test_bundle.py fails when one is added to the schema without being here):
# its order in the file, and whether it's a hypertable read by time (so only the session's chunks are looked at).
TABLES = {
    "events": ("id", False),
    "event_counts": ("module, kind", False),
    "findings": ("id", False),
    "raw_segments": ("start_idx, id", False),
    "log_lines": ("ts, source", True),
    "bus_messages": ("start_idx, ts", True),
    "rollup_10ms": ("ts", True),
}
# What has a session's id but isn't in a bundle, and why.
NOT_IN_BUNDLE = {
    "removed_sessions": "what's still to be deleted of a deleted session (removal.py)",
    "rollup_1s": "made from rollup_10ms by TimescaleDB: refreshed after an import",
    "rollup_1m": "made from rollup_1s",
    "rollup_1h": "made from rollup_1m",
}
NEW_IDS = {"events": "id", "findings": "id", "raw_segments": "id"}  # numbered again on import: left out of the file
SESSION_LINKS = ("project_id", "revision_id", "controller_id")  # ids of this install: the bundle has names instead
MARGIN = timedelta(hours=1)  # rows may be a little before or after their recording (as removal.py)
SAMPLES_PER_FILE = 60 * 100_000  # a raw file covers at most a minute: longer ones are split
CHUNK = 1 << 20
BATCH = 100_000

# Postgres column type -> Parquet. jsonb is kept as its JSON text; the field's metadata says pg_type.
ARROW = {"bigint": pa.int64(), "integer": pa.int32(), "smallint": pa.int16(), "real": pa.float32(),
         "double precision": pa.float64(), "text": pa.string(), "jsonb": pa.string(), "boolean": pa.bool_(),
         "timestamp with time zone": pa.timestamp("us", tz="UTC")}


class BundleError(Exception):
    """Something wrong with a bundle, said for the person who gave it."""


# -- the database side ------------------------------------------------------------------------------------------
async def columns(conn, table: str) -> list[tuple[str, str]]:
    rows = await (await conn.execute(
        "SELECT attname AS name, format_type(atttypid, atttypmod) AS type FROM pg_attribute "
        "WHERE attrelid = %s::regclass AND attnum > 0 AND NOT attisdropped ORDER BY attnum", (table,))).fetchall()
    return [(r["name"], r["type"]) for r in rows]


def session_span(s: dict) -> tuple[datetime, datetime]:
    """From before the recording's first row to after its last (as removed_sessions keeps it)."""
    end = max(s["started_at"] + timedelta(seconds=s["n_samples"] * s["sample_period_s"]), s["stopped_at"] or s["started_at"])
    return s["started_at"] - MARGIN, end + MARGIN


async def app_info(conn) -> dict:
    r = await (await conn.execute("SELECT max(version) AS v FROM schema_migrations")).fetchone()
    return {"version": APP_VERSION, "git": APP_GIT or None, "schema": (r["v"] or "").removesuffix(".sql")}


# -- writing ----------------------------------------------------------------------------------------------------
@dataclass
class Export:
    """One recording on its way into a bundle: the head of its manifest, and its raw files."""
    sid: int
    session: dict
    span: tuple[datetime, datetime]
    head: dict
    raw: list[dict]  # raw_segments rows (without id), path relative to DATA_DIR
    staging: Path  # rows and split raw files are written here first
    files: list[dict] = field(default_factory=list)
    tables: dict = field(default_factory=dict)
    raw_missing: int = 0


async def prepare(pool, data_dir: Path, sid: int, staging: Path) -> Export:
    async with pool.connection() as conn:
        s = await (await conn.execute("SELECT * FROM sessions WHERE id = %s", (sid,))).fetchone()
        if s is None:
            raise BundleError("no such session")
        row = (await (await conn.execute("SELECT to_jsonb(s) AS j FROM sessions s WHERE id = %s", (sid,))).fetchone())["j"]
        board = await (await conn.execute(
            "SELECT pj.name AS project, pj.scratch, rv.name AS revision, ct.name AS controller FROM sessions s "
            "LEFT JOIN projects pj ON pj.id = s.project_id LEFT JOIN revisions rv ON rv.id = s.revision_id "
            "LEFT JOIN controllers ct ON ct.id = s.controller_id WHERE s.id = %s", (sid,))).fetchone()
        raw = await (await conn.execute(
            "SELECT * FROM raw_segments WHERE session_id = %s ORDER BY start_idx, id", (sid,))).fetchall()
        app = await app_info(conn)
        inst = await (await conn.execute("SELECT value FROM settings WHERE key = 'install'")).fetchone()
    for k in SESSION_LINKS:
        row.pop(k, None)
    head = {"format": FORMAT, "version": VERSION, "app": app,
            "install": {"id": inst["value"].get("id"), "name": inst["value"].get("name")} if inst else None,
            "written_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "session": row,
            "board": None if board["project"] is None else {
                "project": board["project"], "scratch": board["scratch"], "revision": board["revision"],
                "controller": board["controller"]}}
    staging.mkdir(parents=True, exist_ok=True)
    return Export(sid, s, session_span(s), head, [{k: v for k, v in r.items() if k != "id"} for r in raw], staging)


def raw_name(kind: str, start_idx: int) -> str:
    return f"raw/{kind}/{start_idx:013d}.parquet"


def split_raw(src: Path, start_idx: int, dest_dir: Path, kind: str) -> list[tuple[str, Path, int, int]]:
    """A file longer than a minute (from an older capture) as minute files: (name, path, start_idx, n_samples)."""
    f = pq.ParquetFile(src)
    out, buf, first = [], [], start_idx

    def flush():
        nonlocal buf, first
        t = pa.concat_tables(buf)
        name = raw_name(kind, first)
        p = dest_dir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(t, p, compression="zstd", row_group_size=100_000)
        out.append((name, p, first, t.num_rows))
        first += t.num_rows
        buf = []
    for g in range(f.metadata.num_row_groups):
        buf.append(f.read_row_group(g))
        if sum(b.num_rows for b in buf) >= SAMPLES_PER_FILE:
            flush()
    if buf:
        flush()
    return out


async def write_table(pool, ex: Export, table: str) -> Path:
    """The session's rows of one table as rows/<table>.parquet in the staging folder. Postgres sends them as CSV,
    which pyarrow reads and writes as it comes (millions of rows a minute; nothing waits in memory)."""
    order, by_ts = TABLES[table]
    path = ex.staging / "rows" / f"{table}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    async with pool.connection() as conn:
        cols = [(c, t) for c, t in await columns(conn, table) if c not in ("session_id", NEW_IDS.get(table))]
        for c, t in cols:
            if t not in ARROW:
                raise BundleError(f"{table}.{c} is of type {t}, which bundle.py can't write yet")
        schema = pa.schema([pa.field(c, ARROW[t], metadata={"pg_type": t}) for c, t in cols])
        if table == "raw_segments":  # their paths are in the bundle now; the files that aren't there are left out
            t = pa.table({c: pa.array([r[c] for r in ex.raw], schema.field(c).type) for c, _ in cols}, schema=schema)
            await asyncio.to_thread(pq.write_table, t, path, compression="zstd")
            ex.tables[table] = {"path": f"rows/{table}.parquet", "rows": t.num_rows}
            return path
        # timestamps as microseconds since 1970 (exact, and no time zone or date style to parse)
        sel = ", ".join(f'(extract(epoch FROM "{c}") * 1000000)::bigint' if t == "timestamp with time zone" else f'"{c}"'
                        for c, t in cols)
        where, params = "session_id = %s", [ex.sid]
        if by_ts:
            where += " AND ts >= %s AND ts < %s"
            params += list(ex.span)
        pipe = _Pipe()
        reader = asyncio.create_task(asyncio.to_thread(_csv_to_parquet, pipe, schema, path))
        try:
            async with conn.cursor().copy(f"COPY (SELECT {sel} FROM {table} WHERE {where} ORDER BY {order}) "
                                          "TO STDOUT (FORMAT csv)", params) as copy:
                buf = bytearray()
                async for chunk in copy:  # a row at a time: handed on a megabyte at a time
                    buf += chunk
                    if len(buf) >= CHUNK:
                        await asyncio.to_thread(pipe.put, bytes(buf))
                        buf.clear()
            await asyncio.to_thread(pipe.put, bytes(buf))
            await asyncio.to_thread(pipe.put, None)
        except BaseException:
            pipe.stop()
            err = (await asyncio.gather(reader, return_exceptions=True))[0]
            if isinstance(err, Exception) and not isinstance(err, OSError):
                raise err  # the reader's own error, not the pipe's "it stopped"
            raise
        n = await reader
    ex.tables[table] = {"path": f"rows/{table}.parquet", "rows": n}
    return path


class _Pipe(io.RawIOBase):
    """Bytes from the database's COPY (the event loop) to pyarrow's CSV reader (a thread). It holds a few chunks at most,
    so a slow writer slows the COPY instead of filling memory."""

    def __init__(self):
        self.q: queue.Queue = queue.Queue(maxsize=8)
        self.buf = memoryview(b"")
        self.eof = self.stopped = False

    def readable(self) -> bool:
        return True

    def put(self, chunk: bytes | None) -> None:
        while not self.stopped:
            try:
                self.q.put(chunk, timeout=0.2)
                return
            except queue.Full:
                pass
        raise BundleError("the rows couldn't be written")  # the reader failed: its error is the one raised

    def stop(self) -> None:
        self.stopped = True

    def readinto(self, b) -> int:
        while not self.buf and not self.eof:
            if self.stopped:
                raise OSError("stopped")
            try:
                chunk = self.q.get(timeout=0.2)
            except queue.Empty:
                continue
            if chunk is None:
                self.eof = True
            else:
                self.buf = memoryview(chunk)
        n = min(len(b), len(self.buf))
        b[:n] = self.buf[:n]
        self.buf = self.buf[n:]
        return n


def _csv_to_parquet(pipe: _Pipe, schema: pa.Schema, path: Path) -> int:
    """Postgres CSV -> Parquet: NULL is an empty field, an empty string is "" (quoted)."""
    ts = {f.name for f in schema if pa.types.is_timestamp(f.type)}
    reading = pa.schema([pa.field(f.name, pa.int64()) if f.name in ts else f for f in schema])
    n = 0
    try:
        with pq.ParquetWriter(path, schema, compression="zstd") as w:
            try:
                rows = pacsv.open_csv(
                    pipe, read_options=pacsv.ReadOptions(column_names=reading.names, block_size=4 << 20),
                    parse_options=pacsv.ParseOptions(newlines_in_values=True),
                    convert_options=pacsv.ConvertOptions(column_types=reading, null_values=[""], strings_can_be_null=True,
                                                         quoted_strings_can_be_null=False, true_values=["t"],
                                                         false_values=["f"]))
            except pa.ArrowInvalid as e:
                if "Empty CSV file" not in str(e):
                    raise
                return 0
            for batch in rows:
                cols = [c.cast(f.type) if f.name in ts else c for c, f in zip(batch.columns, schema)]
                w.write_batch(pa.record_batch(cols, schema=schema))
                n += batch.num_rows
        return n
    finally:
        pipe.stop()


async def members(pool, data_dir: Path, ex: Export) -> AsyncIterator[tuple[str, Path]]:
    """The bundle's files in the order they're written: the raw files (ready at once), then the rows, which are made
    while the raw files go out. manifest.json isn't one of them: it comes last, from what went out."""
    kept = []
    for r in ex.raw:
        src = data_dir / r["path"]
        if not src.exists():
            ex.raw_missing += 1
            continue
        if r["n_samples"] > SAMPLES_PER_FILE:
            for name, p, start, n in await asyncio.to_thread(split_raw, src, r["start_idx"], ex.staging, r["kind"]):
                kept.append({**r, "start_idx": start, "n_samples": n, "path": name, "bytes": p.stat().st_size})
                yield name, p
            continue
        name = raw_name(r["kind"], r["start_idx"])
        kept.append({**r, "path": name})
        yield name, src
    ex.raw = kept
    for table in TABLES:
        yield f"rows/{table}.parquet", await write_table(pool, ex, table)


def manifest(ex: Export) -> bytes:
    m = {**ex.head, "tables": ex.tables, "raw_missing": ex.raw_missing,
         "bytes": sum(f["bytes"] for f in ex.files), "files": ex.files}
    return json.dumps(m, indent=1, ensure_ascii=False).encode()


def _read(f, n: int = CHUNK) -> bytes:
    return f.read(n)


class _Sink:
    """What zipfile writes into: the bytes wait here until the response takes them (zipfile needs no seeking: it
    writes a data descriptor after each file)."""

    def __init__(self):
        self.parts: list[bytes] = []

    def write(self, b) -> int:
        self.parts.append(bytes(b))
        return len(b)

    def flush(self) -> None:
        pass

    def take(self) -> bytes:
        out, self.parts = b"".join(self.parts), []
        return out


async def zip_stream(pool, data_dir: Path, ex: Export) -> AsyncIterator[bytes]:
    """The bundle as one zip, in pieces of about a megabyte. Removes the staging folder when done (or cancelled)."""
    sink = _Sink()
    try:
        zf = zipfile.ZipFile(sink, "w", zipfile.ZIP_STORED, allowZip64=True)
        async for name, path in members(pool, data_dir, ex):
            info = zipfile.ZipInfo(name, date_time=_zip_time())
            sha, size = hashlib.sha256(), 0
            with open(path, "rb") as src, zf.open(info, "w", force_zip64=path.stat().st_size > 2**31) as dst:
                while chunk := await asyncio.to_thread(_read, src):
                    sha.update(chunk)
                    size += len(chunk)
                    dst.write(chunk)
                    yield sink.take()
            ex.files.append({"path": name, "bytes": size, "sha256": sha.hexdigest()})
            yield sink.take()
        zf.writestr(zipfile.ZipInfo("manifest.json", date_time=_zip_time()), manifest(ex))
        zf.close()
        yield sink.take()
    finally:
        await asyncio.to_thread(shutil.rmtree, ex.staging, True)


async def write_folder(pool, data_dir: Path, ex: Export, dest: Path) -> dict:
    """The bundle as a folder at dest (manifest.json last: a folder without one isn't finished)."""
    try:
        async for name, path in members(pool, data_dir, ex):
            out = dest / name
            out.parent.mkdir(parents=True, exist_ok=True)
            sha, size = await asyncio.to_thread(_copy, path, out)
            ex.files.append({"path": name, "bytes": size, "sha256": sha})
        (dest / "manifest.json").write_bytes(manifest(ex))
        return json.loads(manifest(ex))
    finally:
        await asyncio.to_thread(shutil.rmtree, ex.staging, True)


def _copy(src: Path, dst: Path) -> tuple[str, int]:
    sha, size = hashlib.sha256(), 0
    with open(src, "rb") as a, open(dst, "wb") as b:
        while chunk := a.read(CHUNK):
            sha.update(chunk)
            size += len(chunk)
            b.write(chunk)
    return sha.hexdigest(), size


def _zip_time() -> tuple:
    return datetime.now(timezone.utc).timetuple()[:6]


def file_name(s: dict) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", s["name"].lower()).strip("-")[:60] or "recording"
    return f"{slug}-{s['id']}.zip"


# -- reading ----------------------------------------------------------------------------------------------------
def check_manifest(m) -> dict:
    if not isinstance(m, dict) or m.get("format") != FORMAT:
        raise BundleError("this isn't a recording exported from Inspector Watt")
    v = m.get("version")
    if not isinstance(v, int) or v < 1:
        raise BundleError("this recording's file has no format version: it can't be read")
    if v > VERSION:
        raise BundleError(f"this recording was exported by a newer Inspector Watt (format version {v}; this one reads "
                          f"up to {VERSION}). Update this install first, then import it again.")
    for k in ("session", "tables", "files"):
        if k not in m:
            raise BundleError(f"this recording's manifest has no {k}: the file is damaged")
    for f in m["files"]:
        if not _safe(f.get("path", "")):
            raise BundleError(f"the file lists a path that isn't allowed: {f.get('path')!r}")
    return m


def _safe(name: str) -> bool:
    p = Path(name)
    return bool(name) and not p.is_absolute() and ".." not in p.parts and p.parts[0] in ("rows", "raw")


def unzip(zip_path: Path, dest: Path) -> dict:
    """Unpack an uploaded bundle into dest, checking every file against the manifest. The zip shrinks while it's
    unpacked (each file is cut off its end once it's out), so it takes hardly more room than the upload itself."""
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile:
        raise BundleError("this isn't a zip file (or it's incomplete: was the upload cut off?)") from None
    with zf:
        try:
            m = json.loads(zf.read("manifest.json"))
        except KeyError:
            raise BundleError("this zip has no manifest.json: it isn't a recording exported from Inspector Watt") from None
        except ValueError:
            raise BundleError("this recording's manifest.json can't be read: the file is damaged") from None
        check_manifest(m)
        want = {f["path"]: f for f in m["files"]}
        infos = {i.filename: i for i in zf.infolist() if i.filename != "manifest.json"}
        missing = sorted(set(want) - set(infos))
        if missing:
            raise BundleError(f"{len(missing)} file(s) listed in the manifest aren't in the zip, e.g. {missing[0]}")
        with open(zip_path, "r+b") as cut:
            for info in sorted(infos.values(), key=lambda i: i.header_offset, reverse=True):
                if info.filename not in want:
                    continue  # not ours to know: left out
                f = want[info.filename]
                out = dest / info.filename
                out.parent.mkdir(parents=True, exist_ok=True)
                sha, size = hashlib.sha256(), 0
                with zf.open(info) as src, open(out, "wb") as dst:
                    while chunk := src.read(CHUNK):
                        sha.update(chunk)
                        size += len(chunk)
                        dst.write(chunk)
                if size != f["bytes"] or sha.hexdigest() != f["sha256"]:
                    raise BundleError(f"{info.filename} doesn't match its checksum: the file is damaged. Export it again.")
                cut.truncate(info.header_offset)
    return m


def check_folder(folder: Path) -> dict:
    """A bundle folder (unpacked, or on a share): its manifest, with every file checked."""
    try:
        m = check_manifest(json.loads((folder / "manifest.json").read_text()))
    except FileNotFoundError:
        raise BundleError("this folder has no manifest.json: it isn't a finished bundle") from None
    for f in m["files"]:
        p = folder / f["path"]
        if not p.exists():
            raise BundleError(f"{f['path']} is missing")
        sha, size = hashlib.sha256(), 0
        with open(p, "rb") as src:
            while chunk := src.read(CHUNK):
                sha.update(chunk)
                size += len(chunk)
        if size != f["bytes"] or sha.hexdigest() != f["sha256"]:
            raise BundleError(f"{f['path']} doesn't match its checksum: the file is damaged")
    return m


async def place(conn, board: dict | None) -> tuple[dict, dict]:
    """Where an imported recording goes here: its project, revision and board when all of them are here by name (the
    built-in Scratch project is matched as Scratch, whatever its name), else Scratch. (ids, what to tell the user)"""
    if board:
        if board.get("scratch"):
            p = await (await conn.execute("SELECT id, name FROM projects WHERE scratch")).fetchone()
        else:
            p = await (await conn.execute("SELECT id, name FROM projects WHERE lower(name) = lower(%s) AND NOT scratch",
                                          (board["project"],))).fetchone()
        r = c = None
        if p and board.get("revision") is not None:
            r = await (await conn.execute("SELECT id, name FROM revisions WHERE project_id = %s AND lower(name) = lower(%s)",
                                          (p["id"], board["revision"]))).fetchone()
        if r and board.get("controller") is not None:
            c = await (await conn.execute("SELECT id, name FROM controllers WHERE revision_id = %s AND lower(name) = lower(%s)",
                                          (r["id"], board["controller"]))).fetchone()
        if p and (board.get("revision") is None or r) and (board.get("controller") is None or c):
            return ({"project_id": p["id"], "revision_id": r["id"] if r else None, "controller_id": c["id"] if c else None},
                    {"placed": "scratch" if board.get("scratch") else "matched"})
        why = ("project" if not p else "revision" if board.get("revision") is not None and not r else "board")
    else:
        why = None
    s = await (await conn.execute("SELECT p.id, r.id AS rid FROM projects p LEFT JOIN revisions r ON r.project_id = p.id "
                                  "WHERE p.scratch ORDER BY r.id LIMIT 1")).fetchone()
    return ({"project_id": s["id"], "revision_id": s["rid"], "controller_id": None},
            {"placed": "scratch", "missing": why})


async def load(pool, data_dir: Path, folder: Path, m: dict, sid: int | None = None, archived: bool = False) -> dict:
    """Add a checked bundle folder as a new session. Its raw files are moved (not copied) out of the folder.

    An import gets a new id (sid None) and says where it came from (config.imported). A restore (restore.py) gives the
    recording's own id back (sid): it's the same recording, so its config stays as it was, Keep on this computer too.
    `archived`: its rows only, as archive.py leaves an archived recording (the full-rate files stay on the share, so the
    folder has none: rows/ is enough)."""
    session = dict(m["session"])
    old_id = session.pop("id", None)
    if session.get("status") == "running":
        session["status"] = "interrupted"
    restored = sid is not None
    async with pool.connection() as conn:
        target = [c for c, _ in await columns(conn, "sessions") if c != "id" and c not in SESSION_LINKS]
        if restored and m.get("board") is None:  # a restore: one from before projects had none, and keeps none
            ids, where = dict.fromkeys(SESSION_LINKS), {"placed": "as it was"}
        else:
            ids, where = await place(conn, m.get("board"))
        if sid is None:
            sid = (await (await conn.execute("SELECT nextval('sessions_id_seq') AS id")).fetchone())["id"]
        elif await (await conn.execute("SELECT 1 FROM sessions WHERE id = %s", (sid,))).fetchone():
            raise BundleError(f"there's a recording {sid} here already")
    config = dict(session.get("config") or {})
    config.pop("archived", None)  # an archived one's bundle (archive.py) brings every file: here it's whole
    if restored:
        if archived:
            raw = sum(f["bytes"] for f in m["files"] if f["path"].startswith("raw/"))
            config["archived"] = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "bytes": raw,
                                  "only_1s": False, "restored": True}
    else:
        config.pop("keep", None)  # Keep on this computer is this install's own mark
        config["imported"] = {"session": old_id, "install": m.get("install"), "app": m.get("app"), "board": m.get("board"),
                              "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **where}
    session["config"] = config
    keep = [c for c in target if c in session]
    raw_dir = data_dir / "sessions" / str(sid)
    try:
        if archived:  # where its files were before they went to the share (archive.py keeps these paths)
            moved = {p: f"sessions/{sid}/{p.removeprefix('raw/')}" for p in _raw_paths(folder, m)}
        else:
            moved = await asyncio.to_thread(_move_raw, folder, raw_dir)
        async with pool.connection() as conn, conn.transaction():
            cols = ", ".join(f'"{c}"' for c in keep)
            await conn.execute(
                f"INSERT INTO sessions (id, {cols}, project_id, revision_id, controller_id) "
                f"SELECT %s, {cols}, %s, %s, %s FROM jsonb_populate_record(NULL::sessions, %s)",
                (sid, ids["project_id"], ids["revision_id"], ids["controller_id"], Jsonb(session)))
            for table in TABLES:
                if table in m["tables"]:
                    await _load_table(conn, sid, folder / m["tables"][table]["path"], table, moved)
    except BaseException:
        await asyncio.to_thread(shutil.rmtree, raw_dir, True)
        raise
    s = m["session"]
    started = datetime.fromisoformat(s["started_at"])
    stopped = datetime.fromisoformat(s["stopped_at"]) if s.get("stopped_at") else None
    a, b = session_span({"started_at": started, "stopped_at": stopped, "n_samples": s.get("n_samples") or 0,
                         "sample_period_s": s.get("sample_period_s") or 1e-5})
    t = time.monotonic()
    await refresh_rollups(pool, a, b)
    log.info("session %d: its 1 s, 1 min and 1 h summaries made in %.1f s", sid, time.monotonic() - t)
    return {"id": sid, **where}


def _raw_paths(folder: Path, m: dict) -> list[str]:
    """The raw files' paths in the bundle, as rows/raw_segments.parquet lists them."""
    t = m["tables"].get("raw_segments")
    if not t:
        return []
    return [p for p in pq.read_table(folder / t["path"], columns=["path"]).column("path").to_pylist() if p]


def _move_raw(folder: Path, raw_dir: Path) -> dict[str, str]:
    """raw/<kind>/<file> -> sessions/<id>/<kind>/<file> under DATA_DIR. {bundle path: path relative to DATA_DIR}"""
    out = {}
    src = folder / "raw"
    if not src.exists():
        return out
    for kind in sorted(p for p in src.iterdir() if p.is_dir()):
        (raw_dir / kind.name).mkdir(parents=True, exist_ok=True)
        for f in sorted(kind.iterdir()):
            os.replace(f, raw_dir / kind.name / f.name)
            out[f"raw/{kind.name}/{f.name}"] = f"sessions/{raw_dir.name}/{kind.name}/{f.name}"
    return out


async def _load_table(conn, sid: int, path: Path, table: str, moved: dict[str, str]) -> None:
    """One rows/<table>.parquet into its table, as CSV that pyarrow writes (fast: no Python object per value)."""
    here = {c for c, _ in await columns(conn, table)}
    f = pq.ParquetFile(path)
    names = [n for n in f.schema_arrow.names if n in here and n != "session_id"]  # a column this install lacks: left out
    if f.metadata.num_rows == 0:
        return
    cols = ", ".join(f'"{c}"' for c in ["session_id", *names])
    async with conn.cursor().copy(f"COPY {table} ({cols}) FROM STDIN (FORMAT csv)") as copy:
        for batch in f.iter_batches(batch_size=BATCH, columns=names):
            data = await asyncio.to_thread(_csv_rows, batch, sid, moved if table == "raw_segments" else None)
            await copy.write(data)


def _csv_rows(batch: pa.RecordBatch, sid: int, moved: dict[str, str] | None) -> bytes:
    """Rows as Postgres reads CSV: every value quoted (so "" is an empty string), NULL as an empty field."""
    cols = [pa.repeat(pa.scalar(sid, pa.int64()), batch.num_rows), *batch.columns]
    names = ["session_id", *batch.schema.names]
    if moved is not None:  # the raw files' paths here
        i = names.index("path")
        cols[i] = pa.array([moved.get(p, p) for p in cols[i].to_pylist()], pa.string())
    out = io.BytesIO()
    pacsv.write_csv(pa.table(cols, names=names), out,
                    pacsv.WriteOptions(include_header=False, quoting_style="all_valid", batch_size=BATCH))
    return out.getvalue()


async def refresh_rollups(pool, a: datetime, b: datetime) -> None:
    """The 1 s, 1 min and 1 h summaries of an imported recording: TimescaleDB only refreshes recent hours by itself.
    In one batch: by default a manual refresh goes 10 buckets at a time, 25 s for five hours of 1 s summaries."""
    a = a.replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    b = b.replace(minute=0, second=0, microsecond=0) + timedelta(hours=2)
    async with pool.connection() as conn:
        for view in ("rollup_1s", "rollup_1m", "rollup_1h"):
            await conn.execute(f"CALL refresh_continuous_aggregate('{view}', %s::timestamptz, %s::timestamptz, "
                               "options => '{\"buckets_per_batch\": 0}')", (a, b))


async def import_zip(pool, data_dir: Path, zip_path: Path, work: Path) -> dict:
    folder = work / "bundle"
    t0 = time.monotonic()
    m = await asyncio.to_thread(unzip, zip_path, folder)
    t1 = time.monotonic()
    out = await load(pool, data_dir, folder, m)
    log.info("session %d imported: %.1f MB checked and unpacked in %.1f s, added in %.1f s", out["id"],
             m.get("bytes", 0) / 1e6, t1 - t0, time.monotonic() - t1)
    return {**out, "name": m["session"].get("name"), "board": m.get("board"), "from_app": m.get("app")}
