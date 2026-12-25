"""✦ over the Figma window (Dima, 2026-12-23): a square star beside Figma's toolbar and the same bar as on VG's board — no window
frame, as if they were a part of Figma.

Figma draws a title bar with a cross on every plugin window and has no way to turn it off, but a plugin may run with its
window hidden. So the plugin (app/static/figma) stays invisible and only reads / draws in the file, and what the user sees is
two borderless, see-through panels of VG that follow Figma's window (its place comes from the window list; no permission is
needed for that). They show only while Figma is in front and the plugin runs in the file on screen. A click on them doesn't
take Figma out of front (non-activating panels).

macOS only. Elsewhere, or if the panels can't be made, figma.py says overlay = False and the plugin shows its own window."""
from __future__ import annotations

import json
import os
import sys
import threading
import time

from .common import log

BUNDLES = {"com.figma.Desktop", "com.figma.DesktopBeta"}
M = 16                                     # see-through margin around the pills: room for their shadows
TOOLBAR = 586                              # Figma's own toolbar with every tool in it (Dima's screenshot, 2026-12-23), centred
BAR_W = TOOLBAR + 8 + 48 + 2 * M           # the bar is as wide as ✦ + gap + toolbar under it, so both edges line up
STAR = 48 + 2 * M
SIDE = 346                                 # see-through room to the left of the bar: the menu opens there when the text is long
LEFT = -TOOLBAR / 2 - 8 - 48 - M           # 8 pt clear of the toolbar
HOME = {"bar": (LEFT, 76 - M), "star": (LEFT, 12 - M)}               # left edge from the window's centre, bottom from its bottom
_s: dict = {"ok": None, "open": False, "busy": False, "news": False, "h": 71 - 20 + 2 * M, "rect": None, "fake": None,
            "agent": {}, "shown": {"star": False, "bar": False}, "timer": None, "moved": 0, "hot": [], "left": None, "mouse": None, "mon": [],
            "cap": False, "keybad": False, "drag": False, "dragc": None, "over": False, "hold": False, "dragt": 0.0}
_p: dict = {}                              # "star" / "bar" -> {"panel", "view"}; plus the handler object (kept alive here)
_cls: dict = {}


def available() -> bool:
    """Panels can be shown here (made on first use). Any thread."""
    if sys.platform != "darwin" or os.environ.get("VG_NO_FIGMA_BAR"):
        return False
    if _s["ok"] is None:
        from . import tray
        if tray._st["window"] is None:     # no Cocoa loop (tests, a bare server)
            return False
        ev = threading.Event()

        def go():
            try:
                _build()
                _s["ok"] = True
            except Exception as e:  # noqa: BLE001
                _s["ok"] = False
                log("[figma bar] no panels, the plugin keeps its window:", repr(e))
            ev.set()
        _on_main(go)
        ev.wait(8)
    return bool(_s["ok"])


def _on_main(fn, *a) -> None:
    from PyObjCTools import AppHelper
    AppHelper.callAfter(fn, *a)


