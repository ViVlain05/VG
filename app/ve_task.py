"""VE «Задача» (HIV-7 v28): task text + inputs (files / folders / links) -> plan (shown, editable) -> run with progress.

State: ~/Library/Application Support/VG/ve/tasks/<id>.json. Output: a new folder next to the sources
(«VG <задача> <дата>», one sub-folder per step) or a folder Dmitry picks. Sources are never written, moved or deleted.
Heavy steps wait while Premiere / AE / AME / the VM render (img.render_busy; on Windows ve_os.win_render_busy) unless
Dmitry presses «Всё равно запустить».
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from flask import jsonify, request

from . import ve_actions as A
from . import ve_plan as PL
from .common import HOME, SUP, log, open_path, read_json, write_json
from .ve_os import IS_WIN, UTF8, quiet_kw

TASKS_DIR = SUP / "ve" / "tasks"
TASKS: dict[str, "Task"] = {}
_lock = threading.RLock()
PODCAST_RE = re.compile(r"подкаст\w*|гост[ьяи]\w*|выпуск\w*|интервью|говорящ\w*\s+голов\w*|клиент\w*|тизер\w*|рилс\w*\s+по", re.I)
TASK_ONLY = {"topaz_video", "convert", "compress", "extract_audio", "normalize_audio", "speed", "frames", "cut", "split_parts",
             "remove_silence", "concat", "blender", "open_in_app", "transcribe", "chapters", "summary"}
TEXT_ONLY = {"chapters", "summary"}         # «выжимка / таймкоды по ссылке» is a task even with podcast words in it
TEXT_STEPS = {"transcribe", "chapters", "summary"}
PATH_RE = re.compile(r"(?:(?<=\s)|^)(~?/(?:[^\s\"'«»]|\\ )+)")
QPATH_RE = re.compile(r"['\"«‘“]((?:~|/)[^'\"»’”\n]+)['\"»’”]")
# Windows: C:\Папка\файл.mp4, \\server\share\..., or a quoted path with spaces
WIN_PATH_RE = re.compile(r"[\"«]([A-Za-z]:[\\/][^\"»]+|\\\\[^\"»]+)[\"»]|(?:(?<=\s)|^)([A-Za-z]:[\\/][^\s\"'«»]*|\\\\[^\s\"'«»]+)")
RENDER_BUSY = None          # tests: callable -> None | {"app": ...}
WAIT_POLL = 5.0


def render_busy():
    if RENDER_BUSY is not None:
        return RENDER_BUSY()
    if IS_WIN:                  # img.render_busy measures with pgrep/ps (Mac): the same rule via GetProcessTimes
        from .ve_os import win_render_busy
        try:
            return win_render_busy()
        except Exception:  # noqa: BLE001
            return None
    from . import img
    try:
        return img.render_busy()
    except Exception:  # noqa: BLE001
        return None


def paths_in_text(text: str) -> list[str]:
    out = []
    if IS_WIN:
        for m in WIN_PATH_RE.finditer(text or ""):
            p = (m.group(1) or m.group(2) or "").rstrip(".,;)")
            if p and os.path.exists(p) and p not in out:
                out.append(p)
        return out
    for m in QPATH_RE.finditer(text or ""):            # Finder/Terminal drag: '/Volumes/Диск/Папка с пробелами'
        p = os.path.expanduser(m.group(1).strip())
        if os.path.exists(p) and p not in out:
            out.append(p)
    for m in PATH_RE.finditer(text or ""):
        p = os.path.expanduser(m.group(1).replace("\\ ", " ").rstrip(".,;)'\"»"))
        if not os.path.exists(p):                     # an unquoted path with spaces: grow it word by word
            rest = (text or "")[m.end():].lstrip().split(" ")
            for k in range(1, min(8, len(rest)) + 1):
                q = (p + " " + " ".join(rest[:k])).rstrip(".,;)'\"»")
                if os.path.exists(q):
                    p = q
                    break
        if os.path.exists(p) and p not in out and not any(p.startswith(x) or x.startswith(p) for x in out):
            out.append(p)
    return out


def wants_task(text: str, inputs: list) -> bool:
    """Route a VE submit: local inputs -> always a task; links -> task only for clear library actions and no podcast words."""
    if inputs or paths_in_text(text):
        return True
    links = PL.URL_RE.findall(text or "")
    if not links:
        return bool(PL.rules_plan(text)["steps"])
    r = PL.rules_plan(text)
    explicit = {s["action"] for s in r["steps"]}
    if explicit & TEXT_ONLY:
        return True
    if PODCAST_RE.search(text or ""):
        return False
    if "split_silence" in explicit and not re.search(r"по\s+(?:паузам|тишине)|по\s+фразам", text, re.I):
        explicit.discard("split_silence")
    return bool(explicit & TASK_ONLY)


# ------------------------------------------------------------------------------------------------ brains
def brains() -> dict:
    """Which planners are usable right now without booting Windows or loading a big model."""
    out = {"rules": {"label": "Правила VG", "ready": True}}
    try:
        from . import ve_route
        ok, why = ve_route.ready()
        out["router"] = {"label": ve_route.LABEL, "ready": ok, "why": why}
    except Exception as e:  # noqa: BLE001
        out["router"] = {"label": "Локальная нейронка", "ready": False, "why": str(e)}
    try:
        from . import ve
        snap = dict(ve.LLM_SNAP)
        out["claude"] = {"label": "Claude (Windows)", "ready": bool(snap.get("vm_state") == "running" and snap.get("vpn_ok")
                                                                       and snap.get("claude") and snap.get("claude_cred")),
                         "vm": snap.get("vm")}
        out["codex"] = {"label": "Codex", "ready": bool(snap.get("codex"))}
    except Exception:  # noqa: BLE001
        out["claude"] = {"label": "Claude (Windows)", "ready": False}
        out["codex"] = {"label": "Codex", "ready": False}
    loc = local_loaded()
    out["local"] = {"label": loc["label"] if loc else "Локальная модель", "ready": bool(loc)}
    can, why = local_loadable()
    out["local_load"] = {"label": "gpt-oss-20b (загрузить)", "ready": can, "why": why}
    return out


def local_loaded() -> dict | None:
    try:
        from . import cline_llm
        if cline_llm.running():
            return {"base": "http://127.0.0.1:47621/v1", "model": "qwen3.6-27b-local", "label": "Qwen3.6-27B (уже в памяти)", "thinking": False}
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import local_llm
        st = local_llm.status()
        if st.get("state") == "ready" and st.get("url"):
            fam = local_llm.CATALOG.get(st.get("model") or "", {}).get("family")
            return {"base": st["url"] + "/v1", "model": "default_model", "label": f"{local_llm.CATALOG[st['model']]['label']} (уже в памяти)",
                    "thinking": False if fam == "qwen" else None}
    except Exception:  # noqa: BLE001
        pass
    return None


def local_loadable() -> tuple[bool, str]:
    try:
        from . import cline_llm, img, local_llm
        if cline_llm.running():
            return False, "в памяти Qwen для Cline"
        if not local_llm._complete(local_llm.model_dir("gpt-oss-20b")):
            return False, "gpt-oss-20b не скачана"
        m = img.memory()
        if (m.get("avail_gb") or 0) < 14:
            return False, f"мало свободной памяти ({m.get('avail_gb', 0):.0f} ГБ, нужно ~14)"
        if render_busy():
            return False, "идёт рендер"
        return True, ""
    except Exception as e:  # noqa: BLE001
        return False, str(e)


ASKERS: dict = {}           # tests: {"claude": fn(prompt)->text, "codex": ..., "local": ...}


def _ask(brain: str, prompt: str, timeout: float = 240) -> str:
    if brain in ASKERS:
        return ASKERS[brain](prompt)
    if brain == "claude":
        from . import ve, ve_llm
        st = ve.cut_backend(probe_guest=False)
        return ve_llm.claude_ask(st["vm"]["name"], prompt, timeout=timeout, tag="task")
    if brain == "codex":
        import tempfile
        from .ve_parse import SYS_PATH, codex_bin
        b = codex_bin()
        if not b:
            raise RuntimeError("Codex не установлен")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "last.txt"
            subprocess.run([b, "exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only", "-C", td,
                            "-c", 'model_reasoning_effort="low"', "--color", "never", "-o", str(out), "-"],
                           input=prompt, capture_output=True, text=True, timeout=timeout, env=dict(os.environ, PATH=SYS_PATH),
                           **UTF8, **quiet_kw())
            return out.read_text(encoding="utf-8") if out.exists() else ""
    if brain in ("local", "local_load"):
        loc = local_loaded()
        if not loc and brain == "local_load":
            from . import local_llm
            ok, why = local_loadable()
            if not ok:
                raise RuntimeError(why)
            url = local_llm.ensure("gpt-oss-20b")
            loc = {"base": url + "/v1", "model": "default_model", "thinking": None}
        if not loc:
            raise RuntimeError("локальная модель не загружена")
        return PL.openai_ask(loc["base"], loc["model"], prompt, thinking=loc.get("thinking"))
    raise RuntimeError(f"нет такого планировщика: {brain}")


# ------------------------------------------------------------------------------------------------ task
def _slug(text: str) -> str:
    t = PL.URL_RE.sub(" ", text or "")
    t = re.sub(r"[^\wёЁ\s-]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return (t[:38].rsplit(" ", 1)[0] if len(t) > 38 else t) or "задача"


PROJECT_RE = re.compile(r"(?:\b(?:в|во)\s+(?:папк[уеи]|проект)|\bпроект(?:\s+называется)?|\bпапк[ауи]\s+называется)\s+"
                        r"[«\"“']?([^«»\"“”',.;:!?\n]{2,40}?)[»\"”']?\s*(?=$|[,.;:!?\n]|\s+(?:(?:и|а|потом|затем|скачай|скачать|только)\b|https?://))",
                        re.I)


def project_name(text: str) -> str:
    """«скачай в папку для себя» -> «Для себя»: the card's title and the folder the task writes into."""
    m = PROJECT_RE.search(PL.URL_RE.sub(" ", text or ""))
    if not m:
        return ""
    n = re.sub(r"\s+", " ", m.group(1)).strip(" -")
    return n[:1].upper() + n[1:] if n else ""


