"""GM engine: GigaAM v3 transcription worker. Runs inside ~/GigaAM/.venv (torch), started lazily by VG.

Each finished job lives in <data>/<id>/ : meta.json, transcript.txt, transcript.srt (text only, no audio).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import uuid
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path

GIGA_ROOT = Path.home() / "GigaAM"
sys.path.insert(0, str(GIGA_ROOT))

from flask import Flask, jsonify, request  # noqa: E402

import transcribe as giga  # noqa: E402

MOSCOW = timezone(timedelta(hours=3))      # not ZoneInfo: Windows has no tz database, the worker died on import (2026-12-23)
app = Flask(__name__)
DATA: Path = Path()
_lock = threading.Lock()
S = {"model": None, "device": None, "ready": False, "loading": True, "error": None}
_jobs: dict[str, dict] = {}
_current: str | None = None


def _now() -> datetime:
    return datetime.now(MOSCOW)


def _load_model() -> None:
    try:
        giga.ensure_weights()
        model, device, _fp16 = giga.load_asr_model()
        with _lock:
            S.update(model=model, device=device, ready=True, loading=False, error=None)
        print("[gm] model ready on", device, flush=True)
    except Exception as exc:  # noqa: BLE001
        with _lock:
            S.update(ready=False, loading=False, error=str(exc))
        print("[gm] model error:", exc, flush=True)


def _pub(job: dict) -> dict:
    keys = ("id", "file_name", "source_path", "status", "progress", "chunks_done", "chunks_total", "elapsed",
            "eta", "error", "duration", "created_at", "device")
    out = {k: job.get(k) for k in keys}
    out["text"] = job.get("text") if job["status"] == "done" else None
    return out


def _short(src: Path, model, device, out_txt: Path, out_srt: Path) -> dict | None:
    """A dictated phrase is already a 16 kHz mono WAV: straight into the model. The long-form path starts ffmpeg four
    more times, about a second each on a Windows PC with an antivirus (2026-12-23: 6 s -> 1.3 s). None = not such a file."""
    try:
        with wave.open(str(src), "rb") as w:
            if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, giga.SAMPLE_RATE):
                return None
            dur = w.getnframes() / giga.SAMPLE_RATE
        if not 0 < dur <= giga.MAX_CHUNK_SEC:
            return None
        t0 = time.time()
        res = model.transcribe(str(src), word_timestamps=True)
        words = [giga.WordStamp(text=x.text, start=float(x.start), end=float(x.end)) for x in getattr(res, "words", None) or []]
        seg = [giga.Segment(start=0.0, end=dur, text=(res.text or "").strip(), words=words)]
        giga.write_txt(seg, out_txt)
        giga.write_srt(seg, out_srt)
        return {"text": giga.render_txt(seg), "duration": dur, "elapsed": time.time() - t0, "device": device}
    except Exception as exc:  # noqa: BLE001  (anything odd: the usual path)
        print("[gm] short path:", exc, flush=True)
        return None


def _run(job_id: str, src: Path) -> None:
    with _lock:
        model, device = S["model"], S["device"]
    jd = DATA / job_id
    jd.mkdir(parents=True, exist_ok=True)
    out_txt, out_srt = jd / "transcript.txt", jd / "transcript.srt"

    def on_progress(info: dict) -> None:
        with _lock:
            job = _jobs[job_id]
            for k in ("progress", "chunks_done", "chunks_total", "elapsed"):
                job[k] = info.get(k, 0)
            job["eta"] = info.get("eta")
            if info.get("duration") is not None:
                job["duration"] = info["duration"]

    base = {"id": job_id, "file_name": src.name, "source_path": str(src), "created_at": _now().isoformat(),
            "ts": time.time()}
    try:
        res = _short(src, model, device, out_txt, out_srt) or giga.transcribe_file(
            src, model=model, device=device, out_txt=out_txt, out_srt=out_srt, progress_cb=on_progress)
        meta = {**base, "duration": res["duration"], "elapsed": res["elapsed"], "device": res["device"],
                "status": "done", "chars": len(res["text"] or "")}
        (jd / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        with _lock:
            _jobs[job_id].update(status="done", progress=100, elapsed=res["elapsed"], eta=0,
                                 duration=res["duration"], text=res["text"], device=res["device"], error=None)
    except Exception as exc:  # noqa: BLE001
        with _lock:
            job = _jobs[job_id]
            job.update(status="error", error=str(exc), eta=0)
        meta = {**base, "duration": _jobs[job_id].get("duration"), "status": "error", "error": str(exc)}
        (jd / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")


@app.get("/api/state")
def state():
    with _lock:
        job = _jobs.get(_current) if _current else None
        return jsonify(model_ready=S["ready"], model_loading=S["loading"], model_error=S["error"],
                       device=S["device"], job=_pub(job) if job else None)


@app.post("/api/transcribe")
def start():
    global _current
    path = (request.get_json(silent=True) or {}).get("path")
    if not path:
        return jsonify(ok=False, error="Не указан путь к файлу"), 400
    src = Path(path).expanduser()
    if not src.is_file():
        return jsonify(ok=False, error=f"Файл не найден: {path}"), 400
    with _lock:
        if not S["ready"]:
            return jsonify(ok=False, error=S["error"] or "Модель ещё загружается"), 409
        if _current and _jobs.get(_current, {}).get("status") == "running":
            return jsonify(ok=False, error="Уже идёт расшифровка"), 409
        job_id = _now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        _jobs[job_id] = {"id": job_id, "file_name": src.name, "source_path": str(src.resolve()), "status": "running",
                         "progress": 0, "chunks_done": 0, "chunks_total": 0, "elapsed": 0, "eta": None,
                         "error": None, "duration": None, "created_at": _now().isoformat(), "text": None}
        _current = job_id
    threading.Thread(target=_run, args=(job_id, src.resolve()), daemon=True).start()
    return jsonify(ok=True, job_id=job_id)


@app.get("/api/job/<job_id>")
def job(job_id):
    with _lock:
        j = _jobs.get(job_id)
        if j:
            return jsonify(ok=True, job=_pub(j))
    return jsonify(ok=False, error="Запись не найдена"), 404


def _watch_parent(ppid: int) -> None:
    while True:
        if os.getppid() != ppid:
            os._exit(0)
        time.sleep(2)


def main() -> None:
    global DATA
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--data", required=True)
    a = ap.parse_args()
    DATA = Path(a.data)
    DATA.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=_watch_parent, args=(os.getppid(),), daemon=True).start()
    threading.Thread(target=_load_model, daemon=True).start()
    import logging
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    from werkzeug.serving import make_server
    make_server("127.0.0.1", a.port, app, threaded=True).serve_forever()


if __name__ == "__main__":
    main()
