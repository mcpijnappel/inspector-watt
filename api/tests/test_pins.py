"""A revision's pin map (pins.py, migration 025): what's stored (ids, spelling, who wrote it and whether a person
checked it, fine marks that come back when the pin changes), the diff against the revision before, and the design
checks per library entry, on the library's own XIAO boards. The end of the file runs the routes on a real database
(TEST_DATABASE_URL, as test_scratch.py): copy with a new revision, agents behind the library switch, Scratch."""

import pytest

from api import controllers, pins
from api.pins import MapError, check_map
from test_scratch import URL, api, db_url, sql  # noqa: F401 (fixtures)

LIB = controllers.SHIPPED
C6, C3 = LIB["xiao esp32c6"], LIB["xiao esp32c3"]

# a light-sensor node, hardware 0.1 (Rev A) and 2.0, from its firmware's pin definitions
HW01 = [("D4", "SDA", "i2c_sda"), ("D5", "SCL", "i2c_scl"), ("D6", "Log TX", "uart_tx"), ("D7", "Log RX", "uart_rx"),
        ("D8", "Sensor power", "output"), ("D3", "LED data", "output"), ("D0", "Battery voltage", "analog")]
SENSORS = [{"id": "s1", "chip": "AS7343", "bus": "i2c", "address": 0x39}, {"id": "s2", "chip": "VEML7700", "bus": "i2c",
                                                                           "address": 0x10}]


def uses(rows):
    return [{"pin": p, "name": n, "kind": k} for p, n, k in rows]


def store(rows, stored=None, agent=None, known=("D0", "D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8", "D9", "D10")):
    return check_map({"uses": rows}, stored, {"s1", "s2"}, list(known), agent)


def board(entry, type_id=1):
    return {"id": type_id, "kind": entry["kind"], "name": entry["name"], "body": entry}


def view(stored, entries=(C6,), sensors=SENSORS, before=None):
    rev = {"id": 2, "name": "Rev B", "pins": stored}
    ctls = [({"name": f"#{i}"}, board(e, i)) for i, e in enumerate(entries, 1)]
    return pins.view(rev, before, ctls, lambda b: controllers.mcu_of(b, LIB), sensors)


def test_a_person_stores_uses_with_ids_and_the_boards_spelling():
    m = store([{"pin": "d4", "name": " SDA ", "kind": "i2c_sda", "for": ["s1", "s2", "s1"]},
               {"id": "u7", "pin": "D2", "name": "Accel. interrupt", "kind": "interrupt", "wake": True}])
    a, b = m["uses"]
    assert (a["id"], a["pin"], a["name"], a["for"]) == ("u8", "D4", "SDA", ["s1", "s2"])  # after the highest id given
    assert (a["source"], a["checked"], "wake" in a, "agent" in a) == ("you", True, False, False)
    assert (b["id"], b["wake"]) == ("u7", True)
    assert m["points"] == []
    for bad, why in [({"pin": "D9", "name": "LED", "kind": "output", "wake": True}, "only an interrupt"),
                     ({"pin": "D9", "name": "LED", "kind": "output", "for": ["s9"]}, "no part s9"),
                     ({"pin": "D9", "name": "LED", "kind": "led"}, "kind"),
                     ({"pin": "D9", "name": "", "kind": "output"}, "name")]:
        with pytest.raises((MapError, ValueError), match=why):
            store([bad])
    with pytest.raises(MapError, match="same id"):
        store([{"id": "u1", "pin": "D1", "name": "a", "kind": "input"}, {"id": "u1", "pin": "D2", "name": "b", "kind": "input"}])


def test_no_limit_on_bus_uses():
    """Some boards have two I2C buses: two SDA uses are stored."""
    m = store(uses([("D4", "SDA", "i2c_sda"), ("D1", "SDA 2", "i2c_sda"), ("D6", "TX", "uart_tx"), ("D9", "TX 2", "uart_tx")]))
    assert [u["kind"] for u in m["uses"]] == ["i2c_sda", "i2c_sda", "uart_tx", "uart_tx"]


