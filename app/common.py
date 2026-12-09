"""Shared paths, JSON helpers and per-mode history stores for VG."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

import sys

IS_WIN = sys.platform == "win32"
HOME = Path.home()

if IS_WIN and not getattr(subprocess.Popen, "_vg_safe_text", False):
    # Windows (2026-12-07): text-mode subprocesses decode with the ANSI code page (cp1252), so Russian console output
    # (cp866) crashed the reader thread and the caller got no output at all. Undecodable bytes become «?» instead.
    _popen_init = subprocess.Popen.__init__

    def _safe_init(self, *a, **kw):
        if (kw.get("text") or kw.get("universal_newlines")) and not kw.get("errors"):
            kw["errors"] = "replace"
        _popen_init(self, *a, **kw)
    subprocess.Popen.__init__ = _safe_init
    subprocess.Popen._vg_safe_text = True
    # Windows (2026-12-07): urllib HTTPS failed with CERTIFICATE_VERIFY_FAILED on PCs whose store lacks the root
    # (hub pairing «Дальше» did nothing). Python reads SSL_CERT_FILE for every default context -> certifi's bundle.
    if not os.environ.get("SSL_CERT_FILE"):
        try:
            import certifi
            os.environ["SSL_CERT_FILE"] = certifi.where()
        except Exception:  # noqa: BLE001
            pass
# Another Mac (2026-12-10): uv failed with «Argument list too long (os error 7)» — the environment VG hands to every
# program it starts went over macOS's 1 MB limit. Huge variables are never something a tool needs: drop them once here.
BIG_ENV = [f"{k} ({len(v)})" for k, v in list(os.environ.items()) if len(k) + len(v) > 8192 and k.upper() != "PATH"]
for _k in [x.rsplit(" (", 1)[0] for x in BIG_ENV]:
    os.environ.pop(_k, None)
ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "static"
if IS_WIN:                                   # Windows build (2026-12-06): %APPDATA%\VG, log next to the data
    SUP = Path(os.environ.get("APPDATA") or HOME / "AppData" / "Roaming") / "VG"
    LOG = SUP / "logs" / "VG.log"
else:
    SUP = HOME / "Library" / "Application Support" / "VG"
    LOG = HOME / "Library" / "Logs" / "VG.log"
HIST_DIR = SUP / "history"
THUMBS = SUP / "thumbs"          # tiny history previews (~240px JPEG, a few KB)
CACHE = SUP / "cache"            # big preview of the video on screen right now (cleared daily)
for _d in (SUP, HIST_DIR, THUMBS, CACHE, LOG.parent):
    _d.mkdir(parents=True, exist_ok=True)

DAY = 86400
RETENTION = {"vd": 92 * DAY, "gm": 92 * DAY, "vs": 7 * DAY}
BIN = SUP / "bin"                # tools VG downloads itself (yt-dlp, ffmpeg, uv, codex) on a Mac without Homebrew
if IS_WIN:
    SYS_PATH = os.pathsep.join([str(BIN), os.environ.get("PATH", "")])
else:
    SYS_PATH = f"/opt/homebrew/bin:/usr/local/bin:{BIN}:/usr/bin:/bin:/usr/sbin:/sbin"


def exe(name: str) -> str:
    """A program's file name on this system (codex -> codex.exe on Windows)."""
    return name + ".exe" if IS_WIN and not name.endswith(".exe") else name


def has_nvidia() -> bool:
    """Windows: an NVIDIA driver is installed (nvidia-smi ships with it) -> CUDA engines; else Vulkan ones."""
    import shutil
    return bool(shutil.which("nvidia-smi")) or Path(os.environ.get("SystemRoot", r"C:\Windows"), "System32",
                                                       "nvidia-smi.exe").exists()


def venv_py(venv) -> Path:
    """The python of a venv folder: Scripts\\python.exe on Windows, bin/python elsewhere."""
    return Path(venv) / ("Scripts/python.exe" if IS_WIN else "bin/python")


def run_in_terminal(cmd: str) -> None:
    """A visible terminal running `cmd` (CLI sign-ins: the browser opens, the user signs in themselves)."""
    if IS_WIN:
        subprocess.Popen(["cmd", "/c", "start", "VG", "cmd", "/k", cmd])
    else:
        script = f'tell application "Terminal" to do script "{cmd}"'
        subprocess.Popen(["osascript", "-e", script, "-e", 'tell application "Terminal" to activate'])


