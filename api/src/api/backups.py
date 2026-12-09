"""Settings → Backups, the share part (#29, branch 2): where backups and the archive go, this install's own folder
there, and Test. Backing up itself (the runner, triggers, the bin) and archive come later; they use `own_folder`.

On the share every install keeps to its own folder:

    inspector-watt/<install name>/install.json      {id, name, version, created, last_run}

An install writes only in a folder whose install.json has its id (or a new folder, which it then claims). Another
install's folder can be read, never written, except by "take over" after a restore onto a new SD card (`take_over`,
the button comes with restore). Any install's folder may be read (`installs`).

What's kept where:
- settings `install`        {id, name}: who this install is (made the first time it's asked for)
- settings `backup_target`  {kind: none | smb | folder, smb: {server, share, folder, user, port}}
- data/secrets/smb-password the SMB password, mode 600, in a mode-700 folder: never in the database, so never in a
                            settings snapshot, dump or bundle; never sent back to the browser and never logged.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from .share import FolderTarget, SmbTarget, Target, TargetError, clean, dialect_name  # noqa: F401

log = logging.getLogger("api.backups")

BASE = "inspector-watt"
INSTALL_JSON = "install.json"
TARGET_KEY = "backup_target"
INSTALL_KEY = "install"
SETUP = "sudo sh setup.sh share"
TEST_BYTES = 8 << 20  # Test writes and reads this much, to say how fast the share is
TEST_TIMEOUT_S = 120.0
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
EMPTY_TARGET = {"kind": "none", "smb": {"server": "", "share": "", "folder": "", "user": "", "port": 445}}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def check_name(name: str) -> str:
    n = (name or "").strip().lower()
    if not NAME.match(n):
        raise HTTPException(422, "This install's name: 1 to 40 of a-z, 0-9, - and _, starting with a letter or digit.")
    return n


# -- the password file -------------------------------------------------------------------------------------------
class Secret:
    """One secret in a file only the app's user can read (mode 600, in a mode-700 folder)."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def saved(self) -> bool:
        return self.path.is_file()

    def load(self) -> str:
        try:
            return self.path.read_text()
        except OSError:
            return ""

    def save(self, value: str) -> None:
        d = self.path.parent
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(d, 0o700)
        tmp = d / f".{self.path.name}.{secrets.token_hex(4)}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            os.write(fd, value.encode())
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, self.path)

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)


# -- this install's folder ---------------------------------------------------------------------------------------
def folder_of(name: str) -> str:
    return f"{BASE}/{clean(name)}"


def read_install(target: Target, name: str) -> dict | None:
    """The install.json in inspector-watt/<name>/, or None when there's none (or it can't be read as one)."""
    try:
        data = json.loads(target.read(f"{folder_of(name)}/{INSTALL_JSON}"))
    except TargetError as e:
        if e.code == "not_found":
            return None
        raise
    except ValueError:
        return {"id": None, "name": name, "unreadable": True}
    return data if isinstance(data, dict) else {"id": None, "name": name, "unreadable": True}


def taken_error(name: str, other: dict) -> TargetError:
    last = other.get("last_run") or "never"
    return TargetError("taken", f"{BASE}/{name} on this share belongs to another install (version "
                                f"{other.get('version') or '?'}, last run {last}). Give this install another name. "
                                "Only a restore onto a new SD card takes over another install's folder.")


