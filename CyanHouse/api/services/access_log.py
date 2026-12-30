"""Who is using the server: nginx's access log (docker/logs/nginx/access.log,
every request to every name it serves, and the unknown ones it drops) read
into access.db (the last KEEP_DAYS), for the monitor dashboard at the site's root (/api/monitor,
api/routers/monitor.py).

Read as it grows, by a thread: the bytes after the last offset, every few
seconds; a rotated or truncated file is read again from its start. A first
run reads back KEEP_DAYS.

The same request from the same place in the same minute (a poller asking
every second, a page's many assets) is one row, `n` times: hits holds
minute, address, user, name asked for (host), method, path (without its
query, which may carry secrets -- kept only for unknown names, where it
shows what scanners try), status, how many, bytes, the slowest time, the
last user agent and when last.

Who: the log's user field -- the Basic-auth user nginx saw (not on a 401:
then it is only a name someone tried, kept as `claimed`), or (since the
API sends it back, X-Cyan-User, which nginx logs and hides) the user the
API signed in by cookie. A request with no user from the same address and
user agent as a known one within INFER_SECONDS counts as that user's,
marked `inferred` (Lansi, Bullet, Open WebUI and static files, which the API never
sees).

seen_users / seen_ips keep the last access for good, past KEEP_DAYS.
"""
import os
import re
import sqlite3
import threading
import time
from pathlib import Path

from api.config import API_DATA_DIR, PROJECT_DIR

