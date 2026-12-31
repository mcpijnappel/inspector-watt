import asyncio
import json

import httpx
import pytest
from pydantic import ValidationError

from types import SimpleNamespace

from pst_mcp import hardware, modules, server
from pst_mcp.auth import TokenGate
from pst_mcp.client import Api, ApiError, allowed

SESSIONS = [
    {"id": 2, "name": "1 day test", "notes": "soak", "kind": "soak", "status": "stopped", "started_at": "2026-11-01T10:00:00Z",
     "duration_s": 86400, "avg_current_a": 0.0022, "charge_c": 192, "project_name": "Garden node", "revision_name": "Rev B", "controller_name": "C6 #1", "profile_id": 1, "wakes": 141},
    {"id": 1, "name": "first test", "notes": "", "kind": "detail", "status": "stopped", "started_at": "2026-10-31T10:00:00Z",
     "duration_s": 3600, "avg_current_a": 0.009, "charge_c": 33, "project_name": "Door sensor", "revision_name": "Rev A", "controller_name": "RP2040", "profile_id": 1, "wakes": 49},
]


CONTROLLER = {"id": 1, "name": "C6 #1", "type": {"name": "XIAO ESP32C6", "kind": "board", "mcu": "ESP32-C6", "flash_family": "esp32"},
              "power_input": "Battery pads", "voltage_mv": 3700, "limit_mv": 4200, "notes": "", "on_bench": True,
              "settings": {"profile_id": 1, "wake_threshold_ua": 5000, "log_baud": 115200, "streams": {}},
              "from": {"profile_id": "project", "wake_threshold_ua": "project", "log_baud": "project", "streams": {}},
              "sessions": 3, "last_session": {"id": 2}}
BENCH = {"controller": CONTROLLER, "revision": {"id": 9, "name": "Rev B", "status": "current"},
         "project": {"id": 4, "name": "Garden node"}, "settings": CONTROLLER["settings"], "from": CONTROLLER["from"],
         "label": "Garden node · C6 #1"}
PROJECT = {"id": 4, "name": "Garden node", "notes": "", "profile_id": 1, "phases": ["Boot", "Sleep"], "wake_threshold_ua": 5000,
           "log_baud": 115200, "streams": {}, "sessions": 3, "revisions": [
               {"id": 9, "name": "Rev B", "status": "current", "before": "Rev A", "notes": "", "overrides": {}, "power": None,
                "sessions": 3, "single": False, "controllers": [CONTROLLER], "removed": [{"label": "TCA9548A"}],
                "clashes": [], "sensors": [{"id": "s1", "chip": "SHT4x", "bus": "i2c", "address": 68, "place": "0x44", "status": "replaced", "was": "HDC2010"}]},
               {"id": 8, "name": "Rev A", "status": "retired", "before": None, "notes": "", "overrides": {}, "power": None,
                "sessions": 0, "single": False, "controllers": [], "removed": [], "clashes": [], "sensors": []}]}


def instruments() -> list[dict]:
    """GET /api/instruments: a bench with a PPK2 (STATE["ppk2"]) or without one, the board's USB and the analyzer."""
    def one(id, label, on, provides, **more):
        return {"id": id, "label": label, "module": None, "on_bench": on, "state": "ok" if on else "none",
                "detail": "fine" if on else "not on this bench", "error": None, "port": None, "provides": provides, **more}
    return [one("ppk2", "PPK2", STATE["ppk2"], [{"kind": "current", "id": "current", "label": "Current"},
                                                {"kind": "power", "id": "power", "label": "Power", "can_switch": True, "can_set": True}]),
            one("uart", "UART adapter", False, [{"kind": "serial", "id": "uart", "label": "UART"}]),
            one("usb", "Board USB", True, [{"kind": "serial", "id": "usb", "label": "USB"}]),
            one("analyzer", "Logic analyzer", True, [{"kind": "bus", "id": "i2c", "label": "I2C"}], module="analyzer")]


def fake_api(calls):
    def handler(req: httpx.Request) -> httpx.Response:
        calls.append((req.method, req.url.path, dict(req.url.params.multi_items()), req.content))
        p = req.url.path
        if p in ("/api/sessions", "/api/device/sessions/save-buffer") and req.method == "POST" and STATE["bench_empty"]:
            return httpx.Response(409, json={"detail": "nothing is on the bench: put a board on the bench first, one of a "
                                                       "project's controllers, or a board in Scratch for a quick test, so the "
                                                       "session knows its project"})
        if p in ("/api/sessions", "/api/device/sessions/save-buffer") and req.method == "POST":
            return httpx.Response(200, json={"session": {"id": 9}})
        if p == "/api/sessions":
            return httpx.Response(200, json=SESSIONS)
        if p == "/api/sessions/2/battery":
            return httpx.Response(200, json={"measured": {"days": 18.8}, "params": req.url.params.get_list("without")})
        if p == "/api/sessions/2/lines":
            src = req.url.params.get("source") or "uart"
            return httpx.Response(200, json=[{"t": 1.5, "wall": "2026-11-01T10:00:01Z", "text": f"line {i}", "sample_idx": 1,
                                              "source": src} for i in range(3)])
        if p == "/api/sessions/2/phases/test":
            return httpx.Response(200, json={"cycles": 141, "found": [141, 36]})
        if p == "/api/device/status":
            return httpx.Response(200, json={"time": 1000.0, "instruments": instruments()[:3],
                                             "meter": {"label": "PPK2", "connected": True, "streaming": True} if STATE["ppk2"] else None,
                                             "power": {"by": "ppk2", "can_switch": True, "on": True, "voltage_mv": 3700,
                                                       "voltage_from": "reported", "max_mv": 4200, "mode": "source"} if STATE["ppk2"]
                                             else {"by": "other", "can_switch": False, "on": None},
                                             "timeline": {"clock": "meter" if STATE["ppk2"] else "pc"},
                                             "sources": {"uart": {"label": "UART", "use": "main", "lines": 3, "port": "/dev/x"},
                                                         "usb": {"label": "USB", "use": "off", "lines": 0, "present": True}},
                                             "main_log": "uart", "buffer": {"start_idx": 0, "end_idx": 2_000_000,
                                                                              "end_wall": 1000.0, "sample_period_s": 1e-5}})
        if p == "/api/device/buffer/stats":
            return httpx.Response(200, json={"mean_a": 0.002, "max_a": 0.05, "min_a": 1e-6, "charge_c": 0.02, "lost": 0})
        if p == "/api/device/buffer/window":
            return httpx.Response(200, json={"start": 1_000_000, "bin_samples": 250_000, "mean": [1e-3] * 4, "min": [0] * 4, "max": [2e-3] * 4})
        if p == "/api/device/sources/uart/lines":
            return httpx.Response(200, json=[{"seq": i, "wall": w, "text": f"l{i}"} for i, w in enumerate([980.0, 995.0, 999.5])])
        if p == "/api/modules":
            return httpx.Response(200, json=[{"name": "analyzer", "installed": STATE["analyzer"],
                                              "module": {"provides": [{"kind": "bus", "id": "i2c"}]}}])
        if p == "/api/mcp/auth":
            return httpx.Response(200, json={"lan": False, "token": None, "hardware": STATE["hardware"], "delete": STATE["delete"]})
        if p == "/api/agents/requests" and req.method == "POST":
            return httpx.Response(200, json={"status": STATE["ask"], "request": {"id": 7}})
        if p == "/api/agents/deletions" and req.method == "POST":
            return httpx.Response(200, json=DELETION)
        if p == "/api/agents/deletions/4":  # one answer after the other, the last one stays
            return httpx.Response(200, json=DELETION | (STATE["deletion"].pop(0) if len(STATE["deletion"]) > 1 else STATE["deletion"][0]))
        if p == "/api/agents/requests/7":
            return httpx.Response(200, json={"id": 7, "status": STATE["answer"]})
        if p == "/api/agents/actions":
            return httpx.Response(200, json={"ok": True})
        if p == "/api/sessions/2/cycles":
            return httpx.Response(200, json={"index": 3, "start_s": 180.5, "end_s": 181.25})
        if p == "/api/sessions/2/bus/named":
            return httpx.Response(200, json={"messages": [{"t_s": 180.6, "chip": "SHT4x", "kind": "cmd"}], "more": False})
        if p == "/api/bench":
            return httpx.Response(200, json=BENCH)
        if p == "/api/bench/wiring":
            return httpx.Response(200, json=WIRING if STATE["analyzer"] else {"analyzer": False, "clips": [], "moves": [], "checks": []})
        if p == "/api/projects":
            return httpx.Response(200, json=[{"id": 4, "name": "Garden node", "notes": "", "revisions": [
                {"id": 9, "name": "Rev B", "status": "current"}, {"id": 8, "name": "Rev A", "status": "retired"}],
                "current": "Rev B", "controllers": [{"id": 1, "name": "C6 #1", "type_name": "XIAO ESP32C6"}],
                "sessions": 3, "last_session_at": None}])
        if p == "/api/projects/4":
            return httpx.Response(200, json=PROJECT)
        if p == "/api/revisions/9/sensors":
            if req.method == "PUT":
                return httpx.Response(200, json=json.loads(req.content))
            return httpx.Response(200, json=[{"id": "s1", "role": "temperature, humidity", "name": "", "chip": "SHT4x", "bus": "i2c", "address": 68},
                                             {"id": "s2", "role": "light", "name": "old", "chip": "VEML7700", "bus": "i2c", "port": 0, "address": 16}])
        if p == "/api/revisions/9/pins":
            if req.method == "PUT":
                sent = json.loads(req.content)
                STATE["pins_put"] = (sent, req.headers.get("x-pst-agent"))
                return httpx.Response(200, json={**PIN_MAP, "uses": [{**u, "id": u.get("id") or "u9", "source": "agent",
                                                                       "agent": req.headers.get("x-pst-agent"), "checked": False}
                                                                      for u in sent["uses"]],
                                                 "points": [{**x, "id": x.get("id") or "x9", "label": x["signal"]}
                                                            for x in sent.get("points", PIN_MAP["points"])]})
            return httpx.Response(200, json=PIN_MAP)
        if p == "/api/revisions/9/power":
            if req.method == "PUT":
                sent = json.loads(req.content)
                STATE["power_put"] = (sent, req.headers.get("x-pst-agent"))
                return httpx.Response(200, json={**POWER, "rails": [{**r, "id": r.get("id") or "r9", "source": "agent",
                                                                     "agent": req.headers.get("x-pst-agent"), "checked": False}
                                                                    for r in sent["rails"]], "pullups": sent["pullups"]})
            return httpx.Response(200, json=POWER)
        if p == "/api/chips" and req.method == "GET":
            return httpx.Response(200, json=[{"id": 3, "name": "SHT4x", "body": {"name": "SHT4x", "buses": [{"bus": "i2c", "addresses": [68], "style": "commands"}]},
                                              "source": "built-in", "agent": None, "checked": False, "boards": []}])
        if p == "/api/chips/3" and req.method == "PUT":
            return httpx.Response(200, json={"name": "SHT4x", "checked": False, "boards": []})
        if p == "/api/chips" and req.method == "POST":
            return httpx.Response(200, json={"name": json.loads(req.content)["name"], "checked": False})
        if p == "/api/revisions/9/bus-chips":
            return httpx.Response(200, json={"m:68": {"type": "SHT4x"}, "0:16": {"name": "old"}})
        if p == "/api/controllers" and req.method == "GET":
            rows = [CTL_MCU, CTL_BOARD]
            kind = req.url.params.get("kind")
            return httpx.Response(200, json=[r for r in rows if not kind or r["kind"] == kind])
        if p == "/api/controllers/6" and req.method == "GET":
            return httpx.Response(200, json={**CTL_BOARD, "body": {"kind": "board", "name": "XIAO ESP32C6", "based_on": "ESP32-C6",
                                                                   "pins": [{"pin": "D0", "gpio": "GPIO0"}, {"pin": "3V3"}]},
                                             "gpios": [{"name": "GPIO0", "can": ["adc", "wake"], "adc": "ADC1_CH0", "options": ["I2C0 SDA"]}], "problems": [],
                                             "features": [{"kind": "pwm", "name": "LED PWM (LEDC)", "count": "6 channels", "pins": "any"}],
                                             "layout": {"left": ["D0", "D1"], "right": ["5V", "GND", "3V3"], "top": [], "bottom": [],
                                                        "back": [], "usb": "top", "other": [], "from": "footprint", "source": "Seeed"}})
        if p in ("/api/controllers", "/api/controllers/6") and req.method in ("POST", "PUT"):
            return httpx.Response(200, json={"name": json.loads(req.content)["name"], "checked": False, "mcu": "ESP32-C6"})
        if p == "/api/instruments":
            return httpx.Response(200, json=instruments())
        if p in ("/api/device/power", "/api/device/meter/stream"):
            return httpx.Response(200, json={})
        if p == "/api/last-session-config":
            return httpx.Response(200, json={"name": "last", "config": {"kind": "detail", "voltage_mv": 3700}})
        if p == "/api/profiles/1" and req.method == "PUT":
            return httpx.Response(422, json={"detail": "cycle type 'x': no phase called 'Nope'"})
        return httpx.Response(404, json={"detail": "not found"})
    return handler


