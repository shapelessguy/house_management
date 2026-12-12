"""Movie preparation — a plug-and-play router module.

Turns a "dirty" download in a staging folder into one clean MKV: correct
name from TMDb, every audio and subtitle track tagged and named with its
language code, per-track sync fixed, external subtitles folded in, junk
removed. See ``api/services/movie_prep.py`` for why it is built this way.

The films here are streamable through the existing /api/movies/stream (their
ids carry an ``@area/`` prefix), which is the point: you check a subtitle's
timing in the player, with the delay applied live, and only then commit a
remux you already know is right.

Contract picked up by ``api/main.py`` auto-discovery: ``router``, ``init()``
(starts the folder watcher) and ``versions()`` — the staging folders are
watched every few seconds and the counter bumps when their contents change,
so the SPA's existing once-a-second /api/version poll is enough to keep the
list honest without re-probing anything.
"""
import gzip
import json
from pathlib import Path
from urllib.parse import quote, unquote

from fastapi import APIRouter, Body, Depends, Form, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

from api.auth import has_permission, may_see_media, require_media_area, require_permission, require_user
from api.services import folder_access, movie_prep, movies, quota, remux_queue, tmdb, track_extract, zip_download

router = APIRouter(prefix="/api/prep", tags=["prep"], dependencies=[Depends(require_media_area)])

VERSION_NAMES = ["prep"]
PANEL = "media"  # same permission as the Movies panel it lives in


def init() -> None:
    movie_prep.init()
    remux_queue.init()
    # Keeps the pictures' sizes in step with the Images folder, for the
    # gallery (api/services/image_dims.py).
    from api.services import image_dims
    image_dims.start()


def versions(user: str | None) -> dict[str, int]:
    # Plus users.json's: who may see which folder changes the tabs too.
    from api import auth
    return {"prep": movie_prep.version() + auth.users_generation}


def _wrap(exc) -> HTTPException:
    return HTTPException(getattr(exc, "status_code", 400), str(exc))


@router.get("/areas")
async def list_areas(user: str = Depends(require_user)):
    """The staging folders from config.json, each flagged ready or not so
    the UI can say *why* an area is empty rather than just showing nothing.
    Only the ones this user may see (api/auth.py): the tabs follow from it."""
    areas = await run_in_threadpool(movie_prep.areas)
    sources = await run_in_threadpool(movie_prep.sources)
    sources = [x for x in sources if may_see_media(user, x["key"])]
    # Where each may send its things: the move rules, among what this user
    # sees — so the panel offers only moves the server will take.
    for x in sources:
        x["moves_to"] = [y["key"] for y in sources
                         if y["key"] != x["key"] and movie_prep.may_move_between(x["key"], y["key"])]
    return {"areas": [a for name, a in areas.items() if may_see_media(user, name)],
            "sources": sources,
            "tmdb": tmdb.configured(),
            # Sent with the areas so the track editor can offer a picker
            # rather than a free-text box -- a typo there is a track the
            # muxer refuses, discovered only at the end of a mux.
            "languages": movie_prep.language_options(),
            # The folder "Extract tracks" writes into, when this user may
            # write there; absent, the button is not offered.
            "extract_to": _extract_target(user),
            }


def _extract_target(user: str) -> str | None:
    key = track_extract.output_key()
    if key is None:
        return None
    try:
        may_change(user, key)
    except HTTPException:
        return None
    return key


@router.get("/scan")
async def scan_area(area: str = Query(...), _user: str = Depends(require_user)):
    try:
        return {"area": area, "films": await run_in_threadpool(movie_prep.scan_area, area)}
    except movie_prep.PrepError as e:
        raise _wrap(e)


@router.get("/identify")
async def identify(
    title: str = Query(..., min_length=1),
    year: str = Query(""),
    _user: str = Depends(require_user),
):
    """Ask TMDb what this film is. Deliberately separate from /scan: the scan
    is offline and fast, the lookup is a network call the user triggers."""
    try:
        return await run_in_threadpool(tmdb.identify, title, year)
    except tmdb.TmdbError as e:
        raise _wrap(e)