class OwnFolder:
    """This install's own folder on a target: made only by `claim`, so every write lands inside it. Paths are
    relative to the folder; they can't leave it (`clean` refuses "..")."""

    def __init__(self, target: Target, install: dict):
        self.t, self.install, self.base = target, install, folder_of(install["name"])

    def _p(self, path: str) -> str:
        c = clean(path)
        return f"{self.base}/{c}" if c else self.base

    def check(self) -> None:
        """Still ours? (Another install may have taken it over since.) Raises TargetError "taken"."""
        info = read_install(self.t, self.install["name"])
        if info is None or info.get("id") != self.install["id"]:
            raise taken_error(self.install["name"], info or {})

    def write(self, path: str, data: bytes) -> None:
        self.t.write(self._p(path), data)

    def open_write(self, path: str):
        return self.t.open_write(self._p(path))

    def read(self, path: str) -> bytes:
        return self.t.read(self._p(path))

    def open_read(self, path: str):
        return self.t.open_read(self._p(path))

    def rename(self, src: str, dst: str) -> None:
        self.t.rename(self._p(src), self._p(dst))

    def list(self, path: str = ""):
        return self.t.list(self._p(path))

    def exists(self, path: str) -> bool:
        return self.t.exists(self._p(path))

    def makedirs(self, path: str) -> None:
        self.t.makedirs(self._p(path))

    def delete(self, path: str) -> None:
        if clean(path) == INSTALL_JSON:
            raise TargetError("bad_path", "install.json stays")
        self.t.delete(self._p(path))

    def delete_tree(self, path: str) -> None:
        if not clean(path):
            raise TargetError("bad_path", "won't delete this install's whole folder")
        self.t.delete_tree(self._p(path))

    def free(self):
        return self.t.free()

    def record_run(self, at: str | None = None) -> None:
        """install.json's last_run (the backup runner, after a run)."""
        info = read_install(self.t, self.install["name"]) or {}
        self._write_info({**info, "last_run": at or now_iso()})

    def _write_info(self, info: dict) -> None:
        self.t.write(f"{self.base}/{INSTALL_JSON}", (json.dumps(info, indent=1) + "\n").encode())


def _install_info(install: dict, version: str, old: dict | None = None) -> dict:
    old = old or {}
    return {"id": install["id"], "name": install["name"], "version": version,
            "created": old.get("created") or now_iso(), "last_run": old.get("last_run")}


def claim(target: Target, install: dict, version: str) -> OwnFolder:
    """This install's folder, made when it isn't there. Refuses (TargetError "taken") when it is another
    install's, or holds files but no install.json that says whose."""
    name = install["name"]
    info = read_install(target, name)
    if info is None and target.exists(folder_of(name)) and target.list(folder_of(name)):
        raise TargetError("taken", f"{BASE}/{name} on this share has files but no {INSTALL_JSON}: it isn't this "
                                   "install's. Give this install another name, or move that folder away.")
    if info is not None and info.get("id") != install["id"]:
        raise taken_error(name, info)
    target.makedirs(folder_of(name))
    own = OwnFolder(target, install)
    fresh = _install_info(install, version, info)
    if info != fresh:
        own._write_info(fresh)
    return own


def take_over(target: Target, install: dict, version: str, name: str) -> OwnFolder:
    """Make another install's folder this one's (after a restore onto a new SD card: the old install is gone).
    install.json keeps whose it was. The only way to write into a folder that isn't this install's."""
    info = read_install(target, name) or {}
    install = {**install, "name": name}
    own = OwnFolder(target, install)
    target.makedirs(folder_of(name))
    out = _install_info(install, version, info)
    if info.get("id") and info["id"] != install["id"]:
        out["taken_over"] = {"from": info["id"], "at": now_iso()}
    own._write_info(out)
    return own


def rename_own(target: Target, install: dict, new_name: str) -> bool:
    """This install's folder to its new name (one rename on the share). False when it had no folder there yet."""
    old = install["name"]
    info = read_install(target, old)
    if info is None or info.get("id") != install["id"]:
        return False
    other = read_install(target, new_name)
    if other is not None or target.exists(folder_of(new_name)):
        raise taken_error(new_name, other or {}) if other else \
            TargetError("taken", f"There's a folder {BASE}/{new_name} on this share already.")
    target.rename(folder_of(old), folder_of(new_name))
    OwnFolder(target, {**install, "name": new_name})._write_info({**info, "name": new_name})
    return True


