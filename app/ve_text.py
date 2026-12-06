"""VE «Задача»: what can be done with the words of a video — chapters («таймкоды») and the summary («выжимка») of a
transcript through a language model — and the requirement cards the task chat shows when an action needs something
that is not on this computer yet («для этого нужно скачать / подключить X» + a button).

Engines (the user picks one in the card; the pick is remembered for the next tasks):
  local:<model>  — a downloaded local model (MLX on the Mac, llama.cpp on Windows), loaded on demand;
  local_loaded   — Qwen for Cline that is already in memory;
  codex / grok   — the CLIs, when installed and signed in;
  claude         — Claude Code in the VM, only when it is already up (the owner's Mac).
Nothing is downloaded by itself: the card offers the setup components (setup.py: "gm", "lai:<model>", "codex", "grok")
and the user presses the button.
"""
from __future__ import annotations

import re
import tempfile
import time
from pathlib import Path

from . import ve_actions as A
from .common import SUP, log, read_json, write_json

PREF_F = SUP / "ve" / "text_engine.json"
ASKERS: dict = {}            # tests: {"<engine id>": fn(prompt) -> text}
ENGINES_FAKE = None          # tests: callable -> list[engine dict]
GM_READY = None              # tests: callable -> bool
TEXT_EXT = {".srt", ".txt", ".vtt"}
LOCAL_CHUNK = 14000          # chars of transcript per request: ~5-6K tokens, fits a 32K local context with room to answer
CLOUD_CHUNK = 160000
_cache: dict = {}


# ------------------------------------------------------------------------------------------------ engines
def _cached(key: str, ttl: float, fn):
    c = _cache.get(key)
    if c and time.time() - c[0] < ttl:
        return c[1]
    v = fn()
    _cache[key] = (time.time(), v)
    return v


def forget() -> None:
    _cache.clear()


def _lai_installed() -> list[str]:
    from . import local_llm, setup
    if setup.FAKE:
        return [k for k in local_llm.CATALOG if setup.installed("lai:" + k)]
    return local_llm.installed()


def engines(force: bool = False) -> list[dict]:
    """Every language model VE can use for text right now: [{id, label, kind local|cloud, ready, note, login?, parts?}]."""
    if ENGINES_FAKE is not None:
        return ENGINES_FAKE()
    if force:
        _cache.pop("engines", None)
    return _cached("engines", 3.0, _engines)


def _engines() -> list[dict]:
    out: list[dict] = []
    try:
        from . import cline_llm
        if cline_llm.running():
            out.append({"id": "local_loaded", "label": "Qwen3.6-27B", "kind": "local", "ready": True, "note": "уже в памяти · без интернета"})
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import local_llm, setup
        rt = setup.installed("lai_runtime")
        st = local_llm.status()
        for k in _lai_installed():
            inmem = st.get("state") == "ready" and st.get("model") == k
            e = {"id": "local:" + k, "label": local_llm.CATALOG[k]["label"], "kind": "local", "ready": rt,
                 "note": ("уже в памяти" if inmem else "локально, загружу в память") + " · без интернета"}
            if not rt:
                e.update(note="нужен движок локального ИИ", parts=["lai_runtime"])
            out.append(e)
    except Exception as e:  # noqa: BLE001
        log("[ve-text] local engines:", e)
    try:
        from . import codex_cc
        if codex_cc.binary():
            ok = bool(codex_cc.logged_in_cached())
            out.append({"id": "codex", "label": "Codex", "kind": "cloud", "ready": ok, "login": not ok,
                        "note": "облако OpenAI" if ok else "нужно войти через ChatGPT"})
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import grok
        if grok.binary():
            ok = bool(grok.logged_in_cached())
            out.append({"id": "grok", "label": "Grok", "kind": "cloud", "ready": ok, "login": not ok,
                        "note": "облако xAI" if ok else "нужно войти подпиской SuperGrok"})
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import ve
        snap = dict(ve.LLM_SNAP)
        if snap.get("vm_state") == "running" and snap.get("vpn_ok") and snap.get("claude") and snap.get("claude_cred"):
            out.append({"id": "claude", "label": "Claude", "kind": "cloud", "ready": True, "note": "Claude Code в Windows"})
    except Exception:  # noqa: BLE001
        pass
    return out


def downloads() -> list[dict]:
    """What the card offers to download when no model fits: the best local model(s) for this computer (the same pick
    as the CC model menu, cc.lai_suggest) and the cloud CLIs that are not installed."""
    return _cached("downloads", 10.0, _downloads)


