"""macOS: find a window in CoreGraphics' window list and check the Screen Recording permission.

ctypes only (no pyobjc), loaded on first use so this module imports on every OS. Window bounds
are global points with a top-left origin; a WindowRef from here keeps left/top in points and
has width/height in pixels at the display's backing scale (2.0 on Retina), which is what the
grabs below return, so the gear is seen at its real size.
"""

from __future__ import annotations

import ctypes
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from functools import cache
from typing import Any

from wowfish.capture import WindowRef, square_bgra
from wowfish.errors import NotSupported

CORE_GRAPHICS = "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
CORE_FOUNDATION = "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
APPLICATION_SERVICES = (
    "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
)

ON_SCREEN_ONLY = 1 << 0  # kCGWindowListOptionOnScreenOnly
EXCLUDE_DESKTOP = 1 << 4  # kCGWindowListExcludeDesktopElements
INCLUDING_WINDOW = 1 << 3  # kCGWindowListOptionIncludingWindow: just the window asked for
BOUNDS_IGNORE_FRAMING = 1 << 0  # kCGWindowImageBoundsIgnoreFraming: the window without its shadow
UTF8 = 0x08000100  # kCFStringEncodingUTF8
SINT64 = 4  # kCFNumberSInt64Type
DOUBLE = 13  # kCFNumberDoubleType

# TERM_PROGRAM of the usual hosts. macOS grants privacy permissions to the app that started
# wowfish (a double-clicked executable runs in Terminal), so that is the app to name.
_HOSTS = {
    "Apple_Terminal": "Terminal",
    "iTerm.app": "iTerm",
    "vscode": "Visual Studio Code",
    "ghostty": "Ghostty",
}


class CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class CGSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class CGRect(ctypes.Structure):
    _fields_ = [("origin", CGPoint), ("size", CGSize)]


def host_app() -> str:
    return _HOSTS.get(os.environ.get("TERM_PROGRAM", ""), "the app you started wowfish from")


@cache
def frameworks() -> tuple[Any, Any]:
    """(CoreGraphics, CoreFoundation) with the signatures wowfish calls declared."""
    if sys.platform != "darwin":
        raise NotSupported("Quartz outside macOS")
    try:
        cg = ctypes.CDLL(CORE_GRAPHICS)
        cf = ctypes.CDLL(CORE_FOUNDATION)
    except OSError as e:
        raise NotSupported(f"CoreGraphics ({e})") from e
    vp, idx = ctypes.c_void_p, ctypes.c_long  # CFIndex is a signed long
    for fn, args, res in (
        (cf.CFArrayGetCount, [vp], idx),
        (cf.CFArrayGetValueAtIndex, [vp, idx], vp),
        (cf.CFDictionaryGetValue, [vp, vp], vp),
        (cf.CFDictionaryCreate, [vp, vp, vp, idx, vp, vp], vp),
        (cf.CFStringGetLength, [vp], idx),
        (cf.CFStringGetMaximumSizeForEncoding, [idx, ctypes.c_uint32], idx),
        (cf.CFStringGetCString, [vp, ctypes.c_char_p, idx, ctypes.c_uint32], ctypes.c_bool),
        (cf.CFNumberGetValue, [vp, idx, vp], ctypes.c_bool),
        (cf.CFRelease, [vp], None),
        (cg.CGWindowListCopyWindowInfo, [ctypes.c_uint32, ctypes.c_uint32], vp),
        (cg.CGRectMakeWithDictionaryRepresentation, [vp, ctypes.POINTER(CGRect)], ctypes.c_bool),
        (
            cg.CGGetDisplaysWithRect,
            [
                CGRect,
                ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_uint32),
                ctypes.POINTER(ctypes.c_uint32),
            ],
            ctypes.c_int32,
        ),
        (cg.CGDisplayCopyDisplayMode, [ctypes.c_uint32], vp),
        (cg.CGDisplayModeGetPixelWidth, [vp], ctypes.c_size_t),
        (cg.CGDisplayModeGetWidth, [vp], ctypes.c_size_t),
        (cg.CGDisplayModeRelease, [vp], None),
        (cg.CGEventSourceCreate, [ctypes.c_int32], vp),
        (cg.CGEventCreateKeyboardEvent, [vp, ctypes.c_uint16, ctypes.c_bool], vp),
        (cg.CGEventSetFlags, [vp, ctypes.c_uint64], None),
        (cg.CGEventPost, [ctypes.c_uint32, vp], None),
    ):
        fn.argtypes, fn.restype = args, res
    return cg, cf


