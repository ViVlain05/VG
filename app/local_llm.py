"""Local model engine for CC: MLX (Apple Silicon) + gpt-oss-20b, served by `mlx_lm.server` on 127.0.0.1.

* Models live in ~/Library/Application Support/VG/models/<dir>; the MLX runtime in ~/VG/.venv-mlx (separate venv,
  VG's own venv stays clean). Downloads are resumable (models/download.sh -> `hf download`).
* The server runs ONLY while needed: started by a local turn (or a warm-up when the user picks the local engine),
  stopped after IDLE_S without use, when VG quits (shutdown()), and — via mlx_serve.py — when VG dies.
* Nothing here touches the Windows VM, the VPN gate or the kill-switch: local runs need no network.
"""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

from .common import BIN, IS_WIN, ROOT, SUP, SYS_PATH, log, read_json, write_json

MODELS_DIR = SUP / "models"
VENV_PY = ROOT / ".venv-mlx" / "bin" / "python"
PIDFILE = MODELS_DIR / "server.pid"
IDLE_S = 300.0
LOAD_TIMEOUT = 300.0
# family: "harmony" = gpt-oss (VG parses the raw harmony text itself); "qwen" = Qwen3.x (mlx_lm's qwen3_coder tool
# parser + <think> reasoning split server-side; effort low = enable_thinking off).
# compact_abs: auto-compaction threshold in prompt tokens — weights + KV + prefill activations must stay under the
# Metal working set (19.07 GB on this 24 GB M5). gpt-oss: 12.1 GB weights. Qwen3.6-35B-A3B: the 4-bit/mxfp4 builds
# (18.4 GB of text weights) hit Metal "Insufficient Memory" on a 3K-token prompt, so it's Unsloth's dynamic 3-bit
# (sensitive layers 4/6/8-bit; ~16.5 GB text, vision tower skipped). Only 10 of 40 layers keep a KV cache
# (2 heads x 256 -> ~20 KB/token). Measured on this Mac (prefill 512): weights 16.48 GB, peak 17.19 GB @3K tokens,
# 17.42 GB @14K -> compaction at 14K. server_args: smaller prefill chunks + a 2-entry prompt cache keep the peak down.
CATALOG = {
    "gpt-oss-20b": {"label": "gpt-oss-20b", "repo": "mlx-community/gpt-oss-20b-MXFP4-Q8", "dir": "gpt-oss-20b-MXFP4-Q8",
                    "bytes": 12_104_218_243, "ctx": 32768, "efforts": ("low", "medium", "high"), "family": "harmony",
                    "compact_abs": 16000},
    "qwen3.6-35b-a3b": {"label": "Qwen3.6-35B-A3B", "repo": "unsloth/Qwen3.6-35B-A3B-UD-MLX-3bit",
                        "dir": "Qwen3.6-35B-A3B-UD-MLX-3bit", "bytes": 17_392_633_006, "ctx": 32768,
                        "efforts": ("low", "medium", "high"), "family": "qwen", "compact_abs": 14000,
                        "server_args": ("--prefill-step-size", "512", "--prompt-cache-size", "2")},
}
DEFAULT_MODEL = "gpt-oss-20b"

# Windows (2026-12-06): no MLX there — the same two models as GGUF, served by llama.cpp's llama-server (Vulkan build:
# NVIDIA / AMD / Intel GPUs, no CUDA install; it spreads layers between VRAM and RAM by itself). Same OpenAI API, so
# local_agent talks to it unchanged (--jinja: reasoning_content + parsed tool calls).
LLAMA_TAG = "b13032"
LLAMA_URL = f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_TAG}/llama-{LLAMA_TAG}-bin-win-vulkan-x64.zip"
LLAMA_DIR = BIN / "llama"
# The rest of the catalog (2026-12-07): ~45 models in lai_catalog.ROWS — GGUF on Windows, MLX on the Mac.
from . import lai_catalog as LC  # noqa: E402

