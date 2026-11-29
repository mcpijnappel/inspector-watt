"""Scratch, the built-in project (migration 017), on a real database: it always exists and can't be deleted or renamed;
a Generic board only there; recording and saving the live buffer refused with nothing on the bench, else linked to
the bench's project; a session moves to another project; a deleted project's sessions move to Scratch.

Needs TEST_DATABASE_URL (a TimescaleDB server, as for test_migrations.py): it makes a database of its own there."""

import asyncio
import os
import uuid

import httpx
import pytest

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="needs TEST_DATABASE_URL (a TimescaleDB server)")


@pytest.fixture
def db_url():
    import psycopg

    name = f"scratch_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"CREATE DATABASE {name}")
    yield URL.rsplit("/", 1)[0] + "/" + name
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"DROP DATABASE {name} WITH (FORCE)")


class Capture:
    """What the api asks the capture service; a recording "starts" as the session row the test made."""

    def __init__(self):
        self.calls: list[tuple[str, str, bytes]] = []
        self.session_id: int | None = None
        self.recording = False

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.calls.append((req.method, req.url.path, req.content))
        p = req.url.path
        if p == "/status":
            return httpx.Response(200, json={"session": {"active": self.recording}, "ppk2": {}})
        if p == "/sessions" and req.method == "POST":
            return httpx.Response(200, json={"session": {"id": self.session_id}})
        if p == "/sessions/save-buffer":
            return httpx.Response(200, json={"saved": self.session_id, "duration_s": 5})
        if p in ("/ppk2/device", "/streams"):
            return httpx.Response(200, json={})
        return httpx.Response(200, json=[])


@pytest.fixture
def api(db_url, monkeypatch):
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    from api import main

    cap = Capture()
    monkeypatch.setattr(main, "pool", AsyncConnectionPool(db_url, open=False, kwargs={"row_factory": dict_row, "autocommit": True}))
    monkeypatch.setattr(main, "capture", httpx.AsyncClient(base_url="http://capture", transport=httpx.MockTransport(cap.handler)))
    monkeypatch.setattr(main, "OTA_PORT", 0)

    async def idle():
        await asyncio.Event().wait()
    monkeypatch.setattr(main.resources, "run", idle)
    from fastapi.testclient import TestClient

    with TestClient(main.app) as c:
        yield c, cap, db_url


def sql(url, q, p=None):
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(url, autocommit=True, row_factory=dict_row) as c:
        cur = c.execute(q, p)
        return cur.fetchall() if cur.description else None


def new_session(url, name="t", status="stopped"):
    return sql(url, "INSERT INTO sessions (name, kind, started_at, status, config) VALUES (%s, 'detail', now(), %s, '{}') "
                    "RETURNING id", (name, status))[0]["id"]


def test_scratch_always_there_and_stays(api):
    c, _cap, _url = api
    garden = c.post("/api/projects", json={"name": "Garden node"}).json()
    ps = c.get("/api/projects").json()
    assert [p["name"] for p in ps] == ["Garden node", "Scratch"]  # Scratch last
    s = ps[1]
    assert s["scratch"] is True and s["current"] == "Scratch" and not garden["scratch"]
    assert c.delete(f"/api/projects/{s['id']}").status_code == 409
    full = c.get(f"/api/projects/{s['id']}").json()
    body = {k: full[k] for k in ("name", "notes", "profile_id", "wake_threshold_ua", "log_baud", "streams")}
    assert c.put(f"/api/projects/{s['id']}", json={**body, "name": "Mine"}).status_code == 422
    assert c.put(f"/api/projects/{s['id']}", json={**body, "log_baud": 9600}).json()["log_baud"] == 9600  # its settings may change
    assert c.post(f"/api/projects/{s['id']}/revisions", json={"name": "Rev B"}).status_code == 409
    rev = full["revisions"][0]
    rbody = {"name": rev["name"], "status": rev["status"], "notes": "", "overrides": {}, "power": None}
    assert c.put(f"/api/revisions/{rev['id']}", json={**rbody, "name": "X"}).status_code == 409
    assert c.put(f"/api/revisions/{rev['id']}", json={**rbody, "notes": "bench odds and ends"}).status_code == 200
    assert c.post("/api/projects", json={"name": "scratch"}).status_code == 409  # its name is taken


