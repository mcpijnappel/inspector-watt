"""A time from a module that can't be a moment of this machine (NaN, infinite, milliseconds as seconds, 0) is left out
where it comes in, with the rest of the request kept; and a line or event the recorder can't place costs only itself,
not the rest of its tick."""

import logging
import math
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from capture import timeline as timeline_mod
from capture.api import create_app
from capture.config import Config
from capture.recorder import BIN, SessionConfig, SessionRecorder, merge_batches, new_batch
from capture.sources import ExternalSource, Source
from capture.timeline import Timeline, Unplaced, placeable
from capture.ringbuffer import RingBuffer
from test_recorder import RATE, T0, profile

WRONG = ["NaN", "Infinity", "-Infinity", "1e15", "1.7e12", "0"]  # as JSON: what Python's JSON reader takes


def test_placeable():
    now = time.time()
    assert placeable(now) and placeable(now - 86400 * 365) and placeable(int(now))
    for t in (math.nan, math.inf, -math.inf, 1e15, now * 1000, 0, -now, None, "1", True):
        assert not placeable(t), t


def test_unplaced_says_it_once_a_minute(caplog, monkeypatch):
    u = Unplaced()
    with caplog.at_level(logging.WARNING, "capture.timeline"):
        u.note("analyzer:1", "events left out", 2, 1e15)
        u.note("analyzer:1", "events left out", 3, 1e15)  # within the minute: counted, not said
        u.note("analyzer:1", "events left out", 0, None)  # nothing left out: nothing to say
        u.note("analyzer:uart0", "lines left out", 1, math.nan)  # another module (or kind): said on its own
        monkeypatch.setattr(timeline_mod, "UNPLACED_LOG_S", 0)
        u.note("analyzer:1", "events left out", 1, 0)
    msgs = [r.getMessage() for r in caplog.records]
    assert len(msgs) == 3
    assert msgs[0].startswith("analyzer:1: events left out: 2, at a time that can't be placed") and "1000000000000000.0" in msgs[0]
    assert msgs[1].startswith("analyzer:uart0: lines left out: 1,") and "nan" in msgs[1]
    assert msgs[2].startswith("analyzer:1: events left out: 4 in the last ")  # the 3 counted meanwhile, and this one


@pytest.fixture
def client():
    cfg = Config(ppk2_port="sim://", uart_port="sim://", ring_seconds=10, max_voltage_mv=4200, auto_stream=False)
    with TestClient(create_app(cfg)) as c:
        yield c


def post(client, path: str, body: str):
    """Raw JSON: NaN and Infinity aren't JSON, but Python's reader (and so the api) takes them."""
    return client.post(path, content=body, headers={"content-type": "application/json"})


def test_module_events_at_wrong_times_are_left_out(client, caplog, monkeypatch):
    monkeypatch.setattr(timeline_mod, "UNPLACED_LOG_S", 0)
    now = time.time()
    for t in WRONG:
        items = (f'{{"kind": "i2c", "t": {now!r}, "data": {{"n": 1}}}}, {{"kind": "i2c", "t": {t}}}, '
                 f'{{"kind": "i2c", "t": {now!r}, "end_t": {t}}}, {{"kind": "i2c", "t": {now + 0.001!r}, "data": {{"n": 2}}}}')
        with caplog.at_level(logging.WARNING, "capture.timeline"):
            r = post(client, "/modules/events", f'{{"module": "analyzer:1", "items": [{items}]}}')
        assert r.status_code == 200, (t, r.text)
        assert r.json() == {"live": 2, "recorded": 0, "skipped": 2}, t
        assert "analyzer:1: events left out: 2" in caplog.text
        caplog.clear()
    live = client.get("/modules/events/live").json()
    assert [e["data"]["n"] for e in live] == [1, 2] * len(WRONG)


