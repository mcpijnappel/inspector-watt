"""Which ports are found on USB, and what a port setting means, on a made-up /sys and /dev."""

import os

import pytest

from capture import ports
from capture.ports import AUTO, BLOCKED, GONE, OK, PORT_ID, REFUSED, Finder, SimFinder, access, known, port_id


class Pc:
    """A PC with USB devices: /sys as Linux lays it out, and the device files."""

    def __init__(self, root):
        self.sys, self.dev, self.usb = root / "sys", root / "dev", root / "bususb"
        for d in (self.sys / "class/tty", self.sys / "bus/usb/devices", self.dev):
            d.mkdir(parents=True)
        self.finder = Finder(str(self.dev), str(self.sys), str(self.usb))
        self.n = 0

    def plug(self, socket, ids, serial=None, product=None, ttys=()):
        """ttys: [(node, interface)]. A ttyUSB has one more level (the usb-serial port) than a ttyACM."""
        self.n += 1
        vendor, prod = ids.split(":")
        d = self.sys / "devices/pci0/usb1" / socket
        d.mkdir(parents=True)
        for k, v in {"idVendor": vendor, "idProduct": prod, "serial": serial, "product": product, "busnum": "1",
                     "devnum": str(self.n)}.items():
            if v is not None:
                (d / k).write_text(v + "\n")
        os.symlink(d, self.sys / "bus/usb/devices" / socket)
        for node, interface in ttys:
            i = d / f"{socket}:1.{int(interface)}"
            i.mkdir()
            (i / "bInterfaceNumber").write_text(interface + "\n")
            home = i / "tty" / node if node.startswith("ttyACM") else i / node / "tty" / node
            home.mkdir(parents=True)
            os.symlink(i if node.startswith("ttyACM") else i / node, home / "device")
            os.symlink(home, self.sys / "class/tty" / node)
            (self.dev / node).touch()
        self.finder._cached = (0.0, [])

    def unplug(self, socket, *nodes):
        for n in nodes:
            (self.sys / "class/tty" / n).unlink()
            (self.dev / n).unlink()
        (self.sys / "bus/usb/devices" / socket).unlink()
        import shutil
        shutil.rmtree(self.sys / "devices/pci0/usb1" / socket)
        self.finder._cached = (0.0, [])


@pytest.fixture
def pc(tmp_path):
    return Pc(tmp_path)


def test_what_is_plugged_in(pc):
    pc.plug("1-1", "1915:c00a", "C0FFEE", "PPK2", [("ttyACM0", "01"), ("ttyACM1", "03")])
    pc.plug("1-2", "0403:6001", "A50285BI", "FT232R USB UART", [("ttyUSB0", "00")])
    pc.plug("1-3.1", "303a:1001", "02:00:00:00:00:01", "USB JTAG/serial debug unit", [("ttyACM10", "00")])
    pc.plug("1-4", "1234:5678", None, None, [("ttyUSB1", "00")])
    pc.plug("1-5", "0925:3881")
    pc.plug("1-6", "1d6b:0002", None, "hub")
    got = pc.finder.serial()
    assert [(p.kind, p.node, p.name, p.socket) for p in got] == [
        ("ppk2", "ttyACM0", "PPK2", "1-1"),  # its second port (interface 03) isn't one to pick
        ("board", "ttyACM10", "USB JTAG/serial debug unit", "1-3.1"),
        ("uart", "ttyUSB0", "FT232R USB UART", "1-2"),
        ("unknown", "ttyUSB1", "USB serial port", "1-4")]
    assert [p.id for p in got] == ["usb:1915:c00a:C0FFEE:01", "usb:303a:1001:02%3A00%3A00%3A00%3A00%3A01:00",
                                   "usb:0403:6001:A50285BI:00", "usb:1234:5678:@1-4:00"]
    assert all(PORT_ID.match(p.id) for p in got)
    assert [p.to_dict()["by"] for p in got] == ["serial", "serial", "serial", "socket"]
    [a] = pc.finder.analyzers()
    assert (a.kind, a.path) == ("analyzer", f"{pc.usb}/001/005")


def test_a_port_is_kept_by_its_serial_number(pc):
    pc.plug("1-2", "0403:6001", "A1", None, [("ttyUSB0", "00")])
    id = pc.finder.serial()[0].id
    pc.unplug("1-2", "ttyUSB0")
    assert pc.finder.path("uart", id) is None
    pc.plug("1-9", "0403:6001", "PRINTER", None, [("ttyUSB0", "00")])  # another one took its number
    assert pc.finder.path("uart", id) is None
    pc.plug("1-3", "0403:6001", "A1", None, [("ttyUSB1", "00")])
    assert pc.finder.path("uart", id) == f"{pc.dev}/ttyUSB1"


