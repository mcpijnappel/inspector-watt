"""A project's own phase rules (migration 019) on a real database: copied from a preset, a revision's own, the sessions
that follow them, and what the migration makes of a database from before. Needs TEST_DATABASE_URL, like test_scratch.py."""

import asyncio
from importlib import resources

import psycopg
from psycopg.types.json import Jsonb
from test_scratch import api, db_url, new_session, pytestmark, sql  # noqa: F401 (fixtures)

RULES = [{"name": "Boot", "color": "#000000", "match": "contains", "pattern": "boot", "snap": False},
         {"name": "Sleep", "color": "#111111", "match": "contains", "pattern": "sleep", "snap": False}]
TYPES = [{"name": "Wake", "begin": "Boot", "end": None, "must": [], "exclude": [], "woken_by": []}]


def rules_of(c, pid):
    return next(p for p in c.get("/api/profiles").json() if p["id"] == pid)


def test_a_project_copies_a_preset_and_they_never_touch_each_other(api):  # noqa: F811
    c, _cap, _url = api
    default = next(p for p in c.get("/api/profiles").json() if p["name"] == "Default")
    assert default["project_id"] is None
    mine = c.post("/api/profiles", json={"name": "ESP deep-sleep", "rules": RULES, "types": TYPES, "wake_pattern": "by (.+)"}).json()
    assert c.post("/api/profiles", json={"name": "ESP deep-sleep"}).status_code == 409
    assert c.post("/api/profiles", json={"name": "  "}).status_code == 422
    assert c.put(f"/api/profiles/{default['id']}", json={"name": "ESP deep-sleep"}).status_code == 409

    # Scratch got a copy of Default in the migration; a new project copies the preset given, or starts without rules
    scratch = next(p for p in c.get("/api/projects").json() if p["scratch"])
    own = rules_of(c, scratch["profile_id"])
    assert (own["name"], own["rules"], own["types"]) == ("Scratch", default["rules"], default["types"])
    g = c.post("/api/projects", json={"name": "Garden node", "preset_id": mine["id"]}).json()
    assert g["phases"] == ["Boot", "Sleep"] and g["revisions"][0]["profile_id"] is None
    p = rules_of(c, g["profile_id"])
    assert (p["name"], p["project_name"], p["rules"], p["types"], p["wake_pattern"]) == ("Garden node", "Garden node", RULES, TYPES, "by (.+)")
    d = c.post("/api/projects", json={"name": "Door sensor"}).json()
    assert d["phases"] == [] and rules_of(c, d["profile_id"])["rules"] == []
    assert c.post("/api/projects", json={"name": "X", "preset_id": 999}).status_code == 422
    assert c.post("/api/projects", json={"name": "X", "preset_id": p["id"]}).status_code == 422  # another project's rules

    # edits don't cross over, and a preset goes without touching the project
    c.put(f"/api/profiles/{p['id']}", json={"rules": RULES[:1]})
    assert rules_of(c, mine["id"])["rules"] == RULES
    c.put(f"/api/profiles/{mine['id']}", json={"rules": RULES[1:], "types": [], "name": "ESP"})
    assert rules_of(c, p["id"])["rules"] == RULES[:1] and rules_of(c, p["id"])["types"] == TYPES
    assert c.delete(f"/api/profiles/{mine['id']}").status_code == 200
    assert c.delete(f"/api/profiles/{mine['id']}").status_code == 404
    assert rules_of(c, p["id"])["rules"] == RULES[:1]

    # a project's own rules: no name of their own, and they don't go
    assert c.put(f"/api/profiles/{p['id']}", json={"name": "Garden node", "wake_pattern": ""}).json()["wake_pattern"] is None
    assert c.put(f"/api/profiles/{p['id']}", json={"name": "Mine"}).status_code == 422
    r = c.delete(f"/api/profiles/{p['id']}")
    assert r.status_code == 409 and "Garden node's own rules" in r.json()["detail"]
    # with the project they do
    assert c.delete(f"/api/projects/{g['id']}").status_code == 200
    assert all(x["project_id"] != g["id"] for x in c.get("/api/profiles").json())


