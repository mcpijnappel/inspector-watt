import random
import re

import pytest
from fastapi.testclient import TestClient

from pst_analyzer import decode as dec
from pst_analyzer import sigrok
from pst_analyzer import uart
from pst_analyzer.demo import DemoUart, from_env, uart_wave
from pst_analyzer.main import Analyzer, create_app
from pst_analyzer.reader import UartReader, frame_event
from signals import uart as uart_signal
from test_analyzer import FX2, FakeStreamer

LOG = b"I (1234) main: wake 7, vbat=3.71V\r\nE (1300) sht4x: no answer\r\n\x00\xff\x7f binary \xb5\x62\n"


def decode_all(data, rate, baud, pin, chunks=None, first=0):
    """Our decoder over data (starting at absolute sample `first`), fed in the given chunk sizes (None: at once)."""
    d = uart.Decoder(rate, baud, pin)
    d.reset(first)
    out, pos = [], 0
    sizes = chunks or [len(data)]
    for n in sizes:
        if pos >= len(data):
            break
        out += d.feed(first + pos, data[pos:pos + n])
        pos += n
    while pos < len(data):  # the rest, if the sizes didn't cover it
        out += d.feed(first + pos, data[pos:])
        pos = len(data)
    return out, d


def sigrok_uart(data, rate, baud, pin):
    """sigrok's own uart decoder on the same samples: [(start bit's first sample, byte)]."""
    anns = dec.run_sigrok(data, rate, f"uart:rx={pin}:baudrate={baud}", "uart=rx-start:rx-data")
    starts = [a for a, _b, t in anns if t == "Start bit"]
    values = [int(t, 16) for _a, _b, t in anns if re.fullmatch(r"[0-9A-F]{2}", t)]
    assert len(starts) == len(values)
    return list(zip(starts, values))


# the decoder, checked against sigrok ------------------------------------------------------------------------
@pytest.mark.parametrize("rate,baud", [(1_000_000, 115200), (1_000_000, 9600), (4_000_000, 115200),
                                       (8_000_000, 921600), (1_000_000, 250_000)])
def test_same_bytes_as_sigrok(rate, baud):
    data = uart_signal(LOG, rate, baud, pin=6, gaps={5: 37, 20: 3})
    ours, d = decode_all(data, rate, baud, 6)
    theirs = sigrok_uart(data, rate, baud, 6)
    assert bytes(b.value for b in ours) == LOG == bytes(v for _s, v in theirs)
    assert all(abs(b.start - s) <= 1 for b, (s, _v) in zip(ours, theirs))
    assert d.counts == {"bytes": len(LOG), "framing": 0, "glitches": 0, "gaps": 0}


def test_random_bytes_and_other_pins_toggling_match_sigrok():
    rng = random.Random(3)
    payload = bytes(rng.randrange(256) for _ in range(300))
    clean = uart_signal(payload, 2_000_000, 115200, pin=3)
    noisy = bytes((s & 0x08) | (rng.randrange(256) & ~0x08) for s in clean)  # every other pin: noise
    ours, _ = decode_all(noisy, 2_000_000, 115200, 3)
    assert bytes(b.value for b in ours) == payload == bytes(v for _s, v in sigrok_uart(noisy, 2_000_000, 115200, 3))


