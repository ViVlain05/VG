"""GM — GigaAM transcription. The model runs in a separate worker (GigaAM venv), started on first use."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import requests
from flask import Blueprint, jsonify, request, send_file

from .common import LOG, RETENTION, ROOT, SUP, SYS_PATH, log

GIGA_ROOT = Path.home() / "GigaAM"
GIGA_BIN = GIGA_ROOT / ".venv" / ("Scripts" if os.name == "nt" else "bin")
GIGA_PY = str(GIGA_BIN / ("python.exe" if os.name == "nt" else "python"))
WORKER = ROOT / "engines" / "gm_worker.py"
DATA = SUP / "gm"
DATA.mkdir(parents=True, exist_ok=True)

bp = Blueprint("gm", __name__)
_lock = threading.Lock()
_proc: subprocess.Popen | None = None
_port: int | None = None
_started_at = 0.0
_crashes = 0                 # starts in a row that ended by themselves within a minute


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def ensure_worker() -> int:
    global _proc, _port, _started_at, _crashes
    with _lock:
        if _proc is not None and _proc.poll() is None and _port:
            return _port
        if _proc is not None:
            _crashes = _crashes + 1 if time.time() - _started_at < 60 else 0
            log("[gm] worker is gone, code", _proc.returncode)
        _port = _free_port()
        env = dict(os.environ, PYTHONUNBUFFERED="1", PATH=os.pathsep.join([str(GIGA_BIN), SYS_PATH]))
        logf = open(LOG, "a", encoding="utf-8")
        _proc = subprocess.Popen([GIGA_PY, str(WORKER), "--port", str(_port), "--data", str(DATA)],
                                 cwd=str(GIGA_ROOT), stdout=logf, stderr=subprocess.STDOUT, env=env,
                                 creationflags=0x08000000 if os.name == "nt" else 0)   # no console window on Windows
        _started_at = time.time()
        log("[gm] worker started pid", _proc.pid, "port", _port)
        return _port


def crashes(reset: bool = False) -> int:
    global _crashes
    if reset:
        _crashes = 0
    return _crashes


def alive() -> bool:
    return _proc is not None and _proc.poll() is None


def _call(method: str, path: str, **kw):
    port = ensure_worker()
    return requests.request(method, f"http://127.0.0.1:{port}{path}", timeout=kw.pop("timeout", 10), **kw)


def shutdown() -> None:
    if alive():
        try:
            _proc.terminate()  # type: ignore[union-attr]
            _proc.wait(timeout=5)  # type: ignore[union-attr]
        except Exception:
            try:
                _proc.kill()  # type: ignore[union-attr]
            except Exception:
                pass


def busy() -> bool:
    if not alive():
        return False
    try:
        job = requests.get(f"http://127.0.0.1:{_port}/api/state", timeout=0.6).json().get("job")
        return bool(job and job.get("status") == "running")
    except Exception:
        return False


# ---------------------------------------------------------------- history (one folder per transcript)
def _meta(d: Path) -> dict | None:
    try:
        return json.loads((d / "meta.json").read_text(encoding="utf-8"))
    except Exception:
        return None


def history_items() -> list[dict]:
    items = []
    for d in DATA.iterdir():
        if d.is_dir():
            m = _meta(d)
            if m:
                m.setdefault("id", d.name)
                m["source_exists"] = bool(m.get("source_path")) and Path(m["source_path"]).exists()
                items.append(m)
    items.sort(key=lambda m: m.get("ts", 0), reverse=True)
    return items


def remove(entry_id: str) -> None:
    d = DATA / entry_id
    if d.parent == DATA and (d / "meta.json").exists():
        shutil.rmtree(d, ignore_errors=True)


def clear() -> None:
    for m in history_items():
        remove(m["id"])


def prune(now: float) -> None:
    cutoff = now - RETENTION["gm"]
    for m in history_items():
        if m.get("ts", 0) < cutoff:
            remove(m["id"])
    for d in DATA.iterdir():  # leftovers of jobs that never finished
        if d.is_dir() and not (d / "meta.json").exists() and now - d.stat().st_mtime > 2 * 86400:
            shutil.rmtree(d, ignore_errors=True)


def stored_job(job_id: str) -> dict | None:
    d = DATA / job_id
    m = _meta(d) if d.parent == DATA else None
    if not m:
        return None
    txt = d / "transcript.txt"
    m["text"] = txt.read_text(encoding="utf-8") if txt.exists() else ""
    m["has_srt"] = (d / "transcript.srt").exists()
    return m


def transcript_file(job_id: str, fmt: str) -> Path | None:
    d = DATA / job_id
    p = d / ("transcript.srt" if fmt == "srt" else "transcript.txt")
    return p if d.parent == DATA and p.exists() else None


def _own_file(src: Path) -> bool:
    """Not one of VG's own copies (a dropped screenshot, a cache) and not a folder we can't write to."""
    s = str(src)
    return src.is_file() and not s.startswith(str(SUP)) and not any(m in s for m in ("/TemporaryItems/", "/var/folders/")) \
        and os.access(src.parent, os.W_OK)


def _free(p: Path) -> Path:
    n, q = 2, p
    while q.exists():
        q = p.with_name(f"{p.stem} ({n}){p.suffix}")
        n += 1
    return q


def save_beside(job_id: str) -> list[str]:
    """transcript.txt / .srt -> «<name>.txt» and «<name>.srt» next to the source (Dima, 2026-12-25)."""
    m = stored_job(job_id) or {}
    src = Path(m.get("source_path") or "")
    if m.get("status") == "error" or not m.get("source_path") or not _own_file(src):
        return []
    out = []
    for fmt in ("txt", "srt"):
        t = transcript_file(job_id, fmt)
        if t:
            dst = _free(src.with_name(f"{src.stem}.{fmt}"))
            shutil.copyfile(t, dst)
            out.append(str(dst))
    return out


_beside: dict[str, list[str]] = {}


def _watch(job_id: str) -> None:
    while alive() and not (DATA / job_id / "meta.json").exists():
        time.sleep(0.5)
    try:
        _beside[job_id] = save_beside(job_id)
    except OSError as e:
        log("[gm] beside:", e)


# ---------------------------------------------------------------- routes
@bp.get("/api/state")
def state():
    try:
        d = _call("GET", "/api/state", timeout=3).json()
        if d.get("job"):
            d["job"]["beside"] = _beside.get(d["job"].get("id"), [])
        return jsonify(d)
    except Exception:
        if _proc is not None and _proc.poll() is not None and time.time() - _started_at > 3:
            return jsonify(model_ready=False, model_loading=False, job=None,
                           model_error="Движок GigaAM не запустился, подробности в ~/Library/Logs/VG.log")
        return jsonify(model_ready=False, model_loading=True, model_error=None, job=None)


@bp.post("/api/transcribe")
def transcribe():
    try:
        r = _call("POST", "/api/transcribe", json=request.get_json(silent=True) or {})
        d = r.json()
        if d.get("ok") and d.get("job_id"):
            threading.Thread(target=_watch, args=(d["job_id"],), daemon=True, name="gm-beside").start()
        return jsonify(d), r.status_code
    except Exception:
        return jsonify(ok=False, error="Модель ещё загружается"), 409


@bp.get("/api/job/<job_id>")
def job(job_id):
    m = stored_job(job_id)
    if m:
        return jsonify(ok=True, job=m)
    try:
        r = _call("GET", f"/api/job/{job_id}", timeout=3)
        return jsonify(r.json()), r.status_code
    except Exception:
        return jsonify(ok=False, error="Запись не найдена"), 404


@bp.get("/api/job/<job_id>/download")
def download(job_id):
    fmt = (request.args.get("format") or "txt").lower()
    p = transcript_file(job_id, fmt)
    if not p:
        return jsonify(ok=False, error="Файл ещё не готов"), 404
    name = Path((stored_job(job_id) or {}).get("file_name") or job_id).stem
    return send_file(p, as_attachment=True, download_name=f"{name}.{fmt}", mimetype="text/plain; charset=utf-8")
