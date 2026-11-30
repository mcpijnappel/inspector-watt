"""A normal PPK2 recording keeps the numbers it always had: the same bytes, through today's code and through the code
of 3a0d779 (before the timeline that always runs), give the same summaries, charge, wakes, raw files and line places.

numbers_3a0d779.json was made by running this file with that version's `src` first on the path:
    PYTHONPATH=<old>/capture/src python tests/test_same_numbers.py > tests/numbers_3a0d779.json
"""

import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

from capture.config import Config
from capture.ppk2 import Calibration, Decoder, encode_samples
from capture.recorder import SessionConfig, SessionRecorder, merge_batches, new_batch
from capture.service import CaptureService
from capture.sim import SIM_METADATA

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
BLOCK = 5000  # samples per read, about what a 50 ms read gives
START_AT = 40  # the recording starts after this many blocks (2 s of measuring)
BLOCKS = 340  # 17 s
PPM = -5.4  # the PPK2's clock against the PC's (the real bench)


def current() -> np.ndarray:
    rng = np.random.default_rng(7)
    n = BLOCKS * BLOCK
    i = 3e-6 + rng.normal(0, 0.2e-6, n)
    for a, b, amps in ((4.0, 4.6, 4e-3), (4.2, 4.25, 90e-3), (9.003, 9.9, 6e-3), (9.95, 10.1, 5e-3), (16.2, 17.0, 4e-3)):
        k = slice(int(a * 1e5), int(b * 1e5))
        i[k] = amps * (1 + rng.normal(0, 0.02, k.stop - k.start))
    return np.abs(i)


def collect(kind: str, lossy: bool, tmp: Path) -> dict:
    svc = CaptureService(Config(ppk2_port="sim://", uart_port="sim://", ring_seconds=30, data_dir=str(tmp)))
    svc.meter.decoder = Decoder(Calibration.parse(SIM_METADATA), vdd_mv=3000)
    rng = np.random.default_rng(11)
    t0 = 5000.0
    if hasattr(svc.timeline, "meter_started"):
        from capture import hostclock
        real, hostclock.now = hostclock.now, lambda: t0
        try:
            svc.timeline._pc_offset = t0 - 1234.5  # the PC's clock ran the count for a while
            svc.timeline.meter_started()
        finally:
            hostclock.now = real
    svc.meter.streaming = True
    words = np.frombuffer(encode_samples(current(), 0, cal=svc.meter.decoder.cal), "<u4").copy()
    if lossy:
        words[777_777] ^= 0x3F << 18  # one garbled sample counter
        words = np.delete(words, slice(1_100_003, 1_100_020))  # 17 samples lost on the way
    rec, out, uart = None, new_batch(), svc.sources["uart"]
    for k in range(0, len(words), BLOCK):
        b = words[k : k + BLOCK]
        arrival = t0 + 0.004 + (k + len(b)) * 1e-5 * (1 + PPM * 1e-6) + abs(rng.normal(0, 4e-3))
        svc.meter.handle(b.tobytes(), arrival, 0.0)
        n = k // BLOCK + 1
        if n == START_AT:
            s0 = svc.ring.end
            cfg = SessionConfig(kind=kind, wake_threshold_a=500e-6, hold_s=0.3, pre_s=0.1, post_s=0.2)
            rec = SessionRecorder(1, T0, s0, s0, cfg, svc.ring, svc.sources, None, tmp, 0)
        elif n > START_AT:
            if n % 7 == 0:
                at = arrival - 0.0123
                uart.log.add(at, at, svc.timeline.stamp(at), f"line {n}")
            if n % 10 == 0:
                out = merge_batches(out, rec.tick())
    out = merge_batches(out, rec.tick(final=True))
    segs = []
    for s in out["segments"]:
        v = pq.read_table(tmp / s["path"]).column("current_a").to_numpy().astype(np.float64)
        segs.append([s["kind"], s["start_idx"], s["n_samples"], float(np.nansum(v)), int(np.isnan(v).sum()), float(np.nanmax(v))])
    return {
        "progress": list(out["progress"][:2]),
        "rollups": len(out["rollups"]), "samples": sum(r[5] for r in out["rollups"]),
        "every_25th": [[(r[1] - T0).total_seconds(), *r[2:]] for r in out["rollups"][::25]],
        "events": [[e["kind"], e["start_idx"], e["end_idx"], e["peak_a"], e["mean_a"], e["charge_c"], e["data"]]
                   for e in out["events"] if e["kind"] != "clock"],
        "segments": segs,
        "lines": [[ln[3], ln[5]] for ln in out["lines"]],
        "measured_s": getattr(rec, "measured_s", None),
    }


CASES = {"detail": ("detail", False), "soak": ("soak", False), "soak, with lost samples": ("soak", True)}


def same(a, b, where=""):
    """Equal; floats within rounding (another CPU sums in another order)."""
    if isinstance(b, float) and isinstance(a, (int, float)):
        assert abs(a - b) <= 1e-9 * abs(b), (where, a, b)
    elif isinstance(b, (list, tuple)):
        assert len(a) == len(b), (where, len(a), len(b))
        for k, (x, y) in enumerate(zip(a, b)):
            same(x, y, f"{where}[{k}]")
    elif isinstance(b, dict):
        assert set(a) == set(b), where
        for k in b:
            same(a[k], b[k], f"{where}.{k}")
    else:
        assert a == b, (where, a, b)


def test_a_normal_recording_has_the_numbers_of_before(tmp_path):
    old = json.loads((Path(__file__).parent / "numbers_3a0d779.json").read_text())
    for name, (kind, lossy) in CASES.items():
        (tmp_path / name).mkdir()
        got = collect(kind, lossy, tmp_path / name)
        measured = got.pop("measured_s")
        old[name].pop("measured_s")
        same(got, old[name], name)
        # the average: charge / time with current. With nothing lost that's the duration, to the last bit.
        duration = got["progress"][0] * 1e-5
        assert measured == got["samples"] * 1e-5
        assert (measured < duration) if lossy else (measured == duration)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        out = {}
        for name, (kind, lossy) in CASES.items():
            (Path(d) / name).mkdir()
            out[name] = collect(kind, lossy, Path(d) / name)
        json.dump(out, sys.stdout)
