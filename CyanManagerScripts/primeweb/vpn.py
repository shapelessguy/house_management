"""The Cisco VPN without its window: vpncli.exe, Cisco's own command line, driven through a pipe.

The host and user name are the ones the Cisco window used last (its preferences.xml). The client
certificate is picked by Cisco itself. The password is asked for once: after a login that worked it
is kept in this process's memory, and only there, until the process ends or Cisco refuses it (it was
changed). It goes to vpncli's input only when vpncli asks for it, once: a refused password is never
sent again, so one click is at most one failed login. app.py also
hands it to CyanManager when it is entered (handover.py). It is not logged, not on any command line, and
as vpncli echoes its input, nothing vpncli prints is passed on without the password taken out.

Cisco lets one program at a time connect, so connect() closes the Cisco window (csc_ui.exe) first.
The VPN itself is held by Cisco's service: it stays up when vpncli, or this server, ends.
"""
from __future__ import annotations

import os
import re
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import psutil

CLI = Path(r"C:\Program Files (x86)\Cisco\Cisco Secure Client\vpncli.exe")
PREFERENCES = Path(os.environ.get("LOCALAPPDATA", "")) / "Cisco/Cisco Secure Client/VPN/preferences.xml"
UI = "csc_ui.exe"
ADAPTER = "*AnyConnect*"
ENCODING = "cp1252"                  # what vpncli reads and writes through a pipe
CONNECT_SECONDS = 60
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_USER = re.compile(r"(Username|Benutzername)\s*:", re.I)
_PASSWORD = re.compile(r"(Password|Passwort|Kennwort)\s*:", re.I)
_ACCEPT = re.compile(r"\[[yj]/n\]", re.I)
_CONNECTED = re.compile(r">> state: (Connected|Verbunden)\s*$", re.M)
_ERROR = re.compile(r">> error:\s*(.+)")


class VpnError(Exception):
    pass


class Refused(VpnError):
    """Cisco did not take the user name or password."""

    def __init__(self):
        super().__init__("user name or password refused")


class _Cli:
    """One vpncli.exe -s: commands in, everything it prints collected in `text`."""

    def __init__(self, command: list[str]):
        self.p = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, bufsize=0, creationflags=NO_WINDOW)
        self.text = ""
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        while chunk := os.read(self.p.stdout.fileno(), 4096):
            self.text += chunk.decode(ENCODING, "replace").replace("\r\n", "\n")

    def send(self, line: str) -> None:
        self.text = ""                                   # what follows is the answer to this
        try:
            self.p.stdin.write((line + "\n").encode(ENCODING))
        except OSError:
            raise VpnError("vpncli ended by itself") from None

    def prompt(self) -> str:
        """The unfinished last line: what it is asking for (a finished line is only a message)."""
        return re.split(r"[\r\n]", self.text)[-1]

    def close(self) -> None:
        try:
            self.p.stdin.write(b"exit\n")
            self.p.wait(3)
        except (OSError, subprocess.TimeoutExpired):
            self.p.kill()