# ------------------------------------------------------------------ Cocoa
def _classes() -> dict:
    if _cls:
        return _cls
    import objc
    from AppKit import NSApplication, NSObject, NSPanel, NSPasteboard
    from WebKit import WKWebView

    class VGFigmaPanel(NSPanel):
        def canBecomeKeyWindow(self):
            return True

        def performKeyEquivalent_(self, ev):
            # Figma is the active app, so the Edit menu that serves ⌘C / ⌘V is not ours: do it here
            if ev.modifierFlags() & (1 << 20):
                k = str(ev.charactersIgnoringModifiers() or "").lower()
                act = {"c": "copy:", "v": "paste:", "x": "cut:", "a": "selectAll:", "z": "undo:"}.get(k)
                if k == "v" and _drop(_paths(NSPasteboard.generalPasteboard())):      # files copied in Finder
                    return True
                if act and self.firstResponder() is not None:
                    return bool(NSApplication.sharedApplication().sendAction_to_from_(act, None, self))
            return objc.super(VGFigmaPanel, self).performKeyEquivalent_(ev)

    class VGFigmaView(WKWebView):
        def performDragOperation_(self, info):
            # the page would get the files without their paths and have to copy a whole video: take them here
            got = _paths(info.draggingPasteboard())
            if not got:
                _held()
                return objc.super(VGFigmaView, self).performDragOperation_(info)       # a picture from a browser: the page's drop event
            objc.super(VGFigmaView, self).draggingExited_(info)
            _held()
            return _drop(got)

    class VGFigmaHost(NSObject):
        def userContentController_didReceiveScriptMessage_(self, _c, msg):
            try:
                b = json.loads(str(msg.body()))
                which = "star" if msg.webView() == _p["star"]["view"] else "bar"
                _message(which, b)
            except Exception as e:  # noqa: BLE001
                log("[figma bar] message:", repr(e))

        def tick_(self, _t):
            try:
                _tick()
            except Exception as e:  # noqa: BLE001
                log("[figma bar] tick:", repr(e))

        def off_(self, _s2):
            from . import figma
            threading.Thread(target=figma.quit_plugin, daemon=True).start()
    _cls.update(panel=VGFigmaPanel, host=VGFigmaHost, view=VGFigmaView)
    return _cls


def _build() -> None:
    import AppKit
    import Foundation
    import WebKit
    from . import figma
    c = _classes()
    host = _p["host"] = c["host"].alloc().init()
    for name, w, h in (("bar", BAR_W + SIDE, 900), ("star", STAR, STAR)):
        cfg = WebKit.WKWebViewConfiguration.alloc().init()
        cfg.setWebsiteDataStore_(WebKit.WKWebsiteDataStore.nonPersistentDataStore())
        cfg.userContentController().addScriptMessageHandler_name_(host, "vg")
        v = c["view"].alloc().initWithFrame_configuration_(AppKit.NSMakeRect(0, 0, w, h), cfg)
        v.setValue_forKey_(False, "drawsBackground")
        v.setAutoresizingMask_(18)                                      # follows the panel's size
        p = c["panel"].alloc().initWithContentRect_styleMask_backing_defer_(
            AppKit.NSMakeRect(-5000, -5000, w, h), 1 << 7, 2, False)    # borderless + NSWindowStyleMaskNonactivatingPanel
        p.setOpaque_(False)
        p.setBackgroundColor_(AppKit.NSColor.clearColor())
        p.setHasShadow_(False)                                          # the page draws its own
        p.setLevel_(3)                                                  # floating
        p.setHidesOnDeactivate_(False)                                  # VG itself is never the active app here
        p.setReleasedWhenClosed_(False)
        p.setCollectionBehavior_((1 << 0) | (1 << 8) | (1 << 6))        # every space, over a full-screen Figma, not in ⌘`
        p.setContentView_(v)
        _p[name] = {"panel": p, "view": v}
        v.loadHTMLString_baseURL_(figma.bar_html(name), Foundation.NSURL.URLWithString_(f"http://localhost:{figma.PORT}/"))
    # The bar's panel is as tall as Figma's window and never changes its size with what is open in it: resizing a web view's
    # window shows a stale picture for a frame or two (Dima, 2026-12-23: «дёрганно открывается, через раз»). So most of the
    # panel is empty, and it lets the mouse through wherever the page draws nothing (_aim).
    _p["bar"]["panel"].setIgnoresMouseEvents_(True)
    ev = AppKit.NSEvent
    mask = (1 << 5) | (1 << 6) | (1 << 1)                               # moved, dragged, left button down
    _s["mon"] = [ev.addGlobalMonitorForEventsMatchingMask_handler_(mask, _mouse),
                 ev.addLocalMonitorForEventsMatchingMask_handler_(mask, _mouse_own)]
    log("[figma bar] panels ready")


