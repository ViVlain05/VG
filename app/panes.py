"""Web panes (Dima, 2026-12-21): Telegram and a browser INSIDE VG's window — real WKWebViews laid over the page.

VG's page keeps an empty slot (a div) where a pane should be and tells us its place as fractions of the page
(pane_show); the native view sits exactly there, above the page. The page hides the pane whenever its own menus or
dialogs need that spot (native views can't go under HTML). Logins persist (WebKit's default data store, like Safari).
Dragging a picture out of a pane onto the board is a normal drag into VG's page; blob: pictures (Telegram) are read
back through the pane itself (blob_data). macOS only — on Windows the modes are hidden (prefs.na)."""
from __future__ import annotations

import base64
import os
import threading
import time
from pathlib import Path

from .common import IS_WIN, log

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15"
HOME_URL = {"tg": "https://web.telegram.org/a/"}
_window = None            # pywebview Window (main.py sets it)
_panes: dict = {}         # name -> {"view": WKWebView, "ui": delegate}
_lock = threading.Lock()


def available() -> bool:
    return not IS_WIN and _window is not None


def attach(window) -> None:
    global _window
    _window = window


def _main(fn, wait: float = 3.0):
    """Run fn on the Cocoa main thread; wait for its result (None on timeout / error)."""
    from PyObjCTools import AppHelper
    box: dict = {}
    ev = threading.Event()

    def run():
        try:
            box["v"] = fn()
        except Exception as e:  # noqa: BLE001
            log("[panes]", getattr(fn, "__name__", "fn"), "error:", e)
        finally:
            ev.set()
    AppHelper.callAfter(run)
    ev.wait(wait)
    return box.get("v")


def _host():
    nw = getattr(_window, "native", None)
    return nw.contentView() if nw is not None else None


# ---------------------------------------------------------------- Cocoa classes (built lazily: no AppKit on Windows)
_Delegate = None


def _delegate_cls():
    global _Delegate
    if _Delegate is not None:
        return _Delegate
    import AppKit
    import Foundation
    import objc

    class VGPaneDelegate(Foundation.NSObject):
        """Navigation + UI delegate: new-window links open in place, file pickers, mic for voice messages, downloads."""

        def initWithName_(self, name):
            self = objc.super(VGPaneDelegate, self).init()
            if self is None:
                return None
            self.name = name
            return self

        # target=_blank / window.open → same pane
        def webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(self, wv, cfg, action, feat):
            try:
                req = action.request()
                if req is not None and req.URL() is not None:
                    wv.loadRequest_(req)
            except Exception as e:  # noqa: BLE001
                log("[panes] new window", e)
            return None

        # <input type=file> (sending files in Telegram)
        def webView_runOpenPanelWithParameters_initiatedByFrame_completionHandler_(self, wv, params, frame, handler):
            try:
                p = AppKit.NSOpenPanel.openPanel()
                p.setAllowsMultipleSelection_(bool(params.allowsMultipleSelection()))
                p.setCanChooseDirectories_(False)
                handler(p.URLs() if p.runModal() == AppKit.NSModalResponseOK else None)
            except Exception as e:  # noqa: BLE001
                log("[panes] open panel", e)
                handler(None)

        # microphone / camera (voice messages): Telegram only
        def webView_requestMediaCapturePermissionForOrigin_initiatedByFrame_type_decisionHandler_(self, wv, origin, frame, kind, handler):
            try:
                handler(1 if "telegram.org" in str(origin.host() or "") else 2)   # 1 = grant, 2 = deny
            except Exception:  # noqa: BLE001
                handler(0)

        # downloads: «скачать» links and files the pane can't show → ~/Downloads
        def webView_decidePolicyForNavigationAction_decisionHandler_(self, wv, action, handler):
            try:
                handler(2 if action.shouldPerformDownload() else 1)          # 2 = download, 1 = allow
            except Exception:  # noqa: BLE001
                handler(1)

        def webView_decidePolicyForNavigationResponse_decisionHandler_(self, wv, resp, handler):
            try:
                handler(1 if resp.canShowMIMEType() else 2)
            except Exception:  # noqa: BLE001
                handler(1)

        def webView_navigationAction_didBecomeDownload_(self, wv, action, dl):
            dl.setDelegate_(self)

        def webView_navigationResponse_didBecomeDownload_(self, wv, resp, dl):
            dl.setDelegate_(self)

        def download_decideDestinationUsingResponse_suggestedFilename_completionHandler_(self, dl, resp, name, handler):
            d = Path.home() / "Downloads"
            base = Path(str(name or "file")).name or "file"
            p = d / base
            i = 1
            while p.exists():
                p = d / f"{Path(base).stem} ({i}){Path(base).suffix}"
                i += 1
            self.last = str(p)
            handler(Foundation.NSURL.fileURLWithPath_(str(p)))

        def downloadDidFinish_(self, dl):
            _notify(f"Скачано в Загрузки: {Path(getattr(self, 'last', '')).name}")

        def download_didFailWithError_resumeData_(self, dl, err, data):
            _notify("Не скачалось")

    _Delegate = VGPaneDelegate
    return _Delegate


