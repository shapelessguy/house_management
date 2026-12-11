"""The bin of the user's own Documents folder (api/services/doc_bin.py):
what is in it, and putting it back or deleting it for good. The Documents
tab's Bin (react_ui BinDialog)."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from api import auth
from api.auth import require_user
from api.services import doc_bin, folder_access

PANEL = "media"

router = APIRouter(prefix="/api/doc-bin", tags=["doc-bin"])


def init() -> None:
    doc_bin.start_purge()


def _user(user: str = Depends(require_user)) -> str:
    if not auth.may_see_media(user, folder_access.PRIVATE):
        raise HTTPException(403, "not permitted to see Documents")
    return user


async def _run(fn, *args):
    try:
        return await run_in_threadpool(fn, *args)
    except doc_bin.BinError as e:
        raise HTTPException(e.status, str(e))
    except OSError as e:
        raise HTTPException(500, f"{e.strerror or e}")


class Item(BaseModel):
    id: str
    # One item of the batch; none: all of it.
    path: str | None = None


@router.get("")
async def get_bin(user: str = Depends(_user)):
    return await _run(doc_bin.listing, user)


@router.post("/restore")
async def restore(body: Item, user: str = Depends(_user)):
    return {"restored": await _run(doc_bin.restore, user, body.id, body.path)}


@router.post("/delete")
async def delete(body: Item, user: str = Depends(_user)):
    return await _run(doc_bin.delete, user, body.id, body.path)


@router.post("/empty")
async def empty(user: str = Depends(_user)):
    return await _run(doc_bin.empty, user)
