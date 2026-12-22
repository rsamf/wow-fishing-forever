"""Marks a Save button while what is typed beside it differs from what the config file holds."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

UNSAVED = "warning"  # the button's look while there is something to save
SUFFIX = " (unsaved)"


class SaveButton:
    """`current` reads the fields as typed and `saved` the matching config values, both in a
    form that compares equal when nothing has changed; a `current` that cannot be read (not a
    number yet) counts as changed. `refresh` is cheap enough to call on every GUI tick."""

    def __init__(
        self, button: Any, bootstyle: str, current: Callable[[], Any], saved: Callable[[], Any]
    ) -> None:
        self.button = button
        self._style = bootstyle
        self._text = str(button.cget("text"))
        self._current, self._saved = current, saved
        self._unsaved: bool | None = None

    def refresh(self) -> None:
        try:
            unsaved = self._current() != self._saved()
        except (ValueError, TypeError, IndexError):
            unsaved = True
        if unsaved == self._unsaved:
            return
        self._unsaved = unsaved
        self.button.configure(
            text=self._text + SUFFIX if unsaved else self._text,
            bootstyle=UNSAVED if unsaved else self._style,
        )