FIRST_RE = re.compile(r"перв\w*\s+(?:(полчаса|час)|(\d+(?:[.,]\d+)?)\s*(минут\w*|мин\b|час\w*|ч\b))", re.I)


def first_minutes(text: str) -> float:
    """«только первые 20 минут» -> 20; «первый час» -> 60; «первые полчаса» -> 30; 0 = whole files."""
    m = FIRST_RE.search(text or "")
    if not m:
        return 0.0
    if m.group(1):
        return 30.0 if m.group(1).lower() == "полчаса" else 60.0
    v = float(m.group(2).replace(",", "."))
    return v * 60 if m.group(3).lower().startswith("ч") else v


def default_out(inputs: list[str], text: str) -> str:
    stamp = datetime.now().strftime("%d.%m %H-%M")
    name = project_name(text) or f"{A.OUT_PREFIX}{_slug(text)} {stamp}"
    if inputs:
        p = Path(os.path.expanduser(inputs[0]))
        base = p.parent             # a folder of sources too: the results go into a folder NEXT to it, not inside
    else:
        try:
            from . import ve
            b = ve.settings().get("base")
            base = Path(b) if b and ve.path_available(b) else HOME / "Downloads"
        except Exception:  # noqa: BLE001
            base = HOME / "Downloads"
        base = base / "VG Задачи"
    return str(base / A.safe_name(name))