def test_without_a_serial_number_by_its_socket(pc):
    for serial in (None, "0001", ""):
        pc.plug("1-2", "1a86:7523", serial, None, [("ttyUSB0", "00")])
        [p] = pc.finder.serial()
        assert p.id == "usb:1a86:7523:@1-2:00" and p.serial is None
        pc.unplug("1-2", "ttyUSB0")
    pc.plug("1-3", "1a86:7523", None, None, [("ttyUSB0", "00")])
    assert pc.finder.path("uart", "usb:1a86:7523:@1-2:00") is None


def test_two_with_the_same_serial_number(pc):
    pc.plug("1-2", "10c4:ea60", "SAME", None, [("ttyUSB0", "00")])
    alone = pc.finder.serial()[0].id
    assert alone == "usb:10c4:ea60:SAME:00"
    pc.plug("1-3", "10c4:ea60", "SAME", None, [("ttyUSB1", "00")])
    a, b = pc.finder.serial()
    assert (a.id, b.id) == ("usb:10c4:ea60:@1-2:00", "usb:10c4:ea60:@1-3:00")
    assert pc.finder.path("uart", alone) is None  # either could be it: not a guess
    assert pc.finder.path("uart", b.id) == f"{pc.dev}/ttyUSB1"
    pc.unplug("1-2", "ttyUSB0")  # alone again: it's still the one in that socket
    assert pc.finder.path("uart", b.id) == f"{pc.dev}/ttyUSB1"


def test_one_adapter_with_two_ports(pc):
    pc.plug("1-2", "10c4:ea70", "D1", None, [("ttyUSB0", "00"), ("ttyUSB1", "01")])
    assert [p.id for p in pc.finder.serial()] == ["usb:10c4:ea70:D1:00", "usb:10c4:ea70:D1:01"]


def test_auto(pc):
    assert pc.finder.path("ppk2", AUTO) is None
    pc.plug("1-1", "1915:c00a", "X", None, [("ttyACM3", "01")])
    pc.plug("1-2", "2e8a:000a", "Y", None, [("ttyACM4", "00")])
    assert pc.finder.path("ppk2", AUTO) == f"{pc.dev}/ttyACM3"
    assert pc.finder.path("usb", AUTO) == f"{pc.dev}/ttyACM4"
    assert pc.finder.path("uart", AUTO) is None  # an adapter isn't recognised by itself: it's picked


def test_a_path_is_what_it_is(pc):
    pc.plug("1-1", "1915:c00a", "X", None, [("ttyACM3", "01")])
    os.symlink("ttyACM3", pc.dev / "ppk2")
    name = f"{pc.dev}/ppk2"
    assert pc.finder.path("ppk2", name) == name
    assert pc.finder.find("ppk2", name).node == "ttyACM3"
    assert pc.finder.path("ppk2", f"{pc.dev}/nothere") == f"{pc.dev}/nothere"
    assert pc.finder.find("ppk2", f"{pc.dev}/nothere") is None
    assert pc.finder.path("uart", "") is None and pc.finder.find("uart", "") is None


def test_known():
    assert known("1a86", "7523") == ("uart", "CH340")
    assert known("2e8a", "0003")[0] == "board"
    assert known("1234", "5678") == ("unknown", "")


@pytest.mark.skipif(os.getuid() == 0, reason="root may open anything")
def test_access(tmp_path):
    f = tmp_path / "tty"
    f.touch()
    assert access(str(f)) == OK
    f.chmod(0o400)
    assert access(str(f)) == REFUSED
    assert access(str(tmp_path / "none")) == GONE


def test_access_blocked_by_the_container(monkeypatch):
    class Libc:
        @staticmethod
        def access(path, mode):
            return -1
    monkeypatch.setattr(ports.ctypes, "CDLL", lambda *a, **k: Libc)
    monkeypatch.setattr(ports.ctypes, "get_errno", lambda: 1)  # EPERM: a device rule, not the file's rights
    assert access("/dev/ttyUSB0") == BLOCKED


def test_ids_cant_be_paths():
    for bad in ("/dev/ttyUSB0", "usb:../../etc:1:2:00", "usb:0403:6001:a/b:00", "usb:0403:6001:a b:00", "sim://", "usb:", "x"):
        assert not PORT_ID.match(bad), bad
    assert PORT_ID.match(port_id("0403", "6001", "we/ird: se\nrial", "1-1", "00"))


def test_a_simulated_bench_never_names_a_real_port():
    f = SimFinder()
    assert {p.kind for p in f.serial()} == {"ppk2", "board", "uart", "unknown"}
    for p in f.serial():
        assert f.path("uart", p.id) == "sim://"
        assert not os.path.exists(p.path)
    assert f.find("ppk2", "sim://").kind == "ppk2" and f.find("uart", "sim://").kind == "uart"
    f.unplugged.add("ttyUSB0")
    assert f.path("uart", "usb:0403:6001:SIMFTDI1:00") is None
