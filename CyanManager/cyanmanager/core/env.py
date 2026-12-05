"""The secrets of this PC: <config dir>/.env, KEY=value lines (CyanHouse's address and this
instance's sign-in, the language model's...). Never in a profile, never in git."""
from __future__ import annotations

from pathlib import Path


def read_env(config_dir: Path) -> dict[str, str]:
    path = Path(config_dir) / ".env"
    out: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
            v = v[1:-1]
        out[k.strip().removeprefix("export ").strip()] = v
    return out
