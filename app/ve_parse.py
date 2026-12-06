"""Turn Dmitry's free text («подкаст Максима, гость Михаил Ельвич, папку назови …» + links) into a job spec.

parse_heuristic() is instant and offline; parse_codex() asks Codex CLI (headless) and falls back to it.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

try:
    from . import ve_reels
    from .common import BIN, IS_WIN, SYS_PATH, exe
except ImportError:  # run as a plain script / tests
    import sys as _sys

    import ve_reels
    IS_WIN = _sys.platform == "win32"
    BIN = (Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming") / "VG" / "bin" if IS_WIN
           else Path.home() / "Library/Application Support/VG/bin")
    SYS_PATH = os.pathsep.join([str(BIN), os.environ.get("PATH", "")]) if IS_WIN else \
        f"/opt/homebrew/bin:/usr/local/bin:{BIN}:/usr/bin:/bin:/usr/sbin:/sbin"

    def exe(name: str) -> str:
        return name + ".exe" if IS_WIN and not name.endswith(".exe") else name

URL_RE = re.compile(r"https?://[^\s<>\"'«»]+", re.I)
CODEX_CANDIDATES = (str(BIN / "codex.exe"),) if IS_WIN else ("/opt/homebrew/bin/codex", "/usr/local/bin/codex")
_NO_WINDOW = {"creationflags": 0x08000000} if IS_WIN else {}       # no console flashing on Windows
UTF8 = {"encoding": "utf-8", "errors": "replace"}                  # prompts are Russian: never the ANSI code page
NAME = r"[A-ZА-ЯЁ][\wёЁ\-]*"
STOP = {"Гость", "Гостья", "Клиент", "Папка", "Подкаст", "Сделай", "Не", "Это", "И", "А", "Ещё", "Еще", "Тизер",
        "Говорящая", "Голова", "Нарежь", "Назови", "Спикер", "Ведущий", "Также", "Плюс", "Только"}


def codex_bin() -> str | None:
    if os.environ.get("VG_CODEX"):  # tests / custom install
        return os.environ["VG_CODEX"]
    for c in CODEX_CANDIDATES:
        if os.path.exists(c):
            return c
    from shutil import which
    return which(exe("codex"), path=SYS_PATH) or which("codex", path=SYS_PATH)   # Windows: codex.exe in BIN, or an npm codex.cmd


_login_cache: dict = {}


def codex_logged_in(force: bool = False) -> bool:
    now = time.time()
    if not force and _login_cache and now - _login_cache["t"] < 20:
        return _login_cache["v"]
    b = codex_bin()
    v = False
    if b:
        try:
            r = subprocess.run([b, "login", "status"], capture_output=True, text=True, timeout=15,
                               env=dict(os.environ, PATH=SYS_PATH), **UTF8, **_NO_WINDOW)
            out = (r.stdout + r.stderr).lower()
            v = r.returncode == 0 and "logged in" in out and "not logged" not in out
        except Exception:
            v = False
    _login_cache.update(t=now, v=v)
    return v


def nominative(w: str) -> str:
    """Rough genitive -> nominative for first names: Максима→Максим, Димы→Дима, Игоря→Игорь, Дмитрия→Дмитрий."""
    lw = w.lower()
    vowels = "аеёиоуыэюя"
    if lw.endswith("ия") and len(w) > 4:
        return w[:-2] + "ий"
    if lw.endswith("ы") and len(w) > 3:
        return w[:-1] + "а"
    if lw.endswith("и") and len(w) > 3 and lw[-2] in "гкхжшщч":
        return w[:-1] + "а"
    if lw.endswith("и") and len(w) > 3:
        return w[:-1] + "я"
    if lw.endswith("я") and len(w) > 3 and lw[-2] not in vowels:
        return w[:-1] + "ь"
    if lw.endswith("а") and len(w) > 3 and lw[-2] not in vowels:
        return w[:-1]
    return w


def _names_after(text: str, pat: str, maxw: int = 3) -> str:
    m = re.search(pat + r"\s*[:\-—]?\s*((?:" + NAME + r")(?:\s+" + NAME + r"){0," + str(maxw - 1) + r"})", text)
    if not m:
        return ""
    words = [w for w in m.group(1).split() if w not in STOP]
    out = []
    for w in words:
        if w in STOP:
            break
        out.append(w)
    return " ".join(out)


def clean_folder(s: str) -> str:
    s = re.sub(r'[\x00-\x1f/\\:*?"<>|]', " ", s or "").strip().strip(".")
    return re.sub(r"\s+", " ", s)[:80]


_LOW_STOP = {"и", "а", "но", "это", "сделай", "сделать", "не", "нужно", "надо", "папку", "папка", "назови", "тизер",
             "ещё", "еще", "плюс", "также", "только", "пожалуйста", "там", "тут", "клиент", "гость", "гостья", "нарежь"}


def _recase(rest: str) -> str:
    """Voice transcripts are often all lowercase: capitalise the 1–2 words after подкаст/клиент/гость."""
    if re.search(r"[A-ZА-ЯЁ]", rest):
        return rest
    toks = rest.split(" ")
    out, cap = [], 0
    for t in toks:
        bare = re.sub(r"[^\wёЁ-]", "", t)
        if cap and bare and bare not in _LOW_STOP:
            out.append(t[:1].upper() + t[1:])
            cap -= 1
            if re.search(r"[,.;]$", t):
                cap = 0
            continue
        cap = 0
        if re.fullmatch(r"(подкаст[ауе]?|клиент[ауе]?|клиентка|голов[аыу])", bare):
            cap = 1
        elif re.fullmatch(r"(гост[ьяеюи]|гостья|спикер[ауом]?)", bare):
            cap = 2
        out.append(t)
    return " ".join(out)


# ------------------------------------------------------------------ step plan
LABELS = {"download": "Загрузка", "sync": "Синхронизация и транскрибация", "sync_only": "Синхронизация",
          "cut": "Нарезка", "reels": "Рилсы"}
REELS_W = r"(?:р[иеэы]е?л[сз]\w*|reels?|рилз\w*|шортс\w*|shorts?)"
NO_CUT = (r"без\s+(?:нарезк|монтаж)\w*|не\s+(?:надо|нужно)?\s*(?:нарез|монтир)\w*|нарезк\w*\s+не\s+(?:нужн|надо)\w*"
          r"|(?:резать|нарезать|монтировать)\s+не\s+(?:надо|нужно)|не\s+(?:надо|нужно)\s+(?:резать|монтировать)|без\s+резки"
          r"|только\s+(?:скача\w*|загрузи\w*|закача\w*|синхрон\w*)|просто\s+(?:скача|загрузи|синхрон)\w*")
ONLY_DL = r"(?:только|просто)\s+(?:скача\w*|загрузи\w*|закача\w*)(?:\s+(?:файлы|исходники|всё|все))?(?![^.]*синхрон)"
NO_TRANSCRIBE = r"без\s+(?:транскриб|транскрипц|расшифров|субтитр)\w*|не\s+(?:надо|нужно)?\s*(?:транскриб|расшифр)\w*"
CUT_TOO = (r"(?:нарез\w*|смонтир\w*|монтаж\w*)\s+(?:сам\w*\s+)?(?:подкаст\w*|выпуск\w*|интервью|видео|целиком|полн\w*)"
           r"|(?:и|плюс|ещё|еще|а\s+также)\s+(?:сам\w*\s+)?(?:нарезк|монтаж)\w*|нарезк\w*\s+(?:тоже|как\s+обычно)")
BY_SYNC = r"по\s+синхрон\w*|по\s+таймлайн\w*|по\s+секвенци\w*"


def _step(kind: str, sid: str | None = None, **kw) -> dict:
    label = LABELS["sync_only"] if kind == "sync" and kw.get("transcribe") is False else LABELS[kind]
    return {"id": sid or kind, "kind": kind, "label": label, **kw}


def default_plan() -> list[dict]:
    return [_step("download"), _step("sync", transcribe=True), _step("cut")]


def make_plan(download=True, sync=True, transcribe=True, cut=True, reels: list | None = None, ref="source") -> list[dict]:
    plan = [_step("download")]
    if sync or cut or reels:
        plan.append(_step("sync", transcribe=bool(transcribe or cut)))
    if reels:
        plan.append(_step("reels", ranges=[[a, b] for a, b, *_ in reels], ref=ref,
                          raw=[r[2] if len(r) > 2 else f"{ve_reels.fmt_tc(r[0])}–{ve_reels.fmt_tc(r[1])}" for r in reels]))
    if cut:
        plan.append(_step("cut"))
    return plan


def plan_rules(text: str) -> tuple[list[dict], str]:
    """Which global steps the phrase asks for. Returns (plan, text with the plan/timecode parts removed)."""
    low = (text or "").lower().replace("ё", "е")
    ranges = ve_reels.find_ranges(low)
    has_reels = bool(re.search(REELS_W, low)) and bool(ranges)
    ref = "sync" if re.search(BY_SYNC, low) else "source"
    instead = bool(re.search(r"вместо\s+(?:нарезк|монтаж)\w*", low))
    no_cut = bool(re.search(NO_CUT, low)) or instead
    only_dl = bool(re.search(ONLY_DL, low)) and not has_reels
    no_tr = bool(re.search(NO_TRANSCRIBE, low))
    if has_reels and not instead and not no_cut:
        cut = bool(re.search(CUT_TOO, low))   # «нарежь рилсы по таймкодам …» alone = reels only
    else:
        cut = not no_cut
    if only_dl:
        plan = [_step("download")]
    else:
        plan = make_plan(cut=cut, transcribe=not no_tr, reels=ranges if has_reels else None, ref=ref)
    # strip what became steps so it does not end up in the cut prompt as a wish
    rest = text or ""
    if has_reels:
        for _, _, raw in ranges:
            rest = rest.replace(raw, " ")
        rest = re.sub(r"(?i)(?:а\s+)?(?:вместо\s+(?:нарезк|монтаж)\w*\s*)?(?:нарежь|нарезать|сделай|сделать|собери)?\s*"
                      + REELS_W + r"(?:\s+по\s+(?:тайм-?кодам|таймингам|времени))?\s*[:\-—]?", " ", rest)
        rest = re.sub(r"(?i)\b(?:с|со|от)\s+(?=[,;\s]|$)", " ", rest)
        rest = re.sub(BY_SYNC, " ", rest, flags=re.I)
    for pat in (NO_CUT, ONLY_DL, NO_TRANSCRIBE, CUT_TOO, r"вместо\s+(?:нарезк|монтаж)\w*"):
        rest = re.sub(pat, " ", rest, flags=re.I)
    rest = re.sub(r"(?i)(?:^|(?<=[\s,;]))(?:и|а|плюс)\s*(?=[,;.]|$)", " ", rest)
    rest = re.sub(r"(?i)^\s*(?:и|а|плюс)\s+", " ", rest)
    rest = re.sub(r"(?:\s*[,;]\s*){2,}", ", ", rest)
    rest = re.sub(r"\s+", " ", rest).strip(" ,.;:-—\n")
    return plan, rest


def parse_heuristic(text: str) -> dict:
    links = [u.rstrip(".,;)") for u in URL_RE.findall(text or "")]
    plan, stripped = plan_rules(URL_RE.sub(" ", text or ""))
    rest = _recase(stripped)
    low = rest.lower()
    typ = "talking_head" if re.search(r"говорящ|голов[аыу]\b|talking", low) else "podcast"
    client = ""
    m = re.search(r"(?:[Кк]лиент(?:ка)?|[Кк]лиента)\s*[:\-—]?\s*(" + NAME + r")", rest)
    if m and m.group(1) not in STOP:
        client = m.group(1)
    if not client:
        m = re.search(r"(?:[Пп]одкаст[ауе]?|[Дд]ля|\b[Уу])\s+(" + NAME + r")", rest)
        if m and m.group(1) not in STOP:
            client = nominative(m.group(1))
    guest = _names_after(rest, r"(?:[Гг]ост[ьяеюи]|[Гг]остья|[Сс]пикер[ауом]?|[Сс]\s+гостем)")
    if not client:
        m = re.search(r"(?:[Гг]оворящ\w+\s+голов\w+)\s+(" + NAME + r")", rest)
        if m:
            client = nominative(m.group(1))
    folder = ""
    m = re.search(r"папк\w*\s+(?:назови|назвать|называется|с\s+названием|под\s+названием)?\s*[«\"'](.+?)[»\"']", rest, re.I) \
        or re.search(r"(?:назови|назвать)\s+папк\w*\s*[«\"'](.+?)[»\"']", rest, re.I) \
        or re.search(r"(?:назови|назвать)\s+папк\w*\s+([^\s,.;]+(?:\s+[^\s,.;]+){0,3})", rest, re.I) \
        or re.search(r"папк\w*\s+(?:назови|назвать)\s+([^\s,.;]+(?:\s+[^\s,.;]+){0,3})", rest, re.I)
    if m:
        folder = clean_folder(m.group(1))
    # everything that is not the "who/what" part is an instruction for the cut
    instr = rest
    for pat in (r"(?:(?i:это)\s+)?(?:(?i:подкаст)|(?i:говорящая\s+голова))[ауе]?\s+" + NAME,
                r"(?:(?i:гост[ьяеюи])|(?i:гостья)|(?i:спикер)[ауом]?)\s*[:\-—]?\s*" + NAME + r"(?:\s+" + NAME + r"){0,2}",
                r"(?i:клиент[ауе]?|клиентка)\s*[:\-—]?\s*" + NAME,
                r"(?i:(?:назови|назвать)?\s*папк\w*\s+(?:назови|назвать|называется)?\s*[«\"'][^»\"']*[»\"'])",
                r"(?i:(?:назови|назвать)\s+папк\w*\s+[^\s,.;]+(?:\s+[^\s,.;]+){0,3})",
                r"(?i:папк\w*\s+(?:назови|назвать)\s+[^\s,.;]+(?:\s+[^\s,.;]+){0,3})",
                r"(?i:\bэто\b)"):
        instr = re.sub(pat, " ", instr)
    instr = re.sub(r"^[\s,.;:\-—]+|[\s,.;:\-—]+$", "", re.sub(r"\s+", " ", instr))
    instr = re.sub(r"\s+([,.;])", r"\1", instr)
    instr = re.sub(r"^(и|а|ещё|еще|плюс)\b[\s,]*", "", instr, flags=re.I)
    return {"links": links, "type": typ, "client": clean_folder(client), "guest": clean_folder(guest),
            "folder": folder, "instructions": instr if any(st["kind"] == "cut" for st in plan) else "",
            "plan": plan, "parser": "heuristic"}


CODEX_PROMPT = """Ты разбираешь короткую команду видеомонтажёра. Верни ТОЛЬКО JSON без пояснений:
{"links": [ссылки как есть], "type": "podcast" или "talking_head", "client": "имя клиента в именительном падеже",
 "guest": "имя и фамилия гостя в именительном падеже или пустая строка", "folder": "название папки, если монтажёр
 явно его попросил, иначе пустая строка", "instructions": "мелкие пожелания к нарезке своими словами, или пустая строка",
 "steps": ["download", "sync", "transcribe", "cut", "reels"] — только те крупные этапы, что просит монтажёр,
 "reels": ["12:30-13:45", ...] — диапазоны таймкодов для рилсов, если есть, "reels_by_sync": true/false}
