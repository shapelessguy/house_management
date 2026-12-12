"""Prepare a "dirty" download into one clean, self-contained MKV.

This is the CyanHouse counterpart of videoProcessing/preparePlex, which does
the same job as a blocking Windows terminal wizard. The pipeline it encodes is
sound and is kept: identify the film, give every audio and subtitle track a
correct language code, resolve duplicate languages, fix per-track sync, fold
the external subtitles in, drop the junk, emit one file.

What changes is where the decisions get made. In preparePlex you type an
offset, remux, open VLC, discover it's still wrong, and remux again — the
feedback loop runs through a full mux every time. CyanHouse can already play
any track at any delay with the subtitles burned in (see api/services/
movies.py), so the loop closes in the player instead: you *watch* the offset
until it's right, and the remux happens once, at the end, with numbers you
have already seen working.

Three deliberate differences from preparePlex:

* **Nothing is destroyed before the result is checked.** The new file is
  probed and compared against the plan that produced it, and only then do the
  sources move — to a trash folder, not to oblivion.
* **The plan is data.** A dict, saved and replayable, so a batch can be
  decided in one sitting and executed later, and so a failed run can be
  retried without redoing the decisions.
* **It runs headless on Linux.** preparePlex shells out to `tasklist`,
  `taskkill`, `attrib` and `os.startfile`, none of which exist here.

mkvmerge does the muxing, with ffmpeg only as a fallback. That order is not
a preference — it is measured. ffmpeg's matroska muxer refuses to stream-copy
some perfectly good HEVC streams ("Could not write header (incorrect codec
parameters?)"), and the same stream copies into mp4 and ts without complaint,
so it is the MKV muxer specifically. One film in fifteen sampled from this
library hits it; mkvmerge remuxes it without a murmur. ffmpeg also needs
`-fflags +genpts` to survive a track carrying packets with no timestamps,
which an MKV remuxed from AVI commonly does.
"""
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from api.config import (
    LIBRARY_MOVES,
    FFMPEG,
    IMAGE_DIR,
    DOCUMENTS_DIR,
    FFPROBE,
    MOVIES_DATA_DIR,
    MOVIES_DIR,
    MOVIES_KEY,
    MUSIC_DIR,
    STAGING,
)
from api.services import drive_watch, movie_subs, movies, plex, prep_configs

VIDEO_EXT = movies.VIDEO_EXT
SUB_EXT = movies.SUB_EXT | {".idx"}
# Files that come along with a download and never belong in the library.
# A folder's own settings for Windows and KDE (its icon, its view): part of
# the folder, not something in it, so listings leave them out.
FOLDER_META = {"desktop.ini", ".directory", ".dir_info.ico", ".hidden"}
# The server's own files among the user's: sharing rules and encrypted
# folders' keys (folder_access), the bins (.trash here, Documents' .bin:
# services/doc_bin.py), the phone sync's marker (Sync.kt MARKER).
SERVER_FILES = {".cyanhouse.json", ".cyanhouse-vault.json", ".trash", ".bin", ".cyansync"}
# ...and its work in progress: uploads arriving (uploads.py), remuxes
# (.X.muxing.mkv), subtitles copied in for one (.X.uploaded-ID.srt,
# .X.gen-LANG.srt), MP3 conversions and track extractions.
SERVER_TEMP = re.compile(
    r"^\.(converting-|extracting-)|^\..*(\.cyanpart-|\.muxing\.mkv$|\.uploaded-[^./]+\.[^./]+$|\.gen-[^./]+\.srt$)")


def listed(name: str) -> bool:
    """Whether a browse listing shows this file or folder. Names starting
    with a dot are shown like any other; only these exceptions are not."""
    return not (name.lower() in FOLDER_META or name in SERVER_FILES or SERVER_TEMP.search(name))


# What a folder's own icon may be: a picture ffmpeg reads (thumbs.py).
ICON_EXT = {".ico", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}


def ini_value(path: Path, section: str, keys: tuple[str, ...]) -> str | None:
    """The first of `keys` in `section` of an INI-style file, or None.
    By hand rather than configparser, which refuses the duplicate keys
    and stray lines these files are known to have. Windows may write
    desktop.ini as UTF-16 (with its byte-order mark)."""
    try:
        data = path.read_bytes()[:64 * 1024]
    except OSError:
        return None
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = data.decode("utf-16", errors="replace")
    else:
        text = data.decode("utf-8-sig", errors="replace")
    inside = False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("["):
            inside = s.lower() == section.lower()
        elif inside and "=" in s:
            key, value = s.split("=", 1)
            if key.strip().lower() in keys and value.strip():
                return value.strip()
    return None


def folder_icon(folder: Path) -> Path | None:
    """The picture a folder has chosen as its icon: Windows' desktop.ini
    (IconResource= or IconFile=) or KDE's `.directory` (Icon=), as the
    folder-icon tool writes them -- desktop.ini first, when both name a
    usable one and they differ. Only a picture file in the folder itself
    counts -- not one in a subfolder, which may be shared with fewer people
    than this folder is; not an icon of the desktop's theme
    (Icon=folder-music); not one somewhere else on another computer
    (C:\\...)."""
    here = folder.resolve()
    for meta, section, keys in (("desktop.ini", "[.ShellClassInfo]", ("iconresource", "iconfile")),
                                (".directory", "[Desktop Entry]", ("icon",))):
        value = ini_value(folder / meta, section, keys)
        if not value:
            continue
        if meta == "desktop.ini":
            value = value.rsplit(",", 1)[0] if re.search(r",\s*-?\d+$", value) else value
            value = value.strip().strip('"').replace("\\", "/")
            if re.match(r"^[A-Za-z]:|^//", value):
                continue
        try:
            icon = (folder / value).resolve()
        except (OSError, ValueError):
            continue
        if icon.parent == here and icon.suffix.lower() in ICON_EXT and icon.is_file():
            return icon
    return None


JUNK_NAMES = {"rarbg.txt", "downloaded_from.txt", "readme.txt", "desktop.ini", "thumbs.db"}
JUNK_EXT = {".nfo", ".txt", ".url", ".sfv", ".md5", ".jpg", ".png", ".exe"}

TRASH_DIR = ".trash"


class PrepError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


# ── staging areas ────────────────────────────────────────────────────────
def areas() -> dict[str, dict]:
    """The configured staging areas, resolved and checked.

    `library` falls back to MOVIES_DIR so an area can prepare straight into
    the real library; the test area points somewhere else entirely, which is
    the whole reason this is configuration and not a constant."""
    out: dict[str, dict] = {}
    # In the order config.json lists them, which is the tabs' order. Music
    # pairs are browsed, moved and uploaded into exactly like film ones; only
    # what "processing" means differs (music_prep.py).
    configured = [(n, c, "music" if (c or {}).get("type") == "music" else "film")
                  for n, c in (STAGING or {}).items()]
    for name, cfg, media in configured:
        cfg = cfg or {}
        # An area may have no inbox at all — just somewhere finished work is
        # kept. That has to stay *empty*, not become a path: Path("") is ".",
        # which is this process's working directory, i.e. the project folder
        # with config.json in it. Treating it as an inbox made that folder
        # browsable, readable and deletable from the panel.
        raw_inbox = str(cfg.get("inbox") or "").strip()
        inbox = Path(raw_inbox).expanduser() if raw_inbox else None
        # "output" is where finished films are moved to. "library" is the
        # older spelling and still works, because renaming a config key
        # should not silently change where files land.
        dest = cfg.get("output") or cfg.get("library") or (
            (MUSIC_DIR or MOVIES_DIR) if media == "music" else MOVIES_DIR)
        library = Path(str(dest)).expanduser()
        ready = bool(inbox and drive_watch.usable(inbox))
        # What this folder is for, in words, shown in the panel's help text
        # (react_ui/src/panels/help): {"en": ..., "it": ...}, or one string
        # for both languages.
        desc = cfg.get("description") or ""
        description = ({str(k): str(v) for k, v in desc.items()} if isinstance(desc, dict)
                       else {"en": str(desc), "it": str(desc)} if desc else {})
        out[name] = {
            "name": name,
            # What its tab shows in place of its name when the tab row is
            # narrow — an emoji, say. Optional: without one the name stays.
            "icon": str(cfg.get("icon") or "").strip(),
            "inbox": str(inbox) if inbox else "",
            "library": str(library),
            "ready": ready,
            "type": media,
            "description": description,
            "problem": "" if ready else (
                f"inbox not found: {inbox}" if inbox else "no inbox configured"),
        }
    return out


def is_inbox(name: str) -> bool:
    """Whether this source key is a staging inbox — an area name with an
    inbox configured. Outputs are "<area>:library"; the film library is ""."""
    cfg = areas().get(name)
    return bool(cfg and cfg["inbox"])


def output_of(inbox_name: str) -> str:
    """The source key of the output an inbox's finished films go to."""
    return f"{inbox_name}:library"


def workspace_of(key: str) -> str | None:
    """The staging area a folder is part of, when that area is a working
    pair — an inbox and the output its finished films go to. Both halves
    belong to it. An area with only an output (the series library) is not a
    workspace: it is somewhere finished work is kept, not somewhere it is
    done. Neither is the film library."""
    name = key[: -len(":library")] if key.endswith(":library") else key
    return name if is_inbox(name) else None


# The libraries by the names the move rules use (LIBRARY_MOVES).
LIBRARY_NAMES = {MOVIES_KEY: "Movies", ":music": "Music", ":images": "Images", ":documents": "Documents"}


def folder_name(key: str) -> str:
    """A source key as the move rules name it: "Movies", "Music", "Images", "Documents",
    or the staging entry's name for either of its halves."""
    return LIBRARY_NAMES.get(key) or key.removesuffix(":library")


def move_rules() -> dict[str, list[str]]:
    """Where each folder's things may go, by folder name — "moves_to" of the
    staging entries, and LIBRARY_MOVES for the libraries. A folder missing
    from it has no rule."""
    out = {str(k): [str(x) for x in v] for k, v in (LIBRARY_MOVES or {}).items() if isinstance(v, list)}
    for name, cfg in (STAGING or {}).items():
        rule = (cfg or {}).get("moves_to")
        if isinstance(rule, list):
            out[str(name)] = [str(x) for x in rule]
    return out


def may_move_between(from_key: str, to_key: str) -> bool:
    """Whether the rules let something in `from_key` move into `to_key`.
    Within one folder, or between the two halves of a staging pair, always;
    otherwise the source folder's rule decides, and no rule is no limit.
    Documents is kept apart whatever the rules say: nothing moves into it
    from another folder, and nothing leaves it for one. Nothing moves into
    Images from another folder either: everything there is in a user's own
    folder, put there by upload."""
    a, b = folder_name(from_key), folder_name(to_key)
    if a == b:
        return True
    if ":documents" in (from_key, to_key) or to_key == ":images":
        return False
    rule = move_rules().get(a)
    return rule is None or "*" in rule or b in rule


