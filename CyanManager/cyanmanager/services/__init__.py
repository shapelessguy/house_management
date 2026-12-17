"""Services: the parts of CyanManager that keep running (the old CyanManager's threads),
each a plug-in of its own here.

A service is a package, cyanmanager/services/<name>/, split as the rest:
  service.py  its logic, OS-agnostic: a name, start(), stop(), `running` (core/services.py
              decides when it runs, from the profile's "services")
  port.py     what it needs from the OS, if anything: each platform provides that as
              Platform.backends[<its name>] (cyanmanager/platform/<os>/)
  api.py      its part of the web API, if any: add_routes(app, service)
What several need from the OS (keys and mouse, sounds, programs) is in ports.py.
Its settings: `settings` (core/services.py), or a section of the profile of its own
(store.section / put_section) when they are more than settings (the Monitoring graphs).
Neither the core nor another service imports a service: install() puts them in; one
uses another only through cm.services (its actions, or by name, duck-typed).
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cyanmanager.core.manager import CyanManager


def install(cm: "CyanManager") -> None:
    """Every service this version has, given its backends on this platform."""
    from .api_server import ApiServerService
    from .audio_stream import NAME as AUDIO_STREAM, AudioStreamService
    from .clef import ClefService
    from .cyanhouse import CyanHouseService
    from .desk import DeskService
    from .docling import DoclingService
    from .folder_icon import NAME as FOLDER_ICON, FolderIconService
    from .hwmonitor import NAME as HWMONITOR, HardwareMonitorService
    from .ports import INPUT, PROGRAMS, SOUND
    from .power import NAME as POWER, PowerService
    from .lights import LightsService
    from .stt import SttService
    from .timer import NAME as TIMER, TimerService
    from .tv import TvService
    from .sensors import SensorsService
    from .volume import NAME as VOLUME, VolumeService
    b = cm.platform.backends
    for s in (
        VolumeService(cm, b.get(VOLUME), b.get(SOUND)),
        CyanHouseService(cm),
        TvService(cm),
        SensorsService(cm),
        LightsService(cm, b.get(PROGRAMS)),
        DeskService(cm, b.get(INPUT), b.get(SOUND), b.get(VOLUME)),
        TimerService(cm, b.get(TIMER)),
        PowerService(cm, b.get(POWER), b.get(INPUT)),
        AudioStreamService(cm, b.get(AUDIO_STREAM)),
        SttService(cm),
        DoclingService(cm),
        ClefService(cm, b.get(PROGRAMS)),
        ApiServerService(cm, b.get(INPUT)),
        HardwareMonitorService(cm, b.get(HWMONITOR)),
        FolderIconService(cm, b.get(FOLDER_ICON)),
    ):
        cm.services.register(s)