def _downloads() -> list[dict]:
    out: list[dict] = []
    try:
        from . import cc, local_llm, setup
        models = [local_llm.model_info(k) for k in local_llm.CATALOG]
        busy = [m for m in models if m["downloading"]]
        sug = [{"key": m["key"], "note": "уже качается"} for m in busy] + [s for s in cc.lai_suggest(models)]
        seen = set()
        for s in sug:
            if s["key"] in seen or s["key"] not in local_llm.CATALOG or len(seen) >= 2:
                continue
            seen.add(s["key"])
            size = local_llm.CATALOG[s["key"]]["bytes"] + (0 if setup.installed("lai_runtime") else setup.comp("lai_runtime")["bytes"])
            out.append({"parts": ["lai:" + s["key"]], "label": f"Скачать {local_llm.CATALOG[s['key']]['label']}", "kind": "local",
                        "bytes": int(size), "note": (s.get("note") or "подходит этому компьютеру") + " · работает без интернета"})
    except Exception as e:  # noqa: BLE001
        log("[ve-text] lai suggest:", e)
    try:
        from . import codex_cc, grok, setup
        if not codex_cc.binary():
            out.append({"parts": ["codex"], "label": "Установить Codex", "kind": "cloud", "bytes": int(setup.comp("codex")["bytes"]),
                        "note": "облако OpenAI · потом войти аккаунтом ChatGPT"})
        if not grok.binary():
            out.append({"parts": ["grok"], "label": "Установить Grok", "kind": "cloud", "bytes": int(setup.comp("grok")["bytes"]),
                        "note": "облако xAI · потом войти подпиской SuperGrok"})
    except Exception:  # noqa: BLE001
        pass
    return out


def pref_engine() -> str | None:
    return (read_json(PREF_F, {}) or {}).get("engine")


def set_pref(engine: str) -> None:
    PREF_F.parent.mkdir(parents=True, exist_ok=True)
    write_json(PREF_F, {"engine": engine})


def resolve_engine(chosen: str | None) -> str | None:
    """The task's engine if still usable, else the remembered one, else the only usable one."""
    ready = [e["id"] for e in engines() if e["ready"]]
    for e in (chosen, pref_engine()):
        if e and e in ready:
            return e
    return ready[0] if len(ready) == 1 else None


def gm_ready() -> bool:
    if GM_READY is not None:
        return GM_READY()
    from . import setup
    try:
        return setup.installed("gm")
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------------------------------------ requirement cards
def parts_state(parts: list[str]) -> dict:
    """Live install state of setup components (with what they need): idle | running | done | error, pct, msg."""
    from . import setup
    keys = setup._with_needs(parts)
    cs = [setup.comp_public(k) for k in keys]
    if all(c["installed"] for c in cs):
        return {"state": "done", "pct": 100, "msg": "", "error": None}
    own = [c for c in cs if c["key"] in parts]
    err = next((c for c in cs if c["state"] == "error"), None) if any(c["state"] in ("error", "queued") for c in own) else None
    # a shared dependency (the local-AI engine) installing for another model does not make this item «installing»
    run = [c for c in cs if c["state"] in ("queued", "running")] if any(c["state"] in ("queued", "running") for c in own) else []
    todo = [c for c in cs if not c["installed"]]
    total = sum(c["bytes"] for c in todo) or 1
    pct = sum(c["bytes"] * (c["pct"] or 0) for c in todo) / total
    if run:
        cur = next((c for c in run if c["state"] == "running"), run[0])
        return {"state": "running", "pct": round(pct, 1), "msg": f"{cur['title']}: {cur['msg']}".strip(": "), "error": None}
    if err:
        return {"state": "error", "pct": round(pct, 1), "msg": "", "error": f"{err['title']}: {err['error'] or 'не вышло'}"}
    return {"state": "idle", "pct": 0, "msg": "", "error": None}


def _with_state(item: dict) -> dict:
    return {**item, **parts_state(item["parts"])} if item.get("parts") else item


