"""VE platform glue: the few things that differ between macOS and Windows (process groups, pause/kill of a process
tree, launching GUI apps, notifications). macOS behaviour is exactly what VE did before; Windows gets equivalents.
Kept inside the ve* modules on purpose (common.py belongs to the shared app code).
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from .common import BIN, SYS_PATH, exe, open_path

IS_WIN = sys.platform == "win32"
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
UTF8 = {"encoding": "utf-8", "errors": "replace"}     # subprocess text I/O: never the ANSI code page (cp1252 on Windows)


def group_kw() -> dict:
    """Popen kwargs: the child gets its own process group (killable as a tree), no console window on Windows."""
    if IS_WIN:
        return {"creationflags": CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW}
    return {"start_new_session": True}


def quiet_kw() -> dict:
    """Popen / run kwargs for short helper calls: no console window flashing on Windows."""
    return {"creationflags": CREATE_NO_WINDOW} if IS_WIN else {}


def child_env(**extra) -> dict:
    """Environment for tools VE starts: PATH with VG's own bin, UTF-8 Python I/O."""
    return dict(os.environ, PATH=SYS_PATH, PYTHONIOENCODING="utf-8", **extra)


def which(name: str) -> str | None:
    """A tool on VG's PATH (Homebrew / BIN on the Mac, BIN + PATH on Windows)."""
    hit = shutil.which(exe(name), path=SYS_PATH)
    if not hit and IS_WIN and (BIN / exe(name)).exists():
        hit = str(BIN / exe(name))
    return hit


# ------------------------------------------------------------------ process trees
def _win_procs() -> list[tuple[int, int, str]]:
    """Every process right now (Toolhelp snapshot): (pid, parent pid, exe file name)."""
    import ctypes
    from ctypes import wintypes

    class PE(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = k.CreateToolhelp32Snapshot(0x2, 0)          # TH32CS_SNAPPROCESS
    out: list[tuple[int, int, str]] = []
    try:
        e = PE()
        e.dwSize = ctypes.sizeof(PE)
        ok = k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            out.append((int(e.th32ProcessID), int(e.th32ParentProcessID), e.szExeFile))
            ok = k.Process32NextW(snap, ctypes.byref(e))
    finally:
        k.CloseHandle(snap)
    return out


def _win_tree(root: int) -> list[int]:
    """root + all its descendants (Toolhelp snapshot), parents first."""
    kids: dict[int, list[int]] = {}
    for pid, ppid, _name in _win_procs():
        kids.setdefault(ppid, []).append(pid)
    out, todo = [], [root]
    while todo:
        p = todo.pop(0)
        if p in out:
            continue
        out.append(p)
        todo += [c for c in kids.get(p, []) if c != p]
    return out


def _win_suspend(pids: list[int], resume: bool) -> None:
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    nt = ctypes.WinDLL("ntdll")
    fn = nt.NtResumeProcess if resume else nt.NtSuspendProcess
    k.OpenProcess.restype = ctypes.c_void_p
    for pid in pids:
        h = k.OpenProcess(0x0800, False, pid)          # PROCESS_SUSPEND_RESUME
        if h:
            try:
                fn(ctypes.c_void_p(h))
            finally:
                k.CloseHandle(ctypes.c_void_p(h))


def signal_tree(p: subprocess.Popen | None, action: str) -> None:
    """action: stop | cont | term | kill — for the child's whole process group / tree. Never raises."""
    if p is None or p.poll() is not None:
        return
    try:
        if IS_WIN:
            if action in ("stop", "cont"):
                _win_suspend(_win_tree(p.pid), resume=action == "cont")
            else:
                if action == "term":
                    _win_suspend(_win_tree(p.pid), resume=True)      # a suspended tree cannot exit
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, timeout=15, **quiet_kw())
                if p.poll() is None:
                    p.kill()
            return
        sig = {"stop": signal.SIGSTOP, "cont": signal.SIGCONT, "term": signal.SIGTERM, "kill": signal.SIGKILL}[action]
        try:
            os.killpg(p.pid, sig)
        except Exception:  # noqa: BLE001
            p.send_signal(sig)
    except Exception:  # noqa: BLE001
        try:
            if action in ("term", "kill"):
                p.kill()
        except Exception:  # noqa: BLE001
            pass


# ------------------------------------------------------------------ render guard (Windows)
# The Mac guard is img.render_busy: Premiere / AE / AME using more than N % of one core over ~1 s = a render is running.
# Windows has no pgrep/ps, so the same rule is measured here with GetProcessTimes (same limits, same app names).
RENDER_CPU_WIN = {"Adobe Premiere Pro": 150.0, "After Effects": 100.0, "Adobe Media Encoder": 80.0, "aerender": 40.0}
RENDER_APPS_WIN = {"Adobe Premiere Pro": "Premiere Pro", "After Effects": "After Effects",
                   "Adobe Media Encoder": "Media Encoder", "aerender": "After Effects"}
