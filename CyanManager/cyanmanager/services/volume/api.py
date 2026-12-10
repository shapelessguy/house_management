"""The volume's part of the web API: /api/volume, and its levels' calibration."""
from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

if TYPE_CHECKING:
    from .service import VolumeService


class SetVolume(BaseModel):
    level: float | None = None    # 0..1: the nearest level
    step: int | None = None       # a level: 0 (mute) to the number of levels
    muted: bool | None = None
    output: str | None = None     # part of an output's name


class PutLevels(BaseModel):
    levels: list[float]           # each level's dB, from level 1


class TryLevel(BaseModel):
    db: float
    level: int | None = None      # the level it is being calibrated for: shown on the symbol


def add_routes(app: FastAPI, service: "VolumeService") -> None:
    async def run(fn, *args):
        try:
            return await run_in_threadpool(fn, *args)
        except (ValueError, RuntimeError) as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.get("/api/volume")
    async def volume():
        return await run_in_threadpool(service.state)

    @app.put("/api/volume")
    async def put_volume(body: SetVolume):
        if body.output is not None:
            await run(service.set_output, body.output)
        if body.step is not None:
            await run(service.go, body.step)
        elif body.level is not None:
            await run(service.set, body.level)
        if body.muted is not None:
            await run(service.set_muted, body.muted)
        return await run_in_threadpool(service.state)

    @app.get("/api/volume/levels")
    async def levels():
        return await run(service.calibration)

    @app.put("/api/volume/levels")
    async def put_levels(body: PutLevels):
        return await run(service.put_levels, body.levels)

    @app.post("/api/volume/levels/map")
    async def make_map():
        return await run(service.make_map)

    @app.post("/api/volume/levels/try")
    async def try_level(body: TryLevel):
        return await run(service.try_db, body.db, body.level)
