"""Outside points (level 2 of a revision's pin map, pins.py) and the clip list for the board on the bench
(GET /api/bench/wiring): where each analyzer channel's clip goes, what it reads, which clips to move. The end of the file
runs the routes on a real database (TEST_DATABASE_URL, as test_scratch.py)."""

import pytest

from api import controllers, main, pins
from api.pins import MapError, check_map, clip_list
from test_pins import HW01, SENSORS, store, uses
from test_scratch import URL, api, db_url, sql  # noqa: F401 (fixtures)

LIB = controllers.SHIPPED
# the bench as the analyzer's settings have it today: ch 1 = SDA, ch 0 = SCL, ch 2 = the board's TX
CHANNELS = [{"channel": "D1", "signal": "i2c_sda", "label": "I2C SDA"}, {"channel": "D0", "signal": "i2c_scl", "label": "I2C SCL"},
            {"channel": "D2", "signal": "uart0_rx", "label": "UART (board's TX)"}]
OK = {"i2c": {"state": "ok", "sda": "D1", "scl": "D0", "fits": 22, "messages": 22, "seen": 0, "need": 20, "idle_s": 0.2},
      "uart0": {"state": "ok", "pin": "D2", "use": "log", "baud": 115200, "recent_bytes": 400, "readable": 1.0}}


def with_points(points, rows=HW01, stored=None, agent=None):
    first = store(uses(rows))
    return check_map({"uses": first["uses"], "points": points}, stored or first, {"s1", "s2"},
                     ["D0", "D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8", "D9", "D10", "5V", "GND", "3V3"], agent)


def carrier():
    """Rev C: the same XIAO on a carrier PCB: SDA and SCL on J1, the log on a test point."""
    return with_points([{"at": "J1-1", "signal": "3V3"}, {"at": "J1-2", "signal": "gnd"}, {"at": "J1-3", "signal": "SDA"},
                        {"at": "J1-4", "signal": "u2"}, {"at": "TP1", "signal": "log tx", "notes": "under the battery"}])


# points ------------------------------------------------------------------------------------------------------------
def test_points_are_stored_joined_to_their_use():
    m = carrier()
    p = {x["at"]: x for x in m["points"]}
    assert [x["id"] for x in m["points"]] == ["x1", "x2", "x3", "x4", "x5"]
    assert (p["J1-3"]["signal"], p["J1-3"]["group"], p["TP1"]["group"]) == ("u1", "J1", "")  # by name, the use's id
    assert (p["J1-4"]["signal"], p["TP1"]["signal"], p["TP1"]["notes"]) == ("u2", "u3", "under the battery")
    assert (p["J1-1"]["signal"], p["J1-2"]["signal"]) == ("3v3", "gnd")
    assert {(x["source"], x["checked"]) for x in m["points"]} == {("you", True)}
    # uses saved without points keep them
    again = check_map({"uses": m["uses"]}, m, {"s1", "s2"}, ["D4"], None)
    assert again["points"] == m["points"]


def test_bad_points_are_refused():
    for bad, why in [([{"at": "J1-3", "signal": "u1"}, {"at": "j1-3", "signal": "u2"}], "same place"),
                     ([{"at": "J1-3", "signal": "u99"}], "no use u99"),
                     ([{"at": " J1-3", "signal": "u1"}], "at"),
                     ([{"at": "J1-3", "signal": ""}], "signal"),
                     ([{"id": "x1", "at": "J1-3", "signal": "u1"}, {"id": "x1", "at": "J1-4", "signal": "u2"}], "same id")]:
        with pytest.raises((MapError, ValueError), match=why):
            with_points(bad)


def test_a_point_keeps_the_name_of_a_use_that_is_gone():
    m = carrier()
    left = [u for u in m["uses"] if u["name"] != "SDA"]
    after = check_map({"uses": left}, m, {"s1", "s2"}, [], None)
    assert next(p for p in after["points"] if p["at"] == "J1-3")["signal"] == "SDA"
    # a new use later gets a new id, not u1: nothing joins it by accident
    newer = check_map({"uses": [*left, {"pin": "D4", "name": "SDA", "kind": "i2c_sda"}]}, after, {"s1", "s2"}, [], None)
    assert newer["uses"][-1]["id"] == "u8"


