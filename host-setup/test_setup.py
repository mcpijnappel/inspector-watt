"""setup.sh, as root in a throwaway container (it writes /etc/udev/rules.d, with a made-up udevadm):

  docker run --rm -e THROWAWAY=1 -v "$PWD/host-setup:/h:ro,z" python:3.13-slim python -m unittest discover -s /h
"""

import os
import pty
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).parent
SCRIPT = str(HERE / "setup.sh")
DIR = Path("/etc/udev/rules.d")
RULES = DIR / "70-inspector-watt.rules"
OLD = DIR / "70-inspector-watt.rules.old"
SHELL = os.environ.get("TEST_SH", "sh")


class Harness(unittest.TestCase):
    """Runs setup.sh with made-up udevadm and systemctl on the PATH."""

    def setUp(self):
        shutil.rmtree(DIR, ignore_errors=True)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        os.chmod(self.tmp, 0o755)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.calls = self.tmp / "calls"
        self.stub("udevadm", f'echo "$@" >> {self.calls}')
        self.target("graphical.target")

    def stub(self, name, body):
        p = self.bin / name
        p.write_text(f"#!/bin/sh\n{body}\n")
        p.chmod(0o755)

    def target(self, name):
        self.stub("systemctl", f"echo {name}")

    def sh(self, *args, ok=True, env=None, cwd="/", user=None, **kw):
        kw.setdefault("stdin", subprocess.DEVNULL)
        r = subprocess.run([SHELL, SCRIPT, *args], cwd=cwd, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           env={"PATH": f"{self.bin}:{os.environ['PATH']}", **(env or {})}, user=user, **kw)
        self.assertEqual(r.returncode == 0, ok, r.stdout)
        return r.stdout

    def udev(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def asked(self, answer, *args):
        """Run it in a terminal and type an answer."""
        pid, fd = pty.fork()
        if pid == 0:
            os.execve(shutil.which(SHELL), [SHELL, SCRIPT, *args], {"PATH": f"{self.bin}:{os.environ['PATH']}"})
        out = b""
        sent = False
        while True:
            try:
                got = os.read(fd, 4096)
            except OSError:
                break
            if not got:
                break
            out += got
            if not sent and b"[y/N]" in out:
                os.write(fd, answer.encode() + b"\n")
                sent = True
        return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), out.decode()



@unittest.skipUnless(os.environ.get("THROWAWAY") == "1" and os.path.exists("/.dockerenv"),
                     "only in a throwaway container (THROWAWAY=1): it writes to /etc/udev")
