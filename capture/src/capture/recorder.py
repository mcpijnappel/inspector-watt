"""Turns the live sample stream (ring buffer) into stored session data.

Every tick it takes the new samples from the ring buffer and produces:
- 10 ms summaries (min/max/sum/count/logic) for the database,
- the clock points (which clock time belongs to which index, see clockpoints.py),
- wake events (mean current above a threshold, ended after `hold_s` below it),
- raw Parquet segments: always for detail sessions; around each wake (+ optional rolling buffer) for soak,
- the lines of every serial source whose use is main or extra, mapped onto the session timeline and tagged with the
  source.

A recording without current (`current` False) has only the last of these and the clock points: it goes on with the
timeline and looks at no sample, also when a meter is plugged in while it runs (what it records is fixed at its start).

The recorder works in stream indices (ring buffer positions); session index = stream index - s0.
It never talks to the database itself: tick() returns a batch, the session manager writes it. A line or an event from
outside that can't be placed in it (a time out of range) is left out on its own: the rest of the tick is kept.
"""

from __future__ import annotations

import logging
import shutil
import threading
import warnings
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import numpy as np

from . import storable
from .clockpoints import ClockPoints
from .modules import is_bus_message
from .ppk2 import SAMPLE_PERIOD_S, SAMPLE_RATE_HZ
from .rawstore import write_segment
from .ringbuffer import RingBuffer
from .sources import STORED_USES, Source

log = logging.getLogger(__name__)

BIN = 1000  # samples per 10 ms bucket
SEGMENT = 60 * SAMPLE_RATE_HZ  # max raw file length (1 min)
MAX_BINS_PER_TICK = 6000  # 60 s; limits the work per tick when catching up
# Bus messages that weren't stored are marked by the stretch (bus_window) their module sends after them; a module that
# sends none (the UART as a bus) gets one of its own after this long, or when it's this long.
UNSTORED_WAIT_S = 20.0
UNSTORED_MAX_S = 60.0


@dataclass
class SessionConfig:
    kind: str | None = "soak"  # detail | soak: how much of the current is kept (None: a recording without current)
    voltage_mv: int | None = None  # set + board on at start (and again after a dropout) when given
    dut_power: bool = True
    wake_threshold_a: float = 500e-6
    hold_s: float = 0.5  # below threshold this long = wake over
    pre_s: float = 0.1  # raw data kept before a wake (soak)
    post_s: float = 0.5  # raw data kept after a wake (soak)
    raw_buffer_hours: float = 0.0  # soak: also keep continuous raw for the last N hours
    auto_restore: bool = True  # after a PPK2 dropout: restore voltage + board power
    uart_baud: int | None = None  # the UART adapter's speed for this recording (None: the board's)
    main_log: str | None = None  # id of the source that was the main log when it started (set by the session manager)
    max_duration_s: float | None = None  # stop the session by itself after this long
    battery: dict | None = None  # battery emulation (battery.BatteryConfig as a dict); None = fixed voltage

    def to_dict(self) -> dict:
        d = asdict(self)
        return d if self.kind is not None else {k: d[k] for k in ("kind", "uart_baud", "main_log", "max_duration_s")}

    def without_current(self) -> SessionConfig:
        """What's left of it for a recording without current: nothing about current, and nothing it would power."""
        return SessionConfig(kind=None, dut_power=False, auto_restore=False, uart_baud=self.uart_baud,
                             main_log=self.main_log, max_duration_s=self.max_duration_s)

    @classmethod
    def from_dict(cls, d: dict) -> SessionConfig:
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


def new_batch() -> dict:
    """progress: (samples processed, charge (None: without current), seconds with current); clock: the clock points
    when they changed."""
    return {"rollups": [], "lines": [], "events": [], "segments": [], "progress": None, "clock": None}


def merge_batches(a: dict, b: dict) -> dict:
    return {
        "rollups": a["rollups"] + b["rollups"],
        "lines": a["lines"] + b["lines"],
        "events": a["events"] + b["events"],
        "segments": a["segments"] + b["segments"],
        "progress": b["progress"] if b["progress"] is not None else a["progress"],
        "clock": b["clock"] if b["clock"] is not None else a["clock"],
    }