def test_agents_entries_are_not_checked_until_a_person_ticks_or_edits_them():
    mine = store(uses([("D4", "SDA", "i2c_sda")]))
    by_agent = store([*mine["uses"], {"pin": "D8", "name": "Sensor power", "kind": "output", "checked": True}], mine,
                     agent="Claude Code")
    sda, power = by_agent["uses"]
    assert (sda["source"], sda["checked"]) == ("you", True)  # unchanged: stays the person's
    assert (power["source"], power["agent"], power["checked"]) == ("agent", "Claude Code", False)  # can't tick itself
    # the agent saves again without changing it: still not checked
    again = store(by_agent["uses"], by_agent, agent="Claude Code")
    assert again["uses"][1]["checked"] is False
    # a person saves the list without ticking it: not checked; with the tick: checked, still "by agent"
    assert store([sda, {**power, "checked": False}], again)["uses"][1]["checked"] is False
    ticked = store([sda, {**power, "checked": True}], again)["uses"][1]
    assert (ticked["source"], ticked["agent"], ticked["checked"]) == ("agent", "Claude Code", True)
    # a person's edit counts as checked
    assert store([sda, {**power, "pin": "D9", "checked": False}], again)["uses"][1]["checked"] is True
    # an agent changing a person's entry makes it the agent's, not checked
    moved = store([{**sda, "pin": "D1"}], again, agent="other")["uses"][0]
    assert (moved["source"], moved["agent"], moved["checked"]) == ("agent", "other", False)


def test_fine_marks_hold_while_the_pin_stays():
    m = store([{"pin": "D9", "name": "LED data", "kind": "output",
                "fine": [{"check": "strap", "reason": "boots fine with the LED"}]}])
    led = m["uses"][0]
    assert led["fine"] == [{"check": "strap", "pin": "D9", "reason": "boots fine with the LED"}]
    assert store([led], m)["uses"][0]["fine"] == led["fine"]  # saved again: kept
    assert "fine" not in store([{**led, "pin": "D10"}], m)["uses"][0]  # moved: the warning comes back
    # agents don't mark warnings fine, and keep the person's marks
    assert "fine" not in store([{"pin": "D1", "name": "x", "kind": "output", "fine": [{"check": "strap", "reason": "r"}]}],
                               None, agent="a")["uses"][0]
    assert store([{**led, "fine": []}], m, agent="a")["uses"][0]["fine"] == led["fine"]


def test_points_stay_until_the_next_branch_fills_them():
    stored = {"uses": [], "points": [{"id": "x1", "at": "J1-3", "group": "J1", "signal": "u1", "notes": "", "source": "you",
                                      "checked": True}]}
    assert store([], stored)["points"] == stored["points"]
    p = check_map({"uses": [], "points": [{"at": "TP1", "signal": "gnd"}]}, stored, set(), [], "agent")["points"][0]
    assert (p["id"], p["source"], p["checked"]) == ("x2", "agent", False)


def test_the_diff_against_the_revision_before():
    a = store(uses(HW01))
    # hardware 2.0: the LED moves to D9, LED power on D10 and an interrupt on D2 are new, battery voltage is gone
    b_uses = [dict(u) for u in a["uses"] if u["name"] != "Battery voltage"]
    for u in b_uses:
        if u["name"] == "LED data":
            u["pin"] = "D9"
    b = store([*b_uses, {"pin": "D10", "name": "LED power", "kind": "output"},
               {"pin": "D2", "name": "Accel. interrupt", "kind": "interrupt", "wake": True}], a)
    status, gone = pins.diff(a, b)
    by_name = {u["name"]: status[u["id"]] for u in b["uses"]}
    assert by_name["LED data"] == {"status": "moved", "was": "D3"}
    assert by_name["SDA"] == {"status": "same"}
    assert by_name["LED power"] == by_name["Accel. interrupt"] == {"status": "added"}
    assert gone == [{"name": "Battery voltage", "pin": "D0", "kind": "analog"}]
    assert pins.diff(None, b) == ({}, [])  # the first revision
    # a map typed again (new ids) still matches by name
    fresh = store([{"id": "u50", "pin": "D9", "name": "led DATA", "kind": "output"}])
    assert pins.diff(a, fresh)[0] == {fresh["uses"][0]["id"]: {"status": "moved", "was": "D3"}}


