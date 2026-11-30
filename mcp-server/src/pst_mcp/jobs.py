"""What this bench can do (GET /api/instruments): is there a current meter, and can anything switch the board's power.
The hardware tools that need one only show when there is one, and say why when they're called anyway."""

from __future__ import annotations

import time

from .client import Api, ApiError

CACHE_S = 5.0
POWER_TOOLS = {"dut_power", "power_cycle", "set_voltage"}
METER_TOOLS = {"measuring"}
NO_POWER = ("nothing on this bench can switch or set the board's power: the board is powered over USB or by something "
            "else. Ask the user to switch, unplug or reset it by hand")
NO_METER = "there is no current meter on this bench"
NO_RECORDING = (f"{NO_METER}, and recording without one isn't possible yet. The serial logs and bus messages can be read "
                "live: live_status, live_window")


def provided(instruments: list[dict], kind: str) -> list[dict]:
    """The signals of a kind the instruments on this bench provide."""
    return [p for i in instruments if i.get("on_bench") for p in i.get("provides") or [] if p.get("kind") == kind]


class Jobs:
    def __init__(self, api: Api):
        self.api = api
        self._cached: tuple[float, list[dict] | None] | None = None

    async def _list(self) -> list[dict] | None:
        """The instruments (cached briefly), or None while the api can't say."""
        now = time.monotonic()
        if self._cached is None or now - self._cached[0] > CACHE_S:
            try:
                got = await self.api.get("/api/instruments")
            except ApiError:
                got = None
            self._cached = (now, got)
        return self._cached[1]

    async def can_power(self) -> bool:
        got = await self._list()
        return got is None or any(p.get("can_switch") for p in provided(got, "power"))

    async def metered(self) -> bool:
        got = await self._list()
        return got is None or bool(provided(got, "current"))

    async def hidden(self) -> set[str]:
        """The hardware tools this bench has no use for."""
        return (set() if await self.can_power() else POWER_TOOLS) | (set() if await self.metered() else METER_TOOLS)

    async def why_not(self, tool: str) -> str | None:
        if tool in POWER_TOOLS and not await self.can_power():
            return NO_POWER
        if tool in METER_TOOLS and not await self.metered():
            return NO_METER
        if tool in ("start_recording", "save_live_range") and not await self.metered():
            return NO_RECORDING
        return None