def installs(target: Target, me: str | None = None) -> list[dict]:
    """Every install folder on the share (reading any of them is allowed), this one marked."""
    try:
        entries = target.list(BASE)
    except TargetError as e:
        if e.code == "not_found":
            return []
        raise
    out = []
    for e in entries:
        if not e.is_dir:
            continue
        try:
            info = read_install(target, e.name)
        except TargetError:
            info = None
        info = info or {}
        out.append({"folder": e.name, "id": info.get("id"), "name": info.get("name") or e.name,
                    "version": info.get("version"), "last_run": info.get("last_run"),
                    "mine": bool(me) and info.get("id") == me})
    return out


# -- Test ----------------------------------------------------------------------------------------------------------
def run_test(target: Target, install: dict, version: str, size: int = TEST_BYTES, clock=time.perf_counter) -> dict:
    """Reach the share (and log in), claim this install's folder, write a test file there, read it back, delete it,
    and say how much is free. Stops at the first step that fails; every step says how it went."""
    steps: list[dict] = []
    out: dict = {"ok": False, "steps": steps, "where": None, "folder": None, "info": None, "free_bytes": None,
                 "total_bytes": None, "write_mb_s": None, "read_mb_s": None, "installs": [], "error": None}

    def step(name: str, fn):
        t0 = clock()
        try:
            r = fn()
        except TargetError as e:
            steps.append({"step": name, "ok": False, "ms": round((clock() - t0) * 1000), "code": e.code})
            raise
        steps.append({"step": name, "ok": True, "ms": round((clock() - t0) * 1000)})
        return r

    out["where"] = target.where()
    try:
        step("connect", target.connect)
        out["info"] = target.info()
        sp = step("space", target.free)
        out["free_bytes"], out["total_bytes"] = sp.free, sp.total
        own = step("folder", lambda: claim(target, install, version))
        out["folder"] = f"{BASE}/{install['name']}"
        if sp.free < size * 2:
            raise TargetError("full", f"Only {sp.free // 2**20} MB free on the share: it's full.")
        data = os.urandom(size)
        name = f".test-{secrets.token_hex(4)}"
        try:
            t0 = clock()
            step("write", lambda: own.write(name, data))
            out["write_mb_s"] = round(size / 1e6 / max(clock() - t0, 1e-6), 1)
            t0 = clock()
            back = step("read", lambda: own.read(name))
            out["read_mb_s"] = round(size / 1e6 / max(clock() - t0, 1e-6), 1)
            if hashlib.sha256(back).digest() != hashlib.sha256(data).digest():
                steps[-1]["ok"] = False
                raise TargetError("other", "The test file came back different from what was written.")
        finally:
            try:
                if own.exists(name):
                    step("delete", lambda: own.delete(name))
            except TargetError:
                pass
        out["installs"] = installs(target, install["id"])
        out["ok"] = True
    except TargetError as e:
        out["error"] = {"code": e.code, "message": e.message}
    finally:
        target.close()
    return out


# -- the api -------------------------------------------------------------------------------------------------------
class SmbIn(BaseModel):
    server: str = ""
    share: str = ""
    folder: str = ""
    user: str = ""
    port: int = Field(445, ge=1, le=65535)


class TargetIn(BaseModel):
    kind: Literal["none", "smb", "folder"]
    smb: SmbIn = SmbIn()
    # write only: None keeps the saved one; a new one replaces it (DELETE …/password forgets it)
    password: str | None = Field(None, max_length=256)
    install_name: str | None = None


@dataclass
class Deps:
    get_setting: Callable[[str], Awaitable[Any]]
    save_setting: Callable[[str, Any], Awaitable[Any]]
    machine_kind: Callable[[], str]  # "pi" | "x86" | "other"
    data_dir: Path
    backup_dir: Path  # where compose mounts BACKUP_DIR in the container
    version: str
    backup_host_dir: str | None = None  # the same folder as the computer sees it (shown on the page)