# exe file names (lower case, prefix match: «Adobe Premiere Pro (Beta).exe» counts too)
RENDER_EXE_WIN = {"Adobe Premiere Pro": ("adobe premiere pro",), "After Effects": ("afterfx",),
                  "Adobe Media Encoder": ("adobe media encoder",), "aerender": ("aerender",)}
_render_win: dict = {"t": 0.0, "v": None}


def _limits() -> tuple[dict, dict]:
    """The Mac limits (img.RENDER_CPU / HEAVY_APPS) for the apps Windows has, else the copy above."""
    try:
        from . import img
        lim = {k: float(v) for k, v in getattr(img, "RENDER_CPU", {}).items() if k in RENDER_EXE_WIN}
        names = {k: getattr(img, "HEAVY_APPS", {}).get(k) or RENDER_APPS_WIN[k] for k in lim}
        if lim:
            return lim, names
    except Exception:  # noqa: BLE001
        pass
    return dict(RENDER_CPU_WIN), dict(RENDER_APPS_WIN)


def win_cpu_times(pats) -> dict:
    """{(pattern, pid): CPU seconds (user + kernel)} for the render apps that are running. Never raises."""
    out: dict = {}
    if not IS_WIN:
        return out
    import ctypes
    from ctypes import wintypes
    try:
        procs = _win_procs()
    except Exception:  # noqa: BLE001
        return out
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = ctypes.c_void_p
    for pid, _pp, name in procs:
        low = name.lower()
        pat = next((p for p in pats if any(low.startswith(x) for x in RENDER_EXE_WIN.get(p, ()))), None)
        if not pat:
            continue
        h = k.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION (never os.kill(pid, 0) here)
        if not h:
            continue
        try:
            c, e, kt, ut = (wintypes.FILETIME() for _ in range(4))
            if k.GetProcessTimes(ctypes.c_void_p(h), ctypes.byref(c), ctypes.byref(e), ctypes.byref(kt), ctypes.byref(ut)):
                ft = lambda f: (f.dwHighDateTime << 32 | f.dwLowDateTime) / 1e7   # noqa: E731  100 ns -> s
                out[(pat, pid)] = ft(kt) + ft(ut)
        finally:
            k.CloseHandle(ctypes.c_void_p(h))
    return out


def win_render_busy(max_age: float = 4.0, sample_s: float = 1.0, _cpu=None) -> dict | None:
    """Windows twin of img.render_busy: {"app": name, "cpu": %} when Premiere / AE / AME render (CPU over ~1 s), else
    None. Opening the app costs nothing, working it hard does."""
    now = time.time()
    if now - _render_win["t"] < max_age:
        return _render_win["v"]
    lim, names = _limits()
    cpu = _cpu or win_cpu_times
    a, t0 = cpu(lim), time.time()
    hit = None
    if a:                                              # nothing of Adobe running: no need to wait for a second sample
        time.sleep(sample_s)
        b, t1 = cpu(lim), time.time()
        use: dict = {}
        for key, sec in b.items():
            if key in a:
                use[key[0]] = use.get(key[0], 0.0) + max(0.0, sec - a[key]) / max(0.01, t1 - t0) * 100.0
        for pat, top in lim.items():
            if use.get(pat, 0.0) >= top and (hit is None or use[pat] / top > hit["cpu"] / lim[hit["pat"]]):
                hit = {"pat": pat, "app": names.get(pat) or pat, "cpu": round(use[pat])}
    _render_win.update(t=time.time(), v=hit)
    return hit


# ------------------------------------------------------------------ hardware video encoder
# One choice per ffmpeg binary and codec, made once and cached:
#   Mac      -> VideoToolbox when this ffmpeg has it (exactly what VE did before);
#   Windows  -> NVENC (NVIDIA) / AMF (AMD) / QSV (Intel), each verified by a tiny real encode (drivers vary), else None
#               = the caller's software encoder (libx264 / libx265).
# VG_VE_HWENC=0 in the environment forces software.
_hw_cache: dict = {}
HW_ORDER = (("nvidia", "nvenc"), ("amd", "amf"), ("intel", "qsv"))


def gpu_vendors() -> set[str]:
    """Windows: GPU makers from the display adapters' registry entries (nvidia / amd / intel). Empty when unknown."""
    out: set[str] = set()
    if not IS_WIN:
        return out
    try:
        import winreg
        cls = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, cls) as root:
            for i in range(64):
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    break
                if not sub.isdigit():
                    continue
                txt = ""
                try:
                    with winreg.OpenKey(root, sub) as kk:
                        for v in ("DriverDesc", "ProviderName"):
                            try:
                                txt += " " + str(winreg.QueryValueEx(kk, v)[0])
                            except OSError:
                                pass
                except OSError:
                    continue
                low = txt.lower()
                if "nvidia" in low:
                    out.add("nvidia")
                if "amd" in low or "radeon" in low or "advanced micro devices" in low:
                    out.add("amd")
                if "intel" in low:
                    out.add("intel")
    except Exception:  # noqa: BLE001
        pass
    try:
        from .common import has_nvidia
        if has_nvidia():
            out.add("nvidia")
    except Exception:  # noqa: BLE001
        pass
    return out


