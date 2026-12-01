"""Are the wires on the right channels? On made-up samples: no raw ones of the swapped bus of 2026-11-30 were kept, but what
it decoded to is known (one-bit addresses, no data), and the simulated one below gives the same."""

import numpy as np
import pytest
from fastapi.testclient import TestClient

import signals
from pst_analyzer import check, demo, uart
from pst_analyzer import decode as dec
from pst_analyzer.check import I2cCheck, TextCheck
from pst_analyzer.main import Analyzer, create_app
from pst_analyzer.stream import Ring, Timing
from pst_analyzer.uart import Decoder
from signals import Bus

RATE = 4_000_000
WIRES = {"right": (0, 1), "swapped": (1, 0)}  # (SDA, SCL) in the settings; the bus has SDA on D0, SCL on D1


def run(x, sda=0, scl=1, rate=RATE, chunk=check.CHUNK, first=0, c=None, t=0.0):
    """The check after these samples, fed in chunks as the stream's reader does; t: the time of the first one."""
    c = c or I2cCheck(sda, scl)
    data = x.astype(np.uint8).tobytes()
    for i in range(0, len(data), chunk):
        c.feed(first + i, data[i:i + chunk], t + (i + chunk) / rate)
    return c


def both(x, **kw):
    """What it says with the settings right, and with the wires swapped."""
    return run(x, 0, 1, **kw).state, run(x, 1, 0, **kw).state


def traffic(kind, n=40):
    b = Bus(seed=3)
    for i in range(n):
        match kind:
            case "random":
                b.msg(0x44, [int(v) for v in b.rng.integers(0, 256, 4)])
            case "zeros":
                b.msg(0x44, [0] * 6)
            case "ones":
                b.msg(0x44, [0xFF] * 6)
            case "one register polled":
                b.msg(0x39, [0x93], [0])
            case "address scan":
                b.msg(8 + i, [], nack=True)
            case "0x55":
                b.msg(0x2A, [0x55] * 8)
            case "a switch's port writes":
                b.msg(0x70, [1 << i % 8])
        b.idle(1e-3)
    return b.samples()


KINDS = ("random", "zeros", "ones", "one register polled", "address scan", "0x55", "a switch's port writes")


@pytest.mark.parametrize("kind", KINDS)
def test_the_seven_kinds_of_traffic(kind):
    assert both(traffic(kind)) == ("ok", "swapped")


@pytest.mark.parametrize("rate,hz", [(1e6, 100e3), (1e6, 400e3), (4e6, 100e3), (4e6, 400e3), (4e6, 1e6), (24e6, 400e3)])
def test_speeds(rate, hz):
    assert both(Bus(int(rate), hz).board(60).samples(), rate=rate) == ("ok", "swapped")


def test_what_is_known_of_the_swapped_bench():
    """Swapped, sigrok decoded only addresses (mostly of one bit) and no data: so does this, and the check says why."""
    x = Bus(seed=5).board(60).samples()
    wrong = dec.decode(x.tobytes(), RATE, {"i2c_sda": "D1", "i2c_scl": "D0"})["i2c"]
    assert sum(len(p["bytes"]) for t in wrong for p in t["parts"]) == 0
    right = dec.decode(x.tobytes(), RATE, {"i2c_sda": "D0", "i2c_scl": "D1"})["i2c"]
    assert len(right) == 60 and sum(len(p["bytes"]) for t in right for p in t["parts"]) > 60
    assert both(x) == ("ok", "swapped")


def test_the_pieces_it_comes_in_dont_matter(monkeypatch):
    x = Bus(1_000_000, 100e3).board(40, gap=1e-4).samples()
    for (sda, scl), state in zip(WIRES.values(), ("ok", "swapped"), strict=True):
        assert {run(x, sda, scl, chunk=n).state for n in (1, 7, 1000, 10**9)} == {state}
    monkeypatch.setattr(check, "MIN_MESSAGES", 10**9)  # no verdict: the counts go on
    for sda, scl in WIRES.values():
        counts = [[(o.messages, o.fits, o.stopped, o._open, o._ticks) for o in (c.here, c.other)]
                  for c in (run(x, sda, scl, chunk=n) for n in (1, 13, 10**9))]
        assert counts[0] == counts[1] == counts[2] and max(n[1] for n in counts[0]) >= 40


