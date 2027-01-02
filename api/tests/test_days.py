"""Days on a charge (days.py): which session counts, each phase's share, the what-if and the firmware versions. The pure
parts, then the routes on a real database (TEST_DATABASE_URL, like test_scratch.py)."""

import asyncio

import pytest

from api import days, main
from api.phases import compile_wake, find_cycles, type_views
from test_no_current import PPK2, UART, add_session, node  # noqa: F401 (fixture)
from test_scratch import api, db_url, pytestmark as needs_db, sql  # noqa: F401 (fixtures)

RULES = [{"name": "Boot", "match": "contains", "pattern": "boot"}, {"name": "Upload", "match": "contains", "pattern": "upload"},
         {"name": "Sleep", "match": "contains", "pattern": "sleep"}]
AMPS = {0: 0.02, 1: 0.1, 2: 10e-6}


def views(wakes, types=()):
    """Wakes as (every s, uploads): 1 s of boot, 2 s of upload if it does, then sleep."""
    lines, t = [], 0.0
    for every, up in wakes:
        lines += [(t, "boot"), *([(t + 1, "upload")] if up else []), (t + (3 if up else 1), "sleep")]
        t += every
    got = find_cycles([*lines, (t, "boot")], RULES, t + 1, compile_wake(None))
    for c in got:
        for p in c.phases:
            p.coverage, p.mean_a, p.charge_c = 1.0, AMPS[p.rule], AMPS[p.rule] * (p.end_t - p.t)
    return type_views(got, RULES, list(types))


@pytest.mark.parametrize("lines, version", [
    (["[I] current firmware version: 1.4.2"], "1.4.2"),
    (["I (330) app_init: App version:      v1.4.2-dirty", "I (335) app_init: Compile time: 12:00"], "1.4.2-dirty"),
    (["app: firmware 1.4.2"], "1.4.2"),
    (["Updater ready. Current FW Version: 1.4.2, Device Type: node"], "1.4.2"),
    (["current firmware version: sim-1.0"], "sim-1.0"),
    (["firmware version: 1.4.2", "new firmware version available: 1.5.0", "Latest firmware version: 1.5.0"], "1.4.2"),
    (["firmware version: 1.4.2", "firmware version: 1.5.0"], None),  # updated on the way: the numbers are of both
    (["FW Update: Firmware is up to date.", "ESP-IDF: v5.1", "wifi firmware loaded"], None),
    (["bootloader: app version 1"], None),
    ([], None),
])
def test_the_version_a_log_says(lines, version):
    assert days.log_version(lines) == version


def test_what_the_tracker_flashed():
    assert days.flashed_version({"version": "v1.4.2", "git": "abc1234"}) == "1.4.2"
    assert days.flashed_version({"version": None, "git": "abc1234"}) == "abc1234"
    assert days.flashed_version({"version": None, "git": None}) is None and days.flashed_version(None) is None


def test_the_times_to_try():
    assert days.longer(300) == [900, 3600]
    assert days.longer(303) == [900, 3600]  # a little over 5 min is 5 min
    assert days.longer(10) == [30, 120]
    assert days.longer(86400) == [259200]
    assert days.longer(604800) == []


def test_what_the_wakes_say():
    got = days.life_of(views([(300, True)] * 4), RULES)
    q = {"1": 0.2, "0": 0.02, "2": 297 * 10e-6}
    total = sum(q.values())
    assert (got["wakes"], got["every_s"], got["sleep_phase"]) == (4, pytest.approx(300), "Sleep")
    assert got["mean_a"] == pytest.approx(total / 300) and got["wake_c"] == pytest.approx(total)
    assert [(b["phase"], b["sleep"]) for b in got["blocks"]] == [("Upload", False), ("Boot", False), ("Sleep", True)]
    assert got["options"][0]["shares"] == {k: pytest.approx(v / total) for k, v in q.items()}
    # less often: awake as before, more sleep; the shares and the average are of the same sums
    assert [o["every_s"] for o in got["options"][1:]] == [900, 3600]
    o = got["options"][1]
    total = 0.22 + 897 * 10e-6
    assert o["mean_a"] == pytest.approx(total / 900) and o["shares"]["1"] == pytest.approx(0.2 / total)
    assert sum(o["shares"].values()) == pytest.approx(1)
    assert days.days(2000, 808e-6) == pytest.approx(103.1, abs=0.1) and days.days(None, 1e-3) is None


