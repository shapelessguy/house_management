"""Processes through psutil: the same on Linux and Windows."""
from __future__ import annotations

import psutil

from cyanmanager.core.models import ProcessInfo


class PsutilProcesses:
    def alive(self, pids):
        out = []
        for pid in pids:
            try:
                if psutil.Process(pid).status() != psutil.STATUS_ZOMBIE:
                    out.append(pid)
            except psutil.NoSuchProcess:
                pass
        return out

    def terminate(self, pids, timeout=3.0):
        procs = []
        for pid in pids:
            try:
                p = psutil.Process(pid)
                p.terminate()
                procs.append(p)
            except psutil.NoSuchProcess:
                pass
        _gone, alive = psutil.wait_procs(procs, timeout=timeout)
        for p in alive:
            try:
                p.kill()
            except psutil.NoSuchProcess:
                pass
        _gone, alive = psutil.wait_procs(alive, timeout=1)
        return [p.pid for p in alive]

    def listening(self):
        return {c.laddr.port for c in psutil.net_connections(kind="tcp") if c.status == psutil.CONN_LISTEN}

    def list_processes(self) -> list[ProcessInfo]:
        out = []
        for p in psutil.process_iter(["pid", "ppid", "name", "exe", "cmdline"]):
            info = p.info
            out.append(ProcessInfo(pid=info["pid"], name=info.get("name") or "",
                                   exe=info.get("exe") or "", cmdline=tuple(info.get("cmdline") or ()),
                                   ppid=info.get("ppid") or 0))
        return out