def requirements(plan: list[dict], engine: str | None) -> tuple[list[dict], str | None]:
    """Cards for the steps still to run: [{id, kind install|engine, title, why, met, ...}] and the resolved engine."""
    needs = {A.CATALOG.get(s.get("action"), {}).get("needs") for s in plan if s.get("status") != "done"}
    cards: list[dict] = []
    chosen = None
    if "gigaam" in needs:
        from . import setup
        ok = gm_ready()
        st = parts_state(["gm"])
        if not ok or st["state"] == "running":
            cards.append({"id": "gm", "kind": "install", "met": ok, "parts": ["gm"], "title": "GigaAM — распознавание речи",
                          "why": "Транскрибация работает прямо на компьютере моделью GigaAM (Сбер), без интернета. "
                                 "Её пока нет — скачай один раз, дальше она будет и в режиме GM.",
                          "bytes": int(setup.comp("gm")["bytes"]), **st})
    if "llm" in needs:
        es = engines()
        chosen = resolve_engine(engine)
        dls = [_with_state(d) for d in downloads()] if not chosen or not any(e["ready"] for e in es) else []
        for e in es:
            if e.get("parts"):
                e.update(parts_state(e["parts"]))
        what = [w for a, w in (("chapters", "таймкоды"), ("summary", "выжимку"))
                if any(s.get("action") == a and s.get("status") != "done" for s in plan)]
        cards.append({"id": "llm", "kind": "engine", "met": bool(chosen), "chosen": chosen,
                      "title": "Модель для текста" if chosen else "Чем делать " + " и ".join(what or ["текст"]) + "?",
                      "why": ("Нужна языковая модель. Локальная работает без интернета, облачная — быстрее и умнее на длинных видео."
                              if any(e["ready"] for e in es) else
                              "Для этого нужна языковая модель, а на компьютере её пока нет. Скачай локальную (без интернета) "
                              "или подключи облачную."),
                      "options": es, "downloads": dls})
    return cards, chosen


def unmet(cards: list[dict]) -> list[dict]:
    return [c for c in cards if not c["met"]]


# ------------------------------------------------------------------------------------------------ transcripts
def _hms(sec: float) -> str:
    s = max(0, int(round(sec)))
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def srt_to_lines(text: str) -> str:
    """SRT / VTT -> «[ЧЧ:ММ:СС] текст» lines (the same shape GigaAM's .txt has). Plain text passes through."""
    t = (text or "").replace("\r", "").lstrip("﻿")
    if "-->" not in t:
        return t.strip()
    out = []
    for b in re.split(r"\n\s*\n", t.strip()):
        ls = b.split("\n")
        k = next((i for i, x in enumerate(ls) if "-->" in x), None)
        if k is None:
            continue
        m = re.search(r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?:[,.]\d+)?\s*-->", ls[k])
        body = " ".join(x.strip() for x in ls[k + 1:] if x.strip())
        body = re.sub(r"<[^>]+>", "", body)
        if m and body:
            out.append(f"[{_hms(int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + int(m.group(3)))}] {body}")
    return "\n".join(out)


def transcripts(ctx: A.Ctx, files: list[Path]) -> list[tuple[str, str, Path]]:
    """(name, «[ЧЧ:ММ:СС] текст» transcript, path) per source: the transcribe step's .srt/.txt (or the user's own)."""
    groups: dict[str, dict[str, Path]] = {}
    for r in ctx.reports or []:
        p = Path(r)
        if p.suffix.lower() in TEXT_EXT and p.is_file():
            stem = re.sub(r" \(\d+\)$", "", p.stem)
            groups.setdefault(stem, {}).setdefault(p.suffix.lower(), p)
    out = []
    for stem, g in groups.items():
        p = g.get(".srt") or g.get(".vtt") or g[".txt"]
        try:
            text = srt_to_lines(p.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        if text.strip():
            out.append((stem, text, p))
    if not out:
        media = [f for f in files if A.kind_of(f) in ("video", "audio")]
        raise A.StepError("нет расшифровки" + (" — добавь шаг «Транскрибировать» перед этим" if media else
                                              " — добавь видео/аудио (и шаг «Транскрибировать») или файл .srt/.txt"))
    return out


def chunks(text: str, size: int) -> list[str]:
    out, cur, n = [], [], 0
    for ln in text.split("\n"):
        if n + len(ln) > size and cur:
            out.append("\n".join(cur))
            cur, n = [], 0
        cur.append(ln)
        n += len(ln) + 1
    if cur:
        out.append("\n".join(cur))
    return out


def _span(text: str) -> str:
    tcs = re.findall(r"\[(\d{2}:\d{2}:\d{2})\]", text)
    return f" (с {tcs[0]} по {tcs[-1]})" if tcs else ""


# ------------------------------------------------------------------------------------------------ asking a model
def clean_answer(raw: str) -> str:
    raw = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.S)
    if "<|channel|>" in raw or "<|message|>" in raw:
        from .local_agent import parse_harmony
        raw = parse_harmony(raw)["final"] or raw
    return raw.strip()