PIN_MAP = {
    "revision": {"id": 9, "name": "Rev B"}, "before": "Rev A",
    "points": [{"id": "x1", "at": "J1-3", "group": "J1", "signal": "u1", "notes": "", "source": "you", "checked": True,
                "label": "SDA", "use": "u1", "pin": "D4", "kind": "i2c_sda"},
               {"id": "x2", "at": "TP1", "group": "", "signal": "gnd", "notes": "", "source": "you", "checked": True,
                "label": "GND", "use": None, "pin": None, "kind": None}],
    "uses": [{"id": "u1", "pin": "D4", "name": "SDA", "kind": "i2c_sda", "for": [], "notes": "", "source": "you", "checked": True,
              "status": "same"},
             {"id": "u2", "pin": "D9", "name": "LED data", "kind": "output", "for": ["s1"], "notes": "", "source": "agent",
              "agent": "claude-code", "checked": False, "status": "moved", "was": "D3"}],
    "gone": [{"name": "Battery voltage", "pin": "D0", "kind": "analog"}],
    "sensors": [{"id": "s1", "label": "SHT4x", "bus": "i2c"}, {"id": "s2", "label": "old", "bus": "i2c"}],
    "boards": [{"type_id": 6, "name": "XIAO ESP32C3", "kind": "board", "mcu": "ESP32-C3", "controllers": ["C3 #1"], "layout": None,
                "pins": [{"pin": "D9", "gpio": "GPIO9", "can": ["pwm", "strap"], "onboard": ["BOOT button"]},
                         {"pin": "D0", "gpio": "GPIO2", "can": ["pwm", "adc", "wake", "strap"], "adc": "ADC1_CH2"}, {"pin": "5V", "gpio": None, "can": []},
                         {"pin": "D4", "gpio": "GPIO6", "can": [], "options": ["I2C1 SDA", "PWM3 A"]}],
                "features": [{"kind": "pwm", "name": "LED PWM (LEDC)", "pins": "any"}, {"kind": "i2c", "name": "LP I2C", "pins": {"SDA": ["GPIO6"]}}],
                "checks": [{"code": "onboard", "level": "warn", "use": "u2", "pin": "D9", "message": "LED data is on D9 (GPIO9), which the XIAO ESP32C3's own BOOT button uses.", "fine": None},
                           {"code": "strap", "level": "warn", "use": "u2", "pin": "D9", "message": "LED data is on D9 (GPIO9), a strapping pin.", "fine": "pulled up"}]}],
    "checks": [{"code": "no_i2c", "level": "note", "use": None, "pin": None, "message": "no SCL", "fine": None}],
}
def _node(label, children=(), **x):
    return {"label": label, "why": "", "value": "", "tags": [], "state": "", "kind": "part", "ref": None,
            "children": list(children), **x}


POWER = {
    "revision": {"id": 9, "name": "Rev B"}, "before": "Rev A",
    "rails": [{"id": "r1", "name": "1V8", "from": "3V3", "part": "TLV755P", "mv": 1800, "source": "you", "checked": True,
               "status": "added"}],
    "gone": [], "pullups": [{"bus_no": 1, "rail": "3V3"}],
    "parts": [{"id": "s1", "label": "SHT4x", "chip": "SHT4x", "bus": "i2c", "rail": "3V3"},
              {"id": "s2", "label": "old", "chip": "VEML7700", "bus": "i2c"},
              {"id": "s3", "label": "Soil probe", "chip": None, "bus": "none"}],
    "boards": [{"type_id": 6, "name": "XIAO ESP32C6", "kind": "board", "controllers": ["C6 #1"], "mcu": "ESP32-C6", "io": "3V3",
                "rails": [], "power": [_node("Battery pads", [_node("3V3", [_node("1V8", value="1.8 V", state="ok", why="TLV755P · your PCB"),
                                                                             _node("SHT4x", tags=["VDD"], state="ok")],
                                                                    value="3.3 V")], value="3.0–4.2 V", why="board · feeds it")],
                "i2c": [], "checks": [
                    {"code": "supply", "level": "warn", "message": "AS7343 runs on 1.7–1.98 V, but 3V3 gives 3.3 V.", "ref": "s2",
                     "on": "x", "fix": "sensors", "fine": None},
                    {"code": "assumed", "level": "note", "message": "No supply rail set, assumed on 3V3: old.", "ref": None,
                     "on": "", "fix": "sensors", "fine": None}]}],
}
CTL_MCU = {"id": 5, "kind": "mcu", "name": "ESP32-C6", "vendor": "Espressif", "based_on": None, "mcu": "ESP32-C6",
           "flash_family": "esp32", "source": "built-in", "agent": None, "checked": True, "used_by": ["XIAO ESP32C6"]}
