"""VE — Video Editing pipeline: link (+ free text / voice) -> download -> sync -> cut, 2-3 projects in parallel.

Folder layout: <base>/<Client>/<Guest or folder>/Исходники/...   (fallback base: ~/Downloads when the drive is missing)
Job state lives in ~/Library/Application Support/VG/ve/jobs/<id>.json so a VG restart picks every job up again.
History (left drawer) keeps only folder paths and forgets a folder as soon as it is deleted.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from pathlib import Path

from flask import Blueprint, jsonify, request

from collections import defaultdict

from . import ve_dl, ve_llm, ve_reels, ve_task
import urllib.request

from .common import HOME, SUP, SYS_PATH, Store, log, open_path, read_json, run_in_terminal, venv_py, write_json
from .ve_os import IS_WIN, UTF8, child_env, group_kw, open_text, quiet_kw, signal_tree, which
from .ve_parse import codex_bin, codex_logged_in, default_plan, parse, parse_heuristic, parse_llm

bp = Blueprint("ve", __name__)
ve_task.register(bp)          # HIV-7 v28: «Задача» — plain-language tasks over local files / folders / links
DATA = SUP / "ve"
JOBS_DIR = DATA / "jobs"
JOBS_DIR.mkdir(parents=True, exist_ok=True)
SETTINGS = DATA / "settings.json"
PROMPT = SUP / "ve_cut_prompt.md"
PROMPT_TH = SUP / "ve_cut_prompt_talking_head.md"
PLACEHOLDER = "VG:PLACEHOLDER"
SYNC_SCRIPT = Path(__file__).resolve().parent / "ve_sync.py"
DOWNLOADS = HOME / "Downloads"
SRC_DIRNAME = "Исходники"
STAGES = ("download", "sync", "cut")
HIST = Store("ve", limit=300)
PROMPT_TEMPLATE = f"""<!-- {PLACEHOLDER}: вставь сюда свой скилл/промпт нарезки и удали эту строку.
Пока эта строка в файле, VG скачивает и синхронизирует, а нарезку не запускает (ждёт промпт). -->

# Нарезка

(Здесь будет твой промпт нарезки подкаста.)

VG сам допишет ниже блок с путями: папка проекта, исходники, синхронный XML, расшифровка, куда сохранить итоговый XML,
тип (подкаст / говорящая голова), клиент, гость и твои пожелания из поля ввода.
Можно использовать подстановки: {{{{project_dir}}}} {{{{sources_dir}}}} {{{{sync_xml}}}} {{{{sync_json}}}} {{{{transcript}}}}
{{{{output_xml}}}} {{{{type}}}} {{{{client}}}} {{{{guest}}}} {{{{instructions}}}}
"""

_lock = threading.RLock()
JOBS: dict[str, "Job"] = {}
KICK = [0]          # bumps when the Mac wakes up: downloads reconnect immediately
_caff: subprocess.Popen | None = None


# ------------------------------------------------------------------ settings / paths
def settings() -> dict:
    s = read_json(SETTINGS, {})
    return s if isinstance(s, dict) else {}


def save_settings(**kw) -> dict:
    s = settings()
    s.update(kw)
    write_json(SETTINGS, s)
    return s


def volume_of(p: str | Path) -> str | None:
    if IS_WIN:      # a drive letter / network share that can be unplugged (the system drive is always there)
        a = Path(p).anchor
        return a if a and a.rstrip("\\/").upper() != (os.environ.get("SystemDrive") or "C:").upper() else None
    parts = Path(p).parts
    if len(parts) >= 3 and parts[1] == "Volumes":
        return str(Path(*parts[:3]))
    return None


def path_available(p: str | Path | None) -> bool:
    if not p:
        return False
    vol = volume_of(p)
    if vol and not os.path.ismount(vol):
        return False
    return Path(p).is_dir()


def base_info() -> dict:
    b = settings().get("base") or ""
    ok = path_available(b)
    return {"path": b, "ok": ok, "using": b if ok else str(DOWNLOADS), "fallback": str(DOWNLOADS)}


# per-machine speed model (updated with an EMA after every finished stage); defaults measured on Dmitry's Mac
RATE_DEFAULTS = {"dl_bps": 20e6, "sync_s_per_min": 0.12, "sync_fixed": 3.0, "tr_s_per_min": 1.6, "tr_fixed": 8.0,
                 "cut_s_per_min": 6.0, "cut_fixed": 90.0}


def rates() -> dict:
    r = dict(RATE_DEFAULTS)
    r.update({k: v for k, v in (settings().get("rates") or {}).items() if isinstance(v, (int, float)) and v > 0})
    return r


def learn(key: str, value: float, alpha: float = 0.4) -> None:
    if not (value > 0):
        return
    r = settings().get("rates") or {}
    old = float(r.get(key) or RATE_DEFAULTS[key])
    r[key] = round(old * (1 - alpha) + value * alpha, 4)
    save_settings(rates=r)


def ensure_prompt() -> None:
    if not PROMPT.exists():
        PROMPT.write_text(PROMPT_TEMPLATE, encoding="utf-8")


# ---- the cut skill: Dmitry's own Claude Code skill in Windows (%USERPROFILE%\\.claude\\skills), used LIVE —
# the prompt tells Claude to use it by name, so every edit he makes there is picked up on the next cut (nothing copied).
VPN_CUT = "Прервано: VPN"
CUT_DEFAULTS = {"cut_skill": "", "cut_model": "opus", "cut_effort": "medium"}   # "" skill = auto-detect
CUT_MODELS = ("opus", "sonnet")              # "opus" = the CLI alias for the latest Opus (Opus 5.5 on CLI 2.1.331)
CUT_EFFORTS = ("low", "medium", "high", "extra", "max")


def cut_conf() -> dict:
    s = settings()
    out = {k: s.get(k) or v for k, v in CUT_DEFAULTS.items()}
    if out["cut_model"] not in CUT_MODELS:
        out["cut_model"] = CUT_DEFAULTS["cut_model"]
    if out["cut_effort"] not in CUT_EFFORTS:
        out["cut_effort"] = CUT_DEFAULTS["cut_effort"]
    return out


def _skill_items() -> list[dict]:
    from . import cc
    try:
        return cc.skills_list()["items"]
    except Exception:  # noqa: BLE001
        return []


def auto_cut_skill(items: list[dict] | None = None) -> str:
    """Pick the cutting skill among installed ones: XML-in/XML-out podcast/montage skills, own (user) skills first."""
    best, top = "", 0
    for it in items if items is not None else _skill_items():
        t = f"{it.get('name', '')} {it.get('description', '')}".lower()
        sc = (2 if "xml" in t else 0) + (2 if ("подкаст" in t or "podcast" in t) else 0)
        if not sc:
            continue
        sc += (1 if any(w in t for w in ("монтаж", "нарез", "montazh", "склейк", "камер")) else 0)
        sc += {"user": 3, "project": 2, "app": 1}.get(it.get("source"), 0)
        if sc > top:
            best, top = it.get("name") or "", sc
    return best


def cut_skill(items: list[dict] | None = None) -> dict | None:
    """The skill the cut runs with: the chosen one (setting) or the auto-detected one. None = no skill -> old prompt file."""
    items = items if items is not None else _skill_items()
    name = cut_conf()["cut_skill"] or auto_cut_skill(items)
    if not name:
        return None
    hit = next((i for i in items if i.get("name") == name and i.get("source") == "user"), None) \
        or next((i for i in items if i.get("name") == name or i.get("folder") == name), None)
    if hit:
        return {k: hit.get(k) for k in ("name", "source", "path", "description", "mtime")} | {"auto": not cut_conf()["cut_skill"]}
    # chosen by hand but not in the cached list (Windows never scanned): trust the name, Claude will find it
    return {"name": name, "source": "user", "path": "", "description": "", "auto": False} if cut_conf()["cut_skill"] else None


def prompt_ready(kind: str = "podcast") -> bool:
    """Something to cut with: the installed Claude skill, or (fallback, and for Codex) the prompt file."""
    if IS_WIN and len(cut_wheres()) < 2:      # no Claude Code reachable: the cut goes through Codex (prompt file)
        return prompt_file_ready(kind)
    return bool(cut_skill()) or prompt_file_ready(kind)


def prompt_file_ready(kind: str = "podcast") -> bool:
    ensure_prompt()
    p = PROMPT_TH if kind == "talking_head" and PROMPT_TH.exists() else PROMPT
    try:
        t = p.read_text(encoding="utf-8")
    except Exception:
        return False
    return PLACEHOLDER not in t and len(t.strip()) > 20


def safe_part(s: str, fallback: str) -> str:
    s = re.sub(r'[\x00-\x1f/\\:*?"<>|]', " ", s or "").strip().strip(".")
    s = re.sub(r"\s+", " ", s)[:80]
    return s or fallback


# ------------------------------------------------------------------ ETA helper
class Eta:
    """Remaining-time estimate from progress samples (only counts time while the job really runs)."""

    def __init__(self):
        self.samples: list[tuple[float, float]] = []

    def reset(self) -> None:
        self.samples = []

    def update(self, p: float) -> float | None:
        now = time.time()
        self.samples.append((now, p))
        self.samples = [s for s in self.samples if now - s[0] < 90] or self.samples[-1:]
        t0, p0 = self.samples[0]
        if now - t0 < 3 or p - p0 <= 1e-4:
            return None
        rate = (p - p0) / (now - t0)
        return max(0.0, (1 - p) / rate)


# ------------------------------------------------------------------ job
class Job:
    def __init__(self, d: dict):
        self.d = d
        self.thread: threading.Thread | None = None
        self.proc: subprocess.Popen | None = None
        self.cancel_ev = threading.Event()
        self.resume_ev = threading.Event()
        self.lock = threading.RLock()
        self.etas: dict[str, Eta] = defaultdict(Eta)
        # projects made before step plans existed: the old fixed download -> sync -> cut
        if not d.get("plan"):
            d["plan"] = default_plan()
        for st in d["plan"]:
            d["stages"].setdefault(st["id"], {"pct": 0.0, "eta": None, "msg": "", "done": False})
        if not d.get("paused"):
            self.resume_ev.set()
        self._saved = 0.0

    # -- persistence
    @property
    def id(self) -> str:
        return self.d["id"]

    def save(self, force: bool = True) -> None:
        if not force and time.time() - self._saved < 2:
            return
        self._saved = time.time()
        with self.lock:
            write_json(JOBS_DIR / f"{self.id}.json", self.d)

    def set(self, **kw) -> None:
        with self.lock:
            self.d.update(kw)
        self.save()

    def stage(self, name: str, **kw) -> None:
        with self.lock:
            self.d["stages"].setdefault(name, {"pct": 0.0, "eta": None, "msg": "", "done": False}).update(kw)
        self.save(force=False)

    # -- controls used by the download engine
    def cancelled(self) -> bool:
        return self.cancel_ev.is_set()

    def paused(self) -> bool:
        return not self.resume_ev.is_set()

    def kick_id(self) -> int:
        return KICK[0]

    def drive_ok(self) -> bool:
        return path_available(self.d.get("root"))

    def note(self, text: str | None) -> None:
        if self.d.get("note") != text:
            with self.lock:
                self.d["note"] = text
            self.save(force=False)

    def wait_ok(self) -> None:
        while True:
            if self.cancel_ev.is_set():
                raise ve_dl.Cancelled()
            if self.paused():
                self.resume_ev.wait(0.5)
                continue
            if not self.drive_ok():
                self.note("Диск отключён, жду подключения…")
                time.sleep(1.0)
                continue
            if (self.d.get("note") or "").startswith("Диск отключён"):
                self.note(None)
            return

    # -- overall progress: time-weighted over the three stages, never goes backwards
    def overall(self, d: dict) -> tuple[float, float | None]:
        if d["state"] == "done":
            return 100.0, 0.0
        r = rates()
        st = d["stages"]
        plan = d.get("plan") or default_plan()
        ids = [x["id"] for x in plan]
        kinds = {x["id"]: x["kind"] for x in plan}
        dl = st.get("download") or {}
        total = dl.get("total") or 0
        got = dl.get("bytes") or (total * (dl.get("pct") or 0) / 100)
        speed = dl.get("speed") or 0
        bps = speed if speed > 2e5 else r["dl_bps"]
        audio_min = d.get("audio_min") or (total / 25e6 if total else 30.0)  # ~25 MB per minute of footage
        media_min = d.get("media_min") or audio_min
        by_kind = {
            "download": (total / bps) if total else 60.0,
            "sync": r["sync_fixed"] + r["sync_s_per_min"] * media_min + r["tr_fixed"] + r["tr_s_per_min"] * audio_min,
            "sync_only": r["sync_fixed"] + r["sync_s_per_min"] * media_min,
            "cut": r["cut_fixed"] + r["cut_s_per_min"] * audio_min,
            "reels": 3.0,
        }
        est = {}
        for x in plan:
            k = "sync_only" if x["kind"] == "sync" and x.get("transcribe") is False else x["kind"]
            est[x["id"]] = by_kind.get(k, 30.0)
        rem = {}
        for k in ids:
            s_ = st.get(k) or {}
            p = 1.0 if s_.get("done") else max(0.0, min(1.0, (s_.get("pct") or 0) / 100))
            if kinds[k] == "download" and not s_.get("done") and total:
                p = min(1.0, got / total)
                rem[k] = (total - got) / bps
            elif k == d.get("stage") and s_.get("eta") is not None and not s_.get("done"):
                rem[k] = float(s_["eta"])
            else:
                rem[k] = est[k] * (1 - p)
            est[k] = max(est[k], rem[k] / max(1e-3, 1 - p) if p < 1 else est[k])
        done_t = sum(est[k] - rem[k] for k in ids)
        pct = 100.0 * done_t / max(1e-6, sum(est.values()))
        prev = getattr(self, "_overall", 0.0)
        pct = max(prev, min(99.5, pct))
        self._overall = pct
        eta = sum(rem.values())
        return pct, (None if d["state"] in ("waiting", "parsing") or d.get("paused") else eta)

    # -- public view
    def pub(self) -> dict:
        with self.lock:
            d = json.loads(json.dumps(self.d))
        d.pop("files", None)
        d["exists"] = Path(d["dir"]).exists() if d.get("dir") else False
        d["title"] = (d.get("title") or "").replace(" · ", " — ")  # projects made before the dash change
        try:
            d["overall"], d["overall_eta"] = self.overall(d)
        except Exception:
            d["overall"], d["overall_eta"] = 0.0, None
        try:          # where this project's Claude Code cut goes now (card chip): its own choice or the setting
            d["where_eff"] = resolve_where(d.get("cut_where")) if cut_engine() in ("claude", "auto") else None
            d["wheres"] = [{"key": x["key"], "label": x["label"]} for x in cut_wheres()]
            d["where_def"] = cut_where()
        except Exception:
            d["where_eff"] = None
        return d


def new_job(text: str) -> Job:
    jid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:5]
    d = {"id": jid, "created": time.time(), "text": text, "parsed": None, "state": "parsing", "stage": "parse",
         "paused": False, "note": None, "error": None, "dir": None, "root": None, "title": "", "warnings": [],
         "plan": default_plan(),
         "stages": {k: {"pct": 0.0, "eta": None, "msg": "", "done": False} for k in STAGES},
         "outputs": {}, "files": None, "dismissed": False}
    j = Job(d)
    with _lock:
        JOBS[jid] = j
    j.save()
    return j


def _make_dir(j: Job) -> None:
    p = j.d["parsed"]
    bi = base_info()
    root = Path(bi["using"])
    client = safe_part(p.get("client"), "Без клиента")
    sub = safe_part(p.get("folder") or p.get("guest"), time.strftime("%Y-%m-%d %H-%M"))
    d = root / client / sub
    n = 2
    while d.exists() and any(d.iterdir()) and read_json(d / ".vg" / "project.json", {}).get("id") != j.id:
        d = root / client / f"{sub} ({n})"
        n += 1
    (d / SRC_DIRNAME).mkdir(parents=True, exist_ok=True)
    (d / ".vg").mkdir(exist_ok=True)
    write_json(d / ".vg" / "project.json", {"id": j.id, "created": j.d["created"], "parsed": p})
    title = " — ".join(x for x in (client, p.get("guest") or p.get("folder")) if x)
    j.set(dir=str(d), root=str(root), title=title, fallback=bool(bi["path"]) and not bi["ok"])
    HIST.add({"id": j.id, "path": str(d), "title": title, "type": p.get("type")})


# ------------------------------------------------------------------ process helpers (sync / cut)
def _popen(j: Job, cmd: list[str], cwd: str, stdin_text: str | None = None, log_path: Path | None = None):
    env = child_env(PYTHONUNBUFFERED="1")
    p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                         text=True, **UTF8, env=env, bufsize=1, **group_kw())
    j.proc = p
    if stdin_text is not None:
        try:
            p.stdin.write(stdin_text)  # type: ignore[union-attr]
            p.stdin.close()  # type: ignore[union-attr]
        except Exception:
            pass
    if j.paused():
        _signal(p, "stop")
    return p


def _signal(p: subprocess.Popen | None, action: str) -> None:
    """stop | cont | term | kill for the tool's whole process group (Windows: suspend / resume / taskkill /T)."""
    signal_tree(p, action)


