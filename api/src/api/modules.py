"""Modules (modules/<name>/ in the repo): optional extras with their own containers, like the logic analyzer.

Each module's main container answers GET /module with what it is: its settings (the web UI draws the form from
them), the event types it makes and how to draw them, its MCP tools, its health, and the signals it provides:
`provides: [{kind, id, label}]` (kind as in PROVIDE_KINDS; the analyzer: buses i2c and spi, and while a pin is wired to its
UART the serial source uart0 and the bus uart). What counts as a bus message,
and which modules decode buses, comes from these, not from a list here; the last ones a module gave are kept, so its
recordings still show while its container is off. Everything else goes through here, so the same gates apply as for
the rest of the API:

- GET  /api/modules                         the known modules: installed or not, health, settings and their values
- GET  /api/modules/<name>/settings         saved values (the module reads them when it starts)
- PUT  /api/modules/<name>/settings         change, check against the module's description, save, pass on
- POST /api/modules/<name>/events           from the module only (nginx refuses it from outside): onto the timeline
- POST /api/modules/<name>/lines            from the module only (nginx refuses it): lines of a serial source it
                                            provides (a UART it decodes), into capture's source "<name>:<id>"
- GET  /api/modules/<name>/streams          what its serial sources are for and their speed ({id: {use, baud?}},
                                            from resolve_streams(), see streams.py): the module asks every few s
- GET  /api/modules/<name>/events/live      its latest events (Live page), recording or not
- GET  /api/modules/<name>/recording        the running recording and its wakes (unix times), for a module that
                                            works around wakes (the analyzer decodes the bus there)
- GET  /api/modules/<name>/check            (passed on) per bus, whether its wires look right
- *    /api/modules/<name>/<path>             passed on to the module

Only our own modules (listed in KNOWN) for now; installed means its container answers.
"""

from __future__ import annotations

import os
import time

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .streams import module_streams

KNOWN = {"analyzer": os.environ.get("MODULE_ANALYZER_URL", "http://analyzer:8400")}
TITLES = {"analyzer": "Logic analyzer"}  # shown before the module is installed (then it says its own title)
DESCRIBE_TTL_S = 5.0
STARTING_TTL_S = 0.5
MISSING_TTL_S = 30.0  # not installed: look again less often (a missing container can take a while to fail)
SETTING_TYPES = ("choice", "number", "bool", "text")
# What an instrument can announce (capture's instruments.py has the same list): the streams and buses, pins, the current
# and voltage it measures, and the power it gives (which also says can_switch and can_set).
PROVIDE_KINDS = ("serial", "bus", "pins", "current", "voltage", "power")
CHECK_TIMEOUT_S = 1.0  # a recording starts with or without it
GONE_AFTER_S = 120.0  # a module that doesn't answer still counts as on this bench this long (its container restarts)


class LinesIn(BaseModel):
    source: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_-]+$")  # its id in the module's provides
    lines: list[dict] = Field(max_length=2000)  # [{t: unix time, text}], or {t, end_t, gap: why lines are missing there}
    # passed on to capture as they are (its ModuleLinesIn): what keeps a line from being added twice or lost silently
    run: str | None = None
    first: int = 0
    away: dict | None = None
    reading: dict | None = None


class EventsIn(BaseModel):
    instance: str = Field("1", min_length=1, max_length=20, pattern=r"^[a-z0-9_-]+$")
    items: list[dict] = Field(max_length=2000)
    live: bool = True  # into the Live list
    record: bool = True  # into the running recording


def check_settings(described: list[dict], values: dict) -> dict:
    """Values for a module's settings, checked against its own description. Unknown keys are refused."""
    by_key = {s["key"]: s for s in described}
    out = {}
    for key, v in values.items():
        s = by_key.get(key)
        if s is None:
            raise HTTPException(422, f"unknown setting {key!r}")
        kind = s.get("type")
        if kind == "choice":
            if v not in s.get("choices", []):
                raise HTTPException(422, f"{key}: one of {s.get('choices')}")
        elif kind == "number":
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise HTTPException(422, f"{key}: a number")
            if ("min" in s and v < s["min"]) or ("max" in s and v > s["max"]):
                raise HTTPException(422, f"{key}: {s.get('min', '…')} to {s.get('max', '…')}")
        elif kind == "bool":
            if not isinstance(v, bool):
                raise HTTPException(422, f"{key}: true or false")
        elif kind == "text":
            if not isinstance(v, str) or len(v) > s.get("max_length", 200):
                raise HTTPException(422, f"{key}: text, at most {s.get('max_length', 200)} characters")
        else:
            raise HTTPException(500, f"{key}: the module describes an unknown setting type {kind!r}")
        out[key] = v
    return out