CTL_BOARD = {"id": 6, "kind": "board", "name": "XIAO ESP32C6", "vendor": "Seeed Studio", "based_on": "ESP32-C6",
             "mcu": "ESP32-C6", "flash_family": "esp32", "source": "built-in", "agent": None, "checked": True, "used_by": []}
WIRING = {"analyzer": True, "board": "Garden node · C6 #1", "revision": "Rev B", "ground": "TP1", "check": {},
          "clips": [{"channel": "D1", "name": "ch 1", "signal": "i2c_sda", "label": "I2C SDA", "short": "SDA",
                     "use": {"id": "u1", "name": "SDA", "pin": "D4"}, "at": "J1-3", "on": "point", "reads": "ok",
                     "move": {"from": "D4", "to": "J1-3"}},
                    {"channel": "D2", "name": "ch 2", "signal": "uart0_rx", "label": "UART (board's TX)", "short": "TX",
                     "use": None, "at": None, "on": None, "reads": None, "move": None}],
          "moves": [{"channel": "D1", "name": "ch 1 (SDA)", "from": "D4", "to": "J1-3"}],
          "checks": [{"code": "lacks", "level": "note", "channel": "D2", "message": "ch 2 (TX) reads UART, but Rev B has none."}]}
STATE = {"delete": False, "deletion": [], "hardware": False, "ask": "pending", "answer": "allowed", "analyzer": True, "bench_empty": False, "ppk2": True}


@pytest.fixture
def calls(monkeypatch):
    calls = []
    STATE.update(delete=False, deletion=[], hardware=False, ask="pending", answer="allowed", analyzer=True, bench_empty=False, ppk2=True)
    a = Api(base_url="http://api", transport=httpx.MockTransport(fake_api(calls)))
    monkeypatch.setattr(server, "api", a)
    monkeypatch.setattr(server, "hw", hardware.Hardware(a))
    monkeypatch.setattr(server, "jobs", server.Jobs(a))
    monkeypatch.setattr(server, "modules", modules.Modules(a))
    monkeypatch.setattr(hardware, "POLL_S", 0.01)
    return calls


def fake_ctx(session_id="abc-session-123", lan_ip=None):
    headers = {"mcp-session-id": session_id} if session_id else {}
    if lan_ip:
        headers.update({"x-pst-via": "web", "x-real-ip": lan_ip})
    info = SimpleNamespace(name="claude-code", version="2.1.300")

    async def info_msg(_m):
        pass
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(headers=headers),
                                                           session=SimpleNamespace(client_params=SimpleNamespace(clientInfo=info))),
                           info=info_msg)


def run(coro):
    return asyncio.run(coro)


def test_list_sessions_filters(calls):
    r = run(server.list_sessions(project="garden"))
    assert [s["id"] for s in r["sessions"]] == [2] and r["total"] == 1 and r["sessions"][0]["controller"] == "C6 #1"
    assert [s["id"] for s in run(server.list_sessions(controller="rp2040"))["sessions"]] == [1]
    assert run(server.list_sessions(revision="rev b"))["total"] == 1
    assert run(server.list_sessions(kind="detail"))["sessions"][0]["id"] == 1


def test_search_log_and_battery_params(calls):
    r = run(server.search_log(2, contains="line", limit=2))
    assert len(r["lines"]) == 2 and r["more"] is True and r["lines"][0]["t_s"] == 1.5
    assert calls[-1][2]["q"] == "line" and calls[-1][2]["limit"] == "3" and "source" not in calls[-1][2]  # main log
    assert run(server.search_log(2, source="usb"))["source"] == "usb" and calls[-1][2]["source"] == "usb"
    b = run(server.battery_life(2, 1000, without_phases=["WiFi connect", "Poll"]))
    assert b["params"] == ["WiFi connect", "Poll"]  # repeated query parameter
    assert "sleep_s" not in calls[-1][2]  # unset what-ifs aren't sent


def test_live_window(calls):
    r = run(server.live_window(seconds=10))
    assert r["mean_a"] == 0.002 and len(r["rows"]) == 4
    assert r["rows"][0][0] == 10.0  # first bin starts 10 s before the end
    assert [l["text"] for l in r["log"]] == ["l1", "l2"]  # the line 20 s ago is outside the window
    stats_call = next(c for c in calls if c[1] == "/api/device/buffer/stats")
    assert stats_call[2] == {"start": "1000000", "end": "2000000"}
    assert r["log_source"] == "uart"  # the main log


def test_live_status_names_the_serial_logs(calls):
    r = run(server.live_status())
    assert r["main_log"] == "uart" and r["serial_logs"]["uart"] == {"label": "UART", "use": "main", "lines": 3}
    assert r["usb"]["present"] is True and "uart" not in r


def test_live_status_says_since_when_lost_samples_count(calls, monkeypatch):
    assert "lost_samples_since" not in run(server.live_status())["meter"]
    orig = Api.get

    async def reset(self, path, **params):
        r = await orig(self, path, **params)
        if path == "/api/device/status":
            r["meter"]["stream"] = {"lost": 3, "lost_since": 1000.0}
        return r
    monkeypatch.setattr(Api, "get", reset)
    m = run(server.live_status())["meter"]
    assert m["lost_samples"] == 3 and m["lost_samples_since"] == "1970-01-01T00:16:40.000+00:00"


def test_bus_modules_come_from_the_manifests():
    assert modules.decodes_buses({"installed": True, "module": {"provides": [{"kind": "bus", "id": "i2c"}]}})
    assert not modules.decodes_buses({"installed": False, "module": {"provides": [{"kind": "bus", "id": "i2c"}]}})
    assert not modules.decodes_buses({"installed": True, "module": {"provides": [{"kind": "serial", "id": "uart0"}]}})
    assert not modules.decodes_buses({"name": "analyzer", "installed": True, "module": None})


def test_rules_and_errors(calls):
    r = run(server.test_phase_rules(2, [server.Rule(name="Boot", pattern="rst:0x"), server.Rule(name="WiFi", pattern="WiFi")]))
    assert r == {"cycles": 141, "found": [{"phase": "Boot", "in_cycles": 141}, {"phase": "WiFi", "in_cycles": 36}]}
    with pytest.raises(ApiError, match="no phase called 'Nope'"):
        run(server.save_profile(profile_id=1, types=[server.CycleType(name="x", begin="Nope")]))
    with pytest.raises(ApiError, match="needs a name"):
        run(server.save_profile(rules=[]))


