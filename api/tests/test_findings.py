"""Findings (findings.py): what the app finds in a session by itself, and what people write. The pure parts, then the
routes on a real database (TEST_DATABASE_URL, like test_scratch.py)."""

from datetime import datetime, timedelta, timezone

import pytest

from api import days, findings, main, resets
from api.phases import compile_wake, find_cycles
from test_days import RULES, forget, record, views  # noqa: F401 (fixture)
from test_no_current import LOG, UART, add_session, node  # noqa: F401 (fixture)
from test_scratch import api, db_url, pytestmark as needs_db, sql  # noqa: F401 (fixtures)

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def spans(wakes=4, every=60.0):
    """Boot for a second, upload for two, then sleep."""
    lines = [x for k in range(wakes) for x in ((every * k, "boot"), (every * k + 1, "upload"), (every * k + 3, "sleep"))]
    return findings.spans_of(find_cycles(lines, RULES, every * wakes, compile_wake(None)))


@pytest.fixture(autouse=True)
def forget_facts():
    main._facts.clear()
    main._failed.clear()
    main._phase_cache.clear()
    main._reset_cache.clear()


def test_where_a_piece_belongs():
    s = spans()
    assert findings.phase_of(s, 1.2, 2.8) == 1 and findings.phase_of(s, 61.1, 61.2) == 1
    assert findings.phase_of(s, 0.5, 2.5) == 1  # most of it
    assert findings.phase_of(s, 0, 240) is None and findings.phase_of(s, 30, 150) is None  # over several wakes
    assert findings.phase_of(s, 2, 2) == 1 and findings.phase_of([], 1, 2) is None and findings.phase_of(s, 500, 501) is None
    assert findings.mostly(s, [1.5, 61.5, 130]) == 1 and findings.mostly(s, [1.5, 130]) is None and findings.mostly(s, []) is None


def test_warnings_that_come_often():
    say = {"[W] retry 3 of 5": 1.1, "[E] no answer from 0x44": 1.2, "W (1234) wifi: slow": 1.3, "[E] bus stuck": 1.4, "[I] fine": 1.5, "[W]": 1.6}
    lines = sorted((60 * k + at, text.replace("3 of", f"{k} of").replace("1234", str(1234 + k))) for k in range(4) for text, at in say.items()
                   if not (k == 3 and "answer" in text or k > 1 and "stuck" in text))
    got, others = findings.warnings(lines, spans())
    assert [(f["message"], f["level"], f["count"], f["in_wakes"], f["wakes"], f["rule"]) for f in got] == [
        ("retry # of 5", "W", 4, 4, 4, 1), ("wifi: slow", "W", 4, 4, 4, 1), ("no answer from 0x44", "E", 3, 3, 4, 1)]  # twice is not often
    assert others == {"messages": 0, "times": 0}
    assert got[0]["t"] == 1.1 and got[0]["times"] == [1.1, 61.1, 121.1, 181.1] and len({f["key"] for f in got}) == 3
    # the same message has the same key in another session, also with other numbers; as an error it's another one
    again, _ = findings.warnings([(t, f"[W] retry {t} of 9") for t in range(3)], [])
    assert again[0]["key"] == got[0]["key"] and again[0]["in_wakes"] is None and again[0]["rule"] is None
    assert findings.warnings([(t, f"[E] retry {t} of 9") for t in range(3)], [])[0][0]["key"] != got[0]["key"]
    # at most three; the rest is counted
    many = [(t, f"[E] {w}") for t in range(5) for w in ("a", "b", "c", "d", "e")]
    got, others = findings.warnings(many, [])
    assert [f["message"] for f in got] == ["a", "b", "c"] and others == {"messages": 2, "times": 10}
    long, _ = findings.warnings([(t, "[E] " + "x" * 2000) for t in range(900)], [])
    assert len(long[0]["message"]) == findings.SAID_MAX and len(long[0]["times"]) == findings.TIMES_MAX and long[0]["count"] == 900


