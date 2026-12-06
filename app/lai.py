"""Local AI personalization: its own skills, custom instructions, long-term memory and search over past chats.

Everything lives on the Mac in ~/Library/Application Support/VG/lai/:
  skills/<name>/SKILL.md   — LAI's own skills (upload/delete from the gear panel); Claude's skills (the CC cache) are
                             shown read-only and can be loaded too;
  persona.json             — «Персонализация»: about me + how to answer;
  memory.json              — facts the model saved with remember() (editable in the gear panel).
The 32K context (and the ~18K-prompt RAM ceiling on a 24 GB Mac) sets hard caps: the system prompt only carries skill
names + one-line descriptions, a short persona and the most relevant facts; full skills / chats come through tools.
"""
from __future__ import annotations

import re
import shutil
import time
import uuid
from pathlib import Path

from .common import SUP, read_json, write_json

LAI = SUP / "lai"
SKILLS_DIR = LAI / "skills"
PERSONA = LAI / "persona.json"
MEMORY = LAI / "memory.json"
PERSONA_MAX = 1500          # characters of each persona field kept
FACT_MAX = 300              # characters per remembered fact
FACTS_MAX = 200             # facts kept on disk
FACTS_PROMPT = 12           # facts injected per turn
FACTS_PROMPT_CHARS = 1400
SKILLS_PROMPT = 25          # skills listed in the system prompt
SKILL_DESC = 140            # characters of each listed description
SKILL_TEXT_MAX = 12000      # characters of a SKILL.md returned by load_skill (≈3K tokens)


# ------------------------------------------------------------------ skills
def _own_skills() -> list[dict]:
    from .cc import parse_frontmatter
    out = []
    if SKILLS_DIR.is_dir():
        for md in sorted(SKILLS_DIR.glob("*/SKILL.md")):
            t = md.read_text(encoding="utf-8", errors="replace")
            fm = parse_frontmatter(t)
            out.append({"name": fm["name"] or md.parent.name, "folder": md.parent.name, "description": fm["description"],
                        "source": "lai", "path": str(md), "mtime": int(md.stat().st_mtime)})
    return out


def _claude_skills() -> list[dict]:
    """Claude Code's skills from the CC cache (the VM is never touched here): read-only for LAI."""
    from . import cc
    data = read_json(cc.SKILLS, {}) or {}
    out = []
    for raw in data.get("items") or []:
        it = cc._skill_item(raw)
        if it["source"] in ("user", "app"):
            out.append({"name": it["name"], "folder": it.get("folder"), "description": it["description"], "source": "claude",
                        "path": "claude:" + (it.get("path") or it["name"]), "mtime": it.get("mtime"), "text": it["text"]})
    return out


def skills(with_claude: bool = True) -> list[dict]:
    own = _own_skills()
    names = {x["name"] for x in own}
    return own + ([x for x in _claude_skills() if x["name"] not in names] if with_claude else [])


def skill_text(key: str) -> dict | None:
    """By name or path: LAI's own first, then Claude's (from the cache)."""
    for x in skills():
        if key in (x["name"], x["path"], x.get("folder")):
            if x["source"] == "lai":
                return dict(x, text=Path(x["path"]).read_text(encoding="utf-8", errors="replace"))
            return x
    return None


def skill_upload(mac_path: str, replace: bool = False) -> dict:
    from .cc import _norm, _stage_skill
    src = Path(_norm(mac_path))
    if not src.exists():
        raise RuntimeError("Файл не найден")
    staged, name = _stage_skill(src)
    dst = SKILLS_DIR / name
    try:
        if dst.exists() and not replace:
            return {"exists": True, "name": name}
        if dst.exists():
            shutil.rmtree(dst)
        SKILLS_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copytree(staged, dst)
    finally:
        shutil.rmtree(staged.parent, ignore_errors=True)
    return {"ok": True, "name": name}


def skill_delete(path: str) -> None:
    p = Path(path)
    if path.startswith("claude:"):
        raise RuntimeError("Это скилл Claude — его удаляют в режиме CC")
    try:
        rel = p.resolve().relative_to(SKILLS_DIR.resolve())
    except ValueError:
        raise RuntimeError("Не скилл Local AI") from None
    # only skills/<name>/SKILL.md or skills/<name> — never the skills folder itself or anything above it
    parts = rel.parts
    if not (len(parts) == 2 and parts[1] == "SKILL.md") and len(parts) != 1:
        raise RuntimeError("Не скилл Local AI")
    folder = SKILLS_DIR.resolve() / parts[0]
    if not (folder / "SKILL.md").is_file():
        raise RuntimeError("Не скилл Local AI")
    shutil.rmtree(folder, ignore_errors=True)


