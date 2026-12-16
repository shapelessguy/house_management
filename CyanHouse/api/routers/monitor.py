"""The server monitor (the site's root page, react_ui's MonitorPage): who uses
which endpoint, when they last did and what, and who pokes at it unknown --
read from nginx's access log (api/services/access_log.py).

Only for a user with the `system_stats` permission, as /api/system/stats.
"""
import time

from fastapi import APIRouter, Depends, Query

from api.auth import require_permission
from api.services import access_log

router = APIRouter(prefix="/api/monitor", tags=["monitor"])

_allowed = require_permission("system_stats")
# What a person did, not what their pages and apps keep asking by themselves.
_ACTIVITY = ("read", "write")
_SUSPECT = ("poke", "probe")


def init() -> None:
    access_log.start()


def _bucket(hours: float) -> int:
    if hours <= 2:
        return 300
    if hours <= 72:
        return 3600
    if hours <= 24 * 14:
        return 6 * 3600
    return 86400


@router.get("")
def overview(hours: float = Query(24, gt=0, le=access_log.KEEP_DAYS * 24),
             _user: str = Depends(_allowed)):
    """Everything the dashboard shows for the last `hours`."""
    now = int(time.time())
    since = now - int(hours * 3600)
    conn = access_log.connect()
    try:
        q = lambda sql, *a: conn.execute(sql, a).fetchall()  # noqa: E731
        s = q("SELECT COALESCE(SUM(n), 0) AS requests, COUNT(DISTINCT ip) AS ips, "
              "COUNT(DISTINCT NULLIF(user, '')) AS users, "
              "COALESCE(SUM(CASE WHEN status >= 500 THEN n END), 0) AS errors, "
              "COALESCE(SUM(CASE WHEN kind = 'write' THEN n END), 0) AS writes, "
              "COALESCE(SUM(CASE WHEN kind IN ('poke', 'probe') THEN n END), 0) AS suspect, "
              "COUNT(DISTINCT CASE WHEN kind IN ('poke', 'probe') THEN ip END) AS suspect_ips "
              "FROM hits WHERE last_ts >= ?", since)[0]
        endpoints = []
        for r in q("SELECT endpoint, SUM(n) AS requests, COUNT(DISTINCT ip) AS ips, MAX(last_ts) AS last, "
                   "GROUP_CONCAT(DISTINCT NULLIF(user, '')) AS users, "
                   "COALESCE(SUM(CASE WHEN status >= 400 THEN n END), 0) AS failed "
                   "FROM hits WHERE last_ts >= ? GROUP BY endpoint ORDER BY requests DESC", since):
            endpoints.append({**dict(r), "label": access_log.ENDPOINTS.get(r["endpoint"], r["endpoint"]),
                              "users": sorted((r["users"] or "").split(",")) if r["users"] else []})
        users = []
        for r in q("SELECT user, SUM(n) AS requests, MAX(last_ts) AS last, "
                   "COALESCE(SUM(CASE WHEN kind = 'write' THEN n END), 0) AS writes, "
                   "GROUP_CONCAT(DISTINCT ip) AS ips, GROUP_CONCAT(DISTINCT endpoint) AS endpoints, "
                   "MIN(inferred) AS only_inferred "
                   "FROM hits WHERE last_ts >= ? AND user != '' GROUP BY user ORDER BY last DESC", since):
            last_op = conn.execute(
                "SELECT method, path, endpoint, status, last_ts FROM hits WHERE user = ? AND kind IN (?, ?) "
                "ORDER BY last_ts DESC LIMIT 1", (r["user"], *_ACTIVITY)).fetchone()
            users.append({"user": r["user"], "requests": r["requests"], "writes": r["writes"], "last": r["last"],
                          "ips": (r["ips"] or "").split(","), "endpoints": (r["endpoints"] or "").split(","),
                          "only_inferred": bool(r["only_inferred"]), "last_op": dict(last_op) if last_op else None})
        # Everyone ever seen, for "last access" past the range.
        ever = [dict(r) for r in q("SELECT * FROM seen_users ORDER BY last_ts DESC")]
        suspects = []
        for r in q("SELECT ip, SUM(n) AS requests, MIN(minute) AS first, MAX(last_ts) AS last, "
                   "GROUP_CONCAT(DISTINCT host) AS hosts, GROUP_CONCAT(DISTINCT status) AS statuses, "
                   "MAX(ua) AS ua, GROUP_CONCAT(DISTINCT NULLIF(claimed, '')) AS claimed "
                   "FROM hits WHERE last_ts >= ? AND kind IN (?, ?) "
                   "GROUP BY ip ORDER BY requests DESC LIMIT 200", since, *_SUSPECT):
            paths = [p[0] for p in conn.execute(
                "SELECT path FROM hits WHERE ip = ? AND last_ts >= ? AND kind IN (?, ?) "
                "GROUP BY path ORDER BY SUM(n) DESC LIMIT 6", (r["ip"], since, *_SUSPECT))]
            known = conn.execute("SELECT last_user FROM seen_ips WHERE ip = ?", (r["ip"],)).fetchone()
            suspects.append({**dict(r), "hosts": (r["hosts"] or "").split(","),
                             "statuses": sorted({int(x) for x in (r["statuses"] or "").split(",") if x}),
                             "claimed": (r["claimed"] or "").split(",") if r["claimed"] else [],
                             "paths": paths, "known_user": known[0] if known and known[0] else None})
        step = _bucket(hours)
        timeline = [dict(r) for r in q(
            "SELECT (minute / ?) * ? AS t, SUM(n) AS requests, "
            "COALESCE(SUM(CASE WHEN kind IN ('read', 'write') THEN n END), 0) AS activity, "
            "COALESCE(SUM(CASE WHEN kind IN ('poke', 'probe') THEN n END), 0) AS suspect "
            "FROM hits WHERE last_ts >= ? GROUP BY t ORDER BY t", step, step, since)]
        return {"now": now, "since": since, "hours": hours, "step": step, "summary": dict(s),
                "endpoints": endpoints, "users": users, "ever": ever, "suspects": suspects, "timeline": timeline}
    finally:
        conn.close()


@router.get("/requests")
def requests(hours: float = Query(24, gt=0, le=access_log.KEEP_DAYS * 24),
             kinds: str = "read,write", user: str | None = None, ip: str | None = None,
             endpoint: str | None = None, limit: int = Query(200, ge=1, le=2000),
             _user: str = Depends(_allowed)):
    """The latest rows (one per request, or per minute for the same one
    repeated), newest first, filtered."""
    since = int(time.time()) - int(hours * 3600)
    where, args = ["last_ts >= ?"], [since]
    ks = [k for k in kinds.split(",") if k]
    if ks:
        where.append(f"kind IN ({','.join('?' * len(ks))})")
        args += ks
    for col, val in (("user", user), ("ip", ip), ("endpoint", endpoint)):
        if val is not None:
            where.append(f"{col} = ?")
            args.append(val)
    conn = access_log.connect()
    try:
        rows = conn.execute(
            f"SELECT last_ts, ip, user, inferred, host, method, path, status, endpoint, kind, n, bytes, rt_max, ua, claimed "
            f"FROM hits WHERE {' AND '.join(where)} ORDER BY last_ts DESC LIMIT ?", (*args, limit)).fetchall()
        return {"rows": [dict(r) for r in rows]}
    finally:
        conn.close()
