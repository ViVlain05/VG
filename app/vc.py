"""VC mode (Voice Cleaner, HIV-17): drop audio / video files -> clean voice, "podcast ready".

* The heavy lifting is in a worker process (app/vc_worker.py under ~/VG/.venv-vc: DeepFilterNet3 + Mel-RoFormer de-reverb +
  a DSP chain, see vc_engine.py). It starts on demand (analysis of a dropped file needs no model), loads the models for the
  first preview / run and exits after 10 min idle or when VG quits.
* Presets: «Подкаст» = per-file automatic settings from the analysis; «Пользовательский» = the sliders (0..100 %) for all files.
* Queue with overall % and per-file rows (status, %, elapsed / remaining), stop and resume (a stopped file starts over).
* Preview: a 25 s section around the playhead is rendered with the current settings; the UI plays it A/B against the
  original (loudness matched).
* Memory: the VC models need ~1–3 GB. If free memory is short, an idle FLUX / Local AI model is unloaded first; while IMG
  is generating or Cline's Qwen is loaded, VC refuses with a message instead.
* Renders: a run waits while Premiere / After Effects / Media Encoder / the VM render (img.render_busy) unless
  «Всё равно запустить».
* Output: next to the sources in «VG VC <date>» (or a chosen folder): <name>_clean.wav (same rate and exact length as the
  source track) and, for videos, optionally <name>_clean.<ext> with the new sound (video copied). Sources are never touched."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

from flask import Blueprint, jsonify, request, send_file, send_from_directory

from .common import IS_WIN, SUP, SYS_PATH, log, open_path, read_json, venv_py, write_json

bp = Blueprint("vc", __name__)
ROOT = Path(__file__).resolve().parent.parent
VENV_PY = Path(os.environ.get("VG_VC_PY") or venv_py(ROOT / ".venv-vc"))
WORKER = ROOT / "app" / "vc_worker.py"
DATA = SUP / "vc"
QUEUE_F = DATA / "queue.json"
SETTINGS_F = DATA / "settings.json"
CACHE = DATA / "cache"
PREV = DATA / "preview"
MODELS = SUP / "models" / "vc"
ENGINES = ("dfn3", "inworld")
ENGINE_NAMES = {"dfn3": "DeepFilterNet3 (быстрая)", "inworld": "Inworld Voice Isolator (качество)"}
ISO_FILE = "voice-isolator-v1/voice-isolator-v1.safetensors"
IDLE_S = 600.0
NEED_GB = 5.0                      # free memory wanted before the models load
PREVIEW_S = 25.0
AUDIO_EXT = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".aif", ".aiff", ".ogg", ".opus", ".wma", ".caf"}
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".m4v", ".avi", ".mxf", ".webm", ".mts", ".m2ts", ".3gp"}
SLIDERS = ["noise", "reverb", "breaths", "tech", "level", "peaks", "deess", "depth", "clarity", "density", "strength"]
DEFAULT_CUSTOM = {"noise": 30, "reverb": 0, "breaths": 0, "tech": 30, "level": 55, "peaks": 50, "deess": 30, "depth": 0, "clarity": 0, "density": 0, "strength": 100}
LUFS_CHOICES = [-14.0, -16.0, -19.0, -23.0]
RENDER_BUSY = None                 # tests: callable -> None | {"app": ...}
MEMORY = None                      # tests: callable -> {"avail_gb": float}
WAIT_POLL = 5.0

_lock = threading.RLock()
_w: dict = {"proc": None, "events": {}, "last_used": 0.0, "models": False, "error": None}
_jobs: dict = {}                   # job id -> {"p", "state", "result", "error", "ev", "on"}
_items: list = []
_run: dict = {"thread": None, "stop": threading.Event(), "allow_render": False, "wait": None, "started": None,
              "audio_done": 0.0, "current": None, "job": None, "msg": "", "error": None}
_prev: dict = {}                   # preview job id -> meta
_reaper: threading.Thread | None = None


# ------------------------------------------------------------------------------------------------ settings / store
def settings() -> dict:
    s = read_json(SETTINGS_F, {}) or {}
    s.setdefault("preset", "natural")
    c = dict(DEFAULT_CUSTOM)
    c.update({k: int(v) for k, v in (s.get("custom") or {}).items() if k in SLIDERS})
    s["custom"] = c
    s.setdefault("lufs", -16.0)
    if s.get("engine") not in ENGINES:
        s["engine"] = "dfn3"
    s["force"] = bool(s.get("force", False))
    s["stats"] = dict(s.get("stats") or {})
    s.setdefault("out_mode", "next")
    s.setdefault("out_dir", "")
    s.setdefault("video", True)
    s.setdefault("panel", False)
    return s


def save_settings(s: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    write_json(SETTINGS_F, s)


def _save() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    write_json(QUEUE_F, {"items": _items})


def load() -> None:
    global _items
    d = read_json(QUEUE_F, {}) or {}
    _items = [i for i in d.get("items", []) if isinstance(i, dict) and i.get("id")]
    for i in _items:
        if i.get("status") in ("running", "queued", "waiting"):
            i.update(status="stopped", progress=0.0, stage="Прервано — нажми «Продолжить»", eta=None)
        if i.get("status") == "analyzing":
            i.update(status="new")


def _item(iid: str) -> dict | None:
    return next((i for i in _items if i["id"] == iid), None)


def params_for(it: dict, s: dict | None = None) -> dict:
    s = s or settings()
    an = it.get("analysis") or {}
    eng = s.get("engine", "dfn3")
    if s["preset"] == "custom":
        p = dict(s["custom"])
    else:
        style = "podcast" if s["preset"] == "podcast" else "natural"
        v = (an.get("autos") or {}).get(f"{style}:{eng}:{int(bool(s.get('force')))}")
        if v:                                    # per file, per engine, with / without «не пропускать чистые»
            p = dict(v["p"])
        elif style == "podcast":
            p = dict(an.get("auto_podcast") or an.get("auto") or DEFAULT_CUSTOM)
        else:
            p = dict(an.get("auto") or DEFAULT_CUSTOM)
        p["strength"] = 100
    p["engine"] = eng
    p["lufs"] = float(s.get("lufs", -16.0))
    return p


def _note_speed(params: dict, result: dict, dur: float) -> None:
    """Remember how fast each engine really ran here (audio seconds per wall second) for the selector's hint."""
    try:
        wall = float((result or {}).get("wall") or 0)
        if wall <= 0 or dur < 20 or not (params.get("noise") or 0) > 0:
            return
        s = settings()
        eng = params.get("engine", "dfn3")
        s["stats"][eng] = round(dur / wall, 1)
        if (result or {}).get("device"):
            s["stats"][eng + "_device"] = result["device"]
        save_settings(s)
    except Exception:  # noqa: BLE001
        pass