def _mouse(e) -> None:
    """Mouse events that went to other apps (no permission needed for those)."""
    if not _s["shown"]["bar"]:
        return
    _aim()
    if e.type() == 1:
        _s["hold"] = False
    if e.type() == 1:                                                   # a click in Figma: the menu closes, the chat folds
        _js("bar", "window.vg && vg.away()")


def _mouse_own(e):
    if _s["shown"]["bar"]:
        _aim()
    return e


def _aim() -> None:
    """Is the pointer over something the page draws? Only then the bar's panel takes the mouse."""
    from AppKit import NSEvent
    p = _p["bar"]["panel"]
    if _s["moved"] or (NSEvent.pressedMouseButtons() and not _s["mouse"] and not _s["drag"]):       # in the middle of a drag
        return
    m, f = _s["mouse"] or NSEvent.mouseLocation(), p.frame()
    mx, my = (m[0], m[1]) if _s["mouse"] else (m.x, m.y)
    x, y = mx - f.origin.x, f.origin.y + f.size.height - my
    g = 14 if _s["drag"] else 0                                          # easier to hit with a file in hand
    off = not any(a - g <= x <= a + w + g and b - g <= y <= b + h + g for a, b, w, h in _s["hot"])
    if bool(p.ignoresMouseEvents()) != off:
        p.setIgnoresMouseEvents_(off)


def _js(name: str, code: str) -> None:
    v = (_p.get(name) or {}).get("view")
    if v is not None:
        v.evaluateJavaScript_completionHandler_(code, None)


# ------------------------------------------------------------------ where Figma's window is
def _figma_rect():
    """(x, y, w, h) of the front Figma window, in Cocoa coordinates; None = Figma is not in front."""
    if _s["fake"]:
        return _s["fake"]
    from AppKit import NSEvent, NSScreen, NSWorkspace
    from Quartz import CGWindowListCopyWindowInfo
    a = NSWorkspace.sharedWorkspace().frontmostApplication()
    front = a is not None and str(a.bundleIdentifier() or "") in BUNDLES
    if front:
        pids, _s["hold"] = {a.processIdentifier()}, False
    elif _s["drag"] or _s["hold"]:                                      # a file is on its way from Finder: Finder is in front
        pids = {x.processIdentifier() for x in NSWorkspace.sharedWorkspace().runningApplications() if str(x.bundleIdentifier() or "") in BUNDLES}
    else:
        return None
    for w in CGWindowListCopyWindowInfo(1 | 16, 0) or []:               # on screen, front to back, no desktop
        if w.get("kCGWindowLayer") != 0:
            continue
        b = w["kCGWindowBounds"]
        if not front and not _s["over"]:                                # the pointer has to come over Figma itself first
            m, top = NSEvent.mouseLocation(), NSScreen.screens()[0].frame().size.height
            if not (b["X"] <= m.x <= b["X"] + b["Width"] and b["Y"] <= top - m.y <= b["Y"] + b["Height"]):
                continue
            if w.get("kCGWindowOwnerPID") not in pids:
                return None
            _s["over"] = True
        if w.get("kCGWindowOwnerPID") not in pids:
            continue
        if b["Width"] < 600 or b["Height"] < 400:                       # Figma's own small windows
            continue
        top = NSScreen.screens()[0].frame().size.height
        return (b["X"], top - b["Y"] - b["Height"], b["Width"], b["Height"])
    return None


def _spot(name: str, r, h: float) -> tuple[float, float]:
    from . import figma
    dx, dy = (figma.conf().get("at") or {}).get(name) or HOME[name]
    w = BAR_W if name == "bar" else STAR
    x = max(r[0] - M + 6, min(r[0] + r[2] - w + M - 6, r[0] + r[2] / 2 + dx))
    y = max(r[1] - M + 6, min(r[1] + r[3] - h, r[1] + dy))
    return round(x), round(y)


