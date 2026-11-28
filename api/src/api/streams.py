"""What every serial stream is for (hardware -> signals -> uses; capture's sources.py has the model).

resolve_streams() is the one place that decides it: {source id: {use, baud?}}. Today it comes from the settings key
`streams` (changed through PUT /api/streams: a use and, for a UART, optionally its speed) and the board on the bench
(its UART speed). Later a project or its controller decides, and only this function changes. The api pushes the
result to capture (PUT /streams) whenever it may change: the board on the bench, the board's settings, the streams
setting. A module asks for its own sources' (GET /api/modules/<name>/streams): the analyzer's UART pin decodes at
that speed, and posts lines or bus frames by that use.
"""

from __future__ import annotations

USES = ("main", "extra", "bus", "off")
DEFAULT = {"uart": {"use": "main"}, "usb": {"use": "off"}}  # the UART adapter is the log; the board's USB the console
SOURCE_ID = r"^[a-z0-9_-]+(:[a-z0-9_-]+)?$"  # "uart", "usb", a module's "analyzer:uart0"
BAUD_RANGE = (300, 12_000_000)


class StreamsError(ValueError):
    pass


def check_streams(streams: dict) -> dict:
    """The setting as saved: {id: {use, baud?}}, each use known, a speed in range, at most one main log."""
    out = {}
    for sid, v in streams.items():
        use = (v or {}).get("use") if isinstance(v, dict) else None
        if use not in USES:
            raise StreamsError(f"{sid}: use must be one of {', '.join(USES)}")
        out[sid] = {"use": use}
        baud = v.get("baud")
        if baud is not None:
            if isinstance(baud, bool) or not isinstance(baud, int) or not BAUD_RANGE[0] <= baud <= BAUD_RANGE[1]:
                raise StreamsError(f"{sid}: baud must be a whole number from {BAUD_RANGE[0]} to {BAUD_RANGE[1]}")
            out[sid]["baud"] = baud
    mains = [sid for sid, v in out.items() if v["use"] == "main"]
    if len(mains) > 1:
        raise StreamsError(f"only one main log ({', '.join(mains)})")
    return out


def resolve_streams(saved: dict | None, device: dict | None) -> dict:
    """{source id: {use, baud?}}: the defaults, then the saved setting, then the board's UART speed. A saved main log
    makes a default one an extra log (still stored), unless the setting names it too.

    Speeds: one in the setting wins. Else the board's UART speed goes to the UART adapter, and to a module's source
    used as a log (main / extra): that's the board's TX on an analyzer pin, the same line. A bus (a GPS, …) is
    another device: its speed is set in the setting (else the module's default)."""
    saved = saved or {}
    out = {sid: dict(v) for sid, v in DEFAULT.items()}
    if any(v["use"] == "main" for v in saved.values()):
        for sid, v in out.items():
            if v["use"] == "main" and sid not in saved:
                v["use"] = "extra"
    for sid, v in saved.items():
        out[sid] = {"use": v["use"], **({"baud": int(v["baud"])} if v.get("baud") else {})}
    board = int(device["uart_baud"]) if device and device.get("uart_baud") else None
    if board:
        out.setdefault("uart", {"use": "off"})
        for sid, v in out.items():
            if "baud" not in v and (sid == "uart" or (":" in sid and v["use"] in ("main", "extra"))):
                v["baud"] = board
    return out


def module_streams(resolved: dict, module: str) -> dict:
    """A module's own sources from resolve_streams(): {"uart0": {use, baud?}} for "<module>:uart0"."""
    prefix = f"{module}:"
    return {sid[len(prefix):]: v for sid, v in resolved.items() if sid.startswith(prefix)}
