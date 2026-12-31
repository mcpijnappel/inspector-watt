"""The PPK2 on the bench: one box, one serial link, two jobs. `PPK2` owns the link and its reader thread (reconnecting
when it's replugged); `PPK2Meter` is the bench's current meter and `PPK2Power` its power, both over that link. The
protocol itself is in ppk2.py.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

import serial

from . import hostclock
from .instruments import FAILING, IDLE, OK, DeviceError, entry
from .meter import Meter, RateMeter, StreamStats
from .power import Power
from .ppk2 import BYTES_PER_SAMPLE, SAMPLE_RATE_HZ, VDD_MIN_MV, Calibration, Decoder, PowerMode, PPK2Link
from .ppk2drain import open_feed
from .sim import SimPPK2Device
from .timeline import MEASURING_OFF, NO_METER, Timeline

log = logging.getLogger(__name__)

READ_SIZE = 65536
READ_TIMEOUT_S = 0.05
RETRY_S = 1.0
STALL_S = 2.0  # streaming but no data for this long: the PPK2 hung; reconnect

PROVIDES = [
    {"kind": "current", "id": "current", "label": "Current"},
    {"kind": "power", "id": "power", "label": "Power", "can_switch": True, "can_set": True},
    {"kind": "pins", "id": "logic", "label": "Logic pins D0-D7"},
]


def keep_dtr_on_close(ser) -> None:
    """Don't drop DTR when the port closes (clear HUPCL).

    Measured on the bench: when DTR drops after the port has been open for a while (e.g. this service
    restarting), the PPK2 sometimes switches its output off, so the board loses power and cold-boots.
    With DTR kept high the output stayed on in every trial. The setting sticks to the tty, so it also
    covers the close that happens when the process exits.
    """
    try:
        import termios
        attrs = termios.tcgetattr(ser.fd)
        attrs[2] &= ~termios.HUPCL
        termios.tcsetattr(ser.fd, termios.TCSANOW, attrs)
    except (ImportError, OSError, AttributeError) as e:
        log.warning("could not keep DTR high on close: %s", e)


class PPK2:
    """The box: its serial link, kept open by one reader thread. The meter gets what it reads; both jobs send their
    commands over it with `lock` held."""

    id = "ppk2"
    label = "PPK2"

    def __init__(self, port: str, timeline: Timeline, auto_stream: bool, max_voltage_mv: int,
                 path: Callable[[str], str | None] = lambda port: port or None, sim: SimPPK2Device | None = None):
        self.port = port  # a port setting (ports.py)
        self.path = path  # (port setting) -> what to open now, None: not plugged in
        self.timeline = timeline
        self.sim = sim or (SimPPK2Device() if port.startswith("sim://") else None)
        self.lock = threading.Lock()
        self.connected = False
        self.error: str | None = None
        self.calibration: Calibration | None = None
        self._ser = None
        self._link: PPK2Link | None = None
        self._feed = None  # what reads the port while it's connected (ppk2drain.py)
        self.retired = False  # taken off the bench (retire): no commands any more
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="ppk2", daemon=True)
        self.drop_bytes = 0  # tests: throw this much of what's read away, as if the PPK2 never sent it (drop())
        self.meter = PPK2Meter(self, auto_stream)
        self.power = PPK2Power(self, max_voltage_mv)

    # lifecycle -------------------------------------------------------------------------------------------
    def start(self) -> None:
        self._thread.start()

    def retire(self) -> None:
        """It's taken off the bench, or gets another port. Not while it powers the board, or may: it would go on doing so
        with nothing here to switch it off (a PPK2 keeps its output on when its port is closed)."""
        with self.lock:
            if self.connected and self.power.on is not False:
                raise DeviceError("the PPK2 powers the board: turn it off first" if self.power.on else
                                  "it isn't known whether the PPK2 powers the board: turn it off first")
            self.retired = True

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=3)
        if self._link:
            try:
                self._link.stop()
            except Exception:
                pass
        self.close()

    def _open(self):
        path = self.path(self.port)
        if path is None:
            raise OSError("not plugged in")
        if path.startswith("sim://"):
            return self.sim.open(READ_TIMEOUT_S)
        ser = serial.Serial(path, timeout=READ_TIMEOUT_S, exclusive=True)
        keep_dtr_on_close(ser)
        return ser

    def _connect(self) -> None:
        ser = self._open()
        link = PPK2Link(ser)
        try:
            link.drain()
            cal = Calibration.parse(link.read_metadata())
        except Exception:
            ser.close()
            raise
        self.timeline.ring.allocate()
        try:
            feed = open_feed(ser, READ_SIZE)
        except Exception:
            ser.close()
            raise
        with self.lock:
            self._ser, self._link, self._feed = ser, link, feed
            self.calibration = cal
            self.power.box_connected(cal)
            self.meter.box_connected(cal)
            self.connected = True
            self.error = None
        log.info("PPK2 connected on %s (mode=%s, vdd=%s mV)", self.shown_port(), cal.mode, cal.vdd_mv)

    def drop(self, samples: int) -> int:
        """Tests: the next `samples` (rounded to whole 64) never reach the decoder, like buffers the PPK2 dropped: its
        sample counter (mod 64) and the 4-byte alignment can't tell. Returns how many."""
        n = max(0, samples) // 64 * 64
        self.drop_bytes += n * BYTES_PER_SAMPLE
        return n

    def _dropped(self, data: bytes) -> bytes:
        k = min(self.drop_bytes, len(data) // (64 * BYTES_PER_SAMPLE) * 64 * BYTES_PER_SAMPLE)
        self.drop_bytes -= k
        return data[k:]

    def shown_port(self) -> str:
        return self.path(self.port) or self.port

    def close(self, reason: str = "ppk2_reconnect") -> None:
        with self.lock:
            if self._feed is not None:
                try:
                    self._feed.close()
                except Exception:
                    pass
            if self._ser is not None:
                try:
                    self._ser.close()
                except Exception:
                    pass
            self._ser = self._link = self._feed = None
            self.connected = False
            self.power.box_closed()
            self.meter.box_closed(reason)

    def flush(self) -> None:
        """With the lock held: what was read until now is old (before the stream starts)."""
        self._feed.flushed = hostclock.now()
        self._link.ser.reset_input_buffer()

    def require_link(self) -> PPK2Link:
        """With the lock held."""
        if self.retired:
            raise DeviceError("this PPK2 was taken off the bench")
        if self._link is None:
            raise DeviceError(f"PPK2 not connected ({self.error or 'connecting'})")
        return self._link

    def _run(self) -> None:
        meter = self.meter
        while not self._stop.is_set():
            if self._ser is None:
                try:
                    self._connect()
                    meter.box_ready()
                except Exception as e:  # device missing, busy, no permission, ...
                    if self.error != str(e):
                        log.warning("PPK2 not available: %s", e)
                    self.error = str(e)
                    self._stop.wait(RETRY_S)
                continue
            try:
                arrival, data = self._feed.read(READ_TIMEOUT_S)
                now = time.monotonic()
                if self.drop_bytes and data:
                    data = self._dropped(data)
                if data and meter.streaming:
                    meter.handle(data, arrival, now)
                    continue
            except (serial.SerialException, OSError) as e:
                log.warning("PPK2 disconnected: %s", e)
                self.error = f"disconnected: {e}"
                self.close()
                continue
            except Exception as e:  # a bug must not end this thread: the stream would freeze with no sign of it
                log.exception("PPK2 reader failed; reopening the link")
                meter.stats.errors += 1
                self.error = f"reader error: {e}"
                self.close("ppk2_error")
                self._stop.wait(RETRY_S)  # a bug that repeats must not spin
                continue
            if (silent := meter.silent_s(now)) > STALL_S:
                log.error("PPK2 sent no data for %.1f s while streaming; reconnecting", silent)
                meter.stats.stalls += 1
                self.error = "stream stalled"
                self.close("ppk2_stall")
        if self._ser is not None:  # stopped while it was connecting
            self.close()

    def instrument(self) -> dict:
        if not self.connected:
            state, detail = FAILING, "offline"
        elif not self.meter.streaming:
            state, detail = IDLE, "not measuring"
        else:
            state, detail = OK, f"{(self.meter.rate.rate() or 0) / 1000:.0f} kS/s"
        return entry(self.id, self.label, self.shown_port(), PROVIDES, state, detail, None if self.connected else self.error)


def no_ppk2() -> dict:
    """Its entry in the list of instruments on a bench without one."""
    return entry(PPK2.id, PPK2.label, "", PROVIDES)


class PPK2Meter(Meter):
    """The PPK2's samples: the bench's current meter. They are the timeline's steps while it streams."""

    id = PPK2.id
    label = "PPK2"

    def __init__(self, box: PPK2, auto_stream: bool):
        self.box = box
        self.decoder = Decoder()
        self.stats = StreamStats()
        self.rate = RateMeter()
        self.streaming = False
        self.flowing = False
        self.auto_stream = auto_stream
        self._want_stream = auto_stream  # measure whenever connected; resumed automatically after a replug
        self._last_data = 0.0
        self._was_here = False  # connected before

    @property
    def connected(self) -> bool:
        return self.box.connected

    @property
    def error(self) -> str | None:
        return self.box.error

    @property
    def spike_filter(self) -> bool:
        return self.decoder.spike_filter

    def set_spike_filter(self, on: bool) -> None:
        self.decoder.spike_filter = on

    def set_vdd(self, mv: int) -> None:
        """The board's voltage: the calculation of the current uses it."""
        self.decoder.vdd_mv = mv

    # the box ---------------------------------------------------------------------------------------------
    def box_connected(self, cal: Calibration) -> None:
        self.decoder = Decoder(cal, vdd_mv=cal.vdd_mv or 3000, spike_filter=self.decoder.spike_filter)
        self.streaming = False

    def box_ready(self) -> None:
        """Connected, in the reader thread: measure if wanted."""
        first, self._was_here = not self._was_here, True
        if self._want_stream:
            gap = self._resume_stream()
        else:  # measuring is off: a recording gives the board its power back all the same
            gap = self.box.timeline.ring.end, 0, NO_METER if first else "ppk2_reconnect"
        if self.on_resume:
            self.on_resume(*gap)

    def box_closed(self, reason: str) -> None:
        self.streaming = False
        self.box.timeline.meter_stopped(reason)

    def silent_s(self, now: float) -> float:
        return now - self._last_data if self.streaming else 0.0

    def handle(self, data: bytes, arrival: float, now: float) -> None:
        self._last_data = now
        t0 = time.perf_counter()
        s, timeline = self.stats, self.box.timeline
        slept = timeline.meter_woke(arrival, len(data) // BYTES_PER_SAMPLE)
        if slept:
            self.decoder.resync()
            s.lost += slept
            s.gaps += 1
        blk = self.decoder.feed(data)
        missed = timeline.meter_samples(blk.current, blk.logic, arrival)
        if missed is None:
            return  # measuring was just switched off
        self.flowing = True
        if missed:
            s.missed += missed
            s.missed_gaps += 1
            log.warning("PPK2: %.3f s of samples never came (the PC didn't read them in time): a gap", missed / SAMPLE_RATE_HZ)
        s.decode_s += time.perf_counter() - t0
        s.bytes_read += len(data)
        s.samples += len(blk.current)
        s.lost += blk.lost
        s.gaps += blk.gaps
        s.corrupt += blk.corrupt
        s.dropped_bytes += blk.dropped_bytes
        self.rate.add(time.monotonic(), s.samples)
        if blk.gaps:
            log.warning("PPK2: %d samples lost in %d gap(s)", blk.lost, blk.gaps)

    # commands --------------------------------------------------------------------------------------------
    def start_stream(self) -> None:
        """Measuring on. The timeline doesn't restart: while measuring was off, the PC's clock carried it on."""
        with self.box.lock:
            link = self.box.require_link()
            if self.streaming:
                return
            self.stats = StreamStats()
            try:
                self.box.flush()  # what came after the last stop
            except (serial.SerialException, OSError) as e:
                raise DeviceError(f"PPK2 not connected ({e})") from e
            self._begin(link)

    def _begin(self, link: PPK2Link) -> tuple[int, int, str]:
        """With the lock held: start the stream. What the timeline missed of it meanwhile is a gap (NaN), so an index
        stays a moment. Returns that gap: (first index, samples, why)."""
        self.decoder.reset()
        self.rate.reset()
        gap = self.box.timeline.meter_started()
        if self.stats.started_mono is None:
            self.stats.started_mono = time.monotonic()
        self.streaming = True
        self._want_stream = True
        self.flowing = False
        self._last_data = time.monotonic()
        link.start()
        return gap

    def _resume_stream(self) -> tuple[int, int, str]:
        """The PPK2 was (re)connected and should measure."""
        with self.box.lock:
            link = self.box.require_link()
            first = self.stats.started_mono is None
            gap = self._begin(link)
            if not first:
                s = self.stats
                s.lost += gap[1]
                s.gaps += 1
                s.reconnects += 1
        if not first:
            log.warning("PPK2 stream resumed after reconnect; %.2f s gap", gap[1] / SAMPLE_RATE_HZ)
        return gap

    def want_stream(self) -> None:
        self._want_stream = True

    def stop_stream(self) -> None:
        with self.box.lock:
            self._want_stream = False
            link = self.box.require_link()
            link.stop()
            self.streaming = False
            self.box.timeline.meter_stopped(MEASURING_OFF)

    def reset_losses(self) -> None:
        with self.box.lock:  # not while a start replaces the counters, or a reconnect adds its gap
            self.stats.reset_losses()

    def metadata(self) -> dict:
        cal = self.box.calibration
        if cal is None:
            raise DeviceError("PPK2 not connected yet")
        return {"raw": cal.raw, "parsed": cal.to_dict()}

    def status(self) -> dict:
        s = self.stats
        elapsed = time.monotonic() - s.started_mono if s.started_mono else None
        return {
            "id": self.box.id,
            "label": self.label,
            "port": self.box.shown_port(),
            "connected": self.connected,
            "streaming": self.streaming,
            "error": self.error,
            "spike_filter": self.spike_filter,
            "stream": {
                **s.to_dict(),
                "elapsed_s": elapsed,
                "rate_sps": self.rate.rate(),
                "nominal_rate_sps": SAMPLE_RATE_HZ,
                # share of one CPU core spent decoding (the hot path)
                "decode_load": (s.decode_s / elapsed) if elapsed else None,
                "clock_drift_ppm": self.box.timeline.clock.drift_ppm,
            },
        }


class PPK2Power(Power):
    """The PPK2 powers the board (source mode): its output switch and its voltage."""

    by = "ppk2"
    can_switch = True
    can_set = True

    def __init__(self, box: PPK2, hard_max_mv: int):
        super().__init__(hard_max_mv)
        self.box = box
        # What the output does as far as we know it; mode and voltage start from what the PPK2 reports in its metadata.
        self.mode: PowerMode | None = None

    @property
    def connected(self) -> bool:
        return self.box.connected

    @property
    def source_on(self) -> bool:
        return self.mode == PowerMode.SOURCE

    # the box ---------------------------------------------------------------------------------------------
    def box_connected(self, cal: Calibration) -> None:
        self.mode = cal.mode
        self.voltage_mv = cal.vdd_mv
        self.voltage_from = "reported" if cal.vdd_mv is not None else None

    def box_closed(self) -> None:
        self.on = None  # the PPK2 resets when replugged

    # commands --------------------------------------------------------------------------------------------
    def set_voltage(self, mv: int) -> None:
        self.check_mv(mv)
        with self.box.lock:
            link = self.box.require_link()
            # Program the voltage before switching to source mode, so the output never uses an old value.
            link.set_voltage(mv)
            link.set_power_mode(PowerMode.SOURCE)
            self.mode = PowerMode.SOURCE
            self.voltage_mv, self.voltage_from = mv, "set"
            self.box.meter.set_vdd(mv)
            self.keep(mv=mv)

    def adjust_voltage(self, mv: int) -> None:
        """Only the regulator command is sent, so the output moves to the new voltage without switching off."""
        self.check_mv(mv)
        with self.box.lock:
            link = self.box.require_link()
            if not self.source_on or self.voltage_from != "set":
                raise DeviceError("the source is not set up by this service")
            link.set_voltage(mv)
            self.voltage_mv = mv
            self.box.meter.set_vdd(mv)
            self.keep(mv=mv)

    def _untouched(self, on: bool) -> bool:
        """With the lock held: nobody set the power since the dropout, and it had this before."""
        return self.on is None and self.kept is not None and self.kept["on"] is on

    def adopt(self, mv: int) -> bool:
        with self.box.lock:
            self.box.require_link()
            if not self._untouched(True) or self.voltage_mv != mv:
                return False
            self.mode = PowerMode.SOURCE
            self.voltage_from = "set"
            self.box.meter.set_vdd(mv)
            self.on = True
            self.keep(mv=mv, on=True)
            return True

    def forget(self) -> None:
        with self.box.lock:
            super().forget()

    def restore(self, on: bool, mv: int | None = None) -> bool:
        with self.box.lock:
            link = self.box.require_link()
            if not self._untouched(on):
                return False
            if mv is None and self.kept["board"] == (self.board or {}).get("id"):
                mv = self.kept["mv"]
            if on:
                if mv is None:
                    raise DeviceError("it isn't known at which voltage the board was on")
                self.check_mv(mv)
            else:
                link.set_dut_power(False)  # first: it may still be on (only the link was lost, and it was switched off since)
            if mv is not None and VDD_MIN_MV <= mv <= self.max_mv:
                link.set_voltage(mv)
                link.set_power_mode(PowerMode.SOURCE)
                self.mode = PowerMode.SOURCE
                self.voltage_mv, self.voltage_from = mv, "set"
                self.box.meter.set_vdd(mv)
            if on:
                link.set_dut_power(True)
                self.changed = {"on": True, "by": "session", "at": time.time()}
            self.on = on
            self.keep(on=on)
            return True

    def switch(self, on: bool, by: str = "user") -> None:
        with self.box.lock:
            if not on:
                self.keep(on=False)  # before the command: it must stick, also when the PPK2 is away or it fails
            link = self.box.require_link()
            if on and self.voltage_from != "set":
                raise DeviceError("set the source voltage first, so the board never powers up at an unexpected voltage")
            link.set_dut_power(on)
            self.on = on
            if on:
                self.keep(mv=self.voltage_mv, on=True)
            self.changed = {"on": on, "by": by, "at": time.time()}

    def status(self) -> dict:
        return {**super().status(), "mode": self.mode.name.lower() if self.mode else None}
