"""Projects: settings that resolve project → revision → controller, the power a controller may get, and a revision's
parts (ids, roles, the diff against the revision before, I2C clashes, the Bus panel's chip names)."""

import pytest

from api import projects as pj
from api.projects import ControllerIn, ProjectError, Sensor

LIB = {"sht4x": {"name": "SHT4x", "body": {"tags": ["temperature", "humidity"], "buses": [{"bus": "i2c"}]}},
       "hdc2010": {"name": "HDC2010", "body": {"tags": ["temperature", "humidity"], "buses": [{"bus": "i2c"}]}},
       "tca9548a": {"name": "TCA9548A", "body": {"category": "switch", "buses": [{"bus": "i2c"}]}},
       "veml7700": {"name": "VEML7700", "body": {"tags": ["light"], "buses": [{"bus": "i2c"}]}}}


def test_settings_resolve_project_revision_controller():
    p = {"profile_id": 1, "wake_threshold_ua": 5000, "log_baud": 115200, "streams": {"uart": {"use": "main"}}}
    r = {"overrides": {"wake_threshold_ua": 1000}}
    c = {"overrides": {"log_baud": 921600, "streams": {"usb": {"use": "main"}}}}
    s, src = pj.resolve(p, r, c)
    assert (s["profile_id"], s["wake_threshold_ua"], s["log_baud"]) == (1, 1000, 921600)
    assert src == {"profile_id": "project", "wake_threshold_ua": "revision", "log_baud": "controller",
                   "streams": {"uart": "project", "usb": "controller"}, "stream_baud": {}}
    # the controller's main log makes the project's one an extra log (one main log)
    assert s["streams"] == {"uart": {"use": "extra"}, "usb": {"use": "main"}}
    assert pj.resolve(p)[0]["wake_threshold_ua"] == 5000
    assert pj.check_overrides({"wake_threshold_ua": 200, "streams": {}}) == {"wake_threshold_ua": 200}
    with pytest.raises(ProjectError):
        pj.check_overrides({"streams": {"uart": {"use": "main"}, "usb": {"use": "main"}}})
    with pytest.raises(ValueError):
        pj.check_overrides({"voltage": 3})  # not something a level can override


def test_power_inputs_and_the_limit():
    board = {"power_inputs": [{"name": "battery pads", "min_mv": 3000, "max_mv": 4200, "charger": True},
                              {"name": "3V3 pin", "min_mv": 3000, "max_mv": 3600}]}
    ins = pj.power_inputs("board", board, None, {})
    assert [i["name"] for i in ins] == ["battery pads", "3V3 pin"]
    assert pj.limit_mv({"power_input": "3V3 pin", "max_mv": None}, ins) == 3600
    assert pj.limit_mv({"power_input": "battery pads", "max_mv": 4000}, ins) == 4000
    assert pj.limit_mv({"power_input": "", "max_mv": None}, ins) is None  # two inputs, none picked
    # a bare chip: the revision's power input, else the chip's supply range
    chip = {"voltage": {"min_mv": 1800, "max_mv": 3600}}
    assert pj.power_inputs("mcu", chip, chip, {"power": {"name": "battery", "min_mv": 3000, "max_mv": 4200}})[0]["max_mv"] == 4200
    assert pj.power_inputs("mcu", chip, chip, {})[0] == {"name": "supply", "min_mv": 1800, "max_mv": 3600, "charger": False}

    def ctl(**kw):
        return ControllerIn(**{"revision_id": 1, "name": "C6 #1", "type_id": 1, **kw})
    pj.check_controller(ctl(power_input="battery pads", voltage_mv=3700), "board", ins, [])
    for bad in (ctl(power_input="USB"), ctl(power_input="3V3 pin", voltage_mv=3700),
                ctl(power_input="battery pads", max_mv=4500), ctl(power_input="battery pads", voltage_mv=2800)):
        with pytest.raises(ProjectError):
            pj.check_controller(bad, "board", ins, [])