for _k in LC.available(IS_WIN):
    _r = LC.ROWS[_k]
    if _k not in CATALOG:
        CATALOG[_k] = {"label": _r[0], "repo": _r[7], "dir": _r[7].split("/")[-1], "bytes": _r[8], "ctx": 32768,
                       "efforts": ("low", "medium", "high"), "family": _r[1]}
    CATALOG[_k]["quality"] = _r[2]
if not IS_WIN:                                    # Mac rows without an MLX build stay out
    for _k in [k for k in CATALOG if not LC.ROWS.get(k, ("",) * 9)[7]]:
        CATALOG.pop(_k)
GGUF = {k: {"repo": r[5], "files": [f for f, _ in r[6]], "sizes": [b for _, b in r[6]], "bytes": LC.gguf_bytes(k)}
        for k, r in LC.ROWS.items()}
if IS_WIN:
    VENV_PY = LLAMA_DIR / "llama-server.exe"      # «is the runtime installed» checks (cc.py) look at VENV_PY
    for _k in CATALOG:
        _f = Path(GGUF[_k]["files"][0]).name[:-5]
        CATALOG[_k].update(bytes=GGUF[_k]["bytes"], dir=_f.split("-00001-of-")[0], server_args=())
_dl_scan = {"t": 0.0, "out": ""}
_dl: dict[str, threading.Thread] = {}          # Windows: model downloads run in VG itself (no bash / hf CLI there)
EFFORTS = ("low", "medium", "high")          # gpt-oss "Reasoning: <effort>" in the harmony system message

_lock = threading.RLock()
_srv: dict = {"state": "stopped", "model": None, "port": None, "proc": None, "started": None, "ready_at": None,
              "load_s": None, "last_used": 0.0, "error": None, "users": 0}
_reaper: threading.Thread | None = None


# ------------------------------------------------------------------ models on disk
def model_dir(key: str) -> Path:
    return MODELS_DIR / CATALOG[key]["dir"]


def gguf_path(key: str) -> Path:
    """The (first) GGUF file; llama-server finds the other shards of a split model next to it."""
    return model_dir(key) / Path(GGUF[key]["files"][0]).name


def _complete(d: Path) -> bool:
    if IS_WIN:                                           # GGUF files, each renamed into place once fully downloaded
        key = next((k for k in CATALOG if model_dir(k) == d), None)
        return bool(key) and all((d / Path(f).name).is_file() for f in GGUF[key]["files"])
    idx = d / "model.safetensors.index.json"
    if not (d / "config.json").exists() or not idx.exists():
        return False
    try:
        shards = set(json.loads(idx.read_text())["weight_map"].values())
    except Exception:  # noqa: BLE001
        return False
    return all((d / x).exists() for x in shards)        # hf writes a shard into place only once it is complete


def _dir_bytes(d: Path) -> int:
    total = 0
    for f in d.rglob("*"):
        try:
            if f.is_file():
                total += f.stat().st_size
        except OSError:
            pass
    return total


def downloading(key: str) -> bool:
    if IS_WIN:
        t = _dl.get(key)
        return bool(t and t.is_alive())
    now = time.time()                       # one process scan per poll, not one per catalog model
    if now - _dl_scan["t"] > 2:
        rc = subprocess.run(["pgrep", "-fl", "download.sh"], capture_output=True, text=True)
        _dl_scan.update(t=now, out=rc.stdout)
    return f"download.sh {CATALOG[key]['repo']} " in _dl_scan["out"]


def model_info(key: str) -> dict:
    m = CATALOG[key]
    d = model_dir(key)
    ok = _complete(d)
    have = _dir_bytes(d) if d.exists() else 0
    return {"key": key, "label": m["label"], "installed": ok, "bytes": have, "total": m["bytes"],
            "pct": 100.0 if ok else round(min(99.9, 100.0 * have / m["bytes"]), 1),
            "downloading": (not ok) and downloading(key), "ctx": m["ctx"], "efforts": list(m["efforts"]),
            "family": m.get("family", "harmony"),
            "runtime": VENV_PY.exists()}


def installed() -> list[str]:
    return [k for k in CATALOG if _complete(model_dir(k))]