def test_a_phase_that_is_not_in_every_wake():
    types = [{"name": "Upload wake", "begin": "Boot", "must": ["Upload"]}, {"name": "Short", "begin": "Boot", "must_not": ["Upload"]}]
    got = days.life_of(views([(60, False), (60, False), (60, True), (60, False)], types), RULES)
    up = got["blocks"][0]
    assert (up["phase"], up["in_wakes"]) == ("Upload", 1) and up["span"] == [121, 123]
    assert up["charge_c"] == pytest.approx(0.2 / 4)  # per wake, over all of them
    assert got["wakes"] == 4 and got["options"][1]["every_s"] == 300


def test_a_board_that_never_slept():
    """Its quietest phase isn't sleep: no what-if, and no sleep current."""
    got = find_cycles([(0.0, "boot"), (5.0, "sleep"), (60.0, "boot")], RULES, 61.0, compile_wake(None))
    for c in got:
        for p in c.phases:
            p.mean_a = 0.055 if p.rule == 0 else 0.033
            p.coverage, p.charge_c = 1.0, p.mean_a * (p.end_t - p.t)
    s = days.life_of(type_views(got, RULES, []), RULES)
    assert (s["sleep_phase"], s["sleep_a"], len(s["options"]), any(b["sleep"] for b in s["blocks"])) == (None, None, 1, False)
    assert s["sleep_wakes"] == 0
    assert s["mean_a"] == pytest.approx((0.055 * 5 + 0.033 * 55) / 60)


@pytest.mark.parametrize("asleep, slept", [(1, False), (2, True), (4, True)])
def test_a_board_that_mostly_restarts(asleep, slept):
    """Sleep in under half of the wakes doesn't make it a session with sleep."""
    lines = [x for k in range(4) for x in [(60.0 * k, "boot"), *([(60.0 * k + 5, "sleep")] if k < asleep else [(60.0 * k + 5, "upload")])]]
    got = find_cycles([*lines, (240.0, "boot")], RULES, 241.0, compile_wake(None))
    for c in got:
        for p in c.phases:
            p.coverage, p.mean_a, p.charge_c = 1.0, AMPS[p.rule], AMPS[p.rule] * (p.end_t - p.t)
    s = days.life_of(type_views(got, RULES, []), RULES)
    assert (s["wakes"], s["sleep_wakes"], s["sleep_phase"]) == (4, asleep, "Sleep" if slept else None)
    assert (len(s["options"]) > 1) is slept


def test_nothing_to_say():
    assert days.life_of(views([]), RULES) is None  # no wake ended
    got = find_cycles([(0.0, "boot"), (60.0, "boot")], RULES, 61.0, compile_wake(None))
    assert days.life_of(type_views(got, RULES, [], charged=False), RULES) is None
    for c in got:
        for p in c.phases:
            p.coverage, p.charge_c, p.mean_a = 1.0, 0.6, 0.01
    only = days.life_of(type_views(got, RULES, []), RULES)
    assert len(only["options"]) == 1 and len(only["blocks"]) == 1  # one phase: no sleep to make longer


@pytest.fixture(autouse=True)
def forget():
    """Every test has a database of its own, with the same numbers and times."""
    main._versions.clear()
    main._lives.clear()


def test_two_calls_at_once_work_a_session_out_once(monkeypatch):
    s = {"id": 1, "started_at": 0, "n_samples": 1, "signals": None}
    done = []

    async def profile(*_):
        return {"id": 1, "updated_at": 0, "rules": RULES, "types": []}

    async def work(*_):
        await asyncio.sleep(0.01)
        done.append(1)
        if len(done) == 1:
            raise RuntimeError("the database is away")
        return {"wakes": 3}

    monkeypatch.setattr(main, "session_profile", profile)
    monkeypatch.setattr(main, "read_life", work)

    async def go():
        # it goes wrong: for both, and the next one tries again
        got = await asyncio.gather(main.session_life(s), main.session_life(s), return_exceptions=True)
        assert [str(e) for e in got] == ["the database is away"] * 2 and len(done) == 1
        # one call is broken off: the other still gets the answer
        first, second = asyncio.create_task(main.session_life(s)), asyncio.create_task(main.session_life(s))
        await asyncio.sleep(0.005)
        first.cancel()
        assert await second == {"wakes": 3} and len(done) == 2
        assert await main.session_life(s) == {"wakes": 3} and len(done) == 2 and not main._working

    asyncio.run(go())


