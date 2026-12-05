"""The hardware monitor's page and what it asks, on the service's own port (this PC only).

    GET /                   the page (static/)
    GET /api/sensors        every sensor with its last value, what cannot be read, the cost of a reading
    GET /api/history        ?since=<time> the readings after it, ?seconds=<n> only the last n seconds
    GET /api/graphs         the graphs as set on the page (the profile's "hwmonitor")
    PUT /api/graphs         set them
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse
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

    return app
