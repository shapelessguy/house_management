"""The hotkeys' part of the web API: /api/hotkeys (the page's Hotkeys tab)."""
from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from cyanmanager.core.hotkeys import KEYBOARDS, Binding, HotkeyError
from cyanmanager.core.keys import KEYS

if TYPE_CHECKING:
    from cyanmanager.core.manager import CyanManager


class Hotkeys(BaseModel):
    bindings: list[dict] | None = None
    enabled: bool | None = None       # all of them on or off
    keyboard: str | None = None       # the layout the page draws (KEYBOARDS)


class RunAction(BaseModel):
    action: str
    args: dict = {}


class PressKeys(BaseModel):
    keys: str


def bad(e: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(e))


def add_routes(app: FastAPI, cm: "CyanManager") -> None:
    hk = cm.hotkeys

    @app.get("/api/hotkeys")
    def hotkeys():
        try:
            c = hk.config()
            bindings, error = hk.describe(), hk.error
        except HotkeyError as e:
            c, bindings, error = {"enabled": False, "keyboard": None}, [], str(e)
        return {"running": hk.running, "available": hk.backend is not None, "enabled": c["enabled"],
                "keyboard": c["keyboard"], "keyboards": list(KEYBOARDS), "error": error, "bindings": bindings,
                "actions": [a.to_dict() for a in hk.actions.values()], "keys": list(KEYS), "last": hk.last}

    @app.put("/api/hotkeys")
    async def put_hotkeys(body: Hotkeys):
        """Any of: the bindings, all of them on or off, the keyboard drawn."""
        try:
            if body.keyboard is not None:
                hk.set_keyboard(body.keyboard)
            if body.bindings is not None:
                hk.put_bindings([Binding.from_dict(b) for b in body.bindings])
            if body.enabled is not None:
                await run_in_threadpool(hk.set_enabled, body.enabled)
        except (TypeError, ValueError) as e:
            raise bad(e)
        await run_in_threadpool(hk.sync, True)
        return hotkeys()

    @app.post("/api/hotkeys/run")
    async def run_action(body: RunAction):
        """Run an action now (the page's Test button)."""
        try:
            result = await run_in_threadpool(hk.run, body.action, body.args)
        except Exception as e:
            raise bad(e)
        return {"ok": True, "result": result}

    @app.post("/api/hotkeys/press")
    def press(body: PressKeys):
        """As if the chord were pressed (runs on the hotkeys' worker)."""
        try:
            return {"bindings": hk.press(body.keys)}
        except ValueError as e:
            raise bad(e)