def test_recording_needs_a_board_on_the_bench(api):
    c, cap, url = api
    for path in ("/api/sessions", "/api/device/sessions/save-buffer"):
        r = c.post(path, json={"name": "t", "start_idx": 0, "end_idx": 10})
        assert r.status_code == 409 and r.json()["detail"].startswith("nothing is on the bench"), path
    assert not any(p in ("/sessions", "/sessions/save-buffer") for _m, p, _b in cap.calls)  # capture never asked
    # not around the api either: capture's own session routes aren't passed through
    assert c.post("/api/device/sessions", json={"name": "t"}).status_code == 403
    assert c.post("/api/device/sessions/stop", json={}).status_code == 403

    # a Generic board in Scratch: on the bench, then a recording and a saved piece of the buffer belong to Scratch
    g = c.post("/api/scratch/board", json={"type_id": None, "voltage_mv": 3300, "max_mv": 3600}).json()
    assert (g["name"], g["type"]["kind"], g["limit_mv"], g["voltage_mv"]) == ("Generic board", "generic", 3600, 3300)
    b = c.put("/api/bench", json={"controller_id": g["id"]}).json()
    assert b["label"] == "Scratch · Generic board" and b["project"]["scratch"] is True
    assert any(p == "/ppk2/device" and b'"max_mv":3600' in body for _m, p, body in cap.calls)
    cap.session_id = new_session(url, "rec")
    assert c.post("/api/sessions", json={"name": "rec"}).status_code == 200
    cap.session_id = new_session(url, "piece")
    assert c.post("/api/device/sessions/save-buffer", json={"name": "piece", "start_idx": 0, "end_idx": 10}).status_code == 200
    rows = sql(url, "SELECT s.name, p.scratch, s.controller_id, s.config->'bench'->>'controller_type' AS t FROM sessions s "
                    "JOIN projects p ON p.id = s.project_id ORDER BY s.id")
    assert rows == [{"name": n, "scratch": True, "controller_id": g["id"], "t": "Generic board"} for n in ("rec", "piece")]


def test_generic_board_only_in_scratch_and_one_per_library_board(api):
    c, _cap, _url = api
    garden = c.post("/api/projects", json={"name": "Garden node"}).json()
    rid = garden["revisions"][0]["id"]
    r = c.post(f"/api/projects/{garden['id']}/controllers",
               json={"revision_id": rid, "name": "G", "type_id": None, "voltage_mv": 3300, "max_mv": 3600})
    assert r.status_code == 422 and "Scratch only" in r.json()["detail"]
    assert c.post("/api/scratch/board", json={"type_id": None, "voltage_mv": 3300}).status_code == 422  # needs its max
    assert c.post("/api/scratch/board", json={"type_id": None, "voltage_mv": 3900, "max_mv": 3600}).status_code == 422
    g1 = c.post("/api/scratch/board", json={"type_id": None, "voltage_mv": 3300, "max_mv": 3600}).json()
    g2 = c.post("/api/scratch/board", json={"type_id": None, "voltage_mv": 1800, "max_mv": 2000}).json()
    assert g1["id"] == g2["id"] and (g2["voltage_mv"], g2["limit_mv"]) == (1800, 2000)  # the same one, new voltage
    xiao = next(t for t in c.get("/api/controllers").json() if t["name"] == "XIAO ESP32C6")
    x1 = c.post("/api/scratch/board", json={"type_id": xiao["id"]}).json()
    assert (x1["name"], x1["power_input"], x1["voltage_mv"]) == ("XIAO ESP32C6", "Battery pads", 3700)
    assert c.post("/api/scratch/board", json={"type_id": xiao["id"]}).json()["id"] == x1["id"]
    rp = next(t for t in c.get("/api/controllers").json() if t["name"] == "XIAO RP2040")
    assert c.post("/api/scratch/board", json={"type_id": rp["id"]}).json()["voltage_mv"] == 3300  # its 3V3 pin
    scratch = next(p for p in c.get("/api/projects").json() if p["scratch"])
    assert [x["name"] for x in scratch["controllers"]] == ["Generic board", "XIAO ESP32C6", "XIAO RP2040"]
    # agents read it, but don't put boards there
    assert c.post("/api/scratch/board", json={"type_id": xiao["id"]}, headers={"x-pst-client": "mcp"}).status_code == 403
    # the bench menu lists Scratch last, its Generic board by that name
    choices = c.get("/api/bench/choices").json()
    assert choices[-1]["scratch"] is True and choices[-1]["controllers"][0]["type"] == "Generic board"


