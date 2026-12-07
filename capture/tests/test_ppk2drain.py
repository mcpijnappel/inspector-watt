"""The PPK2's port read by a process of its own (#87), on a pseudo-terminal standing in for the PPK2."""

import fcntl
import os
import threading
import time
import tty

import pytest

from capture import hostclock
from capture.ppk2drain import Direct, Drain, open_feed
from capture.sim import SimPPK2Serial


class Port:
    """What Drain needs of a pyserial port: its descriptor."""

    def __init__(self, fd):
        self.fd = fd

    def fileno(self):
        return self.fd


@pytest.fixture
def pty():
    """(the PPK2's end, the port as pyserial opens it: raw, non-blocking)"""
    m, s = os.openpty()
    tty.setraw(s)
    fcntl.fcntl(s, fcntl.F_SETFL, fcntl.fcntl(s, fcntl.F_GETFL) | os.O_NONBLOCK)
    yield m, s
    for fd in (m, s):
        try:
            os.close(fd)
        except OSError:
            pass


def take(d, n, timeout=5.0):
    out, last = b"", None
    end = time.monotonic() + timeout
    while len(out) < n:
        assert time.monotonic() < end, f"got {len(out)} of {n} bytes"
        t, data = d.read(0.05)
        if data:
            out += data
            last = t
    return out, last


def test_what_the_port_sends_comes_through_with_when_it_was_read(pty):
    m, s = pty
    d = Drain(Port(s))
    try:
        before = hostclock.now()
        os.write(m, b"abcd" * 100)
        data, t = take(d, 400)
        assert data == b"abcd" * 100 and before <= t <= hostclock.now()
        assert d.read(0.05) == (None, b"")  # nothing more: waits, then nothing
    finally:
        d.close()


def test_it_reads_on_while_capture_is_busy(pty):
    """Capture doesn't read for 1.5 s: the process does, so the port's small buffer never fills (on a PPK2 that's
    when it drops samples)."""
    m, s = pty
    d = Drain(Port(s))
    blob = os.urandom(400_000)
    done = threading.Event()

    def ppk2():  # blocks when the port's buffer is full, like a PPK2 that can't send
        view = memoryview(blob)
        while view:
            view = view[os.write(m, view[:4096]):]
        done.set()

    threading.Thread(target=ppk2, daemon=True).start()
    try:
        assert done.wait(3)  # all sent, though nothing was read here
        time.sleep(0.2)
        data, _ = take(d, len(blob))
        assert data == blob
    finally:
        d.close()


def test_small_reads_come_in_batches_of_about_50_ms(pty):
    """The port gives a few hundred bytes at a time; decoding each on its own costs far more than in 50 ms batches."""
    m, s = pty
    d = Drain(Port(s))

    def ppk2():
        for _ in range(40):  # 40 x 400 bytes over ~200 ms
            os.write(m, b"x" * 400)
            time.sleep(0.005)

    threading.Thread(target=ppk2, daemon=True).start()
    try:
        sizes = []
        while sum(sizes) < 16_000:
            _, data = d.read(1.0)
            assert data
            sizes.append(len(data))
        assert len(sizes) <= 8 and max(sizes) >= 3200  # not 40 pieces of 400
    finally:
        d.close()


def test_what_came_before_a_flush_is_left_out(pty):
    m, s = pty
    d = Drain(Port(s))
    try:
        os.write(m, b"old!")
        time.sleep(0.3)  # read by the process meanwhile
        d.flushed = hostclock.now()
        os.write(m, b"new!")
        assert take(d, 4)[0] == b"new!"
    finally:
        d.close()


def test_unplugged_ends_it(pty):
    m, s = pty
    d = Drain(Port(s))
    try:
        os.close(m)
        with pytest.raises(OSError):
            end = time.monotonic() + 5
            while time.monotonic() < end:
                d.read(0.05)
    finally:
        d.close()


def test_the_simulator_is_read_by_capture_itself():
    feed = open_feed(SimPPK2Serial(), 4096)
    assert isinstance(feed, Direct)


# the whole PPK2 box, its port a real one ------------------------------------------------------------------------
class FakePPK2:
    """The simulated PPK2 behind a pseudo-terminal: what capture writes are its commands, what it makes is sent."""

    def __init__(self, m):
        self.m, self.sim = m, SimPPK2Serial(timeout=0.005)
        self.stop = threading.Event()
        self.t = threading.Thread(target=self._run, daemon=True)
        self.t.start()

    def _run(self):
        import select
        while not self.stop.is_set():
            if select.select([self.m], [], [], 0.002)[0]:
                try:
                    cmd = os.read(self.m, 64)
                except OSError:
                    return
                self.sim.write(cmd)
            data = self.sim.read(1 << 16)
            view = memoryview(data)
            while view and not self.stop.is_set():
                try:
                    view = view[os.write(self.m, view):]
                except BlockingIOError:
                    time.sleep(0.001)
                except OSError:
                    return


def test_a_ppk2_on_a_real_port_is_read_by_its_process(pty):
    from capture.ppk2box import PPK2
    from capture.ringbuffer import RingBuffer
    from capture.timeline import Timeline

    m, s = pty
    path = os.ttyname(s)
    fcntl.fcntl(m, fcntl.F_SETFL, fcntl.fcntl(m, fcntl.F_GETFL) | os.O_NONBLOCK)
    fake = FakePPK2(m)
    ring = RingBuffer(20 * 100_000)
    tl = Timeline(ring)
    tl.start()
    box = PPK2(path, tl, auto_stream=True, max_voltage_mv=4200)
    box.start()
    try:
        end = time.monotonic() + 10
        while not box.meter.flowing:
            assert time.monotonic() < end, box.error
            time.sleep(0.05)
        assert isinstance(box._feed, Drain)
        t0, n0 = time.monotonic(), box.meter.stats.samples
        time.sleep(3)
        rate = (box.meter.stats.samples - n0) / (time.monotonic() - t0)
        assert 90_000 < rate < 110_000
        s_ = box.meter.stats
        assert s_.lost == s_.gaps == s_.corrupt == s_.missed == 0
        box.drop(20_000)  # it never sent these: a gap of their size (in one or two, as it falls on the checks)
        end = time.monotonic() + 8
        while s_.missed < 19_968 - 300:
            assert time.monotonic() < end, s_.missed
            time.sleep(0.1)
        time.sleep(3)
        assert s_.missed == pytest.approx(19_968, abs=300) and s_.lost == 0
    finally:
        box.stop()
        tl.stop()
        fake.stop.set()
