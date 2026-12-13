"""Apartment — Home's Apartment tab (api/services/apartment.py). For now
its notifications: added here, shown by the phone app as they come."""
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from api.auth import require_user
from api.services import apartment

router = APIRouter(prefix="/api/apartment", tags=["apartment"])

VERSION_NAMES = ["apartment"]
PANEL = "apartment"  # Home's Apartment tab; gates the whole router behind permissions.visibility -- see api/auth.py


class NotificationIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    body: str = Field(default="", max_length=1000)


def init() -> None:
    apartment.init_db()


def versions(user: str | None) -> dict[str, int]:
    with apartment.connect() as conn:
        return {"apartment": apartment.version(conn)}


@router.get("/notifications")
def notifications(after: int = Query(0, ge=0)):
    """The notifications after id `after`, oldest first (the newest few)."""
    with apartment.connect() as conn:
        return {"notifications": apartment.notifications_after(conn, after), "latest": apartment.version(conn)}


@router.post("/notifications")
def add_notification(body: NotificationIn, user: str = Depends(require_user)):
    with apartment.connect() as conn:
        return apartment.add_notification(conn, user, body.title, body.body)