def ask(ctx: A.Ctx, engine: str, prompt: str, timeout: float = 900) -> str:
    ctx.check()
    if engine in ASKERS:
        return clean_answer(ASKERS[engine](prompt))
    from . import ve_plan as PL
    from . import ve_task as VT
    if engine == "local_loaded" or engine.startswith("local:"):
        from . import local_llm
        if engine == "local_loaded":
            loc = VT.local_loaded()
            if not loc:
                raise A.StepError("локальная модель уже выгружена — выбери другую в карточке")
            base, model, think, fam = loc["base"], loc["model"], loc.get("thinking"), "qwen"
        else:
            key = engine[6:]
            if key not in local_llm.CATALOG:
                raise A.StepError(f"нет локальной модели {key}")
            fam = local_llm.CATALOG[key].get("family", "harmony")
            ctx.p(0.02, f"Загружаю {local_llm.CATALOG[key]['label']} в память…")
            try:
                base = local_llm.ensure(key) + "/v1"
            except RuntimeError as e:
                raise A.StepError(str(e)) from e
            model, think = "default_model", (False if fam == "qwen" else None)
        with local_llm.use():
            raw = PL.openai_ask(base, model, prompt, timeout=timeout, thinking=think, max_tokens=6000,
                                system="Reasoning: low" if fam == "harmony" else None)
        return clean_answer(raw)
    if engine in ("codex", "claude"):
        return clean_answer(VT._ask(engine, prompt, timeout=timeout))
    if engine == "grok":
        from . import grok
        with tempfile.TemporaryDirectory() as td:
            acc = grok.run({"cwd": td}, prompt, Path(td), timeout=timeout)
        text = acc.get("final") or acc.get("text") or ""
        if not text.strip():
            raise A.StepError(acc.get("error") or "Grok не ответил")
        return clean_answer(text)
    raise A.StepError(f"нет такой модели: {engine}")


def _engine(ctx: A.Ctx) -> str:
    e = resolve_engine(ctx.engine)
    if not e:
        raise A.StepError("не выбрана модель для текста — выбери её в карточке выше")
    return e


def _size(engine: str) -> int:
    return LOCAL_CHUNK if engine.startswith("local") else CLOUD_CHUNK


# ------------------------------------------------------------------------------------------------ chapters
CH_PROMPT = """Ниже расшифровка видео с таймкодами в квадратных скобках [ЧЧ:ММ:СС]{part}.
Разбей её на смысловые главы (таймкоды для описания на YouTube){howmany}.
Каждая глава — одна строка строго в формате:
ЧЧ:ММ:СС — короткое название темы (3–8 слов, по-русски)
Таймкод — момент, где тема начинается; бери его из расшифровки. {first}Только строки глав, без пояснений.

Расшифровка:
{text}"""
CH_LINE = re.compile(r"^\W*(?:\d{1,2}[.)]\s+\W*)?(?:(\d{1,2}):)?(\d{1,2}):(\d{2})\s*[\])]?\s*(?:[—–\-:|.]\s*)?(.+?)\s*$")


def parse_chapters(answer: str) -> list[tuple[int, str]]:
    out = []
    for ln in (answer or "").splitlines():
        m = CH_LINE.match(ln.strip().strip("*`"))
        if not m:
            continue
        sec = int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
        title = m.group(4).strip(" *_`\"«»")
        if title:
            out.append((sec, title))
    return out


def merge_chapters(items: list[tuple[int, str]], max_items: int = 0, min_gap: int = 20) -> list[tuple[int, str]]:
    res: list[tuple[int, str]] = []
    for sec, title in sorted(items):
        if res and sec - res[-1][0] < min_gap:
            continue
        res.append((sec, title))
    if res and res[0][0] != 0:
        res[0] = (0, res[0][1])
    if max_items and len(res) > max_items:                       # keep the first one and spread the rest evenly
        step = (len(res) - 1) / (max_items - 1) if max_items > 1 else len(res)
        res = [res[round(i * step)] for i in range(max_items)] if max_items > 1 else res[:1]
    return res