def _python_with_numpy() -> str:
    cands = [] if getattr(sys, "frozen", False) else [sys.executable]     # frozen: sys.executable is VG.exe itself
    cands += [str(venv_py(Path(__file__).resolve().parent.parent / ".venv-ve")),   # Windows: setup's ve_runtime
             str(venv_py(HOME / "VG" / ".venv")), str(venv_py(HOME / "GigaAM" / ".venv"))]
    cands += [] if IS_WIN else ["/opt/homebrew/bin/python3", "/usr/bin/python3"]
    for c in cands:
        if c and os.path.exists(c):
            try:
                if subprocess.run([c, "-c", "import numpy"], capture_output=True, timeout=30, **quiet_kw()).returncode == 0:
                    return c
            except Exception:
                pass
    return sys.executable


# ------------------------------------------------------------------ stages
def stage_download(j: Job) -> None:
    p = j.d["parsed"]
    src = Path(j.d["dir"]) / SRC_DIRNAME
    if not p.get("links"):
        # no link: maybe files were dropped into the folder by hand
        if any(src.rglob("*")):
            j.stage("download", pct=100.0, eta=0, done=True, msg="Ссылки нет — беру файлы из папки")
            return
        raise ve_dl.FatalError("В тексте нет ссылки на исходники")
    if j.d.get("files") is None:
        j.stage("download", msg="Получаю список файлов…")
        files: list[ve_dl.RemoteFile] = []
        for url in p["links"]:
            files += ve_dl.list_remote(url, j)
        seen: set[str] = set()
        for f in files:  # two links with the same file names
            base, n = f.rel, 2
            while f.rel in seen:
                stem, dot, ext = base.rpartition(".")
                f.rel = f"{stem} ({n}).{ext}" if dot else f"{base} ({n})"
                n += 1
            seen.add(f.rel)
        if not files:
            raise ve_dl.FatalError("По ссылке нет файлов")
        with j.lock:
            j.d["files"] = [f.to_json() for f in files]
        j.save()
    files = [ve_dl.RemoteFile.from_json(x) for x in j.d["files"]]
    total = sum(f.size or 0 for f in files)
    prog = ve_dl.Progress(total)
    for f in files:  # count what is already on disk (restart / resume) so the bar never jumps back
        for cand in (src / f.rel, src / (f.rel + ".part")):
            if cand.exists():
                prog.set_file(f.rel, cand.stat().st_size)
                break
    j.stage("download", msg=f"{len(files)} файл(ов) · {_gb(total)}", total=total)
    stop = threading.Event()

    def ticker():
        while not stop.wait(0.5):
            done = prog.done
            pct = 100.0 * done / total if total else 0.0
            sp = prog.speed if not j.paused() else 0
            eta = (total - done) / sp if sp > 1e4 else None
            j.stage("download", pct=min(99.9, pct), eta=eta, speed=sp, bytes=done)
            if j.paused():
                prog.idle()

    th = threading.Thread(target=ticker, daemon=True)
    th.start()
    ctl = _Abortable(j)
    try:
        with ThreadPoolExecutor(max_workers=3) as ex:
            futs = [ex.submit(ve_dl.download_file, f, src, ctl, prog) for f in files]
            done, _ = wait(futs, return_when=FIRST_EXCEPTION)
            errs = [fu.exception() for fu in done if fu.exception() is not None]
            if errs:
                ctl.abort.set()
            wait(futs)
            errs = [fu.exception() for fu in futs if fu.exception() is not None]
        real = [e for e in errs if not isinstance(e, ve_dl.Cancelled)]
        if real:
            raise real[0]
        if errs:
            raise ve_dl.Cancelled() if j.cancelled() else RuntimeError("Загрузка прервалась")
    finally:
        stop.set()
        th.join(2)
    if prog.speed > 2e5:
        learn("dl_bps", prog.speed, 0.3)
    j.stage("download", pct=100.0, eta=0, done=True, speed=0, bytes=total,
            msg=f"{len(files)} файл(ов) · {_gb(total)}")


class _Abortable:
    """Job controls + an abort flag, so one failed file stops the other download workers."""

    def __init__(self, j: Job):
        self.j = j
        self.abort = threading.Event()

    def cancelled(self) -> bool:
        return self.abort.is_set() or self.j.cancelled()

    def wait_ok(self) -> None:
        if self.abort.is_set():
            raise ve_dl.Cancelled()
        self.j.wait_ok()

    def __getattr__(self, name):
        return getattr(self.j, name)


def _gb(b: int | float) -> str:
    if not b:
        return "—"
    return f"{b / 1e9:.1f} ГБ".replace(".", ",") if b >= 1e9 else f"{max(1, round(b / 1e6))} МБ"


def _names(j: Job) -> str:
    p = j.d["parsed"] or {}
    return safe_part(p.get("folder") or p.get("guest") or p.get("client"), "Проект")


def _run_tool(j: Job, stage: str, cmd: list[str], cwd: str, on_line, stdin_text: str | None = None,
              log_path: Path | None = None) -> int:
    """Run a subprocess for a stage; if it dies because the drive disappeared, wait and run it again."""
    while True:
        j.wait_ok()
        p = _popen(j, cmd, cwd, stdin_text)
        lf = open(log_path, "a", encoding="utf-8") if log_path else None
        try:
            for line in p.stdout:  # type: ignore[union-attr]
                if lf:
                    lf.write(line)
                on_line(line.rstrip("\n"))
        finally:
            if lf:
                lf.close()
        rc = p.wait()
        j.proc = None
        if j.cancelled():
            raise ve_dl.Cancelled()
        if rc != 0 and not j.drive_ok():
            j.note("Диск отключён, жду подключения…")
            continue
        return rc


