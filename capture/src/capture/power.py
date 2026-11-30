"""What powers the board: the job, and the rules that keep the board safe. `Power` itself is a bench where something
else does (USB, a battery, a lab supply): nothing here can switch it. A driver (PPK2Power) can.

The voltage limit and the board on the bench belong to the job, whatever fills it.
"""

from __future__ import annotations

import logging
import threading
import time

from .instruments import DeviceError
from .ppk2 import VDD_MAX_MV, VDD_MIN_MV

log = logging.getLogger(__name__)

NO_POWER = "nothing on this bench can switch or set the board's power"


class Power:
    """Something else powers the board."""

    by = "other"  # what powers it: "ppk2" | "other"
    can_switch = False
    can_set = False
    connected = False  # what powers it answers (there's nothing to ask when something else does)

    def __init__(self, hard_max_mv: int):
        self.hard_max_mv = hard_max_mv  # the tracker's voltage limit (a setting; never above VDD_MAX_MV)
        self.board: dict | None = None  # the board on the bench: {"id", "name", "max_mv"} (its voltage limit)
        self.on: bool | None = None  # unknown until we set it
        self.changed: dict | None = None  # last change: {"on", "by": user|agent|session|idle|limit|flash, "at": unix time}
        self.voltage_mv: int | None = None
        self.voltage_from: str | None = None  # "set": by us; "reported": what the instrument says it has

    @property
    def source_on(self) -> bool:
        """It drives the board at a voltage (PPK2: source mode), as opposed to only passing a supply through."""
        return False

    # the voltage limit -----------------------------------------------------------------------------------
    @property
    def max_mv(self) -> int:
        """Highest voltage allowed now: the board's limit, never above the tracker's limit."""
        dev = (self.board or {}).get("max_mv")
        return min(self.hard_max_mv, dev) if dev else self.hard_max_mv

    def check_mv(self, mv: int) -> None:
        if not VDD_MIN_MV <= mv <= self.max_mv:
            who = f"the limit of {self.board['name']}" if self.board and self.max_mv < self.hard_max_mv else "the tracker's limit"
            raise DeviceError(f"voltage must be {VDD_MIN_MV}-{self.max_mv} mV ({who})")

    def set_board(self, board: dict | None) -> None:
        """A board (and so a voltage limit) was picked. If it is powered above the new limit, it goes off."""
        self.board = board
        self._enforce_limit()

    def set_hard_max(self, mv: int) -> None:
        """The tracker's own voltage limit changed (Settings). If the board is powered above it, it goes off."""
        if not VDD_MIN_MV <= mv <= VDD_MAX_MV:
            raise DeviceError(f"the limit must be {VDD_MIN_MV}-{VDD_MAX_MV} mV")
        self.hard_max_mv = int(mv)
        self._enforce_limit()

    def _enforce_limit(self) -> None:
        if self.on and self.voltage_mv is not None and self.voltage_mv > self.max_mv:
            log.warning("Board at %d mV is above the new limit (%d mV): switching it off", self.voltage_mv, self.max_mv)
            try:
                self.switch(False, by="limit")
            except DeviceError:
                pass

    # commands --------------------------------------------------------------------------------------------
    def set_voltage(self, mv: int) -> None:
        """Set the output voltage (and drive the board: source mode). Doesn't switch it on."""
        raise DeviceError(NO_POWER)

    def adjust_voltage(self, mv: int) -> None:
        """Change the output voltage while it's on, without switching off (battery emulation)."""
        raise DeviceError(NO_POWER)

    def adopt(self, mv: int, on: bool) -> None:
        """Take over a state the instrument already has (after a restart) without sending commands to it."""
        raise DeviceError(NO_POWER)

    def switch(self, on: bool, by: str = "user") -> None:
        raise DeviceError(NO_POWER)

    def status(self) -> dict:
        return {
            "by": self.by,
            "can_switch": self.can_switch,
            "can_set": self.can_set,
            "connected": self.connected,
            "on": self.on,
            "changed": self.changed,
            "voltage_mv": self.voltage_mv,
            "voltage_from": self.voltage_from,
            "max_mv": self.max_mv,  # effective: the board's limit, capped by the tracker's limit
            "hard_max_mv": self.hard_max_mv,
            "board": self.board,
            "mode": None,  # PPK2: source | ampere
        }


class IdlePowerOff:
    """Switches the board off when nothing records and no browser has looked for `after_s` seconds, so a forgotten
    board doesn't keep running and opening the app never finds it powered without a deliberate action."""

    CHECK_S = 10.0

    def __init__(self, power: Power, after_s: int):
        self.power = power
        self.after_s = after_s
        self.busy = lambda: False  # set to "a session is recording" once sessions exist
        self._last_viewer = time.monotonic()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="idle-power-off", daemon=True)

    def viewer_seen(self) -> None:
        self._last_viewer = time.monotonic()

    def remaining_s(self) -> float | None:
        """Seconds until the board is switched off, or None if it won't be (disabled, nothing here can switch it, off
        already, recording)."""
        p = self.power
        if self.after_s <= 0 or not p.can_switch or p.on is False or not p.connected or self.busy():
            return None
        return max(0.0, self.after_s - (time.monotonic() - self._last_viewer))

    def start(self) -> None:
        self._thread.start()  # always: the time can be changed while running (0 = never)

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self.CHECK_S):
            if self.remaining_s() != 0.0:
                continue
            try:
                self.power.switch(False, by="idle")
                log.info("Board switched off: nothing recording and no viewer for %d s", self.after_s)
            except DeviceError as e:
                log.warning("idle power-off failed: %s", e)

    def status(self) -> dict:
        return {"after_s": self.after_s, "in_s": self.remaining_s()}
