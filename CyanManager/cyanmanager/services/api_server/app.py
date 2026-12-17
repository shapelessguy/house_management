"""The API server's routes, as the old CyanManager had them on port 10000: what CyanHouse
(its Controls panel, the mouse pad, the audio, the movies' subtitles) and the phone call.

    GET  /info                          the volume, the output's name, speakers/headphones, the TV
    GET  /functions                     every action's name
    POST /functions/{name}/run          run one: the body's JSON is its arguments
                                        ({"slide_value": x} is the first one's, as the sliders send)
    GET  /voices, POST /voices/{v}/play the Desk service's voices
    POST /audio                         speech in (int16 16 kHz), the assistant's spoken reply out
    POST /transcribe                    speech in, text out
    POST /transcribe_movie/start, GET /transcribe_movie/status/{id}    subtitles (STT)
    POST /docling/start, GET /docling/status/{id}                      documents (Docling)
    *    /clef/{path}                   Clef-flash's llama-server
    WS   /ws                            the mouse and the keyboard
    WS   /ws/audio                      what this PC plays (Audio Stream)
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import tempfile
import threading
import time
import uuid
from typing import TYPE_CHECKING

import requests
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from .auth import Users

if TYPE_CHECKING:
    from .service import ApiServerService

log = logging.getLogger(__name__)
CLEF_TIMEOUT = 120
OPEN_TO_USERS = ("/transcribe_movie/", "/clef/", "/docling/")   # any CyanHouse user, not only Controls


def _error(text: str, status: int = 500) -> JSONResponse:
    return JSONResponse({"status": "error", "error": text}, status_code=status)


def create_app(svc: "ApiServerService", users: Users) -> FastAPI:
    app = FastAPI(title="CyanManager API server")
    cm = svc.cm
    jobs: dict[str, dict] = {}         # transcriptions and conversions, by id

    def service(name: str):
        try:
            s = cm.services.get(name)
        except KeyError:
            return None
        return s if s.running else None

    def remote(conn) -> str | None:
        return conn.client.host if conn.client else None

    @app.middleware("http")
    async def require_user(request: Request, call_next):
        controls = not request.url.path.startswith(OPEN_TO_USERS)
        if not users.allowed(remote(request), request.headers.get("authorization"), controls):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        if request.url.path != "/info":       # asked every second while a Controls panel is open
            cm.services.touch()
        return await call_next(request)

    # ------------------------------------------------------------ actions

    @app.get("/info")
    async def info():
        return await run_in_threadpool(svc.info)

    @app.get("/functions")
    def functions():
        return list(cm.services.actions())

    @app.post("/functions/{name}/run")
    async def run_function(name: str, request: Request):
        actions = cm.services.actions()
        if name not in actions:
            return JSONResponse({"error": f"Function '{name}' not found"}, status_code=404)
        body = await request.body()
        try:
            args = json.loads(body) if body else {}
            if not isinstance(args, dict):
                args = {}
        except ValueError:
            args = {}
        params = actions[name].params
        if "slide_value" in args and params:
            args = {params[0].name: args.pop("slide_value"), **args}
        try:
            result = await run_in_threadpool(cm.services.run_action, name, args)
        except ValueError as e:
            return _error(str(e), 400)
        except Exception as e:
            log.exception("API server: %s failed", name)
            return _error(str(e))
        return {"status": "ok", "ran": name, "result": str(result), "info": await run_in_threadpool(svc.info)}

    # ------------------------------------------------------------ voices

    @app.get("/voices")
    def voices():
        desk = service("Desk") or _get(cm, "Desk")
        return desk.voices() if desk else []

    @app.post("/voices/{name}/play")
    def play_voice(name: str):
        desk = _get(cm, "Desk")
        if desk is None:
            return _error("no Desk service", 503)
        try:
            file = desk.play_voice(name)
        except KeyError:
            return JSONResponse({"error": f"Voice '{name}' not found"}, status_code=404)
        except FileNotFoundError as e:
            return JSONResponse({"error": str(e)}, status_code=404)
        except Exception as e:
            return _error(str(e))
        return {"status": "ok", "voice": name, "file": file}

    # ------------------------------------------------------------ speech

    @app.post("/audio")
    async def assistant(request: Request):
        stt = service("STT")
        if stt is None:
            return _error("the STT service is off", 503)
        data = await request.body()

        def run():
            text = stt.transcribe(data)
            log.info("Assistant heard: %s", text)
            reply, action, args = stt.ask(text or "")
            if action:
                log.info("Assistant runs %s %s", action, args)
                try:
                    cm.services.run_action(action, args or {})
                except Exception as e:
                    reply = f"{action} failed: {e}"
            pcm, rate = stt.speak(reply)
            return {"status": "ok", "text": reply, "audio": base64.b64encode(pcm or b"").decode("ascii"),
                    "sample_rate": rate}
        try:
            return await run_in_threadpool(run)
        except Exception as e:
            return _error(str(e))

    @app.post("/transcribe")
    async def transcribe(request: Request):
        stt = service("STT")
        if stt is None:
            return _error("the STT service is off", 503)
        data = await request.body()
        try:
            return {"status": "ok", "text": await run_in_threadpool(stt.transcribe, data)}
        except Exception as e:
            return _error(str(e))

    async def _upload(request: Request, default_ext: str) -> str:
        data = await request.body()
        with tempfile.NamedTemporaryFile(suffix=request.query_params.get("ext", default_ext), delete=False) as tmp:
            tmp.write(data)
            return tmp.name

    def _job(target, path: str, job: dict) -> str:
        job_id = uuid.uuid4().hex
        jobs[job_id] = job

        def run():
            try:
                jobs[job_id] = target(job)
            except Exception as e:
                jobs[job_id] = {"status": "error", "error": str(e)}
            finally:
                if os.path.exists(path):
                    os.remove(path)
        threading.Thread(target=run, name=f"job {job_id[:8]}", daemon=True).start()
        return job_id

    @app.post("/transcribe_movie/start")
    async def transcribe_movie(request: Request):
        stt = service("STT")
        if stt is None:
            return _error("the STT service is off", 503)
        language = request.query_params.get("language")
        path = await _upload(request, ".mp4")

        def run(job):
            from whisper.utils import get_writer       # the "stt" extra
            result = stt.transcribe_movie(path, language=language, progress=job)
            if result is None:
                return {"status": "error", "error": "Whisper model not loaded"}
            out = tempfile.gettempdir()
            get_writer("srt", out)(result, path, {})
            srt = os.path.join(out, os.path.splitext(os.path.basename(path))[0] + ".srt")
            with open(srt, encoding="utf-8") as f:
                content = f.read()
            os.remove(srt)
            return {"status": "done", "percent": 100.0, "text": result["text"].strip(),
                    "language": result["language"], "srt": content}
        return {"status": "ok", "job_id": _job(run, path, {"status": "running", "percent": 0.0})}

    @app.get("/transcribe_movie/status/{job_id}")
    @app.get("/docling/status/{job_id}")
    def job_status(job_id: str):
        job = jobs.get(job_id)
        return job if job else _error("Unknown job_id", 404)

    @app.post("/docling/start")
    async def docling(request: Request):
        doc = service("Docling")
        if doc is None:
            return _error("the Docling service is off", 503)
        fmt = request.query_params.get("format", "markdown")
        images = request.query_params.get("images") == "embedded"
        from ..docling import FORMATS
        if fmt not in FORMATS:
            return _error(f"format must be one of {', '.join(FORMATS)}", 400)
        path = await _upload(request, ".pdf")

        def run(job):
            result = doc.convert(path, fmt, images, progress=job)
            if result is None:
                return {"status": "error", "error": "Docling is not loaded"}
            return {"status": "done", "format": fmt, "seconds": round(time.time() - job.get("started", time.time()), 1),
                    **result}
        return {"status": "ok", "job_id": _job(run, path, {"status": "queued", "format": fmt})}

    @app.api_route("/clef/{path:path}", methods=["GET", "POST"])
    async def clef(path: str, request: Request):
        """Clef-flash's llama-server, which listens on this PC only: /clef/v1/x here is its
        /v1/x. The caller's credentials stop here."""
        from ..clef import URL
        body = await request.body()
        headers = {"Content-Type": request.headers["content-type"]} if "content-type" in request.headers else {}

        def run():
            return requests.request(request.method, f"{URL}/{path}", params=request.url.query, data=body,
                                    headers=headers, timeout=CLEF_TIMEOUT)
        try:
            reply = await run_in_threadpool(run)
        except requests.ConnectionError:
            return _error("Clef-flash is not running", 503)
        except requests.Timeout:
            return _error("Clef-flash timed out", 504)
        return Response(reply.content, status_code=reply.status_code, media_type=reply.headers.get("content-type"))

    # ------------------------------------------------------------ the mouse, the sound

    @app.websocket("/ws")
    async def mouse(ws: WebSocket):
        """Keyboard and mouse, from CyanHouse's mouse pad relay. A browser cannot set
        Authorization on a WebSocket: no web page can drive this, even from the LAN."""
        if not users.allowed(remote(ws), ws.headers.get("authorization")):
            await ws.close(code=1008)
            return
        await ws.accept()
        try:
            while True:
                raw = await ws.receive_text()
                cm.services.touch()
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                try:
                    await run_in_threadpool(svc.remote, msg)
                except Exception as e:
                    log.info("mouse: %s: %s", msg, e)
        except WebSocketDisconnect:
            pass

    @app.websocket("/ws/audio")
    async def audio(ws: WebSocket):
        """What this PC plays (Audio Stream): text frames the format, binary ones PCM."""
        if not users.allowed(remote(ws), ws.headers.get("authorization")):
            await ws.close(code=1008)
            return
        await ws.accept()
        stream = service("Audio Stream")
        listener = stream.listen(asyncio.get_running_loop()) if stream else None
        if listener is None:
            await ws.close(code=1013, reason="Audio Stream is off")
            return

        async def send():
            while (item := await listener.queue.get()) is not None:
                if isinstance(item, bytes):
                    await ws.send_bytes(item)
                else:
                    await ws.send_json(item)

        async def until_gone():
            while (await ws.receive())["type"] != "websocket.disconnect":
                pass

        tasks = [asyncio.create_task(send()), asyncio.create_task(until_gone())]
        try:
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            if tasks[0] in done and tasks[0].exception() is None:      # the service stopped
                await ws.close(code=1013, reason="Audio Stream is off")
        except Exception:
            pass
        finally:
            stream.stop_listening(listener)

    return app


def _get(cm, name: str):
    try:
        return cm.services.get(name)
    except KeyError:
        return None
