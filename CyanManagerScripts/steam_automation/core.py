#!/usr/bin/env python3
"""Steam automation, without a window: what window.py runs.

For each game folder of the configured libraries (a folder of game folders, e.g.
PANGEA/Pre-installed):
  1. look the game up on SteamGridDB; optionally rename the folder to the official name
  2. download cover / background / logo / icon into <game>/steam_covers
  3. ask the Steam store whether it is a VR game
  4. the game's .exe (chosen by hand when there are several) and an icon (from the exe,
     or chosen by hand)
  5. write <game>/custom_info.json
Then, into Steam (every game with a custom_info.json, as a non-Steam shortcut with its
artwork in Steam's grid folder; on Linux set to run with Proton), two ways:
  add_missing  only what Steam does not have yet: nothing is overwritten or deleted
  replace      Steam's non-Steam shortcuts and grid artwork rewritten from the games' files

custom_info.json keeps paths relative to its game folder ("steam_covers/cover.jpg"), so
the same drive works from Windows and Linux whatever its letter or mount point. Files
written by the old Windows scripts ("F:\\Games\\...\\cover.jpg") are still read.

The settings (window.py edits them) serve Windows and Linux alike:
  SETTINGS  next to this file, in the repository: what both systems share (workers, VR
            overrides, the libraries) and a "linux" / "windows" section each (the root,
            Steam's user folder, Proton). A library is a folder relative to the root
            ("Pre-installed"); each system has its own root (/run/media/<user>/PANGEA, F:\\).
  SECRETS   per machine, outside the repository: the SteamGridDB API key.
"""
from __future__ import annotations

import binascii
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath

import requests

IS_LINUX = sys.platform.startswith("linux")
OS_KEY = "linux" if IS_LINUX else "windows"
SETTINGS = Path(__file__).resolve().parent / "settings.json"
SECRETS = (Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") if IS_LINUX
           else Path(os.environ.get("APPDATA") or Path.home())) / "steam_automation" / "secrets.json"
SHARED = {
    "workers": 5,                   # titles processed at the same time
    "vr_overrides": {},             # game name -> VR or not, instead of asking the Steam store
    "libraries": [],                # {"folder": relative to the root, "change_folder_name": bool}
}
PER_OS = {
    "root": "",                     # where the libraries' folders are, on this system
    "steam_user_path": "",          # Steam's userdata/<id> folder; empty: the first one found
    "proton": "proton_experimental" if IS_LINUX else "",   # Linux: the compatibility tool of each shortcut
}
DEFAULTS = {**SHARED, **PER_OS, "api_key": ""}

API_BASE = "https://www.steamgriddb.com/api/v2"
STEAM_SEARCH = "https://store.steampowered.com/api/storesearch/"
STEAM_DETAILS = "https://store.steampowered.com/api/appdetails"
VR_CATEGORY_IDS = {31, 52, 53, 54}    # VR Support (old), Tracked Controller, VR Supported, VR Only (51 is Workshop now)
TIMEOUT = (10, 30)                  # connect, read: a slow server no longer holds a title forever
ASSETS = ("cover", "background", "logo", "icon")
ENDPOINT = {"cover": "grids", "background": "heroes", "logo": "logos", "icon": "icons"}
GRID_NAME = {"cover": "{}p", "background": "{}_hero", "logo": "{}_logo", "icon": "{}_icon"}
COVERS = "steam_covers"
INFO = "custom_info.json"
IMAGE_EXTS = (".png", ".jpg", ".jpeg")
ICON_EXTS = (".png", ".jpg", ".jpeg", ".ico", ".bmp", ".tga", ".webp", ".gif")
WIN_INVALID = r'\/:*?"<>|'
SEARCH_STRIP = re.compile(r'^(VR\s*[-:]\s*)', re.IGNORECASE)
EXE_IGNORE = re.compile(
    r'(unins|uninstall|setup|redist|vcredist|dxsetup|ue4prereq|'
    r'crashreport|crashhandler|unitycrashandler|easyanticheat|'
    r'battleye|bsod|dxwebsetup|directx)',
    re.IGNORECASE,
)

try:
    from icoextract import IconExtractor, NoIconsAvailableError
    HAVE_ICOEXTRACT = True
except ImportError:
    HAVE_ICOEXTRACT = False


