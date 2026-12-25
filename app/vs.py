"""VS — VoiceSwap: voice translation with the original voice. Heavy work runs in ~/VoiceSwap's venv."""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import threading
import time
import uuid
from pathlib import Path

from flask import Blueprint, jsonify, request

from .common import BIN, IS_WIN, LOG, ROOT, STORES, SUP, SYS_PATH, open_path, read_json, reveal, venv_py, write_json

VS_ROOT = Path.home() / "VoiceSwap"          # engine: pipeline code, models, venv (not duplicated)
VS_PY = str(VS_ROOT / ".venv" / "bin" / "python")
if IS_WIN:      # Windows + NVIDIA (2026-12-06): VG ships the pipeline (engines/vs), the venv + models live in SUP
    VS_ROOT = SUP / "VoiceSwap"
    VS_PY = str(venv_py(VS_ROOT / ".venv"))
    VS_WIN = ROOT / "engines" / "vs" / "vs_win.py"
    VS_MODELS = VS_ROOT / "models"


def win_env() -> dict:
    return dict(os.environ, PATH=SYS_PATH + os.pathsep + os.environ.get("PATH", ""), PYTHONIOENCODING="utf-8",
                VG_LLAMA=str(BIN / "llama" / "llama-server.exe"), VG_VS_MODELS=str(VS_MODELS),
                HF_HOME=str(SUP / "models" / "hf"), TORCH_HOME=str(SUP / "models" / "torch"))
WORK = SUP / "vs"
JOBS_DIR = WORK / "jobs"
UPLOADS = WORK / "uploads"                   # temp copies of files dropped without a path; deleted after the job
SETTINGS = SUP / "vs_settings.json"
OUT_DIR = Path.home() / "Downloads" / "VoiceSwap"
for d in (WORK, JOBS_DIR, UPLOADS, OUT_DIR):
    d.mkdir(parents=True, exist_ok=True)

STAGES = [
    ("prepare", "Подготовка", 0.02),
    ("separate", "Отделяю голос от фона", 0.10),
    ("asr", "Распознаю речь", 0.08),
    ("translate", "Перевожу", 0.14),
    ("voices", "Запоминаю голос", 0.04),
    ("tts", "Озвучиваю", 0.57),
    ("mix", "Свожу", 0.05),
]
WEIGHT = {k: w for k, _, w in STAGES}
ORDER = [k for k, _, _ in STAGES]
LABEL = {k: l for k, l, _ in STAGES}
MEDIA_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".mp3", ".wav", ".m4a", ".aac", ".flac",
             ".ogg", ".opus", ".aif", ".aiff", ".wma", ".mts", ".mxf"}

HIST = STORES["vs"]
LOCK = threading.Lock()
JOBS: dict[str, dict] = {}
QUEUE: list[str] = []                 # this Mac
PC_QUEUE: list[str] = []              # the home PC: own lane, a busy PC never holds up the Mac
WAKE = threading.Event()
PC_WAKE = threading.Event()
PROCS: dict[str, subprocess.Popen] = {}
CURRENT: dict = {"mac": None, "pc": None}
MOVE: set[str] = set()                # running on the PC lane but still waiting there -> back to the Mac

bp = Blueprint("vs", __name__)


def settings() -> dict:
    s = {"direction": "auto", "keep_background": True, "multi_speaker": True, "save_voice": False,
         "out_mode": "beside", "where": "mac", "v": 0}    # where: "pc" = the heavy middle runs on the home PC (pipeline.remote_core)
    s.update(read_json(SETTINGS, {}))
    if s["v"] < 2:                      # 2026-12-25: next to the source by default; the old default was saved with any setting
        s.update(out_mode="beside", v=2)
    return s


def public(job: dict) -> dict:
    return {k: v for k, v in job.items() if not k.startswith("_")}


def overall(stage: str, p: float) -> float:
    if stage == "done":
        return 1.0
    if stage not in WEIGHT:
        return 0.0
    i = ORDER.index(stage)
    return sum(WEIGHT[k] for k in ORDER[:i]) + WEIGHT[stage] * max(0.0, min(1.0, p))