def sources() -> list[dict]:
    """Every folder the panel can browse, in the order it should show them.

    Each entry carries `group` and `role` so the panel can pair them up: a
    staging area is an inbox and the folder its finished films land in, and
    the panel gives the pair one tab and shows both folders at once, the
    inbox above the output. `role` is what the folder is *for* — work
    waiting, or work done — which decides which half it goes in.

    An area may configure an output and no inbox (somewhere finished films
    are kept, with nothing staged into it); then it simply has no inbox
    entry, rather than a dead button that can never be ready."""
    out = [{
        "key": MOVIES_KEY, "label": MOVIES_DIR.name or str(MOVIES_DIR),
        "short": MOVIES_DIR.name or str(MOVIES_DIR),
        "path": str(MOVIES_DIR), "kind": "library", "role": "done",
        "group": "", "ready": drive_watch.usable(MOVIES_DIR),
    }]
    # Music and pictures sit right after the films: libraries like it, just
    # not of films.
    for key, (label, folder) in MEDIA_LIBRARIES.items():
        if folder is not None:
            out.append({
                "key": key, "label": label, "short": label,
                "path": str(folder), "kind": "library", "role": "done",
                "group": "", "ready": drive_watch.usable(folder), "media": key[1:],
            })
    for name, cfg in areas().items():
        if cfg["inbox"]:
            out.append({
                "key": name, "label": name, "short": name,
                "path": cfg["inbox"], "kind": "inbox", "role": "todo",
                "group": name, "ready": cfg["ready"], "description": cfg["description"],
                "type": cfg["type"], "icon": cfg["icon"],
            })
        library = Path(cfg["library"])
        out.append({
            # Qualified by the area: every area's output folder tends to be
            # called the same thing, and two destinations reading "library"
            # say nothing about which one you are about to move into.
            # `short` is for where the area is already obvious from context.
            "key": f"{name}:library", "label": f"{name} / {library.name or library}",
            "short": library.name or str(library),
            "path": str(library), "kind": "output", "role": "done",
            "group": name, "ready": drive_watch.usable(library), "description": cfg["description"],
            "type": cfg["type"], "icon": cfg["icon"],
        })
    return out


# The libraries that are not films, by source key. The leading colon keeps
# the keys apart from staging-area names, which come from config.json.
MEDIA_LIBRARIES: dict[str, tuple[str, Path | None]] = {
    ":music": ("Music", MUSIC_DIR),
    ":images": ("Images", IMAGE_DIR),
    ":documents": ("Documents", DOCUMENTS_DIR),
}


def area(name: str) -> tuple[Path, Path]:
    """One area's (inbox, library), or a clear error naming what is missing.

    A name ending ":library" addresses that area's *output* folder as the
    thing to browse — the same plumbing, pointed the other way."""
    # The film library is browsable the same way a staging folder is —
    # same listing, same viewer, same rename and move. It is not a staging
    # area, so it has no separate output: a file there is already where it
    # belongs.
    if name == MOVIES_KEY:
        if not MOVIES_DIR.is_dir():
            raise PrepError(f"movie library not found: {MOVIES_DIR}", 503)
        return MOVIES_DIR, MOVIES_DIR
    if name in MEDIA_LIBRARIES:
        label, folder = MEDIA_LIBRARIES[name]
        if folder is None:
            raise PrepError(f"no {label.lower()} folder configured", 404)
        if not folder.is_dir():
            raise PrepError(f"{label.lower()} folder not found: {folder}", 503)
        return folder, folder
    if name.endswith(":library"):
        found = areas().get(name[: -len(":library")])
        if found:
            out = Path(found["library"])
            if not out.is_dir():
                raise PrepError(f"output folder not found: {out}", 503)
            return out, out
    found = areas().get(name)
    if not found:
        known = ", ".join(areas()) or "none configured"
        raise PrepError(f"no staging area called {name!r} (have: {known})", 404)
    if not found["ready"]:
        raise PrepError(found["problem"], 503)
    return Path(found["inbox"]), Path(found["library"])


# ── scanning ─────────────────────────────────────────────────────────────
@dataclass
class Candidate:
    """One folder in a staging area that looks like a film to prepare."""
    folder: Path
    video: Path
    subs: list[Path] = field(default_factory=list)
    # Audio files beside it: more audio tracks (movies.AUDIO_TRACK_EXT).
    audio: list[Path] = field(default_factory=list)
    junk: list[Path] = field(default_factory=list)
    extra_videos: list[Path] = field(default_factory=list)
    # One of several films in the same folder (a collection): it is named
    # after its own file, and remuxing it clears only its own files.
    shared: bool = False


# A video at least this fraction of the folder's biggest is a film of its
# own, not a sample or a featurette — what tells a saga's four films apart
# from one film with its trailer.
FILM_SHARE = 0.3


def _films(videos: list[Path]) -> list[Path]:
    """The videos among `videos` that are films, biggest first."""
    sized = sorted(((v.stat().st_size, v) for v in videos), key=lambda x: x[0], reverse=True)
    if not sized:
        return []
    return [v for size, v in sized if size >= sized[0][0] * FILM_SHARE]


def _owned_by(sub: Path, films: list[Path]) -> Path | None:
    """The film a subtitle file is named after — the longest matching stem,
    as movies._folder_subs decides it — or None."""
    return max((v for v in films if sub.name.lower().startswith(v.stem.lower())),
               key=lambda v: len(v.stem), default=None)


def scan(root: Path) -> list[Candidate]:
    """Every folder under `root` holding exactly one film.

    A loose video file directly in the staging root counts too — that is how
    half of them arrive. Folders with more than one video are reported with
    the extras listed rather than skipped silently, which is what preparePlex
    does and it makes them easy to miss."""
    if not root.is_dir():
        raise PrepError(f"staging folder not found: {root}", 503)
    out: list[Candidate] = []
    for entry in sorted(set(root.iterdir()), key=lambda p: p.name.lower()):
        if entry.name.startswith(".") or entry.name == TRASH_DIR:
            continue
        if entry.is_file() and entry.suffix.lower() in VIDEO_EXT:
            out.append(Candidate(folder=entry.parent, video=entry))
            continue
        if not entry.is_dir():
            continue
        vids, subs, dubs, junk = [], [], [], []
        for f in sorted(set(entry.rglob("*"))):
            if not f.is_file():
                continue
            # Hidden files are this pipeline's own work in progress — the
            # half-written mux, a generated subtitle copied in for it — and
            # never part of the download.
            if any(part.startswith(".") for part in f.relative_to(entry).parts):
                continue
            ext = f.suffix.lower()
            if ext in VIDEO_EXT:
                vids.append(f)
            elif ext in SUB_EXT or ext == ".sub":
                subs.append(f)
            elif ext in movies.AUDIO_TRACK_EXT:
                dubs.append(f)
            elif ext in JUNK_EXT or f.name.lower() in JUNK_NAMES:
                junk.append(f)
        if not vids:
            continue
        films = _films(vids)
        if len(films) > 1:
            # A collection: every film is prepared on its own, with the
            # subtitles named after it. The junk and any samples stay until
            # the last film leaves, which then clears the folder as usual.
            for film in films:
                out.append(Candidate(folder=entry, video=film, shared=True,
                                     subs=[s for s in subs if _owned_by(s, films) == film],
                                     audio=[a for a in dubs if _owned_by(a, films) == film]))
            continue
        # The biggest file is the film; the rest are samples and extras.
        vids.sort(key=lambda p: p.stat().st_size, reverse=True)
        out.append(Candidate(folder=entry, video=vids[0], subs=subs, audio=dubs,
                             junk=junk, extra_videos=vids[1:]))
    return out


# ── naming ───────────────────────────────────────────────────────────────
# Everything a release name puts after the title. Cut at the first of these
# and what is left is the title — the year included, when it is there.
_RELEASE_NOISE = re.compile(
    r"\b(1080p|2160p|720p|480p|4k|uhd|bluray|blu-ray|bdrip|brrip|dvdrip|webrip|"
    r"web-dl|webdl|hdtv|hdrip|x264|x265|h264|h265|hevc|avc|xvid|divx|aac|ac3|"
    r"eac3|dts|truehd|atmos|flac|10bit|8bit|hdr|sdr|remux|proper|repack|extended|"
    r"unrated|directors?\.?cut|ita|eng|multi|sub|subs|dual|imax|pc)\b",
    re.IGNORECASE,
)
_YEAR = re.compile(r"(?:^|[^\d])((?:19|20)\d{2})(?:[^\d]|$)")


def guess_title(name: str) -> tuple[str, str]:
    """Pull a title and year out of a release name.

    ``A.Star.Is.Born.2018.1080p.BluRay.x264.iTA.ENG.AC3-GRP``
        -> ("A Star Is Born", "2018")

    Only a guess: it feeds the metadata search, which is what actually decides
    the name. Getting it approximately right is enough to make the first
    search hit correct most of the time."""
    stem = Path(name).stem
    year = ""
    m = _YEAR.search(stem)
    if m:
        # Usually the year follows the title; in a collection it often leads
        # it ("(2011) L'alba del pianeta delle scimmie AC3 ..."), and cutting
        # there would leave no title at all. A leading number followed by
        # another year was the title's own ("2001 A Space Odyssey (1968)").
        if not re.search(r"\w", stem[: m.start(1)]):
            later = _YEAR.search(stem, m.end(1))
            if later:
                m = later
            else:
                year, stem = m.group(1), stem[m.end(1):].lstrip(" )]-_.,")
                m = None
        if m:
            year = m.group(1)
            stem = stem[: m.start(1)]
    stem = _RELEASE_NOISE.split(stem)[0]
    # Scene names use dots and underscores as spaces; real titles use spaces.
    title = re.sub(r"[._]+", " ", stem)
    title = re.sub(r"\s+", " ", title).strip()
    # Cutting at the year leaves what stood before it: "Matrix (1999)" gives
    # "Matrix (", "Matrix [1999]" gives "Matrix [", "Film - 2001" gives
    # "Film -". Whatever trails the last word goes — except a "!" a title
    # really ends with, or a ")" that closes a "(" of its own.
    while title and not title[-1].isalnum():
        if title[-1] in "!'" or (title[-1] == ")" and title.count("(") >= title.count(")")):
            break
        title = title[:-1].rstrip()
    return title.lstrip(" -_.,"), year


def target_name(title: str, year: str) -> str:
    """The canonical folder and file name. Matches the library's convention
    and strips what a filesystem (or Plex) objects to."""
    name = f"{title} ({year})" if year else title
    return re.sub(r'[\\/:*?"<>|]', "", name).strip()


