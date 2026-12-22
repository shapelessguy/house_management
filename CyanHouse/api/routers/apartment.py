"""Apartment — Home's Apartment tab (api/services/apartment.py): the
apartments (groups of users) everything in it belongs to, and their
notifications, shown by the phone app as they come."""
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from api.auth import require_user
from api.services import apartment

router = APIRouter(prefix="/api/apartment", tags=["apartment"])

VERSION_NAMES = ["apartment", "apartment_groups"]
PANEL = "apartment"  # Home's Apartment tab; gates the whole router behind permissions.visibility -- see api/auth.py


class ApartmentIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    members: list[str] = Field(default_factory=list, max_length=100)


class ApartmentPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    members: list[str] | None = Field(default=None, max_length=100)
    # A day (YYYY-MM-DD) the Stats count from; null: from the start. Left
    # out of the body: unchanged.
    stats_from: str | None = None
    # Its tasks' due days stand still / go on again; left out: unchanged.
    frozen: bool | None = None


class TaskIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    icon: str = Field(default="", max_length=300)
    parent_id: int | None = None
    repeat: str = ""
    repeat_every: int = 1
    repeat_day: int | None = None
    start_date: str | None = None
    description: str = Field(default="", max_length=2000)


class TaskPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    icon: str | None = Field(default=None, max_length=300)
    parent_id: int | None = None
    repeat: str | None = None
    repeat_every: int | None = None
    repeat_day: int | None = None
    start_date: str | None = None
    description: str | None = Field(default=None, max_length=2000)


class TaskMove(BaseModel):
    parent_id: int | None = None
    ids: list[int] = Field(max_length=500)


class VoteIn(BaseModel):
    effort: int | None = Field(default=None, ge=0, le=5)


class ClaimIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=200)


class ShoppingIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class BoughtIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)
    bought: bool = True


class ExpenseItemIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    price_cents: int | None = None


class ExpenseIn(BaseModel):
    paid_by: str | None = None  # who paid; null: who sends it (a change: unchanged)
    day: str
    items: list[ExpenseItemIn] = Field(min_length=1, max_length=200)
    # Set: one total for all the items (their prices dropped); null: each item has its price.
    total_cents: int | None = None
    # Adding: shopping items it bought, marked bought along with it.
    shopping_ids: list[int] = Field(default_factory=list, max_length=500)


class PaidBackIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=1000)
    paid: bool = True


class NotificationIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    body: str = Field(default="", max_length=1000)
    apartment_id: int | None = None


def init() -> None:
    apartment.init_db()
    apartment.start_notifier()  # due reminders at 9:00 (services/apartment.py)


def versions(user: str | None) -> dict[str, int]:
    with apartment.connect() as conn:
        return {"apartment": apartment.version(conn), "apartment_groups": apartment.groups_version(conn)}


# ── apartments ─────────────────────────────────────────────────────────────

@router.get("/apartments")
def apartments(user: str = Depends(require_user)):
    """{manager, apartments}: whether this user may make and change
    apartments, and those they reach."""
    with apartment.connect() as conn:
        return apartment.list_apartments(conn, user)


@router.get("/apartments/candidates")
def candidates(_user: str = Depends(require_user)):
    """Who can be put in an apartment: everyone with the Apartment tab."""
    return apartment.candidates()


@router.post("/apartments")
def create_apartment(body: ApartmentIn, user: str = Depends(require_user)):
    with apartment.connect() as conn:
        out = apartment.create_apartment(conn, user, body.name, body.members)
    apartment.members_changed()  # committed: the Apartment tab follows the people
    return out


@router.patch("/apartments/{apartment_id}")
def update_apartment(apartment_id: int, body: ApartmentPatch, user: str = Depends(require_user)):
    with apartment.connect() as conn:
        extra = {"stats_from": body.stats_from} if "stats_from" in body.model_fields_set else {}
        out = apartment.update_apartment(conn, user, apartment_id, body.name, body.members, frozen=body.frozen, **extra)
    apartment.members_changed()  # committed: the Apartment tab follows the people
    if body.frozen is False:
        _tell_due()  # what is due today again
    return out


