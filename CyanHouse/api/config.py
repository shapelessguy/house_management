"""Paths and settings for the API. Importing this also puts the project root on
sys.path so the top-level packages (`api`, `forecast`, `utilities`, `variables`)
resolve no matter where uvicorn is launched from, and loads the three
git-ignored files at the top level: config.json (ports, hosts, folders, the
staging areas), secrets.json (API keys and tokens) and users.json (who may
sign in, and what they see -- top level unless config.json's USERS_FILE puts
it elsewhere). Nothing here depends on what the project folder
or its parent are named."""
import json
import os
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent     # the folder holding api/, forecast/, ...
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))


# Which keys this loader put into the environment last time it ran. An env
# var it planted itself is not "the environment" -- it is a stale copy of
# these very files, and treating it as an override is what makes editing
# config.json appear to do nothing: `python -m api` runs uvicorn with
# reload=True, the parent process loads this module (for API_PORT), and every
# reloaded child inherits the parent's environment. With a plain setdefault
# the child then keeps whatever the file said when the *service* started,
# for as long as the service runs.
_PLANTED = "CYANHOUSE_SECRET_ENV"


def _load_settings(*paths: Path) -> dict:
    """Every top-level scalar of each file becomes an environment variable --
    see config.json.example and secrets.json.example. One pass over all of
    them, since the record of what was planted is one variable. A real environment variable still wins, same as the
    old .env loader; one this loader planted on an earlier start does not,
    because that is just an older copy of the file being read now.

    Objects and lists are skipped: an env var is a string, and `str()` of a
    dict is not something anything can read back. They stay in the returned
    data for whoever wants them -- "staging" for the movie prep workflow -- which is also why the skip is by *type*
    rather than a list of known key names that has to be edited every time
    another structured setting is added."""
    data = {}
    for path in paths:
        if not path.exists():
            continue
        try:
            data.update(json.loads(path.read_text(encoding="utf-8")))
        except Exception as e:
            print(f"WARNING: couldn't parse {path}: {e}")
    planted = {k for k in os.environ.get(_PLANTED, "").split(",") if k}
    fresh = []
    for key, value in data.items():
        if isinstance(value, (dict, list)):
            continue
        if key in os.environ and key not in planted:
            continue  # set from outside: that genuinely outranks the file
        os.environ[key] = str(value)
        fresh.append(key)
    os.environ[_PLANTED] = ",".join(fresh)
    return data


_SETTINGS = _load_settings(PROJECT_DIR / "config.json", PROJECT_DIR / "secrets.json")


def _load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"WARNING: couldn't parse {path}: {e}")
        return {}


# users.json: where the users were before users.db (api/services/users.py
# takes them from it once). config.json's USERS_FILE ("~" allowed); blank ->
# users.json at the project's top level.
_users_file = os.environ.get("USERS_FILE", "").strip()
USERS_PATH = Path(_users_file).expanduser() if _users_file else PROJECT_DIR / "users.json"

# Root for all generated/runtime data: api's sqlite DBs + food images, the
# forecast cache (forecast/update.py), and the historical weather CSVs
# (utilities/update_data.py). Blank -> each stays exactly where it always
# was, project-relative — forecast/update.py and utilities/update_data.py
# each read this same env var independently (they stay free of any `api`
# import), so this is the one place all three actually share.
_data_dir = os.environ.get("DATA_DIR", "").strip()
DATA_ROOT = Path(_data_dir) if _data_dir else PROJECT_DIR

API_DIR = PROJECT_DIR / "api"
API_DATA_DIR = DATA_ROOT / "api" / "data"
SEED_DIR = API_DIR / "seed"
API_DATA_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = Path(os.environ.get("DIARY_DB", API_DATA_DIR / "diary.db"))
# Who may sign in and what each may do (api/services/users.py).
USERS_DB = Path(os.environ.get("USERS_DB", API_DATA_DIR / "users.db"))

# The user whose exported data (api/seed/personal_seed.json + food.json) is
# restored on a fresh DB. Everyone else starts from the default schema / empty.
SEED_USER = os.environ.get("SEED_USER", "cian_cl").strip()

# ── forecast service (self-contained: own CSV cache in forecast/, own poller)
FORECAST_POLL_SECONDS = int(os.environ.get("FORECAST_POLL_SECONDS", "1800"))

