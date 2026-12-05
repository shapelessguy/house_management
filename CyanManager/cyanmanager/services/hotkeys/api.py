"""The hotkeys' part of the web API: /api/hotkeys (the page's Hotkeys tab)."""
from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from .keys import KEYS
from .service import Binding

if TYPE_CHECKING:
    from .service import HotkeyService


class Hotkeys(BaseModel):
    bindings: list[dict]


class RunAction(BaseModel):
    action: str
    args: dict = {}


class PressKeys(BaseModel):
    keys: str


def bad(e: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(e))


def add_routes(app: FastAPI, service: "HotkeyService") -> None:
    cm = service.cm

    @app.get("/api/hotkeys")
    def hotkeys():
        hk = service
        return {"running": hk.running, "available": hk.backend is not None,
                "enabled": cm.services.enabled(hk.name), "error": hk.error, "bindings": hk.describe(),
                "actions": [a.to_dict() for a in hk.actions.values()], "keys": list(KEYS), "last": hk.last}

    @app.put("/api/hotkeys")
    async def put_hotkeys(body: Hotkeys):
        try:
            bindings = [Binding.from_dict(b) for b in body.bindings]
        except (TypeError, ValueError) as e:
            raise bad(e)
        service.put_bindings(bindings)
        await run_in_threadpool(service.sync, True)
        return hotkeys()

    @app.post("/api/hotkeys/run")
    async def run_action(body: RunAction):
        """Run an action now (the page's Test button)."""
        try:
            result = await run_in_threadpool(service.run, body.action, body.args)
        except Exception as e:
            raise bad(e)
        return {"ok": True, "result": result}

    @app.post("/api/hotkeys/press")
    def press(body: PressKeys):
        """As if the chord were pressed (runs on the hotkeys' worker)."""
        try:
            return {"bindings": service.press(body.keys)}
        except ValueError as e:
            raise bad(e)
