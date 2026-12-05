"""The volume's part of the web API: /api/volume."""
from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

if TYPE_CHECKING:
    from .service import VolumeService


class SetVolume(BaseModel):
    level: float | None = None
    muted: bool | None = None
    output: str | None = None     # part of an output's name


def add_routes(app: FastAPI, service: "VolumeService") -> None:
    @app.get("/api/volume")
    async def volume():
        return await run_in_threadpool(service.state)

    @app.put("/api/volume")
    async def put_volume(body: SetVolume):
        try:
            if body.output is not None:
                await run_in_threadpool(service.set_output, body.output)
            if body.level is not None:
                await run_in_threadpool(service.set, body.level)
            if body.muted is not None:
                await run_in_threadpool(service.set_muted, body.muted)
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))
        return await run_in_threadpool(service.state)
