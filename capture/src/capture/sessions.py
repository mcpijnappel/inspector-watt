"""Session lifecycle: start/stop, writing recorder output to the database, recovery.

Recovery rules:
- The timeline (timeline.py) always runs, so a session goes on without the PPK2: its lines keep their place, the part
  without current is a gap (event), and each handover of the count between the PPK2 and the PC is a "clock" event.
- PPK2 replugged during a session: with auto_restore the board gets back the voltage and on/off state it had before,
  as the app last set them (Power.kept; dut_restore event), also when the session itself sets no voltage. A board that
  was off, or was switched off meanwhile, stays off. When that can't be known or done: a dut_not_restored event, and
  Power.not_restored for the web UI. Not after measuring was only switched off and on: the board's power isn't touched
  by that. Without a session nothing is restored.
- Capture service restarted during a session: the session continues where the PC's clock says it is (gap event for
  the downtime), with or without a PPK2; same auto_restore behaviour, when the PPK2 is there.

What a session records is fixed at its start (signals.py). Without current, the PPK2 isn't touched by it: not its
power, not its measuring, and one that's plugged in later isn't recorded.
"""

from __future__ import annotations

import logging
import pickle
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from . import battery
from .ppk2 import SAMPLE_PERIOD_S, SAMPLE_RATE_HZ
from .recorder import BIN, SessionConfig, SessionRecorder, merge_batches, new_batch
from .instruments import DeviceError
from .modules import is_bus_message
from .service import CaptureService
from .signals import current_signal, has_current, log_signals
from .sources import STORED_USES, SourceError
from .store import Store, StoreUnavailable
from .timeline import MEASURING_OFF, METER, NO_METER

log = logging.getLogger(__name__)

TICK_S = 0.5
# After a restart/stall: the board counts as still powered when it draws more than this on average.
# The PPK2 reads ~0.1-0.2 uA with the output off.
DUT_ALIVE_A = 1e-6
ALIVE_CHECK_SAMPLES = 50_000  # 0.5 s
MAX_PENDING_ROLLUPS = 360_000  # 1 h of 10 ms rows kept in memory while the database is unreachable
MAX_PENDING_BUS = 200_000  # bus messages kept then (about 300 MB): five minutes of the busiest bus seen
RETENTION_EVERY_S = 60
BATTERY_SET_EVERY_S = 1.0  # battery emulation: at most one voltage change per second
BATTERY_LOG_MV = 10  # ... and a 'battery' event every 10 mV
# After a restart the PPK2 still outputs the last battery voltage; this close to the target counts as "still set".
BATTERY_KEEP_MV = 50
SPOOL_EVERY_S = 10
WAKE_FEED_KEEP = 1000  # recent wakes kept for modules (the logic analyzer decodes the bus around each)
# A module's events for a recording that just stopped are still stored for a while: the analyzer decodes the last
# wake only after it ends (and after the hold time), which can be after the stop.
AFTER_STOP_S = 60.0
CLOCK_POINT_EVERY_S = 60.0  # the recording notes the clock time of an index this often
CLOCK_SET_S = 10e-3  # the PC's clock moved this much at once: it was set
PPK2_WAIT_S = 10.0  # a recording to resume after a restart waits this long for a PPK2 that's still connecting
NOTHING_TO_RECORD = ("there is nothing to record: no current meter on this bench, and no log or bus is set up to be stored "
                     "(Hardware › Logs & buses)")
SCAN = 1_000_000  # samples looked at at a time


class SessionError(RuntimeError):
    pass


class NotWritten(StoreUnavailable):
    """The database is there, but a batch couldn't be written."""


@dataclass
class Active:
    id: int
    name: str
    kind: str | None
    started_at: datetime
    cfg: SessionConfig
    rec: SessionRecorder
    signals: list[dict] = field(default_factory=list)  # what it records (signals.py)
    bat_set_at: float = 0.0  # monotonic time of the last battery voltage change
    bat_logged_mv: int | None = None
    restore_due: bool = False  # resumed after a restart without a PPK2: set the power when it's there
    clock_at: float = float("-inf")  # monotonic time of the last clock point
    wall_off: float | None = None  # Timeline.wall_offset then, to notice that the PC's clock was set


@dataclass
class Ended:
    """The recording that stopped last: modules' events for it are still stored until `until` (monotonic)."""
    id: int
    rec: SessionRecorder
    stop_idx: int  # stream index where it stopped
    until: float