def test_not_before_twenty_messages():
    for n, state in ((19, None), (30, "ok")):
        b = Bus()
        for _ in range(n):
            b.msg(0x44, [0xFD])
            b.idle(1e-3)
        x = b.samples()
        assert run(x).state == state and run(x, 1, 0).state == (state and "swapped")
    r = run(Bus().board(8).samples()).result(1.0)
    assert r["state"] == "checking" and 8 <= r["seen"] < r["need"] == 20


def test_it_adds_up_while_the_bus_is_idle_for_minutes_and_stays():
    """A board that wakes now and then: five messages, ten minutes asleep. Swapped or not, the sleep changes nothing."""
    for (sda, scl), state in zip(WIRES.values(), ("ok", "swapped"), strict=True):
        c, t, n = I2cCheck(sda, scl), 0.0, 0
        for wake in range(10):
            x = Bus(seed=wake).board(5).samples()
            run(x, c=c, first=n, t=t)
            n, t = n + len(x), t + 600
            assert c.result(t)["state"] == (state if c.state else "quiet")
        assert c.state == state
        assert c.result(t + 86400)["state"] == state and c.result(t + 86400)["idle_s"] > 86000


def test_clock_stretching_and_repeated_starts():
    assert both(Bus(stretch=0.4).board(60).samples()) == ("ok", "swapped")


def test_a_stream_that_begins_in_the_middle_of_a_message():
    x = Bus().board(60).samples()
    for at in (170, 205, 333, 700, 4321):
        assert both(x[at:]) == ("ok", "swapped")


# noise: late is fine, wrong isn't -----------------------------------------------------------------------------
def glitches(x, rng, p, width=1):
    x = x.copy()
    for b in (0, 1):
        for i in rng.integers(0, len(x) - width, rng.poisson(p * len(x))):
            x[i:i + width] ^= 1 << b
    return x


def slow_edges(x, rng, width):
    """Edges without hysteresis: the samples after one are anything."""
    x = x.copy()
    for b in (0, 1):
        s = x >> b & 1
        e = np.flatnonzero(s[1:] != s[:-1]) + 1
        for k in range(width):
            j = e + k
            j = j[j < len(x)]
            x[j[rng.random(len(j)) < 0.5]] ^= 1 << b
    return x


def dropped(x, rng, every_s, n):
    keep = np.ones(len(x), bool)
    for i in rng.integers(0, len(x) - n, int(len(x) / RATE / every_s)):
        keep[i:i + n] = False
    return x[keep]


def test_a_little_noise_changes_nothing():
    x, rng = Bus(seed=2).board(200).samples(), np.random.default_rng(1)
    for y in (glitches(x, rng, 1e-5), glitches(x, rng, 2e-5, 3), slow_edges(x, rng, 1), dropped(x, rng, 1e-2, 2000),
              dropped(x, rng, 3e-3, 2000), dropped(x, rng, 1e-3, 20)):
        assert both(y) == ("ok", "swapped")


@pytest.mark.parametrize("seed", range(4))
def test_with_any_amount_of_noise_it_is_never_the_wrong_way_round(seed):
    rng = np.random.default_rng(seed)
    x = Bus(seed=seed).board(150).samples()
    for y in [*(glitches(x, rng, p, w) for p in (1e-4, 3e-4, 1e-3, 1e-2, 0.1) for w in (1, 3)),
              *(slow_edges(x, rng, w) for w in (2, 3, 5)), *(dropped(x, rng, 1e-3, n) for n in (200, 2000)),
              np.where(rng.random(len(x)) < 0.5, x, x[::-1])]:
        right, swapped = both(y)
        assert right != "swapped" and swapped != "ok"


