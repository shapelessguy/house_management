"""The Images bin (api/services/images_bin.py): what this user deleted from
Images, putting it back or deleting it for good. The Images tab's Bin
(react_ui BinDialog)."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from api import auth
from api.auth import require_user
from api.services import folder_access, images_bin
from api.services.doc_bin import BinError

PANEL = "media"

router = APIRouter(prefix="/api/images-bin", tags=["images-bin"])


def init() -> None:
    images_bin.start_purge()
    # One folder per user at the top of Images (folder_access.ensure_homes).
    folder_access.ensure_homes()


def _user(user: str = Depends(require_user)) -> str:
    if not auth.may_see_media(user, images_bin.AREA):
        raise HTTPException(403, "not permitted to see Images")
    return user


async def _run(fn, *args):
    try:
        return await run_in_threadpool(fn, *args)
    except BinError as e:
        raise HTTPException(e.status, str(e))
    except OSError as e:
        raise HTTPException(500, f"{e.strerror or e}")


class Item(BaseModel):
    id: str
    # One item of the batch; none: all of it.
    path: str | None = None


@router.get("")
async def get_bin(user: str = Depends(_user)):
    return await _run(images_bin.listing, user)


@router.post("/restore")
async def restore(body: Item, user: str = Depends(_user)):
    return {"restored": await _run(images_bin.restore, user, body.id, body.path)}


@router.post("/delete")
async def delete(body: Item, user: str = Depends(_user)):
    return await _run(images_bin.delete, user, body.id, body.path)


@router.post("/empty")
async def empty(user: str = Depends(_user)):
    return await _run(images_bin.empty, user)