def stage_sync(j: Job, step: dict | None = None) -> None:
    """Sync by sound, then transcribe the main audio with GigaAM — shown as one stage on the card."""
    d = Path(j.d["dir"])
    name = _names(j)
    out_xml = d / f"{name} — синхрон.xml"
    out_json = d / ".vg" / "sync.json"
    j.etas["sync"].reset()
    err: list[str] = []
    r = rates()
    total = j.d["stages"]["download"].get("total") or 0
    guess_min = total / 25e6 if total else 30.0
    w_sync = r["sync_fixed"] + r["sync_s_per_min"] * guess_min
    w_tr = r["tr_fixed"] + r["tr_s_per_min"] * guess_min
    share = w_sync / (w_sync + w_tr)
    plan = j.d.get("plan") or []
    want_tr = (step or {}).get("transcribe", True) is not False or any(x["kind"] == "cut" for x in plan)
    if not want_tr:
        share = 1.0

    def on_line(line: str) -> None:
        if not line.startswith("@@ "):
            return
        try:
            m = json.loads(line[3:])
        except Exception:
            return
        if "error" in m:
            err.append(m["error"])
            return
        p = float(m.get("p", 0)) * share
        e = j.etas["sync"].update(p)
        j.stage("sync", pct=min(99.9, p * 100), eta=e, msg=m.get("msg", ""))

    t0 = time.time()
    if not (out_json.exists() and out_xml.exists() and j.d["outputs"].get("sync_xml")):
        rc = _run_tool(j, "sync", [_python_with_numpy(), str(SYNC_SCRIPT), str(d / SRC_DIRNAME), str(out_xml), str(out_json),
                                   "--name", f"{name} — синхрон", "--cache", str(d / ".vg" / "sync_cache")],
                       str(d), on_line, log_path=d / ".vg" / "sync.log")
        if rc != 0:
            raise RuntimeError(err[0] if err else "Синхронизация упала, подробности в .vg/sync.log")
        shutil.rmtree(d / ".vg" / "sync_cache", ignore_errors=True)
    rep = read_json(out_json, {})
    files = rep.get("files", [])
    media_min = sum(f.get("duration", 0) for f in files) / 60
    aud = [f for f in files if f.get("kind") == "audio"] or files
    audio_min = max((f.get("duration", 0) for f in aud), default=0) / 60
    took = time.time() - t0
    if media_min > 1 and took > 1:
        learn("sync_s_per_min", max(0.01, (took - r["sync_fixed"]) / media_min))
    with j.lock:
        j.d["outputs"]["sync_xml"] = str(out_xml)
        j.d["warnings"] = rep.get("warnings", [])
        j.d["media_min"], j.d["audio_min"] = round(media_min, 2), round(audio_min, 2)
    summary = (f"{len(files)} файл(ов) · {rep.get('sequence', {}).get('video_tracks', 0)} кам."
               f" · {rep.get('sequence', {}).get('audio_tracks', 0)} дорож.")
    # transcription of the main audio (GigaAM), the second part of the same bar
    w_tr = r["tr_fixed"] + r["tr_s_per_min"] * max(audio_min, 0.1)
    w_sync = max(took, 1.0)
    share = w_sync / (w_sync + w_tr)
    j.etas["sync"].reset()
    if not want_tr:
        j.stage("sync", pct=100.0, eta=0, done=True, msg=summary)
        return
    j.stage("sync", pct=share * 100, eta=w_tr, msg="Транскрибация (GigaAM)…")
    audio, _ = _main_audio(d)
    t1 = time.time()
    tr = _transcribe(j, audio, share) if audio and audio.exists() else None
    if tr and audio_min > 1 and time.time() - t1 > 3:  # skip when the transcript was already there
        learn("tr_s_per_min", max(0.05, (time.time() - t1 - r["tr_fixed"]) / audio_min))
    j.stage("sync", pct=100.0, eta=0, done=True, msg=summary + (" · текст готов" if tr else ""))


def _main_audio(d: Path) -> tuple[Path | None, float]:
    rep = read_json(d / ".vg" / "sync.json", {})
    files = rep.get("files") or []
    aud = [f for f in files if f.get("kind") == "audio"]
    pick = max(aud or files, key=lambda f: f.get("duration", 0), default=None)
    if not pick:
        return None, 0.0
    return d / SRC_DIRNAME / pick["file"], float(pick.get("start_sec") or 0)


def _transcribe(j: Job, path: Path, base: float = 0.0) -> Path | None:
    """Transcribe the main audio with the GM worker (GigaAM). Returns the .srt path or None."""
    from . import gm
    d = Path(j.d["dir"])
    out_srt, out_txt = d / ".vg" / "transcript.srt", d / ".vg" / "transcript.txt"
    if out_srt.exists():
        return out_srt
    if not os.path.exists(gm.GIGA_PY):
        return None
    jid = None
    t0 = time.time()
    while jid is None:
        j.wait_ok()
        try:
            r = gm._call("POST", "/api/transcribe", json={"path": str(path)})
            if r.status_code == 200 and r.json().get("ok"):
                jid = r.json()["job_id"]
                break
        except Exception:
            pass
        j.stage("sync", msg="Жду GigaAM для транскрибации…")
        if time.time() - t0 > 1800:
            return None
        time.sleep(3)
    while True:
        if j.cancelled():
            raise ve_dl.Cancelled()
        time.sleep(1)
        try:
            jj = gm._call("GET", f"/api/job/{jid}", timeout=5).json().get("job") or {}
        except Exception:
            continue
        st = jj.get("status")
        prog = float(jj.get("progress") or 0) / 100
        if st == "running":
            p = base + (1 - base) * prog
            j.stage("sync", pct=min(99.9, p * 100), eta=jj.get("eta"), msg="Транскрибация (GigaAM)…")
        elif st == "done":
            src = gm.DATA / jid
            for n, dst in (("transcript.srt", out_srt), ("transcript.txt", out_txt)):
                if (src / n).exists():
                    shutil.copyfile(src / n, dst)
            gm.remove(jid)  # do not clutter GM history with pipeline transcripts
            return out_srt if out_srt.exists() else None
        elif st == "error":
            gm.remove(jid)
            return None


def build_cut_prompt(j: Job, transcript: Path | None, offset: float, out_xml: Path, for_claude: bool = False) -> str:
    p = j.d["parsed"] or {}
    d = Path(j.d["dir"])
    kind = p.get("type") or "podcast"
    src_p = PROMPT_TH if kind == "talking_head" and PROMPT_TH.exists() else PROMPT
    body = src_p.read_text(encoding="utf-8")
    subs = {"project_dir": str(d), "sources_dir": str(d / SRC_DIRNAME), "sync_xml": j.d["outputs"].get("sync_xml", ""),
            "sync_json": str(d / ".vg" / "sync.json"), "transcript": str(transcript or ""), "output_xml": str(out_xml),
            "type": "подкаст" if kind == "podcast" else "говорящая голова", "client": p.get("client", ""),
            "guest": p.get("guest", ""), "instructions": p.get("instructions", "")}
    for k, v in subs.items():
        body = body.replace("{{" + k + "}}", v)
    ctx = [
        "", "---", "## Проект (заполняет VG)",
        f"- Тип: {subs['type']}", f"- Клиент: {subs['client'] or '—'}", f"- Гость: {subs['guest'] or '—'}",
        f"- Папка проекта: {d}", f"- Исходники: {d / SRC_DIRNAME}",
        f"- Синхронный XML всей записи (Premiere, FCP7 xmeml): {subs['sync_xml']}",
        f"- Отчёт синхронизации (сдвиги файлов в секундах, дрейф): {subs['sync_json']}",
    ]
    if transcript:
        ctx.append(f"- Расшифровка основного звука (SRT, GigaAM): {transcript}. Время в ней = время файла; "
                   f"на таймлайне синхрона этот файл начинается с {offset:.3f} с.")
    if for_claude:
        # Claude runs in Windows and sees nothing of the Mac: give it the material itself, take back a cut list
        ctx = ["", "---", "## Проект (заполняет VG)", f"- Тип: {subs['type']}", f"- Клиент: {subs['client'] or '—'}",
               f"- Гость: {subs['guest'] or '—'}", f"- Пожелания монтажёра: {subs['instructions'] or '—'}"]
        rep_ = read_json(d / ".vg" / "sync.json", {})
        seq = rep_.get("sequence") or {}
        ctx.append(f"- Запись: {len(rep_.get('files') or [])} файл(ов), камер {seq.get('video_tracks', 0)}, "
                   f"длина {int((seq.get('duration') or 0) // 60)} мин")
        text = _srt_compact(transcript)
        ctx += ["", "## Расшифровка основного звука (время файла)", text or "(расшифровки нет)"]
        return body.rstrip() + "\n" + "\n".join(ctx) + "\n" + CLAUDE_CONTRACT
    ctx += [f"- Пожелания монтажёра: {subs['instructions'] or '—'}",
            f"- Итоговый XML сохрани ровно сюда: {out_xml}",
            "- Работай только внутри папки проекта, исходники не трогай и не перекодируй."]
    return body.rstrip() + "\n" + "\n".join(ctx) + "\n"


def stage_reels(j: Job, step: dict) -> None:
    """Reels by timecodes: slices of the synced sequence, one after another — no AI."""
    d = Path(j.d["dir"])
    sid = step["id"]
    sync_xml = Path(j.d["outputs"].get("sync_xml") or "")
    rep_ = read_json(d / ".vg" / "sync.json", {})
    if not sync_xml.exists() or not rep_:
        raise RuntimeError("Для рилсов нужен синхрон, а его нет")
    j.wait_ok()
    name = _names(j)
    out = d / f"{name} — рилсы.xml"
    j.stage(sid, pct=30.0, eta=2, msg="Собираю рилсы…")
    info = ve_reels.build_reels_xml(sync_xml, rep_, [tuple(r) for r in step.get("ranges") or []], out,
                                    f"{name} — рилсы", step.get("ref") or "source")
    with j.lock:
        j.d["outputs"]["reels_xml"] = str(out)
    ref = "по синхрону" if step.get("ref") == "sync" else "по исходнику главной камеры"
    j.stage(sid, pct=100.0, eta=0, done=True,
            msg=f"{info['reels']} рилс(а) · {ve_dl_fmt(info['duration'])} · таймкоды {ref}")


def ve_dl_fmt(sec: float) -> str:
    sec = int(round(sec))
    return f"{sec // 60}:{sec % 60:02d}"


CLAUDE_CONTRACT = """
---
## Формат ответа (обязательно, это читает программа)
Инструменты и файлы не нужны: всё для работы есть в этом сообщении. Ответь ТОЛЬКО JSON без пояснений:
{"segments": [{"start": "ЧЧ:ММ:СС.ммм", "end": "ЧЧ:ММ:СС.ммм", "label": "коротко, что в куске"}], "notes": "замечания или пустая строка"}
segments — куски, которые ОСТАЮТСЯ в монтаже, в нужном порядке. Время — по расшифровке ниже (время основного аудиофайла).
VG сам соберёт из них XML со всеми камерами и звуком.
"""


def _srt_compact(path: Path | None, limit: int = 400_000) -> str:
    """SRT -> «00:01:02.500–00:01:05.000 текст» lines (half the size, same information)."""
    if not path or not path.exists():
        return ""
    raw = path.read_text(encoding="utf-8", errors="replace")
    out = []
    for blk in re.split(r"\n\s*\n", raw.strip()):
        lines = [x for x in blk.splitlines() if x.strip()]
        tl = next((i for i, x in enumerate(lines) if "-->" in x), None)
        if tl is None:
            continue
        a, b = [t.strip().replace(",", ".") for t in lines[tl].split("-->")[:2]]
        out.append(f"{a}–{b} {' '.join(lines[tl + 1:])}")
    return "\n".join(out)[:limit]


def _tc_parse(s) -> float | None:
    if isinstance(s, (int, float)):
        return float(s)
    m = re.fullmatch(r"\s*(?:(\d+):)?(\d{1,2}):(\d{1,2}(?:[.,]\d+)?)\s*", str(s or ""))
    if not m:
        return None
    return int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + float(m.group(3).replace(",", "."))


def llm_settings() -> dict:
    return settings()