@router.delete("/apartments/{apartment_id}")
def delete_apartment(apartment_id: int, user: str = Depends(require_user)):
    with apartment.connect() as conn:
        out = apartment.delete_apartment(conn, user, apartment_id)
    apartment.members_changed()  # committed: the Apartment tab follows the people
    return out


def _tell_due() -> None:
    """A task made due today (or late) by a change is told now, not at the
    next round of the reminders (committed first, so it is seen)."""
    try:
        apartment.notify_due()
    except Exception as e:
        print(f"WARNING: apartment due reminders failed: {e}")


# ── tasks ──────────────────────────────────────────────────────────────────
# Each answers with the apartment's tasks as they are now.

@router.get("/apartments/{apartment_id}/tasks")
def tasks(apartment_id: int, user: str = Depends(require_user)):
    with apartment.connect() as conn:
        return apartment.list_tasks(conn, user, apartment_id)


@router.post("/apartments/{apartment_id}/tasks")
def create_task(apartment_id: int, body: TaskIn, user: str = Depends(require_user)):
    with apartment.connect() as conn:
        out = apartment.create_task(conn, user, apartment_id, body.name, body.icon, body.parent_id,
                                     body.model_dump(exclude={"name", "icon", "parent_id"}))
    _tell_due()
    return out


@router.put("/apartments/{apartment_id}/tasks/{task_id}/effort")
def vote_effort(apartment_id: int, task_id: int, body: VoteIn, user: str = Depends(require_user)):
    """This user's estimate of the task's effort (null: none)."""
    with apartment.connect() as conn:
        return apartment.vote_effort(conn, user, apartment_id, task_id, body.effort)


@router.post("/apartments/{apartment_id}/tasks/move")
def move_tasks(apartment_id: int, body: TaskMove, user: str = Depends(require_user)):
    with apartment.connect() as conn:
        return apartment.move_tasks(conn, user, apartment_id, body.parent_id, body.ids)


@router.patch("/apartments/{apartment_id}/tasks/{task_id}")
def update_task(apartment_id: int, task_id: int, body: TaskPatch, user: str = Depends(require_user)):
    with apartment.connect() as conn:
        out = apartment.update_task(conn, user, apartment_id, task_id, body.model_dump(exclude_unset=True))
    _tell_due()
    return out


@router.delete("/apartments/{apartment_id}/tasks/{task_id}")
def delete_task(apartment_id: int, task_id: int, user: str = Depends(require_user)):
    with apartment.connect() as conn:
        return apartment.delete_task(conn, user, apartment_id, task_id)


# ── the board: what is due, and who did what ───────────────────────────────

@router.get("/apartments/{apartment_id}/board")
def board(apartment_id: int, user: str = Depends(require_user)):
    """{tasks, claims}: the tasks with when each is due, the latest claims."""
    with apartment.connect() as conn:
        return apartment.board(conn, user, apartment_id)


@router.get("/apartments/{apartment_id}/claims")
def claims(apartment_id: int, limit: int = Query(100, ge=1, le=500), before: int | None = None,
           all: bool = False, user: str = Depends(require_user)):
    """The history: claims newest first, `limit` at a time (`before`: the next
    page); `all`: every one of them."""
    with apartment.connect() as conn:
        return apartment.list_claims(conn, user, apartment_id, None if all else limit, before)


@router.get("/apartments/{apartment_id}/stats")
def stats(apartment_id: int, user: str = Depends(require_user)):
    """Claims and effort per person: this week, this month, all time."""
    with apartment.connect() as conn:
        return apartment.stats(conn, user, apartment_id)


@router.post("/apartments/{apartment_id}/claims")
def claim_tasks(apartment_id: int, body: ClaimIn, user: str = Depends(require_user)):
    """Several tasks done at once."""
    with apartment.connect() as conn:
        return apartment.claim_tasks(conn, user, apartment_id, body.ids)


@router.post("/apartments/{apartment_id}/tasks/{task_id}/claim")
def claim_task(apartment_id: int, task_id: int, user: str = Depends(require_user)):
    with apartment.connect() as conn:
        return apartment.claim_task(conn, user, apartment_id, task_id)


@router.delete("/apartments/{apartment_id}/claims/{claim_id}")
def undo_claim(apartment_id: int, claim_id: int, user: str = Depends(require_user)):
    with apartment.connect() as conn:
        return apartment.undo_claim(conn, user, apartment_id, claim_id)