def test_lines_that_are_no_bus_are_never_swapped():
    rng = np.random.default_rng(7)
    x = Bus().board(150).samples()
    scl, sda = x >> 1, x & 1
    t = np.arange(4_000_000)
    hum = np.sin(2 * np.pi * 50 * t / RATE)
    uarts = [np.frombuffer(signals.uart(bytes(rng.integers(0, 256, 2000).tolist()), RATE, 115200, pin=0, rest=0), np.uint8)
             for _ in range(2)]
    n = min(map(len, uarts))
    lines = {
        "noise": rng.integers(0, 4, 500_000), "slow noise": np.repeat(rng.integers(0, 4, 20_000), 20),
        "SCL not clipped, high": x | 2, "SDA not clipped, high": x | 1, "SCL not clipped, low": x & 1, "SDA not clipped, low": x & 2,
        "SDA not clipped, follows SCL": scl << 1 | (scl ^ (rng.random(len(x)) < 0.01)),
        "SCL not clipped, follows SDA": sda | np.roll(sda, 1) << 1, "both on SDA": sda | sda << 1, "both on SCL": scl | scl << 1,
        "hum on both": (hum + rng.normal(0, 0.02, len(t)) > 0) | (hum + rng.normal(0, 0.02, len(t)) > 0) << 1,
        "hum on one": (hum + rng.normal(0, 0.02, len(t)) > 0) | 2,
        "two UARTs": uarts[0][:n] | uarts[1][:n] << 1, "a UART and nothing": uarts[0] | 2,
    }
    for what, y in lines.items():
        for state in both(y.astype(np.uint8)):
            assert state in (None, "nonsense"), what


@pytest.mark.parametrize("idle", ["low", "high", "last bit"])
@pytest.mark.parametrize("data", ["random", "zeros", "ones", "odd"])
@pytest.mark.parametrize("mode", [0, 3])
@pytest.mark.parametrize("size", [1, 2, 8, 17])
def test_spi_on_the_i2c_channels_is_never_swapped(mode, size, data, idle):
    """Wired wrong, or the settings are: 8 bytes are 64 ticks, like an I2C message of 7, but swapping is no help."""
    rng = np.random.default_rng(size)
    out, bit, rest = [], 0, 2 if mode == 3 else 0
    for _ in range(200):
        for v in {"random": rng.integers(0, 256, size), "zeros": [0] * size, "ones": [255] * size,
                  "odd": rng.integers(0, 128, size) * 2 + 1}[data]:
            for k in range(7, -1, -1):
                bit = int(v >> k & 1)
                out += [bit] * 4 + [bit | 2] * 4  # data on D0, clock on D1
        out += [bit | rest] * 4 + [({"low": 0, "high": 1}.get(idle, bit)) | rest] * 50
    x = np.array(out, np.uint8)
    cs = np.array(([3] * 50 + [2] * 10 + ([0] * 4 + [2] * 4) * (8 * size) + [2] * 10) * 100, np.uint8)  # chip select as data
    for y in (x, cs):
        assert "swapped" not in both(y)


def test_an_unpowered_sensor_board_that_pulls_both_lines_low():
    """Sensor power off between wakes: both lines fall together and come back one after the other."""
    for (sda, scl), state in zip(WIRES.values(), ("ok", "swapped"), strict=True):
        b = Bus(seed=4)
        for _ in range(12):
            b.idle(2e-5, 1)  # the clock falls first, then both are low
            b.idle(5e-2, 0)
            b.idle(2e-5, 2)  # and it comes back first
            b.idle(2e-3)
            b.board(5)
        assert run(b.samples(), sda, scl).state == state
    b = Bus()  # power cycles and nothing said: no verdict
    for _ in range(200):
        b.idle(1e-3, 0)
        b.idle(1e-6, 1)
        b.idle(1e-3)
        b.idle(1e-6, 2)
    assert both(b.samples()) == (None, None)