def test_a_bare_chip_or_module_revision_has_one_controller():
    other = [{"name": "C6 #1", "kind": "board", "type_name": "XIAO ESP32-C6"}]
    pj.check_controller(ControllerIn(revision_id=1, name="C6 #2", type_id=1), "board", [], other)
    with pytest.raises(ProjectError, match="one controller"):
        pj.check_controller(ControllerIn(revision_id=1, name="C6 PCB", type_id=2), "mcu", [], other)
    with pytest.raises(ProjectError, match="one controller"):
        pj.check_controller(ControllerIn(revision_id=1, name="C6 #2", type_id=1), "board", [],
                            [{"name": "C6 PCB", "kind": "module", "type_name": "ESP32-C6-MINI-1"}])


def test_parts_get_ids_roles_and_the_librarys_spelling():
    got = pj.check_sensors([{"chip": "sht4x", "bus": "i2c", "address": 0x44},
                            {"id": "s4", "name": "Soil probe", "role": "soil moisture"},
                            {"chip": "TCA9548A", "bus": "i2c", "address": 0x70, "switch": True}], LIB)
    assert [(s["id"], s["role"], s.get("chip")) for s in got] == [("s5", "temperature, humidity", "SHT4x"),
                                                                    ("s4", "soil moisture", None), ("s6", "switch", "TCA9548A")]
    for bad in ([{"chip": "Nope"}], [{"chip": "SHT4x", "bus": "spi"}], [{"bus": "i2c"}], [{"bus": "spi", "address": 3}],
                [{"id": "s1"}, {"id": "s1"}]):
        with pytest.raises((ProjectError, ValueError)):
            pj.check_sensors(bad, LIB)
    assert Sensor(name="", chip="SHT4x").label() == "SHT4x"


def test_a_revision_against_the_one_before():
    before = [{"id": "s1", "role": "temperature, humidity", "chip": "SHT4x", "bus": "i2c", "address": 0x44},
              {"id": "s2", "role": "switch", "chip": "TCA9548A", "bus": "i2c", "address": 0x70},
              {"id": "s3", "role": "light", "chip": "VEML7700", "bus": "i2c", "port": 0, "address": 0x10},
              {"id": "s4", "role": "soil moisture", "name": "Soil probe", "bus": "none"}]
    now = [{"id": "s9", "role": "temperature, humidity", "chip": "HDC2010", "bus": "i2c", "address": 0x40},  # new part, same role
           {"id": "s3", "role": "light", "chip": "VEML7700", "bus": "i2c", "address": 0x10},  # off the switch
           {"id": "s4", "role": "soil moisture", "name": "Soil probe", "bus": "none"},
           {"id": "s10", "role": "", "name": "Button", "bus": "none"}]
    status, removed = pj.diff(before, now)
    assert status == {"s9": {"status": "replaced", "was": "SHT4x"}, "s3": {"status": "moved", "was": "port 0 · 0x10"},
                      "s4": {"status": "same"}, "s10": {"status": "added"}}
    assert removed == [{"label": "TCA9548A", "role": "switch", "chip": "TCA9548A", "place": "0x70"}]
    assert pj.diff(None, now) == ({}, [])  # the first revision


def test_i2c_clashes():
    parts = [{"id": "s1", "name": "", "chip": "SHT4x", "bus": "i2c", "address": 0x44},
             {"id": "s2", "name": "Other", "chip": "SHT4x", "bus": "i2c", "address": 0x44},
             {"id": "s3", "name": "Light", "chip": "VEML7700", "bus": "i2c", "port": 0, "address": 0x10},
             {"id": "s4", "name": "Light 2", "chip": "VEML7700", "bus": "i2c", "port": 1, "address": 0x10},
             {"id": "s5", "name": "Light 3", "chip": "VEML7700", "bus": "i2c", "address": 0x10}]
    got = pj.clashes(parts, [{"name": "IMU", "bus": "i2c", "address": 0x6A}, {"name": "Other IMU", "bus": "i2c", "address": 0x44}])
    by = sorted((c["address"], tuple(c["ids"])) for c in got)
    # same bus: s1/s2 and s1/s2 against the board's own part; ports 0 and 1 don't clash, the main bus clashes with both
    assert by == [(0x10, ("s3", "s5")), (0x10, ("s4", "s5")), (0x44, ("s1",)), (0x44, ("s1", "s2")), (0x44, ("s2",))]
    assert any("while port 0 is open" in c["message"] for c in got)