def _place(name: str, r) -> None:
    import AppKit
    x, y = _spot(name, r, _s["h"] if name == "bar" else STAR)
    p = _p[name]["panel"]
    f, w, h = p.frame(), STAR, STAR
    if name == "bar":
        left = x - r[0]                                                 # is there room for the menu beside the bar?
        if left != _s["left"]:
            _s["left"] = left
            _js("bar", f"window.vg && vg.side({int(left)})")
        x, w, h = x - SIDE, BAR_W + SIDE, round(r[3])
    if (f.origin.x, f.origin.y, f.size.width, f.size.height) != (x, y, w, h):
        p.setFrame_display_(AppKit.NSMakeRect(x, y, w, h), True)


def _show(name: str, on: bool, key: bool = False) -> None:
    if on == _s["shown"][name] and not key:
        return
    p = _p[name]["panel"]
    _s["shown"][name] = on
    if not on:
        p.orderOut_(None)
    elif key and not _s["fake"]:
        p.makeKeyAndOrderFront_(None)
        p.makeFirstResponder_(_p[name]["view"])
    else:
        p.orderFrontRegardless()


def _tick() -> None:
    from . import figma
    a = figma.agent_now()
    if a is None and not figma.agents_alive():
        _timer(False)
    if a is not None:
        _drag()
    r = _figma_rect() if a is not None else None
    _keys(r is not None)
    if r is None:
        _show("star", False)
        _show("bar", False)
        return
    if r != _s["rect"]:
        if not _s["rect"] or r[3] != _s["rect"][3]:
            _js("bar", f"window.vg && vg.room({int(r[3] - 150)})")
        _s["rect"] = r
    if not _s["moved"]:                                                 # not while the user drags one of them
        _place("star", r)
        if _s["open"]:
            _place("bar", r)
            _aim()
    _show("star", True)
    _show("bar", _s["open"])
    if _s["drag"] and not _s["open"] and not _s["fake"]:                # a file held over the star: the bar opens under it
        from AppKit import NSEvent
        m, f = NSEvent.mouseLocation(), _p["star"]["panel"].frame()
        if 0 <= m.x - f.origin.x <= f.size.width and 0 <= m.y - f.origin.y <= f.size.height:
            _open(True)


# ------------------------------------------------------------------ files from Finder (figma_files.py)
FILEY = ("public.file-url", "NSFilenamesPboardType", "public.png", "public.tiff", "public.jpeg", "public.html", "public.url",
         "com.apple.pasteboard.promised-file-url", "Apple files promise pasteboard type")


def _drag() -> None:
    """Is something that could be a file being dragged on this Mac? Only the kinds on the drag pasteboard are looked at."""
    from AppKit import NSEvent, NSPasteboard
    down, pb = bool(NSEvent.pressedMouseButtons() & 1), NSPasteboard.pasteboardWithName_("Apple CFPasteboard drag")
    n = pb.changeCount()
    if _s["drag"] and not down and time.monotonic() - _s["dragt"] < 0.6:    # let go: the drop itself comes a moment later
        return
    if down:
        _s["dragt"] = time.monotonic()
    if not down or _s["dragc"] is None:
        _s["dragc"], _s["drag"] = n, False
        if not _s["hold"]:
            _s["over"] = False
    elif not _s["drag"] and n != _s["dragc"]:
        _s["drag"] = any(str(t) in FILEY for t in pb.types() or [])


def _paths(pb) -> list[str]:
    from AppKit import NSURL
    urls = pb.readObjectsForClasses_options_([NSURL], {"NSPasteboardURLReadingFileURLsOnlyKey": True}) or []
    return [str(u.path()) for u in urls if u.isFileURL()]