def _iso_installed() -> bool:
    """Inworld Voice Isolator: its package in the VC venv and the weights in the models folder."""
    pat = "Lib/site-packages/inworld/voice_isolation/__init__.py" if IS_WIN else "lib/python3*/site-packages/inworld/voice_isolation/__init__.py"
    pkg = any(VENV_PY.parent.parent.glob(pat))
    return pkg and (MODELS / ISO_FILE).is_file()


def engines_public(s: dict | None = None) -> dict:
    s = s or settings()
    st = s.get("stats", {})
    return {"dfn3": {"ok": (MODELS / "DeepFilterNet3").is_dir(), "name": ENGINE_NAMES["dfn3"], "rtf": st.get("dfn3"), "device": st.get("dfn3_device")},
            "inworld": {"ok": _iso_installed(), "name": ENGINE_NAMES["inworld"], "rtf": st.get("inworld"), "device": st.get("inworld_device")}}


def _need_engine(p: dict) -> None:
    """Refuse (in Russian, with the fix) when the chosen model isn't installed."""
    if p.get("engine") == "inworld" and (p.get("noise") or 0) > 0 and not _iso_installed():
        raise RuntimeError("Inworld Voice Isolator не установлен (нет пакета в ~/VG/.venv-vc или весов в "
                           "~/Library/Application Support/VG/models/vc/voice-isolator-v1) — запусти ~/VG/install_vc.sh")


# ------------------------------------------------------------------------------------------------ worker
def installed() -> bool:
    return VENV_PY.exists()


