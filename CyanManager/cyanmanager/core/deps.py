"""A service's own packages, as in the old CyanManager: services/<name>/requirements.txt.

A service whose requirements are not all installed is listed but cannot run: the page says
what is missing and offers to install it (the platform's install_packages: pip, with this
same Python). "Installed" means a
distribution of that name is present: versions are not compared. Lines whose marker does not
apply here (torch for another Python, a Windows-only package on Linux) are skipped.
"""
from __future__ import annotations

import importlib
import importlib.metadata
import re
from pathlib import Path

try:
    from packaging.requirements import Requirement
except ImportError:                       # pip always has it
    from pip._vendor.packaging.requirements import Requirement

COMMENT = re.compile(r"(^|\s)#.*$")


def _lines(path: Path) -> list[str]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = COMMENT.sub("", line).strip()
        if line and not line.startswith("-"):     # pip options such as --extra-index-url
            out.append(line)
    return out


# torch with CUDA comes from PyTorch's own index. pip takes the newest version from any index it
# is given, and PyPI's torch for Windows is CPU only and often newer: a file naming that index
# wants its torch from there, and a "+cpu" build is not what it asked for.
CUDA_INDEX = re.compile(r"^\s*--(?:extra-)?index-url[\s=]+(https://download\.pytorch\.org/whl/cu\d+)\S*", re.M)
TORCH = ("torch", "torchvision", "torchaudio")


def cuda_index(path: Path | None) -> str | None:
    """The PyTorch CUDA index this file names, if it names one."""
    if path is None or not path.is_file():
        return None
    m = CUDA_INDEX.search(path.read_text(encoding="utf-8"))
    return m.group(1) if m else None


def _wanted(path: Path) -> list[Requirement]:
    reqs = [Requirement(line) for line in _lines(path)]
    return [r for r in reqs if not (r.marker and not r.marker.evaluate())]


def torch_packages(path: Path | None) -> list[str]:
    """The PyTorch packages this file wants from PyTorch's CUDA index (none if it names no such index)."""
    if cuda_index(path) is None:
        return []
    return [r.name for r in _wanted(path) if r.name.lower() in TORCH]


_VERSION = re.compile(r"""^__version__\s*=\s*['"]([^'"]+)['"]""", re.M)


def build_version(name: str) -> str | None:
    """An installed PyTorch package's version with its build ("2.15.0+cpu"), None if it is not
    installed. PyPI's wheels leave the build out of their metadata ("2.15.0"): their own
    version.py says it, read as text (importing torch takes seconds)."""
    try:
        dist = importlib.metadata.distribution(name)
    except importlib.metadata.PackageNotFoundError:
        return None
    try:
        m = _VERSION.search(Path(dist.locate_file(f"{name}/version.py")).read_text(encoding="utf-8"))
        if m:
            return m.group(1)
    except OSError:
        pass
    return dist.version


def cpu_builds(path: Path | None) -> list[str]:
    """Of those, the ones installed as a CPU-only build."""
    return [name for name in torch_packages(path) if (build_version(name) or "").endswith("+cpu")]


def missing(path: Path | None) -> list[str]:
    """The requirements in this file that are not installed (or installed as a CPU build where
    the file asks for CUDA's)."""
    if path is None or not path.is_file():
        return []
    absent = []
    for req in _wanted(path):
        try:
            importlib.metadata.distribution(req.name)
        except importlib.metadata.PackageNotFoundError:
            absent.append(req.name)
    return absent + [f"{name} (CPU build)" for name in cpu_builds(path)]


def summary(output: str) -> str:
    """The line of an install's output that says what went wrong: its last ERROR, else its last line."""
    lines = [l.strip() for l in output.splitlines() if l.strip() and not l.lstrip().startswith("[notice]")]
    errors = [l for l in lines if l.startswith(("ERROR", "error:", "Error", "E:")) or "Error:" in l]
    line = (errors or lines or ["failed"])[-1]
    return line if len(line) <= 200 else line[:199] + "…"