class DownIn(BaseModel):
    down: bool


@router.put("/apartments/{apartment_id}/claims/{claim_id}/down")
def down_claim(apartment_id: int, claim_id: int, body: DownIn, user: str = Depends(require_user)):
    """This user's thumbs down on a claim (down false: taken back)."""
    with apartment.connect() as conn:
        return apartment.down_claim(conn, user, apartment_id, claim_id, body.down)


# ── shopping ───────────────────────────────────────────────────────────────
# Each answers with the apartment's shopping list as it is now.

@router.get("/apartments/{apartment_id}/shopping")
def shopping(apartment_id: int, all: bool = False, user: str = Depends(require_user)):
    """{items, more}: the bought ones cut at the latest 50 (`all`: every one)."""
    with apartment.connect() as conn:
        return apartment.list_shopping(conn, user, apartment_id, all)


@router.post("/apartments/{apartment_id}/shopping")
def add_shopping(apartment_id: int, body: ShoppingIn, user: str = Depends(require_user)):
    with apartment.connect() as conn:
        return apartment.add_shopping(conn, user, apartment_id, body.name)


@router.post("/apartments/{apartment_id}/shopping/bought")
def set_bought(apartment_id: int, body: BoughtIn, user: str = Depends(require_user)):
    """Marks the items bought (bought: false, back to buy)."""
    with apartment.connect() as conn:
        return apartment.set_bought(conn, user, apartment_id, body.ids, body.bought)


@router.delete("/apartments/{apartment_id}/shopping/{item_id}")
def delete_shopping(apartment_id: int, item_id: int, user: str = Depends(require_user)):
    with apartment.connect() as conn:
        return apartment.delete_shopping(conn, user, apartment_id, item_id)


# ── expenses ───────────────────────────────────────────────────────────────
# Each answers with {expenses, more}: the latest 50 (the GET with all: every one).

@router.get("/apartments/{apartment_id}/expenses")
def expenses(apartment_id: int, all: bool = False, user: str = Depends(require_user)):
    with apartment.connect() as conn:
        return apartment.list_expenses(conn, user, apartment_id, all)


@router.post("/apartments/{apartment_id}/expenses")
def add_expense(apartment_id: int, body: ExpenseIn, user: str = Depends(require_user)):
    with apartment.connect() as conn:
        return apartment.add_expense(conn, user, apartment_id, body.paid_by, body.day,
                                     [i.model_dump() for i in body.items], body.total_cents, body.shopping_ids)


@router.post("/apartments/{apartment_id}/expenses/paid")
def set_paid_back(apartment_id: int, body: PaidBackIn, user: str = Depends(require_user)):
    """A manager: these expenses are paid back (paid: false, takes it back)."""
    with apartment.connect() as conn:
        return apartment.set_paid_back(conn, user, apartment_id, body.ids, body.paid)


@router.put("/apartments/{apartment_id}/expenses/{expense_id}")
def update_expense(apartment_id: int, expense_id: int, body: ExpenseIn, user: str = Depends(require_user)):
    with apartment.connect() as conn:
        return apartment.update_expense(conn, user, apartment_id, expense_id, body.paid_by, body.day,
                                        [i.model_dump() for i in body.items], body.total_cents)


@router.delete("/apartments/{apartment_id}/expenses/{expense_id}")
def delete_expense(apartment_id: int, expense_id: int, user: str = Depends(require_user)):
    with apartment.connect() as conn:
        return apartment.delete_expense(conn, user, apartment_id, expense_id)


# ── notifications ──────────────────────────────────────────────────────────

@router.get("/notifications")
def notifications(after: int = Query(0, ge=0), user: str = Depends(require_user)):
    """This user's notifications after id `after`, oldest first (the newest few)."""
    with apartment.connect() as conn:
        return {"notifications": apartment.notifications_after(conn, user, after), "latest": apartment.version(conn)}


@router.post("/notifications")
def add_notification(body: NotificationIn, user: str = Depends(require_user)):
    with apartment.connect() as conn:
        if body.apartment_id is not None:
            apartment.get_apartment(conn, user, body.apartment_id)
        return apartment.add_notification(conn, user, body.title, body.body, body.apartment_id)