class CiscoVpn:
    _password: str | None = None                         # the one that worked: in memory only

    def __init__(self, command: list[str] | None = None):
        self.command = command or [str(CLI), "-s"]
        self.lock = threading.Lock()
        self.busy: str | None = None                     # "connect" / "disconnect" while one runs
        self.error: str | None = None                    # why the last one failed
        self.adapter: str | None = None
        threading.Thread(target=self._find_adapter, daemon=True).start()

    # ------------------------------------------------------------ what is known

    def _find_adapter(self) -> None:
        """The name of Cisco's adapter ("Ethernet 3"): whether it is up is then cheap to ask."""
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 f"(Get-NetAdapter -InterfaceDescription '{ADAPTER}' -IncludeHidden"
                 " -ErrorAction SilentlyContinue | Select-Object -First 1).Name"],
                capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW)
            self.adapter = r.stdout.strip() or None
        except (OSError, subprocess.SubprocessError):
            self.adapter = None

    def connected(self) -> bool | None:
        """None while the adapter is not known."""
        if not self.adapter:
            return None
        nic = psutil.net_if_stats().get(self.adapter)    # not listed at all while disabled
        return bool(nic and nic.isup)

    def available(self) -> bool:
        return CLI.is_file()

    def account(self) -> tuple[str, str]:
        """(host, user name) the Cisco window used last."""
        try:
            root = ET.parse(PREFERENCES).getroot()
        except (OSError, ET.ParseError):
            return "", ""
        return ((root.findtext("DefaultHostName") or "").strip(), (root.findtext("DefaultUser") or "").strip())

    def state(self) -> dict:
        host, user = self.account()
        return {"available": self.available(), "connected": self.connected(), "host": host, "user": user,
                "has_password": self._password is not None, "busy": self.busy, "error": self.error}

    # ------------------------------------------------------------ connect / disconnect

    def _do(self, what: str, fn) -> bool:
        """fn() unless another one runs; True if it worked, else `error` says why."""
        if not self.lock.acquire(blocking=False):
            return False
        try:
            self.busy, self.error = what, None
            fn()
            return True
        except VpnError as e:
            self.error = str(e)
        except Exception as e:                           # never its text: it could hold the input
            self.error = f"{what} failed ({type(e).__name__})"
        finally:
            self.busy = None
            self.lock.release()
        return False

    def connect(self, password: str | None = None) -> bool:
        """With `password`, or without one with that of the last login that worked."""
        def run():
            if self.connected():
                return
            pw = password or self._password
            if not pw or any(ord(c) < 32 for c in pw):
                raise VpnError("no password")
            try:
                self._connect(pw)
            except Refused:
                self._password = None
                raise
            self._password = pw
        return self._do("connect", run)

    def disconnect(self) -> bool:
        return self._do("disconnect", self._disconnect)

    def _close_ui(self) -> None:
        ui = [p for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == UI]
        for p in ui:
            try:
                p.terminate()
            except psutil.NoSuchProcess:
                pass
            except psutil.AccessDenied:
                raise VpnError("could not close the Cisco window: close it, then try again") from None
        if ui:
            psutil.wait_procs(ui, timeout=5)
            time.sleep(1)                                # Cisco's service notices it is gone

    def _connect(self, password: str) -> None:
        host, user = self.account()
        if not host or not user:
            raise VpnError("no VPN or user name known yet: connect once with the Cisco window")
        self._close_ui()
        cli = _Cli(self.command)
        try:
            self._dialogue(cli, host, user, password)
        finally:
            cli.close()
        until = time.time() + 5
        while self.connected() is False and time.time() < until:      # the adapter follows shortly
            time.sleep(0.2)

    def _dialogue(self, cli: _Cli, host: str, user: str, password: str) -> None:
        until = time.time() + CONNECT_SECONDS
        while "VPN>" not in cli.text:                    # ready for a command
            if time.time() > until - CONNECT_SECONDS + 10 or cli.p.poll() is not None:
                raise VpnError("vpncli did not start")
            time.sleep(0.1)
        time.sleep(0.5)                                  # its first states are printed: not the answer
        cli.send(f'connect "{host}"')                    # quoted: else "DLR VPN" is the server "DLR"
        sent_user = sent_password = False
        while time.time() < until:
            prompt, text = cli.prompt(), cli.text
            if _CONNECTED.search(text):
                return
            if _ACCEPT.search(prompt):
                raise VpnError("Cisco shows a notice to accept: connect once with the Cisco window")
            if _USER.search(prompt):
                if sent_user:
                    raise Refused()
                cli.send(user)
                sent_user = True
            elif _PASSWORD.search(prompt):
                if sent_password:
                    raise Refused()
                cli.send(password)
                sent_password = True
            elif m := _ERROR.search(text):
                time.sleep(0.5)                          # the whole line
                m = _ERROR.search(cli.text) or m
                raise VpnError(m[1].strip().replace(password, "***"))
            elif cli.p.poll() is not None:
                raise VpnError("vpncli ended by itself")
            time.sleep(0.1)
        raise VpnError(f"no connection after {CONNECT_SECONDS} s")

    def _disconnect(self) -> None:
        subprocess.run([str(CLI), "disconnect"], stdin=subprocess.DEVNULL, capture_output=True,
                       timeout=30, creationflags=NO_WINDOW)
        until = time.time() + 10
        while self.connected():
            if time.time() > until:
                raise VpnError("still connected")
            time.sleep(0.3)


class FakeVpn(CiscoVpn):
    """For trying the page: connects with any password but "wrong"; touches nothing of Cisco's."""

    def __init__(self):
        self.lock, self.busy, self.error, self.up = threading.Lock(), None, None, False

    def available(self) -> bool:
        return True

    def connected(self) -> bool:
        return self.up

    def account(self) -> tuple[str, str]:
        return "DLR VPN", "user_name"

    def _connect(self, password: str) -> None:
        time.sleep(2)
        if password == "wrong":
            raise Refused()
        self.up = True

    def _disconnect(self) -> None:
        time.sleep(1)
        self.up = False