# ── food service (self-contained: own DB, own image store) ────────────────
FOOD_DB = Path(os.environ.get("FOOD_DB", API_DATA_DIR / "food.db"))
FOOD_IMAGES_DIR = Path(os.environ.get("FOOD_IMAGES_DIR", API_DATA_DIR / "food_images"))
SERPER_API_KEY = os.environ.get("SERPER_API_KEY", "").strip()
SERPER_IMAGE_URL = os.environ.get("SERPER_IMAGE_URL", "https://google.serper.dev/images").strip()

# LLM (OpenRouter) — used to turn a dish's scraped recipe text into a
# formatted description. LLM_FOOD_MODEL is overridable per-deployment
# without touching code; the default is a cheap, fast, widely-available model.
OPENROUTER_KEY = os.environ.get("OPENROUTER_KEY", "").strip()
OPENROUTER_MODEL = os.environ.get("LLM_FOOD_MODEL", "openai/gpt-4o-mini").strip()
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

# ── the Controls panel's voice chat (api/services/assistant.py) ───────────
# The recording's words come from OpenRouter; the answers from Claude Code on
# this machine, run in ASSISTANT_DIR: an empty folder outside the code, as Claude Code
# tells it about the folder it is in.
STT_MODEL = os.environ.get("STT_MODEL", "microsoft/mai-transcribe-2.5").strip()
# The provider OpenRouter tries first, the others if it fails; blank: its own choice. For
# openai/whisper-large-v3, groq was the quickest one measured.
STT_PROVIDER = os.environ.get("STT_PROVIDER", "").strip()
CLAUDE_BIN = os.path.expanduser(os.environ.get("CLAUDE_BIN", "").strip() or "~/.local/bin/claude")
ASSISTANT_MODEL = os.environ.get("ASSISTANT_MODEL", "").strip()  # blank: Claude Code's own default
ASSISTANT_DIR = Path(os.environ.get("ASSISTANT_DIR", "").strip() or "~/.local/share/cyanhouse-assistant").expanduser()
ASSISTANT_DATA_DIR = API_DATA_DIR / "assistant"

# NanoGPT — another OpenAI-compatible LLM provider, with its own balance.
NANOGPT_KEY = os.environ.get("NANOGPT_KEY", "").strip()
# The LLM balances' history (api/services/balances.py), for Personal's
# Balances tab charts.
BALANCES_DB = Path(os.environ.get("BALANCES_DB", API_DATA_DIR / "balances.db"))
# Where the ChatMock container (docker-compose.yml) keeps the ChatGPT plan's
# usage as the last answer through it reported.
CHATMOCK_LIMITS_FILE = Path(os.environ.get(
    "CHATMOCK_LIMITS_FILE", PROJECT_DIR / "docker" / "chatmock" / "data" / "usage_limits.json"))

# ── calendar service (self-contained: own DB) — no external account, local only
CALENDAR_DB = Path(os.environ.get("CALENDAR_DB", API_DATA_DIR / "calendar.db"))

# ── apartment service (self-contained: own DB) — Home's Apartment tab
APARTMENT_DB = Path(os.environ.get("APARTMENT_DB", API_DATA_DIR / "apartment.db"))

# ── finance service (self-contained: own DB) — categories, forecasts, payments,
# plus the ECB's daily EUR/USD rate (frankfurter.dev, no key)
FINANCE_DB = Path(os.environ.get("FINANCE_DB", API_DATA_DIR / "finance.db"))
FX_URL = os.environ.get("FX_URL", "https://api.frankfurter.dev/v1").strip()