def test_resets_are_one_finding():
    lines = [(1.5, "busy"), (2.0, "rst:0xf (BROWNOUT_RST)"), (61.9, "Rebooting..."), (62.0, "rst:0xc (RTC_SW_CPU_RST)")]
    found = resets.find_resets(lines, [])
    f = findings.resets(found, resets.group(found), spans())
    assert (f["key"], f["count"], f["t"], f["times"], f["rule"]) == ("resets:brownout,software", 2, 2.0, [2.0, 62.0], 1)
    assert [(g["label"], g["count"]) for g in f["groups"]] == [("brownout", 1), ("software reset", 1)]
    assert findings.resets([], [], []) is None


def test_the_phase_that_takes_the_most():
    life = days.life_of(views([(300, True)] * 4), RULES)
    f = findings.most_charge(life)
    assert (f["key"], f["rule"], f["wakes"], f["in_wakes"]) == ("phase:Upload", 1, 4, 4)
    assert f["share"] == pytest.approx(0.2 / (0.2 + 0.02 + 297 * 10e-6)) and f["charge_c"] == pytest.approx(0.2)
    assert f["end_t"] - f["t"] == pytest.approx(2)
    assert findings.most_charge(None) is None and findings.most_charge({**life, "blocks": life["blocks"][:1]}) is None


@pytest.mark.parametrize("now, was, change", [(8e-6, 20e-6, -0.6), (22e-6, 20e-6, 0.1), (21.9e-6, 20e-6, None), (20e-6, 20e-6, None),
                                              (1.5e-6, 1e-6, None), (2e-6, 1e-6, 1.0), (1e-6, 0.0, None)])
def test_sleep_next_to_an_earlier_session(now, was, change):
    f = findings.sleep_change({"sleep_a": now, "rule": 2, "span": [3, 60]}, {"sleep_a": was}, {"id": 1, "name": "a", "started_at": T0})
    assert (f and f["change"]) == (change and pytest.approx(change))
    assert not f or (f["key"], f["rule"], f["t"], f["end_t"]) == (f"sleep:{T0.timestamp():.3f}", 2, 3, 60)


def test_order_and_hidden():
    a, b = {"key": "a"}, {"key": "b"}
    shown, hidden = findings.in_order([{"key": "own:1"}], [None, a, b], {"a", "gone"})
    assert shown == [{"n": 1, "key": "own:1"}, {"n": 2, "key": "b"}] and hidden == [a]


# on a database ------------------------------------------------------------------------------------------------
NIGHT = [(60 * k + t, x) for k in range(4) for t, x in ((0, "rst:0x5 (SLEEP_WAKEUP)"), (0.5, f"[W] try {k}"), (1, "Going to deep sleep"))]


def kinds(r):
    return [f["kind"] for f in r["findings"]]


def later(url, sid, hours):
    for t, c in (("sessions", "started_at"), ("log_lines", "ts"), ("events", "ts"), ("rollup_10ms", "ts")):
        sql(url, f"UPDATE {t} SET {c} = {c} + %s WHERE {'id' if t == 'sessions' else 'session_id'} = %s", (timedelta(hours=hours), sid))
    sql(url, "CALL refresh_continuous_aggregate('rollup_1s', NULL, NULL)")


