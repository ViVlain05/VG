"""Qwen Chat backend (Flask, localhost only): chats on disk, attachments, streaming chat through the Cline proxy (:47621), voice."""
from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
import urllib.request
import uuid
from pathlib import Path

from flask import Flask, Response, jsonify, request, send_from_directory, stream_with_context

from . import files as F

STATIC = Path(__file__).resolve().parent / "static"
PUBLIC_MODEL_ID = "qwen3.6-27b-local"
SYSTEM = ("Ты — Qwen, локальный ассистент Дмитрия, работаешь на его Mac. Отвечай по-русски, если пишут по-русски. "
          "Коротко и по делу; код — в блоках ``` с указанием языка. Если приложен файл, опирайся на его текст.")
# depth -> (thinking on, reasoning budget in tokens, max answer tokens, temperature, top_p, max prompt tokens)
DEPTH = {
    "none": dict(think=False, budget=0, max_tokens=4096, temperature=0.7, top_p=0.8, prompt=22000),
    "normal": dict(think=True, budget=2500, max_tokens=8192, temperature=1.0, top_p=0.95, prompt=20000),
    "deep": dict(think=True, budget=10000, max_tokens=12000, temperature=1.0, top_p=0.95, prompt=16000),
}
CHARS_PER_TOKEN = 2.8
MAX_ATTACH_CHARS = 45000


def est_tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN) + 4


def sse(obj: dict) -> str:
    return "data: " + json.dumps(obj, ensure_ascii=False) + "\n\n"


class ThinkSplitter:
    """Fallback when a server returns <think>…</think> inside the content instead of a `reasoning` field."""

    def __init__(self):
        self.buf, self.mode = "", None      # mode: None (undecided) | "think" | "text"

    def feed(self, piece: str):
        out = []
        self.buf += piece
        while self.buf:
            if self.mode is None:
                if len(self.buf.lstrip()) < 7 and "<think>".startswith(self.buf.lstrip()):
                    break
                if self.buf.lstrip().startswith("<think>"):
                    self.buf = self.buf.lstrip()[7:]
                    self.mode = "think"
                else:
                    self.mode = "text"
            elif self.mode == "think":
                i = self.buf.find("</think>")
                if i >= 0:
                    if self.buf[:i]:
                        out.append(("reasoning", self.buf[:i]))
                    self.buf, self.mode = self.buf[i + 8:].lstrip("\n"), "text"
                else:
                    keep = 7 if "</think>"[:1] in self.buf[-7:] else 0
                    cut = len(self.buf) - keep
                    if cut > 0:
                        out.append(("reasoning", self.buf[:cut]))
                        self.buf = self.buf[cut:]
                    break
            else:
                out.append(("content", self.buf))
                self.buf = ""
        return out

    def flush(self):
        out = []
        if self.buf:
            out.append(("reasoning" if self.mode == "think" else "content", self.buf))
            self.buf = ""
        return out