def test_agents_points_are_not_checked_until_a_person_ticks_them():
    m = carrier()
    by_agent = with_points([*m["points"], {"at": "TP2", "signal": "Log RX"}], stored=m, agent="Claude Code")
    tp2 = by_agent["points"][-1]
    assert (tp2["source"], tp2["agent"], tp2["checked"]) == ("agent", "Claude Code", False)
    assert by_agent["points"][0]["source"] == "you"  # unchanged
    ticked = with_points([*m["points"], {**tp2, "checked": True}], stored=by_agent)["points"][-1]
    assert (ticked["source"], ticked["checked"]) == ("agent", True)


def test_a_point_whose_signal_no_pin_carries_is_a_design_check():
    m = with_points([{"at": "J2-1", "signal": "EN"}, {"at": "J2-2", "signal": "5V"}, {"at": "J2-3", "signal": "Accel. int"},
                     {"at": "J1-3", "signal": "SDA"}])
    rev = {"id": 3, "name": "Rev C", "pins": m}
    v = pins.view(rev, None, [({"name": "C6"}, {"id": 1, "kind": "board", "name": "XIAO ESP32C6", "body": LIB["xiao esp32c6"]})],
                  lambda b: controllers.mcu_of(b, LIB), SENSORS)
    bad = [c for c in v["checks"] if c["code"] == "point_signal"]
    # EN isn't a pin of the XIAO's list either; 5V is
    assert sorted(c["message"] for c in bad) == ["J2-1 carries EN, but no pin of the map does.",
                                                 "J2-3 carries Accel. int, but no pin of the map does."]
    assert all(c["use"] is None and c["fine"] is None and c["point"] for c in bad)
    p = {x["at"]: x for x in v["points"]}
    assert (p["J1-3"]["label"], p["J1-3"]["pin"], p["J1-3"]["kind"]) == ("SDA", "D4", "i2c_sda")
    assert (p["J2-2"]["label"], p["J2-2"]["pin"]) == ("5V", None)
    # points without any use: still checked
    only = pins.view({"id": 3, "name": "Rev C", "pins": {"uses": [], "points": [{"id": "x1", "at": "TP1", "signal": "gnd"}]}},
                     None, [], lambda b: None, [])
    assert only["checks"] == [] and only["points"][0]["label"] == "GND"


# the clip list ------------------------------------------------------------------------------------------------------
def clip(m, positions=None, check=None, where="Rev A", now=1000.0, layout=True, channels=CHANNELS):
    return clip_list(channels, OK if check is None else check, m, where, positions, now, layout)


def goes(out):
    return {c["name"]: c["at"] for c in out["clips"]}


def test_a_dev_board_without_points_goes_on_its_pins():
    out = clip(store(uses(HW01)))
    assert goes(out) == {"ch 1": "D4", "ch 0": "D5", "ch 2": "D6"}
    assert {c["on"] for c in out["clips"]} == {"pin"} and out["ground"] == "GND"
    assert [c["reads"] for c in out["clips"]] == ["ok", "ok", "ok"]
    assert out["clips"][0]["use"] == {"id": "u1", "name": "SDA", "pin": "D4"} and out["clips"][0]["short"] == "SDA"
    assert out["moves"] == [] and out["checks"] == []
    assert out["positions"] == {"at": {"i2c_sda": "D4", "i2c_scl": "D5", "uart0_rx": "D6"}, "seen": {}}


def test_a_carrier_goes_on_its_points():
    out = clip(carrier(), where="Rev C")
    assert goes(out) == {"ch 1": "J1-3", "ch 0": "J1-4", "ch 2": "TP1"}
    assert {c["on"] for c in out["clips"]} == {"point"} and out["ground"] == "J1-2"
    # a bare module on a custom PCB: a signal without a point goes on the module's pin, and that's said
    m = with_points([{"at": "J1-3", "signal": "SDA"}], rows=[("24", "SDA", "i2c_sda"), ("25", "SCL", "i2c_scl")])
    out = clip(m, where="Rev C", layout=False, channels=CHANNELS[:2])
    assert goes(out) == {"ch 1": "J1-3", "ch 0": "25"}
    assert [c["message"] for c in out["checks"]] == ["ch 0 (SCL) goes on the module's pin 25 itself: no outside point carries SCL."]