def constant(lib: Any, name: str) -> int:
    """The value of an exported CFStringRef/CFBooleanRef global such as kCGWindowName."""
    return ctypes.c_void_p.in_dll(lib, name).value or 0


def _string(cf: Any, ref: int | None) -> str | None:
    if not ref:
        return None
    size = cf.CFStringGetMaximumSizeForEncoding(cf.CFStringGetLength(ref), UTF8) + 1
    buf = ctypes.create_string_buffer(size)
    if not cf.CFStringGetCString(ref, buf, size, UTF8):
        return None
    return buf.value.decode("utf-8", "replace")


def _number(cf: Any, ref: int | None, kind: int = SINT64) -> float | None:
    if not ref:
        return None
    out: ctypes.c_int64 | ctypes.c_double = (
        ctypes.c_double() if kind == DOUBLE else ctypes.c_int64()
    )
    cf.CFNumberGetValue(ref, kind, ctypes.byref(out))
    return out.value


def _display_scale(cg: Any, rect: CGRect, known: dict[int, float]) -> float:
    """Pixels per point on the display that holds `rect` (2.0 on Retina); 1.0 when it cannot be
    told. `known` caches the answer per display across one window list."""
    display, count = ctypes.c_uint32(), ctypes.c_uint32()
    if (
        cg.CGGetDisplaysWithRect(rect, 1, ctypes.byref(display), ctypes.byref(count))
        or not count.value
    ):
        return 1.0
    if display.value in known:
        return known[display.value]
    mode = cg.CGDisplayCopyDisplayMode(display.value)
    scale = 1.0
    if mode:
        try:
            points = cg.CGDisplayModeGetWidth(mode)
            if points:
                scale = cg.CGDisplayModeGetPixelWidth(mode) / points
        finally:
            cg.CGDisplayModeRelease(mode)
    known[display.value] = scale
    return scale


def window_infos(
    option: int = ON_SCREEN_ONLY | EXCLUDE_DESKTOP, relative_to: int = 0
) -> list[dict[str, Any]]:
    """Every on-screen window, front to back, as plain dicts (see quartz_windows); or, with
    INCLUDING_WINDOW, the one window numbered `relative_to` wherever it is.

    Without the Screen Recording permission macOS leaves out other apps' window names.
    """
    cg, cf = frameworks()
    scales: dict[int, float] = {}
    key = {
        k: constant(cg, f"kCGWindow{k}")
        for k in ("Number", "Name", "OwnerName", "OwnerPID", "Layer", "Alpha", "Bounds")
    }
    array = cg.CGWindowListCopyWindowInfo(option, relative_to)
    if not array:
        return []
    infos: list[dict[str, Any]] = []
    try:
        for i in range(cf.CFArrayGetCount(array)):
            d = cf.CFArrayGetValueAtIndex(array, i)
            rect = CGRect()
            bounds = cf.CFDictionaryGetValue(d, key["Bounds"])
            if not bounds or not cg.CGRectMakeWithDictionaryRepresentation(
                bounds, ctypes.byref(rect)
            ):
                continue
            pid = _number(cf, cf.CFDictionaryGetValue(d, key["OwnerPID"]))
            number = _number(cf, cf.CFDictionaryGetValue(d, key["Number"]))
            alpha = _number(cf, cf.CFDictionaryGetValue(d, key["Alpha"]), DOUBLE)
            try:
                scale = _display_scale(cg, rect, scales)
            except (AttributeError, OSError, ZeroDivisionError):
                scale = 1.0
            infos.append(
                {
                    "number": None if number is None else int(number),
                    "name": _string(cf, cf.CFDictionaryGetValue(d, key["Name"])),
                    "owner": _string(cf, cf.CFDictionaryGetValue(d, key["OwnerName"])),
                    "pid": None if pid is None else int(pid),
                    "layer": int(_number(cf, cf.CFDictionaryGetValue(d, key["Layer"])) or 0),
                    "alpha": 1.0 if alpha is None else alpha,
                    "bounds": (rect.origin.x, rect.origin.y, rect.size.width, rect.size.height),
                    "scale": scale,
                }
            )
    finally:
        cf.CFRelease(array)
    return infos


def _visible(info: dict[str, Any]) -> bool:
    """A normal app window (layer 0) that shows something; the menu bar and Dock sit higher."""
    _, _, w, h = info["bounds"]
    return info.get("layer") == 0 and info.get("alpha", 1.0) > 0 and w >= 1 and h >= 1