def models_ready() -> dict:
    if IS_WIN:
        ok = Path(VS_PY).exists() and (VS_MODELS / ".models-ok").exists()
        return {"tts": ok, "mt": ok, "ok": ok}
    m = VS_ROOT / "models"
    tts = (m / "Qwen3-TTS-12Hz-1.7B-Base-8bit" / ".done").exists()
    mt = (m / "translategemma-12b-it-4bit" / ".done").exists() or (m / "translategemma-4b-it-4bit" / ".done").exists()
    return {"tts": tts, "mt": mt, "ok": tts and mt}


def _drop_upload(job: dict) -> None:
    if str(Path(job["input"]).parent) == str(UPLOADS):
        Path(job["input"]).unlink(missing_ok=True)


def run_job(jid: str) -> None:
    job = JOBS[jid]
    work = JOBS_DIR / jid
    work.mkdir(parents=True, exist_ok=True)
    s = job["_opts"]
    out_dir = OUT_DIR
    if s.get("out_mode") == "beside":
        parent = Path(job["input"]).parent
        if os.access(parent, os.W_OK) and not str(parent).startswith(str(UPLOADS)):
            out_dir = parent
    spec = {"input": job["input"], "work": str(work), "out_dir": str(out_dir),
            "direction": s.get("direction", "auto"), "keep_background": s.get("keep_background", True),
            "max_speakers": 3 if s.get("multi_speaker", True) else 1, "save_voice": s.get("save_voice", False),
            "where": s.get("where", "mac")}
    (work / "job.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    job.update(state="running", started=time.time(), stage="prepare", label=LABEL["prepare"], progress=0.0)
    env = dict(os.environ, PYTHONUNBUFFERED="1", TOKENIZERS_PARALLELISM="false", HF_HUB_DISABLE_TELEMETRY="1")
    with open(LOG, "a", encoding="utf-8") as logf:
        logf.write(f"\n=== VS job {jid} {time.strftime('%Y-%m-%d %H:%M:%S')} {job['input']}\n")
        logf.flush()
        if IS_WIN:
            p = subprocess.Popen([VS_PY, str(VS_WIN), str(work / "job.json")], cwd=str(VS_WIN.parent),
                                 stdout=subprocess.PIPE, stderr=logf, text=True, encoding="utf-8", errors="replace",
                                 env=dict(win_env(), **{k: v for k, v in env.items() if k.startswith(("PYTHON", "TOK", "HF_HUB"))}),
                                 bufsize=1, creationflags=0x08000000)
        else:
            p = subprocess.Popen([VS_PY, "-m", "app.pipeline", str(work / "job.json")], cwd=str(VS_ROOT),
                                 stdout=subprocess.PIPE, stderr=logf, text=True, env=env, bufsize=1,
                                 start_new_session=True)
        PROCS[jid] = p
        result, err = None, None
        for line in p.stdout:  # type: ignore[union-attr]
            line = line.strip()
            if not line.startswith("{"):
                logf.write(line + "\n")
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            st = ev.get("stage")
            if st == "error":
                err = ev.get("msg") or "Ошибка"
                continue
            if st == "done":
                result = ev.get("result")
                continue
            with LOCK:
                job["stage"] = st
                job["label"] = LABEL.get(st, st)
                job["msg"] = ev.get("msg", "")
                job["progress"] = round(overall(st, ev.get("progress", 0)), 4)
                if "pc_job" in ev:
                    job["pc_job"] = ev["pc_job"]
                if "waiting" in ev:
                    job["waiting"] = bool(ev["waiting"])
                if "src" in ev:
                    job["src"], job["dst"] = ev["src"], ev["dst"]
                if "duration" in ev:
                    job["duration"] = ev["duration"]
        p.wait()
        PROCS.pop(jid, None)
    with LOCK:
        if jid in MOVE:                                   # pulled back from a waiting PC: first in line on the Mac
            MOVE.discard(jid)
            job.update(state="queued", stage="queued", label="В очереди", msg="", progress=0.0, waiting=False,
                       pc_job=None)
            job["_opts"]["where"] = "mac"
            QUEUE.insert(0, jid)
            WAKE.set()
            shutil.rmtree(work, ignore_errors=True)
            return
        if job.get("state") == "cancelled":
            pass
        elif result:
            job.update(state="done", progress=1.0, stage="done", label="Готово", result=result, finished=time.time())
            HIST.add({"id": jid, "input": job["input"], "name": job["name"], "output": result["output"],
                      "srt": result.get("srt"), "src": result["src"], "dst": result["dst"],
                      "duration": result["duration"], "elapsed": result["elapsed"],
                      "speakers": result.get("speakers", 1), "time": time.time(), "ts": time.time()})
        else:
            job.update(state="error", error=err or f"Процесс завершился с кодом {p.returncode}", finished=time.time())
    shutil.rmtree(work, ignore_errors=True)
    _drop_upload(job)


def worker(lane: str = "mac") -> None:
    q, wake = (QUEUE, WAKE) if lane == "mac" else (PC_QUEUE, PC_WAKE)
    while True:
        wake.wait()
        while True:
            with LOCK:
                jid = q.pop(0) if q else None
                if jid is None:
                    wake.clear()
                    break
                CURRENT[lane] = jid
            try:
                if JOBS.get(jid, {}).get("state") == "queued":
                    run_job(jid)
            except Exception as e:  # pragma: no cover
                JOBS[jid].update(state="error", error=str(e))
                _drop_upload(JOBS[jid])
            finally:
                with LOCK:
                    CURRENT[lane] = None


def _lane(opts: dict) -> str:
    return "pc" if opts.get("where") == "pc" else "mac"


def enqueue(path: str, opts: dict) -> dict:
    p = Path(path).expanduser()
    if not p.exists():
        raise FileNotFoundError(path)
    jid = uuid.uuid4().hex[:10]
    job = {"id": jid, "input": str(p), "name": p.name, "state": "queued", "progress": 0.0, "stage": "queued",
           "label": "В очереди", "msg": "", "created": time.time(), "_opts": dict(opts)}
    with LOCK:
        JOBS[jid] = job
        (PC_QUEUE if _lane(opts) == "pc" else QUEUE).append(jid)
    (PC_WAKE if _lane(opts) == "pc" else WAKE).set()
    return public(job)


def _kill(jid: str) -> None:
    p = PROCS.get(jid)
    if p and IS_WIN:                                     # the pipeline + its demucs / llama-server children
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, creationflags=0x08000000)
    elif p:
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except Exception:
            p.terminate()