def claude_cli() -> str | None:
    """Claude Code installed on THIS computer (`claude`), not the one in the Parallels VM."""
    for c in (HOME / ".local" / "bin" / ("claude.exe" if IS_WIN else "claude"), HOME / ".claude" / "local" / "claude"):
        if c.exists():
            return str(c)
    return shutil.which("claude", path=SYS_PATH + os.pathsep + os.environ.get("PATH", ""))


def cut_engines() -> list[dict]:
    """The «Нейронка для нарезки» choices (Dima, 2026-12-06): auto, Claude Code, Codex, Grok, a downloaded local model."""
    from . import grok, local_llm
    has_vm = len(cut_wheres()) > 1          # VM, this computer, the home PC or a paired server
    out = [{"key": "auto", "label": "Авто", "ok": True},
           {"key": "claude", "label": "Claude Code", "ok": has_vm,
            "note": "" if has_vm else "Claude Code не установлен на этом компьютере"},
           {"key": "codex", "label": "Codex", "ok": bool(codex_bin()), "note": "" if codex_bin() else "Codex не установлен"},
           {"key": "grok", "label": "Grok", "ok": bool(grok.binary()), "note": "" if grok.binary() else "Grok не установлен"}]
    for k in local_llm.installed():
        out.append({"key": "local:" + k, "label": local_llm.CATALOG[k]["label"] + " (локально)", "ok": True})
    return out


def cut_engine() -> str:
    e = settings().get("cut_engine") or "auto"
    return e if any(x["key"] == e for x in cut_engines()) else "auto"


_WHERES: list = [0.0, None]


def cut_wheres() -> list[dict]:
    """Where Claude Code cuts (Dima, 2026-12-07): wherever this VG can reach one — the home PC (owner), the server this
    device is paired to (code), Windows in the Parallels VM, or Claude Code installed on this computer itself.
    Cached 5 s: job cards ask on every poll."""
    if _WHERES[1] is not None and time.time() - _WHERES[0] < 5:
        return _WHERES[1]
    _WHERES[1] = _cut_wheres()
    _WHERES[0] = time.time()
    return _WHERES[1]


def _cut_wheres() -> list[dict]:
    from . import hub, pc_remote
    out = [{"key": "auto", "label": "Авто", "note": "комп или сервер, если свободен; занят — этот компьютер"}]
    if pc_remote.configured():
        out.append({"key": "pc", "label": "Комп", "note": "Claude Code на компе (WSL)"})
    if hub.claude_on():
        out.append({"key": "hub", "label": "Сервер", "note": "Claude Code на сервере · " + (hub.cfg().get("name") or "")})
    if not IS_WIN and ve_llm.prlctl():
        out.append({"key": "vm", "label": "Windows (виртуалка)", "note": "Claude Code в Windows на этом Mac"})
    if claude_cli():
        out.append({"key": "local", "label": "Этот компьютер" if IS_WIN else "Этот Mac", "note": "Claude Code здесь"})
    return out


def cut_where() -> str:
    w = settings().get("cut_where") or "auto"
    return w if any(x["key"] == w for x in cut_wheres()) else "auto"


def resolve_where(want: str | None = None) -> str:
    """auto: the PC when it is free, else the server, else this computer (VM first); a busy PC is the last resort.
    `want` = a project's own choice (its card), else the setting."""
    keys = [x["key"] for x in cut_wheres()]
    w = want if want in keys else cut_where()
    if w != "auto":
        return w
    if "pc" in keys:
        from . import devices
        s = devices.state("pc", "cc")
        if s["ok"] and s["free"]:
            return "pc"
    if "hub" in keys:
        from . import hub
        if hub.me_cached().get("online") is not False:
            return "hub"
    for k in ("vm", "local", "pc"):
        if k in keys:
            return k
    return "vm"


def cut_backend(force: bool = False, probe_guest: bool = False, where: str | None = None) -> dict:
    codex = {"installed": bool(codex_bin()), "logged_in": codex_logged_in(force=force) if codex_bin() else False}
    eng = cut_engine()
    if eng in ("claude", "auto"):
        where = resolve_where(where)
        if where in ("pc", "hub") or (where == "local" and claude_cli()):
            backend = {"pc": "claude_pc", "hub": "claude_hub"}.get(where, "claude_cli")
            return {"choice": eng, "where": where, "vm": None, "claude": None, "codex": codex, "backend": backend,
                    "model": None, "vm_unavailable": True,
                    "vpn": {"country": None, "ok": False, "allowed": [], "word": "", "vpn": "", "na": True}}
    if eng in ("codex", "grok") or eng.startswith("local:") or (eng == "claude" and (IS_WIN or not ve_llm.prlctl())):
        backend = {"claude": "claude_cli"}.get(eng, eng.split(":")[0])
        return {"choice": eng, "vm": None, "claude": None, "codex": codex, "backend": backend,
                "model": eng.split(":", 1)[1] if eng.startswith("local:") else None, "vm_unavailable": True,
                "vpn": {"country": None, "ok": False, "allowed": [], "word": "", "vpn": "", "na": True}}
    st = ve_llm.backend_status(dict(settings(), llm="claude" if eng == "claude" else "auto"), codex, force=force,
                               probe_guest=probe_guest)
    cl = st.get("claude") or {}
    # Claude in the VM is the default; Codex only when there is no VM, or Claude is known to be missing there
    if st["backend"] == "claude" and cl.get("ok") is False and cl.get("path") is None and "error" not in cl \
            and codex["logged_in"] and st["choice"] == "auto":
        st["backend"] = "codex"
    return st


def cut_missing(j: "Job | None", kind: str, start_vm: bool = False, force: bool = False) -> tuple[list[str], dict]:
    """What the cut still waits for, in the order Dmitry fixes it. Starts the VM only when everything before it is ok."""
    if not prompt_ready(kind):
        return ["скилл нарезки"], {"backend": None}
    st = cut_backend(force=force, probe_guest=False, where=(j.d.get("cut_where") if j else None))
    if st["backend"] in ("claude_pc", "claude_hub"):
        if not cut_skill() and not prompt_file_ready(kind):
            return ["скилл или промпт нарезки"], st
        if st["backend"] == "claude_pc":
            from . import pc_remote
            h = pc_remote.health(max_age=5)
            if not h.get("online"):
                return ["комп в сети"], st
            if not (h.get("cc") or {}).get("ok"):
                return ["VPN на компе"], st
        else:
            from . import hub
            if not hub.claude_on():
                return ["подключение к серверу"], st
        return [], st
    if st["backend"] in ("grok", "claude_cli", "local"):
        if not prompt_file_ready(kind):
            return ["промпт нарезки (шестерёнка → Монтаж)"], st
        if st["backend"] == "grok":
            from . import grok
            if not grok.binary():
                return ["Grok не установлен"], st
            if not grok.logged_in(force=force):
                return ["вход в Grok"], st
        elif st["backend"] == "claude_cli" and not claude_cli():
            return ["Claude Code не установлен"], st
        elif st["backend"] == "local":
            from . import local_llm
            if st["model"] not in local_llm.installed():
                return ["локальная модель не скачана"], st
        return [], st
    if st["backend"] == "codex":
        if not prompt_file_ready(kind):   # Codex has no access to the Claude skill in Windows
            return ["промпт нарезки для Codex"], st
        if not codex_bin():
            return ["Codex не установлен"], st
        if not st["codex"]["logged_in"]:
            return ["вход в Codex"], st
        return [], st
    # HARD GATE (ban risk): fresh Mac country check before anything touches the VM or claude
    vpn = ve_llm.vpn_status(None, force=True) if start_vm else st["vpn"]
    st["vpn"] = vpn
    if not vpn["ok"]:
        word = ve_llm.vpn_word()
        ve_llm.notify("vpn", f"Включи {word} — нарезка ждёт")
        c = vpn.get("country")
        return [f"{word} (сейчас {c})" if c else f"интернет / {word}"], st
    ve_llm.calm("vpn")
    vm = st.get("vm")
    if not vm:
        return ["Windows в Parallels"], st
    if vm["state"] != "running":
        if start_vm:
            last = (j.d.get("vm_kick") or 0) if j else 0
            if time.time() - last > 300:
                if j:
                    j.d["vm_kick"] = time.time()
                ve_llm.vm_start(vm["name"], (ve_llm.vm_pick(vm["name"]) or {}).get("home"))
        return [{"stopped": "запуск Windows", "starting": "запуск Windows", "suspended": "запуск Windows",
                 "paused": "запуск Windows"}.get(vm["state"], f"Windows: {vm['state']}")], st
    if not ve_llm.guest_alive(vm["name"]):
        return ["вход в Windows (Parallels Tools)"], st
    cl = ve_llm.probe_claude(vm["name"], force=force)
    st["claude"] = cl
    if not cl.get("ok"):
        return ["Claude Code в Windows" + ("" if cl.get("error") is None else "")], st
    if not cl.get("home"):
        return ["общие папки Mac в Windows"], st
    if not cl.get("cred"):
        return ["вход в Claude (в Windows)"], st
    return [], st


def stage_cut(j: Job) -> None:
    d = Path(j.d["dir"])
    kind = (j.d["parsed"] or {}).get("type") or "podcast"
    name = _names(j)
    out_xml = d / (f"{name} — подкаст.xml" if kind == "podcast" else f"{name} — нарезка.xml")
    audio, offset = _main_audio(d)
    transcript = d / ".vg" / "transcript.srt"
    transcript = transcript if transcript.exists() else None
    tries = 0
    while True:
        # wait (not fail) for: skill, US VPN, the VM, Claude login (or Codex); continue by itself once all are there
        while True:
            j.wait_ok()
            force = bool(j.d.get("retry_now"))
            missing, st = cut_missing(j, kind, start_vm=True, force=force)
            if not missing:
                break
            j.set(state="waiting")
            j.d["retry_now"] = False
            j.stage("cut", pct=0.0, eta=None, msg="Ждёт: " + ", ".join(missing))
            fast = any(("VPN" in x) or x.startswith(("запуск Windows", "вход в Windows", "интернет")) for x in missing)
            for _ in range(10 if fast else 60):
                if j.cancelled():
                    raise ve_dl.Cancelled()
                if j.d.get("retry_now"):
                    break
                time.sleep(1)
        j.set(state="running")
        try:
            if st.get("backend") in ("claude_pc", "claude_hub"):
                _cut_remote(j, d, st["where"], transcript, out_xml)
            elif st.get("backend") == "codex":
                _cut_codex(j, d, kind, transcript, offset, out_xml)
            elif st.get("backend") in ("grok", "claude_cli"):
                _cut_cli(j, d, st["backend"], transcript, offset, out_xml)
            elif st.get("backend") == "local":
                _cut_local(j, d, st["model"], transcript, out_xml)
            else:
                _cut_claude(j, d, st, transcript, out_xml)
            return
        except ve_llm.VpnInterrupted:
            # the kill-switch cut a running cut (VPN left Canada): no auto-redo — «Продолжить» (retry) when CA is back
            raise RuntimeError(VPN_CUT)
        except ve_llm.VpnBlocked as e:
            # the gate refused right before claude: nothing ran; go back to waiting for the VPN (no retry counted)
            log("[ve] cut blocked by country gate:", e)
            j.set(state="waiting")
            j.stage("cut", pct=0.0, eta=None, msg=f"Ждёт: {ve_llm.vpn_word()} ({e.where}: сейчас {e.country or '?'})")
            time.sleep(10)
            continue
        except ve_llm.LlmError as e:
            tries += 1
            vpn = ve_llm.vpn_status(None, force=True)
            if not vpn["ok"] or tries < 3:
                log("[ve] claude failed, will wait/retry:", e)
                j.stage("cut", pct=0.0, eta=None, msg=f"Повторю: {e}")
                time.sleep(5)
                continue  # VPN dropped / VM went to sleep: wait again and redo the call
            raise RuntimeError(str(e))


