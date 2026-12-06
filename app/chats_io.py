"""Чаты из других сервисов в VG (Dima, 2026-12-06): импорт файлов-выгрузок, экспорт и чтение с сайтов.

Импорт (Настройки → Чаты, кнопка у каждого ИИ):
  * ChatGPT: zip или conversations.json из «Settings → Data controls → Export data» (дерево mapping, видимая ветка
    до current_node);
  * Grok: zip из экспорта данных xAI (prod-grok-backend.json: conversations[].conversation + responses[]);
  * Claude.ai: zip или conversations.json из «Settings → Privacy → Export data» (chat_messages);
  * выгрузка самого VG (vg_chats.json в zip) — переносит чаты между компьютерами.
  Чат помечается src = "<сервис>:<id>": повторный импорт обновляет его, а не дублирует. Если чат уже продолжили в VG
  (появилась своя сессия ИИ), он не перезаписывается.

Экспорт: zip с vg_chats.json (обратно в VG) и папкой md/ — по файлу на чат.

Чтение с сайтов (grok.com, chatgpt.com): отдельный процесс VG с окном браузера (app/web_reader.py). Вход — сам
пользователь в этом окне (куки остаются в профиле VG). Затем скрытое окно по внутренним адресам сайта читает список
чатов и меняется только то, что обновилось. Неофициально: сайт поменяет адреса — чтение сломается, импорт файлом
останется. Только чтение: в Grok/ChatGPT ничего не пишется.

Продолжение в VG: первое сообщение в импортированном чате уходит ИИ вместе с прошлой перепиской (with_history).
"""
from __future__ import annotations

import datetime as dt
import io
import json
import re
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from pathlib import Path

from .common import IS_WIN, ROOT, SUP, log, read_json, write_json

SYNC = SUP / "chats_sync.json"
WEB = SUP / "web"
IMPORTED = SUP / "cc" / "imported"
SITES = {"grok": {"name": "Grok", "url": "https://grok.com/", "engine": "grok"},
         "chatgpt": {"name": "ChatGPT", "url": "https://chatgpt.com/", "engine": "codex"}}
SOURCE_NAME = {"chatgpt": "ChatGPT", "grok": "Grok", "claude": "Claude", "vg": "VG"}
ENGINE_NAME = {"claude": "Claude Code", "grok": "Grok", "codex": "ChatGPT", "local": "LAI"}
AUTO_EVERY = 30 * 60
HISTORY_MAX = 60_000          # символов прошлой переписки в первом сообщении продолжения
_lock = threading.RLock()
_busy: dict[str, bool] = {}


# ------------------------------------------------------------------ время и мелочи

def ts(v) -> float | None:
    """Время из чего угодно: unix (с/мс), ISO, {"$date": ...}, {"seconds": ...}."""
    if v is None or v == "":
        return None
    if isinstance(v, dict):
        for k in ("$date", "$numberLong", "seconds"):
            if k in v:
                return ts(v[k])
        return None
    if isinstance(v, (int, float)):
        x = float(v)
        return x / 1000.0 if x > 1e12 else x
    if isinstance(v, str):
        s = v.strip()
        if re.fullmatch(r"\d+(\.\d+)?", s):
            return ts(float(s))
        s = re.sub(r"(\.\d{6})\d+", r"\1", s.replace("Z", "+00:00"))
        try:
            d = dt.datetime.fromisoformat(s)
        except ValueError:
            return None
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d.timestamp()
    return None


def _fmt(t) -> str:
    return dt.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M") if t else "?"


def _slug(s: str, n: int = 60) -> str:
    s = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", " ", s or "")
    return re.sub(r"\s+", " ", s).strip().strip(".")[:n].rstrip() or "без названия"


# ------------------------------------------------------------------ ChatGPT

def _gpt_part(p) -> str:
    if isinstance(p, str):
        return p
    if isinstance(p, dict):
        ct = p.get("content_type", "")
        if ct == "image_asset_pointer":
            return "[картинка]"
        if ct in ("audio_asset_pointer", "real_time_user_audio_video_asset_pointer"):
            return ""
        if isinstance(p.get("text"), str):
            return p["text"]
        return f"[{ct or 'вложение'}]"
    return ""


