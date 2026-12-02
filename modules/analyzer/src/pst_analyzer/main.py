"""The logic analyzer module's main container (issue #12).

It describes itself to the tracker (GET /module: settings, event types, MCP tools, health) and takes its settings
from the api (saved there; read again at start). While an analyzer is there and the module is on, sigrok-cli
streams all 8 channels into a rolling buffer in memory (stream.py). POST /decode decodes the last seconds of it
(I2C, SPI: decode.py) and sends the transactions to the api as events (POST /api/modules/analyzer/events), which
puts them on the timeline: in the running recording, and in the Live list. During a recording it decodes around
each wake (or all of it) by itself (follow.py). A UART on one of its pins (wiring `uart0_rx`) is decoded all the time
and offered to the tracker as the serial source `analyzer:uart0`: a log, or a bus (reader.py).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from contextlib import asynccontextmanager

import httpx
import numpy as np
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import decode as dec
from . import demo, sigrok
from .check import Checker
from .follow import Follower
from .reader import UartReader
from .stream import Streamer, buffer_seconds

log = logging.getLogger("analyzer")
logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # it asks the api about recordings every second

API_URL = os.environ.get("API_URL", "http://api:8000")
DRIVER = os.environ.get("ANALYZER_DRIVER", "fx2lafw")
CHECK_EVERY_S = 5.0
MAX_ITEMS = 5000  # transactions per decode: a noisy pin (or the demo device) would make far more
POST_BATCH = 1000  # events per request to the api (it takes up to 2000)
LIVE_LEASE_S = 30.0  # live decoding stays on this long after the last "on" (the Live page renews it while open)
VERSION = "0.5.0"
PIN_CHOICES = ["off", *dec.PINS]
# a channel is stored as D0-D7 and shown as "ch 0" to "ch 7"
PIN = {"type": "choice", "choices": PIN_CHOICES, "choice_labels": {"off": "off", **{p: dec.channel(p) for p in dec.PINS}},
       "group": "wiring"}

SETTINGS = [
    {"key": "enabled", "type": "bool", "default": True, "label": "On",
     "hint": "Off: the analyzer is left alone (no streaming, no decoding)."},
    # fx2lafw's rates from 1 MHz up; it streams up to 24 MHz on 8 channels if the computer keeps up (USB 2)
    {"key": "samplerate_hz", "type": "choice",
     "choices": [1_000_000, 2_000_000, 4_000_000, 8_000_000, 12_000_000, 16_000_000, 24_000_000], "default": 4_000_000,
     "label": "Sample rate", "unit": "Hz",
     "hint": "4 MHz covers I2C at 400 kHz and SPI to about 1 MHz. Up to 24 MHz for faster SPI: it may drop samples "
             "on a busy machine and fills the buffer 6x faster (about 24 MB per second)."},
    {"key": "i2c_sda", **PIN, "default": "D0", "label": "I2C SDA"},
    {"key": "i2c_scl", **PIN, "default": "D1", "label": "I2C SCL"},
    {"key": "spi_clk", **PIN, "default": "off", "label": "SPI clock"},
    {"key": "spi_mosi", **PIN, "default": "off", "label": "SPI MOSI"},
    {"key": "spi_miso", **PIN, "default": "off", "label": "SPI MISO"},
    {"key": "spi_cs", **PIN, "default": "off", "label": "SPI chip select"},
    {"key": "uart0_rx", **PIN, "default": "off", "label": "UART (board's TX)"},
    {"key": "record", "type": "choice", "choices": ["wakes", "all", "off"], "default": "wakes",
     "choice_labels": {"wakes": "Around each wake", "all": "All of it", "off": "Off"}, "label": "Decode in recordings",
     "hint": "While a recording runs, the bus is decoded by itself and stored with it. All of it also catches bus "
             "traffic while the current stays under the wake threshold; stretches with no edge on the bus pins are "
             "skipped, but a very busy bus can fall behind. A recording without current has no wakes: around each wake "
             "decodes all of it."},
    {"key": "pre_ms", "type": "number", "min": 0, "max": 1000, "default": 50, "label": "Before each wake", "unit": "ms",
     "hint": "How much before a wake is kept and decoded (in recordings)."},
    {"key": "post_ms", "type": "number", "min": 0, "max": 5000, "default": 100, "label": "After each wake", "unit": "ms",
     "hint": "How much after a wake is kept and decoded (in recordings)."},
]
EVENTS = [
    {"kind": "i2c", "label": "I2C", "draw": "spans", "color": "violet"},
    {"kind": "spi", "label": "SPI", "draw": "spans", "color": "blue"},
    {"kind": "uart", "label": "UART", "draw": "spans", "color": "teal"},  # frames of the UART pin, when it's a bus
    # a stretch of a recording that was decoded (data: messages, or missed: why it couldn't be)
    {"kind": "bus_window", "label": "Bus decoded", "draw": "spans", "color": "violet"},
]
# The signals it gives the tracker: the buses it decodes (their events' kind is the id), and while a pin is wired to
# it, its UART: a serial source (a log; or a bus, kind "uart", when the tracker uses it as one). The tracker reads
# what counts as a bus message, and which serial sources there are, from here.
PROVIDES = [
    {"kind": "bus", "id": "i2c", "label": "I2C"},
    {"kind": "bus", "id": "spi", "label": "SPI"},
]
PROVIDES_UART = [
    {"kind": "serial", "id": "uart0", "label": "UART on the analyzer"},
    {"kind": "bus", "id": "uart", "label": "UART"},
]
TOOLS = [
    {"name": "status", "description": "Is the analyzer there and streaming, its sample rate and wiring, its UART pin "
                                      "(what it's used for, bytes and lines decoded), and whether the wires look right "
                                      "(check: I2C ok or swapped, the UART's text readable).", "hardware": False},
    {"name": "decode", "description": "Decode I2C / SPI in the last seconds of the analyzer's buffer.", "hardware": False},
]


class LiveIn(BaseModel):
    on: bool


class DecodeIn(BaseModel):
    seconds: float = Field(5.0, gt=0, le=30)
    post: bool = True  # send the transactions to the api (timeline, Live list)


class Analyzer:
    def __init__(self, scan=sigrok.scan, api_url: str = API_URL, driver: str = DRIVER, streamer_cls=Streamer,
                 run=None):
        self.scan_fn = scan
        self.api_url = api_url
        self.driver = driver
        self.streamer_cls = streamer_cls
        self.run_fn = run  # sigrok-cli runner for decoding (tests)
        self.values = {s["key"]: s["default"] for s in SETTINGS}
        self.devices: list[dict] = []
        self.error: str | None = "looking for the analyzer"
        self.settings_loaded = False
        self.last_scan: float | None = None
        self.streamer: Streamer | None = None
        self._decode_lock = threading.Lock()
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self.follower = Follower(self)
        self.live_until = 0.0  # monotonic: live decoding (Live page's toggle) until then
        self.uart = UartReader(self)
        self.checker = Checker(self)

    # settings -------------------------------------------------------------------------------------------
    def apply(self, values: dict) -> None:
        known = {s["key"] for s in SETTINGS}
        new = {**self.values, **{k: v for k, v in values.items() if k in known}}
        dec.check_wiring(new)
        self.values = new

    def load_settings(self) -> bool:
        """The saved settings from the api (it keeps them in its database)."""
        try:
            r = httpx.get(f"{self.api_url}/api/modules/analyzer/settings", timeout=5)
            r.raise_for_status()
            self.apply(r.json())
        except (httpx.HTTPError, dec.DecodeError) as e:
            log.info("settings not loaded yet: %s", e)
            return False
        self.settings_loaded = True
        log.info("settings: %s", self.values)
        return True

    # the analyzer ---------------------------------------------------------------------------------------
    def rescan(self) -> None:
        if not self.values["enabled"]:
            self.devices, self.error = [], "switched off"
            return
        try:
            self.devices = self.scan_fn(self.driver)
            self.error = None if self.devices else "no analyzer found: is it plugged in, and may it be opened? (Settings › Instruments)"
        except sigrok.SigrokError as e:
            self.devices, self.error = [], str(e)
        self.last_scan = time.time()

    def check(self) -> None:
        """Keep the stream as the settings want it: off, or streaming from the analyzer at the chosen rate."""
        with self._lock:
            s = self.streamer
            want = self.values["enabled"]
            if s and (not want or s.rate != self.values["samplerate_hz"]):
                s.stop()
                self.streamer = s = None
            if not want:
                self.devices, self.error = [], "switched off"
                return
            if s is None:
                self.rescan()  # sigrok can't scan an analyzer that's streaming: only when there's no stream
                if self.devices:
                    dev = self.devices[0]
                    self.streamer = self.streamer_cls(self.driver, self.values["samplerate_hz"], dev.get("conn"))
                    if self.driver == "demo":  # the simulator: a made-up log and I2C bus (demo.py)
                        self.streamer.inject = demo.from_env(self.values["samplerate_hz"])
                    self.streamer.start()
            elif not s.running and s.error:
                # The stream broke (unplugged, or the analyzer came back on another USB address): look for it again
                # next time instead of retrying the old address forever.
                log.warning("stream failed (%s): scanning for the analyzer again", s.error)
                s.stop()
                self.streamer = None
                self.error = s.error

    def run(self) -> None:
        while not self._stop.is_set():
            if not self.settings_loaded:
                self.load_settings()
            self.check()
            self._stop.wait(CHECK_EVERY_S)

    def live_on(self) -> bool:
        return self.values.get("enabled", True) and time.monotonic() < self.live_until

    def follow(self) -> None:
        """Decode the running recording's wakes (or all of it) as they pass, and the newest second while the Live
        page asks for it."""
        while not self._stop.is_set():
            try:
                self.follower.step(self.follower.fetch())
            except Exception:  # never let the thread die: next poll tries again
                log.exception("following the recording failed")
            try:
                self.follower.live_step()
            except Exception:
                log.exception("live decoding failed")
            self._stop.wait(self.follower.poll_s)

    def read_uart(self) -> None:
        """The UART pin, all the time while streaming (reader.py)."""
        while not self._stop.is_set():
            try:
                self.uart.step()
            except Exception:
                log.exception("decoding the UART failed")
            self._stop.wait(self.uart.poll_s)

    def check_wires(self) -> None:
        """Are the I2C wires on the right channels (check.py)? All the time while streaming."""
        while not self._stop.is_set():
            try:
                self.checker.step()
            except Exception:
                log.exception("checking the wires failed")
            self._stop.wait(self.checker.poll_s)

    def stop(self) -> None:
        self._stop.set()
        if self.streamer:
            self.streamer.stop()

    # decoding -------------------------------------------------------------------------------------------
    def streaming(self) -> Streamer:
        s = self.streamer
        if s is None or not s.running:
            raise dec.DecodeError("the analyzer isn't streaming" + (f" ({self.error})" if self.error else ""))
        return s

    def buffered(self) -> tuple[float, float] | None:
        """Unix times of the oldest and newest sample in the buffer (None: not streaming)."""
        s = self.streamer
        if s is None or not s.running:
            return None
        a, b = s.timing.wall(s.ring.start), s.timing.wall(s.ring.end)
        return None if a is None or b is None else (a, b)

    def decode_last(self, seconds: float) -> dict:
        s = self.streaming()
        end_wall = s.timing.wall(s.ring.end)
        return self.decode_span(end_wall - seconds, end_wall)

    def decode_span(self, t0: float, t1: float, skip_quiet: bool = False) -> dict:
        """Decode the buffer between two unix times. skip_quiet: no edge on the bus pins = nothing to decode
        (without running sigrok)."""
        s = self.streaming()
        first, data, first_wall = s.window(t0, t1)
        if not data or first_wall is None:
            raise dec.DecodeError("nothing in the buffer yet")
        rate = s.rate
        if skip_quiet and dec.quiet(data, self.values):
            return {"from": first_wall, "to": first_wall + len(data) / rate, "samples": len(data), "rate": rate,
                    "decode_s": 0.0, "items": [], "found": 0, "truncated": False, "quiet": True}
        with self._decode_lock:
            t = time.monotonic()
            buses = dec.decode(data, rate, self.values, **({"run": self.run_fn} if self.run_fn else {}))
            took = time.monotonic() - t
        wall = lambda n: first_wall + n / rate  # noqa: E731
        items = []
        for x in buses["i2c"]:
            items.append({"kind": "i2c", "t": wall(x["start"]), "end_t": wall(x["end"]),
                          "data": {"label": dec.i2c_label(x), "addr": x["addr"], "parts": x["parts"], "nack": x["nack"]}})
        for x in buses["spi"]:
            n = max(len(x["mosi"]), len(x["miso"]))
            items.append({"kind": "spi", "t": wall(x["start"]), "end_t": wall(x["end"]),
                          "data": {"label": f"SPI {n} B", "mosi": x["mosi"], "miso": x["miso"]}})
        items.sort(key=lambda i: i["t"])
        truncated = len(items) > MAX_ITEMS
        return {"from": first_wall, "to": first_wall + len(data) / rate, "samples": len(data), "rate": rate,
                "decode_s": round(took, 2), "items": items[:MAX_ITEMS], "found": len(items), "truncated": truncated}

    def edges(self, seconds: float = 1.0) -> dict:
        """How often each pin changed in the last second of the buffer, and its level now: is the wiring right?"""
        s = self.streaming()
        end = s.ring.end
        _, data = s.ring.read(end - int(s.rate * seconds), end)
        x = np.frombuffer(data, np.uint8)
        d = x[1:] ^ x[:-1]
        return {"seconds": round(len(x) / s.rate, 3),
                "pins": {p: {"edges": int(np.count_nonzero(d & (1 << i))), "high": bool(len(x) and x[-1] >> i & 1)}
                         for i, p in enumerate(dec.PINS)}}

    def post_events(self, items: list[dict], live: bool = True, record: bool = True) -> dict | None:
        """To the api: onto the Live list (live) and into the running recording (record)."""
        total = {"live": 0, "recorded": 0, "skipped": 0}
        for i in range(0, len(items), POST_BATCH):
            try:
                r = httpx.post(f"{self.api_url}/api/modules/analyzer/events",
                               json={"items": items[i:i + POST_BATCH], "live": live, "record": record}, timeout=20)
                r.raise_for_status()
            except httpx.HTTPError as e:
                log.warning("events not delivered: %s", e)
                return None
            for k, v in r.json().items():
                total[k] = total.get(k, 0) + v
        return total

    # what it tells the tracker --------------------------------------------------------------------------
    def health(self) -> dict:
        s = self.streamer
        dev = self.devices[0] if self.devices else None
        if s and s.running and dev:
            rec, ua = self.follower.brief(), self.uart.brief()
            return {"ok": not self.uart.error,
                    "detail": f"{dev['description']} ({self.driver}), streaming at {s.rate / 1e6:g} MHz, "
                              f"last {s.status()['buffered_s']:g} s kept" + ("; decoding live" if self.live_on() else "")
                              + (f"; {ua}" if ua else "") + (f"; {rec}" if rec else "")}
        if dev and not (s and s.running):
            return {"ok": False, "detail": f"{dev['description']} found, not streaming: {(s and s.error) or self.error or 'starting'}"}
        return {"ok": False, "detail": self.error}

    def provides(self) -> list[dict]:
        return PROVIDES + (PROVIDES_UART if self.values.get("uart0_rx", "off") != "off" else [])

    def describe(self) -> dict:
        return {"name": "analyzer", "title": "Logic analyzer", "version": VERSION, "contract": 1,
                "description": "Decodes I2C, SPI and a UART on the board's pins next to the current (sigrok).",
                "health": self.health(), "settings": SETTINGS, "events": EVENTS, "provides": self.provides(),
                "tools": TOOLS,
                # its settings (the wiring) aren't known yet, so neither is what it provides
                **({} if self.settings_loaded else {"starting": True}),
                "instances": [{"id": "1", "backend": "sigrok", "driver": self.driver, "device": d} for d in self.devices[:1]]}


def create_app(analyzer: Analyzer | None = None, background: bool = True) -> FastAPI:
    a = analyzer or Analyzer()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if background:
            threading.Thread(target=a.run, name="analyzer", daemon=True).start()
            threading.Thread(target=a.follow, name="analyzer-follow", daemon=True).start()
            threading.Thread(target=a.read_uart, name="analyzer-uart", daemon=True).start()
            threading.Thread(target=a.check_wires, name="analyzer-check", daemon=True).start()
        yield
        a.stop()

    app = FastAPI(title="inspector-watt analyzer", lifespan=lifespan)
    app.state.analyzer = a

    @app.get("/module")
    def module():
        return a.describe()

    @app.put("/settings")
    def put_settings(values: dict):
        try:
            a.apply(values)
        except dec.DecodeError as e:
            raise HTTPException(422, str(e)) from e
        a.settings_loaded = True
        a.check()
        return a.values

    @app.get("/status")
    def status():
        return {**a.health(), "values": a.values, "devices": a.devices, "last_scan": a.last_scan,
                "stream": a.streamer.status() if a.streamer else None, "recording": a.follower.status(),
                "live": a.live_on(), "uart": a.uart.status(), "check": a.checker.result(),
                "buffer_s": buffer_seconds(a.values["samplerate_hz"])}

    @app.get("/edges")
    def edges():
        """Edges per pin in the last second (Settings › Instruments: the guide's check)."""
        try:
            return a.edges()
        except dec.DecodeError as e:
            raise HTTPException(409, str(e)) from e

    @app.get("/check")
    def check():
        """Per bus that's wired, whether its wires are right: {state: ok | swapped | unreadable | nonsense | quiet |
        checking | off, …} (check.py)."""
        return a.checker.result()

    @app.post("/decode")
    def decode_now(body: DecodeIn):
        """Decode the last seconds of the buffer; with post, also onto the Live list. Into a running recording only
        when it doesn't decode by itself (Decode in recordings: off), else it would be stored twice."""
        try:
            r = a.decode_last(body.seconds)
        except dec.DecodeError as e:
            raise HTTPException(409, str(e)) from e
        r["posted"] = a.post_events(r["items"], record=a.values.get("record") == "off") if body.post else None
        return r

    @app.post("/live")
    def live(body: LiveIn):
        """Decode the newest second, every second, onto the Live list (not into recordings): on for LIVE_LEASE_S,
        renewed by the Live page while it's open; off right away."""
        a.live_until = time.monotonic() + LIVE_LEASE_S if body.on else 0.0
        if not body.on:
            a.follower.live_done = None
        return {"live": a.live_on(), "lease_s": LIVE_LEASE_S if body.on else 0}

    return app


app = create_app()