def hw_args(fam: str, codec: str, q_crf: int, bitrate: int | None = None) -> list[str]:
    """ffmpeg video args for a hardware family. codec: h264 | hevc. q_crf: the x264 CRF the software path would use
    (x265 path: the caller passes its own CRF). Output stays 8-bit 4:2:0 like the x264 path."""
    c = "hevc" if codec == "hevc" else "h264"
    tag = ["-tag:v", "hvc1"] if c == "hevc" else []
    br = str(int(bitrate)) if bitrate else None
    if fam == "nvenc":         # constant quality: -cq ≈ CRF + 2 on NVENC's scale; -b:v 0 lifts the default 2 Mbit/s cap
        rate = ["-rc", "vbr", "-b:v", br] if br else ["-rc", "vbr", "-cq", str(q_crf + 2), "-b:v", "0"]
        return ["-c:v", f"{c}_nvenc", "-preset", "p5", "-pix_fmt", "yuv420p"] + tag + rate
    if fam == "amf":
        q = str(q_crf + 2)
        rate = ["-rc", "vbr_peak", "-b:v", br, "-maxrate", str(int(int(br) * 1.5))] if br else \
            ["-rc", "cqp", "-qp_i", q, "-qp_p", q] + (["-qp_b", q] if c == "h264" else [])
        return ["-c:v", f"{c}_amf", "-quality", "quality", "-pix_fmt", "yuv420p"] + tag + rate
    if fam == "qsv":           # ICQ: -global_quality on about the CRF scale
        rate = ["-b:v", br] if br else ["-global_quality", str(q_crf + 2)]
        return ["-c:v", f"{c}_qsv", "-preset", "medium", "-pix_fmt", "nv12"] + tag + rate
    return []


def _test_encode(ff: str, args: list[str]) -> bool:
    try:
        r = subprocess.run([ff, "-hide_banner", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=black:s=256x256:d=0.1",
                            *args, "-f", "null", "-"], capture_output=True, timeout=30, **UTF8, **quiet_kw())
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def pick_hw_encoder(codec: str, ff: str, available: set[str]) -> str | None:
    """The hardware family to use for h264 / hevc with this ffmpeg: videotoolbox | nvenc | amf | qsv | None (software).
    Cached per (ffmpeg, codec): the Windows test encodes run once per VG start."""
    c = "hevc" if codec in ("hevc", "h265") else "h264"
    if os.environ.get("VG_VE_HWENC", "").strip() in ("0", "off", "no", "false"):
        return None
    key = (str(ff), c)
    if key in _hw_cache:
        return _hw_cache[key]
    fam = None
    if not IS_WIN:
        fam = "videotoolbox" if f"{c}_videotoolbox" in available else None
    else:
        vend = gpu_vendors()
        for v, f in HW_ORDER:
            if f"{c}_{f}" not in available or (vend and v not in vend):
                continue
            if _test_encode(ff, hw_args(f, c, 21)):
                fam = f
                break
        try:
            from .common import log
            log(f"[ve] video encoder {c}: {fam or 'software'} (GPU: {', '.join(sorted(vend)) or '?'})")
        except Exception:  # noqa: BLE001
            pass
    _hw_cache[key] = fam
    return fam


# ------------------------------------------------------------------ desktop
def notify(text: str, title: str = "VG") -> None:
    """A system notification: macOS Notification Center; on Windows nothing (VG shows the state in its window)."""
    if IS_WIN:
        return
    t, ti = text.replace('"', "'"), title.replace('"', "'")
    subprocess.Popen(["osascript", "-e", f'display notification "{t}" with title "{ti}" sound name "Glass"'],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def open_text(path: str | Path) -> None:
    """Open a text file in the text editor (TextEdit / Notepad)."""
    if IS_WIN:
        subprocess.Popen(["notepad.exe", str(path)])
    else:
        subprocess.Popen(["open", "-t", str(path)])


def open_cmd(app: str, targets: list[str]) -> list[str]:
    """The command that opens files in a given program (an .app bundle on the Mac, an .exe on Windows)."""
    return ([str(app)] if IS_WIN else ["open", "-a", str(app)]) + [str(t) for t in targets]


def program_files() -> list[Path]:
    """Windows install roots (Program Files, x86, the per-user Programs folder)."""
    roots = [os.environ.get(k) for k in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)")]
    roots.append(os.path.join(os.environ.get("LOCALAPPDATA") or "", "Programs"))
    seen, out = set(), []
    for r in roots:
        if r and r not in seen and os.path.isdir(r):
            seen.add(r)
            out.append(Path(r))
    return out


__all__ = ["IS_WIN", "UTF8", "group_kw", "quiet_kw", "child_env", "which", "signal_tree", "notify",
           "open_text", "open_cmd", "program_files", "open_path", "win_render_busy", "pick_hw_encoder", "hw_args"]