def queue_items() -> list[dict]:
    """Jobs panel (app/jobs.py): both lanes in order, then the finished ones still listed in VS."""
    with LOCK:
        out = []
        for lane, q in (("mac", QUEUE), ("pc", PC_QUEUE)):
            ids = ([CURRENT[lane]] if CURRENT[lane] else []) + list(q)
            for pos, jid in enumerate(ids):
                j = JOBS.get(jid)
                if j and j["state"] in ("queued", "running"):
                    out.append(_qitem(j, lane, pos))
        for j in sorted(JOBS.values(), key=lambda j: j.get("finished") or j["created"], reverse=True):
            if j["state"] in ("done", "error", "cancelled"):
                out.append(_qitem(j, _lane(j["_opts"]), None))
        return out


def _qitem(j: dict, lane: str, pos) -> dict:
    st = j["state"]
    state = st if st != "running" else ("waiting" if j.get("waiting") else "running")
    text = j.get("error") if st == "error" else (j.get("msg") or j.get("label") or "")
    return {"mode": "vs", "id": j["id"], "title": j["name"], "kind": "VoiceSwap", "where": lane, "state": state,
            "status_text": text, "progress": j.get("progress", 0.0), "created": j["created"], "ended": j.get("finished"),
            "pos": pos, "can_where": state in ("queued", "waiting"), "can_move": state == "queued",
            "can_cancel": state in ("queued", "waiting", "running"), "output": (j.get("result") or {}).get("output")}