def test_only_safe_writes():
    assert allowed("GET", "/api/device/status")
    for m, p in [("POST", "/api/device/power"), ("POST", "/api/device/meter/stream"), ("POST", "/api/sessions"),
                 ("POST", "/api/sessions/stop"), ("PUT", "/api/bench"), ("DELETE", "/api/sessions/3"),
                 ("POST", "/api/projects"), ("PUT", "/api/projects/1"), ("DELETE", "/api/projects/1"),
                 ("POST", "/api/projects/1/revisions"), ("PUT", "/api/revisions/1"), ("POST", "/api/revisions/1/pins"), ("POST", "/api/projects/1/controllers"),
                 ("PUT", "/api/revisions/1/power/fine"),
                 ("PUT", "/api/projects/1/controllers/2"), ("DELETE", "/api/revisions/1"),
                 ("DELETE", "/api/profiles/1"), ("PATCH", "/api/sessions/3"), ("POST", "/api/revisions/1/rules"), ("POST", "/api/device/sessions/save-buffer"),
                 ("POST", "/api/flash"), ("GET", "/api/flash/settings"), ("POST", "/api/flash/1/answer"),
                 ("POST", "/api/device/usb/open"), ("POST", "/api/device/usb/key"),
                 ("POST", "/api/device/sources/usb/send"), ("PUT", "/api/streams"), ("POST", "/api/modules/analyzer/lines"),
                 ("POST", "/api/agents/requests/1/answer"), ("POST", "/api/agents/deletions/1/answer"), ("POST", "/api/agents/revoke"), ("PUT", "/api/mcp"),
                 ("POST", "/api/flash/boards/1/token"), ("POST", "/api/mcp/tokens"), ("DELETE", "/api/mcp/tokens/1"),
                 ("POST", "/api/mcp/tokens/1/renew"), ("PUT", "/api/measurement"),
                 ("PUT", "/api/measurement/max-voltage"), ("POST", "/api/modules/analyzer/events"),
                 ("PUT", "/api/modules/analyzer/settings"), ("POST", "/api/modules/analyzer/scan"),
                 ("POST", "/api/chips/3/check"), ("POST", "/api/chips/3/restore"), ("DELETE", "/api/chips/3"),
                 ("POST", "/api/chips/3"), ("PUT", "/api/chips"), ("POST", "/api/controllers/5/check"),
                 ("POST", "/api/controllers/5/restore"), ("DELETE", "/api/controllers/5"), ("PUT", "/api/controllers"),
                 ("PUT", "/api/setup/uart"), ("PUT", "/api/setup/uart/steps"), ("POST", "/api/setup/first-start"),
                 ("PUT", "/api/device/setup/ppk2")]:
        assert not allowed(m, p), (m, p)
    for m, p in [("PUT", "/api/profiles/1"), ("POST", "/api/profiles"), ("POST", "/api/sessions/3/phases/test"),
                 ("POST", "/api/sessions/3/types/test"), ("GET", "/api/flash/jobs"),
                 ("GET", "/api/flash/3"), ("POST", "/api/agents/requests"), ("GET", "/api/agents/requests/3"),
                 ("POST", "/api/agents/deletions"), ("GET", "/api/agents/deletions/3"),
                 ("POST", "/api/agents/actions"), ("POST", "/api/chips"), ("PUT", "/api/chips/3"),
                 ("PUT", "/api/revisions/1/sensors"), ("PUT", "/api/revisions/1/bus-chips"), ("PUT", "/api/revisions/1/pins"), ("POST", "/api/modules/analyzer/decode"),
                 ("POST", "/api/controllers"), ("PUT", "/api/controllers/5"), ("PUT", "/api/revisions/1/power")]:
        assert allowed(m, p), (m, p)
    with pytest.raises(ApiError, match="not allowed"):
        run(Api(base_url="http://api").request("POST", "/api/device/power", json={"on": True}))


def test_says_it_is_the_mcp_server():
    """The api refuses the voltage limit to requests marked like this, whatever the allow list says."""
    seen = []
    a = Api(base_url="http://api", transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200, json=[])))
    run(a.request("GET", "/api/sessions"))
    assert seen[0].headers["x-pst-client"] == "mcp"


READ_TOOLS = {"list_sessions", "get_session", "range_stats", "current_over_time", "search_log", "list_events",
              "cycle_summary", "get_cycle", "battery_life", "live_status", "live_window", "list_profiles",
              "test_phase_rules", "test_cycle_types", "save_profile", "usb_console_lines", "list_uploads",
              "chips_list", "chip_get", "chip_save", "bus_decode", "session_bus",
              "controllers_list", "controller_get", "controller_save",
              "project_list", "project_get", "project_sensors", "set_project_sensors", "pin_map", "set_pin_map",
              "rail_map", "set_rail_map"}


def test_tools_are_registered_with_schemas(calls):
    tools = {t.name: t for t in run(server.mcp.list_tools())}
    assert READ_TOOLS == set(tools)  # hardware control is off: those tools aren't listed
    assert "session_id" in tools["battery_life"].inputSchema["properties"]
    assert not any(w in n for n in tools for w in ("power", "voltage", "start", "stop", "record"))


def test_hardware_tools_listed_when_on_and_always_ask(calls):
    STATE["hardware"] = True
    server.hw._cached = None
    tools = {t.name: t for t in run(server.mcp.list_tools())}
    assert set(tools) == READ_TOOLS | server.HARDWARE_TOOLS
    for name in server.HARDWARE_TOOLS:
        t = tools[name]
        assert t.meta == {"anthropic/requiresUserInteraction": True}, name
        assert t.annotations.destructiveHint is True and t.annotations.readOnlyHint is False
        assert "ctx" not in t.inputSchema["properties"]
        dumped = t.model_dump(by_alias=True, exclude_none=True)
        assert dumped["_meta"]["anthropic/requiresUserInteraction"] is True  # what clients receive


def test_hardware_call_waits_for_the_allow_then_acts_and_logs(calls):
    STATE["hardware"] = True
    r = run(server.dut_power(on=True, ctx=fake_ctx(lan_ip="192.168.1.20")))
    paths = [(m, p) for m, p, _q, _b in calls]
    ask = next(json.loads(b) for m, p, _q, b in calls if p == "/api/agents/requests")
    assert ask["client"] == "claude-code 2.1.300" and ask["host"] == "192.168.1.20" and ask["via"] == "lan"
    assert ask["session"] != "abc-session-123" and len(ask["session"]) == 32  # hashed, never the raw id
    assert ("GET", "/api/agents/requests/7") in paths  # waited for the person
    power = next(json.loads(b) for m, p, _q, b in calls if p == "/api/device/power")
    assert power == {"voltage_mv": 3700, "on": True, "by": "agent"}  # the voltage too (the board's, 3.7 V)
    logged = json.loads(next(b for m, p, _q, b in calls if p == "/api/agents/actions"))
    assert logged["tool"] == "dut_power" and logged["result"] == "ok"
    assert "board_power" in r


def test_power_cycle_switches_off_then_on(calls, monkeypatch):
    STATE["hardware"] = True
    orig = Api.get

    async def status_on(self, path, **params):
        if path == "/api/device/status":
            return {"meter": {"streaming": True},
                    "power": {"can_switch": True, "on": True, "voltage_from": "set", "voltage_mv": 3700, "mode": "source"}}
        return await orig(self, path, **params)
    monkeypatch.setattr(Api, "get", status_on)
    r = run(server.power_cycle(off_s=0.2, ctx=fake_ctx()))
    powers = [json.loads(b) for m, p, _q, b in calls if p == "/api/device/power"]
    assert powers == [{"on": False, "by": "agent"}, {"on": True, "by": "agent"}]
    assert r["was_on"] is True and r["off_s"] == 0.2


def test_hardware_refused_when_off_denied_or_without_session(calls):
    with pytest.raises(ApiError, match="switch it on"):
        run(server.measuring(on=True, ctx=fake_ctx()))
    STATE["hardware"] = True
    server.hw._cached = None
    with pytest.raises(ApiError, match="needs an MCP session"):
        run(server.measuring(on=True, ctx=fake_ctx(session_id=None)))
    STATE["answer"] = "denied"
    with pytest.raises(ApiError, match="denied"):
        run(server.measuring(on=True, ctx=fake_ctx()))
    assert not any(p == "/api/device/meter/stream" for _m, p, _q, _b in calls)
    logged = json.loads([b for m, p, _q, b in calls if p == "/api/agents/actions"][-1])
    assert logged["result"] == "denied"
    with pytest.raises(ApiError, match="not a hardware call"):
        run(server.api.hardware("POST", "/api/flash", {}))


DELETION = {"id": 4, "status": "pending", "sessions": [{"id": 1, "name": "first test", "bytes": 5_000_000}],
            "refused": [{"id": 2, "name": "1 day test", "why": "it's still recording: stop it first"}], "deleted": [], "freed_bytes": 0}
GONE = {"status": "done", "deleted": [{"id": 1, "name": "first test", "bytes": 5_000_000}], "freed_bytes": 5_000_000}


def test_delete_sessions_waits_for_the_person_and_says_what_went(calls):
    with pytest.raises(ApiError, match="switch it on"):
        run(server.delete_sessions([1, 2], ctx=fake_ctx()))
    STATE["hardware"] = True  # not its switch
    server.hw._cached = None
    assert "delete_sessions" not in {t.name for t in run(server.mcp.list_tools())}
    assert not any(p.startswith("/api/agents/deletions") for _m, p, _q, _b in calls)
    STATE.update(hardware=False, delete=True, deletion=[{"status": "pending"}, {"status": "deleting"}, GONE | {"removing": 1}, GONE | {"removing": 0}])
    server.hw._cached = None
    tools = {t.name: t for t in run(server.mcp.list_tools())}
    assert set(tools) == READ_TOOLS | {"delete_sessions"} and tools["delete_sessions"].annotations.destructiveHint is True
    r = run(server.delete_sessions([1, 2], ctx=fake_ctx(lan_ip="192.168.1.20")))
    assert r == {"deleted": [{"id": 1, "name": "first test", "freed_mb": 5.0}], "freed_mb": 5.0, "not_deleted": DELETION["refused"]}
    asked = json.loads(next(b for m, p, _q, b in calls if p == "/api/agents/deletions"))
    assert asked["session_ids"] == [1, 2] and asked["host"] == "192.168.1.20" and len(asked["session"]) == 32
    assert not any(m == "DELETE" for m, *_ in calls)  # the api does it, never this