# ── planning ─────────────────────────────────────────────────────────────
def analyse(candidate: Candidate) -> dict:
    """Probe a candidate and propose a plan, with every guess marked.

    Nothing here is destructive and nothing is final: the plan is what the UI
    edits and what `execute` later runs."""
    probe = _probe(candidate.video)
    title, year = guess_title(candidate.video.name if candidate.shared
                              or candidate.folder == candidate.video.parent
                              else candidate.folder.name)
    # A folder name is usually richer than the file inside it; fall back the
    # other way when the folder is just the staging root.
    if len(candidate.folder.name) > len(candidate.video.stem) and not candidate.shared:
        title, year = guess_title(candidate.folder.name)

    tracks: list[dict] = []
    for s in probe.get("streams", []):
        kind = s.get("codec_type")
        disp = s.get("disposition") or {}
        tags = s.get("tags") or {}
        if kind == "video":
            tracks.append({
                "key": f"v:{s['index']}", "type": "video", "index": s["index"],
                "codec": s.get("codec_name", ""),
                "label": f"{s.get('codec_name','?')} {s.get('width')}x{s.get('height')}",
                # Cover art is a video stream too, and must never become the
                # film's video track.
                "keep": not disp.get("attached_pic"),
                "cover_art": bool(disp.get("attached_pic")),
                "attach_index": s["index"] if disp.get("attached_pic") else None,
                "language": "", "delay_ms": 0, "default": False,
            })
        elif kind in ("audio", "subtitle"):
            raw = (tags.get("language") or "").strip()
            guess = movies._LOOKUP.get(raw.lower(), "")
            code = _code_for(guess) if guess else ""
            # Same key scheme as movies.info() -- "audio:<n>" / "embedded:<n>"
            # by ordinal within the type -- so the player's track and this
            # plan's track are the same row in the UI rather than two lists
            # the user has to reconcile by eye.
            ordinal = len([t for t in tracks if t["type"] == kind])
            tracks.append({
                "key": (f"audio:{ordinal}" if kind == "audio" else f"embedded:{ordinal}"),
                "type": kind, "index": s["index"],
                "codec": s.get("codec_name", ""),
                "label": _track_label(s, kind),
                "keep": True,
                "language": code,
                # Flagged so the UI can ask rather than silently shipping
                # a track tagged "und".
                "language_guessed": bool(code) and raw.lower() not in ("und", ""),
                "delay_ms": 0,
                "default": bool(disp.get("default")),
            })
        # Attachments (fonts, cover art, kodi metadata) are not tracks anyone
        # wants to curate, and cover art is an attachment that ffprobe reports
        # as a video stream. Both are carried across wholesale by build_remux
        # rather than modelled here.

    # External subtitle files become tracks in exactly the same shape, so the
    # UI and the muxer never have to care where a subtitle came from.
    for path in candidate.subs:
        if path.suffix.lower() == ".sub":
            continue  # carried by its .idx
        lang, flags = movies.parse_sub_name(path.name, candidate.video.stem)
        tracks.append({
            "key": f"folder:{path.name}", "type": "subtitle", "external": str(path),
            "codec": "vobsub" if path.suffix.lower() == ".idx" else path.suffix.lstrip("."),
            "label": f"{path.name}",
            "keep": True,
            "language": _code_for(lang) if lang else "",
            "language_guessed": bool(lang),
            "flags": flags, "delay_ms": 0, "default": False,
        })

    # Audio files the same way, keyed as the player keys them (movies.info),
    # so its row in the track table is this track. The muxers take them as
    # inputs of their own, like an external subtitle.
    for path in candidate.audio:
        lang, _ = movies.parse_sub_name(path.name, candidate.video.stem)
        tracks.append({
            "key": f"folder:{path.name}", "type": "audio", "external": str(path),
            "codec": path.suffix.lstrip(".").lower(),
            "label": f"{path.name}",
            "keep": True,
            "language": _code_for(lang) if lang else "",
            "language_guessed": bool(lang),
            "delay_ms": 0, "default": False,
        })

    tracks = _one_per_language(_drop_unlabelled(tracks))
    return {
        "folder": str(candidate.folder),
        "video": str(candidate.video),
        "destination": "",   # filled in by scan_area, which knows the area
        "title": title, "year": year, "tmdb_id": None,
        "target": target_name(title, year),
        "duration": float(probe.get("format", {}).get("duration") or 0),
        "size": candidate.video.stat().st_size,
        "tracks": tracks,
        "junk": [str(p) for p in candidate.junk],
        "extra_videos": [str(p) for p in candidate.extra_videos],
        "conflicts": _conflicts(tracks),
    }


# The codes a muxer will accept. mkvmerge validates strictly and aborts on an
# unknown one ("Error: 'po8' is not a valid ISO 639-2 language code"), which
# is a poor way to find out — better to refuse before spending the mux.
VALID_CODES = {c for codes in movies.LANGUAGES.values() for c in codes if len(c) == 3} | {"und"}


def _one_per_language(tracks: list[dict]) -> list[dict]:
    """The tracks with at most one audio and one subtitle per language — the
    rule the track table enforces on every pick, applied to what the scan
    found too. A release with a German subtitle inside and three German .srt
    beside it would otherwise open with four claims on 'ger'. A language a
    person chose wins over a guessed one; otherwise the first track (embedded
    before folder before uploaded) keeps it, and the rest go blank — dropped,
    as the table shows it."""
    holder: dict[tuple[str, str], str] = {}
    for t in sorted((t for t in tracks if t["type"] in ("audio", "subtitle")
                     and t.get("keep") and t.get("language")),
                    key=lambda t: bool(t.get("language_guessed"))):
        holder.setdefault((t["type"], t["language"]), t["key"])
    return [
        {**t, "language": "", "keep": False}
        if t["type"] in ("audio", "subtitle") and t.get("keep") and t.get("language")
        and holder[(t["type"], t["language"])] != t["key"] else t
        for t in tracks
    ]


def _drop_unlabelled(tracks: list[dict]) -> list[dict]:
    """A track without a language this pipeline recognises is dropped, never
    a reason to stop the remux. That is what the track table draws ("— drop
    —") and states ("will be dropped"), but `keep` is a separate field: a tag
    nobody listed ("nob") arrives kept with no language, and is saved that
    way from the browser. Dropping it here keeps the two from disagreeing."""
    return [{**t, "keep": False}
            if t["type"] in ("audio", "subtitle") and t.get("keep")
            and t.get("language") not in VALID_CODES
            else t for t in tracks]


def _conflicts(tracks: list[dict]) -> list[str]:
    """What a human has to decide before this can be muxed."""
    # Tracks with no or an unknown language aren't here: _drop_unlabelled
    # has already dropped them, which is what the track table shows.
    out = []
    for kind in ("audio", "subtitle"):
        kept = [t for t in tracks if t["type"] == kind and t["keep"]]
        seen: dict[str, int] = {}
        for t in kept:
            if t["language"]:
                seen[t["language"]] = seen.get(t["language"], 0) + 1
        for code, n in seen.items():
            if n > 1:
                out.append(f"{n} {kind} tracks share the language '{code}'")
    # A subtitle to be generated from an audio track (srt_gen) will be one
    # more subtitle in that language — until it has been, and is a track of
    # its own marked generated_from.
    attached = {t.get("generated_from") for t in tracks if t.get("generated_from")}
    subs = {t["language"] for t in tracks
            if t["type"] == "subtitle" and t["keep"] and t["language"]}
    for t in tracks:
        if (t["type"] == "audio" and t.get("keep") and t.get("gen_srt")
                and t["key"] not in attached and t["language"] in subs):
            out.append(f"a '{t['language']}' subtitle is to be generated from the audio, "
                       f"but one is already kept — drop one of them")
    if not [t for t in tracks if t["type"] == "video" and t["keep"]]:
        out.append("no video track selected")
    return out


def language_options() -> list[dict]:
    """The languages a track may be tagged with, for the picker.

    Codes are the bibliographic ISO 639-2 spelling — the one Matroska keeps —
    so what is chosen is what ends up in the file. See `_code_for`."""
    out = [{"code": _code_for(name), "name": name} for name in movies.LANGUAGES]
    out = [x for x in out if x["code"]]
    out.sort(key=lambda x: x["name"])
    return out


def _code_for(display: str) -> str:
    """The 3-letter code to write into the file.

    Deliberately the FIRST 3-letter spelling, not the last. Seven languages
    have two ISO 639-2 codes — bibliographic and terminological — and Matroska
    stores the bibliographic one: ask mkvmerge for `deu` and it writes `ger`,
    for `fra` it writes `fre`, and likewise nld/dut, ell/gre, ces/cze,
    ron/rum, fas/per. It does *not* rewrite the track name, so asking for the
    terminological code yields a track reading `language=ger, name=deu` —
    precisely the inconsistency this pipeline exists to remove.

    preparePlex's `get_extended()` takes the last entry and so hits this; in
    LANGUAGES the lists are ordered with the bibliographic code first, so the
    first 3-letter entry is the one the container will keep."""
    codes = [c for c in movies.LANGUAGES.get(display, []) if len(c) == 3]
    return codes[0] if codes else ""


def _same_language(a: str, b: str) -> bool:
    """Are these two codes the same language? Covers the bibliographic /
    terminological pairs (ger/deu, fre/fra, ...) that a muxer may swap."""
    for codes in movies.LANGUAGES.values():
        low = [c.lower() for c in codes]
        if a in low and b in low:
            return True
    return a == b


def _track_label(s: dict, kind: str) -> str:
    tags = s.get("tags") or {}
    bits = [s.get("codec_name", "?")]
    if kind == "audio" and s.get("channels"):
        bits.append(f"{s['channels']}ch")
    raw = (tags.get("language") or "").strip()
    if raw:
        bits.append(raw)
    if tags.get("title"):
        bits.append(tags["title"])
    return " · ".join(bits)


def have_mkvmerge() -> bool:
    return shutil.which("mkvmerge") is not None


def _probe(path: Path) -> dict:
    res = subprocess.run(
        [FFPROBE, "-v", "error", "-print_format", "json",
         "-show_streams", "-show_format", str(path)],
        capture_output=True, timeout=120,
    )
    if res.returncode != 0:
        raise PrepError(f"could not probe {path.name}", 502)
    return json.loads(res.stdout.decode("utf-8", "replace"))


