"""The Controls panel's voice chat with Claude (api/services/assistant.py).

    GET    /api/assistant        ->  {"messages": [{role, text}], "phase", "error", "turn"}, held (`since`, `wait`)
    POST   /api/assistant/audio  ->  a recording, as the request's body; its Content-Type says what it is
    POST   /api/assistant/text   ->  {"text"}: a typed message
    DELETE /api/assistant        ->  a new conversation

Both POSTs answer at once: the transcript and the reply come through the GET.
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from api import longpoll
from api.auth import require_user
from api.services import assistant

router = APIRouter(prefix="/api/assistant", tags=["assistant"])

PANEL = "controls"  # the controls permission, as the button is in that panel


class Message(BaseModel):
    text: str


def _do(action, *args) -> dict:
    try:
        action(*args)
    except assistant.AssistantError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))
    return {"ok": True}


@router.get("")
async def chat(request: Request, since: str | None = None, wait: float = 25, user: str = Depends(require_user)):
    async def read():
        return assistant.snapshot(user)
    return await longpoll.hold(request, read, since, wait)


@router.post("/audio")
async def audio(request: Request, user: str = Depends(require_user)):
    if int(request.headers.get("content-length") or 0) > assistant.MAX_AUDIO:
        raise HTTPException(status_code=413, detail="the recording is too long")
    return _do(assistant.hear, user, await request.body(), request.headers.get("content-type", ""))


@router.post("/text")
async def text(body: Message, user: str = Depends(require_user)):
    return _do(assistant.say, user, body.text)


@router.delete("")
async def new(user: str = Depends(require_user)):
    return _do(assistant.reset, user)
