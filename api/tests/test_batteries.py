"""A project's batteries (migration 018) on a real database: the list and its default, the one a revision picks, and
who shows it: the bench, a session, the Overview. Needs TEST_DATABASE_URL, like test_scratch.py."""

from test_scratch import api, db_url, new_session, pytestmark, sql  # noqa: F401 (fixtures)


def rev_body(r, **overrides):
    return {"name": r["name"], "status": r["status"], "notes": r["notes"], "power": r["power"],
            "overrides": {**r["overrides"], **overrides}}


def test_a_projects_batteries_and_a_revisions(api):  # noqa: F811
    c, _cap, url = api
    p = c.post("/api/projects", json={"name": "Garden node"}).json()
    pid, rev = p["id"], p["revisions"][0]
    assert p["batteries"] == [] and rev["battery"] is None  # none until one is set

    put = lambda items, **kw: c.put(f"/api/projects/{pid}/batteries", json=items, **kw)  # noqa: E731
    lipo, aa = {"name": "1000 mAh LiPo", "capacity_mah": 1000}, {"name": "2× AA", "capacity_mah": 2500}
    p = put([lipo, aa]).json()
    assert [(b["id"], b["default"]) for b in p["batteries"]] == [("b1", True), ("b2", False)]
    assert p["revisions"][0]["battery"] == {"id": "b1", "name": "1000 mAh LiPo", "capacity_mah": 1000, "from": "project"}
    assert put([lipo, lipo]).status_code == 422
    assert put([lipo], headers={"x-pst-client": "mcp"}).status_code == 403  # agents only read projects
    assert c.put("/api/projects/9999/batteries", json=[]).status_code == 404

    # the project's other settings leave them alone
    body = {k: p[k] for k in ("name", "notes", "profile_id", "wake_threshold_ua", "log_baud", "streams")}
    assert len(c.put(f"/api/projects/{pid}", json={**body, "notes": "soil"}).json()["batteries"]) == 2

    # the revision picks the other one; a copy of it does too; a controller can't
    put_rev = lambda r, **o: c.put(f"/api/revisions/{r['id']}", json=rev_body(r, **o))  # noqa: E731
    assert put_rev(rev, battery="b9").status_code == 422
    p = put_rev(rev, battery="b2").json()
    assert p["revisions"][0]["battery"]["from"] == "revision" and p["revisions"][0]["battery"]["capacity_mah"] == 2500
    p = c.post(f"/api/projects/{pid}/revisions", json={"name": "Rev B"}).json()
    assert [(r["name"], r["battery"]["id"]) for r in p["revisions"]] == [("Rev B", "b2"), ("Rev A", "b2")]
    b = p["revisions"][0]
    t = sql(url, "SELECT id FROM controller_types WHERE kind = 'board' ORDER BY id LIMIT 1")[0]["id"]
    ctl = {"revision_id": b["id"], "name": "C6 #1", "type_id": t, "voltage_mv": 3300}
    assert c.post(f"/api/projects/{pid}/controllers", json={**ctl, "overrides": {"battery": "b1"}}).status_code == 422
    p = c.post(f"/api/projects/{pid}/controllers", json=ctl).json()
    cid = p["revisions"][0]["controllers"][0]["id"]

    # setting its logs keeps the battery; a battery in use stays
    assert c.put(f"/api/projects/{pid}/streams", json={"level": "revision", "id": b["id"], "streams": {}, "log_baud": 9600}).status_code == 200
    assert c.get(f"/api/projects/{pid}").json()["revisions"][0]["overrides"] == {"battery": "b2", "log_baud": 9600}
    b1, b2 = p["batteries"]
    r = put([b1])
    assert r.status_code == 409 and "Rev A, Rev B" in r.json()["detail"]

    # who shows it: the bench, a session and the Overview
    assert c.put("/api/bench", json={"controller_id": cid}).status_code == 200
    assert c.get("/api/bench").json()["battery"]["capacity_mah"] == 2500
    sid = new_session(url)
    assert c.get(f"/api/sessions/{sid}").json()["battery"] is None  # without a project
    sql(url, "UPDATE sessions SET project_id = %s, revision_id = %s, controller_id = %s WHERE id = %s", (pid, b["id"], cid, sid))
    assert c.get(f"/api/sessions/{sid}").json()["battery"]["id"] == "b2"
    ov = lambda q="": c.get(f"/api/projects/{pid}/overview{q}").json()["capacity_mah"]  # noqa: E731
    assert (ov(), ov("?capacity_mah=500")) == (2500, 500)
    sql(url, "UPDATE sessions SET revision_id = NULL WHERE id = %s", (sid,))
    assert c.get(f"/api/sessions/{sid}").json()["battery"]["id"] == "b1"  # its revision is gone: the project's default

    # back to the default, then none at all
    for r in c.get(f"/api/projects/{pid}").json()["revisions"]:
        o = {k: v for k, v in r["overrides"].items() if k != "battery"}
        assert c.put(f"/api/revisions/{r['id']}", json={**rev_body(r), "overrides": o}).status_code == 200
    p = put([{**b1, "default": False}, {**b2, "default": True}]).json()
    assert p["revisions"][0]["battery"]["id"] == "b2"
    assert put([b1]).status_code == 200
    assert put([]).json()["revisions"][0]["battery"] is None
    assert ov() is None
    assert c.get("/api/bench").json()["battery"] is None


def test_scratch_has_batteries_too(api):  # noqa: F811
    c, _cap, _url = api
    s = c.get("/api/projects").json()[0]
    p = c.put(f"/api/projects/{s['id']}/batteries", json=[{"name": "LiPo", "capacity_mah": 500}]).json()
    assert p["scratch"] and p["revisions"][0]["battery"]["capacity_mah"] == 500
