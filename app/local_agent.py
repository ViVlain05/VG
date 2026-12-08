"""Agent harness for the local engine (gpt-oss-20b on MLX): a small toolset, folded into the same CC chat UI as the
Claude path (plan %, action line, question cards, context line, final message).

Why our own harmony parsing: mlx_lm.server has no gpt-oss tool parser, so the reply arrives as raw harmony text —
  <|channel|>analysis<|message|>…<|end|><|start|>assistant<|channel|>commentary to=functions.NAME <|constrain|>json<|message|>{…}
(generation stops at <|call|>) or …<|channel|>final<|message|>answer. History goes back through the chat template in
the shapes it expects: assistant {thinking, tool_calls:[one call]} and {role: tool, name, content}.
Lessons from github.com/DG1001/local-agentic-coding-24gb: few tools, short system prompt, reasoning on,
max_tokens >= 8192 (reasoning can eat 4k), no tool_choice=required, nudges only for malformed calls.
"""
from __future__ import annotations

import html
import json
import os
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import local_llm
from .common import IS_WIN, SYS_PATH, log, read_json, write_json

MAX_STEPS = 100            # per turn; «Продолжить» (or typing «продолжай») gives a fresh budget on the same history
MAX_BAD = 3                 # malformed tool calls in a row before giving up
MAX_TOKENS = 8192
OUT_LIMIT = 12000           # characters of a tool result sent back to the model
CTX_KEEP = 0.8              # compact old tool results above this share of the context window

SYSTEM = """Ты — локальный агент VG на Mac. Рабочая папка: {cwd}
Ты работаешь с полным доступом: читаешь и пишешь файлы, запускаешь команды (zsh/bash), ищешь в интернете.
Правила:
- Действуй инструментами, а не описывай, что собираешься сделать.
- Задачу из нескольких шагов сначала разложи в план через todo_write (2–6 пунктов) и обновляй статусы по ходу.
  Поле activeForm — 1–3 слова, 3-е лицо настоящего времени по-русски: «Создаёт файл», «Читает код», «Запускает тесты».
- Пути относительные — от рабочей папки.
- Если без ответа человека не обойтись — спроси через ask_user (варианты ответа, коротко).
- Память: важное и долгое обо мне (предпочтения, факты, договорённости) сохраняй через remember; устаревшее — forget.
- Если я ссылаюсь на прошлые разговоры («помнишь», «мы обсуждали», «как в прошлый раз») — сначала search_chats,
  при необходимости read_chat, и только потом отвечай.
- Если задача подходит под скилл из списка — сначала load_skill и следуй ему.
- «Правила чата» — постоянная база этого чата; соблюдай их всегда, файлы-базу читай read_file, когда они нужны.
  Сам определяй и запоминай их: как только я (даже мимоходом) задаю долгое правило для этого чата — шаблон, стиль, формат,
  тон, соглашения, «всегда/никогда/впредь/в этом чате делаем так» — сразу вызови update_chat_rules: слей с текущими
  правилами кратко, без повторов; если я назвал файл как шаблон/образец — добавь его путь в files. Разовые просьбы
  к одному ответу правилами не считай.
- Куда что сохранять: правило только для этого чата → update_chat_rules; долгое и общее обо мне → update_persona
  (about — кто я и чем работаю, style — как мне отвечать во всех чатах); конкретный факт/деталь, которая может
  пригодиться (имя клиента, кодек проекта, дата) → remember. Разовое и сиюминутное не сохраняй вовсе.
- Ответ оформляй Markdown: списки, **жирный** для главного, `код`, таблицы — когда они уместны.
- Скачал или создал видео/аудио/картинку — назови в ответе имя файла или путь (`clip.mp4`): VG сам покажет плеер и кнопки «Открыть» / «Показать в Finder».
- Когда всё готово, ответь коротким итогом по-русски без вызова инструментов."""

TOOLS = [
    ("list_dir", "Список файлов и папок.", {"path": ("string", "Папка (по умолчанию рабочая)")}, []),
    ("read_file", "Прочитать текстовый файл (с номерами строк).",
     {"path": ("string", "Путь к файлу"), "offset": ("integer", "С какой строки (с 1)"), "limit": ("integer", "Сколько строк")},
     ["path"]),
    ("write_file", "Создать или полностью перезаписать файл.", {"path": ("string", "Путь"), "content": ("string", "Весь текст файла")},
     ["path", "content"]),
    ("edit_file", "Заменить точный фрагмент текста в файле.",
     {"path": ("string", "Путь"), "old": ("string", "Точный старый фрагмент"), "new": ("string", "Новый фрагмент")},
     ["path", "old", "new"]),
    ("bash", "Выполнить команду оболочки в рабочей папке и вернуть вывод.",
     {"command": ("string", "Команда"), "timeout": ("integer", "Секунд, по умолчанию 120")}, ["command"]),
    ("web_search", "Поиск в интернете (DuckDuckGo): заголовки, ссылки, фрагменты.", {"query": ("string", "Запрос")}, ["query"]),
    ("web_fetch", "Открыть страницу и вернуть её текст.", {"url": ("string", "Адрес")}, ["url"]),
    ("todo_write", "План задачи: весь список пунктов с текущими статусами.",
     {"todos": ("array", "Пункты: {content, activeForm, status: pending|in_progress|completed}")}, ["todos"]),
    ("load_skill", "Полный текст скилла (SKILL.md) по имени из списка скиллов.", {"name": ("string", "Имя скилла")}, ["name"]),
    ("remember", "Запомнить факт обо мне надолго (между чатами). Коротко, одна мысль.", {"fact": ("string", "Факт")}, ["fact"]),
    ("forget", "Забыть факт из памяти (по тексту или его части).", {"fact": ("string", "Что забыть")}, ["fact"]),
    ("search_chats", "Поиск по прошлым чатам (Local AI и Claude Code): названия, даты, фрагменты, id.",
     {"query": ("string", "Ключевые слова")}, ["query"]),
    ("update_chat_rules", "Запомнить «Правила чата» — постоянную базу ЭТОГО чата (шаблон, стиль, формат, договорённости), "
     "которая всегда будет у тебя перед глазами. Вызывай САМ, без просьбы, как только я задаю долгое правило для этого чата. "
     "Передай ВЕСЬ новый текст правил: старые + новое, слитно и кратко, без повторов.",
     {"text": ("string", "Полный новый текст правил чата (до 3000 символов), коротко, пунктами"),
      "note": ("string", "Что запомнил — одной короткой фразой"),
      "files": ("array", "Необязательно: пути файлов-шаблонов, на которые я сослался как на базу (строки)")},
     ["text", "note"]),
    ("update_persona", "Обновить мою персонализацию — долгое: about = факты обо мне (кто я, работа, инструменты, проекты), "
     "style = как мне отвечать (тон, длина, формат, язык). Вызывай сам, когда узнал что-то долгое и общее для всех чатов. "
     "Передай ВСЁ поле целиком: текущий текст + новое, компактно, без повторов, ничего важного не теряя.",
     {"field": ("string", "about или style"), "text": ("string", "Полный новый текст поля"),
      "note": ("string", "Что добавил — короткой фразой")}, ["field", "text", "note"]),
    ("read_chat", "Прочитать прошлый чат по id из search_chats (начало и конец переписки).", {"id": ("string", "id чата")}, ["id"]),
    ("ask_user", "Спросить человека и дождаться ответа.",
     {"questions": ("array", "Вопросы: {question, header, options: [{label, description}], multiSelect}")}, ["questions"]),
]