ACCESS_LOG = Path(os.environ.get("ACCESS_LOG", PROJECT_DIR / "docker" / "logs" / "nginx" / "access.log"))
ACCESS_DB = Path(os.environ.get("ACCESS_DB", API_DATA_DIR / "access.db"))
KEEP_DAYS = 60
INFER_SECONDS = 2 * 3600
POLL_SECONDS = 5

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS hits (
    minute   INTEGER NOT NULL,          -- epoch seconds, whole minute (UTC)
    ip       TEXT NOT NULL,
    user     TEXT NOT NULL DEFAULT '',  -- '' unknown
    inferred INTEGER NOT NULL DEFAULT 0,
    host     TEXT NOT NULL,             -- '-': no name (dropped)
    method   TEXT NOT NULL,
    path     TEXT NOT NULL,
    status   INTEGER NOT NULL,
    endpoint TEXT NOT NULL,             -- see endpoint_of
    kind     TEXT NOT NULL,             -- see kind_of
    n        INTEGER NOT NULL,
    bytes    INTEGER NOT NULL,
    rt_max   REAL NOT NULL,
    ua       TEXT NOT NULL,
    last_ts  INTEGER NOT NULL,
    claimed  TEXT NOT NULL DEFAULT ''   -- a name sent with credentials that failed (401)
);
CREATE UNIQUE INDEX IF NOT EXISTS hits_key ON hits(minute, ip, user, host, method, path, status);
CREATE INDEX IF NOT EXISTS hits_by_time ON hits(last_ts);
CREATE INDEX IF NOT EXISTS hits_by_user ON hits(user, last_ts);
CREATE INDEX IF NOT EXISTS hits_by_ip ON hits(ip, last_ts);
CREATE TABLE IF NOT EXISTS seen_users (
    user TEXT PRIMARY KEY, first_ts INTEGER, last_ts INTEGER, last_ip TEXT, last_host TEXT,
    last_method TEXT, last_path TEXT, last_endpoint TEXT, total INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS seen_ips (
    ip TEXT PRIMARY KEY, first_ts INTEGER, last_ts INTEGER, last_host TEXT, last_path TEXT,
    last_status INTEGER, last_user TEXT, total INTEGER NOT NULL DEFAULT 0
);
"""

# $remote_addr - $remote_user [$time_local] "$request" $status $bytes "$referer" "$ua" $ssl_server_name $request_time [$upstream_http_x_cyan_user]
_LINE = re.compile(r'^(\S+) - (\S+) \[([^\]]+)\] "((?:[^"\\]|\\.)*)" (\d{3}) (\d+) "(?:[^"\\]|\\.)*" "((?:[^"\\]|\\.)*)" (\S+) (\S+)(?: (\S+))?')
_MONTHS = {m: i for i, m in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), 1)}
_STATIC = re.compile(r"(/assets/|\.(?:js|mjs|css|map|png|jpe?g|gif|svg|ico|webp|avif|woff2?|ttf|webmanifest)$)", re.I)
# Asked over and over by open pages and apps: not something someone did. The
# signed-in users' ones nginx doesn't even log (docker/nginx.conf.template, $cyan_poll).
POLLS = {"/api/version", "/api/system/stats", "/api/monitor", "/api/monitor/requests", "/api/me", "/api/phone-sync", "/api/controls/info", "/api/prep/jobs",
         "/api/music/auto", "/api/qbt/api/v2/sync/maindata", "/api/pyload/json/links", "/api/pyload/json/status"}
READS = {"GET", "HEAD", "OPTIONS", "PROPFIND"}

ENDPOINTS = {
    "ui": "CyanHouse UI", "api": "CyanHouse API", "lansi": "Lansi", "bullet": "Bullet", "earth": "Earth (WebDAV)",
    "webui": "Open WebUI", "site": "Site root", "unknown": "Unknown names",
}


def _epoch(t: str) -> int:
    # 16/Dec/2026:21:03:58 +0000 -- much faster than strptime, a million times over.
    import calendar
    day, mon, year = int(t[0:2]), _MONTHS[t[3:6]], int(t[7:11])
    hh, mm, ss = int(t[12:14]), int(t[15:17]), int(t[18:20])
    sign = -1 if t[21] == "-" else 1
    off = sign * (int(t[22:24]) * 3600 + int(t[24:26]) * 60)
    return calendar.timegm((year, mon, day, hh, mm, ss, 0, 0, 0)) - off


def endpoint_of(host: str, path: str, status: int) -> str:
    if host == "-" or status == 444:
        return "unknown"
    if host.startswith("webui."):
        return "webui"
    if path.startswith("/lansi"):
        return "lansi"
    if path.startswith("/bullet"):
        return "bullet"
    if path.startswith(("/earth", "/_earth", "/api/earth")):
        return "earth"
    if path.startswith("/ui"):
        return "ui"
    if path.startswith("/api/"):
        return "api"
    return "site"


def kind_of(endpoint: str, user: str, method: str, path: str, status: int, claimed: str = "") -> str:
    """poke: an unknown name; probe: no one known, asking for what isn't
    there or isn't theirs, or credentials that failed; static, poll, write
    (anything but a read), read."""
    if endpoint == "unknown":
        return "poke"
    if claimed and status in (400, 401, 403):
        return "probe"
    if not user and (status in (400, 404, 405) or (status in (401, 403) and endpoint == "site")):
        return "probe"
    if _STATIC.search(path):
        return "static"
    if path in POLLS:
        return "poll"
    if method not in READS:
        return "write"
    return "read"


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(ACCESS_DB, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def connect() -> sqlite3.Connection:
    """For readers (the router): close it when done."""
    return _connect()


class _Reader:
    def __init__(self):
        self.recent: dict[tuple[str, str], tuple[str, int]] = {}  # (ip, ua) -> (user, ts)

    def parse(self, line: str):
        m = _LINE.match(line)
        if not m:
            return None
        ip, ruser, t, req, status, size, ua, host, rt, xuser = m.groups()
        try:
            ts = _epoch(t)
        except (KeyError, ValueError, IndexError):
            return None
        status = int(status)
        parts = req.split(" ")
        if len(parts) == 3 and parts[0].isalpha():
            method, target = parts[0][:10], parts[1]
        else:
            method, target = "", req
        claimed = ""
        endpoint = endpoint_of(host, target, status)
        if xuser and xuser != "-":
            user = xuser
        elif ruser != "-" and endpoint in ("api", "earth") and status not in (400, 401):
            # Only the API (and Earth, which asks the API) checks Basic credentials:
            # elsewhere the name is just what the client sent.
            user = ruser
        else:
            user, claimed = "", ("" if ruser == "-" else ruser[:64])
        path = target if endpoint == "unknown" else target.split("?", 1)[0]
        path = path[:300]
        inferred = 0
        key = (ip, ua)
        if user:
            self.recent[key] = (user, ts)
        elif endpoint != "unknown":
            known = self.recent.get(key)
            if known and ts - known[1] <= INFER_SECONDS:
                user, inferred = known[0], 1
        try:
            rtf = float(rt)
        except ValueError:
            rtf = 0.0
        return (ts, ip, user, inferred, host, method, path, status, endpoint,
                kind_of(endpoint, "" if inferred else user, method, path, status, claimed), int(size), rtf, ua[:300],
                claimed)


def _flush(conn: sqlite3.Connection, rows: list[tuple]) -> None:
    groups: dict[tuple, list] = {}
    users: dict[str, list] = {}
    ips: dict[str, list] = {}
    for (ts, ip, user, inferred, host, method, path, status, endpoint, kind, size, rt, ua, claimed) in rows:
        k = (ts // 60 * 60, ip, user, host, method, path, status)
        g = groups.get(k)
        if g is None:
            groups[k] = [inferred, endpoint, kind, 1, size, rt, ua, ts, claimed]
        else:
            g[3] += 1; g[4] += size; g[5] = max(g[5], rt); g[6] = ua; g[7] = max(g[7], ts); g[8] = claimed or g[8]
        if user and not inferred:
            u = users.get(user)
            if u is None:
                users[user] = [ts, ts, ip, host, method, path, endpoint, 1]
            else:
                u[1] = ts; u[2] = ip; u[3] = host; u[4] = method; u[5] = path; u[6] = endpoint; u[7] += 1
        i = ips.get(ip)
        if i is None:
            ips[ip] = [ts, ts, host, path, status, user, 1]
        else:
            i[1] = ts; i[2] = host; i[3] = path; i[4] = status; i[5] = user or i[5]; i[6] += 1
    conn.executemany(
        "INSERT INTO hits(minute, ip, user, host, method, path, status, inferred, endpoint, kind, n, bytes, rt_max, ua, last_ts, claimed) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(minute, ip, user, host, method, path, status) DO UPDATE SET n = n + excluded.n, "
        "bytes = bytes + excluded.bytes, rt_max = MAX(rt_max, excluded.rt_max), ua = excluded.ua, "
        "last_ts = MAX(last_ts, excluded.last_ts), claimed = COALESCE(NULLIF(excluded.claimed, ''), claimed)",
        [(*k, *v) for k, v in groups.items()])
    conn.executemany(
        "INSERT INTO seen_users(user, first_ts, last_ts, last_ip, last_host, last_method, last_path, last_endpoint, total) "
        "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(user) DO UPDATE SET "
        "first_ts = MIN(first_ts, excluded.first_ts), last_ts = excluded.last_ts, last_ip = excluded.last_ip, "
        "last_host = excluded.last_host, last_method = excluded.last_method, last_path = excluded.last_path, "
        "last_endpoint = excluded.last_endpoint, total = total + excluded.total WHERE excluded.last_ts >= last_ts",
        [(u, *v) for u, v in users.items()])
    conn.executemany(
        "INSERT INTO seen_ips(ip, first_ts, last_ts, last_host, last_path, last_status, last_user, total) "
        "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(ip) DO UPDATE SET "
        "first_ts = MIN(first_ts, excluded.first_ts), last_ts = excluded.last_ts, last_host = excluded.last_host, "
        "last_path = excluded.last_path, last_status = excluded.last_status, "
        "last_user = COALESCE(NULLIF(excluded.last_user, ''), last_user), total = total + excluded.total "
        "WHERE excluded.last_ts >= last_ts",
        [(ip, *v) for ip, v in ips.items()])


def _meta(conn, key: str, default: str = "") -> str:
    r = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return r[0] if r else default


def _set_meta(conn, key: str, value) -> None:
    conn.execute("INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (key, str(value)))


def _read_from(conn, reader: _Reader, path: Path, inode: int, offset: int, floor: int) -> int:
    """Reads `path` from `offset` to its last whole line, keeping where it
    got to (inode, offset); how many lines."""
    done = 0
    with open(path, "rb") as fh:
        fh.seek(offset)
        while True:
            chunk = fh.readlines(8 << 20)
            if not chunk:
                break
            if not chunk[-1].endswith(b"\n"):
                # A line still being written: next time.
                fh.seek(-len(chunk[-1]), 1)
                chunk.pop()
                if not chunk:
                    break
            rows = []
            for raw in chunk:
                r = reader.parse(raw.decode("utf-8", "replace").rstrip("\n"))
                if r and r[0] >= floor:
                    rows.append(r)
            if rows:
                _flush(conn, rows)
            done += len(chunk)
            _set_meta(conn, "inode", inode)
            _set_meta(conn, "offset", fh.tell())
            conn.commit()
    return done


def read_new(reader: _Reader) -> int:
    """Reads what the log gained since last time; how many lines. The day's
    archiving (scripts/archive_nginx_log.sh) moves the log to
    access.log.rotating and waits a while before taking it apart: what was
    left of it is read from there first, then the new log from its start."""
    try:
        st = ACCESS_LOG.stat()
    except OSError:
        return 0
    conn = _connect()
    try:
        inode, offset = _meta(conn, "inode"), int(_meta(conn, "offset", "0") or 0)
        floor = int(time.time()) - KEEP_DAYS * 86400 if not inode else 0
        done = 0
        if inode and inode != str(st.st_ino):
            moved = ACCESS_LOG.with_name(ACCESS_LOG.name + ".rotating")
            try:
                if str(moved.stat().st_ino) == inode:
                    done += _read_from(conn, reader, moved, int(inode), offset, floor)
            except OSError:
                pass
            offset = 0
        elif st.st_size < offset:
            offset = 0  # truncated
        if st.st_size > offset:
            done += _read_from(conn, reader, ACCESS_LOG, st.st_ino, offset, floor)
        return done
    finally:
        conn.close()


def prune() -> None:
    conn = _connect()
    try:
        conn.execute("DELETE FROM hits WHERE last_ts < ?", (int(time.time()) - KEEP_DAYS * 86400,))
        conn.commit()
    finally:
        conn.close()


_started = False


def init() -> None:
    ACCESS_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = _connect()
    try:
        conn.executescript(_SCHEMA)
        if "claimed" not in {r["name"] for r in conn.execute("PRAGMA table_info(hits)")}:
            conn.execute("ALTER TABLE hits ADD COLUMN claimed TEXT NOT NULL DEFAULT ''")
        conn.commit()
    finally:
        conn.close()


def start() -> None:
    """The reading thread, once."""
    global _started
    if _started:
        return
    _started = True
    init()

    def loop():
        reader = _Reader()
        last_prune = 0.0
        while True:
            try:
                read_new(reader)
                if time.time() - last_prune > 3600:
                    prune()
                    last_prune = time.time()
            except Exception as e:  # noqa: BLE001 -- keep reading; say why
                print(f"[access_log] {e!r}", flush=True)
            time.sleep(POLL_SECONDS)

    threading.Thread(target=loop, name="access-log", daemon=True).start()
