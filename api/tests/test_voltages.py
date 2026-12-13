"""Voltage checks (voltages.py, migration 026): rails per library entry (a board's inputs and 3V3, your PCB's
converters), what's stored (rail ids, the part's spelling, agents' rails not checked, fine marks), every check on the
libraries' own data (XIAO ESP32C6, the sensor library's chips and power parts), the power and I2C trees. The end of
the file runs the routes on a real database (TEST_DATABASE_URL, as test_scratch.py)."""

import pytest

from api import chips, controllers, voltages
from api import projects as pj
from api.voltages import DesignError, FineIn, check_design, set_fine
from test_scratch import URL, api, db_url, sql  # noqa: F401 (fixtures)

LIB = controllers.SHIPPED
C6 = LIB["xiao esp32c6"]
CHIPS = {c["name"].lower(): {"name": c["name"], "body": c} for c in chips.BUILT_IN}
CHIPS["vl6180x"] = {"name": "VL6180X", "body": {"name": "VL6180X", "category": "sensor",  # one of yours, no voltages yet
                                                "buses": [{"bus": "i2c", "addresses": [0x29]}]}}


def part(i, chip, addr=None, **x):
    return {"id": f"s{i}", "chip": chip, "role": "", "name": "", "notes": "",
            "bus": "i2c" if addr is not None or x.pop("i2c", False) else "none",
            **({"address": addr} if addr is not None else {}), **x}


def design(rails=(), pullups=(), stored=None, agent=None):
    return check_design({"rails": list(rails), "pullups": list(pullups)}, stored, CHIPS, agent)


def view(sensors, d=None, entry=C6, power_input="Battery pads", before=None):
    rev = {"id": 2, "name": "Rev B", "sensors": sensors, "power_design": d or {}, "power": None}
    ctl = {"name": "C6 #1", "power_input": power_input}
    t = {"id": 1, "kind": entry["kind"], "name": entry["name"], "body": entry}
    return voltages.view(rev, before, [(ctl, t)], lambda b: controllers.mcu_of(b, LIB),
                         lambda t, mcu: pj.power_inputs(t["kind"], t["body"], mcu, rev), CHIPS, {})


def checks(v, level=None):
    return [(c["code"], c["message"]) for c in v["boards"][0]["checks"] if level is None or c["level"] == level]


def codes(v, level="warn"):
    return [c for c, _ in checks(v, level)]


def flat(nodes, depth=0):
    """A tree as (depth, label, value, state) rows."""
    out = []
    for n in nodes:
        out.append((depth, n["label"], n["value"], n["state"]))
        out += flat(n["children"], depth + 1)
    return out


V18 = {"name": "1V8", "from": "3V3", "part": "TLV755P", "mv": 1800}


# rails and storing ----------------------------------------------------------------------------------------------------
def test_a_xiao_brings_its_battery_pads_5v_and_3v3():
    v = view([])
    rails = {r["name"]: r for r in v["boards"][0]["rails"]}
    assert set(rails) == {"Battery pads", "5V pin", "3V3"}  # the 3V3 pin as an input is the 3V3 output
    assert (rails["Battery pads"]["lo"], rails["Battery pads"]["hi"]) == (3000, 4200)  # a LiPo's low end, assumed
    assert (rails["3V3"]["lo"], rails["3V3"]["kind"]) == (3300, "output") and v["boards"][0]["io"] == "3V3"
    assert flat(v["boards"][0]["power"])[:2] == [(0, "Battery pads", "3.0–4.2 V", ""), (1, "3V3", "3.3 V", "")]
    assert "low end 3.0 V assumed (LiPo)" in v["boards"][0]["power"][0]["why"]