# ------------------------------------------------------------------ persona
def persona() -> dict:
    d = read_json(PERSONA, {}) or {}
    return {"about": str(d.get("about") or ""), "style": str(d.get("style") or ""), "updated": d.get("updated")}


PERSONA_HISTORY = 10        # previous versions kept for undo


def _persona_raw() -> dict:
    d = read_json(PERSONA, {}) or {}
    return d if isinstance(d, dict) else {}


def _persona_write(d: dict, field: str, new: str, by: str, chat: str | None = None) -> dict | None:
    """Change one field, keeping the previous text in history (last 10). Returns the history entry (None: no change)."""
    old = str(d.get(field) or "")
    if new == old:
        return None
    ent = {"id": uuid.uuid4().hex[:8], "ts": time.time(), "field": field, "prev": old, "new": new, "by": by, "chat": chat}
    d[field] = new
    d["updated"] = ent["ts"]
    d["history"] = ([h for h in d.get("history") or [] if isinstance(h, dict)] + [ent])[-PERSONA_HISTORY:]
    return ent


def set_persona(about: str, style: str) -> dict:
    """The gear panel's «Сохранить»: both fields; other keys (history) are kept."""
    LAI.mkdir(parents=True, exist_ok=True)
    d = _persona_raw()
    _persona_write(d, "about", str(about or "")[:PERSONA_MAX], "user")
    _persona_write(d, "style", str(style or "")[:PERSONA_MAX], "user")
    write_json(PERSONA, d)
    return persona()


def _lines(t: str) -> list[str]:
    return [x.strip() for x in re.split(r"\n+", t or "") if x.strip()]


def merge_persona(old: str, new: str) -> str:
    """The model sends the whole rewritten field. Never lose what is there: if its version dropped a lot of the current
    text, treat it as an addition; duplicate lines go."""
    old, new = (old or "").strip(), re.sub(r"[ \t]+", " ", (new or "")).strip()
    if not old:
        merged = _lines(new)
    elif len(new) < len(old) * 0.6:                # looks like just the new bit (or a lossy rewrite) -> append
        merged = _lines(old) + _lines(new)
    else:
        merged = _lines(new)
    out, seen = [], set()
    for x in merged:
        k = re.sub(r"\W+", "", x.lower())
        if k and k not in seen:
            seen.add(k)
            out.append(x)
    return "\n".join(out)


def update_persona(field: str, text: str, chat: str | None = None) -> dict:
    """The model's update_persona: returns the history entry; raises ValueError with a hint for the model."""
    if field not in ("about", "style"):
        raise ValueError("field — about (факты обо мне) или style (как отвечать)")
    if not str(text or "").strip():
        raise ValueError("пустой текст")
    d = _persona_raw()
    new = merge_persona(str(d.get(field) or ""), str(text))
    if len(new) > PERSONA_MAX:
        raise ValueError(f"получилось {len(new)} символов, лимит {PERSONA_MAX}: перепиши поле целиком компактнее, "
                         f"сохранив всё важное из текущего")
    LAI.mkdir(parents=True, exist_ok=True)
    ent = _persona_write(d, field, new, "model", chat)
    if not ent:
        raise ValueError("ничего нового — это уже есть в персонализации")
    write_json(PERSONA, d)
    return ent


def undo_persona(hid: str) -> dict:
    """Put back the text a model/user change replaced (the undo is itself a change, so it can be undone too)."""
    d = _persona_raw()
    ent = next((h for h in d.get("history") or [] if isinstance(h, dict) and h.get("id") == hid), None)
    if not ent:
        raise ValueError("Эта версия уже не хранится (держу последние 10)")
    _persona_write(d, ent["field"], ent["prev"], "undo")
    write_json(PERSONA, d)
    return persona()


# ------------------------------------------------------------------ memory
def facts() -> list[dict]:
    d = read_json(MEMORY, {}) or {}
    return [f for f in d.get("facts") or [] if isinstance(f, dict) and f.get("text")]


def _save_facts(fs: list[dict]) -> None:
    LAI.mkdir(parents=True, exist_ok=True)
    write_json(MEMORY, {"facts": fs[-FACTS_MAX:]})


def remember(text: str, chat: str | None = None) -> dict:
    t = re.sub(r"\s+", " ", str(text or "")).strip()[:FACT_MAX]
    if not t:
        raise ValueError("пустой факт")
    fs = facts()
    same = next((f for f in fs if f["text"].lower() == t.lower()), None)
    if same:
        same["ts"] = time.time()
        _save_facts(fs)
        return same
    f = {"id": uuid.uuid4().hex[:8], "text": t, "ts": time.time(), "chat": chat}
    fs.append(f)
    _save_facts(fs)
    return f


