"""Settings › Instruments: what is kept, the guides' steps, and "What is on your bench?"."""

import asyncio

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api import main, setup
from api.setup import choices, first_ports, shown, steps_of

FTDI = {"id": "usb:0403:6001:A:00", "kind": "uart", "node": "ttyUSB0", "access": "ok", "ids": "0403:6001"}
PPK2 = {"id": "usb:1915:c00a:P:01", "kind": "ppk2", "node": "ttyACM0", "access": "ok", "ids": "1915:c00a"}
BOARD = {"id": "usb:303a:1001:B:00", "kind": "board", "node": "ttyACM1", "access": "ok", "ids": "303a:1001"}
ODD = {"id": "usb:1234:5678:@1-2:00", "kind": "unknown", "node": "ttyUSB1", "access": "ok", "ids": "1234:5678"}
FX2 = {"id": "usb:1d50:608c:@1-6:00", "kind": "analyzer", "node": "007", "access": "ok", "ids": "1d50:608c"}


def own(id, on=True, set=False, port=None, env="/host-dev/x", env_there=True, now=None, there=None):
    return {"on": on, "set": set, "port": port, "env": env, "env_there": env_there, "now": now,
            "there": now is not None if there is None else there}


def inst(id, state="ok", detail="fine", on=True, module=None):
    return {"id": id, "label": id, "module": module, "on_bench": on, "state": state, "detail": detail, "error": None,
            "port": "x" if on else None, "provides": []}


class Capture:
    """capture's /setup, as httpx sees it."""

    def __init__(self):
        self.refuse = None
        self.put = []
        self.status = {"sim": False, "serial": [PPK2, BOARD, FTDI, ODD], "analyzers": [FX2], "instruments": {
            "ppk2": own("ppk2", now=PPK2), "uart": own("uart", on=False, env="", env_there=False), "usb": own("usb", now=BOARD)}}

    async def request(self, method, path, json=None):
        if method == "PUT":
            if self.refuse:
                return httpx.Response(409, json={"detail": self.refuse})
            id = path.rsplit("/", 1)[1]
            self.put.append((id, json))
            s = self.status["instruments"][id]
            s |= {"on": json["on"], "port": json["port"], "set": True}
            s["now"] = next((p for p in self.status["serial"] if p["id"] == json["port"]), s["now"] if json["on"] else None)
            s["there"] = s["now"] is not None
        return httpx.Response(200, json=self.status)


class Bench:
    def __init__(self):
        self.capture, self.settings = Capture(), {}
        self.new, self.busy, self.pushed, self.module_set = False, False, 0, []
        self.states = {"ppk2": ("ok", "100 kS/s"), "uart": ("ok", "115200"), "usb": ("idle", "closed"), "analyzer": ("ok", "I2C")}
        self.app = FastAPI()

        async def get(k):
            return self.settings.get(k)

        async def save(k, v):
            self.settings[k] = v

        async def mods():
            s, d = self.states["analyzer"]
            return [inst("analyzer", s, d, s != "none", "analyzer")]

        async def instruments():
            out = []
            for id in setup.OWN:
                on = self.capture.status["instruments"][id]["on"]
                s, d = self.states[id] if on else ("none", "not on this bench")
                out.append(inst(id, s, d, on))
            return out + await mods()

        async def flag(name):
            return getattr(self, name)

        async def push():
            self.pushed += 1

        async def set_module(name, values):
            self.module_set.append((name, values))

        modules = type("M", (), {"instruments": staticmethod(mods)})
        self.setup = setup.Setup(self.app, setup.Deps(self.capture, get, save, instruments, lambda: flag("busy"), modules,
                                                      set_module, lambda: flag("new"), push))
        self.c = TestClient(self.app)

    def get(self):
        return self.c.get("/api/setup").json()

    def one(self, id):
        return next(i for i in self.get()["instruments"] if i["id"] == id)

    @property
    def saved(self):
        return self.settings.get("instruments")


@pytest.fixture
def b():
    return Bench()


# a bench that worked before -----------------------------------------------------------------------------------
def test_a_bench_set_up_in_dot_env_is_finished(b):
    got = b.get()
    assert got["first_start"] is False
    by = {i["id"]: i for i in got["instruments"]}
    assert list(by) == ["ppk2", "uart", "usb", "analyzer"]
    assert [by[i]["finished"] for i in by] == [True, False, True, True]
    assert [(i["tone"], i["text"], i["action"]) for i in by.values()] == [
        ("ok", "100 kS/s", "open"), ("idle", "not set up", "setup"), ("idle", "closed", "open"), ("ok", "I2C", "open")]
    assert b.saved is None and b.capture.put == []  # looking changes nothing


