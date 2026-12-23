"""The hardware monitor's page and what it asks, on the service's own port (this PC only).

    GET /                   the page (static/)
    GET /api/sensors        every sensor with its last value, what cannot be read, the cost of a reading
    GET /api/history        ?since=<time> the readings after it, ?seconds=<n> only the last n seconds
    GET /api/graphs         the graphs as set on the page (the profile's "hwmonitor")
    PUT /api/graphs         set them
    GET /api/apps           the applications shown in the top row: name, running
    GET /api/apps/{name}/icon       its icon
    POST /api/apps/{name}/toggle    start it if it is down, shut it down if it runs
    GET /api/batteries      the wireless devices' charge, from CyanHouse (the top row's right)
    POST /api/batteries/icon/pick   ?name=&old= the "Application icon" window for a device: {"icon": file or null}
    DELETE /api/batteries/icon      ?icon= its picked icon's file, gone (unless an application uses it)
    GET /api/battery_icons/{icon}   a picked icon (the profile's icons folder)
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import Body, FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

if TYPE_CHECKING:
    from .service import HardwareMonitorService

STATIC = Path(__file__).resolve().parent / "static"


def create_app(svc: "HardwareMonitorService") -> FastAPI:
    app = FastAPI(title="CyanManager hardware monitor")
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    def page():
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/api/sensors")
    def sensors():
        return svc.current()

    @app.get("/api/history")
    def history(since: float = 0.0, seconds: float | None = None):
        return svc.history(since, seconds)

    @app.get("/api/graphs")
    def graphs():
        return svc.graphs()

    @app.put("/api/graphs")
    def set_graphs(config: dict = Body(...)):
        try:
            return svc.set_graphs(config)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None

    @app.get("/api/apps")
    async def apps():
        return [{k: a[k] for k in ("name", "running", "ready")} for a in await run_in_threadpool(svc.apps)]

    @app.get("/api/apps/{name}/icon")
    async def app_icon(name: str):
        found = await run_in_threadpool(svc.app_icon, name)
        if found is None:
            raise HTTPException(404, "no icon")
        data, mime = found
        return Response(data, media_type=mime, headers={"Cache-Control": "max-age=300"})

    @app.post("/api/apps/{name}/toggle")
    async def toggle_app(name: str):
        try:
            return await run_in_threadpool(svc.toggle_app, name)
        except ValueError as e:
            raise HTTPException(404, str(e)) from None
        except Exception as e:
            raise HTTPException(400, str(e)) from None

    def drop_icon(icon: str) -> None:
        """A device's old icon file, gone, unless an application uses the same file."""
        p = svc.cm.icon_file(icon)
        if p is not None and not any(a.icon == icon for a in svc.cm.store.list_apps()):
            p.unlink(missing_ok=True)

    @app.post("/api/batteries/icon/pick")
    async def pick_battery_icon(name: str, old: str = ""):
        """CyanManager's "Application icon" window (an image from the PC or the internet), for
        a device: the page keeps the file name with its settings."""
        from cyanmanager.platform.common.app_icon import pick
        try:
            chosen = await run_in_threadpool(pick, svc.cm.icons_dir, name)
        except RuntimeError as e:
            raise HTTPException(400, str(e)) from None
        if chosen and old and old != chosen:
            drop_icon(old)
        return {"icon": chosen}

    @app.delete("/api/batteries/icon")
    def delete_battery_icon(icon: str):
        drop_icon(icon)
        return {"icon": None}

    @app.get("/api/battery_icons/{icon}")
    def battery_icon(icon: str):
        p = svc.cm.icon_file(icon)
        if p is None:
            raise HTTPException(404, "no such icon")
        return FileResponse(p, media_type="image/png", headers={"Cache-Control": "max-age=86400"})

    @app.get("/api/batteries")
    async def batteries():
        try:
            return await run_in_threadpool(svc.batteries)
        except Exception as e:
            raise HTTPException(502, f"CyanHouse: {e}") from None

    return app
