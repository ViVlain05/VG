"""Qwen Chat — a small native-window chat with the local Qwen3.6-27B (same server as Cline Qwen, :47621).
  qwen_chat.py                run the app (window)           --watch PID   quit watcher (unloads the model after the app is gone)
  qwen_chat.py --install [DEST] [--icon FILE]   build /Applications/Qwen Chat.app"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "cline"))

from qwenchat.lifecycle import LEASE, Lifecycle, cline_gui_running, load_cm  # noqa: E402

APP_NAME = "Qwen Chat"
BUNDLE_ID = "local.vg.qwen-chat"
HOME_DIR = Path.home() / "Library" / "Application Support" / "QwenChat"
PIDFILE = HOME_DIR / "app.json"
FLORENCE = Path.home() / "Library" / "Application Support" / "VG" / "models" / "Florence-2-base-ft-bf16"
ICNS = ROOT / "qwenchat" / "icon.icns"
WINDOW = None


# ---------------------------------------------------------------- runtime pieces
def make_cfg() -> dict:
    from qwenchat.voice import GigaWorker, MicRecorder
    cm = load_cm()
    HOME_DIR.mkdir(parents=True, exist_ok=True)

    def caption(path: str) -> dict:
        py = ROOT / ".venv-img" / "bin" / "python"
        if not py.exists() or not FLORENCE.exists():
            raise RuntimeError("Florence-2 не установлен")
        r = subprocess.run([str(py), str(ROOT / "qwenchat" / "caption_image.py"), path, str(FLORENCE)],
                           capture_output=True, text=True, timeout=240)
        for line in reversed(r.stdout.strip().splitlines()):
            if line.startswith("{"):
                d = json.loads(line)
                if d.get("error"):
                    raise RuntimeError(d["error"])
                return d
        raise RuntimeError("пустой ответ Florence-2")

    def mem_free():
        try:
            from app import img
            return img.memory().get("avail_gb")
        except Exception:  # noqa: BLE001
            return None

    return {"home": HOME_DIR, "base": cm.BASE, "lifecycle": Lifecycle(cm), "recorder": MicRecorder(HOME_DIR / "mic"),
            "gm": GigaWorker(HOME_DIR / "gm"), "caption": caption, "mem_free": mem_free}


def shutdown_actions(gm=None, life=None) -> str:
    """Quit path (also run by the watcher): stop GigaAM, release the lease, unload the model unless Cline is open."""
    from qwenchat.voice import kill_stale_worker
    if gm is not None:
        try:
            gm.stop()
        except Exception:  # noqa: BLE001
            pass
    kill_stale_worker(HOME_DIR / "gigaam_worker.json")
    cm = load_cm()
    cm.lease_clear(LEASE)
    try:
        PIDFILE.unlink()
    except OSError:
        pass
    if cline_gui_running():
        return "kept (Cline is open)"
    cm.cmd_stop()
    return "stopped"


def cmd_watch(pid: int) -> int:
    while True:
        try:
            os.kill(pid, 0)
        except OSError:
            break
        time.sleep(1.5)
    time.sleep(2)
    print("Qwen Chat закрыт:", shutdown_actions(), flush=True)
    return 0


# ---------------------------------------------------------------- native window api (same helpers as VG's)
class Api:
    def paste(self):
        try:
            return subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=3).stdout
        except Exception:  # noqa: BLE001
            return ""

    def paste_any(self):
        """Cmd+V: {"files": [paths]} for copied Finder files or an image in the clipboard, else {"text"}."""
        try:
            from AppKit import NSURL, NSBitmapImageRep, NSPasteboard
            pb = NSPasteboard.generalPasteboard()
            types = [str(t) for t in (pb.types() or [])]
            urls = pb.readObjectsForClasses_options_([NSURL], {"NSPasteboardURLReadingFileURLsOnlyKey": True}) or []
            paths = [str(u.path()) for u in urls if u.isFileURL()]
            if paths:
                return {"files": paths}
            rich = any(t in types for t in ("public.html", "public.rtf", "Apple HTML pasteboard type"))
            has_text = "public.utf8-plain-text" in types
            img = next((t for t in ("public.png", "public.tiff", "public.jpeg") if t in types), None)
            if img and not (rich and has_text):
                data = pb.dataForType_(img)
                if data is not None and img == "public.tiff":
                    rep = NSBitmapImageRep.imageRepWithData_(data)
                    data = rep.representationUsingType_properties_(4, {}) if rep else None
                if data is not None:
                    d = HOME_DIR / "paste"
                    d.mkdir(parents=True, exist_ok=True)
                    p = d / f"вставка-{int(time.time())}.png"
                    p.write_bytes(bytes(data))
                    return {"files": [str(p)]}
        except Exception as exc:  # noqa: BLE001
            print("paste_any error", exc, flush=True)
        return {"text": self.paste()}

    def copy(self, text):
        try:
            subprocess.run(["pbcopy"], input=str(text or ""), text=True, timeout=3)
            return True
        except Exception:  # noqa: BLE001
            return False

    def open_url(self, url):
        u = str(url or "")
        if not u.startswith(("https://", "http://", "mailto:")):
            return False
        subprocess.Popen(["open", u])
        return True

    def pick_files(self):
        import webview
        if WINDOW is None:
            return []
        r = WINDOW.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True, directory=str(Path.home() / "Downloads"))
        return [str(x) for x in (r or [])]


def on_drop(e):
    try:
        files = (e.get("dataTransfer") or {}).get("files") or []
        paths = [f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")]
        if paths and WINDOW is not None:
            WINDOW.evaluate_js(f"window.onNativeDrop && window.onNativeDrop({json.dumps(paths, ensure_ascii=False)})")
    except Exception as exc:  # noqa: BLE001
        print("drop error", exc, flush=True)


def bind(window):
    try:
        from webview.dom import DOMEventHandler
        window.dom.document.events.drop += DOMEventHandler(on_drop, True, True)
    except Exception as exc:  # noqa: BLE001
        print("dom drop bind failed", exc, flush=True)


def set_identity() -> None:
    """Name + Dock icon of the app (the process is the venv's python)."""
    try:
        from AppKit import NSApplication, NSImage
        from Foundation import NSBundle, NSProcessInfo
        info = NSBundle.mainBundle().infoDictionary()
        info["CFBundleName"] = APP_NAME
        info["CFBundleDisplayName"] = APP_NAME
        NSProcessInfo.processInfo().setProcessName_(APP_NAME)
        icon = ICNS if ICNS.exists() else None
        app_icns = Path("/Applications") / f"{APP_NAME}.app" / "Contents" / "Resources" / "icon.icns"
        for p in (app_icns, icon):
            if p and p.exists():
                NSApplication.sharedApplication().setApplicationIconImage_(NSImage.alloc().initWithContentsOfFile_(str(p)))
                break
    except Exception as exc:  # noqa: BLE001
        print("identity error", exc, flush=True)


def run() -> int:
    global WINDOW
    import socket

    import webview
    from werkzeug.serving import make_server

    from qwenchat.server import create_app
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    cfg = make_cfg()
    life, gm = cfg["lifecycle"], cfg["gm"]
    cm = life.cm
    app = create_app(cfg)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = make_server("127.0.0.1", port, app, threaded=True)
    threading.Thread(target=server.serve_forever, name="qc-http", daemon=True).start()
    PIDFILE.write_text(json.dumps({"pid": os.getpid(), "port": port}))
    cm.lease_set(LEASE)
    subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--watch", str(os.getpid())], stdin=subprocess.DEVNULL,
                     stdout=open(HOME_DIR / "watch.log", "ab"), stderr=subprocess.STDOUT, start_new_session=True)
    if not os.environ.get("QWENCHAT_NOMODEL"):          # test hook: no model start
        life.start()
    set_identity()
    WINDOW = webview.create_window(APP_NAME, f"http://127.0.0.1:{port}/", width=1120, height=760, min_size=(760, 520),
                                   background_color="#0e0e10", text_select=True, js_api=Api())
    webview.start(bind, WINDOW)
    server.shutdown()
    shutdown_actions(gm, life)
    return 0