def test_its_boards_usb_may_sleep(b):
    b.capture.status["instruments"]["usb"].update(now=None, there=False)
    b.states["usb"] = ("idle", "asleep")
    u = b.one("usb")
    assert u["finished"] and (u["tone"], u["text"]) == ("idle", "asleep")


def test_unplugged_is_red_not_an_unfinished_guide(b):
    b.capture.status["instruments"]["ppk2"].update(now=None, there=False)
    b.states["ppk2"] = ("failing", "offline")
    p = b.one("ppk2")
    assert (p["tone"], p["text"], p["action"]) == ("bad", "offline", "open")
    assert [s["why"] for s in p["steps"]] == ["not found", "not found", None, None]


def test_without_access(b):
    b.capture.status["instruments"]["ppk2"]["now"] = {**PPK2, "access": "refused"}
    b.states["ppk2"] = ("failing", "offline")
    p = b.one("ppk2")
    assert (p["tone"], p["text"]) == ("bad", "no access")
    assert [s["ok"] for s in p["steps"]] == [True, False, True, True]


# the guides ---------------------------------------------------------------------------------------------------
def test_a_uart_adapter_step_by_step(b):
    b.states["uart"] = ("idle", "no port picked")
    r = b.c.put("/api/setup/uart", json={"on_bench": True}).json()
    u = next(i for i in r["instruments"] if i["id"] == "uart")
    assert b.capture.put == [("uart", {"on": True, "port": ""})] and b.pushed == 1
    assert b.saved == {"uart": {"on": True, "port": ""}, "steps": {"uart": []}}
    assert (u["tone"], u["text"], u["action"]) == ("warn", "no port picked, step 1", "continue")
    assert [c["node"] for c in u["choices"]] == ["ttyUSB0", "ttyUSB1", "ttyACM1"]
    assert [c["used_by"] for c in u["choices"]] == [None, None, "usb"]
    b.capture.status["serial"][2] = {**FTDI, "access": "refused"}
    b.states["uart"] = ("failing", "offline")
    b.c.put("/api/setup/uart", json={"port": FTDI["id"]})
    assert b.saved["uart"] == {"on": True, "port": FTDI["id"]}
    u = b.one("uart")
    assert (u["tone"], u["text"]) == ("warn", "no access, step 2")
    b.capture.status["instruments"]["uart"]["now"] = FTDI
    b.states["uart"] = ("ok", "115200")
    assert (b.one("uart")["tone"], b.one("uart")["text"]) == ("warn", "step 3 of 4")
    b.c.put("/api/setup/uart/steps", json={"done": ["wire"]})
    assert b.one("uart")["text"] == "step 4 of 4"
    b.c.put("/api/setup/uart/steps", json={"done": ["wire", "check", "wire"]})
    u = b.one("uart")
    assert u["finished"] and (u["tone"], u["action"]) == ("ok", "open")
    assert b.saved["steps"]["uart"] == ["wire", "check"]


def test_the_analyzers_guide(b):
    b.states["analyzer"] = ("none", "not on this bench")
    a = b.one("analyzer")
    assert (a["tone"], a["text"], a["action"]) == ("idle", "not set up", "setup")
    b.c.put("/api/setup/analyzer", json={"on_bench": True})
    assert b.saved == {"analyzer": {"on": True}, "steps": {"analyzer": []}} and b.module_set == []
    a = b.one("analyzer")
    assert (a["on_bench"], a["tone"], a["text"]) == (True, "warn", "not running, step 1")
    b.states["analyzer"] = ("failing", "offline")  # its container runs, it can't open the analyzer
    b.capture.status["analyzers"] = []
    assert b.one("analyzer")["text"] == "not found, step 2"
    b.capture.status["analyzers"] = [{**FX2, "access": "refused"}]
    assert b.one("analyzer")["text"] == "no access, step 2"
    b.states["analyzer"] = ("ok", "nothing wired")
    assert b.one("analyzer")["text"] == "step 3 of 4"


