"""Where backups and the archive go (#29): a *target*. Two kinds, one interface, so the backup runner, archive and
restore don't care which it is:

- `SmbTarget`     a network share the api speaks to itself over SMB (smbprotocol, a Python client). Nothing is
                  mounted and no root is needed. It insists on SMB3, and encrypts whenever the NAS offers it.
- `FolderTarget`  a folder on this computer that compose mounts into the api (BACKUP_DIR): an NFS export or a USB
                  disk the computer mounts (`sudo sh setup.sh share`).

Paths on a target are relative, with "/" between parts, and never leave it ("..", absolute paths and the characters
SMB forbids are refused). Every call blocks: call it from a thread (asyncio.to_thread). What goes wrong is a
`TargetError` with a code the page can say something useful about:

    unreachable  the NAS or the folder can't be reached (or the mount timed out)
    login        the NAS refused the user or password
    no_share     there's no share by that name
    no_smb3      the NAS only offers SMB 1 or 2
    read_only    may not write there (read-only share or disk, or another owner)
    full         no room left
    not_found    no such file or folder
    exists       there's something by that name already (rename)
    not_set_up   nothing set up (the folder isn't there)
    bad_path     a path that isn't allowed
    other        anything else (its own message)

Writes go to "<name>.part" first and are renamed into place, so a file that's there is whole. A rename is one call on
the server or the file system (nothing is copied): archive and the bin are renames.

The password is never logged: this module logs no credentials, and smbprotocol's own debug logging is held at WARNING.
"""

from __future__ import annotations

import errno
import io
import logging
import os
import re
import shutil
import uuid
from abc import ABC, abstractmethod
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Iterator

log = logging.getLogger("api.share")
# smbprotocol and pyspnego log whole messages at DEBUG: never let them, whatever the root level is
for _name in ("smbprotocol", "smbclient", "spnego"):
    logging.getLogger(_name).setLevel(logging.WARNING)

CHUNK = 4 << 20  # bytes per write / read call (smbprotocol splits it into what the server allows)
BAD_CHARS = re.compile(r'[\\:*?"<>|\x00-\x1f]')


class TargetError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class Entry:
    name: str
    is_dir: bool
    size: int
    mtime: float


@dataclass
class Space:
    total: int
    free: int


def clean(path: str) -> str:
    """A relative path on a target, checked: "a/b/c". Refuses "..", absolute paths and characters SMB can't hold."""
    if not isinstance(path, str) or path.startswith("/") or BAD_CHARS.search(path):
        raise TargetError("bad_path", f"not a path on the share: {path!r}")
    parts = [p for p in path.split("/") if p not in ("",)]
    if any(p in (".", "..") or p != p.strip() or p.endswith(".") for p in parts):
        raise TargetError("bad_path", f"not a path on the share: {path!r}")
    return "/".join(parts)


def parent(path: str) -> str:
    return path.rpartition("/")[0]


class Target(ABC):
    """What backups, archive and restore need of a share. Paths as `clean` takes them; "" is the target's top."""

    kind: str

    def connect(self) -> None:
        """Reach it (and log in): raises TargetError. The other calls connect when they need to."""

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @abstractmethod
    def info(self) -> dict:
        """What the page shows about it: SMB version and encryption, or the folder's file system."""

    @abstractmethod
    def where(self) -> str:
        """Where it is, for people: \\\\server\\share\\folder, or the folder's path."""

    @contextmanager
    @abstractmethod
    def open_write(self, path: str) -> Iterator[BinaryIO]:
        """Write a file in one stream: it appears under its name only when the block ends without an error."""

    @contextmanager
    @abstractmethod
    def open_read(self, path: str) -> Iterator[BinaryIO]: ...

    @abstractmethod
    def rename(self, src: str, dst: str) -> None:
        """A file or folder to a new name (dst's folder must be there; dst must not). Nothing is copied."""

    @abstractmethod
    def list(self, path: str = "") -> list[Entry]: ...

    @abstractmethod
    def exists(self, path: str) -> bool: ...

    @abstractmethod
    def makedirs(self, path: str) -> None: ...

    @abstractmethod
    def delete(self, path: str) -> None:
        """One file."""

    @abstractmethod
    def delete_tree(self, path: str) -> None:
        """A folder and everything in it."""

    @abstractmethod
    def free(self) -> Space: ...

    def write(self, path: str, data: bytes) -> None:
        with self.open_write(path) as f:
            f.write(data)

    def read(self, path: str) -> bytes:
        with self.open_read(path) as f:
            return f.read()