# The result goes NEXT TO the source, no folder of its own (Dima, 2026-12-25: «чтобы я их не искал… Topaz так делает»).
# Only steps that give a few finished files: sync / XML refer to files by path, frames and splitting make dozens.
BESIDE = {"topaz_video", "cut", "remove_silence", "concat", "convert", "compress", "extract_audio", "normalize_audio", "speed",
          "transcribe", "chapters", "summary"}


def place(t: "Task") -> None:
    """Decide where the results go: next to the sources, or into a task folder."""
    d = t.d
    if d.get("out_custom"):
        return
    was, first = d.get("beside"), None
    if d.get("plan") and not d.get("project") and all(s["action"] in BESIDE for s in d["plan"]):
        first = next(iter(A.expand_inputs(d["inputs"]) or text_inputs(d["inputs"])), None)
    if first and os.access(first.parent, os.W_OK):
        p = Path(os.path.expanduser(d["inputs"][0]))
        d.update(beside=True, out_dir=str(p if p.is_dir() else first.parent))
    elif was:
        d.update(beside=False, out_dir=default_out(d["inputs"], d["text"]))


def stage_dir(d: dict) -> Path:
    """Work in progress: a hidden folder on the sources' disk; finished files are moved out of it, then it goes."""
    return Path(d["out_dir"]) / f".vg_{d['id']}"


def drop_stage(d: dict) -> None:
    if d.get("beside") and d.get("id"):
        shutil.rmtree(stage_dir(d), ignore_errors=True)


def move_beside(d: dict, stage: Path, results: list[str], sources: list[Path]) -> list[str]:
    srcs = sorted(sources, key=lambda s: -len(s.stem))
    moved: dict[str, str] = {}
    for r in results:
        p = Path(r)
        if stage not in p.parents or not p.exists():
            continue
        src = next((s for s in srcs if s.stem in p.stem), sources[0])
        dst = A.unique(src.parent / p.name)
        shutil.move(str(p), str(dst))
        moved[r] = str(dst)
        if A.kind_of(dst) != "other":
            A.mark_made(dst, src)
    for st in d["plan"]:
        for k in ("outputs", "media", "reports"):
            st[k] = [moved.get(x, x) for x in st.get(k) or [] if x in moved or stage not in Path(x).parents]
    shutil.rmtree(stage, ignore_errors=True)
    return [moved.get(r, r) for r in results]


class Task:
    def __init__(self, d: dict):
        self.d = d
        self.cancel_ev = threading.Event()
        self.ctx_procs: list = []
        self.thread: threading.Thread | None = None

    @property
    def id(self) -> str:
        return self.d["id"]

    def save(self) -> None:
        TASKS_DIR.mkdir(parents=True, exist_ok=True)
        write_json(TASKS_DIR / f"{self.id}.json", self.d)

    def logl(self, s: str) -> None:
        lg = self.d.setdefault("log", [])
        lg.append(f"{datetime.now():%H:%M:%S} {s}")
        del lg[:-200]

    def pub(self) -> dict:
        d = {k: v for k, v in self.d.items() if k != "log"}
        d["log"] = self.d.get("log", [])[-14:]
        d["out_exists"] = bool(self.d.get("out_dir") and Path(self.d["out_dir"]).exists())
        d["needs"], d["engine_now"] = needs_of(self)
        if any(A.CATALOG.get(s.get("action"), {}).get("suggest") for s in d.get("plan", [])):
            try:
                files = A.expand_inputs(self.d.get("inputs") or [])
                d["plan"] = [dict(s, suggest=A.topaz_suggest(files, s.get("params") or {}))
                             if A.CATALOG.get(s.get("action"), {}).get("suggest") else s for s in d["plan"]]
            except Exception as e:  # noqa: BLE001
                log("[ve-task] suggest:", e)
        return d


def needs_of(t: "Task") -> tuple[list[dict], str | None]:
    """Requirement cards (GigaAM / a language model) for the steps still to run; [] when the plan needs nothing extra."""
    if t.d.get("state") == "planning" or not any(A.CATALOG.get(s.get("action"), {}).get("needs") and s.get("status") != "done"
                                                 for s in t.d.get("plan", [])):
        return [], None
    try:
        from . import ve_text
        return ve_text.requirements(t.d["plan"], t.d.get("engine"))
    except Exception as e:  # noqa: BLE001
        log("[ve-task] requirements:", e)
        return [], None


def public_list() -> list[dict]:
    return sorted((t.pub() for t in list(TASKS.values()) if not t.d.get("dismissed")), key=lambda x: x["created"])


def new_task(text: str, inputs: list[str]) -> Task:
    inputs = [os.path.expanduser(x) for x in (inputs or [])] + [p for p in paths_in_text(text) if p not in (inputs or [])]
    d = {"id": "t" + uuid.uuid4().hex[:9], "created": time.time(), "text": text, "inputs": inputs, "state": "planning",
         "plan": [], "brain": None, "notes": [], "question": "", "unknown": [], "pct": 0.0, "msg": "Составляю план…",
         "out_dir": default_out(inputs, text), "results": [], "manual": [], "allow_render": False, "allow_ask": False,
         "engine": None, "auto_run": False, "project": project_name(text)}
    t = Task(d)
    with _lock:
        TASKS[t.id] = t
    return t


def inventory(inputs: list[str]) -> dict:
    files = A.expand_inputs(inputs)
    kinds: dict[str, int] = {}
    for f in files:
        kinds[A.kind_of(f)] = kinds.get(A.kind_of(f), 0) + 1
    total = sum(A.probe(f)["duration"] for f in files[:60] if A.kind_of(f) in ("video", "audio"))
    return {"count": len(files), "kinds": kinds, "duration": total, "names": [f.name for f in files[:12]]}