def _gpt_text(m: dict) -> str:
    c = m.get("content") or {}
    ct = c.get("content_type")
    if ct == "code":
        lang = "" if c.get("language") in (None, "unknown") else c["language"]
        return f"```{lang}\n{c.get('text', '')}\n```"
    if ct == "execution_output":
        return f"```\n{c.get('text', '')}\n```"
    if ct == "tether_quote":
        return "> " + (c.get("text") or "").replace("\n", "\n> ") + f"\n> — {c.get('title') or c.get('url') or ''}"
    if ct in ("thoughts", "reasoning_recap", "user_editable_context", "model_editable_context",
              "tether_browsing_display", "system_error", "app_pairing_content"):
        return ""
    if "parts" in c:
        return "\n".join(t for t in (_gpt_part(p) for p in c.get("parts") or []) if t)
    return c["text"] if isinstance(c.get("text"), str) else ""


def _gpt_branch(conv: dict) -> list[dict]:
    """Путь от корня до current_node — то, что видно в чате (без старых вариантов ответов)."""
    mp = conv.get("mapping") or {}
    node = conv.get("current_node")
    if node not in mp:
        leaves = [k for k, v in mp.items() if not v.get("children")]
        node = max(leaves, key=lambda k: ((mp[k].get("message") or {}).get("create_time") or 0), default=None)
    path, seen = [], set()
    while node and node in mp and node not in seen:
        seen.add(node)
        path.append(mp[node])
        node = mp[node].get("parent")
    return path[::-1]


def parse_chatgpt_conv(conv: dict, project: str | None = None) -> dict:
    msgs = []
    for n in _gpt_branch(conv):
        m = n.get("message")
        if not m:
            continue
        role = (m.get("author") or {}).get("role")
        meta = m.get("metadata") or {}
        if role not in ("user", "assistant", "tool") or meta.get("is_visually_hidden_from_conversation"):
            continue
        text = _gpt_text(m).strip()
        if text:
            msgs.append({"role": "user" if role == "user" else "assistant", "text": text, "ts": ts(m.get("create_time"))})
    cid = conv.get("conversation_id") or conv.get("id") or ""
    return {"id": cid, "title": conv.get("title") or "", "created": ts(conv.get("create_time")),
            "updated": ts(conv.get("update_time")), "project": project, "messages": msgs,
            "url": f"https://chatgpt.com/c/{cid}" if cid else ""}


# ------------------------------------------------------------------ Grok

def _grok_role(r: dict) -> str:
    return "user" if str(r.get("sender", "")).lower() in ("human", "user") else "assistant"


def parse_grok_export_item(item: dict) -> dict:
    c = item.get("conversation", item)
    msgs = []
    for r in item.get("responses") or []:
        r = r.get("response", r)
        text = (r.get("message") or r.get("query") or "").strip()
        if text:
            msgs.append({"role": _grok_role(r), "text": text, "ts": ts(r.get("create_time"))})
    msgs.sort(key=lambda m: m["ts"] or 0)
    cid = str(c.get("id") or c.get("_id") or c.get("conversation_id") or "")
    return {"id": cid, "title": c.get("title") or "", "created": ts(c.get("create_time")) or (msgs[0]["ts"] if msgs else None),
            "updated": ts(c.get("modify_time") or c.get("update_time")) or (msgs[-1]["ts"] if msgs else None),
            "project": None, "messages": msgs, "url": f"https://grok.com/chat/{cid}" if cid else ""}


def parse_grok_web(d: dict) -> dict:
    """Чат с grok.com: responses (load-responses) + дерево responseNodes; берём ветку до последнего ответа."""
    resp = {r.get("responseId"): r for r in d.get("responses") or [] if r.get("responseId")}
    parent = {n.get("responseId"): n.get("parentResponseId") for n in d.get("nodes") or []}
    for rid, r in resp.items():
        parent.setdefault(rid, r.get("parentResponseId"))
    kids = {p for p in parent.values() if p}
    leaves = [rid for rid in resp if rid not in kids] or list(resp)
    leaf = max(leaves, key=lambda k: ts(resp[k].get("createTime")) or 0, default=None)
    chain, seen = [], set()
    while leaf and leaf not in seen:
        seen.add(leaf)
        if leaf in resp:
            chain.append(resp[leaf])
        leaf = parent.get(leaf)
    if not chain and resp:        # дерева нет — просто по времени
        chain = sorted(resp.values(), key=lambda r: ts(r.get("createTime")) or 0, reverse=True)
    msgs = [{"role": _grok_role(r), "text": (r.get("message") or "").strip(), "ts": ts(r.get("createTime"))}
            for r in reversed(chain) if (r.get("message") or "").strip()]
    cid = str(d.get("id") or "")
    return {"id": cid, "title": d.get("title") or "", "created": ts(d.get("createTime")), "updated": ts(d.get("modifyTime")),
            "project": d.get("project"), "messages": msgs, "url": f"https://grok.com/chat/{cid}" if cid else ""}


