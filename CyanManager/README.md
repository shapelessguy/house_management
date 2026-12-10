# CyanManager

Home and desktop automation for my PCs, rewritten from the Windows-only CyanManager so that the
same program runs on Fedora (KDE Plasma) and on Windows.

## The one rule: core vs platform

```
cyanmanager/
  core/        what CyanManager does: models, profiles, matching, scanning, hotkeys, services.
               It knows no OS: no OS library is imported and no OS is named in its code
               (tests/test_core_is_portable.py fails otherwise).
    ports.py   what the core needs from an OS (DesktopBackend, ProcessBackend, AppCatalog,
               ProgramRules, HotkeyBackend, IconProvider, Launcher)
  platform/    how each OS does it; picked once at startup (platform/__init__.py)
    linux_kde/ KWin scripts over D-Bus (windows, screens), desktop entries (installed apps),
               kglobalaccel (hotkeys)
    windows/   Win32 through ctypes (windows, screens, hotkeys, icons), pyvda (virtual desktops),
               the Start menu (installed apps)
    common/    what is shared: processes through psutil, path rules, display ids, PNG
    fake.py    a made-up desktop for tests and for machines with no backend
  api/         the web API (FastAPI)
```

The core and the profiles are the same on both OSes. A profile describes each application per OS (`match.linux`, `match.windows`, `launch.…`),
so one profile serves both machines.

## Run

```bash
./run.sh                                       # the tray; the first run makes .venv and installs
./run.sh scan                                  # any command: ./run.sh COMMAND... is python -m cyanmanager COMMAND...
.venv/bin/python -m cyanmanager scan          # applications, running or not, and the other windows
.venv/bin/python -m cyanmanager displays
.venv/bin/python -m cyanmanager add WINDOW_ID [NAME]
.venv/bin/python -m cyanmanager serve         # API on http://127.0.0.1:8765/docs
.venv/bin/python -m pytest
```

On Windows `run` (run.cmd) does the same, and `.venv\Scripts\python` replaces `.venv/bin/python`; tried on Windows 11.
A Windows window is on one virtual desktop or pinned to all: a layout naming every desktop pins it, one naming some puts it on the first.

Profiles are in `configurations/` here, the one in use named in `profile.txt` (`CYANMANAGER_CONFIG` to use another folder,
`CYANMANAGER_PLATFORM=fake` to run without touching the desktop).

## Displays

A display's id comes from the monitor itself (maker, model, serial), so it does not change when
the cable moves to another port or the PC boots another OS. Identical monitors that report the
same serial are numbered left to right (`…-1`, `…-2`). Windows reads the monitor's EDID from the
registry and names its maker through the same list KWin uses (`platform/windows/pnp.ids`, from
hwdata), so a screen has the same id on both OSes.

A profile is in logical pixels. Windows works in physical ones: the Windows backend divides what
is inside a scaled screen by its scale, keeping the screen's own corner, so a layout relative to
a screen means the same on both. A scaled screen then looks smaller than the room it takes, with a
gap after it on the map.

## Hotkeys

The logic is in the core: `core/keys.py` names keys the same on every OS
("Ctrl+Alt+Num6"), `core/actions.py` is what a hotkey can do (the old functions
come back there under their old names), `core/hotkeys.py` keeps the OS holding
exactly the profile's chords and runs a press on a worker thread. The profile's
`"hotkeys": {"enabled": true, "keyboard": "96%", "bindings": [...]}` holds them:
`enabled` off lets go of every key (the page's power button), `keyboard` is the layout
the page draws (full, 96%, tkl, 75%, 60%).

How a chord is taken from the OS is the platform's `HotkeyBackend`:

- **linux_kde**: KDE's own shortcut service (kglobalaccel, over D-Bus), no helper
  program; they show in System Settings › Shortcuts › CyanManager. A key KDE
  already uses is left to KDE ("taken"). They are let go when CyanManager exits.
- **windows**: `RegisterHotKey` on a thread of its own, no helper program (the old
  KeyboardHotkeys.exe is not needed). A chord another program holds is "taken";
  a few Win+ chords belong to the shell and cannot be had.

They start and stop with the services (`serve --no-services`: neither);
`python -m cyanmanager hotkeys` / `actions` list them.

## Services

What keeps running (the old CyanManager's threads): `core/services.py`. A service
is anything with a name, `start()`, `stop()` and `running`; its logic stays in its
own module. The profile's `"services": {"Volume": {"enabled": true}}` says which
run; a profile switch or an on/off from the page starts and stops them at once.
`serve` runs the profile's services (`--no-services`: none); `python -m cyanmanager
services` lists them, `service NAME on|off` sets one in the profile.

### Folder Icon

On, the file manager has **Folder icon…** on a folder's right-click menu; off, it has not
(quitting CyanManager leaves it: the window is a program of its own). The window
(`platform/common/folder_icon/`) picks an image from the PC or the internet (Iconify icons,
Openverse pictures, a pasted link; downloads go to an icon library folder first) and writes
`.dir_info.ico` (16-256 px) into the folder, then points Linux (`.directory`), Windows
(`desktop.ini`) or both at it: the window's slider, which shows what the folder has, else the
last choice. The menu entry per OS:

- **linux_kde**: a service menu, `~/.local/share/kio/servicemenus/cyanmanager-folder-icon.desktop`.
  On a network mount KIO ignores `.directory` unless `kdeglobals` › `PreviewSettings` ›
  `EnableRemoteFolderThumbnail` is on: the window turns it on the first time it gives such a
  folder a Linux icon.
- **windows**: `HKCU\Software\Classes\Directory\shell\CyanManagerFolderIcon` (no admin; on
  Windows 11 under "Show more options"). The window sets the attributes Explorer wants (the
  folder read-only, `desktop.ini` hidden and system) and tells Explorer the icon changed.

Choosing from the PC is Qt's own file dialog on both OSes, a grid of previews taken from the
file manager's thumbnail cache (`thumbs.py`: `~/.cache/thumbnails` on Linux, which it also fills;
Explorer's cache through the shell on Windows), decoded by itself only when the cache has none.

It remembers the icon library, the slider's default and the last image folder through
QSettings: `~/.config/CyanManager/FolderIcon.conf`, the registry on Windows.