class Store:
    def __init__(self, home: Path):
        self.dir = Path(home) / "chats"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()

    def path(self, cid: str) -> Path:
        if not cid or not all(c.isalnum() or c in "-_" for c in cid):
            raise KeyError(cid)
        return self.dir / f"{cid}.json"

    def new(self) -> dict:
        c = {"id": uuid.uuid4().hex[:12], "title": "Новый чат", "created": time.time(), "updated": time.time(),
             "depth": "normal", "messages": []}
        self.save(c)
        return c

    def get(self, cid: str) -> dict:
        try:
            return json.loads(self.path(cid).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise KeyError(cid)

    def save(self, c: dict) -> None:
        c["updated"] = time.time()
        with self.lock:
            p = self.path(c["id"])
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
            tmp.replace(p)

    def delete(self, cid: str) -> None:
        self.path(cid).unlink(missing_ok=True)

    def list(self) -> list[dict]:
        out = []
        for f in self.dir.glob("*.json"):
            try:
                c = json.loads(f.read_text(encoding="utf-8"))
                out.append({"id": c["id"], "title": c.get("title") or "Без названия", "updated": c.get("updated", 0)})
            except (OSError, ValueError, KeyError):
                continue
        out.sort(key=lambda c: c["updated"], reverse=True)
        return out


def clean_ocr(t: str) -> str:
    """Florence-2 OCR reads Latin text well and Cyrillic as garbage that often loops: drop it when Cyrillic is present, collapse loops."""
    import re
    t = (t or "").strip()
    if not t or re.search("[А-Яа-яЁё]", t):
        return ""
    words, out = t.split(), []
    for w in words:
        if len(out) >= 3 and out[-1] == w and out[-2] == w:
            continue
        out.append(w)
    t = " ".join(out)
    return t[:1500]


def user_content(m: dict) -> str:
    parts = []
    for a in m.get("attachments") or []:
        if a.get("kind") == "image":
            body = []
            if a.get("caption"):
                body.append("Описание: " + a["caption"])
            if a.get("ocr"):
                body.append("Текст на картинке: " + a["ocr"])
            if not body:
                body.append(a.get("note") or "изображение не удалось описать")
            parts.append(f"[Изображение «{a['name']}» — автоматическое описание (сама картинка недоступна)]\n" + "\n".join(body))
        else:
            parts.append(f"[Файл «{a['name']}»]\n```\n{a.get('text', '')}\n```")
    if m.get("content"):
        parts.append(m["content"])
    return "\n\n".join(parts)


def build_messages(chat: dict, max_prompt: int) -> tuple[list[dict], bool]:
    """System + as much recent history as fits; the last user message is always kept (its attachments are cut if needed)."""
    hist = [{"role": m["role"], "content": user_content(m) if m["role"] == "user" else m.get("content", "")}
            for m in chat["messages"] if m["role"] in ("user", "assistant") and (m.get("content") or m.get("attachments"))]
    out, used, trimmed = [], est_tokens(SYSTEM), False
    for i in range(len(hist) - 1, -1, -1):
        t = est_tokens(hist[i]["content"])
        if i == len(hist) - 1 and used + t > max_prompt:
            keep = max(2000, int((max_prompt - used) * CHARS_PER_TOKEN))
            hist[i]["content"] = hist[i]["content"][:keep] + "\n…[обрезано: не влезло в контекст]"
            t = est_tokens(hist[i]["content"])
            trimmed = True
        elif used + t > max_prompt:
            trimmed = True
            break
        out.append(hist[i])
        used += t
    out.reverse()
    while out and out[0]["role"] == "assistant":     # keep the turn order valid after trimming
        out.pop(0)
    return [{"role": "system", "content": SYSTEM}] + out, trimmed


def create_app(cfg: dict) -> Flask:
    """cfg: home, base (…/v1), lifecycle, recorder, gm, caption (callable path -> {caption, ocr}), mem_free (callable -> GB|None)."""
    app = Flask(__name__, static_folder=None)
    home = Path(cfg["home"])
    store = Store(home)
    up_dir = home / "uploads"
    shutil.rmtree(up_dir, ignore_errors=True)
    up_dir.mkdir(parents=True, exist_ok=True)
    uploads: dict[str, dict] = {}
    life, base = cfg["lifecycle"], cfg["base"].rstrip("/")
    active = {"stop": False}

    # ------------------------------------------------------------ pages / state
    @app.get("/")
    def index():
        return send_from_directory(STATIC, "index.html")

    @app.get("/favicon.ico")
    def favicon():
        return Response(status=204)

    @app.get("/static/<path:name>")
    def static_file(name):
        r = send_from_directory(STATIC, name)
        r.headers["Cache-Control"] = "no-store"
        return r

    @app.get("/api/state")
    def state():
        rec = cfg.get("recorder")
        return jsonify(model=life.status(), mic=bool(rec and rec.available()), version=1)

    @app.post("/api/model/start")
    def model_start():
        force = bool((request.get_json(silent=True) or {}).get("force"))
        return jsonify(model=life.start(force=force))

    # ------------------------------------------------------------ chats
    @app.get("/api/chats")
    def chats():
        return jsonify(chats=store.list())

    @app.post("/api/chats")
    def chat_new():
        return jsonify(chat=store.new())

    @app.get("/api/chats/<cid>")
    def chat_get(cid):
        try:
            return jsonify(chat=store.get(cid))
        except KeyError:
            return jsonify(error="нет такого чата"), 404

    @app.delete("/api/chats/<cid>")
    def chat_del(cid):
        try:
            store.delete(cid)
        except KeyError:
            pass
        return jsonify(ok=True)

    @app.post("/api/chats/<cid>/rename")
    def chat_rename(cid):
        try:
            c = store.get(cid)
        except KeyError:
            return jsonify(error="нет такого чата"), 404
        c["title"] = str((request.get_json(silent=True) or {}).get("title") or c["title"])[:80]
        store.save(c)
        return jsonify(ok=True)

    # ------------------------------------------------------------ attachments
    def register(path: Path, name: str) -> dict:
        info = F.extract(path)
        info["name"] = name
        aid = uuid.uuid4().hex[:10]
        uploads[aid] = {"path": str(path), **info}
        pub = {k: info[k] for k in ("name", "kind", "chars", "truncated", "note")}
        pub["id"] = aid
        return pub

    @app.post("/api/attach")
    def attach():
        res, errs = [], []
        for f in request.files.getlist("files"):
            name = Path(f.filename or "файл").name
            d = up_dir / uuid.uuid4().hex[:8]
            d.mkdir()
            dest = d / name
            f.save(dest)
            try:
                res.append(register(dest, name))
            except Exception as e:  # noqa: BLE001
                errs.append(f"{name}: {e}")
        return jsonify(files=res, errors=errs)

    @app.post("/api/attach_path")
    def attach_path():
        res, errs = [], []
        for p in (request.get_json(silent=True) or {}).get("paths", [])[:12]:
            src = Path(str(p))
            try:
                d = up_dir / uuid.uuid4().hex[:8]
                d.mkdir()
                dest = d / src.name
                shutil.copyfile(src, dest)
                res.append(register(dest, src.name))
            except Exception as e:  # noqa: BLE001
                errs.append(f"{src.name}: {e}")
        return jsonify(files=res, errors=errs)

    @app.get("/api/attach/<aid>/raw")
    def attach_raw(aid):
        a = uploads.get(aid)
        if not a:
            return "", 404
        return send_from_directory(Path(a["path"]).parent, Path(a["path"]).name)

    # ------------------------------------------------------------ voice
    @app.post("/api/mic/start")
    def mic_start():
        rec = cfg.get("recorder")
        if not rec or not rec.available():
            return jsonify(ok=False, error="Не найден помощник записи (VG Mic) — проверь, что VG установлен"), 200
        rec.start()
        try:
            cfg["gm"].warm()
        except Exception:  # noqa: BLE001
            pass
        return jsonify(ok=True)

    @app.post("/api/mic/stop")
    def mic_stop():
        try:
            wav = cfg["recorder"].stop()
            text = cfg["gm"].transcribe(wav)
            Path(wav).unlink(missing_ok=True)
            return jsonify(ok=True, text=text)
        except ValueError as e:
            return jsonify(ok=False, error=str(e))
        except Exception as e:  # noqa: BLE001
            return jsonify(ok=False, error=f"Не получилось расшифровать: {e}")

    @app.post("/api/mic/cancel")
    def mic_cancel():
        try:
            cfg["recorder"].cancel()
        except Exception:  # noqa: BLE001
            pass
        return jsonify(ok=True)

    # ------------------------------------------------------------ chat (SSE)
    def describe_images(msg: dict):
        """Florence-2 caption + OCR for new images (cached inside the message). Yields SSE notes."""
        for a in msg.get("attachments") or []:
            if a.get("kind") != "image" or a.get("caption") is not None or a.get("note_fail"):
                continue
            path = a.get("path")
            if not path or not Path(path).exists():
                a["note_fail"] = True
                a["note"] = "файл картинки пропал"
                continue
            free = cfg["mem_free"]() if cfg.get("mem_free") else None
            if free is not None and free < 2.0:
                a["note_fail"] = True
                a["note"] = f"не хватает памяти, чтобы описать картинку (свободно {free} ГБ)"
                yield sse({"t": "note", "d": a["note"]})
                continue
            yield sse({"t": "note", "d": f"Описываю картинку «{a['name']}»…"})
            try:
                r = cfg["caption"](path)
                a["caption"], a["ocr"] = r.get("caption", ""), clean_ocr(r.get("ocr", ""))
            except Exception as e:  # noqa: BLE001
                a["note_fail"] = True
                a["note"] = f"не получилось описать картинку: {e}"
                yield sse({"t": "note", "d": a["note"]})

    def call_model(messages, p, think, max_tokens):
        body = {"model": PUBLIC_MODEL_ID, "messages": messages, "stream": True, "max_tokens": max_tokens,
                "temperature": p["temperature"], "top_p": p["top_p"], "chat_template_kwargs": {"enable_thinking": think}}
        req = urllib.request.Request(base + "/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        return urllib.request.urlopen(req, timeout=900)

    def pieces(resp, splitter):
        """Yields ('reasoning'|'content', text) from an SSE response."""
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                ch = json.loads(data)["choices"][0]
            except (ValueError, KeyError, IndexError):
                continue
            delta = ch.get("delta") or {}
            r = delta.get("reasoning") or delta.get("reasoning_content")
            if r:
                yield ("reasoning", r)
            c = delta.get("content")
            if c:
                yield from splitter.feed(c)
            if ch.get("finish_reason"):
                yield ("finish", ch["finish_reason"])
        yield from splitter.flush()

    @app.post("/api/chat")
    def chat():
        req = request.get_json(silent=True) or {}
        try:
            c = store.get(req.get("chat_id") or "")
        except KeyError:
            return jsonify(error="нет такого чата"), 404
        depth = req.get("depth") if req.get("depth") in DEPTH else "normal"
        c["depth"] = depth
        P = DEPTH[depth]
        if req.get("regenerate"):
            while c["messages"] and c["messages"][-1]["role"] == "assistant":
                c["messages"].pop()
            if not c["messages"]:
                return jsonify(error="нечего повторять"), 400
        else:
            text = str(req.get("text") or "").strip()
            atts = []
            for aid in req.get("attachments") or []:
                u = uploads.get(aid)
                if u:
                    atts.append({"name": u["name"], "kind": u["kind"], "text": u["text"], "chars": u["chars"],
                                 "truncated": u["truncated"], "note": u["note"], "path": u["path"]})
            if not text and not atts:
                return jsonify(error="пустое сообщение"), 400
            total = 0
            for a in atts:                          # all attachments of one message together must fit the context
                room = max(0, MAX_ATTACH_CHARS - total)
                if len(a["text"]) > room:
                    a["text"], a["truncated"] = a["text"][:room], True
                    a["note"] = "обрезано: не влезло в контекст"
                total += len(a["text"])
            c["messages"].append({"id": uuid.uuid4().hex[:8], "role": "user", "content": text, "attachments": atts, "ts": time.time()})
            if c["title"] == "Новый чат":
                c["title"] = (text or atts[0]["name"]).replace("\n", " ")[:48]
        store.save(c)
        active["stop"] = False

        def gen():
            msg = {"id": uuid.uuid4().hex[:8], "role": "assistant", "content": "", "reasoning": "", "ts": time.time(),
                   "depth": depth, "think_s": 0.0}
            yield sse({"t": "start", "id": msg["id"], "title": c["title"]})
            last_user = next(m for m in reversed(c["messages"]) if m["role"] == "user")
            for ev in describe_images(last_user):
                yield ev
            store.save(c)
            messages, trimmed = build_messages(c, P["prompt"])
            if trimmed:
                yield sse({"t": "note", "d": "Старые сообщения не вошли в контекст — модель их не видит"})
            t0 = time.time()
            think_end = None
            try:
                resp = call_model(messages, P, P["think"], P["max_tokens"])
                cut = False
                try:
                    for kind, piece in pieces(resp, ThinkSplitter()):
                        if kind == "reasoning":
                            msg["reasoning"] += piece
                            yield sse({"t": "reasoning", "d": piece})
                            if P["think"] and est_tokens(msg["reasoning"]) > P["budget"] and not msg["content"]:
                                cut = True
                                break
                        elif kind == "content":
                            if think_end is None:
                                think_end = time.time()
                            msg["content"] += piece
                            yield sse({"t": "content", "d": piece})
                        elif kind == "finish" and piece == "length":
                            msg["note"] = "Ответ оборвался по лимиту длины"
                finally:
                    resp.close()
                if cut:                              # the thinking budget is spent: ask for the final answer right away
                    yield sse({"t": "note", "d": "Раздумья достигли лимита — формулирую ответ по текущим мыслям"})
                    think_end = time.time()
                    draft = msg["reasoning"][-4500:]
                    m2 = messages + [{"role": "system", "content":
                                      "Ниже — черновые рассуждения, оборванные по лимиту. Не продолжай их: дай пользователю итоговый "
                                      "ответ на его последний запрос.\n---\n" + draft}]
                    resp2 = call_model(m2, P, False, P["max_tokens"])
                    try:
                        for kind, piece in pieces(resp2, ThinkSplitter()):
                            if kind in ("content", "reasoning"):
                                msg["content"] += piece
                                yield sse({"t": "content", "d": piece})
                    finally:
                        resp2.close()
                msg["think_s"] = round((think_end or time.time()) - t0, 1) if msg["reasoning"] else 0.0
                msg["elapsed"] = round(time.time() - t0, 1)
                yield sse({"t": "done", "think_s": msg["think_s"], "elapsed": msg["elapsed"], "note": msg.get("note")})
            except GeneratorExit:
                msg["stopped"] = True
                raise
            except Exception as e:  # noqa: BLE001
                msg["error"] = str(e)
                yield sse({"t": "error", "d": f"Не получилось получить ответ: {e}"})
            finally:
                if msg["content"] or msg["reasoning"] or msg.get("error"):
                    c["messages"].append(msg)
                store.save(c)

        return Response(stream_with_context(gen()), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    return app