class RawStream:
    """Tracks one raw recording window [open, close) in stream indices; hands out ranges to write,
    cut into segments of at most SEGMENT samples."""

    def __init__(self, kind: str):
        self.kind = kind
        self.cursor: int | None = None
        self.close_at: int | None = None

    @property
    def active(self) -> bool:
        return self.cursor is not None

    def open(self, idx: int) -> None:
        if self.active:
            self.close_at = None  # a new wake before the old window closed: keep going
        else:
            self.cursor, self.close_at = idx, None

    def close(self, idx: int) -> None:
        if self.active:
            self.close_at = max(idx, self.cursor)

    def pump(self, available_end: int, final: bool = False) -> list[tuple[int, int]]:
        if not self.active:
            return []
        limit = available_end if self.close_at is None else min(available_end, self.close_at)
        out = []
        while limit - self.cursor >= SEGMENT:
            out.append((self.cursor, self.cursor + SEGMENT))
            self.cursor += SEGMENT
        closing = self.close_at is not None and limit >= self.close_at
        if closing or final:
            if limit > self.cursor:
                out.append((self.cursor, limit))
            self.cursor = self.close_at = None
        return out


@dataclass
class _Wake:
    start: int  # stream idx
    last: int  # end of the last bin above threshold
    peak: float
    i_sum: float
    n: int
    below: int = 0
    pending_sum: float = 0.0  # trailing below-threshold bins, only counted if the wake continues
    pending_n: int = 0


@dataclass
class RecorderState:
    wakes: int = 0
    segments: int = 0
    raw_bytes: int = 0
    low_disk: bool = False
    gaps: int = 0


