"""The bench as capture has it: its instruments and the jobs they fill (instruments.py): the current meter, the power,
the serial sources, and the timeline everything is placed on."""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path

from .config import Config
from .instruments import DeviceError
from .ports import AUTO, AUTO_KIND, KIND_OF, PORT_ID, Finder, SimFinder, known
from .meter import Meter
from .power import IdlePowerOff, Power
from .ppk2 import SAMPLE_RATE_HZ
from .ppk2box import PPK2, no_ppk2
from .ringbuffer import RingBuffer
from .sim import SimPPK2Device, SimUsbDevice
from .sources import ExternalSource, SerialPortSource, Source, SourceError, check_use, no_uart
from .timeline import Timeline
from .usb import UsbManager

log = logging.getLogger(__name__)

INSTRUMENT_LABELS = {"ppk2": "PPK2", "uart": "UART adapter", "usb": "board USB"}


class CaptureService:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.ring = RingBuffer(cfg.ring_seconds * SAMPLE_RATE_HZ)
        self.timeline = Timeline(self.ring)
        # What's on this bench and its ports: as set in Settings › Instruments (set_instrument), else as .env has them.
        self._setup_file = Path(cfg.data_dir) / "instruments.json"
        self._setup_lock = threading.Lock()
        self.setup: dict[str, dict] = self._load_setup()  # {"ppk2": {"on", "port" (None: .env's)}, …}, the ones that are set
        self._env = {"ppk2": cfg.ppk2_port, "uart": cfg.uart_port, "usb": cfg.usb_port}
        sim = any(p.startswith("sim://") for p in self._env.values())
        self.finder = SimFinder() if sim else Finder(cfg.dev_dir)  # simulated devices: no real port can be picked
        self.sim_ppk2 = SimPPK2Device() if sim else None
        self.on_jobs_changed = lambda: None  # the meter and the power are another's now (sessions.py)
        self._started = False
        # The instruments and the jobs they fill. No PPK2 on this bench: no current meter, and something else powers
        # the board.
        self.ppk2 = self._new_ppk2(cfg.auto_stream, cfg.max_voltage_mv)
        self.meter: Meter = self.ppk2.meter if self.ppk2 else Meter()
        self.power: Power = self.ppk2.power if self.ppk2 else Power(cfg.max_voltage_mv)
        # The serial sources (sources.py), by id. Their uses come from the api (PUT /streams); until it says, the UART
        # is the main log and the board's USB is the console only.
        self.sources: dict[str, Source] = {}
        self.uart = SerialPortSource("uart", "UART", self.port_of("uart"), self.timeline, use="main",
                                     path=lambda p: self.finder.path("uart", p))
        if self.uart.port:  # no UART adapter on this bench: no such source
            self.sources["uart"] = self.uart
        # The board's USB: always there for flashing; a source when it has a port.
        sim_usb = SimUsbDevice() if cfg.usb_port.startswith("sim://") or (sim and not cfg.usb_port) else None
        self.usb = UsbManager(self.port_of("usb"), sim_usb, self.timeline, path=lambda p: self.finder.path("usb", p))
        if self.usb.port:
            self.sources["usb"] = self.usb
        if sim:
            self.finder.there = {"ttyACM0": lambda: self.sim_ppk2.present,
                                 "ttyACM1": lambda: sim_usb is None or sim_usb.present}
        self.streams: dict[str, dict] = {}  # the last uses the api set (PUT /streams), also for sources not here yet
        self._streams_file = Path(cfg.data_dir) / "streams.json"
        self._sources_lock = threading.Lock()
        self._load_streams()
        # The board on the bench (its voltage limit), as the api last said. Kept here too, so a restart of capture
        # alone doesn't drop the limit; the database's (SessionManager._load_board) wins once it can be read.
        self._board_file = Path(cfg.data_dir) / "device.json"
        self.board_pushed = False  # the api said which board is on the bench since this start
        self._load_board()
        self.power.load_kept(Path(cfg.data_dir) / "power.json")

        self.idle = IdlePowerOff(self.power, cfg.idle_power_off_s)
        # Firmware uploads to a sleeping board: wait for its next wake (power-cycle after wake_wait_s), always wait
        # (never power-cycle), or power-cycle right away.
        self.flash_when_asleep = "wait"
        self.flash_wake_wait_s = 90.0

    def set_board(self, board: dict | None, pushed: bool = True) -> None:
        """The board on the bench: its voltage limit. pushed=False: from what was kept or the database."""
        self.power.set_board({k: board[k] for k in ("id", "name", "max_mv")} if board and board.get("max_mv") else None)
        self.board_pushed |= pushed
        self._save_json(self._board_file, self.power.board, "the bench board")

    def _load_board(self) -> None:
        try:
            saved = json.loads(self._board_file.read_text())
        except (OSError, ValueError):
            return
        try:
            self.set_board(saved, pushed=False)
        except (DeviceError, KeyError, TypeError, AttributeError) as e:
            log.warning("saved bench board ignored: %s", e)
            return
        log.info("bench board: %s", saved)

    # serial sources --------------------------------------------------------------------------------------
    @property
    def main_log(self) -> str | None:
        """The id of the source whose use is the main log, or None."""
        return next((sid for sid, s in self.sources.items() if s.use == "main"), None)

    def source(self, sid: str) -> Source:
        s = self.sources.get(sid)
        if s is None:
            raise SourceError(f"no source {sid!r} (sources: {', '.join(self.sources) or 'none'})")
        return s

    def apply_streams(self, streams: dict[str, dict], save: bool = True) -> None:
        """The use (and speed) of every serial source, from the api: {id: {use, baud?, label?}}. Sources it doesn't
        name are off. A module's source ("analyzer:uart0") is made here if it doesn't exist yet; one of ours that
        this bench doesn't have (no UART adapter) is kept for when it does."""
        uses = {sid: check_use((v or {}).get("use", "off")) for sid, v in streams.items()}
        if sum(u == "main" for u in uses.values()) > 1:
            raise SourceError("only one source can be the main log")
        with self._sources_lock:
            for sid, v in streams.items():
                if sid not in self.sources and ":" in sid:
                    self.sources[sid] = ExternalSource(sid, (v or {}).get("label") or sid, self.timeline)
            for sid, src in self.sources.items():
                src.set_use(uses.get(sid, "off"))
                baud = (streams.get(sid) or {}).get("baud")
                if baud and hasattr(src, "baud"):
                    src.set_baud(int(baud))
            self.streams = {sid: dict(v or {}) for sid, v in streams.items()}
        if save:
            self._save_streams()

    def external(self, sid: str, label: str | None = None) -> ExternalSource:
        """A module's source, made on its first lines (its use as the api last said, else off)."""
        with self._sources_lock:
            src = self.sources.get(sid)
            if src is None:
                want = self.streams.get(sid) or {}
                src = self.sources[sid] = ExternalSource(sid, want.get("label") or label or sid, self.timeline,
                                                         want.get("use", "off"))
            elif not isinstance(src, ExternalSource):
                raise SourceError(f"{sid!r} is not a module's source")
            elif label and src.label == sid:  # made by PUT /streams before the module said what it calls it
                src.label = label
            return src

    def _save_streams(self) -> None:
        """Kept in DATA_DIR, so a restart (or a recording resumed after one) has them before the api says again."""
        self._save_json(self._streams_file, self.streams, "the stream uses")

    @staticmethod
    def _save_json(path: Path, value, what: str) -> None:
        if not path.parent.is_dir():
            return
        try:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(value))
            tmp.replace(path)
        except OSError as e:
            log.warning("could not keep %s: %s", what, e)

    def _load_streams(self) -> None:
        try:
            saved = json.loads(self._streams_file.read_text())
        except (OSError, ValueError):
            return
        try:
            self.apply_streams(saved, save=False)
            log.info("stream uses: %s", saved)
        except (SourceError, AttributeError, TypeError) as e:
            log.warning("saved stream uses ignored: %s", e)

    def streams_status(self) -> dict:
        return {sid: s.status() for sid, s in list(self.sources.items())}

    def instruments(self) -> list[dict]:
        """The instruments capture itself knows (the PPK2, the UART adapter, the board's USB), on this bench or not;
        the api adds the modules'. A module's source is the module's, not an instrument of its own."""
        ppk2 = self.ppk2
        return [ppk2.instrument() if ppk2 else no_ppk2(),
                self.uart.instrument() if self.uart.port else no_uart(self.is_on("uart")), self.usb.instrument()]

    # which instruments this bench has, and their ports (Settings › Instruments) ------------------------------
    def is_on(self, id: str) -> bool:
        s = self.setup.get(id)
        return s["on"] if s else bool(self._env[id])

    def port_of(self, id: str) -> str:
        """Its port setting (ports.py); "": not on this bench, or no port picked yet."""
        s = self.setup.get(id)
        if s is None:
            return self._env[id]
        if not s["on"]:
            return ""
        return self._env[id] if s["port"] is None else s["port"]

    def _new_ppk2(self, auto_stream: bool, max_mv: int) -> PPK2 | None:
        port = self.port_of("ppk2")
        return PPK2(port, self.timeline, auto_stream, max_mv, lambda p: self.finder.path("ppk2", p),
                    self.sim_ppk2) if port else None

    def setup_status(self) -> dict:
        """What is set per instrument, the port it means now, and what's plugged in (nothing is opened for it)."""
        out = {}
        for id, env in self._env.items():
            port = self.port_of(id)
            p = self.finder.find(id, port) if port else None
            path = self.finder.path(id, port) if port else None
            out[id] = {"on": self.is_on(id), "set": id in self.setup, "port": (self.setup.get(id) or {}).get("port"),
                       "env": env, "env_there": bool(env) and (env.startswith("sim://") or os.path.exists(env)),
                       "now": self.finder.listed([p])[0] if p else None,
                       # or a path that isn't one of the ports found on USB (a name of the user's own)
                       "there": p is not None or bool(path) and os.path.exists(path)}
        return {"sim": self.finder.sim, "instruments": out, "serial": self.finder.listed(self.finder.serial()),
                "analyzers": self.finder.listed(self.finder.analyzers())}

    def _check_port(self, id: str, port: str | None) -> None:
        if port in (None, "") or (port == AUTO and id in AUTO_KIND):
            return
        if not PORT_ID.match(port):
            raise DeviceError("that's not one of the ports that were found")
        vendor, product = port.split(":")[1:3]
        if known(vendor, product)[0] not in KIND_OF[id]:
            raise DeviceError("that's a PPK2" if id != "ppk2" else "that's not a PPK2")

    def set_instrument(self, id: str, on: bool, port: str | None = None) -> None:
        """Put an instrument on this bench or take it off, with the port it has (None: .env's; "": not picked yet). It
        applies now, and is kept. Not while recording or flashing: the caller makes sure of that (api.py)."""
        if id not in self._env:
            raise DeviceError(f"no instrument {id!r}")
        self._check_port(id, port)
        with self._setup_lock:
            before, was = self.port_of(id), self.setup.get(id)
            new = {"on": bool(on), "port": port}
            self.setup = {**self.setup, id: new}
            after = self.port_of(id)
            try:
                if after != before:
                    self._check_twice(id, after)
                    self._move(id, after)
            except DeviceError:
                self.setup = {k: v for k, v in self.setup.items() if k != id} | ({id: was} if was else {})
                raise
            self._save_json(self._setup_file, self.setup, "the instruments")
        log.info("%s: %s", id, f"on this bench ({after or 'no port picked'})" if on else "not on this bench")

    def _check_twice(self, id: str, port: str) -> None:
        """Two instruments on one port would take it from each other."""
        p = self.finder.find(id, port) if port else None
        for other in self._env:
            o = self.port_of(other)
            if other != id and p and o and not (port == o == "sim://"):
                q = self.finder.find(other, o)
                if q and q.path == p.path:
                    raise DeviceError(f"{p.node} is the port of the {INSTRUMENT_LABELS[other]} already")

    def _move(self, id: str, port: str) -> None:
        if id == "ppk2":
            return self._move_ppk2()
        src = self.uart if id == "uart" else self.usb
        if id == "usb" and port and self.finder.sim and not self.usb.sim:
            raise DeviceError("this bench's PPK2 or UART is simulated and its USB isn't: set the USB port in .env")
        with self._sources_lock:
            src.set_port(port)
            if port:
                if id not in self.sources:  # its use as the api last said; it says again right after
                    use = (self.streams.get(id) or {}).get("use", "off")
                    src.set_use("off" if use == "main" and self.main_log else use)
                self.sources[id] = src
            else:
                self.sources.pop(id, None)

    def _move_ppk2(self) -> None:
        """Another PPK2, or none, or the first. Refused while it powers the board (PPK2.retire)."""
        old, power, meter = self.ppk2, self.power, self.meter
        if old:
            old.retire()
            if self._started:
                old.stop()
        auto, filt, board, keep_file = meter.auto_stream, meter.spike_filter, power.board, power.keep_file
        self.ppk2 = box = self._new_ppk2(auto, power.hard_max_mv)
        new_power = box.power if box else Power(power.hard_max_mv)
        new_power.keep_file = keep_file
        new_power._save(None)  # what the board had belongs to the PPK2 that's gone: never given back
        new_power.board = board
        self.meter, self.power = box.meter if box else Meter(), new_power
        self.meter.auto_stream = auto
        self.meter.set_spike_filter(filt)
        self.idle.power = self.power
        self.on_jobs_changed()
        if box and self._started:
            box.start()

    def _load_setup(self) -> dict[str, dict]:
        try:
            saved = json.loads(self._setup_file.read_text())
            out = {}
            for id, s in saved.items():
                if id not in INSTRUMENT_LABELS:
                    continue
                self._check_port(id, s["port"])
                out[id] = {"on": bool(s["on"]), "port": s["port"]}
            return out
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, KeyError, TypeError, AttributeError, DeviceError) as e:
            log.warning("the saved instruments ignored, .env's are used: %s", e)
            return {}

    def settings(self) -> dict:
        """Settings: the ones that can change while running, then the ones from the environment (.env).
        (min_free_gb and raw_mantissa_bits: the session manager's, see SessionManager.settings.)"""
        return {
            "idle_power_off_s": self.idle.after_s,
            "spike_filter": self.meter.spike_filter,
            "flash_when_asleep": self.flash_when_asleep,
            "flash_wake_wait_s": self.flash_wake_wait_s,
            "auto_stream": self.meter.auto_stream,
            "max_voltage_mv": self.power.hard_max_mv,
            "min_free_gb": self.cfg.min_free_gb,
            "raw_mantissa_bits": self.cfg.raw_mantissa_bits,
            "fixed": {
                "ring_seconds": self.cfg.ring_seconds,
                "ppk2_port": self.port_of("ppk2"),  # "" here and below: not on this bench
                "uart_port": self.port_of("uart"),
                "usb_port": self.port_of("usb"),
            },
        }

    def apply_settings(self, s: dict, startup: bool = False) -> None:
        """Settings from the api: changed in the UI now, or the saved ones when capture starts (startup)."""
        if s.get("max_voltage_mv") is not None:
            self.power.set_hard_max(int(s["max_voltage_mv"]))
        if s.get("auto_stream") is not None:
            self.meter.auto_stream = bool(s["auto_stream"])
            if startup and not self.meter.auto_stream and self.meter.streaming:
                try:  # it may have started before the saved settings were read
                    self.meter.stop_stream()
                except DeviceError:
                    pass
        if s.get("idle_power_off_s") is not None:
            self.idle.after_s = int(s["idle_power_off_s"])
            self.idle.viewer_seen()  # count from now, not from before the change
        if s.get("spike_filter") is not None:
            self.meter.set_spike_filter(bool(s["spike_filter"]))
        if s.get("flash_when_asleep") in ("wait", "always", "cycle"):
            self.flash_when_asleep = s["flash_when_asleep"]
        if s.get("flash_wake_wait_s") is not None:
            self.flash_wake_wait_s = float(s["flash_wake_wait_s"])

    def start(self) -> None:
        self._started = True
        self.timeline.start()
        if self.ppk2:
            self.ppk2.start()
        # always, also without a port (they never open then): the port can be set while running, and the board's USB is
        # there for flashing
        self.uart.start()
        self.usb.start()
        self.idle.start()

    def stop(self) -> None:
        self.idle.stop()
        if self.ppk2:
            self.ppk2.stop()
        self.uart.stop()
        self.usb.stop()
        self.timeline.stop()
