"""Findings: what stands out in a session. The pure parts; main.py reads the sessions and keeps what people write.

The app's own are worked out from the recording each time. They say what was measured, never why:

- **resets**: the unexpected ones (resets.py), together.
- **phase**: the phase that takes the most charge, over the complete wakes.
- **warning**: a warning or error of the main log that came at least OFTEN times, whatever the numbers in it; the MOST most
  frequent ones. `others` counts the rest.
- **sleep**: the sleep current next to the last earlier session of the same controller that also slept (days.py says what
  slept is), from DIFFERENT of it and LEAST_A on. No difference, no finding.

People's own (`own`) are a sentence about a piece of the session. Order: their own first, then as above. Each has a `key`
that says what it is in this session, so a person can hide one; `rule`: the phase it belongs to, or None.
The frontend makes the words (lib/findings.ts).
"""

from __future__ import annotations

import bisect
import hashlib
import re

OFTEN = 3
MOST = 3
DIFFERENT = 0.10
LEAST_A = 1e-6
TEXT_MAX = 500  # of a person's own
SAID_MAX = 300  # of a log message
TIMES_MAX = 500

# A line's level, as the pages read it (format.ts splitLevel): "[W] ..." or "W (123) tag: ..."
_LEVEL = re.compile(r"^(?:\[([WE])\]\s?|([WE]) \(\d+\) )(.*)$", re.S | re.A)
LEVEL_SQL = r"^(\[[WE]\]|[WE] \([0-9]+\) )"  # what PostgreSQL looks for first
# What differs between two times the same message comes (logrows.ts NUM): ids and addresses, else a number
_NUM = re.compile(r"0x[0-9a-f]+|\b[0-9a-f]{2}(?::[0-9a-f]{2}){3,}\b|\b(?=[0-9]*[a-f])(?=[a-f]*[0-9])[0-9a-f]{6,}\b|\d+(?:\.\d+)*",
                  re.I | re.A)


def spans_of(cycles) -> list[tuple[float, float, int, int]]:
    """Every phase in order: (from, to, its rule, its wake)."""
    return [(p.t, p.end_t, p.rule, i) for i, c in enumerate(cycles) for p in c.phases]


def at(spans: list[tuple], t: float) -> tuple | None:
    """The phase going on at a moment."""
    k = bisect.bisect_right(spans, t, key=lambda x: x[0]) - 1
    return spans[k] if k >= 0 and t <= spans[k][1] else None


def mostly(spans: list[tuple], times: list[float]) -> int | None:
    """The phase (its rule) that more than half of these moments are in."""
    n: dict[int, int] = {}
    for t in times:
        if (p := at(spans, t)):
            n[p[2]] = n.get(p[2], 0) + 1
    best = max(n, key=n.get, default=None)
    return best if best is not None and 2 * n[best] > len(times) else None


def phase_of(spans: list[tuple], a: float, b: float) -> int | None:
    """The phase a piece belongs to: one that holds more than half of it. A piece over several wakes belongs to none."""
    if b <= a:
        p = at(spans, a)
        return p[2] if p else None
    k = max(0, bisect.bisect_right(spans, a, key=lambda x: x[0]) - 1)
    while k < len(spans) and spans[k][0] < b:
        if 2 * (min(b, spans[k][1]) - max(a, spans[k][0])) > b - a:
            return spans[k][2]
        k += 1
    return None


