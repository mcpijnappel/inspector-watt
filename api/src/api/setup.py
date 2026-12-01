"""Settings › Instruments: which instruments this bench has, their ports, and how far the guide of each is.

Set here, applied by capture right away (PUT /setup/<id>, no restart), and kept twice: by capture (its own start needs
it before the database) and in the setting `instruments`:

  {"ppk2": {"on": true, "port": null}, …,   what was set here; null = .env's port; not in it: as .env has it
   "analyzer": {"on": true},
   "steps": {"uart": ["wire"], …},          the guide's steps that a person ticked off (the others are checked here)
   "asked": true}                           "What is on your bench?" was answered or skipped

- GET  /api/setup                       everything the page shows (opens no port)
- PUT  /api/setup/<id>                  {"on_bench", "port"}: not while recording, flashing, or powering the board
- PUT  /api/setup/<id>/steps            {"done": ["wire"]}
- POST /api/setup/first-start           {"on": ["ppk2", "uart"]}, or {"skip": true}

Agents read it; only the web UI changes it.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Awaitable, Callable

import httpx
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

log = logging.getLogger("api.setup")

KEY = "instruments"
OWN = ("ppk2", "uart", "usb")  # capture's; the others are modules
STEPS = {"ppk2": ("plug", "access", "wire", "check"), "uart": ("plug", "access", "wire", "check"),
         "usb": ("plug", "access", "sleep", "uploads"), "analyzer": ("module", "plug", "wire", "check")}
CHECKED = ("module", "plug", "access")  # the page checks these itself; the others are ticked off
# The ports an instrument may have, the likeliest first (capture's ports.py: KIND_OF).
CHOICES = {"ppk2": ("ppk2",), "uart": ("uart", "unknown", "board"), "usb": ("board", "unknown", "uart")}


class SetupIn(BaseModel):
    on_bench: bool | None = None
    port: str | None = Field(None, max_length=300)  # null: .env's


class StepsIn(BaseModel):
    done: list[str] = Field(max_length=10)


class FirstStartIn(BaseModel):
    on: list[str] = Field([], max_length=10)
    skip: bool = False


def steps_of(id: str, inst: dict, cap: dict, saved: dict) -> list[dict]:
    """The guide's steps: [{id, ok, why (not)}]. A bench whose instrument worked before it had a guide (nothing ticked
    off, never begun) has them all."""
    begun = id in (saved.get("steps") or {})
    done = (saved.get("steps") or {}).get(id) or []
    working = inst["state"] == "ok"
    here = (cap.get("instruments") or {}).get(id) or {}
    now = here.get("now") if id in OWN else next(iter(cap.get("analyzers") or []), None)
    there = working or (here.get("there", False) if id in OWN else now is not None)
    access = "ok" if working or now is None else now["access"]
    out = []
    for step in STEPS[id]:
        why = None
        if step == "module":
            ok = inst["state"] != "none" or bool(inst.get("installed"))
            why = None if ok else "not running"
        elif step == "plug":
            # The board's USB is gone while it sleeps: seen once is enough.
            ok = there or (id == "usb" and ("plug" in done or not begun))
            why = None if ok else "no port picked" if id in OWN and not (here.get("port") or here.get("env")) else "not found"
            if id == "analyzer" and ok and access != "ok":
                ok, why = False, "no access"
        elif step == "access":
            ok = (there and access == "ok") or (id == "usb" and not there and ("access" in done or not begun))
            why = None if ok else "no access" if there else "not found"
        else:
            ok = step in done or not begun
        out.append({"id": step, "ok": ok, "why": why})
    return out


def shown(id: str, inst: dict, steps: list[dict]) -> dict:
    """How the short list shows it: {tone, text, action}. Amber: its guide isn't finished. Red only for one that is set
    up and not working."""
    if not inst["on_bench"]:
        return {"tone": "idle", "text": "not set up", "action": "setup"}
    at = next((i for i, s in enumerate(steps) if not s["ok"]), None)
    by_hand = all(s["ok"] for s in steps if s["id"] not in CHECKED)
    if at is not None and not (by_hand and inst["state"] in ("failing", "ok")):
        why = steps[at]["why"]
        return {"tone": "warn", "text": f"{why}, step {at + 1}" if why else f"step {at + 1} of {len(steps)}", "action": "continue"}
    text = inst["detail"]
    if at is not None and steps[at]["why"] == "no access":
        text = "no access"
    return {"tone": {"ok": "ok", "failing": "bad"}.get(inst["state"], "idle"), "text": text, "action": "open"}


def choices(id: str, cap: dict) -> list[dict]:
    """The ports it can have, the likeliest first, each with the other instrument that has it now."""
    used = {(s.get("now") or {}).get("id"): other for other, s in (cap.get("instruments") or {}).items() if other != id}
    ports = [p for kind in CHOICES.get(id, ()) for p in cap.get("serial") or [] if p["kind"] == kind]
    return [{**p, "used_by": used.get(p["id"])} for p in ports]


def first_ports(on: list[str], cap: dict) -> dict[str, dict]:
    """What "What is on your bench?" sets, for what it changes: .env's port when it's there, else the one that's
    recognised, else (the UART adapter) the one that's picked next."""
    out = {}
    for id in OWN:
        s = cap["instruments"][id]
        if (id in on) == s["on"] and (s["set"] or id not in on or s["there"] or s["env_there"]):
            continue
        port = None if id not in on or s["env_there"] else "" if id == "uart" else "auto"
        out[id] = {"on": id in on, "port": port}
    return out


