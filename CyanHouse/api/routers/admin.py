"""The admin page in Settings: the users, their tokens and the matrix of
their permissions (api/services/users.py). Admins only. Every change is
taken at once (auth.reload_users): the user's next request goes by it.
Each route answers with the whole page again."""
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from api import auth
from api.services import users as users_db

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(auth.require_admin)])

# Moves on every change to the users (auth.users_generation): every open page
# asks /api/me again, so a tab given or taken away shows at once.
VERSION_NAMES = ["users"]


def versions(_user: str | None) -> dict[str, int]:
    return {"users": auth.users_generation}


class NewUser(BaseModel):
    name: str


class PermissionChange(BaseModel):
    user: str
    name: str
    value: Any  # as sent: true/false for a flag, a number of GB (a 1 must not turn into true)


class AdminChange(BaseModel):
    user: str
    admin: bool


class Changes(BaseModel):
    """The admin page's Save: everything changed since it was last saved."""
    permissions: list[PermissionChange] = []
    admins: list[AdminChange] = []


def _page(me: str) -> dict:
    return {
        "me": me,
        "users": [{"name": name, "token": u["token"], "admin": u["admin"], "has_password": bool(u.get("password")),
                   "created_at": u.get("created_at"), "permissions": u["permissions"],
                   "avatar": users_db.avatar_url(name, u.get("avatar_at"))}
                  for name, u in sorted(auth.USERS.items())],
        "groups": [{"group": g, "permissions": [{"name": n, "kind": k} for n, k in perms]}
                   for g, perms in users_db.PERMISSIONS],
    }


def _changed(me: str) -> dict:
    auth.reload_users(force=True)
    return _page(me)


@router.get("/users")
def list_users(me: str = Depends(auth.require_user)):
    return _page(me)


@router.post("/users")
def add_user(body: NewUser, me: str = Depends(auth.require_user)):
    users_db.add_user(body.name)
    return _changed(me)


@router.delete("/users/{name}")
def remove_user(name: str, me: str = Depends(auth.require_user)):
    users_db.remove_user(me, name)
    return _changed(me)


@router.post("/users/{name}/token")
def renew_token(name: str, me: str = Depends(auth.require_user)):
    users_db.renew_token(name)
    return _changed(me)


@router.put("/users")
def save_changes(body: Changes, me: str = Depends(auth.require_user)):
    users_db.apply(me, [(c.user, c.name, c.value) for c in body.permissions],
                   [(c.user, c.admin) for c in body.admins])
    return _changed(me)