class SessionManager:
    def __init__(self, svc: CaptureService, store: Store, data_dir: Path, min_free_bytes: int,
                 mantissa_bits: int = 12):
        self.svc = svc
        self.store = store
        self.data_dir = data_dir
        self.min_free_bytes = min_free_bytes
        self.mantissa_bits = mantissa_bits
        self.active: Active | None = None
        self.db_ok = False
        self.last_error: str | None = None
        self._pending = new_batch()
        self._lock = threading.RLock()
        self._stop_evt = threading.Event()
        self._thread = threading.Thread(target=self._run, name="sessions", daemon=True)
        self._last_retention = 0.0
        self._board_loaded = False
        self._recovered = False  # a session that was running when capture stopped goes on, or there was none
        self._last_spool_check = 0.0
        self.spool_dir = data_dir / "spool"
        svc.on_jobs_changed = self._attach
        self._attach()
        svc.timeline.on_handover = self._on_handover
        svc.timeline.on_gap = self._on_gap
        self._created = time.monotonic()
        self._feed: deque[dict] = deque(maxlen=WAKE_FEED_KEEP)  # wakes of the running recording, for modules
        self._feed_seq = 0
        self._ended: Ended | None = None
        self._bus_dropped: dict[str, dict] = {}  # module -> the mark (in _pending) for its messages that were dropped

    def _attach(self) -> None:
        """To the bench's current meter and power (at the start, and when they're another's: Settings › Instruments)."""
        self.svc.meter.on_resume = self._on_meter_resume
        self.svc.power.outlook = self._outlook

    def while_idle(self, fn):
        """Do something that a recording can't run through, with none running and none starting meanwhile."""
        with self._lock:
            if self.active:
                raise SessionError("a session is recording: stop it first")
            if not self._recovered:
                raise SessionError("capture has just started: a moment")
            return fn()

    def settings(self) -> dict:
        return {"min_free_gb": round(self.min_free_bytes / 2**30, 2), "raw_mantissa_bits": self.mantissa_bits}

    def apply_settings(self, s: dict) -> None:
        """Free disk to keep (also for the running recording) and raw precision (from the next recording)."""
        if s.get("min_free_gb") is not None:
            self.min_free_bytes = int(float(s["min_free_gb"]) * 2**30)
            if self.active:
                self.active.rec.min_free_bytes = self.min_free_bytes
        if s.get("raw_mantissa_bits") is not None:
            self.mantissa_bits = int(s["raw_mantissa_bits"])

    # lifecycle -------------------------------------------------------------------------------------------
    def start(self) -> None:
        self._thread.start()

    def shutdown(self) -> None:
        """Container stop: keep the session 'running' in the database so it resumes on the next start."""
        self._stop_evt.set()
        self._thread.join(timeout=5)
        with self._lock:
            self._flush_late(final=True)
            if self.active:
                self._note_clock(self.active)
                self._pending = merge_batches(self._pending, self.active.rec.checkpoint())
                if not self._flush():
                    self._spool(self.active.id, self._pending)

    # clock helpers ---------------------------------------------------------------------------------------
    def _wait_for_stream(self, timeout_s: float = 5.0) -> None:
        meter = self.svc.meter
        if not meter.streaming:
            meter.start_stream()
        end = time.monotonic() + timeout_s
        while not (meter.streaming and meter.flowing):
            if time.monotonic() > end:
                raise SessionError(f"{meter.label} stream did not start")
            time.sleep(0.05)

    def _wall_of(self, stream_idx: int) -> datetime:
        return datetime.fromtimestamp(self._wall_t(stream_idx), timezone.utc)

    def _wall_t(self, stream_idx: int) -> float:
        """Unix time of a stream index on this machine's clock (what modules use)."""
        return self.svc.timeline.wall_at(stream_idx)

    def _note_clock(self, a: Active) -> None:
        """The clock time of the newest index, into the recording (see clockpoints.py)."""
        idx = self.svc.timeline.ring.end
        a.rec.note_clock(idx, self._wall_t(idx))
        a.clock_at, a.wall_off = time.monotonic(), self.svc.timeline.wall_offset()

    def _clock_tick(self, a: Active) -> None:
        """Once a minute, and when the PC's clock was set."""
        timeline = self.svc.timeline
        off = timeline.wall_offset()
        if a.wall_off is not None and abs(off - a.wall_off) > CLOCK_SET_S:
            idx = timeline.ring.end
            wall = self._wall_t(idx)
            a.rec.note_clock_set(idx, wall - off + a.wall_off, wall)
            log.info("session %d: the PC's clock was set (%+.3f s)", a.id, off - a.wall_off)
            a.clock_at, a.wall_off = time.monotonic(), off
        elif time.monotonic() - a.clock_at >= CLOCK_POINT_EVERY_S:
            self._note_clock(a)

    # the timeline: handovers and gaps ---------------------------------------------------------------------
    def _on_handover(self, to: str, idx: int, since: int, reason: str) -> None:
        """The count went from the PPK2 to the PC or back (Timeline.on_handover; called from the PPK2 reader thread
        too, so only notes)."""
        a = self.active
        if not a:
            return
        a.rec.note("clock", max(idx, a.rec.first), clock=to, reason=reason)
        start = max(since, a.rec.first)
        if to == METER and idx > start and a.rec.current:
            a.rec.note("gap", start, idx, reason=reason)

    def _on_gap(self, start: int, end: int, reason: str) -> None:
        a = self.active
        if a and end > a.rec.first:
            a.rec.note("gap", max(start, a.rec.first), end, reason=reason)

    # commands --------------------------------------------------------------------------------------------
    def start_session(self, name: str, cfg: SessionConfig, notes: str = "", buses: list[dict] | None = None,
                      without_current: bool = False) -> dict:
        """buses: the bus signals a module stores with it (the api says which). without_current: don't record current
        although the bench has a meter (it isn't connected); a bench without a meter never does."""
        with self._lock:
            if self.active:
                raise SessionError(f"session {self.active.id} is already running")
            current = self.svc.meter.present and not without_current
            if current and cfg.kind not in ("detail", "soak"):
                raise SessionError("kind must be 'detail' or 'soak'")
            if not self.store.ping():
                raise SessionError("database not reachable")
            if not current:
                return self._start_without_current(name, cfg, notes, buses or [])
            bat = battery.BatteryConfig.from_dict(cfg.battery)
            if bat:
                try:
                    bat.check(self.svc.power.max_mv)
                except ValueError as e:
                    raise SessionError(str(e)) from e
                cfg.battery = bat.to_dict()
                cfg.voltage_mv = battery.state(bat, 0.0, 0.0).voltage_mv  # start voltage; follows the battery after
                cfg.dut_power = True
            if cfg.voltage_mv and cfg.voltage_mv > self.svc.power.max_mv:
                raise SessionError(f"{cfg.voltage_mv} mV is above the limit ({self.svc.power.max_mv} mV)")
            self._set_log_speed(cfg)
            cfg.main_log = self.svc.main_log
            try:
                self._wait_for_stream()
            except DeviceError as e:
                raise SessionError(str(e)) from e
            rec = self._begin(name, cfg, notes, [current_signal(self.svc.meter), *log_signals(self.svc.sources), *(buses or [])])
            if cfg.voltage_mv:  # after creating the session, so the boot is recorded
                self._power_up(rec, "power_on")
            return self.status()

    def _start_without_current(self, name: str, cfg: SessionConfig, notes: str, buses: list[dict]) -> dict:
        signals = [*log_signals(self.svc.sources), *buses]
        if not signals:
            raise SessionError(NOTHING_TO_RECORD)
        self._set_log_speed(cfg)
        cfg = cfg.without_current()
        cfg.main_log = self.svc.main_log
        rec = self._begin(name, cfg, notes, signals)
        if not self.svc.timeline.metered:  # the session says which clock it has
            rec.note("clock", rec.s0, clock="pc", reason=NO_METER)
        return self.status()

    def _set_log_speed(self, cfg: SessionConfig) -> None:
        if cfg.uart_baud and "uart" in self.svc.sources:
            try:
                self.svc.sources["uart"].set_baud(cfg.uart_baud)
            except SourceError as e:
                raise SessionError(str(e)) from e

    def _begin(self, name: str, cfg: SessionConfig, notes: str, signals: list[dict]) -> SessionRecorder:
        """The recording starts here, with these signals."""
        self.svc.power.forget()  # from before a dropout without a recording
        self.svc.power.not_restored = None
        s0 = self.svc.ring.end
        started_at = self._wall_of(s0)
        sid = self.store.create_session(name, cfg.kind, started_at, cfg.to_dict(), notes, signals)
        rec = self._recorder(sid, started_at, s0, s0, cfg, current=has_current(signals))
        rec.note_clock(s0, started_at.timestamp())
        self.active = Active(sid, name, cfg.kind, started_at, cfg, rec, signals, clock_at=time.monotonic(),
                             wall_off=self.svc.timeline.wall_offset())
        log.info("session %d '%s' (%s) started", sid, name, cfg.kind or "without current")
        return rec

    def save_range(self, name: str, start_idx: int, end_idx: int, notes: str = "", without_current: bool = False) -> dict:
        """Store a piece of the live buffer (stream indices [start, end)) as a finished session: a detail recording, or,
        when nothing was measured in it, one without current (the lines that are in it). On a bench with a meter that has
        to be asked for (without_current)."""
        with self._lock:
            if self.active:
                raise SessionError("a session is recording; its data is stored already")
            if not self.store.ping():
                raise SessionError("database not reachable")
            ring = self.svc.ring
            start = max(start_idx, ring.start)
            end = min(end_idx, ring.end)
            end = start + (end - start) // BIN * BIN
            if end - start < BIN:
                raise SessionError("range is too short or no longer in the live buffer")
            sources = self.svc.sources
            signals = log_signals(sources)
            current = self._has_data(start, end)
            if current:
                signals.insert(0, current_signal(self.svc.meter))
            elif self.svc.meter.present and not without_current:
                raise SessionError("no live data: nothing was measured in that range")
            elif not any(src.log.any_in(start, end) for src in list(sources.values()) if src.use in STORED_USES):
                raise SessionError("nothing to save: no log line came in during that range")
            cfg = SessionConfig(kind="detail", main_log=self.svc.main_log)
            if not current:
                cfg = cfg.without_current()
            started_at = self._wall_of(start)
            sid = self.store.create_session(name, cfg.kind, started_at, {**cfg.to_dict(), "saved_from_buffer": True},
                                            notes, signals)
            rec = SessionRecorder(sid, started_at, start, start, cfg, ring, sources,
                                  {k: src.log.seq_before(start) for k, src in list(sources.items())}, self.data_dir,
                                  self.min_free_bytes, 0.0, self.mantissa_bits, current=current)
            rec.stop_at = end
            rec.note_clock(start, started_at.timestamp())
            rec.note_clock(end, self._wall_t(end))
            batch = new_batch()
            while rec.cursor < end:
                before = rec.cursor
                batch = merge_batches(batch, rec.tick())
                if rec.cursor == before:
                    break
            batch = merge_batches(batch, rec.tick(final=True))
            try:
                self._store_batch(sid, batch)
            except StoreUnavailable:
                self._spool(sid, batch)
            self.store.finish_session(sid, "stopped", self._wall_of(rec.cursor))
            log.info("saved %.1f s of the live buffer as session %d", (rec.cursor - start) * SAMPLE_PERIOD_S, sid)
            return {"saved": sid, "duration_s": (rec.cursor - start) * SAMPLE_PERIOD_S}

    def stop_session(self, dut_off: bool = False) -> dict:
        with self._lock:
            a = self.active
            if not a:
                raise SessionError("no session running")
            self._note_clock(a)
            final = a.rec.tick(final=True)
            self._note_wakes(a, final)
            self._pending = merge_batches(self._pending, final)
            for _ in range(10):
                if self._flush():
                    break
                time.sleep(0.5)
            if not self._flush():
                self._spool(a.id, self._pending)
                self._pending = new_batch()
                self._bus_dropped.clear()
            try:
                self.store.finish_session(a.id, "stopped", self._wall_of(a.rec.cursor))
            except StoreUnavailable as e:
                self.last_error = str(e)
            self._flush_late(final=True)  # of the one before, if there is any left
            self._ended = Ended(a.id, a.rec, a.rec.cursor, time.monotonic() + AFTER_STOP_S)
            self.active = None
            self.svc.power.not_restored = None
            if dut_off:
                try:
                    self.svc.power.switch(False, by="session")
                except DeviceError:
                    pass
            log.info("session %d stopped", a.id)
            return {"stopped": a.id}

    def note_event(self, kind: str, start_idx: int, end_idx: int | None = None, *, module: str | None = None,
                   **data) -> bool:
        """An event from outside the recorder (a firmware flash, a module's decoded bus transaction) on the running
        session; False if none runs."""
        with self._lock:
            if self.active:
                self.active.rec.note(kind, start_idx, end_idx, module=module, **data)
                return True
            e = self._ended
            if module and e and time.monotonic() < e.until and e.rec.s0 <= start_idx < e.stop_idx:
                end = None if end_idx is None else min(end_idx, e.stop_idx)
                e.rec.note(kind, start_idx, end, module=module, **data)
                return True
            return False

    # wakes for modules -------------------------------------------------------------------------------------
    def _note_wakes(self, a: Active, batch: dict) -> None:
        """Wakes the recorder just closed -> the feed modules read (GET /modules/recording)."""
        for ev in batch["events"]:
            if ev["kind"] != "wake" or ev["end_idx"] is None:
                continue
            t0, t1 = self._wall_t(a.rec.s0 + ev["start_idx"]), self._wall_t(a.rec.s0 + ev["end_idx"])
            self._feed_seq += 1
            self._feed.append({"seq": self._feed_seq, "session_id": a.id, "start_t": t0, "end_t": t1})

    def wake_feed(self, after_seq: int = 0) -> dict:
        """For modules: the running recording (or the one that just stopped, while its events are still taken), the
        wakes it found since `after_seq` with their unix times, the one going on now, and how far the recorder got
        (wakes are known up to there). A module that decodes around wakes polls this."""
        with self._lock:
            a, e = self.active, self._ended
            if a:
                sid, rec, stop = a.id, a.rec, None
            elif e and time.monotonic() < e.until:
                sid, rec, stop = e.id, e.rec, e.stop_idx
            else:
                return {"recording": None, "wakes": [], "last_seq": self._feed_seq}
            w = rec._wake
            return {
                "recording": {"id": sid, "started_t": self._wall_t(rec.s0),
                              "current": rec.current,  # False: there's no current to find wakes in
                              "stopped_t": None if stop is None else self._wall_t(stop),
                              "processed_t": self._wall_t(rec.cursor if stop is None else stop)},
                "open_start_t": self._wall_t(w.start) if (w is not None and stop is None) else None,
                "wakes": [x for x in self._feed if x["seq"] > after_seq and x["session_id"] == sid],
                "last_seq": self._feed_seq,
            }

    def _recorder(self, sid: int, started_at: datetime, s0: int, first_idx: int, cfg: SessionConfig,
                  charge_c: float = 0.0, **more) -> SessionRecorder:
        rec = SessionRecorder(sid, started_at, s0, first_idx, cfg, self.svc.ring, self.svc.sources,
                              more.pop("cursors", None), self.data_dir, self.min_free_bytes, charge_c,
                              self.mantissa_bits, **more)
        rec.missing = self.svc.timeline.missing
        return rec

    def _has_data(self, start: int, end: int) -> bool:
        """Anything measured in stream indices [start, end)?"""
        return any(not np.isnan(self.svc.ring.read(i, min(i + SCAN, end))[1]).all() for i in range(start, end, SCAN))

    def _wanted_mv(self, rec: SessionRecorder) -> int | None:
        """The voltage the session wants now: fixed, or where the emulated battery is."""
        bat = battery.BatteryConfig.from_dict(rec.cfg.battery)
        if bat:
            return battery.state(bat, rec.charge_c, rec.processed_samples * SAMPLE_PERIOD_S).voltage_mv
        return rec.cfg.voltage_mv

    def _power_up(self, rec: SessionRecorder, kind: str) -> None:
        cfg = rec.cfg
        power = self.svc.power
        mv = self._wanted_mv(rec)
        if (power.source_on and power.voltage_mv == mv and power.voltage_from == "set"
                and (power.on or not cfg.dut_power)):
            # Already in the wanted state: re-sending the commands would only blip the output.
            rec.note("dut_kept", self.svc.ring.end, voltage_mv=mv, reason="already set")
            return
        try:
            power.set_voltage(mv)
            if cfg.dut_power:
                power.switch(True, by="session")
            rec.note(kind, self.svc.ring.end, voltage_mv=mv, dut_power=cfg.dut_power)
        except DeviceError as e:
            rec.note(kind + "_failed", self.svc.ring.end, error=str(e))
            log.error("session %d: %s failed: %s", rec.session_id, kind, e)

    def _on_meter_resume(self, gap_start: int, gap_samples: int, reason: str = "ppk2_reconnect") -> None:
        """Called by the PPK2 reader thread when it (re)connected and measures. That thread must never wait (the PPK2
        would lose samples), so the work runs in its own short-lived thread."""
        threading.Thread(target=self._handle_meter_resume, args=(gap_start, gap_samples, reason), daemon=True).start()

    def _dut_still_powered(self, rec: SessionRecorder, mv: int) -> float | None:
        """Mean current (A) if the PPK2 still supplies the board's voltage and the board draws current, else None.
        Then nothing needs to be restored, and re-sending the commands would only reboot the board."""
        power = self.svc.power
        tolerance = BATTERY_KEEP_MV if rec.cfg.battery else 0
        if not power.source_on or power.voltage_mv is None or abs(power.voltage_mv - mv) > tolerance:
            return None
        if not self.svc.meter.streaming:  # measuring is off: can't tell
            return None
        ring = self.svc.ring
        start = ring.end
        deadline = time.monotonic() + 2.0
        while ring.end - start < ALIVE_CHECK_SAMPLES and time.monotonic() < deadline:
            time.sleep(0.05)
        _, cur, _ = ring.read(start, start + ALIVE_CHECK_SAMPLES)
        if np.count_nonzero(~np.isnan(cur)) < ALIVE_CHECK_SAMPLES // 2:
            return None
        with np.errstate(all="ignore"):
            mean = float(np.nanmean(cur))
        return mean if mean > DUT_ALIVE_A else None

    def _to_restore(self, rec: SessionRecorder) -> tuple[bool | None, int | None, str | None]:
        """What the board gets back: (on, voltage, None), or (None, None, why it gets nothing)."""
        power = self.svc.power
        k = power.kept
        if not rec.cfg.auto_restore:
            return None, None, "restoring is off for this recording"
        if k is None or k["on"] is None or (k["on"] and k["mv"] is None):
            return None, None, "it isn't known whether the board was on"
        if not k["on"]:
            return False, k["mv"], None
        if k["board"] != (power.board or {}).get("id"):
            return None, None, "another board was put on the bench"
        mv = self._wanted_mv(rec) if rec.cfg.battery else k["mv"]
        try:
            power.check_mv(mv)
        except DeviceError as e:
            return None, None, f"it was on at {mv / 1000:.2f} V: {e}"
        return True, mv, None

    def _outlook(self) -> dict | None:
        """While the PPK2 is away: what the running recording gives the board when it's back (Power.status)."""
        a = self.active
        if not a or not a.rec.current:
            return None
        on, mv, why = self._to_restore(a.rec)
        return {"on": on, "voltage_mv": mv, "reason": why}

    def keeps_off(self) -> bool:
        """Switching off while the PPK2 is away has a meaning: the recording leaves the board off when it's back."""
        return not self.svc.power.connected and (self._outlook() or {}).get("on") is False

    def _restore(self, a: Active, after: str) -> None:
        """The PPK2 is back (after: "dropout"), or capture is ("restart"): the board gets back what it had."""
        rec, power = a.rec, self.svc.power
        if not power.can_set or power.on is not None:  # someone set it since
            return
        on, mv, why = self._to_restore(rec)
        if on is None:
            power.forget()
            self._not_restored(rec, after, why)
            return
        try:
            mean = self._dut_still_powered(rec, mv) if on else None
            if mean is not None:
                was = power.voltage_mv  # what the PPK2 really outputs (a battery session adjusts it next tick)
                if power.adopt(was):
                    rec.note("dut_kept", self.svc.ring.end, voltage_mv=was, mean_a=mean)
                    log.info("session %d: Board still powered (%.1f uA), not restoring", rec.session_id, mean * 1e6)
            elif power.restore(on, mv if rec.cfg.battery else None):
                rec.note("dut_restore", self.svc.ring.end, voltage_mv=power.voltage_mv, dut_power=on)
        except DeviceError as e:  # away again: what it had is kept for when it's back
            self._not_restored(rec, after, str(e))

    def _not_restored(self, rec: SessionRecorder, after: str, why: str) -> None:
        rec.note("dut_not_restored", self.svc.ring.end, reason=why)
        self.svc.power.not_restored = {"after": after, "reason": why}
        log.warning("session %d: the board's power is not restored: %s", rec.session_id, why)

    def _handle_meter_resume(self, gap_start: int, gap_samples: int, reason: str) -> None:
        with self._lock:
            if reason == MEASURING_OFF:  # the PPK2 stayed: the board's power wasn't touched
                return
            a, power = self.active, self.svc.power
            if not a and not self._recovered:
                return  # a recording may still go on, and needs what the board had
            if a and reason == NO_METER and not a.restore_due and a.rec.current:  # its first connect: the session resumed with it
                return
            # Plugged in later: the recording goes on without it. Started after the dropout: nothing recorded it.
            if not a or not a.rec.current or (not a.restore_due and a.rec.s0 > gap_start):
                power.forget()
                return
            after = "restart" if a.restore_due else "dropout"
            a.restore_due = False
            self._restore(a, after)

    def _resume_after_restart(self, row: dict) -> None:
        cfg = SessionConfig.from_dict(row["config"])
        svc, timeline = self.svc, self.svc.timeline
        current = has_current(row.get("signals"))
        signals = row.get("signals") or [current_signal(svc.meter)]
        if not current:
            cfg = cfg.without_current()
        with_ppk2 = current and svc.meter.connected
        if with_ppk2:
            try:
                self._wait_for_stream()
            except (SessionError, DeviceError) as e:
                with_ppk2 = False
                log.warning("session %d resumes without the PPK2: %s", row["id"], e)
        if current:
            svc.meter.want_stream()
        started_at = row["started_at"]
        points = row.get("clock_points") or []
        # Where the session is now: on from its newest clock point (else from its start), by the PC's clock. Never
        # back, also when that clock was set back meanwhile.
        idx0, t0 = points[-1] if points else (0, started_at.timestamp())
        end = svc.ring.end
        now_idx = max(idx0 + round((self._wall_t(end) - t0) / SAMPLE_PERIOD_S), row["n_samples"])
        s0 = end - now_idx
        first = s0 + -(-now_idx // BIN) * BIN  # first bin boundary at or after the newest sample
        # Lines that came in since capture started belong to it too.
        rec = self._recorder(row["id"], started_at, s0, first, cfg, row["charge_c"] or 0.0,
                             cursors={sid: -1 for sid in list(svc.sources)}, measured_s=row.get("measured_s") or 0.0,
                             clock_points=points, current=current)
        prev_end = s0 + row["n_samples"]
        if first > prev_end:
            rec.note("gap", prev_end, first, reason="capture_restart")
        if not with_ppk2 and (current or not timeline.metered):
            rec.note("clock", first, clock="pc", reason=NO_METER)
        a = Active(row["id"], row["name"], row["kind"], started_at, cfg, rec, signals,
                   restore_due=current and not with_ppk2)
        rec.note_clock(first, self._wall_t(first))
        a.clock_at, a.wall_off = time.monotonic(), timeline.wall_offset()
        self.active = a
        log.warning("session %d resumed after restart (%.1f s gap)%s", row["id"],
                    (first - prev_end) / SAMPLE_RATE_HZ,
                    "" if with_ppk2 else ", without the PPK2 so far" if current else ", without current")
        if with_ppk2:
            self._restore(a, "restart")

    # background loop ------------------------------------------------------------------------------------
    def _run(self) -> None:
        while not self._stop_evt.is_set():
            try:
                self._step()
            except Exception:  # without this thread nothing is recorded any more
                log.exception("session manager: a step failed")
            self._stop_evt.wait(TICK_S)

    def _step(self) -> None:
        if not self._board_loaded:
            self._load_board()
        if not self._recovered:
            self._recovered = self._try_recover()
        if time.monotonic() - self._last_spool_check > SPOOL_EVERY_S:
            self._last_spool_check = time.monotonic()
            self._replay_spool()
        with self._lock:
            self._flush_late()
            if self.active:
                try:
                    self._clock_tick(self.active)
                    b = self.active.rec.tick()
                    self._note_wakes(self.active, b)
                    self._pending = merge_batches(self._pending, b)
                except Exception:
                    log.exception("session %d: recorder tick failed", self.active.id)
                self._flush()
                self._retention()
                self._battery_tick()
                a = self.active
                limit = a.cfg.max_duration_s if a else None
                if limit and a.rec.processed_samples * SAMPLE_PERIOD_S >= limit:
                    log.info("session %d reached its max duration (%.0f s)", a.id, limit)
                    try:
                        self.stop_session()
                    except SessionError:
                        pass

    def _load_board(self) -> None:
        """At startup: the board on the bench (voltage limit), and saved settings (idle power-off, spike
        filter); the api sets them and keeps them in the database."""
        try:
            saved = self.store.saved_settings()
        except Exception:  # database not there yet, or the api hasn't created the tables yet: next tick
            return
        if saved:
            self.svc.apply_settings(saved, startup=True)
            self.apply_settings(saved)
            log.info("saved settings: %s", saved)
        self._board_loaded = True
        if self.svc.board_pushed:  # the api said it already
            return
        try:
            d = self.store.active_board()
        except Exception as e:  # must not hold back the saved settings above; the one kept from before stays
            log.warning("bench board not read from the database (keeping %s): %s", self.svc.power.board, e)
            return
        # The database wins over the kept one: an edit saved while capture was down never reached it.
        self.svc.set_board(dict(d) if d else None, pushed=False)
        if d:
            log.info("board '%s' (limit %d mV)", d["name"], d["max_mv"])

    def _try_recover(self) -> bool:
        """At startup: continue a session that was running when the service stopped, with the PPK2 or without it."""
        try:
            row = self.store.running_session()
        except StoreUnavailable as e:
            self.db_ok, self.last_error = False, str(e)
            return False
        if row is None:
            self.svc.power.forget()
            return True
        meter = self.svc.meter
        if (has_current(row.get("signals")) and meter.present and not meter.connected and meter.error is None
                and time.monotonic() - self._created < PPK2_WAIT_S):
            return False  # still connecting
        try:
            with self._lock:
                self._resume_after_restart(row)
        except Exception as e:
            log.exception("could not resume session %d", row["id"])
            self.svc.power.forget()
            self.last_error = f"resume failed: {e}"
            try:
                self.store.finish_session(row["id"], "interrupted", datetime.now(timezone.utc))
            except StoreUnavailable:
                return False
        return True

    def _flush_late(self, final: bool = False) -> None:
        """Module events for the recording that stopped last (they keep it short of a running recording's batch)."""
        e = self._ended
        batch = e.rec.late(final or time.monotonic() >= e.until) if e else None
        if not batch or not batch["events"]:
            return
        try:
            self._store_batch(e.id, batch)
        except StoreUnavailable:
            self._spool(e.id, batch)

    def _store_batch(self, sid: int, batch: dict) -> None:
        """StoreUnavailable: it isn't written (whatever the reason), so it's to be kept."""
        try:
            kept = self.store.write_batch(sid, batch)
        except StoreUnavailable:
            raise
        except Exception as e:
            log.exception("session %d: a batch couldn't be written", sid)
            raise NotWritten(f"couldn't be written: {e}") from e
        if kept is False:
            log.warning("session %d was deleted: what was still to be stored with it is dropped", sid)

    def _flush(self) -> bool:
        a = self.active
        if a is None:
            return True
        p = self._pending
        if not (p["rollups"] or p["lines"] or p["events"] or p["segments"] or p["progress"]):
            return True
        try:
            self._store_batch(a.id, p)
            self._pending = new_batch()
            self._bus_dropped.clear()
            self.db_ok, self.last_error = True, None
            return True
        except StoreUnavailable as e:
            self.db_ok, self.last_error = False, str(e)
            over = len(p["rollups"]) - MAX_PENDING_ROLLUPS
            if over > 0:
                del p["rollups"][:over]
                log.error("session %d: database unreachable too long, dropped %d summaries", a.id, over)
            self._limit_pending_bus(a, p)
            return False

    def _limit_pending_bus(self, a: Active, p: dict) -> None:
        """Don't fill the memory with bus messages while the database is unreachable: the oldest are dropped, and their
        stretch is marked as missed."""
        msgs = [ev for ev in p["events"] if is_bus_message(ev)]
        over = msgs[:max(0, len(msgs) - MAX_PENDING_BUS)]
        if not over:
            return
        gone = set(map(id, over))
        p["events"] = [ev for ev in p["events"] if id(ev) not in gone]
        for ev in over:
            mark = self._bus_dropped.get(ev["module"])
            if mark is None:
                why = "the database wasn't reachable for too long"
                mark = self._bus_dropped[ev["module"]] = {
                    **ev, "kind": "bus_window", "data": {"label": f"bus not stored: {why}", "messages": 0, "missed": why, "not_stored": True}}
                p["events"].append(mark)
                log.error("session %d: %s, dropping bus messages", a.id, why)
            mark["end_idx"], mark["end_ts"] = ev["end_idx"] or ev["start_idx"], ev["end_ts"] or ev["ts"]

    # spool: recorder output that couldn't reach the database before shutdown/stop --------------------------
    def _spool(self, session_id: int, batch: dict) -> None:
        self.spool_dir.mkdir(parents=True, exist_ok=True)
        path = self.spool_dir / f"session-{session_id}-{time.time_ns()}.pkl"
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(pickle.dumps((session_id, batch)))
        tmp.rename(path)
        log.warning("session %d: database unreachable, %d summaries saved to %s", session_id,
                    len(batch["rollups"]), path.name)

    def _replay_spool(self) -> None:
        if not self.spool_dir.exists():
            return
        for path in sorted(self.spool_dir.glob("session-*.pkl")):
            session_id, batch = pickle.loads(path.read_bytes())
            try:
                self._store_batch(session_id, batch)
            except NotWritten:  # the database is there: not a reason to keep the other files waiting
                continue
            except StoreUnavailable:
                return
            path.unlink()
            log.info("session %d: replayed %s into the database", session_id, path.name)

    def _battery_tick(self) -> None:
        """Battery emulation: move the output voltage along the discharge curve; stop at the end."""
        a = self.active
        bat = battery.BatteryConfig.from_dict(a.cfg.battery) if a else None
        if not a or not bat:
            return
        st = battery.state(bat, a.rec.charge_c, a.rec.processed_samples * SAMPLE_PERIOD_S)
        idx = self.svc.ring.end
        if st.done:
            reason = "cutoff" if bat.on_cutoff == "protect" else "floor"
            a.rec.note("battery_end", idx, voltage_mv=st.voltage_mv, soc=st.soc, reason=reason)
            log.info("session %d: emulated battery reached the %s (%d mV); board off", a.id, reason, st.voltage_mv)
            try:
                self.stop_session(dut_off=True)
            except SessionError:
                pass
            return
        power = self.svc.power
        if (st.voltage_mv == power.voltage_mv or not power.on
                or time.monotonic() - a.bat_set_at < BATTERY_SET_EVERY_S):
            return
        try:
            power.adjust_voltage(st.voltage_mv)
        except DeviceError as e:
            log.warning("session %d: battery voltage change failed: %s", a.id, e)
            return
        a.bat_set_at = time.monotonic()
        if a.bat_logged_mv is None or abs(a.bat_logged_mv - st.voltage_mv) >= BATTERY_LOG_MV:
            a.bat_logged_mv = st.voltage_mv
            a.rec.note("battery", idx, voltage_mv=st.voltage_mv, soc=st.soc, below_cutoff=st.below_cutoff)

    def battery_status(self) -> dict | None:
        a = self.active
        bat = battery.BatteryConfig.from_dict(a.cfg.battery) if a else None
        if not a or not bat:
            return None
        st = battery.state(bat, a.rec.charge_c, a.rec.processed_samples * SAMPLE_PERIOD_S)
        return {**bat.to_dict(), "voltage_mv": st.voltage_mv, "soc": st.soc, "eta_s": st.eta_s,
                "below_cutoff": st.below_cutoff}

    def _retention(self) -> None:
        a = self.active
        if not a or a.cfg.raw_buffer_hours <= 0 or time.monotonic() - self._last_retention < RETENTION_EVERY_S:
            return
        self._last_retention = time.monotonic()
        cutoff = a.rec.processed_samples - int(a.cfg.raw_buffer_hours * 3600 * SAMPLE_RATE_HZ)
        try:
            old = self.store.buffer_segments_before(a.id, cutoff)
            for seg in old:
                (self.data_dir / seg["path"]).unlink(missing_ok=True)
            if old:
                self.store.delete_segments([s["id"] for s in old])
        except StoreUnavailable:
            pass

    # status ----------------------------------------------------------------------------------------------
    def status(self) -> dict:
        a = self.active
        if not a:
            return {"active": False, "db_ok": self.db_ok, "error": self.last_error}
        r = a.rec
        return {
            "active": True,
            "db_ok": self.db_ok,
            "error": self.last_error,
            "session": {
                "id": a.id, "name": a.name, "kind": a.kind, "started_at": a.started_at.isoformat(),
                "signals": a.signals,
                "config": a.cfg.to_dict(),
                "s0": r.s0,  # stream index of session sample 0 (to read the live buffer)
                "processed_samples": r.processed_samples,
                "duration_s": r.processed_samples * SAMPLE_PERIOD_S,
                "lag_s": (self.svc.ring.end - r.cursor) * SAMPLE_PERIOD_S,
                "charge_c": r.charge_c if r.current else None,
                "measured_s": r.measured_s,
                "awake": r.awake,
                **r.state.__dict__,
                "pending_rows": len(self._pending["rollups"]),
                "battery": self.battery_status(),
            },
        }