def test_a_moved_board_says_which_clips_to_move_until_moved_or_the_bus_decodes():
    a = clip(store(uses(HW01)), where="Rev A")  # clips on the dev board's pins
    quiet = {"i2c": {**OK["i2c"], "state": "quiet", "idle_s": 600.0}, "uart0": {**OK["uart0"], "state": "quiet"}}
    c = clip(carrier(), a["positions"], quiet, "Rev C", now=2000.0)  # the carrier on the bench
    assert [(m["name"], m["from"], m["to"]) for m in c["moves"]] == [
        ("ch 1 (SDA)", "D4", "J1-3"), ("ch 0 (SCL)", "D5", "J1-4"), ("ch 2 (TX)", "D6", "TP1")]
    assert c["clips"][0]["move"] == {"from": "D4", "to": "J1-3"}
    assert c["positions"]["at"]["i2c_sda"] == "D4" and c["positions"]["seen"]["i2c_sda"] == 2000.0
    # an old verdict from before the move doesn't count: the bus was idle since
    old_ok = {"i2c": {**OK["i2c"], "idle_s": 600.0}, "uart0": {**OK["uart0"], "recent_bytes": 0}}
    assert len(clip(carrier(), c["positions"], old_ok, "Rev C", now=2005.0)["moves"]) == 3
    # I2C decodes after it: its two clips are where they belong; the log hasn't said anything yet
    d = clip(carrier(), c["positions"], {**OK, "uart0": {**OK["uart0"], "recent_bytes": 0}}, "Rev C", now=2005.0)
    assert [m["name"] for m in d["moves"]] == ["ch 2 (TX)"]
    assert d["positions"]["at"] == {"i2c_sda": "J1-3", "i2c_scl": "J1-4", "uart0_rx": "D6"}
    # "Moved"
    done = pins.moved(d)
    assert done == {"at": {"i2c_sda": "J1-3", "i2c_scl": "J1-4", "uart0_rx": "TP1"}, "seen": {}}
    assert clip(carrier(), done, quiet, "Rev C")["moves"] == []
    # back to Rev A: they move back; an edit of the map on the bench moves one too
    assert len(clip(store(uses(HW01)), done, quiet)["moves"]) == 3
    edited = store(uses([("D3", "SDA", "i2c_sda"), *HW01[1:3]]))
    assert [(m["from"], m["to"]) for m in clip(edited, a["positions"], quiet)["moves"]] == [("D4", "D3")]
    # a board without a map says nothing of where to move: the positions stay
    none = clip({}, done, quiet, where="Rev X")
    assert none["moves"] == [] and none["positions"]["at"] == done["at"] and goes(none) == {"ch 1": None, "ch 0": None, "ch 2": None}
    assert [c["code"] for c in none["checks"]] == ["no_map"]


def test_a_channel_whose_signal_the_revision_lacks():
    rows = [r for r in HW01 if r[2] != "uart_tx"]
    out = clip(store(uses(rows)))
    assert goes(out)["ch 2"] is None
    assert [c["message"] for c in out["checks"]] == [
        "ch 2 (TX) reads UART (board's TX), but Rev A has no UART out (TX) in its pin map: that channel isn't used."]
    # Scratch, or nothing on the bench: no map, no words about it
    s = clip(None, where=None)
    assert s["checks"] == [] and goes(s) == {"ch 1": None, "ch 0": None, "ch 2": None}


def test_bench_checks_from_the_wires():
    bad = {"i2c": {**OK["i2c"], "state": "swapped"}, "uart0": {**OK["uart0"], "state": "unreadable", "baud": 9600}}
    out = clip(store(uses(HW01)), check=bad)
    assert [(c["code"], c["level"]) for c in out["checks"]] == [("swapped", "warn"), ("unreadable", "warn")]
    assert out["checks"][0]["message"].startswith("I2C SDA and SCL look swapped: ch 1 behaves like the clock")
    assert [c["reads"] for c in out["clips"]] == ["swapped", "swapped", "unreadable"]
    two = store(uses([*HW01, ("D9", "SDA 2", "i2c_sda")]))
    assert [c["code"] for c in clip(two)["checks"]] == ["two"]
    spi = clip(store(uses([("D8", "SCK", "spi_clk")])), channels=[{"channel": "D3", "signal": "spi_clk", "label": "SPI clock"}])
    assert goes(spi) == {"ch 3": "D8"} and spi["clips"][0]["reads"] is None