def login_key(t: dict) -> str:
    """Which login a saved password is for: server, port and user."""
    s = t["smb"]
    return f'{s["server"].lower()}:{int(s.get("port") or 445)}:{s["user"]}'


def default_name(kind: str) -> str:
    return "pi" if kind == "pi" else "pc"


class Backups:
    def __init__(self, deps: Deps):
        self.d = deps
        self.password = Secret(deps.data_dir / "secrets" / "smb-password")
        self._lock = asyncio.Lock()

    async def install(self) -> dict:
        v = await self.d.get_setting(INSTALL_KEY)
        v = v if isinstance(v, dict) else {}
        if not (v.get("id") and v.get("name")):
            v = {"id": v.get("id") or str(uuid.uuid4()), "name": v.get("name") or default_name(self.d.machine_kind())}
            await self.d.save_setting(INSTALL_KEY, v)
        return {"id": v["id"], "name": v["name"]}

    async def saved_target(self) -> dict:
        v = await self.d.get_setting(TARGET_KEY) or {}
        return {"kind": v.get("kind") or "none", "smb": {**EMPTY_TARGET["smb"], **(v.get("smb") or {})}}

    def make(self, t: dict, password: str | None = None) -> Target | None:
        """The target a setting describes (None for none). SMB with the given password; None: the saved one."""
        if t["kind"] == "folder":
            return FolderTarget(self.d.backup_dir, self.d.data_dir)
        if t["kind"] == "smb":
            s = t["smb"]
            return SmbTarget(s["server"], s["share"], s.get("folder") or "", s.get("user") or "",
                             self.load_password(t) if password is None else password, int(s.get("port") or 445))
        return None

    # the password file holds {"for": "server:port:user", "password": …}: it's used only for the login it was saved
    # for, so changing the server or user in the form never sends it to another machine
    def save_password(self, t: dict, password: str) -> None:
        self.password.save(json.dumps({"for": login_key(t), "password": password}))

    def load_password(self, t: dict) -> str:
        try:
            v = json.loads(self.password.load() or "{}")
        except ValueError:
            return ""
        return v.get("password", "") if isinstance(v, dict) and v.get("for") == login_key(t) else ""

    async def state(self) -> dict:
        t, me = await self.saved_target(), await self.install()
        where = None
        try:
            tg = self.make(t)
            where = tg.where() if tg else None
        except TargetError:
            pass
        return {"kind": t["kind"], "smb": {**t["smb"], "password_saved": t["kind"] == "smb" and bool(self.load_password(t))},
                "folder": {"path": str(self.d.backup_dir), "host_path": self.d.backup_host_dir}, "install": me, "where": where, "base": BASE,
                "setup": SETUP}

    @staticmethod
    def _target_of(body: TargetIn) -> dict:
        smb = body.smb.model_dump()
        smb["folder"] = (smb["folder"] or "").replace("\\", "/").strip().strip("/")
        smb["server"], smb["share"], smb["user"] = smb["server"].strip(), smb["share"].strip(), smb["user"].strip()
        return {"kind": body.kind, "smb": smb}

    async def save(self, body: TargetIn) -> dict:
        async with self._lock:
            t = self._target_of(body)
            if t["kind"] == "smb":
                try:
                    SmbTarget(t["smb"]["server"], t["smb"]["share"], t["smb"]["folder"])
                except TargetError as e:
                    raise HTTPException(422, e.message) from None
            old_t, me = await self.saved_target(), await self.install()
            renamed = None
            if body.install_name is not None and (new := check_name(body.install_name)) != me["name"]:
                # the folder on the share moves with the name, when it's this install's and the share stays the same
                if old_t["kind"] != "none" and old_t == t:
                    tg = self.make(old_t)
                    try:
                        renamed = await asyncio.wait_for(asyncio.to_thread(rename_own, tg, me, new), TEST_TIMEOUT_S)
                    except TargetError as e:
                        if e.code == "taken":
                            raise HTTPException(409, e.message) from None
                        raise HTTPException(502, f"The name wasn't changed: the share is needed to rename this "
                                                 f"install's folder there, and {e.message}") from None
                    except TimeoutError:
                        raise HTTPException(504, "The name wasn't changed: the share didn't answer in time.") from None
                    finally:
                        await asyncio.to_thread(tg.close)
                me = {**me, "name": new}
                await self.d.save_setting(INSTALL_KEY, me)
            if body.password:
                await asyncio.to_thread(self.save_password, t, body.password)
            await self.d.save_setting(TARGET_KEY, t)
            log.info("backup target saved: %s", t["kind"])
            return {**await self.state(), "renamed": renamed}

    async def forget_password(self) -> dict:
        await asyncio.to_thread(self.password.clear)
        return await self.state()

    async def test(self, body: TargetIn | None) -> dict:
        me = await self.install()
        if body is None:
            t, pw = await self.saved_target(), None
        else:
            t = self._target_of(body)
            # no password typed: the saved one, but only for the server and user it was saved for
            pw = body.password or None
            if body.install_name is not None and check_name(body.install_name) != me["name"]:
                raise HTTPException(409, "Save the new name first, then Test.")
        if t["kind"] == "none":
            raise HTTPException(409, "Pick a network share or a folder on this computer first.")
        try:
            tg = self.make(t, pw)
        except TargetError as e:
            raise HTTPException(422, e.message) from None
        try:
            r = await asyncio.wait_for(asyncio.to_thread(run_test, tg, me, self.d.version), TEST_TIMEOUT_S)
        except TimeoutError:
            await asyncio.to_thread(tg.close)
            r = {"ok": False, "steps": [], "where": tg.where(), "error": {
                "code": "unreachable", "message": f"The share didn't answer within {int(TEST_TIMEOUT_S)} s."}}
        log.info("backup target test: %s %s", t["kind"], "ok" if r["ok"] else (r.get("error") or {}).get("code"))
        return {**r, "kind": t["kind"], "install": me}

    async def list_installs(self) -> list[dict]:
        t, me = await self.saved_target(), await self.install()
        tg = self.make(t)
        if tg is None:
            raise HTTPException(409, "No share set up.")
        try:
            return await asyncio.wait_for(asyncio.to_thread(installs, tg, me["id"]), TEST_TIMEOUT_S)
        except TargetError as e:
            raise HTTPException(502, e.message) from None
        finally:
            await asyncio.to_thread(tg.close)


