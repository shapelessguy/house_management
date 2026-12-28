"""The Controls panel's voice chat with Claude (api/services/assistant.py).

    GET    /api/assistant        ->  {"messages": [{role, text}], "phase", "error", "turn"}, held (`since`, `wait`)
    POST   /api/assistant/audio  ->  a recording, as the request's body; its Content-Type says what it is;
                                     ?lang=en|it|de: the language spoken (none: found out)
    POST   /api/assistant/text   ->  {"text"}: a typed message
    POST   /api/assistant/changes/{id}  ->  {"confirm": true | false}: save what Claude prepared, or drop it
    DELETE /api/assistant        ->  a new conversation

The POSTs answer at once: the transcript, the reply and how a save went come through the GET.
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StrictBool

from api import longpoll
from api.auth import require_user
from api.services import assistant

router = APIRouter(prefix="/api/assistant", tags=["assistant"])

PANEL = "controls"  # the controls permission, as the button is in that panel


class Message(BaseModel):
    text: str


class Decision(BaseModel):
    confirm: StrictBool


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
    return await longpoll.hold(request, read, since, wait, check=0.1)  # someone is waiting for it


@router.post("/audio")
async def audio(request: Request, lang: str | None = None, user: str = Depends(require_user)):
    if int(request.headers.get("content-length") or 0) > assistant.MAX_AUDIO:
        raise HTTPException(status_code=413, detail="the recording is too long")
    return _do(assistant.hear, user, await request.body(), request.headers.get("content-type", ""), lang)


@router.post("/text")
async def text(body: Message, user: str = Depends(require_user)):
    return _do(assistant.say, user, body.text)


@router.post("/changes/{change_id}")
async def decide(change_id: str, body: Decision, user: str = Depends(require_user)):
    return _do(assistant.decide, user, change_id, body.confirm)


@router.delete("")
async def new(user: str = Depends(require_user)):
    return _do(assistant.reset, user)