def test_the_bus_panels_chip_names_round_trip():
    parts = [{"id": "s1", "role": "switch", "name": "", "chip": "TCA9548A", "bus": "i2c", "address": 112, "switch": True},
             {"id": "s2", "role": "light", "name": "VEML north", "chip": "VEML7700", "bus": "i2c", "port": 2, "address": 16},
             {"id": "s3", "role": "soil", "name": "Soil probe", "bus": "none"}]
    chips = pj.bus_chips(parts)
    assert chips == {"m:112": {"name": "", "type": "TCA9548A", "switch": True}, "2:16": {"name": "VEML north", "type": "VEML7700"}}
    # the Bus panel renames one, adds one and drops the switch; the probe without a bus stays
    out = pj.from_bus_chips(parts, {"2:16": {"name": "VEML south", "type": "VEML7700"}, "m:68": {"name": "", "type": "SHT4x"}})
    assert [(s.get("id"), s.get("name"), s.get("chip")) for s in out] == [
        ("s2", "VEML south", "VEML7700"), ("s3", "Soil probe", None), (None, "", "SHT4x")]
    assert out[1]["role"] == "soil" and out[0]["role"] == "light"
    with pytest.raises(ProjectError):
        pj.from_bus_chips([], {"x:1": {}})


def test_busnames_get_the_same_chips_as_before():
    from test_busnames import CHIPS, SENSORS
    assert pj.bus_chips(SENSORS) == CHIPS


def test_stream_uses_merge_per_field_and_level():
    """A revision or controller may change only a source's speed, or only its use; each keeps the other from above."""
    p = {"log_baud": 115200, "streams": {"analyzer:uart0": {"use": "main", "baud": 230400}, "usb": {"use": "extra"}}}
    r = {"overrides": {"streams": {"analyzer:uart0": {"baud": 921600}}}}
    c = {"overrides": {"streams": {"analyzer:uart0": {"use": "extra"}, "uart": {"use": "main"}}, "log_baud": 9600}}
    s, src = pj.resolve(p, r, c)
    assert s["streams"]["analyzer:uart0"] == {"use": "extra", "baud": 921600}
    assert src["streams"]["analyzer:uart0"] == "controller" and src["stream_baud"]["analyzer:uart0"] == "revision"
    assert s["streams"]["uart"] == {"use": "main"} and s["log_baud"] == 9600
    # an override with only a speed is fine; one without use or speed, or the project's without a use, isn't
    assert pj.check_overrides({"streams": {"uart": {"baud": 9600}}}) == {"streams": {"uart": {"baud": 9600}}}
    with pytest.raises(ProjectError):
        pj.check_overrides({"streams": {"uart": {}}})
    with pytest.raises(ProjectError):
        pj.check_streams({"uart": {"baud": 9600}})


def test_the_logs_tab_per_level():
    p = {"id": 1, "name": "Garden node", "log_baud": 115200, "streams": {"analyzer:uart0": {"use": "main"}}}
    r = {"id": 2, "name": "Rev B", "overrides": {}}
    c1 = {"id": 3, "name": "C6 #1", "overrides": {}}
    c2 = {"id": 4, "name": "RP2040", "overrides": {"log_baud": 921600, "streams": {"uart": {"use": "main"}}}}
    proj, rev, a, b = pj.streams_view(p, r, [c1, c2])
    assert [x["level"] for x in (proj, rev, a, b)] == ["project", "revision", "controller", "controller"]
    # the project's main log makes the default one (the UART adapter) an extra log; both follow the log speed
    assert proj["streams"] == {"uart": {"use": "extra", "baud": 115200}, "usb": {"use": "off"},
                               "analyzer:uart0": {"use": "main", "baud": 115200}}
    assert proj["from"] == {"uart": "default", "usb": "default", "analyzer:uart0": "project"}
    assert proj["baud_from"] == {"uart": "log", "usb": "default", "analyzer:uart0": "log"}
    assert (proj["set"], proj["log_baud_set"]) == (p["streams"], 115200)
    assert a["streams"] == proj["streams"] and a["set"] == {} and a["log_baud_set"] is None
    # RP2040's own main log: the project's becomes an extra log there; its own log speed
    assert b["streams"]["uart"] == {"use": "main", "baud": 921600} and b["from"]["uart"] == "controller"
    assert b["streams"]["analyzer:uart0"]["use"] == "extra" and (b["log_baud"], b["log_baud_from"]) == (921600, "controller")


