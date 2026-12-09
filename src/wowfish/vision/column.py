"""Find a tall golden column of light over the bobber (e.g. an addon's "node sight" beam).

One frame alone is not enough: the UI is full of gold (borders, the minimap, chat, icons).
So the frame is compared with one taken just before the cast, and only pixels that are golden
now AND clearly brighter than they were count. The UI was there in both frames and drops out;
what is left is the beam. The largest patch of those pixels that is tall and narrow wins, and
its bottom is where the bobber sits.

Assumes the camera holds still between the two frames, as it does while fishing.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

WORK_WIDTH = 640  # frames are shrunk to this width first: the beam is big, detail is not needed
# OpenCV hue runs 0..179 (half of degrees). The beam measured 18..23 (~40 deg, golden yellow);
# the range is wider for its faint edges and other light.
HUE_MIN, HUE_MAX = 10, 35
SAT_MIN = 30  # the beam's glow is pale; grey/white is below this
VAL_MIN = 70
BRIGHTER_BY = 20  # V (0..255) it must have gained since the frame before the cast
MIN_HEIGHT_FRAC = 0.08  # of the frame height; the beam measured 0.24 at 1920x1187
# height / width. The beam with its ring measured 2.2..3.3; a bite's splash spray widens its
# base to 1.6..1.8 for a moment, and that must still count as the beam.
MIN_ASPECT = 1.5
# The beam alone changed ~6% of a 1920x1187 shot by more than CHANGED_BY; turning the camera by
# 30 px changed ~16%. Past MOVED_FRAC the log asks whether the camera moved.
CHANGED_BY = 15
MOVED_FRAC = 0.12


@dataclass(frozen=True)
class Column:
    x: int  # centre, frame pixels
    bottom: int  # lowest row of the beam: where the bobber is
    top: int
    width: int
    height: int


def _small_hsv(frame: np.ndarray) -> tuple[np.ndarray, float]:
    scale = min(1.0, WORK_WIDTH / frame.shape[1])
    if scale < 1.0:
        frame = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(np.ascontiguousarray(frame[:, :, :3]), cv2.COLOR_BGR2HSV), scale


def _new_golden_patches(frame: np.ndarray, before: np.ndarray) -> tuple[list[Column], float, int]:
    """Every patch that turned golden since `before` (frame pixels), the fraction of the screen
    whose brightness changed at all, and the minimum beam height in frame pixels."""
    hsv, scale = _small_hsv(frame)
    ref, _ = _small_hsv(before)
    gained = hsv[..., 2].astype(np.int16) - ref[..., 2].astype(np.int16)
    golden = cv2.inRange(hsv, (HUE_MIN, SAT_MIN, VAL_MIN), (HUE_MAX, 255, 255)) > 0
    mask = (golden & (gained > BRIGHTER_BY)).astype(np.uint8) * 255
    # join the beam's flickery edges into one patch: a tall, thin closing joins rows, not columns
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 9))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    patches = []
    for i in sorted(range(1, n), key=lambda i: -int(stats[i][4])):  # biggest area first
        x, y, w, h, _ = (int(v) for v in stats[i])
        patches.append(
            Column(
                x=round((x + w / 2) / scale),
                bottom=round((y + h) / scale),
                top=round(y / scale),
                width=round(w / scale),
                height=round(h / scale),
            )
        )
    changed = float(np.mean(np.abs(gained) > CHANGED_BY))
    return patches, changed, round(MIN_HEIGHT_FRAC * frame.shape[0])


def _is_beam(c: Column, min_height: int) -> bool:
    return c.height >= min_height and c.height >= MIN_ASPECT * c.width


def find_column(frame: np.ndarray, before: np.ndarray | None) -> Column | None:
    """The beam in `frame` (BGR) that was not in `before`; None when there is none.

    Without a `before` frame (or one of another size) there is nothing to compare with, and the
    answer is None rather than a guess among the UI's gold.
    """
    if before is None or before.shape[:2] != frame.shape[:2]:
        return None
    patches, _, min_height = _new_golden_patches(frame, before)
    return next((c for c in patches if _is_beam(c, min_height)), None)


def why_no_column(frame: np.ndarray, before: np.ndarray | None) -> str:
    """For the log: what was on screen instead of a beam, in words."""
    if before is None:
        return "no screenshot from before the cast to compare with"
    if before.shape[:2] != frame.shape[:2]:
        return (
            f"the game window changed size since the cast "
            f"({before.shape[1]}x{before.shape[0]} -> {frame.shape[1]}x{frame.shape[0]})"
        )
    patches, changed, min_height = _new_golden_patches(frame, before)
    parts = []
    if changed >= MOVED_FRAC:
        parts.append(f"{changed:.0%} of the screen changed since the cast (did the camera move?)")
    if not patches:
        parts.append("nothing on screen turned golden since the cast")
    else:
        tallest = max(patches, key=lambda c: c.height)
        parts.append(
            f"{len(patches)} new golden patch(es); the tallest is {tallest.height} px tall x "
            f"{tallest.width} wide at ({tallest.x}, {tallest.bottom}), but a beam must be at "
            f"least {min_height} px tall and {MIN_ASPECT:g}x taller than wide"
        )
    return "; ".join(parts)
