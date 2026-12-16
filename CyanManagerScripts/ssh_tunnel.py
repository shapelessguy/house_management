"""Windows: hold the tunnel to cyanserver open, with no window, for as long as this script
runs: it ends when the tunnel closes, and stopping it (CyanManager's power button) closes it.
ssh_connection.py's counterpart: Windows' OpenSSH has no shared connections (ControlMaster).

%USERPROFILE%\\.ssh\\config's `Host cyanserver-tunnel` logs in with the FIDO USB key and
forwards 127.0.0.1:2222 here to the server's own SSH; `Host cyanserver` goes through it
with Claude's own key, which the server accepts only from 127.0.0.1. Tunnel closed: no way in.

Opening it needs the key: Windows' own security key window says to touch it (and asks the
PIN, if the key has one). If it cannot connect, or the tunnel drops, a message box says so.

    pythonw ssh_tunnel.py           open it and stay with it (one already open: stay with that one)
    pythonw ssh_tunnel.py --close   close it (stops the running script)
"""
import ctypes
import os
import socket
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes

SSH = r"C:\Windows\System32\OpenSSH\ssh.exe"   # Windows' OpenSSH: it talks to the FIDO key (Git's does not)
HOST = "cyanserver-tunnel"
PORT = 2222       # LocalForward in the config

OPEN_WAIT = 120   # seconds given to touch the key (and type a PIN)
TITLE = "SSH cyanserver"
LOG = os.path.join(tempfile.gettempdir(), "cyanmanager_ssh_tunnel.log")   # ssh's own messages

k32 = ctypes.WinDLL("kernel32", use_last_error=True)


def message(text: str) -> None:
    """A message box in front of everything (pythonw has no console to print to)."""
    if sys.stderr is not None and sys.stderr.isatty():
        print(text, flush=True)
        return
    ctypes.windll.user32.MessageBoxW(None, text, TITLE, 0x30 | 0x10000 | 0x40000)  # warning, foreground, topmost


def port_open() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=1):
            return True
    except OSError:
        return False


def kill_with_me() -> None:
    """Put this process in a job that ends everything in it when its last handle closes, so
    ssh (started after this, so in the job too) ends with this script, even when CyanManager
    ends it by force (TerminateProcess: no signal, no cleanup)."""
    class LIMITS(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class IO(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOps", "WriteOps", "OtherOps",
                                                   "ReadBytes", "WriteBytes", "OtherBytes")]

    class EXTENDED(ctypes.Structure):
        _fields_ = [("Basic", LIMITS), ("Io", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = k32.CreateJobObjectW(None, None)
    info = EXTENDED()
    info.Basic.LimitFlags = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (job and k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
            and k32.AssignProcessToJobObject(job, k32.GetCurrentProcess())):
        raise OSError(ctypes.get_last_error(), "could not tie ssh to this script")
    # the handle stays open, unclosed, for as long as this process lives


def others() -> list:
    """Other running copies of this script."""
    import psutil
    me, name = os.getpid(), os.path.basename(__file__).lower()
    out = []
    for p in psutil.process_iter(["pid", "cmdline"]):
        cmd = p.info.get("cmdline") or []
        if p.info["pid"] != me and any(os.path.basename(a).lower() == name for a in cmd[1:2]) \
                and "--close" not in cmd:
            out.append(p)
    return out


def close() -> int:
    procs = others()
    for p in procs:
        p.terminate()           # its job then ends its ssh
    if not procs and port_open():
        message(f"Port {PORT} is open, but not by this script: close that tunnel's own window.")
    return 0


def last_error() -> str:
    try:
        with open(LOG, encoding="utf-8", errors="replace") as f:
            lines = [l.strip() for l in f if l.strip()]
        return lines[-1] if lines else ""
    except OSError:
        return ""


def main() -> int:
    if "--close" in sys.argv[1:]:
        return close()

    if port_open():             # a tunnel opened by hand (ssh -N cyanserver-tunnel): stay with it
        while port_open():      # each look is a connection the server logs: not too often
            time.sleep(10)
        return 0

    kill_with_me()
    with open(LOG, "w") as log:
        ssh = subprocess.Popen([SSH, "-N", HOST], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=log, creationflags=subprocess.CREATE_NO_WINDOW)
    deadline = time.monotonic() + OPEN_WAIT
    while not port_open():
        if ssh.poll() is not None or time.monotonic() > deadline:
            if ssh.poll() is None:
                ssh.terminate()
                ssh.wait()
            err = last_error()
            message(f"Could not open the tunnel to cyanserver{': ' + err if err else ' (no touch in time?)'}.")
            return 1
        time.sleep(0.5)

    ssh.wait()                  # until it drops: stopping this script ends ssh through the job
    err = last_error()
    message(f"The tunnel to cyanserver closed{': ' + err if err else ''}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