def test_module_lines_at_wrong_times_are_left_out(client, caplog, monkeypatch):
    monkeypatch.setattr(timeline_mod, "UNPLACED_LOG_S", 0)
    src = lambda: client.app.state.svc.external("analyzer:uart0")  # noqa: E731
    for k, t in enumerate(WRONG):
        now = time.time()
        lines = (f'{{"t": {now!r}, "text": "a{k}"}}, {{"t": {t}, "text": "wrong"}}, '
                 f'{{"t": {now - 0.5!r}, "end_t": {t}, "gap": "lost"}}, {{"t": {now + 0.001!r}, "text": "b{k}"}}')
        with caplog.at_level(logging.WARNING, "capture.timeline"):
            r = post(client, "/modules/lines", f'{{"source": "analyzer:uart0", "lines": [{lines}]}}')
        assert r.status_code == 200, (t, r.text)
        n = 1 if t == "0" else 2  # (a gap's end_t 0 is "none": the same as its t)
        assert r.json() == {"added": 4 - n, "skipped": n}, t
        assert f"analyzer:uart0: lines left out: {n}" in caplog.text
        caplog.clear()
    got = client.get("/sources/analyzer:uart0/lines").json()
    assert [ln["text"] for ln in got] == [f"{p}{k}" for k in range(len(WRONG)) for p in "ab"]
    assert not any(ln.get("gap") for ln in got)

    # away since such a time: away from now (its lines are kept); a reading at such times: as if it wasn't sent, so a
    # new run doesn't make a gap from where the one before got to up to its `since`
    client.put("/streams", json={"analyzer:uart0": {"use": "main"}})
    now = time.time()
    for k, t in enumerate(WRONG):
        src().away = None
        src()._upto = now - 1
        body = (f'{{"source": "analyzer:uart0", "lines": [], "run": "r{k}", "away": {{"since": {t}, "reason": "unplugged"}}, '
                f'"reading": {{"since": {t}, "upto": {now!r}}}}}')
        with caplog.at_level(logging.WARNING, "capture.timeline"):
            r = post(client, "/modules/lines", body)
        assert r.status_code == 200, (t, r.text)
        assert src().away[3] == "unplugged" and abs(src().away[1] - time.time()) < 1
        assert "away from now instead: 1" in caplog.text and "readings ignored: 1" in caplog.text
        caplog.clear()
    assert not any(ln.get("gap") for ln in client.get("/sources/analyzer:uart0/lines").json())
    # in the same run: how far it got stays what it was
    src()._upto = now - 1
    body = f'{{"source": "analyzer:uart0", "lines": [], "run": "r{len(WRONG) - 1}", "reading": {{"since": {now!r}, "upto": NaN}}}}'
    assert post(client, "/modules/lines", body).status_code == 200 and src()._upto == now - 1
    post(client, "/modules/lines", body.replace("NaN", repr(now)))
    assert src()._upto == now


def test_one_wrong_line_or_event_doesnt_cost_the_rest_of_the_tick(tmp_path, caplog):
    """What happened on 2026-12-01: an event at 1e15 made the recorder's tick fail after it had moved on, and the
    0.5 s of current, lines and events of that tick were gone. Now only what can't be placed is left out."""
    uart = Source("uart", "UART", "main")
    ext = ExternalSource("analyzer:uart0", "UART", Timeline(RingBuffer(1000)), "extra")
    ring = RingBuffer(10 * RATE)
    rec = SessionRecorder(1, T0, 0, 0, SessionConfig(kind="detail"), ring, {"uart": uart, ext.id: ext},
                          {"uart": -1, ext.id: -1}, tmp_path, min_free_bytes=0)
    out = new_batch()
    cur = profile(5)
    with caplog.at_level(logging.WARNING, "capture.recorder"):
        for k in range(0, len(cur), 50_000):
            ring.append(cur[k:k + 50_000], np.zeros(50_000, np.uint8))
            if k == 100_000:
                far = 10**20  # 1e15 s as an index: past what a date can hold
                rec.note("i2c", rec.cursor, module="analyzer:1", addr=1)
                rec.note("i2c", far, module="analyzer:1", addr=2)
                rec.note("i2c", rec.cursor, far, module="analyzer:1", addr=3)
                rec.note("flash", rec.cursor)
                uart.log.add(time.time(), 0.0, rec.cursor, "good line")
                uart.log.add(1e15, 0.0, rec.cursor, "wall out of range")
                uart.log.add(time.time(), 0.0, far, "index out of range")
                uart.log.add_gap(time.time(), 0.0, rec.cursor, far, "a gap that runs off the end")
                ext.log.add(time.time(), 0.0, rec.cursor + BIN, "another source's line")
            out = merge_batches(out, rec.tick())
        out = merge_batches(out, rec.tick(final=True))
    assert len(out["rollups"]) == 5 * RATE // BIN  # every 10 ms summary, also those of the tick with the wrong ones
    assert [ln[5] for ln in out["lines"]] == ["good line", "another source's line"]
    assert [(e["kind"], e["data"].get("addr")) for e in out["events"]] == [("i2c", 1), ("flash", None)]  # (no gap)
    assert "session 1: 2 events left out" in caplog.text and "session 1: 2 lines left out" in caplog.text
    assert "a gap in uart's log left out" in caplog.text