def test_the_boards_usb_was_seen_once(b):
    b.capture.status["instruments"]["usb"].update(on=False, now=None, there=False)
    b.c.put("/api/setup/usb", json={"on_bench": True})
    b.capture.status["instruments"]["usb"].update(now=None, there=False)
    assert b.one("usb")["text"] == "not found, step 1"
    b.capture.status["instruments"]["usb"].update(now=BOARD, there=True)
    b.get()
    assert b.saved["steps"]["usb"] == ["plug", "access"]
    b.capture.status["instruments"]["usb"].update(now=None, there=False)  # it sleeps
    assert b.one("usb")["text"] == "step 3 of 4"


def test_steps_it_doesnt_have(b):
    assert b.c.put("/api/setup/uart/steps", json={"done": ["sleep"]}).status_code == 422
    assert b.c.put("/api/setup/nope/steps", json={"done": []}).status_code == 404


# changes ------------------------------------------------------------------------------------------------------
def test_what_capture_refuses_isnt_kept(b):
    b.capture.refuse = "the PPK2 powers the board: turn it off first"
    r = b.c.put("/api/setup/ppk2", json={"on_bench": False})
    assert r.status_code == 409 and r.json()["detail"] == b.capture.refuse
    assert b.saved is None


def test_the_analyzer_not_while_recording(b):
    b.busy = True
    assert b.c.put("/api/setup/analyzer", json={"on_bench": False}).status_code == 409
    assert b.saved is None and b.module_set == []
    b.busy = False
    b.c.put("/api/setup/analyzer", json={"on_bench": False})
    assert b.module_set == [("analyzer", {"enabled": False})]
    a = b.one("analyzer")
    assert (a["on_bench"], a["state"], a["text"]) == (False, "none", "not set up") and b.setup.off("analyzer")


def test_the_analyzer_switched_in_settings_modules(b):
    asyncio.run(b.setup.module_switched("analyzer", False))
    assert b.saved is None  # never set here: the module's own setting says it ("switched off")
    b.c.put("/api/setup/analyzer", json={"on_bench": False})
    asyncio.run(b.setup.module_switched("analyzer", True))
    assert b.saved["analyzer"] == {"on": True} and b.one("analyzer")["on_bench"]


def test_off_and_on_again_keeps_the_port(b):
    b.c.put("/api/setup/uart", json={"on_bench": True, "port": FTDI["id"]})
    b.c.put("/api/setup/uart", json={"on_bench": False})
    assert b.saved["uart"] == {"on": False, "port": FTDI["id"]}
    b.c.put("/api/setup/uart", json={"on_bench": True})
    assert b.saved["uart"] == {"on": True, "port": FTDI["id"]}
    b.c.put("/api/setup/uart", json={"port": None})  # back to .env's
    assert b.saved["uart"] == {"on": True, "port": None}


def test_a_ppk2_on_a_bench_without_one_in_dot_env(b):
    b.capture.status["instruments"]["ppk2"].update(on=False, env="", env_there=False)
    b.c.put("/api/setup/ppk2", json={"on_bench": True})
    assert b.saved["ppk2"] == {"on": True, "port": "auto"}


def test_agents_only_look(b):
    for method, path, body in (("PUT", "/api/setup/uart", {"on_bench": True}), ("PUT", "/api/setup/uart/steps", {"done": []}),
                               ("POST", "/api/setup/first-start", {"on": []})):
        assert b.c.request(method, path, json=body, headers={"X-PST-Client": "mcp"}).status_code == 403
    assert b.saved is None and b.capture.put == []
    assert b.c.get("/api/setup", headers={"X-PST-Client": "mcp"}).status_code == 200


# the first start ----------------------------------------------------------------------------------------------
def test_only_a_new_install_is_asked(b):
    assert b.get()["first_start"] is False
    b.new = True
    assert b.get()["first_start"] is True
    assert b.c.post("/api/setup/first-start", json={"skip": True}).json()["first_start"] is False
    assert b.saved == {"asked": True} and b.capture.put == []


def test_first_start_logs_only(b):
    b.new = True
    for s in b.capture.status["instruments"].values():  # compose's defaults, without the rules' names
        s.update(on=True, env="/host-dev/x", env_there=False, now=None, there=False)
    b.states["analyzer"] = ("none", "not on this bench")
    r = b.c.post("/api/setup/first-start", json={"on": ["uart"]}).json()
    assert b.capture.put == [("ppk2", {"on": False, "port": None}), ("uart", {"on": True, "port": ""}),
                             ("usb", {"on": False, "port": None})]
    assert b.saved["asked"] and b.saved["steps"] == {"uart": []}
    assert [i["on_bench"] for i in r["instruments"]] == [False, True, False, False] and not r["first_start"]