# nothing sensible, quiet ------------------------------------------------------------------------------------------
def test_nothing_sensible_after_a_while_of_it():
    x = np.repeat(np.random.default_rng(0).integers(0, 4, 4000), 1000).astype(np.uint8)  # a second of noise
    c, n = I2cCheck(0, 1), 0
    for t in range(30):
        run(x, c=c, first=n, t=float(t))
        n += len(x)
        assert t in (19, 20, 21) or c.state == (None if t < 19 else "nonsense")
    assert c.result(30.0)["state"] == "nonsense"
    assert c.result(60.0)["state"] == "quiet"  # it stopped: the board is off, the clip is
    run(Bus().board(60).samples(), c=c, first=n, t=61.0)
    assert c.result(62.0)["state"] == "ok"


def test_a_long_message_is_not_nonsense():
    """A display's frame buffer in one message: the wrong order sees thousands that don't fit, and this one none yet."""
    b = Bus(hz=400e3)
    b.msg(0x3C, [0xFF] * 4000)
    x = b.samples()
    c, n = I2cCheck(0, 1), 0
    for t in range(40):
        run(x, c=c, first=n, t=float(t))
        n += len(x)
    assert c.state == "ok"


def test_quiet():
    c = run(np.full(RATE, 3))
    assert c.result(1.0) == {"state": "quiet", "sda": "D0", "scl": "D1", "fits": None, "messages": None, "seen": 0,
                             "need": 20, "idle_s": None}
    assert run(np.full(RATE, 3) ^ np.random.default_rng(0).integers(0, 2, RATE) * 4).result(1.0)["state"] == "quiet"  # D2 isn't ours


# clips that are moved ------------------------------------------------------------------------------------------------
def test_clips_moved_while_it_streams():
    x = Bus(seed=1).board(80).samples()
    y = (x >> 1) | (x & 1) << 1
    c = run(x)
    assert c.state == "ok"
    run(y, c=c, first=len(x), t=10.0)
    assert c.state == "swapped"
    run(x, c=c, first=2 * len(x), t=20.0)
    assert c.state == "ok"