def make_plan(t: Task, brain: str = "auto") -> None:
    text, inputs = t.d["text"], t.d["inputs"]
    files = A.expand_inputs(inputs)
    r = PL.rules_plan(text, files)
    links = r["links"]
    chosen, plan, notes, question = "rules", r["steps"], [], ""
    av = brains()
    # the local «распознаватель» reads every prompt when it is there; the big brains only when it is not and the rules are unsure
    if brain == "auto":
        order = ["router"] if av.get("router", {}).get("ready") else (["local", "codex", "claude"] if r["confidence"] < 1 else [])
    else:
        order = [] if brain == "rules" else [brain]
    for b in order:
        if not av.get(b, {}).get("ready") and b != "local_load":
            continue
        t.d["msg"] = f"Распознаю: {av[b]['label']}…"
        try:
            if b == "router":
                from . import ve_route
                got = ve_route.route(text, files, links)
                if got is None:
                    raise RuntimeError("не понял ответ")
                got = ve_route.decide(got, r, text, files, links)
                if got.get("route") == "podcast":
                    _to_pipeline(t, "нейронка: это монтаж подкаста → Claude Code")
                    return
            else:
                raw = _ask(b, PL.build_prompt(text, files, links))
                got = PL.parse_llm_plan(raw)
        except Exception as e:  # noqa: BLE001
            notes.append(f"{av[b]['label']}: не ответил ({str(e)[:120]})")
            log("[ve-task] brain failed", b, e)
            if b == "router" and t.d.get("auto_route") and not wants_task(text, inputs):
                _to_pipeline(t, "подкаст по ссылке → Claude Code")
                return
            continue
        if got and (got["steps"] or got["question"]):
            chosen, plan, question = b, got["steps"], got["question"]
            for s in plan:
                if s["action"] == "download" and not s["params"].get("urls"):
                    s["params"]["urls"] = links
            break
    if chosen == "rules" and t.d.get("auto_route") and not wants_task(text, inputs):
        _to_pipeline(t, "подкаст по ссылке → Claude Code")
        return
    if chosen == "rules" and r["unknown"]:
        hint = "не понял: «" + " ".join(r["unknown"][:8]) + "»"
        smart = [v["label"] for k, v in av.items() if k in ("claude", "codex", "local") and v["ready"]]
        if not plan:
            notes.append(hint.capitalize() + ". Перескажи проще или добавь шаг вручную" +
                         ("" if smart or not av["local_load"]["ready"] else " — или спланируй локальной моделью"))
        else:
            notes.append(f"Правила VG: {hint} — проверь план")
    if links and not any(s["action"] == "download" for s in plan):
        plan.insert(0, {"action": "download", "params": {**A.defaults("download"), "urls": links}})
    plan = fix_text_plan(plan, inputs)
    fm = first_minutes(text)
    for s in plan:
        if s["action"] == "download" and fm and not (s.get("params") or {}).get("first_min"):
            s["params"] = {**s.get("params", {}), "first_min": fm}
    if not files and not links and not text_inputs(inputs) and not any(s["action"] == "download" for s in plan):
        notes.append("Нет входных файлов: добавь файлы или папку (+ или перетащи), или ссылку")
    t.d.update(plan=[normalize_step(s) for s in plan], brain={"id": chosen, "label": av.get(chosen, {}).get("label", "Правила VG")},
               notes=notes, question=question, unknown=r["unknown"] if chosen == "rules" else [],
               inventory=inventory(inputs), links=links, state="ready", msg="", project=project_name(text))
    place(t)
    t.save()
    auto_start(t)


def auto_start(t: Task) -> None:
    """Dima, 2026-12-10: «кинул исходник, сказал скачай — пусть скачивает», no «Запустить». The plan starts by itself
    unless it needs an answer (a question, a forbidden / «спрошу» step, nothing to work on) or is the upscale scene."""
    d = t.d
    if not AUTO_START or not d["plan"] or d.get("question") or (len(d["plan"]) == 1 and d["plan"][0]["action"] == "topaz_video"):
        return
    if any(s.get("verdict") and s["verdict"]["kind"] in ("deny", "ask") for s in d["plan"]):
        return
    if not (A.expand_inputs(d["inputs"]) or any(s["action"] == "download" for s in d["plan"]) or text_inputs(d["inputs"])):
        return
    if any(not c["met"] for c in needs_of(t)[0]):
        _arm(t)
        return
    start_run(t)


PIPELINE = None             # tests: callable(text) -> job id
AUTO_START = True           # tests: False — they press «run» themselves


def _to_pipeline(t: Task, why: str) -> None:
    """The prompt is a podcast / reels cut by link: hand it to the VE pipeline (download → sync → Claude Code cut)."""
    if PIPELINE:
        jid = PIPELINE(t.d["text"])
    else:
        from . import ve
        j = ve.new_job(t.d["text"])
        ve.start_thread(j)
        jid = j.id
    log("[ve-task] routed to pipeline:", t.id, "->", jid, why)
    t.d.update(state="moved", dismissed=True, moved_to=jid, msg=why, brain={"id": "router", "label": why})
    t.save()


def text_inputs(inputs: list) -> list[Path]:
    """Transcripts the user gave directly (.srt / .vtt / .txt): chapters and summary can work from them without GigaAM."""
    from .ve_text import TEXT_EXT
    return [Path(os.path.expanduser(str(x))) for x in inputs or [] if Path(os.path.expanduser(str(x))).is_file()
            and Path(str(x)).suffix.lower() in TEXT_EXT]


