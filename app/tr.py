"""TR — translator RU <-> EN (Dima, 2026-12-09): meaning first, natural phrasing, never word-for-word.
Text or a picture (pasted / dropped). «Быстро»: system OCR + Google Translate. «Подробно»: the local Qwen 4B
(ve_route's small server) — no Claude, no subscription limits (Dima, 2026-12-09)."""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from pathlib import Path

from flask import Blueprint, jsonify, request

from .common import log, read_json, write_json, SUP

bp = Blueprint("tr", __name__)
HIST = SUP / "tr" / "history.json"
KEEP = 60
_jobs: dict[str, dict] = {}

RULES = """Ты профессиональный переводчик-редактор. Переведи {what} {dir_}.
Правила:
- Передай смысл, тон и намерение, а не слова. Никакого дословного перевода и кальки.
- Результат должен звучать так, будто его сразу написал носитель языка: естественный порядок слов, живые идиомы
  вместо буквальных, нормальная пунктуация и регистр (разговорное остаётся разговорным, деловое — деловым).
- Имена, бренды, ссылки, код, числа и форматирование (абзацы, списки, переносы строк) сохрани.
- Сленг и мат передай равноценным сленгом, не смягчай и не усиливай.
- Ничего не добавляй от себя: ни пояснений, ни кавычек вокруг, ни «Перевод:», ни вариантов.
{img}Ответ — только готовый перевод."""
IMG_RULES = """- На картинке найди весь текст (надписи, интерфейс, подписи, мемы), прочитай его и переведи.
  Сохрани порядок и разбивку блоков как на картинке; разные блоки — с новой строки.
  Если текста на картинке нет, ответь одной строкой: «На картинке нет текста».
"""
CYR = re.compile(r"[а-яё]", re.I)
LAT = re.compile(r"[a-z]", re.I)


def detect(text: str) -> str:
    """'ru-en' when the text is mostly Cyrillic, else 'en-ru'."""
    c, l = len(CYR.findall(text or "")), len(LAT.findall(text or ""))
    return "ru-en" if c >= l else "en-ru"


def prompt(text: str, direction: str, image: bool) -> str:
    to = {"ru-en": "с русского на английский", "en-ru": "с английского на русский",
          "auto": "между русским и английским: русский текст — на английский, английский — на русский"}[direction]
    what = "текст с картинки" if image and not text else "текст ниже"
    p = RULES.format(what=what, dir_=to, img=IMG_RULES if image else "")
    if image:
        p += "\n\nКартинка приложена к сообщению — открой её файл."
    if text:
        p += "\n\nТекст:\n<<<\n" + text + "\n>>>"
    return p


def history() -> list[dict]:
    return read_json(HIST, [])


def _remember(job: dict) -> None:
    h = [x for x in history() if x.get("id") != job["id"]]
    h.insert(0, {k: job.get(k) for k in ("id", "src", "out", "dir", "image", "ts", "quality", "overlay")})
    HIST.parent.mkdir(parents=True, exist_ok=True)
    write_json(HIST, h[:KEEP])


BLOCK_RULES = """Ты профессиональный переводчик-редактор. На картинке (файл приложен) распознан текст — он разбит на блоки
и пронумерован; распознавание могло ошибиться в буквах, сверься с картинкой. Переведи каждый блок {dir_}.
Правила: смысл и тон, а не слова; естественно, как у носителя; имена, бренды, числа сохрани; ничего не добавляй.
Перевод должен влезть примерно в то же место, что оригинал, — не раздувай.
Ответ — только JSON-массив строк той же длины ({n}), по порядку, без пояснений и без ```.

Блоки:
{blocks}"""


def _dir_for(direction: str, text: str) -> str:
    return direction if direction in ("ru-en", "en-ru") else detect(text)


def _overlay(bl: list[dict], outs: list[str]) -> dict:
    return {"blocks": [dict(b, out=o) for b, o in zip(bl, outs)]}


def _done(job: dict, text: str, overlay: dict | None = None) -> dict:
    job.update(out=text, overlay=overlay, state="done")
    _remember(job)
    return job


