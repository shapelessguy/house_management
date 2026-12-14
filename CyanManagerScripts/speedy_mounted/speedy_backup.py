"""SPEEDY backup: the chosen folders and files of this PC mirrored onto the SPEEDY SSD.

On SPEEDY (btrfs, mounted at /mnt/SPEEDY):
    backup/                  a subvolume owned by the user: the mirror
        linux/<full path>    each chosen folder or file, at its own path (/home/x/Documents ->
                             backup/linux/home/x/Documents)
    snapshots/<date>         a read-only snapshot of backup/ after each backup: older versions
                             of files, unchanged files taking no extra space
`prepare_command()` makes both, as root, once.

The copying is rsync's (-rlpt: folders, links, permissions, times; quick check by size and
modification time). plan() is a dry run: what a backup would do, per chosen path: files
new on SPEEDY, files that differ (overwritten), files gone from the PC (removed). run() then
copies; overwriting and removing only when the user allowed it for that path.

A path is "available" when it can be read now: one under a mount point of /etc/fstab that is
not mounted (/mnt/EARTH, noauto) is not, rather than an empty folder whose mirror would be
removed.

The chosen paths are in CONFIG, per OS.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import trigger

OS_KEY = "windows" if sys.platform.startswith("win") else "linux"
ROOT = Path(trigger.MOUNT_POINT)
BACKUP = ROOT / "backup"
SNAPSHOTS = ROOT / "snapshots"
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "speedy_backup" / "config.json"

RSYNC = ["rsync", "-rlpt", "--mkpath"]
ENV = {**os.environ, "LC_ALL": "C"}
ASKPASS = "/usr/bin/ksshaskpass"


# ------------------------------------------------------------------ settings

def load_config() -> dict:
    cfg = {"entries": {}, "last": {}}
    try:
        cfg.update(json.loads(CONFIG.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(CONFIG)


def entries(cfg: dict) -> list[str]:
    return list(cfg["entries"].get(OS_KEY, []))


def set_entries(cfg: dict, paths: list[str]) -> None:
    cfg["entries"][OS_KEY] = sorted(dict.fromkeys(paths))


def dest_for(path: str) -> Path:
    return BACKUP / OS_KEY / path.lstrip("/")


# ------------------------------------------------------------------ is it there?

@dataclass
class Avail:
    ok: bool
    why: str = ""          # not ok: what is wrong
    kind: str = ""         # ok: "dir" or "file"


def _unescape(s: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), s)


def _fstab() -> list[tuple[str, list[str]]]:
    out = []
    try:
        for line in Path("/etc/fstab").read_text().splitlines():
            f = line.split()
            if len(f) >= 4 and not f[0].startswith("#"):
                out.append((_unescape(f[1]).rstrip("/") or "/", f[3].split(",")))
    except OSError:
        pass
    return out


def _mounted() -> set[str]:
    try:
        return {_unescape(l.split()[4]) for l in Path("/proc/self/mountinfo").read_text().splitlines()}
    except OSError:
        return set()


def availability(path: str) -> Avail:
    p = os.path.abspath(path)
    if p == str(ROOT) or p.startswith(str(ROOT) + "/"):
        return Avail(False, "on SPEEDY itself")
    best = None
    for mp, opts in _fstab():
        if mp != "/" and (p == mp or p.startswith(mp + "/")) and (best is None or len(mp) > len(best[0])):
            best = (mp, opts)
    if best and best[0] not in _mounted() and "x-systemd.automount" not in best[1]:
        return Avail(False, f"{best[0]} is not mounted")
    if os.path.isdir(p):
        kind = "dir"
    elif os.path.isfile(p) or os.path.islink(p):
        kind = "file"
    else:
        return Avail(False, "not found")
    if not os.access(p, os.R_OK | (os.X_OK if kind == "dir" else 0)):
        return Avail(False, "not readable")
    return Avail(True, kind=kind)


def availability_timed(path: str, timeout: float = 5.0) -> Avail:
    """availability(), giving up after timeout (a network share that does not answer)."""
    box: list[Avail] = []
    t = threading.Thread(target=lambda: box.append(availability(path)), daemon=True)
    t.start()
    t.join(timeout)
    return box[0] if box else Avail(False, "not answering")


# ------------------------------------------------------------------ SPEEDY

def speedy_mounted() -> bool:
    return trigger.mounted() is not None


def prepared() -> bool:
    """backup/ is there as a subvolume (inode 256) this user can write to."""
    try:
        return os.stat(BACKUP).st_ino == 256 and os.access(BACKUP, os.W_OK) and os.access(SNAPSHOTS, os.W_OK)
    except OSError:
        return False


def prepare() -> tuple[bool, str]:
    """Make backup/ (a subvolume) and snapshots/ on SPEEDY, owned by this user: as root,
    through sudo (the FIDO key; its askpass dialog if the key is not touched)."""
    script = (f"[ -e '{BACKUP}' ] || btrfs subvolume create '{BACKUP}'; mkdir -p '{SNAPSHOTS}' && "
              f"chown {os.getuid()}:{os.getgid()} '{BACKUP}' '{SNAPSHOTS}'")
    r = subprocess.run(["sudo", "-A", "--", "sh", "-c", script], stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, env={**os.environ, "SUDO_ASKPASS": ASKPASS})
    said = [l for l in (r.stderr or r.stdout).strip().splitlines() if "touch the FIDO" not in l]
    return r.returncode == 0, said[-1] if said else ""


def snapshots() -> list[str]:
    try:
        return sorted(p.name for p in SNAPSHOTS.iterdir() if p.is_dir())
    except OSError:
        return []


def snapshot() -> tuple[bool, str]:
    name = time.strftime("%Y-%m-%d_%H-%M-%S")
    r = subprocess.run(["btrfs", "subvolume", "snapshot", "-r", str(BACKUP), str(SNAPSHOTS / name)],
                       capture_output=True, text=True, env=ENV)
    if r.returncode == 0:
        return True, name
    return False, ((r.stderr or r.stdout).strip().splitlines() or [f"btrfs failed ({r.returncode})"])[-1]


def space() -> tuple[int, int] | None:
    """(free, total) bytes on SPEEDY."""
    try:
        s = os.statvfs(ROOT)
        return s.f_bavail * s.f_frsize, s.f_blocks * s.f_frsize
    except OSError:
        return None


def holders() -> str:
    """Who keeps SPEEDY busy: "kwrite (pid 123), bash (pid 456)" (this user's programs)."""
    r = subprocess.run(["lsof", "-w", "-F", "pc", str(ROOT)], capture_output=True, text=True)
    found, pid = [], ""
    for line in r.stdout.splitlines():
        if line.startswith("p"):
            pid = line[1:]
        elif line.startswith("c") and pid:
            found.append(f"{line[1:]} (pid {pid})")
            pid = ""
    return ", ".join(dict.fromkeys(found))


def unmount() -> tuple[bool, str]:
    """Unmount SPEEDY and power it off, ready to unplug: through udisks, as Dolphin's "Safely
    remove" (no prompt: /etc/polkit-1/rules.d/49-speedy-unmount.rules)."""
    m = trigger.mounted()
    if m is None:
        return True, "SPEEDY was not mounted"
    r = subprocess.run(["udisksctl", "unmount", "--no-user-interaction", "-b", m["device"]],
                       capture_output=True, text=True, env=ENV)
    if r.returncode != 0:
        said = (r.stderr or r.stdout).strip().splitlines()[-1:] or ["?"]
        who = holders()
        if who or "busy" in said[0].lower():
            return False, f"SPEEDY is in use{': ' + who if who else ''}. Close it and try again."
        return False, said[0]
    p = subprocess.run(["udisksctl", "power-off", "--no-user-interaction", "-b", m["device"]],
                       capture_output=True, text=True, env=ENV)
    if p.returncode != 0:
        return True, "Unmounted (not powered off: wait a moment before unplugging)."
    return True, "Unmounted: SPEEDY can be unplugged."


# ------------------------------------------------------------------ Bitwarden

# The Bitwarden CLI keeps the whole vault, encrypted with the master password, in its data
# file. Each backup syncs it (no password needed) and copies it to SPEEDY without what could
# log in to the account: the API key is dropped and the access token is replaced by an
# expired, unsigned one (bw still sees an account it can unlock: without any token it says
# "unauthenticated" and refuses). Nothing asks for the master password here: it is typed
# only when restoring, into bw itself (README.txt next to the copy says how).
#
# Next to it, bw: the standalone Bitwarden CLI (no node needed) of the same version as the bw
# here that wrote the data, so the copy opens offline. When that version changes, the backup
# downloads the matching standalone build from Bitwarden's GitHub release, checks its SHA-256
# against the one GitHub publishes for it, and replaces bw. Each snapshot then keeps a data.json
# with the bw that reads it.

BW_DATA = Path.home() / ".config" / "Bitwarden CLI" / "data.json"
BW_DEST = BACKUP / "bitwarden"
BW_BIN = BW_DEST / "bw"
BW_BIN_VERSION = BW_DEST / "bw.version"       # "<version>\n<release file> <sha256:...>"
BW_REPO = "bitwarden/clients"
BW_README = """Bitwarden vault, as the Bitwarden CLI keeps it: encrypted with the master password.
Login tokens are removed: this copy cannot sign in to the account.

To open it, offline too: ./bw next to this file is the Bitwarden CLI {version}, standalone
(no node or npm needed; official release file {asset}, checked against its SHA-256).

    mkdir -p ~/bw-restore && cp data.json bw ~/bw-restore/ && cd ~/bw-restore
    export BITWARDENCLI_APPDATA_DIR=~/bw-restore
    export BW_SESSION="$(./bw unlock --raw)"        # asks for the master password
    ./bw export --format json --output ~/bitwarden_restored.json
    ./bw lock

("Unable to fetch ServerConfig ... Refresh Access token error" is expected: this copy cannot log in.
A wrong password says "Invalid master password"; with --raw, success prints nothing.)

Older copies, each with the bw of its time: /mnt/SPEEDY/snapshots/<date>/bitwarden/
"""


def _bw() -> str | None:
    import shutil
    found = shutil.which("bw")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "bw"
    return str(local) if local.exists() else None


def _bw_version(bw: str) -> str | None:
    try:
        r = subprocess.run([bw, "--version"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    v = r.stdout.strip()
    return v if r.returncode == 0 and re.fullmatch(r"\d+\.\d+\.\d+", v) else None


def speedy_bw() -> tuple[str, str] | None:
    """The standalone bw on SPEEDY: (version, release file), from bw.version."""
    try:
        lines = BW_BIN_VERSION.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    return (lines[0].strip(), lines[1].split()[0]) if len(lines) >= 2 and BW_BIN.exists() else None


def update_speedy_bw(version: str) -> tuple[bool, str]:
    """Put the standalone bw of this version on SPEEDY: from the GitHub release cli-v<version>,
    its SHA-256 checked against the digest GitHub gives for the file."""
    import hashlib
    import platform
    import urllib.request
    import zipfile
    arch = {"x86_64": "", "amd64": "", "aarch64": "-arm64", "arm64": "-arm64"}.get(platform.machine().lower())
    if arch is None or not re.fullmatch(r"\d+\.\d+\.\d+", version):
        return False, f"no standalone bw for {platform.machine()} {version}"
    name = f"bw-bit-linux{arch}-{version}.zip"
    head = {"User-Agent": "speedy-backup", "Accept": "application/vnd.github+json"}
    zip_tmp, bin_tmp = BW_DEST / "bw.zip.tmp", BW_DEST / "bw.tmp"
    try:
        url = f"https://api.github.com/repos/{BW_REPO}/releases/tags/cli-v{version}"
        with urllib.request.urlopen(urllib.request.Request(url, headers=head), timeout=30) as r:
            assets = json.load(r).get("assets", [])
        asset = next((a for a in assets if a.get("name") == name), None)
        if asset is None:
            return False, f"{name} is not in the release"
        digest = str(asset.get("digest") or "")
        if not digest.startswith("sha256:"):
            return False, f"no SHA-256 published for {name}"
        h = hashlib.sha256()
        with urllib.request.urlopen(urllib.request.Request(asset["browser_download_url"],
                                                           headers={"User-Agent": "speedy-backup"}), timeout=60) as r, \
                open(zip_tmp, "wb") as f:
            while chunk := r.read(1 << 20):
                h.update(chunk); f.write(chunk)
                if f.tell() > 400 << 20:
                    return False, f"{name} is larger than expected"
        if "sha256:" + h.hexdigest() != digest:
            return False, f"{name}: SHA-256 does not match the published one: not used"
        with zipfile.ZipFile(zip_tmp) as z, z.open("bw") as src, open(bin_tmp, "wb") as dst:
            while chunk := src.read(1 << 20):
                dst.write(chunk)
        os.chmod(bin_tmp, 0o755)
        if _bw_version(str(bin_tmp)) != version:
            return False, f"the downloaded bw does not say {version}: not used"
        bin_tmp.replace(BW_BIN)
        BW_BIN_VERSION.write_text(f"{version}\n{name} {digest}\n", encoding="utf-8")
        return True, f"bw {version} stored"
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
        return False, f"bw {version} not downloaded: {e}"
    finally:
        for t in (zip_tmp, bin_tmp):
            t.unlink(missing_ok=True)


def _neutral_token(token: str) -> str:
    """The access token with its times in 2001 and no signature: no server takes it."""
    import base64
    try:
        head, body, _ = token.split(".")
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (ValueError, TypeError):
        claims = {}
        head = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').decode().rstrip("=")
    claims.update(exp=1_000_000_000, nbf=1_000_000_000, iat=1_000_000_000)
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"{head}.{body}.x"


def bitwarden_backup() -> tuple[bool, str]:
    """bw sync, then the vault's data file onto SPEEDY, its login tokens taken out.
    Not ok also when the copy was made but bw sync failed (offline): then it is the last sync's."""
    if not BW_DATA.exists():
        return False, "no Bitwarden CLI data (bw login first)"
    bw = _bw()
    synced = "not synced: bw not found"
    if bw:
        try:
            r = subprocess.run([bw, "sync"], capture_output=True, text=True, timeout=90, stdin=subprocess.DEVNULL,
                               env={k: v for k, v in ENV.items() if k != "BW_SESSION"})
            out = (r.stdout + r.stderr).strip().splitlines()
            synced = "synced" if r.returncode == 0 else f"not synced: {out[-1] if out else r.returncode}"
        except subprocess.TimeoutExpired:
            synced = "not synced: bw did not answer"
    try:
        data = json.loads(BW_DATA.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return False, f"cannot read {BW_DATA}: {e}"
    for k in list(data):
        if k.endswith(("_token_apiKeyClientId", "_token_apiKeyClientSecret", "_token_refreshToken")):
            del data[k]
        elif k.endswith("_token_accessToken") and isinstance(data[k], str):
            data[k] = _neutral_token(data[k])
    vaults = [v for k, v in data.items() if k.endswith("_ciphers_ciphers") and isinstance(v, dict)]
    if not vaults:
        return False, "the Bitwarden data has no vault in it (bw sync never ran?)"
    try:
        BW_DEST.mkdir(mode=0o700, exist_ok=True)
        os.chmod(BW_DEST, 0o700)
        tmp = BW_DEST / "data.json.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        tmp.replace(BW_DEST / "data.json")
    except OSError as e:
        return False, f"cannot write to SPEEDY: {e}"
    said, ok = [f"{sum(map(len, vaults))} items copied", synced], synced == "synced"
    here = _bw_version(bw) if bw else None          # the bw that wrote the data
    stored = speedy_bw()
    if here and (stored is None or stored[0] != here):
        done, text = update_speedy_bw(here)
        said.append(text)
        ok = ok and done
        stored = speedy_bw()
    elif not here:
        said.append("bw version unknown: standalone bw not checked")
        ok = False
    try:
        (BW_DEST / "README.txt").write_text(BW_README.format(version=stored[0] if stored else "(missing)",
                                                             asset=stored[1] if stored else "-"), encoding="utf-8")
    except OSError:
        pass
    return ok, ", ".join(said)


# ------------------------------------------------------------------ plan and run

@dataclass
class Plan:
    path: str
    kind: str
    files: int = 0              # files in the source
    size: int = 0               # their bytes
    new: int = 0
    new_bytes: int = 0
    overwrite: int = 0
    overwrite_bytes: int = 0
    remove: int = 0
    error: str = ""
    # the files themselves, relative to the chosen folder: {"new"|"overwrite"|"remove": [(name, bytes)]}
    items: dict[str, list[tuple[str, int]]] = field(default_factory=lambda: {"new": [], "overwrite": [], "remove": []})

    @property
    def overwrite_pct(self) -> float:
        return 100.0 * self.overwrite / self.files if self.files else 0.0

    @property
    def remove_pct(self) -> float:
        on_speedy = self.files - self.new + self.remove
        return 100.0 * self.remove / on_speedy if on_speedy else 0.0

    @property
    def changes(self) -> int:
        return self.new + self.overwrite + self.remove


def _src_dst(path: str, kind: str) -> tuple[str, str]:
    if kind == "dir":
        return path.rstrip("/") + "/", str(dest_for(path)) + "/"
    return path, str(dest_for(path).parent) + "/"


def _num(s: str) -> int:
    return int(s.replace(",", ""))


def parse_dry_run(out: str, pl: Plan) -> Plan:
    for line in out.splitlines():
        if line.startswith("*deleting"):
            name = line.split("|", 2)[-1] if "|" in line else line[len("*deleting"):].strip()
            if not name.endswith("/"):
                pl.remove += 1
                pl.items["remove"].append((name, 0))
            continue
        if m := re.match(r"Number of files: ([\d,]+)(?: \(reg: ([\d,]+))?", line):
            pl.files = _num(m.group(2) or m.group(1))
            continue
        if m := re.match(r"Total file size: ([\d,]+) bytes", line):
            pl.size = _num(m.group(1))
            continue
        parts = line.split("|", 2)
        if len(parts) != 3 or len(parts[0]) < 3:
            continue
        i, length, name = parts
        if i[1] not in "fL" or i[0] not in "<>c":
            continue                         # folders; attribute changes only (".f..p...")
        n = int(length) if length.isdigit() else 0
        if "+++" in i:
            pl.new += 1; pl.new_bytes += n
            pl.items["new"].append((name, n))
        elif i[0] in "<>":                   # sent again: it differs (size or time)
            pl.overwrite += 1; pl.overwrite_bytes += n
            pl.items["overwrite"].append((name, n))
    return pl


def plan(path: str, kind: str) -> Plan:
    pl = Plan(path, kind)
    src, dst = _src_dst(path, kind)
    r = subprocess.run([*RSYNC, "--dry-run", "--delete", "--itemize-changes", "--out-format=%i|%l|%n", "--stats",
                        src, dst], capture_output=True, text=True, errors="replace", env=ENV)
    parse_dry_run(r.stdout, pl)
    if r.returncode not in (0, 23, 24):
        pl.error = (r.stderr.strip().splitlines() or [f"rsync failed ({r.returncode})"])[-1]
    elif r.returncode == 23:
        pl.error = "some files cannot be read"
    return pl


_running: subprocess.Popen | None = None      # the rsync copying now


def stop_running() -> None:
    p = _running
    if p is not None and p.poll() is None:
        p.terminate()


def file_paths(pl: Plan, name: str) -> tuple[Path, Path]:
    """A file of the plan (name as in pl.items): its path on the PC and on SPEEDY."""
    if pl.kind == "dir":
        return Path(pl.path) / name, dest_for(pl.path) / name
    return Path(pl.path), dest_for(pl.path)


@dataclass
class Outcome:
    path: str
    ok: bool
    text: str


def run(pl: Plan, overwrite: bool, remove: bool, progress: Callable[[int], None],
        cancelled: Callable[[], bool]) -> Outcome:
    """Copy one chosen path to SPEEDY. progress(bytes copied so far)."""
    src, dst = _src_dst(pl.path, pl.kind)
    cmd = [*RSYNC, "--info=progress2", "--no-inc-recursive", "--out-format="]
    if remove and pl.remove:
        cmd += ["--delete", f"--max-delete={pl.remove}"]     # no more than were shown
    if not overwrite:
        cmd.append("--ignore-existing")
    global _running
    p = _running = subprocess.Popen([*cmd, src, dst], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=ENV)
    err: list[str] = []
    threading.Thread(target=lambda: err.extend(p.stderr.read().decode(errors="replace").splitlines()),
                     daemon=True).start()
    buf = b""
    while True:
        chunk = p.stdout.read1(4096) if hasattr(p.stdout, "read1") else p.stdout.read(4096)
        if not chunk:
            break
        buf += chunk
        *parts, buf = re.split(rb"[\r\n]", buf)
        for part in parts:
            if m := re.match(rb"\s*([\d,]+)\s+\d+%", part):
                progress(_num(m.group(1).decode()))
        if cancelled():
            p.terminate()
    code = p.wait()
    time.sleep(0.05)
    if cancelled():
        return Outcome(pl.path, False, "cancelled")
    if code in (0, 24):
        return Outcome(pl.path, True, "done")
    if code == 25:
        return Outcome(pl.path, False, "more files to remove than you allowed: stopped removing")
    last = [l for l in err if l.strip()][-3:]
    return Outcome(pl.path, False, ("some files could not be copied: " if code == 23 else f"rsync {code}: ")
                   + " / ".join(last))