# ── muxing ───────────────────────────────────────────────────────────────
def build_remux(plan: dict, output: Path) -> list[str]:
    """One ffmpeg command producing the finished file.

    Everything is stream-copied — this re-containers, it never re-encodes.

    Per-track delay is the awkward part. ffmpeg's `-itsoffset` shifts a whole
    *input*, not a stream, so a track that needs shifting has to arrive from
    its own input: the source file is listed again with that offset and only
    that track is mapped from it. Inputs are shared between tracks wanting the
    same offset, so the common case (one delay, or none) adds nothing.

    Every kept track is tagged with its language code and *named* with the
    same code, which is the whole point of the exercise: a finished file
    should say `ita`, not `Italian [Forced] (DTS 5.1)`."""
    inputs: list[tuple[str, int]] = [(plan["video"], 0)]

    def input_for(path: str, delay_ms: int) -> int:
        for i, (p, d) in enumerate(inputs):
            if p == path and d == delay_ms:
                return i
        inputs.append((path, delay_ms))
        return len(inputs) - 1

    kept = [t for t in plan["tracks"] if t.get("keep")]
    order = {"video": 0, "audio": 1, "subtitle": 2, "attachment": 3}
    kept.sort(key=lambda t: (order.get(t["type"], 9), t.get("index", 1 << 30)))

    maps: list[str] = []
    meta: list[str] = []
    counts = {"v": 0, "a": 0, "s": 0, "t": 0}
    for t in kept:
        short = {"video": "v", "audio": "a", "subtitle": "s", "attachment": "t"}[t["type"]]
        n = counts[short]
        counts[short] += 1
        if t.get("external"):
            idx = input_for(t["external"], t.get("delay_ms", 0))
            maps += ["-map", f"{idx}:0"]
        else:
            idx = input_for(plan["video"], t.get("delay_ms", 0))
            maps += ["-map", f"{idx}:{t['index']}"]
        if t["type"] == "video":
            # The source's video track is named after the release
            # ("Angels.Egg.1985.PC.1080p.BluRay.x265-SARTRE"). Blank it.
            meta += [f"-metadata:s:v:{n}", "title="]
        if t["type"] in ("audio", "subtitle"):
            code = t.get("language") or "und"
            meta += [f"-metadata:s:{short}:{n}", f"language={code}",
                     f"-metadata:s:{short}:{n}", f"title={code}"]
            meta += [f"-disposition:{short}:{n}",
                     "default" if code == "eng" else "0"]

    # +genpts: a track carrying packets with no timestamps (common in an MKV
    # remuxed from AVI) otherwise aborts the mux with "Can't write packet with
    # unknown timestamp". Verified to fix it on Army of Darkness.
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
           "-fflags", "+genpts"]
    for path, delay_ms in inputs:
        if delay_ms:
            cmd += ["-itsoffset", f"{delay_ms / 1000:.3f}"]
        cmd += ["-i", path]
    # Fonts, cover art and the like. `?` so a file without any still muxes.
    # Cover art is an attached_pic *video* stream to ffprobe, so it needs its
    # own map on top of the attachment streams.
    maps += ["-map", "0:t?"]
    for t in plan["tracks"]:
        if t.get("attach_index") is not None:
            maps += ["-map", f"0:{t['attach_index']}"]

    cmd += maps
    cmd += ["-c", "copy"]
    cmd += meta
    # Drop the release's own metadata, keep the chapters, set our own title.
    cmd += ["-map_metadata", "-1", "-map_chapters", "0",
            "-metadata", f"title={plan['target']}"]
    cmd += [str(output)]
    return cmd


def verify(output: Path, plan: dict) -> list[str]:
    """Compare what came out against what was asked for.

    preparePlex deletes the source the moment mkvmerge returns 0, which is a
    thin guarantee — a mux can succeed and still have quietly dropped a track
    ffmpeg couldn't copy. Nothing here is thrown away until these checks pass."""
    problems: list[str] = []
    if not output.exists() or output.stat().st_size == 0:
        return ["the muxed file is missing or empty"]

    # Verify with mkvmerge when it is there. ffprobe reads MKV track metadata
    # incompletely: given a track mkvmerge wrote as language='alb', ffprobe
    # returns language=None -- it does not recognise every ISO 639-2
    # bibliographic code. Checking mkvmerge's output with ffprobe therefore
    # invents failures on correct files, which is worse than not checking.
    if have_mkvmerge():
        return _verify_mkv(output, plan)
    try:
        probe = _probe(output)
    except PrepError:
        return ["the muxed file could not be probed"]

    got = {"video": [], "audio": [], "subtitle": [], "attachment": []}
    for s in probe.get("streams", []):
        # Cover art is an MKV *attachment*, which ffprobe surfaces as a video
        # stream flagged attached_pic. mkvmerge rightly preserves it (Plex
        # uses it as the poster), so counting it as a video track would fail
        # every file that has one.
        if (s.get("disposition") or {}).get("attached_pic"):
            got["attachment"].append(s)
            continue
        got.setdefault(s.get("codec_type"), []).append(s)
    want = {k: [t for t in plan["tracks"] if t.get("keep") and t["type"] == k]
            for k in got}

    for kind in ("video", "audio", "subtitle"):
        if len(got[kind]) != len(want[kind]):
            problems.append(
                f"expected {len(want[kind])} {kind} track(s), got {len(got[kind])}")

    for kind, short in (("audio", "a"), ("subtitle", "s")):
        for i, (t, s) in enumerate(zip(want[kind], got[kind])):
            tag = ((s.get("tags") or {}).get("language") or "").lower()
            expected = (t.get("language") or "und").lower()
            # A container is allowed to store the other ISO 639-2 variant of
            # the same language; that is a spelling, not a mismatch.
            if tag != expected and not _same_language(tag, expected):
                problems.append(
                    f"{kind} track {i} is tagged '{tag}', expected '{expected}'")

    src = float(plan.get("duration") or 0)
    out = float(probe.get("format", {}).get("duration") or 0)
    # A delayed track legitimately lengthens the file; a truncated mux does
    # not shorten it by a little.
    if src and out and out < src - 2:
        problems.append(f"output is {src - out:.0f}s shorter than the source")
    return problems


def _verify_mkv(output: Path, plan: dict) -> list[str]:
    """The same checks as `verify`, asked of the tool that wrote the file."""
    problems: list[str] = []
    res = subprocess.run(["mkvmerge", "-J", str(output)], capture_output=True, timeout=180)
    if res.returncode >= 2:
        return ["the muxed file could not be read back"]
    data = json.loads(res.stdout.decode("utf-8", "replace"))
    got: dict[str, list[dict]] = {"video": [], "audio": [], "subtitles": []}
    for t in data.get("tracks", []):
        got.setdefault(t["type"], []).append(t)

    pairs = (("video", "video"), ("audio", "audio"), ("subtitle", "subtitles"))
    for plan_kind, mkv_kind in pairs:
        want = [t for t in plan["tracks"] if t.get("keep") and t["type"] == plan_kind]
        have = got.get(mkv_kind, [])
        if len(have) != len(want):
            problems.append(
                f"expected {len(want)} {plan_kind} track(s), got {len(have)}")
            continue
        if plan_kind == "video":
            continue
        for i, (t, g) in enumerate(zip(want, have)):
            props = g.get("properties") or {}
            lang = (props.get("language") or "").lower()
            expected = (t.get("language") or "und").lower()
            if lang != expected and not _same_language(lang, expected):
                problems.append(
                    f"{plan_kind} track {i} is tagged {lang!r}, expected {expected!r}")
            name = props.get("track_name") or ""
            if name and name.lower() != lang and not _same_language(name.lower(), lang):
                problems.append(
                    f"{plan_kind} track {i} is named {name!r} but tagged {lang!r}")

    dur = (data.get("container", {}).get("properties", {}) or {}).get("duration")
    src = float(plan.get("duration") or 0)
    if dur and src:
        out_s = dur / 1e9
        if out_s < src - 2:
            problems.append(f"output is {src - out_s:.0f}s shorter than the source")
    return problems


# Progress of in-flight muxes, keyed "<area>:<target>". mkvmerge prints
# "Progress: 42%" as it works; ffmpeg's copy path does not report usefully, so
# its percent stays None and the UI shows an indeterminate bar rather than a
# number it would have to invent.
# ── running the muxer ────────────────────────────────────────────────────
# The queue that decides *when* a remux runs is api/services/remux_queue.py;
# this is only how one runs.
_PROGRESS_RE = re.compile(rb"Progress:\s*(\d+)%")


def _run_muxer(cmd: list[str], mkvmerge: bool, report) -> subprocess.CompletedProcess:
    """Run the mux, reporting its percentage as it goes.

    mkvmerge writes its percentage to stdout with carriage returns rather
    than newlines, so this reads raw chunks instead of lines — readline()
    would block until the whole run finished and report 0% throughout."""
    # bufsize=0: an unbuffered pipe, so progress arrives as mkvmerge writes
    # it rather than in one block at the end.
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
    # Kept so a restart can find a mux it has lost track of, and stop it.
    report(pid=proc.pid, percent=0)
    tail = b""
    last = -1
    try:
        while True:
            # With bufsize=0 this is a raw FileIO, so read() is one syscall
            # returning whatever is available. On a *buffered* pipe the same
            # call would block until all 4096 bytes arrived, holding back the
            # short "Progress: 12%" writes until the mux was already done.
            chunk = proc.stdout.read(4096) if proc.stdout else b""
            if not chunk:
                break
            tail = (tail + chunk)[-4096:]
            if mkvmerge:
                found = _PROGRESS_RE.findall(chunk)
                # Only a change is worth a write to disk.
                if found and int(found[-1]) != last:
                    last = int(found[-1])
                    report(percent=last)
    finally:
        err = proc.stderr.read() if proc.stderr else b""
        proc.wait()
        report(pid=None)
    return subprocess.CompletedProcess(cmd, proc.returncode, tail, err)


def _within(root: Path, path: Path) -> bool:
    return path == root or root in path.parents


def _checked_paths(plan: dict, inbox: Path) -> tuple[Path, Path]:
    """The plan arrives from the browser, and every path in it is a path this
    process will read from and then clear away. So each one is resolved and
    held to the inbox it claims to come from — the film's folder, its video,
    every external track. Returns (folder, video)."""
    if not isinstance(plan, dict) or not isinstance(plan.get("tracks"), list):
        raise PrepError("that is not a remux plan")
    for key in ("folder", "video"):
        if not isinstance(plan.get(key), str):
            raise PrepError(f"the plan has no {key}")
    root = inbox.resolve()
    folder = Path(plan["folder"]).resolve()
    video = Path(plan["video"]).resolve()
    if not _within(root, folder):
        raise PrepError("that film is not in this inbox", 403)
    if not _within(folder, video) or not video.is_file():
        raise PrepError("the plan's video is not in the film's folder", 403)
    for t in plan["tracks"]:
        ext = t.get("external") if isinstance(t, dict) else None
        if ext and not _within(folder, Path(ext).resolve()):
            raise PrepError("a track in the plan comes from outside the film's folder", 403)
    return folder, video


def _checked_plan(plan: dict, inbox: Path) -> tuple[Path, Path, str]:
    """`_checked_paths`, plus the one thing a remux needs that saving does
    not: a name it can be written under — one plain file name. Returns
    (folder, video, target)."""
    folder, video = _checked_paths(plan, inbox)
    target = plan.get("target")
    if not isinstance(target, str) or not target.strip():
        raise PrepError("the film has no target name yet")
    target = target.strip()
    if _check_name(target) != target:
        # Refused rather than quietly tidied: the name is also the job's
        # label, and a quietly changed one would not match what was shown.
        raise PrepError(f"{target!r} is not usable as a file name")
    return folder, video, target