# -- a folder on this computer -----------------------------------------------------------------------------------
FOLDER_ERRORS = {
    errno.ENOENT: "not_found", errno.ENOTDIR: "not_found", errno.EEXIST: "exists", errno.ENOTEMPTY: "exists",
    errno.EACCES: "read_only", errno.EPERM: "read_only", errno.EROFS: "read_only",
    errno.ENOSPC: "full", errno.EDQUOT: "full",
    errno.ETIMEDOUT: "unreachable", errno.EHOSTDOWN: "unreachable", errno.EHOSTUNREACH: "unreachable",
    errno.ESTALE: "unreachable", errno.EIO: "unreachable", errno.ENODEV: "unreachable", errno.ELOOP: "unreachable",
}
FOLDER_WORDS = {
    "read_only": "The app may not write in {where}: a read-only disk or export, or a folder of another user "
                 "(the app writes as user id {uid}).",
    "full": "{where} is full.",
    "unreachable": "{where} can't be reached: is the NAS or the disk there? ({detail})",
    "not_found": "Not found on {where}: {path}",
    "exists": "Already there on {where}: {path}",
}


def mount_of(path: Path, mountinfo: str) -> dict | None:
    """The mount a path lies on, from /proc/self/mountinfo: {point, fstype, source}."""
    best = None
    p = str(path).rstrip("/") or "/"
    for line in mountinfo.splitlines():
        a, _, b = line.partition(" - ")
        f, g = a.split(), b.split()
        if len(f) < 5 or len(g) < 2:
            continue
        point = f[4].replace("\\040", " ")
        if p == point or p.startswith(point.rstrip("/") + "/") or point == "/":
            if best is None or len(point) >= len(best["point"]):  # the deepest one; the last of equals is on top
                best = {"point": point, "fstype": g[0], "source": g[1]}
    return best


class FolderTarget(Target):
    kind = "folder"

    def __init__(self, root: str | Path, data_dir: str | Path | None = None, mountinfo: str = "/proc/self/mountinfo"):
        self.root, self.data_dir, self.mountinfo = Path(root), Path(data_dir) if data_dir else None, Path(mountinfo)

    def where(self) -> str:
        return str(self.root)

    def _p(self, path: str) -> Path:
        c = clean(path)
        return self.root / c if c else self.root

    def _err(self, e: OSError, path: str = "") -> TargetError:
        code = FOLDER_ERRORS.get(e.errno or 0, "other")
        words = FOLDER_WORDS.get(code)
        msg = words.format(where=self.root, uid=os.getuid(), path=path, detail=e.strerror or e) if words else \
            f"{self.root}: {e.strerror or e}"
        return TargetError(code, msg)

    def connect(self) -> None:
        if not self.root.is_dir():
            raise TargetError("not_set_up", f"There's no folder {self.root} in the app. Set it up on the computer: "
                                            "sudo sh setup.sh share")
        try:
            os.listdir(self.root)  # an automount mounts now (or times out)
        except OSError as e:
            raise self._err(e) from e

    def info(self) -> dict:
        out: dict = {"path": str(self.root), "fstype": None, "source": None, "same_disk": None}
        try:
            m = mount_of(self.root, self.mountinfo.read_text())
        except OSError:
            m = None
        if m:
            out.update(fstype=m["fstype"], source=m["source"])
        if self.data_dir is not None:
            try:
                out["same_disk"] = os.stat(self.root).st_dev == os.stat(self.data_dir).st_dev
            except OSError:
                pass
        return out

    @contextmanager
    def open_write(self, path: str):
        dst = self._p(path)
        tmp = dst.with_name(dst.name + ".part")
        try:
            f = open(tmp, "wb")
        except OSError as e:
            raise self._err(e, path) from e
        try:
            with f:
                yield f
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, dst)
        except BaseException as e:
            with suppress(OSError):
                tmp.unlink(missing_ok=True)
            if isinstance(e, OSError):
                raise self._err(e, path) from e
            raise

    @contextmanager
    def open_read(self, path: str):
        try:
            f = open(self._p(path), "rb")
        except OSError as e:
            raise self._err(e, path) from e
        with f:
            yield f

    def rename(self, src: str, dst: str) -> None:
        s, d = self._p(src), self._p(dst)
        if d.exists():
            raise TargetError("exists", f"Already there on {self.root}: {dst}")
        try:
            os.rename(s, d)
        except OSError as e:
            raise self._err(e, src) from e

    def list(self, path: str = "") -> list[Entry]:
        out = []
        try:
            with os.scandir(self._p(path)) as it:
                for e in it:
                    st = e.stat(follow_symlinks=False)
                    out.append(Entry(e.name, e.is_dir(follow_symlinks=False), st.st_size, st.st_mtime))
        except OSError as e:
            raise self._err(e, path) from e
        return sorted(out, key=lambda e: e.name)

    def exists(self, path: str) -> bool:
        try:
            os.stat(self._p(path))
            return True
        except FileNotFoundError:
            return False
        except OSError as e:
            raise self._err(e, path) from e

    def makedirs(self, path: str) -> None:
        try:
            self._p(path).mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise self._err(e, path) from e

    def delete(self, path: str) -> None:
        try:
            self._p(path).unlink()
        except OSError as e:
            raise self._err(e, path) from e

    def delete_tree(self, path: str) -> None:
        if not clean(path):
            raise TargetError("bad_path", "won't delete the whole target")
        try:
            shutil.rmtree(self._p(path))
        except OSError as e:
            raise self._err(e, path) from e

    def free(self) -> Space:
        try:
            st = os.statvfs(self.root)
        except OSError as e:
            raise self._err(e) from e
        return Space(st.f_blocks * st.f_frsize, st.f_bavail * st.f_frsize)