class FakeDb:
    """projects, revisions and controllers in memory, answering the queries the Logs and buses routes make."""

    def __init__(self):
        self.p = {1: {"id": 1, "name": "Garden node", "notes": "", "profile_id": None, "wake_threshold_ua": 5000,
                      "log_baud": 115200, "streams": {}}}
        self.r = {2: {"id": 2, "project_id": 1, "name": "Rev A", "status": "current", "overrides": {}, "sensors": []}}
        self.c = {3: {"id": 3, "revision_id": 2, "name": "C6 #1", "overrides": {}},
                  4: {"id": 4, "revision_id": 2, "name": "RP2040", "overrides": {}}}

    async def q_one(self, sql, params=()):
        rows = await self.q_all(sql, params)
        return rows[0] if rows else None

    async def q_all(self, sql, params=()):
        import re as _re
        val = lambda x: x.obj if hasattr(x, "obj") else x  # noqa: E731 (Jsonb)
        if sql.startswith("UPDATE projects SET streams"):
            self.p[params[2]].update(streams=val(params[0]), log_baud=params[1])
            return [{"id": params[2]}]
        if m := _re.match(r"UPDATE (revisions|controllers) SET overrides", sql):
            getattr(self, m[1][0])[params[1]]["overrides"] = val(params[0])
            return [{"id": params[1]}]
        if "FROM projects WHERE id" in sql:
            return [dict(self.p[params[0]])] if params[0] in self.p else []
        if "FROM revisions WHERE project_id" in sql:
            return [dict(r) for r in self.r.values() if r["project_id"] == params[0]]
        if "FROM revisions WHERE id = %s AND project_id" in sql:
            return [dict(r) for r in self.r.values() if r["id"] == params[0] and r["project_id"] == params[1]]
        if "FROM controllers WHERE revision_id = %s" in sql:
            return [dict(c) for c in self.c.values() if c["revision_id"] == params[0]]
        if "FROM controllers WHERE id" in sql:
            return [dict(self.c[params[0]])] if params[0] in self.c else []
        raise AssertionError(sql)