def fix_text_plan(plan: list[dict], inputs: list) -> list[dict]:
    """Chapters / summary read a transcript: put «Транскрибировать» before them when nothing provides one; a link that
    is only needed for its words downloads just the sound."""
    acts = [s["action"] for s in plan]
    first = next((i for i, a in enumerate(acts) if a in TEXT_ONLY), None)
    if first is not None and not text_inputs(inputs):
        tr = next((i for i, a in enumerate(acts) if a == "transcribe"), None)
        if tr is None:
            plan.insert(first, {"action": "transcribe", "params": A.defaults("transcribe"), "why": "таймкоды и выжимка делаются по расшифровке"})
        elif tr > first:
            plan.insert(first, plan.pop(tr))
    if plan and all(s["action"] in TEXT_STEPS | {"download"} for s in plan) and any(s["action"] in TEXT_STEPS for s in plan):
        for s in plan:
            if s["action"] == "download":
                s["params"] = {**s.get("params", {}), "audio_only": True}
    return plan


def plan_async(t: Task, brain: str = "auto", wait: float = 2.0) -> None:
    """Rules finish instantly; Claude / Codex / a local model may take a minute — the card shows «Составляю план…» meanwhile."""
    def go():
        try:
            make_plan(t, brain)
        except Exception as e:  # noqa: BLE001
            t.d.update(state="ready", notes=[f"Не получилось составить план: {e}"], msg="")
            t.save()
    th = threading.Thread(target=go, name=f"ve-plan-{t.id}", daemon=True)
    th.start()
    th.join(wait)


def normalize_step(s: dict) -> dict:
    a = s["action"]
    meta = A.CATALOG[a]
    st = {"id": s.get("id") or uuid.uuid4().hex[:6], "action": a, "label": meta["label"],
          "params": {**A.defaults(a), **(s.get("params") or {})}, "why": s.get("why", ""), "heavy": meta["heavy"],
          "status": s.get("status") or "todo", "pct": s.get("pct", 0.0), "msg": s.get("msg", ""), "outputs": s.get("outputs", []),
          "error": s.get("error"), "verdict": None, "preview": s.get("preview") or ""}
    if a == "shell":
        cmds = A.shell_commands([Path("/tmp/вход.mp4")], st["params"], Path(s.get("outdir") or "/tmp/out"))
        if cmds:
            v = A.check_shell(A.Ctx(outdir=Path("/tmp/out"), sources=[Path("/tmp/вход.mp4")]), cmds[0])
            st["verdict"] = {"kind": v.kind, "reason": v.reason}
    prog = meta.get("program")
    if prog and not A.programs()[prog]["found"]:
        st["verdict"] = {"kind": "deny", "reason": f"{A.programs()[prog]['label']} не установлен"}
    return st


# ------------------------------------------------------------------------------------------------ run
def run_task(t: Task) -> None:
    d = t.d
    d.update(state="running", started=d.get("started") or time.time(), error=None, msg="Запускаю…")
    t.cancel_ev.clear()
    place(t)
    out = stage_dir(d) if d.get("beside") else Path(d["out_dir"])
    sources = A.expand_inputs(d["inputs"])
    srcset = {str(p.resolve()) for p in sources}
    for s in sources:
        if str(out.resolve()) == str(s.resolve()):
            d.update(state="error", error="Папка результата совпадает с исходником")
            t.save()
            return
    cur: list[Path] = [f for f in sources]
    results: list[str] = []
    transcripts: list[str] = [str(p) for p in text_inputs(d["inputs"])]
    n = len(d["plan"])
    t0 = time.time()
    try:
        if not out.exists():
            d["out_created"] = not d.get("beside")   # ours: «удалить с исходниками» may remove the whole folder
        out.mkdir(parents=True, exist_ok=True)
        if d.get("beside"):
            A.hide(out)
        engine = None
        if any(A.CATALOG[s["action"]].get("needs") == "llm" and s["status"] != "done" for s in d["plan"]):
            from . import ve_text
            engine = ve_text.resolve_engine(d.get("engine"))
        for i, st in enumerate(d["plan"]):
            if st["status"] == "done":                                   # resume after an error / restart
                media = [Path(x) for x in st.get("media", []) if Path(x).exists()]
                if media:
                    cur = media
                results += [x for x in st.get("reports", [])]
                if A.CATALOG[st["action"]].get("transcript"):
                    transcripts += st.get("reports", [])
                continue
            if st.get("verdict") and st["verdict"]["kind"] == "deny":
                raise A.StepError(f"шаг «{st['label']}» запрещён: {st['verdict']['reason']}")
            if st["heavy"]:
                _wait_render(t, st)
            st.update(status="running", pct=0.0, msg="", error=None)
            d["msg"] = st["label"]
            t.logl(f"▶ {i + 1}. {st['label']}")
            t.save()
            # downloaded sources go straight into the project folder («Для себя/…»), other steps into numbered subfolders
            sdir = out if st["action"] == "download" and i == 0 else out / A.safe_name(f"{i + 1:02d} {st['label']}")

            def prog(f, m, st=st, i=i):
                st["pct"] = round(f * 100, 1)
                if m:
                    st["msg"] = m
                done = (i + f) / n
                d["pct"] = round(done * 100, 1)
                el = time.time() - t0
                d["eta"] = el / done * (1 - done) if done > 0.02 else None
            from qwenchat import guard
            gctx = guard.Ctx(mode="folder", root=out, perm="ask", render_busy=None if d.get("allow_render") else render_busy)
            ctx = A.Ctx(outdir=sdir, progress=prog, cancelled=t.cancel_ev.is_set, log=t.logl, sources=sources, procs=t.ctx_procs,
                        guard_ctx=gctx, allow_ask=bool(d.get("allow_ask")), reports=list(transcripts), engine=engine)
            st["items"] = ctx.items                 # live per-file rows (the same list the step fills)
            outs =A.CATALOG[st["action"]]["fn"](ctx, list(cur), st["params"])
            for o in outs:
                if str(Path(o).resolve()) in srcset:
                    raise A.StepError("шаг попытался вернуть исходник как результат")
            media = [o for o in outs if A.kind_of(o) in ("video", "audio", "image")]
            reports = [o for o in outs if o not in media]
            if A.CATALOG[st["action"]]["media"] and media:
                cur = media
            else:
                reports = outs
            results += [str(x) for x in reports]
            st.update(status="done", pct=100.0, outputs=[str(x) for x in outs], media=[str(x) for x in media] if media and
                      A.CATALOG[st["action"]]["media"] else [], reports=[str(x) for x in reports], msg=f"{len(outs)} файл(ов)" if outs else "готово")
            if A.CATALOG[st["action"]].get("transcript"):
                transcripts += [str(x) for x in reports]
            if A.CATALOG[st["action"]].get("preview") and outs:
                from . import ve_text
                st["preview"] = ve_text.preview(str(outs[0]))
            if ctx.manual:
                d.setdefault("manual", []).extend(ctx.manual)
                st["msg"] = ctx.manual[-1]
            t.logl(f"✓ {i + 1}. {st['label']}: {len(outs)} файл(ов)")
            t.save()
        final = [str(x) for x in cur if str(Path(x).resolve()) not in srcset]
        final += [r for r in results if r not in final]
        if d.get("beside"):
            final = move_beside(d, out, final, sources or text_inputs(d["inputs"]))
        d.update(state="done", pct=100.0, eta=None, msg="Готово", results=final, finished=time.time())
        if not d.get("beside"):
            _write_report(t, out)
    except A.Cancelled:
        for st in d["plan"]:
            if st["status"] == "running":
                st.update(status="todo", msg="остановлено")
        d.update(state="cancelled", msg="Остановлено", eta=None)
    except Exception as e:  # noqa: BLE001
        for st in d["plan"]:
            if st["status"] == "running":
                st.update(status="error", error=str(e)[:800])
        d.update(state="error", error=str(e)[:800], eta=None, msg="")
        t.logl(f"✗ {e}")
        log("[ve-task] error", t.id, e)
    finally:
        t.save()