def tool_specs() -> list[dict]:
    out = []
    for name, desc, props, req in TOOLS:
        p = {}
        for k, (typ, d) in props.items():
            p[k] = {"type": typ, "description": d}
            if typ == "array":
                p[k]["items"] = {"type": "string"} if k == "files" else {"type": "object"}
        out.append({"type": "function", "function": {"name": name, "description": desc,
                                                       "parameters": {"type": "object", "properties": p, "required": req}}})
    return out


TOOL_NAMES = {t[0] for t in TOOLS}
# local tool -> the Claude tool name the CC UI already knows (action words, details)
UI_NAME = {"list_dir": "Glob", "read_file": "Read", "write_file": "Write", "edit_file": "Edit", "bash": "Bash",
           "web_search": "WebSearch", "web_fetch": "WebFetch", "load_skill": "Skill", "remember": "Memory",
           "forget": "Memory", "search_chats": "History", "read_chat": "History", "update_chat_rules": "Rules",
           "update_persona": "Persona"}


# ------------------------------------------------------------------ harmony
HDR = re.compile(r"<\|start\|>|<\|end\|>|<\|return\|>|<\|call\|>")


def parse_harmony(text: str) -> dict:
    """Raw gpt-oss output -> {analysis, final, call: (name, args_text) | None}. Tolerates missing start/end tokens."""
    out = {"analysis": "", "final": "", "call": None, "commentary": ""}
    if "<|channel|>" not in text and "<|message|>" not in text:
        m = re.match(r"(?s)\s*analysis(.*?)assistant(?:final|commentary)(.*)$", text)
        if m:                                       # special tokens stripped by a detokenizer: best effort
            out["analysis"], rest = m.group(1).strip(), m.group(2)
            c = re.match(r"(?s)\s*to=(?:functions\.)?([\w\-]+)\s*(?:json)?(.*)$", rest)
            if c:
                out["call"] = (c.group(1), c.group(2).strip())
            else:
                out["final"] = rest.strip()
            return out
        out["final"] = text.strip()                 # plain text (template without harmony)
        return out
    for seg in HDR.split(text):
        if "<|message|>" not in seg:
            continue
        head, body = seg.split("<|message|>", 1)
        ch = re.search(r"<\|channel\|>\s*(\w+)", head)
        ch = ch.group(1) if ch else ("analysis" if "analysis" in head else "final")
        to = re.search(r"to=(?:functions\.)?([\w\-]+)", head)
        body = body.strip()
        if to and to.group(1) != "assistant":
            out["call"] = (to.group(1), body)
        elif ch == "analysis":
            out["analysis"] += (("\n" if out["analysis"] else "") + body)
        elif ch == "commentary":
            out["commentary"] += body
        else:
            out["final"] += body
    return out