def _notify(text: str) -> None:
    """A toast in VG's page. Called by the delegate on the main thread, and evaluate_js waits for that very thread:
    from here it froze the whole window for good (a file downloaded in a tab, 2026-12-25), so it goes from its own."""
    def go():
        try:
            import json
            _window.evaluate_js(f"window.VG && VG.toast({json.dumps(text, ensure_ascii=False)})")
        except Exception:  # noqa: BLE001
            pass
    threading.Thread(target=go, daemon=True, name="pane-toast").start()


# Logins must survive restarts: pywebview starts VG in «private mode» and WIPES WebKit's default store every launch
# (Telegram logged out, 2026-12-21). The panes keep their own persistent store under a fixed id (macOS 14+).
_STORE_ID = "6f1c2b9e-5d0a-4c3e-9a51-7b2d8e4f0c11"
_store_obj = None


def _store():
    global _store_obj
    if _store_obj is None:
        import Foundation
        import WebKit
        try:
            _store_obj = WebKit.WKWebsiteDataStore.dataStoreForIdentifier_(Foundation.NSUUID.alloc().initWithUUIDString_(_STORE_ID))
        except Exception as e:  # noqa: BLE001
            log("[panes] persistent store unavailable:", e)
            _store_obj = WebKit.WKWebsiteDataStore.defaultDataStore()
    return _store_obj


def _make(name: str):
    import AppKit
    import WebKit
    cfg = WebKit.WKWebViewConfiguration.alloc().init()
    cfg.setWebsiteDataStore_(_store())
    try:
        cfg.preferences().setValue_forKey_(True, "fullScreenEnabled")
    except Exception:  # noqa: BLE001
        pass
    cfg.setMediaTypesRequiringUserActionForPlayback_(0)
    v = WebKit.WKWebView.alloc().initWithFrame_configuration_(AppKit.NSMakeRect(0, 0, 10, 10), cfg)
    v.setCustomUserAgent_(UA)
    v.setAllowsBackForwardNavigationGestures_(True)
    v.setAllowsMagnification_(True)
    try:
        v.setInspectable_(True)
    except Exception:  # noqa: BLE001
        pass
    d = _delegate_cls().alloc().initWithName_(name)
    v.setUIDelegate_(d)
    v.setNavigationDelegate_(d)
    v.setWantsLayer_(True)
    v.layer().setCornerRadius_(12.0)
    v.layer().setMasksToBounds_(True)
    v.setHidden_(True)
    host = _host()
    import objc
    objc.super(type(host), host).addSubview_(v)       # plain NSView add (pywebview's override re-flips the frame)
    _panes[name] = {"view": v, "ui": d, "shown": False}
    return _panes[name]