def quartz_windows(infos: list[dict[str, Any]]) -> list[WindowRef]:
    """Every visible app window, front to back; left/top in points, width/height in pixels.

    When macOS hides the title (no Screen Recording permission) the app's name stands in for
    it, so the game is still found and doctor can say what is missing.
    """
    found: list[WindowRef] = []
    for info in infos:
        title = info.get("name") or info.get("owner") or ""
        if not _visible(info) or not title:
            continue
        x, y, w, h = info["bounds"]
        scale = info.get("scale", 1.0)
        found.append(
            WindowRef(
                title,
                info.get("pid"),
                round(x),
                round(y),
                round(w * scale),
                round(h * scale),
                handle=info.get("number"),
                scale=scale,
            )
        )
    return found


def refreshed_from_infos(infos: list[dict[str, Any]], window: WindowRef) -> WindowRef | None:
    """The window where `infos` now has it, by its number; None when it is not among them."""
    for info in infos:
        if info.get("number") == window.handle:
            x, y, w, h = info["bounds"]
            scale = info.get("scale", 1.0)
            moved = window.moved(round(x), round(y), round(w * scale), round(h * scale))
            return replace(moved, scale=scale)
    return None


def list_windows_quartz() -> list[WindowRef]:
    return quartz_windows(window_infos())


def frontmost_pid(infos: list[dict[str, Any]]) -> int | None:
    """The process that owns the front-most visible app window (the list runs front to back)."""
    return next((info.get("pid") for info in infos if _visible(info)), None)


def snapshot_quartz(number: int) -> Any:
    """The window's own pixels as BGR at the display's full resolution, even when covered; None
    when macOS will not give them (no Screen Recording permission, or the call is gone)."""
    null = CGRect(CGPoint(float("inf"), float("inf")), CGSize(0.0, 0.0))  # CGRectNull
    return _image_bgr(null, INCLUDING_WINDOW, number, BOUNDS_IGNORE_FRAMING)


def screen_quartz(window: WindowRef) -> Any:
    """The screen where `window` is, as BGR at full resolution (whatever is on top included);
    None when macOS will not give it (no Screen Recording permission)."""
    rect = CGRect(
        CGPoint(float(window.left), float(window.top)),
        CGSize(window.width / window.scale, window.height / window.scale),
    )
    return _image_bgr(rect, ON_SCREEN_ONLY, 0, 0)  # 0 = kCGNullWindowID, default (best) resolution


def _image_bgr(rect: CGRect, option: int, number: int, flags: int) -> Any:
    import numpy as np

    cg, cf = frameworks()
    create = getattr(cg, "CGWindowListCreateImage", None)
    if create is None:
        return None
    vp, size_t = ctypes.c_void_p, ctypes.c_size_t
    create.argtypes, create.restype = (
        [CGRect, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32],
        vp,
    )
    for fn, args, res in (
        (cg.CGImageGetWidth, [vp], size_t),
        (cg.CGImageGetHeight, [vp], size_t),
        (cg.CGImageGetBytesPerRow, [vp], size_t),
        (cg.CGImageGetDataProvider, [vp], vp),
        (cg.CGDataProviderCopyData, [vp], vp),
        (cg.CGImageRelease, [vp], None),
        (cf.CFDataGetBytePtr, [vp], vp),
        (cf.CFDataGetLength, [vp], ctypes.c_long),
    ):
        fn.argtypes, fn.restype = args, res
    image = create(rect, option, number, flags)
    if not image:
        return None
    try:
        w, h = cg.CGImageGetWidth(image), cg.CGImageGetHeight(image)
        row = cg.CGImageGetBytesPerRow(image)
        data = cg.CGDataProviderCopyData(cg.CGImageGetDataProvider(image))
        if not data or w < 1 or h < 1:
            return None
        try:
            raw = ctypes.string_at(cf.CFDataGetBytePtr(data), cf.CFDataGetLength(data))
        finally:
            cf.CFRelease(data)
        bgra = np.frombuffer(raw, dtype=np.uint8, count=row * h).reshape(h, row)[:, : w * 4]
        return np.ascontiguousarray(bgra.reshape(h, w, 4)[:, :, :3])
    finally:
        cg.CGImageRelease(image)