# ── movies service (on-demand ffmpeg transcode of a local film library) ───
# No DB and no index: the library is the filesystem. MOVIES_DIR is scanned on
# demand (cached for MOVIES_SCAN_TTL seconds), everything else is derived from
# ffprobe per file. MOVIES_CACHE_DIR only ever holds throwaway artefacts —
# extracted subtitle tracks — so it lives under the normal data root and can
# be deleted at any time.
MOVIES_DIR = Path(os.environ.get("MOVIES_DIR", "/mnt/earth/Video/Movies"))
# The film library's key among the Media panel's folders, beside ":music",
# ":images" and ":documents". A film in it still has an unprefixed id
# (api/services/movies.py), so ids from before this key existed keep working.
MOVIES_KEY = ":movies"
# The music and picture libraries: each is one more tab in the Media panel,
# browsed like the film library. Unset means no tab.
MUSIC_DIR = Path(os.environ["MUSIC_DIR"]).expanduser() if os.environ.get("MUSIC_DIR", "").strip() else None
IMAGE_DIR = Path(os.environ["IMAGE_DIR"]).expanduser() if os.environ.get("IMAGE_DIR", "").strip() else None
DOCUMENTS_DIR = Path(os.environ["DOCUMENTS_DIR"]).expanduser() if os.environ.get("DOCUMENTS_DIR", "").strip() else None
# The staging folders, one list in the order the panel shows them:
#   "staging": {"<name>": {"type": "film" | "music", "inbox": "/path/in",
#                          "output": "/path/out", "moves_to": [...], ...}}
# "type" says what a folder holds and so what processing means there: a
# film inbox is remuxed (api/services/movie_prep.py), a music inbox's songs
# are recognised and filed as Artist/Album/NN - Title (music_prep.py);
# "film" when left out. Each is an inbox of work waiting plus the output it
# lands in. "output" may be omitted to prepare straight into MOVIES_DIR (or
# MUSIC_DIR); "library" is accepted as its older spelling. "inbox" may be
# omitted too: an entry with only an output is somewhere finished work is
# kept and browsed (the series library is configured this way).
# The older layout — separate "movie_staging" and "music_staging" — is
# still read when there is no "staging".
def _staging() -> dict[str, dict]:
    raw = _SETTINGS.get("staging")
    if isinstance(raw, dict):
        return {str(n): dict(c or {}) for n, c in raw.items()}
    films = _SETTINGS.get("movie_staging") or {}
    music = _SETTINGS.get("music_staging") or {}
    out = {str(n): {**(c or {}), "type": "film"} for n, c in films.items()}
    out.update({str(n): {**(c or {}), "type": "music"} for n, c in music.items() if n not in out})
    return out


STAGING: dict[str, dict] = _staging()
MOVIE_STAGING: dict = {n: c for n, c in STAGING.items() if c.get("type", "film") != "music"}
MUSIC_STAGING: dict = {n: c for n, c in STAGING.items() if c.get("type") == "music"}
# Where things in each folder of the Media panel may be moved to. A staging
# entry above says it for its pair with "moves_to"; the three libraries,
# which are not configured there, say it here:
#   {"Movies": ["Movies-GER", "Downloads"], "Music": [...], "Images": [...]}
# Folders are named as the panel names them ("Movies", "Music", "Images",
# or a staging entry's name, meaning either half of it); "*" is anywhere.
# A folder with no rule may move anywhere (see movie_prep.may_move_between).
LIBRARY_MOVES: dict = _SETTINGS.get("library_moves", {})
# The staging entry whose output receives the audio and subtitle tracks
# pulled out of videos ("Extract tracks", api/services/track_extract.py) —
# an entry with only an output, so it is a tab of its own. Unset or unknown
# means the tool is not offered.
EXTRACT_TO = str(_SETTINGS.get("extract_to") or "").strip()
# MusicBrainz asks every client to say who it is, with a way to reach them.
MUSICBRAINZ_CONTACT = os.environ.get("MUSICBRAINZ_CONTACT", "").strip()
MOVIES_CACHE_DIR = Path(os.environ.get("MOVIES_CACHE_DIR", API_DATA_DIR / "movies_cache"))
# Durable, unlike MOVIES_CACHE_DIR above: subtitles uploaded through the UI
# and the index linking them to films live here, and deleting it loses work
# that cannot be regenerated. Kept out of the library itself so the movie
# folders stay exactly as they are.
MOVIES_DATA_DIR = Path(os.environ.get("MOVIES_DATA_DIR", API_DATA_DIR / "movies"))
# A text subtitle is ~150 KB; anything near this is not one.
MOVIES_SUB_MAX_BYTES = int(os.environ.get("MOVIES_SUB_MAX_BYTES", str(8 * 1024 * 1024)))
# Bitmap subtitles are whole images and genuinely large — the VobSub payloads
# in this library run to 11 MB, and a PGS track for a long film more.
MOVIES_SUB_IMAGE_MAX_BYTES = int(
    os.environ.get("MOVIES_SUB_IMAGE_MAX_BYTES", str(64 * 1024 * 1024))
)
MOVIES_SCAN_TTL = int(os.environ.get("MOVIES_SCAN_TTL", "600"))
# "auto" picks h264_nvenc when this ffmpeg build + GPU actually accept it
# (probed once at startup), else libx264. Force one explicitly to skip that.
MOVIES_ENCODER = os.environ.get("MOVIES_ENCODER", "auto").strip()
# Each stream is one ffmpeg process pinning several cores; two at once is
# already most of this box.
MOVIES_MAX_STREAMS = int(os.environ.get("MOVIES_MAX_STREAMS", "2"))
# How long a stream may go unread before it's killed. A paused film reads
# nothing, so this is also the longest a pause survives — after that,
# pressing play just restarts the transcode where it left off.
MOVIES_IDLE_TIMEOUT = int(os.environ.get("MOVIES_IDLE_TIMEOUT", "1800"))
FFMPEG = os.environ.get("FFMPEG", "ffmpeg").strip()
FFPROBE = os.environ.get("FFPROBE", "ffprobe").strip()

