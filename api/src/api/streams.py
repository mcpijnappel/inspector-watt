"""What every serial stream is for (hardware -> signals -> uses; capture's sources.py has the model).

resolve_streams() is the one place that decides it: {source id: {use, baud?}}. It comes from the board on the bench:
the stream uses its project sets, as its revision and controller override them (projects.resolve(): a use and, for a
UART, optionally its speed), and its log speed. The api pushes the result to capture (PUT /streams) whenever it may
change: the board on the bench, or the settings of its project, revision or controller. A module asks for its own
sources' (GET /api/modules/<name>/streams): the analyzer's UART pin decodes at that speed, and posts lines or bus
frames by that use.
"""

from __future__ import annotations

USES = ("main", "extra", "bus", "off")
# Until the project sets uses: the UART adapter is the log, the board's USB the console (default_streams() has the
# benches without an adapter).
DEFAULT = {"uart": {"use": "main"}, "usb": {"use": "off"}}
SOURCE_ID = r"^[a-z0-9_-]+(:[a-z0-9_-]+)?$"  # "uart", "usb", a module's "analyzer:uart0"
BAUD_RANGE = (300, 12_000_000)


class StreamsError(ValueError):
    pass


def check_streams(streams: dict, partial: bool = False) -> dict:
    """The setting as saved: {id: {use, baud?}}, each use known, a speed in range, at most one main log. partial: a
    revision's or controller's overrides, where an entry may change only the speed ({baud}) and keep the use above."""
    out = {}
    for sid, v in streams.items():
        use = v.get("use") if isinstance(v, dict) else None
        if not (partial and isinstance(v, dict) and use is None and v.get("baud") is not None) and use not in USES:
            raise StreamsError(f"{sid}: use must be one of {', '.join(USES)}")
        out[sid] = {"use": use} if use is not None else {}
        baud = v.get("baud")
        if baud is not None:
            if isinstance(baud, bool) or not isinstance(baud, int) or not BAUD_RANGE[0] <= baud <= BAUD_RANGE[1]:
                raise StreamsError(f"{sid}: baud must be a whole number from {BAUD_RANGE[0]} to {BAUD_RANGE[1]}")
            out[sid]["baud"] = baud
    mains = [sid for sid, v in out.items() if v.get("use") == "main"]
    if len(mains) > 1:
        raise StreamsError(f"only one main log ({', '.join(mains)})")
    return out


def default_streams(serial: list[str], metered: bool) -> dict:
    """The uses on a bench with these serial sources, until the project sets its own: the main log is one that's there.
    The UART adapter; without one a module's (the analyzer's UART pin, when it's wired); else the board's USB, but only
    on a bench without a current meter: an open USB keeps the board out of deep sleep, so a measurement would be of
    something else. Else there's none until one is picked."""
    main = next((sid for sid in serial if sid == "uart"), None) or next((sid for sid in serial if ":" in sid), None)
    if main is None and "usb" in serial and not metered:
        main = "usb"
    return {"usb": {"use": "off"}, **({main: {"use": "main"}} if main else {})}


def resolve_streams(saved: dict | None, log_baud: int | None, default: dict | None = None) -> dict:
    """{source id: {use, baud?}}: the defaults (default_streams() of the bench), then the stream uses that are set, then the board's log speed. A main
    log that's set makes a default one an extra log (still stored), unless the uses name it too.

    Speeds: one set with the use wins. Else the board's log speed goes to the UART adapter, and to a module's source
    used as a log (main / extra): that's the board's TX on an analyzer pin, the same line. A bus (a GPS, …) is
    another device: its speed is set with its use (else the module's default)."""
    saved = saved or {}
    out = {sid: dict(v) for sid, v in (DEFAULT if default is None else default).items()}
    if any(v.get("use") == "main" for v in saved.values()):
        for sid, v in out.items():
            if v["use"] == "main" and (saved.get(sid) or {}).get("use") is None:
                v["use"] = "extra"
    for sid, v in saved.items():
        use = v.get("use") or (out.get(sid) or {}).get("use") or "off"  # a speed alone keeps the default use
        out[sid] = {"use": use, **({"baud": int(v["baud"])} if v.get("baud") else {})}
    board = int(log_baud) if log_baud else None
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
