"""Restart or shut down the computer the tracker runs on, from the app (Settings → Health → This computer, the top
bar's More menu). People only: an agent (MCP) is refused.

The containers get no extra rights. The api stops a running recording, switches the board's power off, then leaves a
request in a folder it shares with the computer (compose mounts the host's /run/inspector-watt at /host-requests). A
small helper on the computer, installed once with `sudo sh setup.sh power`, watches that folder (a systemd path unit),
takes the request, and runs `systemctl poweroff` or `reboot`:

- `ready`    written by the helper's install (and again at every boot, systemd-tmpfiles): "power-helper <version>".
             Without it the app shows the one setup command instead of doing anything.
- `request`  written by the api: "poweroff <unix time>" or "reboot <unix time>". The helper moves it away before it
             acts, and ignores one older than a minute, so a request is never carried out twice or late.

The api waits a few seconds for the helper to take the request. When it doesn't, the api takes it back (a rename: only
one of the two can win) and says so, so a request never lies there to be carried out at some later boot.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal

import httpx
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel

log = logging.getLogger(__name__)

DIR = Path(os.environ.get("HOST_REQUESTS_DIR", "/host-requests"))
READY = "ready"
REQUEST = "request"
SETUP = "sudo sh setup.sh power"
UNDO = "sudo sh setup.sh power remove"
TAKEN_WAIT_S = 6.0  # how long the helper may take to pick a request up (a path unit reacts in well under a second)
FLASH_DONE = ("done", "failed", "cancelled")


class PowerIn(BaseModel):
    action: Literal["poweroff", "reboot"]
    # A recording is running: stop it (saved as it is) and go on. Without it a running recording refuses.
    stop_recording: bool = False


@dataclass
class Deps:
    capture: Any  # httpx.AsyncClient to the capture service (get / post)
    machine_kind: Callable[[], str]  # "pi" | "x86" | "other"
    clock: Callable[[], float] = time.time
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    before: Callable[[str], Awaitable[Any]] | None = None  # e.g. a settings snapshot to the backup share (never raises)


def machine_name(kind: str) -> str:
    """What the app calls it: "the Pi", or "this computer"."""
    return "the Pi" if kind == "pi" else "this computer"


class HostPower:
    def __init__(self, deps: Deps, folder: Path = DIR, wait_s: float = TAKEN_WAIT_S):
        self.d, self.dir, self.wait_s = deps, Path(folder), wait_s

    # the helper -------------------------------------------------------------------------------------------------
    def helper(self) -> dict:
        """{ready, why, version}: why is None (ready), "missing" (not set up on this computer) or "no_write" (set up,
        but this container may not write in the folder: a different user id)."""
        try:
            text = (self.dir / READY).read_text(errors="replace").strip()
        except OSError:
            return {"ready": False, "why": "missing", "version": None}
        word, _, version = text.partition(" ")
        if word != "power-helper":
            return {"ready": False, "why": "missing", "version": None}
        if not os.access(self.dir, os.W_OK):
            return {"ready": False, "why": "no_write", "version": version or None}
        return {"ready": True, "why": None, "version": version or None}

    async def _capture(self) -> dict | None:
        try:
            r = await self.d.capture.get("/status")
        except httpx.HTTPError:
            return None
        return r.json() if r.status_code == 200 else None

    @staticmethod
    def _recording(st: dict | None) -> dict | None:
        s = (st or {}).get("session") or {}
        if not s.get("active"):
            return None
        a = s.get("session") or {}
        return {"id": a.get("id"), "name": a.get("name"), "duration_s": a.get("duration_s")}

    @staticmethod
    def _flashing(st: dict | None) -> str | None:
        f = (st or {}).get("flash")
        if f and f.get("status") not in FLASH_DONE:
            return f.get("status") or "running"
        return None

    async def state(self) -> dict:
        kind = self.d.machine_kind()
        st = await self._capture()
        return {**self.helper(), "kind": kind, "name": machine_name(kind), "setup": SETUP, "undo": UNDO,
                "recording": self._recording(st), "flashing": self._flashing(st)}

    # a request --------------------------------------------------------------------------------------------------
    def _write(self, action: str) -> None:
        tmp = self.dir / f".{REQUEST}.{os.getpid()}"
        tmp.write_text(f"{action} {int(self.d.clock())}\n")
        os.replace(tmp, self.dir / REQUEST)

    async def _taken(self) -> bool:
        """Did the helper take the request? If it doesn't in time, take it back (rename: only one side can win)."""
        req = self.dir / REQUEST
        waited = 0.0
        while waited < self.wait_s:
            if not req.exists():
                return True
            await self.d.sleep(0.1)
            waited += 0.1
        try:
            os.replace(req, self.dir / f".{REQUEST}.not-taken")
        except FileNotFoundError:
            return True  # the helper took it just now
        (self.dir / f".{REQUEST}.not-taken").unlink(missing_ok=True)
        return False

    async def ask(self, body: PowerIn) -> dict:
        name = machine_name(self.d.machine_kind())
        h = self.helper()
        if not h["ready"]:
            if h["why"] == "no_write":
                raise HTTPException(409, f"The helper on {name} is set up, but the app may not write in its folder: "
                                         f"run {SETUP} again as the user who starts the containers.")
            raise HTTPException(409, f"Set up once on {name}: {SETUP}")
        st = await self._capture()
        if self._flashing(st) is not None:
            raise HTTPException(409, "Firmware is being flashed to the board. Wait until it's done, or cancel the upload.")
        out: dict = {"action": body.action, "name": name, "stopped": None, "board_off": None}
        rec = self._recording(st)
        if rec:
            if not body.stop_recording:
                raise HTTPException(409, f"Recording #{rec['id']} is running: stop it first.")
            try:
                r = await self.d.capture.post("/sessions/stop", json={"dut_off": True})
            except httpx.HTTPError as e:
                raise HTTPException(502, f"Couldn't stop the recording, so nothing was done: {e}") from e
            if r.status_code != 200:
                raise HTTPException(502, f"Couldn't stop the recording, so nothing was done: {_detail(r)}")
            out["stopped"] = rec["id"]
            log.info("%s: stopped recording %s first", body.action, rec["id"])
        p = (st or {}).get("power") or {}
        if p.get("can_switch") and (p.get("on") or out["stopped"]):
            # off first, so the board isn't left running on the PPK2 (and the PPK2 not driving a board that's off)
            try:
                r = await self.d.capture.post("/power", json={"on": False, "by": "user"})
                out["board_off"] = r.status_code == 200
            except httpx.HTTPError:
                out["board_off"] = False
            if not out["board_off"]:
                log.warning("%s: couldn't switch the board's power off; going on", body.action)
        if self.d.before is not None:
            await self.d.before(body.action)
        self._write(body.action)
        if not await self._taken():
            raise HTTPException(503, f"{name[0].upper()}{name[1:]} didn't take the request: is the helper running? "
                                     f"Set it up again: {SETUP}")
        log.info("asked the computer to %s", body.action)
        return out


def _detail(r: httpx.Response) -> str:
    try:
        return str(r.json().get("detail") or r.text)
    except ValueError:
        return r.text


def setup(app: FastAPI, deps: Deps, folder: Path = DIR) -> HostPower:
    hp = HostPower(deps, folder)

    @app.get("/api/computer/power")
    async def power_state():
        """Can the app restart or shut down this computer? {ready, why, kind, name, setup, undo, recording, flashing}."""
        return await hp.state()

    @app.post("/api/computer/power")
    async def power_ask(body: PowerIn, request: Request):
        """Restart (reboot) or shut down (poweroff) the computer: stops a running recording (stop_recording), switches
        the board's power off, then asks the helper on the computer. People only, never an agent."""
        if request.headers.get("x-pst-client") == "mcp":
            raise HTTPException(403, "agents don't restart or shut down the computer")
        return await hp.ask(body)

    return hp
