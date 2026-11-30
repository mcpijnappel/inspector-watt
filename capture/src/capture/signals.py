"""What a recording stores, fixed at its start (sessions.signals): a list of {kind, id, label}, as the instruments announce
what they provide (instruments.py). kind: current (id: the meter), voltage (a module's reading), serial (a log: its
source's id), bus ("analyzer:i2c": what a module decodes; the api names these, capture knows nothing of modules).

A recording without current is one like any other, with the parts it has: no samples, summaries, raw files or wakes; its
charge is empty (NULL), never 0.
"""

from __future__ import annotations

from .sources import STORED_USES, Source


def current_signal(meter) -> dict:
    return {"kind": "current", "id": meter.id, "label": meter.label}


def log_signals(sources: dict[str, Source]) -> list[dict]:
    """The logs stored with a recording, the main log first."""
    got = sorted((s for s in list(sources.values()) if s.use in STORED_USES), key=lambda s: s.use != "main")
    return [{"kind": "serial", "id": s.id, "label": s.label} for s in got]


def has_current(signals: list[dict] | None) -> bool:
    """None: a recording from before recordings said what they store, so with current."""
    return signals is None or any(s.get("kind") == "current" for s in signals)
