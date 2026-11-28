"""Modules: the api checks their settings against their own description and keeps strangers out."""

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from api import main
from api.modules import check_settings

DESCRIBED = [
    {"key": "enabled", "type": "bool", "default": True},
    {"key": "samplerate_hz", "type": "choice", "choices": [1_000_000, 4_000_000], "default": 4_000_000},
    {"key": "pre_ms", "type": "number", "min": 0, "max": 1000, "default": 50},
    {"key": "name", "type": "text", "max_length": 10, "default": ""},
]


def test_settings_are_checked_against_the_description():
    ok = {"enabled": False, "samplerate_hz": 1_000_000, "pre_ms": 20, "name": "nano"}
    assert check_settings(DESCRIBED, ok) == ok
    for bad in [{"junk": 1}, {"enabled": "yes"}, {"samplerate_hz": 3}, {"pre_ms": 2000}, {"pre_ms": True},
                {"name": "x" * 11}]:
        with pytest.raises(HTTPException):
            check_settings(DESCRIBED, bad)


def test_unknown_modules():
    c = TestClient(main.app)  # no lifespan: refused before the database is needed
    assert c.get("/api/modules/nope/settings").status_code == 404
    assert c.post("/api/modules/nope/events", json={"items": []}).status_code == 404
    assert c.get("/api/modules/nope/anything").status_code == 404


def test_provides_drive_the_bus_kinds_and_serial_lines(monkeypatch):
    """What counts as a bus message, and which module sources may send lines, comes from the modules' provides."""
    import asyncio

    import httpx

    from api import modules

    manifest = {"name": "analyzer", "provides": [{"kind": "bus", "id": "i2c", "label": "I2C"},
                                                 {"kind": "bus", "id": "spi", "label": "SPI"},
                                                 {"kind": "serial", "id": "uart0", "label": "Pin UART"},
                                                 {"kind": "nonsense", "id": "x"}, {"kind": "bus"}]}
    sent, saved = [], {}

    async def get_setting(key):
        return saved.get(key)

    async def save_setting(key, value):
        saved[key] = value

    class Capture:
        async def post(self, path, json, timeout=None):
            sent.append((path, json))
            return httpx.Response(200, json={"added": len(json["lines"]), "untimed": 0})

    from fastapi import FastAPI
    app = FastAPI()
    up = {"on": True}

    async def fake_get(self, url, **kw):
        if not up["on"]:
            raise httpx.ConnectError("no such host")
        return httpx.Response(200, json=manifest, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    monkeypatch.setattr(modules, "DESCRIBE_TTL_S", 0)
    monkeypatch.setattr(modules, "MISSING_TTL_S", 0)
    api = modules.setup(app, Capture(), get_setting, save_setting)
    bus = asyncio.run(api.provides("bus"))
    assert [(p["module"], p["id"]) for p in bus] == [("analyzer", "i2c"), ("analyzer", "spi")]
    assert saved["module.analyzer.provides"][2] == {"kind": "serial", "id": "uart0", "label": "Pin UART"}
    c = TestClient(app)
    r = c.post("/api/modules/analyzer/lines", json={"source": "uart0", "lines": [{"t": 1.0, "text": "hi"}]})
    assert r.status_code == 200
    assert sent == [("/modules/lines", {"source": "analyzer:uart0", "label": "Pin UART",
                                        "lines": [{"t": 1.0, "text": "hi"}]})]
    assert c.post("/api/modules/analyzer/lines", json={"source": "spi", "lines": []}).status_code == 422  # a bus
    assert c.post("/api/modules/analyzer/lines", json={"source": "nope", "lines": []}).status_code == 422
    # container off: its recordings still know its buses (the provides it last gave)
    up["on"] = False
    assert [p["id"] for p in asyncio.run(api.provides("bus"))] == ["i2c", "spi"]
    assert c.post("/api/modules/analyzer/lines", json={"source": "uart0", "lines": []}).status_code == 409
    fresh = modules.setup(FastAPI(), Capture(), get_setting, save_setting)  # after an api restart: from settings
    assert [p["id"] for p in asyncio.run(fresh.provides("bus"))] == ["i2c", "spi"]
