"""The instruments on the bench and what each announces (hardware -> signals -> uses, jobs on the bench).

Every instrument gives one entry (`entry`): what it is, whether it's on this bench, how it's doing, and the signals it
`provides`: [{kind, id, label, …}], kind one of PROVIDE_KINDS. Modules (modules/<name>/) announce theirs the same way,
in their manifest; GET /api/instruments (api) lists them together with the ones here.

Jobs on the bench, filled by what is provided: the current meter (one or none: meter.py), the power (one, or something
else powers the board: power.py), the logs and buses (sources.py, modules) and the timeline (timeline.py: the meter's
samples, else the PC's clock).
"""

from __future__ import annotations

PROVIDE_KINDS = ("serial", "bus", "pins", "current", "voltage", "power")  # power also says: can_switch, can_set

# How an instrument is doing. `detail` says it in a few words ("100 kS/s", "offline").
OK = "ok"  # working
IDLE = "idle"  # there, nothing going on
FAILING = "failing"  # set up for this bench, and not working: the only one that is shown in red
NONE = "none"  # not on this bench


class DeviceError(RuntimeError):
    pass


NO_PORT = "no port picked"


def entry(id: str, label: str, port: str, provides: list[dict], state: str = NONE, detail: str = "not on this bench",
          error: str | None = None, on: bool | None = None) -> dict:
    """One instrument. No port: it isn't on this bench (turned off in Settings › Instruments, or PPK2_PORT=, UART_PORT=,
    USB_PORT= in .env), and `provides` is what it would give. on, without a port: which port it has isn't picked yet."""
    if not port:
        return {"id": id, "label": label, "module": None, "on_bench": bool(on), "state": IDLE if on else NONE,
                "detail": NO_PORT if on else "not on this bench", "error": None, "port": None, "provides": provides}
    return {"id": id, "label": label, "module": None, "on_bench": True, "state": state, "detail": detail,
            "error": error, "port": port, "provides": provides}