# ── film metadata (TMDb) — used to turn a release name into the canonical
# "Title (Year)" the library is organised by. Optional: without it the prep
# workflow still runs, it just can't correct a name it was given.
TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "").strip()

# Loopback only. nginx runs with network_mode: host and proxies to
# 127.0.0.1:API_PORT, so it is the only thing that needs to reach the backend
# and everything from outside arrives over TLS on 443. Binding all interfaces
# instead would publish the entire API — including the movie streams — in
# cleartext to anyone on the LAN, for no benefit. Overridable for the case
# where something genuinely has to reach it from another machine.
HOST = os.environ.get("API_HOST", "127.0.0.1").strip()
API_PORT = int(os.environ.get("API_PORT", "8000"))
WEB_PORT = int(os.environ.get("WEB_PORT", "5173"))
# The site's name from outside.
PUBLIC_HOST = os.environ.get("PUBLIC_HOST", "").strip()
# The name the site goes by at home: a dynv6 name set to this machine's LAN
# address, served by nginx with its own certificate (DEPLOY.md).
LAN_HOST = os.environ.get("LAN_HOST", "").strip()

FRONTEND_DIST = PROJECT_DIR / "react_ui" / "dist"
DEV_ORIGINS = [
    f"http://{host}:{p}"
    for host in ("localhost", "127.0.0.1")
    for p in (API_PORT, WEB_PORT)
]
if PUBLIC_HOST:
    DEV_ORIGINS += [f"http://{PUBLIC_HOST}:{API_PORT}", f"https://{PUBLIC_HOST}"]
if LAN_HOST:
    DEV_ORIGINS.append(f"https://{LAN_HOST}")

# ── controls (CyanControls home automation) ────────────────────────────────
# The Room actuator (top/lights/strip/tv/audio -> ESP32 boards over HTTP) runs
# in-process — see api/services/room.py — board addresses are hardcoded there
# (ESP32_HOSTS), same as the fn service below.
# The fn service is still a separate process, reached over the LAN.
CONTROLS_FN_HOST = os.environ.get("CONTROLS_FN_HOST", "").strip()  # e.g. LAN IP
CONTROLS_FN_PORT = os.environ.get("CONTROLS_FN_PORT", "").strip()
CONTROLS_FN_URL = f"http://{CONTROLS_FN_HOST}:{CONTROLS_FN_PORT}" if CONTROLS_FN_HOST else ""
# CyanManager's mouse/keyboard WebSocket, served by the fn service itself: the
# Mouse section (panels/MousePad.tsx) reaches it through /api/controls/mouse.
MOUSE_WS_URL = f"ws://{CONTROLS_FN_HOST}:{CONTROLS_FN_PORT}/ws" if CONTROLS_FN_HOST else ""
# Its audio WebSocket (the PC's sound, as PCM): the Controls "PC audio"
# players reach it through /api/controls/audio.
AUDIO_WS_URL = f"ws://{CONTROLS_FN_HOST}:{CONTROLS_FN_PORT}/ws/audio" if CONTROLS_FN_HOST else ""
# Seconds between two readings of the ESP32 boards' sensors (api/services/sensors.py).
SENSORS_EVERY = float(os.environ.get("SENSORS_EVERY", "2"))
# The sensors' history: one sample every SENSORS_HISTORY_EVERY s (on :00, :10, ...), the last 24 h kept.
SENSORS_HISTORY_EVERY = int(os.environ.get("SENSORS_HISTORY_EVERY", "10"))
SENSORS_DB = Path(os.environ.get("SENSORS_DB", API_DATA_DIR / "sensors.db"))