# -- a network share over SMB ------------------------------------------------------------------------------------
# NTSTATUS values smbprotocol has no name for
STATUS_ACCESS_DENIED = 0xC0000022
STATUS_MEDIA_WRITE_PROTECTED = 0xC00000A2
STATUS_QUOTA_EXCEEDED = 0xC0000044
STATUS_DISK_FULL = 0xC000007F
STATUS_OBJECT_NAME_NOT_FOUND = 0xC0000034
STATUS_OBJECT_PATH_NOT_FOUND = 0xC000003A
STATUS_NO_SUCH_FILE = 0xC000000F
STATUS_OBJECT_NAME_COLLISION = 0xC0000035
STATUS_BAD_NETWORK_NAME = 0xC00000CC
STATUS_NOT_FOUND = 0xC0000225  # what smbclient says for a share that isn't there (after looking for DFS)
STATUS_LOGON_FAILURE = 0xC000006D
LOGIN_STATUSES = {STATUS_LOGON_FAILURE, 0xC000006A, 0xC0000064, 0xC0000071, 0xC0000072, 0xC0000234, 0xC000006E,
                  0xC000006F, 0xC0000070, 0xC0000193, 0xC0000224}  # wrong password, no such user, expired, disabled…
SMB_STATUS = {STATUS_ACCESS_DENIED: "read_only", STATUS_MEDIA_WRITE_PROTECTED: "read_only",
              STATUS_QUOTA_EXCEEDED: "full", STATUS_DISK_FULL: "full",
              STATUS_OBJECT_NAME_NOT_FOUND: "not_found", STATUS_OBJECT_PATH_NOT_FOUND: "not_found",
              STATUS_NO_SUCH_FILE: "not_found", STATUS_NOT_FOUND: "not_found", STATUS_OBJECT_NAME_COLLISION: "exists",
              STATUS_BAD_NETWORK_NAME: "no_share"}
HOST = re.compile(r"^[A-Za-z0-9._\-\[\]:]{1,253}$")
SHARE = re.compile(r'^[^\\/:*?"<>|\x00-\x1f]{1,80}$')


def dialect_name(d: int) -> str:
    """0x0311 -> "3.1.1", 0x0300 -> "3.0", 0x0210 -> "2.1"."""
    major, minor, patch = d >> 8, (d >> 4) & 0xF, d & 0xF
    return f"{major}.{minor}.{patch}" if patch else f"{major}.{minor}"