def execute(plan: dict, dest_root: Path, dry_run: bool = False,
            inbox: Path | None = None, report=None) -> dict:
    """Mux, verify, then tidy up — in that order, and only in that order.

    `report(**fields)` is told the phase and percentage as it goes; the job
    runner passes one, a dry run does not need it."""
    report = report or (lambda **_: None)
    if inbox is None:
        raise PrepError("no inbox to check the plan against", 500)
    folder, video, target = _checked_plan(plan, inbox)
    # A video lying loose in the inbox has the inbox itself as its "folder".
    # Clearing that folder afterwards would sweep up every other download
    # waiting there and remove the inbox — so a loose film clears only what
    # is its own: the video and the sidecars the plan named. So does one of
    # a collection's films, or the rest of the collection would go with it.
    # Decided from the folder as it is now, never from the plan the browser
    # sent: the last film of a collection clears the whole folder.
    loose = folder == inbox.resolve() or len(_films(
        [f for f in folder.rglob("*") if f.is_file() and f.suffix.lower() in VIDEO_EXT
         and not any(part.startswith(".") for part in f.relative_to(folder).parts)])) > 1
    plan = {**plan, "tracks": _drop_unlabelled(plan["tracks"])}
    conflicts = _conflicts(plan["tracks"])
    if conflicts:
        raise PrepError("; ".join(conflicts))

    out_dir = dest_root / target
    output = out_dir / f"{target}.mkv"
    # Never replace a film that is already there. The destination defaults to
    # the real library when an area omits `library`, so a silent overwrite
    # here would destroy an original with no undo — and "a film with this
    # name already exists" is nearly always a duplicate download, not an
    # intended replacement. Refusing costs one manual step; guessing wrong
    # costs the file.
    if output.exists():
        raise PrepError(
            f"{output.name} already exists in {dest_root} "
            f"({output.stat().st_size / 1e9:.2f} GB) — remove or rename it first",
            409,
        )
    temp_path = folder / f".{target}.muxing.mkv"
    use_mkvmerge = have_mkvmerge()
    cmd = (build_remux_mkvmerge if use_mkvmerge else build_remux)(plan, temp_path)
    if dry_run:
        return {"command": cmd, "output": str(output), "temp": str(temp_path),
                "conflicts": conflicts}

    out_dir.mkdir(parents=True, exist_ok=True)
    temp = temp_path
    started = time.time()
    report(phase="muxing")
    res = _run_muxer(cmd, use_mkvmerge, report)
    # mkvmerge returns 1 for warnings with a perfectly good file; only >=2 is
    # a real failure. ffmpeg has no such distinction.
    if (res.returncode >= 2) if use_mkvmerge else (res.returncode != 0):
        _unlink(temp)
        _drop_if_empty(out_dir)
        tail = (res.stderr or res.stdout).decode("utf-8", "replace").strip().splitlines()[-4:]
        raise PrepError("mux failed: " + " | ".join(tail), 502)

    report(phase="verifying", percent=100)
    problems = verify(temp, plan)
    if problems:
        _unlink(temp)
        _drop_if_empty(out_dir)
        raise PrepError("mux produced the wrong file: " + "; ".join(problems), 502)

    report(phase="tidying")
    shutil.move(str(temp), str(output))
    plex.notify(output)

    # Only now is anything removed, and even then it is moved, not deleted:
    # the one irreversible step in this pipeline deserves an undo.
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
    moved = []
    if loose:
        trash = inbox.resolve() / TRASH_DIR / stamp / video.stem
        own = [video] + [Path(t["external"]).resolve() for t in plan["tracks"]
                         if isinstance(t, dict) and t.get("external")]
        for leftover in own:
            if leftover.is_file():
                trash.mkdir(parents=True, exist_ok=True)
                shutil.move(str(leftover), str(trash / leftover.name))
                moved.append(leftover.name)
    else:
        trash = folder.parent / TRASH_DIR / stamp / folder.name
        trash.mkdir(parents=True, exist_ok=True)
        for leftover in sorted(set(folder.rglob("*"))):
            if leftover.is_file():
                rel = leftover.relative_to(folder)
                (trash / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(leftover), str(trash / rel))
                moved.append(str(rel))
        shutil.rmtree(folder, ignore_errors=True)

    return {
        "muxer": "mkvmerge" if use_mkvmerge else "ffmpeg",
        "output": str(output),
        "size": output.stat().st_size,
        "seconds": round(time.time() - started, 1),
        "trashed": moved,
        "trash": str(trash),
    }


def _drop_if_empty(folder: Path) -> None:
    """The output folder is made before the mux starts, so a mux that fails
    leaves it behind empty — and an empty folder named after a film reads
    as a film that is there. rmdir refuses anything with content, which is
    exactly the guard wanted: this never removes a real film's folder."""
    try:
        folder.rmdir()
    except OSError:
        pass


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


# ── muxing with mkvmerge ─────────────────────────────────────────────────
def _mkv_ids(path: Path) -> dict[str, list[int]]:
    """mkvmerge's own track ids, grouped by type.

    Needed because mkvmerge and ffprobe do not number a file the same way:
    ffprobe reports cover art as a video stream and an attachment as a
    stream, mkvmerge counts neither as a track. Mapping by index between the
    two silently picks the wrong track on any file with either, so the plan
    is matched by (type, ordinal) — which both agree on."""
    res = subprocess.run(["mkvmerge", "-J", str(path)], capture_output=True, timeout=180)
    if res.returncode >= 2:
        raise PrepError(f"mkvmerge could not read {path.name}", 502)
    data = json.loads(res.stdout.decode("utf-8", "replace"))
    out: dict[str, list[int]] = {"video": [], "audio": [], "subtitles": []}
    for t in data.get("tracks", []):
        out.setdefault(t["type"], []).append(t["id"])
    return out


_MKV_KIND = {"video": "video", "audio": "audio", "subtitle": "subtitles"}
_MKV_OPTS = {"video": ("--video-tracks", "--no-video"),
             "audio": ("--audio-tracks", "--no-audio"),
             "subtitles": ("--subtitle-tracks", "--no-subtitles")}


def build_remux_mkvmerge(plan: dict, output: Path) -> list[str]:
    """The finished file, muxed by the tool that is actually built for MKV.

    `--sync` is a genuine per-track offset, so a film with three differently
    delayed tracks is still read once — ffmpeg's `-itsoffset` shifts a whole
    input and forces the source to be listed again per distinct delay. And
    chapters, attachments and cover art survive without being enumerated,
    because mkvmerge understands them as MKV structures rather than streams."""
    src = Path(plan["video"])
    ids = _mkv_ids(src)
    kept = [t for t in plan["tracks"] if t.get("keep")]

    cmd = ["mkvmerge", "-o", str(output), "--title", plan["target"]]
    select: dict[str, list[int]] = {"video": [], "audio": [], "subtitles": []}
    flags: list[str] = []

    for kind in ("video", "audio", "subtitle"):
        pool = ids.get(_MKV_KIND[kind], [])
        # Ordinal among the file's own tracks of this kind, cover art excluded
        # because mkvmerge does not count it as one.
        all_of_kind = [x for x in plan["tracks"]
                       if x["type"] == kind and not x.get("external")
                       and not x.get("cover_art")]
        for t in [x for x in kept if x["type"] == kind and not x.get("external")]:
            try:
                tid = pool[all_of_kind.index(t)]
            except (ValueError, IndexError):
                continue
            select[_MKV_KIND[kind]].append(tid)
            if kind == "video":
                # Without this the video track keeps the release name
                # ("Angels.Egg.1985.PC.1080p.BluRay.x265.HEVC.FLAC-SARTRE"),
                # which is exactly the noise this pipeline exists to strip.
                flags += ["--track-name", f"{tid}:"]
            else:
                code = t.get("language") or "und"
                flags += [
                    "--language", f"{tid}:{code}",
                    "--track-name", f"{tid}:{code}",
                    # English is the default track, as it is throughout this
                    # library -- not something worth asking about per film.
                    "--default-track", f"{tid}:{'yes' if code == 'eng' else 'no'}",
                    "--forced-track", f"{tid}:no",
                    "--compression", f"{tid}:none",
                    "--sync", f"{tid}:{int(t.get('delay_ms', 0))}",
                ]

    for mkv_kind, chosen in select.items():
        pick, drop = _MKV_OPTS[mkv_kind]
        cmd += ([pick, ",".join(str(x) for x in chosen)] if chosen else [drop])
    cmd += flags
    cmd += [str(src)]

    # Each external subtitle or audio file is its own input; inside it the
    # track is always 0.
    for t in kept:
        if not t.get("external"):
            continue
        code = t.get("language") or "und"
        cmd += [
            "--language", f"0:{code}",
            "--track-name", f"0:{code}",
            "--default-track", f"0:{'yes' if code == 'eng' else 'no'}",
            "--forced-track", "0:no",
            "--compression", "0:none",
            "--sync", f"0:{int(t.get('delay_ms', 0))}",
            t["external"],
        ]
    return cmd


# ── watching the staging folders ─────────────────────────────────────────
# A film appearing in an inbox should show up without anyone pressing
# refresh. Rather than have the browser re-scan on a timer -- which would
# mean an ffprobe per film every few seconds -- a thread takes a cheap
# fingerprint of the folders and bumps a counter when it changes. The SPA
# already polls /api/version once a second, so the counter is all it needs;
# the expensive scan then happens once, on demand, and is cached against the
# same fingerprint.
WATCH_SECONDS = 5

_version = 0
_signatures: dict[str, str] = {}
_scan_cache: dict[str, tuple[str, list[dict]]] = {}
_watch_lock = threading.Lock()


def version() -> int:
    with _watch_lock:
        return _version


# browse() answers, kept until something under their folder changes: a
# library of twenty thousand pictures takes over a second to walk, and the
# panel reads it again on every tab switch and every change anywhere.
# Each entry: (the area's root, the listing). `_browse_gen` moves on every
# forgetting, so a walk that a change overtook is not kept.
_browse_cache: dict[str, tuple[Path, list[dict]]] = {}
_browse_gen = 0
_browse_lock = threading.Lock()
# One walk per area at a time: a change reaches every open browser at once,
# and each asking for the listing must not start a walk of its own — twenty
# of them side by side kept the drive busy for half a minute, and the moves
# that caused them waited behind.
_walking: dict[str, threading.Lock] = {}


def _forget_browse(changed: Path | None = None) -> None:
    """Drop the kept listings that `changed` may be in (a folder inside
    one of them, or one holding it) — or every one, when it is not known
    where the change was."""
    global _browse_gen
    with _browse_lock:
        _browse_gen += 1
        for name, (root, _) in list(_browse_cache.items()):
            if changed is None or changed == root or changed in root.parents or root in changed.parents:
                del _browse_cache[name]