def test_the_logs_tab_routes():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    class Jsonb:
        def __init__(self, obj):
            self.obj = obj

    db, pushed, rec = FakeDb(), [], {"on": False}

    async def bench_id():
        return 3

    async def bench_changed(cid):
        pushed.append(cid)

    async def recording():
        return rec["on"]

    async def sources():
        return [{"id": "uart", "kind": "serial", "label": "UART adapter", "present": True},
                {"id": "analyzer:i2c", "kind": "bus", "label": "I2C", "present": True}]

    app = FastAPI()
    pj.setup(app, pj.Deps(db.q_one, db.q_all, Jsonb, None, bench_id, bench_changed, recording, None, sources))
    c = TestClient(app)
    got = c.get("/api/projects/1/streams").json()
    assert got["revision"]["name"] == "Rev A" and [lv["name"] for lv in got["levels"]] == ["Garden node", "Rev A", "C6 #1", "RP2040"]
    assert [lv["on_bench"] for lv in got["levels"]] == [False, False, True, False]
    assert [s["id"] for s in got["sources"]] == ["uart", "analyzer:i2c", "usb"]  # usb: named by the defaults, not here now
    assert got["sources"][2]["present"] is False

    # the project: the analyzer's UART is the main log; the bench board gets it at once
    body = {"level": "project", "streams": {"analyzer:uart0": {"use": "main"}}, "log_baud": 230400}
    got = c.put("/api/projects/1/streams", json=body).json()
    assert db.p[1]["streams"] == {"analyzer:uart0": {"use": "main"}} and db.p[1]["log_baud"] == 230400
    assert got["levels"][2]["streams"]["analyzer:uart0"] == {"use": "main", "baud": 230400} and pushed == [3]
    # a controller that isn't on the bench: its own, nothing pushed
    body = {"level": "controller", "id": 4, "streams": {"uart": {"use": "main"}, "analyzer:uart0": {"baud": 9600}}}
    got = c.put("/api/projects/1/streams", json=body).json()
    assert db.c[4]["overrides"] == {"streams": {"uart": {"use": "main"}, "analyzer:uart0": {"baud": 9600}}}
    assert got["levels"][3]["streams"]["analyzer:uart0"] == {"use": "extra", "baud": 9600} and pushed == [3]
    # back to the project's: the override goes
    c.put("/api/projects/1/streams", json={"level": "controller", "id": 4, "streams": {}})
    assert db.c[4]["overrides"] == {}
    # the revision's log speed; while recording, a change the bench board would get is refused, others aren't
    rec["on"] = True
    assert c.put("/api/projects/1/streams", json={"level": "revision", "id": 2, "log_baud": 9600}).status_code == 409
    assert c.put("/api/projects/1/streams", json={"level": "controller", "id": 4, "log_baud": 9600}).status_code == 200
    rec["on"] = False
    assert c.put("/api/projects/1/streams", json={"level": "revision", "id": 2, "log_baud": 9600}).status_code == 200
    assert db.r[2]["overrides"] == {"log_baud": 9600} and pushed == [3, 3]
    # bad ones
    for bad in ({"level": "project", "streams": {}},  # no log speed
                {"level": "project", "streams": {"uart": {"use": "main"}, "usb": {"use": "main"}}, "log_baud": 9600},
                {"level": "controller", "id": 4, "streams": {"uart": {"use": "loud"}}},
                {"level": "controller", "id": 4, "streams": {"Not An Id": {"use": "off"}}}):
        assert c.put("/api/projects/1/streams", json=bad).status_code == 422, bad
    assert c.put("/api/projects/1/streams", json={"level": "controller", "id": 99, "streams": {}}).status_code == 404
    assert c.put("/api/projects/1/streams", json={"level": "revision", "id": 2}, headers={"x-pst-client": "mcp"}).status_code == 403


def test_batteries_and_the_one_a_revision_uses():
    got = pj.check_batteries([{"name": "1000 mAh LiPo", "capacity_mah": 1000}, {"id": "b4", "name": "2× AA", "capacity_mah": 2500}])
    assert got == [{"id": "b5", "name": "1000 mAh LiPo", "capacity_mah": 1000, "default": True},  # none marked: the first
                   {"id": "b4", "name": "2× AA", "capacity_mah": 2500, "default": False}]
    assert pj.check_batteries([]) == []
    for bad in ([{"name": "a", "capacity_mah": 1, "default": True}, {"name": "b", "capacity_mah": 1, "default": True}],
                [{"name": "a", "capacity_mah": 1}, {"name": "A", "capacity_mah": 2}],
                [{"id": "b1", "name": "a", "capacity_mah": 1}, {"id": "b1", "name": "b", "capacity_mah": 1}],
                [{"name": "a", "capacity_mah": 0}], [{"name": " a", "capacity_mah": 1}], [{"id": "x", "name": "a", "capacity_mah": 1}],
                [{"name": f"b {i}", "capacity_mah": 1} for i in range(21)]):
        with pytest.raises((ProjectError, ValueError)):
            pj.check_batteries(bad)
    p = {"batteries": got}
    assert pj.battery_of(p) == {"id": "b5", "name": "1000 mAh LiPo", "capacity_mah": 1000, "from": "project"}
    assert pj.battery_of(p, {"overrides": {"battery": "b4"}}) == {"id": "b4", "name": "2× AA", "capacity_mah": 2500, "from": "revision"}
    assert pj.battery_of(p, {"overrides": {"battery": "b9"}})["id"] == "b5"  # gone: the default
    assert pj.battery_of({"batteries": []}, {"overrides": {}}) is None