def warnings(lines: list[tuple[float, str]], spans: list[tuple]) -> tuple[list[dict], dict]:
    """(the most frequent messages as findings, {messages, times} of the ones that came often enough too). lines: (session
    seconds, text) in order."""
    groups: dict[str, dict] = {}
    for t, text in lines:
        m = _LEVEL.match(text)
        said = m.group(3).strip() if m else ""
        if not said:
            continue
        level, words, nums = m.group(1) or m.group(2), _NUM.split(said), _NUM.findall(said)
        g = groups.setdefault(f"{level}|{'#'.join(words)}", {"level": level, "words": words, "nums": nums, "times": []})
        g["nums"] = [x if x == y else "#" for x, y in zip(g["nums"], nums)]
        g["times"].append(t)
    often = sorted(((k, g) for k, g in groups.items() if len(g["times"]) >= OFTEN), key=lambda x: (-len(x[1]["times"]), x[1]["times"][0]))
    wakes = spans[-1][3] + 1 if spans else 0
    out = []
    for k, g in often[:MOST]:
        said = g["words"][0] + "".join(n + w for n, w in zip(g["nums"], g["words"][1:]))
        seen = {p[3] for t in g["times"] if (p := at(spans, t))}
        out.append({"kind": "warning", "key": f"warning:{hashlib.sha256(k.encode()).hexdigest()[:12]}", "level": g["level"],
                    "message": said if len(said) <= SAID_MAX else said[:SAID_MAX - 1] + "…", "count": len(g["times"]),
                    "in_wakes": len(seen) if wakes else None, "wakes": wakes or None, "rule": mostly(spans, g["times"]),
                    "t": g["times"][0], "end_t": None, "times": g["times"][:TIMES_MAX]})
    return out, {"messages": len(often) - len(out), "times": sum(len(g["times"]) for _, g in often[MOST:])}


def resets(found: list[dict], groups: list[dict], spans: list[tuple]) -> dict | None:
    """The unexpected resets as one finding. Its key has their kinds: a new kind shows up again after it was hidden."""
    if not found:
        return None
    times = [r["t"] for r in found]
    return {"kind": "resets", "key": "resets:" + ",".join(sorted({r["kind"] for r in found})), "count": len(found),
            "groups": [{k: g[k] for k in ("label", "count", "explanation", "panic")} for g in groups],
            # a reset begins a wake: the phase it cut off is the one just before it
            "rule": mostly(spans, [t - 1e-3 for t in times]), "t": times[0], "end_t": None, "times": times[:TIMES_MAX]}


def most_charge(life: dict | None) -> dict | None:
    """The phase that takes the most, from days.life_of: the same share as on the Overview."""
    if not life or len(life["blocks"]) < 2:
        return None
    b = life["blocks"][0]
    return {"kind": "phase", "key": f"phase:{b['phase']}", "rule": b["rule"], "share": life["options"][0]["shares"][str(b["rule"])],
            "charge_c": b["charge_c"], "duration_s": b["duration_s"], "mean_a": b["mean_a"], "in_wakes": b["in_wakes"], "wakes": life["wakes"],
            "t": b["span"][0], "end_t": b["span"][1]}


def slept(life: dict | None) -> dict | None:
    """What there is to compare of a session in which the board slept."""
    if not life or life["sleep_phase"] is None:
        return None
    b = next((b for b in life["blocks"] if b["sleep"]), None)
    return {"sleep_a": life["sleep_a"], "rule": b["rule"], "span": b["span"]} if b else None


def sleep_change(mine: dict, other: dict, session: dict) -> dict | None:
    """The sleep current of this session (slept()) next to an earlier one's; session: {id, name, started_at, voltage_mv}."""
    a, was = mine["sleep_a"], other["sleep_a"]
    if was <= 0 or abs(a - was) < LEAST_A * (1 - 1e-9) or abs(a - was) < DIFFERENT * was * (1 - 1e-9):
        return None
    return {"kind": "sleep", "key": f"sleep:{session['started_at'].timestamp():.3f}", "rule": mine["rule"], "sleep_a": a, "other_a": was,
            "change": a / was - 1, "other": session, "t": mine["span"][0], "end_t": mine["span"][1]}


def own(row: dict, period_s: float, spans: list[tuple]) -> dict:
    """A person's own, from its row."""
    a, b = row["start_idx"] * period_s, row["end_idx"] * period_s
    return {"kind": "own", "key": f"own:{row['id']}", "id": row["id"], "author": row["author"], "text": row["text"], "t": a, "end_t": b,
            "rule": phase_of(spans, a, b), "mean_a": row["data"].get("mean_a"), "charge_c": row["data"].get("charge_c"),
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


def in_order(mine: list[dict], app: list[dict | None], hidden: set[str]) -> tuple[list[dict], list[dict]]:
    """(the shown ones with their number n, the hidden ones)."""
    have = [f for f in app if f]
    shown = [*mine, *(f for f in have if f["key"] not in hidden)]
    return [{"n": i + 1, **f} for i, f in enumerate(shown)], [f for f in have if f["key"] in hidden]
