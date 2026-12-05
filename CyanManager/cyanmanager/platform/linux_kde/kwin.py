"""Running JavaScript inside KWin and getting its answer back, over D-Bus.

On Wayland no program may look at or move another program's windows: only the
compositor (KWin) can. So each request is a small KWin script, loaded through
org.kde.KWin /Scripting, that ends by calling back this process
(callDBus -> org.cyanmanager.KWinBridge.report) with its result as JSON.

D-Bus runs on an asyncio loop of its own, in a thread; `run()` is synchronous
and one script runs at a time.
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any

from dbus_next import Message, MessageType
from dbus_next.aio import MessageBus
from dbus_next.service import ServiceInterface, method

KWIN = "org.kde.KWin"
IFACE = "org.cyanmanager.KWinBridge"
OBJ_PATH = "/org/cyanmanager/KWinBridge"


class KWinError(RuntimeError):
    pass


class _Receiver(ServiceInterface):
    def __init__(self, pending: dict[str, asyncio.Future]):
        super().__init__(IFACE)
        self._pending = pending

    @method()
    def report(self, token: "s", data: "s"):  # noqa: F821 (D-Bus signature annotations)
        fut = self._pending.get(token)
        if fut is not None and not fut.done():
            fut.set_result(data)


class KWinBridge:
    def __init__(self, timeout: float = 5.0):
        self.timeout = timeout
        self.service = f"org.cyanmanager.CyanManager.p{os.getpid()}"
        self._pending: dict[str, asyncio.Future] = {}
        self._lock = threading.Lock()
        self._dir = Path(tempfile.mkdtemp(prefix="cyanmanager-kwin-"))
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, name="kwin-dbus", daemon=True).start()
        self._bus: MessageBus = self._call_soon(self._connect(), timeout)

    def _call_soon(self, coro, timeout: float | None):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    async def _connect(self) -> MessageBus:
        bus = await MessageBus().connect()
        bus.export(OBJ_PATH, _Receiver(self._pending))
        await bus.request_name(self.service)
        return bus

    async def _dbus(self, path: str, interface: str, member: str, signature: str = "", body=()) -> Message:
        reply = await self._bus.call(Message(destination=KWIN, path=path, interface=interface, member=member,
                                             signature=signature, body=list(body)))
        if reply.message_type == MessageType.ERROR:
            raise KWinError(f"{member}: {reply.error_name} {reply.body}")
        return reply

    def _wrap(self, body: str, token: str) -> str:
        args = ", ".join(json.dumps(x) for x in (self.service, OBJ_PATH, IFACE, "report", token))
        return (
            "(function () {\n"
            f"  function __report(value) {{ callDBus({args}, JSON.stringify(value)); }}\n"
            f"  try {{\n{body}\n  }} catch (e) {{ __report({{__error: String(e)}}); }}\n"
            "})();\n"
        )

    async def _run(self, body: str, timeout: float) -> str:
        token = uuid.uuid4().hex
        name = f"cyanmanager_{token}"
        script = self._dir / f"{name}.js"
        script.write_text(self._wrap(body, token), encoding="utf-8")
        fut = self._loop.create_future()
        self._pending[token] = fut
        try:
            # loadScript is overloaded (s) / (ss): the signature has to be given
            reply = await self._dbus("/Scripting", "org.kde.kwin.Scripting", "loadScript", "ss", (str(script), name))
            script_id = reply.body[0]
            if script_id < 0:
                raise KWinError("KWin refused the script")
            await self._dbus(f"/Scripting/Script{script_id}", "org.kde.kwin.Script", "run")
            return await asyncio.wait_for(fut, timeout)
        except TimeoutError:
            raise KWinError("KWin did not answer (script error?)") from None
        finally:
            self._pending.pop(token, None)
            try:
                await self._dbus("/Scripting", "org.kde.kwin.Scripting", "unloadScript", "s", (name,))
            except Exception:
                pass
            script.unlink(missing_ok=True)

    def run(self, body: str, timeout: float | None = None) -> Any:
        """Run `body` in KWin. It must call __report(value) once; value comes back decoded."""
        timeout = timeout or self.timeout
        with self._lock:
            data = self._call_soon(self._run(body, timeout), timeout + 2)
        result = json.loads(data)
        if isinstance(result, dict) and "__error" in result:
            raise KWinError(f"script failed: {result['__error']}")
        return result
