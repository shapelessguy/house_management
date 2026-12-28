"""The Controls panel's voice chat with Claude: a recording becomes text
(OpenRouter's speech-to-text), the text goes to Claude Code on this machine,
its reply is text again.

Claude Code runs as this process's user, signed in once by hand (`claude auth
login`), so the messages count on that Claude subscription. One run per
message; `--resume` carries the conversation on. It can only read, and only
under ASSISTANT_DIR: no shell, no edits, no web, and not the files in _DENY.
Its environment is a bare one, since this process's holds secrets.json's keys.

One conversation per user, kept in ASSISTANT_DATA_DIR/<user>.json. A message
is worked on in a thread of its own; clients follow snapshot() (a held
request), so no request lasts as long as an answer does.
"""
import base64
import json
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path

import requests

from api.config import (ASSISTANT_DATA_DIR, ASSISTANT_DIR, ASSISTANT_MODEL, CLAUDE_BIN, OPENROUTER_KEY, STT_MODEL)

STT_URL = "https://openrouter.ai/api/v1/audio/transcriptions"
MAX_AUDIO = 1_000_000     # bytes; nginx's own limit is 1 MB (about 4 minutes as the UI records)
STT_TIMEOUT = 60
CLAUDE_TIMEOUT = 300
KEEP = 200                # messages kept to show; Claude has its own copy

# What a browser's recording is, as OpenRouter names it.
_FORMATS = {"audio/webm": "webm", "audio/mp4": "m4a", "audio/ogg": "ogg", "audio/wav": "wav", "audio/mpeg": "mp3"}

_TOOLS = "Read,Glob,Grep"
_DENY = [f"Read(**/{p})" for p in (
    "secrets.json", "users.json", "credentials.h", ".env", ".env.*", "*.db", "*.db-*", "*.pem", "*.key",
    "auth.json", ".git/**", "data/**")]
_PROMPT = ("You are answering in a small chat window on a phone. The user mostly speaks: their messages are "
           "transcribed and may have misheard words. Reply briefly, in the language they use. You can read "
           "files here, but not change anything or run commands.")


class AssistantError(Exception):
    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


# user -> {"messages": [{"role", "text"}], "session", "phase", "error", "turn"}
_chats: dict[str, dict] = {}
_lock = threading.Lock()


def _file(user: str) -> Path:
    return ASSISTANT_DATA_DIR / (re.sub(r"[^\w.-]", "_", user) + ".json")