def test_delete_sessions_kept_unanswered_or_still_removing(calls, monkeypatch):
    STATE.update(delete=True, deletion=[{"status": "denied"}])
    with pytest.raises(ApiError, match="nothing was deleted"):
        run(server.delete_sessions([1], ctx=fake_ctx()))
    monkeypatch.setattr(hardware, "WAIT_S", 0.03)
    monkeypatch.setattr(hardware, "REMOVE_WAIT_S", 0.03)
    STATE["deletion"] = [{"status": "pending"}]
    with pytest.raises(ApiError, match="Nobody confirmed"):
        run(server.delete_sessions([1], ctx=fake_ctx()))
    STATE["deletion"] = [GONE | {"removing": 1}]
    assert "still being removed" in run(server.delete_sessions([1], ctx=fake_ctx()))["note"]


def test_recording_with_nothing_on_the_bench_says_who_can_fix_it(calls):
    STATE.update(hardware=True, bench_empty=True)
    with pytest.raises(ApiError) as e:
        run(server.start_recording(name="t", ctx=fake_ctx()))
    msg = str(e.value)
    assert msg.startswith("409: nothing is on the bench") and "Scratch" in msg and "ask the user" in msg
    with pytest.raises(ApiError, match="ask the user"):
        run(server.save_live_range(name="t", seconds=5, ctx=fake_ctx()))
    logged = json.loads([b for m, p, _q, b in calls if p == "/api/agents/actions"][-1])
    assert logged["result"] == "error"


# a bench without a PPK2 -------------------------------------------------------------------------------------------
def test_live_status_lists_what_the_bench_has(calls):
    r = run(server.live_status())
    assert [i["id"] for i in r["instruments"]] == ["ppk2", "usb", "analyzer"]  # no adapter: not on this bench
    assert r["instruments"][0]["provides"] == ["current", "power"] and r["instruments"][2]["provides"] == ["bus: I2C"]
    assert r["meter"]["measuring"] is True and r["power"]["can_switch"] is True and r["power"]["limit_mv"] == 4200
    STATE["ppk2"] = False
    r = run(server.live_status())
    assert [i["id"] for i in r["instruments"]] == ["usb", "analyzer"] and r["meter"] is None
    assert r["power"]["can_switch"] is False and "powered over USB" in r["power"]["note"]
    assert r["timeline_clock"] == "pc" and "PPK2" not in json.dumps(r)


def test_live_window_without_a_current_meter_has_the_log(calls):
    STATE["ppk2"] = False
    r = run(server.live_window(seconds=10))
    assert [ln["text"] for ln in r["log"]] == ["l1", "l2"] and "no current meter" in r["current"]
    assert not {"mean_a", "charge_c", "rows"} & set(r)  # not measured: left out, never 0


def test_power_tools_are_gone_without_anything_that_switches_the_power(calls):
    STATE.update(hardware=True, ppk2=False)
    server.hw._cached = server.jobs._cached = None
    tools = {t.name for t in run(server.mcp.list_tools())}
    assert tools == READ_TOOLS | (server.HARDWARE_TOOLS - {"dut_power", "power_cycle", "set_voltage", "measuring"})
    # called anyway: the reason, before anyone is asked to allow it
    for name, args in (("dut_power", {"on": True}), ("set_voltage", {"voltage_mv": 3300}), ("power_cycle", {})):
        with pytest.raises(Exception, match="nothing on this bench can switch"):
            run(server.mcp.call_tool(name, args))
    with pytest.raises(Exception, match="no current meter on this bench"):
        run(server.mcp.call_tool("measuring", {"on": True}))
    assert not any(p.startswith("/api/agents") for _m, p, _q, _b in calls)
    assert not any(m == "POST" for m, _p, _q, _b in calls)
    # and the tools themselves check too
    for call in (lambda: server.dut_power(on=True, ctx=fake_ctx()), lambda: server.measuring(on=True, ctx=fake_ctx())):
        with pytest.raises(ApiError, match="on this bench"):
            run(call())


def posted(calls, path="/api/sessions"):
    return [json.loads(b) for m, p, _q, b in calls if m == "POST" and p == path]


def test_recording_without_a_current_meter(calls):
    """Only what applies: no kind, voltage or battery of the last recording with current."""
    STATE.update(hardware=True, ppk2=False)
    run(server.start_recording(name="t", kind="soak", voltage_mv=3300, max_duration_s=60, notes="n", ctx=fake_ctx()))
    assert posted(calls) == [{"name": "t", "notes": "n", "max_duration_s": 60}]
    run(server.save_live_range(name="s", seconds=5, ctx=fake_ctx()))
    (body,) = posted(calls, "/api/device/sessions/save-buffer")
    assert body["without_current"] is True and body["end_idx"] - body["start_idx"] == 500_000


def test_recording_with_a_meter_that_isnt_connected_has_to_be_asked_for(calls, monkeypatch):
    STATE.update(hardware=True)
    status = {"meter": {"label": "PPK2", "connected": False}, "session": {"active": False}}

    async def get():
        return status
    monkeypatch.setattr(server, "_status", get)
    with pytest.raises(ApiError, match="PPK2 is set up but not connected.*without_current"):
        run(server.start_recording(name="t", ctx=fake_ctx()))
    assert posted(calls) == []
    run(server.start_recording(name="t", without_current=True, ctx=fake_ctx()))
    assert posted(calls) == [{"name": "t", "notes": "", "without_current": True}]
    # with the meter there it's what it was: the last recording's settings
    calls.clear()
    status["meter"]["connected"] = True
    run(server.start_recording(name="t", ctx=fake_ctx()))
    assert posted(calls) == [{"kind": "detail", "voltage_mv": 3700, "name": "t", "notes": ""}]


def test_sessions_without_current_are_empty_not_0(calls, monkeypatch):
    s = {"id": 3, "name": "on USB", "notes": "", "kind": None, "status": "stopped", "started_at": "2026-11-30T10:00:00Z", "duration_s": 2400,
         "avg_current_a": None, "charge_c": None, "project_name": "Garden node", "wakes": None, "cycles": 33,
         "recorded": ["log", "I2C"], "signals": [{"kind": "serial", "id": "uart", "label": "UART"}]}
    monkeypatch.setitem(globals(), "SESSIONS", [s, *SESSIONS])
    got = run(server.list_sessions())["sessions"]
    assert [(x["recorded"], x["avg_current_a"], x["charge_c"], x["wakes"], x.get("cycles")) for x in got[:2]] == [
        (["log", "I2C"], None, None, None, 33), (None, 0.0022, 192, 141, None)]
    assert [x["id"] for x in run(server.list_sessions(kind="soak"))["sessions"]] == [2]

    async def get(path, **kw):
        return {"x": [], "mean": [], "min": [], "max": [], "source": "none", "start_s": 0, "end_s": 1}
    monkeypatch.setattr(server.api, "get", get)
    r = run(server.current_over_time(3))
    assert r["rows"] == [] and "recorded no current" in r["note"]


def test_a_meter_plugged_in_during_a_recording_without_current(calls):
    s = {"id": 3, "signals": [{"kind": "serial", "id": "uart", "label": "UART"}], "charge_c": None}
    note = lambda m, sig=s["signals"]: server._recording_brief({**s, "signals": sig}, m).get("note")  # noqa: E731
    assert note(None) is None and note({"label": "PPK2", "connected": False}) is None
    assert note({"label": "PPK2", "connected": True}) == "PPK2 connected: stop and start again to record its current"
    assert note({"label": "PPK2", "connected": True}, [{"kind": "current", "id": "ppk2", "label": "PPK2"}]) is None


def test_an_api_that_cant_say_hides_nothing(calls, monkeypatch):
    async def down(path, **params):
        raise ApiError("api unreachable")
    j = server.Jobs(server.api)
    monkeypatch.setattr(j, "api", SimpleNamespace(get=down))
    assert run(j.hidden()) == set()


async def call_gate(access, headers, path="/mcp", fail=False):
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    async def provider():
        if fail:
            raise RuntimeError("api down")
        return access

    async def health():
        return {"ok": True, "tools": []}

    sent = []

    async def send(m):
        sent.append(m)

    scope = {"type": "http", "path": path, "headers": [(k.encode(), v.encode()) for k, v in headers.items()]}
    await TokenGate(app, provider, health)(scope, None, send)
    return sent[0]["status"], (json.loads(sent[1]["body"]) if sent[1]["body"] != b"ok" else None)


