"""The window's cross hides VG instead of quitting (Dima, 2026-12-22): it keeps working from the menu bar (macOS) or the tray
(Windows) — chats, downloads, the Figma bar. Quit: the icon's menu, or ⌘Q on the Mac.

macOS: NSStatusItem through pyobjc; Windows: WinForms NotifyIcon through pythonnet — both ride with pywebview already.
No icon -> the cross quits as before: VG must never be running with no way to reach it.
A second VG started while one runs shows that one's window and ends (hand_over). macOS: a click on VG in the Dock while it runs
reaches only the launcher (VG.app/Contents/MacOS/VG), which has no event loop and can't pass it on -> the menu bar icon."""
from __future__ import annotations

import json
import sys
import threading
import time
import urllib.request
from pathlib import Path

from flask import Blueprint, jsonify

from .common import IS_WIN, STATIC, SUP, log

bp = Blueprint("tray", __name__)
FLAG = SUP / "start_hidden"            # an update restarted VG while it was hidden: stay hidden
_st: dict = {"window": None, "ready": False, "quit": False, "hidden": False, "icon": lambda: None}
_keep: list = []                       # the icon, its menu and handlers: AppKit / WinForms don't keep them alive


# ------------------------------------------------------------------ one VG at a time
def hand_over() -> bool:
    """Another VG is already running -> its window comes up and this start ends."""
    try:
        port = int((SUP / "port").read_text(encoding="utf-8"))
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/window/show", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=3) as r:
            return json.loads(r.read().decode("utf-8")).get("app") == "VG"
    except Exception:  # noqa: BLE001 — nobody there: the normal start
        return False


@bp.post("/api/window/show")
def api_show():
    from . import update
    if _st["window"] is None or _st["quit"] or update.restarting():
        return jsonify(ok=False), 503
    show()
    return jsonify(ok=True, app="VG")


# ------------------------------------------------------------------ show / hide / quit
def _policy(regular: bool) -> None:
    """macOS: no Dock icon while hidden. Main thread only."""
    from AppKit import NSApplication
    NSApplication.sharedApplication().setActivationPolicy_(0 if regular else 1)


def show() -> None:
    w = _st["window"]
    if w is None:
        return
    _st["hidden"] = False
    if not IS_WIN:
        from PyObjCTools import AppHelper

        def go():
            _policy(True)
            n = w.native
            if n is not None and n.isMiniaturized():
                n.deminiaturize_(None)
        AppHelper.callAfter(go)
    w.show()
    if IS_WIN:
        try:
            from System import Action
            from System.Windows.Forms import FormWindowState as F
            f = w.native

            def up():
                if f.WindowState == F.Minimized:
                    f.WindowState = F.Normal
            f.BeginInvoke(Action(up))
        except Exception as e:  # noqa: BLE001
            log("[tray] restore:", e)
    else:
        _st["icon"]()                            # the Dock forgets the picture when the icon comes back


def hide() -> None:
    w = _st["window"]
    _st["hidden"] = True
    if IS_WIN:
        w.hide()
        return
    from PyObjCTools import AppHelper
    n = w.native

    def out():
        if _st["hidden"]:                       # not shown again meanwhile
            n.orderOut_(None)
            _policy(False)
    if n.styleMask() & (1 << 14):               # full screen: leave it first, or an empty black space stays behind
        n.toggleFullScreen_(None)
        AppHelper.callLater(1.2, out)
    else:
        AppHelper.callAfter(out)


def quit_app() -> None:
    """The same way out as the cross used to be: the window closes, main() shuts everything down."""
    _st["quit"] = True
    t = threading.Timer(15, _force)             # a stuck thread must not leave an invisible VG behind
    t.daemon = True
    t.start()
    _st["window"].destroy()


def _force() -> None:
    import os
    os._exit(0)


def on_closing():
    """pywebview's closing event; False = don't close. Runs on the UI thread."""
    from . import update
    if _st["quit"] or not _st["ready"] or update.restarting():
        return True
    try:
        hide()
    except Exception as e:  # noqa: BLE001
        log("[tray] hide failed, quitting:", e)
        return True
    return False