class SetupTest(Harness):
    # what it does, and says -------------------------------------------------------------------------------
    def test_install_says_what_it_does_asks_and_does_it(self):
        code, out = self.asked("y")
        self.assertEqual(code, 0, out)
        for what in (str(RULES), "reload the udev rules", "whoever is logged in", "Nothing is downloaded", "Undo:"):
            self.assertLess(out.index(what), out.index("[y/N]"))
        self.assertEqual(RULES.stat().st_mode & 0o777, 0o644)
        self.assertEqual([c.split()[0] for c in self.udev()], ["control", "trigger", "settle"])
        self.assertEqual(sorted(p.name for p in DIR.iterdir()), [RULES.name])  # no temporary file left

    def test_anything_but_yes_changes_nothing(self):
        for answer in ("n", "", "maybe"):
            code, _ = self.asked(answer)
            self.assertEqual(code, 1)
        self.assertFalse(DIR.exists())
        self.assertEqual(self.udev(), [])

    def test_not_from_a_pipe(self):
        """curl | sudo sh: it can't ask, so it refuses."""
        with open(SCRIPT) as f:
            r = subprocess.run([SHELL], stdin=f, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               env={"PATH": f"{self.bin}:{os.environ['PATH']}"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("run it from a file", r.stdout)
        self.assertFalse(DIR.exists())

    def test_dry_run_changes_nothing(self):
        for args in ([], ["add", "0403:9999"], ["remove"]):
            self.sh(*args, "--dry-run")
        self.assertFalse(DIR.exists())
        self.assertEqual(self.udev(), [])
        self.sh("--yes")
        before = RULES.read_text()
        self.calls.unlink()
        self.assertIn("delete", self.sh("remove", "--dry-run"))
        self.assertEqual((RULES.read_text(), self.udev()), (before, []))

    def test_without_root_it_only_looks(self):
        self.assertIn("needs root", self.sh("--yes", ok=False, user=1234))
        self.sh("--dry-run", user=1234)
        self.assertFalse(DIR.exists())

    def test_no_udev_on_this_pc(self):
        (self.bin / "udevadm").unlink()
        self.assertIn("udevadm not found", self.sh("--yes", ok=False))
        self.assertFalse(DIR.exists())

    def test_again_does_nothing(self):
        self.sh("--yes")
        before = RULES.read_text()
        self.calls.unlink()
        self.assertIn("nothing to do", self.sh())  # it doesn't even ask
        self.assertEqual((RULES.read_text(), self.udev()), (before, []))

    def test_nothing_is_downloaded(self):
        text = Path(SCRIPT).read_text()
        self.assertFalse(re.search(r"\b(curl|wget|nc|git|http)\b", text))

    def test_every_shell_can_read_it(self):
        for sh in ("sh", "bash", "dash"):
            if shutil.which(sh):
                subprocess.run([sh, "-n", SCRIPT], check=True)

    # the rules ---------------------------------------------------------------------------------------------
    def lines(self, *args):
        return [ln for ln in self.sh("print", *args).splitlines() if ln and not ln.startswith("#")]

    def test_the_names_todays_benches_use_stay(self):
        text = "\n".join(self.lines("--desktop"))
        for name, ids in (("ppk2", "1915 c00a"), ("dut-uart", "1a86 55d3"), ("dut-usb", "303a 1001")):
            v, p = ids.split()
            self.assertRegex(text, f'ID_VENDOR_ID}}=="{v}", ENV{{ID_MODEL_ID}}=="{p}".*SYMLINK\\+="{name}"')
        self.assertRegex(text, 'ID_VENDOR_ID}=="2e8a".*SYMLINK\\+="dut-usb"')
        self.assertEqual(len(re.findall("SYMLINK", text)), 5)  # ppk2, ppk2-aux, dut-usb x2, dut-uart: no other names

    def test_every_rule_names_its_device(self):
        """No rule gives away more than the devices it names; each gives access, or (the ESP32's power) is for one."""
        for ln in self.lines("--desktop"):
            self.assertRegex(ln, r'^SUBSYSTEM=="(tty|usb)", (ENV\{ID_VENDOR_ID\}|ATTR\{idVendor\})=="[0-9a-f]{4}"')
            self.assertEqual(ln.count("uaccess"), 0 if "autosuspend" in ln else 1, ln)
            self.assertNotRegex(ln, r"\b(MODE|GROUP)\b")
            self.assertNotIn("RUN", ln)

    def test_headless_gives_it_to_one_user(self):
        self.target("multi-user.target")
        out = self.sh("--yes", env={"SUDO_USER": "nobody", "SUDO_UID": "65534", "SUDO_GID": "65534"})
        self.assertIn("UID=65534 and GID=65534", out)
        text = RULES.read_text()
        self.assertNotIn("uaccess", text)
        self.assertIn('OWNER="nobody"', text)
        self.sh("--yes", "add", "0403:9999")  # stays headless, for the same user
        self.assertEqual(RULES.read_text().count("OWNER="), text.count("OWNER=") + 1)
        self.sh("--yes", "--desktop")
        self.assertNotIn("OWNER", RULES.read_text())

    def test_headless_needs_a_real_user(self):
        self.assertIn("which user", self.sh("--yes", "--headless", ok=False))
        self.assertIn("no user", self.sh("--yes", "--headless=no.such-user", ok=False))
        for bad in ('x"', "a b", "-n", "a;b", 'x", RUN+="/bin/sh'):
            self.assertIn("not a user name", self.sh("--yes", f"--headless={bad}", ok=False))
        self.assertFalse(DIR.exists())

    def test_a_desktop_pc_by_itself(self):
        self.assertIn("uaccess", self.sh("print"))
        self.target("multi-user.target")
        self.assertIn('OWNER="nobody"', self.sh("print", env={"SUDO_USER": "nobody"}))

    # add, remove -------------------------------------------------------------------------------------------
    def test_add_keeps_what_was_added(self):
        self.sh("add", "--yes", "0403:ABCD")
        self.assertRegex(RULES.read_text(), 'ID_VENDOR_ID}=="0403", ENV{ID_MODEL_ID}=="abcd", TAG')
        self.sh("--yes", "add", "1234:5678")
        self.assertIn("nothing to do", self.sh("add", "1234:5678"))
        self.sh("--yes", "--headless=nobody")
        self.assertEqual(re.findall("^# added (.*)$", RULES.read_text(), re.M), ["0403:abcd", "1234:5678"])

    def test_add_wants_usb_ids(self):
        for bad in ("0403", "0403:60011", "040g:6001", '0403:"; x', "*:6001", "0403:6001\nx"):
            self.assertIn("vendor:product", self.sh("--yes", "add", bad, ok=False))
        self.sh("--yes", "add", ok=False)
        self.assertFalse(DIR.exists())

    def test_add_a_known_one(self):
        self.assertIn("in the rules already", self.sh("--yes", "add", "10c4:ea60"))
        self.assertIn("in the rules already", self.sh("add", "2e8a:000a"))
        self.assertNotIn("# added", RULES.read_text())

    def test_remove(self):
        self.sh("--yes")
        self.calls.unlink()
        self.sh("--yes", "remove")
        self.assertEqual(list(DIR.iterdir()), [])
        self.assertEqual(self.udev()[0], "control --reload")
        self.assertIn("nothing to do", self.sh("remove"))

    def test_a_file_of_yours_is_kept_and_put_back(self):
        DIR.mkdir(parents=True)
        RULES.write_text("# mine\n")
        self.assertIn("leaving it alone", self.sh("--yes", "remove", ok=False))
        self.assertIn(str(OLD), self.sh("--yes"))
        self.assertEqual(OLD.read_text(), "# mine\n")
        self.sh("--yes", "add", "1234:5678")  # ours now: the kept one stays as it is
        self.assertEqual(OLD.read_text(), "# mine\n")
        self.sh("--yes", "remove")
        self.assertEqual((RULES.read_text(), OLD.exists()), ("# mine\n", False))

    def test_it_never_writes_through_a_link(self):
        DIR.mkdir(parents=True)
        target = self.tmp / "target"
        target.write_text("# elsewhere\n")
        RULES.symlink_to(target)
        self.sh("--yes")
        self.assertEqual(target.read_text(), "# elsewhere\n")
        self.assertFalse(RULES.is_symlink())
        self.sh("--yes", "remove")
        self.assertTrue(RULES.is_symlink())

    def test_it_never_overwrites_the_kept_file(self):
        DIR.mkdir(parents=True)
        RULES.write_text("# mine\n")
        OLD.write_text("# older\n")
        self.assertIn("move one of them", self.sh("--yes", ok=False))
        self.assertEqual((RULES.read_text(), OLD.read_text()), ("# mine\n", "# older\n"))

    def test_words_it_doesnt_know(self):
        for bad in (["bogus"], ["--bogus"], ["add", "0403:6001", "more"], ["remove", "x"]):
            self.sh(*bad, "--yes", ok=False)
        self.assertIn("sh setup.sh check", self.sh("--help"))
        self.assertFalse(DIR.exists())

    # check -------------------------------------------------------------------------------------------------
    def test_check(self):
        sys, dev = self.tmp / "sys", self.tmp / "dev"
        (dev / "bus/usb/001").mkdir(parents=True)

        def usb(name, ids, product, num, port=None):
            d = sys / "bus/usb/devices" / name
            d.mkdir(parents=True)
            v, p = ids.split(":")
            for k, x in (("idVendor", v), ("idProduct", p), ("product", product), ("busnum", "1"), ("devnum", str(num))):
                (d / k).write_text(x + "\n")
            if port:
                i = sys / "bus/usb/devices" / f"{name}:1.0"
                (i / "tty" / port if port.startswith("ttyACM") else i / port).mkdir(parents=True)
                (dev / port).touch()

        usb("1-1", "1915:c00a", "PPK2", 1, "ttyACM0")
        usb("1-2", "0403:6001", "FT232R USB UART", 2, "ttyUSB0")
        usb("1-3", "0925:3881", "", 3)
        usb("1-4", "1234:5678", "My adapter", 4, "ttyUSB1")
        usb("1-5", "1d6b:0002", "hub", 5)
        (dev / "bus/usb/001/003").touch()
        env = {"IW_SYS": str(sys), "IW_DEV": str(dev)}
        for n in ("ttyUSB0", "ttyUSB1"):
            (dev / n).chmod(0o600)
        for n in ("ttyACM0", "bus/usb/001/003"):
            (dev / n).chmod(0o666)
        out = self.sh("check", env=env, user=1234)
        self.assertRegex(out, r"Rules +not installed")
        self.assertRegex(out, r"1915:c00a +Nordic PPK2 +ttyACM0 +access")
        self.assertRegex(out, r"0403:6001 +FT232R +ttyUSB0 +NO access: run sudo sh setup.sh")
        self.assertRegex(out, r"0925:3881 +FX2 logic analyzer +bus/usb/001/003 +access")
        self.assertRegex(out, r"1234:5678 +My adapter +ttyUSB1 +NO access, unknown adapter: sudo sh setup.sh add 1234:5678")
        self.assertNotIn("1d6b", out)
        self.sh("--yes", "add", "1234:5678")
        out = self.sh("check", env=env, user=1234)
        self.assertRegex(out, r"Rules +installed, this version")
        self.assertRegex(out, r"My adapter \(added\) +ttyUSB1 +NO access: unplug it")
        self.assertRegex(self.sh("check", env=env), r"User id +root: run this without sudo")


HELPER = Path("/usr/local/libexec/inspector-watt-power")
UNITS = Path("/etc/systemd/system")
TMPFILES = Path("/etc/tmpfiles.d/inspector-watt.conf")
POWER_FILES = [HELPER, UNITS / "inspector-watt-power.path", UNITS / "inspector-watt-power.service", TMPFILES]


@unittest.skipUnless(os.environ.get("THROWAWAY") == "1" and os.path.exists("/.dockerenv"),
                     "only in a throwaway container (THROWAWAY=1): it writes to /etc/systemd and /usr/local")
class PowerTest(Harness):
    """setup.sh power: the helper that lets the app restart and shut down this PC. A made-up systemctl and
    systemd-tmpfiles write down what they were asked, so nothing is ever switched off."""

    def setUp(self):
        super().setUp()
        for f in POWER_FILES:
            f.unlink(missing_ok=True)
        self.enabled = self.tmp / "enabled"
        self.stub("systemctl", f"""echo "$@" >> {self.calls}
case "$1" in
  get-default) echo graphical.target ;;
  is-enabled) [ -e {self.enabled} ] ;;
  enable) touch {self.enabled} ;;
  disable) rm -f {self.enabled} ;;
esac""")
        self.stub("systemd-tmpfiles", f'echo "systemd-tmpfiles $@" >> {self.calls}')

    def test_install_says_what_it_does_asks_and_does_it(self):
        code, out = self.asked("y", "power")
        self.assertEqual(code, 0, out)
        for what in (str(HELPER), "inspector-watt-power.path", str(TMPFILES), "/run/inspector-watt",
                     "Anyone who can open the app", "Nothing is downloaded", "Undo: sudo sh setup.sh power remove"):
            self.assertLess(out.index(what), out.index("[y/N]"), what)
        self.assertEqual(HELPER.stat().st_mode & 0o777, 0o755)
        for f in POWER_FILES[1:]:
            self.assertEqual(f.stat().st_mode & 0o777, 0o644)
        self.assertEqual(self.udev(), [f"systemd-tmpfiles --create {TMPFILES}", "daemon-reload",
                                       "enable --now inspector-watt-power.path"])
        self.assertEqual(sorted(p.name for p in UNITS.iterdir() if "inspector" in p.name),
                         ["inspector-watt-power.path", "inspector-watt-power.service"])  # no temporary file left
        self.assertFalse(Path("/etc/udev/rules.d").exists())  # the rules are their own command

    def test_anything_but_yes_changes_nothing(self):
        for answer in ("n", ""):
            code, _ = self.asked(answer, "power")
            self.assertEqual(code, 1)
        self.assertFalse(any(f.exists() for f in POWER_FILES))
        self.assertEqual(self.udev(), [])

    def test_dry_run_and_without_root(self):
        self.sh("power", "--dry-run")
        self.assertIn("needs root", self.sh("power", "--yes", ok=False, user=1234))
        self.assertFalse(any(f.exists() for f in POWER_FILES))

    def test_no_systemd(self):
        (self.bin / "systemd-tmpfiles").unlink()
        self.assertIn("doesn't use systemd", self.sh("power", "--yes", ok=False))
        self.assertFalse(any(f.exists() for f in POWER_FILES))

    def test_again_does_nothing(self):
        self.sh("power", "--yes")
        before = [f.read_text() for f in POWER_FILES]
        self.calls.unlink()
        self.assertIn("nothing to do", self.sh("power"))  # it doesn't even ask
        self.assertEqual([f.read_text() for f in POWER_FILES], before)
        self.assertEqual(self.udev(), ["is-enabled --quiet inspector-watt-power.path"])
        self.enabled.unlink()  # turned off by hand: it turns it on again
        self.sh("power", "--yes")
        self.assertTrue(self.enabled.exists())

    def test_the_user_who_ran_sudo_may_leave_requests(self):
        self.sh("power", "--yes", env={"SUDO_UID": "1001", "SUDO_GID": "1002"})
        self.assertIn("d /run/inspector-watt 0755 1001 1002 -", TMPFILES.read_text())
        self.sh("power", "--yes")  # another user: written again
        self.assertIn("d /run/inspector-watt 0755 1000 1000 -", TMPFILES.read_text())
        self.assertIn("f+ /run/inspector-watt/ready 0644 root root - power-helper 1", TMPFILES.read_text())
        self.assertIn("not a user id", self.sh("power", "--yes", env={"SUDO_UID": "1; rm"}, ok=False))

    def test_units_point_at_the_folder_compose_mounts(self):
        self.sh("power", "--yes")
        path = (UNITS / "inspector-watt-power.path").read_text()
        self.assertIn("PathExists=/run/inspector-watt/request\n", path)
        self.assertIn("Unit=inspector-watt-power.service\n", path)
        service = (UNITS / "inspector-watt-power.service").read_text()
        self.assertIn(f"ExecStart={HELPER} /run/inspector-watt\n", service)
        self.assertIn("Type=oneshot\n", service)
        compose = (HERE / "compose.standalone.yaml").read_text()
        self.assertIn("${HOST_REQUESTS_DIR:-/run/inspector-watt}:/host-requests", compose)

    def test_remove(self):
        self.sh("power", "--yes")
        run = Path("/run/inspector-watt")
        run.mkdir(parents=True, exist_ok=True)
        (run / "ready").write_text("power-helper 1")
        self.calls.unlink()
        self.sh("power", "remove", "--yes")
        self.assertFalse(any(f.exists() for f in POWER_FILES))
        self.assertFalse((run / "ready").exists())  # the app shows the setup command again
        self.assertEqual(self.udev(), ["disable --now inspector-watt-power.path", "daemon-reload"])
        self.assertIn("nothing to do", self.sh("power", "remove"))

    def test_a_file_of_yours_is_left_alone(self):
        UNITS.mkdir(parents=True, exist_ok=True)
        mine = UNITS / "inspector-watt-power.service"
        mine.write_text("[Service]\n# mine\n")
        self.assertIn("leaving it alone", self.sh("power", "--yes", ok=False))
        self.assertIn("leaving it alone", self.sh("power", "remove", "--yes", ok=False))
        self.assertEqual(mine.read_text(), "[Service]\n# mine\n")
        self.assertFalse(HELPER.exists())

    def test_check_and_print(self):
        self.assertRegex(self.sh("check"), r"Power +the app can't restart or shut down this PC \(sudo sh setup.sh power\)")
        self.sh("power", "--yes")
        self.assertRegex(self.sh("check"), r"Power +the app can restart and shut down this PC")
        out = self.sh("print", "power")
        for f in POWER_FILES:
            self.assertIn(f"==> {f}", out)
        self.assertIn("exec systemctl --no-block", out)
        for bad in (["power", "now"], ["print", "rules"], ["power", "remove", "x"]):
            self.sh(*bad, ok=False)

    # the helper itself, on a folder of its own -----------------------------------------------------------------
    def helper(self, content=None, *, age=0.0, link_to=None):
        """Put a request in a fresh folder and run the installed helper on it; returns (output, systemctl calls)."""
        if not HELPER.exists():
            self.sh("power", "--yes")
        if self.calls.exists():
            self.calls.unlink()
        d = Path(tempfile.mkdtemp(dir=self.tmp))
        req = d / "request"
        if link_to is not None:
            req.symlink_to(link_to)
        elif content is not None:
            req.write_text(content.replace("NOW", str(int(time.time() - age))))
        r = subprocess.run([SHELL, str(HELPER), str(d)], text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           env={"PATH": f"{self.bin}:{os.environ['PATH']}"}, timeout=10)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(sorted(p.name for p in d.iterdir()), [], "the request is gone, always")
        return r.stdout, self.udev()

    def test_helper_shuts_down_and_restarts(self):
        out, calls = self.helper("poweroff NOW\n")
        self.assertEqual(calls, ["--no-block poweroff"])
        self.assertIn("asked to poweroff", out)
        self.assertEqual(self.helper("reboot NOW")[1], ["--no-block reboot"])
        self.assertEqual(self.helper("reboot NOW", age=50)[1], ["--no-block reboot"])

    def test_helper_ignores_old_and_odd_requests(self):
        for content, age in (("poweroff NOW", 120), ("poweroff NOW", -60), ("halt NOW", 0), ("poweroff", 0),
                             ("poweroff soon", 0), ("poweroff 0123", 0), ("poweroff 99999999999999999999", 0),
                             ("reboot; rm -rf / NOW", 0), ("rm -rf / NOW", 0), ("", 0), ("\x00\xff poweroff NOW", 0)):
            out, calls = self.helper(content, age=age)
            self.assertEqual(calls, [], (content, age, out))
            self.assertIn("Ignored", out)

    def test_helper_with_nothing_to_do(self):
        self.assertEqual(self.helper(None), ("", []))

    def test_helper_never_reads_through_a_link(self):
        secret = self.tmp / "secret"
        secret.write_text(f"poweroff {int(time.time())}\n")
        out, calls = self.helper(link_to=secret)
        self.assertEqual(calls, [])
        self.assertEqual(secret.read_text()[:8], "poweroff")  # the link is gone, what it pointed at isn't


SHARE_UNIT = "mnt-inspector\\x2dwatt-share"


@unittest.skipUnless(os.environ.get("THROWAWAY") == "1" and os.path.exists("/.dockerenv"),
                     "only in a throwaway container (THROWAWAY=1): Harness clears /etc/udev")
class ShareTest(Harness):
    """setup.sh share: the systemd units that mount an NFS share or a USB disk for the app's backups. Against a temp
    root (IW_ROOT), with a made-up systemctl, systemd-tmpfiles and blkid, so nothing is ever mounted."""

    def setUp(self):
        super().setUp()
        self.root = self.tmp / "root"
        self.root.mkdir()
        self.units = self.root / "etc/systemd/system"
        self.enabled = self.tmp / "enabled"
        self.stub("systemctl", f"""echo "$@" >> {self.calls}
case "$1" in
  get-default) echo graphical.target ;;
  is-enabled) [ -e {self.enabled} ] ;;
  enable) touch {self.enabled} ;;
  disable) rm -f {self.enabled} ;;
esac""")
        self.stub("systemd-tmpfiles", "true")
        self.fstype = self.tmp / "fstype"  # what blkid says the disk is; no file: no such disk
        self.stub("blkid", f'[ -f {self.fstype} ] || exit 2; cat {self.fstype}')
        self.env = {"IW_ROOT": str(self.root), "IW_SELINUX": "0"}

    def run_sh(self, *args, ok=True, env=None, **kw):
        return self.sh(*args, ok=ok, env={**self.env, **(env or {})}, **kw)

    def mount_unit(self):
        return (self.units / f"{SHARE_UNIT}.mount").read_text()

    def automount_unit(self):
        return (self.units / f"{SHARE_UNIT}.automount").read_text()

    def asked_env(self, answer, *args):
        pid, fd = pty.fork()
        if pid == 0:
            os.execve(shutil.which(SHELL), [SHELL, SCRIPT, *args],
                      {"PATH": f"{self.bin}:{os.environ['PATH']}", **self.env})
        out = b""
        sent = False
        while True:
            try:
                got = os.read(fd, 4096)
            except OSError:
                break
            if not got:
                break
            out += got
            if not sent and b"[y/N]" in out:
                os.write(fd, answer.encode() + b"\n")
                sent = True
        return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), out.decode()

    def test_nfs_says_what_it_does_asks_and_does_it(self):
        code, out = self.asked_env("y", "share", "nfs", "nas.local:/export/backups")
        self.assertEqual(code, 0, out)
        for what in (f"{SHARE_UNIT}.mount", "nas.local:/export/backups", "/mnt/inspector-watt/share", "nofail",
                     "30 s timeout", "all_squash,anonuid=1000,anongid=1000", "BACKUP_DIR", "Nothing is downloaded",
                     "Undo: sudo sh setup.sh share remove"):
            self.assertIn(what, out)
        self.assertLess(out.index("This will:"), out.index("[y/N]"))
        m = self.mount_unit()
        self.assertIn("What=nas.local:/export/backups\nWhere=/mnt/inspector-watt/share\nType=nfs\n", m)
        self.assertIn("Options=nofail,noatime,_netdev,soft,timeo=150,retrans=3\n", m)
        self.assertIn("TimeoutSec=30\n", m)
        self.assertIn("After=network-online.target", m)
        a = self.automount_unit()
        self.assertIn("[Automount]\nWhere=/mnt/inspector-watt/share\nTimeoutIdleSec=300\n", a)
        self.assertIn("WantedBy=remote-fs.target", a)
        self.assertEqual(self.udev(), ["daemon-reload", f"enable --now {SHARE_UNIT}.automount"])
        self.assertTrue((self.root / "mnt/inspector-watt/share").is_dir())
        self.assertEqual(oct((self.root / "mnt/inspector-watt").stat().st_mode & 0o777), "0o755")
        self.assertEqual(sorted(p.name for p in self.units.iterdir()),
                         [f"{SHARE_UNIT}.automount", f"{SHARE_UNIT}.mount"])  # no temporary file left

    def test_anything_but_yes_changes_nothing(self):
        for answer in ("", "n", "nee"):
            code, _ = self.asked_env(answer, "share", "nfs", "nas.local:/export/backups")
            self.assertEqual(code, 1)
            self.assertFalse(self.units.exists())

    def test_dry_run_and_without_root(self):
        self.assertIn("This will:", self.run_sh("share", "nfs", "nas:/x", "--dry-run"))
        self.assertFalse(self.units.exists())
        self.assertIn("needs root", self.run_sh("share", "nfs", "nas:/x", "--yes", ok=False, user=1234))

    def test_bad_nfs_shares(self):
        for src in ("nas", "nas:", ":/x", "nas:/x;rm -rf /", "nas:/a b", "nas:x", "$(id):/x", "nas://x"):
            self.assertIn("not an NFS share", self.run_sh("share", "nfs", src, "--yes", ok=False), src)
        self.assertIn("what to mount", self.run_sh("share", "--yes", ok=False))
        self.assertIn("which one", self.run_sh("share", "nfs", "--yes", ok=False))
        self.assertIn("not smb", self.run_sh("share", "smb", "x", "--yes", ok=False))
        self.assertIn("too many words", self.run_sh("share", "nfs", "nas:/x", "more", ok=False))
        self.assertIn("too many words", self.run_sh("share", "remove", "x", ok=False))
        self.assertFalse(self.units.exists())

    def test_usb_exfat_belongs_to_the_apps_user(self):
        self.fstype.write_text("exfat\n")
        out = self.run_sh("share", "usb", "LABEL=BACKUP", "--yes", env={"SUDO_UID": "1001", "SUDO_GID": "1002"})
        self.assertIn("USB disk LABEL=BACKUP (exfat)", out)
        self.assertIn("mind the supply", out)
        m = self.mount_unit()
        self.assertIn("What=/dev/disk/by-label/BACKUP\n", m)
        self.assertIn("Type=exfat\n", m)
        self.assertIn("Options=nofail,noatime,uid=1001,gid=1002,umask=0077,x-systemd.device-timeout=10s\n", m)
        self.assertIn("WantedBy=local-fs.target", self.automount_unit())
        self.assertIn("put UID=1001 and GID=1002 in .env", out)

    def test_usb_ext4_gets_a_folder_of_the_apps_own(self):
        self.fstype.write_text("ext4\n")
        out = self.run_sh("share", "usb", "UUID=0a1b-2c3d", "--yes")
        self.assertIn("make the folder inspector-watt on the disk", out)
        m = self.mount_unit()
        self.assertIn("What=/dev/disk/by-uuid/0a1b-2c3d\n", m)
        self.assertIn("Options=nofail,noatime,x-systemd.device-timeout=10s\n", m)  # no uid= on ext4: it would fail
        d = self.root / "mnt/inspector-watt/share/inspector-watt"
        self.assertTrue(d.is_dir())
        self.assertEqual((d.stat().st_uid, d.stat().st_gid), (1000, 1000))

    def test_usb_that_isnt_there_or_cant_be_used(self):
        self.assertIn("plug it in first", self.run_sh("share", "usb", "LABEL=BACKUP", "--yes", ok=False))
        self.fstype.write_text("iso9660\n")
        self.assertIn("use a disk with", self.run_sh("share", "usb", "LABEL=BACKUP", "--yes", ok=False))
        for src in ("BACKUP", "LABEL=", "LABEL=a b", "LABEL=../x", "UUID=$(id)"):
            self.run_sh("share", "usb", src, "--yes", ok=False)
        self.assertFalse(self.units.exists())

    def test_selinux_lets_the_container_in(self):
        out = self.run_sh("share", "nfs", "nas:/x", "--yes", env={"IW_SELINUX": "1"})
        self.assertIn("SELinux", out)
        self.assertIn(",context=system_u:object_r:container_file_t:s0\n", self.mount_unit())

    def test_again_does_nothing_and_another_replaces(self):
        self.run_sh("share", "nfs", "nas:/x", "--yes")
        self.calls.unlink()
        self.assertIn("nothing to do", self.run_sh("share", "nfs", "nas:/x"))  # it doesn't even ask
        self.assertEqual(self.udev(), [f"is-enabled --quiet {SHARE_UNIT}.automount"])
        out = self.run_sh("share", "nfs", "nas:/y", "--yes")
        self.assertIn("replaces the share set up before: nfs nas:/x", out)
        self.assertIn("What=nas:/y\n", self.mount_unit())
        self.assertIn(f"stop {SHARE_UNIT}.automount {SHARE_UNIT}.mount", self.udev())

    def test_it_never_overwrites_a_unit_of_yours(self):
        self.units.mkdir(parents=True)
        (self.units / f"{SHARE_UNIT}.mount").write_text("[Mount]\nWhat=mine\n")
        self.assertIn("wasn't written by setup.sh", self.run_sh("share", "nfs", "nas:/x", "--yes", ok=False))
        self.assertIn("wasn't written by setup.sh", self.run_sh("share", "remove", "--yes", ok=False))
        self.assertEqual((self.units / f"{SHARE_UNIT}.mount").read_text(), "[Mount]\nWhat=mine\n")

    def test_remove(self):
        self.assertIn("nothing to do", self.run_sh("share", "remove"))
        self.run_sh("share", "nfs", "nas:/x", "--yes")
        self.calls.unlink()
        out = self.run_sh("share", "remove", "--yes")
        self.assertIn("The files on the share or disk stay", out)
        self.assertEqual(self.udev(), [f"disable --now {SHARE_UNIT}.automount", f"stop {SHARE_UNIT}.mount",
                                       "daemon-reload"])
        self.assertEqual(list(self.units.iterdir()), [])
        self.assertFalse((self.root / "mnt/inspector-watt/share").exists())

    def test_print_share_changes_nothing(self):
        self.assertIn("nothing set up yet", self.run_sh("print", "share", ok=False))
        out = self.run_sh("print", "share", "nfs", "nas:/x")
        self.assertIn(f"==> /etc/systemd/system/{SHARE_UNIT}.mount", out)
        self.assertIn("What=nas:/x", out)
        self.assertFalse(self.units.exists())
        self.run_sh("share", "nfs", "nas:/x", "--yes")
        self.assertIn("What=nas:/x", self.run_sh("print", "share"))

    def test_check_says_whats_mounted(self):
        self.assertIn("no backup share mounted here", self.run_sh("check"))
        self.run_sh("share", "nfs", "nas:/x", "--yes")
        self.assertIn("nfs nas:/x at /mnt/inspector-watt/share", self.run_sh("check"))


if __name__ == "__main__":
    unittest.main()