def test_token_gate():
    on = {"lan": True, "token": "s3cret"}
    lan = {"x-pst-via": "web"}
    assert run(call_gate(on, {}))[0] == 200  # local port: no token needed
    assert run(call_gate({"lan": False, "token": None}, {}))[0] == 200
    status, body = run(call_gate({"lan": False, "token": "s3cret"}, {**lan, "authorization": "Bearer s3cret"}))
    assert status == 403 and "Settings" in body["error"]  # LAN switched off
    status, body = run(call_gate(on, lan))
    assert status == 401 and "no Authorization header" in body["error"]  # e.g. a proxy dropped it
    status, body = run(call_gate(on, {**lan, "authorization": "Bearer nope"}))
    assert status == 401 and "wrong token" in body["error"] and "nope" not in body["error"]
    named = {"lan": True, "tokens": [{"name": "desktop", "token": "aaa"}, {"name": "laptop", "token": "bbb"}]}
    assert run(call_gate(named, {**lan, "authorization": "Bearer bbb"}))[0] == 200
    assert run(call_gate(named, {**lan, "authorization": "Bearer ccc"}))[0] == 401
    assert run(call_gate({"lan": True, "tokens": []}, {**lan, "authorization": "Bearer bbb"}))[0] == 403
    assert "isn't 'Bearer" in run(call_gate(on, {**lan, "authorization": "s3cret"}))[1]["error"]
    assert run(call_gate(on, {**lan, "authorization": "Bearer s3cret"}))[0] == 200
    assert run(call_gate(on, {**lan, "authorization": "Bearer s3cret"}, fail=True))[0] == 403  # api down: refuse


def test_health_is_local_only():
    on = {"lan": True, "token": "s3cret"}
    status, body = run(call_gate(on, {}, path="/health"))
    assert status == 200 and body["ok"] is True
    # via the LAN, /health isn't special (nginx only forwards /mcp anyway)
    assert run(call_gate(on, {"x-pst-via": "web"}, path="/health"))[0] == 401


def test_gate_names_the_token_and_drops_a_forged_name():
    seen = {}

    async def app(scope, receive, send):
        seen["h"] = dict(scope["headers"])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    async def provider():
        return {"lan": True, "tokens": [{"name": "laptop", "token": "bbb"}]}

    async def send(_m):
        pass

    lan = [(b"x-pst-via", b"web"), (b"authorization", b"Bearer bbb"), (b"x-pst-token-name", b"forged")]
    run(TokenGate(app, provider)({"type": "http", "path": "/mcp", "headers": lan}, None, send))
    assert seen["h"][b"x-pst-token-name"] == b"laptop"
    local = [(b"x-pst-token-name", b"forged")]  # local port: no token, and no name either
    run(TokenGate(app, provider)({"type": "http", "path": "/mcp", "headers": local}, None, send))
    assert b"x-pst-token-name" not in seen["h"]


def test_sensor_library_tools(calls):
    ctx = SimpleNamespace(request_context=SimpleNamespace(session=SimpleNamespace(client_params=SimpleNamespace(
        clientInfo=SimpleNamespace(name="claude-code", version="2.1")))))
    # an existing chip is updated, a new one added; the agent's name goes along
    i2c = server.ChipBus(bus="i2c", addresses=[0x44], style="commands")
    assert run(server.chip_save(server.ChipTable(name="sht4x", buses=[i2c]), ctx))["updated"] == "SHT4x"
    added = server.ChipTable(name="LIS3DH", tags=["acceleration"], buses=[server.ChipBus(bus="i2c", addresses=[0x18]), server.ChipBus(bus="spi", inc_bit=0x40)])
    assert run(server.chip_save(added, ctx))["added"] == "LIS3DH"
    puts = [c for c in calls if c[0] in ("PUT", "POST") and c[1].startswith("/api/chips")]
    assert [c[1] for c in puts] == ["/api/chips/3", "/api/chips"]
    assert run(server.chip_get("SHT4X"))["table"]["buses"][0]["style"] == "commands"
    assert run(server.chips_list())["chips"][0]["buses"] == [{"bus": "i2c", "addresses": ["0x44"], "style": "commands", "registers": 0, "commands": 0}]
    sent = json.loads(next(c for c in calls if c[0] == "POST" and c[1] == "/api/chips")[3])
    assert sent["tags"] == ["acceleration"]
    # voltages go along, without empty defaults; a regulator has no bus
    volt = server.ChipVoltage(supply=server.VRange(min_mv=1710, max_mv=3600), io_supply=server.VRange(min_mv=1710, max_mv=1950),
                              pins_max=server.PinsMax(kind="supply_plus", mv=500, of_supply=True),
                              high_from=server.HighFrom(kind="ratio", ratio=0.7), source="DS-000189 rev. 1.3")
    run(server.chip_save(server.ChipTable(name="ICM-X", buses=[server.ChipBus(bus="i2c", addresses=[0x68])], voltage=volt), ctx))
    vs = json.loads([c for c in calls if c[0] == "POST" and c[1] == "/api/chips"][-1][3])
    assert vs["voltage"] == {"supply": {"min_mv": 1710, "max_mv": 3600}, "io_supply": {"min_mv": 1710, "max_mv": 1950},
                               "pins_max": {"kind": "supply_plus", "mv": 500, "of_supply": True},
                               "high_from": {"kind": "ratio", "ratio": 0.7}, "source": "DS-000189 rev. 1.3"}
    ldo = server.Converter(kind="ldo", input=server.VRange(min_mv=2500, max_mv=6000), outputs_mv=[3300], dropout_mv=400, max_ma=600)
    run(server.chip_save(server.ChipTable(name="LDO-X", category="power", converter=ldo), ctx))
    vs = json.loads([c for c in calls if c[0] == "POST" and c[1] == "/api/chips"][-1][3])
    assert vs["buses"] == [] and vs["category"] == "power" and vs["converter"]["outputs_mv"] == [3300]
    assert sent["buses"] == [{"bus": "i2c", "addresses": [0x18], "style": "basic", "reg_bytes": 1, "byte_order": "big", "registers": [], "commands": []},
                             {"bus": "spi", "addresses": [], "inc_bit": 0x40, "style": "basic", "reg_bytes": 1, "byte_order": "big", "registers": [], "commands": []}]
    # project sensors (the bench's revision): changes merge by id or name, removals drop, new ones add, the rest stays
    r = run(server.set_project_sensors([server.SensorEdit(id="s1", name="Air"), server.SensorEdit(name="Soil probe", role="soil moisture")],
                                       remove=["old"]))
    assert r["revision"] == "Rev B" and r["sensors"] == [
        {"id": "s1", "role": "temperature, humidity", "name": "Air", "chip": "SHT4x", "bus": "i2c", "address": 68},
        {"name": "Soil probe", "role": "soil moisture"}]
    r = run(server.set_project_sensors([server.SensorEdit(id="s2", chip="SHT4x")]))
    assert r["sensors"][1]["role"] == "" and r["sensors"][1]["chip"] == "SHT4x"  # a new chip: its own tags
    with pytest.raises(ApiError, match="no part"):
        run(server.set_project_sensors(remove=["nope"]))


def test_project_tools(calls):
    r = run(server.project_list())
    assert r["bench"]["controller"] == "C6 #1" and r["projects"][0]["revisions"] == ["Rev B (current)", "Rev A (retired)"]
    g = run(server.project_get("garden node"))
    assert [x["name"] for x in g["revisions"]] == ["Rev B", "Rev A"] and g["settings"]["phases"] == ["Boot", "Sleep"]
    c = g["revisions"][0]["controllers"][0]
    assert c["limit_mv"] == 4200 and c["from"]["wake_threshold_ua"] == "project" and c["flash"] == "esp32"
    assert [x["name"] for x in run(server.project_get("4", revision="rev a"))["revisions"]] == ["Rev A"]
    with pytest.raises(ApiError, match="no revision"):
        run(server.project_get("Garden node", revision="Rev Z"))
    with pytest.raises(ApiError, match="no project"):
        run(server.project_get("Nope"))
    s = run(server.project_sensors())  # the bench's
    assert s["revision"] == "Rev B" and s["sensors"][0] == {"id": "s1", "chip": "SHT4x", "bus": "i2c", "address": 68,
                                                            "place": "0x44", "status": "replaced", "was": "HDC2010"}


