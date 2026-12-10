"""What the Folder Icon service needs from the OS: the platform's "Folder Icon" backend, the
file manager's right-click entry for folders ("Folder icon…") that opens the platform's window."""
from __future__ import annotations

from typing import Protocol


class FolderIconMenu(Protocol):
    def installed(self) -> bool:
        """The entry is in the file manager's menu."""
        ...

    def install(self) -> None:
        """Put the entry in the menu (again: it then runs this copy of CyanManager)."""
        ...

    def remove(self) -> None:
        """Take it out of the menu; nothing if it is not there."""
        ...