DOWNLOAD_SH = """#!/bin/bash
# VG local engine: resumable model download (hf download resumes partial files). Usage: download.sh <repo> <dir>
export HF_HUB_DISABLE_XET=1 HF_HUB_DOWNLOAD_TIMEOUT=60
REPO="$1"; DIR="$2"; HF="$HOME/VG/.venv-mlx/bin/hf"
for i in $(seq 1 30); do
  "$HF" download "$REPO" --local-dir "$DIR" && { echo "DONE $(date +%H:%M:%S)"; exit 0; }
  echo "retry $i $(date +%H:%M:%S)"; sleep 10
done
echo "FAILED"; exit 1
"""


def _http_resume(url: str, dest: Path, total: int | None = None) -> None:
    """Download url -> dest via dest.part, resuming a partial file; up to 30 tries (as download.sh does)."""
    part = dest.with_name(dest.name + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    for i in range(30):
        have = part.stat().st_size if part.exists() else 0
        if total and have >= total:
            break
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "VG", **({"Range": f"bytes={have}-"} if have else {})})
            with urllib.request.urlopen(req, timeout=60) as r:
                mode = "ab" if have and r.status == 206 else "wb"
                with open(part, mode) as f:
                    while True:
                        b = r.read(1 << 20)
                        if not b:
                            break
                        f.write(b)
            if not total or part.stat().st_size >= total:
                break
        except Exception as e:  # noqa: BLE001
            log("[local] download retry", i + 1, e)
            time.sleep(10)
    if total and (not part.exists() or part.stat().st_size < total):
        raise RuntimeError("загрузка не завершилась")
    part.replace(dest)


VC_REDIST = "https://aka.ms/vs/17/release/vc_redist.x64.exe"     # Microsoft's official VC++ runtime (msvcp140.dll)


def _llama_ok() -> bool:
    try:
        return subprocess.run([str(VENV_PY), "--version"], capture_output=True, timeout=60, cwd=str(LLAMA_DIR),
                              creationflags=0x08000000).returncode == 0
    except Exception:  # noqa: BLE001
        return False


def _vc_runtime() -> None:
    """llama.cpp's Windows builds need the Visual C++ runtime; a fresh Windows may lack it. One UAC prompt."""
    if Path(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "msvcp140.dll").exists():
        return
    f = BIN / "vc_redist.x64.exe"
    _http_resume(VC_REDIST, f)
    log("[local] installing the VC++ runtime")
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    f"Start-Process -FilePath '{f}' -ArgumentList '/install','/quiet','/norestart' -Verb RunAs -Wait"],
                   timeout=900, creationflags=0x08000000)
    f.unlink(missing_ok=True)


def _llama_unpack(url: str) -> None:
    import shutil
    import zipfile
    z = BIN / "llama.zip"
    z.unlink(missing_ok=True)
    _http_resume(url, z)
    tmp = BIN / "llama.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(z) as zf:
        zf.extractall(tmp)
    exe = next(tmp.rglob("llama-server.exe"))
    shutil.rmtree(LLAMA_DIR, ignore_errors=True)
    exe.parent.replace(LLAMA_DIR)
    shutil.rmtree(tmp, ignore_errors=True)
    z.unlink(missing_ok=True)


def runtime_win() -> None:
    """llama-server -> BIN/llama (the whole release zip: exe + its DLLs). Vulkan build first (any GPU with a driver);
    the VC++ runtime installed if missing; no Vulkan on this PC -> the CPU build."""
    if VENV_PY.exists() and _llama_ok():
        return
    _llama_unpack(LLAMA_URL)
    if _llama_ok():
        return
    _vc_runtime()
    if _llama_ok():
        return
    log("[local] the Vulkan build does not start here — using the CPU build")
    _llama_unpack(LLAMA_URL.replace("-vulkan-x64", "-cpu-x64"))
    if not _llama_ok():
        shutil_rm = __import__("shutil").rmtree
        shutil_rm(LLAMA_DIR, ignore_errors=True)
        raise RuntimeError("llama.cpp не запускается на этом компьютере (нужен Visual C++ Runtime x64)")


