"""IMG mode: FLUX 3 Image Klein (flux3-mlx, MLX 8-bit) — text-to-image and edits with reference images, on this Mac.

* A worker process (app/img_worker.py under ~/VG/.venv-img) holds the model; jobs go to it one at a time.
* ONE heavy model in memory: starting IMG unloads the Local AI server (waits while a LAI turn is running), and
  local_llm.ensure() calls release_for_lai() before loading (refused while an image is rendering).
* --low-memory (never text encoder + DiT together: 11 GB peak instead of 14.3 GB) is chosen automatically when free
  memory is low or Premiere / After Effects / Media Encoder / the Parallels VM are running.
* The worker unloads after 5 min idle and on VG quit; it also exits by itself if VG dies; strays are killed.
* Results: ~/Pictures/VG IMG/<date>/<time>_<slug>_s<seed>.png + a .json sidecar (prompt, seed, size, timings).
* History: sessions (like chats) in ~/Library/Application Support/VG/img/sessions.json — separate from CC / LAI."""
from __future__ import annotations

import base64
import json
import os
import random
import re
import signal
import subprocess
import threading
import tempfile
import time
import uuid
import zipfile
from pathlib import Path

from flask import Blueprint, jsonify, request

from . import pc_remote
from .common import BIN, HOME, IS_WIN, SUP, SYS_PATH, has_nvidia, log, read_json, venv_py, write_json

bp = Blueprint("img", __name__)
ROOT = Path(__file__).resolve().parent.parent
VENV_PY = venv_py(ROOT / ".venv-img")
WORKER = ROOT / "app" / ("img_worker_win.py" if IS_WIN else "img_worker.py")
MODELS_DIR = SUP / "models"
MODEL = {"key": "flux3-klein-8bit", "label": "FLUX 3 Image Klein", "repo": "VisualInference/FLUX-3-Image-Klein-MLX-8bit",
         "dir": "FLUX-3-Image-Klein-MLX-8bit", "bytes": 10_341_068_297,
         "files": ("transformer/model.safetensors", "text_encoder/model.safetensors", "vae/ae.safetensors", "config.json")}
UPSAMPLER = {"repo": "VisualInference/FLUX-3-Image-Klein-pup-MLX-4bit", "dir": "FLUX-3-Image-Klein-pup-MLX-4bit",
             "files": ("model.safetensors.index.json", "model-00001-of-00002.safetensors", "model-00002-of-00002.safetensors")}
if IS_WIN:      # Windows + NVIDIA (2026-12-06): the diffusers weights (ungated mirror of black-forest-labs/flux-3-image-klein),
    # run by img_worker_win.py exactly as on the home PC. Only the parts the pipeline loads (~19.4 GB).
    MODEL = {"key": "flux3-klein", "label": "FLUX 3 Image Klein", "repo": "unsloth/flux-3-image-klein",
             "dir": "flux-3-image-klein", "bytes": 19_400_000_000,
             "include": ("modular_model_index.json", "text_encoder/*", "transformer/*", "vae/*"),
             "files": ("modular_model_index.json", "transformer/diffusion_pytorch_model-00002-of-00002.safetensors",
                       "text_encoder/model-00002-of-00002.safetensors", "vae/diffusion_pytorch_model.safetensors")}
SD = IS_WIN and not has_nvidia()       # AMD / Intel (2026-12-06): stable-diffusion.cpp, Vulkan build, GGUF weights
SD_TAG = "master-1203-da1c031"
SD_URL = f"https://github.com/leejet/stable-diffusion.cpp/releases/download/{SD_TAG}/sd-master-da1c031-bin-win-vulkan-x64.zip"
SD_DIR = BIN / "sdcpp"
SD_CLI = SD_DIR / "sd-cli.exe"
if SD:
    WORKER = ROOT / "app" / "img_worker_sd.py"
    _HF = "https://huggingface.co"
    MODEL = {"key": "flux3-klein-gguf", "label": "FLUX 3 Image Klein", "repo": "leejet/flux-3-image-klein-GGUF",
             "dir": "flux-3-image-klein-gguf", "bytes": 8_985_209_388,
             "urls": ((f"{_HF}/leejet/flux-3-image-klein-GGUF/resolve/main/flux3-image-klein-Q8_0.gguf",
                       "flux3-image-klein-Q8_0.gguf", 6_151_716_032),
                      (f"{_HF}/Qwen/Qwen3-VL-4B-Instruct-GGUF/resolve/main/Qwen3VL-4B-Instruct-Q4_K_M.gguf",
                       "Qwen3VL-4B-Instruct-Q4_K_M.gguf", 2_497_281_664),
                      (f"{_HF}/unsloth/flux-3-image-klein/resolve/main/ae.safetensors", "ae.safetensors", 336_211_292)),
             "files": ("flux3-image-klein-Q8_0.gguf", "Qwen3VL-4B-Instruct-Q4_K_M.gguf", "ae.safetensors")}


def sd_runtime() -> None:
    """sd-cli.exe (+ DLLs) -> BIN/sdcpp; the VC++ runtime as for llama.cpp; no Vulkan -> the CPU build."""
    from . import local_llm as L
    import shutil
    import zipfile as zf_

    def unpack(url: str) -> None:
        z = BIN / "sdcpp.zip"
        z.unlink(missing_ok=True)
        L._http_resume(url, z)
        tmp = BIN / "sdcpp.tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        with zf_.ZipFile(z) as zf:
            zf.extractall(tmp)
        exe = next(tmp.rglob("sd-cli.exe"))
        shutil.rmtree(SD_DIR, ignore_errors=True)
        exe.parent.replace(SD_DIR)
        shutil.rmtree(tmp, ignore_errors=True)
        z.unlink(missing_ok=True)

    def ok() -> bool:
        try:
            return subprocess.run([str(SD_CLI), "-h"], capture_output=True, timeout=60, cwd=str(SD_DIR),
                                  creationflags=0x08000000).returncode == 0
        except Exception:  # noqa: BLE001
            return False
    if SD_CLI.exists() and ok():
        return
    unpack(SD_URL)
    if ok():
        return
    L._vc_runtime()
    if ok():
        return
    unpack(SD_URL.replace("-vulkan-x64", "-cpu-x64"))
    if not ok():
        raise RuntimeError("stable-diffusion.cpp не запускается на этом компьютере")


DATA = SUP / "img"
SESSIONS = DATA / "sessions.json"
STATS = DATA / "stats.json"                    # last measured s/step and load time -> ETA before the first step
REFS = DATA / "refs"
OUT_DIR = HOME / "Pictures" / "VG IMG"
STEPS = 16                                     # Klein distilled: keep 16 (4 is visibly under-denoised)
IDLE_S = 300.0
LOAD_TIMEOUT = 600.0
MAX_REFS = 10
MAX_N = 4
VM_QUEUE_MAX = 4                               # generations from the Windows VM (HIV-13 API) waiting or running
QUEUE_MAX = 8                                  # all generations waiting (UI + VM)
SIZE_MIN, SIZE_MAX, PIXELS_MAX = 256, 2048, 1_600_000   # custom sizes (API): multiples of 16, ≤ 1.6 MP (peak memory)
# a render is "running" when these use this much CPU (percent of one core, sampled over ~1 s): VM jobs are refused / failed
RENDER_CPU = {"Adobe Premiere Pro": 150.0, "After Effects": 100.0, "Adobe Media Encoder": 80.0, "aerender": 40.0,
              "prl_vm_app": 350.0}