class SessionRecorder:
    def __init__(self, session_id: int, started_at: datetime, s0: int, first_idx: int, cfg: SessionConfig,
                 ring: RingBuffer, sources: dict[str, Source], cursors: dict[str, int] | None, data_dir: Path,
                 min_free_bytes: int = 10 * 2**30, charge_c: float = 0.0, mantissa_bits: int = 23,
                 measured_s: float = 0.0, clock_points: list | None = None, current: bool = True):
        """sources: the capture service's serial sources (the live dict: one can appear while recording). cursors:
        per source, the last line already taken (default: none of the lines so far)."""
        assert (first_idx - s0) % BIN == 0, "bins must be aligned to the session start"
        self.session_id = session_id
        self.started_at = started_at
        self.s0 = s0
        self.first = first_idx  # where this recorder began (later than s0 after a restart of capture)
        self.cursor = first_idx
        self.cfg = cfg
        self.current = current  # it records current
        self.ring = ring
        self.sources = sources
        self.cursors = {sid: (cursors or {}).get(sid, src.log.last_seq) for sid, src in list(sources.items())}
        self.data_dir = data_dir
        self.min_free_bytes = min_free_bytes
        self.mantissa_bits = mantissa_bits
        self.charge_c = charge_c
        self._measured_before = measured_s  # seconds with current before this recorder (a restart of capture)
        self._measured_samples = 0
        self.clock = ClockPoints(clock_points)
        self._clock_changed = False
        # () -> (since which stream index, why) while the meter gives no samples, else None (Timeline.missing)
        self.missing: Callable[[], tuple[int, str] | None] = lambda: None
        self.state = RecorderState()
        self.stop_at: int | None = None  # set when saving a fixed range from the buffer
        self._wake: _Wake | None = None
        self._unstored: dict[tuple[str, str], list[int]] = {}  # (module, kind) -> the stream indexes not stored since
        self._bus_low = False  # the disk is (almost) full: bus messages aren't stored
        self._notes: list[dict] = []
        self._notes_lock = threading.Lock()
        self._hold_bins = max(1, round(cfg.hold_s * SAMPLE_RATE_HZ / BIN))
        self._streams: list[RawStream] = []
        self._event_raw: RawStream | None = None
        self._open_streams(first_idx)

    def _open_streams(self, idx: int) -> None:
        self._streams = []
        if not self.current:
            return
        if self.cfg.kind == "detail":
            s = RawStream("detail")
            s.open(idx)
            self._streams.append(s)
        else:
            self._event_raw = RawStream("event")
            self._streams.append(self._event_raw)
            if self.cfg.raw_buffer_hours > 0:
                s = RawStream("buffer")
                s.open(idx)
                self._streams.append(s)

    # time helpers ----------------------------------------------------------------------------------------
    def sidx(self, stream_idx: int) -> int:
        return stream_idx - self.s0

    def ts(self, stream_idx: int) -> datetime:
        return self.started_at + timedelta(microseconds=(stream_idx - self.s0) * 10)

    @property
    def processed_samples(self) -> int:
        return self.cursor - self.s0

    @property
    def measured_s(self) -> float:
        """Seconds with current: averages divide by this, so a gap doesn't make them too low."""
        return self._measured_before + self._measured_samples * SAMPLE_PERIOD_S

    def note_clock(self, stream_idx: int, wall: float) -> None:
        """The unix time of a stream index (once a minute, see clockpoints.py)."""
        self.clock.add(self.sidx(stream_idx), wall)
        self._clock_changed = True

    def note_clock_set(self, stream_idx: int, before: float, after: float) -> None:
        """The PC's clock was set: this index was at `before`, and is at `after` now."""
        self.clock.step(self.sidx(stream_idx), before, after)
        self._clock_changed = True

    @property
    def awake(self) -> bool:
        return self._wake is not None

    # events from outside (reconnects, restores, ...) -------------------------------------------------------
    def note(self, kind: str, stream_idx: int, end_stream_idx: int | None = None, *, module: str | None = None,
             **data) -> None:
        """An event from outside the recorder; module = the module instance that made it ("analyzer:1")."""
        with self._notes_lock:
            self._notes.append({"kind": kind, "start": stream_idx, "end": end_stream_idx, "data": data, "module": module})

    def _outside(self, batch: dict, kind: str, start: int, end: int | None, data=None, module: str | None = None) -> bool:
        """An event from outside (or one about them) into the batch. False: its time is out of range, it's left out."""
        try:
            batch["events"].append(self._event(kind, start, end, data=data, module=module))
            return True
        except (OverflowError, ValueError):
            return False

    def _event(self, kind: str, start: int, end: int | None, peak=None, mean=None, charge=None, data=None,
               module: str | None = None) -> dict:
        return {"kind": kind, "start_idx": self.sidx(start), "end_idx": None if end is None else self.sidx(end),
                "ts": self.ts(start), "end_ts": None if end is None else self.ts(end),
                "peak_a": peak, "mean_a": mean, "charge_c": charge, "data": storable.data(data or {}), "module": module}

    # main step -------------------------------------------------------------------------------------------
    def tick(self, final: bool = False) -> dict:
        batch = new_batch()
        ring = self.ring

        if not self.current:
            limit = ring.end if self.stop_at is None else min(ring.end, self.stop_at)
            self.cursor += max(0, limit - self.cursor) // BIN * BIN
            return self._finish_tick(batch, final)

        if self.cursor < ring.start:  # fell behind the ring buffer (or a very long dropout)
            new = ring.start + (-(ring.start - self.s0)) % BIN
            lost_to = min(new, ring.data_end)  # what follows has no data anyway (its own gap event says why)
            if lost_to > self.cursor:
                batch["events"].append(self._event("gap", self.cursor, lost_to, data={"reason": "buffer_overrun"}))
                self.state.gaps += 1
                log.warning("session %d: recorder fell behind, %.1f s lost", self.session_id,
                            (lost_to - self.cursor) / SAMPLE_RATE_HZ)
            self._end_wake(batch, self.cursor)
            for s in self._streams:
                if s.active and s.cursor < new:
                    s.cursor = new
            self.cursor = new

        limit = ring.end if self.stop_at is None else min(ring.end, self.stop_at)
        nb = min((limit - self.cursor) // BIN, MAX_BINS_PER_TICK)
        if nb > 0:
            start, cur, logic = ring.read(self.cursor, self.cursor + nb * BIN)
            if start != self.cursor or len(cur) != nb * BIN:  # raced with the ring wrapping; next tick handles it
                nb = 0
            else:
                self._process_bins(batch, cur.reshape(nb, BIN), logic.reshape(nb, BIN))
                self.cursor += nb * BIN

        if final:
            self._end_wake(batch, self.cursor, truncated=True)
            if self._event_raw is not None:
                self._event_raw.close(self.cursor)
            self._open_gap(batch)

        self._write_raw(batch, final)
        return self._finish_tick(batch, final)

    def _finish_tick(self, batch: dict, final: bool = False) -> dict:
        """What every recording has, with or without current: lines, events from outside, progress, the clock."""
        self._collect_lines(batch)
        if final:
            self._last_log_gaps(batch)
        self._take_notes(batch, final)
        batch["progress"] = (self.processed_samples, self.charge_c if self.current else None, self.measured_s)
        if self._clock_changed:
            self._clock_changed = False
            batch["clock"] = [list(p) for p in self.clock.points]
        return batch

    def late(self, final: bool = False) -> dict:
        """Events that came in after the recording stopped (a module decodes its last part a moment later)."""
        batch = new_batch()
        self._take_notes(batch, final)
        return batch

    def _take_notes(self, batch: dict, final: bool) -> None:
        """The events from outside. Bus messages aren't stored while the disk is (almost) full, like raw data: the
        stretch they're in is marked as missed instead, with the reason."""
        with self._notes_lock:
            notes, self._notes = self._notes, []
        lost = 0
        if any(is_bus_message(n) for n in notes):
            free = shutil.disk_usage(self.data_dir).free
            if free < self.min_free_bytes and not self._bus_low:
                first = next(n for n in notes if is_bus_message(n))
                if not self._outside(batch, "low_disk", first["start"], None, data={"skipped": "bus messages"}):
                    self._outside(batch, "low_disk", self.cursor, None, data={"skipped": "bus messages"})
                log.error("session %d: disk almost full, bus messages are no longer stored", self.session_id)
            self._bus_low = free < self.min_free_bytes
        for n in notes:
            data = n["data"]
            if self._bus_low and is_bus_message(n):
                span = self._unstored.setdefault((n["module"], n["kind"]), [n["start"], n["start"]])
                span[1] = max(span[1], n["end"] or n["start"])
                continue
            if n["kind"] == "bus_window" and n["module"] and n["end"] is not None:
                unstored = [k for k, (a, _) in self._unstored.items() if k[0] == n["module"] and n["start"] <= a < n["end"]]
                if unstored:
                    data = self._not_stored(data)
                    for k in unstored:
                        del self._unstored[k]
            lost += not self._outside(batch, n["kind"], n["start"], n["end"], data=data, module=n.get("module"))
        for (module, kind), (a, b) in list(self._unstored.items()):
            if final or (self.cursor - b) * SAMPLE_PERIOD_S > UNSTORED_WAIT_S or (b - a) * SAMPLE_PERIOD_S > UNSTORED_MAX_S:
                lost += not self._outside(batch, "bus_window", a, b, data=self._not_stored(), module=module)
                del self._unstored[module, kind]
        if lost:
            log.warning("session %d: %d events left out, at a time that can't be stored", self.session_id, lost)

    def _not_stored(self, data: dict | None = None) -> dict:
        why = f"less than {self.min_free_bytes / 2**30:g} GB was free on the disk"
        return {**(data or {}), "label": f"bus not stored: {why}", "messages": 0, "missed": why, "not_stored": True}

    def _log_gap(self, batch: dict, src: Source, start: int, end: int, reason: str) -> None:
        """A stretch of a source's log that's lost, as far as it's in this recording."""
        start = max(start, self.first)
        if self.stop_at is not None:
            end = min(end, self.stop_at)
        if end > start and not self._outside(batch, "log_gap", start, end,
                                              data={"source": src.id, "label": src.label, "reason": reason}):
            log.warning("session %d: a gap in %s's log left out, at a time that can't be stored", self.session_id, src.id)

    def _last_log_gaps(self, batch: dict) -> None:
        """The recording ends (here): a source that's away is until here. And a piece of the live buffer has the gaps
        that reach into it."""
        for src in list(self.sources.values()):
            if src.use not in STORED_USES:
                continue
            if self.stop_at is not None:
                for ln in src.log.gaps_in(self.first, self.stop_at):
                    self._log_gap(batch, src, ln.sample_idx, ln.gap["end_idx"], ln.gap["reason"])
            away = src.away
            if away:
                self._log_gap(batch, src, away[0], self.cursor, away[3])

    def _open_gap(self, batch: dict) -> None:
        """The recording ends (here) while the meter gives no samples: its gap ends here too."""
        gap = self.missing() if self.current else None
        if gap is None:
            return
        start = max(gap[0], self.first)
        if self.cursor > start:
            batch["events"].append(self._event("gap", start, self.cursor, data={"reason": gap[1]}))

    def checkpoint(self) -> dict:
        """Before the capture service shuts down mid-session: write what we have; resume continues later."""
        batch = self.tick()
        self._end_wake(batch, self.cursor, truncated=True)
        self._open_gap(batch)
        self._last_log_gaps(batch)
        self._take_notes(batch, final=True)
        self._write_raw(batch, final=True)
        return batch

    def _process_bins(self, batch: dict, c: np.ndarray, lg: np.ndarray) -> None:
        nb = len(c)
        valid = ~np.isnan(c)
        n = valid.sum(axis=1)
        with warnings.catch_warnings(), np.errstate(all="ignore"):
            warnings.simplefilter("ignore", RuntimeWarning)
            mn = np.nanmin(c, axis=1)
            mx = np.nanmax(c, axis=1)
        s = np.where(valid, c, 0).sum(axis=1, dtype=np.float64)
        lor = np.bitwise_or.reduce(lg, axis=1)
        self.charge_c += float(s.sum()) * SAMPLE_PERIOD_S
        self._measured_samples += int(n.sum())

        bin_starts = self.cursor + np.arange(nb) * BIN
        for k in np.flatnonzero(n):
            b = int(bin_starts[k])
            batch["rollups"].append((self.session_id, self.ts(b), float(mn[k]), float(mx[k]), float(s[k]),
                                     int(n[k]), int(lor[k])))

        thr = self.cfg.wake_threshold_a
        for k in range(nb):
            if n[k] == 0:
                continue  # no data: doesn't start or end a wake
            b = int(bin_starts[k])
            above = s[k] / n[k] > thr
            w = self._wake
            if w is None:
                if above:
                    self._wake = _Wake(start=b, last=b + BIN, peak=float(mx[k]), i_sum=float(s[k]), n=int(n[k]))
                    if self._event_raw is not None:
                        pre = int(self.cfg.pre_s * SAMPLE_RATE_HZ)
                        self._event_raw.open(max(b - pre, self.ring.start, self.s0))
                continue
            if above:
                w.i_sum += w.pending_sum + float(s[k])
                w.n += w.pending_n + int(n[k])
                w.pending_sum, w.pending_n, w.below = 0.0, 0, 0
                w.last = b + BIN
                w.peak = max(w.peak, float(mx[k]))
            else:
                w.below += 1
                w.pending_sum += float(s[k])
                w.pending_n += int(n[k])
                if w.below >= self._hold_bins:
                    self._end_wake(batch, w.last)

    def _end_wake(self, batch: dict, end: int, truncated: bool = False) -> None:
        w = self._wake
        if w is None:
            return
        self._wake = None
        if not truncated:
            end = w.last  # the wake ended at its last bin above threshold, not after the hold time
        data = {"duration_s": (end - w.start) / SAMPLE_RATE_HZ}
        if truncated:
            data["truncated"] = True
        batch["events"].append(self._event("wake", w.start, end, peak=w.peak, mean=w.i_sum / max(w.n, 1),
                                           charge=w.i_sum * SAMPLE_PERIOD_S, data=data))
        self.state.wakes += 1
        if self._event_raw is not None:
            self._event_raw.close(end + int(self.cfg.post_s * SAMPLE_RATE_HZ))

    def _write_raw(self, batch: dict, final: bool) -> None:
        for stream in self._streams:
            for a, b in stream.pump(self.cursor, final):
                start, cur, logic = self.ring.read(a, b)
                if np.isnan(cur).all():  # nothing measured (or nothing left of it): no file full of nothing
                    continue
                if shutil.disk_usage(self.data_dir).free < self.min_free_bytes:
                    if not self.state.low_disk:
                        self.state.low_disk = True
                        batch["events"].append(self._event("low_disk", a, None, data={"skipped": "raw data"}))
                        log.error("session %d: disk almost full, raw data is no longer written", self.session_id)
                    continue
                self.state.low_disk = False
                path, size = write_segment(self.data_dir, self.session_id, stream.kind, self.sidx(start), cur, logic,
                                           self.mantissa_bits)
                batch["segments"].append({"kind": stream.kind, "start_idx": self.sidx(start),
                                          "n_samples": len(cur), "path": path, "bytes": size})
                self.state.segments += 1
                self.state.raw_bytes += size

    def _collect_lines(self, batch: dict) -> None:
        lost = 0
        for sid, src in list(self.sources.items()):
            if sid not in self.cursors:
                self.cursors[sid] = -1  # appeared while recording: all its lines are new
            if src.use not in STORED_USES:
                self.cursors[sid] = src.log.last_seq  # live only: skip what came meanwhile
                continue
            lines = src.log.after(self.cursors[sid], 5000)
            if not lines:
                continue
            self.cursors[sid] = lines[-1].seq
            if self.stop_at is not None:  # fixed range: only the lines that belong to it
                lines = [ln for ln in lines if ln.sample_idx is not None and self.s0 <= ln.sample_idx < self.stop_at]
            for ln in lines:
                if ln.gap:
                    if self.stop_at is None:  # (a fixed range: _last_log_gaps)
                        self._log_gap(batch, src, ln.sample_idx, ln.gap["end_idx"], ln.gap["reason"])
                    continue
                try:
                    wall = datetime.fromtimestamp(ln.wall, timezone.utc)
                    if ln.sample_idx is not None:
                        si = ln.sample_idx - self.s0
                        ts = self.ts(ln.sample_idx)
                    else:
                        si, ts = None, wall
                except (OverflowError, ValueError, OSError):  # (OSError: the platform's own date conversion)
                    lost += 1
                    continue
                batch["lines"].append((self.session_id, sid, ts, si, wall, ln.text))
        if lost:
            log.warning("session %d: %d lines left out, at a time that can't be stored", self.session_id, lost)
