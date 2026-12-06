"""IMG edit mode: object detection for hover-highlight (HIV-14).

Florence-2-base-ft (mlx-community/Florence-2-base-ft-bf16: 0.23 B params, ~0.55 GB on disk, ~1.8 GB MLX peak, load 1.3 s, ~0.7 s
per image on the M5) runs in app/det_worker.py under ~/VG/.venv-img. Started lazily by the first /img/api/detect call
(only the editor calls it), unloaded after IDLE_S without requests, on VG quit, and before FLUX loads in its low-memory
mode. It is small enough to sit next to FLUX Klein; it is NOT started when free memory is under MIN_FREE_GB or while
FLUX renders in low-memory mode — the editor then works with the manual tools (brush / lasso) only.
Results are cached per (path, mtime).
Windows (app/det_worker_win.py, plain transformers — native Florence2, no trust_remote_code): the same model as
florence-community/Florence-2-base-ft (~0.47 GB). NVIDIA: CUDA fp16 in the FLUX venv (it already has torch + transformers);
stopped whenever FLUX starts a job and not started while FLUX renders (one 8 GB GPU). AMD / Intel: CPU fp32 in .venv-img
(CPU torch + transformers added by the "florence" setup component; ~2 s per image on the M5's CPU)."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import time
from collections import OrderedDict
from pathlib import Path

from .common import IS_WIN, SUP, SYS_PATH, log, venv_py

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = venv_py(ROOT / ".venv-img")
WORKER = ROOT / "app" / ("det_worker_win.py" if IS_WIN else "det_worker.py")
MODEL = {"repo": "mlx-community/Florence-2-base-ft-bf16", "dir": "Florence-2-base-ft-bf16", "label": "Florence-2 base",
         "files": ("model.safetensors", "config.json", "tokenizer.json", "preprocessor_config.json")}
if IS_WIN:    # transformers-native port of microsoft/Florence-2-base-ft (verified: torch 2.11 + transformers 5.26, same boxes)
    _REV = "https://huggingface.co/florence-community/Florence-2-base-ft/resolve/0b03b6f15a4a211370fb204aee4e7dd48887ea37/"
    _FILES = (("model.safetensors", 463_178_864), ("config.json", 2387), ("generation_config.json", 292),
              ("preprocessor_config.json", 603), ("processor_config.json", 2264), ("tokenizer.json", 3_748_144),
              ("tokenizer_config.json", 197_922), ("special_tokens_map.json", 146_627), ("added_tokens.json", 22430),
              ("vocab.json", 798_293), ("merges.txt", 456_318))
    MODEL = {"repo": "florence-community/Florence-2-base-ft", "dir": "Florence-2-base-ft", "label": "Florence-2 base",
             "bytes": 468_554_144, "urls": tuple((_REV + n, n, s) for n, s in _FILES),   # plain HTTP: no hf CLI needed
             "files": tuple(n for n, _ in _FILES)}
# AMD / Intel (no CUDA): CPU torch + transformers go into .venv-img next to Pillow (sd.cpp's worker needs nothing else)
CPU_PKGS_ARGS = ("--index-url", "https://pypi.org/simple", "--extra-index-url", "https://download.pytorch.org/whl/cpu",
                 "--index-strategy", "unsafe-best-match")
CPU_PKGS = ("torch==2.11.0+cpu", "transformers==5.26.0", "safetensors", "numpy", "pillow")
MODELS_DIR = SUP / "models"
IDLE_S = 180.0
LOAD_TIMEOUT = 240.0 if IS_WIN else 120.0   # Windows: cold torch import (+ antivirus scan of its DLLs) on the first start
DETECT_TIMEOUT = 60.0
MIN_FREE_GB = 4.0                   # measured: ~1.8 GB MLX peak, ~3.7 GB process footprint
_lock = threading.Lock()          # one request at a time (the worker is sequential)
_st: dict = {"proc": None, "state": "stopped", "last": 0.0, "error": None, "load_s": None}
_cache: "OrderedDict[tuple, dict]" = OrderedDict()
_reaper: threading.Thread | None = None


def model_dir() -> Path:
    return MODELS_DIR / MODEL["dir"]


def runtime_ok() -> bool:
    """The venv can run the worker: on Windows it needs torch + transformers (the AMD / Intel venv starts with Pillow only)."""
    if not VENV_PY.exists():
        return False
    if not IS_WIN:
        return True
    sp = VENV_PY.parent.parent / "Lib" / "site-packages"
    return (sp / "torch" / "__init__.py").is_file() and (sp / "transformers" / "models" / "florence2").is_dir()


def installed() -> bool:
    d = model_dir()
    return all((d / f).is_file() for f in MODEL["files"]) and runtime_ok()


def _kill_orphans(keep: int | None = None) -> None:
    if IS_WIN:                     # the worker exits by itself when VG is gone (det_worker_win.alive)
        return
    try:
        out = subprocess.run(["pgrep", "-f", f"det_worker.py {os.getpid()} "], capture_output=True, text=True).stdout
    except Exception:  # noqa: BLE001
        return
    for pid in (int(x) for x in out.split() if x.isdigit()):
        if pid != keep:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass


def _stop_locked() -> None:
    p = _st.get("proc")
    if p and p.poll() is None:
        try:
            p.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        p.terminate()
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()
        log("[img-det] detector unloaded")
    _st.update(proc=None, state="stopped")
    _kill_orphans()


def stop() -> None:
    with _lock:
        _stop_locked()


def running() -> bool:
    p = _st.get("proc")
    return bool(p and p.poll() is None)


def _read(p: subprocess.Popen, timeout: float) -> dict | None:
    """Next JSON line from the worker (a reader thread keeps a timeout possible)."""
    box: list = []

    def rd():
        while True:
            line = p.stdout.readline()
            if not line:
                box.append({"ev": "exit", "code": p.poll()})
                return
            try:
                box.append(json.loads(line))
                return
            except ValueError:
                continue
    t = threading.Thread(target=rd, daemon=True)
    t.start()
    t.join(timeout)
    return box[0] if box else None


def _ensure_reaper() -> None:
    global _reaper
    if _reaper and _reaper.is_alive():
        return

    def loop():
        while True:
            time.sleep(min(5.0, max(0.1, IDLE_S / 5)))
            with _lock:
                if not running():
                    _st.update(proc=None, state="stopped")
                    return
                if time.time() - _st["last"] > IDLE_S:
                    log("[img-det] idle — unloading")
                    _stop_locked()
                    return
    _reaper = threading.Thread(target=loop, name="img-det-reaper", daemon=True)
    _reaper.start()


def _why_not() -> str | None:
    """Reason to NOT load the detector now (None = fine)."""
    from . import img
    if not installed():
        return "Распознавание объектов не установлено — работают кисть и лассо"
    m = img.memory()
    if m.get("avail_gb") is not None and m["avail_gb"] < MIN_FREE_GB:
        return f"Мало свободной памяти ({m['avail_gb']} ГБ) — распознавание выключено, работают кисть и лассо"
    if img.generating() and img._w.get("low_memory"):
        return "Идёт генерация в экономном режиме — распознаю после неё; кисть и лассо работают"
    if IS_WIN and not img.SD and img.generating():        # NVIDIA: one GPU — FLUX first
        return "Идёт генерация — распознаю после неё; кисть и лассо работают"
    return None


def _start_locked() -> None:
    _stop_locked()
    p = subprocess.Popen([str(VENV_PY), str(WORKER), str(os.getpid()), "--model", str(model_dir())],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=open(SUP / "img" / "det_worker.log", "ab"),
                         text=True, bufsize=1, encoding="utf-8",
                         env=dict(os.environ, PATH=SYS_PATH, HF_HUB_OFFLINE="1"),
                         **({"creationflags": 0x08000000} if IS_WIN else {"start_new_session": True}))
    _st.update(proc=p, state="starting", error=None, last=time.time())
    ev = _read(p, LOAD_TIMEOUT)
    if not ev or ev.get("ev") != "ready":
        err = (ev or {}).get("error") or "не загрузился"
        _stop_locked()
        _st["error"] = err
        raise RuntimeError(err)
    _st.update(state="ready", load_s=ev.get("load_s"), last=time.time())
    log("[img-det] Florence-2 ready in", ev.get("load_s"), "s")
    _ensure_reaper()


def detect(path: str) -> dict:
    """{ok, status: ok|unavailable|error, objects: [{label, box}], w, h, note}."""
    p = Path(path)
    try:
        key = (str(p), p.stat().st_mtime)
    except OSError:
        return {"ok": False, "status": "error", "objects": [], "note": "Файл не найден"}
    if key in _cache:
        _cache.move_to_end(key)
        return dict(_cache[key], cached=True)
    with _lock:
        if not running():
            why = _why_not()
            if why:
                return {"ok": False, "status": "unavailable", "objects": [], "note": why}
            try:
                (SUP / "img").mkdir(parents=True, exist_ok=True)
                _start_locked()
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "status": "error", "objects": [], "note": f"Распознавание не запустилось: {e}"[:300]}
        proc = _st["proc"]
        jid = str(int(time.time() * 1000))
        try:
            proc.stdin.write(json.dumps({"id": jid, "path": str(p)}, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        except OSError:
            _stop_locked()
            return {"ok": False, "status": "error", "objects": [], "note": "Распознавание упало — работают кисть и лассо"}
        ev = _read(proc, DETECT_TIMEOUT)
        _st["last"] = time.time()
    if not ev or ev.get("ev") != "result":
        if not ev or ev.get("ev") == "exit":
            stop()
        return {"ok": False, "status": "error", "objects": [],
                "note": "Не получилось распознать: " + str((ev or {}).get("error") or "нет ответа")[:200]}
    out = {"ok": True, "status": "ok", "objects": ev.get("objects") or [], "w": ev.get("w"), "h": ev.get("h"),
           "dt": ev.get("dt")}
    _cache[key] = out
    while len(_cache) > 64:
        _cache.popitem(last=False)
    return out


def public() -> dict:
    return {"installed": installed(), "state": _st["state"] if running() else "stopped", "model": MODEL["label"],
            "error": _st.get("error")}