@router.post("/execute", status_code=202)
async def execute(
    area: str = Query(...),
    plan: dict = Body(...),
    user: str = Depends(require_user),
):
    """Queue one film for remuxing, and save the plan it was queued with.

    Always accepted when the film *can* be remuxed — the queue runs them in
    order — and refused at once when it cannot (not identified, a name
    already taken), so the answer is never a job that fails a second later.

    Allowed wherever moving is: it takes a film out of an inbox and puts the
    result in that inbox's own output, which is a move within its workspace."""
    may_move(user, area, movie_prep.output_of(area))
    try:
        return await run_in_threadpool(remux_queue.enqueue, area, plan, user)
    except movie_prep.PrepError as e:
        raise _wrap(e)


@router.post("/remux_all", status_code=202)
async def remux_all(area: str = Query(...), user: str = Depends(require_user)):
    """Queue every film in an inbox that is ready, and say why each of the
    rest is not."""
    may_move(user, area, movie_prep.output_of(area))
    try:
        return await run_in_threadpool(remux_queue.enqueue_all, area, user)
    except movie_prep.PrepError as e:
        raise _wrap(e)


@router.post("/convert_mp3", status_code=202)
async def convert_mp3(
    area: str = Query(...),
    paths: list[str] = Body(..., embed=True),
    user: str = Depends(require_user),
):
    """Queue the FLAC files among `paths` for conversion to MP3: each MP3
    replaces its FLAC. Anyone who may add files where they are may ask."""
    may_change(user, area)
    for path in paths:
        _shared(user, area, path, "add")
        _not_encrypted(area, path)
    try:
        return await run_in_threadpool(remux_queue.enqueue_convert, area, paths, user)
    except movie_prep.PrepError as e:
        raise _wrap(e)


@router.post("/extract_tracks", status_code=202)
async def extract_tracks(
    area: str = Query(...),
    paths: list[str] = Body(..., embed=True),
    user: str = Depends(require_user),
):
    """Queue the videos among `paths` to have every audio and subtitle track
    copied out into the extraction folder, in the same folders as here.
    Anyone who may see them and write into that folder may ask."""
    key = track_extract.output_key()
    if key is None:
        raise HTTPException(503, "no extraction folder configured (extract_to in config.json)")
    may_change(user, key)
    for path in paths:
        _shared(user, area, path, "see")
        _not_encrypted(area, path)
    try:
        return await run_in_threadpool(remux_queue.enqueue_extract, area, paths, user)
    except movie_prep.PrepError as e:
        raise _wrap(e)


@router.get("/jobs")
async def remux_jobs(user: str = Depends(require_user)):
    """The queue: what is running, what is waiting, and what has finished —
    in the folders this user may see."""
    return {"jobs": _visible_jobs(user)}


def _visible_jobs(user: str) -> list[dict]:
    return [j for j in remux_queue.jobs() if may_see_media(user, j.get("area", ""))]


@router.delete("/jobs/{job_id}")
async def remove_job(job_id: str, user: str = Depends(require_user)):
    """Drop a queued remux, stop a running one, or clear a finished one.
    Whoever may queue in that area may take out of it."""
    try:
        where, kind = remux_queue.job_area(job_id), remux_queue.job_kind(job_id)
        if kind == "convert":
            may_change(user, where)
        elif kind == "extract":
            _may_see(user, where)
            may_change(user, track_extract.output_key() or where)
        else:
            may_move(user, where, movie_prep.output_of(where))
        return await run_in_threadpool(remux_queue.remove, job_id)
    except movie_prep.PrepError as e:
        raise _wrap(e)


@router.post("/jobs/clear")
async def clear_jobs(user: str = Depends(require_user)):
    """Forget every finished remux. The queue itself is untouched."""
    await run_in_threadpool(remux_queue.clear_finished)
    return {"jobs": _visible_jobs(user)}


@router.put("/plan")
async def save_plan(
    area: str = Query(...),
    plan: dict = Body(...),
    user: str = Depends(require_user),
):
    """Remember what was decided about a film — its name, and which tracks it
    keeps, in which language, at what delay. Sent on every change, so the
    decisions outlive the tab they were made in, and a queued remux uses the
    latest of them when its turn comes."""
    may_change(user, area)
    try:
        return await run_in_threadpool(movie_prep.save_plan, area, plan)
    except movie_prep.PrepError as e:
        raise _wrap(e)