def _people_only(request: Request) -> None:
    if request.headers.get("x-pst-client") == "mcp":
        raise HTTPException(403, "agents don't change where backups go")


def setup(app: FastAPI, deps: Deps) -> Backups:
    b = Backups(deps)

    @app.get("/api/backups/share")
    async def share_state():
        """Where backups go: {kind, smb {server, share, folder, user, port, password_saved}, folder {path}, install
        {id, name}, where, base, setup}. The password itself is never sent."""
        return await b.state()

    @app.put("/api/backups/share")
    async def share_save(body: TargetIn, request: Request):
        """Save the target (and this install's name: its folder on the share is renamed with it)."""
        _people_only(request)
        return await b.save(body)

    @app.delete("/api/backups/share/password")
    async def share_forget(request: Request):
        _people_only(request)
        return await b.forget_password()

    @app.post("/api/backups/share/test")
    async def share_test(request: Request, body: TargetIn | None = None):
        """Test the saved target, or the one in the body (not saved): reach it, claim this install's folder, write,
        read and delete a test file, free space and speed. {ok, steps, info, free_bytes, write_mb_s, …, error}."""
        _people_only(request)
        return await b.test(body)

    @app.get("/api/backups/installs")
    async def share_installs():
        """The install folders on the saved share (any may be read; this one is marked mine)."""
        return await b.list_installs()

    return b