def test_move_a_session_and_a_deleted_projects_sessions_go_to_scratch(api):
    c, cap, url = api
    xiao = next(t for t in c.get("/api/controllers").json() if t["name"] == "XIAO ESP32C6")
    garden = c.post("/api/projects", json={"name": "Garden node"}).json()
    rev_a = garden["revisions"][0]["id"]
    garden = c.post(f"/api/projects/{garden['id']}/controllers", json={"revision_id": rev_a, "name": "C6 #1", "type_id": xiao["id"]}).json()
    c6 = garden["revisions"][0]["controllers"][0]["id"]
    garden = c.post(f"/api/projects/{garden['id']}/revisions", json={"name": "Rev B"}).json()
    rev_b = garden["revisions"][0]["id"]
    g = c.post("/api/scratch/board", json={"type_id": None, "voltage_mv": 3300, "max_mv": 3600}).json()
    c.put("/api/bench", json={"controller_id": g["id"]})
    cap.session_id = sid = new_session(url)
    c.post("/api/sessions", json={"name": "t"})

    # to the project: its current revision by default, no controller unless one is given
    s = c.post(f"/api/sessions/{sid}/move", json={"project_id": garden["id"]}).json()
    assert (s["project_name"], s["revision_name"], s["controller_id"]) == ("Garden node", "Rev B", None)
    s = c.post(f"/api/sessions/{sid}/move", json={"project_id": garden["id"], "revision_id": rev_a, "controller_id": c6}).json()
    assert (s["revision_name"], s["controller_name"]) == ("Rev A", "C6 #1")
    assert s["config"]["bench"]["project"] == "Scratch"  # what applied when it was recorded stays
    for bad, code in (({"project_id": 999}, 404), ({"project_id": garden["id"], "revision_id": 999}, 404),
                      ({"project_id": garden["id"], "revision_id": rev_b, "controller_id": c6}, 404)):  # c6 is Rev A's
        assert c.post(f"/api/sessions/{sid}/move", json=bad).status_code == code, bad
    assert c.post(f"/api/sessions/{sid}/move", json={"project_id": garden["id"]}, headers={"x-pst-client": "mcp"}).status_code == 403
    running = new_session(url, "running", "running")
    assert c.post(f"/api/sessions/{running}/move", json={"project_id": garden["id"]}).status_code == 409

    # deleting the project: its sessions go to Scratch, not nowhere
    r = c.delete(f"/api/projects/{garden['id']}").json()
    assert r["sessions_moved"] == 1
    s = c.get(f"/api/sessions/{sid}").json()
    assert (s["project_name"], s["revision_name"], s["controller_id"]) == ("Scratch", "Scratch", None)


def test_deleting_a_project_with_its_sessions(api):
    c, _cap, url = api
    door = c.post("/api/projects", json={"name": "Door sensor"}).json()
    keep = new_session(url, "kept elsewhere")
    gone = [new_session(url, n) for n in ("a", "b")]
    for sid in gone:
        assert c.post(f"/api/sessions/{sid}/move", json={"project_id": door["id"]}).status_code == 200
    assert c.delete(f"/api/projects/{door['id']}?sessions=nope").status_code == 422
    running = new_session(url, "rec", "running")
    sql(url, "UPDATE sessions SET project_id = %s WHERE id = %s", (door["id"], running))
    assert c.delete(f"/api/projects/{door['id']}?sessions=delete").status_code == 409  # one of them records
    assert c.get(f"/api/sessions/{gone[0]}").status_code == 200  # nothing went
    sql(url, "UPDATE sessions SET project_id = NULL WHERE id = %s", (running,))
    r = c.delete(f"/api/projects/{door['id']}?sessions=delete").json()
    assert (r["sessions_deleted"], r["sessions_moved"]) == (2, 0)
    for sid in gone:
        assert c.get(f"/api/sessions/{sid}").status_code == 404
    assert c.get(f"/api/sessions/{keep}").status_code == 200
    assert c.get(f"/api/projects/{door['id']}").status_code == 404
