"""A CyanManager put together: this machine's platform, the core, and the services."""
from __future__ import annotations

from cyanmanager.core.manager import CyanManager
from cyanmanager.core.ports import Platform


def build(platform: Platform | None = None) -> CyanManager:
    if platform is None:
        from cyanmanager.platform import load_platform
        platform = load_platform()
    cm = CyanManager(platform)
    from cyanmanager.services import install
    install(cm)
    from cyanmanager.triggers import Triggers
    cm.triggers = Triggers(cm)
    return cm