def check_provides(items) -> list[dict]:
    """A module's `provides`, the entries this api knows (a known kind, an id)."""
    out = []
    for p in items if isinstance(items, list) else []:
        if isinstance(p, dict) and p.get("kind") in PROVIDE_KINDS and isinstance(p.get("id"), str) and p["id"]:
            out.append({"kind": p["kind"], "id": p["id"], "label": str(p.get("label") or p["id"]),
                        **({k: bool(p.get(k)) for k in ("can_switch", "can_set")} if p["kind"] == "power" else {})})
    return out


class Modules:
    """What the rest of the api asks about modules."""

    def __init__(self, provides, about=None, instruments=None, there=None, set=None, wiring=None):
        self.provides = provides  # async (kind=None) -> [{kind, id, label, module}]
        self.about = about  # async (name) -> {title, installed, health, settings, values}
        self.instruments = instruments  # async () -> [each module as one of the bench's instruments]
        self.on_enabled = None  # async (name, on): its "enabled" setting was changed
        self.on_wired = None  # async (channels): a module's wiring was changed
        self.set = set  # async (name, values): change its settings, as PUT /api/modules/<name>/settings does
        self.wiring = wiring  # async () -> {channels, check}: which channel reads what, and what the check says of it
        self.there = there  # (name) -> it's on this bench (it answers, or did a moment ago)


def wiring_of(about: dict, sid: str) -> list[str]:
    """The pins a module's signal is wired to: its wiring settings named after it (i2c_sda, i2c_scl for "i2c";
    uart0_rx for "uart0"), those not off."""
    vals = about.get("values") or {}
    return [str(vals.get(x["key"])) for x in about.get("settings") or []
            if x.get("group") == "wiring" and x["key"].startswith(f"{sid}_") and vals.get(x["key"]) not in (None, "off")]


def shown(about: dict, pins: list[str]) -> str:
    """Channels as a person reads them, in the module's own words ("ch 1", stored as D1: that's also a pin of a board)."""
    labels = {k: v for x in about.get("settings") or [] if x.get("group") == "wiring" for k, v in (x.get("choice_labels") or {}).items()}
    return ", ".join(labels.get(p, p) for p in pins)


def channels_of(about: dict) -> list[dict]:
    """Which channel reads which signal: the module's wiring settings that aren't off."""
    vals = about.get("values") or {}
    return [{"channel": vals[x["key"]], "signal": x["key"], "label": x.get("label") or x["key"]}
            for x in about.get("settings") or [] if x.get("group") == "wiring" and vals.get(x["key"]) not in (None, "off")]


def instrument(name: str, d: dict | None, err: str | None, provides: list[dict], about: dict) -> dict:
    """A module as one of the bench's instruments (GET /api/instruments; capture's instruments.py has the fields).
    Not installed: its container isn't part of this stack, so it isn't on this bench. Anything else that keeps it from
    answering is a failure."""
    out = {"id": name, "label": about["title"], "module": name, "on_bench": True, "state": "ok", "detail": "fine",
           "error": None, "port": None, "provides": provides}
    if d is None:
        if err == "not installed":
            return {**out, "on_bench": False, "state": "none", "detail": "not on this bench"}
        return {**out, "state": "failing", "detail": "not answering", "error": err}
    if about["values"].get("enabled") is False:
        return {**out, "state": "idle", "detail": "switched off"}
    health = d.get("health") or {}
    if not health.get("ok"):
        return {**out, "state": "failing", "detail": "offline", "error": health.get("detail")}
    if any(p["kind"] in ("serial", "bus") for p in provides):
        out["detail"] = reads(provides, about) or "nothing wired"
    return out


def reads(provides: list[dict], about: dict) -> str:
    """What a module that decodes the board's pins reads, from its wiring: "UART on ch 2 · I2C"."""
    parts = []
    for p in sorted(provides, key=lambda p: p["kind"] != "serial"):
        pins = wiring_of(about, p["id"])
        if p["kind"] == "serial" and pins:
            parts.append(f"UART on {shown(about, pins)}")
        elif p["kind"] == "bus" and len(pins) > 1:  # a clock and data, at least
            parts.append(p["label"])
    return " · ".join(parts)