LOW_MEM_BELOW_GB = 18.0                        # available memory under this -> --low-memory
TIGHT_BELOW_GB = 2.0                           # ... under this -> a one-time pop-up in the UI (no permanent note)
HEAVY_APPS = {"Adobe Premiere Pro": "Premiere Pro", "After Effects": "After Effects", "Adobe Media Encoder": "Media Encoder",
              "prl_vm_app": "Windows (Parallels)"}
PRESETS = [  # key, label, w, h, hint
    ("1:1", "1:1", 1024, 1024, "квадрат · обложка подкаста"),
    ("9:16", "9:16", 768, 1344, "рилс / сторис"),
    ("16:9", "16:9", 1344, 768, "превью подкаста / YouTube"),
    ("4:5", "4:5", 896, 1120, "пост Instagram"),
    ("3:4", "3:4", 864, 1152, "обложка рилса в сетке"),
    ("2:3", "2:3", 832, 1248, "постер"),
    ("3:2", "3:2", 1216, 832, "фото, кадр"),
    ("21:9", "21:9", 1536, 640, "кино, баннер"),
]
PRESET = {p[0]: p for p in PRESETS}
_lock = threading.RLock()
_w: dict = {"proc": None, "state": "stopped", "low_memory": None, "upsampler": False, "load_s": None, "started": None,
            "last_used": 0.0, "error": None, "events": None}
_queue: list[str] = []                          # generation ids waiting for this Mac
_pc_queue: list[str] = []                       # ... for the home PC: its own lane, waiting for a busy PC never blocks the Mac
_current: dict = {"gen": None, "sid": None, "pc": None}
_cond = threading.Condition(_lock)
_runner: threading.Thread | None = None
_pc_runner: threading.Thread | None = None
_reaper: threading.Thread | None = None
_cancel: set[str] = set()
_move: set[str] = set()                         # a PC generation that waits there -> pull it back to the Mac
_recent: list[str] = []                         # finished ids for the jobs panel (newest last)


class Moved(Exception):
    pass


# ------------------------------------------------------------------ model files
def model_dir() -> Path:
    return MODELS_DIR / MODEL["dir"]


def _has(d: Path, files) -> bool:
    return d.is_dir() and all((d / f).is_file() for f in files) and not any(d.rglob("*.incomplete"))


def installed() -> bool:
    return VENV_PY.exists() and _has(model_dir(), MODEL["files"]) and (not SD or SD_CLI.exists())


def upsampler_installed() -> bool:
    return _has(MODELS_DIR / UPSAMPLER["dir"], UPSAMPLER["files"])


def downloading() -> bool:
    if IS_WIN:                                     # Windows: the installer downloads it (setup job), nothing to probe
        return False
    try:
        return bool(subprocess.run(["pgrep", "-f", "download_img.sh"], capture_output=True, text=True).stdout.strip())
    except Exception:  # noqa: BLE001
        return False


def _dir_bytes(d: Path) -> int:
    n = 0
    for p in d.rglob("*"):
        try:
            if p.is_file():
                n += p.stat().st_size
        except OSError:
            pass
    return n


# ------------------------------------------------------------------ memory
def memory() -> dict:
    """Available memory (free + inactive + speculative + purgeable pages) and heavy apps that are running."""
    avail = None
    if IS_WIN:
        return {"avail_gb": _win_avail_gb(), "heavy": []}
    try:
        out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5).stdout
        page = int(re.search(r"page size of (\d+)", out).group(1))
        pages = {k.strip().lower(): int(v.strip(" .")) for k, v in re.findall(r"^([^:]+):\s+([\d.]+)$", out, re.M)}
        avail = sum(pages.get(k, 0) for k in ("pages free", "pages inactive", "pages speculative", "pages purgeable")) * page / 1e9
    except Exception:  # noqa: BLE001
        pass
    heavy = []
    for pat, name in HEAVY_APPS.items():
        try:
            if subprocess.run(["pgrep", "-f", pat], capture_output=True, text=True, timeout=5).stdout.strip():
                heavy.append(name)
        except Exception:  # noqa: BLE001
            pass
    return {"avail_gb": round(avail, 1) if avail is not None else None, "heavy": heavy}


def _win_avail_gb() -> float | None:
    import ctypes

    class MS(ctypes.Structure):
        _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                    ("avail", ctypes.c_ulonglong), ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong),
                    ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("ax", ctypes.c_ulonglong)]
    try:
        ms = MS()
        ms.l = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
        return round(ms.avail / 1e9, 1)
    except Exception:  # noqa: BLE001
        return None


def want_low_memory(m: dict | None = None) -> bool:
    m = m or memory()
    return bool(m["heavy"]) or (m["avail_gb"] is not None and m["avail_gb"] < LOW_MEM_BELOW_GB)


def memory_public() -> dict:
    m = memory()
    low = want_low_memory(m)
    tight = m["avail_gb"] is not None and m["avail_gb"] < TIGHT_BELOW_GB
    note = ""
    if m["heavy"]:
        note = "Открыто: " + ", ".join(m["heavy"]) + " — экономный режим памяти (пик ~11 ГБ)"
    return {**m, "low_memory": low, "tight": tight, "note": note}


def _cpu_times(pats) -> dict:
    out = {}
    if IS_WIN:                                     # no Premiere-render guard on Windows (yet)
        return out
    for pat in pats:
        try:
            pids = subprocess.run(["pgrep", "-f", pat], capture_output=True, text=True, timeout=5).stdout.split()
            if not pids:
                continue
            ps = subprocess.run(["ps", "-o", "pid=,time=", "-p", ",".join(pids)], capture_output=True, text=True, timeout=5).stdout
        except Exception:  # noqa: BLE001
            continue
        for ln in ps.splitlines():
            try:
                pid, t = ln.split()
                parts = t.split(":")
                sec = float(parts[-1]) + 60 * int(parts[-2]) + (3600 * int(parts[-3]) if len(parts) > 2 else 0)
                out[(pat, pid)] = sec
            except (ValueError, IndexError):
                pass
    return out


_render_cache: dict = {"t": 0.0, "v": None}