@bp.post("/api/translate")
def api_translate():
    """{text, images, dir, quality: fast|full}. fast answers at once; full starts a Claude turn (poll /api/result)."""
    b = request.get_json(silent=True) or {}
    text = str(b.get("text") or "").strip()[:20000]
    imgs = [str(p) for p in (b.get("images") or []) if p and Path(str(p)).is_file()][:3]
    if not text and not imgs:
        return jsonify(ok=False, error="Вставь текст или картинку")
    fast = b.get("quality") != "full"
    from . import tr_fast
    bl = []
    if imgs and not text:
        bl = tr_fast.blocks(tr_fast.ocr(imgs[0]))
        if not bl and fast:
            return jsonify(ok=False, error="Текста на картинке не нашёл — попробуй «Подробно»")
    src = text or "\n".join(x["src"] for x in bl)
    direction = _dir_for(b.get("dir"), src) if src else "auto"
    job = {"id": "", "src": text, "dir": direction, "image": imgs[0] if imgs else None, "ts": time.time(),
           "quality": "fast" if fast else "full", "blocks": bl}
    t0 = time.time()
    if fast:
        job["id"] = "f" + uuid.uuid4().hex[:12]
        try:
            outs = tr_fast.translate([x["src"] for x in bl] if bl else [text], direction)
        except Exception as e:  # noqa: BLE001
            log("[tr] fast:", e)
            return jsonify(ok=False, error="Быстрый перевод не ответил (нет интернета?) — попробуй «Подробно»")
        _jobs[job["id"]] = _done(job, "\n\n".join(outs) if bl else outs[0], _overlay(bl, outs) if bl else None)
        log(f"[tr] fast {direction} {len(src)} chars, {len(bl)} blocks in {time.time() - t0:.1f}s")
        return jsonify(ok=True, id=job["id"], dir=direction, state="done", text=job["out"], overlay=job["overlay"])
    # «Подробно» = the local model (Qwen 4B, the same one VE uses), not Claude (Dima, 2026-12-09)
    from . import ve_route
    if imgs and not text and not bl:
        return jsonify(ok=False, error="Текста на картинке не нашёл")
    ok, why = ve_route.ready()
    if not ok:
        return jsonify(ok=False, error=f"«Подробно» работает на локальной нейронке: {why}. Скачай её в настройках "
                                       "(Загрузка моделей → Локальная нейронка) или переведи «Быстро».")
    job.update(id="l" + uuid.uuid4().hex[:12], state="running")
    _jobs[job["id"]] = job
    threading.Thread(target=_local, args=(job, direction, text, bl), name="tr-local", daemon=True).start()
    log("[tr] local", direction, len(src), "chars,", len(bl), "blocks")
    return jsonify(ok=True, id=job["id"], dir=direction)


LOCAL_RULES = """Ты профессиональный переводчик-редактор. Переведи {what} {dir_}.
Передай смысл и тон, а не слова: никакой кальки, естественно, как написал бы носитель языка.
Имена, бренды, ссылки, числа и переносы строк сохрани. Ничего не добавляй от себя: ни пояснений, ни кавычек, ни «Перевод:».
{tail}"""


def _pieces(text: str, limit: int = 1500) -> list[str]:
    """A long text in paragraph-sized pieces: a 4B model with a short context translates each well."""
    out, cur = [], ""
    for para in re.split(r"(\n\s*\n)", text):
        if cur and len(cur) + len(para) > limit:
            out.append(cur)
            cur = ""
        cur += para
    if cur.strip():
        out.append(cur)
    return out or [text]


def _clean(s: str) -> str:
    s = re.sub(r"<think>.*?</think>", "", s or "", flags=re.S)
    return re.sub(r"^\s*(перевод|translation)\s*:\s*", "", s.strip(), flags=re.I).strip().strip("«»\"").strip()


def _local(job: dict, direction: str, text: str, bl: list[dict]) -> None:
    from . import ve_route
    to = {"ru-en": "с русского на английский", "en-ru": "с английского на русский"}[direction]
    try:
        if bl:
            p = LOCAL_RULES.format(what="пронумерованные блоки текста с картинки", dir_=to,
                                   tail=f"Перевод должен быть не длиннее оригинала. Ответ — только JSON-массив из {len(bl)} "
                                        "строк по порядку, без пояснений и без ```.\n\nБлоки:\n" +
                                        "\n".join(f"{i + 1}. {x['src']}" for i, x in enumerate(bl)))
            outs = None
            for _ in range(2):                                # a small model sometimes miscounts: one more try
                outs = _parse_blocks(_clean(ve_route.ask(p, timeout=180, max_tokens=3000)), len(bl))
                if outs:
                    break
            if not outs:                                       # still wrong: block by block
                outs = [_clean(ve_route.ask(LOCAL_RULES.format(what="текст ниже", dir_=to, tail="Ответ — только перевод.\n\n"
                                                                + x["src"]), timeout=90, max_tokens=800)) for x in bl]
            _done(job, "\n\n".join(outs), _overlay(bl, outs))
        else:
            parts = [_clean(ve_route.ask(LOCAL_RULES.format(what="текст ниже", dir_=to, tail="Ответ — только перевод.\n\n" + t),
                                         timeout=240, max_tokens=3000)) for t in _pieces(text)]
            _done(job, "\n\n".join(parts))
        log(f"[tr] local done in {time.time() - job['ts']:.1f}s")
    except Exception as e:  # noqa: BLE001
        log("[tr] local:", e)
        job.update(state="error", error=f"Локальная нейронка не ответила: {str(e)[:200]}")


