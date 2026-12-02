"""Uploads per board: the upload token says which board (controller) an upload is for, capture gets that board (it
checks the chip), an upload for another board than the one on the bench asks to switch the bench, the api does the
switch (never for an agent), and what was flashed is stored on the board."""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from api import main


def bench(cid, name, mcu="ESP32-C6", family="esp32", status="current"):
    return {"controller": {"id": cid, "name": name, "type": {"name": "XIAO", "mcu": mcu, "flash_family": family},
                           "firmware": None, "limit_mv": 4200},
            "revision": {"id": 1, "name": "Rev B", "status": status}, "project": {"id": 1, "name": "Garden node"},
            "label": f"Garden node · {name}"}


class FakeCapture:
    """capture's /flash, /status and /power, as far as the api uses them."""

    def __init__(self):
        self.posted = []
        self.answers = []
        self.power = []
        self.stuck = False  # it refuses to switch off
        self.job = {"id": 9, "status": "queued", "question": None, "board": None}
        self.powered = True
        self.recording = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        p = request.url.path
        if p == "/flash" and request.method == "POST":
            body = json.loads(request.content)
            self.posted.append(body)
            self.job = {**self.job, "board": body.get("board"), "bench": body.get("bench")}
            return httpx.Response(200, json=self.job)
        if p == "/flash/9" and request.method == "GET":
            return httpx.Response(200, json=self.job)
        if p == "/flash/9/answer":
            self.answers.append(json.loads(request.content)["choice"])
            return httpx.Response(200, json=self.job)
        if p == "/status":
            return httpx.Response(200, json={"power": {"on": self.powered}, "session": {"active": self.recording}})
        if p == "/power":
            self.power.append(json.loads(request.content))
            if self.stuck:
                return httpx.Response(409, json={"detail": "PPK2 not connected"})
            self.powered = False
            return httpx.Response(200, json={})
        return httpx.Response(404, json={"detail": "no"})


@pytest.fixture
def env(monkeypatch):
    cap = FakeCapture()
    monkeypatch.setattr(main, "capture", httpx.AsyncClient(base_url="http://capture", transport=httpx.MockTransport(cap.handler)))
    boards = {1: bench(1, "C6 #1"), 2: bench(2, "C6 #2"), 3: bench(3, "RP2040", "RP2040", "rp2"),
              4: bench(4, "Old", status="retired")}
    state = {"bench": 1, "pushed": [], "firmware": []}

    async def board_tokens():
        return [("tok-1", 1), ("tok-2", 2), ("tok-3", 3)]  # the retired revision's board has none that works

    async def bench_of(cid):
        return boards.get(cid)

    async def bench_id():
        return state["bench"]

    async def push_bench(b):
        state["pushed"].append(b["controller"]["id"])
        state["bench"] = b["controller"]["id"]
        return {}

    async def q_all(sql, params=None):
        if sql.startswith("UPDATE controllers SET firmware"):
            state["firmware"].append((params[1], params[0].obj))
        return []

    for name, fn in (("board_tokens", board_tokens), ("bench_of", bench_of), ("bench_id", bench_id),
                     ("push_bench", push_bench), ("q_all", q_all)):
        monkeypatch.setattr(main, name, fn)
    monkeypatch.setattr(main, "WATCH_S", 0.01)
    return cap, state


UPLOAD = {"chip": "esp32c6", "images": [{"offset": 65536, "data_b64": "YXBw"}], "meta": {"project": "garden-node"}}


def test_the_token_says_which_board():
    tokens = [("aaa", 1), ("bbb", 2)]
    assert main.token_board(tokens, "bbb") == 2 and main.token_board(tokens, "ccc") is None
    assert (main.mcu_chip("ESP32-C6"), main.mcu_chip("RP2040"), main.mcu_chip("ESP32-C61")) == ("esp32c6", "rp2040", "esp32c61")
    info = main.board_info(bench(3, "RP2040", "RP2040", "rp2"))
    assert info == {"controller_id": 3, "label": "Garden node · RP2040", "name": "RP2040", "mcu": "RP2040",
                    "family": "rp2", "chip": "rp2040"}
    assert main.board_info(bench(5, "nRF", "nRF52840", None))["chip"] == ""  # can't flash it: capture says so