def render_busy(max_age: float = 4.0, sample_s: float = 1.0, _cpu=None) -> dict | None:
    """Is Premiere / After Effects / Media Encoder / the Parallels VM busy (CPU, sampled over ~1 s)?  Returns
    {"app": name, "cpu": %} or None.  A heuristic: opening an app costs nothing, working it hard does."""
    now = time.time()
    if now - _render_cache["t"] < max_age:
        return _render_cache["v"]
    cpu = _cpu or _cpu_times
    a, t0 = cpu(RENDER_CPU), time.time()
    time.sleep(sample_s)
    b, t1 = cpu(RENDER_CPU), time.time()
    use: dict = {}
    for k, sec in b.items():
        if k in a:
            use[k[0]] = use.get(k[0], 0.0) + max(0.0, sec - a[k]) / max(0.01, t1 - t0) * 100.0
    hit = None
    for pat, lim in RENDER_CPU.items():
        if use.get(pat, 0.0) >= lim and (hit is None or use[pat] / lim > hit["cpu"] / RENDER_CPU[hit["pat"]]):
            hit = {"pat": pat, "app": HEAVY_APPS.get(pat) or pat, "cpu": round(use[pat])}
    _render_cache.update(t=time.time(), v=hit)
    return hit


# ------------------------------------------------------------------ worker process
def _kill_orphans(keep: int | None = None) -> int:
    if IS_WIN:                                     # the worker exits by itself when VG is gone (img_worker_win.alive)
        return 0
    try:
        out = subprocess.run(["pgrep", "-f", f"img_worker.py {os.getpid()} "], capture_output=True, text=True).stdout
    except Exception:  # noqa: BLE001
        return 0
    n = 0
    for pid in (int(x) for x in out.split() if x.isdigit()):
        if pid == keep:
            continue
        try:
            os.kill(pid, signal.SIGTERM)
            n += 1
            log("[img] stray worker stopped, pid", pid)
        except OSError:
            pass
    return n


def _stop_locked() -> None:
    p = _w.get("proc")
    if p and p.poll() is None:
        try:
            p.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        p.terminate()
        try:
            p.wait(15)
        except subprocess.TimeoutExpired:
            p.kill()
        log("[img] worker stopped (model unloaded)")
    _w.update(proc=None, state="stopped", events=None)
    _kill_orphans()


def stop() -> None:
    with _lock:
        _stop_locked()


def shutdown() -> None:
    with _lock:
        _queue.clear()
        _pc_queue.clear()
        _stop_locked()
    try:
        from . import img_det
        img_det.stop()
    except Exception:  # noqa: BLE001
        pass


def generating() -> bool:
    """Something renders / will render on THIS Mac (memory decisions: LAI, VC, the VM...). PC jobs don't count."""
    return bool(_current["gen"]) or bool(_queue)


def pc_active() -> bool:
    return bool(_current["pc"]) or bool(_pc_queue)


def release_for_lai() -> None:
    """Local AI wants the memory: refuse while an image renders, otherwise unload the worker."""
    with _lock:
        if generating():
            raise RuntimeError("Сейчас идёт генерация в IMG — дождись или нажми там «Стоп»")
        if _w.get("proc"):
            _stop_locked()


def _free_lai(gen_update, cancelled=lambda: False) -> None:
    """Before loading FLUX: unload the Local AI server; wait while a LAI turn is still answering."""
    from . import local_llm
    t0 = time.time()
    while True:
        srv = local_llm._srv
        p = srv.get("proc")
        alive = p is not None and p.poll() is None
        if not alive:
            local_llm.kill_orphans()
            return
        if not srv.get("users"):
            log("[img] unloading the Local AI model to make room")
            local_llm.stop()
            return
        if cancelled():
            raise RuntimeError("Остановлено")
        gen_update(status_text="Жду, пока Local AI закончит ответ — потом выгружу его и начну")
        if time.time() - t0 > 900:
            raise RuntimeError("Local AI отвечает уже 15 минут — останови его ответ и запусти генерацию снова")
        time.sleep(1.0)


def _reader(p: subprocess.Popen, q: list, cv: threading.Condition) -> None:
    for line in p.stdout:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        with cv:
            q.append(ev)
            cv.notify_all()
    with cv:
        q.append({"ev": "exit", "code": p.wait()})
        cv.notify_all()


def _start_locked(low: bool, ups: bool) -> None:
    _stop_locked()
    args = [str(VENV_PY), str(WORKER), str(os.getpid()), "--model", str(model_dir())]
    if SD:
        args += ["--sd", str(SD_CLI)]
    if ups:
        args += ["--upsampler", str(MODELS_DIR / UPSAMPLER["dir"])]
    if low:
        args.append("--low-memory")
    DATA.mkdir(parents=True, exist_ok=True)
    lf = open(DATA / "worker.log", "ab")
    p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=lf, text=True, bufsize=1,
                         env=dict(os.environ, PATH=SYS_PATH, HF_HUB_OFFLINE="1"), encoding="utf-8",
                         **({"creationflags": 0x08000000} if IS_WIN else {"start_new_session": True}))
    q: list = []
    threading.Thread(target=_reader, args=(p, q, _cond), daemon=True).start()
    _w.update(proc=p, state="starting", low_memory=low, upsampler=ups, load_s=None, started=time.time(),
              error=None, events=q, last_used=time.time())
    log("[img] worker starting pid", p.pid, "low_memory" if low else "", "upsampler" if ups else "")


def _next_event(timeout: float) -> dict | None:
    """Next worker event (called with _cond held)."""
    end = time.time() + timeout
    q = _w.get("events")
    while q is not None and not q:
        left = end - time.time()
        if left <= 0:
            return None
        _cond.wait(min(left, 1.0))
        q = _w.get("events")
    return q.pop(0) if q else None


def _ensure_worker(low: bool, ups: bool, gen_update, cancelled=lambda: False) -> None:
    if IS_WIN and not SD:                             # NVIDIA: the detector (Florence on CUDA) shares the GPU with FLUX
        from . import img_det
        img_det.stop()
    with _cond:
        p = _w.get("proc")
        if p and p.poll() is None and _w["state"] == "ready" and _w["low_memory"] == low and _w["upsampler"] == ups:
            return
    from . import cline_llm
    cline_llm.assert_free("FLUX")                     # one heavy model: Cline's Qwen3.6-27B server is not stopped behind its back
    _free_lai(gen_update, cancelled)
    try:                                              # an idle VC worker gives its models back too
        from . import vc
        vc.release_for_heavy("FLUX")
    except Exception:  # noqa: BLE001
        pass
    if low:
        from . import img_det
        img_det.stop()                                # tight memory: the edit-mode detector (~2-4 GB) makes room too
    with _cond:
        gen_update(status_text="Загружаю FLUX в память…" + (" (экономный режим)" if low else ""), phase="load")
        _start_locked(low, ups)
        t0 = time.time()
        while True:
            ev = _next_event(LOAD_TIMEOUT - (time.time() - t0))
            if ev is None:
                _stop_locked()
                raise RuntimeError("FLUX не загрузился за 10 минут")
            if ev.get("ev") == "ready":
                _w.update(state="ready", load_s=ev.get("load_s"), last_used=time.time())
                st = read_json(STATS, {}) or {}
                st["load_s"] = ev.get("load_s")
                DATA.mkdir(parents=True, exist_ok=True)
                write_json(STATS, st)
                log("[img] model ready in", ev.get("load_s"), "s")
                _ensure_reaper()
                return
            if ev.get("ev") in ("fatal", "exit"):
                err = ev.get("error") or f"процесс завершился (код {ev.get('code')}), см. img/worker.log"
                _stop_locked()
                _w["error"] = err
                raise RuntimeError("FLUX не запустился: " + err)


