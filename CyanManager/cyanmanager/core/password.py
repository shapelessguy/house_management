"""A password another program on this PC hands to CyanManager (PUT /api/password), for the
TYPE_PASSWORD hotkey. It is in this process's memory only: never in the profile, a file or the
log, gone when CyanManager ends, and nothing gives it back: the API only says whether there is one.
"""
from __future__ import annotations

from typing import Callable

MAX = 256


class Password:
    def __init__(self):
        self.__value: str | None = None

    def __repr__(self) -> str:
        return f"<Password {'set' if self.is_set else 'not set'}>"

    @property
    def is_set(self) -> bool:
        return self.__value is not None

    def set(self, value: str) -> None:
        """ValueError if it cannot be typed as one: empty, too long, or with an Enter in it."""
        if not value or len(value) > MAX or any(ord(c) < 32 for c in value):
            raise ValueError(f"a password is 1 to {MAX} characters on one line")
        self.__value = value

    def clear(self) -> None:
        self.__value = None

    def type_with(self, type_text: Callable[[str], None]) -> None:
        if self.__value is None:
            raise ValueError("no password set: enter it in DLR-toolkit")
        try:
            type_text(self.__value)
        except Exception as e:       # not its text, which goes to the log: it could hold the password
            raise RuntimeError(f"the password could not be typed ({type(e).__name__})") from None
