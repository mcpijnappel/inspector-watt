"""Guided setup (#104): a revision's steps, done from the data or a mark, and a new revision's steps from what changed."""

import pytest
from pydantic import ValidationError

from api import guide as g

P = {"name": "Garden node", "wake_threshold_ua": 5000}


def view(guide=None, sensors=(), **kw):
    args = dict(project=P, revision={"id": 7, "name": "Rev A", "sensors": list(sensors), "guide": guide or {}},
                controllers=[], battery=None, clashes=0, rails=0, power_warnings=0, uses=0, pin_warnings=0,
                log_baud=115200, main_log=None, rules=0, own_rules=False, sessions=0)
    args.update(kw)
    return g.view(**args)


def states(v):
    return {s["id"]: s["state"] for s in v["steps"]}


def test_a_new_project_has_everything_open_but_the_project():
    v = view()
    assert v["kind"] == "project" and v["asked"] and v["total"] == 9
    assert states(v) == {"project": "done", **{s: "open" for s in g.STEPS[1:]}}
    assert v["done"] == 1 and v["open"] == 8
    lines = {s["id"]: s["missing"] for s in v["steps"]}
    assert lines["board"] == "no board, so nothing goes on the bench"
    assert lines["phases"] == "no phase rules, so no phases or cycle times"
    assert v["steps"][0]["summary"] == "Garden node · awake above 5 mA"


def test_steps_done_from_the_data():
    c6 = {"name": "C6 #1", "type": "XIAO ESP32-C6", "firmware": {"version": "1.2.0", "at": "x"}}
    v = view(sensors=[{"id": "s1"}, {"id": "s2"}], controllers=[c6], battery={"name": "LiPo", "capacity_mah": 500},
             rails=1, uses=7, rules=5, sessions=3)
    assert {k for k, s in states(v).items() if s == "done"} == set(g.STEPS) - {"logs"}
    s = {x["id"]: x["summary"] for x in v["steps"]}
    assert s["board"] == "C6 #1 · XIAO ESP32-C6 · LiPo 500 mAh"
    assert (s["sensors"], s["power"], s["pins"], s["phases"]) == ("2 parts", "1 rail · no warnings", "7 uses", "5 rules")
    assert s["upload"] == "C6 #1: 1.2.0" and s["bench"] == "3 sessions"
    assert g.battery_text({"name": "2× AA 2500", "capacity_mah": 2500.0}) == "2× AA 2500"
    assert view(main_log="analyzer:uart0")["steps"][5]["summary"] == "115200 baud · main log: analyzer UART0"
    assert g.source_text("uart") == "UART adapter"


def test_a_board_without_a_battery_needs_done():
    v = view(controllers=[{"name": "C6", "type": "C6", "firmware": None}])
    b = v["steps"][1]
    assert (b["state"], b["missing"], b["summary"]) == ("open", "no battery set, so no battery life", "C6")
    assert view(guide={"marks": {"board": "done"}}, controllers=[{"name": "C6", "type": "C6", "firmware": None}])["steps"][1]["state"] == "done"
    # Done alone doesn't make a board
    assert view(guide={"marks": {"board": "done"}})["steps"][1]["state"] == "open"


def test_warnings_keep_a_step_open_even_after_done():
    v = view(guide={"marks": {"power": "done", "pins": "done"}}, sensors=[{"id": "s1"}], power_warnings=2, uses=3,
             pin_warnings=1, clashes=1)
    st = {s["id"]: s for s in v["steps"]}
    assert (st["power"]["state"], st["power"]["missing"]) == ("open", "2 voltage warnings")
    assert (st["pins"]["state"], st["pins"]["missing"]) == ("open", "1 pin warning")
    assert (st["sensors"]["state"], st["sensors"]["missing"]) == ("open", "1 address clash")


def test_skipped_steps_are_grey_and_not_open():
    v = view(guide={"marks": {"logs": "skipped", "upload": "done"}})
    assert states(v)["logs"] == "skipped" and states(v)["upload"] == "done"
    assert v["open"] == 6
    # data beats a skip
    assert states(view(guide={"marks": {"bench": "skipped"}}, sessions=1))["bench"] == "done"


def test_a_new_revisions_steps_follow_what_changed():
    v = view(guide={"changes": []})
    assert v["kind"] == "revision" and not v["asked"] and v["steps"] == [] and v["open"] == 1
    v = view(guide={"changes": ["sensors", "firmware"], "asked": True})
    assert [s["id"] for s in v["steps"]] == ["sensors", "power", "logs", "upload"]
    assert v["asked"] and v["total"] == 4
    assert [s["id"] for s in view(guide={"changes": ["board", "power"], "asked": True})["steps"]] == ["board", "power", "pins"]


def test_what_a_new_revision_ticked_stays_open_until_done():
    """Its data is copied from the revision before, so it can't say a step is done: each ticked one opens in turn."""
    data = dict(sensors=[{"id": "s1"}], controllers=[{"name": "C6", "type": "C6", "firmware": None}],
                battery={"name": "LiPo", "capacity_mah": 500}, uses=7)
    ticked = {"changes": ["board", "sensors"], "asked": True}
    v = view(guide=ticked, **data)
    assert states(v) == {"board": "open", "sensors": "open", "power": "open", "pins": "open"} and v["open"] == 4
    assert v["steps"][0]["missing"] == "board and battery not gone through yet"
    v = view(guide={**ticked, "marks": {"board": "done", "sensors": "skipped", "pins": "done"}}, **data)
    assert states(v) == {"board": "done", "sensors": "skipped", "power": "open", "pins": "done"}
    # a warning says so, also after Done
    v = view(guide={**ticked, "marks": {"pins": "done"}}, pin_warnings=1, **data)
    assert v["steps"][3]["state"] == "open" and v["steps"][3]["missing"] == "1 pin warning"
    # the first revision's own data still counts
    assert states(view(**data))["board"] == "done"


def test_merge_marks_hidden_and_changes():
    m = g.merge({}, g.GuideIn(marks={"logs": "done", "project": "skipped"}))
    assert m == {"marks": {"logs": "done"}}
    m = g.merge(m, g.GuideIn(marks={"logs": None, "pins": "skipped"}, hidden=True))
    assert m == {"marks": {"pins": "skipped"}, "hidden": True}
    m = g.merge({"changes": []}, g.GuideIn(changes=["pins", "board"]))
    assert m["changes"] == ["board", "pins"] and m["asked"] is True
    with pytest.raises(ValidationError):
        g.GuideIn(marks={"battery": "done"})
    with pytest.raises(ValidationError):
        g.GuideIn(changes=["colour"])