def _ensure_reaper() -> None:
    global _reaper
    if _reaper and _reaper.is_alive():
        return

    def loop():
        while True:
            time.sleep(min(5.0, max(0.1, IDLE_S / 5)))
            with _lock:
                p = _w.get("proc")
                if not p or p.poll() is not None:
                    _w.update(proc=None, state="stopped", events=None)
                    return
                if not generating() and time.time() - _w["last_used"] > IDLE_S:
                    log("[img] idle", int(IDLE_S), "s — unloading FLUX")
                    _stop_locked()
                    return
    _reaper = threading.Thread(target=loop, name="img-reaper", daemon=True)
    _reaper.start()


def worker_public() -> dict:
    p = _w.get("proc")
    alive = p is not None and p.poll() is None
    return {"state": _w["state"] if alive else "stopped", "low_memory": _w["low_memory"], "load_s": _w["load_s"],
            "upsampler": _w["upsampler"], "error": _w["error"]}


# ------------------------------------------------------------------ store
def load() -> dict:
    s = read_json(SESSIONS, {}) or {}
    s.setdefault("sessions", [])
    s.setdefault("settings", {"preset": "1:1", "n": 1, "upsample": False})
    return s


def save(s: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    write_json(SESSIONS, s)


def _sess(s: dict, sid: str | None) -> dict | None:
    return next((x for x in s["sessions"] if x["id"] == sid), None)


def _find_gen(s: dict, gid: str):
    for x in s["sessions"]:
        for g in x["items"]:
            if g["id"] == gid:
                return x, g
    return None, None


def _update_gen(gid: str, **kw) -> dict | None:
    with _lock:
        s = load()
        x, g = _find_gen(s, gid)
        if not g:
            return None
        g.update(kw)
        x["updated"] = time.time()
        save(s)
        return g


def _slug(text: str, n: int = 40) -> str:
    t = re.sub(r"[^\w\- ]+", "", text, flags=re.U).strip().replace(" ", "_")
    return (t[:n].rstrip("_") or "image")


def _title(prompt: str) -> str:
    t = " ".join(prompt.split())
    return t if len(t) <= 60 else t[:57].rstrip() + "…"


def session_light(x: dict) -> dict:
    last = x["items"][-1] if x["items"] else {}
    thumb = next((r["path"] for g in reversed(x["items"]) for r in reversed(g.get("results") or [])), None)
    return {"id": x["id"], "title": x["title"], "created": x["created"], "updated": x["updated"], "count": len(x["items"]),
            "status": last.get("status"), "thumb": thumb, "source": x.get("source")}


def gen_public(g: dict) -> dict:
    out = dict(g)
    out["results"] = [dict(r, exists=Path(r["path"]).is_file()) for r in g.get("results") or []]
    return out


# ------------------------------------------------------------------ the runner
def _eta(g: dict, i: int, n: int, dt_avg: float | None) -> float | None:
    sps = dt_avg or (read_json(STATS, {}) or {}).get("s_per_step") or 7.5
    left_imgs = max(0, g["n"] - len(g.get("results") or []) - 1)
    return round((n - i) * sps + left_imgs * (STEPS * sps + 3), 0)


def _run_gen(gid: str) -> None:
    with _lock:
        s = load()
        x, g = _find_gen(s, gid)
    if not g:
        return
    low = want_low_memory()
    ups = bool(g.get("upsample")) and upsampler_installed()
    upd = lambda **kw: _update_gen(gid, **kw)  # noqa: E731
    upd(status="running", status_text="Готовлю…", started=time.time(), low_memory=low, step=0, steps=STEPS,
        eta=_eta(g, 0, STEPS, None))
    if g.get("where") == "pc":
        return _run_pc(gid, g, upd)
    try:
        if g.get("source") == "vm":
            hit = render_busy(max_age=0.0)
            if hit:                                   # never compete with a render: fail fast, the client retries later
                raise RuntimeError(f"busy_render: сейчас идёт рендер ({hit['app']}, CPU {hit['cpu']}%) — повтори позже")
        _ensure_worker(low, ups, upd, lambda: gid in _cancel)
        day = time.strftime("%Y-%m-%d")
        for k in range(g["n"]):
            if gid in _cancel:
                break
            seed = (g["seed"] + k) % 2**32
            out = OUT_DIR / day / f"{time.strftime('%H%M%S')}_{_slug(g['prompt'])}_s{seed}.png"
            job = {"id": f"{gid}:{k}", "prompt": g.get("caption") or g["prompt"], "refs": g.get("refs") or [],
                   "width": g["width"], "height": g["height"], "seed": seed, "steps": STEPS, "upsample": ups, "out": str(out)}
            if g.get("edit"):
                e = g["edit"]
                job.update(boxes=g.get("boxes") or None,
                           edit={"source": e["source"], "composite": bool(e.get("composite")),
                                 "annotate": e.get("mode") == "annotated",
                                 "regions": [{"box": r["box"], "mask": r.get("mask")} for r in e.get("regions") or []]})
            many = f" {k + 1} из {g['n']}" if g["n"] > 1 else ""
            upd(status_text=f"Генерирую{many}…", phase="gen", step=0, img_k=k)
            with _cond:
                p = _w["proc"]
                p.stdin.write(json.dumps(job, ensure_ascii=False) + "\n")
                p.stdin.flush()
                dts: list[float] = []
                while True:
                    ev = _next_event(3600)
                    if ev is None:
                        raise RuntimeError("генерация зависла больше часа")
                    _w["last_used"] = time.time()
                    e = ev.get("ev")
                    if e == "step":
                        if ev["i"] > 1:
                            dts.append(float(ev["dt"]))
                        avg = sum(dts) / len(dts) if dts else None
                        _update_gen(gid, step=ev["i"], steps=ev["n"], s_per_step=round(avg, 2) if avg else None,
                                    eta=_eta(g, ev["i"], ev["n"], avg))      # RLock: re-entrant
                    elif e == "done":
                        rec = ev.get("record") or {}
                        rec.update(input_prompt=g["prompt"], model=MODEL["repo"], references=g.get("refs") or [],
                                   created=time.strftime("%Y-%m-%d %H:%M:%S"), seed=seed)
                        Path(ev["path"]).with_suffix(".json").write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n",
                                                                       encoding="utf-8")
                        if dts:
                            st = read_json(STATS, {}) or {}
                            st["s_per_step"] = round(sum(dts) / len(dts), 2)
                            write_json(STATS, st)
                        _, g2 = _find_gen(load(), gid)
                        res = ((g2 or {}).get("results") or []) + [{"path": ev["path"], "seed": seed, "record": rec}]
                        _update_gen(gid, results=res)
                        g["results"] = res
                        break
                    elif e == "cancelled":
                        _cancel.add(gid)
                        break
                    elif e == "error":
                        raise RuntimeError(ev.get("error") or "ошибка генерации")
                    elif e in ("exit", "fatal"):
                        _w.update(proc=None, state="stopped", events=None)
                        raise RuntimeError("процесс FLUX завершился" + (" (Стоп)" if gid in _cancel else " — см. img/worker.log"))
        if gid in _cancel:
            upd(status="cancelled" if not g.get("results") else "done", status_text="Остановлено", ended=time.time(), eta=None)
        else:
            upd(status="done", status_text="", ended=time.time(), eta=0)
    except Exception as e:  # noqa: BLE001
        if gid in _cancel:
            upd(status="cancelled", status_text="Остановлено", ended=time.time(), eta=None)
        else:
            log("[img] generation failed:", e)
            upd(status="error", status_text=str(e)[:300], ended=time.time(), eta=None)
    finally:
        _cancel.discard(gid)
        with _lock:
            _w["last_used"] = time.time()