def _ticker(j: Job, expect: float, msg: str):
    active, last = [0.0], [time.time()]
    stop = threading.Event()

    def run():
        while not stop.wait(1):
            now = time.time()
            if not j.paused():
                active[0] += now - last[0]
            last[0] = now
            frac = 1 - pow(2.718, -active[0] / expect)
            j.stage("cut", pct=98 * min(frac * 1.15, 0.97),
                    eta=max(5.0, expect - active[0]) if active[0] < expect * 1.5 else None, msg=msg)
    th = threading.Thread(target=run, daemon=True)
    th.start()
    return stop, th, active


def build_skill_prompt(j: Job, skill: str, transcript: Path | None, offset: float, out_xml: Path) -> str:
    """Prompt for the live-skill cut: Claude (in Windows, full access) reads the project straight off the Mac shares."""
    from .cc import guest_path
    p = j.d["parsed"] or {}
    d = Path(j.d["dir"])
    kind = p.get("type") or "podcast"
    rep_ = read_json(d / ".vg" / "sync.json", {})
    seq = rep_.get("sequence") or {}
    L = [f"Используй скилл `{skill}` (он установлен у тебя в Claude Code) и сделай по нему монтаж этой записи.",
         "Работай сам до конца, вопросов не задавай: где скилл предлагает спросить — реши по его правилам и запиши в notes.",
         "", "## Проект (заполняет VG)",
         f"- Тип: {'подкаст' if kind == 'podcast' else 'говорящая голова'}",
         f"- Клиент: {p.get('client') or '—'}", f"- Гость: {p.get('guest') or '—'}",
         f"- Пожелания монтажёра: {p.get('instructions') or '—'}",
         f"- Папка проекта: {guest_path(str(d))}",
         f"- Исходники: {guest_path(str(d / SRC_DIRNAME))}",
         f"- Синхронный XML всей записи (Premiere, FCP7 xmeml): {guest_path(j.d['outputs'].get('sync_xml', ''))}",
         f"- Отчёт синхронизации (сдвиги файлов в секундах, дрейф): {guest_path(str(d / '.vg' / 'sync.json'))}",
         f"- Запись: {len(rep_.get('files') or [])} файл(ов), камер {seq.get('video_tracks', 0)}, "
         f"длина {int((seq.get('duration') or 0) // 60)} мин"]
    if transcript:
        L.append(f"- Расшифровка основного звука (SRT, GigaAM): {guest_path(str(transcript))}. Время в ней = время файла; "
                 f"на таймлайне синхрона этот файл начинается с {offset:.3f} с.")
    L += ["", "## Результат",
          f"- Итоговый XML монтажа сохрани ровно сюда: {guest_path(str(out_xml))}",
          "- Исходники и синхронный XML не меняй и не перекодируй; временные файлы держи в папке проекта\\.vg\\cut.",
          '- В самом конце ответь одной строкой JSON: {"output_xml": "<путь>", "notes": "<коротко, что сделано>"}']
    return "\n".join(L) + "\n"


def _cut_claude_skill(j: Job, d: Path, st: dict, skill: dict, transcript: Path | None, offset: float,
                      out_xml: Path) -> None:
    vm = st["vm"]["name"]
    conf = cut_conf()
    prompt = build_skill_prompt(j, skill["name"], transcript, offset, out_xml)
    (d / ".vg").mkdir(parents=True, exist_ok=True)
    (d / ".vg" / "cut_prompt.md").write_text(prompt, encoding="utf-8")
    media_min = float(j.d.get("audio_min") or 0) or 30.0
    rr = rates()
    expect = rr["cut_fixed"] + rr["cut_s_per_min"] * media_min
    started = time.time()
    stop, th, active = _ticker(j, expect, f"Claude режет по скиллу {skill['name']} (Windows)…")
    try:
        answer = ve_llm.claude_ask(vm, prompt, timeout=max(3600.0, expect * 6), tag="cut", log_dir=d / ".vg",
                                   model=conf["cut_model"], effort=conf["cut_effort"])
    finally:
        stop.set()
        th.join(2)
    (d / ".vg" / "claude_answer.txt").write_text(answer, encoding="utf-8")
    produced = out_xml if out_xml.exists() and out_xml.stat().st_mtime >= started - 1 else None
    if not produced:
        cands = [x for x in d.glob("*.xml") if x.stat().st_mtime >= started - 1 and "синхрон" not in x.name]
        produced = max(cands, key=lambda x: x.stat().st_mtime) if cands else None
    if not produced:
        raise RuntimeError("Claude закончил, но XML монтажа не появился. Ответ: .vg/claude_answer.txt")
    m = re.search(r"\{[^{}]*\}\s*$", answer.strip())
    try:
        notes = (json.loads(m.group(0)) if m else {}).get("notes")
    except Exception:
        notes = None
    if media_min > 1 and active[0] > 30:
        learn("cut_s_per_min", max(0.5, (active[0] - rr["cut_fixed"]) / media_min))
    with j.lock:
        j.d["outputs"]["cut_xml"] = str(produced)
        j.d["cut_skill"] = skill["name"]
        if notes:
            j.d["cut_notes"] = str(notes)[:2000]
    j.stage("cut", pct=100.0, eta=0, done=True, msg=f"{produced.name} · скилл {skill['name']}")


