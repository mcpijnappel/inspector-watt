"""A settings snapshot (#29): every table that isn't a recording's, one file per table, for a backup share.

It's generic: it asks the database which tables there are and writes each row as the JSON Postgres makes of it
(`to_jsonb`), one row per line. So it needs nothing of the app's schema and works on any version of it, also right
before migrations run ("before an update").

A table is a recording's when it has a `session_id` column (each recording's bundle holds those rows), or is
`sessions` itself. Continuous aggregates, views and TimescaleDB's own schemas are never tables in `public`.

On the share a snapshot is a folder:

    settings/<YYYYMMDDTHHMMSSZ>[-before-update]/
        <table>.jsonl         one row per line, sorted, so the same contents give the same bytes
        snapshot.json         format, app, install, why, and every file's rows, size and sha256 (written last)

It's written as `<name>.part/` and renamed when whole. The last KEEP are kept, plus every one from before an update.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

FORMAT = "inspector-watt-settings"
VERSION = 1
FOLDER = "settings"
KEEP = 10
BEFORE_UPDATE = "-before-update"
NAME = re.compile(r"^(\d{8}T\d{6}Z)(-before-update)?$")


@dataclass
class Snapshot:
    tables: dict[str, bytes] = field(default_factory=dict)  # name -> its .jsonl
    rows: dict[str, int] = field(default_factory=dict)
    same: dict[str, bytes] = field(default_factory=dict)  # name -> its rows without updated_at (for the digest)

    @property
    def digest(self) -> str:
        """The same contents, the same digest (to skip a snapshot when nothing changed since the last). A row saved
        again with the same value (only its updated_at is newer, as the bench at every start) is no change."""
        h = hashlib.sha256()
        for name in sorted(self.tables):
            h.update(name.encode() + b"\0" + hashlib.sha256(self.same.get(name, self.tables[name])).digest())
        return h.hexdigest()

    @property
    def bytes(self) -> int:
        return sum(len(b) for b in self.tables.values())


async def settings_tables(conn) -> list[str]:
    """The tables a snapshot holds: every ordinary table in public that isn't a recording's."""
    rows = await (await conn.execute("""
        SELECT c.relname AS name FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND c.relname <> 'sessions'
          AND NOT EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attname = 'session_id'
                          AND a.attnum > 0 AND NOT a.attisdropped)
        ORDER BY 1""")).fetchall()
    return [r["name"] for r in rows]


async def take(pool) -> Snapshot:
    """Read every settings table (a few MB at most: it's held in memory)."""
    snap = Snapshot()
    async with pool.connection() as conn:
        for name in await settings_tables(conn):
            rows = await (await conn.execute(
                f"""SELECT to_jsonb(t)::text AS j, (to_jsonb(t) - 'updated_at')::text AS d FROM "{name}" t
                    ORDER BY 2""")).fetchall()
            snap.tables[name] = "".join(r["j"] + "\n" for r in rows).encode()
            snap.same[name] = "".join(r["d"] + "\n" for r in rows).encode()
            snap.rows[name] = len(rows)
    return snap


def stamp(at: datetime) -> str:
    return at.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def folder_name(at: datetime, before_update: bool) -> str:
    return stamp(at) + (BEFORE_UPDATE if before_update else "")


def manifest(snap: Snapshot, app: dict, install: dict, why: str, at: datetime) -> bytes:
    files = {f"{n}.jsonl": {"table": n, "rows": snap.rows[n], "bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()}
             for n, b in snap.tables.items()}
    return json.dumps({"format": FORMAT, "version": VERSION, "app": app, "install": install, "why": why,
                       "written_at": at.astimezone(timezone.utc).isoformat(timespec="seconds"),
                       "digest": snap.digest, "files": files}, indent=1).encode()


def write(own, snap: Snapshot, app: dict, install: dict, why: str, at: datetime, before_update: bool) -> str:
    """The snapshot into this install's folder on the share (blocking: call it from a thread). Its folder's name."""
    name = folder_name(at, before_update)
    part = f"{FOLDER}/{name}.part"
    own.makedirs(part)
    for table, data in snap.tables.items():
        own.write(f"{part}/{table}.jsonl", data)
    own.write(f"{part}/snapshot.json", manifest(snap, app, install, why, at))
    final = f"{FOLDER}/{name}"
    if own.exists(final):  # two in the same second: the newer one wins
        own.delete_tree(final)
    own.rename(part, final)
    return name


def listed(own) -> list[str]:
    """The finished snapshots on the share, oldest first."""
    from .share import TargetError

    try:
        entries = own.list(FOLDER)
    except TargetError as e:
        if e.code == "not_found":
            return []
        raise
    return sorted(e.name for e in entries if e.is_dir and NAME.match(e.name))


def to_prune(names: list[str], keep: int = KEEP) -> list[str]:
    """Which snapshots go: all but the newest `keep` regular ones; every one from before an update stays."""
    regular = sorted(n for n in names if NAME.match(n) and not n.endswith(BEFORE_UPDATE))
    return regular[:-keep] if keep > 0 else regular


def prune(own, keep: int = KEEP) -> list[str]:
    """Remove the snapshots beyond `keep`, and parts left by a write that was cut off. What went."""
    from .share import TargetError

    try:
        entries = own.list(FOLDER)
    except TargetError as e:
        if e.code == "not_found":
            return []
        raise
    gone = to_prune([e.name for e in entries if e.is_dir], keep)
    gone += [e.name for e in entries if e.is_dir and e.name.endswith(".part")]
    for n in gone:
        own.delete_tree(f"{FOLDER}/{n}")
    return gone


# -- reading one back (restore.py) ---------------------------------------------------------------------------------
class SnapshotError(Exception):
    """A snapshot on the share that can't be used, said for people."""


def check(meta) -> dict:
    if not isinstance(meta, dict) or meta.get("format") != FORMAT:
        raise SnapshotError("this isn't a settings snapshot of Inspector Watt")
    v = meta.get("version")
    if not isinstance(v, int) or v < 1:
        raise SnapshotError("this snapshot has no format version: it can't be read")
    if v > VERSION:
        raise SnapshotError(f"this snapshot was written by a newer Inspector Watt (format version {v}; this one reads up to "
                            f"{VERSION}). Update this install first.")
    if not isinstance(meta.get("files"), dict):
        raise SnapshotError("this snapshot's snapshot.json has no file list: it's damaged")
    for name in meta["files"]:
        if "/" in name or not name.endswith(".jsonl"):
            raise SnapshotError(f"this snapshot lists a file that isn't allowed: {name!r}")
    return meta


def read(folder, name: str) -> tuple[dict, dict[str, list[dict]]]:
    """A finished snapshot from an install's folder (blocking): its snapshot.json and every table's rows, each file
    checked against its size and sha256."""
    if not NAME.match(name):
        raise SnapshotError(f"no snapshot called {name!r}")
    try:
        meta = check(json.loads(folder.read(f"{FOLDER}/{name}/snapshot.json")))
    except ValueError:
        raise SnapshotError("this snapshot's snapshot.json can't be read: it's damaged") from None
    tables: dict[str, list[dict]] = {}
    for fname, f in meta["files"].items():
        data = folder.read(f"{FOLDER}/{name}/{fname}")
        if len(data) != f.get("bytes") or hashlib.sha256(data).hexdigest() != f.get("sha256"):
            raise SnapshotError(f"{fname} of snapshot {name} doesn't match its checksum: it's damaged")
        try:
            tables[f.get("table") or fname[:-6]] = [json.loads(line) for line in data.decode().splitlines() if line]
        except ValueError:
            raise SnapshotError(f"{fname} of snapshot {name} can't be read") from None
    return meta, tables