def test_rev_a_fits_the_xiao_c6():
    v = view(store(uses(HW01)))
    b = v["boards"][0]
    assert (b["name"], b["mcu"], b["kind"], b["layout"]["left"][4]) == ("XIAO ESP32C6", "ESP32-C6", "board", "D4")
    d0 = next(p for p in b["pins"] if p["pin"] == "D0")
    assert (d0["gpio"], d0["adc"], "wake" in d0["can"]) == ("GPIO0", "ADC1_CH0", True)
    assert b["checks"] == [] and v["checks"] == []


def test_hardware_20s_led_on_d9_is_the_c3s_boot_pin():
    """The plan's worked example: D9 is GPIO20 on the C6 (fine) but GPIO9, the boot pin, on the C3."""
    m = store([*uses(HW01[:5]), {"pin": "D9", "name": "LED data", "kind": "output"}])
    v = view(m, entries=(C6, C3))
    c6, c3 = v["boards"]
    assert c6["checks"] == []
    codes = {(c["code"], c["pin"]) for c in c3["checks"]}
    assert codes == {("strap", "D9"), ("onboard", "D9"), ("strap", "D8")}  # D8 is GPIO8 on the C3, a strapping pin too
    strap = next(c for c in c3["checks"] if c["code"] == "strap" and c["pin"] == "D9")
    assert strap["message"] == ("LED data is on D9 (GPIO9), a strapping pin of the XIAO ESP32C3: it's read at boot "
                                "(boot mode).")
    assert next(c for c in c3["checks"] if c["code"] == "onboard")["message"].endswith("the XIAO ESP32C3's own BOOT button uses.")
    # marked fine: a grey line with the reason, last; the other warning on the same use stays
    led = next(u for u in m["uses"] if u["name"] == "LED data")
    led["fine"] = [{"check": "strap", "pin": "D9", "reason": "the LED's resistor keeps it high"}]
    c3 = view(m, entries=(C6, C3))["boards"][1]
    assert [(c["code"], c["pin"], c["fine"]) for c in c3["checks"]] == [
        ("strap", "D8", None), ("onboard", "D9", None), ("strap", "D9", "the LED's resistor keeps it high")]
    # back when the pin changes
    led["pin"] = "D2"
    assert all(c["fine"] is None for c in view(m, entries=(C3,))["boards"][0]["checks"])


def test_what_a_pin_can_do():
    m = store([{"pin": "D8", "name": "Battery voltage", "kind": "analog"},
               {"pin": "D9", "name": "Accel. interrupt", "kind": "interrupt", "wake": True},
               {"pin": "D10", "name": "Button", "kind": "interrupt", "wake": False},
               {"pin": "MTDO", "name": "Debug", "kind": "output"}, {"pin": "5V", "name": "USB power", "kind": "input"},
               {"pin": "3V3", "name": "Sensor supply", "kind": "other"}],
              known=[p["pin"] for p in C6["pins"]])
    c6, c3 = (b["checks"] for b in view(m, entries=(C6, C3))["boards"])
    msgs = {c["code"]: c["message"] for c in c6}
    assert set(msgs) == {"adc", "wake", "no_gpio"}  # Button doesn't wake: no check; "other" on 3V3 is fine
    assert msgs["adc"] == ("Battery voltage is an analog input, but D8 (GPIO19) has no ADC on the XIAO ESP32C6. Pins that "
                           "can: D0, D1, D2, MTDI, MTCK, MTMS.")
    assert msgs["wake"].startswith("Accel. interrupt wakes the board, but D9 (GPIO20) can't wake the XIAO ESP32C6 from deep "
                                   "sleep. Pins that can: D0, D1, D2, MTDO")
    assert ("missing", "MTDO") in {(c["code"], c["pin"]) for c in c3}  # the C3 has no back pads
    assert next(c for c in c3 if c["code"] == "missing")["message"] == "Debug: the XIAO ESP32C3 has no pin MTDO."


