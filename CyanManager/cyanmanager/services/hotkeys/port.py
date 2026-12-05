"""What the hotkeys need from the OS: each platform provides it as its "Hotkeys" backend."""
from __future__ import annotations

from typing import Callable, Mapping, Protocol

from .keys import Chord


class HotkeyBackend(Protocol):
    """Global key chords: how they are taken from the OS is the platform's business
    (a shortcut service, a keyboard hook, a helper program)."""

    def bind(self, chords: Mapping[str, Chord], labels: Mapping[str, str],
             on_press: Callable[[str], None]) -> Mapping[str, str | None]:
        """Hold exactly these chords (id -> chord), letting go of any other held before.
        labels: id -> what it does, for the OS's own shortcut lists. on_press(id) is called
        on each press, from any thread. Returns id -> None if held, else why not."""
        ...

    def release(self) -> None:
        """Let go of every chord (on exit: the keys must work again without us)."""
        ...