def parse_args(raw: str) -> dict:
    t = (raw or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    if not t:
        return {}
    try:
        v = json.loads(t)
    except ValueError:
        m = re.search(r"\{.*\}", t, re.S)           # junk around the object
        if not m:
            raise
        v = json.loads(m.group(0))
    if not isinstance(v, dict):
        raise ValueError("аргументы — не объект")
    return v


# ------------------------------------------------------------------ tools
def _path(cwd: str, p: str | None) -> Path:
    q = Path(str(p or ".")).expanduser()
    return q if q.is_absolute() else Path(cwd) / q


def _cut(s: str, n: int = OUT_LIMIT) -> str:
    return s if len(s) <= n else s[: n // 2] + f"\n…[обрезано {len(s) - n} симв.]…\n" + s[-n // 2:]


def run_tool(name: str, a: dict, cwd: str, cid: str | None = None) -> str:
    from . import lai
    if name == "load_skill":
        x = lai.skill_text(str(a.get("name") or ""))
        if not x:
            return "Нет такого скилла. Есть: " + ", ".join(s["name"] for s in lai.skills()[:40])
        return _cut(x["text"], lai.SKILL_TEXT_MAX)
    if name == "remember":
        f = lai.remember(str(a.get("fact") or ""), cid)
        return f"Запомнил: {f['text']}"
    if name == "forget":
        n = lai.forget(str(a.get("fact") or ""))
        return f"Забыл фактов: {n}" if n else "Такого в памяти нет"
    if name == "search_chats":
        return lai.search_chats(str(a.get("query") or ""), exclude=cid)
    if name == "update_persona":
        from . import cc
        try:
            ent = lai.update_persona(str(a.get("field") or ""), str(a.get("text") or ""), cid)
        except ValueError as e:
            return f"Не обновил: {e}"
        if cid:
            note = re.sub(r"\s+", " ", str(a.get("note") or "")).strip()[:200]
            msgs = cc.messages(cid)
            msgs.append({"id": cc._id("m"), "role": "note", "kind": "persona", "undo": ent["id"], "ts": time.time(),
                         "text": "Обновил персонализацию" + (f": {note}" if note else "")})
            cc.save_messages(cid, msgs)
            cc._update_chat(cid, lambda x: x.update(notes=int(x.get("notes") or 0) + 1))
        return f"Персонализация ({ent['field']}) обновлена"
    if name == "update_chat_rules":
        from . import cc
        if not cid:
            return "Ошибка: нет чата"
        old = (cc._chat(cc.load(), cid) or {}).get("rules") or {}
        new = a.get("files") if isinstance(a.get("files"), list) else ([a["files"]] if isinstance(a.get("files"), str) else [])
        new = [str(_path(cwd, f)) for f in new if isinstance(f, str) and f.strip()]
        r = cc.clean_rules(a.get("text"), list(old.get("files") or []) + new)
        cc._update_chat(cid, lambda x: x.update(rules=r))
        note = re.sub(r"\s+", " ", str(a.get("note") or "")).strip()[:200]
        cc.add_note(cid, "Запомнил правило чата" + (f": {note}" if note else ""), "rules")
        cut = len(str(a.get("text") or "").strip()) > cc.RULES_MAX
        return "Правила обновлены" + (f" (обрезано до {cc.RULES_MAX} символов — сократи)" if cut else "")
    if name == "read_chat":
        return lai.read_chat(str(a.get("id") or "").strip("[] "))
    if name == "list_dir":
        d = _path(cwd, a.get("path"))
        if not d.is_dir():
            return f"Ошибка: нет папки {d}"
        items = sorted(d.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:300]
        return "\n".join((x.name + "/") if x.is_dir() else f"{x.name}  ({x.stat().st_size} Б)" for x in items) or "(пусто)"
    if name == "read_file":
        f = _path(cwd, a.get("path"))
        if not f.is_file():
            return f"Ошибка: нет файла {f}"
        lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        off = max(1, int(a.get("offset") or 1))
        lim = int(a.get("limit") or 400)
        return _cut("\n".join(f"{i:5}\t{t}" for i, t in enumerate(lines[off - 1: off - 1 + lim], off))) or "(пустой файл)"
    if name == "write_file":
        f = _path(cwd, a.get("path"))
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(str(a.get("content") or ""), encoding="utf-8")
        return f"Записан {f} ({f.stat().st_size} Б)"
    if name == "edit_file":
        f = _path(cwd, a.get("path"))
        if not f.is_file():
            return f"Ошибка: нет файла {f}"
        t = f.read_text(encoding="utf-8", errors="replace")
        old, new = str(a.get("old") or ""), str(a.get("new") or "")
        n = t.count(old) if old else 0
        if n != 1:
            return f"Ошибка: фрагмент найден {n} раз(а) — нужен ровно один. Прочитай файл и уточни old."
        f.write_text(t.replace(old, new, 1), encoding="utf-8")
        return f"Исправлен {f}"
    if name == "bash":
        to = max(5, min(int(a.get("timeout") or 120), 1800))
        try:
            if IS_WIN:                  # Windows: PowerShell (the model is told so in the system prompt)
                r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", str(a.get("command") or "")],
                                   cwd=cwd, capture_output=True, text=True, timeout=to, errors="replace",
                                   env=dict(os.environ, PATH=SYS_PATH), creationflags=0x08000000)
            else:
                r = subprocess.run(str(a.get("command") or ""), shell=True, cwd=cwd, capture_output=True, text=True,
                                   timeout=to, env={"PATH": SYS_PATH, "HOME": str(Path.home()), "LANG": "en_US.UTF-8"},
                                   errors="replace", executable="/bin/zsh" if Path("/bin/zsh").exists() else "/bin/bash")
            return _cut(f"[код {r.returncode}]\n" + (r.stdout or "") + (("\n[stderr]\n" + r.stderr) if r.stderr else ""))
        except subprocess.TimeoutExpired:
            return f"Ошибка: команда не уложилась в {to} с"
    if name == "web_search":
        return web_search(str(a.get("query") or ""))
    if name == "web_fetch":
        return web_fetch(str(a.get("url") or ""))
    return f"Ошибка: нет инструмента {name}"


UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Safari/605.1.15"}


def _fetch(url: str, data: bytes | None = None, timeout: float = 20) -> str:
    req = urllib.request.Request(url, data=data, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(3_000_000).decode(r.headers.get_content_charset() or "utf-8", errors="replace")


def web_search(q: str) -> str:
    try:
        page = _fetch("https://html.duckduckgo.com/html/", urllib.parse.urlencode({"q": q}).encode())
    except Exception as e:  # noqa: BLE001
        return f"Ошибка поиска: {e}"
    out = []
    for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a[^>]+class="result__a"|$)', page, re.S):
        href = m.group(1)
        if "uddg=" in href:
            href = urllib.parse.unquote(re.search(r"uddg=([^&]+)", href).group(1))
        title = html.unescape(re.sub("<[^>]+>", "", m.group(2))).strip()
        sn = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', m.group(3), re.S)
        snip = html.unescape(re.sub("<[^>]+>", "", sn.group(1))).strip() if sn else ""
        out.append(f"{len(out) + 1}. {title}\n   {href}\n   {snip}")
        if len(out) >= 8:
            break
    return "\n".join(out) or "Ничего не нашёл"


def web_fetch(url: str) -> str:
    if not re.match(r"https?://", url):
        return "Ошибка: нужен адрес http(s)://"
    try:
        page = _fetch(url)
    except Exception as e:  # noqa: BLE001
        return f"Ошибка: {e}"
    page = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", page)
    txt = html.unescape(re.sub(r"(?s)<[^>]+>", " ", page))
    return _cut(re.sub(r"\s+\n", "\n", re.sub(r"[ \t]+", " ", txt)).strip(), 8000)


# ------------------------------------------------------------------ talking to the server
_FAM = threading.local()          # the model family of the turn running in this thread ("harmony" | "qwen")


def family() -> str:
    return getattr(_FAM, "family", "harmony")


def adapt_messages(msgs: list[dict], fam: str) -> list[dict]:
    """The transcript is stored one way (OpenAI-style, thinking in "thinking", tool arguments as dicts); Qwen's chat
    template wants reasoning_content and a content string on every assistant message (so do the other families)."""
    if fam == "harmony":
        return msgs
    out = []
    for m in msgs:
        m = dict(m)
        if m.get("role") == "assistant":
            th = m.pop("thinking", None)
            if th:
                m["reasoning_content"] = th
            m.setdefault("content", "")
        out.append(m)
    return out


def request_body(messages: list[dict], effort: str, fam: str) -> dict:
    eff = effort if effort in local_llm.EFFORTS else "medium"
    body = {"model": "default_model", "messages": adapt_messages(messages, fam), "tools": tool_specs(), "stream": True,
            "stream_options": {"include_usage": True}, "max_tokens": MAX_TOKENS}
    if fam == "qwen":                 # Qwen3.x: thinking off for low; Qwen's recommended sampling per mode
        think = eff != "low"
        body.update(temperature=0.6 if think else 0.7, top_p=0.95 if think else 0.8, top_k=20,
                    chat_template_kwargs={"enable_thinking": think})
    elif fam == "generic":            # Gemma / Mistral / Llama / LFM / …: their own template, moderate sampling
        body.update(temperature=0.6, top_p=0.95)
    else:                             # gpt-oss: "Reasoning: low|medium|high" in the harmony system message
        body.update(temperature=0.7, top_p=0.95, chat_template_kwargs={"reasoning_effort": eff})
    return body


def _as_harmony(reasoning: str, content: str) -> str:
    """Server-split output (Qwen: reasoning + content) in the harmony shape parse_harmony already reads."""
    out = ""
    if reasoning.strip():
        out += "<|start|>assistant<|channel|>analysis<|message|>" + reasoning + "<|end|>"
    if content:
        out += "<|start|>assistant<|channel|>final<|message|>" + content + "<|end|>"
    return out


QWEN_CALL = re.compile(r"<tool_call>\s*<function=([\w\-.]+)>(.*?)</function>\s*(?:</tool_call>|$)", re.S)
QWEN_PARAM = re.compile(r"<parameter=([\w\-]+)>\n?(.*?)\n?</parameter>", re.S)


def parse_qwen_calls(content: str) -> tuple[str, list[dict]]:
    """Fallback for Qwen XML tool calls left in the content (server parser off). -> (content without calls, calls)."""
    calls = []
    for m in QWEN_CALL.finditer(content):
        args = {}
        for pm in QWEN_PARAM.finditer(m.group(2)):
            v = pm.group(2)
            try:
                args[pm.group(1)] = json.loads(v)
            except ValueError:
                args[pm.group(1)] = v
        calls.append({"type": "function", "function": {"name": m.group(1), "arguments": args}})
    return (QWEN_CALL.sub("", content).strip() if calls else content), calls


HERMES_CALL = re.compile(r"<tool_call>\s*(\{.*?\})\s*(?:</tool_call>|$)", re.S)
MISTRAL_CALL = re.compile(r"\[TOOL_CALLS\]\s*([\w\-.]+)\s*\[ARGS\]\s*(\{.*\})", re.S)


def _json_call(obj) -> dict | None:
    if not isinstance(obj, dict) or not obj.get("name"):
        return None
    args = obj.get("arguments", obj.get("parameters", {}))
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            pass
    return {"type": "function", "function": {"name": obj["name"], "arguments": args}}


def parse_text_calls(content: str) -> tuple[str, list[dict]]:
    """Tool calls a server left in the text (its parser doesn't know the model): Qwen XML, Hermes JSON
    (<tool_call>{…}</tool_call>: SmolLM, Granite, GLM…), Mistral [TOOL_CALLS]. -> (content without calls, calls)."""
    if "<tool_call>" in content and "<function=" in content:
        return parse_qwen_calls(content)
    calls = []
    if "<tool_call>" in content:
        for m in HERMES_CALL.finditer(content):
            try:
                c = _json_call(json.loads(m.group(1)))
            except ValueError:
                c = None
            if c:
                calls.append(c)
        return (HERMES_CALL.sub("", content).strip() if calls else content), calls
    if "[TOOL_CALLS]" in content:
        m = MISTRAL_CALL.search(content)
        if m:
            try:
                c = _json_call({"name": m.group(1), "arguments": json.loads(m.group(2))})
            except ValueError:
                c = None
            if c:
                return content[:m.start()].strip(), [c]
        head, _, tail = content.partition("[TOOL_CALLS]")
        try:
            items = json.loads(tail.strip())
            items = items if isinstance(items, list) else [items]
            calls = [c for c in (_json_call(x) for x in items) if c]
        except ValueError:
            calls = []
        if calls:
            return head.strip(), calls
    return content, calls


def chat_stream(url: str, messages: list[dict], effort: str, on_text=None, timeout: float = 300) -> dict:
    """One completion (streamed). Returns {text, usage, finish, tool_calls}. on_text(total_so_far) for live status.
    text is always harmony-shaped: raw gpt-oss output, or Qwen's reasoning/content re-wrapped."""
    fam = family()
    body = request_body(messages, effort, fam)
    req = urllib.request.Request(url + "/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    content, reasoning, usage, finish, calls = "", "", {}, None, []
    split = False                     # the server separated reasoning from content (delta.reasoning seen)

    def shaped() -> str:
        if not split and fam == "harmony":
            return content
        c, r = content, reasoning
        if "<think>" in c or "</think>" in c:       # a server that didn't split Qwen's reasoning itself
            if "</think>" in c:
                head, c = c.split("</think>", 1)
                r += head.replace("<think>", "")
            else:
                r, c = r + c.replace("<think>", ""), ""
        return _as_harmony(r, c)

    with urllib.request.urlopen(req, timeout=timeout) as r:
        for raw in r:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                ev = json.loads(data)
            except ValueError:
                continue
            if ev.get("usage"):
                usage = ev["usage"]
            for ch in ev.get("choices") or []:
                d = ch.get("delta") or {}
                if d.get("content"):
                    content += d["content"]
                rs = d.get("reasoning") or d.get("reasoning_content")     # mlx_lm | llama-server (Windows)
                if rs:
                    reasoning += rs
                    split = True
                for tc in d.get("tool_calls") or []:
                    calls.append(tc)
                if ch.get("finish_reason"):
                    finish = ch["finish_reason"]
            if on_text:
                on_text(shaped())
    calls = _merge_calls(calls)
    if fam != "harmony" and not calls:
        content, calls = parse_text_calls(content)
    return {"text": shaped(), "usage": usage, "finish": finish, "tool_calls": calls}


def _merge_calls(calls: list[dict]) -> list[dict]:
    """Streamed tool calls may arrive in pieces (name first, arguments in chunks): glue them by index."""
    out: dict = {}
    order = []
    for tc in calls:
        i = tc.get("index", len(order)) if tc.get("index") is not None else len(order)
        if i not in out:
            out[i] = {"type": "function", "function": {"name": "", "arguments": ""}}
            order.append(i)
        f = tc.get("function") or {}
        if f.get("name"):
            out[i]["function"]["name"] += f["name"]
        a = f.get("arguments")
        if isinstance(a, dict):
            out[i]["function"]["arguments"] = a
        elif a:
            cur = out[i]["function"]["arguments"]
            out[i]["function"]["arguments"] = (cur + a) if isinstance(cur, str) else cur
    return [out[i] for i in order]


# ------------------------------------------------------------------ the turn
def transcript_path(cid: str) -> Path:
    from . import cc
    return cc.CHATS / f"{cid}.local.json"


def load_transcript(cid: str) -> list[dict]:
    return (read_json(transcript_path(cid), {}) or {}).get("messages") or []


def save_transcript(cid: str, msgs: list[dict]) -> None:
    write_json(transcript_path(cid), {"messages": msgs})


def _user_text(msg: dict) -> str:
    text = msg.get("text") or ""
    if msg.get("files"):
        text += ("\n\n" if text else "") + "Файлы:\n" + "\n".join(msg["files"])
    return text


def _compact(msgs: list[dict]) -> None:
    """Context getting full: shorten the oldest tool results first (keep the last 6 messages intact)."""
    for m in msgs[:-6]:
        if m.get("role") == "tool" and len(m.get("content") or "") > 400:
            m["content"] = m["content"][:300] + "\n…[старый вывод сокращён]"


# ---- per-chat rules + auto-compaction (the 32K window, and ~18K prompt tokens is where a 24 GB Mac starts to swap)
COMPACT_AT = 0.62           # share of the window …
COMPACT_ABS = 16000         # … but never above this many tokens (RAM ceiling)
KEEP_TURNS = 2              # user turns kept verbatim (the current one included)
SUMMARY_MAX = 2000          # characters of the running summary
SUMMARY_IN = 14000          # characters of old dialogue fed to the summarizer
SUMMARY_TAG = "[Сводка свёрнутой ранее части этого чата]"


def est_tokens(msgs: list[dict]) -> int:
    return len(json.dumps(msgs, ensure_ascii=False)) // 3      # Russian + JSON ≈ 3 chars per token (errs high)


def compact_limit(window: int, key: str | None = None) -> int:
    per_model = (local_llm.CATALOG.get(key) or {}).get("compact_abs") or COMPACT_ABS
    return int(min(window * COMPACT_AT, COMPACT_ABS, per_model))


RULE_CUE = re.compile(r"\b(всегда|никогда|впредь|отныне|по умолчанию|каждый раз|в этом чате|в этой переписке|"
                      r"дальше пиши|дальше делай|запомни правило|правило чата|шаблон[ау]? (такой|будет)|"
                      r"формат (такой|будет)|договорились)\b", re.I)
PERSONA_CUE = re.compile(r"\b(меня зовут|я работаю|я монтаж|моя работа|мне нравится, когда|не люблю, когда|"
                         r"мне удобнее|отвечай мне|обращайся ко мне|обо мне)\b", re.I)


def save_hint(user_text: str) -> str:
    t = user_text or ""
    out = []
    if RULE_CUE.search(t):
        out.append("в нём, похоже, есть долгое правило для этого чата — если так, сначала сохрани его через update_chat_rules")
    if PERSONA_CUE.search(t):
        out.append("в нём, похоже, есть долгое и общее обо мне — если так, обнови персонализацию через update_persona")
    return ("\n\nПро последнее сообщение: " + "; ".join(out) + ", затем отвечай. Если это разовая просьба — просто отвечай.") if out else ""


def extract_saves(url: str, cid: str, cwd: str, user_text: str, want_rules: bool, want_persona: bool) -> None:
    """Safety net: the message looked like a lasting rule / preference but the model answered without saving it.
    One short low-effort call extracts it as JSON; saving goes through the same tools (so the same inline notes)."""
    from . import cc
    c = cc._chat(cc.load(), cid) or {}
    rules = ((c.get("rules") or {}).get("text") or "").strip()
    keys = []
    if want_rules:
        keys.append('"chat_rules": полный новый текст правил ЭТОГО чата (текущие + новое, слитно, кратко, пунктами) или null, '
                    '"rules_note": что добавлено — 3–8 слов или null')
    if want_persona:
        keys.append('"persona_field": "about" (факт обо мне) или "style" (как мне отвечать) или null, '
                    '"persona_add": только НОВОЕ долгое и общее обо мне одной строкой или null, "persona_note": 3–8 слов или null')
    prompt = [{"role": "system", "content": "Ты извлекаешь из сообщения пользователя долгие установки. Разовые просьбы к одному "
                                             "ответу — не установки (тогда null). Ответь только JSON-объектом."},
              {"role": "user", "content": f"Текущие правила чата:\n{rules or '(нет)'}\n\nСообщение:\n{user_text[:3000]}\n\n"
                                          f"Верни JSON с ключами: " + "; ".join(keys)}]
    try:
        h = parse_harmony(chat_stream(url, prompt, "low", timeout=120)["text"])
        d = parse_args(h["final"] or h["commentary"] or "")
    except Exception as e:  # noqa: BLE001
        log("[local] extract_saves:", e)
        return
    if want_rules and isinstance(d.get("chat_rules"), str) and d["chat_rules"].strip():
        log("[local] auto rule:", run_tool("update_chat_rules", {"text": d["chat_rules"], "note": d.get("rules_note") or ""}, cwd, cid))
    if want_persona and d.get("persona_field") in ("about", "style") and isinstance(d.get("persona_add"), str) and d["persona_add"].strip():
        cur = (lai_persona() or {}).get(d["persona_field"]) or ""
        log("[local] auto persona:", run_tool("update_persona", {"field": d["persona_field"], "text": (cur + "\n" + d["persona_add"]).strip(),
                                                                "note": d.get("persona_note") or ""}, cwd, cid))


def lai_persona() -> dict:
    from . import lai
    return lai.persona()


def rules_block(c: dict) -> str:
    r = c.get("rules") or {}
    parts = []
    if (r.get("text") or "").strip():
        parts.append("Правила этого чата (закреплены, соблюдай всегда):\n" + r["text"].strip())
    if r.get("files"):
        parts.append("Закреплённые файлы-база этого чата (читай read_file по пути, когда нужны):\n"
                     + "\n".join(f"- {f}" for f in r["files"]))
    return "\n\n".join(parts)


def _turn_starts(hist: list[dict]) -> list[int]:
    return [i for i, m in enumerate(hist) if m.get("role") == "user" and not str(m.get("content") or "").startswith(SUMMARY_TAG)
            and not str(m.get("content") or "").startswith(("Продолжай:", "Вызов инструмента не разобран"))]


def _dialogue(msgs: list[dict]) -> str:
    out = []
    for m in msgs:
        role, c = m.get("role"), str(m.get("content") or "")
        if role == "user":
            out.append(("Сводка ранее: " if c.startswith(SUMMARY_TAG) else "Я: ") + c.replace(SUMMARY_TAG, "").strip()[:1500])
        elif role == "assistant" and m.get("tool_calls"):
            f = m["tool_calls"][0]["function"]
            out.append(f"Ассистент вызвал {f['name']}({json.dumps(f.get('arguments'), ensure_ascii=False)[:200]})")
        elif role == "assistant":
            out.append("Ассистент: " + c[:1500])
        elif role == "tool":
            out.append(f"Результат {m.get('name')}: " + c[:300])
    text = "\n".join(out)
    return text if len(text) <= SUMMARY_IN else text[:SUMMARY_IN // 4] + "\n…\n" + text[-(SUMMARY_IN * 3 // 4):]


def summarize(url: str, old: list[dict]) -> str:
    """The model condenses the folded part itself (low effort); a plain extract if that fails."""
    prompt = [{"role": "system", "content": "Ты сжимаешь историю чата в рабочую сводку для продолжения работы. Пиши по-русски, "
                                             "списком, до 1500 символов: цель и контекст, принятые решения и договорённости, "
                                             "важные факты/цифры/имена, созданные или изменённые файлы (пути), что осталось "
                                             "сделать. Без вступлений."},
              {"role": "user", "content": "История:\n" + _dialogue(old)}]
    try:
        h = parse_harmony(chat_stream(url, prompt, "low", timeout=180)["text"])
        text = (h["final"] or h["commentary"]).strip()
        if text:
            return text[:SUMMARY_MAX]
    except Exception as e:  # noqa: BLE001
        log("[local] summary failed:", e)
    return "\n".join("- " + str(m.get("content") or "").replace(SUMMARY_TAG, "")[:160].replace("\n", " ")
                     for m in old if m.get("role") == "user")[:SUMMARY_MAX]


def compact_history(cid: str, hist: list[dict], url: str, keep: int = KEEP_TURNS) -> bool:
    """Fold everything before the last `keep` user turns into one running summary (the previous summary included).
    The UI keeps every message; only what goes to the model shrinks. Returns False when there is nothing to fold."""
    from . import cc
    starts = _turn_starts(hist)
    if len(starts) < keep:
        return False
    cut = starts[-keep]
    if cut == 0 or (cut <= 2 and str(hist[0].get("content") or "").startswith(SUMMARY_TAG)):
        return False
    summary = summarize(url, hist[:cut])
    hist[:cut] = [{"role": "user", "content": f"{SUMMARY_TAG}\n{summary}"},
                  {"role": "assistant", "content": "Понял, продолжаю с учётом сводки."}]
    # the marker goes before the first user message the model still sees verbatim
    msgs = cc.messages(cid)
    ui_users = [i for i, m in enumerate(msgs) if m.get("role") == "user" and m.get("kind") != "answer"]
    anchor = msgs[ui_users[-keep]]["id"] if len(ui_users) >= keep else None
    msgs = [m for m in msgs if not (m.get("role") == "note" and m.get("kind") == "fold")]   # one marker: the latest fold
    pos = next((i for i, m in enumerate(msgs) if m["id"] == anchor), len(msgs))
    msgs.insert(pos, {"id": cc._id("m"), "role": "note", "kind": "fold", "ts": time.time(),
                      "text": "Ранее: свёрнуто — модель видит краткую сводку, сообщения выше остаются здесь"})
    cc.save_messages(cid, msgs)
    cc._update_chat(cid, lambda x: x.update(folds=int(x.get("folds") or 0) + 1))
    save_transcript(cid, hist)
    log("[local] compacted", cid, "summary", len(summary), "chars")
    return True


class StepLimit(RuntimeError):
    """The step budget ran out mid-task; the transcript is saved so «Продолжить» resumes it."""


CONTINUE_PROMPT = ("Продолжай ту же задачу с того места, где остановился (закончился лимит шагов): план, вызовы инструментов "
                   "и их результаты — выше. Не начинай заново и не повторяй уже сделанное.")


def run_local_turn(cid: str, url_for=None) -> str:
    """The chat's pending message through the local model, with tools. url_for(model_key) -> server URL (tests)."""
    from . import cc
    s = cc.load()
    c = cc._chat(s, cid)
    if not c or not c.get("pending"):
        raise RuntimeError("нечего отправлять")
    msg = next((m for m in cc.messages(cid) if m["id"] == c["pending"]), None)
    if not msg:
        raise RuntimeError("сообщение не найдено")
    msg = cc.compose(c, msg)                         # reply / quoted fragment / history after an edit
    key = c.get("model") if c.get("model") in local_llm.CATALOG else "gpt-oss-20b"
    effort = c.get("effort") if c.get("effort") in local_llm.EFFORTS else "medium"
    cwd = c.get("cwd") or str(Path.home())
    window = local_llm.CATALOG[key]["ctx"]
    hist = load_transcript(cid)
    # an answer to ask_user goes back as that tool's result; anything else is a new user message
    resume = msg.get("kind") == "continue"
    if msg.get("kind") == "answer" and hist and hist[-1].get("role") == "assistant" and hist[-1].get("tool_calls"):
        hist.append({"role": "tool", "name": "ask_user", "content": msg.get("text") or ""})
    elif resume:                                     # after the step limit: same history, explicit «go on»
        while hist and hist[-1].get("role") == "user" and str(hist[-1].get("content") or "").startswith("Продолжай:"):
            hist.pop()                               # a dangling nudge from the cut-off step
        hist.append({"role": "user", "content": CONTINUE_PROMPT})
    else:
        hist.append({"role": "user", "content": _user_text(msg)})
    prev_run = c.get("run") if resume and isinstance(c.get("run"), dict) else None
    run = cc.new_run()
    io: list[str] = []                               # this turn's tool inputs/outputs -> media cards
    t_turn = time.time()
    if prev_run:                                     # keep the plan/progress on screen
        for k in ("todos", "pct", "eta"):
            if prev_run.get(k) is not None:
                run[k] = prev_run[k]
    run["action"] = "Запускаю модель…"
    run["ctx"] = {"used": 0, "window": window, "pct": 0.0}
    cc._update_chat(cid, lambda x: (x.update(status="running", status_text="", run=run, pending=None, error=None),
                                    x.pop("limit_hit", None)))

    def push(ev: dict | None = None, **kw) -> None:
        def f(x):
            if ev:
                cc.apply_event(x, run, ev)
            run.update(kw)
            x["run"] = run
        cc._update_chat(cid, f)

    from . import lai
    try:
        personal = lai.prompt_block(_user_text(msg))     # persona + relevant memory + skill list (capped)
    except Exception as e:  # noqa: BLE001
        log("[local] personalization:", e)
        personal = ""
    url = (url_for or local_llm.ensure)(key)
    limit = compact_limit(window, key)
    _FAM.family = local_llm.CATALOG[key].get("family", "harmony")
    hint = [save_hint(msg.get("text") or "") if msg.get("kind") != "answer" else ""]
    utext = (msg.get("text") or "") if msg.get("kind") != "answer" else ""
    want = {"rules": bool(utext and RULE_CUE.search(utext)), "persona": bool(utext and PERSONA_CUE.search(utext))}

    deep = ("\n\nРежим high: перед ответом рассуждай особенно тщательно, проверяй факты и результаты инструментов."
            if family() == "qwen" and effort == "high" else "")

    def sys_msg() -> dict:
        rb = rules_block(cc._chat(cc.load(), cid) or c)          # re-read: update_chat_rules may change it mid-turn
        base = SYSTEM.format(cwd=cwd)
        if IS_WIN:
            base = base.replace("на Mac", "на Windows").replace("(zsh/bash)", "(PowerShell — инструмент bash запускает PowerShell)")
        return {"role": "system", "content": base + "\n" + cc.ACTIVE_FORM_HINT.replace("TodoWrite", "todo_write")
                + ("\n\n" + rb if rb else "") + ("\n\n" + personal if personal else "") + hint[0] + deep}

    prev = int((((c.get("run") or {}).get("ctx") or {}).get("used")) or 0)
    if max(prev, est_tokens([sys_msg()] + hist)) > limit:
        push(action="Сворачивает старое")
        compact_history(cid, hist, url)
    push(action="Думает")
    final, bad, nudged, t_gen, n_gen = None, 0, 0, 0.0, 0
    with local_llm.use():
        for step in range(MAX_STEPS):
            sysmsg = sys_msg()
            last = [0.0]

            def live(t: str) -> None:
                if time.time() - last[0] > 1.0:
                    last[0] = time.time()
                    h = parse_harmony(t)
                    if h["final"] and not any(x["status"] == "in_progress" for x in run.get("todos") or []):
                        push(action="Пишет ответ")
            t0 = time.time()
            r = chat_stream(url, [sysmsg] + hist, effort, on_text=live)
            local_llm.touch()
            u = r["usage"] or {}
            if u.get("completion_tokens"):
                t_gen += time.time() - t0
                n_gen += int(u["completion_tokens"])
            used = int(u.get("prompt_tokens") or 0) + int(u.get("completion_tokens") or 0)
            if used:
                run["ctx"] = {"used": used, "window": window, "pct": round(min(100.0, 100.0 * used / window), 1)}
            h = parse_harmony(r["text"])
            if used > limit and (h["call"] or r["tool_calls"]):     # a long tool loop goes on: shorten old outputs,
                _compact(hist)                                       # then fold the turns before this one
                if est_tokens([sysmsg] + hist) > limit:
                    compact_history(cid, hist, url, keep=1)
            if not h["call"] and r["tool_calls"]:                  # a server that parses tools itself
                f = (r["tool_calls"][0] or {}).get("function") or {}
                h["call"] = (f.get("name") or "", f.get("arguments") if isinstance(f.get("arguments"), str)
                             else json.dumps(f.get("arguments") or {}))
            if h["call"]:
                name, raw = h["call"]
                try:
                    if name not in TOOL_NAMES:
                        raise ValueError(f"нет инструмента «{name}». Есть: {', '.join(sorted(TOOL_NAMES))}")
                    args = parse_args(raw)
                except ValueError as e:
                    bad += 1
                    log("[local] bad tool call", name, str(e)[:120])
                    if bad >= MAX_BAD:
                        raise RuntimeError(f"Модель {MAX_BAD} раза подряд вызвала инструмент с ошибкой")
                    hist.append({"role": "user", "content": f"Вызов инструмента не разобран ({e}). Повтори вызов: имя из "
                                                            f"списка и аргументы строго JSON-объектом."})
                    continue
                bad = 0
                if name in ("update_chat_rules", "update_persona"):
                    hint[0] = ""                                    # saved: no more nudging this turn
                    want["rules" if name == "update_chat_rules" else "persona"] = False
                hist.append({"role": "assistant", "thinking": h["analysis"] or "",
                             "tool_calls": [{"type": "function", "function": {"name": name, "arguments": args}}]})
                if name == "todo_write":
                    push({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "TodoWrite",
                                                                         "input": {"todos": args.get("todos") or []}}]}})
                    hist.append({"role": "tool", "name": name, "content": "План обновлён"})
                    continue
                if name == "ask_user":
                    q = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "AskUserQuestion",
                                                                        "id": f"local-{int(time.time())}",
                                                                        "input": {"questions": args.get("questions") or []}}]}}
                    push(q)
                    if cc._chat(cc.load(), cid).get("question"):
                        save_transcript(cid, hist)                 # the answer arrives as this tool's result
                        _finish(cid, run, None, t_gen, n_gen)
                        return ""
                    hist.append({"role": "tool", "name": name, "content": "Ошибка: нужны questions с question и options"})
                    continue
                push({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": UI_NAME.get(name, name),
                                                                     "input": _ui_input(name, args)}]}})
                try:
                    res = run_tool(name, args, cwd, cid)
                except Exception as e:  # noqa: BLE001
                    res = f"Ошибка: {e}"
                hist.append({"role": "tool", "name": name, "content": res})
                if len(io) < 200:
                    io += [str(v)[:4000] for k, v in args.items() if k in ("path", "command", "file_path") and isinstance(v, str)]
                    io.append(str(res)[-8000:])
                save_transcript(cid, hist)
                continue
            text = (h["final"] or h["commentary"]).strip()
            if text:
                if want["rules"] or want["persona"]:                # it answered without saving what looked lasting
                    push(action="Запоминает")
                    extract_saves(url, cid, cwd, utext, want["rules"], want["persona"])
                final = text
                hist.append({"role": "assistant", "content": text, "thinking": h["analysis"] or ""})
                break
            nudged += 1
            if nudged > 2 or r["finish"] == "length":
                raise RuntimeError("Модель не дала ни ответа, ни действия" + (" (кончился лимит токенов)" if r["finish"] == "length" else ""))
            hist.append({"role": "user", "content": "Продолжай: вызови нужный инструмент или дай итоговый ответ."})
        else:
            save_transcript(cid, hist)
            raise StepLimit(f"Лимит {MAX_STEPS} шагов исчерпан")
    for m in hist:                                                  # the template refuses content+thinking on finals
        if m.get("role") == "assistant" and "content" in m and m.get("thinking") is not None:
            m.pop("thinking", None)
    save_transcript(cid, hist)
    try:
        from . import media
        found = media.find(final or "", cwd, extra=io, since=t_turn)
    except Exception as e:  # noqa: BLE001
        log("[local] media:", e)
        found = []
    _finish(cid, run, final, t_gen, n_gen, found)
    return final or ""