def test_samples_that_were_skipped():
    x = Bus().board(80).samples()
    c, seen = I2cCheck(0, 1), 0
    for k in range(0, len(x), 100_000):  # 60 % of it only
        seen += c.feed(k, x[k:k + 60_000].tobytes(), k / RATE) > 0
    assert seen > 2 and c.state == "ok"
    for sda, scl in WIRES.values():  # what's cut in two by it isn't counted, nor made one with what comes after it
        b = Bus()
        b.msg(0x44, [0x12, 0x34])
        one = b.samples()
        c = run(one[: len(one) // 2], sda, scl)
        run(np.full(1000, one[len(one) // 2]), c=c, first=10**9)
        assert not c.here._open and not c.other._open
        n = c.here.messages + c.other.messages
        run(one[len(one) // 2:], c=c, first=2 * 10**9)
        assert max(c.here.fits, c.other.fits) == 0 and c.here.messages + c.other.messages >= n


class FakeStreamer:
    def __init__(self, driver, rate, conn=None):
        self.rate, self.running, self.error, self.restarts = rate, False, None, 0
        self.ring, self.timing = Ring(1 << 22), Timing(rate)

    def start(self):
        self.running = True

    def stop(self):
        self.running = False

    def status(self):
        return {"buffered_s": 0}


def module():
    a = Analyzer(scan=lambda driver: [{"description": "fx2", "conn": None}], api_url="http://nowhere", streamer_cls=FakeStreamer)
    c = TestClient(create_app(a, background=False))
    a.check()
    a.checker.step()
    return c, a


def test_check_of_the_module():
    c, a = module()
    x = Bus(seed=1).board(60).samples().tobytes()

    def talk():
        a.streamer.ring.append(x)
        a.checker.step()
        return c.get("/check").json()

    assert c.get("/check").json() == {"i2c": {"state": "quiet", "sda": "D0", "scl": "D1", "fits": None, "messages": None,
                                              "seen": 0, "need": 20, "idle_s": None}}
    r = talk()["i2c"]
    assert r["state"] == "ok" and r["fits"] == r["messages"] >= 20
    # the settings are swapped: from then on only what comes next counts
    assert c.put("/settings", json={"i2c_sda": "D1", "i2c_scl": "D0"}).status_code == 200
    r = c.get("/check").json()["i2c"]
    assert (r["state"], r["sda"], r["scl"]) == ("checking", "D1", "D0")
    a.checker.step()
    assert c.get("/check").json()["i2c"]["state"] == "quiet"
    r = talk()["i2c"]
    assert (r["state"], r["sda"], r["scl"]) == ("swapped", "D1", "D0")
    assert c.get("/status").json()["check"]["i2c"]["state"] == "swapped"
    # Swap in the settings: both in one go
    assert c.put("/settings", json={"i2c_sda": r["scl"], "i2c_scl": r["sda"]}).status_code == 200
    a.checker.step()
    assert talk()["i2c"]["state"] == "ok"
    a.streamer.restarts += 1  # the analyzer was unplugged: clips may have moved
    a.checker.step()
    assert c.get("/check").json()["i2c"]["state"] == "quiet"
    a.streamer.running = False
    a.checker.step()
    assert c.get("/check").json()["i2c"]["state"] == "off"
    c.put("/settings", json={"i2c_sda": "off", "i2c_scl": "off"})
    a.checker.step()
    assert c.get("/check").json() == {}


def test_a_very_busy_bus_is_read_in_part(monkeypatch):
    monkeypatch.setattr(check, "MAX_EDGES", 5000)
    monkeypatch.setattr(check, "CHUNK", 1 << 14)
    c, a = module()
    x = Bus(hz=1e6).board(400, gap=1e-5).samples()
    fed = []
    real = I2cCheck.feed
    monkeypatch.setattr(I2cCheck, "feed", lambda self, first, data, now: fed.append(real(self, first, data, now)) or fed[-1])
    for _ in range(5):
        a.streamer.ring.append(x.tobytes())
        a.checker.step()
    assert sum(fed) < 5 * 8000 < 5 * 20_000 and c.get("/check").json()["i2c"]["state"] == "ok"


# UART -------------------------------------------------------------------------------------------------------------
def text_after(sent, baud, read_at, seconds=8):
    """The check of a line that says this every second, read at another speed."""
    d, t = Decoder(RATE, read_at, 6), TextCheck()
    n = 0
    for s in range(seconds):
        x = signals.uart(sent, RATE, baud) + b"\xff" * 1000
        before = d.counts["framing"]
        got = d.feed(n, x)
        t.feed(bytes(b.value for b in got), d.counts["framing"] - before, float(s))
        n += len(x)
    return t.result(float(seconds - 1))


LINES = b"[12345][I][main.cpp:42] temperature 21.4 C, humidity 48 %, battery 3.71 V\r\nsleeping for 600 s\r\n"


@pytest.mark.parametrize("baud,read_at", [(115200, 9600), (115200, 57600), (115200, 74880), (115200, 230400), (115200, 460800),
                                          (115200, 921600), (9600, 115200), (460800, 115200), (460800, 921600),
                                          (921600, 115200)])
def test_text_at_a_wrong_speed_is_unreadable(baud, read_at):
    r = text_after(LINES, baud, read_at)
    assert r["state"] == "unreadable" and r["readable"] < 0.6


@pytest.mark.parametrize("baud", [9600, 115200, 460800])
def test_readable_text(baud):
    assert text_after(LINES, baud, baud) == {"state": "ok", "recent_bytes": 8 * len(LINES), "readable": 1.0}


def test_a_boot_loader_at_another_speed_is_no_reason_to_warn():
    t = TextCheck()
    junk = bytes(range(128, 256)) * 2
    for k in range(60):  # every second: 256 bytes of the boot loader, then (a moment later) the firmware's own
        t.feed(junk, 0, float(k))
        assert t.state in (None, "ok")
        t.feed(LINES, 0, k + 0.5)
    assert t.state == "ok" and t.result(60.0)["readable"] < 0.6


def test_unreadable_needs_enough_bytes_and_a_while():
    t = TextCheck()
    t.feed(bytes([200] * 40), 0, 0.0)
    t.feed(b"", 0, 8.0)
    assert t.result(8.0)["state"] == "checking"
    t = TextCheck()
    t.feed(b"", 200, 0.0)  # no stop bits: nothing came out of it
    assert t.state is None
    t.feed(b"", 0, 6.0)
    assert t.result(6.0) == {"state": "unreadable", "recent_bytes": 200, "readable": 0.0}
    assert t.result(600.0) == {"state": "unreadable", "recent_bytes": 0, "readable": None}  # the board sleeps: still true
    t.feed(LINES, 0, 601.0)
    assert t.result(601.0)["state"] == "ok"
    assert TextCheck().result(0.0) == {"state": "quiet", "recent_bytes": 0, "readable": None}


def test_a_log_at_a_wrong_speed_still_records():
    """Its lines hold NULs, which the database's text can't: they mustn't reach it."""
    assert uart.line_text(b"ab\0c\0\r\n") == "ab\ufffdc\ufffd"
    x = signals.uart(b"ab\0c\r\n", RATE, 115200)
    got = bytes(b.value for b in Decoder(RATE, 115200, 6).feed(0, x))
    assert got == b"ab\0c\r\n" and uart.line_text(got) == "ab\ufffdc"


def test_the_uart_in_the_module():
    c, a = module()
    c.put("/settings", json={"uart0_rx": "D6"})
    now = [0.0]
    a.uart.clock = lambda: now[0]
    a.uart.asked_at = 1e18  # (what it's for is set here)
    a.uart.post = lambda *_a, **_k: type("R", (), {"raise_for_status": lambda self: None})()
    u = lambda: c.get("/check").json()["uart0"]  # noqa: E731
    assert u() == {"pin": "D6", "use": "off", "baud": 115200, "state": "off", "recent_bytes": 0, "readable": None}

    def talk(use, baud):
        a.uart.stream = {"use": use, "baud": baud}
        a.streamer.timing.observe(1000.0, a.streamer.ring.end)
        a.uart.step()
        for _ in range(8):
            a.streamer.ring.append(signals.uart(LINES, RATE, 115200))
            now[0] += 1.0
            a.uart.step()
        return u()

    assert talk("main", 115200)["state"] == "ok"
    assert talk("main", 57600)["state"] == "unreadable"
    assert talk("extra", 115200)["state"] == "ok"
    assert talk("bus", 57600)["state"] == "off"  # a bus may well send binary
    a.streamer.running = False
    a.uart.step()
    assert u()["state"] == "off"


# the simulator's bus ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("rate", [1_000_000, 4_000_000])
def test_demo_bus_decodes_and_shows_swapped_and_not(rate):
    inj = demo.from_env(rate, "D7:115200", "D0:D1")
    x = np.frombuffer(b"".join(inj(bytes([0b01110100]) * 65536) for _ in range(6 * rate // 65536)), np.uint8)
    assert np.all((x >> 2 & 0b11111) == 0b11101)  # the other channels stay as they are
    out = dec.decode(x[:rate].tobytes(), rate, {"i2c_sda": "D0", "i2c_scl": "D1"})["i2c"]
    assert [dec.i2c_label(t) for t in out] == ["0x70 W1", "0x44 W1", "0x44 R6", "0x70 W1"] + ["0x39 W1 R1"] * 2 + ["0x39 W1 R2"]
    assert both(x, rate=rate) == ("ok", "swapped")
    d, n = Decoder(rate, 115200, 7), 0
    if rate >= 4_000_000:
        assert b"tick 2" in bytes(b.value for b in d.feed(n, x[:3 * rate].tobytes()))
    for bad in ("D0", "D0:D9", "0:1"):
        with pytest.raises(ValueError, match="ANALYZER_DEMO_I2C"):
            demo.from_env(rate, "", bad)