@router.post("/preview")
async def preview(
    area: str = Query(...),
    plan: dict = Body(...),
    _user: str = Depends(require_user),
):
    """The exact command that would run, and anything still blocking it.
    Cheap, and it makes the mux inspectable before it touches a file."""
    try:
        inbox, library = movie_prep.area(area)
        return await run_in_threadpool(movie_prep.execute, plan, library, True, inbox)
    except movie_prep.PrepError as e:
        raise _wrap(e)


@router.get("/files")
async def list_files(request: Request, area: str = Query(...), user: str = Depends(require_user)):
    """Everything in the staging folder, not just the films — the subtitles,
    the release notes and the junk all have to be visible to be judged. In
    Images and Documents libraries, only the folders this user may see, each
    with its `access` (folder_access)."""
    try:
        if folder_access.shared(area):
            await run_in_threadpool(folder_access.ensure_home, user, area)
        files = await run_in_threadpool(movie_prep.browse, area)
        if folder_access.shared(area):
            files = await run_in_threadpool(folder_access.filter_listing, user, area, files)
        # A library of twenty thousand pictures is megabytes of JSON, about a
        # tenth of that compressed — sent over the internet as often as not.
        body = await run_in_threadpool(
            lambda: json.dumps({"area": area, "files": files}, ensure_ascii=False).encode())
        headers = {"Vary": "Accept-Encoding"}
        if len(body) > 4096 and "gzip" in request.headers.get("accept-encoding", ""):
            body = await run_in_threadpool(gzip.compress, body, 5)
            headers["Content-Encoding"] = "gzip"
        return Response(body, media_type="application/json", headers=headers)
    except movie_prep.PrepError as e:
        raise _wrap(e)


@router.get("/folders")
async def list_folders(area: str = Query(...), user: str = Depends(require_user)):
    """Only the folders of a library this user may see, each with its
    `access` (and `vault`) -- what a destination picker needs (the phone
    app's "Send to CyanHouse"), without the megabytes of pictures /files
    would send."""
    try:
        if folder_access.shared(area):
            await run_in_threadpool(folder_access.ensure_home, user, area)
        folders = [f for f in await run_in_threadpool(movie_prep.browse, area) if f.get("kind") == "folder"]
        if folder_access.shared(area):
            folders = await run_in_threadpool(folder_access.filter_listing, user, area, folders)
        top = await run_in_threadpool(folder_access.access, user, area, "") if folder_access.shared(area) else None
        return {"area": area, "top": top,
                "folders": [{k: f[k] for k in ("path", "name", "access", "vault") if k in f} for f in folders]}
    except movie_prep.PrepError as e:
        raise _wrap(e)


@router.get("/text")
async def read_text(area: str = Query(...), path: str = Query(...),
                    user: str = Depends(require_user)):
    _shared(user, area, path, "see")
    _not_encrypted(area, path)
    try:
        return await run_in_threadpool(movie_prep.read_text, area, path)
    except movie_prep.PrepError as e:
        raise _wrap(e)


@router.get("/info")
async def file_info(area: str = Query(...), path: str = Query(...),
                    user: str = Depends(require_user)):
    _shared(user, area, path, "see")
    _not_encrypted(area, path)
    try:
        return await run_in_threadpool(movie_prep.describe, area, path)
    except movie_prep.PrepError as e:
        raise _wrap(e)


# What a document may be opened as in the browser. Anything else — HTML,
# SVG, whatever someone uploaded — comes down as a file to save, never as a
# page of this site: a page could act as whoever opens it.
# Videos a browser plays by itself, as the Images viewer and the Documents
# panel show them. Any other (.avi, .mpg, ...) has to be converted to MP4.
BROWSER_VIDEO = {".mp4", ".m4v", ".webm", ".mov"}
INLINE_DOCUMENTS = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".txt",
                    ".mp3", ".m4a", ".ogg", ".wav", ".flac", ".opus", ".aac"} | BROWSER_VIDEO