@dataclass
class Deps:
    capture: httpx.AsyncClient
    get_setting: Callable[[str], Awaitable]
    save_setting: Callable[[str, object], Awaitable]
    instruments: Callable[[], Awaitable[list[dict]]]  # GET /api/instruments, all of them
    recording: Callable[[], Awaitable[bool]]
    modules: object  # Modules (modules.py)
    set_module: Callable[[str, dict], Awaitable]  # (name, settings)
    new_bench: Callable[[], Awaitable[bool]]  # nothing was ever recorded or set up here
    push_streams: Callable[[], Awaitable]


class Setup:
    def __init__(self, app: FastAPI, d: Deps):
        self.d = d
        self.saved: dict = {}  # the setting, as last read or written (this is the only process that writes it)
        self.lock = asyncio.Lock()
        app.get("/api/setup")(self.get)
        app.post("/api/setup/first-start")(self.first_start)
        app.put("/api/setup/{id}")(self.put)
        app.put("/api/setup/{id}/steps")(self.put_steps)

    # the setting -------------------------------------------------------------------------------------------
    async def load(self) -> dict:
        self.saved = await self.d.get_setting(KEY) or {}
        return self.saved

    async def save(self, change: dict) -> None:
        new = {**self.saved, **change}
        await self.d.save_setting(KEY, new)
        self.saved = new

    def off(self, module: str) -> bool:
        """A module that was taken off this bench here (its container may still run)."""
        return (self.saved.get(module) or {}).get("on") is False

    async def cap(self, method: str = "GET", path: str = "/setup", json=None) -> dict:
        try:
            r = await self.d.capture.request(method, path, json=json)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"capture service unreachable: {e}") from e
        if r.status_code != 200:
            try:
                detail = r.json().get("detail")
            except ValueError:
                detail = r.text
            raise HTTPException(r.status_code if r.status_code < 500 else 502, detail)
        return r.json()

    async def push(self) -> None:
        """At the api's start: what's set here, to a capture that doesn't have it (its own file is gone: a restored
        database, another data folder). One that has it is left alone."""
        saved = await self.load()
        if not any(id in saved for id in OWN):
            return
        cap = await self.cap()
        for id in OWN:
            want, has = saved.get(id), cap["instruments"][id]
            if want and (not has["set"] or (has["on"], has["port"]) != (want["on"], want["port"])):
                try:
                    await self.cap("PUT", f"/setup/{id}", want)
                    log.info("told capture about %s: %s", id, want)
                except HTTPException as e:
                    log.warning("could not tell capture about %s: %s", id, e.detail)

    # what the page shows -----------------------------------------------------------------------------------
    async def all(self) -> tuple[list[dict], dict]:
        """Every instrument, with where it is in its guide; and capture's /setup."""
        cap = await self.cap()
        out = []
        for inst in await self.d.instruments():
            id = inst["id"]
            if id not in STEPS:
                continue
            if inst["module"]:
                want = (self.saved.get(id) or {}).get("on")
                inst = {**inst, "installed": inst["state"] != "none",
                        "on_bench": inst["on_bench"] if want is None else want}
                if want is False:
                    inst |= {"state": "none", "detail": "not on this bench", "error": None}
                elif not inst["installed"] and want:
                    inst["detail"] = "not running"
            steps = steps_of(id, inst, cap, self.saved)
            port = cap["instruments"].get(id)
            out.append({**inst, **shown(id, inst, steps), "steps": steps, "begun": id in (self.saved.get("steps") or {}),
                        "finished": inst["on_bench"] and all(s["ok"] for s in steps), "setting": port,
                        "choices": choices(id, cap) if id in OWN else cap["analyzers"]})
        return out, cap

    async def get(self):
        """Settings › Instruments: every instrument with its state, its port and how far its guide is, and the ports
        that are plugged in. first_start: a new install, "What is on your bench?" wasn't answered yet."""
        list_, cap = await self.all()
        await self.remember_usb(list_)
        return {"first_start": not self.saved.get("asked") and not any(k in self.saved for k in (*OWN, "analyzer"))
                and await self.d.new_bench(), "sim": cap["sim"], "instruments": list_}

    async def remember_usb(self, list_: list[dict]) -> None:
        """The board's USB was there and may be opened: those steps are done, also when the board sleeps."""
        steps = self.saved.get("steps") or {}
        u = next((i for i in list_ if i["id"] == "usb"), None)
        if not u or "usb" not in steps or not u["setting"]["there"]:
            return
        new = [s["id"] for s in u["steps"] if s["ok"] and s["id"] in CHECKED and s["id"] not in steps["usb"]]
        if new:
            await self.save({"steps": {**steps, "usb": [*steps["usb"], *new]}})

    # changes -----------------------------------------------------------------------------------------------
    @staticmethod
    def check(request: Request, id: str | None = None) -> None:
        if request.headers.get("x-pst-client") == "mcp":
            raise HTTPException(403, "the instruments are set up in the web UI, not by agents")
        if id is not None and id not in STEPS:
            raise HTTPException(404, f"no instrument {id!r}")

    async def put(self, id: str, body: SetupIn, request: Request):
        self.check(request, id)
        async with self.lock:
            if id in OWN:
                was = (await self.cap())["instruments"][id]
                was_on = was["on"]
                on = was_on if body.on_bench is None else body.on_bench
                if "port" in body.model_fields_set:
                    port = body.port
                else:  # taken on without one: .env's, else the one that's recognised, else to be picked
                    port = was["port"] if was["set"] or was["env"] else "" if id == "uart" else "auto"
                await self.set_own(id, on, port)
            else:
                was_on = next((i["on_bench"] for i in (await self.all())[0] if i["id"] == id), False)
                on = was_on if body.on_bench is None else body.on_bench
                await self.set_module(id, on)
            if on and not was_on and id not in (self.saved.get("steps") or {}):
                await self.save({"steps": {**(self.saved.get("steps") or {}), id: []}})
        return await self.get()

    async def set_own(self, id: str, on: bool, port: str | None) -> None:
        await self.cap("PUT", f"/setup/{id}", {"on": on, "port": port})
        await self.save({id: {"on": on, "port": port}})
        try:
            await self.d.push_streams()  # what the source that came (or went) is for
        except Exception as e:
            log.warning("could not tell capture the stream uses: %s", e)

    async def set_module(self, id: str, on: bool) -> None:
        if await self.d.recording():
            raise HTTPException(409, "a session is recording: stop it first")
        if id in [i["id"] for i in await self.d.modules.instruments() if i["state"] != "none"]:
            await self.d.set_module(id, {"enabled": on})
        await self.save({id: {"on": on}})

    async def module_switched(self, id: str, on: bool) -> None:
        """Switched on or off in Settings › Modules: the same thing as on this bench or not, once that was set here."""
        if id in self.saved and self.saved[id]["on"] != on:
            await self.save({id: {"on": on}})

    async def put_steps(self, id: str, body: StepsIn, request: Request):
        self.check(request, id)
        if bad := [s for s in body.done if s not in STEPS[id]]:
            raise HTTPException(422, f"no step {bad[0]!r}")
        async with self.lock:
            await self.save({"steps": {**(self.saved.get("steps") or {}), id: list(dict.fromkeys(body.done))}})
        return await self.get()

    async def first_start(self, body: FirstStartIn, request: Request):
        """"What is on your bench?": puts what was ticked on it and takes the rest off; what stays as it is isn't
        touched. skip: .env's stay."""
        self.check(request)
        if bad := [i for i in body.on if i not in STEPS]:
            raise HTTPException(422, f"no instrument {bad[0]!r}")
        async with self.lock:
            if not body.skip:
                before, fresh = {i["id"]: i for i in (await self.all())[0]}, await self.d.new_bench()
                for id, s in first_ports(body.on, await self.cap()).items():
                    await self.set_own(id, s["on"], s["port"])
                for id in (i for i in before if i not in OWN and before[i]["on_bench"] != (i in body.on)):
                    await self.set_module(id, id in body.on)
                steps = dict(self.saved.get("steps") or {})
                for id in body.on:
                    if fresh or not before[id]["on_bench"]:
                        steps.setdefault(id, [])
                await self.save({"steps": steps})
            await self.save({"asked": True})
        return await self.get()

