"""Who may open their own folder of Documents as a WebDAV drive (EARTH.md,
"WebDAV").

nginx asks GET /api/earth/auth before every request to /earth/
(auth_request), passing on the client's `Authorization: Basic` header. The
login is a CyanHouse one: the user's password (passwords.json), or their
token as the Android app sends it. Whoever may see Documents in the Media
panel gets in.

Each user sees only their own folder, Documents/<user> -- the same one the
panel shows them (folder_access.PRIVATE), on Earth's share at
Documents/<user>. The answer carries, for
rclone, `<user>:<secret>` as the Basic header nginx sends on in place of the
client's (rclone_auth); rclone's auth proxy (docker/earth-dav/auth_proxy.sh)
takes the folder from the name, and the secret shows nginx sent it.

A WebDAV client sends the password with every request, hundreds a minute
while syncing, and a password check is 600 000 rounds of PBKDF2 (~0.3 s).
So a password that matched is remembered for CACHE_SECONDS, in memory only,
by a salted digest of user and password -- and only for as long as the
stored hash is the one it matched: a changed or removed password is asked
of the slow check again at once. Wrong passwords go through
token_for_password, and count towards its lockout like any other.
"""
import base64
import hashlib
import hmac
import secrets
import threading
import time

from fastapi import HTTPException, status

from api import auth
from api.config import EARTH_DAV_SECRET_FILE
from api.services import folder_access, quota

CACHE_SECONDS = 10 * 60

_salt = secrets.token_bytes(16)   # new at every start: the cache is never written anywhere
_cache: dict[bytes, tuple[str, float]] = {}   # digest -> (stored hash it matched, expiry)
_lock = threading.Lock()


def may_use(user: str) -> bool:
    return auth.may_see_media(user, folder_access.PRIVATE)


def _credentials(header: str) -> tuple[str, str] | None:
    if header[:6].lower() != "basic ":
        return None
    try:
        user, sep, secret = base64.b64decode(header[6:].strip()).decode("utf-8").partition(":")
    except Exception:
        return None
    return (user, secret) if sep and user and secret else None


def _token_matches(user: str, secret: str) -> bool:
    token = (auth.USERS.get(user) or {}).get("token")
    return bool(token) and secrets.compare_digest(token.encode("utf-8"), secret.encode("utf-8"))


def _password_matches(user: str, secret: str) -> bool:
    """The slow check, unless this very password matched lately. Raises the
    429 of token_for_password's lockout."""
    stored = auth._read_passwords().get(user)
    if not stored:
        return False
    key = hmac.new(_salt, f"{user}\0{secret}".encode("utf-8"), hashlib.sha256).digest()
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and hit[0] == stored and hit[1] > now:
            return True
    try:
        auth.token_for_password(user, secret)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
            raise
        return False
    with _lock:
        for k in [k for k, (_, exp) in _cache.items() if exp <= now]:
            del _cache[k]
        _cache[key] = (stored, now + CACHE_SECONDS)
    return True


def _secret() -> str:
    """The key shared with rclone's auth proxy, made the first time.
    Readable by the container's user (claudio, as the API), nobody else."""
    try:
        secret = EARTH_DAV_SECRET_FILE.read_text("ascii").strip()
        if secret:
            return secret
    except FileNotFoundError:
        pass
    with _lock:
        EARTH_DAV_SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = EARTH_DAV_SECRET_FILE.with_suffix(".tmp")
        tmp.write_text(secrets.token_hex(32), "ascii")
        tmp.chmod(0o600)
        tmp.replace(EARTH_DAV_SECRET_FILE)
        return EARTH_DAV_SECRET_FILE.read_text("ascii").strip()


def rclone_auth(user: str) -> str:
    """The Basic header nginx sends rclone for `user`, checked already."""
    cred = f"{user}:{_secret()}".encode("utf-8")
    return "Basic " + base64.b64encode(cred).decode("ascii")


# rclone, behind nginx (docker-compose.yml, earth-dav): where the API puts
# a PROPFIND it has taken from the drive (main.py, earth_propfind).
RCLONE_URL = "http://127.0.0.1:8095"
_QUOTA = ("{DAV:}quota-available-bytes", "{DAV:}quota-used-bytes")


