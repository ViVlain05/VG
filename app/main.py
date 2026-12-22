from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import webview
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import gm, vs  # noqa: E402
from app.common import IS_WIN  # noqa: E402
from app.server import create_app, shutdown_all  # noqa: E402
from app.vd import start_updater  # noqa: E402

WINDOW = None
GM_TYPES = ("Аудио и видео (*.wav;*.mp3;*.m4a;*.aac;*.flac;*.aiff;*.aif;*.caf;*.ogg;*.opus;*.wma;*.mp4;*.mov;"
            "*.mkv;*.m4v;*.webm;*.avi;*.mpeg;*.mpg;*.mts;*.mxf)", "Все файлы (*.*)")


def _free_port() -> int:
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _win_clipboard_text() -> str:
    """CF_UNICODETEXT from the Windows clipboard (no console, no code pages)."""
    import ctypes
    from ctypes import wintypes
    u32, k32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    u32.OpenClipboard.argtypes, u32.OpenClipboard.restype = [wintypes.HWND], wintypes.BOOL
    u32.GetClipboardData.argtypes, u32.GetClipboardData.restype = [wintypes.UINT], wintypes.HANDLE
    k32.GlobalLock.argtypes, k32.GlobalLock.restype = [wintypes.HGLOBAL], ctypes.c_void_p
    k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    for _ in range(10):                               # another app may hold the clipboard for a moment
        if u32.OpenClipboard(None):
            break
        time.sleep(0.03)
    else:
        return ""
    try:
        h = u32.GetClipboardData(13)                  # CF_UNICODETEXT
        if not h:
            return ""
        p = k32.GlobalLock(h)
        if not p:
            return ""
        try:
            return ctypes.wstring_at(p)
        finally:
            k32.GlobalUnlock(h)
    finally:
        u32.CloseClipboard()