def test_sessions_follow_their_project_and_a_revisions_own_rules(api):  # noqa: F811
    c, _cap, url = api
    mine = c.post("/api/profiles", json={"name": "mine", "rules": RULES, "types": TYPES}).json()
    g = c.post("/api/projects", json={"name": "Garden node", "preset_id": mine["id"]}).json()
    d = c.post("/api/projects", json={"name": "Door sensor"}).json()
    a = g["revisions"][0]
    sid = new_session(url)
    sql(url, "UPDATE sessions SET project_id = %s, revision_id = %s, n_samples = 2000000 WHERE id = %s", (g["id"], a["id"], sid))
    for i, text in enumerate(["boot", "sleep", "boot"]):
        sql(url, "INSERT INTO log_lines (session_id, source, ts, text, wall) SELECT id, 'uart', started_at + %s * interval '1 s', %s, now() "
                 "FROM sessions WHERE id = %s", (i + 1, text, sid))
    sql(url, "UPDATE sessions SET config = '{\"main_log\": \"uart\"}' WHERE id = %s", (sid,))
    prof = lambda: c.get(f"/api/sessions/{sid}/phases").json()["profile"]  # noqa: E731
    assert (prof()["id"], prof()["project_id"], prof()["revision_id"]) == (g["profile_id"], g["id"], None)

    # tests of rules that aren't saved, types on them too
    t = c.post(f"/api/sessions/{sid}/types/test", json={"types": TYPES, "rules": RULES}).json()
    assert t[0]["error"] is None and t[0]["name"] == "Wake"
    other = [{**RULES[0], "name": "Nap", "pattern": "sleep"}]
    t = c.post(f"/api/sessions/{sid}/types/test", json={"types": [{"name": "Nap", "begin": "Nap"}], "rules": other}).json()
    assert (t[0]["error"], t[0]["gaps"]) == (None, 0)
    assert c.post(f"/api/sessions/{sid}/types/test", json={"types": [{"name": "Nap", "begin": "Nap"}]}).json()[0]["error"]

    # Rev A gets its own (agents don't give it them): its sessions are read with those, and follow the project again after
    assert c.post(f"/api/revisions/{a['id']}/rules", headers={"x-pst-client": "mcp"}).status_code == 403
    g = c.post(f"/api/revisions/{a['id']}/rules").json()
    own = g["revisions"][0]["profile_id"]
    assert own != g["profile_id"] and prof()["id"] == own and prof()["name"] == "Garden node Rev A"
    assert rules_of(c, own)["rules"] == RULES
    assert c.post(f"/api/revisions/{a['id']}/rules").status_code == 409
    c.put(f"/api/profiles/{own}", json={"rules": RULES[:1]})
    assert len(prof()["rules"]) == 1 and len(rules_of(c, g["profile_id"])["rules"]) == 2
    assert c.get(f"/api/sessions/{sid}").json()["profile_id"] == own
    # a copy of the revision takes a copy of its rules
    g = c.post(f"/api/projects/{g['id']}/revisions", json={"name": "Rev B"}).json()
    b = g["revisions"][0]
    assert b["profile_id"] not in (own, None, g["profile_id"]) and len(rules_of(c, b["profile_id"])["rules"]) == 1
    # editing the revision keeps its rules; they aren't a setting it overrides
    body = {"name": "Rev A", "status": "old", "notes": "x", "power": None}
    assert c.put(f"/api/revisions/{a['id']}", json={**body, "overrides": {"profile_id": 1}}).status_code == 422
    g = c.put(f"/api/revisions/{a['id']}", json={**body, "overrides": {}}).json()
    assert g["revisions"][1]["profile_id"] == own
    assert c.delete(f"/api/revisions/{a['id']}/rules", headers={"x-pst-client": "mcp"}).status_code == 403
    g = c.delete(f"/api/revisions/{a['id']}/rules").json()
    assert g["revisions"][1]["profile_id"] is None and prof()["id"] == g["profile_id"]
    assert c.delete(f"/api/revisions/{a['id']}/rules").status_code == 404
    scratch = next(p for p in c.get("/api/projects").json() if p["scratch"])
    assert c.post(f"/api/revisions/{scratch['revisions'][0]['id']}/rules").status_code == 409  # it has one revision

    # moved: read with the other project's (none yet), and a patch can't link it to other rules
    c.post(f"/api/sessions/{sid}/move", json={"project_id": d["id"]})
    assert prof()["id"] == d["profile_id"] and prof()["rules"] == []
    assert c.get(f"/api/sessions/{sid}/cycles").status_code == 404
    c.patch(f"/api/sessions/{sid}", json={"profile_id": mine["id"], "name": "renamed"})
    assert prof()["id"] == d["profile_id"] and c.get(f"/api/sessions/{sid}").json()["name"] == "renamed"
    # without a project (from before there were projects): the first preset
    sql(url, "UPDATE sessions SET project_id = NULL, revision_id = NULL WHERE id = %s", (sid,))
    assert (prof()["name"], prof()["project_id"]) == ("Default", None)


