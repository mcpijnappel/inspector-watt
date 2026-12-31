"""HTTP + WebSocket API of the capture service (internal; the api service and debugging tools talk to it)."""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import math
import time
from contextlib import asynccontextmanager
from pathlib import Path

import numpy as np
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from .config import Config
from .ppk2 import SAMPLE_PERIOD_S
from .recorder import SessionConfig
from .ringbuffer import bin_stats, to_json_list
from .instruments import DeviceError
from .service import CaptureService
from .sources import USES, SourceError
from . import battery
from .flash import Flasher, FlashError, FlashRequest, Image
from .modules import ModuleEvents
from .sessions import SessionError, SessionManager
from .store import Store

log = logging.getLogger(__name__)

LIVE_FRAME_S = 0.04  # 25 frames/s
MAX_BINS_PER_FRAME = 5000
MAX_WINDOW_POINTS = 100_000


class PowerIn(BaseModel):
    """The board's power: set its voltage, switch it, or both (the voltage first)."""
    voltage_mv: int | None = Field(None, ge=800, le=5000)
    on: bool | None = None
    # who switched: the web UI, an agent (MCP), or an upload that switches the bench
    by: str = Field("user", pattern="^(user|agent|flash)$")


class InstrumentIn(BaseModel):
    """An instrument on this bench or not, and its port setting (ports.py): null: .env's, "": not picked yet."""
    on: bool
    port: str | None = Field(None, max_length=300)


class SimPortIn(BaseModel):
    node: str = Field(max_length=20)  # "ttyUSB0"
    plugged: bool = True
    access: bool = True


class DropIn(BaseModel):
    samples: int = Field(ge=64, le=10 * 100_000)


class OnOffIn(BaseModel):
    on: bool


class SettingsIn(BaseModel):
    idle_power_off_s: int | None = Field(None, ge=0, le=86400)
    spike_filter: bool | None = None
    auto_stream: bool | None = None
    max_voltage_mv: int | None = Field(None, ge=800, le=5000)  # the tracker's limit (the api only lets the web UI set it)
    min_free_gb: float | None = Field(None, ge=1, le=10000)
    raw_mantissa_bits: int | None = Field(None, ge=8, le=23)
    flash_when_asleep: str | None = Field(None, pattern="^(wait|always|cycle)$")
    flash_wake_wait_s: float | None = Field(None, ge=5, le=3600)


class BaudIn(BaseModel):
    baud: int


class SendIn(BaseModel):
    text: str
    eol: str = "\n"


class KeyIn(BaseModel):
    key: str = Field(min_length=1, max_length=8)


class ImageIn(BaseModel):
    offset: int | None = Field(None, ge=0)  # None: the backend places it (esp32 app_only)
    data_b64: str


class FlashIn(BaseModel):
    """One upload. family picks the backend (esp32, rp2); the esp32 settings stay top-level (as uploads have always
    sent them)."""
    family: str = "esp32"
    images: list[ImageIn] = Field(min_length=1, max_length=16)
    chip: str = ""  # "": from the images
    flash_mode: str = "keep"
    flash_freq: str = "keep"
    flash_size: str = "keep"
    app_only: bool = False
    on_recording: str = "ask"
    when_asleep: str = ""
    full_flash: bool = False
    power: str = ""  # ppk2 | usb; "": the family's default (esp32: ppk2, rp2: usb)
    meta: dict = {}
    board: dict | None = None  # the board it's for (the api, from the upload token); its chip is checked
    bench: dict | None = None  # not the board on the bench: {switch: yes | ask, from} (the api)

    def request(self) -> FlashRequest:
        try:
            images = [Image(im.offset, base64.b64decode(im.data_b64, validate=True)) for im in self.images]
        except (binascii.Error, ValueError) as e:
            raise FlashError(f"image data is not base64: {e}") from e
        options = {"flash_mode": self.flash_mode, "flash_freq": self.flash_freq, "flash_size": self.flash_size,
                   "app_only": self.app_only} if self.family == "esp32" else {}
        return FlashRequest(images, self.chip, self.family, options, self.meta, self.on_recording,
                            self.when_asleep, self.full_flash, self.power, self.board, self.bench)


class ModuleEventIn(BaseModel):
    kind: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_.-]+$")
    t: float  # unix time (this machine's clock)
    end_t: float | None = None
    data: dict = {}