class Api:
    # --- shared
    def paste(self):
        try:
            if IS_WIN:
                # 2026-12-07: `powershell Get-Clipboard` printed in the console code page, read back as UTF-8 -> pasted
                # Russian text turned into «����». The clipboard's own Unicode text, straight from Windows.
                return _win_clipboard_text()
            return subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=3).stdout
        except Exception:
            return ""

    def _paste_any_win(self):
        """Ctrl+V on Windows (2026-12-09: a copied picture was lost — only text came back): Explorer files -> paths,
        a bitmap (screenshot, «Копировать изображение») -> a PNG via drops, else the text."""
        try:
            from PIL import ImageGrab
            got = ImageGrab.grabclipboard()
            if isinstance(got, list):
                paths = [str(p) for p in got if Path(str(p)).is_file()]
                if paths:
                    return {"files": paths}
            elif got is not None:
                import io
                buf = io.BytesIO()
                got.save(buf, "PNG")
                from app import drops
                return {"files": [str(drops.save_bytes(buf.getvalue(), "clipboard"))]}
        except Exception as exc:  # noqa: BLE001
            print("paste_any win error", exc, flush=True)
        return {"text": self.paste()}

    def paste_any(self):
        """Cmd+V in a chat input: {"files": [paths]} for copied Finder files or a copied image (saved as PNG via
        app/drops.py), else {"text": ...}. Rich text copies (with HTML / RTF) stay text."""
        if IS_WIN:
            return self._paste_any_win()
        try:
            from AppKit import NSURL, NSBitmapImageRep, NSPasteboard
            pb = NSPasteboard.generalPasteboard()
            types = [str(t) for t in (pb.types() or [])]
            urls = pb.readObjectsForClasses_options_([NSURL], {"NSPasteboardURLReadingFileURLsOnlyKey": True}) or []
            paths = [str(u.path()) for u in urls if u.isFileURL()]
            if paths:
                return {"files": paths}
            rich = any(t in types for t in ("public.html", "public.rtf", "Apple HTML pasteboard type"))
            text = str(pb.stringForType_("public.utf8-plain-text") or "")
            html = str(pb.stringForType_("public.html") or "")
            img = next((t for t in ("public.png", "public.tiff", "public.jpeg") if t in types), None)
            # «Копировать изображение» in Safari / Chrome = the picture + an <img> tag (+ its address as text):
            # that is an image, not rich text. Only real text copies (words around it) stay text.
            only_img = bool(re.fullmatch(r"\s*(?:<meta[^>]*>)?\s*<img\b[^>]*>\s*", html, re.I)) or \
                bool(re.fullmatch(r"\s*https?://\S+\s*", text)) or not text.strip()
            if img and (not rich or only_img):
                data = pb.dataForType_(img)
                if data is not None and img == "public.tiff":
                    rep = NSBitmapImageRep.imageRepWithData_(data)
                    data = rep.representationUsingType_properties_(4, {}) if rep else None   # 4 = PNG
                if data is not None:
                    from app import drops
                    p = drops.save_bytes(bytes(data), "clipboard")
                    return {"files": [str(p)]}
            if not img and only_img and html:              # only the tag came (some browsers): fetch the picture by its address
                m = re.search(r"<img\b[^>]*\bsrc=[\"']([^\"']+)", html, re.I)
                if m and m.group(1).startswith(("http://", "https://")):
                    from app import drops
                    try:
                        return {"files": [str(drops.fetch(m.group(1)))]}
                    except Exception as exc:  # noqa: BLE001
                        print("paste fetch error", exc, flush=True)
        except Exception as exc:  # noqa: BLE001
            print("paste_any error", exc, flush=True)
        return {"text": self.paste()}

    def copy(self, text):
        try:
            if IS_WIN:
                subprocess.run(["clip"], input=("﻿" + str(text or "")).encode("utf-16-le"), timeout=5,
                               creationflags=subprocess.CREATE_NO_WINDOW)
                return True
            subprocess.run(["pbcopy"], input=str(text or ""), text=True, timeout=3)
            return True
        except Exception:
            return False

    def open_url(self, url):
        """Links in chat replies open in the default browser (http/https/mailto only)."""
        u = str(url or "")
        if not (u.startswith("https://") or u.startswith("http://") or u.startswith("mailto:")):
            return False
        try:
            from app.common import open_path
            open_path(u)
            return True
        except Exception:
            return False

    # --- web panes: Telegram / browser inside the window (app/panes.py, macOS)
    def pane_show(self, name, rect, url=""):
        from app import panes
        return panes.show(str(name), rect or {}, str(url or ""))

    def pane_place(self, name, rect):
        from app import panes
        panes.place(str(name), rect or {})
        return True

    def pane_hide(self, name=""):
        from app import panes
        panes.hide(str(name or ""))
        return True

    def pane_close(self, name):
        from app import panes
        panes.close(str(name))
        return True

    def pane_nav(self, name, what, url=""):
        from app import panes
        return panes.nav(str(name), str(what), str(url or ""))

    def pane_state(self, name):
        from app import panes
        return panes.state(str(name))

    def pane_blob(self, url):
        from app import panes
        return panes.blob_data(str(url or ""))

    def pane_debug(self):
        from app import panes
        from app.common import SUP
        return panes.debug_info() if (SUP / ".debug").exists() else {}

    def panes_ok(self):
        from app import panes
        return panes.available()

    # --- VD
    def pick_cookies(self):
        if WINDOW is None:
            return None
        r = WINDOW.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=False,
                                      directory=str(Path.home() / "Downloads"),
                                      file_types=("cookies.txt (*.txt)", "Все файлы (*.*)"))
        return str(r[0]) if r else None

    # --- VS
    def pick_files(self):
        if WINDOW is None:
            return []
        exts = ";".join(f"*{e}" for e in sorted(vs.MEDIA_EXT))
        r = WINDOW.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True,
                                      directory=str(Path.home() / "Downloads"),
                                      file_types=(f"Аудио и видео ({exts})", "Все файлы (*.*)"))
        return [str(x) for x in (r or [])]

    # --- VE
    def pick_folder(self, start=None):
        if WINDOW is None:
            return None
        d = start if start and Path(start).is_dir() else ("/Volumes" if Path("/Volumes").is_dir() else str(Path.home()))
        r = WINDOW.create_file_dialog(webview.FileDialog.FOLDER, directory=d)
        if not r:
            return None
        return str(r if isinstance(r, str) else r[0])

    # --- CC: attach any files; start in the chat's folder
    def pick_any(self, start=None):
        if WINDOW is None:
            return []
        d = start if start and Path(start).is_dir() else str(Path.home())
        r = WINDOW.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True, directory=d)
        return [str(x) for x in (r or [])]

    # --- CC: a skill to install (.zip or SKILL.md; a folder goes through pick_folder)
    def pick_skill_file(self):
        if WINDOW is None:
            return None
        r = WINDOW.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=False, directory=str(Path.home() / "Downloads"),
                                      file_types=("Скилл (*.zip;*.md)", "Все файлы (*.*)"))
        return str(r[0]) if r else None

    # --- updates: a .vgupdate file from Dima
    def pick_update_file(self):
        if WINDOW is None:
            return None
        r = WINDOW.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=False, directory=str(Path.home() / "Downloads"),
                                      file_types=(("VG (*.exe;*.vgupdate)" if sys.platform == "win32"     # 2026-12-07:
                                                   else "Обновление VG (*.vgupdate)"), "Все файлы (*.*)"))  # exe was hidden
        return str(r[0]) if r else None

    # --- chats from ChatGPT / Grok / Claude (app/chats_io.py): a file to import, a zip to export
    def pick_chats_file(self):
        if WINDOW is None:
            return None
        r = WINDOW.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=False, directory=str(Path.home() / "Downloads"),
                                      file_types=("Выгрузка чатов (*.zip;*.json)", "Все файлы (*.*)"))
        return str(r[0]) if r else None

    def export_chats(self, engine):
        if WINDOW is None:
            return {"ok": False, "error": "Окно ещё не готово"}
        from app import chats_io
        name = {"claude": "Claude Code", "grok": "Grok", "codex": "ChatGPT"}.get(engine, str(engine))
        r = WINDOW.create_file_dialog(webview.FileDialog.SAVE, save_filename=f"VG чаты {name} {time.strftime('%Y-%m-%d')}.zip",
                                      directory=str(Path.home() / "Desktop"))
        if not r:
            return {"ok": False, "cancelled": True}
        dest = Path(r if isinstance(r, str) else r[0])
        if dest.suffix.lower() != ".zip":
            dest = dest.with_suffix(".zip")
        try:
            return {"ok": True, **chats_io.export_zip(str(engine), dest)}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    # --- GM
    def pick_file(self):
        if WINDOW is None:
            return None
        r = WINDOW.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=False, file_types=GM_TYPES)
        return str(r[0]) if r else None

    def save_file(self, job_id, fmt):
        if WINDOW is None:
            return {"ok": False, "error": "Окно ещё не готово"}
        fmt = (fmt or "txt").lower()
        src = gm.transcript_file(str(job_id), fmt)
        if not src:
            return {"ok": False, "error": "Файл ещё не готов"}
        stem = Path((gm.stored_job(str(job_id)) or {}).get("file_name") or "transcript").stem
        r = WINDOW.create_file_dialog(webview.FileDialog.SAVE, save_filename=f"{stem}.{fmt}",
                                      directory=str(Path.home() / "Desktop"))
        if not r:
            return {"ok": False, "cancelled": True}
        dest = Path(r if isinstance(r, str) else r[0])
        if dest.suffix.lower() != f".{fmt}":
            dest = dest.with_suffix(f".{fmt}")
        shutil.copyfile(src, dest)
        return {"ok": True, "path": str(dest)}


