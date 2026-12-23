"""Windows: keep cyanserver's EARTH share as drive Z: for as long as the SSH tunnel is open
(earth_mount.py's counterpart). ssh itself starts it, once connected: in ~/.ssh/config,

    Host cyanserver-tunnel
        LocalForward 127.0.0.1:4450 127.0.0.1:445       the server's Samba
        PermitLocalCommand yes
        LocalCommand start /b ...\\pythonw.exe ...\\earth_drive.py

("start /b": ssh waits for its LocalCommand, and forwards nothing meanwhile.) So CyanManager's
"SSH cyanserver" button is all there is: on, and Z: comes; off, and it goes. The password is
saved once in Windows' Credential Manager:

    cmdkey /add:127.0.0.1 /user:claudio /pass

No window, ever: what goes wrong is in CyanManager/logs/earth_drive.log. Explorer windows on Z:
are moved to "This PC" before it goes. Z: is never disconnected by force: with files open on it,
it stays, and is tried again every minute. Disconnected by hand, the script ends.

    pythonw earth_drive.py          map Z: and stay with it (already mapped: stay with that)
    pythonw earth_drive.py --stop   disconnect Z: (the running script then ends)
"""
import ctypes
import logging
import os
import socket
import subprocess
import sys
import time
from ctypes import wintypes

DRIVE = "Z:"
SERVER, PORT = "127.0.0.1", 4450     # LocalForward of cyanserver-tunnel, in ~/.ssh/config
SHARE = rf"\\{SERVER}\EARTH"
TUNNEL_GONE = 2     # seconds the tunnel may be closed before Z: goes
LET_GO = 8          # seconds Explorer has to let go of Z: once moved away
LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "CyanManager", "logs", "earth_drive.log")

mpr = ctypes.WinDLL("mpr")
advapi = ctypes.WinDLL("advapi32")
kernel = ctypes.WinDLL("kernel32")
kernel.CreateMutexW.restype = wintypes.HANDLE
kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
log = logging.getLogger("earth_drive")


def mapped() -> str:
    """The share Z: is, "" if it is none."""
    buf = ctypes.create_unicode_buffer(1024)
    size = wintypes.DWORD(len(buf))
    # 0: connected; 1201: known, not connected at the moment
    return buf.value if mpr.WNetGetConnectionW(DRIVE, buf, ctypes.byref(size)) in (0, 1201) else ""


def is_ours() -> bool:
    return mapped().casefold() == SHARE.casefold()


def leave_explorer() -> None:
    """Explorer windows showing Z: go to "This PC": Windows counts them as using the drive."""
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                    "(New-Object -ComObject Shell.Application).Windows() | "
                    f"Where-Object {{ $_.LocationURL -like 'file:///{DRIVE}*' }} | "
                    "ForEach-Object { $_.Navigate2('shell:MyComputerFolder') }"],
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)


def disconnect() -> bool:
    """Not by force: Windows refuses while files are open on it. An Explorer window there
    is no reason to keep it: it is moved away, and has a few seconds to let go."""
    end = None
    while True:
        err = mpr.WNetCancelConnection2W(DRIVE, 0, False)
        if err in (0, 2250):            # 2250: not connected
            return True
        if end is None:
            try:
                leave_explorer()
            except (OSError, subprocess.SubprocessError):
                log.exception("Explorer's windows not moved away")
            end = time.monotonic() + LET_GO
        elif time.monotonic() > end:
            log.error("%s not disconnected: %s", DRIVE, ctypes.FormatError(err).strip())
            return False
        time.sleep(0.3)


def password_saved() -> bool:
    cred = ctypes.c_void_p()
    if not advapi.CredReadW(SERVER, 2, 0, ctypes.byref(cred)):     # 2: CRED_TYPE_DOMAIN_PASSWORD
        return False
    advapi.CredFree(cred)
    return True


def tunnel_listens() -> bool:
    """Without connecting (the server would log each look): its port cannot be taken."""
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            s.bind((SERVER, PORT))
            return False
        except OSError:
            return True


def alone() -> bool:
    """One copy at a time. The tunnel closed and opened again at once: the copy before is
    given the time to let Z: go, and this one takes over; if it stays, it has Z: already."""
    mutex = kernel.CreateMutexW(None, False, "cyanmanager_earth_drive")     # held until this ends
    return kernel.WaitForSingleObject(mutex, (TUNNEL_GONE + LET_GO + 5) * 1000) in (0, 0x80)


def connect() -> bool:
    if not password_saved():
        log.error("no saved password: run  cmdkey /add:%s /user:claudio /pass", SERVER)
        return False
    if not tunnel_listens():        # no waiting for it: the button would be on with no Z:
        log.error("the tunnel is closed: turn on SSH cyanserver first")
        return False
    r = subprocess.run(["net", "use", DRIVE, SHARE, f"/tcpport:{PORT}", "/persistent:no"],
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       encoding="oem", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
    if r.returncode or not is_ours():
        log.error("%s not mapped: %s", DRIVE, " ".join(r.stdout.split()))
        return False
    return True


def main() -> int:
    logging.basicConfig(filename=LOG, encoding="utf-8", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    if "--stop" in sys.argv[1:]:
        return 0 if not is_ours() or disconnect() else 1
    if not alone():
        return 0

    if not is_ours():
        if os.path.exists(DRIVE + "\\") or mapped():
            log.error("%s is already something else: %s", DRIVE, mapped() or "a local drive")
            return 1
        if not connect():
            return 1
    log.info("%s is %s", DRIVE, SHARE)

    seen = time.monotonic()
    while is_ours():
        time.sleep(1)
        if tunnel_listens():
            seen = time.monotonic()
        elif time.monotonic() - seen > TUNNEL_GONE:
            log.info("the tunnel closed")
            if disconnect():
                break
            seen = time.monotonic() + 60        # files open: again in a minute
    log.info("%s disconnected", DRIVE)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        log.exception("failed")
        sys.exit(1)