def test_chunk_edges_lose_and_double_nothing():
    data = uart_signal(LOG * 3, 1_000_000, 115200, pin=0)
    whole, _ = decode_all(data, 1_000_000, 115200, 0)
    rng = random.Random(1)
    for sizes in ([1] * 2000 + [len(data)], [rng.randrange(1, 400) for _ in range(len(data) // 50)], [8, 9, 17] * 500):
        parts, _ = decode_all(data, 1_000_000, 115200, 0, chunks=sizes, first=10_000)
        assert [(b.start - 10_000, b.value) for b in parts] == [(b.start, b.value) for b in whole]


def test_a_low_line_is_a_framing_error_and_a_glitch_is_no_byte():
    rate, baud = 1_000_000, 115200
    ok = uart_signal(b"A", rate, baud, pin=1, rest=0)
    low = bytes([0]) * 300  # the board lost power: TX low
    glitch = bytes([2]) * 50 + bytes([0]) * 2 + bytes([2]) * 200  # 2 samples low: not a start bit
    data = ok + glitch + low + bytes([2]) * 100 + uart_signal(b"B", rate, baud, pin=1, rest=0)
    out, d = decode_all(data, rate, baud, 1)
    assert [chr(b.value) for b in out] == ["A", "B"]
    assert d.counts["framing"] == 1 and d.counts["glitches"] == 1


def test_lost_samples_start_again():
    d = uart.Decoder(1_000_000, 115200, 0)
    data = uart_signal(b"xy", 1_000_000, 115200, pin=0)
    d.reset(0)
    d.feed(0, data[:300])  # in the middle of 'x'
    out = d.feed(5000, data)  # the ring overran: these start later than we got to
    assert d.counts["gaps"] == 1 and bytes(b.value for b in out) == b"xy"


def test_speed_needs_enough_samples_per_bit():
    with pytest.raises(uart.UartError, match="at least 3.69 MHz"):
        uart.Decoder(1_000_000, 921600, 0)
    uart.Decoder(4_000_000, 921600, 0)


# lines and frames -------------------------------------------------------------------------------------------
def frames_of(data, framer, rate=1_000_000, baud=115200, pin=6, chunk=None):
    d = uart.Decoder(rate, baud, pin)
    d.reset(0)
    out, pos = [], 0
    for n in ([chunk] * (len(data) // chunk + 1) if chunk else [len(data)]):
        out += framer.feed(d.feed(pos, data[pos:pos + n]), d.pos)
        pos += n
    return out


def test_log_lines_end_at_newlines_and_wait_across_chunks():
    data = uart_signal(b"first line\r\nsecond", 1_000_000, 115200) + uart_signal(b" half\n", 1_000_000, 115200)
    for chunk in (None, 97, 1000):
        lines = frames_of(data, uart.Framer.for_log(1_000_000), chunk=chunk)
        assert [uart.line_text(f.data) for f in lines] == ["first line", "second half"]
    first = lines[0]
    assert first.start == 200 and first.end > first.start  # the first start bit (after 200 idle samples)


def test_a_quiet_partial_line_goes_after_half_a_second():
    rate = 1_000_000
    data = uart_signal(b"no newline", rate, 115200, idle=200)
    fr = uart.Framer.for_log(rate)
    assert frames_of(data, fr) == []  # not yet: the line may go on
    d = uart.Decoder(rate, 115200, 6)
    d.reset(0)
    fr = uart.Framer.for_log(rate)
    out = fr.feed(d.feed(0, data + bytes([0xFF]) * 600_000), d.pos)
    assert [f.data for f in out] == [b"no newline"]


def test_bus_frames_end_at_a_newline_or_a_gap():
    rate, baud = 1_000_000, 9600
    byte = 10 * rate / baud
    nmea = b"$GPGGA,123519,4807.038,N*47\r\n$GPRMC,123520*6A\r\n"
    ubx = b"\xb5\x62\x01\x07\x00\x00"
    data = uart_signal(nmea + ubx + ubx, rate, baud, gaps={len(nmea): int(40 * byte), len(nmea) + 6: int(25 * byte)},
                       idle=int(30 * byte))
    out = frames_of(data, uart.Framer.for_bus(rate, baud), rate, baud, chunk=5000)
    cut = nmea.index(b"\n") + 1
    assert [f.data for f in out] == [nmea[:cut], nmea[cut:], ubx, ubx]
    ev = [frame_event(f, lambda n: 1000 + n / rate) for f in out]
    assert ev[0]["kind"] == "uart" and ev[0]["data"]["text"] == "$GPGGA,123519,4807.038,N*47"
    assert ev[2]["data"] == {"len": 6, "hex": "B5 62 01 07 00 00", "label": "UART 6 B: B5 62 01 07 00 00"}
    assert 1000 < ev[0]["t"] < ev[0]["end_t"] <= ev[1]["t"]  # back to back: one ends where the next starts


def test_long_lines_are_cut():
    fr = uart.Framer(gap=10**9, max_len=5)
    bs = [uart.Byte(i * 10, i * 10 + 10, ord("a")) for i in range(12)]
    assert [len(f.data) for f in fr.feed(bs, 120)] == [5, 5] and fr.pending == 2


# the demo signal -------------------------------------------------------------------------------------------
def test_the_demo_puts_a_log_on_one_channel():
    rate = 1_000_000
    inj = from_env(rate, "D7:115200")
    assert from_env(rate, "") is None
    with pytest.raises(ValueError):
        from_env(rate, "D9:115200")
    chunks = [inj(bytes([0x55]) * 100_000) for _ in range(25)]  # 2.5 s of the demo device's chunks
    data = b"".join(chunks)
    assert all(s & 0x7F == 0x55 for s in data[:1000])  # the other channels are left alone
    lines = frames_of(data, uart.Framer.for_log(rate), rate, 115200, pin=7, chunk=100_000)
    assert [uart.line_text(f.data) for f in lines][:2] == ["[analyzer demo] t=1.0s tick 1 vbat=3.70V",
                                                           "[analyzer demo] t=2.0s tick 2 vbat=3.70V"]
    assert isinstance(inj, DemoUart) and len(uart_wave(b"", rate, 115200)) == 0


# the module: wiring, provides, uses -------------------------------------------------------------------------
class Api:
    """What the module asks the api (the stream's use) and sends it (lines, events)."""

    def __init__(self, stream):
        self.stream, self.lines, self.events, self.asked = stream, [], [], 0

    def get(self, url, **kw):
        assert url.endswith("/api/modules/analyzer/streams")
        self.asked += 1
        return Resp({"uart0": self.stream} if self.stream else {})

    def post(self, url, json=None, **kw):
        assert url.endswith("/api/modules/analyzer/lines") and json["source"] == "uart0"
        self.lines += json["lines"]
        return Resp({"added": len(json["lines"])})


class Resp:
    def __init__(self, body):
        self.body = body

    def raise_for_status(self):
        pass

    def json(self):
        return self.body


def uart_module(data, monkeypatch, stream, pin="D6"):
    FakeStreamer.data = data
    a = Analyzer(scan=lambda driver: sigrok.parse_scan(FX2), api_url="http://nowhere", streamer_cls=FakeStreamer)
    a.values.update(samplerate_hz=1_000_000, uart0_rx=pin, i2c_sda="D0", i2c_scl="D1")
    api = Api(stream)
    a.uart = UartReader(a, get=api.get, post=api.post)

    def post_events(items, live=True, record=True):
        api.events.append((items, live, record))
        return {"live": len(items)}
    monkeypatch.setattr(a, "post_events", post_events)
    return TestClient(create_app(a, background=False)), a, api


def stream_more(a, data):
    """More samples arrive (after the ones the stream started with)."""
    s = a.streamer
    s.ring = s.ring if s.ring.capacity >= s.ring.end + len(data) else _grow(s.ring, len(data))
    s.ring.append(data)


def _grow(ring, extra):
    from pst_analyzer.stream import Ring
    r = Ring(ring.capacity + extra + 10)
    r.end = ring.start
    r.append(ring.read(ring.start, ring.end)[1])
    return r


def test_the_main_log_goes_to_the_api_with_its_times(monkeypatch):
    _c, a, api = uart_module(b"\xff" * 1000, monkeypatch, {"use": "main", "baud": 115200})
    a.check()
    a.uart.step()  # starts at the newest sample
    assert a.uart.decoder is not None and api.lines == []
    stream_more(a, uart_signal(b"boot ok\r\nwake 1\nhal", 1_000_000, 115200))
    a.uart.step()
    assert [ln["text"] for ln in api.lines] == ["boot ok", "wake 1"]
    t0 = 1000.0 + (1000 + 200) / 1e6  # sample 0 at unix 1000; the first start bit 200 samples into the new data
    assert abs(api.lines[0]["t"] - t0) < 1e-5 and api.lines[1]["t"] > api.lines[0]["t"]
    stream_more(a, uart_signal(b"f\n", 1_000_000, 115200))
    a.uart.step()
    assert [ln["text"] for ln in api.lines] == ["boot ok", "wake 1", "half"]
    assert a.uart.status()["lines"] == 3 and api.events == []
    assert "UART on D6 at 115200 baud (main)" in a.health()["detail"]


def test_bus_use_posts_uart_events(monkeypatch):
    _c, a, api = uart_module(b"\xff" * 10, monkeypatch, {"use": "bus", "baud": 9600})
    a.check()
    a.uart.step()
    stream_more(a, uart_signal(b"$GPGSV,1,1*79\r\n", 1_000_000, 9600))
    a.uart.step()
    assert api.lines == [] and len(api.events) == 1
    items, live, record = api.events[0]
    assert (live, record) == (True, True) and items[0]["kind"] == "uart" and items[0]["data"]["text"] == "$GPGSV,1,1*79"


def test_off_and_unwired_send_nothing(monkeypatch):
    sig = uart_signal(b"hello\n", 1_000_000, 115200)
    for stream, pin in (({"use": "off"}, "D6"), (None, "D6"), ({"use": "main"}, "off")):
        _c, a, api = uart_module(b"\xff" * 10, monkeypatch, stream, pin=pin)
        a.check()
        a.uart.step()
        stream_more(a, sig)
        a.uart.step()
        assert api.lines == [] and api.events == [] and a.uart.decoder is None


def test_undelivered_lines_wait_for_the_api(monkeypatch):
    _c, a, api = uart_module(b"\xff" * 10, monkeypatch, {"use": "extra"})
    real_post, fails = api.post, [True]

    def post(url, json=None, **kw):
        if fails[0]:
            import httpx
            raise httpx.ConnectError("api down")
        return real_post(url, json=json)
    a.uart.post = post
    a.check()
    a.uart.step()
    stream_more(a, uart_signal(b"one\ntwo\n", 1_000_000, 115200))  # default speed: 115200
    a.uart.step()
    assert api.lines == [] and a.uart.status()["pending"] == 2
    fails[0] = False
    a.uart.step()
    assert [ln["text"] for ln in api.lines] == ["one", "two"] and a.uart.status()["pending"] == 0


def test_a_speed_too_fast_for_the_sample_rate_says_so(monkeypatch):
    _c, a, _api = uart_module(b"\xff" * 10, monkeypatch, {"use": "main", "baud": 921600})
    a.check()
    a.uart.step()
    h = a.health()
    assert not h["ok"] and "needs a sample rate of at least 3.69 MHz" in h["detail"]


def test_it_provides_the_uart_only_while_wired(monkeypatch):
    c, a, _api = uart_module(b"", monkeypatch, None, pin="off")
    kinds = lambda: [(p["kind"], p["id"]) for p in c.get("/module").json()["provides"]]  # noqa: E731
    assert kinds() == [("bus", "i2c"), ("bus", "spi")]
    assert c.put("/settings", json={"uart0_rx": "D5"}).status_code == 200
    assert kinds() == [("bus", "i2c"), ("bus", "spi"), ("serial", "uart0"), ("bus", "uart")]
    d = c.get("/module").json()
    assert any(s["key"] == "uart0_rx" and s["group"] == "wiring" for s in d["settings"])
    assert any(e["kind"] == "uart" for e in d["events"])
    r = c.put("/settings", json={"uart0_rx": "D0"})  # I2C SDA is on D0
    assert r.status_code == 422 and "used twice" in r.text
    assert c.get("/status").json()["uart"]["pin"] == "D5"


def test_wiring_check_counts_the_uart_pin():
    dec.check_wiring({"i2c_sda": "D0", "i2c_scl": "D1", "uart0_rx": "D2"})
    with pytest.raises(dec.DecodeError):
        dec.check_wiring({"spi_clk": "D2", "uart0_rx": "D2"})