# ── qBittorrent ────────────────────────────────────────────────────────────
# Its Web UI, served to the Media panel through /api/qbt/ (api/routers/qbt.py)
# so it sits behind the CyanHouse login instead of being exposed on its own.
QBT_URL = os.environ.get("QBT_URL", "http://127.0.0.1:8081").strip().rstrip("/")
# pyLoad-ng (docker-compose.yml's `pyload`), served the same way under /api/pyload/.
PYLOAD_URL = os.environ.get("PYLOAD_URL", "http://127.0.0.1:8100").strip().rstrip("/")

# ── Plex ───────────────────────────────────────────────────────────────────
# Asked to scan a library folder whenever a film lands in or leaves one
# (api/services/plex.py). The token is the server's own (PlexOnlineToken in
# its Preferences.xml); without one, Plex is simply not told.
PLEX_URL = os.environ.get("PLEX_URL", "http://127.0.0.1:32400").strip().rstrip("/")
PLEX_TOKEN = os.environ.get("PLEX_TOKEN", "").strip()

# ── the media drive ────────────────────────────────────────────────────────
# api/services/drive_watch.py runs Plex, qBittorrent and pyLoad only while
# the drive's server folder is there: it mounts the drive when it appears,
# starts them once the folder is readable, and stops them when it's gone.
# The mount and Plex are system units, allowed to the API by a polkit rule
# (EARTH.md); the containers only need the docker group.
MEDIA_DRIVE_UUID = os.environ.get("MEDIA_DRIVE_UUID", "9447da67-ef76-42b3-ad52-c6ee2eed88bb").strip()
MEDIA_DRIVE_MOUNT = os.environ.get("MEDIA_DRIVE_MOUNT", "/mnt/earth").strip().rstrip("/")
MEDIA_DRIVE_READY_DIR = Path(os.environ.get("MEDIA_DRIVE_READY_DIR", "/mnt/earth/Video"))
MEDIA_DRIVE_SERVICES = [s for s in os.environ.get("MEDIA_DRIVE_SERVICES", "plexmediaserver").split(",") if s.strip()]
MEDIA_DRIVE_CONTAINERS = [c for c in os.environ.get(
    "MEDIA_DRIVE_CONTAINERS", "cyanhouse-qbittorrent,cyanhouse-pyload,cyanhouse-earth-dav").split(",") if c.strip()]
# The key the API hands rclone (earth-dav, docker-compose.yml) with each
# checked login, so rclone can tell nginx's requests from anyone else's.
# Made by api/services/earth_dav.py when missing; never in git.
EARTH_DAV_SECRET_FILE = Path(os.environ.get(
    "EARTH_DAV_SECRET_FILE", PROJECT_DIR / "docker" / "earth-dav" / "secret"))
MEDIA_DRIVE_INTERVAL = int(os.environ.get("MEDIA_DRIVE_INTERVAL", "10"))

# ── public address ─────────────────────────────────────────────────────────
# api/services/public_ip.py keeps two things pointing at the home connection
# when its address changes: the dynv6 name (PUBLIC_HOST) and the address
# Plex hands its apps. The address is asked of the router over UPnP, not of
# a "what is my IP" site: this machine's own traffic leaves through NordVPN,
# so any site would answer with the VPN's address.
DYNV6_TOKEN = os.environ.get("DYNV6_TOKEN", "").strip()
# The dynv6 name to update; PUBLIC_HOST unless set.
DYNV6_HOST = os.environ.get("DYNV6_HOST", "").strip() or PUBLIC_HOST
# The router's UPnP control endpoint (a FRITZ!Box answers on port 49000).
ROUTER_UPNP_URL = os.environ.get("ROUTER_UPNP_URL", "http://192.168.178.1:49000").strip().rstrip("/")
PUBLIC_IP_INTERVAL = int(os.environ.get("PUBLIC_IP_INTERVAL", "60"))