def setup(app: FastAPI, capture: httpx.AsyncClient, get_setting, save_setting, streams=None) -> Modules:
    """Add the module routes to the api (get_setting / save_setting: the settings table; streams: async () -> what
    every serial source is for, resolve_streams())."""
    client = httpx.AsyncClient(timeout=10)
    cache: dict[str, tuple[float, dict | None, str | None]] = {}
    answered: dict[str, float] = {name: time.monotonic() for name in KNOWN}  # when it last did (api start: may be coming up)
    seen: dict[str, list[dict]] = {}  # the last provides of each module (also kept in settings)

    async def describe(name: str, fresh: bool = False) -> tuple[dict | None, str | None]:
        """The module's description, or None and why not (not installed: its container doesn't answer)."""
        hit = cache.get(name)
        ttl = (STARTING_TTL_S if hit[1].get("starting") else DESCRIBE_TTL_S) if hit and hit[1] else MISSING_TTL_S
        if hit and not fresh and time.monotonic() - hit[0] < ttl:
            return hit[1], hit[2]
        try:
            r = await client.get(f"{KNOWN[name]}/module", timeout=httpx.Timeout(3.0, connect=1.0))
            r.raise_for_status()
            d, err = r.json(), None
        except (httpx.ConnectError, httpx.ConnectTimeout):
            d, err = None, "not installed"  # its container isn't there (the name doesn't resolve) or not up
        except (httpx.HTTPError, ValueError) as e:
            d, err = None, f"not answering: {type(e).__name__} {e}".strip()
        cache[name] = (time.monotonic(), d, err)
        if d is not None:
            answered[name] = time.monotonic()
            if d.get("starting"):  # it doesn't know its settings (its wiring) yet: what it provides is what it did last
                d = {**d, "provides": await last_provides(name)}
                cache[name] = (time.monotonic(), d, err)
            else:
                await remember(name, check_provides(d.get("provides")))
        return d, err

    async def last_provides(name: str) -> list[dict]:
        if name not in seen:
            try:
                seen[name] = check_provides(await get_setting(f"module.{name}.provides"))
            except Exception:  # no database (tests)
                seen[name] = []
        return seen[name]

    async def it_asks(name: str) -> None:
        """The module itself is asking or sending something: it's there, also when it wasn't a moment ago (its
        container restarted), so what's known of it is older than that."""
        hit = cache.get(name)
        if hit and (hit[1] is None or hit[1].get("starting")):
            await describe(name, fresh=True)

    async def remember(name: str, items: list[dict]) -> None:
        if seen.get(name) == items:
            return
        seen[name] = items
        try:
            if await get_setting(f"module.{name}.provides") != items:
                await save_setting(f"module.{name}.provides", items)
        except Exception:  # no database (tests): kept in memory only
            pass

    async def provides(kind: str | None = None) -> list[dict]:
        """Every module's signals ({kind, id, label, module}): as it describes itself now, or as it last did."""
        out = []
        for name in KNOWN:
            await describe(name)
            for p in await last_provides(name):
                if kind is None or p["kind"] == kind:
                    out.append({**p, "module": name})
        return out

    def known(name: str) -> str:
        if name not in KNOWN:
            raise HTTPException(404, f"no module {name!r}")
        return KNOWN[name]

    def defaults(d: dict | None) -> dict:
        return {s["key"]: s.get("default") for s in (d or {}).get("settings", [])}

    async def values(name: str, d: dict | None) -> dict:
        return {**defaults(d), **(await get_setting(f"module.{name}") or {})}

    @app.get("/api/modules")
    async def list_modules():
        out = []
        for name in KNOWN:
            d, err = await describe(name)
            out.append({"name": name, "title": (d or {}).get("title") or TITLES.get(name, name),
                        "installed": d is not None, "error": err, "module": d,
                        "values": await values(name, d)})
        return out

    @app.get("/api/modules/{name}/settings")
    async def get_module_settings(name: str):
        known(name)
        d, _ = await describe(name)
        return await values(name, d)

    @app.put("/api/modules/{name}/settings")
    async def put_module_settings(name: str, request: Request):
        return await set_values(name, await request.json())

    async def set_values(name: str, wanted: dict) -> dict:
        url = known(name)
        d, err = await describe(name, fresh=True)
        if d is None:
            raise HTTPException(409, f"module {name} isn't running ({err})")
        change = check_settings(d.get("settings", []), wanted)
        before = await get_setting(f"module.{name}") or {}
        merged = {**before, **change}
        try:
            r = await client.put(f"{url}/settings", json=merged)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"module {name} unreachable: {e}") from e
        if r.status_code != 200:
            raise HTTPException(r.status_code, r.text)
        await save_setting(f"module.{name}", merged)
        cache.pop(name, None)  # its health may change with the settings
        if "enabled" in change and this.on_enabled:
            await this.on_enabled(name, change["enabled"])
        was, wired = (channels_of({**d, "values": {**defaults(d), **v}}) for v in (before, merged))
        if wired != was and this.on_wired:
            await this.on_wired(wired)
        return await values(name, d)

    @app.post("/api/modules/{name}/events")
    async def module_events(name: str, body: EventsIn):
        """A module's events (decoded bus transactions, …) with unix times: capture puts them on the timeline."""
        known(name)
        try:
            r = await capture.post("/modules/events", json={"module": f"{name}:{body.instance}", "items": body.items,
                                                            "live": body.live, "record": body.record},
                                   timeout=20)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"capture service unreachable: {e}") from e
        return Response(r.content, r.status_code, media_type=r.headers.get("content-type"))

    @app.post("/api/modules/{name}/lines")
    async def module_lines(name: str, body: LinesIn):
        """Lines of a serial source the module provides (a UART it decodes): capture adds them to its log, on the
        timeline; with use main or extra they're stored with the recording."""
        known(name)
        await it_asks(name)
        for fresh in (False, True):  # what's known of it can be from before its wiring changed
            d, err = await describe(name, fresh)
            src = next((p for p in check_provides((d or {}).get("provides")) if p["kind"] == "serial" and p["id"] == body.source), None)
            if src:
                break
        if d is None:
            raise HTTPException(409, f"module {name} isn't running ({err})")
        if src is None:
            raise HTTPException(422, f"module {name} provides no serial source {body.source!r}")
        try:
            r = await capture.post("/modules/lines", json={"source": f"{name}:{body.source}", "label": src["label"],
                                                           **body.model_dump(exclude={"source"}, exclude_defaults=True)}, timeout=20)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"capture service unreachable: {e}") from e
        return Response(r.content, r.status_code, media_type=r.headers.get("content-type"))

    @app.get("/api/modules/{name}/streams")
    async def module_stream_uses(name: str):
        """What the module's serial sources are for: {id: {use, baud?}} (a source the setting doesn't name: off)."""
        known(name)
        await it_asks(name)
        return module_streams(await streams(), name) if streams else {}

    @app.get("/api/modules/{name}/events/live")
    async def module_events_live(name: str, request: Request):
        known(name)
        try:
            r = await capture.get("/modules/events/live", params={**request.query_params, "module": name})
        except httpx.HTTPError as e:
            raise HTTPException(502, f"capture service unreachable: {e}") from e
        return Response(r.content, r.status_code, media_type=r.headers.get("content-type"))

    @app.get("/api/modules/{name}/recording")
    async def module_recording(name: str, after_seq: int = 0):
        known(name)
        try:
            r = await capture.get("/modules/recording", params={"after_seq": after_seq})
        except httpx.HTTPError as e:
            raise HTTPException(502, f"capture service unreachable: {e}") from e
        return Response(r.content, r.status_code, media_type=r.headers.get("content-type"))

    @app.api_route("/api/modules/{name}/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
    async def module_proxy(name: str, path: str, request: Request):
        url = known(name)
        try:
            r = await client.request(request.method, f"{url}/{path}", params=request.query_params,
                                     content=await request.body(), headers={"content-type": "application/json"},
                                     timeout=60)
        except httpx.ConnectError as e:
            raise HTTPException(409, f"module {name} isn't running") from e
        except httpx.HTTPError as e:
            raise HTTPException(502, f"module {name} unreachable: {e}") from e
        return Response(r.content, r.status_code, media_type=r.headers.get("content-type"))

    async def about(name: str) -> dict:
        d, _ = await describe(name)
        return {"title": (d or {}).get("title") or TITLES.get(name, name), "installed": d is not None,
                "health": (d or {}).get("health"), "settings": (d or {}).get("settings", []),
                "values": await values(name, d)}

    def there(name: str) -> bool:
        hit = cache.get(name)
        return bool(hit and (hit[1] is not None or hit[2] != "not installed")) or \
            time.monotonic() - answered[name] < GONE_AFTER_S

    async def instruments() -> list[dict]:
        out = []
        for name in KNOWN:
            d, err = await describe(name)
            out.append(instrument(name, d, err, [{k: v for k, v in p.items() if k != "module"} for p in await provides()
                                                 if p["module"] == name], await about(name)))
        return out

    async def wiring() -> dict | None:
        """The bench's wiring: which channel of a module reads which signal, and per bus what the module's check of the
        wires says now (GET /check). None: nothing here has channels, or it's switched off."""
        for name, url in KNOWN.items():
            a = await about(name)
            channels = channels_of(a)
            if not a["installed"] or a["values"].get("enabled") is False or not channels:
                continue
            try:
                r = await client.get(f"{url}/check", timeout=CHECK_TIMEOUT_S)
                r.raise_for_status()
                check = r.json()
            except (httpx.HTTPError, ValueError):
                check = {}  # not answering, or older than the check
            return {"channels": channels, "check": check}
        return None

    this = Modules(provides, about, instruments, there, set_values, wiring)
    return this