def start_download(key: str) -> dict:
    if _complete(model_dir(key)) or downloading(key):
        return model_info(key)
    if IS_WIN:
        g = GGUF[key]

        def fetch_all():
            for f, size in zip(g["files"], g["sizes"]):
                dest = model_dir(key) / Path(f).name
                if not dest.is_file():
                    _http_resume(f"https://huggingface.co/{g['repo']}/resolve/main/{f}", dest, size)
        t = threading.Thread(target=_safe, args=(fetch_all,), daemon=True, name=f"dl-{key}")
        _dl[key] = t
        t.start()
        log("[local] download started", key)
        return model_info(key)
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    sh = MODELS_DIR / "download.sh"
    sh.write_text(DOWNLOAD_SH)
    sh.chmod(0o755)
    with open(MODELS_DIR / "download.log", "ab") as lf:
        subprocess.Popen([str(sh), CATALOG[key]["repo"], str(model_dir(key))], stdout=lf, stderr=lf,
                         start_new_session=True, env=dict(os.environ, PATH=SYS_PATH))
    _dl_scan["t"] = 0.0
    log("[local] download started", key)
    return model_info(key)


# ------------------------------------------------------------------ the server
def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _get(url: str, timeout: float = 2.0) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except Exception:  # noqa: BLE001
        return None


def kill_stale() -> None:
    """A server left by a VG that crashed before mlx_serve noticed (belt and braces)."""
    pid = (read_json(PIDFILE, {}) or {}).get("pid")
    if pid and IS_WIN:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True,
                             creationflags=0x08000000).stdout
        if "llama-server" in out:
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, creationflags=0x08000000)
        PIDFILE.unlink(missing_ok=True)
        return
    if pid:
        try:
            out = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout
            if "mlx_serve.py" in out or "mlx_lm.server" in out:
                os.killpg(pid, signal.SIGTERM)
        except Exception:  # noqa: BLE001
            pass
        PIDFILE.unlink(missing_ok=True)


def status() -> dict:
    with _lock:
        s = {k: v for k, v in _srv.items() if k != "proc"}
    s["url"] = f"http://127.0.0.1:{s['port']}" if s.get("port") else None
    return s


WHERE_FILE = SUP / "llm_where.json"           # {"where": "mac" | "pc"} — run local models here or on the home PC
PC_LLM_PORT = 8791                             # OpenAI-compatible server on the PC (llama.cpp / vLLM), when installed


def where() -> str:
    return (read_json(WHERE_FILE, {}) or {}).get("where", "mac")


def set_where(w: str) -> None:
    write_json(WHERE_FILE, {"where": "pc" if w == "pc" else "mac"})


def pc_url() -> str:
    from . import pc_remote
    return pc_remote.host().rsplit(":", 1)[0] + f":{PC_LLM_PORT}"


def pc_status() -> dict:
    """Is a model server answering on the PC? (nothing is installed there yet — then online=False)"""
    r = _get(pc_url() + "/v1/models", timeout=3)
    models = [m.get("id") for m in (r or {}).get("data") or []]
    return {"online": r is not None, "models": models, "url": pc_url()}