def test_pin_map_tools(calls):
    m = run(server.pin_map())  # the bench's revision
    assert (m["project"], m["revision"], m["before"]) == ("Garden node", "Rev B", "Rev A")
    assert m["uses"][1] == {"id": "u2", "pin": "D9", "name": "LED data", "kind": "output", "parts": ["SHT4x"],
                            "by": "agent claude-code, not checked", "since_before": "moved from D3"}
    assert m["uses"][0]["by"] == "you" and m["gone"][0]["pin"] == "D0"
    b = m["boards"][0]
    assert b["pins"] == {"D9": "GPIO9 · strap · board's BOOT button", "D0": "GPIO2 · ADC1_CH2 · wake · strap", "5V": "no GPIO",
                         "D4": "GPIO6 · can be I2C1 SDA, PWM3 A"}
    assert b["any_gpio_also_does"] == ["LED PWM (LEDC)"]
    assert b["checks"][1].endswith("[marked fine: pulled up]") and m["checks"] == ["no SCL"]
    # set: change by name, add, remove; the parts by name; the agent's name goes along
    ctx = SimpleNamespace(request_context=SimpleNamespace(session=SimpleNamespace(client_params=SimpleNamespace(
        clientInfo=SimpleNamespace(name="claude-code", version="2.1")))))
    r = run(server.set_pin_map(ctx, [server.PinUseEdit(name="led data", pin="D10", parts=["old"]),
                                     server.PinUseEdit(pin="D2", name="Accel. interrupt", kind="interrupt", wake=True)],
                               remove=["u1"]))
    sent, who = STATE["pins_put"]
    assert who.startswith("claude-code")
    assert [(u.get("id"), u["pin"], u["name"], u.get("for"), u.get("wake")) for u in sent["uses"]] == [
        ("u2", "D10", "LED data", ["s2"], None), (None, "D2", "Accel. interrupt", None, True)]
    assert [u["by"] for u in r["uses"]] == ["agent " + who + ", not checked"] * 2
    with pytest.raises(ApiError, match="no use"):
        run(server.set_pin_map(ctx, remove=["nope"]))
    with pytest.raises(ApiError, match="no part"):
        run(server.set_pin_map(ctx, [server.PinUseEdit(id="u2", parts=["nothing"])]))
    assert "points" not in sent  # uses alone: the points stay as they are


def test_pin_map_bus_numbers_and_new_kinds(calls):
    m = run(server.pin_map())
    assert m["uses"][0]["bus_no"] == 1  # stored before bus numbers: bus 1
    assert "bus_no" not in m["uses"][1]  # an output has none
    ctx = SimpleNamespace(request_context=SimpleNamespace(session=SimpleNamespace(client_params=SimpleNamespace(
        clientInfo=SimpleNamespace(name="claude-code", version="2.1")))))
    r = run(server.set_pin_map(ctx, [server.PinUseEdit(pin="D2", name="SDA2", kind="i2c_sda", bus_no=2),
                                     server.PinUseEdit(pin="D3", name="Fan tach", kind="pulse_in"),
                                     server.PinUseEdit(pin="D8", name="Amp data", kind="i2s_dout"),
                                     server.PinUseEdit(pin="D6", name="CAN TX", kind="can_tx"),
                                     server.PinUseEdit(id="u1", kind="pwm_out")]))
    sent, who = STATE["pins_put"]
    assert [(u["name"], u["kind"], u.get("bus_no")) for u in sent["uses"]] == [
        ("SDA", "pwm_out", None), ("LED data", "output", None), ("SDA2", "i2c_sda", 2), ("Fan tach", "pulse_in", None),
        ("Amp data", "i2s_dout", None), ("CAN TX", "can_tx", None)]  # u1 is no bus use any more: no bus number
    assert [(u["name"], u.get("bus_no")) for u in r["uses"]][2] == ("SDA2", 2)
    assert {u["by"] for u in r["uses"]} == {f"agent {who}, not checked"}  # agent edits stay "by agent, not checked"
    with pytest.raises(ValidationError):
        server.PinUseEdit(pin="D2", name="x", kind="i2c_sda", bus_no=9)
    # a part says which I2C bus it's on; a part off I2C has none
    r = run(server.set_project_sensors([server.SensorEdit(id="s1", bus_no=2), server.SensorEdit(id="s2", bus="none"),
                                        server.SensorEdit(name="Rain gauge", role="rain"), server.SensorEdit(name="Wind", role="wind")]))
    assert r["sensors"][0]["bus_no"] == 2 and "bus_no" not in r["sensors"][1] and "port" not in r["sensors"][1]
    assert [x["name"] for x in r["sensors"][2:]] == ["Rain gauge", "Wind"]  # two new parts in one call


def test_rail_map_tools(calls):
    m = run(server.rail_map())
    assert (m["project"], m["revision"], m["before"]) == ("Garden node", "Rev B", "Rev A")
    assert m["rails"] == [{"id": "r1", "name": "1V8", "from": "3V3", "part": "TLV755P", "mv": 1800, "by": "you",
                           "since_before": "added"}]
    assert m["pullups"] == ["bus 1 on 3V3"] and [p["part"] for p in m["parts"]] == ["SHT4x", "old"]  # not the plain part
    b = m["boards"][0]
    assert b["power_tree"] == ["Battery pads (board · feeds it): 3.0–4.2 V", "└ 3V3: 3.3 V",
                               "   ├ 1V8 (TLV755P · your PCB): 1.8 V ✓", "   └ SHT4x [VDD] ✓"]
    assert b["checks"][0].startswith("AS7343 runs on") and b["io_rail"] == "3V3"
    ctx = SimpleNamespace(request_context=SimpleNamespace(session=SimpleNamespace(client_params=SimpleNamespace(
        clientInfo=SimpleNamespace(name="claude-code", version="2.1")))))
    r = run(server.set_rail_map(ctx, [server.RailEdit(name="1v8", part="TPS7A02"),
                                          server.RailEdit.model_validate({"name": "5V", "from": "Battery pads", "mv": 5000})],
                                    pullups=[server.PullUpEdit(bus_no=1, port=2, rail="1V8"), server.PullUpEdit(bus_no=1, rail="")]))
    sent, who = STATE["power_put"]
    assert who.startswith("claude-code")
    assert sent == {"rails": [{"id": "r1", "name": "1V8", "from": "3V3", "part": "TPS7A02"},  # the new part's voltage
                              {"name": "5V", "from": "Battery pads", "mv": 5000}],
                    "pullups": [{"bus_no": 1, "port": 2, "rail": "1V8"}]}
    assert [x["by"] for x in r["rails"]] == [f"agent {who}, not checked"] * 2
    with pytest.raises(ApiError, match="no rail"):
        run(server.set_rail_map(ctx, remove_rails=["nope"]))
    with pytest.raises(ApiError, match="needs name and from"):
        run(server.set_rail_map(ctx, [server.RailEdit(name="3V0", mv=3000)]))
    # parts: which rail, behind a shifter (by name), a breakout; empty string unsets
    r = run(server.set_project_sensors([server.SensorEdit(id="s2", behind="sht4x", io_rail="1V8",
                                                          breakout=server.Breakout(pins_max_mv=5500)),
                                        server.SensorEdit(name="Shifter", chip="PCA9306", bus="i2c", rail="3V3", io_rail="1V8")]))
    assert r["sensors"][1] == {"id": "s2", "role": "light", "name": "old", "chip": "VEML7700", "bus": "i2c", "port": 0,
                               "address": 16, "behind": "s1", "io_rail": "1V8", "breakout": {"pins_max_mv": 5500}}
    assert r["sensors"][2] == {"name": "Shifter", "chip": "PCA9306", "bus": "i2c", "rail": "3V3", "io_rail": "1V8"}
    with pytest.raises(ApiError, match="sit behind"):
        run(server.set_project_sensors([server.SensorEdit(id="s1", behind="Nope")]))
    with pytest.raises(ApiError, match="add it first"):  # a shifter added in this same call has no id yet
        run(server.set_project_sensors([server.SensorEdit(name="LS", chip="PCA9306", bus="i2c"),
                                        server.SensorEdit(id="s1", behind="LS")]))
    r = run(server.set_project_sensors([server.SensorEdit(id="s1", rail="")]))
    assert "rail" not in r["sensors"][0]


def test_pin_map_points(calls):
    m = run(server.pin_map())
    assert m["points"] == [{"id": "x1", "at": "J1-3", "group": "J1", "carries": "SDA", "pin": "D4", "by": "you"},
                           {"id": "x2", "at": "TP1", "carries": "GND", "by": "you"}]
    ctx = SimpleNamespace(request_context=SimpleNamespace(session=SimpleNamespace(client_params=SimpleNamespace(
        clientInfo=SimpleNamespace(name="claude-code", version="2.1")))))
    r = run(server.set_pin_map(ctx, points=[server.PinPointEdit(at="j1-3", signal="Log TX"),
                                            server.PinPointEdit(at="TP2", signal="3V3", notes="near the USB")],
                               remove_points=["x2"]))
    sent, _ = STATE["pins_put"]
    assert sent["points"] == [{"id": "x1", "at": "J1-3", "group": "J1", "signal": "Log TX", "notes": "", "checked": True},
                              {"at": "TP2", "signal": "3V3", "notes": "near the USB"}]
    assert [p["at"] for p in r["points"]] == ["J1-3", "TP2"]
    run(server.set_pin_map(ctx, points=[server.PinPointEdit(id="x1", at="J2-1")]))
    assert STATE["pins_put"][0]["points"][0] == {"id": "x1", "at": "J2-1", "group": "", "signal": "u1", "notes": "", "checked": True}
    for bad, why in [({"points": [server.PinPointEdit(at="TP9")]}, "needs at and signal"),
                     ({"points": [server.PinPointEdit(id="x7", at="TP9")]}, "no point x7"),
                     ({"remove_points": ["J9-9"]}, "no point")]:
        with pytest.raises(ApiError, match=why):
            run(server.set_pin_map(ctx, **bad))