class ModuleLineIn(BaseModel):
    t: float  # unix time (this machine's clock) of the line's first byte
    text: str = Field("", max_length=4096)
    gap: str | None = Field(None, min_length=1, max_length=300)  # not a line: what came from t to end_t is lost, and why
    end_t: float | None = None


class ReadingIn(BaseModel):
    since: float  # unix times
    upto: float | None = None


class AwayIn(BaseModel):
    since: float  # unix time
    reason: str = Field(min_length=1, max_length=300)


class ModuleLinesIn(BaseModel):
    source: str = Field(min_length=3, max_length=60, pattern=r"^[a-z0-9_-]+:[a-z0-9_-]+$")  # "analyzer:uart0"
    label: str | None = Field(None, max_length=60)  # what the module calls it (its manifest)
    lines: list[ModuleLineIn] = Field(max_length=2000)
    # the module's run and the number of the first line in it: lines sent again aren't added twice
    run: str | None = Field(None, max_length=40)
    first: int = Field(0, ge=0)
    away: AwayIn | None = None  # it can't read the source now
    reading: ReadingIn | None = None  # since when this run of it reads the source and how far it got; None: it doesn't


class StreamIn(BaseModel):
    use: str = Field(pattern=f"^({'|'.join(USES)})$")
    baud: int | None = Field(None, ge=300, le=12_000_000)
    label: str | None = Field(None, max_length=60)


class ModuleEventsIn(BaseModel):
    module: str = Field(min_length=1, max_length=60, pattern=r"^[a-z0-9_-]+(:[a-z0-9_-]+)?$")  # "analyzer:1"
    items: list[ModuleEventIn] = Field(max_length=2000)
    live: bool = True  # into the Live list
    record: bool = True  # into the running recording


class ChoiceIn(BaseModel):
    choice: str


class BusIn(BaseModel):
    id: str = Field(min_length=1, max_length=80)  # "analyzer:i2c"
    label: str = Field(min_length=1, max_length=80)


class SessionIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: str | None = Field(None, pattern="^(detail|soak)$")  # needed when it records current
    notes: str = ""
    voltage_mv: int | None = Field(None, ge=800, le=5000)
    dut_power: bool = True
    wake_threshold_ua: float = Field(500, gt=0)
    hold_ms: float = Field(500, ge=10)
    pre_ms: float = Field(100, ge=0, le=60_000)
    post_ms: float = Field(500, ge=0, le=60_000)
    raw_buffer_hours: float = Field(0, ge=0, le=168)
    auto_restore: bool = True
    uart_baud: int | None = None
    max_duration_s: float | None = Field(None, gt=0)
    battery: BatteryIn | None = None
    without_current: bool = False  # the bench has a meter, but it isn't connected: record the rest
    buses: list[BusIn] = []  # what modules store with it (the api says)

    def config(self) -> SessionConfig:
        return SessionConfig(kind=self.kind, voltage_mv=self.voltage_mv, dut_power=self.dut_power,
                             wake_threshold_a=self.wake_threshold_ua * 1e-6, hold_s=self.hold_ms / 1000,
                             pre_s=self.pre_ms / 1000, post_s=self.post_ms / 1000,
                             raw_buffer_hours=self.raw_buffer_hours, auto_restore=self.auto_restore,
                             uart_baud=self.uart_baud, max_duration_s=self.max_duration_s,
                             battery=self.battery.model_dump() if self.battery else None)


class BatteryIn(BaseModel):
    mode: str = Field("charge", pattern="^(charge|time)$")
    chemistry: str = "lipo"
    cells: int = Field(1, ge=1, le=4)
    capacity_mah: float = Field(1000, gt=0)
    speedup: float = Field(1, gt=0, le=100_000)
    start_soc: float = Field(100, gt=0, le=100)
    start_mv: int = Field(4200, ge=800, le=5000)
    sweep_min: float = Field(120, gt=0)
    cutoff_mv: int = Field(3000, ge=800, le=5000)
    on_cutoff: str = Field("protect", pattern="^(protect|hunt)$")
    floor_mv: int = Field(2500, ge=800, le=5000)


class BenchIn(BaseModel):
    id: int | None = None
    name: str | None = None
    max_mv: int | None = Field(None, ge=800, le=5000)


class StopIn(BaseModel):
    dut_off: bool = False


class SaveRangeIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    start_idx: int
    end_idx: int
    notes: str = ""
    without_current: bool = False  # nothing was measured in it: the lines only (a bench with a meter has to say so)


def create_app(cfg: Config | None = None) -> FastAPI:
    cfg = cfg or Config()
    svc = CaptureService(cfg)
    sessions: SessionManager | None = None
    if cfg.database_url:
        data_dir = Path(cfg.data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
        sessions = SessionManager(svc, Store(cfg.database_url), data_dir, int(cfg.min_free_gb * 2**30),
                                  cfg.raw_mantissa_bits)
    flasher = Flasher(svc, svc.usb, sessions)
    # Don't switch the board off under a recording or a flash.
    svc.idle.busy = (lambda: sessions.active is not None or flasher.busy) if sessions else (lambda: flasher.busy)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        svc.start()
        if sessions:
            sessions.start()
        yield
        if sessions:
            sessions.shutdown()
        svc.stop()

    app = FastAPI(title="capture", lifespan=lifespan)
    app.state.svc = svc
    app.state.sessions = sessions
    app.state.flasher = flasher

    def require_sessions() -> SessionManager:
        if sessions is None:
            raise HTTPException(503, "no database configured (DATABASE_URL)")
        return sessions

    def refuse(e: Exception) -> HTTPException:
        log.warning("request refused: %s", e)
        return HTTPException(409, str(e))

    def device_call(fn, *args):
        try:
            return fn(*args)
        except (DeviceError, SourceError) as e:
            raise refuse(e) from e

    def buffer_info() -> dict:
        r = svc.ring
        end = r.end
        # Unix time of index `end`, so clients can turn stream indices into clock times.
        end_wall = svc.timeline.wall_at(end)
        return {"generation": r.generation, "start_idx": r.start, "end_idx": end, "end_wall": end_wall,
                "sample_period_s": SAMPLE_PERIOD_S, "capacity": r.capacity}

    @app.get("/status")
    def status(viewer: bool = False):
        if viewer:  # polled by an open browser: someone is watching
            svc.idle.viewer_seen()
        return {"instruments": svc.instruments(), "meter": svc.meter.status(), "power": svc.power.status(), "sources": svc.streams_status(), "main_log": svc.main_log,
                "flash": flash_brief(), "buffer": buffer_info(), "timeline": svc.timeline.status(),
                "idle_power_off": svc.idle.status(),
                "session": sessions.status() if sessions else None, "time": time.time()}

    @app.get("/sessions/current")
    def current_session():
        return require_sessions().status()

    @app.post("/sessions")
    def start_session(body: SessionIn):
        try:
            return require_sessions().start_session(body.name, body.config(), body.notes,
                                                    [{"kind": "bus", **b.model_dump()} for b in body.buses],
                                                    body.without_current)
        except (SessionError, DeviceError, SourceError) as e:
            raise refuse(e) from e

    @app.post("/sessions/save-buffer")
    def save_buffer(body: SaveRangeIn):
        """Keep a piece of the live buffer (stream indices) as a session, e.g. after watching without recording."""
        try:
            return require_sessions().save_range(body.name, body.start_idx, body.end_idx, body.notes, body.without_current)
        except SessionError as e:
            raise refuse(e) from e

    @app.post("/sessions/stop")
    def stop_session(body: StopIn):
        try:
            return require_sessions().stop_session(body.dut_off)
        except SessionError as e:
            raise refuse(e) from e

    @app.get("/instruments")
    def list_instruments():
        """What's on the bench (and what could be): each instrument, how it's doing, and the signals it provides.
        Modules' come from the api (GET /api/instruments)."""
        return svc.instruments()

    @app.get("/setup")
    def setup():
        """Which instruments this bench has and their ports (Settings › Instruments), and what's plugged in."""
        return svc.setup_status()

    @app.put("/setup/{id}")
    def set_instrument(id: str, body: InstrumentIn):
        """Put an instrument on this bench, take it off, or give it another port: now, without a restart. Only the api
        calls this (it keeps it in its database too). Refused while recording, flashing, or while the PPK2 powers the
        board."""
        def change():
            return svc.set_instrument(id, body.on, body.port)
        try:
            flasher.while_idle(lambda: sessions.while_idle(change) if sessions else change())
        except (DeviceError, SourceError, SessionError, FlashError) as e:
            raise refuse(e) from e
        return svc.setup_status()

    @app.post("/power")
    def set_power(body: PowerIn):
        if body.voltage_mv is None and body.on is None:
            raise HTTPException(422, "give voltage_mv, on, or both")
        if body.voltage_mv is not None and body.on is False:
            raise HTTPException(422, "switching off takes no voltage")
        if body.voltage_mv is not None:
            device_call(svc.power.set_voltage, body.voltage_mv)
        if body.on is not None:
            try:
                svc.power.switch(body.on, body.by)
            except DeviceError as e:
                # The PPK2 is away during a recording: the board stays off when it's back.
                if body.on or not sessions or not sessions.keeps_off():
                    raise refuse(e) from e
            if sessions:
                # Mark it in a running recording: the boot after a power-on is then the tracker's own, not "power lost".
                sessions.note_event("power_on" if body.on else "power_off", svc.ring.end, by=body.by)
        return svc.power.status()

    @app.put("/bench")
    def set_bench(body: BenchIn):
        """The board on the bench: its voltage limit (max_mv null = no board: the tracker's limit only)."""
        device_call(svc.set_board, body.model_dump() if body.max_mv else None)
        return svc.power.status()

    @app.get("/meter/metadata")
    def meter_metadata():
        return device_call(svc.meter.metadata)

    @app.post("/meter/stream")
    def set_stream(body: OnOffIn):
        device_call(svc.meter.start_stream if body.on else svc.meter.stop_stream)
        return svc.meter.status()

    @app.post("/meter/reset-lost")
    def reset_lost():
        """Count the lost samples (and gaps, reconnects, …) from now on, while measuring and recording simply go on."""
        device_call(svc.meter.reset_losses)
        return svc.meter.status()

    @app.post("/meter/spike-filter")
    def set_spike_filter(body: OnOffIn):
        svc.meter.set_spike_filter(body.on)
        return svc.meter.status()

    def all_settings() -> dict:
        return {**svc.settings(), **(sessions.settings() if sessions else {})}

    @app.get("/settings")
    def get_settings():
        return all_settings()

    @app.put("/settings")
    def put_settings(body: SettingsIn):
        """Change settings while running (the api saves them; they're loaded again at startup)."""
        s = body.model_dump()
        device_call(svc.apply_settings, s)
        if sessions:
            sessions.apply_settings(s)
        return all_settings()

    @app.get("/battery/chemistries")
    def battery_chemistries():
        return battery.chemistries()

    # modules: their events onto the timeline (and into the running recording) ------------------------------
    module_events = ModuleEvents(svc.timeline, sessions)
    app.state.module_events = module_events

    @app.post("/modules/events")
    def add_module_events(body: ModuleEventsIn):
        return module_events.add(body.module, [it.model_dump() for it in body.items], body.live, body.record)

    @app.get("/modules/recording")
    def module_recording(after_seq: int = 0):
        """For modules: the running recording and its wakes (unix times), to decode the bus around each."""
        if sessions is None:
            return {"recording": None, "wakes": [], "last_seq": 0}
        return sessions.wake_feed(after_seq)

    @app.get("/modules/events/live")
    def live_module_events(after_seq: int = 0, module: str | None = None, since_idx: int | None = None,
                           limit: int = Query(2000, le=5000)):
        return module_events.live(after_seq, module, since_idx, limit)

    @app.post("/modules/lines")
    def add_module_lines(body: ModuleLinesIn):
        """Lines a module decoded (the analyzer's UART pin): into its source's log, on the timeline. Stored with
        a recording when the source's use is main or extra."""
        src = device_call(svc.external, body.source, body.label)
        return src.push([ln.model_dump() for ln in body.lines], body.run, body.first,
                        body.away and body.away.model_dump(), body.reading and body.reading.model_dump())

    # serial sources: the UART adapter, the board's USB, modules' (sources.py) ------------------------------
    def source(sid: str):
        try:
            return svc.source(sid)
        except SourceError as e:
            raise HTTPException(404, str(e)) from e

    @app.get("/sources")
    def list_sources():
        return list(svc.streams_status().values())

    @app.put("/streams")
    def put_streams(body: dict[str, StreamIn]):
        """The use (main | extra | bus | off) and speed of every source, from the api. Unnamed sources go off."""
        device_call(svc.apply_streams, {k: v.model_dump(exclude_none=True) for k, v in body.items()})
        return list_sources()

    @app.get("/sources/{sid}/lines")
    def source_lines(sid: str, after_seq: int = -1, limit: int = Query(1000, le=10000)):
        return [line.to_dict() for line in source(sid).log.after(after_seq, limit)]

    @app.put("/sources/{sid}/config")
    def source_config(sid: str, body: BaudIn):
        src = source(sid)
        device_call(src.set_baud, body.baud)
        return src.status()

    @app.post("/sources/{sid}/send")
    def source_send(sid: str, body: SendIn):
        return {"sent_bytes": device_call(source(sid).send, body.text, body.eol)}

    # the board's own USB: console (opened on demand) and flashing -----------------------------------------------
    def flash_brief() -> dict | None:
        """The running (or last) flash job without its log, for status polls."""
        j = flasher.latest()
        if j is None:
            return None
        d = j.to_dict(after=1 << 30)
        d.pop("log")
        return d

    @app.get("/usb")
    def usb_status():
        return svc.usb.status()

    @app.post("/usb/open")
    def usb_open(body: OnOffIn):
        """Open (on) or close the console. While it's open the firmware sees USB connected: no deep sleep."""
        svc.usb.set_wanted(body.on)
        return svc.usb.status()

    @app.post("/usb/key")
    def usb_key(body: KeyIn):
        """Answer a menu: the key alone, no line end (the firmware reads one character). Its lines and sending a
        line: /sources/usb/lines and /sources/usb/send."""
        return {"sent_bytes": device_call(svc.usb.send, body.key, "")}

    if svc.usb.sim_factory is not None:
        @app.post("/sim/usb")
        def sim_usb(body: OnOffIn):
            """Simulator only: the board's USB port there (awake) or gone (asleep), for trying uploads to a sleeping board."""
            svc.usb.sim_factory.present = body.on
            return svc.usb.status()

    if svc.finder.sim:
        @app.post("/sim/ppk2")
        def sim_ppk2(body: OnOffIn):
            """Simulator only: the PPK2 plugged in or unplugged, for trying what a recording does without it."""
            svc.sim_ppk2.present = body.on
            return svc.instruments()[0]

        @app.post("/sim/ports")
        def sim_ports(body: SimPortIn):
            """Simulator only: a port unplugged, or one this PC gives no access to (Settings › Instruments)."""
            for nodes, out in ((svc.finder.unplugged, not body.plugged), (svc.finder.refused, not body.access)):
                (nodes.add if out else nodes.discard)(body.node)
            return svc.setup_status()

    if svc.finder.sim or cfg.test_hooks:
        @app.post("/test/ppk2/drop")
        def test_ppk2_drop(body: DropIn):
            """Simulator, or CAPTURE_TEST_HOOKS=1: the PPK2's next samples (whole 64) never reach the decoder, like the
            buffers it drops when the PC doesn't read them in time. Its sample counter can't tell."""
            box = getattr(svc.meter, "box", None)
            if box is None:
                raise HTTPException(409, "there is no PPK2 on this bench")
            return {"dropped": box.drop(body.samples)}

    @app.post("/flash")
    def flash_start(body: FlashIn):
        try:
            return flasher.submit(body.request()).to_dict()
        except FlashError as e:
            raise refuse(e) from e

    @app.get("/flash")
    def flash_latest():
        j = flasher.latest()
        return j.to_dict() if j else None

    @app.get("/flash/jobs")
    def flash_jobs():
        """The last flash jobs, newest first, without their logs."""
        out = []
        for j in flasher.recent():
            d = j.to_dict(after=1 << 30)
            d.pop("log")
            out.append(d)
        return out

    @app.get("/flash/{job_id}")
    def flash_job(job_id: int, after: int = 0):
        try:
            return flasher.get(job_id).to_dict(after)
        except FlashError as e:
            raise HTTPException(404, str(e)) from e

    @app.post("/flash/{job_id}/cancel")
    def flash_cancel(job_id: int):
        """Cancel an upload that's still waiting (for an answer, the recording, or the board to wake)."""
        try:
            return flasher.cancel(job_id).to_dict()
        except FlashError as e:
            raise refuse(e) from e

    @app.post("/flash/{job_id}/now")
    def flash_now(job_id: int):
        """Waiting for the board to wake: power-cycle it now instead."""
        try:
            return flasher.power_cycle_now(job_id).to_dict()
        except FlashError as e:
            raise refuse(e) from e

    @app.post("/flash/{job_id}/answer")
    def flash_answer(job_id: int, body: ChoiceIn):
        try:
            return flasher.answer(job_id, body.choice).to_dict()
        except FlashError as e:
            raise refuse(e) from e

    @app.get("/buffer/window")
    def buffer_window(start: int, end: int, points: int = Query(2000, ge=10, le=MAX_WINDOW_POINTS)):
        """Samples [start, end) from the RAM buffer: raw if they fit in `points`, else min/max/mean bins."""
        if end <= start:
            raise HTTPException(400, "end must be > start")
        bin_size = max(1, math.ceil((end - start) / points))
        actual_start, cur, logic = svc.ring.read(start, end)
        if bin_size == 1:
            return {**buffer_info(), "start": actual_start, "bin_samples": 1,
                    "current": to_json_list(cur), "logic": logic.tolist()}
        mn, mx, mean, lor = bin_stats(cur, logic, bin_size)
        return {**buffer_info(), "start": actual_start, "bin_samples": bin_size,
                "min": to_json_list(mn), "max": to_json_list(mx), "mean": to_json_list(mean), "logic": lor.tolist()}

    @app.get("/buffer/stats")
    def buffer_stats(start: int, end: int):
        """Exact statistics of samples [start, end) from the RAM buffer (for a selected range)."""
        actual, cur, _logic = svc.ring.read(start, end)
        valid = cur[~np.isnan(cur)].astype(np.float64)
        n = len(valid)
        return {
            "start": actual, "end": actual + len(cur), "duration_s": len(cur) * SAMPLE_PERIOD_S,
            "mean_a": float(valid.mean()) if n else None,
            "min_a": float(valid.min()) if n else None,
            "max_a": float(valid.max()) if n else None,
            "charge_c": float(valid.sum()) * SAMPLE_PERIOD_S,
            "lost": len(cur) - n,
        }

    @app.websocket("/live")
    async def live(ws: WebSocket, bin_us: int = 1000):
        """Pushes new data ~25x/s: {"type":"current", start, bin_samples, min, max, mean, logic} binned to `bin_us`,
        {"type":"lines", source, lines:[...]} per serial source, and {"type":"status", ...} once per second."""
        await ws.accept()
        bin_samples = max(1, round(bin_us * 1e-6 / SAMPLE_PERIOD_S))
        ring = svc.ring
        gen = ring.generation
        cursor = ring.end - ring.end % bin_samples
        seqs = {sid: src.log.last_seq for sid, src in list(svc.sources.items())}
        next_status = 0.0
        try:
            while True:
                await asyncio.sleep(LIVE_FRAME_S)
                if ring.generation != gen or cursor < ring.start:  # new stream, or client fell behind
                    gen = ring.generation
                    cursor = max(ring.start, ring.end - ring.end % bin_samples)
                nbins = min((ring.end - cursor) // bin_samples, MAX_BINS_PER_FRAME)
                if nbins > 0:
                    start, cur, logic = ring.read(cursor, cursor + nbins * bin_samples)
                    mn, mx, mean, lor = bin_stats(cur, logic, bin_samples)
                    await ws.send_json({"type": "current", "generation": gen, "start": start, "bin_samples": bin_samples,
                                        "sample_period_s": SAMPLE_PERIOD_S, "min": to_json_list(mn),
                                        "max": to_json_list(mx), "mean": to_json_list(mean), "logic": lor.tolist()})
                    cursor = start + len(mn) * bin_samples
                for sid, src in list(svc.sources.items()):
                    lines = src.log.after(seqs.get(sid, -1), 500)
                    if lines:
                        seqs[sid] = lines[-1].seq
                        await ws.send_json({"type": "lines", "source": sid, "lines": [ln.to_dict() for ln in lines]})
                now = time.monotonic()
                if now >= next_status:
                    next_status = now + 1.0
                    await ws.send_json({"type": "status", "instruments": svc.instruments(),
                                        "meter": svc.meter.status(), "power": svc.power.status(),
                                        "sources": svc.streams_status(), "main_log": svc.main_log, "flash": flash_brief()})
        except (WebSocketDisconnect, RuntimeError):
            return

    return app