def _wait_render(t: Task, st: dict) -> None:
    d = t.d
    while not d.get("allow_render"):
        rb = render_busy()
        if not rb:
            break
        if d["state"] != "waiting_render":
            d.update(state="waiting_render", msg=f"Идёт рендер ({rb.get('app', 'видео')}) — жду, чтобы не тормозить его", render_app=rb.get("app"))
            t.logl(f"⏸ жду конца рендера: {rb.get('app')}")
            t.save()
        if t.cancel_ev.wait(WAIT_POLL):
            raise A.Cancelled()
    if d["state"] == "waiting_render":
        d.update(state="running", msg=st["label"])


def _write_report(t: Task, out: Path) -> None:
    d = t.d
    lines = [f"Задача: {d['text']}", f"Входы: {', '.join(d['inputs']) or '—'}", f"План ({d['brain']['label'] if d.get('brain') else ''}):"]
    for i, st in enumerate(d["plan"]):
        lines.append(f"  {i + 1}. {st['label']} {st['params']} -> {len(st.get('outputs', []))} файл(ов)")
    lines += ["Результат:"] + [f"  {r}" for r in d.get("results", [])] + ["", "Журнал:"] + d.get("log", [])
    try:
        (out / "VG задача.txt").write_text("\n".join(lines), encoding="utf-8")
    except OSError:
        pass


def remove_outputs(t: Task) -> int:
    """«Удалить вместе с исходниками»: the folder the task created (whole), or — when it wrote into a folder that already
    existed — only the files it made there. Never the user's inputs."""
    d = t.d
    out = Path(d.get("out_dir") or "")
    keep = {str(Path(os.path.expanduser(x)).resolve()) for x in d.get("inputs") or []}
    if d.get("beside"):                       # next to the sources: only the files it made, one by one
        drop_stage(d)
        n = 0
        for p in map(Path, d.get("results") or []):
            if str(p.resolve()) not in keep and p.is_file():
                p.unlink(missing_ok=True)
                n += 1
        return n
    if not str(out) or str(out) in ("/", str(HOME)) or len(out.parts) < 3:
        return 0
    if any(k == str(out.resolve()) or k.startswith(str(out.resolve()) + os.sep) for k in keep):
        return 0
    if d.get("out_created") and out.is_dir():
        shutil.rmtree(out, ignore_errors=True)
        return 1
    n = 0
    for s in d.get("plan", []):
        for p in (s.get("outputs") or []) + [str(out / it["n"]) for it in s.get("items") or [] if it.get("n")]:
            q = Path(p)
            for x in (q, q.with_name(q.name + ".part"), q.with_name(q.stem + ".part" + q.suffix)):
                if str(x.resolve()) in keep or not str(x.resolve()).startswith(str(out.resolve())):
                    continue
                try:
                    if x.is_dir():
                        shutil.rmtree(x, ignore_errors=True)
                    elif x.exists():
                        x.unlink()
                    else:
                        continue
                    n += 1
                except OSError:
                    pass
    return n


def start_run(t: Task) -> None:
    if t.thread and t.thread.is_alive():
        return
    t.thread = threading.Thread(target=run_task, args=(t,), name=f"ve-task-{t.id}", daemon=True)
    t.thread.start()


def cancel(t: Task) -> None:
    t.cancel_ev.set()
    for p in list(t.ctx_procs):
        A._stop(p)


def busy() -> bool:
    return any(t.d["state"] in ("running", "planning") for t in TASKS.values())