def test_live_status_has_the_clip_list(calls):
    w = run(server.live_status())["wiring"]
    assert w["clips"][0] == {"channel": "ch 1", "reads_signal": "I2C SDA", "use": "SDA", "goes_on": "J1-3", "on": "point",
                             "reads_now": "ok", "move_from": "D4"}
    assert w["clips"][1] == {"channel": "ch 2", "reads_signal": "UART (board's TX)"}
    assert w["move"] == ["ch 1 (SDA) from D4 to J1-3"] and w["ground_goes_on"] == "TP1"
    assert w["checks"] == ["ch 2 (TX) reads UART, but Rev B has none."]
    assert "D1" not in json.dumps(w)  # channels as people say them
    STATE["analyzer"] = False
    assert run(server.live_status())["wiring"] is None


def test_sensor_library_tools_only_with_a_bus_module(calls):
    STATE["analyzer"] = False
    tools = {t.name for t in run(server.mcp.list_tools())}
    assert tools == READ_TOOLS - server.LIBRARY_TOOLS
    with pytest.raises(Exception, match="needs the logic analyzer module"):
        run(server.mcp.call_tool("chips_list", {}))
    assert not any(c[1] == "/api/chips" for c in calls)  # refused before it asks the api
    # installed again: listed and usable (after the short cache)
    STATE["analyzer"] = True
    server.modules._cached = None
    assert server.LIBRARY_TOOLS <= {t.name for t in run(server.mcp.list_tools())}
    assert run(server.mcp.call_tool("chips_list", {}))


def test_session_bus_for_a_cycle(calls):
    r = run(server.session_bus(2, cycle=3, chip="sht"))
    assert r["messages"][0]["chip"] == "SHT4x"
    (_m, _p, q, _b), = [c for c in calls if c[1] == "/api/sessions/2/bus/named"]
    assert q == {"start_s": "180.5", "end_s": "181.25", "chip": "sht", "limit": "300"}


def test_controller_library_tools(calls):
    """Always there (no module needed); writes go to the api, which refuses them unless Settings → Agents allows."""
    STATE["analyzer"] = False
    names = {t.name for t in run(server.mcp.list_tools())}
    assert {"controllers_list", "controller_get", "controller_save"} <= names
    assert [r["name"] for r in run(server.controllers_list(kind="board"))["controllers"]] == ["XIAO ESP32C6"]
    assert run(server.controllers_list(search="esp32-c6"))["controllers"][0] == {
        "name": "ESP32-C6", "kind": "mcu", "vendor": "Espressif", "based_on": None, "mcu": "ESP32-C6", "flash": "esp32",
        "source": "built-in", "checked": True, "used_by": ["XIAO ESP32C6"]}
    got = run(server.controller_get("xiao esp32c6"))
    assert got["pins_can"][0] == {"pin": "D0", "gpio": "GPIO0", "can": ["adc", "wake"], "adc": "ADC1_CH0", "options": ["I2C0 SDA"]}
    assert got["mcu_features"] == [{"kind": "pwm", "name": "LED PWM (LEDC)", "count": "6 channels", "pins": "any"}]
    assert got["pins_can"][1] == {"pin": "3V3"} and got["flash"] == "esp32"
    # where the pins sit, without the empty sides
    assert got["layout"] == {"left": ["D0", "D1"], "right": ["5V", "GND", "3V3"], "usb": "top", "from": "footprint", "source": "Seeed"}
    with pytest.raises(ApiError, match="not in the controller library"):
        run(server.controller_get("nope"))
    # a new one is added, an existing one replaced; only the fields of its kind go along, with the agent's name
    ctx = fake_ctx()
    entry = server.ControllerEntry(kind="board", name="My board", based_on="ESP32-C6", pins=[server.CtlPin(pin="D0", gpio="GPIO0")],
                                   default_power="ppk2", gpios=[server.CtlGpio(name="GPIO9")])
    assert run(server.controller_save(entry, ctx)) == {"added": "My board", "checked": False, "mcu": "ESP32-C6"}
    sent = json.loads(next(c for c in calls if c[0] == "POST" and c[1] == "/api/controllers")[3])
    assert sent["flash"] == {"default_power": "ppk2"} and "gpios" not in sent and "flash_family" not in sent and sent["pins"] == [
        {"pin": "D0", "gpio": "GPIO0", "label": "", "default": [], "notes": ""}]
    assert run(server.controller_save(entry.model_copy(update={"name": "xiao esp32c6"}), ctx))["updated"] == "xiao esp32c6"
    assert [c[1] for c in calls if c[0] in ("POST", "PUT")] == ["/api/controllers", "/api/controllers/6"]
    # a board's own flash family goes into its flash settings
    run(server.controller_save(entry.model_copy(update={"name": "UF2 board", "flash_family": "none"}), ctx))
    sent = json.loads([c for c in calls if c[0] == "POST" and c[1] == "/api/controllers"][-1][3])
    assert sent["flash"] == {"family": "none", "default_power": "ppk2"} and "flash_family" not in sent
    # a board's own layout goes along; an MCU's is dropped
    run(server.controller_save(entry.model_copy(update={"name": "Odd board", "layout": server.CtlLayout(left=["D0", "GND"], usb="top")}), ctx))
    sent = json.loads([c for c in calls if c[0] == "POST" and c[1] == "/api/controllers"][-1][3])
    assert sent["layout"] == {"left": ["D0", "GND"], "right": [], "top": [], "bottom": [], "back": [], "usb": "top"}
    run(server.controller_save(server.ControllerEntry(kind="mcu", name="CHIP", family="x", gpios=[server.CtlGpio(name="G0")],
                                                      layout=server.CtlLayout(left=["G0"])), ctx))
    assert "layout" not in json.loads([c for c in calls if c[0] == "POST" and c[1] == "/api/controllers"][-1][3])
    # an MCU's features and options go along (a board's are dropped: they come from its MCU)
    lp = server.CtlFeature(kind="i2c", name="LP I2C", count="1", pins={"SDA": ["G0"]}, sleep=True)
    run(server.controller_save(server.ControllerEntry(kind="mcu", name="CHIP2", family="x", features=[lp],
                                                      gpios=[server.CtlGpio(name="G0", options=["I2C0 SDA"])]), ctx))
    sent = json.loads([c for c in calls if c[0] == "POST" and c[1] == "/api/controllers"][-1][3])
    assert sent["features"] == [{"kind": "i2c", "name": "LP I2C", "count": "1", "pins": {"SDA": ["G0"]}, "sleep": True, "notes": "", "source": ""}]
    assert sent["gpios"][0]["options"] == ["I2C0 SDA"]
    run(server.controller_save(entry.model_copy(update={"name": "B2", "features": [lp]}), ctx))
    assert "features" not in json.loads([c for c in calls if c[0] == "POST" and c[1] == "/api/controllers"][-1][3])
    # an MCU's GPIO voltages and a board's 3V3 output go along, each only on its own kind
    io = server.CtlIo(pins_max=server.PinsMax(kind="supply_plus", mv=300), high_from=server.HighFrom(kind="ratio", ratio=0.75))
    rail = server.CtlRail(name="3V3", pin="3V3", mv=3300, part="TLV75733P", fed_by=["5V pin"], max_ma=500)
    run(server.controller_save(server.ControllerEntry(kind="mcu", name="CHIP3", family="x", gpios=[server.CtlGpio(name="G0")],
                                                      io=io, rails=[rail]), ctx))
    sent = json.loads([c for c in calls if c[0] == "POST" and c[1] == "/api/controllers"][-1][3])
    assert sent["io"]["high_from"] == {"kind": "ratio", "ratio": 0.75} and "rails" not in sent
    run(server.controller_save(entry.model_copy(update={"name": "B3", "io": io, "rails": [rail]}), ctx))
    sent = json.loads([c for c in calls if c[0] == "POST" and c[1] == "/api/controllers"][-1][3])
    assert sent["rails"][0]["fed_by"] == ["5V pin"] and sent["rails"][0]["max_ma"] == 500 and "io" not in sent
    with pytest.raises(ValidationError):
        server.CtlFeature(kind="laser", name="x", pins="any")