def _bump(changed: Path | None = None) -> None:
    """Announce a change this process made itself (somewhere under
    `changed`, when the caller knows where; anywhere, otherwise).

    The watcher only fingerprints the staging inboxes — walking the whole
    film and series libraries every five seconds over a network mount would
    cost far more than it is worth. Everything that renames or moves
    something calls this instead, so the panel refreshes immediately without
    anything being polled."""
    global _version
    _forget_browse(changed)
    with _watch_lock:
        _version += 1


def _signature(root: Path) -> str:
    """Names, sizes and mtimes — no ffprobe. Enough to notice a file added,
    removed, renamed or still being copied in."""
    h = hashlib.sha1()
    try:
        # A set for the same ntfs3 reason as browse(): repeats would change
        # the signature on every pass while anything is being written.
        for path in sorted(set(root.rglob("*"))):
            if path.name.startswith(".") or TRASH_DIR in path.parts:
                continue
            try:
                st = path.stat()
            except OSError:
                continue
            h.update(f"{path}|{st.st_size}|{st.st_mtime_ns}".encode())
    except OSError:
        return "unreadable"
    return h.hexdigest()


def _watch() -> None:
    global _version
    while True:
        changed = False
        # The set of folders itself, not only what is in them: a path
        # corrected in config.json, or a mount that has come back, should
        # reach the panel without anyone reloading the page.
        shape = json.dumps(sources(), sort_keys=True)
        with _watch_lock:
            if _signatures.get("\x00sources") != shape:
                _signatures["\x00sources"] = shape
                changed = True
        for name, cfg in areas().items():
            if not cfg["ready"]:
                continue
            sig = _signature(Path(cfg["inbox"]))
            with _watch_lock:
                if _signatures.get(name) != sig:
                    _signatures[name] = sig
                    changed = True
        if changed:
            _forget_browse()
            with _watch_lock:
                _version += 1
        time.sleep(WATCH_SECONDS)


def init() -> None:
    threading.Thread(target=_watch, daemon=True).start()
    _follow_libraries()


def _follow_libraries() -> None:
    """Every folder a tab shows, followed through inotify (fs_watch), so
    what lands in one from outside CyanHouse — a finished download, a copy
    over the network, a drive plugged back in — reaches the panel on its
    own: the film list is read again and the counter moves, so the open
    listings are too. A folder inside another one already followed is
    covered by that one."""
    from api.services import fs_watch, movies

    def changed(root: Path) -> None:
        movies.forget_listing()
        _bump(root)

    roots: list[Path] = []
    for p in sorted({Path(x["path"]) for x in sources() if x.get("path")}, key=lambda p: len(p.parts)):
        if not any(p == r or r in p.parents for r in roots):
            roots.append(p)
    for r in roots:
        fs_watch.follow(r, lambda r=r: changed(r))


def scan_area(name: str) -> list[dict]:
    """Every film waiting in one staging area, with its proposed plan —
    and whatever was already decided about it laid over the top.

    The analysis is cached against the folder fingerprint, so this stays
    cheap while nothing changes and re-probes the moment something does.
    The saved decisions are applied on every call instead, outside that
    cache: saving one changes nothing on disk that the fingerprint would
    notice, and a stale overlay would hand the queue last minute's choice."""
    # A music inbox holds songs, not films; its processing is music_prep's.
    if (areas().get(name) or {}).get("type") == "music":
        return []
    inbox, library = area(name)
    sig = _signature(inbox)
    with _watch_lock:
        hit = _scan_cache.get(name)
    if hit and hit[0] == sig:
        base = hit[1]
    else:
        base = []
        for candidate in scan(inbox):
            try:
                plan = analyse(candidate)
            except Exception as e:
                base.append({"folder": str(candidate.folder), "error": str(e)[:200],
                             "target": candidate.folder.name, "tracks": []})
                continue
            plan["area"] = name
            plan["destination"] = str(library)
            # So the player can stream it straight from the staging folder --
            # checking a subtitle's timing before committing the remux is the
            # entire reason this is in the same app as the player.
            plan["movie_id"] = movies._encode_id(Path(plan["video"]), name)
            # What its saved decisions are filed under: the file, not its path.
            try:
                plan["fingerprint"] = movies.fingerprint(Path(plan["video"]))
            except OSError:
                plan["fingerprint"] = ""
            base.append(plan)
        with _watch_lock:
            _scan_cache[name] = (sig, base)

    out = []
    for plan in base:
        fp = plan.get("fingerprint")
        if fp and not plan.get("error"):
            # Uploaded subtitles live in this service's own store, not in the
            # folder, so the fingerprint above never sees them come and go —
            # they are added on every call, like the saved decisions.
            plan = {**plan, "tracks": plan["tracks"] + _uploaded_tracks(plan)}
            plan = prep_configs.overlay(plan, prep_configs.get(fp))
            plan["tracks"] = _one_per_language(_drop_unlabelled(plan["tracks"]))
            plan["conflicts"] = _conflicts(plan["tracks"])
        out.append(plan)
    return out


def _uploaded_tracks(plan: dict) -> list[dict]:
    """Subtitles uploaded for this film in the player (api/services/
    movie_subs.py), as tracks of its plan — keyed like the player keys them,
    so the language picked in the track table lands on the right one.

    They carry `upload` (where the store keeps them) rather than `external`:
    every file a remux reads must be in the film's folder, so `stage_uploads`
    copies them in just before the mux."""
    fp = plan["fingerprint"]
    stem = Path(plan["video"]).stem
    out = []
    for rec in movie_subs.for_movie(fp):
        stored = movie_subs.path_for(fp, rec)
        if not stored.is_file():
            continue
        lang, flags = movies.parse_sub_name(rec["name"], stem)
        code = _code_for(lang) if lang else ""
        out.append({
            "key": f"uploaded:{rec['id']}", "type": "subtitle", "upload": str(stored),
            "codec": "vobsub" if rec.get("aux") else stored.suffix.lstrip("."),
            "label": f"{rec['name']} · uploaded",
            # No language means dropped, as the track table shows it.
            "keep": bool(code), "language": code, "language_guessed": bool(code),
            "flags": flags, "delay_ms": 0, "default": False,
        })
    return out


def stage_uploads(plan: dict) -> tuple[dict, list[Path]]:
    """The plan with each kept uploaded subtitle copied into the film's folder
    — a hidden file, which the scan ignores and clearing the folder after the
    remux takes with it. A VobSub's .sub goes along under the same stem,
    where the muxer looks for it. Returns the plan and the copies, for the
    caller to remove if the remux does not happen."""
    video = Path(plan["video"])
    tracks, copies = [], []
    for t in plan["tracks"]:
        if t.get("upload") and t.get("keep"):
            src = Path(t["upload"])
            copy = video.parent / f".{video.stem}.{t['key'].replace(':', '-')}{src.suffix}"
            shutil.copyfile(src, copy)
            copies.append(copy)
            aux = src.with_suffix(".sub")
            if src.suffix.lower() == ".idx" and aux.is_file():
                shutil.copyfile(aux, copy.with_suffix(".sub"))
                copies.append(copy.with_suffix(".sub"))
            t = {**t, "external": str(copy)}
        tracks.append(t)
    return {**plan, "tracks": tracks}, copies


def find_plan(area_name: str, fingerprint: str) -> dict | None:
    """One film's current plan, by fingerprint — found wherever it now sits
    in its inbox, since the folder may have been renamed since it was
    queued."""
    for plan in scan_area(area_name):
        if plan.get("fingerprint") == fingerprint and not plan.get("error"):
            return plan
    return None


def save_plan(area_name: str, plan: dict) -> dict:
    """Remember what was decided about a film. The plan comes from the
    browser, so it is checked against the inbox like any other: only a film
    that is really in there can have decisions filed for it."""
    inbox, _ = area(area_name)
    _, video = _checked_paths(plan, inbox)
    fp = movies.fingerprint(video)
    prep_configs.save(fp, plan, where=str(video))
    # What still blocks the remux, as of this plan: the list the page drew
    # at load time says nothing about the picks made since.
    return {"fingerprint": fp, "conflicts": _conflicts(_drop_unlabelled(plan.get("tracks") or []))}