@router.get("/raw")
async def raw_file(area: str = Query(...), path: str = Query(...),
                   download: bool = Query(False),
                   user: str = Depends(require_user)):
    """The bytes, for things a browser can render itself: images, audio and
    the videos it plays natively (BROWSER_VIDEO) — both seek through Range
    requests, which FileResponse answers. In
    Documents, any file: opened in the browser when it is a kind that is
    safe to (INLINE_DOCUMENTS), otherwise, or with `download`, saved."""
    _shared(user, area, path, "see")
    try:
        resolved = await run_in_threadpool(movie_prep.resolve_in_area, area, path)
    except movie_prep.PrepError as e:
        raise _wrap(e)
    if area == DOCUMENTS:
        # In an encrypted folder: the bytes as stored, for the browser or the
        # app to decrypt -- never anything shown as it is.
        encrypted = folder_access.vault_of(area, path) is not None
        inline = not download and not encrypted and resolved.suffix.lower() in INLINE_DOCUMENTS
        return FileResponse(
            resolved, filename=resolved.name, content_disposition_type="inline" if inline else "attachment",
            media_type="application/octet-stream" if encrypted
            else "text/plain; charset=utf-8" if resolved.suffix.lower() == ".txt" else None,
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
    kind = movie_prep.file_kind(resolved)
    if not (kind in ("image", "audio") or (kind == "video" and resolved.suffix.lower() in BROWSER_VIDEO)):
        raise HTTPException(415, "only images, audio and browser-playable videos are served raw")
    return FileResponse(resolved, headers={"Cache-Control": "no-store"})


@router.post("/download")
async def download(area: str = Form(...), paths: str = Form(...),
                   user: str = Depends(require_user)):
    """The picked files and folders, saved: one file as it is, anything
    more as one ZIP (zip_download), each folder in it with what it holds.

    A form post rather than a fetch, so the browser's own download takes
    it — with its progress, and without holding the whole thing in the
    page — and so a long selection does not have to fit in a URL. `paths`
    is a JSON list."""
    _may_see(user, area)
    try:
        picked = [p.strip("/") for p in json.loads(paths) if isinstance(p, str) and p.strip("/")]
    except ValueError:
        raise HTTPException(400, "paths: a JSON list")
    if not picked:
        raise HTTPException(400, "nothing picked")
    roots = []
    for rel in dict.fromkeys(picked):
        _shared(user, area, rel, "see")
        _not_encrypted(area, rel)
        try:
            path = await run_in_threadpool(movie_prep.resolve_entry, area, rel)
        except movie_prep.PrepError as e:
            raise _wrap(e)
        roots.append((path, path.name))
    if len(roots) == 1 and roots[0][0].is_file():
        return FileResponse(roots[0][0], filename=roots[0][1], content_disposition_type="attachment",
                            headers={"Cache-Control": "no-store"})

    root, _ = movie_prep.area(area)
    root = root.resolve()

    def allowed(f) -> bool:
        if not folder_access.shared(area):
            return True
        rel = f.relative_to(root).as_posix()
        return (not any(p in folder_access.PROTECTED for p in rel.split("/"))
                and folder_access.can(user, area, rel, "see"))

    files = await run_in_threadpool(zip_download.entries, roots, allowed)
    if not files:
        raise HTTPException(404, "nothing in that to download")
    # Named after the one folder picked, or the folder the picks are in.
    name = roots[0][1] if len(roots) == 1 else (Path(picked[0]).parent.name or movie_prep.folder_name(area))
    return StreamingResponse(
        zip_download.stream(files), media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name + '.zip')}",
                 "Cache-Control": "no-store"})


@router.get("/thumb")
async def thumb(area: str = Query(...), path: str = Query(...), w: int = Query(400, ge=32, le=2000),
                user: str = Depends(require_user)):
    """A small JPEG of a picture, for galleries (api/services/thumbs.py) --
    or, for a folder, its own icon as a PNG."""
    _shared(user, area, path, "see")
    _not_encrypted(area, path)
    from api.services import thumbs
    try:
        out = await run_in_threadpool(thumbs.thumbnail, area, path, w)
    except movie_prep.PrepError as e:
        raise _wrap(e)
    # The page puts the picture's time in the URL (`v`), so a browser may
    # keep this: a changed picture is asked for under a new URL.
    return FileResponse(out, media_type="image/png" if out.suffix == ".png" else "image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400"})


