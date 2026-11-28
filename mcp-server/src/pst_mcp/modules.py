"""Which optional modules the tracker has (GET /api/modules): the sensor library's tools only show with a module
that decodes buses (one whose manifest provides a bus, like the logic analyzer). Its data stays in the api either
way."""

from __future__ import annotations

import time

from .client import Api, ApiError

CACHE_S = 5.0


def decodes_buses(m: dict) -> bool:
    """An installed module whose manifest provides a bus (I2C, SPI, …)."""
    return bool(m.get("installed")) and any(
        p.get("kind") == "bus" for p in ((m.get("module") or {}).get("provides") or []) if isinstance(p, dict))


class Modules:
    def __init__(self, api: Api):
        self.api = api
        self._cached: tuple[float, bool] | None = None

    async def bus_decoding(self) -> bool:
        """Is a bus-decoding module installed (cached briefly; unreachable api = no)."""
        now = time.monotonic()
        if self._cached is None or now - self._cached[0] > CACHE_S:
            try:
                mods = await self.api.get("/api/modules")
                on = any(decodes_buses(m) for m in mods)
            except ApiError:
                on = False
            self._cached = (now, on)
        return self._cached[1]