def forget(key: str) -> int:
    """By id, exact text, or a substring (all matching facts go). Returns how many were removed."""
    k = str(key or "").strip().lower()
    if not k:
        return 0
    fs = facts()
    keep = [f for f in fs if not (f["id"] == k or f["text"].lower() == k or k in f["text"].lower())]
    _save_facts(keep)
    return len(fs) - len(keep)


def edit_fact(fid: str, text: str) -> None:
    fs = facts()
    for f in fs:
        if f["id"] == fid:
            f["text"] = re.sub(r"\s+", " ", str(text or "")).strip()[:FACT_MAX]
    _save_facts([f for f in fs if f["text"]])


WORD = re.compile(r"[\wё]{3,}", re.I)


def _stems(text: str) -> set[str]:
    return {w.lower()[:5] for w in WORD.findall(text or "")}      # crude stemming: Russian endings vary a lot


def relevant_facts(query: str) -> list[dict]:
    """The facts for this turn: those sharing words with the message first, then the newest; capped in count and size."""
    fs = facts()
    q = _stems(query)
    ranked = sorted(fs, key=lambda f: (len(q & _stems(f["text"])), f.get("ts") or 0), reverse=True)
    out, size = [], 0
    for f in ranked[:FACTS_PROMPT]:
        if size + len(f["text"]) > FACTS_PROMPT_CHARS:
            break
        out.append(f)
        size += len(f["text"])
    return out


# ------------------------------------------------------------------ past chats (LAI + CC)
def _date(ts) -> str:
    return time.strftime("%d.%m.%Y", time.localtime(ts)) if ts else ""


def search_chats(query: str, exclude: str | None = None, limit: int = 8) -> str:
    from . import cc
    q = [w.lower() for w in WORD.findall(query or "")]
    if not q:
        return "Пустой запрос"
    qs = {w[:5] for w in q}
    hits = []
    for c in cc.load()["chats"]:
        if c["id"] == exclude:
            continue
        best, snip = 0, ""
        title_score = len(qs & _stems(c.get("title") or "")) * 2
        for m in cc.messages(c["id"]):
            if m.get("role") == "note":
                continue
            t = m.get("text") or ""
            sc = len(qs & _stems(t))
            if sc > best:
                low = t.lower()
                pos = min([low.find(w) for w in q if low.find(w) >= 0] or [0])
                best, snip = sc, ("…" if pos > 80 else "") + t[max(0, pos - 80): pos + 160].replace("\n", " ") + "…"
        score = best + title_score
        if score:
            hits.append((score, c.get("updated") or 0, c, snip))
    hits.sort(key=lambda h: (h[0], h[1]), reverse=True)
    if not hits:
        return "В прошлых чатах ничего не нашёл"
    return "\n".join(f"- [{c['id']}] «{c.get('title')}» · {_date(c.get('updated'))} · "
                     f"{'LAI' if c.get('engine') == 'local' else 'CC'}: {snip}" for _, _, c, snip in hits[:limit])


def read_chat(cid: str, max_chars: int = 3500) -> str:
    from . import cc
    c = cc._chat(cc.load(), cid)
    if not c:
        return "Нет такого чата"
    lines = []
    for m in cc.messages(cid):
        if m.get("role") == "note":
            continue
        who = "Я" if m.get("role") == "user" else "Ассистент"
        txt = re.sub(r"\s+", " ", m.get("text") or "")[:600]
        lines.append(f"{who}: {txt}")
    body = "\n".join(lines)
    if len(body) > max_chars:                     # keep the start (the task) and the end (the outcome)
        body = body[: max_chars // 3] + "\n…\n" + body[-(max_chars * 2 // 3):]
    return f"«{c.get('title')}» · {_date(c.get('created'))} · папка {c.get('cwd')}\n{body}"


# ------------------------------------------------------------------ the system prompt part
def prompt_block(user_text: str) -> str:
    parts = []
    p = persona()
    if p["about"].strip():
        parts.append("Обо мне (пользователь):\n" + p["about"].strip())
    if p["style"].strip():
        parts.append("Как отвечать:\n" + p["style"].strip())
    fs = relevant_facts(user_text)
    if fs:
        parts.append("Что ты помнишь обо мне (память):\n" + "\n".join(f"- {f['text']}" for f in fs))
    sk = skills()[:SKILLS_PROMPT]
    if sk:
        parts.append("Скиллы (полный текст — load_skill(name), загружай только нужный):\n" + "\n".join(
            f"- {x['name']}: {(x['description'] or '').strip()[:SKILL_DESC]}" for x in sk))
    return "\n\n".join(parts)
