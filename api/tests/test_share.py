"""Backup targets (share.py) and this install's folder on them (backups.py).

- The folder target on a temp dir.
- SMB against a throwaway Samba server: the api's test image has Samba installed, and the `samba` fixture starts smbd
  (as root, on a high port, everything in a temp dir) with a share, a read-only share and a user. A second smbd that
  only offers SMB 2.1 checks that SMB3 is required. Without smbd (or not root) those tests are skipped.
- The guard: an install writes only in its own folder.
- The api: the password is never sent back or logged, and an agent can't change the target.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import socket
import stat
import subprocess
import tempfile
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import backups, share
from api.backups import BASE, OwnFolder, claim, installs, rename_own, run_test, take_over
from api.share import FolderTarget, SmbTarget, TargetError, clean, mount_of

PASSWORD = "Pw-only-in-the-file-7f3a!"
ME = {"id": "11111111-1111-1111-1111-111111111111", "name": "pi"}
OTHER = {"id": "22222222-2222-2222-2222-222222222222", "name": "pc"}


# -- paths -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("bad", ["../x", "a/../b", "/abs", "a\\b", "a:b", "a/./b", "x*", "a/b ", "dot."])
def test_paths_never_leave_the_target(bad):
    with pytest.raises(TargetError) as e:
        clean(bad)
    assert e.value.code == "bad_path"


def test_clean_paths():
    assert clean("") == "" and clean("a//b/") == "a/b" and clean("inspector-watt/pi/install.json") == \
        "inspector-watt/pi/install.json"


# -- the folder target -------------------------------------------------------------------------------------------
@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "backup"
    root.mkdir()
    return FolderTarget(root, tmp_path / "data")


def exercise(t):
    """The whole interface, the same for both kinds."""
    t.connect()
    t.makedirs("a/b")
    t.write("a/b/one.bin", b"x" * 1000)
    assert t.read("a/b/one.bin") == b"x" * 1000
    with t.open_write("a/b/two.bin") as f:
        for _ in range(3):
            f.write(b"y" * 100_000)
    with t.open_read("a/b/two.bin") as f:
        assert len(f.read()) == 300_000
    names = {e.name: e for e in t.list("a/b")}
    assert set(names) == {"one.bin", "two.bin"} and names["two.bin"].size == 300_000 and not names["one.bin"].is_dir
    assert t.exists("a/b/one.bin") and not t.exists("a/b/nope")
    # renames: a file, and a whole folder (archive and the bin move bundle folders)
    t.rename("a/b/one.bin", "a/b/uno.bin")
    t.makedirs("c")
    t.rename("a/b", "c/b")
    assert [e.name for e in t.list("c/b")] == ["two.bin", "uno.bin"]
    with pytest.raises(TargetError) as e:
        t.rename("c/b/two.bin", "c/b/uno.bin")
    assert e.value.code == "exists"
    with pytest.raises(TargetError) as e:
        t.read("c/b/nope.bin")
    assert e.value.code == "not_found"
    t.delete("c/b/uno.bin")
    t.delete_tree("c")
    assert not t.exists("c")
    with pytest.raises(TargetError):
        t.delete_tree("")
    sp = t.free()
    assert sp.total > 0 and 0 <= sp.free <= sp.total


def test_folder_target_does_everything(folder):
    exercise(folder)
    assert folder.where().endswith("/backup")


def test_a_failed_write_leaves_nothing(folder):
    with pytest.raises(RuntimeError):
        with folder.open_write("half.bin") as f:
            f.write(b"some")
            raise RuntimeError("cut off")
    assert folder.list("") == []


def test_a_written_file_is_whole_or_not_there(folder):
    folder.write("f.bin", b"old")
    with folder.open_write("f.bin") as f:
        f.write(b"new")
        assert folder.read("f.bin") == b"old"  # still the old one until the write is done
    assert folder.read("f.bin") == b"new"


def test_folder_not_set_up(tmp_path):
    with pytest.raises(TargetError) as e:
        FolderTarget(tmp_path / "missing").connect()
    assert e.value.code == "not_set_up" and "setup.sh share" in e.value.message


@pytest.mark.skipif(os.getuid() == 0, reason="root may write anywhere")
def test_folder_read_only(folder):
    os.chmod(folder.root, 0o555)
    try:
        with pytest.raises(TargetError) as e:
            folder.write("x", b"1")
        assert e.value.code == "read_only"
    finally:
        os.chmod(folder.root, 0o755)


def test_folder_errors_are_named(folder):
    import errno
    assert folder._err(OSError(errno.ENOSPC, "No space left on device")).code == "full"
    assert folder._err(OSError(errno.EROFS, "Read-only file system")).code == "read_only"
    assert folder._err(OSError(errno.ETIMEDOUT, "timed out")).code == "unreachable"


def test_folder_says_what_it_is_mounted_on(folder, tmp_path):
    mi = tmp_path / "mountinfo"
    mi.write_text("22 1 0:21 / / rw - overlay overlay rw\n"
                  f"30 22 0:50 / {folder.root} rw,relatime shared:1 - nfs4 nas:/export/backups rw\n")
    folder.mountinfo = mi
    info = folder.info()
    assert info["fstype"] == "nfs4" and info["source"] == "nas:/export/backups"
    assert info["same_disk"] is None  # no data folder to compare with
    (tmp_path / "data").mkdir()
    assert folder.info()["same_disk"] is True  # both on the test's tmp disk: it warns


def test_mount_of_picks_the_deepest():
    mi = ("1 0 0:1 / / rw - ext4 /dev/sda1 rw\n"
          "2 1 0:2 / /backup rw - autofs systemd-1 rw\n"
          "3 2 0:3 / /backup rw - exfat /dev/sdb1 rw\n")
    assert mount_of(Path("/backup"), mi)["fstype"] == "exfat"
    assert mount_of(Path("/backup/x"), mi)["fstype"] == "exfat"
    assert mount_of(Path("/data"), mi)["fstype"] == "ext4"


# -- this install's folder ---------------------------------------------------------------------------------------
def test_claim_makes_the_folder_with_install_json(folder):
    own = claim(folder, ME, "1.2.3")
    info = json.loads(folder.read(f"{BASE}/pi/install.json"))
    assert info["id"] == ME["id"] and info["name"] == "pi" and info["version"] == "1.2.3" and info["last_run"] is None
    own.makedirs("recordings/12")
    own.write("recordings/12/manifest.json", b"{}")
    assert folder.exists(f"{BASE}/pi/recordings/12/manifest.json")
    own.record_run("2026-12-08T03:00:00+00:00")
    assert json.loads(folder.read(f"{BASE}/pi/install.json"))["last_run"] == "2026-12-08T03:00:00+00:00"
    claim(folder, ME, "1.2.4")  # again: ours, the version moves on, last run stays
    info = json.loads(folder.read(f"{BASE}/pi/install.json"))
    assert info["version"] == "1.2.4" and info["last_run"] == "2026-12-08T03:00:00+00:00"


def test_never_into_another_installs_folder(folder):
    claim(folder, OTHER | {"name": "pi"}, "1.0")
    with pytest.raises(TargetError) as e:
        claim(folder, ME, "1.2.3")
    assert e.value.code == "taken" and "another install" in e.value.message
    assert json.loads(folder.read(f"{BASE}/pi/install.json"))["id"] == OTHER["id"]  # untouched


def test_never_into_a_folder_without_install_json(folder):
    folder.makedirs(f"{BASE}/pi/recordings")
    with pytest.raises(TargetError) as e:
        claim(folder, ME, "1")
    assert e.value.code == "taken"
    folder.delete_tree(f"{BASE}/pi")
    folder.makedirs(f"{BASE}/pi")  # an empty one is fine
    claim(folder, ME, "1")


def test_own_folder_paths_stay_inside(folder):
    own = claim(folder, ME, "1")
    for bad in ("../pc/x", "/etc/x"):
        with pytest.raises(TargetError):
            own.write(bad, b"x")
    with pytest.raises(TargetError):
        own.delete("install.json")
    with pytest.raises(TargetError):
        own.delete_tree("")


def test_taken_over_since_is_noticed(folder):
    own = claim(folder, ME, "1")
    take_over(folder, OTHER, "2", "pi")  # a restore elsewhere took it over
    with pytest.raises(TargetError) as e:
        own.check()
    assert e.value.code == "taken"


def test_take_over_after_a_restore(folder):
    claim(folder, OTHER, "1.0")  # the old install's folder "pc"
    own = take_over(folder, ME, "1.2", "pc")
    info = json.loads(folder.read(f"{BASE}/pc/install.json"))
    assert info["id"] == ME["id"] and info["taken_over"]["from"] == OTHER["id"]
    own.check()
    claim(folder, ME | {"name": "pc"}, "1.2")  # now it's ours


def test_reading_any_installs_folder(folder):
    claim(folder, ME, "1")
    claim(folder, OTHER, "1")
    seen = {i["name"]: i for i in installs(folder, ME["id"])}
    assert seen["pi"]["mine"] and not seen["pc"]["mine"] and seen["pc"]["id"] == OTHER["id"]
    assert folder.read(f"{BASE}/pc/install.json")  # reading another install's files is allowed


def test_no_installs_yet(folder):
    assert installs(folder) == []


def test_rename_own_folder(folder):
    claim(folder, ME, "1")
    assert rename_own(folder, ME, "bench") is True
    assert json.loads(folder.read(f"{BASE}/bench/install.json"))["name"] == "bench"
    assert not folder.exists(f"{BASE}/pi")
    claim(folder, OTHER, "1")
    with pytest.raises(TargetError) as e:
        rename_own(folder, ME | {"name": "bench"}, "pc")
    assert e.value.code == "taken"
    assert rename_own(folder, ME | {"name": "nowhere"}, "x") is False


def test_test_reports_each_step(folder):
    r = run_test(folder, ME, "1", size=1 << 20)
    assert r["ok"], r
    assert [s["step"] for s in r["steps"]] == ["connect", "space", "folder", "write", "read", "delete"]
    assert r["write_mb_s"] > 0 and r["read_mb_s"] > 0 and r["free_bytes"] > 0
    assert [e.name for e in folder.list(f"{BASE}/pi")] == ["install.json"]  # the test file is gone
    assert [i["name"] for i in r["installs"]] == ["pi"]


def test_test_stops_at_another_installs_folder(folder):
    claim(folder, OTHER | {"name": "pi"}, "1")
    r = run_test(folder, ME, "1", size=1 << 16)
    assert not r["ok"] and r["error"]["code"] == "taken" and r["steps"][-1] == {**r["steps"][-1], "step": "folder",
                                                                                 "ok": False}


def test_test_says_full(folder, monkeypatch):
    monkeypatch.setattr(folder, "free", lambda: share.Space(10 << 30, 1 << 20))
    r = run_test(folder, ME, "1", size=8 << 20)
    assert not r["ok"] and r["error"]["code"] == "full"


# -- the password file -------------------------------------------------------------------------------------------
def test_secret_is_mode_600_in_a_700_folder(tmp_path):
    s = backups.Secret(tmp_path / "secrets" / "smb-password")
    s.save(PASSWORD)
    assert stat.S_IMODE(os.stat(s.path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(s.path.parent).st_mode) == 0o700
    assert s.load() == PASSWORD
    s.save("other")
    assert s.load() == "other" and [p.name for p in s.path.parent.iterdir()] == ["smb-password"]
    s.clear()
    assert not s.saved() and s.load() == ""


# -- the api -------------------------------------------------------------------------------------------------------
class Settings(dict):
    async def get(self, k):
        return json.loads(json.dumps(super().get(k)))

    async def save(self, k, v):
        self[k] = json.loads(json.dumps(v))
        return v


def make_app(tmp_path, kind="pi"):
    st = Settings()
    (tmp_path / "backup").mkdir(exist_ok=True)
    deps = backups.Deps(st.get, st.save, lambda: kind, tmp_path / "data", tmp_path / "backup", "1.2.3")
    app = FastAPI()
    b = backups.setup(app, deps)
    return TestClient(app), st, b


SMB_FORM = {"kind": "smb", "smb": {"server": "nas.example", "share": "backups", "folder": "lab", "user": "watt"}}


def test_api_names_this_install_once(tmp_path):
    c, st, _ = make_app(tmp_path)
    a = c.get("/api/backups/share").json()
    assert a["install"]["name"] == "pi" and a["kind"] == "none" and a["setup"] == "sudo sh setup.sh share"
    assert c.get("/api/backups/share").json()["install"]["id"] == a["install"]["id"]
    (tmp_path / "x86").mkdir()
    c2, _, _ = make_app(tmp_path / "x86", kind="x86")
    assert c2.get("/api/backups/share").json()["install"]["name"] == "pc"


def test_api_password_never_comes_back(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    c, st, b = make_app(tmp_path)
    r = c.put("/api/backups/share", json={**SMB_FORM, "password": PASSWORD})
    assert r.status_code == 200, r.text
    assert PASSWORD not in r.text and r.json()["smb"]["password_saved"] is True
    assert r.json()["where"] == "\\\\nas.example\\backups\\lab"
    for resp in (c.get("/api/backups/share"), c.put("/api/backups/share", json=SMB_FORM)):
        assert PASSWORD not in resp.text and resp.json()["smb"]["password_saved"] is True  # None keeps it
    assert PASSWORD not in json.dumps(dict(st))  # not in the database (so never in a dump or snapshot)
    f = tmp_path / "data" / "secrets" / "smb-password"
    assert stat.S_IMODE(f.stat().st_mode) == 0o600 and PASSWORD in f.read_text()
    t = c.post("/api/backups/share/test")  # nothing listens at nas.example: unreachable, quickly
    assert PASSWORD not in t.text
    assert PASSWORD not in caplog.text
    assert c.delete("/api/backups/share/password").json()["smb"]["password_saved"] is False
    assert not f.exists()


def test_api_saved_password_only_for_its_login(tmp_path):
    c, st, b = make_app(tmp_path)
    c.put("/api/backups/share", json={**SMB_FORM, "password": PASSWORD})
    other = {**SMB_FORM, "smb": {**SMB_FORM["smb"], "server": "elsewhere.example"}}
    assert c.put("/api/backups/share", json=other).json()["smb"]["password_saved"] is False
    assert b.make(st["backup_target"])._password == ""  # never sent to another server
    assert c.put("/api/backups/share", json=SMB_FORM).json()["smb"]["password_saved"] is True


def test_api_refuses_agents_and_bad_input(tmp_path):
    c, _, _ = make_app(tmp_path)
    h = {"x-pst-client": "mcp"}
    assert c.put("/api/backups/share", json=SMB_FORM, headers=h).status_code == 403
    assert c.post("/api/backups/share/test", headers=h).status_code == 403
    assert c.delete("/api/backups/share/password", headers=h).status_code == 403
    bad = {**SMB_FORM, "smb": {**SMB_FORM["smb"], "server": "\\\\nas\\x"}}
    assert c.put("/api/backups/share", json=bad).status_code == 422
    assert c.put("/api/backups/share", json={"kind": "none", "install_name": "../x"}).status_code == 422
    assert c.post("/api/backups/share/test").status_code == 409  # nothing set up


def test_api_folder_target_test_and_rename(tmp_path):
    c, st, _ = make_app(tmp_path)
    assert c.put("/api/backups/share", json={"kind": "folder"}).status_code == 200
    r = c.post("/api/backups/share/test").json()
    assert r["ok"], r
    assert r["kind"] == "folder" and r["info"]["path"] == str(tmp_path / "backup")
    r = c.put("/api/backups/share", json={"kind": "folder", "install_name": "Bench-1"}).json()
    assert r["renamed"] is True and r["install"]["name"] == "bench-1"
    assert (tmp_path / "backup" / BASE / "bench-1" / "install.json").exists()
    assert c.post("/api/backups/share/test", json={"kind": "folder", "install_name": "other"}).status_code == 409
    assert [i["name"] for i in c.get("/api/backups/installs").json()] == ["bench-1"]


def test_api_rename_refused_into_another_installs_folder(tmp_path):
    c, st, _ = make_app(tmp_path)
    c.put("/api/backups/share", json={"kind": "folder"})
    assert c.post("/api/backups/share/test").json()["ok"]
    claim(FolderTarget(tmp_path / "backup"), OTHER, "1")
    r = c.put("/api/backups/share", json={"kind": "folder", "install_name": "pc"})
    assert r.status_code == 409 and "another install" in r.json()["detail"]
    assert st["install"]["name"] == "pi"


# -- SMB against a throwaway Samba -------------------------------------------------------------------------------
SMBD = shutil.which("smbd")
needs_samba = pytest.mark.skipif(not SMBD or os.getuid() != 0, reason="needs smbd, as root (the api's test image)")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_smbd(root: Path, extra: str = "") -> tuple[subprocess.Popen, int]:
    port = free_port()
    for d in ("run", "lock", "state", "cache", "private", "share", "ro"):
        (root / d).mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o755)
    shutil.chown(root / "share", "watt")
    conf = root / "smb.conf"
    conf.write_text(f"""[global]