def _grok_lists(data) -> list:
    if isinstance(data, dict):
        if isinstance(data.get("conversations"), list):
            return data["conversations"]
        for v in data.values():
            r = _grok_lists(v)
            if r:
                return r
    if isinstance(data, list) and data and isinstance(data[0], dict) and ("responses" in data[0] or "conversation" in data[0]):
        return data
    return []


# ------------------------------------------------------------------ Claude.ai

def parse_claude_conv(c: dict, projects: dict) -> dict:
    msgs = []
    for m in c.get("chat_messages") or []:
        text = m.get("text") or ""
        if not text and isinstance(m.get("content"), list):
            text = "\n".join(x.get("text", "") for x in m["content"] if isinstance(x, dict) and x.get("type") == "text")
        files = [f.get("file_name") for f in (m.get("attachments") or []) + (m.get("files") or []) if f.get("file_name")]
        if files:
            text += ("\n\n" if text else "") + "Файлы: " + ", ".join(files)
        if text.strip():
            msgs.append({"role": "user" if m.get("sender") == "human" else "assistant", "text": text.strip(),
                         "ts": ts(m.get("created_at"))})
    pid = (c.get("project") or {}).get("uuid") if isinstance(c.get("project"), dict) else c.get("project_uuid")
    cid = c.get("uuid") or ""
    return {"id": cid, "title": c.get("name") or "", "created": ts(c.get("created_at")), "updated": ts(c.get("updated_at")),
            "project": projects.get(pid), "messages": msgs, "url": f"https://claude.ai/chat/{cid}" if cid else ""}


# ------------------------------------------------------------------ файл -> чаты

def _read_any(path: Path) -> dict[str, bytes]:
    """Все .json файла: zip (только json, без распаковки на диск) или один json."""
    if zipfile.is_zipfile(path):
        out = {}
        with zipfile.ZipFile(path) as z:
            for i in z.infolist():
                if not i.is_dir() and i.filename.lower().endswith(".json") and i.file_size < 2 << 30:
                    out[i.filename] = z.read(i)
        return out
    return {path.name: path.read_bytes()}


def parse_file(path: str | Path) -> tuple[str, list[dict]]:
    """-> (сервис, чаты). Сервис по содержимому: chatgpt / grok / claude / vg."""
    files = _read_any(Path(path))
    if not files:
        raise ValueError("В файле нет JSON с чатами")
    data = {}
    for name, raw in files.items():
        try:
            data[name] = json.loads(raw.decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError):
            continue
    for name, d in data.items():
        if isinstance(d, dict) and d.get("vg_export"):
            return "vg", d.get("chats") or []
    convs = [d for n, d in data.items() if re.search(r"(^|/)conversations(-\d+)?\.json$", n.lower())]
    flat = [c for d in convs for c in (d if isinstance(d, list) else d.get("conversations", []))]
    if flat and isinstance(flat[0], dict) and "chat_messages" in flat[0]:
        projects = {}
        for n, d in data.items():
            if n.lower().endswith("projects.json") and isinstance(d, list):
                projects = {p.get("uuid"): p.get("name") for p in d if isinstance(p, dict)}
        return "claude", [parse_claude_conv(c, projects) for c in flat]
    if flat and isinstance(flat[0], dict) and "mapping" in flat[0]:
        return "chatgpt", [parse_chatgpt_conv(c) for c in flat]
    if isinstance(next(iter(data.values()), None), list) and data and "mapping" in (next(iter(data.values()))[:1] or [{}])[0]:
        return "chatgpt", [parse_chatgpt_conv(c) for c in next(iter(data.values()))]
    for d in data.values():
        items = _grok_lists(d)
        if items:
            return "grok", [parse_grok_export_item(i) for i in items]
    raise ValueError("Не узнал выгрузку: нужен zip или JSON из ChatGPT, Grok, Claude или VG")


# ------------------------------------------------------------------ чаты -> VG