def load_all() -> None:
    TASKS_DIR.mkdir(parents=True, exist_ok=True)
    for f in sorted(TASKS_DIR.glob("*.json")):
        d = read_json(f, None)
        if not isinstance(d, dict) or "id" not in d:
            continue
        if d.get("state") in ("running", "waiting_render", "planning"):
            d.update(state="error" if d.get("state") != "planning" else "ready", error="Прервано: VG перезапускался — нажми «Продолжить»"
                     if d.get("state") != "planning" else None)
            for st in d.get("plan", []):
                if st.get("status") == "running":
                    st["status"] = "todo"
        if d.get("dismissed") and time.time() - d.get("created", 0) > 7 * 86400:
            f.unlink(missing_ok=True)
            continue
        TASKS[d["id"]] = Task(d)
    if any(t.d.get("auto_run") for t in TASKS.values()):
        ensure_watcher()


def shutdown() -> None:
    for t in list(TASKS.values()):
        if t.d["state"] in ("running", "waiting_render"):
            cancel(t)
            t.d["state"] = "error"
            t.d["error"] = "Прервано: VG закрывался — нажми «Продолжить»"
            t.save()


# ------------------------------------------------------------------------------------------------ requirements
WATCH_POLL = 2.0
AUTO_RUN_TTL = 6 * 3600
_watch: dict = {"th": None}


def _blocked(t: Task):
    """Run pressed while a card is still unmet: remember to start by itself once everything is there."""
    cards, _ = needs_of(t)
    miss = [c for c in cards if not c["met"]]
    if not miss:
        return None
    _arm(t)
    return jsonify(ok=False, need="requirements", task=t.pub(),
                   error="Сначала нужно: " + "; ".join(c["title"].rstrip("?") for c in miss) + ". Запущу сам, как только всё будет готово")


def _arm(t: Task) -> None:
    t.d.update(auto_run=True, auto_since=time.time())
    t.save()
    ensure_watcher()


def ensure_watcher() -> None:
    th = _watch.get("th")
    if th and th.is_alive():
        return
    _watch["th"] = threading.Thread(target=_watch_loop, name="ve-task-needs", daemon=True)
    _watch["th"].start()


def _watch_loop() -> None:
    """While some task waits for an install / a sign-in / an engine pick: start it as soon as its cards are all met."""
    while True:
        waiting = [t for t in list(TASKS.values()) if t.d.get("auto_run") and not t.d.get("dismissed")]
        if not waiting:
            return
        try:
            from . import ve_text
            ve_text.forget()
        except Exception:  # noqa: BLE001
            pass
        for t in waiting:
            st = t.d.get("state")
            if st in ("running", "waiting_render", "planning"):
                continue
            if st == "done" or time.time() - t.d.get("auto_since", time.time()) > AUTO_RUN_TTL:
                t.d["auto_run"] = False
                t.save()
                continue
            cards, _ = needs_of(t)
            if any(not c["met"] for c in cards):
                continue
            t.d["auto_run"] = False
            for s in t.d["plan"]:
                if s["status"] in ("error", "running"):
                    s.update(status="todo", error=None)
            t.logl("▶ всё нужное готово — запускаю")
            start_run(t)
        time.sleep(WATCH_POLL)


# ------------------------------------------------------------------------------------------------ routes
def _plan_from_client(t: Task, plan: list) -> str | None:
    out = []
    for s in plan or []:
        a = s.get("action")
        if a not in A.CATALOG:
            return f"неизвестный шаг: {a}"
        old = next((x for x in t.d["plan"] if x["id"] == s.get("id")), None)
        keep = {k: old[k] for k in ("status", "outputs", "media", "reports", "pct", "msg", "preview") if old and k in old} if old and \
            old.get("params") == s.get("params") and old["action"] == a else {}
        out.append(normalize_step({**s, **keep, "outdir": t.d["out_dir"]}))
    t.d["plan"] = out
    return None