server role = standalone server
smb ports = {port}
bind interfaces only = yes
interfaces = lo
disable netbios = yes
map to guest = never
pid directory = {root}/run
lock directory = {root}/lock
state directory = {root}/state
cache directory = {root}/cache
private dir = {root}/private
ncalrpc dir = {root}/run/ncalrpc
log file = {root}/log
load printers = no
printing = bsd
printcap name = /dev/null
server smb encrypt = desired
{extra}
[backups]
path = {root}/share
read only = no
valid users = watt
[readonly]
path = {root}/ro
read only = yes
valid users = watt
""")
    subprocess.run(["smbpasswd", "-c", str(conf), "-a", "-s", "watt"], input=f"{PASSWORD}\n{PASSWORD}\n",
                   text=True, check=True, capture_output=True)
    # a session of its own: when smbd stops it signals its whole process group, which mustn't be pytest's
    p = subprocess.Popen([SMBD, "--foreground", "--no-process-group", "-s", str(conf)], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            return p, port
        except OSError:
            time.sleep(0.1)
    p.kill()
    raise RuntimeError("smbd didn't start: " + ((root / "log").read_text() if (root / "log").exists() else ""))


@pytest.fixture(scope="module")
def samba(tmp_path_factory):
    if not SMBD or os.getuid() != 0:
        pytest.skip("needs smbd, as root (the api's test image)")
    subprocess.run(["useradd", "-M", "-s", "/usr/sbin/nologin", "watt"], capture_output=True)
    root = Path(tempfile.mkdtemp(prefix="samba-"))  # not under pytest's tmp: that's root's only (0700)
    os.chmod(root, 0o755)
    p, port = start_smbd(root)
    yield {"port": port, "root": root}
    p.terminate()
    p.wait(10)
    shutil.rmtree(root, ignore_errors=True)


def smb(samba, **kw) -> SmbTarget:
    args = {"server": "127.0.0.1", "share": "backups", "folder": "", "user": "watt", "password": PASSWORD,
            "port": samba["port"], "timeout": 5, **kw}
    return SmbTarget(**args)


@needs_samba
def test_smb_does_everything(samba):
    with smb(samba, folder="lab") as t:
        exercise(t)
        info = t.info()
        assert info["dialect"].startswith("3.") and info["encrypted"] is True  # SMB3, encrypted when offered
    assert (samba["root"] / "share" / "lab").is_dir()


@needs_samba
def test_smb_rename_of_a_big_folder_is_one_call(samba):
    with smb(samba) as t:
        t.makedirs("rec/1")
        for i in range(20):
            t.write(f"rec/1/{i}.bin", b"z" * 50_000)
        t0 = time.perf_counter()
        t.rename("rec/1", "rec/archived-1")
        assert time.perf_counter() - t0 < 1.0
        assert len(t.list("rec/archived-1")) == 20
        t.delete_tree("rec")


@needs_samba
def test_smb_wrong_password(samba):
    with pytest.raises(TargetError) as e:
        smb(samba, password="wrong").connect()
    assert e.value.code == "login" and "wrong" not in e.value.message


@needs_samba
def test_smb_unknown_user(samba):
    with pytest.raises(TargetError) as e:
        smb(samba, user="nobody-here").connect()
    assert e.value.code == "login"


@needs_samba
def test_smb_no_such_share(samba):
    with pytest.raises(TargetError) as e:
        smb(samba, share="nope").connect()
    assert e.value.code == "no_share"


@needs_samba
def test_smb_read_only_share(samba):
    with smb(samba, share="readonly") as t:
        t.connect()
        with pytest.raises(TargetError) as e:
            t.write("x.bin", b"1")
        assert e.value.code == "read_only"
        r = run_test(t, ME, "1", size=1 << 16)
        assert not r["ok"] and r["error"]["code"] == "read_only"


@needs_samba
def test_smb_unreachable():
    t = SmbTarget("127.0.0.1", "backups", user="watt", password=PASSWORD, port=free_port(), timeout=2)
    with pytest.raises(TargetError) as e:
        t.connect()
    assert e.value.code == "unreachable"


@needs_samba
def test_smb_requires_smb3(samba):
    p, port = start_smbd(samba["root"] / "old", "server max protocol = SMB2_10\nserver smb encrypt = off")
    try:
        with pytest.raises(TargetError) as e:
            smb(samba, port=port).connect()
        assert e.value.code == "no_smb3" and "2.1" in e.value.message
    finally:
        p.terminate()
        p.wait(10)


@needs_samba
def test_smb_full_is_said(samba):
    t = smb(samba)
    from smbprotocol.exceptions import SMBOSError
    assert t._err(SMBOSError(share.STATUS_DISK_FULL, "x")).code == "full"
    assert t._err(SMBOSError(share.STATUS_MEDIA_WRITE_PROTECTED, "x")).code == "read_only"


@needs_samba
def test_smb_reconnects_after_a_drop(samba):
    with smb(samba) as t:
        t.write("a.bin", b"1")
        next(iter(t._cache.values())).disconnect(True)  # the NAS restarted, say
        assert t.read("a.bin") == b"1"
        t.delete("a.bin")


@needs_samba
def test_smb_password_never_logged_or_shown(samba, caplog):
    caplog.set_level(logging.DEBUG)
    with smb(samba) as t:
        exercise(t)
        assert PASSWORD not in repr(t)
    with pytest.raises(TargetError) as e:
        smb(samba, password=PASSWORD + "x").connect()
    assert PASSWORD not in caplog.text and PASSWORD not in e.value.message


@needs_samba
def test_smb_whole_test_and_speed(samba, capsys):
    """The Test button against Samba, and how fast smbprotocol is here (aim: at least 5 MB/s)."""
    with smb(samba, folder="speed") as t:
        r = run_test(t, ME, "1.2.3", size=64 << 20)
    assert r["ok"], r
    assert r["info"]["encrypted"] is True
    with capsys.disabled():
        print(f"\nsmbprotocol, encrypted SMB {r['info']['dialect']} on this machine (64 MB): "
              f"write {r['write_mb_s']} MB/s, read {r['read_mb_s']} MB/s")
    assert r["write_mb_s"] >= 5 and r["read_mb_s"] >= 5
    with smb(samba, folder="speed") as t:
        assert [i["name"] for i in installs(t, ME["id"])] == ["pi"]
        assert [e.name for e in t.list("inspector-watt/pi")] == ["install.json"]
