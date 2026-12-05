"""Windows 10 / 11. The Win32 parts are imported in create(): keys.py, legacy.py, edid.py
and geometry.py are pure and import anywhere (the old profiles are read on any OS)."""
from __future__ import annotations

from cyanmanager.core.ports import Platform


def create() -> Platform:
    from cyanmanager.paths import config_dir
    from pathlib import Path
    from ..common.packages import install as install_packages, run_script, scripts_in
    from ..common.processes import PsutilProcesses
    from ..common.rules import WindowsRules
    from ..common.admin import AdminHelper, AdminLauncher, Forwarded
    from . import admin
    from .autostart import RunKeyAutostart
    from .catalog import StartMenuCatalog
    from .desktop import WinDesktop
    from cyanmanager.services.hotkeys import NAME as HOTKEYS
    from .hotkeys import WindowsHotkeys
    from .icons import WindowsIcons
    from .launcher import WindowsLauncher
    from .legacy import upgrade_profile
    from cyanmanager.services.volume import NAME as VOLUME
    from .volume import WindowsVolume
    from cyanmanager.services.audio_stream import NAME as AUDIO_STREAM
    from cyanmanager.services.ports import INPUT, PROGRAMS, SOUND
    from cyanmanager.services.power import NAME as POWER
    from ..common.programs import Programs
    from ..common.sound import Sound
    from .capture import WindowsCapture
    from .input import WindowsInput
    from .power import WindowsPower
    from cyanmanager.services.timer import NAME as TIMER
    from .timer import WindowsTimer
    from cyanmanager.services.hwmonitor import NAME as HWMONITOR
    from ..common.sensors import Combined, NvmlSensors, PsutilSensors
    from .sensors import Helper as SensorsHelper
    import os
    import winsound

    def play(path):
        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)

    def stop():
        winsound.PlaySound(None, 0)

    cfg = config_dir()
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    # the programs, found by name: MultiMonitorTool, Timer.exe, CyanLauncherManager shipped with
    # the code (platform/windows/tools/); llama-server... installed into <project>/tools/
    bundled = Path(__file__).parent / "tools"
    programs = Programs([cfg / "tools", bundled], {"openrgb": [rf"{pf}\OpenRGB\OpenRGB.exe"]})

    def tool(name: str) -> Path:
        return Path(programs.find(name) or bundled / name / f"{name}.exe")

    volume = WindowsVolume()
    helper = AdminHelper(admin.MODULE, admin.spawn, admin.set_prompt)   # every window move and input goes through it
    backends = {
        HOTKEYS: WindowsHotkeys(),
        VOLUME: volume,
        INPUT: Forwarded(WindowsInput(), helper, admin.INPUT),
        SOUND: Sound(play, stop),
        PROGRAMS: programs,
        POWER: WindowsPower(tool("MultiMonitorTool")),
        AUDIO_STREAM: WindowsCapture(),
        HWMONITOR: Combined(PsutilSensors(), NvmlSensors(), SensorsHelper(helper)),
        TIMER: WindowsTimer(tool("Timer")),
    }
    catalog = StartMenuCatalog()
    return Platform(key="windows", name="windows", desktop=Forwarded(WinDesktop(), helper, admin.DESKTOP), processes=PsutilProcesses(),
                    catalog=catalog, config_dir=cfg, rules=WindowsRules(),
                    upgrade_profile=upgrade_profile, backends=backends, icons=WindowsIcons(),
                    launcher=AdminLauncher(WindowsLauncher(catalog), helper), admin=helper, autostart=RunKeyAutostart(), install_packages=install_packages, audio=volume,
                    install_script=scripts_in(Path(__file__).parent / "install", ".ps1"),
                    run_script=run_script)