def test_a_rail_from_a_power_part_takes_its_voltage_and_a_spelling():
    d = design([{"name": "1V8", "from": "3V3", "part": "tps7a02", "mv": 1800}, {"name": "5V", "from": "Battery pads", "mv": 5000}])
    assert [(r["id"], r["name"], r.get("part"), r["mv"], r["source"], r["checked"]) for r in d["rails"]] == [
        ("r1", "1V8", "TPS7A02", 1800, "you", True), ("r2", "5V", None, 5000, "you", True)]
    assert design([{"name": "3V3b", "from": "5V pin", "part": "TPS63021"}])["rails"][0]["mv"] == 3300  # one output
    for bad in ([{"name": "1V8", "from": "3V3", "part": "TLV755P"}],  # more than one output: which?
                [{"name": "1V8", "from": "3V3"}],  # typed without a voltage
                [{"name": "1V8", "from": "3V3", "part": "SHT4x", "mv": 1800}],  # not a power part
                [{"name": "1V8", "from": "1V8", "mv": 1800}],
                [{"name": "1V8", "from": "3V3", "mv": 1800}, {"name": "1v8", "from": "3V3", "mv": 1800}]):
        with pytest.raises((DesignError, ValueError)):
            design(bad)
    with pytest.raises(DesignError):
        design(pullups=[{"bus_no": 1, "rail": "3V3"}, {"bus_no": 1, "rail": "1V8"}])
    d = design(pullups=[{"bus_no": 1, "port": 2, "rail": "1V8"}, {"bus_no": 1, "rail": "3V3"}])
    assert d["pullups"] == [{"bus_no": 1, "rail": "3V3"}, {"bus_no": 1, "port": 2, "rail": "1V8"}]


def test_agents_rails_are_not_checked_until_a_person_ticks_them():
    d = design([V18], agent="Claude Code")
    assert (d["rails"][0]["source"], d["rails"][0]["agent"], d["rails"][0]["checked"]) == ("agent", "Claude Code", False)
    same = design([{**V18, "id": "r1"}], stored=d, agent="Claude Code")
    assert same["rails"][0]["checked"] is False
    ticked = design([{**V18, "id": "r1", "checked": True}], stored=d)
    assert (ticked["rails"][0]["source"], ticked["rails"][0]["checked"]) == ("agent", True)
    again = design([{**V18, "id": "r1"}], stored=ticked, agent="Claude Code")  # unchanged: stays checked
    assert again["rails"][0]["checked"] is True
    assert design([{**V18, "id": "r1", "mv": 1850}], stored=ticked, agent="Claude Code")["rails"][0]["checked"] is False


# the checks ----------------------------------------------------------------------------------------------------------
def test_nothing_set_says_what_it_assumed():
    v = view([part(1, "SHT4x", 0x44), part(2, "VEML7700", 0x10)])
    assert codes(v) == []
    assert checks(v, "note") == [
        ("no_pullup", "Bus 1 has no pull-up rail; assumed 3.3 V, the controller’s I/O voltage (3V3)."),
        ("assumed", "No supply rail set, assumed on 3V3: SHT4x, VEML7700.")]
    assert [(d, n, s) for d, n, _, s in flat(v["boards"][0]["i2c"])] == [
        (0, "ESP32-C6 pins", "ok"), (1, "bus 1", ""), (2, "SHT4x", "ok"), (2, "VEML7700", "ok")]


def test_a_1v8_chip_on_3v3_and_then_on_its_own_rail():
    v = view([part(1, "AS7343", 0x39, rail="3V3")])
    assert checks(v, "warn") == [("supply", "AS7343 runs on 1.7–1.98 V, but 3V3 gives 3.3 V.")]
    assert [f["fix"] for f in v["boards"][0]["checks"] if f["level"] == "warn"] == ["sensors"]
    v = view([part(1, "AS7343", 0x39, rail="1V8")], design([V18], [{"bus_no": 1, "rail": "3V3"}]))
    assert codes(v) == [] and checks(v, "note") == []  # its pins take 3.6 V: a 3.3 V bus is fine
    tree = flat(v["boards"][0]["power"])
    assert (2, "1V8", "1.8 V", "ok") in tree and (3, "AS7343", "", "ok") in tree
    assert v["boards"][0]["power"][0]["children"][0]["children"][0]["why"] == "TLV755P · your PCB"