PC_LOST_S = 300                        # a PC job survives a lost connection this long


def _run_pc(gid: str, g: dict, upd) -> None:
    """The same generation on the home PC (FLUX 3 Image Klein, CUDA): refs / edit source go up in a zip, PNGs come back.
    While the PC is offline or busy (games) the job waits — and can be pulled back to the Mac (_move)."""
    jid = None
    try:
        while not pc_remote.health(max_age=10).get("online"):
            if gid in _cancel:
                raise RuntimeError("cancelled")
            if gid in _move:
                raise Moved()
            upd(status_text="Комп не в сети — жду", waiting=True)
            time.sleep(5)
        upd(status_text="Отправляю на комп…", phase="gen", waiting=False)
        with tempfile.TemporaryDirectory() as td:
            z = Path(td) / "job.zip"
            names = []
            job = {"prompt": g.get("caption") or g["prompt"], "width": g["width"], "height": g["height"],
                   "seed": g["seed"], "n": g["n"], "steps": STEPS, "boxes": g.get("boxes") or None}
            with zipfile.ZipFile(z, "w") as zf:
                for i, r in enumerate(g.get("refs") or []):
                    nm = f"ref{i}{Path(r).suffix.lower() or '.png'}"
                    zf.write(r, nm)
                    names.append(nm)
                if g.get("edit"):
                    e = g["edit"]
                    nm = "source" + (Path(e["source"]).suffix.lower() or ".png")
                    zf.write(e["source"], nm)
                    job["edit"] = {"source": nm, "composite": bool(e.get("composite")), "annotate": e.get("mode") == "annotated",
                                   "regions": []}
                    for i, r in enumerate(e.get("regions") or []):      # a brush mask goes along: its path means nothing there
                        m = f"mask{i}.png" if r.get("mask") and Path(r["mask"]).is_file() else None
                        if m:
                            zf.write(r["mask"], m)
                        job["edit"]["regions"].append({"box": r["box"], "mask": m})
                job["refs"] = names
                zf.writestr("job.json", json.dumps(job, ensure_ascii=False))
            jid = pc_remote.submit("image", z, {})
            upd(pc_job=jid, status_text="На компе: в очереди…", waiting=True)
            lost = 0.0
            while True:
                if gid in _cancel:
                    pc_remote.cancel(jid)
                    raise RuntimeError("cancelled")
                try:
                    j = pc_remote.status(jid)
                    lost = 0.0
                except pc_remote.Offline:                 # its worker restarts now and then and goes on with the same job
                    lost = lost or time.time()
                    if time.time() - lost > PC_LOST_S:
                        raise
                    upd(status_text="Связь с компом прервалась — жду", waiting=True)
                    time.sleep(3)
                    continue
                st = j.get("status")
                if gid in _move:
                    if st in ("queued", "waiting"):           # not started there yet: take it back
                        pc_remote.cancel(jid)
                        raise Moved()
                    _move.discard(gid)                        # already computing on the PC: let it finish
                if st == "done":
                    break
                if st == "error":
                    raise RuntimeError("комп: " + str(j.get("error") or "ошибка")[:250])
                if st == "cancelled":
                    raise RuntimeError("cancelled")
                ex = j.get("extra") or {}
                if st == "waiting":
                    upd(status_text="Комп занят (" + (j.get("note") or "игра") + ") — жду", waiting=True)
                elif st == "queued":
                    upd(status_text="На компе: в очереди…", waiting=True)
                elif ex.get("step"):
                    many = f" {ex.get('k', 0) + 1} из {g['n']}" if g["n"] > 1 else ""
                    upd(status_text=f"Генерирую на компе{many}…", step=ex["step"], steps=ex.get("steps", STEPS),
                        img_k=ex.get("k", 0), eta=ex.get("eta"), waiting=False)
                else:
                    upd(status_text=j.get("note") or "Комп загружает модель…", waiting=False)
                time.sleep(2)
            res_zip = pc_remote.fetch(jid, Path(td) / "res.zip")
            day = time.strftime("%Y-%m-%d")
            results = []
            with zipfile.ZipFile(res_zip) as zf:
                have = set(zf.namelist())
                for k in range(g["n"]):
                    if f"{k}.png" not in have:
                        continue
                    seed = (g["seed"] + k) % 2**32
                    out = OUT_DIR / day / f"{time.strftime('%H%M%S')}_{_slug(g['prompt'])}_s{seed}.png"
                    out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_bytes(zf.read(f"{k}.png"))
                    rec = json.loads(zf.read(f"{k}.json")) if f"{k}.json" in have else {}
                    rec.update(input_prompt=g["prompt"], model="black-forest-labs/flux-3-image-klein (комп, CUDA)",
                               references=g.get("refs") or [], created=time.strftime("%Y-%m-%d %H:%M:%S"), seed=seed, where="pc")
                    out.with_suffix(".json").write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                    results.append({"path": str(out), "seed": seed, "record": rec})
            _update_gen(gid, results=results)
        upd(status="done", status_text="", ended=time.time(), eta=0, waiting=False)
    except Moved:
        with _cond:                                       # back to the Mac, first in line
            _move.discard(gid)
            _update_gen(gid, where="mac", status="queued", status_text="В очереди", waiting=False, pc_job=None,
                        started=None, upsample=False)
            _queue.insert(0, gid)
            _cond.notify_all()
        _ensure_runner()
    except Exception as e:  # noqa: BLE001
        if gid in _cancel or str(e) == "cancelled":
            upd(status="cancelled", status_text="Остановлено", ended=time.time(), eta=None, waiting=False)
        else:
            log("[img] PC generation failed:", e)
            upd(status="error", status_text=str(e)[:300], ended=time.time(), eta=None, waiting=False)
    finally:
        _cancel.discard(gid)


def _loop(lane: str = "mac") -> None:
    q, key = (_queue, "gen") if lane == "mac" else (_pc_queue, "pc")
    while True:
        with _cond:
            while not q:
                _cond.wait(5)
            gid = q.pop(0)
            _current[key] = gid
        try:
            _run_gen(gid)
        finally:
            with _cond:
                _current[key] = None
                g = _find_gen(load(), gid)[1] or {}
                if g.get("status") in ("done", "error", "cancelled"):
                    _recent.append(gid)
                    del _recent[:-20]
                _cond.notify_all()


