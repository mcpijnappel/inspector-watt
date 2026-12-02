"""setup.sh, as root in a throwaway container (it writes /etc/udev/rules.d, with a made-up udevadm):

  docker run --rm -e THROWAWAY=1 -v "$PWD/host-setup:/h:ro,z" python:3.13-slim python -m unittest discover -s /h
"""

import os
import pty
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).parent
SCRIPT = str(HERE / "setup.sh")
DIR = Path("/etc/udev/rules.d")
RULES = DIR / "70-inspector-watt.rules"
OLD = DIR / "70-inspector-watt.rules.old"
SHELL = os.environ.get("TEST_SH", "sh")


@unittest.skipUnless(os.environ.get("THROWAWAY") == "1" and os.path.exists("/.dockerenv"),
                     "only in a throwaway container (THROWAWAY=1): it writes to /etc/udev")
class SetupTest(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
