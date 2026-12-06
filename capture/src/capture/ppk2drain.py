"""The PPK2's USB, read by a process of its own (#87).

The PPK2 sends 400 kB/s and holds little of it: when the PC doesn't read in time it drops whole buffers of samples,
and its counter can't tell (clocksync.py notices them afterwards). Capture is one Python process: decoding, live
serving and storing share its GIL, and on a slow PC (a Raspberry Pi 4 with the web UI open) one of them now and then
held the reader up long enough to lose samples.

So a small process does nothing but read the port: `python -m capture.ppk2drain`, with the port as its stdin and a
pipe as its stdout. Each read goes into the pipe as a frame (the CLOCK_BOOTTIME moment it was read, its length, the
bytes); the pipe holds about 2.5 s of samples while capture is busy. Capture keeps the port open for its commands
(they go out on its own descriptor) and reads the frames (Drain). The port is the same open file in both, so it stays
opened exclusively.

The simulator's port is no file: capture reads it itself (Direct).
"""

from __future__ import annotations

import fcntl
import logging
import os
import select
import struct
import subprocess
import sys
import time

from . import hostclock

log = logging.getLogger(__name__)

HEADER = struct.Struct("<dI")  # when it was read (CLOCK_BOOTTIME, = hostclock.now), how many bytes follow
PIPE_SIZE = 1 << 20  # what Linux lets anyone ask for (fs.pipe-max-size): ~2.6 s at 400 kB/s
F_SETPIPE_SZ = 1031
READ_MAX = 1 << 20
TAKE_MAX = 1 << 18  # Drain.read gives at most about this much at a time (what's there, joined)
BATCH_S = 0.05  # ... and waits this long after the first of it for more (decoding small pieces costs a lot)
BATCH_BYTES = 20_000  # ... unless it has this much (50 ms of samples)


class Direct:
    """Capture reads the port itself (the simulator)."""

    def __init__(self, ser, read_size: int):
        self.ser = ser
        self.read_size = read_size
        self.flushed = 0.0  # unused here: reset_input_buffer clears the port itself

    def read(self, timeout: float) -> tuple[float, bytes]:
        data = self.ser.read(self.read_size)  # waits up to the port's own timeout
        return hostclock.now(), data

    def close(self) -> None:
        pass


class Drain:
    """The reading process, from capture's side: frames out of its pipe."""

    def __init__(self, ser):
        r, w = os.pipe()
        try:
            fcntl.fcntl(r, F_SETPIPE_SZ, PIPE_SIZE)
        except OSError as e:
            log.warning("PPK2 reader: pipe stays at its default size (%s)", e)
        try:
            self.proc = subprocess.Popen([sys.executable, "-m", "capture.ppk2drain"], stdin=ser.fileno(), stdout=w,
                                         close_fds=True)
        except BaseException:
            os.close(r)
            raise
        finally:
            os.close(w)
        self._r = r
        self._buf = bytearray()
        self.flushed = 0.0  # frames read before this moment are thrown away (Meter.start_stream)

    def read(self, timeout: float) -> tuple[float | None, bytes]:
        """What came in, joined, and when the last of it was read; (None, b"") after `timeout` without anything.
        It waits until BATCH_S after the first of it, or BATCH_BYTES: decoding many small reads costs far more.
        OSError: the process ended (the PPK2 was unplugged)."""
        out, taken, arrival, first = [], 0, None, None
        while True:
            buf, pos = self._buf, 0
            while len(buf) - pos >= HEADER.size and taken < TAKE_MAX:
                t, n = HEADER.unpack_from(buf, pos)
                if len(buf) - pos - HEADER.size < n:
                    break
                if t >= self.flushed:
                    out.append(bytes(buf[pos + HEADER.size:pos + HEADER.size + n]))
                    taken += n
                    arrival = t
                    first = t if first is None else first
                pos += HEADER.size + n
            del buf[:pos]
            if taken >= BATCH_BYTES:
                break
            wait = timeout if first is None else first + BATCH_S - hostclock.now()
            if wait <= 0 or not select.select([self._r], [], [], wait)[0]:
                break
            chunk = os.read(self._r, READ_MAX)
            if not chunk:
                raise OSError(f"the PPK2's reader ended (exit code {self.proc.wait(1)})")
            self._buf += chunk
        return (arrival, b"".join(out)) if out else (None, b"")

    def close(self) -> None:
        self.proc.kill()
        try:
            self.proc.wait(2)
        except subprocess.TimeoutExpired:
            pass
        os.close(self._r)


def open_feed(ser, read_size: int) -> Direct | Drain:
    """A port with a file descriptor gets its own reading process; if that can't start, capture reads it itself."""
    try:
        ser.fileno()
    except (AttributeError, OSError, ValueError):
        return Direct(ser, read_size)
    try:
        return Drain(ser)
    except OSError as e:
        log.error("PPK2: can't start its reader process (%s); reading it here", e)
        return Direct(ser, read_size)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


def main() -> int:
    """The process: port on stdin (non-blocking, as pyserial opened it), frames to stdout."""
    try:
        fcntl.fcntl(1, F_SETPIPE_SZ, PIPE_SIZE)
    except OSError:
        pass
    parent = os.getppid()
    poll = select.poll()
    poll.register(0, select.POLLIN | select.POLLERR | select.POLLHUP)
    while True:
        if not poll.poll(1000):
            if os.getppid() != parent:  # capture is gone
                return 0
            continue
        try:
            data = os.read(0, READ_MAX)
        except BlockingIOError:
            continue
        except OSError:
            return 1  # unplugged
        if not data:
            return 1
        try:
            _write_all(1, HEADER.pack(time.clock_gettime(time.CLOCK_BOOTTIME), len(data)) + data)
        except BrokenPipeError:
            return 0


if __name__ == "__main__":
    sys.exit(main())