def _ensure_runner() -> None:
    global _runner, _pc_runner
    if not (_runner and _runner.is_alive()):
        _runner = threading.Thread(target=_loop, args=("mac",), name="img-runner", daemon=True)
        _runner.start()
    if not (_pc_runner and _pc_runner.is_alive()):
        _pc_runner = threading.Thread(target=_loop, args=("pc",), name="img-pc-runner", daemon=True)
        _pc_runner.start()


def busy() -> bool:
    return generating() or pc_active()


def _route() -> str:
    try:
        from . import devices
        return devices.prefs()["route"]["img"]
    except Exception:  # noqa: BLE001
        return "auto"


# ------------------------------------------------------------------ jobs panel (app/jobs.py)
def queue_items() -> list[dict]:
    """Running, queued and recently finished generations, both lanes, for the jobs panel."""
    with _lock:
        s = load()
        out = []
        lanes = [("mac", _current["gen"], list(_queue)), ("pc", _current["pc"], list(_pc_queue))]
        for lane, cur, q in lanes:
            for pos, gid in enumerate(([cur] if cur else []) + q):
                x, g = _find_gen(s, gid)
                if g:
                    out.append(_qitem(x, g, lane, running=(gid == cur), pos=pos))
        for gid in reversed(_recent):
            x, g = _find_gen(s, gid)
            if g and not any(o["id"] == gid for o in out):
                out.append(_qitem(x, g, g.get("where", "mac"), running=False, pos=None))
        return out


def _qitem(x: dict, g: dict, lane: str, running: bool, pos) -> dict:
    n, k = g.get("n", 1), g.get("img_k", 0)
    steps = g.get("steps") or STEPS
    prog = 1.0 if g.get("status") == "done" else ((k + (g.get("step") or 0) / steps) / n if running else 0.0)
    st = g.get("status")
    state = st if st in ("done", "error", "cancelled") else ("waiting" if g.get("waiting") else ("running" if running else "queued"))
    return {"mode": "img", "id": g["id"], "session": x["id"], "title": _title(g.get("caption") or g["prompt"]),
            "kind": "Картинка" + (f" ×{n}" if n > 1 else ""), "where": lane, "state": state,
            "status_text": g.get("status_text") or "", "progress": round(max(0.0, min(1.0, prog)), 3),
            "created": g.get("created"), "ended": g.get("ended"), "pos": pos,
            "can_where": state in ("queued", "waiting") and not (g.get("source") == "vm" and lane == "mac"),
            "can_move": state == "queued", "can_cancel": state in ("queued", "waiting", "running")}


def queue_action(gid: str, action: str, where: str | None = None) -> str:
    """'' = done, otherwise why not. action: up | down | where | cancel."""
    if action == "cancel":
        return "" if cancel(gid) else "уже не идёт"
    with _cond:
        for q in (_queue, _pc_queue):
            if gid in q:
                if action in ("up", "down"):
                    i = q.index(gid)
                    j = i - 1 if action == "up" else i + 1
                    if 0 <= j < len(q):
                        q[i], q[j] = q[j], q[i]
                    return ""
                if action == "where" and where in ("mac", "pc"):
                    tgt = _queue if where == "mac" else _pc_queue
                    if tgt is q:
                        return ""
                    if where == "mac" and not installed():
                        return "на этом Mac FLUX ещё не скачан"
                    q.remove(gid)
                    tgt.insert(0, gid) if where == "mac" else tgt.append(gid)
                    _update_gen(gid, where=where, **({"upsample": False} if where == "pc" else {}))
                    _cond.notify_all()
                    return ""
        if action == "where" and where == "mac" and gid == _current["pc"]:
            g = _find_gen(load(), gid)[1] or {}
            if not g.get("waiting"):
                return "уже считается на компе"
            if not installed():
                return "на этом Mac FLUX ещё не скачан"
            _move.add(gid)                                # _run_pc cancels it there and requeues it here
            return ""
    return "эту задачу уже не переставить"


# ------------------------------------------------------------------ API
def state_public_light() -> dict:
    """For the AI group in the top bar (cheap: no memory probe)."""
    have = installed()
    dl = (not have) and downloading()
    pct = 0.0
    if dl and model_dir().exists():
        pct = min(99.9, 100.0 * _dir_bytes(model_dir()) / MODEL["bytes"])
    return {"installed": have, "runtime": VENV_PY.exists(), "downloading": dl, "pct": round(pct, 1)}


def state_public(s: dict | None = None) -> dict:
    s = s or load()
    d = model_dir()
    have = installed()
    total = MODEL["bytes"]
    return {"model": {"label": MODEL["label"], "repo": MODEL["repo"], "installed": have, "runtime": VENV_PY.exists(),
                      "downloading": (not have) and downloading(), "bytes": _dir_bytes(d) if not have and d.exists() else (total if have else 0),
                      "total": total},
            "upsampler": upsampler_installed(), "worker": worker_public(), "memory": memory_public(),
            "presets": [{"key": k, "label": lb, "w": w, "h": h, "hint": hint} for k, lb, w, h, hint in PRESETS],
            "settings": s["settings"], "busy": busy(), "steps": STEPS, "pc": pc_remote.health(), "route": _route(),
            "sessions": [session_light(x) for x in sorted(s["sessions"], key=lambda x: x["updated"], reverse=True)]}


@bp.get("/api/state")
def api_state():
    return jsonify(ok=True, **state_public())


@bp.get("/api/session/<sid>")
def api_session(sid):
    s = load()
    x = _sess(s, sid)
    if not x:
        return jsonify(ok=False, error="Не найдено"), 404
    return jsonify(ok=True, session={**x, "items": [gen_public(g) for g in x["items"]]})


def _clean_refs(refs) -> list[str]:
    from . import media
    out = []
    for r in refs or []:
        p = media.safe_path(str(r), media_only=True)
        if p and media.kind(p) == "image" and str(p) not in out:
            out.append(str(p))
    return out[:MAX_REFS]


class Busy(Exception):
    """The queue is full (reason queue_full) — the API answers 429 and the client retries later."""