class Cancelled(Exception):
    pass


# ─────────────────────────────────────────────────────────────────────────────
# Settings
# ─────────────────────────────────────────────────────────────────────────────

def _read_json(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def _write_json(p: Path, data: dict, private: bool = False) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=4, ensure_ascii=False) + "\n", encoding="utf-8")
    if private:
        os.chmod(tmp, 0o600)
    tmp.replace(p)


def load_settings() -> dict:
    """One flat dict: the shared settings, this system's, and the API key."""
    f = _read_json(SETTINGS)
    s = {**DEFAULTS, **{k: f[k] for k in SHARED if k in f}, **{k: v for k, v in f.get(OS_KEY, {}).items() if k in PER_OS}}
    s["api_key"] = _read_json(SECRETS).get("api_key", "")
    s["workers"] = max(1, min(16, int(s.get("workers") or 5)))
    return s


def save_settings(s: dict) -> None:
    f = _read_json(SETTINGS)          # the other system's section stays as it is
    f.update({k: s[k] for k in SHARED})
    f[OS_KEY] = {k: s[k] for k in PER_OS}
    _write_json(SETTINGS, {k: f[k] for k in (*SHARED, "linux", "windows") if k in f})
    _write_json(SECRETS, {**_read_json(SECRETS), "api_key": s.get("api_key", "")}, private=True)


# ─────────────────────────────────────────────────────────────────────────────
# Libraries: folders relative to this system's root
# ─────────────────────────────────────────────────────────────────────────────

def library_path(lib: dict, root: str) -> Path | None:
    """Where a library is on this system (None: no root set)."""
    if not root:
        return None
    return Path(root).joinpath(*re.split(r"[\\/]", lib.get("folder", "")))


def relative_to_root(folder: Path, root: str) -> str | None:
    """A folder picked by hand, as a library folder ("Pre-installed"); None if outside the root."""
    try:
        return Path(folder).resolve().relative_to(Path(root).resolve()).as_posix()
    except (ValueError, OSError):
        return None


def libraries(settings: dict) -> list[tuple[dict, Path | None]]:
    return [(lib, library_path(lib, settings.get("root", ""))) for lib in settings.get("libraries", [])]


# ─────────────────────────────────────────────────────────────────────────────
# HTTP
# ─────────────────────────────────────────────────────────────────────────────

def http_json(url: str, params: dict | None = None, headers: dict | None = None, check=None) -> dict:
    """GET as JSON, three tries (rate limit, server errors, timeouts)."""
    last: Exception | None = None
    for attempt in range(3):
        if check:
            check()
        try:
            r = requests.get(url, params=params, headers=headers, timeout=TIMEOUT)
            if r.status_code == 429 or r.status_code >= 500:
                raise requests.HTTPError(f"HTTP {r.status_code}")
            return r.json()
        except (requests.RequestException, ValueError) as e:
            last = e
            time.sleep(1 + 2 * attempt)
    raise RuntimeError(f"{url}: {last}")


def download(url: str, dest_stem: Path, check=None) -> Path:
    ext = Path(url.split("?")[0].split("/")[-1]).suffix.lower() or ".png"
    dest = dest_stem.with_suffix(ext)
    if dest.exists():
        return dest
    if check:
        check()
    tmp = dest.with_suffix(ext + ".part")
    with requests.get(url, stream=True, timeout=TIMEOUT) as r:
        r.raise_for_status()
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                if check:
                    check()
                f.write(chunk)
    tmp.replace(dest)
    return dest


# ─────────────────────────────────────────────────────────────────────────────
# SteamGridDB / Steam store
# ─────────────────────────────────────────────────────────────────────────────

def clean_search_term(name: str) -> str:
    return SEARCH_STRIP.sub("", name).strip()


def sanitize_name(name: str) -> str:
    for ch in WIN_INVALID:
        name = name.replace(ch, "")
    return name.strip()


def sgdb(path: str, api_key: str, params=None, check=None) -> dict:
    return http_json(API_BASE + path, params, {"Authorization": f"Bearer {api_key}"}, check)


def search_game(term: str, api_key: str, check=None) -> tuple[int | None, str | None]:
    data = sgdb(f"/search/autocomplete/{requests.utils.quote(clean_search_term(term))}", api_key, check=check)
    if data.get("success") and data.get("data"):
        g = data["data"][0]
        return g["id"], g["name"]
    return None, None