# ---------------------------------------------------------------- bundle
def cmd_install(dest: Path | None = None, icon: Path | None = None) -> int:
    dest = Path(dest) if dest else Path("/Applications") / f"{APP_NAME}.app"
    exe_dir, res_dir = dest / "Contents" / "MacOS", dest / "Contents" / "Resources"
    exe_dir.mkdir(parents=True, exist_ok=True)
    res_dir.mkdir(parents=True, exist_ok=True)
    script = """#!/bin/bash
# Qwen Chat launcher — no Terminal window. Code lives in ~/VG/qwenchat.
export PATH="/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"
PY="$HOME/VG/.venv/bin/python"
APP="$HOME/VG/qwenchat/qwen_chat.py"
if [ ! -x "$PY" ] || [ ! -f "$APP" ]; then
  /usr/bin/osascript -e 'display dialog "Не найден ~/VG/qwenchat или Python в ~/VG/.venv. Проверь, что VG установлен." buttons {"OK"} with title "Qwen Chat" with icon caution'
  exit 1
fi
exec "$PY" "$APP" "$@"
"""
    exe = exe_dir / APP_NAME
    exe.write_text(script)
    os.chmod(exe, 0o755)
    (dest / "Contents" / "Info.plist").write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key><string>ru</string>
  <key>CFBundleDisplayName</key><string>{APP_NAME}</string>
  <key>CFBundleExecutable</key><string>{APP_NAME}</string>
  <key>CFBundleIconFile</key><string>icon</string>
  <key>CFBundleIdentifier</key><string>{BUNDLE_ID}</string>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>CFBundleName</key><string>{APP_NAME}</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSPrincipalClass</key><string>NSApplication</string>
</dict>
</plist>
""")
    src = Path(icon) if icon else ICNS
    if src.is_file():
        (res_dir / "icon.icns").write_bytes(src.read_bytes())
    if shutil.which("xattr"):
        subprocess.run(["xattr", "-cr", str(dest)], capture_output=True)
    if shutil.which("codesign"):
        r = subprocess.run(["codesign", "--force", "--deep", "-s", "-", str(dest)], capture_output=True, text=True, timeout=60)
        if r.returncode:
            print("codesign:", r.stderr.strip()[:300])
    ls = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
    if Path(ls).exists():
        subprocess.run([ls, "-f", str(dest)], capture_output=True, timeout=30)
    print(f"installed {dest}")
    return 0


def main() -> int:
    a = sys.argv[1:]
    if a[:1] == ["--watch"]:
        return cmd_watch(int(a[1]))
    if a[:1] == ["--install"]:
        dest = Path(a[1]) if len(a) > 1 and not a[1].startswith("--") else None
        icon = Path(a[a.index("--icon") + 1]) if "--icon" in a else None
        return cmd_install(dest, icon)
    try:
        return run()
    except Exception as e:  # noqa: BLE001
        subprocess.run(["osascript", "-e", f'display dialog "Ошибка Qwen Chat: {str(e)[:200]}" buttons {{"OK"}} with title "Qwen Chat" with icon caution'])
        return 1


if __name__ == "__main__":
    sys.exit(main())