def ensure(key: str, on_state=None) -> str:
    """The server for this model, started if needed (blocks until it answers). Returns its base URL."""
    if where() == "pc":                         # the home PC serves it: nothing to load on this Mac
        st = pc_status()
        if not st["online"]:
            raise RuntimeError("На компе не запущена локальная модель (сервер :8791) — выбери MacBook или запусти её на компе")
        return st["url"]
    if key not in CATALOG:
        raise RuntimeError(f"Нет такой локальной модели: {key}")
    if not VENV_PY.exists():
        raise RuntimeError("Движок локального ИИ не установлен (шестерёнка → Режимы)")
    if not _complete(model_dir(key)):
        raise RuntimeError("Модель ещё не скачана" + (" — идёт загрузка" if downloading(key) else ""))
    with _lock:
        p = _srv.get("proc")
        if _srv["state"] == "ready" and _srv["model"] == key and p and p.poll() is None:
            _srv["last_used"] = time.time()
            return f"http://127.0.0.1:{_srv['port']}"
        if _srv["state"] == "starting" and _srv["model"] == key and p and p.poll() is None:
            port = _srv["port"]
        else:
            # ONE model in memory: another model still busy with a turn -> wait for it, then swap
            t_wait = time.time()
            while _srv.get("users") and _srv["model"] != key and p and p.poll() is None:
                if time.time() - t_wait > LOAD_TIMEOUT:
                    raise RuntimeError(f"Сейчас работает {CATALOG.get(_srv['model'], {}).get('label', 'другая модель')} — дождись, пока она закончит")
                _lock.release()
                try:
                    time.sleep(1.0)
                finally:
                    _lock.acquire()
                p = _srv.get("proc")
            from . import cline_llm
            cline_llm.assert_free("Local AI")      # one heavy model: Cline's Qwen3.6-27B server is not stopped behind its back
            try:                                    # one heavy model: IMG (FLUX) gives its memory back first
                from . import img
                img.release_for_lai()
            except ImportError:
                pass
            try:                                    # an idle VC worker (voice cleaner models) gives its memory back too
                from . import vc
                vc.release_for_heavy("Local AI")
            except Exception:  # noqa: BLE001
                pass
            if p and p.poll() is None:
                _stop_locked()
            kill_stale()
            kill_orphans()
            port = _free_port()
            MODELS_DIR.mkdir(parents=True, exist_ok=True)
            lf = open(MODELS_DIR / "server.log", "ab")
            if IS_WIN:
                args = [str(VENV_PY), "-m", str(gguf_path(key)), "--host", "127.0.0.1", "--port", str(port),
                        "--jinja", "-c", str(CATALOG[key]["ctx"]), "--no-webui"]
                p = subprocess.Popen(args, stdout=lf, stderr=lf, cwd=str(LLAMA_DIR), creationflags=0x08000000)
            else:
                args = [str(VENV_PY), str(ROOT / "app" / "mlx_serve.py"), str(os.getpid()), "--model", str(model_dir(key)),
                        "--host", "127.0.0.1", "--port", str(port), "--max-tokens", "8192",
                        *CATALOG[key].get("server_args", ())]
                p = subprocess.Popen(args, stdout=lf, stderr=lf, start_new_session=True,
                                     env=dict(os.environ, PATH=SYS_PATH, HF_HUB_OFFLINE="1"))
            write_json(PIDFILE, {"pid": p.pid, "port": port, "model": key})
            _srv.update(state="starting", model=key, port=port, proc=p, started=time.time(), ready_at=None,
                        load_s=None, error=None, last_used=time.time())
            log("[local] server starting", key, "port", port, "pid", p.pid)
    if on_state:
        on_state("starting")
    t0 = _srv["started"]
    while time.time() - t0 < LOAD_TIMEOUT:
        if _srv.get("proc") is not p:              # another model was picked meanwhile: this load is void,
            raise RuntimeError("загрузка отменена — выбрана другая модель")   # and the new server's state is not ours
        if p.poll() is not None:
            with _lock:
                if _srv.get("proc") is p:
                    _srv.update(state="error", error="сервер модели упал при запуске (см. models/server.log)", proc=None)
            raise RuntimeError("сервер модели упал при запуске (см. models/server.log)")
        if _get(f"http://127.0.0.1:{port}/health") and _warm(port, LOAD_TIMEOUT - (time.time() - t0)):
            with _lock:
                if _srv["state"] == "starting" and _srv.get("proc") is p:
                    _srv.update(state="ready", ready_at=time.time(), load_s=round(time.time() - t0, 1),
                                last_used=time.time())
                    log("[local] server ready in", _srv["load_s"], "s")
            _ensure_reaper()
            return f"http://127.0.0.1:{port}"
        time.sleep(0.5)
    with _lock:
        if _srv.get("proc") is p:
            _stop_locked()
    raise RuntimeError("Модель не загрузилась за 5 минут")