def _frame(v, fx, fy, fw, fh):
    import AppKit
    host = _host()
    b = host.bounds()
    W, H = b.size.width, b.size.height
    x, w, h = fx * W, fw * W, fh * H
    y = fy * H if host.isFlipped() else H - fy * H - h
    v.setFrame_(AppKit.NSMakeRect(round(x), round(y), round(w), round(h)))


_RELAYOUT_JS = "window.dispatchEvent(new Event('resize'))"


def _relayout(v) -> None:
    """Make the page re-measure itself after the pane changed size (Telegram kept its old column layout — a gap
    between the chat list and the chat)."""
    try:
        v.layoutSubtreeIfNeeded()
        v.evaluateJavaScript_completionHandler_(_RELAYOUT_JS, None)
    except Exception:  # noqa: BLE001
        pass


def show(name: str, rect: dict, url: str = "") -> dict:
    """Place (and create / load) a pane. rect: fractions of the page {x, y, w, h}."""
    if not available():
        return {"ok": False, "error": "Только на Mac"}
    fx, fy, fw, fh = (float(rect.get(k) or 0) for k in ("x", "y", "w", "h"))

    def go():
        import Foundation
        p = _panes.get(name) or _make(name)
        v = p["view"]
        if v.isHidden():                      # visible first, then sized: a hidden WKWebView keeps the page's old width
            v.setAlphaValue_(0.0)
            v.setHidden_(False)
            v.animator().setAlphaValue_(1.0)
        _frame(v, fx, fy, fw, fh)
        _relayout(v)
        target = url or (HOME_URL.get(name) if v.URL() is None else "")
        if target:
            v.loadRequest_(Foundation.NSURLRequest.requestWithURL_(Foundation.NSURL.URLWithString_(target)))
        p["shown"] = True
        return True
    return {"ok": bool(_main(go))}


def place(name: str, rect: dict) -> None:
    """Move / resize only (fire and forget — called while the layout changes)."""
    if not available() or name not in _panes:
        return
    fx, fy, fw, fh = (float(rect.get(k) or 0) for k in ("x", "y", "w", "h"))
    from PyObjCTools import AppHelper
    def go():
        v = _panes[name]["view"]
        _frame(v, fx, fy, fw, fh)
        _relayout(v)
    AppHelper.callAfter(go)


def hide(name: str = "") -> None:
    if not available():
        return
    from PyObjCTools import AppHelper

    def go():
        for n, p in _panes.items():
            if not name or n == name:
                p["view"].setHidden_(True)
                p["shown"] = False
                win = p["view"].window()
                if win is not None and win.firstResponder() == p["view"]:
                    win.makeFirstResponder_(_host())
    AppHelper.callAfter(go)


def close(name: str) -> None:
    """A browser tab closed: its view goes away for good."""
    if not available() or name not in _panes:
        return
    from PyObjCTools import AppHelper

    def go():
        p = _panes.pop(name, None)
        if p:
            v = p["view"]
            v.stopLoading()
            v.removeFromSuperview()
    AppHelper.callAfter(go)


def nav(name: str, what: str, url: str = "") -> dict:
    if not available() or name not in _panes:
        return {"ok": False}

    def go():
        import Foundation
        v = _panes[name]["view"]
        if what == "back":
            v.goBack()
        elif what == "fwd":
            v.goForward()
        elif what == "reload":
            v.reload()
        elif what == "stop":
            v.stopLoading()
        elif what == "go" and url:
            v.loadRequest_(Foundation.NSURLRequest.requestWithURL_(Foundation.NSURL.URLWithString_(url)))
        return True
    return {"ok": bool(_main(go))}


def state(name: str) -> dict:
    if not available() or name not in _panes:
        return {"ok": False, "exists": False}

    def go():
        v = _panes[name]["view"]
        u = v.URL()
        return {"ok": True, "exists": True, "url": str(u.absoluteString()) if u is not None else "",
                "title": str(v.title() or ""), "back": bool(v.canGoBack()), "fwd": bool(v.canGoForward()),
                "loading": bool(v.isLoading()), "progress": float(v.estimatedProgress())}
    return _main(go, 1.5) or {"ok": False}