def _reader(p: subprocess.Popen) -> None:
    for line in p.stdout:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        jid = ev.get("id")
        with _lock:
            j = _jobs.get(jid)
            if not j:
                continue
            e = ev.get("ev")
            if e == "progress":
                j["p"] = ev.get("p", 0.0)
            elif e in ("done", "error", "cancelled"):
                j.update(state=e, result=ev.get("result"), error=ev.get("error"))
                if e == "done":
                    j["p"] = 1.0
                j["ev"].set()
            _w["last_used"] = time.time()
        if j.get("on"):
            try:
                j["on"](j)
            except Exception:  # noqa: BLE001
                pass
    with _lock:
        for j in _jobs.values():
            if j["state"] == "running":
                j.update(state="error", error="воркер VC завершился (см. vc/worker.log)")
                j["ev"].set()
        _w.update(proc=None, models=False)


def _ensure_worker() -> subprocess.Popen:
    with _lock:
        p = _w.get("proc")
        if p and p.poll() is None:
            return p
        if not installed():
            raise RuntimeError("VC не установлен (~/VG/.venv-vc) — запусти ~/VG/install_vc.sh")
        DATA.mkdir(parents=True, exist_ok=True)
        lf = open(DATA / "worker.log", "ab")
        env = dict(os.environ, PATH=SYS_PATH + os.pathsep + os.environ.get("PATH", ""), HF_HUB_OFFLINE="1", VC_MODEL_DIR=str(MODELS),
                   PYTORCH_ENABLE_MPS_FALLBACK="1", TORCH_HOME=str(MODELS / "torch"))
        p = subprocess.Popen([str(VENV_PY), str(WORKER), str(os.getpid())], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=lf, text=True, bufsize=1, env=env, encoding="utf-8",
                             **({"creationflags": 0x08000000} if IS_WIN else {"start_new_session": True}))
        _w.update(proc=p, last_used=time.time(), models=False, error=None)
        threading.Thread(target=_reader, args=(p,), daemon=True).start()
        log("[vc] worker started pid", p.pid)
        _ensure_reaper()
        return p


def _send(cmd: dict, on=None) -> str:
    p = _ensure_worker()
    jid = cmd.get("id") or uuid.uuid4().hex[:10]
    cmd["id"] = jid
    with _lock:
        _jobs[jid] = {"id": jid, "cmd": cmd["cmd"], "p": 0.0, "state": "running", "result": None, "error": None,
                      "ev": threading.Event(), "on": on, "t0": time.time()}
        _w["last_used"] = time.time()
        p.stdin.write(json.dumps(cmd, ensure_ascii=False) + "\n")
        p.stdin.flush()
    return jid


def _cancel_job(jid: str | None) -> None:
    if not jid:
        return
    with _lock:
        p = _w.get("proc")
        if p and p.poll() is None:
            try:
                p.stdin.write(json.dumps({"cmd": "cancel", "id": jid}) + "\n")
                p.stdin.flush()
            except Exception:  # noqa: BLE001
                pass


def _active_jobs() -> bool:
    return any(j["state"] == "running" for j in _jobs.values())


def stop_worker() -> None:
    with _lock:
        p = _w.get("proc")
        if p and p.poll() is None:
            try:
                p.stdin.close()
            except Exception:  # noqa: BLE001
                pass
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
            log("[vc] worker stopped")
        _w.update(proc=None, models=False)


def _ensure_reaper() -> None:
    global _reaper
    if _reaper and _reaper.is_alive():
        return

    def loop():
        while True:
            time.sleep(10)
            with _lock:
                p = _w.get("proc")
                if not p or p.poll() is not None:
                    return
                if not busy() and time.time() - _w["last_used"] > IDLE_S:
                    log("[vc] idle — stopping the worker")
                    stop_worker()
                    return
    _reaper = threading.Thread(target=loop, name="vc-reaper", daemon=True)
    _reaper.start()


def release_for_heavy(what: str = "") -> None:
    """FLUX / Local AI / Cline's Qwen are about to load: an idle VC worker gives its models back (VC at work stays —
    it needs only ~1–3 GB)."""
    with _lock:
        if not busy() and _w.get("proc"):
            stop_worker()


# ------------------------------------------------------------------------------------------------ memory / renders
def render_busy():
    if RENDER_BUSY is not None:
        return RENDER_BUSY()
    from . import img
    try:
        return img.render_busy()
    except Exception:  # noqa: BLE001
        return None


def _memory() -> dict:
    if MEMORY is not None:
        return MEMORY()
    from . import img
    try:
        return img.memory()
    except Exception:  # noqa: BLE001
        return {"avail_gb": None}