def _project_for(s: dict, engine: str, source: str, name: str | None) -> dict:
    """Проект VG для чатов сервиса: его проект («Имя · Grok») или общий «Чаты из Grok» (у VG чаты без проекта
    через какое-то время чистятся, импортированные — никогда)."""
    from . import cc
    key = f"{source}:{name or ''}"
    hit = next((p for p in s["projects"] if p.get("src") == key and cc.proj_engine(p) == engine), None)
    if hit:
        return hit
    path = IMPORTED / source / _slug(name or "_все", 50)
    path.mkdir(parents=True, exist_ok=True)
    label = f"{name} · {SOURCE_NAME.get(source, source)}" if name else f"Чаты из {SOURCE_NAME.get(source, source)}"
    p = {"id": cc._id("p"), "name": label, "path": cc._norm(path), "parent": None,
         "created": time.time(), "open": False, "engine": engine, "src": key}
    s["projects"].append(p)
    return p


def merge(engine: str, source: str, chats: list[dict]) -> dict:
    """Чаты в VG под этим ИИ. Новые добавляются, изменённые обновляются, продолженные в VG не трогаются."""
    from . import cc
    added = updated = same = kept = 0
    with cc._lock:
        s = cc.load()
        by_src = {c.get("src"): c for c in s["chats"] if c.get("src")}
        for ch in chats:
            msgs_in = [m for m in ch.get("messages") or [] if m.get("text")]
            if not msgs_in:
                continue
            src_tag = ch.get("src") or f"{source}:{ch.get('id') or uuid.uuid4().hex}"
            now = time.time()
            title = (ch.get("title") or cc.title_from(next((m["text"] for m in msgs_in if m["role"] == "user"), "")))[:80]
            old = by_src.get(src_tag)
            if old and (old.get("session_id") or len(cc.messages(old["id"])) > old.get("src_n", 0)):
                kept += 1                       # уже продолжен в VG — не перезаписываем
                continue
            if old and old.get("src_n") == len(msgs_in) and old.get("title") == title:
                same += 1
                continue
            cid = old["id"] if old else cc._id("c")
            msgs = [{"id": f"m{cid[1:]}{i:05d}", "role": m["role"], "text": m["text"],
                     **({"files": []} if m["role"] == "user" else {}), "ts": m.get("ts") or now}
                    for i, m in enumerate(msgs_in)]
            cc.save_messages(cid, msgs)
            src0 = src_tag.split(":", 1)[0] if source == "vg" else source
            proj = _project_for(s, engine, src0, ch.get("project"))
            meta = {"title": title, "updated": ch.get("updated") or msgs[-1]["ts"], "src_n": len(msgs),
                    "src_url": ch.get("url") or "", "project": proj["id"], "cwd": proj["path"]}
            if old:
                old.update(meta)
                updated += 1
            else:
                s["chats"].append({"id": cid, "engine": engine, "device": "mac", "model": None,
                                   "effort": "high", "ultra": False, "created": ch.get("created") or msgs[0]["ts"],
                                   "session_id": None, "status": "done", "status_text": "", "run": None,
                                   "imported": source, "src": src_tag, "opened": None, **meta})
                if engine == "claude":
                    s["chats"][-1]["model"] = cc.DEFAULT_MODEL
                added += 1
        cc.save(s)
    log(f"[chats] {source} -> {engine}: +{added} ~{updated} ={same} kept {kept}")
    return {"added": added, "updated": updated, "same": same, "kept": kept, "total": len(chats)}


def import_file(path: str, engine: str) -> dict:
    source, chats = parse_file(path)
    r = merge(engine, source, chats)
    return {"source": SOURCE_NAME.get(source, source), **r}


def with_history(c: dict | None, msg: dict | None) -> dict | None:
    """Первое своё сообщение в импортированном чате: ИИ получает и прошлую переписку (у него её нет)."""
    if not msg or not c or not c.get("src") or c.get("session_id"):
        return msg
    from . import cc
    prev = [m for m in cc.messages(c["id"]) if m["id"] != msg["id"]][: c.get("src_n") or 0]
    if not prev:
        return msg
    src = SOURCE_NAME.get((c.get("src") or "").split(":")[0], "другом сервисе")
    who = {"user": "Пользователь", "assistant": src}
    lines = [f"{who.get(m['role'], m['role'])}: {m['text']}" for m in prev]
    hist = "\n\n".join(lines)
    if len(hist) > HISTORY_MAX:
        hist = "…\n" + hist[-HISTORY_MAX:]
    text = (f"Это продолжение разговора, который был в {src}. Прошлая переписка:\n\n<history>\n{hist}\n</history>\n\n"
            f"Новое сообщение:\n{msg.get('text') or ''}")
    return {**msg, "text": text}