NIGHT = [(60 * k + t, x) for k in range(4) for t, x in ((0, "rst:0x5 (SLEEP_WAKEUP)"), (1, "Going to deep sleep"))]


AWAKE = 0.015  # what it uses when it doesn't sleep


def record(url, proj, lines=NIGHT, amps=0.02, rest=10e-6, **kw):
    """A finished recording of four wakes a minute apart: `amps` for a second, then `rest` (AWAKE: it never sleeps)."""
    sid = add_session(url, proj, "soak", [PPK2, UART], lines, 200.0, charge_c=0.1, measured_s=200.0, **kw)
    sql(url, "INSERT INTO rollup_10ms (session_id, ts, i_min, i_max, i_sum, n, logic) SELECT %s, '2026-11-30T10:00:00Z'::timestamptz "
             "+ make_interval(secs => k * 0.01), 0, 0.1, CASE WHEN k %% 6000 < 100 THEN %s ELSE %s END, 1000, 0 FROM generate_series(0, 19999) k",
        (sid, amps * 1000, rest * 1000))
    sql(url, "CALL refresh_continuous_aggregate('rollup_1s', NULL, NULL)")
    return sid


@needs_db
def test_which_session_counts_and_the_pin(node):  # noqa: F811
    c, _cap, url, proj = node
    pid, _rid, cid = proj
    row = lambda: c.get(f"/api/projects/{pid}/overview?capacity_mah=1000").json()["controllers"][0]  # noqa: E731
    pin = lambda sid, **kw: c.put(f"/api/projects/{pid}/controllers/{cid}/days-session", json={"session_id": sid}, **kw)  # noqa: E731
    a = record(url, proj, name="night")
    got = row()
    s = got["session"]
    assert (s["id"], s["how"], s["wakes"], s["pinned"], got["newer"]) == (a, "wakes", 3, False, None)
    mean = (0.02 + 59 * 10e-6) / 60
    assert s["avg_a"] == pytest.approx(mean, rel=1e-3) and s["battery_days"] == pytest.approx(1000 / (mean * 1000) / 24, rel=1e-3)
    assert [o["every_s"] for o in s["options"]] == [pytest.approx(60), 300, 900] and s["options"][1]["days"] > 4 * s["battery_days"]
    assert [b["phase"] for b in s["blocks"]] == ["Boot", "Sleep"]
    # the same numbers as the session's own Battery life panel
    bat = c.get(f"/api/sessions/{a}/battery?capacity_mah=1000&sleep_s=299").json()
    assert bat["measured"]["days"] == pytest.approx(s["battery_days"]) and bat["what_if"]["days"] == pytest.approx(s["options"][1]["days"])

    # a later one without a complete wake, and one still recording, don't take over
    b = add_session(url, proj, "soak", [PPK2, UART], NIGHT[:2], 30.0, charge_c=0.1, measured_s=30.0, name="short")
    got = row()
    assert (got["session"]["id"], got["newer"]["id"], got["newer"]["why"]) == (a, b, "no_wake")
    sql(url, "UPDATE sessions SET status = 'running' WHERE id = %s", (b,))
    assert (row()["session"]["id"], row()["newer"]["why"], pin(b).status_code) == (a, "running", 409)
    sql(url, "UPDATE sessions SET status = 'stopped', started_at = '2026-11-30T12:00:00Z' WHERE id = %s", (b,))

    # pinned: that one, whatever comes after it, and even without a complete wake
    assert pin(b).json() == {"session_id": b}
    s = row()["session"]
    assert (s["id"], s["pinned"], s["how"], s["wakes"], s["options"]) == (b, True, "whole", None, [])
    assert s["avg_a"] == pytest.approx(0.1 / 30)
    sql(url, "UPDATE sessions SET controller_id = NULL WHERE id = %s", (b,))  # moved away: the pin lapses
    assert (row()["session"]["id"], row()["session"]["pinned"]) == (a, False)
    sql(url, "UPDATE sessions SET controller_id = %s WHERE id = %s", (cid, b))
    assert row()["session"]["id"] == b
    assert pin(None).json() == {"session_id": None} and row()["session"]["id"] == a
    usb = add_session(url, proj, None, [UART], NIGHT, 200.0, name="on USB")
    assert pin(usb).status_code == 422 and pin(99999).status_code == 404
    assert row()["newer"]["why"] == "no_current"
    assert pin(a, headers={"x-pst-client": "mcp"}).status_code == 403
    assert c.put(f"/api/projects/{pid}/controllers/99999/days-session", json={"session_id": None}).status_code == 404