@needs_db
def test_what_the_app_finds_and_what_people_add(node):  # noqa: F811
    c, _cap, url, proj = node
    first = record(url, proj, NIGHT, rest=20e-6, name="first")
    sid = record(url, proj, NIGHT, rest=10e-6, name="second")
    later(url, sid, 5)
    at = f"/api/sessions/{sid}/findings"
    got = c.get(at).json()
    assert kinds(got) == ["phase", "warning", "sleep"] and (got["wakes"], got["rules"], got["hidden"]) == (3, True, [])
    phase, warning, sleep = got["findings"]
    assert phase["rule"] == 0 and 0.9 < phase["share"] < 1 and phase["wakes"] == 3
    assert (warning["message"], warning["count"], warning["in_wakes"], warning["wakes"], warning["rule"]) == ("try #", 4, 4, 4, 0)
    assert sleep["other"]["id"] == first and sleep["change"] == pytest.approx(-0.5, abs=0.01)
    assert kinds(c.get(f"/api/sessions/{first}/findings").json()) == ["phase", "warning"]  # nothing before it

    # a person's own: first, with what was measured there, in the phase it's about
    r = c.post(at, json={"text": "  Something \n odd ", "start_s": 60.2, "end_s": 60.8})
    assert r.status_code == 200, r.text
    own = r.json()["findings"][0]
    assert (own["text"], own["kind"], own["author"], own["n"], own["rule"]) == ("Something odd", "own", "person", 1, 0)
    assert own["t"] == pytest.approx(60.2) and own["mean_a"] == pytest.approx(0.02, rel=0.01) and r.json()["id"] == own["id"]
    got = c.patch(f"{at}/{own['id']}", json={"text": "Sleeps", "start_s": 70, "end_s": 80}).json()["findings"][0]
    assert (got["text"], got["rule"], got["id"]) == ("Sleeps", 2, own["id"]) and got["mean_a"] == pytest.approx(10e-6, rel=0.01)
    assert c.patch(f"{at}/{own['id']}", json={"text": "Still"}).json()["findings"][0]["t"] == 70

    # what isn't right is refused
    for body in ({"text": " ", "start_s": 1, "end_s": 2}, {"text": "x" * 501, "start_s": 1, "end_s": 2}, {"text": "a", "start_s": -1, "end_s": 2}):
        assert c.post(at, json=body).status_code == 422, body
    assert c.post(at, json={"text": "a", "start_s": 900, "end_s": 950}).status_code == 400
    assert c.patch(f"{at}/{own['id']}", json={"start_s": 3}).status_code == 422
    assert c.patch(f"/api/sessions/{first}/findings/{own['id']}", json={"text": "a"}).status_code == 404  # another session's
    assert c.delete(f"/api/sessions/{first}/findings/{own['id']}").status_code == 404
    mcp = {"x-pst-client": "mcp"}
    assert [c.post(at, json={"text": "a", "start_s": 1, "end_s": 2}, headers=mcp).status_code, c.delete(f"{at}/{own['id']}", headers=mcp).status_code,
            c.put(f"{at}/hidden", json={"key": phase["key"]}, headers=mcp).status_code, c.get(at, headers=mcp).status_code] == [403, 403, 403, 200]

    # hiding: only the app's, only here, and back again
    assert c.put(f"{at}/hidden", json={"key": own["key"]}).status_code == 404
    for _ in range(2):
        got = c.put(f"{at}/hidden", json={"key": phase["key"]}).json()
    assert kinds(got) == ["own", "warning", "sleep"] and [f["kind"] for f in got["hidden"]] == ["phase"]
    assert kinds(c.get(f"/api/sessions/{first}/findings").json()) == ["phase", "warning"]
    row = c.get(f"/api/projects/{proj[0]}/overview").json()["controllers"][0]["session"]
    assert row["id"] == sid and [(f["n"], f["kind"], f["rule"]) for f in row["findings"]] == [(1, "own", 2), (2, "warning", 0), (3, "sleep", 2)]
    assert all("times" not in f for f in row["findings"])
    assert {s["id"]: s["finding"]["kind"] for s in c.get("/api/sessions").json()} == {sid: "own", first: "phase"}
    got = c.delete(f"{at}/{own['id']}").json()
    assert kinds(got) == ["warning", "sleep"]
    assert {s["id"]: s["finding"]["kind"] for s in c.get("/api/sessions").json()} == {sid: "warning", first: "phase"}
    c.put(f"{at}/hidden", json={"key": warning["key"]})
    assert {s["id"]: s["finding"]["kind"] for s in c.get("/api/sessions").json()} == {sid: "sleep", first: "phase"}
    assert kinds(c.put(f"{at}/hidden", json={"key": phase["key"], "hidden": False}).json()) == ["phase", "sleep"]

    # the earlier session goes: nothing to compare with; and its own findings go with it
    c.post(f"/api/sessions/{first}/findings", json={"text": "gone soon", "start_s": 1, "end_s": 2})
    assert c.delete(f"/api/sessions/{first}").status_code == 200
    assert kinds(c.get(at).json()) == ["phase"] and not sql(url, "SELECT 1 FROM findings WHERE session_id = %s", (first,))