# ------------------------------------------------------------------ экспорт

def export_zip(engine: str, dest: str | Path) -> dict:
    from . import cc
    s = cc.load()
    projs = {p["id"]: p["name"] for p in s["projects"]}
    chats, used = [], set()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for c in sorted((c for c in s["chats"] if (c.get("engine") or "claude") == engine),
                        key=lambda c: c.get("created") or 0):
            msgs = [{"role": m["role"], "text": m.get("text") or "", "ts": m.get("ts")} for m in cc.messages(c["id"])
                    if m.get("role") in ("user", "assistant") and m.get("text")]
            if not msgs:
                continue
            item = {"id": c.get("src") and c["src"].split(":", 1)[-1] or c["id"], "src": c.get("src") or f"vg:{c['id']}",
                    "title": c.get("title") or "", "created": c.get("created"), "updated": c.get("updated"),
                    "project": projs.get(c.get("project")), "url": c.get("src_url") or "", "messages": msgs}
            chats.append(item)
            name = f"{dt.datetime.fromtimestamp(item['created'] or time.time()):%Y-%m-%d}_{_slug(item['title'])}_{c['id'][-6:]}.md"
            while name in used:
                name = name[:-3] + "_.md"
            used.add(name)
            who = {"user": "Я", "assistant": ENGINE_NAME.get(engine, engine)}
            md = [f"# {item['title'] or 'без названия'}", "", f"- Создан: {_fmt(item['created'])}",
                  f"- Сообщений: {len(msgs)}"] + ([f"- Проект: {item['project']}"] if item["project"] else []) \
                + ([f"- Ссылка: {item['url']}"] if item["url"] else []) + ["", "---", ""]
            for m in msgs:
                md += [f"## {who[m['role']]} · {_fmt(m['ts'])}", "", m["text"], ""]
            z.writestr(f"md/{name}", "\n".join(md))
        z.writestr("vg_chats.json", json.dumps({"vg_export": 1, "engine": engine, "exported": time.time(), "chats": chats},
                                              ensure_ascii=False))
    Path(dest).write_bytes(buf.getvalue())
    return {"chats": len(chats), "path": str(dest)}


# ------------------------------------------------------------------ чтение с сайтов

def sync_state() -> dict:
    st = read_json(SYNC, {})
    st = st if isinstance(st, dict) else {}
    for k in SITES:
        st.setdefault(k, {"on": False})
        st[k]["busy"] = bool(_busy.get(k))
    return st


def _set(site: str, **kw) -> None:
    with _lock:
        st = read_json(SYNC, {})
        st = st if isinstance(st, dict) else {}
        st.setdefault(site, {}).update(kw)
        write_json(SYNC, st)