@router.put("/folder-icon")
async def set_folder_icon(request: Request, area: str = Query(...), path: str = Query(...),
                          folder: str | None = Query(None),
                          x: float | None = Query(None, ge=0, le=1), y: float | None = Query(None, ge=0, le=1),
                          user: str = Depends(require_user)):
    """Make `path` -- a picture, or a folder with an icon -- the icon of
    `folder` (by default the folder `path` is in), for Dolphin, Windows and
    the gallery (api/services/folder_icons.py). A picture gives its middle
    square, or with `x` and `y` the square the viewer placed on it (where
    along its width and height, 0 to 1). A video gives its thumbnail, or
    the JPEG in the body: the frame the viewer showed. Only someone who
    may see `path` and manages `folder` may."""
    _shared_area(area)
    path = path.strip("/")
    target = path.rpartition("/")[0] if folder is None else folder.strip("/")
    if not target:
        raise HTTPException(400, "the top has no icon of its own")
    _not_encrypted(area, path)
    _not_encrypted(area, target)
    _shared(user, area, path, "see")
    _shared(user, area, target, "manage")
    from api.services import folder_icons
    try:
        at = (x if x is not None else 0.5, y if y is not None else 0.5) if (x, y) != (None, None) else None
        frame = await request.body() or None
        return await run_in_threadpool(folder_icons.set_icon, area, path, target, at, frame)
    except movie_prep.PrepError as e:
        raise _wrap(e)


@router.put("/poster")
async def set_poster(request: Request, area: str = Query(...), path: str = Query(...),
                     user: str = Depends(require_user)):
    """Make the JPEG in the body the thumbnail of a video in Images or
    Documents -- the frame the page shows when it is paused; an empty body
    goes back to the video's first frame. Only its owner may."""
    _shared_area(area)
    _not_encrypted(area, path)
    try:
        resolved = movie_prep.resolve_in_area(area, path)
    except movie_prep.PrepError as e:
        raise _wrap(e)
    if movie_prep.file_kind(resolved) != "video":
        raise HTTPException(400, "only a video has a picked thumbnail")
    if not await run_in_threadpool(folder_access.owns_file, user, area, path):
        raise HTTPException(403, "only the video's owner can change its thumbnail")
    body = await request.body()
    try:
        pid = await run_in_threadpool(folder_access.set_video_poster, area, path, body or None)
    except folder_access.AccessError as e:
        raise HTTPException(e.status_code, str(e))
    movie_prep._bump()
    return {"poster": pid}


@router.get("/space")
async def disk_space(area: str = Query(...), user: str = Depends(require_user)):
    """The disk this folder lives on: what it is called, and how full. In
    Images and Documents instead the user's own space there (quota.py):
    `total` their allocation, `free` what they may still put there."""
    if quota.applies(area):
        f = await run_in_threadpool(quota.free, area, user)
        return {"quota": True, "name": "", "mount": "", "path": "",
                "total": f["given"], "free": f["free"], "used": f["used"]}
    try:
        return await run_in_threadpool(movie_prep.disk_usage, area)
    except movie_prep.PrepError as e:
        raise _wrap(e)


# Who may change what.
#
# A staging area with an inbox is a workspace: its two folders — the work
# waiting and the work done — are open to anyone who can see them. Rename,
# delete, upload, reorganise, remux, and move freely *between those two*.
# What needs the publish permission is everything past that: sending work to
# another area, and any change to a folder that is not part of a workspace
# (the film library, the series library, any output-only entry). That is the
# shelf, not the workbench.
#
# Looking is always open: browsing, reading, playing.
def _publisher(user: str) -> bool:
    return has_permission(user, "publish")