def on_drop(e):
    try:
        files = (e.get("dataTransfer") or {}).get("files") or []
        paths = [f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")]
        from app import drops
        if any(drops.is_temp(p) for p in paths):   # screenshot thumbnail: copy before macOS deletes it
            kept = [drops.keep(p) if drops.is_temp(p) else p for p in paths]
            paths = [str(p) for p in kept if p]    # gone already -> the page's File fallback uploads it
        if paths and WINDOW is not None:
            WINDOW.evaluate_js(f"window.onNativeDrop && window.onNativeDrop({json.dumps(paths, ensure_ascii=False)})")
    except Exception as exc:  # pragma: no cover
        print("drop error", exc, flush=True)


def _dock_icon():
    """Dima's logo in the Dock and Cmd-Tab while VG runs (bundle/icon_1024.png). VG.app's own icon in Finder changes only
    when the bundle is rebuilt — the installed VG.app is never re-signed or touched from here."""
    try:
        from AppKit import NSApplication, NSImage
        from PyObjCTools import AppHelper
        icon = Path(__file__).resolve().parent.parent / "bundle" / "icon_1024.png"
        if not icon.is_file():
            return

        def apply():
            img = NSImage.alloc().initWithContentsOfFile_(str(icon))
            if img is not None:
                NSApplication.sharedApplication().setApplicationIconImage_(img)
        AppHelper.callAfter(apply)
    except Exception as exc:  # pragma: no cover
        print("dock icon:", exc, flush=True)


def win_allow_mic(window) -> None:
    """Windows: WebView2 asks (or silently refuses) the microphone for getUserMedia; VG's own page may always use it
    (voice input, 2026-12-08). Hooks CoreWebView2.PermissionRequested on the UI thread once WebView2 is ready."""
    def go():
        try:
            from System import Action
            from Microsoft.Web.WebView2.Core import CoreWebView2PermissionKind as K, CoreWebView2PermissionState as S
            done = []

            def on_perm(sender, args):
                if args.PermissionKind == K.Microphone:
                    args.State = S.Allow

            def hook():                     # UI thread only: WebView2 objects can't be touched from here
                wv = getattr(getattr(window.native, "browser", None), "webview", None)
                if not done and wv is not None and wv.CoreWebView2 is not None:
                    wv.CoreWebView2.PermissionRequested += on_perm
                    done.append(1)
            for _ in range(100):
                if window.native is not None:      # set a moment after start
                    window.native.BeginInvoke(Action(hook))
                time.sleep(0.2)
                if done:
                    print("mic grant: on", flush=True)
                    return
            print("mic grant: WebView2 not ready", flush=True)
        except Exception as exc:  # noqa: BLE001
            print("mic grant failed:", exc, flush=True)
    threading.Thread(target=go, daemon=True, name="vg-mic-grant").start()


def bind(window):
    _dock_icon()
    try:
        from app import tray
        tray.attach(window)
    except Exception as exc:  # noqa: BLE001
        print("tray failed", exc, flush=True)
    try:
        from app import panes
        panes.attach(window)
    except Exception as exc:  # noqa: BLE001
        print("panes attach failed", exc, flush=True)
    if IS_WIN:
        win_allow_mic(window)
    try:
        from webview.dom import DOMEventHandler
        window.dom.document.events.drop += DOMEventHandler(on_drop, True, True)
    except Exception as exc:
        print("dom drop bind failed", exc, flush=True)


def main() -> None:
    global WINDOW
    if "--vg-web" in sys.argv:          # the browser window that reads grok.com / chatgpt.com chats (app/chats_io.py)
        from app import web_reader
        sys.exit(web_reader.main(sys.argv[sys.argv.index("--vg-web") + 1:]))
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    from app import tray
    if tray.hand_over():                # VG is already running, maybe hidden in the tray: its window comes up instead
        return
    port = _free_port()
    application = create_app()
    from app.common import SUP
    (SUP / "port").write_text(str(port), encoding="utf-8")
    if (SUP / ".debug").exists():  # test hook, only while the flag file exists
        from flask import jsonify, request

        @application.post("/api/debug/js")
        def _debug_js():
            return jsonify(result=WINDOW.evaluate_js((request.get_json(silent=True) or {}).get("js", "")))
        @application.post("/api/debug/figbar")
        def _debug_figbar():
            from app import figma_bar
            return jsonify(figma_bar.debug(request.get_json(silent=True) or {}))

        @application.post("/api/debug/cross")
        def _debug_cross():            # what a click on the window's cross does (macOS)
            from PyObjCTools import AppHelper
            from app import tray
            do = request.args.get("do")
            if do == "quit":
                tray.quit_app()
            elif do == "terminate":
                from AppKit import NSApplication
                AppHelper.callAfter(NSApplication.sharedApplication().terminate_, None)
            else:
                AppHelper.callAfter(WINDOW.native.performClose_, None)
            return jsonify(ok=True)
    server = make_server("127.0.0.1", port, application, threaded=True)
    threading.Thread(target=server.serve_forever, name="vg-http", daemon=True).start()
    start_updater()
    from app import update
    update.start_auto()               # VG's own updates (GitHub feed), quiet check at start and every 6 h
    try:
        from app import img_api, setup
        if setup.owner() and sys.platform == "darwin":
            img_api.start()           # HIV-13: IMG API for the owner's Windows VM, Parallels network only
    except Exception as e:  # noqa: BLE001
        logging.getLogger("vg").warning("img_api: %s", e)
    try:
        from app import figma
        figma.start()                 # the bar inside Figma, if connected (loopback only)
    except Exception as e:  # noqa: BLE001
        logging.getLogger("vg").warning("figma: %s", e)
    deadline = time.time() + 15
    while time.time() < deadline:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1)
            break
        except Exception:
            time.sleep(0.1)
    WINDOW = webview.create_window("VG", f"http://127.0.0.1:{port}/", width=960, height=700,
                                   min_size=(780, 580), background_color="#0a0a0a", text_select=True,
                                   js_api=Api(), hidden=(hidden := tray.start_hidden()))
    tray.prepare(WINDOW, hidden, _dock_icon)
    webview.start(bind, WINDOW)
    shutdown_all()
    server.shutdown()
    if update.restarting():           # the new VG starts only once this process is gone: don't wait for stray threads
        os._exit(0)


if __name__ == "__main__":
    main()