def a_chapters(ctx: A.Ctx, files: list[Path], p: dict) -> list[Path]:
    eng = _engine(ctx)
    srcs = transcripts(ctx, files)
    maxn = int(p.get("max_items") or 0)
    res = []
    for k, (name, text, _src) in enumerate(srcs):
        parts = chunks(text, _size(eng))
        found: list[tuple[int, str]] = []
        raw_all = []
        for i, part in enumerate(parts):
            ctx.p((k + i / len(parts)) / len(srcs), f"Таймкоды: {name}" + (f" (часть {i + 1} из {len(parts)})" if len(parts) > 1 else ""))
            howmany = (f", не больше {maxn}" if maxn and len(parts) == 1 else
                       ", примерно одна глава на 3–8 минут" if len(parts) == 1 else ", примерно одна глава на 3–8 минут этой части")
            ans = ask(ctx, eng, CH_PROMPT.format(part=(f", часть {i + 1} из {len(parts)}" + _span(part)) if len(parts) > 1 else "",
                                                 howmany=howmany, first="Первая глава начинается с 00:00:00. " if i == 0 else "",
                                                 text=part))
            raw_all.append(ans)
            found += parse_chapters(ans)
        chs = merge_chapters(found, maxn)
        out = ctx.out(f"{name} — таймкоды.txt")
        if chs:
            out.write_text("\n".join(f"{_hms(s)} — {t}" for s, t in chs) + "\n", encoding="utf-8")
            ctx.say(f"таймкоды {name}: {len(chs)} глав")
        else:
            out.write_text("\n\n".join(raw_all).strip() + "\n", encoding="utf-8")
            ctx.say(f"таймкоды {name}: модель ответила не по формату — сохранил ответ как есть")
        res.append(out)
    return res


# ------------------------------------------------------------------------------------------------ summary
SUM_PROMPT = """Ниже расшифровка видео{part}. Выжми из неё суть по-русски.
{length}Пиши своими словами, без воды и без вступлений вроде «В этом видео». Ответ в Markdown:
## Коротко
2–4 предложения: о чём это и главный вывод.
## Главное
маркированный список ключевых мыслей, фактов, цифр, советов{tc}.
{focus}
Расшифровка:
{text}"""
NOTES_PROMPT = """Ниже часть {i} из {n} расшифровки длинного видео{span}. Сделай плотный конспект этой части по-русски:
маркированный список всех важных мыслей, фактов, цифр, имён и советов, у каждого пункта — таймкод [ЧЧ:ММ:СС], где это сказано.
Без вступлений, только список.{focus}

Расшифровка:
{text}"""
REDUCE_PROMPT = """Ниже конспект длинного видео по частям (с таймкодами). Выжми из него суть по-русски.
{length}Без воды и без вступлений вроде «В этом видео». Ответ в Markdown:
## Коротко
2–4 предложения: о чём это и главный вывод.
## Главное
маркированный список ключевых мыслей, фактов, цифр, советов, у каждого пункта таймкод [ЧЧ:ММ:СС].
{focus}
Конспект:
{text}"""


def a_summary(ctx: A.Ctx, files: list[Path], p: dict) -> list[Path]:
    eng = _engine(ctx)
    srcs = transcripts(ctx, files)
    long = str(p.get("length") or "кратко").startswith("подроб")
    length = ("Подробно: 10–20 пунктов в «Главном», можно короткие подзаголовки по темам.\n" if long else
              "Кратко: 5–10 пунктов в «Главном».\n")
    focus = f"Особое внимание: {p['focus'].strip()}.\n" if str(p.get("focus") or "").strip() else ""
    res = []
    for k, (name, text, _src) in enumerate(srcs):
        parts = chunks(text, _size(eng))
        base = k / len(srcs)
        if len(parts) == 1:
            ctx.p(base, f"Выжимка: {name}")
            ans = ask(ctx, eng, SUM_PROMPT.format(part="", length=length, focus=focus, text=text,
                                                  tc=" (у пункта — таймкод [ЧЧ:ММ:СС], где это сказано)"))
        else:
            notes = []
            for i, part in enumerate(parts):
                ctx.p(base + i / (len(parts) + 1) / len(srcs), f"Выжимка: {name} (часть {i + 1} из {len(parts)})")
                notes.append(ask(ctx, eng, NOTES_PROMPT.format(i=i + 1, n=len(parts), span=_span(part), text=part,
                                                               focus=f"\n{focus.strip()}" if focus else "")))
            ctx.p(base + len(parts) / (len(parts) + 1) / len(srcs), f"Выжимка: {name} (собираю)")
            joined = "\n\n".join(notes)
            ans = ask(ctx, eng, REDUCE_PROMPT.format(length=length, focus=focus, text=joined[:_size(eng) * 2]))
        if not ans.strip():
            raise A.StepError("модель вернула пустой ответ")
        out = ctx.out(f"{name} — выжимка.md")
        out.write_text(f"# {name}\n\n{ans.strip()}\n", encoding="utf-8")
        res.append(out)
    return res


def preview(path: str, limit: int = 900) -> str:
    try:
        t = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    t = re.sub(r"^# .*\n+", "", t).strip()
    t = re.sub(r"(?m)^#{1,6}\s*", "", t)
    return t if len(t) <= limit else t[:limit].rsplit(" ", 1)[0] + " …"