@needs_db
def test_a_session_without_sleep_counts_only_when_there_is_no_other(node):  # noqa: F811
    c, _cap, url, proj = node
    pid, _rid, cid = proj
    row = lambda: c.get(f"/api/projects/{pid}/overview?capacity_mah=1000").json()["controllers"][0]  # noqa: E731
    pin = lambda sid: c.put(f"/api/projects/{pid}/controllers/{cid}/days-session", json={"session_id": sid})  # noqa: E731
    first = record(url, proj, rest=AWAKE, name="awake")
    s = row()["session"]
    assert (s["id"], s["how"], s["slept"], s["sleep_wakes"], s["wakes"], s["sleep_a"]) == (first, "wakes", False, 0, 3, None)
    assert s["avg_a"] == pytest.approx((0.02 + 59 * AWAKE) / 60, rel=1e-3) and len(s["options"]) == 1
    # only sessions without sleep: the newest
    awake = record(url, proj, rest=AWAKE, name="awake again")
    got = row()
    assert (got["session"]["id"], got["newer"], got["session"]["looked"]) == (awake, None, None)
    # one with sleep: that one, also with a newer one without, and the page can say why not the newest
    sql(url, "UPDATE sessions SET started_at = started_at + interval '1 day' WHERE id = %s", (awake,))
    night = record(url, proj, name="night")
    newest = record(url, proj, rest=AWAKE, name="check")
    got = row()
    assert (got["session"]["id"], got["session"]["slept"], got["session"]["sleep_wakes"]) == (night, True, 3)
    assert {k: got["newer"][k] for k in ("id", "why", "wakes", "sleep_wakes")} == {"id": newest, "why": "no_sleep", "wakes": 3, "sleep_wakes": 0}
    # pinned: that one, asleep or not
    sql(url, "UPDATE sessions SET started_at = started_at + interval '2 days' WHERE id = %s", (newest,))
    pin(awake)
    got = row()
    assert (got["session"]["id"], got["session"]["pinned"], got["session"]["slept"], got["newer"]["why"]) == (awake, True, False, "pinned")
    pin(None)
    assert row()["session"]["id"] == night


@needs_db
def test_it_says_when_not_all_sessions_were_looked_through(node, monkeypatch):  # noqa: F811
    c, _cap, url, proj = node
    row = lambda: c.get(f"/api/projects/{proj[0]}/overview").json()["controllers"][0]["session"]  # noqa: E731
    night = record(url, proj)
    record(url, proj, rest=AWAKE)
    last = record(url, proj, rest=AWAKE)
    monkeypatch.setattr(days, "TRIES", 2)
    assert (row()["id"], row()["looked"]) == (last, 2)
    monkeypatch.setattr(days, "TRIES", 3)
    assert (row()["id"], row()["looked"]) == (night, None)


@needs_db
def test_a_firmware_version_that_never_slept(node):  # noqa: F811
    c, _cap, url, proj = node
    versions = lambda: c.get(f"/api/projects/{proj[0]}/controllers/{proj[2]}/firmware?capacity_mah=1000").json()["versions"]  # noqa: E731
    says = lambda v: [*NIGHT, (0.5, f"App version: {v}")]  # noqa: E731
    old = record(url, proj, says("1.0"))
    first = record(url, proj, says("1.1"), rest=AWAKE)
    new = record(url, proj, says("1.1"), rest=AWAKE)
    what = lambda: [(v["version"], v["session"]["id"], v["slept"], v["sleep_wakes"], v["current"]) for v in versions()]  # noqa: E731
    assert what() == [("1.0", old, True, 3, True), ("1.1", new, False, 0, False)]
    # within a version the one with sleep counts too, and the headline moves to it
    later = record(url, proj, says("1.1"), amps=0.03)
    record(url, proj, says("1.1"), rest=AWAKE)
    assert what() == [("1.0", old, True, 3, False), ("1.1", later, True, 3, True)]
    assert c.get(f"/api/projects/{proj[0]}/overview").json()["controllers"][0]["session"]["id"] == later
    # a pinned one without sleep stands for its version, and says so
    sql(url, "UPDATE sessions SET started_at = started_at + interval '1 day' WHERE id = %s", (first,))
    c.put(f"/api/projects/{proj[0]}/controllers/{proj[2]}/days-session", json={"session_id": first})
    assert what() == [("1.0", old, True, 3, False), ("1.1", first, False, 0, True)]