def _may_see(user: str, *areas: str) -> None:
    """A folder not in the user's media list (api/auth.py) is not there for
    them — whichever way the area arrived (a query, an upload's metadata, a
    job's own)."""
    if not all(may_see_media(user, a) for a in areas):
        raise HTTPException(403, "not permitted to see that folder")


IMAGES = ":images"
DOCUMENTS = ":documents"


def _shared(user: str, area: str, path: str, need: str) -> None:
    """In the Images and Documents libraries, each folder has its own rule
    (folder_access): `need` ("see", "add", "manage") on `path` — a folder by
    its own rule, a file by its folder's. Other folders are not judged here."""
    if not folder_access.shared(area):
        return
    if any(part in folder_access.PROTECTED for part in path.split("/")):
        raise HTTPException(403, "that file is the server's own")
    try:
        folder_access.require(user, area, path, need)
    except folder_access.AccessError as e:
        raise HTTPException(e.status_code, str(e))


def _not_home(area: str, path: str) -> None:
    """A user's own folder of Documents or Images is where it is: things in
    it change, it does not (folder_access)."""
    rel = path.strip("/")
    if folder_access.shared(area) and rel and "/" not in rel:
        raise HTTPException(403, "a user's own folder cannot be renamed, moved or deleted")


def _not_protected(area: str, name: str) -> None:
    """A new name (a rename, a folder, an upload) that is not one of the
    server's own files."""
    if folder_access.shared(area) and any(p in folder_access.PROTECTED for p in name.split("/")):
        raise HTTPException(403, "that name is the server's own")


def _not_encrypted(area: str, path: str) -> None:
    """What the server would have to read to answer: nothing in an
    encrypted folder is readable to it (VAULT.md)."""
    if folder_access.vault_of(area, path) is not None:
        raise HTTPException(403, "that is in an encrypted folder: open it in the browser or the app")


def _same_vault(area: str, path: str, to_area: str, to: str) -> None:
    """Nothing crosses into or out of an encrypted folder (or between two):
    encrypted and plain files would mix. A whole vault may move -- it takes
    everything in it along -- as long as it does not land in another."""
    src = folder_access.vault_of(area, path)
    if src == path:
        src = None
    if src != folder_access.vault_of(to_area, to):
        raise HTTPException(403, "things go into or out of an encrypted folder only by uploading or downloading them")


def may_change(user: str, area: str) -> None:
    """Rename, delete, upload, move within — anything that stays in `area`.
    In the Images and Documents libraries the folder's own rule decides
    instead (_shared), checked by each endpoint against the path it touches."""
    _may_see(user, area)
    if folder_access.shared(area):
        return
    if _publisher(user) or movie_prep.workspace_of(area):
        return
    raise HTTPException(403, "outside a staging workspace, changes need the publish permission")


def may_move(user: str, from_area: str, to_area: str) -> None:
    """A move changes both ends, so both are judged: without the publish
    permission, both have to be halves of the same workspace. And for
    everyone, the folders' move rules (movie_prep.may_move_between) have to
    allow it."""
    _may_see(user, from_area, to_area)
    if not movie_prep.may_move_between(from_area, to_area):
        raise HTTPException(
            403, f"{movie_prep.folder_name(from_area)} cannot be moved into {movie_prep.folder_name(to_area)}")
    if _publisher(user) or (from_area == to_area and folder_access.shared(from_area)):
        return
    here = movie_prep.workspace_of(from_area)
    if not here:
        raise HTTPException(403, "outside a staging workspace, changes need the publish permission")
    if movie_prep.workspace_of(to_area) != here:
        raise HTTPException(
            403, "without the publish permission, things move only within their own workspace")


@router.post("/rename")
async def rename_entry(
    area: str = Query(...),
    path: str = Query(...),
    name: str = Query(..., min_length=1, max_length=255),
    user: str = Depends(require_user),
):
    """Rename one file or folder where it sits."""
    may_change(user, area)
    _shared(user, area, path, "manage")
    _not_home(area, path)
    _not_protected(area, name)
    try:
        done = await run_in_threadpool(movie_prep.rename_entry, area, path, name)
    except movie_prep.PrepError as e:
        raise _wrap(e)
    if folder_access.shared(area):
        await run_in_threadpool(folder_access.moved_poster, area, path, area, done["new_path"])
    return done


