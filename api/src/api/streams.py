"""What every serial stream is for (hardware -> signals -> uses; capture's sources.py has the model).

resolve_streams() is the one place that decides it: {source id: {use, baud?}}. Today it comes from the settings key
`streams` (changed through PUT /api/streams) and the board on the bench (its UART speed). Later a project or its
controller decides, and only this function changes. The api pushes the result to capture (PUT /streams) whenever
it may change: the board on the bench, the board's settings, the streams setting.
"""

from __future__ import annotations

USES = ("main", "extra", "bus", "off")
DEFAULT = {"uart": {"use": "main"}, "usb": {"use": "off"}}  # the UART adapter is the log; the board's USB the console
SOURCE_ID = r"^[a-z0-9_-]+(:[a-z0-9_-]+)?$"  # "uart", "usb", a module's "analyzer:uart0"


class StreamsError(ValueError):
    pass


def check_streams(streams: dict) -> dict:
    """The setting as saved: {id: {use}}, each use known, at most one main log."""
    out = {}
    for sid, v in streams.items():
        use = (v or {}).get("use") if isinstance(v, dict) else None
        if use not in USES:
            raise StreamsError(f"{sid}: use must be one of {', '.join(USES)}")
        out[sid] = {"use": use}
    mains = [sid for sid, v in out.items() if v["use"] == "main"]
    if len(mains) > 1:
        raise StreamsError(f"only one main log ({', '.join(mains)})")
    return out


def resolve_streams(saved: dict | None, device: dict | None) -> dict:
    """{source id: {use, baud?}}: the defaults, then the saved setting, then the board's UART speed. A saved main log
    makes a default one an extra log (still stored), unless the setting names it too."""
    saved = saved or {}
    out = {sid: dict(v) for sid, v in DEFAULT.items()}
    if any(v["use"] == "main" for v in saved.values()):
        for sid, v in out.items():
            if v["use"] == "main" and sid not in saved:
                v["use"] = "extra"
    for sid, v in saved.items():
        out[sid] = {"use": v["use"]}
    if device and device.get("uart_baud"):
        out.setdefault("uart", {"use": "off"})["baud"] = int(device["uart_baud"])
    return out