def _held() -> None:
    """Dropped: Finder is still the active app, but the bar stays, ready for typing, until a click somewhere else."""
    _s["hold"] = True
    if not _s["fake"]:
        _p["bar"]["panel"].makeKeyAndOrderFront_(None)
        _p["bar"]["panel"].makeFirstResponder_(_p["bar"]["view"])


def _drop(paths: list[str]) -> bool:
    if not paths:
        return False

    def go():
        from . import figma_files
        ok, bad = [], []
        for p in paths[:20]:
            try:
                ok.append(figma_files.add_path(p))
            except (ValueError, OSError) as e:
                bad.append(str(e) if isinstance(e, ValueError) else f"«{os.path.basename(p)}»: нет доступа к файлу")
        if len(paths) > 20:
            bad.append("За один раз — до 20 файлов")
        if ok:
            _on_main(_js, "bar", f"window.vg && vg.files({json.dumps(ok)})")
        if bad:
            _on_main(_js, "bar", f"window.vg && vg.nofile({json.dumps(chr(10).join(bad))})")
    threading.Thread(target=go, daemon=True).start()
    return True


KEY = {"code": "KeyQ", "ctrl": True}         # hides and shows the bar with the chat; pref.key is the user's own, "" = none


def _keys(on: bool) -> None:
    """The shortcut is ours only while Figma is in front, and not while the page listens for a new one."""
    from . import figma, hotkey
    k = (figma.conf().get("pref") or {}).get("key", KEY) if on and not _s["cap"] else None
    ok = hotkey.hold(k or None, lambda: _open(not _s["open"]))
    if on and not _s["cap"] and _s["keybad"] == ok:
        _s["keybad"] = not ok
        _js("bar", f"window.vg && vg.key({json.dumps(ok)})")


def _timer(on: bool) -> None:
    from Foundation import NSRunLoop, NSRunLoopCommonModes, NSTimer
    if on and _s["timer"] is None:
        t = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(0.08, _p["host"], "tick:", None, True)
        NSRunLoop.mainRunLoop().addTimer_forMode_(t, NSRunLoopCommonModes)
        _s["timer"] = t
    elif not on and _s["timer"] is not None:
        _s["timer"].invalidate()
        _s["timer"] = None


# ------------------------------------------------------------------ from the pages and from figma.py
def _star() -> None:
    _js("star", "window.vg && vg.star(" + json.dumps({"on": _s["open"], "busy": _s["busy"], "news": _s["news"]}) + ")")


def _tell(which: str) -> None:
    """What the page must know; again when it says «ready» (the first calls come before it has loaded)."""
    a = _s["agent"]
    _js(which, f"window.vg && vg.dark({json.dumps(bool(a.get('dark')))})")
    if which == "bar":
        _js("bar", f"window.vg && vg.sel({json.dumps(a.get('sel') or {})})")
        if _s["rect"]:
            _js("bar", f"window.vg && vg.room({int(_s['rect'][3] - 150)})")
        if _s["left"] is not None:
            _js("bar", f"window.vg && vg.side({int(_s['left'])})")
    else:
        _star()


def _open(on: bool) -> None:
    _s["open"] = on
    _s["cap"] = False
    if on:
        _s["news"] = False
        if _s["rect"]:
            _place("bar", _s["rect"])
        _show("bar", True, key=True)
        _js("bar", "window.vg && vg.shown()")
    else:
        _show("bar", False)
    _star()