@needs_db
def test_a_project_says_how_many_sessions_can_count(node):  # noqa: F811
    """The page keeps room for the headline by it, before the overview answers."""
    c, _cap, url, proj = node
    ctl = lambda: c.get(f"/api/projects/{proj[0]}").json()["revisions"][0]["controllers"][0]  # noqa: E731
    counts = lambda: c.get(f"/api/projects/{proj[0]}/overview").json()["controllers"][0]["session"] is not None  # noqa: E731
    assert (ctl()["sessions"], ctl()["measured"], counts()) == (0, 0, False)
    add_session(url, proj, None, [UART], NIGHT, 200.0, name="on USB")
    now = add_session(url, proj, "soak", [PPK2, UART], NIGHT, 200.0, charge_c=0.1, measured_s=200.0)
    sql(url, "UPDATE sessions SET status = 'running' WHERE id = %s", (now,))
    assert (ctl()["sessions"], ctl()["measured"], counts()) == (2, 0, False)
    sql(url, "UPDATE sessions SET status = 'stopped' WHERE id = %s", (now,))
    assert (ctl()["sessions"], ctl()["measured"], counts()) == (2, 1, True)


@needs_db
def test_without_rules_the_whole_recording_counts(node):  # noqa: F811
    c, _cap, url, proj = node
    record(url, proj)
    rules = c.get(f"/api/projects/{proj[0]}").json()["profile_id"]
    c.put(f"/api/profiles/{rules}", json={"rules": [], "types": []})
    s = c.get(f"/api/projects/{proj[0]}/overview").json()["controllers"][0]["session"]
    assert (s["how"], s["profile"], s["blocks"], s["battery_days"]) == ("whole", None, [], None)
    assert s["avg_a"] == pytest.approx(0.1 / 200)


@needs_db
def test_battery_life_per_firmware(node):  # noqa: F811
    c, _cap, url, proj = node
    fw = lambda q="": c.get(f"/api/projects/{proj[0]}/controllers/{proj[2]}/firmware{q}").json()  # noqa: E731
    assert fw() == {"capacity_mah": None, "versions": [], "unknown": 0}
    says = lambda v: [*NIGHT, (0.5, f"App version: {v}")]  # noqa: E731
    old = record(url, proj, says("1.0"), amps=0.1)
    record(url, proj)  # no version anywhere
    flashed = record(url, proj, amps=0.05, config={"firmware": {"version": "1.1", "git": None}})
    first = record(url, proj, says("1.2"), config={"firmware": {"version": "1.1"}})  # the log counts first
    last = record(url, proj, says("1.2"), amps=0.01)
    short = add_session(url, proj, "soak", [PPK2, UART], [(0.1, "App version: 1.3")], 5.0, charge_c=0.1, measured_s=5.0)
    got = fw("?capacity_mah=1000")
    assert got["unknown"] == 1
    assert [(v["version"], v["session"] and v["session"]["id"], v["wakes"], v["current"], v["sessions"]) for v in got["versions"]] == [
        ("1.0", old, 3, False, 1), ("1.1", flashed, 3, False, 1), ("1.2", last, 3, True, 2), ("1.3", None, None, False, 1)]
    life = [v["days"] for v in got["versions"][:3]]
    assert life == sorted(life) and got["versions"][3]["days"] is None
    # the pinned session stands for its own version
    sql(url, "UPDATE sessions SET started_at = started_at + interval '1 day' WHERE id <> %s", (first,))
    c.put(f"/api/projects/{proj[0]}/controllers/{proj[2]}/days-session", json={"session_id": first})
    v = fw()["versions"]
    assert (v[2]["session"]["id"], v[2]["current"], v[2]["days"]) == (first, True, None) and v[0]["session"]["id"] == old
    assert short and c.get(f"/api/projects/{proj[0]}/controllers/99999/firmware").status_code == 404