def _chat(user: str) -> dict:
    """The user's conversation; under _lock."""
    if user not in _chats:
        try:
            saved = json.loads(_file(user).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        messages = saved.get("messages") or []
        # Its answer was being written when the API stopped.
        cut = bool(messages) and messages[-1]["role"] == "user"
        _chats[user] = {"messages": messages, "session": saved.get("session"), "phase": None, "turn": 0,
                        "error": "the last message was not answered: send it again" if cut else ""}
    return _chats[user]


def _save(user: str) -> None:
    chat = _chats[user]
    ASSISTANT_DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = _file(user).with_suffix(".tmp")
    tmp.write_text(json.dumps({"messages": chat["messages"], "session": chat["session"]}, ensure_ascii=False),
                   encoding="utf-8")
    tmp.replace(_file(user))


def snapshot(user: str) -> dict:
    """{"messages": [{"role": "user" | "claude", "text"}], "phase": "hearing" | "thinking" | null, "error",
    "turn"}: `turn` moves with every message, so that the same error twice is still a change."""
    with _lock:
        chat = _chat(user)
        return {"messages": list(chat["messages"]), "phase": chat["phase"], "error": chat["error"],
                "turn": chat["turn"]}


def _begin(user: str, phase: str) -> None:
    with _lock:
        chat = _chat(user)
        if chat["phase"]:
            raise AssistantError("still answering the last message", 409)
        chat.update(phase=phase, error="", turn=chat["turn"] + 1)


def reset(user: str) -> None:
    """A new conversation."""
    with _lock:
        chat = _chat(user)
        if chat["phase"]:
            raise AssistantError("still answering the last message", 409)
        chat.update(messages=[], session=None, error="", turn=chat["turn"] + 1)
        _save(user)


def say(user: str, text: str) -> None:
    text = text.strip()
    if not text:
        raise AssistantError("the message is empty", 400)
    _begin(user, "thinking")
    _start(user, lambda: text)


def hear(user: str, audio: bytes, mime: str) -> None:
    fmt = _FORMATS.get(mime.split(";")[0].strip().lower())
    if not fmt:
        raise AssistantError("this kind of recording is not supported", 415)
    if not audio:
        raise AssistantError("the recording is empty", 400)
    if len(audio) > MAX_AUDIO:
        raise AssistantError("the recording is too long", 413)
    if not OPENROUTER_KEY:
        raise AssistantError("no OPENROUTER_KEY in secrets.json", 503)
    _begin(user, "hearing")
    _start(user, lambda: _transcribe(audio, fmt))


def _start(user: str, get_text) -> None:
    threading.Thread(target=_work, args=(user, get_text), name=f"assistant-{user}", daemon=True).start()


def _work(user: str, get_text) -> None:
    error = ""
    try:
        text = get_text()
        with _lock:
            chat = _chats[user]
            chat["messages"] = [*chat["messages"], {"role": "user", "text": text}][-KEEP:]
            chat["phase"] = "thinking"
            session = chat["session"]
            _save(user)
        reply, session = _ask(text, session)
        with _lock:
            chat["messages"] = [*chat["messages"], {"role": "claude", "text": reply}][-KEEP:]
            chat["session"] = session
            _save(user)
    except AssistantError as e:
        error = str(e)
    except Exception as e:
        print(f"WARNING: assistant: {e!r}")
        error = f"something went wrong ({e.__class__.__name__})"
    finally:
        with _lock:
            _chats[user].update(phase=None, error=error)


def _transcribe(audio: bytes, fmt: str) -> str:
    try:
        r = requests.post(STT_URL, headers={"Authorization": f"Bearer {OPENROUTER_KEY}"}, timeout=STT_TIMEOUT, json={
            "model": STT_MODEL, "input_audio": {"data": base64.b64encode(audio).decode("ascii"), "format": fmt}})
    except requests.RequestException as e:
        raise AssistantError(f"the speech-to-text service did not answer ({e.__class__.__name__})")
    try:
        body = r.json()
    except ValueError:
        body = {}
    if not r.ok:
        why = (body.get("error") or {}).get("message") if isinstance(body.get("error"), dict) else None
        raise AssistantError(f"the speech-to-text service refused the recording ({why or r.status_code})")
    text = (body.get("text") or "").strip()
    if not re.search(r"\w", text):
        raise AssistantError("nothing was heard")
    return text


def _ask(text: str, session: str | None) -> tuple[str, str]:
    """Claude's reply, and the conversation's id."""
    exe = shutil.which(CLAUDE_BIN)
    if not exe:
        raise AssistantError("Claude Code is not installed on the server")
    cmd = [exe, "-p", "--output-format", "json", "--tools", _TOOLS, "--permission-mode", "dontAsk",
           "--restricted", "--strict-mcp-config", "--disable-slash-commands",
           "--settings", json.dumps({"permissions": {"deny": _DENY}}), "--append-system-prompt", _PROMPT]
    if ASSISTANT_MODEL:
        cmd += ["--model", ASSISTANT_MODEL]
    if session:
        cmd += ["--resume", session]
    env = {k: os.environ[k] for k in ("HOME", "PATH", "USER", "LANG", "USERPROFILE", "SYSTEMROOT") if k in os.environ}
    try:
        # The message on stdin: as an argument, one starting with "-" would be an option.
        run = subprocess.run(cmd, input=text, capture_output=True, encoding="utf-8", errors="replace",
                             cwd=ASSISTANT_DIR, env=env, timeout=CLAUDE_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise AssistantError("Claude took too long to answer")
    try:
        out = json.loads(run.stdout)
    except ValueError:
        out = {}
    if run.returncode or out.get("is_error") or not out.get("result"):
        why = out.get("result") or run.stderr.strip()[-300:] or f"exit code {run.returncode}"
        raise AssistantError(f"Claude could not answer ({why})")
    return out["result"], out["session_id"]
