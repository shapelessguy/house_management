#!/bin/sh
# CyanManager from a fresh clone: ./run.sh (the tray) or ./run.sh COMMAND...
# The first run makes .venv and installs; later runs again only when pyproject.toml changed.
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
    command -v python3.14 >/dev/null || { echo "CyanManager needs Python 3.14: python3.14 not found" >&2; exit 1; }
    python3.14 -m venv --system-site-packages .venv
fi
if ! cmp -s pyproject.toml .venv/pyproject.installed; then
    .venv/bin/python -m pip install -e '.[dev]'
    cp pyproject.toml .venv/pyproject.installed
fi
[ $# -eq 0 ] && set -- tray
exec .venv/bin/python -m cyanmanager "$@"