def test_a_range_rail_is_checked_at_both_ends():
    v = view([part(1, "SHT4x", 0x44, rail="Battery pads")])
    assert checks(v, "warn") == [("supply", "SHT4x is on Battery pads, which reaches 4.2 V; it takes up to 3.6 V.")]
    v = view([part(1, "SHT3x", 0x44, rail="Battery pads")])  # 2.15-5.5 V: fits a LiPo
    assert codes(v) == []
    v = view([part(1, "INA219", 0x40, rail="Battery pads")])  # needs 3.0 V: a LiPo's 3.0 V is just enough
    assert codes(v) == []
    v = view([part(1, "HDC1080", 0x40, rail="1V8")], design([V18]))
    assert checks(v, "warn")[0] == ("supply", "HDC1080 runs on 2.7–5.5 V, but 1V8 gives 1.8 V.")


def test_an_io_supply_has_its_own_rail():
    imu = part(1, "ICM-20948", 0x68, rail="3V3")
    v = view([imu])
    assert checks(v, "warn") == [("io_supply", "ICM-20948's I/O supply (VDDIO) takes 1.71–1.95 V, but 3V3 gives 3.3 V.")]
    v = view([{**imu, "io_rail": "1V8"}], design([V18], [{"bus_no": 1, "port": None, "rail": "3V3"}]))
    assert codes(v) == []  # pins up to VDD + 0.5 V: the 3.3 V bus is fine, and 0.7 × 1.8 V reads high
    rows = [(n, d) for d, n, _, _ in flat(v["boards"][0]["power"])]
    assert rows.count(("ICM-20948", 2)) == 1 and ("ICM-20948", 3) in rows  # VDD on 3V3, VDDIO on 1V8
    tags = [n["tags"] for n in v["boards"][0]["power"][0]["children"][0]["children"] if n["label"] == "ICM-20948"]
    assert tags == [["VDD"]]


def test_pins_too_high_and_too_low_follow_the_pullups():
    sw = part(1, "TCA9548A", 0x70)
    bme = part(2, "BME280", 0x76, port=2)  # pins up to VDD + 0.3 V, high from 0.8 × VDD
    v = view([sw, bme], design([V18], [{"bus_no": 1, "rail": "5V pin"}]))
    assert checks(v, "warn") == [
        ("pins_high", "Switch port 2 (same as bus 1) is pulled up to 5.0 V; the BME280's pins take up to 3.6 V. Give "
                      "port 2 its own pull-ups on a rail the BME280 takes, or put it behind a level shifter."),
        ("ctl_pins_high", "Bus 1 is pulled up to 5.0 V; the ESP32-C6's pins take up to 3.6 V.")]
    assert [c["fix"] for c in v["boards"][0]["checks"] if c["level"] == "warn"] == ["power", "power"]
    v = view([sw, bme], design([V18], [{"bus_no": 1, "rail": "3V3"}, {"bus_no": 1, "port": 2, "rail": "1V8"}]))
    assert checks(v, "warn") == [
        ("pins_low", "Switch port 2 is pulled up to 1.8 V; the BME280 reads high only from 2.64 V. Pull port 2 up to "
                     "a rail the BME280 takes, or move the BME280 to another port.")]
    i2c = flat(v["boards"][0]["i2c"])
    assert (3, "port 2", "1.8 V", "") in i2c and (4, "BME280", "", "warn") in i2c  # under the switch


def test_a_bus_on_a_rail_that_isnt_there_and_a_part_on_one():
    v = view([part(1, "SHT4x", 0x44, rail="2V5")], design(pullups=[{"bus_no": 1, "rail": "1V2"}]))
    assert checks(v, "warn") == [
        ("no_rail", "SHT4x's supply is on 2V5, which isn't a rail on the XIAO ESP32C6."),
        ("no_pullup", "Bus 1 is pulled up to 1V2, which isn't a rail on the XIAO ESP32C6.")]
    assert ("2V5", "–", "warn") in [(n, val, s) for _, n, val, s in flat(v["boards"][0]["power"])]