def open_path(target: str, select: bool = False) -> None:
    """Open a URL / file / folder with the system (Finder / Explorer / the default browser)."""
    t = str(target)
    if IS_WIN:
        if select and not t.startswith(("http://", "https://")):
            subprocess.Popen(["explorer", "/select,", t])
        else:
            os.startfile(t)  # noqa: S606
    else:
        subprocess.Popen(["open", "-R", t] if select else ["open", t])


def read_json(path: Path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(path: Path, data) -> None:
    path = Path(path)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def log(*args) -> None:
    print(time.strftime("[%Y-%m-%d %H:%M:%S]"), *args, flush=True)


if BIG_ENV:
    log("[env] dropped oversized variables:", ", ".join(BIG_ENV))


class Store:
    """History of one mode: a small JSON list, newest first. Only metadata, never media."""

    def __init__(self, mode: str, limit: int = 500):
        self.mode = mode
        self.path = HIST_DIR / f"{mode}.json"
        self.limit = limit
        self.lock = threading.Lock()

    def all(self) -> list[dict]:
        with self.lock:
            data = read_json(self.path, [])
        return data if isinstance(data, list) else []

    def add(self, entry: dict) -> None:
        entry.setdefault("ts", time.time())
        with self.lock:
            items = [e for e in read_json(self.path, []) if e.get("id") != entry.get("id")]
            items.insert(0, entry)
            write_json(self.path, items[: self.limit])

    def extend_old(self, entries: list[dict]) -> None:
        with self.lock:
            items = read_json(self.path, [])
            ids = {e.get("id") for e in items}
            items += [e for e in entries if e.get("id") not in ids]
            items.sort(key=lambda e: e.get("ts", 0), reverse=True)
            write_json(self.path, items[: self.limit])

    def remove(self, entry_id: str) -> dict | None:
        with self.lock:
            items = read_json(self.path, [])
            gone = next((e for e in items if e.get("id") == entry_id), None)
            write_json(self.path, [e for e in items if e.get("id") != entry_id])
        return gone

    def clear(self) -> list[dict]:
        with self.lock:
            items = read_json(self.path, [])
            write_json(self.path, [])
        return items

    def prune(self, now: float | None = None) -> list[dict]:
        cutoff = (now or time.time()) - RETENTION[self.mode]
        with self.lock:
            items = read_json(self.path, [])
            keep = [e for e in items if e.get("ts", 0) >= cutoff]
            gone = [e for e in items if e.get("ts", 0) < cutoff]
            if gone:
                write_json(self.path, keep)
        return gone


STORES = {"vd": Store("vd"), "vs": Store("vs")}


def small_thumb(src: Path, dst: Path) -> bool:
    """Shrink any image to a ~240px JPEG with macOS sips (a few KB)."""
    try:
        r = subprocess.run(["/usr/bin/sips", "-s", "format", "jpeg", "-s", "formatOptions", "58",
                            "-Z", "240", str(src), "--out", str(dst)],
                           capture_output=True, timeout=30)
        return r.returncode == 0 and dst.exists() and dst.stat().st_size > 200
    except Exception:
        return False


def delete_thumbs(entries: list[dict]) -> None:
    for e in entries:
        name = e.get("thumb")
        if name:
            (THUMBS / name).unlink(missing_ok=True)


def prune_all() -> None:
    """Drop expired history and anything that only belonged to it."""
    from . import gm, vs  # local import: avoid cycles
    now = time.time()
    try:
        delete_thumbs(STORES["vd"].prune(now))
        STORES["vs"].prune(now)
        gm.prune(now)
        used = {e.get("thumb") for e in STORES["vd"].all()}
        for f in THUMBS.iterdir():
            if f.name not in used and now - f.stat().st_mtime > 3600:
                f.unlink(missing_ok=True)
        for d in (CACHE, vs.UPLOADS):
            for f in d.iterdir():
                if now - f.stat().st_mtime > DAY:
                    if f.is_dir():
                        shutil.rmtree(f, ignore_errors=True)
                    else:
                        f.unlink(missing_ok=True)
    except Exception as exc:  # noqa: BLE001
        log("[prune] failed:", exc)


def start_pruner() -> None:
    def loop():
        while True:
            prune_all()
            time.sleep(6 * 3600)
    threading.Thread(target=loop, name="vg-prune", daemon=True).start()


def reveal(path: str | None, fallback: Path) -> None:
    p = Path(path) if path else None
    if p and p.exists() and p.is_file():
        open_path(str(p), select=True)
    else:
        open_path(str(p if (p and p.exists()) else fallback))
