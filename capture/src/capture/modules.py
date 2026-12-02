"""Events from modules (modules/<name>/, e.g. the logic analyzer's decoded bus transactions).

A module sends its events with the computer's clock time (unix seconds): it runs in its own container on the same
machine, so that's the same clock. Here they get the index on the timeline every chart and recording uses
(timeline.py). During a recording they're stored with it (events.module = "analyzer:1"); the latest ones are also kept in
memory for the Live page, recording or not. Lines a module decodes (a UART on one of the analyzer's pins) are a
serial source instead (sources.ExternalSource, POST /modules/lines). Both are placed with the same Timeline.stamp as
the UART's own lines. An item whose time can't be placed (timeline.placeable) is left out, and the rest kept.
"""

from __future__ import annotations

import threading
from collections import deque

from . import storable
from .timeline import placeable, unplaced

LIVE_KEEP = 5000  # module events kept in memory for Live
BUS_KINDS = ("i2c", "spi", "uart")  # events that are decoded messages: a table of their own (bus_messages)


def is_bus_message(ev: dict) -> bool:
    """A decoded message, as a recording stores it (not a stretch that was decoded: bus_window)."""
    return bool(ev.get("module")) and ev["kind"] in BUS_KINDS


class ModuleEvents:
    def __init__(self, timeline, sessions=None):
        self.timeline = timeline  # Timeline: a moment -> stream index
        self.sessions = sessions  # SessionManager or None (no database)
        self._live: deque[dict] = deque(maxlen=LIVE_KEEP)
        self._seq = 0
        self._lock = threading.Lock()

    def index_at_wall(self, t: float) -> int:
        """Stream index of a unix time (on this machine's clock)."""
        return self.timeline.stamp(wall=t)

    def add(self, module: str, items: list[dict], to_live: bool = True, record: bool = True) -> dict:
        """items: [{kind, t, end_t?, data?}] -> stored in the running recording (if any; record) and kept for Live
        (to_live). The analyzer's live decoding is Live only; what it decodes for a recording goes only into the
        recording while live decoding fills the Live list (else both would show it twice). skipped: the items left out,
        at a time that can't be placed (said in capture's log)."""
        live = recorded = skipped = 0
        bad = None
        for it in items:
            times = [it["t"]] if it.get("end_t") is None else [it["t"], it["end_t"]]
            wrong = [t for t in times if not placeable(t)]
            if wrong:
                skipped, bad = skipped + 1, wrong[0]
                continue
            start = self.index_at_wall(it["t"])
            end = self.index_at_wall(it["end_t"]) if it.get("end_t") is not None else None
            data = storable.data(it.get("data") or {})
            if to_live:
                with self._lock:
                    self._seq += 1
                    self._live.append({"seq": self._seq, "module": module, "kind": it["kind"], "start_idx": start,
                                       "end_idx": end, "data": data})
                live += 1
            if record and self.sessions and self.sessions.note_event(it["kind"], start, end, module=module, **data):
                recorded += 1
        unplaced.note(module, "events left out", skipped, bad)
        return {"live": live, "recorded": recorded, "skipped": skipped}

    def live(self, after_seq: int = 0, module: str | None = None, since_idx: int | None = None, limit: int = 2000) -> list[dict]:
        with self._lock:
            out = [e for e in self._live if e["seq"] > after_seq and (module is None or e["module"].split(":")[0] == module)
                   and (since_idx is None or (e["end_idx"] or e["start_idx"]) >= since_idx)]
        return out[-limit:]
