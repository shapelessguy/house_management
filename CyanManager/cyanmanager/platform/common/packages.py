"""Installing what a service needs: its requirements.txt (core/deps.py) with pip and this same
Python; the platform's install script for it (platform/<os>/install/<service>.sh with bash,
.ps1 with PowerShell)."""
from __future__ import annotations

import importlib
import logging
import os
import site
import subprocess
import sys
from pathlib import Path
from typing import Callable

from cyanmanager.core.deps import cpu_builds, cuda_index, missing, torch_packages

log = logging.getLogger(__name__)


Output = Callable[[str], None] | None     # given each line as it is said (the page shows it live)


def _console_encoding() -> str:
    """What Windows PowerShell writes into a pipe: the console's OEM code page (cp850 on a German
    Windows: its messages have ü, ö...); UTF-8 elsewhere."""
    if sys.platform == "win32":
        import ctypes
        return f"cp{ctypes.windll.kernel32.GetOEMCP()}"
    return "utf-8"


def _run(cmd: list[str], on_output: Output = None, encoding: str = "utf-8", **kw) -> tuple[bool, str]:
    # a byte the encoding does not have is shown as "?", never the install's failure
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                            encoding=encoding, errors="replace",
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **kw)
    lines = []
    for line in proc.stdout:
        lines.append(line)
        if on_output is not None:
            on_output(line)
    code = proc.wait()
    out = "".join(lines).strip()
    if code != 0:
        tail = f"{Path(cmd[-1]).name}: exited with {code}"
        out += "\n\n" + tail
        if on_output is not None:
            on_output("\n" + tail + "\n")
    return code == 0, out


def install(path: Path, on_output: Output = None) -> tuple[bool, str]:
    """pip-install this file: (did it go well, everything pip said)."""
    log.info("installing %s", path)
    user = [] if sys.prefix != sys.base_prefix else ["--user"]     # a virtualenv refuses --user
    pip = [sys.executable, "-m", "pip"]
    utf8 = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}   # pip says it in UTF-8
    said = []
    # torch from PyTorch's CUDA index alone, first (deps.py: pip would take PyPI's CPU build
    # when it is newer); a CPU build already there goes. The rest of the file then finds it there.
    torch, index = torch_packages(path), cuda_index(path)
    if torch:
        cpu = cpu_builds(path)
        if cpu:
            ok, out = _run([*pip, "uninstall", "-y", *cpu], on_output, env=utf8)
            said.append(out)
        ok, out = _run([*pip, "install", *user, "--disable-pip-version-check", "--index-url", index, *torch],
                       on_output, env=utf8)
        said.append(out)
        if not ok:
            log.warning("installing %s failed", path)
            return False, "\n\n".join(said)
    ok, out = _run([*pip, "install", *user, "--disable-pip-version-check", "-r", str(path)], on_output, env=utf8)
    out = "\n\n".join([*said, out])
    # pip may have just made the user site-packages: Python adds it to sys.path only at startup
    user_site = site.getusersitepackages()
    if Path(user_site).is_dir() and user_site not in sys.path:
        site.addsitedir(user_site)
    importlib.invalidate_caches()
    still = missing(path) if ok else []
    if still:
        ok, out = False, out + "\n\nERROR: still missing after the install: " + ", ".join(still)
    if not ok:
        log.warning("installing %s failed", path)
    return ok, out


def scripts_in(folder: Path, suffix: str):
    """Platform.install_script: a service's script is <folder>/<its package's name><suffix>."""
    return lambda name: folder / f"{name}{suffix}"


def run_script(path: Path, env: dict[str, str] | None = None, on_output: Output = None) -> tuple[bool, str]:
    """Run a service's install script from its own folder, with these in its environment
    (CYANMANAGER_TOOLS...): (did it go well, everything it said)."""
    if path.suffix == ".ps1":
        cmd = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(path)]
        encoding = _console_encoding()
    else:
        cmd = ["bash", str(path)]
        encoding = "utf-8"
    full = {**os.environ, **(env or {})}
    if path.suffix == ".ps1":
        # started from PowerShell 7 (a terminal), CyanManager has its module folders in
        # PSModulePath: Windows PowerShell would load 7's Archive module, which fails there
        # (Expand-Archive: no ExtractToDirectory with 3 arguments). Without it, it uses its own.
        full = {k: v for k, v in full.items() if k.upper() != "PSMODULEPATH"}
    log.info("running %s", path)
    return _run(cmd, on_output, encoding, cwd=path.parent, env=full)