# ------------------------------------------------------------------ macOS
def _mac() -> None:
    import objc
    from AppKit import NSImage, NSMenu, NSMenuItem, NSObject, NSStatusBar
    from webview.platforms.cocoa import BrowserView

    class VGTray(NSObject):
        def open_(self, _s):
            show()

        def quit_(self, _s):
            quit_app()

    def terminate(self, app):                   # ⌘Q, the Dock's «Завершить», logging out: a real quit, not a hide
        if not _st["quit"]:
            _st["quit"] = True
            from .server import shutdown_all
            t = threading.Thread(target=shutdown_all, daemon=True)     # exit() follows: main() won't get to it
            t.start()
            t.join(5)
        return True
    objc.classAddMethods(BrowserView.AppDelegate, [objc.selector(terminate, selector=b"applicationShouldTerminate:",
                                                                  signature=b"I@:@")])
    target = VGTray.alloc().init()
    item = NSStatusBar.systemStatusBar().statusItemWithLength_(-1)
    img = NSImage.alloc().initWithContentsOfFile_(str(STATIC / "tray.png"))
    if img is None:
        raise RuntimeError("нет tray.png")
    img.setSize_((18, 18))
    img.setTemplate_(True)                      # the menu bar paints it black or white itself
    item.button().setImage_(img)
    item.button().setToolTip_("VG")
    menu = NSMenu.alloc().init()
    for title, sel in (("Открыть VG", "open:"), (None, None), ("Выйти из VG", "quit:")):
        if title is None:
            menu.addItem_(NSMenuItem.separatorItem())
            continue
        mi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, sel, "")
        mi.setTarget_(target)
        menu.addItem_(mi)
    item.setMenu_(menu)
    _keep.extend([target, item, menu, img])
    if _st["hidden"]:
        _policy(False)
    _st["ready"] = True
    log("[tray] on")


# ------------------------------------------------------------------ Windows
def _win(form) -> None:
    import clr
    clr.AddReference("System.Drawing")
    from System.Drawing import Icon, SystemIcons
    from System.Windows.Forms import CloseReason, ContextMenuStrip, MouseButtons, NotifyIcon
    ic = SystemIcons.Application
    if getattr(sys, "frozen", False):
        ic = Icon.ExtractAssociatedIcon(sys.executable) or ic
    n = NotifyIcon()
    n.Icon, n.Text = ic, "VG"
    menu = ContextMenuStrip()
    a, b = menu.Items.Add("Открыть VG"), menu.Items.Add("Выйти из VG")

    def on_open(_s, _e):
        show()

    def on_quit(_s, _e):
        n.Visible = False                       # else a dead icon stays until the mouse passes over it
        quit_app()

    def on_click(_s, e):
        if e.Button == MouseButtons.Left:
            show()

    def on_form_closing(_s, e):                 # after pywebview's own handler: never hold up Windows shutting down
        if e.CloseReason != CloseReason.UserClosing:
            _st["quit"] = True
            e.Cancel = False
        elif e.Cancel and not (SUP / "tray_told").exists():
            n.ShowBalloonTip(4000, "VG работает в фоне", "Открыть или выйти — значок VG у часов", n.BalloonTipIcon)
            (SUP / "tray_told").write_text("1", encoding="utf-8")

    def on_closed(_s, _e):
        n.Visible = False
    a.Click += on_open
    b.Click += on_quit
    n.MouseClick += on_click
    form.FormClosing += on_form_closing
    form.FormClosed += on_closed
    n.ContextMenuStrip = menu
    n.Visible = True
    _keep.extend([n, menu, on_open, on_quit, on_click, on_form_closing, on_closed])
    _st["ready"] = True
    log("[tray] on")


def attach(window) -> None:
    """From pywebview's start thread, once the window exists."""
    def safe(fn, *a):
        try:
            fn(*a)
        except Exception as e:  # noqa: BLE001
            log("[tray] no icon, the cross quits as before:", e)
            if _st["hidden"]:
                show()
    if IS_WIN:
        from System import Action
        for _ in range(100):
            if window.native is not None and window.native.IsHandleCreated:
                break
            time.sleep(0.1)
        window.native.BeginInvoke(Action(lambda: safe(_win, window.native)))
    elif sys.platform == "darwin":
        from PyObjCTools import AppHelper
        AppHelper.callAfter(safe, _mac)


def prepare(window, hidden: bool, dock_icon) -> None:
    _st.update(window=window, hidden=hidden, icon=dock_icon)
    window.events.closing += on_closing


def start_hidden() -> bool:
    """Once: VG was hidden when an update restarted it."""
    on = FLAG.exists()
    Path(FLAG).unlink(missing_ok=True)
    return on


def remember_hidden() -> None:
    if _st["hidden"]:
        FLAG.write_text("1", encoding="utf-8")