def _cut_claude(j: Job, d: Path, st: dict, transcript: Path | None, out_xml: Path) -> None:
    vm = st["vm"]["name"]
    rep_ = read_json(d / ".vg" / "sync.json", {})
    files = rep_.get("files") or []
    aud = [f for f in files if f.get("kind") == "audio"] or files
    main = max(aud, key=lambda f: f.get("duration", 0), default={})
    t_off = float(main.get("start_sec") or 0)
    k = float(main.get("drift_ppm") or 0) * 1e-6
    sk = cut_skill()
    if sk:   # the installed skill, live (default); the static prompt file below is only the fallback
        return _cut_claude_skill(j, d, st, sk, transcript, t_off, out_xml)
    conf = cut_conf()
    prompt = build_cut_prompt(j, transcript, t_off, out_xml, for_claude=True)
    (d / ".vg" / "cut_prompt.md").write_text(prompt, encoding="utf-8")
    media_min = float(j.d.get("audio_min") or 0) or 30.0
    rr = rates()
    expect = rr["cut_fixed"] + rr["cut_s_per_min"] * media_min
    stop, th, active = _ticker(j, expect, "Claude нарезает (Windows)…")
    try:
        answer = ve_llm.claude_ask(vm, prompt, timeout=max(1200.0, expect * 4), tag="cut", log_dir=d / ".vg",
                                   model=conf["cut_model"], effort=conf["cut_effort"])
    finally:
        stop.set()
        th.join(2)
    (d / ".vg" / "claude_answer.txt").write_text(answer, encoding="utf-8")
    m = re.search(r"\{.*\}", answer, re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except Exception:
        data = {}
    segs = []
    for s_ in data.get("segments") or []:
        a, b = _tc_parse(s_.get("start")), _tc_parse(s_.get("end"))
        if a is not None and b is not None and b > a:
            segs.append((t_off + a * (1 + k), t_off + b * (1 + k)))
    if not segs:
        raise RuntimeError("Claude ответил, но без кусков монтажа. Ответ: .vg/claude_answer.txt")
    info = ve_reels.build_reels_xml(Path(j.d["outputs"]["sync_xml"]), rep_, segs, out_xml, out_xml.stem,
                                    ref="sync", gap_sec=0.0, label="Кусок")
    if media_min > 1 and active[0] > 30:
        learn("cut_s_per_min", max(0.5, (active[0] - rr["cut_fixed"]) / media_min))
    with j.lock:
        j.d["outputs"]["cut_xml"] = str(out_xml)
        if data.get("notes"):
            j.d["cut_notes"] = str(data["notes"])[:2000]
    mm = int(info["duration"] // 60)
    j.stage("cut", pct=100.0, eta=0, done=True, msg=f"{out_xml.name} · {info['reels']} кусков · {mm} мин")


def claude_remote(where: str, prompt: str, cid: str, timeout: float, model: str | None = None,
                  effort: str | None = None) -> str:
    """One headless Claude Code call on the home PC (ssh -> WSL vgcc-turn) or on the paired server (hub): the same
    request CC chats send; returns the final text. The remote side keeps its own VPN rules."""
    from . import cc
    cmd, _env = cc.build_command({"model": model, "effort": effort})
    req = {"cid": cid, "project": "", "args": cmd[1:], "prompt": prompt, "files": []}
    final, err = None, ""

    def take(ev: dict) -> None:
        nonlocal final, err
        if ev.get("type") == "vg_hub_error":
            err = ev.get("message") or err
        elif ev.get("type") == "result":
            if ev.get("is_error"):
                err = str(ev.get("result") or ev.get("subtype") or "ошибка")[:300]
            else:
                final = ev.get("result") or ""
    if where == "hub":
        from . import hub
        try:
            for ev in hub.turn(req, timeout):
                take(ev)
        except hub.HubError as e:
            raise ve_llm.LlmError(f"сервер: {e}") from None
    else:
        p = subprocess.Popen(cc.PC_SSH, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        threading.Thread(target=lambda: (p.stdin.write(json.dumps(req, ensure_ascii=False).encode("utf-8")),
                                         p.stdin.close()), daemon=True).start()
        errs: list[bytes] = []
        threading.Thread(target=lambda: errs.extend(p.stderr), daemon=True).start()
        killer = threading.Timer(timeout, p.kill)
        killer.start()
        try:
            for raw in p.stdout:
                try:
                    take(json.loads(raw.decode("utf-8", "replace")))
                except ValueError:
                    continue
            rc = p.wait()
        finally:
            killer.cancel()
        if final is None:
            tail = b"".join(errs).decode("utf-8", "replace").strip().splitlines()
            err = err or ("нет связи с компом (ssh)" if rc == 255 else "VPN на компе выключен" if rc in (42, 43)
                          else (tail[-1][:200] if tail else ""))
    if final is None:
        raise ve_llm.LlmError(("Claude на " + ("сервере" if where == "hub" else "компе") + " не ответил")
                              + (f": {err}" if err else ""))
    return final


def build_remote_prompt(j: Job, transcript: Path | None, t_off: float, out_xml: Path) -> str:
    """For Claude on the PC / server: no access to the project files, so the transcript travels in the message and a
    cut list comes back. With a cut skill it works by the skill (the account's skills are synced there)."""
    sk = cut_skill()
    if not sk:
        return build_cut_prompt(j, transcript, t_off, out_xml, for_claude=True)
    p = j.d["parsed"] or {}
    d = Path(j.d["dir"])
    rep_ = read_json(d / ".vg" / "sync.json", {})
    seq = rep_.get("sequence") or {}
    kind = p.get("type") or "podcast"
    L = [f"Используй скилл `{sk['name']}` (он есть у тебя в Claude Code) и реши по нему, что остаётся в монтаже этой записи.",
         "Работай сам до конца, вопросов не задавай: где скилл предлагает спросить — реши по его правилам и запиши в notes.",
         "Файлов проекта у тебя нет: XML собирает VG по твоему списку кусков.", "",
         "## Проект (заполняет VG)", f"- Тип: {'подкаст' if kind == 'podcast' else 'говорящая голова'}",
         f"- Клиент: {p.get('client') or '—'}", f"- Гость: {p.get('guest') or '—'}",
         f"- Пожелания монтажёра: {p.get('instructions') or '—'}",
         f"- Запись: {len(rep_.get('files') or [])} файл(ов), камер {seq.get('video_tracks', 0)}, "
         f"длина {int((seq.get('duration') or 0) // 60)} мин", "",
         "## Расшифровка основного звука (время файла)", _srt_compact(transcript) or "(расшифровки нет)"]
    return "\n".join(L) + "\n" + CLAUDE_CONTRACT


def _cut_remote(j: Job, d: Path, where: str, transcript: Path | None, out_xml: Path) -> None:
    rep_ = read_json(d / ".vg" / "sync.json", {})
    files = rep_.get("files") or []
    aud = [f for f in files if f.get("kind") == "audio"] or files
    main = max(aud, key=lambda f: f.get("duration", 0), default={})
    t_off = float(main.get("start_sec") or 0)
    k = float(main.get("drift_ppm") or 0) * 1e-6
    conf = cut_conf()
    prompt = build_remote_prompt(j, transcript, t_off, out_xml)
    (d / ".vg").mkdir(parents=True, exist_ok=True)
    (d / ".vg" / "cut_prompt.md").write_text(prompt, encoding="utf-8")
    media_min = float(j.d.get("audio_min") or 0) or 30.0
    rr = rates()
    expect = rr["cut_fixed"] + rr["cut_s_per_min"] * media_min
    place = "сервере" if where == "hub" else "компе"
    stop, th, active = _ticker(j, expect, f"Claude нарезает на {place}…")
    try:
        answer = claude_remote(where, prompt, "vecut_" + str(j.id),
                               timeout=max(1800.0, expect * 6), model=conf["cut_model"], effort=conf["cut_effort"])
    finally:
        stop.set()
        th.join(2)
    (d / ".vg" / "claude_answer.txt").write_text(answer, encoding="utf-8")
    m = re.search(r"\{.*\}", answer, re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except Exception:
        data = {}
    segs = []
    for s_ in data.get("segments") or []:
        a, b = _tc_parse(s_.get("start")), _tc_parse(s_.get("end"))
        if a is not None and b is not None and b > a:
            segs.append((t_off + a * (1 + k), t_off + b * (1 + k)))
    if not segs:
        raise RuntimeError("Claude ответил, но без кусков монтажа. Ответ: .vg/claude_answer.txt")
    info = ve_reels.build_reels_xml(Path(j.d["outputs"]["sync_xml"]), rep_, segs, out_xml, out_xml.stem,
                                    ref="sync", gap_sec=0.0, label="Кусок")
    if media_min > 1 and active[0] > 30:
        learn("cut_s_per_min", max(0.5, (active[0] - rr["cut_fixed"]) / media_min))
    with j.lock:
        j.d["outputs"]["cut_xml"] = str(out_xml)
        if data.get("notes"):
            j.d["cut_notes"] = str(data["notes"])[:2000]
    mm = int(info["duration"] // 60)
    j.stage("cut", pct=100.0, eta=0, done=True, msg=f"{out_xml.name} · {info['reels']} кусков · {mm} мин · на {place}")


def _cut_codex(j: Job, d: Path, kind: str, transcript: Path | None, offset: float, out_xml: Path) -> None:
    prompt = build_cut_prompt(j, transcript, offset, out_xml)
    (d / ".vg" / "cut_prompt.md").write_text(prompt, encoding="utf-8")
    media_min = float(j.d.get("audio_min") or 0) or 30.0
    rr = rates()
    expect = rr["cut_fixed"] + rr["cut_s_per_min"] * media_min
    started = time.time()
    stop, th, active = _ticker(j, expect, "Codex нарезает…")
    try:
        cmd = [codex_bin(), "exec", "--skip-git-repo-check", "-s", "workspace-write", "-C", str(d),
               "--color", "never", "-o", str(d / ".vg" / "codex_last.txt"), "-"]
        rc = _run_tool(j, "cut", cmd, str(d), lambda line: None, stdin_text=prompt, log_path=d / ".vg" / "codex.log")
    finally:
        stop.set()
        th.join(2)
    produced = out_xml if out_xml.exists() else None
    if not produced:
        cands = [x for x in d.glob("*.xml") if x.stat().st_mtime >= started - 1 and "синхрон" not in x.name]
        produced = max(cands, key=lambda x: x.stat().st_mtime) if cands else None
    if rc != 0 and not produced:
        raise RuntimeError("Codex завершился с ошибкой, подробности в .vg/codex.log")
    if not produced:
        raise RuntimeError("Codex закончил, но XML не появился. Ответ Codex: .vg/codex_last.txt")
    if media_min > 1 and active[0] > 30:
        learn("cut_s_per_min", max(0.5, (active[0] - rr["cut_fixed"]) / media_min))
    with j.lock:
        j.d["outputs"]["cut_xml"] = str(produced)
    j.stage("cut", pct=100.0, eta=0, done=True, msg=produced.name)


def _cut_cli(j: Job, d: Path, engine: str, transcript: Path | None, offset: float, out_xml: Path) -> None:
    """Grok / Claude Code on this computer: the same prompt as Codex (the agent reads the files, writes the XML)."""
    from . import grok
    prompt = build_cut_prompt(j, transcript, offset, out_xml)
    pf = d / ".vg" / "cut_prompt.md"
    pf.write_text(prompt, encoding="utf-8")
    media_min = float(j.d.get("audio_min") or 0) or 30.0
    rr = rates()
    expect = rr["cut_fixed"] + rr["cut_s_per_min"] * media_min
    started = time.time()
    name = "Grok" if engine == "grok" else "Claude Code"
    stop, th, active = _ticker(j, expect, f"{name} нарезает…")
    try:
        if engine == "grok":
            cmd, stdin = [grok.binary(), "--prompt-file", str(pf), "--output-format", "streaming-json",
                          "--permission-mode", grok.PERMISSION_MODE, "--cwd", str(d)], None
        else:
            cmd, stdin = [claude_cli(), "-p", "--permission-mode", "acceptEdits", "--output-format", "text"], prompt
        rc = _run_tool(j, "cut", cmd, str(d), lambda line: None, stdin_text=stdin, log_path=d / ".vg" / f"{engine}.log")
    finally:
        stop.set()
        th.join(2)
    produced = out_xml if out_xml.exists() and out_xml.stat().st_mtime >= started - 1 else None
    if not produced:
        cands = [x for x in d.glob("*.xml") if x.stat().st_mtime >= started - 1 and "синхрон" not in x.name]
        produced = max(cands, key=lambda x: x.stat().st_mtime) if cands else None
    if not produced:
        raise RuntimeError(f"{name} закончил{'' if rc == 0 else ' с ошибкой'}, но XML не появился: .vg/{engine}.log")
    if media_min > 1 and active[0] > 30:
        learn("cut_s_per_min", max(0.5, (active[0] - rr["cut_fixed"]) / media_min))
    with j.lock:
        j.d["outputs"]["cut_xml"] = str(produced)
    j.stage("cut", pct=100.0, eta=0, done=True, msg=f"{produced.name} · {name}")


def _cut_local(j: Job, d: Path, model: str, transcript: Path | None, out_xml: Path) -> None:
    """A downloaded local model: no tools, so it gets the transcript in the prompt and answers with a cut list (JSON);
    VG builds the Premiere XML itself — the path Claude in the VM uses without a skill."""
    from . import local_agent, local_llm
    rep_ = read_json(d / ".vg" / "sync.json", {})
    files = rep_.get("files") or []
    aud = [f for f in files if f.get("kind") == "audio"] or files
    main = max(aud, key=lambda f: f.get("duration", 0), default={})
    t_off = float(main.get("start_sec") or 0)
    k = float(main.get("drift_ppm") or 0) * 1e-6
    prompt = build_cut_prompt(j, transcript, t_off, out_xml, for_claude=True)
    (d / ".vg" / "cut_prompt.md").write_text(prompt, encoding="utf-8")
    label = local_llm.CATALOG[model]["label"]
    j.stage("cut", pct=0.0, eta=None, msg=f"Загружаю {label}…")
    url = local_llm.ensure(model)
    media_min = float(j.d.get("audio_min") or 0) or 30.0
    stop, th, _active = _ticker(j, 120 + 20 * media_min, f"{label} нарезает (локально)…")
    try:
        body = {"model": "default_model", "messages": [{"role": "user", "content": prompt}], "max_tokens": 8192,
                "temperature": 0.3}
        if local_llm.CATALOG[model].get("family") == "harmony":
            body["chat_template_kwargs"] = {"reasoning_effort": "medium"}
        req = urllib.request.Request(url + "/v1/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with local_llm.use(), urllib.request.urlopen(req, timeout=3600) as r:
            msg = (json.loads(r.read().decode()).get("choices") or [{}])[0].get("message") or {}
    finally:
        stop.set()
        th.join(2)
    answer = local_agent.parse_harmony(msg.get("content") or "")["final"] or (msg.get("content") or "")
    (d / ".vg" / "local_answer.txt").write_text(answer, encoding="utf-8")
    m = re.search(r"\{.*\}", answer, re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except Exception:
        data = {}
    segs = []
    for s_ in data.get("segments") or []:
        a, b = _tc_parse(s_.get("start")), _tc_parse(s_.get("end"))
        if a is not None and b is not None and b > a:
            segs.append((t_off + a * (1 + k), t_off + b * (1 + k)))
    if not segs:
        raise RuntimeError(f"{label} ответила без кусков монтажа. Ответ: .vg/local_answer.txt")
    info = ve_reels.build_reels_xml(Path(j.d["outputs"]["sync_xml"]), rep_, segs, out_xml, out_xml.stem,
                                    ref="sync", gap_sec=0.0, label="Кусок")
    with j.lock:
        j.d["outputs"]["cut_xml"] = str(out_xml)
        if data.get("notes"):
            j.d["cut_notes"] = str(data["notes"])[:2000]
    j.stage("cut", pct=100.0, eta=0, done=True, msg=f"{out_xml.name} · {info['reels']} кусков · {label}")


def _parse_text(text: str) -> dict:
    """The local «распознаватель» (Qwen 4B) first; else Claude in the VM when it is already up (no booting Windows just
    for a phrase), then Codex, then the rules."""
    try:
        from . import ve_route
        if ve_route.ready()[0]:
            p = parse_llm(text, lambda pr: ve_route.ask(pr, timeout=90))
            if p:
                return p
    except Exception as e:  # noqa: BLE001
        log("[ve] local parse failed:", e)
    try:
        st = cut_backend(probe_guest=False, where="vm")        # parsing a phrase: only an already running VM
        vm = st.get("vm")
        cl = (st.get("claude") or {})
        if vm and vm["state"] == "running" and st["vpn"]["ok"] and cl.get("ok") and cl.get("cred"):
            p = parse_llm(text, lambda pr: ve_llm.claude_ask(vm["name"], pr, timeout=120, tag="parse"))
            if p:
                return p
    except Exception as e:  # noqa: BLE001
        log("[ve] claude parse failed:", e)
    return parse(text) if codex_logged_in() else parse_heuristic(text)


def llm_parse_ready() -> bool:
    try:
        st = cut_backend(probe_guest=False, where="vm")
        cl = st.get("claude") or {}
        if st.get("vm") and st["vm"]["state"] == "running" and st["vpn"]["ok"] and cl.get("ok") and cl.get("cred"):
            return True
    except Exception:
        pass
    return codex_logged_in()


def run_job(j: Job) -> None:
    try:
        if j.d["stage"] == "parse":
            text = j.d["text"]
            parsed = _parse_text(text)
            with j.lock:
                j.d["parsed"] = parsed
                j.d["plan"] = parsed.get("plan") or default_plan()
                j.d["stages"] = {x["id"]: {"pct": 0.0, "eta": None, "msg": "", "done": False} for x in j.d["plan"]}
            _make_dir(j)
            j.set(stage="download", state="running")
        if not Path(j.d["dir"]).exists() and j.drive_ok():
            raise ve_dl.FatalError("Папку проекта удалили")
        for step in j.d["plan"]:
            st = step["id"]
            if j.d["stages"][st]["done"]:
                continue
            j.set(stage=st, state="running", error=None)
            if step["kind"] == "sync":
                stage_sync(j, step)
            elif step["kind"] == "reels":
                stage_reels(j, step)
            else:
                {"download": stage_download, "cut": stage_cut}[step["kind"]](j)
            j.note(None)
        j.set(stage="done", state="done", note=None)
        log("[ve] done", j.id, j.d.get("dir"))
    except ve_dl.Cancelled:
        return
    except Exception as exc:  # noqa: BLE001
        log("[ve] job failed", j.id, repr(exc))
        j.set(state="error", error=str(exc) or exc.__class__.__name__, note=None)
    finally:
        j.proc = None
        j.save()


def start_thread(j: Job) -> None:
    if j.thread and j.thread.is_alive():
        return
    j.cancel_ev.clear()
    j.thread = threading.Thread(target=run_job, args=(j,), name=f"ve-{j.id}", daemon=True)
    j.thread.start()


# ------------------------------------------------------------------ controls
def pause(j: Job) -> None:
    j.resume_ev.clear()
    _signal(j.proc, "stop")
    j.set(paused=True)


def resume(j: Job) -> None:
    j.set(paused=False)
    for e in j.etas.values():
        e.reset()
    _signal(j.proc, "cont")
    j.resume_ev.set()


def reset(j: Job) -> None:
    """Stop everything of this project and delete its folder (only a folder VG created itself)."""
    log("[ve] reset", j.id, j.d.get("dir"))
    j.cancel_ev.set()
    j.resume_ev.set()
    if j.proc is not None:
        _signal(j.proc, "cont")
        _signal(j.proc, "kill")
    if j.thread and j.thread.is_alive():
        j.thread.join(15)
    d = Path(j.d["dir"]) if j.d.get("dir") else None
    if d and d.exists() and read_json(d / ".vg" / "project.json", {}).get("id") == j.id:
        shutil.rmtree(d, ignore_errors=True)
        try:
            if d.parent.exists() and not any(x for x in d.parent.iterdir() if x.name != ".DS_Store"):
                shutil.rmtree(d.parent, ignore_errors=True)
        except Exception:
            pass
    with _lock:
        JOBS.pop(j.id, None)
    (JOBS_DIR / f"{j.id}.json").unlink(missing_ok=True)
    HIST.remove(j.id)


def retry(j: Job) -> None:
    if j.d["state"] == "waiting":
        j.d["retry_now"] = True
        return
    if j.d["state"] == "error":
        if VPN_CUT in str(j.d.get("error") or ""):
            from . import ve_guard
            if ve_guard.interrupted():      # Windows still asleep after the kill-switch: wake it only with CA
                threading.Thread(target=ve_guard.restore, daemon=True).start()
        st = j.d.get("stage")
        if st in j.d["stages"]:
            j.d["stages"][st].update(done=False, pct=0.0, eta=None, msg="")
        j.set(state="running", error=None)
        start_thread(j)


# ------------------------------------------------------------------ background monitor: wake-up, caffeinate, prune
def _monitor() -> None:
    global _caff
    last_wall, last_mono = time.time(), time.monotonic()
    while True:
        time.sleep(2)
        wall, mono = time.time(), time.monotonic()
        if (wall - last_wall) - (mono - last_mono) > 8 or wall - last_wall > 20:
            KICK[0] += 1  # the Mac slept: reconnect downloads right away
            log("[ve] wake-up detected, reconnecting")
            for j in list(JOBS.values()):
                for e in j.etas.values():
                    e.reset()
        last_wall, last_mono = wall, mono
        active = any(j.d["state"] in ("running", "parsing") and not j.d.get("paused") for j in list(JOBS.values()))
        if IS_WIN:
            _keep_awake_win(active)
            continue
        try:
            if active and (_caff is None or _caff.poll() is not None) and which("caffeinate"):
                # -i: no idle sleep while projects run; closing the lid still sleeps (jobs then just wait)
                _caff = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
            elif not active and _caff is not None and _caff.poll() is None:
                _caff.terminate()
                _caff = None
        except Exception:
            pass


_awake = [False]


def _keep_awake_win(active: bool) -> None:
    """Windows counterpart of caffeinate -i: no idle sleep while projects run (set from the long-lived monitor thread)."""
    if active == _awake[0]:
        return
    try:
        import ctypes
        # ES_CONTINUOUS | ES_SYSTEM_REQUIRED while active, ES_CONTINUOUS alone clears it
        ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(0x80000000 | (0x00000001 if active else 0)))
        _awake[0] = active
    except Exception:  # noqa: BLE001
        pass


def start() -> None:
    ensure_prompt()
    for f in sorted(JOBS_DIR.glob("*.json")):
        d = read_json(f, None)
        if not isinstance(d, dict) or "id" not in d:
            continue
        j = Job(d)
        if d.get("dir") and not Path(d["dir"]).exists() and path_available(d.get("root")):
            f.unlink(missing_ok=True)  # folder was deleted: forget the job
            continue
        JOBS[j.id] = j
        if d.get("state") in ("running", "parsing", "waiting"):
            start_thread(j)
    ve_task.load_all()
    threading.Thread(target=_monitor, name="ve-monitor", daemon=True).start()
    threading.Thread(target=_llm_watch, name="ve-llm", daemon=True).start()


LLM_SNAP: dict = {}


def _llm_snapshot() -> dict:
    st = cut_backend(probe_guest=False, where="vm")             # the VM / VPN watch (CC chats, parse)
    vm, cl, vpn = st.get("vm") or {}, st.get("claude") or {}, st.get("vpn") or {}
    return {"backend": st.get("backend"), "vm": vm.get("name"), "vm_state": vm.get("state"),
            "claude": bool(cl.get("ok")), "claude_cred": bool(cl.get("cred")), "country": vpn.get("country"),
            "vpn_ok": bool(vpn.get("ok")), "vpn": vpn.get("vpn"), "vpn_word": vpn.get("word"), "codex": (st.get("codex") or {}).get("logged_in"),
            "t": time.time()}


def _llm_watch() -> None:
    """Cut-backend snapshot for the UI (state polling must never wait on the network or on prlctl)."""
    while True:
        try:
            snap = _llm_snapshot()
            LLM_SNAP.clear()
            LLM_SNAP.update(snap)
        except Exception as e:  # noqa: BLE001
            log("[ve] llm snapshot failed:", e)
        time.sleep(15)


def shutdown() -> None:
    ve_task.shutdown()
    for j in list(JOBS.values()):
        j.cancel_ev.set()
        j.resume_ev.set()
        if j.proc is not None:
            _signal(j.proc, "cont")
            _signal(j.proc, "term")
        j.save()
    if _caff is not None and _caff.poll() is None:
        _caff.terminate()


def busy() -> bool:
    return any(j.d["state"] in ("running", "parsing") and not j.d.get("paused") for j in list(JOBS.values())) or ve_task.busy()


def history_items() -> list[dict]:
    out = []
    for e in HIST.all():
        p = e.get("path")
        if p and Path(p).exists():
            out.append({**e, "exists": True})
        elif p and volume_of(p) and not os.path.ismount(volume_of(p)):
            out.append({**e, "exists": False, "offline": True})  # drive unplugged: keep, show as offline
        else:
            HIST.remove(e.get("id"))
    return out


# ------------------------------------------------------------------ routes
def _job_or_404(jid: str):
    j = JOBS.get(jid)
    if not j:
        return None, (jsonify(ok=False, error="Проект не найден"), 404)
    return j, None


@bp.get("/api/state")
def api_state():
    for j in list(JOBS.values()):  # finished project whose folder was deleted by hand: forget it
        if j.d["state"] in ("done", "error") and j.d.get("dir") and not Path(j.d["dir"]).exists() and j.drive_ok():
            with _lock:
                JOBS.pop(j.id, None)
            (JOBS_DIR / f"{j.id}.json").unlink(missing_ok=True)
    jobs = sorted((j for j in JOBS.values() if not j.d.get("dismissed")), key=lambda j: j.d["created"])
    # ui.json: remote UI pokes used for verification screenshots ({"toggle": n} expands/collapses the top card)
    return jsonify(ok=True, jobs=[j.pub() for j in jobs], tasks=ve_task.public_list(), base=base_info(), ui=read_json(DATA / "ui.json", {}),
                   codex={"installed": bool(codex_bin()), "logged_in": codex_logged_in()}, llm=dict(LLM_SNAP),
                   prompt={"path": str(PROMPT), "ready": prompt_ready()},
                   mic=mic_available())


@bp.post("/api/submit")
def api_submit():
    body = request.get_json(silent=True) or {}
    text = (body.get("text") or "").strip()
    inputs = [str(x) for x in (body.get("inputs") or [])]
    mode = body.get("mode") or "auto"            # auto | task | pipeline
    want = mode == "task" or (mode == "auto" and ve_task.wants_task(text, inputs))
    routed = False
    if not want and mode == "auto" and text:
        from . import ve_route                    # the local «распознаватель» decides: VG steps or a Claude Code podcast cut
        routed = ve_route.ready()[0]
    if want or routed:
        if not text and not inputs:
            return jsonify(ok=False, error="Напиши задачу и добавь файлы, папку или ссылку")
        t = ve_task.new_task(text, inputs)
        if routed:
            t.d["auto_route"] = True
        ve_task.plan_async(t, "auto")
        if t.d.get("moved_to") and t.d["moved_to"] in JOBS:
            return jsonify(ok=True, job=JOBS[t.d["moved_to"]].pub(), heuristic=False)
        return jsonify(ok=True, task=t.pub())
    if not text:
        return jsonify(ok=False, error="Вставь ссылку и напиши, что это за проект")
    h = parse_heuristic(text)
    if not h["links"]:
        return jsonify(ok=False, error="Не вижу ссылки или файлов. Добавь файлы / папку (+ или перетащи) или вставь ссылку")
    active = [j for j in JOBS.values() if j.d["state"] in ("running", "parsing", "waiting") and not j.d.get("dismissed")]
    if len(active) >= 4:
        return jsonify(ok=False, error="Уже идут 4 проекта, дождись одного или поставь на паузу")
    j = new_job(text)
    start_thread(j)
    return jsonify(ok=True, job=j.pub(), heuristic=not llm_parse_ready())


@bp.post("/api/job/<jid>/<action>")
def api_action(jid, action):
    j, err = _job_or_404(jid)
    if err:
        return err
    if action == "pause":
        pause(j)
    elif action == "resume":
        resume(j)
    elif action == "reset":
        threading.Thread(target=reset, args=(j,), daemon=True).start()
        return jsonify(ok=True)
    elif action == "retry":
        retry(j)
    elif action == "dismiss":
        j.set(dismissed=True)
    elif action == "where":
        # this project only (Dima, 2026-12-07): move its Claude Code cut PC <-> Mac without touching the setting; a
        # waiting cut re-checks at once, a running one keeps going (the choice applies to its next try)
        w = (request.get_json(silent=True) or {}).get("where") or ""
        if w and w != "auto" and w not in [x["key"] for x in cut_wheres()]:
            return jsonify(ok=False, error="такого места нет"), 400
        j.set(cut_where=None if w in ("", "default") else w)
        j.d["retry_now"] = True
    elif action == "open":
        p = j.d.get("dir")
        if p and Path(p).exists():
            open_path(p)
    else:
        return jsonify(ok=False, error="unknown action"), 400
    return jsonify(ok=True, job=j.pub() if j.id in JOBS else None)


@bp.post("/api/recheck")
def api_recheck():
    """Window got focus: re-check Codex login / cutting prompt for waiting projects right away."""
    for j in list(JOBS.values()):
        if j.d["state"] == "waiting":
            j.d["retry_now"] = True
    return jsonify(ok=True)


@bp.get("/api/settings")
def api_settings():
    st = cut_backend(force=bool(request.args.get("force")), probe_guest=True, where="vm")   # the «Claude в Windows» row
    return jsonify(ok=True, base=base_info(), prompt={"path": str(PROMPT), "ready": prompt_ready()},
                   codex=st["codex"], llm=st, cut=cut_pub())


_SK_SCAN = threading.Lock()


@bp.post("/api/skills/rescan")
def api_skills_rescan():
    """Settings opened: re-read the skill list from Windows (only if it is already running), so new/updated skills show.
    Fresh cache (<60 s) or a scan already going -> just the current list."""
    from . import cc
    err = None
    ts = (read_json(cc.SKILLS, {}) or {}).get("ts") or 0
    if time.time() - ts > 60 and _SK_SCAN.acquire(blocking=False):
        try:
            cc.skills_scan()
        except Exception as e:  # noqa: BLE001  (Windows off, VPN gate…): keep the old list
            err = str(e)
        finally:
            _SK_SCAN.release()
    ts = (read_json(cc.SKILLS, {}) or {}).get("ts") or 0
    return jsonify(ok=True, cut=cut_pub(), scan_ts=ts, error=err)


def cut_pub() -> dict:
    items = _skill_items()
    names, seen = [], set()
    for i in items:
        if i.get("name") and i["name"] not in seen:
            seen.add(i["name"])
            names.append({"name": i["name"], "source": i.get("source"), "description": (i.get("description") or "")[:200]})
    return dict(cut_conf(), skill=cut_skill(items), auto=auto_cut_skill(items), skills=names, engine=cut_engine(),
                engines=cut_engines(), where=cut_where(), wheres=cut_wheres())


@bp.post("/api/settings")
def api_settings_set():
    b = (request.get_json(silent=True) or {}).get("base")
    if b is not None:
        b = str(b).strip()
        if b and not Path(b).is_dir():
            return jsonify(ok=False, error="Папка не найдена")
        save_settings(base=b)
    body = request.get_json(silent=True) or {}
    upd = {}
    if body.get("cut_engine") and any(x["key"] == body["cut_engine"] for x in cut_engines()):
        upd["cut_engine"] = body["cut_engine"]
    if body.get("cut_where") and any(x["key"] == body["cut_where"] for x in cut_wheres()):
        upd["cut_where"] = body["cut_where"]
    if "cut_skill" in body:
        upd["cut_skill"] = str(body["cut_skill"] or "").strip()
    if body.get("cut_model") in CUT_MODELS:
        upd["cut_model"] = body["cut_model"]
    if body.get("cut_effort") in CUT_EFFORTS:
        upd["cut_effort"] = body["cut_effort"]
    if upd:
        save_settings(**upd)
    return jsonify(ok=True, base=base_info(), cut=cut_pub())


@bp.post("/api/open-path")
def api_open_path():
    p = (request.get_json(silent=True) or {}).get("path") or ""
    if p == "prompt":
        ensure_prompt()
        open_text(PROMPT)
    elif p and Path(p).exists():
        open_path(p)
    return jsonify(ok=True)


@bp.post("/api/codex-login")
def api_codex_login():
    """Open Terminal (cmd on Windows) with `codex login` (the user finishes it in the browser)."""
    b = codex_bin()
    if not b:
        return jsonify(ok=False, error="Codex не установлен")
    run_in_terminal(f'"{b}" login' if IS_WIN and " " in b else f"{b} login")
    return jsonify(ok=True)


# ------------------------------------------------------------------ voice command (helper app + GigaAM)
MIC_APP = Path(__file__).resolve().parent.parent / "helpers" / "VG Mic.app"
MIC_DIR = DATA / "mic"
_mic: dict = {}


def mic_available() -> bool:
    return not IS_WIN and MIC_APP.exists()      # the recorder helper is a macOS app (Settings → Доступы probes it)


def _warm_gm() -> None:
    try:  # warm the GigaAM model up while the user talks
        from . import gm
        threading.Thread(target=gm.ensure_worker, daemon=True).start()
    except Exception:
        pass


def _gm_installed() -> bool:
    try:
        from . import setup
        if (setup.JOBS.get("gm") or {}).get("state") in ("queued", "running"):     # a worker now would download the model twice
            return False
        return setup.gm_complete()
    except Exception:
        return False


def voice_setup(start: bool = True) -> str:
    """"" = speech can be recognised here. Otherwise what is missing gets installed and this says how far it is. On every
    system (2026-12-24: the Mac had no such check — a fresh Mac recorded, waited 90 s for an engine it didn't have and gave
    an error)."""
    need = [k for k, ok in (("tools", which("ffmpeg")), ("gm", _gm_installed())) if not ok]
    if not need:
        return ""
    from . import setup
    jobs = [setup.JOBS.get(k) or {} for k in need]
    run = next((j for j in jobs if j.get("state") == "running"), None)
    what = "распознавание речи"
    if run or any(j.get("state") == "queued" for j in jobs):
        return f"Ставлю {what}: {int((run or {}).get('pct') or 0)}%. Когда закончится, нажми микрофон ещё раз"
    err = next((str(j["error"]) for j in jobs if j.get("error")), "")
    if not start:
        return f"Не получилось поставить {what}: {err}" if err else f"Нужно поставить {what}"
    log("[mic] installing", need)
    setup.enqueue(need)
    return f"Ставлю {what} (около 1,3 ГБ, один раз). Когда закончится, нажми микрофон ещё раз" + (f". Прошлая попытка: {err}" if err else "")


@bp.post("/api/mic/start")
def api_mic_start():
    if IS_WIN:
        # Windows: the window (WebView2) records itself (getUserMedia + MediaRecorder) and posts the audio to
        # /api/mic/upload; GigaAM transcribes it the same way as on the Mac. Only callers that can record say web=1.
        if not (request.get_json(silent=True) or {}).get("web"):
            return jsonify(ok=False, error="Голосовой ввод здесь пока не работает. Можно надиктовать "
                                           "встроенным голосовым вводом Windows (Win + H)")
        why = voice_setup()
        if why:
            return jsonify(ok=False, wait=True, error=why)
        _mic.clear()
        _warm_gm()
        return jsonify(ok=True, web=True)
    if not mic_available():
        return jsonify(ok=False, error="Микрофон ещё не подключён. Пока можно надиктовать через диктовку macOS (дважды Fn)")
    why = voice_setup()
    if why:
        return jsonify(ok=False, wait=True, error=why)
    MIC_DIR.mkdir(parents=True, exist_ok=True)
    for f in MIC_DIR.iterdir():
        f.unlink(missing_ok=True)
    rid = uuid.uuid4().hex[:8]
    wav, stopf = MIC_DIR / f"{rid}.wav", MIC_DIR / f"{rid}.stop"
    subprocess.Popen(["open", "-g", "-n", "-a", str(MIC_APP), "--args", str(wav), str(stopf)])
    _mic.update(id=rid, wav=wav, stop=stopf, t=time.time())
    _warm_gm()
    return jsonify(ok=True, id=rid)


TS_MARK = re.compile(r"\[\s*\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?\s*(?:[-–—>]+\s*\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?\s*)?\]\s*")


def dictation_text(raw: str) -> str:
    """GigaAM text for the chat input: no [hh:mm:ss] / [mm:ss] / [a -> b] markers anywhere, one plain line."""
    t = TS_MARK.sub(" ", str(raw or ""))
    return re.sub(r"\s+", " ", t).strip()


@bp.post("/api/mic/stop")
def api_mic_stop():
    if not _mic:
        return jsonify(ok=False, error="Запись не идёт")
    wav, stopf = _mic["wav"], _mic["stop"]
    stopf.write_text("stop")
    done = Path(str(wav) + ".done")
    denied = Path(str(wav) + ".denied")
    t0 = time.time()
    while time.time() - t0 < 8 and not done.exists() and not denied.exists():
        time.sleep(0.1)
    _mic.clear()
    if denied.exists():
        return jsonify(ok=False, error="Нет доступа к микрофону: Настройки → Конфиденциальность → Микрофон → VG Mic")
    if not wav.exists() or wav.stat().st_size < 4000:
        return jsonify(ok=False, error="Запись пустая")
    return _mic_transcribe(wav)


@bp.post("/api/mic/upload")
def api_mic_upload():
    """Windows: the audio the window recorded (webm/opus or ogg) -> 16 kHz mono WAV (ffmpeg) -> GigaAM -> text."""
    data = request.get_data(cache=False) or b""
    if len(data) < 2000:
        return jsonify(ok=False, error="Запись пустая")
    MIC_DIR.mkdir(parents=True, exist_ok=True)
    for f in MIC_DIR.iterdir():
        f.unlink(missing_ok=True)
    rid = uuid.uuid4().hex[:8]
    ctype = (request.content_type or "").lower()
    src = MIC_DIR / f"{rid}.{'ogg' if 'ogg' in ctype else 'mp4' if 'mp4' in ctype else 'wav' if 'wav' in ctype else 'webm'}"
    src.write_bytes(data)
    wav = MIC_DIR / f"{rid}.wav"
    ff = which("ffmpeg")
    if src.suffix != ".wav":
        if not ff:
            src.unlink(missing_ok=True)
            return jsonify(ok=False, error="Не найден ffmpeg — переустанови VG")
        try:
            r = subprocess.run([ff, "-hide_banner", "-nostdin", "-v", "error", "-y", "-i", str(src), "-ac", "1", "-ar", "16000",
                                str(wav)], capture_output=True, timeout=60, **UTF8, **quiet_kw())
        except Exception as e:  # noqa: BLE001
            r = None
            log("[mic] ffmpeg:", e)
        src.unlink(missing_ok=True)
        if r is None or r.returncode != 0 or not wav.exists():
            return jsonify(ok=False, error="Не получилось прочитать запись")
    if wav.stat().st_size < 4000:
        wav.unlink(missing_ok=True)
        return jsonify(ok=False, error="Запись пустая")
    return _mic_transcribe(wav)


def _mic_transcribe(wav: Path):
    """GigaAM (GM mode's worker) -> {"ok", "text"} for the input line."""
    from . import gm
    t0 = time.time()
    jid = None
    gm.crashes(reset=True)
    while time.time() - t0 < 90:
        try:
            r = gm._call("POST", "/api/transcribe", json={"path": str(wav)})
            if r.status_code == 200 and r.json().get("ok"):
                jid = r.json()["job_id"]
                break
            err = r.json().get("error") or ""
            if err and "загружается" not in err and "Уже идёт" not in err:      # the model itself failed: waiting won't help
                log("[mic] gigaam:", err[:300])
                return jsonify(ok=False, error="GigaAM: " + err[:200])
        except Exception:
            pass
        if gm.crashes() >= 3:       # 2026-12-23: it died on every start and the user waited 90 s for nothing
            log("[mic] the GigaAM worker keeps crashing, see the traceback above")
            return jsonify(ok=False, error="Распознавание речи не запускается, подробности в журнале VG")
        time.sleep(0.5)
    if not jid:
        return jsonify(ok=False, error="GigaAM занят или не запустился, попробуй ещё раз")
    while time.time() - t0 < 180:
        time.sleep(0.4)
        try:
            jj = gm._call("GET", f"/api/job/{jid}", timeout=5).json().get("job") or {}
        except Exception:
            continue
        if jj.get("status") == "done":
            text = dictation_text(jj.get("text") or "")
            gm.remove(jid)
            wav.unlink(missing_ok=True)
            return jsonify(ok=True, text=text)
        if jj.get("status") == "error":
            gm.remove(jid)
            return jsonify(ok=False, error=jj.get("error") or "Не получилось расшифровать")
    return jsonify(ok=False, error="Расшифровка заняла слишком долго")


@bp.post("/api/mic/cancel")
def api_mic_cancel():
    if _mic:
        _mic["stop"].write_text("stop")
        _mic.clear()
    return jsonify(ok=True)