def prepare_models() -> None:
    """Before the neural models load: make room when memory is short, or refuse with the reason (Russian)."""
    if _w.get("models"):
        return
    m = _memory()
    avail = m.get("avail_gb")
    if avail is None or avail >= NEED_GB:
        _w["models"] = True
        return
    from . import cline_llm, img, local_llm
    if cline_llm.running():
        raise RuntimeError(f"Мало памяти ({avail:.1f} ГБ свободно), а в ней модель для Cline (Qwen3.6-27B, ~17 ГБ) — "
                           f"очистку звука рядом с ней не запускаю. Остановить: {cline_llm.STOP_HINT}")
    if img.generating():
        raise RuntimeError("Сейчас идёт генерация в IMG — дождись или нажми там «Стоп», потом запусти VC")
    img.stop()
    srv = local_llm._srv
    lp = srv.get("proc")
    if lp is not None and lp.poll() is None:
        if srv.get("users"):
            raise RuntimeError("Local AI сейчас отвечает, а памяти мало — дождись ответа и запусти VC снова")
        log("[vc] unloading the Local AI model to make room")
        local_llm.stop()
    _w["models"] = True


# ------------------------------------------------------------------------------------------------ items
def _kind(p: Path) -> str | None:
    e = p.suffix.lower()
    return "video" if e in VIDEO_EXT else "audio" if e in AUDIO_EXT else None


def _ffprobe() -> str:
    return shutil.which("ffprobe", path=SYS_PATH + os.pathsep + os.environ.get("PATH", "")) or "ffprobe"


def _ffmpeg() -> str:
    return shutil.which("ffmpeg", path=SYS_PATH + os.pathsep + os.environ.get("PATH", "")) or "ffmpeg"


