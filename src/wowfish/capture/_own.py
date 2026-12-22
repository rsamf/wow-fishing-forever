"""Grab the whole window in one picture and cut boxes out of it: the window's own pixels, so the
game is still seen while another window covers it (Windows PrintWindow, macOS
CGWindowListCreateImage), or the screen where the window is (macOS, at full resolution)."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np

from wowfish.capture import Box, WindowRef

MINIMIZED = "cannot read {title}; is it minimized? Keep the game window open"


class WindowPixelsCapturer:
    def __init__(
        self, snapshot: Callable[[WindowRef], np.ndarray | None], missing: str = MINIMIZED
    ) -> None:
        self._snapshot = snapshot  # the window -> the whole window as BGR, or None
        self._missing = missing  # the error when it is None, with {title} filled in
        self._window: WindowRef | None = None

    def open(self, window: WindowRef) -> None:
        self._window = window

    def grab(self, box: Box | None = None) -> np.ndarray:
        if self._window is None:
            raise RuntimeError("capturer is not open")
        frame = self._snapshot(self._window)
        if frame is None:
            raise RuntimeError(self._missing.format(title=repr(self._window.title)))
        if box is None:
            return frame
        x, y, w, h = box
        return np.ascontiguousarray(frame[y : y + h, x : x + w])

    def close(self) -> None:
        self._window = None