def best_url(kind: str, game_id: int, api_key: str, check=None) -> str | None:
    tries = [{"dimensions": "600x900"}, None] if kind == "cover" else [None]
    for params in tries:
        data = sgdb(f"/{ENDPOINT[kind]}/game/{game_id}", api_key, params, check)
        for item in data.get("data") or [] if data.get("success") else []:
            if item.get("url"):
                return item["url"]
    return None


def check_vr(name: str, overrides: dict, check=None) -> bool:
    if name in overrides:
        return bool(overrides[name])
    try:
        data = http_json(STEAM_SEARCH, {"term": clean_search_term(name), "l": "english", "cc": "US"}, check=check)
        items = data.get("items") or []
        if not items:
            return False
        norm = lambda t: re.sub(r"[^a-z0-9]", "", t.lower())
        exact = [i for i in items if norm(i.get("name", "")) == norm(clean_search_term(name))]
        appid = (exact or items)[0]["id"]          # "SUPERHOT" is not "SUPERHOT VR", listed first
        details = http_json(STEAM_DETAILS, {"appids": appid}, check=check).get(str(appid), {})
        if not details.get("success"):
            return False
        cats = details.get("data", {}).get("categories", [])
        return any(c.get("id") in VR_CATEGORY_IDS or re.search(r"\bVR\b", c.get("description", "")) for c in cats)
    except Cancelled:
        raise
    except Exception:
        return False


# ─────────────────────────────────────────────────────────────────────────────
# A game folder
# ─────────────────────────────────────────────────────────────────────────────

def find_local(covers: Path, stem: str, exts=IMAGE_EXTS) -> Path | None:
    for ext in exts:
        f = covers / f"{stem}{ext}"
        if f.exists():
            return f
    return None


def local_assets(covers: Path) -> dict[str, Path | None]:
    out = {k: find_local(covers, k) for k in ASSETS}
    out["icon"] = out["icon"] or find_local(covers, "icon", (".ico",) + ICON_EXTS)
    return out


def list_exes(folder: Path, check=None) -> list[Path]:
    found = []
    for root, dirs, files in os.walk(folder):
        if check:
            check()
        dirs[:] = [d for d in dirs if d != COVERS]
        found += [Path(root) / f for f in files if f.lower().endswith(".exe") and not EXE_IGNORE.search(f)]
    return sorted(found, key=lambda p: (len(p.relative_to(folder).parts), str(p).lower()))


def icon_candidates(folder: Path, check=None, limit: int = 15) -> list[Path]:
    covers = folder / COVERS
    out = [p for p in (find_local(covers, s) for s in ("cover", "background", "logo")) if p]
    images = []
    for root, dirs, files in os.walk(folder):
        if check:
            check()
        dirs[:] = [d for d in dirs if d != COVERS]
        images += [Path(root) / f for f in files if Path(f).suffix.lower() in ICON_EXTS]
    images.sort(key=lambda p: (len(p.relative_to(folder).parts), str(p).lower()))
    return out + images[:limit]


def extract_exe_icon(exe: Path, covers: Path) -> Path | None:
    if not HAVE_ICOEXTRACT or not exe:
        return None
    dest = covers / "icon.ico"
    if dest.exists():
        return dest
    try:
        IconExtractor(str(exe)).export_icon(str(dest))
        return dest
    except NoIconsAvailableError:
        return None
    except Exception:
        dest.unlink(missing_ok=True)
        return None


def set_icon_from(src: Path, covers: Path) -> Path:
    dest = covers / f"icon{src.suffix.lower()}"
    if not dest.exists() or dest.resolve() != src.resolve():
        shutil.copy2(src, dest)
    return dest


def resolve_stored(folder: Path, value: str | None) -> Path | None:
    """A path read from custom_info.json, as a path on this machine."""
    if not value:
        return None
    windows = "\\" in value or re.match(r"^[A-Za-z]:", value)
    if not windows:
        p = Path(value)
        return p if p.is_absolute() else folder / p
    if os.name == "nt" and Path(value).exists():
        return Path(value)
    parts = PureWindowsPath(value).parts       # written by the old scripts: F:\Games\Lib\Game\...
    for i in range(len(parts) - 1, -1, -1):
        if parts[i].lower() == folder.name.lower():
            return folder.joinpath(*parts[i + 1:])
    if COVERS in parts:                       # the folder was renamed since
        return folder.joinpath(*parts[parts.index(COVERS):])
    return None