# ── browsing a staging folder ────────────────────────────────────────────
# A staging folder is not just films: it holds the subtitles, the release
# notes, the poster the uploader threw in, and the junk. Deciding what to
# keep means being able to look at all of it, so the browser lists
# everything and classifies it by what can usefully be *shown*.
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
# What a browser's <audio> plays by itself.
AUDIO_EXT = {".mp3", ".flac", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wav"}
TEXT_EXT = {".srt", ".ass", ".ssa", ".vtt", ".idx", ".txt", ".nfo", ".md",
            ".json", ".xml", ".log", ".cfg", ".ini", ".sfv", ".url"}
TEXT_MAX_BYTES = 256 * 1024


def file_kind(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in VIDEO_EXT:
        return "video"
    if ext in IMAGE_EXT:
        return "image"
    if ext in AUDIO_EXT:
        return "audio"
    if ext in SUB_EXT or ext == ".sub":
        # .sub is the binary half of a VobSub pair; its .idx is the readable
        # one, so only that gets offered as text.
        return "subtitle" if ext != ".sub" else "binary"
    if ext in TEXT_EXT:
        return "text"
    return "binary"


# A folder someone downloaded into is not tidy: the film can sit loose in
# the root, or three levels down next to a "Subs" folder, a sample and a
# screenshot gallery. So nothing is assumed about the shape — the whole
# subtree is walked and handed over flat, and the panel rebuilds the tree
# from the paths. The cap is only there so that pointing an area at
# something enormous by mistake cannot hang the browser.
BROWSE_MAX_ENTRIES = 200000


# UNIQUE_NAMES: listing a folder on the library drive (ntfs3) while files
# are being created or renamed in it returns names more than once — measured
# at over a hundred times each for a folder of thousands mid-upload. Every
# listing here goes through a set before anything is counted.


def browse(area_name: str) -> list[dict]:
    """Everything in a browsable folder — the files *and* the folders —
    walked once and then kept (_browse_cache) until something under it
    changes. The entries are shared: callers copy before changing one."""
    root, _ = area(area_name)
    with _browse_lock:
        walking = _walking.setdefault(area_name, threading.Lock())
    with walking:
        # Whoever waited here most likely finds the walk they waited for.
        with _browse_lock:
            kept = _browse_cache.get(area_name)
            if kept and kept[0] == Path(root):
                return kept[1]
            gen = _browse_gen
        out = _browse(area_name)
        with _browse_lock:
            if _browse_gen == gen:
                _browse_cache[area_name] = (Path(root), out)
        return out


def _browse(area_name: str) -> list[dict]:
    """Everything in a browsable folder — the files *and* the folders.

    Folders are listed in their own right, not merely implied by the files
    under them: an empty one is still somewhere you can drop a file, and a
    tree that silently loses folders as they empty is a tree you cannot
    trust."""
    root, _ = area(area_name)
    out: list[dict] = []
    # Pictures and videos carry their width and height when they are known,
    # so a gallery can draw each tile at its shape before the thumbnail arrives.
    # Known = in the database a background scan keeps (image_dims); one it
    # has not seen yet wakes the scan, and the next listing has it.
    from api.services import image_dims
    dims = image_dims.known(root) if area_name in (":images", ":documents") else {}
    unknown_picture = False
    # Folder sizes are the sum of what is under them, accumulated as the
    # walk goes rather than re-walked per folder.
    sizes: dict[str, int] = {}
    counts: dict[str, int] = {}
    truncated = False
    # Each folder's entry by its path, so that once the walk reaches the
    # folder itself it can say whether it has an icon of its own.
    folder_entries: dict[str, dict] = {}

    for dirpath, dirnames, filenames in os.walk(root):
        here = Path(dirpath)
        # A folder with its own icon (folder_icon) carries the icon's time,
        # which the gallery puts in the URL it asks for it with.
        own = folder_entries.get(str(here.relative_to(root)))
        if own is not None and {n.lower() for n in filenames} & {".directory", "desktop.ini"}:
            icon = folder_icon(here)
            if icon:
                try:
                    own["icon"] = int(icon.stat().st_mtime)
                except OSError:
                    pass
        # Pruned in place, which is what stops os.walk descending into them.
        # Through a set: the ntfs3 driver hands the same names back over and
        # over when a folder changes while it is being read — an upload
        # landing in it, say — and every repeat would be counted (see
        # UNIQUE_NAMES).
        dirnames[:] = sorted(
            {d for d in dirnames if d != TRASH_DIR and listed(d)})
        if len(out) >= BROWSE_MAX_ENTRIES:
            truncated = True
            break

        for name in dirnames:
            rel = (here / name).relative_to(root)
            try:
                st = (here / name).stat()
            except OSError:
                continue
            out.append({
                "path": str(rel),
                "folder": str(rel.parent) if str(rel.parent) != "." else "",
                "name": name,
                "size": 0,          # filled in below, once its files are known
                "modified": int(st.st_mtime),
                "kind": "folder",
                "readable": False,
                "children": 0,
            })
            folder_entries[str(rel)] = out[-1]

        for name in sorted(set(filenames)):
            if not listed(name):
                continue
            path = here / name
            if not path.is_file():   # a broken symlink lists as a filename
                continue
            try:
                st = path.stat()
            except OSError:
                continue
            kind = file_kind(path)
            rel = path.relative_to(root)
            parent = str(rel.parent) if str(rel.parent) != "." else ""
            entry = {
                "path": str(rel),
                "folder": parent,
                "name": name,
                "size": st.st_size,
                "modified": int(st.st_mtime),
                "kind": kind,
                "readable": kind in ("text", "subtitle") and st.st_size <= TEXT_MAX_BYTES,
            }
            if kind in ("image", "video") and area_name in (":images", ":documents"):
                row = dims.get(str(path))
                if row and row[0] == st.st_size and row[1] == int(st.st_mtime):
                    if row[2] and row[3]:
                        entry["width"], entry["height"] = row[2], row[3]
                else:
                    unknown_picture = True
            # The Images and Documents libraries play their videos from the
            # file (prep.py's raw), not through the film player.
            if kind == "video" and area_name not in (":images", ":documents"):
                try:
                    entry["movie_id"] = movies._encode_id(path, area_name)
                except (ValueError, KeyError):
                    # A file the player cannot address is still worth listing —
                    # losing the whole folder listing because one id could not be
                    # built is a bad trade.
                    entry["kind"] = "binary"
                    entry["playable_error"] = "not reachable from a configured root"
            out.append(entry)

            # Every ancestor of this file grows by its size.
            walk = rel.parent
            while str(walk) != ".":
                key = str(walk)
                sizes[key] = sizes.get(key, 0) + st.st_size
                walk = walk.parent

    for entry in out:
        if entry["kind"] == "folder":
            entry["size"] = sizes.get(entry["path"], 0)
    for entry in out:
        if entry["folder"]:
            counts[entry["folder"]] = counts.get(entry["folder"], 0) + 1
    for entry in out:
        if entry["kind"] == "folder":
            entry["children"] = counts.get(entry["path"], 0)
    if truncated:
        print(f"prep: {area_name!r} has more than {BROWSE_MAX_ENTRIES} entries; listing truncated")
    if unknown_picture:
        image_dims.nudge()
    return out


def resolve_in_area(area_name: str, rel: str) -> Path:
    """A path inside a staging area, refusing anything that escapes it."""
    inbox, _ = area(area_name)
    root = inbox.resolve()
    try:
        path = (root / rel).resolve()
    except OSError as e:
        raise PrepError(f"bad path: {e}")
    if root != path and root not in path.parents:
        raise PrepError("path outside the staging area", 403)
    if not path.is_file():
        raise PrepError("no such file", 404)
    return path


def read_text(area_name: str, rel: str) -> dict:
    """A text file's contents for the viewer, with the same encoding
    tolerance uploads get — subtitles in the wild are rarely UTF-8."""
    path = resolve_in_area(area_name, rel)
    size = path.stat().st_size
    if size > TEXT_MAX_BYTES:
        raise PrepError(f"{path.name} is too large to display "
                        f"({size // 1024} KB)", 413)
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        enc, text = "utf-8 (replaced)", raw.decode("utf-8", "replace")
    return {"path": rel, "name": path.name, "size": size,
            "encoding": enc, "text": text}


def describe(area_name: str, rel: str) -> dict:
    """What can be said about a file that cannot be shown."""
    path = resolve_in_area(area_name, rel)
    st = path.stat()
    info: dict = {
        "path": rel, "name": path.name, "size": st.st_size,
        "modified": int(st.st_mtime), "kind": file_kind(path),
        "suffix": path.suffix.lower(),
    }
    # A media file can still say a lot about itself even when it is not the
    # film — a stray sample, an .idx, an audio-only extra.
    if file_kind(path) in ("video", "binary") and path.suffix.lower() in VIDEO_EXT | {".sub", ".sup"}:
        try:
            probe = _probe(path)
            info["duration"] = float(probe.get("format", {}).get("duration") or 0)
            info["streams"] = [
                {"type": s.get("codec_type"), "codec": s.get("codec_name"),
                 "language": (s.get("tags") or {}).get("language", ""),
                 "size": f"{s.get('width')}x{s.get('height')}" if s.get("width") else ""}
                for s in probe.get("streams", [])
            ]
        except Exception:
            pass
    return info


# ── moving between configured folders ────────────────────────────────────
def move_film(movie_id: str, to_key: str) -> dict:
    """Move a film's folder from wherever it is to another configured folder.

    Destinations are the same roots the panel browses — the library itself,
    any staging inbox, any staging output — so this is the one action that
    shuffles work between stages: a finished film into the library, or one
    that needs redoing back into an inbox.

    The *folder* moves, not the file, because a film here is a folder: the
    mkv plus whatever sidecars have not been embedded yet. A film sitting
    loose in a root has no folder to move, so the file goes on its own.

    It is a move, not a copy. An existing name at the destination is refused
    rather than merged or overwritten — that is nearly always the same film
    arriving twice, and guessing wrong costs the original."""
    src_file = movies.resolve(movie_id)
    roots = movies.roots()
    if to_key not in roots:
        known = ", ".join(repr(k) for k in roots)
        raise PrepError(f"unknown destination {to_key!r} (have: {known})", 404)

    # An inbox holds dirty downloads waiting to be prepared; putting a
    # finished film back into one would queue it for work it has already had.
    # Destinations are the libraries and the staging outputs only — and an
    # area's *name* is exactly the key of its inbox, which is what this
    # checks against.
    if to_key in areas():
        raise PrepError(
            f"{to_key!r} is a staging inbox — films move out of those, not into them",
            400)

    dest_root = roots[to_key].expanduser()
    if not dest_root.is_dir():
        raise PrepError(f"destination folder not found: {dest_root}", 503)

    # Which root is it in now? The longest matching one, so ".../inbox" wins
    # over a parent that also happens to be configured.
    source_root = None
    for root in roots.values():
        r = root.expanduser().resolve()
        if r == src_file.parent or r in src_file.parents:
            if source_root is None or len(str(r)) > len(str(source_root)):
                source_root = r
    if source_root is None:
        raise PrepError("that film is not inside a configured folder", 403)

    # The folder directly under the root is the unit that moves.
    rel = src_file.relative_to(source_root)
    moving = source_root / rel.parts[0]
    if moving.resolve() == dest_root.resolve():
        raise PrepError("that film is already there", 409)
    if source_root.resolve() == dest_root.resolve():
        raise PrepError("source and destination are the same folder", 409)

    dest = dest_root / moving.name
    if dest.exists():
        raise PrepError(
            f"{moving.name!r} already exists in {dest_root} — "
            f"remove or rename it first", 409)

    # shutil.move falls back to copy+delete across filesystems, which is what
    # makes this work when the library is on another disk.
    shutil.move(str(moving), str(dest))
    plex.notify(moving, dest)
    return {
        "moved": moving.name,
        "to": str(dest),
        "was_folder": moving.is_dir() if moving.exists() else True,
        "size": sum(p.stat().st_size for p in set(dest.rglob("*")) if p.is_file())
                if dest.is_dir() else dest.stat().st_size,
    }


# ── rearranging a folder from the panel ──────────────────────────────────
# Downloads arrive badly organised: the film three levels down, the
# subtitles in a "Subs" folder next to it, everything named after the
# release group. Fixing that by hand meant a shell; these two do it from the
# tree instead. Both are deliberately conservative — they never overwrite,
# never merge, and never leave the roots they were given.
def resolve_entry(area_name: str, rel: str, must_exist: bool = True) -> Path:
    """A file *or folder* inside a browsable root, refusing anything that
    escapes it. `resolve_in_area` is the file-only version, kept because the
    viewer endpoints genuinely only ever want files."""
    root, _ = area(area_name)
    root = root.resolve()
    rel = (rel or "").strip().strip("/")
    try:
        path = (root / rel).resolve()
    except OSError as e:
        raise PrepError(f"bad path: {e}")
    if root != path and root not in path.parents:
        raise PrepError("path outside the folder", 403)
    if must_exist and not path.exists():
        raise PrepError(f"no such file or folder: {rel}", 404)
    return path


# Characters a filename cannot carry here: the path separator, and the ones
# Windows refuses — the library is read by machines that are not this one.
_BAD_NAME_CHARS = set('/\\:*?"<>|')


def _check_name(name: str) -> str:
    name = (name or "").strip().rstrip(".")
    if not name:
        raise PrepError("a name is required")
    if name in (".", ".."):
        raise PrepError(f"{name!r} is not a name")
    bad = sorted(set(name) & _BAD_NAME_CHARS)
    if bad:
        raise PrepError(f"a name cannot contain {' '.join(bad)}")
    if any(ord(c) < 32 for c in name):
        raise PrepError("a name cannot contain control characters")
    if len(name.encode("utf-8")) > 255:
        raise PrepError("that name is too long for a filesystem")
    return name


def rename_entry(area_name: str, rel: str, new_name: str) -> dict:
    """Rename one file or folder in place. The name only — moving is the
    other function, and conflating them makes a typo in a path silently
    relocate something."""
    path = resolve_entry(area_name, rel)
    name = _check_name(new_name)
    if name == path.name:
        return {"path": rel, "renamed": False, "new_path": rel, "name": name}
    dest = path.parent / name
    if dest.exists():
        raise PrepError(f"{name!r} already exists in this folder", 409)
    path.rename(dest)
    _bump()
    plex.notify(path, dest)
    root, _ = area(area_name)
    new_rel = str(dest.resolve().relative_to(root.resolve()))
    return {"path": rel, "renamed": True, "new_path": new_rel, "name": name,
            "is_dir": dest.is_dir()}


def make_folder(area_name: str, parent_rel: str, name: str) -> dict:
    """Create an empty folder inside `parent_rel` ("" being the root)."""
    parent = resolve_entry(area_name, parent_rel)
    if not parent.is_dir():
        raise PrepError("new folders go inside a folder", 400)
    name = _check_name(name)
    dest = parent / name
    if dest.exists():
        raise PrepError(f"{name!r} already exists in this folder", 409)
    dest.mkdir()
    _bump()
    root, _ = area(area_name)
    return {"new_path": str(dest.resolve().relative_to(root.resolve())), "name": name}


# A file this small that clashes with one at the destination is compared
# byte for byte, and dropped when it is the same: a second copy of the same
# cover.jpg is not a question worth asking. Bigger ones are not read twice
# over a network mount just to find out.
SAME_FILE_MAX_BYTES = 2 * 1024 * 1024


def _same_small(a: Path, b: Path) -> bool:
    import filecmp
    try:
        if not (a.is_file() and b.is_file()):
            return False
        size = a.stat().st_size
        return size == b.stat().st_size and size <= SAME_FILE_MAX_BYTES \
            and filecmp.cmp(a, b, shallow=False)
    except OSError:
        return False


def _merge_into(src: Path, dst: Path) -> tuple[int, list[Path], int]:
    """Move everything in folder `src` into folder `dst`, folder by folder:
    what `dst` does not have yet moves in, a folder it has too is merged the
    same way, and a file it already has is never overwritten — it stays
    where it was, and is returned among the ones left, unless it is a small
    one identical to what is there (_same_small), which is simply dropped.
    Folders emptied on the way are removed. Returns (files moved, entries
    left behind, identical files dropped)."""
    moved, left, dropped = 0, [], 0
    # A set: the ntfs3 driver repeats names in a folder being changed, and
    # this one is being emptied as it is read (UNIQUE_NAMES).
    for entry in sorted(set(src.iterdir())):
        target = dst / entry.name
        if not target.exists():
            count = (sum(1 for p in set(entry.rglob("*")) if p.is_file())
                     if entry.is_dir() else 1)
            shutil.move(str(entry), str(target))
            moved += count
        elif entry.is_dir() and target.is_dir():
            m, l, d = _merge_into(entry, target)
            moved += m
            left += l
            dropped += d
        elif _same_small(entry, target):
            entry.unlink()
            dropped += 1
        else:
            left.append(entry)
    try:
        src.rmdir()
    except OSError:
        pass  # something was left in it
    return moved, left, dropped


def move_entry(from_area: str, from_rel: str, to_area: str, to_rel: str) -> dict:
    """Move a file or folder into another folder, possibly in another root.

    `to_rel` names the *destination folder*, "" being that root itself. The
    moved thing keeps its name — a move that also renames is two intentions
    in one gesture, and dragging is not precise enough to express the
    second.

    A folder moved onto one of the same name is merged into it (_merge_into):
    an artist's folder in the music library takes each new album as it comes,
    a film's folder takes the extra subtitles. Nothing already there is ever
    replaced here: a file the destination already has stays where it was and
    comes back as a conflict, for a person to settle (resolve_conflict)."""
    src = resolve_entry(from_area, from_rel)
    dst_dir = resolve_entry(to_area, to_rel)
    if not dst_dir.is_dir():
        raise PrepError("the destination is not a folder", 400)
    if src == dst_dir:
        raise PrepError("a folder cannot be moved into itself", 400)
    # Dragging a folder onto something inside it would move the destination
    # out from under the thing being moved.
    if src in dst_dir.parents:
        raise PrepError("a folder cannot be moved into itself", 400)
    if src.parent == dst_dir:
        raise PrepError(f"{src.name!r} is already there", 409)

    dest = dst_dir / src.name
    left: list[Path] = []
    merged = False
    dropped = 0
    if dest.exists():
        if src.is_dir() and dest.is_dir():
            merged = True
            _, left, dropped = _merge_into(src, dest)
        elif _same_small(src, dest):
            src.unlink()
            dropped = 1
        else:
            left = [src]
    else:
        # shutil.move copies and deletes when the two are on different
        # filesystems, which is what makes a staging folder on the local disk
        # able to feed a library on the network mount.
        shutil.move(str(src), str(dest))
    _bump()
    plex.notify(src, dest)
    root, _ = area(to_area)
    from_root, _ = area(from_area)
    return {
        "moved": src.name,
        "from": from_rel,
        "to_area": to_area,
        "new_path": str(dest.resolve().relative_to(root.resolve())),
        "is_dir": dest.is_dir(),
        "merged": merged,
        # Small files identical to one already there: dropped, not moved.
        "identical": dropped,
        "conflicts": [_conflict(p, from_root, src, dest, root) for p in left],
    }


def _conflict(p: Path, from_root: Path, src: Path, dest: Path, to_root: Path) -> dict:
    """One thing a move could not place because the destination has it: both
    sides, so a person can see which to keep."""
    there = dest / p.relative_to(src) if p != src else dest
    a, b = p.stat(), there.stat()
    return {
        "path": str(p.resolve().relative_to(from_root.resolve())),
        "dest": str(there.resolve().relative_to(to_root.resolve())),
        "size": a.st_size if p.is_file() else None,
        "modified": int(a.st_mtime),
        "dest_size": b.st_size if there.is_file() else None,
        "dest_modified": int(b.st_mtime),
        # A file against a folder (or the other way): only "keep both" works.
        "mixed": p.is_dir() != there.is_dir(),
    }


def resolve_conflict(from_area: str, rel: str, to_area: str, dest_rel: str,
                     action: str, upto: str = "") -> dict:
    """Settle one conflict a move reported. "replace" puts the incoming file
    where the existing one is (which is deleted); "keep" moves it in under a
    free name ("Song (2).mp3"). Folders the file leaves empty in its old
    place go too, up to `upto` — the folder that was being moved."""
    src = resolve_entry(from_area, rel)
    dest = resolve_entry(to_area, dest_rel, must_exist=False)
    if action == "replace":
        if src.is_dir() or dest.is_dir():
            raise PrepError("only a file can replace a file", 400)
        dest.unlink(missing_ok=True)
    elif action == "keep":
        n = 2
        base = dest
        while dest.exists():
            dest = base.with_name(f"{base.stem} ({n}){base.suffix}" if base.is_file() or src.is_file()
                                  else f"{base.name} ({n})")
            n += 1
    else:
        raise PrepError(f"unknown action {action!r}", 400)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dest))

    from_root, _ = area(from_area)
    stop = resolve_entry(from_area, upto, must_exist=False) if upto else None
    folder = src.parent
    while folder != from_root.resolve() and stop is not None and (folder == stop or stop in folder.parents):
        try:
            folder.rmdir()
        except OSError:
            break
        folder = folder.parent
    _bump()
    plex.notify(dest)
    to_root, _ = area(to_area)
    return {"path": rel, "new_path": str(dest.resolve().relative_to(to_root.resolve()))}