# on a real database ---------------------------------------------------------------------------------------------------
needs_db = pytest.mark.skipif(not URL, reason="needs TEST_DATABASE_URL (a TimescaleDB server)")


@needs_db
def test_bench_wiring_routes(api, monkeypatch):  # noqa: F811
    c, _cap, url = api
    wiring = {"channels": CHANNELS, "check": {"i2c": {**OK["i2c"], "state": "quiet", "idle_s": 900.0}}}

    async def now():
        return wiring
    monkeypatch.setattr(main.module_api, "wiring", now)
    assert c.get("/api/bench/wiring").json()["clips"][0]["at"] is None  # nothing on the bench
    lib = {x["name"]: x["id"] for x in c.get("/api/controllers?kind=board").json()}
    p = c.post("/api/projects", json={"name": "Light node"}).json()
    rid = p["revisions"][0]["id"]
    full = c.post(f"/api/projects/{p['id']}/controllers", json={"revision_id": rid, "name": "C6", "type_id": lib["XIAO ESP32C6"]}).json()
    ctl = full["revisions"][0]["controllers"][0]
    c.put(f"/api/revisions/{rid}/pins", json={"uses": uses(HW01)})
    c.put("/api/bench", json={"controller_id": ctl["id"]})
    w = c.get("/api/bench/wiring").json()
    assert (w["analyzer"], w["revision"], w["moves"]) == (True, "Rev A", [])
    assert [(x["name"], x["at"]) for x in w["clips"]] == [("ch 1", "D4"), ("ch 0", "D5"), ("ch 2", "D6")]
    assert sql(url, "SELECT value FROM settings WHERE key = 'clips'")[0]["value"]["at"]["i2c_sda"] == "D4"

    # Rev C: a carrier, SDA on J1-3; its board on the bench says to move the clip
    p = c.post(f"/api/projects/{p['id']}/revisions", json={"name": "Rev C"}).json()
    rid_c = p["revisions"][0]["id"]
    m = c.get(f"/api/revisions/{rid_c}/pins").json()
    r = c.put(f"/api/revisions/{rid_c}/pins", json={"uses": m["uses"], "points": [{"at": "J1-3", "signal": "SDA"}, {"at": "J1-2", "signal": "GND"}]})
    assert r.status_code == 200, r.text
    assert [(x["at"], x["label"], x["pin"]) for x in r.json()["points"]] == [("J1-3", "SDA", "D4"), ("J1-2", "GND", None)]
    assert c.put(f"/api/revisions/{rid_c}/pins", json={"uses": m["uses"], "points": [{"at": "J1-3", "signal": "u99"}]}).status_code == 422
    ctl_c = next(x for x in c.get(f"/api/projects/{p['id']}").json()["revisions"][0]["controllers"])
    c.put("/api/bench", json={"controller_id": ctl_c["id"]})
    w = c.get("/api/bench/wiring").json()
    assert [(x["name"], x["from"], x["to"]) for x in w["moves"]] == [("ch 1 (SDA)", "D4", "J1-3")] and w["ground"] == "J1-2"
    assert c.put("/api/settings/clips", json={"value": {}}).status_code == 409  # its own endpoint
    assert c.post("/api/bench/wiring/moved").json()["moves"] == []
    assert c.get("/api/bench/wiring").json()["moves"] == []

    # a recording keeps where each clip went
    from test_scratch import new_session
    _cap.session_id = sid = new_session(url)
    assert c.post("/api/sessions", json={"name": "t"}).status_code == 200
    kept = sql(url, "SELECT config FROM sessions WHERE id = %s", (sid,))[0]["config"]["bench"]["wiring"]
    assert kept["clips"][0] == {"channel": "D1", "signal": "i2c_sda", "at": "J1-3"}

    # no analyzer: no list
    async def none():
        return None
    monkeypatch.setattr(main.module_api, "wiring", none)
    assert c.get("/api/bench/wiring").json() == {"analyzer": False, "board": "Light node · C6", "revision": "Rev C", "clips": [],
                                                 "ground": None, "moves": [], "checks": [], "check": {}}
