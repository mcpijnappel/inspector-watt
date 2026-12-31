"""The lost count can be reset while measuring simply runs on (POST /meter/reset-lost): only the counts of what went
missing start again. A recording keeps its own gaps."""

import threading
import time

import pytest
from fastapi.testclient import TestClient

from capture.api import create_app
from capture.config import Config
from capture.meter import LOSSES, StreamStats
from capture.recorder import SessionConfig

from test_timeline import P, Bench, until


def replug(b):
    """Unplugged for a moment: the samples in between are lost, and counted."""
    n = b.svc.meter.stats.reconnects
    b.ppk2.close()
    until(lambda: b.svc.meter.stats.reconnects == n + 1 and b.svc.meter.flowing)


def stream(b):
    return b.svc.meter.status()["stream"]


def test_only_the_losses_start_again():
    s = StreamStats(samples=500, bytes_read=2000, decode_s=1.5, started_mono=10.0, **{k: i + 1 for i, k in enumerate(LOSSES)})
    assert s.to_dict()["lost"] == 1 and s.to_dict()["lost_since"] is None
    s.reset_losses()
    d = s.to_dict()
    assert all(d[k] == 0 for k in LOSSES) and abs(d["lost_since"] - time.time()) < 1
    assert (d["samples"], d["bytes_read"], d["decode_s"], s.started_mono) == (500, 2000, 1.5, 10.0)
    assert set(d) == set(LOSSES) | {"samples", "bytes_read", "decode_s", "lost_since"}
    s.lost += 7
    assert s.to_dict()["lost"] == 7
    s.reset_losses()
    assert s.to_dict()["lost"] == 0


def test_a_block_that_comes_in_during_a_reset_is_not_lost_or_counted_twice():
    s, stop, resets = StreamStats(), threading.Event(), 0

    def reader():
        while not stop.is_set():
            s.lost += 1

    t = threading.Thread(target=reader)
    t.start()
    seen = 0
    for _ in range(2000):
        before = s.lost
        s.reset_losses()
        assert 0 <= before - seen and s.zero["lost"] >= before  # it only goes up
        seen, resets = before, resets + 1
        assert s.to_dict()["lost"] >= 0
    stop.set()
    t.join()
    assert s.to_dict()["lost"] == s.lost - s.zero["lost"]


def test_measuring_runs_on(tmp_path):
    with Bench(tmp_path) as b:
        until(lambda: b.svc.meter.flowing)
        replug(b)
        before, power, timeline = stream(b), b.svc.power.status(), b.svc.timeline.status()
        assert before["lost"] > 0 and before["gaps"] == before["reconnects"] == 1 and before["lost_since"] is None
        stats, sent = b.svc.meter.stats, []
        send = b.ppk2._link.send
        b.ppk2._link.send = lambda payload: (sent.append(payload), send(payload))
        end = b.svc.ring.end
        b.svc.meter.reset_losses()
        now = stream(b)
        assert all(now[k] == 0 for k in LOSSES) and abs(now["lost_since"] - time.time()) < 1
        time.sleep(0.5)
        after = stream(b)
        assert sent == [] and b.svc.meter.stats is stats and b.svc.meter.streaming  # nothing was sent to the PPK2
        assert after["samples"] > before["samples"] and after["elapsed_s"] > before["elapsed_s"] and after["rate_sps"] > 0
        assert b.svc.power.status() == power
        assert b.svc.timeline.status()["since_idx"] == timeline["since_idx"] and b.svc.ring.end > end
        assert after["lost"] == 0 and after["lost_since"] == now["lost_since"]
        replug(b)  # what goes missing after it counts again
        assert stream(b)["lost"] > 0 and stream(b)["reconnects"] == 1 and stream(b)["lost_since"] == now["lost_since"]


def test_a_start_counts_from_the_start_again(tmp_path):
    with Bench(tmp_path) as b:
        until(lambda: b.svc.meter.flowing)
        replug(b)
        b.svc.meter.reset_losses()
        b.svc.meter.stop_stream()
        assert stream(b)["lost_since"] is not None  # it didn't start yet
        b.svc.meter.start_stream()
        assert stream(b)["lost_since"] is None and stream(b)["lost"] == 0


def test_a_recording_keeps_its_own_gaps(tmp_path):
    with Bench(tmp_path) as b:
        until(lambda: b.svc.meter.flowing)
        b.mgr.start_session("t", SessionConfig(kind="detail"))
        time.sleep(0.8)
        replug(b)
        first = b.svc.meter.stats.lost
        time.sleep(0.8)
        b.svc.meter.reset_losses()
        assert stream(b)["lost"] == 0
        time.sleep(0.5)
        replug(b)
        time.sleep(0.8)
        shown = stream(b)
        b.mgr.stop_session()
        gaps = [e for e in b.store.events("gap") if e["data"]["reason"] == "ppk2_reconnect"]
        assert len(gaps) == 2  # both, while the count shows the last one only
        assert shown["gaps"] == shown["reconnects"] == 1
        both = first + shown["lost"]
        assert sum(g["end_idx"] - g["start_idx"] for g in gaps) == pytest.approx(both, abs=2000)
        n, _, measured = b.store.progress
        assert measured == pytest.approx(n * P - both * P, abs=0.05)  # averages leave out both gaps


def test_the_call(tmp_path):
    with TestClient(create_app(Config(ppk2_port="sim://", uart_port="sim://", ring_seconds=10, auto_stream=True))) as c:
        until(lambda: c.get("/status").json()["meter"]["streaming"])
        r = c.post("/meter/reset-lost")
        assert r.status_code == 200 and r.json()["streaming"] and r.json()["stream"]["lost_since"] > 0
        assert c.get("/status").json()["meter"]["stream"]["lost_since"] == r.json()["stream"]["lost_since"]


def test_a_bench_without_a_meter_says_so():
    with TestClient(create_app(Config(ppk2_port="", uart_port="sim://", ring_seconds=10))) as c:
        r = c.post("/meter/reset-lost")
        assert r.status_code == 409 and "no current meter" in r.json()["detail"]
