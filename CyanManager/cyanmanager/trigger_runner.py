"""A function's trigger, in a process of its own: python trigger_runner.py SCRIPT INTERVAL

Loads SCRIPT (a Python file), which must have a check() function, then calls it every
INTERVAL seconds. When check() returns something true it says "fire" and waits until
CyanManager answers (on stdin) that the function has ended, then polls again.

It talks to CyanManager by JSON lines on stdout: {"ready": true}, {"fire": true},
{"error": "..."} (check() raised: polling goes on), {"fatal": "..."} (it cannot run: it
ends). What the script prints goes to stderr, CyanManager's log of the trigger.
Its stdin closing (CyanManager gone, or stopping it) ends it.

Standalone on purpose: it imports nothing of CyanManager.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import threading
import time
import traceback


def _say(out, **msg) -> None:
    out.write(json.dumps(msg) + "\n")
    out.flush()


def _load(path: str):
    if not os.path.isfile(path):
        raise RuntimeError(f"no file {path}")
    folder = os.path.dirname(os.path.abspath(path))
    sys.path.insert(0, folder)          # it may import its neighbours
    spec = importlib.util.spec_from_file_location("cyanmanager_trigger", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"{path} is not a Python file")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not callable(getattr(module, "check", None)):
        raise RuntimeError(f"{os.path.basename(path)} has no check() function")
    return module


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    path, interval = argv[0], max(0.1, float(argv[1]))

    # the protocol keeps the real stdout; the script's print()s go to stderr
    out = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    sys.stdout = sys.stderr

    go = threading.Event()

    def listen() -> None:
        for _line in sys.stdin:
            go.set()
        os._exit(0)                     # stdin closed: CyanManager is gone or stops it
    threading.Thread(target=listen, name="stdin", daemon=True).start()

    try:
        module = _load(path)
    except BaseException as e:          # SyntaxError, SystemExit in the script...
        traceback.print_exc()
        _say(out, fatal=f"{type(e).__name__}: {e}")
        return 1
    _say(out, ready=True)

    while True:
        try:
            fired = bool(module.check())
        except Exception as e:
            traceback.print_exc()
            _say(out, error=f"check(): {type(e).__name__}: {e}")
            fired = False
        if fired:
            go.clear()
            _say(out, fire=True)
            go.wait()                   # until the function has ended
        time.sleep(interval)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