def with_quota(xml: bytes, available: int, used: int) -> bytes:
    """rclone's PROPFIND answer with each folder's quota-available-bytes
    and quota-used-bytes (RFC 4331) filled in, where the client asked for
    them: rclone answers them 404, so a drive showed no free space at all.
    Every folder of the drive is the user's own, so each gets the user's
    room in Documents. Files keep rclone's answer."""
    import xml.etree.ElementTree as ET
    ET.register_namespace("D", "DAV:")
    root = ET.fromstring(xml)
    value = {_QUOTA[0]: str(max(0, available)), _QUOTA[1]: str(max(0, used))}
    for resp in root.findall("{DAV:}response"):
        if not (resp.findtext("{DAV:}href") or "").endswith("/"):
            continue
        asked, ok = [], None
        for ps in resp.findall("{DAV:}propstat"):
            prop = ps.find("{DAV:}prop")
            if prop is None:
                continue
            if " 200 " in (ps.findtext("{DAV:}status") or ""):
                ok = prop
                continue
            for el in [e for e in prop if e.tag in _QUOTA]:
                prop.remove(el)
                asked.append(el.tag)
            if len(prop) == 0:
                resp.remove(ps)
        if not asked:
            continue
        if ok is None:
            ps = ET.Element("{DAV:}propstat")
            ok = ET.SubElement(ps, "{DAV:}prop")
            ET.SubElement(ps, "{DAV:}status").text = "HTTP/1.1 200 OK"
            resp.insert(1, ps)
        for tag in asked:
            ET.SubElement(ok, tag).text = value[tag]
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def check(header: str) -> str:
    """The user signing in with `header`, if they may open the drive.
    401 for a missing or wrong login, 403 for a user without Documents or
    locked out after too many wrong passwords. Their folder is made if it
    is not there yet."""
    creds = _credentials(header)
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "sign in")
    user, secret = creds
    try:
        ok = _token_matches(user, secret) or _password_matches(user, secret)
    except HTTPException:
        # Locked out. nginx passes on only a 401 or a 403 of its auth
        # request (anything else becomes a 500), and a 401 would have the
        # client ask for the password again, which only renews the lockout.
        raise HTTPException(status.HTTP_403_FORBIDDEN, "too many wrong passwords, try again later")
    if not ok:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "bad username or password")
    if not may_use(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "not permitted to see Documents")
    folder_access.ensure_home(user)
    return user


def _rel(user: str, url: str) -> str | None:
    """A path of the drive (/earth/..., or a full URL to it) as a path of
    Documents: <user>/...; None for anything else."""
    from urllib.parse import unquote, urlsplit
    path = urlsplit(url).path if "://" in url else url.split("?", 1)[0]
    if not path.startswith("/earth/") and path != "/earth":
        return None
    rel = unquote(path[len("/earth"):]).strip("/")
    return f"{user}/{rel}" if rel else user


def room(user: str, method: str, path: str, length: str, destination: str) -> None:
    """Whether a write on the drive fits in the user's Documents: a PUT of
    `length` bytes (in place of the file it overwrites), a COPY of what
    `path` names to `destination`. QuotaError when it does not. Anything
    else changes nothing it is counted by."""
    method = method.upper()
    if method == "PUT":
        rel = _rel(user, path)
        if rel is None:
            return
        size = int(length) if length.isdigit() else 0
        old = folder_access.LIBRARIES[folder_access.PRIVATE] / rel
        replacing = quota.tree_size(old) if old.is_file() else 0
        folder, _, name = rel.rpartition("/")
        quota.check(user, folder_access.PRIVATE, folder, size, name=name, replacing=replacing, charge=user)
    elif method == "COPY":
        src, dst = _rel(user, path), _rel(user, destination)
        if src is None or dst is None:
            return
        size = quota.tree_size(folder_access.LIBRARIES[folder_access.PRIVATE] / src)
        old = folder_access.LIBRARIES[folder_access.PRIVATE] / dst
        replacing = quota.tree_size(old) if old.exists() else 0
        folder, _, name = dst.rpartition("/")
        quota.check(user, folder_access.PRIVATE, folder, size, name=name, replacing=replacing, charge=user)