class SmbTarget(Target):
    kind = "smb"

    def __init__(self, server: str, share: str, folder: str = "", user: str = "", password: str = "",
                 port: int = 445, timeout: float = 15.0):
        server, share = (server or "").strip(), (share or "").strip().strip("/\\")
        if not HOST.match(server):
            raise TargetError("bad_path", "Give the NAS's name or address (no \\\\ or slashes).")
        if not SHARE.match(share):
            raise TargetError("bad_path", "Give the share's name, as the NAS shows it.")
        self.server, self.share, self.port, self.timeout = server, share, int(port), timeout
        self.folder = clean((folder or "").replace("\\", "/").strip("/"))
        self.user, self._password = user, password
        self._cache: dict = {}
        self._session = None

    def __repr__(self) -> str:  # never the password
        return f"SmbTarget({self.where()!r}, user={self.user!r})"

    def where(self) -> str:
        return "\\\\" + "\\".join([self.server, self.share, *([self.folder.replace("/", "\\")] if self.folder else [])])

    def _unc(self, path: str = "") -> str:
        parts = [p for p in (self.folder, clean(path)) if p]
        return "\\\\" + "\\".join([self.server, self.share, *[p.replace("/", "\\") for p in parts]])

    def _kw(self) -> dict:
        return {"port": self.port, "connection_cache": self._cache}

    # connecting -----------------------------------------------------------------------------------------------
    def _alive(self) -> bool:
        conn = next(iter(self._cache.values()), None)
        return self._session is not None and conn is not None and conn.transport.connected

    def connect(self) -> None:
        if self._alive():
            return
        from smbprotocol.connection import Connection, Dialects
        from smbprotocol.exceptions import (SMBAuthenticationError, SMBConnectionClosed, SMBException,
                                             SMBResponseException)
        import smbclient

        self.close()
        conn = Connection(uuid.uuid4(), self.server, self.port, require_signing=True)
        try:
            conn.connect(timeout=self.timeout)
        except (OSError, ValueError, SMBException) as e:
            raise TargetError("unreachable", f"Can't reach {self.server} (port {self.port}): {_reason(e)}") from None
        if conn.dialect < Dialects.SMB_3_0_0:
            conn.disconnect(True)
            raise TargetError("no_smb3", f"{self.server} only offers SMB {dialect_name(conn.dialect)}. The app needs "
                                         "SMB3 (SMB 3.0 or newer): turn it on in the NAS's settings.")
        self._cache[f"{self.server.lower()}:{self.port}"] = conn
        try:
            self._session = smbclient.register_session(
                self.server, username=self.user or None, password=self._password or None, port=self.port,
                encrypt=True if conn.supports_encryption else None, connection_cache=self._cache)
        except SMBResponseException as e:
            self.close()
            if e.status in LOGIN_STATUSES:
                raise TargetError("login", f"{self.server} refused user {self.user or '(none)'}: check the user "
                                           "and password.") from None
            raise TargetError("other", f"Logging in to {self.server} failed: {_reason(e)}") from None
        except SMBAuthenticationError:
            self.close()
            raise TargetError("login", f"{self.server} refused user {self.user or '(none)'}: check the user and "
                                       "password.") from None
        except (SMBConnectionClosed, OSError) as e:
            self.close()
            raise TargetError("unreachable", f"Lost {self.server} while logging in: {_reason(e)}") from None
        except Exception as e:  # pyspnego: no way to log in with what was given
            self.close()
            raise TargetError("login", f"Couldn't log in to {self.server} as {self.user or '(none)'}: "
                                       f"{_reason(e)}") from None
        try:
            smbclient.stat(self._unc_share(), **self._kw())
        except Exception as e:
            err = self._err(e)
            self.close()
            if err.code == "read_only":
                raise TargetError("login", f"User {self.user} may not open the share {self.share}.") from None
            if err.code in ("not_found", "no_share"):
                raise TargetError("no_share", f"{self.server} has no share called {self.share}.") from None
            raise err from None

    def _unc_share(self) -> str:
        return f"\\\\{self.server}\\{self.share}"

    def close(self) -> None:
        for conn in list(self._cache.values()):
            try:
                conn.disconnect(True)
            except Exception:
                pass
        self._cache.clear()
        self._session = None

    def info(self) -> dict:
        self.connect()
        s = self._session
        return {"server": self.server, "share": self.share, "dialect": dialect_name(s.connection.dialect),
                "encrypted": bool(s.encrypt_data), "signed": bool(s.signing_required or s.encrypt_data)}

    def _err(self, e: Exception, path: str = "") -> TargetError:
        if isinstance(e, TargetError):
            return e
        from smbprotocol.exceptions import SMBConnectionClosed, SMBOSError, SMBResponseException

        status = getattr(e, "ntstatus", None) if isinstance(e, SMBOSError) else \
            getattr(e, "status", None) if isinstance(e, SMBResponseException) else None
        code = SMB_STATUS.get(status or 0)
        where = self.where()
        if code == "read_only":
            here = where + ("\\" + clean(path).replace("/", "\\") if path else "")
            return TargetError(code, f"User {self.user} may not write in {here}: a "
                                     "read-only share, or no write rights for this user.")
        if code == "full":
            return TargetError(code, f"The share {self.share} is full (or this user's quota is used up).")
        if code == "no_share":
            return TargetError(code, f"{self.server} has no share called {self.share}.")
        if code == "not_found":
            return TargetError(code, f"Not found on {where}: {path}")
        if code == "exists":
            return TargetError(code, f"Already there on {where}: {path}")
        if isinstance(e, (SMBConnectionClosed, ConnectionError, TimeoutError)) or \
                (isinstance(e, OSError) and not isinstance(e, SMBOSError)):
            self.close()
            return TargetError("unreachable", f"Lost the connection to {self.server}: {_reason(e)}")
        return TargetError("other", f"{where}: {_reason(e)}")

    def _do(self, fn, path: str = ""):
        """One call, connected first; a dropped connection is tried once more."""
        for attempt in (0, 1):
            self.connect()
            try:
                return fn()
            except Exception as e:
                err = self._err(e, path)
                if err.code == "unreachable" and attempt == 0:
                    continue
                raise err from None

    # the interface ----------------------------------------------------------------------------------------------
    @contextmanager
    def open_write(self, path: str):
        import smbclient

        unc = self._unc(path)
        tmp = unc + ".part"
        f = self._do(lambda: smbclient.open_file(tmp, mode="wb", buffering=CHUNK, **self._kw()), path)
        try:
            yield _Guard(f, self, path)
            try:
                f.close()
            except Exception as e:
                raise self._err(e, path) from None
            self._do(lambda: smbclient.replace(tmp, unc, **self._kw()), path)
        except BaseException:
            with suppress(Exception):
                f.close()
            with suppress(Exception):
                smbclient.remove(tmp, **self._kw())
            raise

    @contextmanager
    def open_read(self, path: str):
        import smbclient

        f = self._do(lambda: smbclient.open_file(self._unc(path), mode="rb", buffering=CHUNK, **self._kw()), path)
        try:
            yield _Guard(f, self, path)
        finally:
            try:
                f.close()
            except Exception:
                pass

    def rename(self, src: str, dst: str) -> None:
        import smbclient

        self._do(lambda: smbclient.rename(self._unc(src), self._unc(dst), **self._kw()), src)

    def list(self, path: str = "") -> list[Entry]:
        import smbclient

        def scan():
            out = []
            for e in smbclient.scandir(self._unc(path), **self._kw()):
                # from the listing itself: e.stat() may ask the server again without this target's port
                i = e.smb_info
                mtime = i.last_write_time.timestamp() if hasattr(i.last_write_time, "timestamp") else 0.0
                out.append(Entry(e.name, bool(i.file_attributes & 0x10), int(i.end_of_file), mtime))
            return out
        return sorted(self._do(scan, path), key=lambda e: e.name)

    def exists(self, path: str) -> bool:
        import smbclient

        try:
            self._do(lambda: smbclient.stat(self._unc(path), **self._kw()), path)
            return True
        except TargetError as e:
            if e.code == "not_found":
                return False
            raise

    def makedirs(self, path: str) -> None:
        import smbclient

        self._do(lambda: smbclient.makedirs(self._unc(path), exist_ok=True, **self._kw()), path)

    def delete(self, path: str) -> None:
        import smbclient

        self._do(lambda: smbclient.remove(self._unc(path), **self._kw()), path)

    def delete_tree(self, path: str) -> None:
        if not clean(path):
            raise TargetError("bad_path", "won't delete the whole target")
        for e in self.list(path):
            sub = f"{clean(path)}/{e.name}"
            if e.is_dir:
                self.delete_tree(sub)
            else:
                self.delete(sub)
        import smbclient

        self._do(lambda: smbclient.rmdir(self._unc(path), **self._kw()), path)

    def free(self) -> Space:
        import smbclient

        r = self._do(lambda: smbclient.stat_volume(self._unc_share(), **self._kw()))
        return Space(int(r.total_size), int(r.caller_available_size))


class _Guard(io.RawIOBase):
    """A file on the share whose errors come out as TargetError."""

    def __init__(self, f, target: SmbTarget, path: str):
        self.f, self.t, self.path = f, target, path

    def write(self, b):
        try:
            return self.f.write(b)
        except Exception as e:
            raise self.t._err(e, self.path) from None

    def read(self, n=-1):
        try:
            return self.f.read(n)
        except Exception as e:
            raise self.t._err(e, self.path) from None

    def readinto(self, b):
        data = self.read(len(b))
        b[:len(data)] = data
        return len(data)

    def seek(self, pos, whence=0):  # Parquet reads its footer, then only the row groups asked for (archive)
        try:
            return self.f.seek(pos, whence)
        except Exception as e:
            raise self.t._err(e, self.path) from None

    def tell(self):
        return self.f.tell()

    def seekable(self):
        return self.f.seekable()

    def readable(self):
        return self.f.readable()

    def writable(self):
        return self.f.writable()


def _reason(e: BaseException) -> str:
    s = str(e).strip() or type(e).__name__
    return s if len(s) < 300 else s[:300] + "…"