def register(bp) -> None:
    @bp.get("/api/tasks")
    def api_tasks():
        return jsonify(ok=True, tasks=public_list())

    @bp.get("/api/task/catalog")
    def api_task_catalog():
        return jsonify(ok=True, catalog=A.catalog_public(), programs=A.programs(), brains=brains())

    @bp.post("/api/task/inspect")
    def api_task_inspect():
        paths = (request.get_json(silent=True) or {}).get("paths") or []
        return jsonify(ok=True, **inventory(paths))

    @bp.post("/api/task/plan")
    def api_task_plan():
        b = request.get_json(silent=True) or {}
        text, inputs = (b.get("text") or "").strip(), b.get("inputs") or []
        if b.get("id") and b["id"] in TASKS:                        # re-plan the same card (new text / another brain)
            t = TASKS[b["id"]]
            if t.d["state"] in ("running", "waiting_render"):
                return jsonify(ok=False, error="Задача уже выполняется")
            if text:
                t.d["text"] = text
            if b.get("inputs") is not None:
                t.d["inputs"] = inputs
            t.d.update(state="planning", msg="Составляю план…")
        else:
            if not text and not inputs:
                return jsonify(ok=False, error="Напиши задачу и добавь файлы, папку или ссылку")
            t = new_task(text, inputs)
        plan_async(t, b.get("brain") or "auto")
        return jsonify(ok=True, task=t.pub())

    @bp.post("/api/task/<tid>/<action>")
    def api_task_action(tid, action):
        t = TASKS.get(tid)
        if not t:
            return jsonify(ok=False, error="Задача не найдена"), 404
        b = request.get_json(silent=True) or {}
        running = t.d["state"] in ("running", "waiting_render")
        if action in ("update", "run"):
            if running:
                return jsonify(ok=False, error="Задача уже выполняется")
            if "plan" in b:
                err = _plan_from_client(t, b["plan"])
                if err:
                    return jsonify(ok=False, error=err)
            if b.get("out_dir"):
                t.d.update(out_dir=os.path.expanduser(b["out_dir"]), out_custom=True, beside=False)
            if "inputs" in b:
                t.d["inputs"] = [os.path.expanduser(str(x)) for x in b["inputs"] if str(x).strip()]
                t.d["inventory"] = inventory(t.d["inputs"])
            if "text" in b:
                t.d["text"] = str(b["text"])
            place(t)
            for k in ("allow_ask", "allow_render"):
                if k in b:
                    t.d[k] = bool(b[k])
            if action == "run":
                if not t.d["plan"]:
                    return jsonify(ok=False, error="План пустой — добавь шаг")
                blocked = [s for s in t.d["plan"] if s.get("verdict") and s["verdict"]["kind"] == "deny"]
                if blocked:
                    return jsonify(ok=False, error=f"Шаг «{blocked[0]['label']}» запрещён: {blocked[0]['verdict']['reason']}")
                asks = [s for s in t.d["plan"] if s.get("verdict") and s["verdict"]["kind"] == "ask"]
                if asks and not t.d.get("allow_ask"):
                    return jsonify(ok=False, need="ask", error=f"Шаг «{asks[0]['label']}» требует подтверждения: {asks[0]['verdict']['reason']}")
                inputs_ok = A.expand_inputs(t.d["inputs"]) or any(s["action"] == "download" for s in t.d["plan"]) or \
                    text_inputs(t.d["inputs"])
                if not inputs_ok:
                    return jsonify(ok=False, error="Нет входных файлов — добавь файлы, папку или ссылку")
                miss = _blocked(t)
                if miss:
                    return miss
                rb = render_busy() if any(s["heavy"] for s in t.d["plan"]) and not t.d.get("allow_render") else None
                if rb and not b.get("queue"):
                    return jsonify(ok=False, need="render", app=rb.get("app"),
                                   error=f"Сейчас идёт рендер ({rb.get('app')}). Подождать его конца или запустить всё равно?")
                start_run(t)
            t.save()
        elif action == "retry":
            if running:
                return jsonify(ok=False, error="Задача уже выполняется")
            for s in t.d["plan"]:
                if s["status"] in ("error", "running"):
                    s.update(status="todo", error=None)
            miss = _blocked(t)
            if miss:
                return miss
            start_run(t)
        elif action == "install":                   # a requirement card's button: the same installer as the setup wizard
            from . import setup, ve_text
            keys = [k for k in b.get("parts") or [] if k in setup.COMPONENTS or (str(k).startswith("lai:") and k[4:] in setup._llm().CATALOG)]
            if not keys:
                return jsonify(ok=False, error="нечего устанавливать")
            setup.enqueue(keys)
            ve_text.forget()
            t.logl("⬇ ставлю: " + ", ".join(setup.comp(k)["title"] for k in keys))
            _arm(t)
        elif action == "engine":
            from . import ve_text
            e = str(b.get("engine") or "")
            if e not in [x["id"] for x in ve_text.engines(force=True) if x["ready"]]:
                return jsonify(ok=False, error="эта модель сейчас недоступна")
            t.d["engine"] = e
            ve_text.set_pref(e)
            t.save()
            if t.d.get("auto_run"):
                ensure_watcher()
        elif action == "login":
            from . import ve_text
            who = b.get("who")
            try:
                if who == "codex":
                    from . import codex_cc
                    codex_cc.login()
                elif who == "grok":
                    from . import grok
                    grok.login()
                else:
                    return jsonify(ok=False, error="неизвестный вход")
            except Exception as e:  # noqa: BLE001
                return jsonify(ok=False, error=str(e)[:300])
            ve_text.forget()
            _arm(t)
        elif action == "openfile":
            p = b.get("path")
            if p and Path(p).exists():
                open_path(p)
        elif action == "restart":
            if running:
                return jsonify(ok=False, error="Задача уже выполняется")
            for s in t.d["plan"]:
                s.update(status="todo", pct=0.0, outputs=[], media=[], reports=[], error=None, msg="", preview="", items=[])
            drop_stage(t.d)
            t.d.update(state="ready", results=[], pct=0.0)
            if not t.d.get("out_custom"):
                t.d.update(beside=False, out_dir=default_out(t.d["inputs"], t.d["text"]))
                place(t)
            t.save()
        elif action == "allow_render":
            t.d["allow_render"] = True
            t.save()
        elif action == "cancel":
            cancel(t)
        elif action == "dismiss":
            if running:
                cancel(t)
                if t.thread:
                    t.thread.join(10)
            drop_stage(t.d)
            t.d["dismissed"] = True
            t.save()
        elif action == "delete":                    # the card's ×: stop, and with files=true also remove what it made
            if running:
                cancel(t)
                if t.thread:
                    t.thread.join(10)
            drop_stage(t.d)
            t.d["dismissed"] = True
            t.save()
            if b.get("files"):
                removed = remove_outputs(t)
                log("[ve-task] deleted with files:", t.id, removed)
        elif action == "open":
            p = Path(t.d.get("out_dir") or "")
            made = next((x for x in t.d.get("results") or [] if t.d.get("beside") and Path(x).exists()), None)
            if made:                                # among the sources: show the file itself
                open_path(made, select=True)
                return jsonify(ok=True, task=t.pub())
            target = p if p.exists() else next((x for x in [Path(i) for i in t.d["inputs"]] if x.exists()), None)
            if target:
                open_path(str(target) if target.is_dir() else str(target.parent))
        elif action == "reveal":
            p = b.get("path")
            if p and Path(p).exists():
                open_path(p, select=True)
        else:
            return jsonify(ok=False, error="неизвестное действие"), 400
        return jsonify(ok=True, task=t.pub())
