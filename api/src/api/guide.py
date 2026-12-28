"""Guided setup of a revision (#104): its steps, how far each is, and what is lost while one is open.

A step counts as done from the data where the data can tell (a controller, parts, a pin map, phase rules, a firmware
upload, a session), else when a person pressed Done in the guide; Skip leaves it grey and not "open". Both marks live
in revisions.guide (migration 027), with `hidden` (the Overview's Setup panel folded to one line) and, for a new
revision, `changes`: what changed against the revision before, which picks the steps its guide walks through.

    revisions.guide = {"marks": {"logs": "done", "upload": "skipped"}, "hidden": false,
                       "changes": ["sensors", "pins"], "asked": true}

A revision made with + New revision starts with {"changes": []} (a revision guide, not asked yet); one without
`changes` (the first revision of a project, or one made before this) gets the project guide: all the steps.
Its data is a copy of the revision before, so there it says nothing: a step that was ticked as changed stays open until
Done (COPIED), and a warning still keeps it open after that.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

STEPS = ("project", "board", "sensors", "power", "pins", "logs", "phases", "upload", "bench")
Step = Literal["project", "board", "sensors", "power", "pins", "logs", "phases", "upload", "bench"]
Change = Literal["board", "sensors", "pins", "power", "firmware"]
# what a ticked change walks through in a revision's guide
CHANGE_STEPS: dict[str, tuple[str, ...]] = {
    "board": ("board", "pins"),
    "sensors": ("sensors", "power"),
    "pins": ("pins",),
    "power": ("board", "power"),
    "firmware": ("logs", "upload"),
}


# the steps whose data a new revision copies, and what the open line says until Done
COPIED = {"board": "board and battery not gone through yet", "sensors": "sensors not gone through yet",
          "power": "power rails not gone through yet", "pins": "pins not gone through yet"}


class GuideIn(BaseModel):
    """A change to a revision's guide: marks set (None takes one off), the Overview panel folded, what changed."""
    model_config = ConfigDict(extra="forbid")
    marks: dict[Step, Literal["done", "skipped"] | None] = Field(default_factory=dict)
    hidden: bool | None = None
    changes: list[Change] | None = Field(default=None, max_length=len(CHANGE_STEPS))


def merge(old: dict | None, body: GuideIn) -> dict:
    """The stored guide with a change applied."""
    g = dict(old or {})
    marks = {**(g.get("marks") or {})}
    for k, v in body.marks.items():
        if k == "project":
            continue  # always done
        if v is None:
            marks.pop(k, None)
        else:
            marks[k] = v
    g["marks"] = marks
    if body.hidden is not None:
        g["hidden"] = body.hidden
    if body.changes is not None:
        g["changes"] = [c for c in CHANGE_STEPS if c in body.changes]
        g["asked"] = True
    return g


def steps_of(guide: dict) -> tuple[str, ...]:
    """The steps a revision's guide walks through: all, or for a new revision those its changes pick."""
    if "changes" not in guide:
        return STEPS
    want = {s for c in guide.get("changes") or [] for s in CHANGE_STEPS.get(c, ())}
    return tuple(s for s in STEPS if s in want)


def n(k: int, word: str, many: str | None = None) -> str:
    return f"{k} {word if k == 1 else many or word + 's'}"


def battery_text(b: dict) -> str:
    """As the frontend says it (battery.ts batteryText): the name, with its size unless the name says it."""
    size = f"{b['capacity_mah']:g}"
    return b["name"] if size in b["name"] else f"{b['name']} {size} mAh"


def source_text(key: str) -> str:
    """A bench input as people name it: uart → UART adapter, analyzer:uart0 → analyzer UART0."""
    kind, _, ch = key.partition(":")
    return {"uart": "UART adapter", "usb": "the board's USB"}.get(kind, f"{kind} {ch.upper()}".strip())