def test_converters_input_headroom_and_output():
    v = view([], design([{"name": "1V8", "from": "3V3", "part": "AP2112", "mv": 1800},
                         {"name": "3V3b", "from": "Battery pads", "part": "AP2112", "mv": 3300},
                         {"name": "5V0", "from": "Battery pads", "part": "MCP1640", "mv": 5000},
                         {"name": "2V0", "from": "3V3", "part": "TPS62840", "mv": 2000},
                         {"name": "1V0", "from": "3V3", "part": "TPS62840", "mv": 1000}]))
    assert checks(v, "warn") == [
        ("headroom", "Below 3.7 V on Battery pads the AP2112 can't hold 3.3 V (dropout 0.4 V)."),
        ("conv_out", "1V0: the TPS62840 comes in 16 outputs from 1.8 to 3.3 V, not 1.0 V.")]
    tree = flat(v["boards"][0]["power"])
    assert (1, "3V3b", "3.3 V", "warn") in tree and (2, "1V8", "1.8 V", "ok") in tree
    # a boost can't step down; 12 V is too much for this LDO
    v = view([], design([{"name": "3V0", "from": "Battery pads", "part": "MCP1640", "mv": 3000},
                         {"name": "12V", "from": "5V pin", "mv": 12000},
                         {"name": "3V3b", "from": "12V", "part": "TPS7A02", "mv": 3300}]))
    assert checks(v, "warn") == [
        ("boost", "The MCP1640 only steps up, but Battery pads reaches 4.2 V, above its 3.0 V output."),
        ("conv_in", "The TPS7A02 takes up to 6.0 V in, but 12V gives 12.0 V.")]


def test_a_level_shifter_puts_its_parts_on_their_own_side():
    sh = part(1, "PCA9306", None, i2c=True, rail="3V3", io_rail="1V8")
    imu = part(2, "ICM-20948", 0x68, rail="3V3", io_rail="1V8", behind="s1")
    d = design([V18], [{"bus_no": 1, "rail": "3V3"}])
    v = view([sh, imu], d)
    assert codes(v) == []  # 1.8 V A side, 3.3 V B side: 1.5 V apart
    i2c = flat(v["boards"][0]["i2c"])
    assert [(dp, n, s) for dp, n, _, s in i2c] == [(0, "ESP32-C6 pins", "ok"), (1, "bus 1", ""), (2, "PCA9306", "ok"),
                                                   (3, "ICM-20948", "ok")]
    # the PCA9306's B side must be 0.6 V above its A side: 2.8 V to 3.3 V isn't
    v = view([{**sh, "io_rail": "2V8"}, imu], design([{"name": "2V8", "from": "3V3", "part": "TLV755P", "mv": 2800}],
                                                     [{"bus_no": 1, "rail": "3V3"}]))
    assert ("shift_gap", "PCA9306: its B side (3V3, 3.3 V) must be at least 0.6 V above its A side (2V8, 2.8 V).") in checks(v)
    # no parts side: a note, and the part behind isn't measured against anything
    v = view([{**sh, "io_rail": None}, {**imu, "io_rail": "1V8"}], d)
    assert ("shift_parts", "PCA9306's parts side has no rail set, so the parts behind it aren't checked.") in checks(v, "note")


def test_a_breakout_replaces_the_chips_ranges():
    as7 = part(1, "AS7343", 0x39, rail="5V pin", breakout={"vin": {"min_mv": 3000, "max_mv": 5500}, "pins_max_mv": 5500})
    v = view([as7])
    assert codes(v) == []  # its own regulator and level shifter
    v = view([{**as7, "breakout": {"vin": {"min_mv": 3000, "max_mv": 3600}}}])
    assert checks(v, "warn") == [("supply", "AS7343's breakout (VIN) takes 3.0–3.6 V, but 5V pin gives 5.0 V.")]
    v = view([{**as7, "breakout": {}}])
    assert checks(v, "note")[0] == ("no_data", "AS7343 is on a breakout without its ranges, so it isn't checked.")