def test_first_start_everything(b):
    b.new = True
    cap = b.capture.status["instruments"]
    cap["ppk2"].update(env_there=False, there=False, now=None)
    cap["uart"].update(on=True, env="/host-dev/dut-uart", env_there=True, there=True, now=FTDI)
    b.states["analyzer"] = ("none", "not on this bench")
    r = b.c.post("/api/setup/first-start", json={"on": ["ppk2", "uart", "usb", "analyzer"]}).json()
    assert b.capture.put == [("ppk2", {"on": True, "port": "auto"})]  # the others' names are there: as they are
    assert b.saved["analyzer"] == {"on": True}
    assert set(b.saved["steps"]) == {"ppk2", "uart", "usb", "analyzer"}
    assert not any(i["finished"] for i in r["instruments"])  # each has its guide


def test_the_question_again_on_a_bench_in_use(b):
    """From the link in Settings: what stays as it is isn't touched, also while the PPK2 powers the board."""
    b.capture.refuse = "the PPK2 powers the board: turn it off first"
    r = b.c.post("/api/setup/first-start", json={"on": ["ppk2", "usb", "analyzer"]})
    assert r.status_code == 200 and b.capture.put == [] and b.saved == {"steps": {}, "asked": True}
    r = b.c.post("/api/setup/first-start", json={"on": ["usb", "analyzer"]})
    assert r.status_code == 409
    assert b.c.post("/api/setup/first-start", json={"on": ["bogus"]}).status_code == 422


def test_first_ports_keeps_a_port_that_was_set():
    cap = {"instruments": {"ppk2": own("ppk2", on=True, set=True, port="auto", there=False, env_there=False),
                           "uart": own("uart", on=False, set=True, port=FTDI["id"]), "usb": own("usb", on=False, set=True)}}
    assert first_ports(["ppk2"], cap) == {}


# the api's start ----------------------------------------------------------------------------------------------
def test_push_only_what_capture_lacks(b):
    b.settings["instruments"] = {"uart": {"on": True, "port": FTDI["id"]}, "usb": {"on": True, "port": None}, "asked": True}
    b.capture.status["instruments"]["usb"].update(set=True, port=None)
    asyncio.run(b.setup.push())
    assert b.capture.put == [("uart", {"on": True, "port": FTDI["id"]})]
    asyncio.run(b.setup.push())
    assert len(b.capture.put) == 1
    b.settings["instruments"] = {}
    asyncio.run(b.setup.push())  # nothing set: .env's, capture isn't told anything
    assert len(b.capture.put) == 1


def test_push_refused_is_not_fatal(b):
    b.settings["instruments"] = {"uart": {"on": True, "port": FTDI["id"]}}
    b.capture.refuse = "a session is recording: stop it first"
    asyncio.run(b.setup.push())


# the rest of the api ------------------------------------------------------------------------------------------
def test_not_through_the_capture_pass_through():
    for method in ("PUT", "POST"):
        assert TestClient(main.app).request(method, "/api/device/setup/ppk2", json={"on": False}).status_code == 403


def test_not_through_the_generic_settings():
    r = TestClient(main.app).put("/api/settings/instruments", json={"value": {}})
    assert r.status_code == 409 and "/api/setup" in r.json()["detail"]


def test_shown_and_steps_are_pure():
    cap = {"instruments": {"ppk2": own("ppk2", now=PPK2)}, "serial": [PPK2], "analyzers": []}
    steps = steps_of("ppk2", inst("ppk2", "idle", "not measuring"), cap, {"steps": {"ppk2": ["wire", "check"]}})
    assert all(s["ok"] for s in steps)
    assert shown("ppk2", inst("ppk2", "idle", "not measuring"), steps)["tone"] == "idle"
    assert choices("ppk2", cap) == [{**PPK2, "used_by": None}]


@pytest.mark.parametrize("error", [HTTPException(409, "x")])
def test_a_database_that_fails_is_said(b, error):
    async def save(k, v):
        raise error
    b.setup.d.save_setting = save
    assert b.c.put("/api/setup/uart", json={"on_bench": True}).status_code == 409