def _ui_input(name: str, a: dict) -> dict:
    if name in ("read_file", "write_file", "edit_file"):
        return {"file_path": a.get("path") or ""}
    if name == "list_dir":
        return {"pattern": a.get("path") or "."}
    if name == "bash":
        return {"command": a.get("command") or ""}
    if name == "web_fetch":
        return {"url": a.get("url") or ""}
    if name == "web_search":
        return {"query": a.get("query") or ""}
    return {}


def _finish(cid: str, run: dict, final: str | None, t_gen: float, n_gen: int, found: list | None = None) -> None:
    from . import cc
    now = time.time()
    if n_gen and t_gen:
        run["tps"] = round(n_gen / t_gen, 1)

    def f(x):
        x["updated"] = now
        x["run"] = run
        if x.get("question"):
            x["status"], x["status_text"] = "question", "Ждёт ответа"
            return
        run.update(pct=100.0 if run.get("pct") is not None else None, eta=0)
        x["status"], x["status_text"] = "done", ""
    cc._update_chat(cid, f)
    if final:
        msgs = cc.messages(cid)
        m = {"id": cc._id("m"), "role": "assistant", "text": final, "ts": now, "engine": "local"}
        if found:
            m["media"] = found
        msgs.append(m)
        cc.save_messages(cid, msgs)