def test_chips_without_voltages_and_plain_parts():
    v = view([part(1, "VL6180X", 0x29), {"id": "s2", "role": "soil", "name": "Soil probe", "bus": "none"}])
    assert ("no_data", "VL6180X has no voltages in the sensor library yet, so it isn't checked.") in checks(v, "note")
    assert not any("Soil" in m for _, m in checks(v))
    assert ("VL6180X", "none") in [(n, s) for _, n, _, s in flat(v["boards"][0]["i2c"])]


def test_fine_marks_hold_while_the_part_stays():
    as7 = part(1, "AS7343", 0x39, rail="3V3")
    v = view([as7])
    w = v["boards"][0]["checks"][0]
    d = set_fine({}, FineIn(check=w["code"], ref=w["ref"], on=w["on"], reason="a 1.8 V version on the breakout"),
                 voltages.refs(v))
    v = view([as7], d)
    assert v["boards"][0]["checks"][-1]["fine"] == "a 1.8 V version on the breakout"
    assert codes(v) == ["supply"] and v["boards"][0]["power"][0]["children"][0]["children"][0]["state"] == "ok"
    # the part moves to another rail: the mark doesn't hold any more
    v = view([{**as7, "rail": "5V pin"}], d)
    assert v["boards"][0]["checks"][0]["fine"] is None
    # undo; and nothing to mark on a part that has no warning
    assert set_fine(d, FineIn(check="supply", ref="s1", on=w["on"]), {"s1"})["fine"] == []
    with pytest.raises(DesignError):
        set_fine({}, FineIn(check="supply", ref="s9", on="x", reason="r"), voltages.refs(v))


def test_the_diff_against_the_revision_before():
    a = design([V18])
    b = design([{**V18, "id": "r1", "part": "TPS7A02"}, {"name": "5V", "from": "Battery pads", "mv": 5000}], stored=a)
    v = view([], b, before={"name": "Rev A", "power_design": a})
    assert [(r["name"], r["status"]) for r in v["rails"]] == [("1V8", "changed"), ("5V", "added")]
    assert v["before"] == "Rev A" and v["gone"] == []


def test_sensors_take_rails_shifters_and_breakouts():
    lib = CHIPS
    got = pj.check_sensors([{"chip": "PCA9306", "bus": "i2c", "rail": " 3V3 ", "io_rail": "1V8"},
                            {"chip": "ICM-20948", "bus": "i2c", "address": 0x68, "behind": "s1", "io_rail": "1V8",
                             "breakout": {"vin": {"min_mv": 3000, "max_mv": 5500}}}], lib)
    assert got[0] == {"id": "s1", "role": "shifter", "name": "", "chip": "PCA9306", "bus": "i2c", "notes": "",
                      "rail": "3V3", "io_rail": "1V8"}
    assert got[1]["behind"] == "s1" and got[1]["breakout"] == {"vin": {"min_mv": 3000, "max_mv": 5500}}
    assert pj.place(got[0]) == "I2C" and pj.clashes(got) == []
    assert pj.bus_chips(got) == {"m:104": {"name": "", "type": "ICM-20948"}}  # the shifter isn't a chip on the bus
    for bad in ([{"chip": "SHT4x", "bus": "i2c"}],  # an I2C part needs its address
                [{"chip": "PCA9306", "bus": "i2c", "address": 0x20}],  # a shifter has none
                [{"chip": "SHT4x", "bus": "i2c", "address": 0x44, "behind": "s2"}, {"chip": "SHT4x", "bus": "i2c", "address": 0x45}],
                [{"chip": "PCA9306", "bus": "i2c", "bus_no": 2}, {"chip": "SHT4x", "bus": "i2c", "address": 0x44, "behind": "s1"}],
                [{"chip": "SHT4x", "bus": "none", "behind": "s1"}]):
        with pytest.raises((pj.ProjectError, ValueError)):
            pj.check_sensors(bad, lib)