def _reader_cmd(*args: str) -> list[str]:
    """Тот же VG отдельным процессом: frozen (VG.exe) сам передаёт аргументы в main.py, иначе python main.py."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--vg-web", *args]
    return [sys.executable, str(ROOT / "app" / "main.py"), "--vg-web", *args]


def login(site: str) -> None:
    """Окно сайта: человек входит сам; как только вход есть, окно прячется и тот же процесс читает чаты."""
    if site not in SITES or _busy.get(site):
        return
    _set(site, on=True, error="")
    threading.Thread(target=_go, args=(site, "login"), name=f"chats-login-{site}", daemon=True).start()


def disconnect(site: str) -> None:
    _set(site, on=False, note="", error="")


def _known(site: str) -> dict:
    """{id: время изменения} уже прочитанных чатов — сайт отдаёт заново только изменившиеся."""
    from . import cc
    out = {}
    for c in cc.load()["chats"]:
        src = c.get("src") or ""
        if src.startswith(site + ":") and c.get("src_mtime"):
            out[src.split(":", 1)[1]] = c["src_mtime"]
    return out


def pull(site: str, wait: bool = False) -> dict | None:
    if site not in SITES:
        return None
    if _busy.get(site):
        return {"busy": True}
    if wait:
        return _go(site, "pull")
    threading.Thread(target=_go, args=(site, "pull"), name=f"chats-pull-{site}", daemon=True).start()
    return {"started": True}


def _apply(site: str, res: dict) -> dict:
    """Прочитанные чаты (все или часть, если чтение оборвалось) -> VG."""
    chats, mt = [], {}
    for d in res.get("chats") or []:
        if d.get("same"):
            continue
        try:
            ch = parse_chatgpt_conv(d["data"], d.get("project")) if site == "chatgpt" else parse_grok_web(d)
        except Exception as e:  # noqa: BLE001 — один странный чат не должен ронять остальные
            log("[chats] parse", site, d.get("id"), e)
            continue
        ch["src"] = f"{site}:{ch['id']}"
        mt[ch["src"]] = str(d.get("mtime") or "")
        chats.append(ch)
    r = merge(SITES[site]["engine"], site, chats)
    _stamp_mtimes(mt)
    return r


def _go(site: str, mode: str) -> dict:
    """mode login: окно входа, затем чтение в нём же; pull: скрытое окно с сохранённым входом."""
    if _busy.get(site):
        return {"busy": True}
    _busy[site] = True
    box: dict = {}
    try:
        _set(site, note="Войди в открывшемся окне — дальше VG прочитает чаты сам" if mode == "login" else "Читаю чаты…",
             error="")
        stage = WEB / "pull"
        stage.mkdir(parents=True, exist_ok=True)
        known, out = stage / f"{site}-known.json", stage / f"{site}-out.json"
        left = read_json(out, {}) or {}
        if left.get("chats"):                 # прошлое чтение дописало файл, когда VG уже был закрыт
            _apply(site, left)
        out.unlink(missing_ok=True)
        write_json(known, _known(site))
        subprocess.run(_reader_cmd(mode, site, str(known), str(out)), timeout=3 * 3600)
        res = read_json(out, {}) or {"state": "error", "err": "окно чтения закрылось без ответа"}
        state, n = res.get("state"), len(res.get("chats") or [])
        r = _apply(site, res) if n else {"added": 0, "updated": 0}
        out.unlink(missing_ok=True)
        box.update(r)
        got = f"новых {r['added']}, обновлено {r['updated']}"
        if state == "done":
            _set(site, last=time.time(), count=n, error="", note=f"Чатов на сайте: {n} · {got}")
        elif state == "login":
            _set(site, error=("Окно закрыто до входа: нажми «Войти»" if mode == "login" and not n
                              else "Вход в сайт слетел: нажми «Войти»"), note=got if n else "")
        else:
            _set(site, error=f"Не дочитал: {res.get('err') or state}" + (f" (успел: {got})" if n else ""), note="")
    except subprocess.TimeoutExpired:
        _set(site, error="Чтение заняло слишком долго", note="")
    except Exception as e:  # noqa: BLE001
        log("[chats] pull", site, e)
        _set(site, error=str(e)[:200], note="")
    finally:
        _busy[site] = False
    return box

def _stamp_mtimes(mt: dict) -> None:
    if not mt:
        return
    from . import cc
    with cc._lock:
        s = cc.load()
        for c in s["chats"]:
            if c.get("src") in mt and not c.get("session_id"):
                c["src_mtime"] = mt[c["src"]]
        cc.save(s)


def _auto_loop() -> None:
    time.sleep(90)
    while True:
        st = sync_state()
        for site in SITES:
            x = st.get(site) or {}
            if x.get("on") and not x.get("busy") and "войти" not in (x.get("error") or "").lower() \
                    and time.time() - (x.get("last") or 0) > AUTO_EVERY:
                pull(site, wait=True)
        time.sleep(120)


def start() -> None:
    threading.Thread(target=_auto_loop, name="chats-auto", daemon=True).start()


# ------------------------------------------------------------------ HTTP

def blueprint():
    from flask import Blueprint, jsonify, request
    bp = Blueprint("chats_io", __name__)

    @bp.get("/api/chats/sync")
    def api_sync():
        return jsonify(ok=True, sites=sync_state())

    @bp.post("/api/chats/import")
    def api_import():
        b = request.get_json(silent=True) or {}
        eng = b.get("engine") if b.get("engine") in ENGINE_NAME else "claude"
        try:
            return jsonify(ok=True, **import_file(str(b.get("path") or ""), eng))
        except (OSError, ValueError, zipfile.BadZipFile) as e:
            return jsonify(ok=False, error=str(e))

    @bp.post("/api/chats/site/<site>/<action>")
    def api_site(site, action):
        if site not in SITES:
            return jsonify(ok=False, error="нет такого сайта")
        if action == "login":
            login(site)
        elif action == "pull":
            pull(site)
        elif action == "off":
            disconnect(site)
        return jsonify(ok=True, sites=sync_state())
    return bp