def _warm(port: int, timeout: float) -> bool:
    """mlx_lm.server loads weights lazily on the first request: one 1-token completion makes "ready" mean loaded."""
    body = json.dumps({"model": "default_model", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 1}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=max(5.0, timeout)) as r:
            r.read()
        return True
    except Exception as e:  # noqa: BLE001
        log("[local] warm-up failed:", e)
        return False


def touch() -> None:
    with _lock:
        _srv["last_used"] = time.time()


class use:
    """`with local_llm.use():` while a turn talks to the server (keeps the idle reaper away)."""
    def __enter__(self):
        with _lock:
            _srv["users"] += 1
            _srv["last_used"] = time.time()

    def __exit__(self, *a):
        with _lock:
            _srv["users"] = max(0, _srv["users"] - 1)
            _srv["last_used"] = time.time()


def _stop_locked() -> None:
    p = _srv.get("proc")
    if p and p.poll() is None and IS_WIN:          # llama-server has no children: terminate it, wait for the memory
        p.terminate()
        try:
            p.wait(15)
        except subprocess.TimeoutExpired:
            p.kill()
    elif p and p.poll() is None:
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except Exception:  # noqa: BLE001
            p.terminate()
        try:
            p.wait(15)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except Exception:  # noqa: BLE001
                p.kill()
    PIDFILE.unlink(missing_ok=True)
    if _srv["state"] != "stopped":
        log("[local] server stopped")
    _srv.update(state="stopped", proc=None, port=None, ready_at=None)


def stop() -> None:
    with _lock:
        _stop_locked()
        kill_orphans()


def kill_orphans(keep: int | None = None) -> int:
    """Any other model server started by THIS VG (mlx_serve.py <our pid>): one model in memory, no strays."""
    if IS_WIN:                                     # one Popen at a time on Windows; a crashed VG's is kill_stale()'s
        return 0
    try:
        out = subprocess.run(["pgrep", "-f", f"mlx_serve.py {os.getpid()} "], capture_output=True, text=True).stdout
    except Exception:  # noqa: BLE001
        return 0
    n = 0
    for pid in (int(x) for x in out.split() if x.isdigit()):
        if pid == keep:
            continue
        try:
            os.killpg(pid, signal.SIGTERM)
        except Exception:  # noqa: BLE001
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception:  # noqa: BLE001
                continue
        n += 1
        log("[local] stray model server stopped, pid", pid)
    if n:                                           # its memory must be free before another model loads
        t = time.time()
        while time.time() - t < 15 and subprocess.run(["pgrep", "-f", f"mlx_serve.py {os.getpid()} "],
                                                      capture_output=True, text=True).stdout.strip():
            time.sleep(0.3)
    return n


def _ensure_reaper() -> None:
    global _reaper
    if _reaper and _reaper.is_alive():
        return

    def loop():
        while True:
            time.sleep(5)
            with _lock:
                if _srv["state"] == "stopped":
                    return
                p = _srv.get("proc")
                if p and p.poll() is not None:
                    _srv.update(state="stopped", proc=None, port=None)
                    return
                if _srv["users"] == 0 and _srv["state"] == "ready" and time.time() - _srv["last_used"] > IDLE_S:
                    log("[local] idle", int(IDLE_S), "s — unloading the model")
                    _stop_locked()
                    return
    _reaper = threading.Thread(target=loop, name="local-reaper", daemon=True)
    _reaper.start()


def warm(key: str) -> None:
    """Start loading in the background (user picked the local engine). The idle timer applies as usual."""
    threading.Thread(target=lambda: _safe(ensure, key), daemon=True).start()


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception as e:  # noqa: BLE001
        log("[local]", e)


def shutdown() -> None:
    stop()


def rss_mb(pid: int | None = None) -> float:
    """Resident memory of the server tree (MB): mlx_serve + mlx_lm.server."""
    pid = pid or (_srv.get("proc").pid if _srv.get("proc") else None)
    if not pid or IS_WIN:
        return 0.0
    pids = [str(pid)] + subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout.split()
    out = subprocess.run(["ps", "-o", "rss=", "-p", ",".join(pids)], capture_output=True, text=True).stdout
    return round(sum(int(x) for x in out.split() if x.isdigit()) / 1024, 1)
