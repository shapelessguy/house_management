"""Folder Icon: a custom icon for a folder, seen by Linux (Dolphin's .directory), Windows
(desktop.ini) or both. On, the file manager's menu has "Folder icon…" for a folder; off, it has
not. The window it opens is the platform's (platform/common/folder_icon), a program of its own:
it works while CyanManager is not running, so quitting CyanManager leaves the entry in place;
only turning the service off removes it."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from ..base import BaseService

if TYPE_CHECKING:
    from .port import FolderIconMenu

NAME = "Folder Icon"
log = logging.getLogger(__name__)


class FolderIconService(BaseService):
    name = NAME
    description = "Custom folder icons."
    default_enabled = False

    def __init__(self, cm, backend: "FolderIconMenu | None"):
        super().__init__(cm)
        self.backend = backend

    @property
    def available(self) -> str | None:
        return None if self.backend is not None else "no folder menu on this platform yet"

    def on_start(self) -> None:
        self.backend.install()      # every start: it points at this copy, wherever it moved
        log.info("folder icon: the menu entry is in")

    def on_stop(self) -> None:
        # stopped because it was turned off (the page, a profile without it): out of the menu.
        # Stopped because CyanManager quits: it stays, the window does not need CyanManager.
        try:
            if self.cm.services.enabled(self.name):
                return
        except Exception:
            log.exception("folder icon: is it still on?")
        self.backend.remove()
        log.info("folder icon: the menu entry is out")
