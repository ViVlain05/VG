"""Portable VG (the app for anyone, Mac and Windows): the code is bundled next to this file in code/, but it runs from
a writable copy in the user's data folder so updates can replace it. A newer bundled build (VERSION + BUILD stamp)
refreshes only the code folders of the copy; engines VG installed there later (.venv-img, .venv-mlx, …) stay."""
from __future__ import annotations

import os
import runpy
import shutil
import sys
from pathlib import Path

HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
BUNDLED = HERE / "code"
if sys.platform == "darwin":
    SUP = Path.home() / "Library" / "Application Support" / "VG"
else:
    SUP = Path(os.environ.get("APPDATA") or Path.home()) / "VG"
CODE = SUP / "code"


def stamp(p: Path) -> tuple:
    def rd(n):
        try:
            return (p / n).read_text().strip()
        except OSError:
            return ""
    v = tuple(int(x) if x.isdigit() else 0 for x in rd("VERSION").split("."))   # same rule as app/update.py
    return v, rd("BUILD")


def keep_code(b: tuple, c: tuple) -> bool:
    """Keep the copy in the data folder? BUILD (yyyymmddHHMM, also written by every applied update) decides when both
    have one: the newest code wins. Version numbers alone broke after the 2026-12-07 reset to 1.0.0 — an old 1.0.3 copy
    looked «newer» than a fresh 1.0.1 exe and every new exe kept running the broken old code."""
    if c == b:
        return True
    if b[1].isdigit() and c[1].isdigit():
        return c[1] >= b[1]
    return c[0] > b[0]


def refresh() -> None:
    b, c = stamp(BUNDLED), stamp(CODE)
    if (CODE / "app" / "main.py").exists() and keep_code(b, c):
        return                                        # same build, or an update already brought newer code
    CODE.mkdir(parents=True, exist_ok=True)
    for item in BUNDLED.iterdir():
        dst = CODE / item.name
        if dst.is_dir():
            shutil.rmtree(dst)
        elif dst.exists():
            dst.unlink()
        (shutil.copytree if item.is_dir() else shutil.copy2)(item, dst)


def quiet_windows() -> None:
    """Windows GUI build: child programs (yt-dlp, ffmpeg, codex…) must not flash console windows."""
    import subprocess
    orig = subprocess.Popen.__init__

    def init(self, *a, **k):
        if "creationflags" not in k:
            k["creationflags"] = subprocess.CREATE_NO_WINDOW
        orig(self, *a, **k)
    subprocess.Popen.__init__ = init


def log_to_file() -> None:
    """No console in the Windows build: stdout / stderr go to %APPDATA%\\VG\\logs\\VG.log."""
    (SUP / "logs").mkdir(parents=True, exist_ok=True)
    f = open(SUP / "logs" / "VG.log", "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = f


def wait_for_old() -> None:
    """After an update VG restarts itself as `VG.exe --vg-wait-pid <old pid>`: let the old process finish shutting
    down before the code folder is read. Windows: ask the kernel (os.kill(pid, 0) would KILL it there)."""
    if "--vg-wait-pid" not in sys.argv:
        return
    i = sys.argv.index("--vg-wait-pid")
    arg = sys.argv[i + 1] if i + 1 < len(sys.argv) else ""
    del sys.argv[i:i + 2]
    if not arg.isdigit():
        return
    pid = int(arg)
    if sys.platform == "win32":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x00100000, False, pid)     # SYNCHRONIZE
        if h:
            k.WaitForSingleObject(h, 30000)
            k.CloseHandle(h)
    else:
        import time
        for _ in range(100):
            try:
                os.kill(pid, 0)
            except OSError:
                break
            time.sleep(0.3)


if sys.platform == "win32":
    log_to_file()
    quiet_windows()
wait_for_old()
refresh()
os.environ["VG_APP_VERSION"] = ".".join(map(str, stamp(BUNDLED)[0]))   # the shell's version, for update.json "app_min"
os.chdir(CODE)
sys.path.insert(0, str(CODE))
sys.argv = [str(CODE / "app" / "main.py"), *sys.argv[1:]]
runpy.run_path(sys.argv[0], run_name="__main__")
