"""KDE Plasma on Linux."""
from __future__ import annotations

from cyanmanager.core.ports import Platform
from cyanmanager.paths import config_dir
from pathlib import Path

from ..common.packages import install as install_packages, run_script, scripts_in
from ..common.processes import PsutilProcesses
from ..common.rules import PosixRules
from ..windows.legacy import upgrade_profile
from .borrowed import Borrowed
from .catalog import DesktopEntryCatalog
from .desktop import KdeDesktop
from cyanmanager.services.hotkeys import NAME as HOTKEYS
from cyanmanager.services.volume import NAME as VOLUME
from .hotkeys import KdeHotkeys
from .icons import ThemeIcons
from .launcher import DesktopLauncher
from .autostart import XdgAutostart
from ..common.admin import AdminHelper, AdminLauncher
from . import admin
from .volume import KdeVolume
from cyanmanager.services.audio_stream import NAME as AUDIO_STREAM
from cyanmanager.services.ports import INPUT, PROGRAMS, SOUND
from cyanmanager.services.power import NAME as POWER
from cyanmanager.services.hwmonitor import NAME as HWMONITOR
from ..common.sensors import Combined, NvmlSensors, PsutilSensors
from .sensors import IntelGpuSensors, MangoHudFps
from ..common.programs import Programs
from ..common.sound import CommandPlayer, Sound
from .timer import kde_timer
from cyanmanager.services.timer import NAME as TIMER
from .capture import KdeCapture
from .input import KdeInput
from .kwin import KWinBridge
from .power import KdePower


def create() -> Platform:
    borrowed = Borrowed()     # one file, for both
    bridge = KWinBridge()
    player = CommandPlayer("pw-play")
    volume = KdeVolume(borrowed)
    helper = AdminHelper(admin.MODULE, admin.spawn, admin.set_prompt)
    backends = {
        HOTKEYS: KdeHotkeys(borrowed=borrowed),
        VOLUME: volume,
        INPUT: KdeInput(),
        SOUND: Sound(player.play, player.stop),
        PROGRAMS: Programs(config_dir() / "tools"),
        POWER: KdePower(bridge),
        AUDIO_STREAM: KdeCapture(),
        TIMER: kde_timer(bridge),
        HWMONITOR: Combined(PsutilSensors(), NvmlSensors(), IntelGpuSensors(), MangoHudFps()),
    }
    return Platform(key="linux", name="linux_kde", desktop=KdeDesktop(bridge), processes=PsutilProcesses(),
                    catalog=DesktopEntryCatalog(), config_dir=config_dir(),
                    rules=PosixRules(), upgrade_profile=upgrade_profile, backends=backends, icons=ThemeIcons(),
                    launcher=AdminLauncher(DesktopLauncher(), helper), admin=helper, autostart=XdgAutostart(), install_packages=install_packages, audio=volume,
                    install_script=scripts_in(Path(__file__).parent / "install", ".sh"),
                    run_script=run_script)
