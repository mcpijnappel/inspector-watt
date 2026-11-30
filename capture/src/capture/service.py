"""The bench as capture has it: its instruments and the jobs they fill (instruments.py): the current meter, the power,
the serial sources, and the timeline everything is placed on."""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

from .config import Config
from .instruments import DeviceError
from .meter import Meter
from .power import IdlePowerOff, Power
from .ppk2 import SAMPLE_RATE_HZ
from .ppk2box import PPK2, no_ppk2
from .ringbuffer import RingBuffer
from .sim import SimUartSerial, SimUsbDevice
from .sources import READ_TIMEOUT_S, ExternalSource, SerialPortSource, Source, SourceError, check_use, no_uart
from .timeline import Timeline
from .usb import UsbManager

log = logging.getLogger(__name__)


class CaptureService:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.ring = RingBuffer(cfg.ring_seconds * SAMPLE_RATE_HZ)
        self.timeline = Timeline(self.ring)
        # The instruments and the jobs they fill. No PPK2 on this bench (PPK2_PORT empty): no current meter, and
        # something else powers the board.
        self.ppk2 = PPK2(cfg.ppk2_port, self.timeline, cfg.auto_stream, cfg.max_voltage_mv) if cfg.ppk2_port else None
        self.meter: Meter = self.ppk2.meter if self.ppk2 else Meter()
        self.power: Power = self.ppk2.power if self.ppk2 else Power(cfg.max_voltage_mv)
        # The serial sources (sources.py), by id. Their uses come from the api (PUT /streams); until it says, the UART
        # is the main log and the board's USB is the console only.
        self.sources: dict[str, Source] = {}
        if cfg.uart_port:  # no UART adapter on this bench: no such source
            sim = cfg.uart_port.startswith("sim://")
            self.sources["uart"] = SerialPortSource(
                "uart", "UART", cfg.uart_port, self.timeline, use="main",
                opener=(lambda baud: SimUartSerial(baud, timeout=READ_TIMEOUT_S)) if sim else None)
        # The board's USB: always there for flashing; a source when it has a port.
        self.usb = UsbManager(cfg.usb_port, SimUsbDevice() if cfg.usb_port.startswith("sim://") else None, self.timeline)
        if cfg.usb_port:
            self.sources["usb"] = self.usb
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
        uart = self.sources.get("uart")
        return [self.ppk2.instrument() if self.ppk2 else no_ppk2(), uart.instrument() if uart else no_uart(),
                self.usb.instrument()]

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
                "ppk2_port": self.cfg.ppk2_port,  # "" here and below: not on this bench
                "uart_port": self.cfg.uart_port,
                "usb_port": self.cfg.usb_port,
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
        self.timeline.start()
        if self.ppk2:
            self.ppk2.start()
        for src in list(self.sources.values()):
            src.start()
        if self.usb.id not in self.sources:
            self.usb.start()  # no port: still there for flashing (it never opens)
        self.idle.start()

    def stop(self) -> None:
        self.idle.stop()
        if self.ppk2:
            self.ppk2.stop()
        for src in list(self.sources.values()):
            src.stop()
        if self.usb.id not in self.sources:
            self.usb.stop()
        self.timeline.stop()