@contextmanager
def _running_app(pid: int) -> Iterator[tuple[Any, Any]]:
    """(send, app): Objective-C message sending and the NSRunningApplication for `pid` (0 when
    there is none), inside an autorelease pool."""
    objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
    ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
    vp = ctypes.c_void_p
    objc.objc_getClass.argtypes, objc.objc_getClass.restype = [ctypes.c_char_p], vp
    objc.sel_registerName.argtypes, objc.sel_registerName.restype = [ctypes.c_char_p], vp

    def send(
        obj: Any, selector: str, *args: Any, types: tuple[Any, ...] = (), res: Any = vp
    ) -> Any:
        fn = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(res, vp, vp, *types))
        return fn(obj, objc.sel_registerName(selector.encode()), *args)

    pool = send(objc.objc_getClass(b"NSAutoreleasePool"), "new")
    try:
        app = send(
            objc.objc_getClass(b"NSRunningApplication"),
            "runningApplicationWithProcessIdentifier:",
            pid,
            types=(ctypes.c_int,),
        )
        yield send, app
    finally:
        send(pool, "drain")


def icon_quartz(pid: int, size: int) -> Any:
    """The app's icon as size x size BGRA, asked of AppKit through the Objective-C runtime."""
    import cv2
    import numpy as np

    if sys.platform != "darwin":
        return None
    with _running_app(pid) as (send, app):
        icon = send(app, "icon") if app else None
        tiff = send(icon, "TIFFRepresentation") if icon else None
        if not tiff:
            return None
        raw = ctypes.string_at(send(tiff, "bytes"), send(tiff, "length", res=ctypes.c_ulong))
        img = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
        return square_bgra(img, size)


def activate_app(pid: int) -> bool:
    """Bring the app with this pid to the front (all of it: macOS focuses apps, not windows).

    Since macOS 14 AppKit grants an activation request only to the app that is active itself,
    so a bot behind some third window would be turned down. Accessibility's frontmost attribute
    has no such rule, and the bot holds that permission for its key presses anyway; AppKit is
    the fallback for when Accessibility is off (nothing could be pressed then either).
    """
    if sys.platform != "darwin":
        return False
    return _ax_frontmost(pid) or _appkit_activate(pid)


def _ax_frontmost(pid: int) -> bool:
    """Set kAXFrontmostAttribute on the app: true when Accessibility did it."""
    try:
        ax = ctypes.CDLL(APPLICATION_SERVICES)
        _, cf = frameworks()
        vp = ctypes.c_void_p
        ax.AXUIElementCreateApplication.argtypes, ax.AXUIElementCreateApplication.restype = (
            [ctypes.c_int32],
            vp,
        )
        ax.AXUIElementSetAttributeValue.argtypes = [vp, vp, vp]
        ax.AXUIElementSetAttributeValue.restype = ctypes.c_int32
        cf.CFStringCreateWithCString.argtypes = [vp, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringCreateWithCString.restype = vp
        app = ax.AXUIElementCreateApplication(pid)
        name = cf.CFStringCreateWithCString(None, b"AXFrontmost", UTF8)
        if not app or not name:
            return False
        try:
            true = vp.in_dll(cf, "kCFBooleanTrue")
            return ax.AXUIElementSetAttributeValue(app, name, true) == 0  # kAXErrorSuccess
        finally:
            cf.CFRelease(name)
            cf.CFRelease(app)
    except (OSError, AttributeError, ValueError):
        return False


def _appkit_activate(pid: int) -> bool:
    with _running_app(pid) as (send, app):
        if not app:
            return False
        ignoring_other_apps = 1 << 1  # NSApplicationActivateIgnoringOtherApps
        return bool(
            send(
                app,
                "activateWithOptions:",
                ignoring_other_apps,
                types=(ctypes.c_ulong,),
                res=ctypes.c_bool,
            )
        )


def screen_capture_available(request: bool = False) -> tuple[bool, str]:
    """Whether macOS lets this process see other apps' windows; `request` shows its prompt."""
    cg, _ = frameworks()
    fn = getattr(
        cg, "CGRequestScreenCaptureAccess" if request else "CGPreflightScreenCaptureAccess", None
    )
    if fn is None:  # before macOS 10.15 there was no such permission
        return True, "screen capture (no permission needed on this macOS)"
    fn.argtypes, fn.restype = [], ctypes.c_bool
    if fn():
        return True, "Screen Recording allowed"
    return False, (
        f"macOS Screen Recording is off for {host_app()}: turn it on in System Settings > "
        "Privacy & Security > Screen & System Audio Recording, then quit and reopen it"
    )