def test_the_migration_gives_every_project_its_own_copy(db_url, monkeypatch):  # noqa: F811
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    from api import migrate

    real = resources.files("api.migrations")

    class Until018:
        def iterdir(self):
            return [f for f in real.iterdir() if f.name < "019"]

    async def up():
        pool = AsyncConnectionPool(db_url, open=False, kwargs={"row_factory": dict_row, "autocommit": True})
        await pool.open(wait=True, timeout=30)
        try:
            await migrate.migrate(pool)
        finally:
            await pool.close()

    with monkeypatch.context() as m:
        m.setattr(migrate.resources, "files", lambda _pkg: Until018())
        asyncio.run(up())
    q = lambda s, p=None: sql(db_url, s, p)  # noqa: E731
    f1, f2 = (q("INSERT INTO profiles (name, rules, types, wake_pattern) VALUES (%s, %s, %s, 'by (.+)') RETURNING id",
                (n, Jsonb(RULES), Jsonb(TYPES)))[0]["id"] for n in ("shared", "own"))
    g = q("INSERT INTO projects (name, profile_id) VALUES ('Garden node', %s) RETURNING id", (f1,))[0]["id"]
    d = q("INSERT INTO projects (name, profile_id) VALUES ('Door sensor', %s) RETURNING id", (f1,))[0]["id"]
    e = q("INSERT INTO projects (name) VALUES ('Empty') RETURNING id")[0]["id"]
    rid = q("INSERT INTO revisions (project_id, name, overrides) VALUES (%s, 'Rev A', %s) RETURNING id",
            (g, Jsonb({"profile_id": f2, "log_baud": 9600})))[0]["id"]
    q("INSERT INTO revisions (project_id, name, overrides) VALUES (%s, '0.1', %s)", (d, Jsonb({"profile_id": 999})))  # one that's gone
    q("INSERT INTO controllers (revision_id, name, type_id, max_mv, overrides) VALUES (%s, 'c', NULL, 3800, %s)",
      (rid, Jsonb({"profile_id": f2, "wake_threshold_ua": 10})))
    sid = q("INSERT INTO sessions (name, kind, started_at, config, project_id, profile_id) VALUES ('s', 'soak', now(), '{}', %s, %s) "
            "RETURNING id", (g, f2))[0]["id"]
    asyncio.run(up())

    own = {(r["project_id"], r["revision_id"]): r for r in q("SELECT * FROM profiles WHERE project_id IS NOT NULL")}
    scratch = q("SELECT id FROM projects WHERE scratch")[0]["id"]
    default = q("SELECT rules FROM profiles WHERE name = 'Default' AND project_id IS NULL")[0]["rules"]
    assert set(own) == {(g, None), (d, None), (e, None), (scratch, None), (g, rid)}
    for k in ((g, None), (d, None), (g, rid)):
        assert (own[k]["rules"], own[k]["types"], own[k]["wake_pattern"]) == (RULES, TYPES, "by (.+)")
    assert own[(e, None)]["rules"] == own[(scratch, None)]["rules"] == default
    assert {r["name"] for r in q("SELECT name FROM profiles WHERE project_id IS NULL")} == {"Default", "shared", "own"}  # the presets stay
    assert q("SELECT overrides FROM revisions WHERE id = %s", (rid,))[0]["overrides"] == {"log_baud": 9600}
    assert q("SELECT overrides FROM controllers")[0]["overrides"] == {"wake_threshold_ua": 10}
    assert q("SELECT count(*) AS n FROM sessions WHERE id = %s", (sid,))[0]["n"] == 1
    for bad in (f"INSERT INTO profiles (name, project_id) VALUES ('', {g})",  # one set per project
                f"INSERT INTO profiles (name, project_id, revision_id) VALUES ('', {g}, {rid})",
                f"INSERT INTO profiles (name, revision_id) VALUES ('x', {rid})", "INSERT INTO profiles (name) VALUES ('own')"):
        try:
            q(bad)
        except psycopg.errors.IntegrityError:
            continue
        raise AssertionError(bad)


def test_deleting_the_current_revision_makes_the_one_before_current_again(api):  # noqa: F811
    c, _cap, _url = api
    g = c.post("/api/projects", json={"name": "Garden node"}).json()
    for name in ("Rev B", "Rev C", "Rev D"):
        g = c.post(f"/api/projects/{g['id']}/revisions", json={"name": name}).json()
    ids = {r["name"]: r["id"] for r in g["revisions"]}
    status = lambda p: {r["name"]: r["status"] for r in p["revisions"]}  # noqa: E731
    put = lambda name, st: c.put(f"/api/revisions/{ids[name]}", json={  # noqa: E731
        "name": name, "status": st, "notes": "", "power": None, "overrides": {}}).json()
    gone = lambda name: status(c.delete(f"/api/revisions/{ids[name]}").json())  # noqa: E731
    first = g["revisions"][-1]["name"]
    # the one before it, not a newer one that's old
    put("Rev C", "current")
    assert gone("Rev C") == {first: "old", "Rev B": "current", "Rev D": "old"}
    # one that isn't current changes nothing
    assert gone("Rev D") == {first: "old", "Rev B": "current"}
    # a retired one stays retired
    put(first, "retired")
    assert gone("Rev B") == {first: "retired"}