# the routes -----------------------------------------------------------------------------------------------------------
needs_db = pytest.mark.skipif(not URL, reason="needs TEST_DATABASE_URL (a TimescaleDB server)")


@needs_db
def test_power_routes(api):  # noqa: F811
    c, _cap, url = api
    assert sql(url, "SELECT column_default FROM information_schema.columns WHERE table_name = 'revisions' "
                    "AND column_name = 'power_design'")[0]["column_default"].startswith("'{}'")
    lib = {x["name"]: x["id"] for x in c.get("/api/controllers?kind=board").json()}
    p = c.post("/api/projects", json={"name": "Light node"}).json()
    rid = p["revisions"][0]["id"]
    assert c.post(f"/api/projects/{p['id']}/controllers", json={"revision_id": rid, "name": "C6 #1", "type_id": lib["XIAO ESP32C6"],
                                                                "power_input": "Battery pads"}).status_code == 200
    r = c.put(f"/api/revisions/{rid}/sensors", json=[{"chip": "AS7343", "bus": "i2c", "address": 0x39, "rail": "3V3"}])
    assert r.status_code == 200, r.text

    v = c.get(f"/api/revisions/{rid}/power").json()
    assert v["rails"] == [] and [x["code"] for x in v["boards"][0]["checks"] if x["level"] == "warn"] == ["supply"]
    r = c.put(f"/api/revisions/{rid}/power", json={"rails": [V18], "pullups": [{"bus_no": 1, "rail": "3V3"}]})
    assert r.status_code == 200, r.text
    assert r.json()["rails"][0]["id"] == "r1"
    assert c.put(f"/api/revisions/{rid}/power", json={"rails": [{"name": "1V8", "from": "3V3"}]}).status_code == 422

    # mark the AS7343 fine; a new revision copies the design and the mark
    w = r.json()["boards"][0]["checks"][0]
    r = c.put(f"/api/revisions/{rid}/power/fine", json={"check": w["code"], "ref": w["ref"], "on": w["on"], "reason": "a breakout"})
    assert r.status_code == 200 and r.json()["boards"][0]["checks"][0]["fine"] == "a breakout"
    p = c.post(f"/api/projects/{p['id']}/revisions", json={"name": "Rev B"}).json()
    rid_b = p["revisions"][0]["id"]
    b = c.get(f"/api/revisions/{rid_b}/power").json()
    assert b["before"] == "Rev A" and [(x["name"], x["status"]) for x in b["rails"]] == [("1V8", "same")]
    assert b["boards"][0]["checks"][0]["fine"] == "a breakout"

    # agents: only with the library switch, never fine marks
    agent = {"x-pst-client": "mcp", "x-pst-agent": "Claude Code"}
    body = {"rails": [*b["rails"], {"name": "5V", "from": "Battery pads", "mv": 5000}], "pullups": b["pullups"]}
    assert c.put(f"/api/revisions/{rid_b}/power", json=body, headers=agent).status_code == 403
    c.put("/api/mcp", json={"library": True})
    new = c.put(f"/api/revisions/{rid_b}/power", json=body, headers=agent).json()["rails"][-1]
    assert (new["source"], new["checked"]) == ("agent", False)
    assert c.put(f"/api/revisions/{rid_b}/power/fine", json={"check": "supply", "ref": "s1", "on": "x", "reason": "r"},
                 headers=agent).status_code == 403

    # Scratch has none
    scratch = next(x for x in c.get("/api/projects").json() if x["scratch"])
    srid = c.get(f"/api/projects/{scratch['id']}").json()["revisions"][0]["id"]
    assert c.put(f"/api/revisions/{srid}/power", json={"rails": []}).status_code == 409