@router.post("/mkdir")
async def make_folder(
    area: str = Query(...),
    path: str = Query("", description="the folder to create it in; '' is the root"),
    name: str = Query(..., min_length=1, max_length=255),
    user: str = Depends(require_user),
):
    """Create an empty folder. In the Images and Documents libraries it is
    the owner's of the folder it is made in, whoever makes it."""
    may_change(user, area)
    _shared(user, area, path, "add")
    _not_protected(area, name)
    try:
        return await run_in_threadpool(movie_prep.make_folder, area, path, name)
    except movie_prep.PrepError as e:
        raise _wrap(e)


async def _room(check) -> None:
    """Run a quota check (api/services/quota.py) off the event loop: a 507
    when what is moved does not fit in the space it would take."""
    try:
        await run_in_threadpool(check)
    except quota.QuotaError as e:
        raise HTTPException(e.status_code, str(e))
    except movie_prep.PrepError as e:
        raise _wrap(e)


@router.post("/movepath")
async def move_entry(
    area: str = Query(..., description="the area the thing is in now"),
    path: str = Query(..., description="what to move, relative to that area"),
    to_area: str = Query(..., description="the area to move it into"),
    to: str = Query("", description="destination folder in that area; '' is its root"),
    user: str = Depends(require_user),
):
    """Move a file or folder into another folder — the drag-and-drop in the
    tree. Both ends are checked: taking something out of a folder is as much
    a change to it as putting something in."""
    may_move(user, area, to_area)
    _shared(user, area, path, "manage")
    _not_home(area, path)
    _shared(user, to_area, to, "add")
    _same_vault(area, path, to_area, to)
    await _room(lambda: quota.moving_in(user, area, path, to_area, to))
    try:
        done = await run_in_threadpool(movie_prep.move_entry, area, path, to_area, to)
    except movie_prep.PrepError as e:
        raise _wrap(e)
    if folder_access.shared(area):
        await run_in_threadpool(folder_access.moved_poster, area, path, to_area, done["new_path"])
    return done


@router.post("/resolve")
async def resolve_conflict(
    area: str = Query(..., description="where the file is now"),
    path: str = Query(...),
    to_area: str = Query(...),
    dest: str = Query(..., description="the path it clashed with, in to_area"),
    action: str = Query(..., pattern="^(replace|keep)$"),
    upto: str = Query("", description="the folder that was being moved"),
    user: str = Depends(require_user),
):
    """Settle a file a move left behind because the destination had one of
    the same name: replace that one, or keep both."""
    may_move(user, area, to_area)
    _shared(user, area, path, "manage")
    _not_home(area, path)
    _shared(user, to_area, dest.rpartition("/")[0], "manage" if action == "replace" else "add")
    _same_vault(area, path, to_area, dest.rpartition("/")[0])

    def room():
        old = movie_prep.resolve_entry(to_area, dest, must_exist=False)
        replacing = quota.tree_size(old) if action == "replace" and old.exists() else 0
        quota.moving_in(user, area, path, to_area, dest.rpartition("/")[0], replacing)
    await _room(room)
    try:
        return await run_in_threadpool(
            movie_prep.resolve_conflict, area, path, to_area, dest, action, upto)
    except movie_prep.PrepError as e:
        raise _wrap(e)


@router.post("/delete")
async def delete_entry(
    area: str = Query(...),
    path: str = Query(...),
    user: str = Depends(require_user),
):
    """Delete a file, or a folder and everything under it: to the bin in
    Documents and Images, for good elsewhere — the panel asks twice."""
    may_change(user, area)
    _shared(user, area, path, "manage")
    _not_home(area, path)
    try:
        done = await run_in_threadpool(movie_prep.delete_entry, area, path, user)
    except movie_prep.PrepError as e:
        raise _wrap(e)
    if folder_access.shared(area):
        # A video's own thumbnail stays while it is in the bin, to come back with it.
        if not done.get("bin"):
            await run_in_threadpool(folder_access.moved_poster, area, path, None, None)
    return done