def test_checks_for_the_whole_map():
    m = store([{"pin": "D4", "name": "SDA", "kind": "i2c_sda"}, {"pin": "D4", "name": "Sensor power", "kind": "output"}])
    v = view(m, sensors=[*SENSORS, {"id": "s3", "chip": "W25Q", "bus": "spi"}])
    assert [(c["code"], c["level"], c["use"]) for c in v["checks"]] == [
        ("twice", "warn", m["uses"][1]["id"]), ("bus_line", "warn", m["uses"][0]["id"]), ("no_spi", "note", None)]
    assert v["checks"][0]["message"] == "D4 is used twice: SDA and Sensor power."
    assert v["checks"][1]["message"] == "I2C has SDA (SDA on D4) but no SCL."  # one bus: no "bus 1"
    # no SDA and no SCL at all: the parts list's note
    v = view(store([{"pin": "D4", "name": "Sensor power", "kind": "output"}]), sensors=SENSORS)
    assert [c["message"] for c in v["checks"]] == [
        "The parts list has I2C parts (AS7343, VEML7700), but the map has no SDA and SCL."]
    # an empty map says nothing, so nothing is checked
    empty = view({})
    assert empty["checks"] == [] and empty["boards"][0]["checks"] == [] and empty["uses"] == []


def test_controllers_of_one_entry_share_a_board_and_a_generic_board_has_no_pins():
    rev = {"id": 2, "name": "Rev B", "pins": store(uses(HW01))}
    generic = {"id": None, "kind": "generic", "name": "Generic board", "body": {}}
    v = pins.view(rev, {"name": "Rev A", "pins": {}}, [({"name": "C6 #1"}, board(C6, 1)), ({"name": "C6 #2"}, board(C6, 1)),
                                                      ({"name": "G"}, generic)],
                  lambda b: controllers.mcu_of(b, LIB), SENSORS)
    assert [(b["name"], b["controllers"]) for b in v["boards"]] == [("XIAO ESP32C6", ["C6 #1", "C6 #2"]), ("Generic board", ["G"])]
    assert v["boards"][1]["pins"] == [] and v["boards"][1]["layout"] is None
    assert v["before"] == "Rev A" and {u["status"] for u in v["uses"]} == {"added"}
    assert v["sensors"][0] == {"id": "s1", "label": "AS7343", "bus": "i2c", "bus_no": 1}
    # a module's pads and a bare chip's GPIOs are pins too
    mod = pins.board_pins("module", LIB["esp32-c6-mini-1"], LIB["esp32-c6"]["gpios"])
    assert {"pin": "12", "gpio": "GPIO0"}.items() <= next(p for p in mod if p["pin"] == "12").items()
    mcu = pins.board_pins("mcu", LIB["esp32-c6"], LIB["esp32-c6"]["gpios"])
    assert mcu[9]["pin"] == mcu[9]["gpio"] == "GPIO9" and "strap" in mcu[9]["can"]


def test_a_board_brings_its_chips_features_and_pin_options():
    """The Pins panel lights up the pins that can do a feature: it gets the chip's features, all its GPIOs (to name
    the ones this board doesn't wire out) and each pin's options."""
    rp, c6 = (b for b in view({}, entries=(LIB["xiao rp2040"], C6))["boards"])
    assert rp["features"][0]["name"] == "PWM slices" and len(rp["gpios"]) == 30
    d4 = next(p for p in rp["pins"] if p["pin"] == "D4")
    assert d4["gpio"] == "GPIO6" and "I2C1 SDA" in d4["options"]
    assert "options" not in next(p for p in c6["pins"] if p["pin"] == "D4")  # any-pin chip: no options
    assert any(f["pins"] == "any" for f in c6["features"])


# on a real database ---------------------------------------------------------------------------------------------------
needs_db = pytest.mark.skipif(not URL, reason="needs TEST_DATABASE_URL (a TimescaleDB server)")


