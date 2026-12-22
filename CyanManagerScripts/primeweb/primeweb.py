"""Calls the PowerShell scripts in PrimeWeb/ and returns their output as dicts."""
import json
import subprocess
from pathlib import Path

SCRIPTS = Path(__file__).parent / "PrimeWeb"


def _run(script, *args):
    # UTF-8 both ways: absences can have umlauts, which the console's code page would garble
    cmd = f"[Console]::OutputEncoding = [Text.Encoding]::UTF8; & '{SCRIPTS / script}' {' '.join(args)} | ConvertTo-Json -Depth 3"
    r = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd],
        capture_output=True, encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),   # from pythonw: no console flashing up
    )
    if r.returncode != 0 or r.stderr.strip():
        raise RuntimeError(r.stderr.strip())
    return json.loads(r.stdout)


def buchungen(datum=None):
    """Read-only. datum like '05.11.' (default today).
    Returns {'Datum', 'Eingebucht': bool, 'Buchungen': [{'Kommen','Gehen'}], 'Tagessaldo',
    'Sollzeit', 'Abwesenheit': 'GT Erholungsurlaub' or None, 'Feiertag': bool}"""
    return _run("Buchungen.ps1", f"-Datum '{datum}'" if datum else "")


def book_in():
    """Books KOMMEN now. Returns buchungen() after booking."""
    return _run("BookIn.ps1")


def book_out():
    """Books GEHEN now. Returns buchungen() after booking."""
    return _run("BookOut.ps1")