По умолчанию (если про этапы ничего не сказано) steps = ["download", "sync", "transcribe", "cut"].
«Без нарезки» — без "cut". «Только скачай» — только "download". «Без транскрибации» — без "transcribe".
«Нарежь рилсы по таймкодам …» — "reels" вместо "cut", если монтаж выпуска отдельно не просят.
«По синхрону» про таймкоды — reels_by_sync = true. Мелкие пожелания (что вырезать, темп, тизер) — это instructions, не этапы.
«Подкаст Максима» значит client = «Максим». «Говорящая голова» значит type = talking_head. Ничего не выдумывай.
Команда:
"""


def parse_codex(text: str, timeout: int = 90) -> dict | None:
    b = codex_bin()
    if not b or not codex_logged_in():
        return None
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "last.txt"
        try:
            subprocess.run([b, "exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only", "-C", td,
                            "-c", 'model_reasoning_effort="low"', "--color", "never", "-o", str(out), "-"],
                           input=CODEX_PROMPT + text, capture_output=True, text=True, timeout=timeout,
                           env=dict(os.environ, PATH=SYS_PATH), **UTF8, **_NO_WINDOW)
            raw = out.read_text(encoding="utf-8") if out.exists() else ""
        except Exception:
            return None
    return from_llm(text, raw, "codex")


def parse_llm(text: str, ask) -> dict | None:
    """Free-form phrase through any LLM: ask(prompt) -> answer text (Claude in the VM, Codex…)."""
    try:
        raw = ask(CODEX_PROMPT + text)
    except Exception:
        return None
    return from_llm(text, raw or "", "claude")


def from_llm(text: str, raw: str, who: str) -> dict | None:
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
    except Exception:
        return None
    h = parse_heuristic(text)
    links = [u for u in (d.get("links") or []) if isinstance(u, str) and u.startswith("http")] or h["links"]
    plan = h["plan"]
    steps = d.get("steps")
    if isinstance(steps, list) and steps:
        steps = {str(x).lower() for x in steps}
        reels = []
        for r in d.get("reels") or []:
            reels += ve_reels.find_ranges(str(r))
        if "download" in steps and steps <= {"download"}:
            plan = [_step("download")]
        else:
            plan = make_plan(cut="cut" in steps, transcribe="transcribe" in steps,
                             reels=reels if "reels" in steps and reels else None,
                             ref="sync" if d.get("reels_by_sync") else "source")
    return {"links": links, "type": "talking_head" if d.get("type") == "talking_head" else "podcast",
            "client": clean_folder(str(d.get("client") or "")) or h["client"],
            "guest": clean_folder(str(d.get("guest") or "")),
            "folder": clean_folder(str(d.get("folder") or "")),
            "instructions": str(d.get("instructions") or "").strip(), "plan": plan, "parser": who}


def parse(text: str) -> dict:
    return parse_codex(text) or parse_heuristic(text)
