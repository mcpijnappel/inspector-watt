"""What a recording stored (sessions.signals, migration 021): [{kind, id, label}], fixed at its start by capture (its
signals.py). kind: current, voltage, serial (a log), bus.

A session without current is one like any other with the parts it has: its charge, averages and battery life are empty
(None), never 0, and its phases and cycles come from the log alone.
"""

from __future__ import annotations

CURRENT = [{"kind": "current"}]  # as SQL's jsonb: signals @> CURRENT


def has_current(s: dict) -> bool:
    """A session (row) recorded current. One that doesn't say comes from before signals: it did."""
    got = s.get("signals")
    return got is None or any(x.get("kind") == "current" for x in got)


def words(signals: list[dict] | None) -> list[str]:
    """In a few words, for people and agents: ["current", "2 logs", "I2C"]."""
    out = [k for k in ("current", "voltage") if any(x["kind"] == k for x in signals or [])]
    logs = sum(x["kind"] == "serial" for x in signals or [])
    if logs:
        out.append("log" if logs == 1 else f"{logs} logs")
    return out + [x["label"] for x in signals or [] if x["kind"] == "bus"]