def to_stored(folder: Path, p: Path | None) -> str | None:
    if p is None:
        return None
    try:
        return Path(p).relative_to(folder).as_posix()
    except ValueError:
        return str(p)


def read_info(folder: Path) -> dict | None:
    """custom_info.json with paths on this machine (or None if there is none)."""
    try:
        raw = json.loads((folder / INFO).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    info = {"name": raw.get("name") or folder.name, "vr": bool(raw.get("vr")),
            "exe": resolve_stored(folder, raw.get("exe")), "categories": raw.get("categories", [])}
    for k in ASSETS:
        info[k] = resolve_stored(folder, raw.get(k))
    return info


def write_info(folder: Path, name: str, vr: bool, exe: Path | None, assets: dict) -> None:
    info = {"name": name, "vr": vr}
    if exe:
        info["exe"] = to_stored(folder, exe)
    for k in ASSETS:
        if assets.get(k):
            info[k] = to_stored(folder, assets[k])
    tmp = folder / (INFO + ".tmp")
    tmp.write_text(json.dumps(info, indent=4, ensure_ascii=False), encoding="utf-8")
    tmp.replace(folder / INFO)


# ─────────────────────────────────────────────────────────────────────────────
# One title of the queue
# ─────────────────────────────────────────────────────────────────────────────

QUEUED, WORKING, NEED_EXE, NEED_ICON, DONE, ALREADY, NOT_FOUND, FAILED, SKIPPED = (
    "Queued", "Working", "Choose the exe", "Choose an icon", "Done", "Already done", "Not found", "Failed", "Skipped")
WAITING_FOR_USER = (NEED_EXE, NEED_ICON)
FINISHED = (DONE, ALREADY, NOT_FOUND, FAILED, SKIPPED)

_rename_lock = threading.Lock()


@dataclass
class Job:
    folder: Path
    library: Path
    rename: bool
    state: str = QUEUED
    step: str = ""                  # what a worker is doing now / why it ended
    name: str = ""                  # the official name, once found
    search_term: str = ""           # instead of the folder name
    assets: dict = field(default_factory=dict)
    vr: bool = False
    exes: list = field(default_factory=list)
    exe: Path | None = None
    icons: list = field(default_factory=list)
    log: list = field(default_factory=list)
    cancelled: bool = False
    phase: str = "fetch"            # the next thing a worker does: fetch, icon, write

    @property
    def title(self) -> str:
        return self.name or self.folder.name

    def say(self, text: str) -> None:
        self.step = text
        self.log.append(f"{time.strftime('%H:%M:%S')}  {text}")

    def check(self) -> None:
        if self.cancelled:
            raise Cancelled()


def fetch(job: Job, settings: dict, changed=lambda: None) -> None:
    """The slow part: SteamGridDB, the downloads, the Steam store, the list of exes.
    Leaves job.state at NEED_EXE, or job.phase at "icon" with job.exe set (or no exe)."""
    key = settings["api_key"].strip()
    if not key:
        raise RuntimeError("no SteamGridDB API key: set it in Settings")
    folder, chk = job.folder, job.check

    def say(t):
        job.say(t)
        changed()

    covers = folder / COVERS
    have = local_assets(covers) if covers.is_dir() else {k: None for k in ASSETS}
    if have["cover"] and have["background"]:
        say("Cover and background already there")
        job.assets = have
        missing = [k for k in ("logo", "icon") if not have[k]]
        if missing:
            say(f"Searching SteamGridDB for {', '.join(missing)}…")
            game_id, official = search_game(job.search_term or folder.name, key, chk)
            if game_id:
                for k in missing:
                    say(f"Downloading {k}…")
                    url = best_url(k, game_id, key, chk)
                    if url:
                        job.assets[k] = download(url, covers / k, chk)
        job.name = job.name or (read_info(folder) or {}).get("name") or folder.name
    else:
        term = job.search_term or folder.name
        say(f"Searching SteamGridDB for “{clean_search_term(term)}”…")
        game_id, official = search_game(term, key, chk)
        if not game_id:
            job.state = NOT_FOUND
            say(f"Not found on SteamGridDB as “{clean_search_term(term)}”")
            return
        job.name = official
        say(f"Found: {official} (id {game_id})")
        if job.rename:
            safe = sanitize_name(official)
            with _rename_lock:
                target = folder.parent / safe
                if folder.name != safe:
                    if target.exists() and target.resolve() != folder.resolve():
                        say(f"“{safe}” already exists: the folder keeps its name")
                    else:
                        folder.rename(target)
                        job.folder = folder = target
                        say(f"Renamed to “{safe}”")
        covers = folder / COVERS
        covers.mkdir(exist_ok=True)
        job.assets = {}
        for k in ASSETS:
            say(f"Downloading {k}…")
            url = best_url(k, game_id, key, chk)
            job.assets[k] = download(url, covers / k, chk) if url else None
            if not url:
                job.log.append(f"           no {k} on SteamGridDB")
        if not any(job.assets.values()):
            job.state = NOT_FOUND
            say("SteamGridDB has no artwork for it")
            return

    say("Asking the Steam store about VR…")
    job.vr = check_vr(job.name, settings.get("vr_overrides", {}), chk)
    say("Looking for the game's exe…")
    job.exes = list_exes(folder, chk)
    if len(job.exes) > 1:
        job.state = NEED_EXE
        say(f"{len(job.exes)} executables: choose one")
        return
    job.exe = job.exes[0] if job.exes else None
    if not job.exe:
        job.log.append("           no executable found")
    job.phase = "icon"


def find_icon(job: Job, changed=lambda: None) -> None:
    """After the exe is known: an icon from it, else the images to choose from (NEED_ICON)."""
    covers = job.folder / COVERS
    covers.mkdir(exist_ok=True)
    if not job.assets.get("icon") and job.exe:
        job.say("Taking the icon out of the exe…"); changed()
        job.assets["icon"] = extract_exe_icon(job.exe, covers)
    if not job.assets.get("icon"):
        job.say("No icon: looking for images to choose from…"); changed()
        job.icons = icon_candidates(job.folder, job.check)
        job.state = NEED_ICON
        job.say("Choose an icon")
        return
    job.phase = "write"


def folder_icon(folder: Path, icon: Path | None) -> str:
    """The game's icon as its folder's icon (Dolphin and Explorer), through CyanManager's
    Folder Icon, as its window's "Choose from system" would. Returns what happened."""
    if not icon or not Path(icon).exists():
        return "no icon to give the folder"
    try:
        from cyanmanager.platform.common.folder_icon import apply_icon
    except ImportError:
        return "folder icon not set: CyanManager's Folder Icon not found"
    try:
        target = apply_icon(folder, Path(icon))
    except Exception as e:
        return f"folder icon not set: {e}"
    return f"folder icon set ({target})"


def finish(job: Job) -> None:
    write_info(job.folder, job.title, job.vr, job.exe, job.assets)
    job.state = DONE
    got = [k for k in ASSETS if job.assets.get(k)]
    job.say(f"custom_info.json written · VR {'yes' if job.vr else 'no'} · {', '.join(got) or 'no artwork'}"
            f" · {folder_icon(job.folder, job.assets.get('icon'))}")


def scan(settings: dict) -> list[Job]:
    """Every game folder of the libraries, as jobs (ALREADY when it has a custom_info.json)."""
    jobs = []
    for lib, base in libraries(settings):
        rename = bool(lib.get("change_folder_name", False))
        if base is None:
            j = Job(Path(lib.get("folder") or "?"), Path(lib.get("folder") or "?"), rename, state=FAILED)
            j.say("No root set for this system: Settings → This PC only")
            jobs.append(j)
            continue
        try:
            folders = sorted((f for f in base.iterdir() if f.is_dir()), key=lambda p: p.name.lower())
        except OSError as e:
            j = Job(base, base, rename, state=FAILED)
            j.say(f"Library not readable: {e}")
            jobs.append(j)
            continue
        for f in folders:
            j = Job(f, base, rename)
            try:
                os.listdir(f)           # a damaged folder (NTFS index) says so here, not later
                info = read_info(f)
            except (OSError, ValueError) as e:
                j.state = FAILED
                j.say(f"Not readable: {e}")
                jobs.append(j)
                continue
            if info:
                j.state, j.name = ALREADY, info["name"]
                j.assets = {k: info[k] for k in ASSETS}
                j.exe, j.vr = info["exe"], info["vr"]
                j.say("custom_info.json already there")
            jobs.append(j)
    return jobs


# ─────────────────────────────────────────────────────────────────────────────
# Steam
# ─────────────────────────────────────────────────────────────────────────────

def steam_root() -> Path | None:
    cands = ([Path.home() / ".local/share/Steam", Path.home() / ".steam/steam"] if IS_LINUX else
             [Path("C:/Program Files (x86)/Steam"), Path("C:/Program Files/Steam")])
    return next((c for c in cands if (c / "userdata").is_dir()), None)


def steam_user_dir(settings: dict) -> Path:
    p = str(settings.get("steam_user_path") or "").strip()
    if p:
        d = Path(p)
        if not d.is_dir():
            raise FileNotFoundError(f"Steam user folder not found: {d}")
        return d
    root = steam_root()
    if root is None:
        raise FileNotFoundError("Steam not found")
    users = sorted(d for d in (root / "userdata").iterdir() if d.is_dir() and d.name.isdigit() and d.name != "0")
    if not users:
        raise FileNotFoundError(f"no Steam user in {root / 'userdata'}")
    return users[0]


def steam_running() -> bool:
    """Steam's client is running (a zombie "steam", e.g. an ended `steam -shutdown` not yet
    collected, is not)."""
    import psutil
    names = {"steam", "steam.exe"}
    for p in psutil.process_iter(["name", "status"]):
        if (p.info["name"] or "").lower() in names and p.info["status"] != psutil.STATUS_ZOMBIE:
            return True
    return False


def stop_steam(timeout: float = 90, say=lambda _t: None) -> bool:
    cmd = ["steam", "-shutdown"] if IS_LINUX else [str((steam_root() or Path("C:/Program Files (x86)/Steam")) / "steam.exe"), "-shutdown"]
    asker = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    end = time.monotonic() + timeout
    try:
        while time.monotonic() < end:
            time.sleep(1)
            asker.poll()                # collected: no zombie "steam" left behind
            if not steam_running():
                time.sleep(2)           # it writes its config on the way out
                say("Steam is closed")
                return True
        return False
    finally:
        if asker.poll() is None:
            asker.kill()
            asker.wait()


def start_steam() -> None:
    """Through CyanManager when it runs (Steam is one of its applications), else directly."""
    try:
        r = requests.post("http://127.0.0.1:8765/api/applications/Steam/start", timeout=10)
        if r.ok:
            return
    except requests.RequestException:
        pass
    cmd = ["steam"] if IS_LINUX else [str((steam_root() or Path("C:/Program Files (x86)/Steam")) / "steam.exe")]
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def app_id(exe_quoted: str, name: str) -> int:
    """The unsigned 32-bit id Steam gives a non-Steam shortcut."""
    return (binascii.crc32((exe_quoted + name).encode("utf-8")) | 0x80000000) & 0xFFFFFFFF


def collect_games(settings: dict) -> list[tuple[Path, dict]]:
    out = []
    for _lib, base in libraries(settings):
        if base is None:
            continue
        try:
            folders = sorted(f for f in base.iterdir() if f.is_dir())
        except OSError:
            continue
        for f in folders:
            try:
                info = read_info(f)
            except (OSError, ValueError):
                continue
            if info:
                out.append((f, info))
    return out


def set_proton(ids: list[int], tool: str, say) -> None:
    import vdf
    root = steam_root()
    cfg = root / "config" / "config.vdf" if root else None
    if not cfg or not cfg.exists():
        say("Steam's config.vdf not found: set Proton for the games by hand")
        return
    data = vdf.load(open(cfg, encoding="utf-8"), mapper=vdf.VDFDict)
    steam = data["InstallConfigStore"]["Software"]["Valve"]["Steam"]
    if "CompatToolMapping" not in steam:
        steam["CompatToolMapping"] = vdf.VDFDict()
    mapping = steam["CompatToolMapping"]
    for i in ids:
        k = str(i)
        if k in mapping:
            del mapping[k]
        mapping[k] = {"name": tool, "config": "", "priority": "250"}
    shutil.copy2(cfg, cfg.with_name("config.vdf.bak-steam-automation"))
    tmp = cfg.with_suffix(".tmp")
    tmp.write_text(vdf.dumps(data, pretty=True), encoding="utf-8")
    tmp.replace(cfg)
    say(f"Proton ({tool}) set for {len(ids)} shortcut(s)")


def _entry(name: str, exe: Path, info: dict) -> tuple[int, dict]:
    exe_quoted = f'"{exe}"'
    uid = app_id(exe_quoted, name)
    icon = info.get("icon") or info.get("logo")
    return uid, {
        "appid": uid - 0x100000000 if uid > 0x7FFFFFFF else uid,
        "AppName": name, "Exe": exe_quoted, "StartDir": f'"{Path(exe).parent}"',
        "icon": str(icon) if icon else "", "ShortcutPath": "", "LaunchOptions": "",
        "IsHidden": 0, "AllowDesktopConfig": 1, "AllowOverlay": 1, "OpenVR": int(info["vr"]),
        "Devkit": 0, "DevkitGameID": "", "LastPlayTime": 0,
        "tags": {str(i): c for i, c in enumerate(info.get("categories", []))},
    }


def _to_steam(settings: dict, replace: bool, say=print) -> tuple[int, int]:
    """Steam must be closed. Returns (shortcuts written, artwork files copied)."""
    import vdf
    user = steam_user_dir(settings)
    shortcuts_path = user / "config" / "shortcuts.vdf"
    grid = user / "config" / "grid"
    grid.mkdir(parents=True, exist_ok=True)
    say(f"Steam user {user.name}")

    games = collect_games(settings)
    say(f"{len(games)} game(s) with a custom_info.json")
    if shortcuts_path.exists():
        shutil.copy2(shortcuts_path, shortcuts_path.with_name("shortcuts.vdf.bak-steam-automation"))
    if replace:
        n = 0
        for f in grid.iterdir():
            if f.is_file():
                f.unlink(); n += 1
        say(f"Replacing: shortcuts.vdf and the grid folder ({n} file(s)) rewritten")
        data = {"shortcuts": {}}
    else:
        data = vdf.binary_load(open(shortcuts_path, "rb")) if shortcuts_path.exists() else {"shortcuts": {}}
    shortcuts = data.setdefault("shortcuts", {})
    have = {(v.get("Exe"), v.get("AppName")) for v in shortcuts.values()}

    written = copied = 0
    new_ids = []
    for folder, info in games:
        name, exe = info["name"], info["exe"]
        if not exe or not Path(exe).exists():
            say(f"[{name}] {'no exe' if not exe else f'exe not found ({exe})'}: skipped")
            continue
        uid, entry = _entry(name, exe, info)
        what = []
        if (entry["Exe"], name) not in have:
            key = str(max((int(k) for k in shortcuts if str(k).isdigit()), default=-1) + 1)
            shortcuts[key] = entry
            have.add((entry["Exe"], name))
            new_ids.append(uid)
            written += 1
            what.append("shortcut")
        for k in ASSETS:
            src = info.get(k)
            if not src or not Path(src).exists():
                continue
            stem = GRID_NAME[k].format(uid)
            if not replace and any(grid.glob(stem + ".*")):
                continue
            shutil.copy2(src, grid / f"{stem}{Path(src).suffix.lower()}")
            copied += 1
            what.append(k)
        if what:
            say(f"[{name}] {', '.join(what)}")

    if written or replace:
        with open(shortcuts_path, "wb") as f:
            vdf.binary_dump(data, f)
    say(f"{written} shortcut(s) {'written' if replace else 'added'}, {copied} artwork file(s) copied")
    if IS_LINUX and new_ids and settings.get("proton"):
        set_proton(new_ids, settings["proton"], say)
    return written, copied


def add_missing(settings: dict, say=print) -> tuple[int, int]:
    """Only what Steam does not have: shortcuts not there yet, grid artwork not there yet."""
    return _to_steam(settings, False, say)


def replace(settings: dict, say=print) -> tuple[int, int]:
    """Steam's non-Steam shortcuts and every file of its grid folder, rewritten from the games."""
    return _to_steam(settings, True, say)
