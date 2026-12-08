"""This server's own load: CPU, memory, network, disks, space (api/services/system_stats.py).

Only for a user with `"system_stats": true` in their permissions (users.json): CyanManager on
the PC (`cyanpc`), whose hardware monitor shows cyanserver from it
(CyanManager/plugins/cyanserver.py). What it tells -- the disks, the traffic, whether anyone
is home -- is not for every user.
"""
from fastapi import APIRouter, Depends

from api.auth import require_permission
from api.services import system_stats

router = APIRouter(prefix="/api/system", tags=["system"])


@router.get("/stats")
def stats(_user: str = Depends(require_permission("system_stats"))):
    return system_stats.stats()