@needs_db
def test_pin_map_routes(api):  # noqa: F811
    c, _cap, url = api
    assert sql(url, "SELECT column_default FROM information_schema.columns WHERE table_name = 'revisions' "
                    "AND column_name = 'pins'")[0]["column_default"].startswith("'{}'")
    lib = {x["name"]: x["id"] for x in c.get("/api/controllers?kind=board").json()}
    p = c.post("/api/projects", json={"name": "Light node"}).json()
    rid = p["revisions"][0]["id"]
    for name, t in (("C6 #1", "XIAO ESP32C6"), ("C3 #1", "XIAO ESP32C3")):
        assert c.post(f"/api/projects/{p['id']}/controllers", json={"revision_id": rid, "name": name, "type_id": lib[t]}).status_code == 200
    c.put(f"/api/revisions/{rid}/sensors", json=[{"chip": None, "role": "light", "bus": "i2c", "address": 0x10, "notes": ""}])

    empty = c.get(f"/api/revisions/{rid}/pins").json()
    assert empty["uses"] == [] and [b["name"] for b in empty["boards"]] == ["XIAO ESP32C6", "XIAO ESP32C3"]
    assert empty["boards"][0]["layout"]["right"][3] == "D10" and empty["checks"] == []

    r = c.put(f"/api/revisions/{rid}/pins", json={"uses": uses(HW01)})
    assert r.status_code == 200, r.text
    a = r.json()
    assert [u["id"] for u in a["uses"]] == [f"u{i}" for i in range(1, 8)] and a["before"] is None
    assert a["boards"][0]["checks"] == [] and a["checks"] == []
    assert c.put(f"/api/revisions/{rid}/pins", json={"uses": [{"pin": "D1", "name": "x", "kind": "input", "for": ["s9"]}]}).status_code == 422

    # a new revision is a copy; the LED moves to D9: "moved" against Rev A, and the C3's boot pin warns
    p = c.post(f"/api/projects/{p['id']}/revisions", json={"name": "Rev B"}).json()
    rid_b = p["revisions"][0]["id"]
    b = c.get(f"/api/revisions/{rid_b}/pins").json()
    assert [u["id"] for u in b["uses"]] == [u["id"] for u in a["uses"]] and b["before"] == "Rev A"
    led = next(u for u in b["uses"] if u["name"] == "LED data")
    b = c.put(f"/api/revisions/{rid_b}/pins", json={"uses": [{**u, "pin": "D9"} if u is led else u for u in b["uses"]]}).json()
    moved = next(u for u in b["uses"] if u["name"] == "LED data")
    assert (moved["status"], moved["was"], moved["pin"]) == ("moved", "D3", "D9")
    assert [x["code"] for x in b["boards"][1]["checks"] if x["pin"] == "D9"] == ["strap", "onboard"]
    assert b["boards"][0]["checks"] == []  # the C6: D9 is GPIO20
    assert c.get(f"/api/revisions/{rid}/pins").json()["uses"][5]["pin"] == "D3"  # Rev A keeps its own

    # agents: only with the library switch, and their entries aren't checked
    agent = {"x-pst-client": "mcp", "x-pst-agent": "Claude Code"}
    body = {"uses": [*b["uses"], {"pin": "D2", "name": "Accel. interrupt", "kind": "interrupt", "wake": True}]}
    r = c.put(f"/api/revisions/{rid_b}/pins", json=body, headers=agent)
    assert r.status_code == 403 and "Settings → Agents" in r.json()["detail"]
    c.put("/api/mcp", json={"library": True})
    new = c.put(f"/api/revisions/{rid_b}/pins", json=body, headers=agent).json()["uses"][-1]
    assert (new["source"], new["agent"], new["checked"]) == ("agent", "Claude Code", False)
    assert sql(url, "SELECT pins->'uses'->7->>'checked' AS c FROM revisions WHERE id = %s", (rid_b,))[0]["c"] == "false"
    # the person ticks it
    ticked = c.put(f"/api/revisions/{rid_b}/pins", json={"uses": [*b["uses"], {**new, "checked": True}]}).json()["uses"][-1]
    assert (ticked["source"], ticked["checked"]) == ("agent", True)

    # Scratch has none
    scratch = next(x for x in c.get("/api/projects").json() if x["scratch"])
    srid = c.get(f"/api/projects/{scratch['id']}").json()["revisions"][0]["id"]
    assert c.put(f"/api/revisions/{srid}/pins", json={"uses": []}).status_code == 409