def _probe(p: Path) -> dict:
    r = subprocess.run([_ffprobe(), "-v", "error", "-show_streams", "-show_format", "-of", "json", str(p)],
                       capture_output=True, text=True, timeout=60)
    j = json.loads(r.stdout or "{}")
    a = next((s for s in j.get("streams", []) if s.get("codec_type") == "audio"), None)
    v = next((s for s in j.get("streams", []) if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic") and s.get("codec_name") not in ("mjpeg", "png")), None)
    if not a:
        raise RuntimeError("нет звуковой дорожки")
    dur = float(a.get("duration") or (j.get("format") or {}).get("duration") or 0)
    return {"dur": dur, "sr": int(a.get("sample_rate") or 48000), "ch": int(a.get("channels") or 1), "video": bool(v),
            "acodec": a.get("codec_name")}


def expand(paths) -> list[Path]:
    out = []
    for raw in paths or []:
        p = Path(os.path.expanduser(str(raw)))
        if p.is_dir():
            for q in sorted(p.rglob("*")):
                if any(part.startswith(".") or part.startswith("VG VC ") for part in q.relative_to(p).parts):
                    continue
                if q.is_file() and _kind(q):
                    out.append(q)
        elif p.is_file() and _kind(p):
            out.append(p)
    return out


def add(paths) -> dict:
    files = expand(paths)
    added, skipped = [], []
    for p in files:
        if any(i["path"] == str(p) and i["status"] not in ("done", "error") for i in _items):
            skipped.append(p.name)
            continue
        if p.stem.endswith("_clean"):
            skipped.append(p.name)
            continue
        it = {"id": uuid.uuid4().hex[:10], "path": str(p), "name": p.name, "kind": _kind(p), "size": p.stat().st_size,
              "status": "new", "progress": 0.0, "stage": "", "added": time.time(), "elapsed": None, "eta": None,
              "analysis": None, "out": None, "out_video": None, "error": None}
        try:
            it.update(_probe(p))
        except Exception as e:  # noqa: BLE001
            it.update(status="error", error=f"Не открывается: {e}")
        _items.append(it)
        added.append(it)
    _save()
    for it in added:
        if it["status"] == "new":
            analyze_async(it)
    return {"added": [i["id"] for i in added], "skipped": skipped, "unsupported": max(0, len(paths or []) - len(files)) if not files else 0}


def analyze_async(it: dict) -> None:
    it.update(status="analyzing", progress=0.0, stage="Слушаю запись…", error=None)

    def on(j):
        with _lock:
            if j["state"] == "running":
                it["progress"] = j["p"]
                return
            if j["state"] == "done":
                a = j["result"]
                it["analysis"] = a
                it.update(status="ready" if it["status"] == "analyzing" else it["status"], progress=0.0, stage="")
                if it["status"] == "ready":
                    it["stage"] = "Готов к очистке"
            elif j["state"] == "error":
                it.update(status="error", error="Анализ не удался: " + (j["error"] or ""), progress=0.0)
            else:
                it.update(status="new", progress=0.0)
            _save()
    try:
        _send({"cmd": "analyze", "path": it["path"], "cache": str(CACHE / it["id"])}, on=on)
    except Exception as e:  # noqa: BLE001
        it.update(status="error", error=str(e))
    _save()


def _out_dir(it: dict, s: dict) -> Path:
    if s.get("out_mode") == "folder" and s.get("out_dir"):
        return Path(os.path.expanduser(s["out_dir"]))
    return Path(it["path"]).parent / ("VG VC " + time.strftime("%Y-%m-%d"))


def _unique(p: Path) -> Path:
    if not p.exists():
        return p
    for i in range(2, 10000):
        q = p.with_name(f"{p.stem} ({i}){p.suffix}")
        if not q.exists():
            return q
    raise RuntimeError("не нашёл свободное имя файла")


def _mux(src: Path, wav: Path, it: dict) -> Path:
    ext = src.suffix.lower()
    ext = ext if ext in (".mp4", ".mov", ".mkv", ".m4v") else ".mov"
    out = _unique(wav.parent / (src.stem + "_clean" + ext))
    acodec = ["-c:a", "pcm_s24le"] if ext == ".mov" else ["-c:a", "flac"] if ext == ".mkv" else ["-c:a", "aac", "-b:a", "320k"]
    args = [_ffmpeg(), "-v", "error", "-nostdin", "-y", "-i", str(src), "-i", str(wav), "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", *acodec, "-map_metadata", "0"]
    if ext in (".mp4", ".m4v"):
        args += ["-movflags", "+faststart"]
    r = subprocess.run(args + [str(out)], capture_output=True, text=True)
    if r.returncode != 0 or not out.exists():
        out.unlink(missing_ok=True)
        raise RuntimeError("видео с новым звуком не собралось: " + (r.stderr or "")[-300:])
    return out


# ------------------------------------------------------------------------------------------------ run
def _wait_job(jid: str, on_p=None) -> dict:
    j = _jobs[jid]
    while not j["ev"].wait(0.5):
        if on_p:
            on_p(j["p"])
    return j


def _run_items() -> list:
    return [i for i in _items if i.get("in_run")]


def _run_loop() -> None:
    r = _run
    try:
        while not r["stop"].is_set():
            with _lock:
                it = next((i for i in _items if i.get("in_run") and i["status"] in ("queued",)), None)
            if not it:
                break
            # renders first
            while not r["allow_render"] and not r["stop"].is_set():
                rb = render_busy()
                if not rb:
                    break
                r["wait"] = rb.get("app") or "видео"
                it["stage"] = f"Жду конца рендера ({r['wait']}), чтобы его не тормозить"
                r["stop"].wait(WAIT_POLL)
            r["wait"] = None
            if r["stop"].is_set():
                break
            s = settings()
            if it.get("analysis") is None:
                it.update(status="running", stage="Слушаю запись…", progress=0.0)
                jid = _send({"cmd": "analyze", "path": it["path"], "cache": str(CACHE / it["id"])})
                r["job"] = jid
                j = _wait_job(jid)
                if j["state"] != "done":
                    if j["state"] == "cancelled":
                        it.update(status="stopped", stage="Остановлено", progress=0.0)
                        break
                    it.update(status="error", error="Анализ не удался: " + (j["error"] or ""))
                    continue
                it["analysis"] = j["result"]
            try:
                prepare_models()
            except RuntimeError as e:
                r["error"] = str(e)
                it.update(status="queued", stage=str(e))
                break
            out_dir = _out_dir(it, s)
            try:
                out_dir.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                it.update(status="error", error=f"Папка для результата не создаётся: {e}")
                continue
            src = Path(it["path"])
            if not src.exists():
                it.update(status="error", error="Исходный файл пропал")
                continue
            out = _unique(out_dir / (src.stem + "_clean.wav"))
            tmp = out.with_name("." + out.name + ".part")
            params = params_for(it, s)
            try:
                _need_engine(params)
            except RuntimeError as e:
                it.update(status="error", error=str(e), progress=0.0)
                continue
            t0 = time.time()
            it.update(status="running", stage="Чищу голос…", progress=0.0, started=t0, elapsed=0.0, eta=None, error=None,
                      params=params)
            r["current"] = it["id"]
            _save()
            jid = _send({"cmd": "process", "path": it["path"], "out": str(tmp), "params": params,
                         "analysis": it["analysis"], "cache": str(CACHE / it["id"])})
            r["job"] = jid

            def upd(p, it=it, t0=t0):
                el = time.time() - t0
                it.update(progress=p, elapsed=el, eta=(el / p - el) if p > 0.03 else None)
            j = _wait_job(jid, upd)
            r["job"] = None
            if j["state"] == "done":
                os.replace(tmp, out)
                it.update(out=str(out), result=j["result"], progress=1.0, elapsed=time.time() - t0, eta=0)
                _note_speed(params, j["result"], it.get("dur") or 0)
                if it.get("video") and s.get("video", True):
                    it["stage"] = "Собираю видео с новым звуком…"
                    try:
                        it["out_video"] = str(_mux(src, out, it))
                    except Exception as e:  # noqa: BLE001
                        it["error"] = str(e)
                it.update(status="done", stage="Готово", elapsed=time.time() - t0)
                r["audio_done"] += it.get("dur") or 0
            else:
                tmp.unlink(missing_ok=True)
                if j["state"] == "cancelled":
                    it.update(status="stopped", stage="Остановлено — «Продолжить» начнёт этот файл заново", progress=0.0, eta=None)
                else:
                    it.update(status="error", error=j["error"] or "ошибка", progress=0.0, eta=None)
            _save()
    except Exception as e:  # noqa: BLE001
        log("[vc] run error", e)
        r["error"] = str(e)
    finally:
        with _lock:
            for i in _items:
                if i.get("in_run") and i["status"] == "running":
                    i.update(status="stopped", progress=0.0)
            r.update(current=None, job=None, wait=None)
            _save()


def start_run(ids=None, allow_render: bool = False) -> None:
    with _lock:
        if _run["thread"] and _run["thread"].is_alive():
            return
        sel = [i for i in _items if (not ids or i["id"] in ids) and i["status"] in ("ready", "new", "stopped", "queued", "error")
               and Path(i["path"]).exists()]
        sel = [i for i in sel if not (i["status"] == "error" and i.get("analysis") is None and i.get("error", "").startswith("Не открывается"))]
        for i in _items:
            if i not in sel and i["status"] != "done":
                i["in_run"] = False
        for i in sel:
            i.update(in_run=True, status="queued", progress=0.0, stage="В очереди", error=None, eta=None)
        if not any(i["status"] == "done" and i.get("in_run") for i in _items):
            pass
        _run.update(stop=threading.Event(), allow_render=allow_render, started=time.time(), audio_done=0.0, error=None)
        _run["thread"] = threading.Thread(target=_run_loop, name="vc-run", daemon=True)
        _run["thread"].start()
        _save()


def stop_run() -> None:
    _run["stop"].set()
    _cancel_job(_run.get("job"))


def running() -> bool:
    t = _run.get("thread")
    return bool(t and t.is_alive())


def busy() -> bool:
    return running() or _active_jobs()


def overall() -> dict:
    items = _run_items()
    tot = sum(i.get("dur") or 0 for i in items) or 0.0
    done = sum((i.get("dur") or 0) * (1.0 if i["status"] == "done" else (i.get("progress") or 0.0)) for i in items)
    pct = done / tot if tot else 0.0
    eta = None
    if running() and _run.get("started"):
        el = time.time() - _run["started"]
        if done > 0 and el > 3:
            eta = (tot - done) / (done / el)
    return {"pct": round(pct, 4), "eta": eta, "total_s": tot, "n": len(items),
            "n_done": sum(1 for i in items if i["status"] == "done")}


def _pub_item(i: dict) -> dict:
    d = {k: v for k, v in i.items() if k not in ("analysis",)}
    a = i.get("analysis")
    if a:
        d["analysis"] = {k: v for k, v in a.items() if k not in ("wave", "chans")}
    return d


def state_public() -> dict:
    s = settings()
    return {"ok": True, "items": [_pub_item(i) for i in _items], "settings": s, "running": running(),
            "wait": _run.get("wait"), "error": _run.get("error"), "overall": overall(), "installed": installed(),
            "lufs_choices": LUFS_CHOICES, "worker": bool(_w.get("proc")), "engines": engines_public(s),
            "resumable": not running() and any(i["status"] in ("stopped", "queued") for i in _items)}


def history_items() -> list:
    out = []
    for i in reversed(_items):
        if i["status"] == "done" and i.get("out"):
            out.append({"id": i["id"], "out": i["out"], "out_video": i.get("out_video"), "dur": i.get("dur"),
                        "ts": i.get("started") or i.get("added"), "exists": Path(i["out"]).exists()})
    return out


def history_remove(iid: str) -> None:
    it = _item(iid)
    if it and it["status"] != "running":
        _items.remove(it)
        for f in CACHE.glob(iid + "*"):
            f.unlink(missing_ok=True)
        _save()


def history_clear() -> None:
    for i in [i for i in _items if i["status"] == "done"]:
        history_remove(i["id"])


# ------------------------------------------------------------------------------------------------ preview
def preview(iid: str, t: float, params: dict | None = None) -> dict:
    it = _item(iid)
    if not it:
        raise RuntimeError("Файл не найден в очереди")
    if not it.get("analysis"):
        raise RuntimeError("Ещё слушаю запись — секунду")
    prepare_models()
    s = settings()
    p = params_for(it, s)
    if params:
        p.update({k: float(v) for k, v in params.items() if k in SLIDERS or k == "lufs"})
    _need_engine(p)
    dur_all = it.get("dur") or it["analysis"].get("dur") or 0
    t0 = max(0.0, min(float(t) - 4.0, dur_all - PREVIEW_S))
    dur = min(PREVIEW_S, max(1.0, dur_all - t0))
    key = hashlib.md5(json.dumps([it["path"], round(t0, 2), dur, sorted(p.items())], sort_keys=True).encode()).hexdigest()[:12]
    PREV.mkdir(parents=True, exist_ok=True)
    out, orig = PREV / f"{key}.wav", PREV / f"{key}_orig.wav"
    meta = {"item": iid, "t0": t0, "dur": dur, "params": p, "proc": f"/vc/audio/{out.name}", "orig": f"/vc/audio/{orig.name}"}
    if out.exists() and orig.exists():
        jid = "c" + key
        _prev[jid] = {**meta, "state": "done", "p": 1.0}
        return {"job": jid, **_prev[jid]}
    _prune_previews()
    jid = _send({"cmd": "preview", "path": it["path"], "out": str(out), "orig": str(orig), "t0": t0, "dur": dur, "params": p,
                 "analysis": it["analysis"], "cache": str(CACHE / it["id"])})
    _prev[jid] = meta
    return {"job": jid, **meta, "state": "running"}


def preview_state(jid: str) -> dict:
    m = _prev.get(jid)
    if not m:
        return {"ok": False, "error": "нет такого превью"}
    if m.get("state") == "done":
        return {"ok": True, **m}
    j = _jobs.get(jid) or {}
    st = j.get("state", "running")
    return {"ok": True, **m, "state": st, "p": j.get("p", 0.0), "error": j.get("error"), "result": j.get("result")}


def _prune_previews(keep: int = 40) -> None:
    try:
        fs = sorted(PREV.glob("*.wav"), key=lambda f: f.stat().st_mtime, reverse=True)
        for f in fs[keep * 2:]:
            f.unlink(missing_ok=True)
    except OSError:
        pass


# ------------------------------------------------------------------------------------------------ lifecycle
def start() -> None:
    load()
    for it in _items:
        if it["status"] == "new" and Path(it["path"]).exists():
            try:
                analyze_async(it)
            except Exception:  # noqa: BLE001
                pass


def shutdown() -> None:
    if running():
        stop_run()
        t = _run.get("thread")
        if t:
            t.join(5)
    stop_worker()
    try:
        shutil.rmtree(PREV, ignore_errors=True)
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------------------------------------------ routes
@bp.get("/api/state")
def api_state():
    return jsonify(state_public())


@bp.post("/api/add")
def api_add():
    b = request.get_json(silent=True) or {}
    r = add(b.get("paths") or [])
    return jsonify(ok=True, **r, **{k: v for k, v in state_public().items() if k != "ok"})


@bp.post("/api/settings")
def api_settings():
    b = request.get_json(silent=True) or {}
    s = settings()
    if b.get("preset") in ("natural", "podcast", "custom"):
        s["preset"] = b["preset"]
    if isinstance(b.get("custom"), dict):
        s["custom"].update({k: int(max(0, min(100, float(v)))) for k, v in b["custom"].items() if k in SLIDERS})
    if b.get("engine") in ENGINES:
        if b["engine"] != s.get("engine") and "force" not in b:
            s["force"] = b["engine"] == "inworld"        # picking Inworld on purpose = use it even on clean files
        s["engine"] = b["engine"]
    if "force" in b:
        s["force"] = bool(b["force"])
    if "lufs" in b:
        try:
            s["lufs"] = float(max(-30, min(-9, float(b["lufs"]))))
        except (TypeError, ValueError):
            pass
    if b.get("out_mode") in ("next", "folder"):
        s["out_mode"] = b["out_mode"]
    if "out_dir" in b:
        s["out_dir"] = os.path.expanduser(str(b["out_dir"] or ""))
    for k in ("video", "panel"):
        if k in b:
            s[k] = bool(b[k])
    save_settings(s)
    return jsonify(ok=True, settings=s)


@bp.post("/api/run")
def api_run():
    b = request.get_json(silent=True) or {}
    if running():
        return jsonify(ok=False, error="Уже идёт очистка")
    if not installed():
        return jsonify(ok=False, error="VC не установлен (~/VG/.venv-vc)")
    todo = [i for i in _items if i["status"] in ("ready", "new", "stopped", "queued", "error") and (not b.get("ids") or i["id"] in b["ids"])]
    if not todo:
        return jsonify(ok=False, error="Добавь файлы — перетащи аудио или видео сюда")
    allow = bool(b.get("allow_render"))
    if not allow and not b.get("wait"):
        rb = render_busy()
        if rb:
            return jsonify(ok=False, need="render", app=rb.get("app"),
                           error=f"Сейчас идёт рендер ({rb.get('app')}). Подождать его конца или запустить всё равно?")
    start_run(b.get("ids"), allow_render=allow)
    return jsonify(state_public())


@bp.post("/api/stop")
def api_stop():
    stop_run()
    return jsonify(ok=True)


@bp.post("/api/allow_render")
def api_allow_render():
    _run["allow_render"] = True
    return jsonify(ok=True)


@bp.post("/api/item/<iid>/<action>")
def api_item(iid, action):
    it = _item(iid)
    if not it:
        return jsonify(ok=False, error="нет такого файла"), 404
    if action == "remove":
        if it["status"] == "running":
            return jsonify(ok=False, error="Файл сейчас в работе — сначала «Стоп»")
        _items.remove(it)
        for f in CACHE.glob(it["id"] + "*"):
            f.unlink(missing_ok=True)
        _save()
    elif action == "reveal":
        p = it.get("out") or it["path"]
        if Path(p).exists():
            open_path(p, select=True)
    elif action == "reanalyze":
        if it["status"] in ("running", "analyzing"):
            return jsonify(ok=False, error="Файл сейчас в работе")
        it["analysis"] = None
        analyze_async(it)
    else:
        return jsonify(ok=False, error="неизвестное действие"), 400
    return jsonify(state_public())


@bp.post("/api/clear")
def api_clear():
    b = request.get_json(silent=True) or {}
    keep = []
    for i in _items:
        drop = i["status"] == "done" if b.get("done_only", True) else i["status"] not in ("running", "analyzing")
        if not drop:
            keep.append(i)
        else:
            for f in CACHE.glob(i["id"] + "*"):
                f.unlink(missing_ok=True)
    _items[:] = keep
    _save()
    return jsonify(state_public())


@bp.get("/api/item/<iid>/wave")
def api_wave(iid):
    it = _item(iid)
    a = (it or {}).get("analysis") or {}
    return jsonify(ok=bool(it), wave=a.get("wave") or [], dur=(it or {}).get("dur"))


@bp.get("/src/<iid>")
def api_src(iid):
    it = _item(iid)
    if not it or not Path(it["path"]).exists():
        return "", 404
    return send_file(it["path"], conditional=True)


@bp.post("/api/preview")
def api_preview():
    b = request.get_json(silent=True) or {}
    try:
        r = preview(b.get("id", ""), float(b.get("t") or 0), b.get("params"))
    except RuntimeError as e:
        return jsonify(ok=False, error=str(e))
    return jsonify(ok=True, **r)


@bp.get("/api/preview/<jid>")
def api_preview_state(jid):
    return jsonify(preview_state(jid))


@bp.get("/audio/<name>")
def api_audio(name):
    return send_from_directory(PREV, name, max_age=0, conditional=True)