def _message(which: str, b: dict) -> None:
    from . import figma
    t = b.get("type")
    if t == "ready":
        _tell(which)
        if which == "bar" and _s["open"]:
            _js("bar", "vg.shown()")
    elif t == "toggle":
        _open(not _s["open"])
    elif t == "fold":
        _open(False)
    elif t == "size":                                                   # how tall the drawn part is and where it is
        _s["h"] = max(60, min(1400, int(b.get("h") or 0)))
        _s["hot"] = [[float(v) for v in q[:4]] for q in (b.get("hot") or []) if len(q) >= 4]
        if _s["rect"]:
            _place("bar", _s["rect"])
        _aim()
    elif t == "busy":
        _s["busy"] = bool(b.get("busy"))
        _star()
    elif t == "news" and not _s["open"]:
        _s["news"] = True
        _star()
    elif t == "keys":
        _s["cap"] = bool(b.get("capture"))
        _keys(_s["rect"] is not None)
    elif t == "pref":
        figma.set_conf(pref=b.get("pref") or {})
    elif t == "drag":
        p = _p[which]["panel"]
        f = p.frame()
        import AppKit
        if b.get("end"):
            _s["moved"] = 0
            r = _s["rect"]
            if r:
                figma.set_conf(at={**(figma.conf().get("at") or {}),
                                   which: [round(f.origin.x + (SIDE if which == "bar" else 0) - r[0] - r[2] / 2), round(f.origin.y - r[1])]})
        else:
            _s["moved"] = 1
            p.setFrameOrigin_(AppKit.NSMakePoint(f.origin.x + float(b.get("dx") or 0), f.origin.y - float(b.get("dy") or 0)))
    elif t == "menu":
        from AppKit import NSEvent, NSMenu, NSMenuItem
        m = NSMenu.alloc().init()
        i = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Выключить VG в этом файле", "off:", "")
        i.setTarget_(_p["host"])
        m.addItem_(i)
        m.popUpMenuPositioningItem_atLocation_inView_(None, NSEvent.mouseLocation(), None)


def agent_changed(a: dict, new: bool) -> None:
    """figma.py: the plugin said something new (what is selected, the theme) or has just been started. Any thread."""
    def go():
        _s["agent"] = {"dark": bool(a.get("dark")), "sel": a.get("sel") or {}}
        _tell("star")
        _tell("bar")
        _timer(True)
        if new:
            _tick()
            _open(True)
    _on_main(go)


def debug(cmd: dict) -> dict:
    """Test hook (only with SUP/.debug): panels at a made-up, off-screen window, and pictures of them."""
    ev, out = threading.Event(), {}

    def go():
        import AppKit
        if "fake" in cmd:
            _s["fake"] = tuple(cmd["fake"]) if cmd["fake"] else None
            _s["rect"] = None
            _timer(True)
        if cmd.get("js"):
            _js(cmd.get("view") or "bar", cmd["js"])
        for n in ("star", "bar"):
            f = _p[n]["panel"].frame()
            out[n] = {"frame": [f.origin.x, f.origin.y, f.size.width, f.size.height], "shown": _s["shown"][n],
                      "visible": bool(_p[n]["panel"].isVisible())}
        if "mouse" in cmd:
            _s["mouse"] = tuple(cmd["mouse"]) if cmd["mouse"] else None
            _aim()
        if cmd.get("key"):
            from . import hotkey
            out["key"] = hotkey.test_fire()
        if cmd.get("drop"):
            _drop([str(p) for p in cmd["drop"]])
        if cmd.get("click"):
            _js("bar", "window.vg && vg.away()")
        from . import hotkey as hk
        out.update(held=hk._s["key"], ignores=bool(_p["bar"]["panel"].ignoresMouseEvents()), hot=_s["hot"], monitors=[m is not None for m in _s["mon"]], open=_s["open"], timer=_s["timer"] is not None)
        if not cmd.get("shot"):
            ev.set()
            return

        def got(img, err):
            if img is not None:
                rep = AppKit.NSBitmapImageRep.imageRepWithData_(img.TIFFRepresentation())
                rep.representationUsingType_properties_(4, {}).writeToFile_atomically_(cmd["shot"], True)
            out["shot"] = str(err) if err else "ok"
            ev.set()
        _p[cmd.get("view") or "bar"]["view"].takeSnapshotWithConfiguration_completionHandler_(None, got)
    _on_main(go)
    ev.wait(8)
    return out