@router.post("/move")
async def move_film(
    id: str = Query(...),
    to: str = Query(..., description="destination source key, e.g. ':movies' for the library"),
    user: str = Depends(require_permission("publish")),
):
    """Move a film's folder to another configured folder.

    Gated on its own permission: every other action here stays inside a
    staging folder, and this one can put a file into the real library."""
    raw = unquote(id)
    from_key = movies.id_area(raw)
    may_move(user, from_key, to)
    try:
        return await run_in_threadpool(movie_prep.move_film, id, to)
    except (movie_prep.PrepError, movies.MovieError) as e:
        raise _wrap(e)


# ── who sees a folder (Images and Documents libraries) ─────────────────────
def _shared_area(area: str) -> None:
    if not folder_access.shared(area):
        raise HTTPException(404, "that library has no sharing")


@router.get("/access")
async def get_access(path: str = Query(..., min_length=1), area: str = Query(IMAGES),
                     user: str = Depends(require_user)):
    """A folder's sharing, as its owner sets it: its own rule, what that
    comes to, and who it can be shared with."""
    _shared_area(area)
    _shared(user, area, path, "see")
    return {
        "path": path,
        "rule": await run_in_threadpool(folder_access.rule_here, area, path),
        "access": await run_in_threadpool(folder_access.access, user, area, path),
        "users": folder_access.users(area),
    }


@router.put("/access")
async def put_access(
    path: str = Query(..., min_length=1),
    body: dict = Body(...),
    area: str = Query(IMAGES),
    user: str = Depends(require_user),
):
    """Set who sees a folder: {"visibility": "public"|"shared"|"private"|null,
    "people": {"<user>": "see"|"add"|"manage"}}. null follows the folder above.
    Only the folder's owner may."""
    _shared_area(area)
    try:
        out = await run_in_threadpool(
            folder_access.set_rule, user, area, path, body.get("visibility"), body.get("people") or {})
    except folder_access.AccessError as e:
        raise HTTPException(e.status_code, str(e))
    movie_prep._bump()
    return out


# ── encrypted folders (Documents; VAULT.md) ────────────────────────────────
@router.post("/vault")
async def make_vault(
    path: str = Query("", description="the folder to create it in; '' is the root"),
    name: str = Query(..., min_length=1, max_length=255),
    body: dict = Body(...),
    user: str = Depends(require_user),
):
    """A new encrypted folder, `name` in `path`, with its vault file (made
    in the browser: it holds nothing the server can decrypt). It is its
    maker's, private for good."""
    area = DOCUMENTS
    may_change(user, area)
    _shared(user, area, path, "add")
    if folder_access.vault_of(area, path) is not None:
        raise HTTPException(400, "an encrypted folder cannot go inside another")
    try:
        folder_access._check_vault_file(body)
        made = await run_in_threadpool(movie_prep.make_folder, area, path, name)
        return {**made, "access": await run_in_threadpool(folder_access.make_vault, user, area, made["new_path"], body)}
    except movie_prep.PrepError as e:
        raise _wrap(e)
    except folder_access.AccessError as e:
        raise HTTPException(e.status_code, str(e))


@router.get("/vault")
async def get_vault(path: str = Query(..., min_length=1), user: str = Depends(require_user)):
    """An encrypted folder's vault file, for the browser or the app to unlock."""
    _shared(user, DOCUMENTS, path, "see")
    if folder_access.vault_of(DOCUMENTS, path) != path:
        raise HTTPException(404, "that is not an encrypted folder")
    try:
        return await run_in_threadpool(folder_access.read_vault, DOCUMENTS, path)
    except folder_access.AccessError as e:
        raise HTTPException(e.status_code, str(e))


@router.put("/vault")
async def put_vault(path: str = Query(..., min_length=1), body: dict = Body(...),
                    user: str = Depends(require_user)):
    """A new vault file for an encrypted folder: its password changed."""
    _shared(user, DOCUMENTS, path, "manage")
    try:
        await run_in_threadpool(folder_access.replace_vault, user, DOCUMENTS, path, body)
    except folder_access.AccessError as e:
        raise HTTPException(e.status_code, str(e))
    return {}