@needs_db
def test_moved_to_another_board_and_other_rules(node):  # noqa: F811
    """A person's own stay with the session; the app's follow the rules and the board it has now."""
    c, _cap, url, proj = node
    record(url, proj, NIGHT, rest=20e-6)
    sid = record(url, proj, NIGHT, rest=10e-6)
    later(url, sid, 5)
    at = f"/api/sessions/{sid}/findings"
    c.post(at, json={"text": "mine", "start_s": 60.2, "end_s": 60.8})
    other = c.post("/api/projects", json={"name": "Other"}).json()
    assert c.post(f"/api/sessions/{sid}/move", json={"project_id": other["id"]}).status_code == 200
    c.put(f"/api/profiles/{other['profile_id']}", json={"rules": [], "types": []})
    got = c.get(at).json()
    assert kinds(got) == ["own", "warning"] and got["findings"][0]["rule"] is None and got["findings"][1]["wakes"] is None
    assert (got["rules"], got["wakes"]) == (False, 0)


@needs_db
def test_without_current_and_while_it_records(node):  # noqa: F811
    c, _cap, url, proj = node
    sid = add_session(url, proj, None, [UART], sorted(LOG), 330.0)
    at = f"/api/sessions/{sid}/findings"
    got = c.get(at).json()
    assert kinds(got) == ["resets"] and got["findings"][0]["count"] == 1 and got["wakes"] == 0
    own = c.post(at, json={"text": "no current here", "start_s": 10, "end_s": 12}).json()["findings"][0]
    assert own["mean_a"] is None and own["charge_c"] is None
    empty = add_session(url, proj, None, [UART], [], 30.0)
    assert c.get(f"/api/sessions/{empty}/findings").json()["findings"] == []
    c.delete(f"/api/sessions/{sid}")

    run = record(url, proj, NIGHT)
    sql(url, "UPDATE sessions SET status = 'running' WHERE id = %s", (run,))
    at = f"/api/sessions/{run}/findings"
    got = c.get(at).json()
    assert kinds(got) == ["phase", "warning"] and got["findings"][0]["wakes"] == 3
    assert not main._facts.keys() & {k for k in main._facts if k[0] == run}  # not kept: it grows
    assert {s["id"]: s["finding"] for s in c.get("/api/sessions").json()}[run] is None
    assert kinds(c.post(at, json={"text": "now", "start_s": 1, "end_s": 2}).json()) == ["own", "phase", "warning"]
    assert {s["id"]: s["finding"] for s in c.get("/api/sessions").json()}[run]["text"] == "now"


@needs_db
def test_the_list_works_them_out_on_its_own(node):  # noqa: F811
    import time
    c, _cap, url, proj = node
    sid = record(url, proj, NIGHT)
    assert c.get("/api/sessions").json()[0]["finding"] is None  # it doesn't wait
    for _ in range(100):
        if (f := c.get("/api/sessions").json()[0]["finding"]):
            break
        time.sleep(0.05)
    assert f["kind"] == "phase" and f["n"] == 1 and "times" not in f
    assert c.get(f"/api/sessions/{sid}").status_code == 200