def test_upload_for_the_bench_board(env):
    cap, state = env
    c = TestClient(main.app)
    assert c.post("/api/flash", json=UPLOAD).status_code == 401
    assert c.post("/api/flash", json=UPLOAD, headers={"Authorization": "Bearer nope"}).status_code == 401
    r = c.post("/api/flash", json={**UPLOAD, "board": {"controller_id": 3}}, headers={"Authorization": "Bearer tok-1"})
    assert r.status_code == 200
    sent = cap.posted[-1]
    assert sent["board"]["controller_id"] == 1 and sent["board"]["chip"] == "esp32c6"  # from the token, not the body
    assert sent["bench"] is None and "switch_bench" not in sent


def test_upload_for_another_board_asks_or_is_refused(env):
    cap, state = env
    c = TestClient(main.app)
    r = c.post("/api/flash", json={**UPLOAD, "switch_bench": "no"}, headers={"Authorization": "Bearer tok-2"})
    assert r.status_code == 409 and "the bench has Garden node · C6 #1" in r.json()["detail"]
    assert c.post("/api/flash", json={**UPLOAD, "switch_bench": "maybe"},
                  headers={"Authorization": "Bearer tok-2"}).status_code == 422
    r = c.post("/api/flash", json=UPLOAD, headers={"Authorization": "Bearer tok-2"})
    assert r.status_code == 200 and cap.posted[-1]["bench"] == {"switch": "ask", "from": "Garden node · C6 #1"}
    # the question in the web UI or the upload script: an agent can't answer it
    cap.job = {**cap.job, "status": "waiting_bench", "question": {"kind": "bench", "auto": False}}
    assert c.post("/api/flash/9/answer", json={"choice": "switch"}, headers={"X-PST-Client": "mcp"}).status_code == 403
    assert not cap.answers and state["bench"] == 1
    cap.recording = True
    assert c.post("/api/flash/9/answer", json={"choice": "switch"}).status_code == 409  # not while recording
    cap.recording = False
    cap.stuck = True  # the board there can't be switched off: the bench doesn't change under it
    assert c.post("/api/flash/9/answer", json={"choice": "switch"}).status_code == 409
    assert state["bench"] == 1 and not cap.answers
    cap.stuck = False
    cap.power.clear()
    assert c.post("/api/flash/9/answer", json={"choice": "switch"}).status_code == 200
    assert state["pushed"] == [2] and cap.power == [{"on": False, "by": "flash"}] and cap.answers == ["switch"]


def test_switch_yes_switches_by_itself_and_the_board_keeps_its_firmware(env):
    cap, state = env

    async def run():
        r = await main.start_flash(UPLOAD, 3, "yes")
        assert r.status_code == 200 and cap.posted[-1]["bench"]["switch"] == "yes"
        cap.job = {**cap.job, "status": "waiting_bench", "question": {"kind": "bench", "auto": True}}
        for _ in range(200):
            if cap.answers:
                break
            await asyncio.sleep(0.01)
        assert cap.answers == ["switch"] and state["bench"] == 3
        cap.job = {**cap.job, "status": "done", "question": None, "finished": 1764400000.0, "chip": "rp2040",
                   "mac": None, "meta": {"project": "garden-node", "env": "xiao_rp2040", "version": "0.3.1", "git": "a1b2c3d"}}
        await asyncio.gather(*main.watchers)
    asyncio.run(run())
    cid, fw = state["firmware"][0]
    assert cid == 3 and (fw["project"], fw["env"], fw["version"], fw["git"], fw["chip"], fw["job"]) == \
        ("garden-node", "xiao_rp2040", "0.3.1", "a1b2c3d", "rp2040", 9)
    assert fw["at"].startswith("2025-11-29")


def test_a_retired_revisions_board_cant_upload(env):
    async def run():
        with pytest.raises(main.HTTPException) as e:
            await main.start_flash(UPLOAD, 4)
        assert e.value.status_code == 409 and "retired" in e.value.detail
    asyncio.run(run())