def view(*, project: dict, revision: dict, controllers: list[dict], battery: dict | None, clashes: int,
         rails: int, power_warnings: int, uses: int, pin_warnings: int, log_baud: int, main_log: str | None,
         rules: int, own_rules: bool, sessions: int) -> dict:
    """GET /api/revisions/{id}/guide. controllers: {name, type (a name), firmware}; the counts come from the
    revision's power view, pin map and phase rules (warnings: the ones not marked fine)."""
    guide = revision.get("guide") or {}
    marks = guide.get("marks") or {}
    kind = "revision" if "changes" in guide else "project"
    out = []
    for sid in steps_of(guide):
        done, summary, missing = False, "", None
        if sid == "project":
            done = True
            summary = f"{project['name']} · awake above {project['wake_threshold_ua'] / 1000:g} mA"
        elif sid == "board":
            names = [f"{c['name']} · {c['type']}" if c["type"] != c["name"] else c["name"] for c in controllers]
            summary = " · ".join(names[:2] + ([f"+{len(names) - 2}"] if len(names) > 2 else []))
            if battery:
                summary += f"{' · ' if summary else ''}{battery_text(battery)}"
            if not controllers:
                missing = "no board, so nothing goes on the bench"
            elif not battery:
                missing = "no battery set, so no battery life"
            done = bool(controllers) and (bool(battery) or marks.get(sid) == "done")
        elif sid == "sensors":
            k = len(revision.get("sensors") or [])
            summary = n(k, "part") if k else ""
            if clashes:
                missing = n(clashes, "address clash", "address clashes")
            elif not k:
                missing = "no sensors, so the Bus panel can't name chips"
            done = not clashes and (k > 0 or marks.get(sid) == "done")
        elif sid == "power":
            summary = (n(rails, "rail") + " · " if rails else "") + ("no warnings" if not power_warnings else "")
            summary = summary.rstrip(" ·")
            if power_warnings:
                missing = n(power_warnings, "voltage warning")
            elif not revision.get("sensors") and marks.get(sid) != "done":
                missing = "not looked at: no parts to check yet"
            done = not power_warnings and (bool(revision.get("sensors")) or marks.get(sid) == "done")
        elif sid == "pins":
            summary = n(uses, "use") if uses else ""
            if pin_warnings:
                missing = n(pin_warnings, "pin warning")
            elif not uses:
                missing = "no pin map, so no clip list for the analyzer"
            done = not pin_warnings and (uses > 0 or marks.get(sid) == "done")
        elif sid == "logs":
            summary = f"{log_baud} baud" + (f" · main log: {source_text(main_log)}" if main_log else "")
            done = marks.get(sid) == "done"
            missing = None if done else "not looked at: the project's defaults apply"
        elif sid == "phases":
            summary = (n(rules, "rule") if rules else "") + (" · its own" if own_rules and rules else "")
            done = rules > 0 or marks.get(sid) == "done"
            missing = None if done else "no phase rules, so no phases or cycle times"
        elif sid == "upload":
            seen = [c for c in controllers if c.get("firmware")]
            if seen:
                fw = seen[0]["firmware"]
                summary = f"{seen[0]['name']}: " + (fw.get("version") or fw.get("env") or "firmware seen")
            done = bool(seen) or marks.get(sid) == "done"
            missing = None if done else "no upload seen yet"
        elif sid == "bench":
            summary = n(sessions, "session") if sessions else ""
            done = sessions > 0 or marks.get(sid) == "done"
            missing = None if done else "no session yet, so no numbers"
        if kind == "revision" and sid in COPIED and done and marks.get(sid) != "done":
            done, missing = False, COPIED[sid]
        state = "done" if done else "skipped" if marks.get(sid) == "skipped" else "open"
        out.append({"id": sid, "state": state, "summary": summary, "missing": None if done else missing,
                    "mark": marks.get(sid)})
    asked = kind == "project" or bool(guide.get("asked"))
    return {"revision": {"id": revision["id"], "name": revision["name"]}, "kind": kind, "asked": asked,
            "changes": guide.get("changes") or [], "hidden": bool(guide.get("hidden")), "steps": out,
            "done": sum(s["state"] == "done" for s in out), "open": sum(s["state"] == "open" for s in out) + (not asked),
            "total": len(out)}