_inner: dict = {}


def debug_info() -> dict:
    """Test hook (only with SUP/.debug): where the panes are, and a picture of the window + each pane."""
    def go():
        import AppKit
        host = _host()
        out = {"flipped": bool(host.isFlipped()), "host": [host.bounds().size.width, host.bounds().size.height], "panes": {}}
        for n, p in _panes.items():
            f = p["view"].frame()
            out["panes"][n] = {"frame": [f.origin.x, f.origin.y, f.size.width, f.size.height], "hidden": bool(p["view"].isHidden()),
                               "super": str(type(p["view"].superview()).__name__), "inner": _inner.get(n)}

            def got(res, err, n=n):
                _inner[n] = res
            p["view"].evaluateJavaScript_completionHandler_("innerWidth + 'x' + innerHeight + ' dpr ' + devicePixelRatio", got)
        try:
            import Quartz
            wn = _window.native.windowNumber()
            img = Quartz.CGWindowListCreateImage(Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow, wn,
                                                 Quartz.kCGWindowImageBoundsIgnoreFraming)
            if img is not None:
                rep = AppKit.NSBitmapImageRep.alloc().initWithCGImage_(img)
                data = rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypeJPEG, {AppKit.NSImageCompressionFactor: 0.7})
                data.writeToFile_atomically_(str(Path.home() / "vgwin.jpg"), True)
                out["shot"] = str(Path.home() / "vgwin.jpg")
        except Exception as e:  # noqa: BLE001
            out["shot_err"] = str(e)
        return out
    return _main(go, 5) or {}


_BLOB_JS ="""const r = await fetch(u); const b = await r.blob(); const a = new Uint8Array(await b.arrayBuffer());
let s = ""; for (let i = 0; i < a.length; i += 32768) s += String.fromCharCode.apply(null, a.subarray(i, i + 32768));
return {type: b.type || "", data: btoa(s)};"""


def blob_data(url: str) -> dict:
    """A blob: picture dragged out of a pane (Telegram) — read it inside the pane that owns it."""
    if not available() or not url.startswith("blob:"):
        return {"ok": False, "error": "не blob"}
    origin = url[5:].split("/")[2] if url[5:].count("/") >= 2 else ""
    ev = threading.Event()
    box: dict = {}

    def go():
        import WebKit
        cands = [p["view"] for p in _panes.values()]
        cands.sort(key=lambda v: 0 if origin and origin in str(v.URL().absoluteString() if v.URL() else "") else 1)
        if not cands:
            ev.set()
            return

        def done(res, err):
            if err is None and res is not None:
                box["r"] = {"type": str(res.get("type") or ""), "data": str(res.get("data") or "")}
            else:
                box["e"] = str(err)
            ev.set()
        cands[0].callAsyncJavaScript_arguments_inFrame_inContentWorld_completionHandler_(
            _BLOB_JS, {"u": url}, None, WebKit.WKContentWorld.pageWorld(), done)
    from PyObjCTools import AppHelper
    AppHelper.callAfter(go)
    ev.wait(25)
    if "r" not in box:
        return {"ok": False, "error": box.get("e") or "не получилось"}
    raw = base64.b64decode(box["r"]["data"] or "")
    if not raw:
        return {"ok": False, "error": "пусто"}
    t = box["r"]["type"]
    ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif", "video/mp4": "mp4",
           "video/quicktime": "mov", "video/webm": "webm"}.get(t, "")
    if not ext:
        from .drops import sniff
        ext = sniff(raw[:16]) or "bin"
    from .common import SUP
    d = SUP / "drops" / time.strftime("%Y-%m-%d")
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{time.strftime('%H%M%S')}_{os.urandom(2).hex()}_telegram.{ext}"
    p.write_bytes(raw)
    return {"ok": True, "path": str(p), "type": t}