def delete_entry(area_name: str, rel: str, user: str | None = None) -> dict:
    """Delete a file, or a folder and everything in it. For good -- but in
    Documents and Images, to the bin of the user whose folder it is in
    (services/doc_bin.py, services/images_bin.py).

    Not moved to `.trash` like `execute` does with the sources it replaces:
    that exists because a remux can go wrong in ways you only notice later,
    while this is someone looking at a file and saying to remove it. The
    panel asks twice, and that is the whole safety net — which is why the
    count and the size come back, so the answer can say what actually went."""
    path = resolve_entry(area_name, rel)
    root, _ = area(area_name)
    root = root.resolve()
    if path == root:
        raise PrepError("that is the folder itself, not something in it", 400)
    if area_name == ":documents":
        # Documents: to the user's bin (services/doc_bin.py), not away.
        user, _, inner = rel.strip().strip("/").partition("/")
        from api.services import doc_bin
        try:
            done = doc_bin.to_bin(user, inner)
        except doc_bin.BinError as e:
            raise PrepError(str(e), e.status)
        _bump(path.parent)
        return {**done, "path": rel}
    if area_name == ":images":
        # To the bin of whoever's folder it is in (services/images_bin.py).
        owner, _, inner = rel.strip().strip("/").partition("/")
        from api.services import images_bin
        try:
            done = images_bin.to_bin(owner, inner)
        except images_bin.BinError as e:
            raise PrepError(str(e), e.status)
        _bump()
        plex.notify(path)
        return {**done, "path": rel}

    files = [p for p in set(path.rglob("*")) if p.is_file()] if path.is_dir() else [path]
    size = 0
    for p in files:
        try:
            size += p.stat().st_size
        except OSError:
            pass
    count = len(files)
    name = path.name
    was_dir = path.is_dir()

    if was_dir:
        shutil.rmtree(path)
    else:
        path.unlink()
    _bump()
    plex.notify(path)
    return {"removed": name, "path": rel, "is_dir": was_dir,
            "files": count, "size": size}


def _device_for(mount: Path) -> str:
    """The device behind a mount point, from /proc/mounts. Only used to name
    a mount whose own path has no useful last component — "/" being the one
    that matters here."""
    try:
        with open("/proc/mounts", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 2 and parts[1] == str(mount):
                    return Path(parts[0]).name
    except OSError:
        pass
    return ""


def disk_usage(area_name: str) -> dict:
    """Which disk this folder is on, and how much of it is left.

    Shown beside the search box because the question it answers — "can I
    still put a 40 GB remux here?" — is asked in front of the folder, not in
    a terminal. The name is the mount point's own last component, which is
    what these disks are actually called (/mnt/earth -> "earth")."""
    root, _ = area(area_name)
    root = root.resolve()
    usage = shutil.disk_usage(root)
    mount = root
    while not os.path.ismount(mount) and mount.parent != mount:
        mount = mount.parent
    return {
        "name": mount.name or _device_for(mount) or str(mount),
        "mount": str(mount),
        "path": str(root),
        "total": usage.total,
        "free": usage.free,
        "used": usage.used,
    }
