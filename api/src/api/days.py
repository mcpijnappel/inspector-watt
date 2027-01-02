"""Days on a charge, as the Overview opens with them: which session counts, where the charge goes, how long it lasts
when the board wakes less often, and which firmware a session ran. The pure parts; main.py reads the sessions.

- **Which session** (per controller): the one a person pinned (controllers.days_pin, migration 028), else the newest
  finished one with a complete wake in which the board also slept, else the newest with a complete wake (the page says it
  didn't sleep). Without phase rules, or when no session has a complete wake, the newest with current: then the average is
  the whole recording's (`how`: "whole").
- **Slept** (life_of's `sleep_phase` is set): one phase uses far less than the others (REST), and at least half of the
  complete wakes have it. A board that keeps restarting and sleeps once says little about a charge.
- **What if it wakes every …**: what it does while awake stays the same and the sleep gets longer, so only the sleep's charge
  and the time change. The same sums as GET /api/sessions/{id}/battery with sleep_s.
- **Firmware**: the version the log prints at boot, else what the tracker flashed (config.firmware).
"""

from __future__ import annotations

import re

from .phases import mix_current, mix_parts, phase_rows, sleep_rule

# Times a board might wake, for the what-if: each at least STEP times the one before, starting from what was measured.
LADDER_S = (10, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400, 259200, 604800)
STEP = 3
OPTIONS = 2
TRIES = 100  # sessions looked through for one with sleep, newest first; the page says so when there are more
TRIES_PER_VERSION = 50
VERSIONS = 6  # the newest ones
REST = 1 / 3  # asleep: the lowest phase uses at most this much of what the others do on average

# "current firmware version: 1.4.2", "App version:      v1.4.2-dirty", "app: firmware 1.4.2"
_TOKEN = r"v?([\w.+-]*\d[\w.+-]*)"
_NAMED = re.compile(r"\b(?:firmware|fw|app|application)[ _-]*ver(?:sion)?\b\s*(?:is\b)?\s*[:=]?\s*" + _TOKEN, re.I)
_BARE = re.compile(r"\b(?:firmware|fw)\s*[:=]?\s+v?(\d+\.\d+[\w.+-]*)", re.I)
# a version it could have, had or needs, not the one it runs
_OTHER = re.compile(r"\b(?:new|newer|newest|latest|available|previous|old|server|remote|required|minimum|expected|target|"
                    r"upgrad\w*|updat(?:ing|e to)|download\w*|install\w*|bootloader)\b", re.I)
# what PostgreSQL looks for first, so only a few lines of a long log come here
VERSION_SQL = r"\m(firmware|fw|app|application)[ _-]*(ver(sion)?\M|[:=]?\s+v?[0-9]+\.[0-9])"


def log_version(texts) -> str | None:
    """The version these log lines say the board runs. None: no line says, or they disagree (it was updated on the
    way, so its numbers belong to neither)."""
    for rx in (_NAMED, _BARE):
        got = {m.group(1).rstrip(".-+") for t in texts if not _OTHER.search(t) for m in [rx.search(t)] if m}
        if got:
            return got.pop() if len(got) == 1 else None
    return None


def flashed_version(fw: dict | None) -> str | None:
    """What the tracker flashed, in a word: its version, else its git hash."""
    v = ((fw or {}).get("version") or (fw or {}).get("git") or "").strip()
    return re.sub(r"^[vV](?=\d)", "", v) or None


def longer(every_s: float) -> list[int]:
    """The times to try: a few steps up from how often it wakes now."""
    out: list[int] = []
    at = every_s
    for t in LADDER_S:
        if t >= STEP * at * 0.98 and len(out) < OPTIONS:  # 0.98: 5.05 min is "5 min", so 15 min is next
            out.append(t)
            at = t
    return out


def life_of(views: list[dict], rules: list[dict]) -> dict | None:
    """What the complete wakes of a session say: {mean_a, wakes, every_s, wake_c, sleep_phase, sleep_a,
    sleep_wakes, blocks, options}. sleep_wakes: in how many of them it slept; sleep_phase is None when that's under half.
    blocks: the phases that used charge, most first. options: [now, then the what-ifs] with their share per block.
    None without a complete wake (or without current)."""
    usable = [x for x in views[0]["insts"] if x.ok]
    if not usable or not views[0]["charged"]:
        return None
    n = len(rules)
    parts = mix_parts(views)
    rows = phase_rows(usable, n)
    sleep = sleep_rule(views[0], n)
    sleep_a = (rows[sleep]["mean_a"] or 0.0) if sleep >= 0 else 0.0
    mean = mix_current(parts, n, sleep, sleep_a)
    if not mean or mean <= 0:
        return None
    every = sum(r["duration_per_cycle_s"] for r in rows)
    charge = [max(0.0, r["charge_c"]) for r in rows]
    awake = every
    slept_in = 0
    if sleep >= 0:
        # a board that never slept in this recording has a lowest phase too: there's nothing in it to make longer
        awake -= rows[sleep]["duration_per_cycle_s"]
        if awake <= 0 or sleep_a > REST * (sum(charge) - charge[sleep]) / awake:
            sleep = -1
        else:
            slept_in = rows[sleep]["seen"]
            if 2 * slept_in < len(usable):
                sleep = -1
    order = sorted((k for k in range(n) if rows[k]["seen"] and charge[k] > 0), key=lambda k: -charge[k])

    def shares(q: list[float]) -> dict[str, float]:
        total = sum(q)
        return {str(k): q[k] / total for k in order} if total > 0 else {}

    options = [{"every_s": every, "mean_a": mean, "shares": shares(charge)}]
    if sleep >= 0:
        for t in longer(every):
            a = mix_current(parts, n, sleep, sleep_a, t - awake)
            if t > awake and a and a > 0:
                q = list(charge)
                q[sleep] = max(0.0, sleep_a * (t - awake))
                options.append({"every_s": t, "mean_a": a, "shares": shares(q)})
    blocks, n_wakes = [], len(usable)
    for k in order:
        # the piece of line in the block: this phase the time it used closest to its average, measured whole if there is one
        seen = [p for x in usable for p, _ in x.phases if p.rule == k and p.end_t > p.t]
        usual = charge[k] * n_wakes / max(1, rows[k]["seen"])
        p = min(seen, key=lambda p: ((p.coverage or 0.0) < 0.98, abs((p.charge_c or 0.0) - usual)), default=None)
        blocks.append({"rule": k, "phase": rules[k]["name"], "color": rules[k].get("color"), "sleep": k == sleep,
                       "charge_c": rows[k]["charge_c"], "duration_s": rows[k]["duration_s"], "mean_a": rows[k]["mean_a"],
                       "in_wakes": rows[k]["seen"], "span": [p.t, p.end_t] if p else None})
    return {"mean_a": mean, "wakes": len(usable), "every_s": every, "wake_c": sum(x.charge or 0.0 for x in usable) / len(usable),
            "sleep_phase": rules[sleep]["name"] if sleep >= 0 else None, "sleep_a": sleep_a if sleep >= 0 else None,
            "sleep_wakes": slept_in,
            "blocks": blocks, "options": options}


def days(capacity_mah: float | None, mean_a: float | None) -> float | None:
    return capacity_mah / (mean_a * 1000) / 24 if capacity_mah and mean_a and mean_a > 0 else None