def queue_action(jid: str, action: str, where: str | None = None) -> str:
    with LOCK:
        j = JOBS.get(jid)
        if not j:
            return "задачи уже нет"
        if action == "cancel":
            if j["state"] in ("queued", "running"):
                was = j["state"]
                j["state"] = "cancelled"
                j["finished"] = time.time()
                for q in (QUEUE, PC_QUEUE):
                    if jid in q:
                        q.remove(jid)
                if was == "running":
                    if j.get("pc_job"):
                        _pc_cancel(j["pc_job"])
                    _kill(jid)
                else:
                    _drop_upload(j)
                return ""
            return "уже не идёт"
        for q in (QUEUE, PC_QUEUE):
            if jid in q:
                if action in ("up", "down"):
                    i = q.index(jid)
                    k = i - 1 if action == "up" else i + 1
                    if 0 <= k < len(q):
                        q[i], q[k] = q[k], q[i]
                    return ""
                if action == "where" and where in ("mac", "pc"):
                    tgt = QUEUE if where == "mac" else PC_QUEUE
                    if tgt is not q:
                        q.remove(jid)
                        tgt.insert(0, jid) if where == "mac" else tgt.append(jid)
                        j["_opts"]["where"] = where
                        (WAKE if where == "mac" else PC_WAKE).set()
                    return ""
        if action == "where" and where == "mac" and jid == CURRENT["pc"]:
            if not j.get("waiting"):
                return "уже считается на компе"
            MOVE.add(jid)                                 # run_job requeues it on the Mac when the process ends
            if j.get("pc_job"):
                _pc_cancel(j["pc_job"])
            _kill(jid)
            return ""
    return "эту задачу уже не переставить"


def _pc_cancel(pc_job: str) -> None:
    from . import pc_remote
    try:
        pc_remote.cancel(pc_job)
    except Exception:  # noqa: BLE001
        pass


def start() -> None:
    threading.Thread(target=worker, args=("mac",), name="vs-worker", daemon=True).start()
    threading.Thread(target=worker, args=("pc",), name="vs-pc-worker", daemon=True).start()
    for d in JOBS_DIR.iterdir():
        if d.is_dir() and time.time() - d.stat().st_mtime > 86400:
            shutil.rmtree(d, ignore_errors=True)


def busy() -> bool:
    return any(j.get("state") in ("queued", "running") for j in JOBS.values())


def history_items() -> list[dict]:
    items = HIST.all()
    for e in items:
        e["exists"] = Path(e.get("output", "")).exists()
    return items


def shutdown_all() -> None:
    for jid in list(PROCS):
        try:
            _kill(jid)
        except Exception:
            pass


@bp.get("/api/state")
def state():
    with LOCK:
        jobs = [public(j) for j in sorted(JOBS.values(), key=lambda j: j["created"])]
    from . import pc_remote
    return jsonify(jobs=jobs, settings=settings(), models=models_ready(), out_dir=str(OUT_DIR), pc=pc_remote.health())


@bp.post("/api/settings")
def set_settings():
    s = settings()
    s.update({k: v for k, v in (request.json or {}).items() if k in s})
    write_json(SETTINGS, s)
    return jsonify(settings=s)


@bp.post("/api/jobs")
def add_jobs():
    data = request.json or {}
    opts = settings()
    opts.update(data.get("opts") or {})
    added, bad = [], []
    for path in data.get("paths", []):
        if Path(path).suffix.lower() not in MEDIA_EXT:
            bad.append(Path(path).name)
            continue
        try:
            added.append(enqueue(path, opts))
        except Exception:
            bad.append(Path(path).name)
    return jsonify(added=added, bad=bad)


@bp.post("/api/upload")
def upload():
    opts = settings()
    added = []
    for f in request.files.getlist("file"):
        name = Path(f.filename or "file").name
        dst = UPLOADS / f"{uuid.uuid4().hex[:6]}_{name}"
        f.save(dst)
        job = enqueue(str(dst), opts)
        JOBS[job["id"]]["name"] = name
        job["name"] = name
        added.append(job)
    return jsonify(added=added)


@bp.post("/api/jobs/<jid>/cancel")
def cancel(jid):
    if jid not in JOBS:
        return jsonify(ok=False), 404
    queue_action(jid, "cancel")                           # also stops the PC job when it runs there
    return jsonify(ok=True)


@bp.post("/api/jobs/<jid>/dismiss")
def dismiss(jid):
    with LOCK:
        job = JOBS.get(jid)
        if job and job["state"] in ("done", "error", "cancelled"):
            JOBS.pop(jid, None)
    return jsonify(ok=True)


@bp.post("/api/reveal")
def api_reveal():
    reveal((request.json or {}).get("path"), OUT_DIR)
    return jsonify(ok=True)


@bp.post("/api/open")
def open_file():
    path = (request.json or {}).get("path")
    if path and Path(path).exists():
        open_path(path)
    return jsonify(ok=True)
