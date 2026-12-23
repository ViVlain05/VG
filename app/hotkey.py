"""A system-wide shortcut on the Mac without any permission: Carbon's RegisterEventHotKey (NSEvent's global key monitor would
ask for Accessibility). Main thread only. The shortcut is taken from every app while it is registered, so figma_bar.py holds
it only while Figma is in front."""
from __future__ import annotations

import ctypes
from ctypes import CFUNCTYPE, POINTER, Structure, byref, c_int32, c_uint32, c_void_p

from .common import log

# KeyboardEvent.code -> macOS virtual key
CODES = {"KeyA": 0, "KeyS": 1, "KeyD": 2, "KeyF": 3, "KeyH": 4, "KeyG": 5, "KeyZ": 6, "KeyX": 7, "KeyC": 8, "KeyV": 9, "KeyB": 11,
         "KeyQ": 12, "KeyW": 13, "KeyE": 14, "KeyR": 15, "KeyY": 16, "KeyT": 17, "Digit1": 18, "Digit2": 19, "Digit3": 20,
         "Digit4": 21, "Digit6": 22, "Digit5": 23, "Equal": 24, "Digit9": 25, "Digit7": 26, "Minus": 27, "Digit8": 28,
         "Digit0": 29, "BracketRight": 30, "KeyO": 31, "KeyU": 32, "BracketLeft": 33, "KeyI": 34, "KeyP": 35, "KeyL": 37,
         "KeyJ": 38, "Quote": 39, "KeyK": 40, "Semicolon": 41, "Backslash": 42, "Comma": 43, "Slash": 44, "KeyN": 45,
         "KeyM": 46, "Period": 47, "Space": 49, "Backquote": 50, "F1": 122, "F2": 120, "F3": 99, "F4": 118, "F5": 96, "F6": 97,
         "F7": 98, "F8": 100, "F9": 101, "F10": 109, "F11": 103, "F12": 111}
MODS = {"meta": 256, "shift": 512, "alt": 2048, "ctrl": 4096}
KEYB, PRESSED = 0x6B657962, 5                       # kEventClassKeyboard, kEventHotKeyPressed


class _Id(Structure):
    _fields_ = [("sig", c_uint32), ("id", c_uint32)]


class _Type(Structure):
    _fields_ = [("cls", c_uint32), ("kind", c_uint32)]


_s: dict = {"lib": None, "cb": None, "ref": None, "key": None, "fn": None, "bad": None}


def parse(key) -> tuple[int, int] | None:
    """{"code": "KeyQ", "ctrl": true} -> (virtual key, modifiers); None if it can't be a shortcut."""
    if not isinstance(key, dict) or key.get("code") not in CODES:
        return None
    m = sum(v for k, v in MODS.items() if key.get(k))
    if not m & ~MODS["shift"] and not (key["code"][0] == "F" and key["code"][1:].isdigit()):
        return None                                 # a bare letter would be lost for typing
    return CODES[key["code"]], m


def _lib():
    if _s["lib"] is None:
        c = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
        proc = CFUNCTYPE(c_int32, c_void_p, c_void_p, c_void_p)
        c.GetEventDispatcherTarget.restype = c_void_p
        c.InstallEventHandler.argtypes = [c_void_p, proc, c_uint32, POINTER(_Type), c_void_p, c_void_p]
        c.RegisterEventHotKey.argtypes = [c_uint32, c_uint32, _Id, c_void_p, c_uint32, POINTER(c_void_p)]
        c.UnregisterEventHotKey.argtypes = [c_void_p]

        def fire(_call, _event, _data):
            try:
                _s["fn"]()
            except Exception as e:  # noqa: BLE001
                log("[hotkey]", repr(e))
            return 0
        _s["cb"] = proc(fire)                       # kept: Carbon holds only the address
        r = c.InstallEventHandler(c.GetEventDispatcherTarget(), _s["cb"], 1, byref(_Type(KEYB, PRESSED)), None, None)
        if r:
            raise OSError(f"InstallEventHandler {r}")
        _s["lib"] = c
    return _s["lib"]


def hold(key, fn=None) -> bool:
    """Take this shortcut (None = let it go). False = it can't be taken (another app holds it). Cheap to call again."""
    want = parse(key) if key else None
    if want == _s["key"]:
        return True
    if want is not None and want == _s["bad"]:
        return False
    if _s["ref"] is not None:
        _s["lib"].UnregisterEventHotKey(_s["ref"])
    _s.update(ref=None, key=None)
    if want is None:
        return not key
    ref = c_void_p()
    c = _lib()
    r = c.RegisterEventHotKey(want[0], want[1], _Id(0x56474647, 1), c.GetEventDispatcherTarget(), 0, byref(ref))
    if r:
        _s["bad"] = want
        log("[hotkey] not taken:", key, r)
        return False
    _s.update(ref=ref, key=want, fn=fn, bad=None)
    return True


def test_fire() -> int:
    """The same event the system sends (test hook, figma_bar.debug)."""
    c = _lib()
    ev = c_void_p()
    c.CreateEvent.argtypes = [c_void_p, c_uint32, c_uint32, ctypes.c_double, c_uint32, POINTER(c_void_p)]
    c.SendEventToEventTarget.argtypes = [c_void_p, c_void_p]
    c.CreateEvent(None, KEYB, PRESSED, 0.0, 0, byref(ev))
    return c.SendEventToEventTarget(ev, c.GetEventDispatcherTarget())