def _parse_blocks(txt: str, n: int) -> list[str] | None:
    m = re.search(r"\[.*\]", txt or "", re.S)
    if not m:
        return None
    try:
        arr = json.loads(m.group(0))
    except ValueError:
        return None
    return [str(x) for x in arr] if isinstance(arr, list) and len(arr) == n else None


@bp.get("/api/result/<cid>")
def api_result(cid):
    j = _jobs.get(cid)
    if j and j.get("state") == "done":
        return jsonify(state="done", text=j["out"], overlay=j.get("overlay"))
    if cid.startswith("l"):
        if not j:
            return jsonify(state="error", error="Перевод потерялся — нажми ещё раз")
        return jsonify(state=j["state"], error=j.get("error"))
    from . import cc
    r = cc.hidden_result(cid)
    if r["state"] == "done" and j:
        raw = r.get("text") or ""
        outs = _parse_blocks(raw, len(j["blocks"])) if j.get("blocks") else None
        if outs:
            _done(j, "\n\n".join(outs), _overlay(j["blocks"], outs))
        else:
            _done(j, re.sub(r"^\s*(перевод|translation)\s*:\s*", "", raw, flags=re.I).strip())
        return jsonify(state="done", text=j["out"], overlay=j.get("overlay"))
    return jsonify(r)

IMG_DIR = SUP / "tr" / "img"
IMG_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".bmp", ".tif", ".tiff"}


@bp.post("/api/keep")
def api_keep():
    """A dropped / pasted picture -> our own copy right away. The macOS screenshot thumbnail hands over a temp file
    that is gone a moment later (2026-12-09: a broken «?» preview and «Вставь текст или картинку»)."""
    import shutil
    p = Path(str((request.get_json(silent=True) or {}).get("path") or ""))
    if p.suffix.lower() not in IMG_EXT or not p.is_file():
        return jsonify(ok=False, error="Картинка не найдена — перетащи или вставь ещё раз")
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    now = time.time()
    for old in IMG_DIR.iterdir():
        try:
            if now - old.stat().st_mtime > 3 * 86400:
                old.unlink()
        except OSError:
            pass
    dst = IMG_DIR / f"{time.strftime('%Y%m%d-%H%M%S')}_{p.name[-60:]}"
    try:
        if p.resolve() != dst.resolve():
            shutil.copy2(p, dst)
    except OSError as e:
        return jsonify(ok=False, error=f"Не получилось взять картинку: {e}")
    if dst.suffix.lower() in (".heic", ".tif", ".tiff", ".bmp"):        # Claude reads png / jpg / webp / gif
        try:
            import subprocess
            q = dst.with_suffix(".png")
            subprocess.run(["/usr/bin/sips", "-s", "format", "png", str(dst), "--out", str(q)], capture_output=True, timeout=30)
            if q.is_file() and q.stat().st_size:
                dst.unlink(missing_ok=True)
                dst = q
        except Exception:  # noqa: BLE001
            pass
    return jsonify(ok=True, path=str(dst))


@bp.post("/api/save")
def api_save():
    """The picture with the translation painted over it (a PNG data URL from the page) -> ~/Downloads."""
    import base64
    from .common import HOME
    data = str((request.get_json(silent=True) or {}).get("data") or "")
    if not data.startswith("data:image/png;base64,"):
        return jsonify(ok=False, error="нет картинки")
    d = HOME / "Downloads"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"Перевод {time.strftime('%Y-%m-%d %H.%M.%S')}.png"
    p.write_bytes(base64.b64decode(data.split(",", 1)[1]))
    return jsonify(ok=True, path=str(p))


def clear() -> None:    write_json(HIST, [])


def remove(entry_id: str) -> None:
    write_json(HIST, [x for x in history() if x.get("id") != entry_id])


def busy() -> bool:
    from . import cc
    return any((j.get("state") == "running") if cid.startswith("l") else cc.hidden_result(cid)["state"] == "running"
               for cid, j in list(_jobs.items()) if j.get("state") not in ("done", "error") and time.time() - j["ts"] < 600)