def parse_size(v) -> tuple[int, int]:
    """'1024x768' / (w, h) -> (w, h) rounded down to a multiple of 16, within limits."""
    if isinstance(v, str):
        m = re.fullmatch(r"\s*(\d{3,4})\s*[x×*]\s*(\d{3,4})\s*", v)
        if not m:
            raise ValueError("размер вида 1024x768")
        v = (int(m.group(1)), int(m.group(2)))
    w, h = (int(v[0]) // 16 * 16, int(v[1]) // 16 * 16)
    if not (SIZE_MIN <= w <= SIZE_MAX and SIZE_MIN <= h <= SIZE_MAX):
        raise ValueError(f"сторона {SIZE_MIN}–{SIZE_MAX} px")
    if w * h > PIXELS_MAX:
        raise ValueError(f"не больше {PIXELS_MAX / 1e6:.1f} Мпикс (например 1280x1280 или 1536x1024)")
    return w, h


def submit(prompt: str, refs=None, preset=None, size=None, n: int = 1, seed=None, upsample: bool = False,
           session: str | None = None, edit_of=None, source: str | None = None, client: str | None = None,
           edit: dict | None = None, caption: str | None = None, boxes: list | None = None, where: str | None = None):
    """Queue one generation (the UI and the VM API both come through here). Returns (session_id, gen).
    ValueError: bad input; Busy: queue full; LookupError('not installed')."""
    prompt = str(prompt or "")
    prompt = prompt.strip() if "\n" in prompt else " ".join(prompt.split())
    if not prompt:
        raise ValueError("Опиши, что нарисовать")
    if where == "auto" and not source:                 # Settings → Устройства: the first free device in Dima's order
        from . import devices
        where = devices.resolve("img", "auto")
    if where not in ("mac", "pc"):
        where = "mac" if source else (load().get("settings") or {}).get("where", "mac")
    if where == "pc" and not pc_remote.health(max_age=30).get("online"):
        raise LookupError("Комп не в сети — включи его или выбери MacBook")
    if where == "mac" and not installed():
        raise LookupError("Модель FLUX ещё не скачана" + (" — идёт загрузка" if downloading() else ""))
    refs = _clean_refs(refs)
    if edit:
        w = h = None                                  # the worker keeps the edited image's aspect (img_edit_ops.edit_size)
        pk = "edit"
    elif size:
        w, h = parse_size(size)
        pk = "custom"
    else:
        pr = PRESET.get(preset) or PRESET["1:1"]
        w, h, pk = pr[2], pr[3], pr[0]
        if refs and len(refs) == 1 and preset in (None, "", "ref"):
            w = h = None                              # one reference sets the size (Klein crops back to it)
            pk = "ref"
    n = max(1, min(MAX_N, int(n or 1)))
    try:
        seed = int(seed) % 2**32 if str(seed if seed is not None else "").strip() not in ("", "None") else random.randrange(2**32)
    except (ValueError, TypeError):
        seed = random.randrange(2**32)
    gid = "g" + uuid.uuid4().hex[:10]
    now = time.time()
    g = {"id": gid, "prompt": prompt, "refs": refs, "preset": pk, "width": w, "height": h,
         "seed": seed, "n": n, "upsample": bool(upsample) and upsample_ok(), "status": "queued",
         "status_text": "В очереди", "results": [], "created": now, "step": 0, "steps": STEPS, "edit_of": edit_of, "where": where}
    if where == "pc":
        g["upsample"] = False                         # the 9B upsampler does not fit the PC: plain prompt there
    if edit:
        g.update(edit=edit, caption=caption, boxes=boxes or [])
    if source:
        g["source"] = source
        g["client"] = (client or "")[:60]
    with _cond:
        if source == "vm":
            mine = sum(1 for q in _queue if (_find_gen(load(), q)[1] or {}).get("source") == "vm")
            cur_vm = _current["gen"] and (_find_gen(load(), _current["gen"])[1] or {}).get("source") == "vm"
            if mine + (1 if cur_vm else 0) >= VM_QUEUE_MAX or len(_queue) >= QUEUE_MAX:
                raise Busy("queue_full")
        elif len(_queue if where == "mac" else _pc_queue) >= QUEUE_MAX:
            raise Busy("queue_full")
        s = load()
        x = _sess(s, session)
        if x and source == "vm" and x.get("source") != "vm":
            x = None                                  # the VM can only continue its own sessions
        if not x:
            x = {"id": "s" + uuid.uuid4().hex[:10], "title": _title(prompt), "created": now, "updated": now, "items": []}
            if source:
                x["source"] = source
            s["sessions"].append(x)
        x["items"].append(g)
        x["updated"] = now
        if not source:
            s["settings"].update(preset=g["preset"] if g["preset"] not in ("ref", "custom", "edit") else s["settings"].get("preset", "1:1"),
                                 n=n, where=where,
                                 upsample=g["upsample"] if where == "mac" else s["settings"].get("upsample", False))
        save(s)
        (_queue if where == "mac" else _pc_queue).append(gid)
        _cond.notify_all()
    _ensure_runner()
    return x["id"], g


def upsample_ok() -> bool:
    return upsampler_installed()


def cancel(gid: str) -> bool:
    """Cancel a queued generation or the running one (between two steps; the model stays loaded). False: not active."""
    with _cond:
        for q in (_queue, _pc_queue):
            if gid in q:
                q.remove(gid)
                _cancel.discard(gid)
                _update_gen(gid, status="cancelled", status_text="Остановлено", ended=time.time())
                _recent.append(gid)
                return True
        if gid and gid == _current["pc"]:
            _cancel.add(gid)                              # _run_pc cancels the PC job on its next poll
            return True
        if gid and gid == _current["gen"]:
            _cancel.add(gid)
            p = _w.get("proc")
            if p and p.poll() is None:
                try:
                    if IS_WIN:                        # no SIGUSR1: the worker reads {"cmd": "cancel"} on stdin
                        p.stdin.write(json.dumps({"cmd": "cancel"}) + "\n")
                        p.stdin.flush()
                    else:
                        os.kill(p.pid, signal.SIGUSR1)
                except (OSError, ValueError):
                    pass
            return True
    return False


@bp.post("/api/generate")
def api_generate():
    b = request.get_json(silent=True) or {}
    w = str(b.get("prompt") or "")
    if not w.strip():
        return jsonify(ok=False, error="Опиши, что нарисовать"), 400
    try:
        sid, g = submit(w, b.get("refs"), b.get("preset"), None, b.get("n") or 1, b.get("seed"), bool(b.get("upsample")),
                        b.get("session"), b.get("edit_of"), where=b.get("where"))
    except LookupError as e:
        return jsonify(ok=False, error=str(e)), 409
    except Busy:
        return jsonify(ok=False, error="Очередь генераций заполнена — дождись текущих"), 429
    return jsonify(ok=True, session=sid, gen=gen_public(g), **state_public())


@bp.post("/api/stop")
def api_stop():
    """«Стоп»: cancel the running generation between two steps (the model stays loaded) or drop it from the queue."""
    gid = (request.get_json(silent=True) or {}).get("gen")
    if not cancel(gid):
        return jsonify(ok=False, error="Эта генерация уже не идёт"), 409
    return jsonify(ok=True)


@bp.post("/api/unload")
def api_unload():
    if generating():
        return jsonify(ok=False, error="Идёт генерация — сначала «Стоп»"), 409
    stop()
    return jsonify(ok=True, **state_public())


@bp.post("/api/session/<sid>/delete")
def api_session_delete(sid):
    """Forget a session from the history (the image files stay in ~/Pictures/VG IMG)."""
    with _lock:
        s = load()
        x = _sess(s, sid)
        if x and any(g["id"] in (_current["gen"], _current["pc"]) or g["id"] in _queue or g["id"] in _pc_queue
                     for g in x["items"]):
            return jsonify(ok=False, error="Тут идёт генерация — сначала «Стоп»"), 409
        s["sessions"] = [y for y in s["sessions"] if y["id"] != sid]
        save(s)
    return jsonify(ok=True, **state_public())


@bp.get("/api/vmapi")
def api_vmapi():
    """Settings: the VM API address, token and state (this app listens on localhost only)."""
    from . import img_api
    return jsonify(ok=True, **img_api.public())


@bp.post("/api/vmapi/regenerate")
def api_vmapi_regen():
    from . import img_api
    img_api.regenerate()
    return jsonify(ok=True, **img_api.public())


@bp.post("/api/vmapi/enable")
def api_vmapi_enable():
    from . import img_api
    img_api.set_enabled(bool((request.get_json(silent=True) or {}).get("enabled")))
    return jsonify(ok=True, **img_api.public())


@bp.post("/api/ref")
def api_ref():
    """A reference image dropped from the browser (no file path): {name, data: dataURL} -> saved under img/refs."""
    b = request.get_json(silent=True) or {}
    m = re.match(r"^data:image/(png|jpe?g|webp|gif);base64,(.+)$", str(b.get("data") or ""), re.S)
    if not m:
        return jsonify(ok=False, error="Нужна картинка PNG / JPG / WebP"), 400
    raw = base64.b64decode(m.group(2))
    if len(raw) > 40_000_000:
        return jsonify(ok=False, error="Слишком большая картинка"), 400
    REFS.mkdir(parents=True, exist_ok=True)
    ext = {"jpeg": "jpg"}.get(m.group(1), m.group(1))
    p = REFS / f"{int(time.time())}_{uuid.uuid4().hex[:6]}_{_slug(Path(str(b.get('name') or 'ref')).stem, 30)}.{ext}"
    p.write_bytes(raw)
    return jsonify(ok=True, path=str(p))


# ------------------------------------------------------------------ edit mode (HIV-14)
EDITS = DATA / "edits"                         # painted masks of brush / lasso regions (PNG, alpha = marked)
EDIT_MODES = ("boxes", "annotated")


def _save_mask(data: str, stem: str) -> str | None:
    m = re.match(r"^data:image/png;base64,(.+)$", str(data or ""), re.S)
    if not m:
        return None
    raw = base64.b64decode(m.group(1))
    if len(raw) > 20_000_000 or not raw.startswith(b"\x89PNG"):
        return None
    EDITS.mkdir(parents=True, exist_ok=True)
    p = EDITS / f"{stem}.png"
    p.write_bytes(raw)
    return str(p)


def edit_submit(source: str, regions=None, text: str = "", session: str | None = None, composite=None,
                mode: str = "boxes", n: int = 1, seed=None, upsample: bool = False, edit_of=None, refs=None):
    """Edits on one image as a chat message: regions [{kind: box|mask, box: [x0,y0,x1,y1] 0-1, text, label?, ref?: path,
    mask?: PNG dataURL}] + optional overall text -> one Klein generation (img_edit_ops.compose; composite back outside
    the regions unless there is overall text). Returns (session_id, gen)."""
    from . import img_edit_ops as ops, media
    src = media.safe_path(str(source or ""), media_only=True)
    if not src or media.kind(src) != "image" or not src.is_file():
        raise ValueError("Нет исходной картинки")
    text = " ".join(str(text or "").split())[:1000]
    mode = mode if mode in EDIT_MODES else "boxes"
    stem = f"{int(time.time())}_{uuid.uuid4().hex[:6]}"
    extra = [r for r in _clean_refs(refs) if r != str(src)][:4]     # follow-up references («сделай как на этой»)
    refs = [str(src)] + extra
    regs, comp = [], []
    for i, r in enumerate((regions or [])[:ops.MAX_REGIONS]):
        if not isinstance(r, dict):
            continue
        what = " ".join(str(r.get("text") or "").split())[:300]
        box = ops.norm_box(r.get("box") or [])
        if not what or not box:
            continue
        kind = "mask" if r.get("kind") == "mask" else "box"
        mask = None
        if kind == "mask":
            mask = _save_mask(r.get("mask"), f"{stem}_m{i + 1}")
            mp = Path(os.path.realpath(str(r.get("mask_path") or "")))     # «Ещё вариант»: reuse a stored mask
            if not mask and r.get("mask_path") and EDITS.resolve() in mp.parents and mp.is_file():
                mask = str(r["mask_path"])
        ref_i = None
        rr = _clean_refs([r["ref"]]) if r.get("ref") else []
        if rr and len(refs) < MAX_REFS - 1:
            if rr[0] not in refs:
                refs.append(rr[0])
            ref_i = refs.index(rr[0])
        reg = {"kind": "mask" if mask else "box", "box": box, "text": what, "label": " ".join(str(r.get("label") or "").split())[:60]}
        if mask:
            reg["mask"] = mask
        if ref_i:
            reg["ref"] = rr[0]
        regs.append(reg)
        comp.append({"box": box, "text": what, "label": reg["label"], "ref": ref_i})
    if not regs and not text:
        raise ValueError("Отметь на картинке, что поменять, или опиши правки")
    caption, boxes = ops.compose(comp, text, mode, len(refs))
    if extra:
        caption += " Use " + ", ".join(f"ref_image_{i}" for i in range(1, len(extra) + 1)) + " as references for the change."
    if composite is None:
        composite = bool(regs) and not text           # overall changes (e.g. «сделай ночь») must not be clipped back
    composite = bool(composite) and bool(regs)
    shown = text if not regs else "; ".join(f"{r['label'] + ': ' if r['label'] else ''}{r['text']}" for r in regs) + \
        (f" · {text}" if text else "")
    edit = {"source": str(src), "regions": regs, "text": text, "composite": composite, "mode": mode}
    return submit(shown, refs, None, None, n, seed, upsample, session, edit_of or {"path": str(src)},
                  edit=edit, caption=caption, boxes=boxes)


@bp.post("/api/edit")
def api_edit():
    b = request.get_json(silent=True) or {}
    try:
        sid, g = edit_submit(b.get("source"), b.get("regions"), b.get("text") or "", b.get("session"), b.get("composite"),
                             b.get("mode") or "boxes", b.get("n") or 1, b.get("seed"), bool(b.get("upsample")),
                             b.get("edit_of"), b.get("refs"))
    except ValueError as e:
        return jsonify(ok=False, error=str(e)), 400
    except LookupError as e:
        return jsonify(ok=False, error=str(e)), 409
    except Busy:
        return jsonify(ok=False, error="Очередь генераций заполнена — дождись текущих"), 429
    return jsonify(ok=True, session=sid, gen=gen_public(g), **state_public())


@bp.post("/api/detect")
def api_detect():
    """Edit mode: objects on an image for hover-highlight (lazy Florence-2; manual tools work without it)."""
    from . import img_det, media
    p = media.safe_path(str((request.get_json(silent=True) or {}).get("path") or ""), media_only=True)
    if not p or media.kind(p) != "image":
        return jsonify(ok=False, status="error", objects=[], note="Не картинка"), 400
    return jsonify(img_det.detect(str(p)))
