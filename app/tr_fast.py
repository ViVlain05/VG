"""TR fast lane (Dima, 2026-12-09): «Быстро» — a picture in a couple of seconds, like Google / Yandex translators.
OCR on the machine itself (Apple Vision on the Mac, Windows.Media.Ocr on Windows) with the boxes of the lines, the
lines grouped into blocks, the blocks translated by Google's public endpoint; the page then paints each translation
over its block. «Подробно» reuses the same blocks but lets Claude translate them (tr.py)."""
from __future__ import annotations

import json
import re
import subprocess
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from .common import IS_WIN, ROOT, log

CYR = re.compile(r"[а-яё]", re.I)
LAT = re.compile(r"[a-z]", re.I)
_vision: dict = {}


# ------------------------------------------------------------------ OCR -> lines (normalized 0..1, top-left origin)
def _ocr_mac(path: str) -> list[dict]:
    import objc
    import Foundation
    if not _vision:
        objc.loadBundle("Vision", _vision, bundle_path="/System/Library/Frameworks/Vision.framework")
    req = _vision["VNRecognizeTextRequest"].alloc().init()
    # setRecognitionLanguages_ raises «key does not exist» without the Vision bridge metadata: plain selector call
    req.performSelector_withObject_(b"setRecognitionLanguages:", Foundation.NSArray.arrayWithArray_(["ru-RU", "en-US"]))
    req.setRecognitionLevel_(0)                                    # accurate: ~0.05 s once warm
    h = _vision["VNImageRequestHandler"].alloc().initWithURL_options_(Foundation.NSURL.fileURLWithPath_(path),
                                                                     Foundation.NSDictionary.dictionary())
    h.performRequests_error_([req], None)
    out = []
    for o in req.results() or []:
        c = o.topCandidates_(1)
        if not c:
            continue
        bb = o.boundingBox()
        out.append({"text": str(c[0].string()), "x": bb.origin.x, "y": 1.0 - bb.origin.y - bb.size.height,
                    "w": bb.size.width, "h": bb.size.height})
    return out


def _mixed(word: str) -> bool:
    return bool(CYR.search(word)) and bool(LAT.search(word))


def _iou(a: dict, b: dict) -> float:
    x1, y1 = max(a["x"], b["x"]), max(a["y"], b["y"])
    x2, y2 = min(a["x"] + a["w"], b["x"] + b["w"]), min(a["y"] + a["h"], b["y"] + b["h"])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    u = a["w"] * a["h"] + b["w"] * b["h"] - inter
    return inter / u if u > 0 else 0.0


def _ocr_win(path: str) -> list[dict]:
    """Both engines (ru, en); per line the Russian reading wins only when it is really Cyrillic and has no
    half-Latin words — the Russian engine reads «TONIGHT» as «ТОГЧСНТ»."""
    ps = ROOT / "engines" / "win_ocr.ps1"
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps), "-Path", path],
                       capture_output=True, text=True, encoding="utf-8", timeout=60,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    raw = (r.stdout or "").strip()
    if not raw.startswith("{"):
        raise RuntimeError("Windows не распознал текст: " + (r.stderr or raw or "?").strip()[-200:])
    d = json.loads(raw)
    W, H = float(d.get("w") or 1), float(d.get("h") or 1)
    res = d.get("results") or {}

    def norm(ls):
        if isinstance(ls, dict):
            ls = [ls]
        return [{"text": str(x.get("text") or ""), "x": x["x"] / W, "y": x["y"] / H, "w": x["w"] / W, "h": x["h"] / H}
                for x in (ls or []) if x.get("text")]
    ru, en = norm(res.get("ru")), norm(res.get("en"))
    other = next((norm(v) for k, v in res.items() if k not in ("ru", "en")), [])
    if not ru or not en:
        return ru or en or other
    out = []
    for a in ru:
        b = max(en, key=lambda e: _iou(a, e), default=None)
        twin = b if b is not None and _iou(a, b) > 0.3 else None
        c, l = len(CYR.findall(a["text"])), len(LAT.findall(a["text"]))
        good_ru = c >= 0.8 * (c + l) and c > 0 and not any(_mixed(w) for w in a["text"].split())
        out.append(a if good_ru or twin is None else twin)
    return out


def ocr(path: str) -> list[dict]:
    try:
        return _ocr_win(path) if IS_WIN else _ocr_mac(path)
    except Exception as e:  # noqa: BLE001
        log("[tr] ocr:", e)
        return []


# ------------------------------------------------------------------ lines -> blocks (paragraphs)
def blocks(lines: list[dict]) -> list[dict]:
    """Lines of one paragraph (close below each other, similar height, overlapping horizontally) -> one block, so
    a sentence broken over three lines is translated as one sentence and repainted inside the same box."""
    ls = sorted((l for l in lines if l["text"].strip()), key=lambda l: (round(l["y"], 3), l["x"]))
    out: list[dict] = []
    for l in ls:
        hit = None
        for b in reversed(out[-6:]):
            last = b["lines"][-1]
            gap = l["y"] - (last["y"] + last["h"])
            same_h = 0.66 < l["h"] / max(last["h"], 1e-6) < 1.5
            overlap = min(b["x"] + b["w"], l["x"] + l["w"]) - max(b["x"], l["x"])
            if -0.5 * l["h"] < gap < 0.9 * l["h"] and same_h and overlap > 0.25 * min(b["w"], l["w"]):
                hit = b
                break
        if hit is None:
            out.append({"x": l["x"], "y": l["y"], "w": l["w"], "h": l["h"], "lines": [l]})
            continue
        x2, y2 = max(hit["x"] + hit["w"], l["x"] + l["w"]), max(hit["y"] + hit["h"], l["y"] + l["h"])
        hit["x"], hit["y"] = min(hit["x"], l["x"]), min(hit["y"], l["y"])
        hit["w"], hit["h"] = x2 - hit["x"], y2 - hit["y"]
        hit["lines"].append(l)
    res = []
    for b in out:
        txt = ""
        for l in b["lines"]:
            t = l["text"].strip()
            txt = (txt[:-1] + t) if txt.endswith("-") and t[:1].islower() else (txt + " " + t if txt else t)
        lh = sum(l["h"] for l in b["lines"]) / len(b["lines"])
        res.append({"x": b["x"], "y": b["y"], "w": b["w"], "h": b["h"], "lh": lh, "n": len(b["lines"]), "src": txt})
    return res


# ------------------------------------------------------------------ fast machine translation
def _gtx(text: str, sl: str, tl: str) -> str:
    url = ("https://translate.googleapis.com/translate_a/single?client=gtx&dt=t&sl=" + sl + "&tl=" + tl +
           "&q=" + urllib.parse.quote(text))
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        d = json.loads(r.read().decode("utf-8"))
    return "".join(seg[0] for seg in (d[0] or []) if seg and seg[0])


def _chunks(text: str, limit: int = 1800) -> list[str]:
    """Pieces under the URL limit, cut at paragraph / sentence ends; the separators stay inside the pieces."""
    parts, cur = [], ""
    for piece in re.split(r"(?<=\n)", text):
        while len(piece) > limit:                                  # a huge paragraph: cut at sentence ends
            cut = max(piece.rfind(". ", 0, limit), piece.rfind("! ", 0, limit), piece.rfind("? ", 0, limit))
            cut = cut + 2 if cut > limit // 3 else limit
            if cur:
                parts.append(cur)
                cur = ""
            parts.append(piece[:cut])
            piece = piece[cut:]
        if len(cur) + len(piece) > limit and cur:
            parts.append(cur)
            cur = ""
        cur += piece
    if cur:
        parts.append(cur)
    return parts


def translate(texts: list[str], direction: str) -> list[str]:
    """Each text separately (in parallel) — RU->EN or EN->RU by Google's public endpoint."""
    sl, tl = ("ru", "en") if direction == "ru-en" else ("en", "ru")

    def one(t: str) -> str:
        if not t.strip():
            return t
        return "".join(_gtx(c, sl, tl) for c in _chunks(t))
    if len(texts) > 1 and sum(len(t) for t in texts) < 1500:     # one request for all the blocks (~1 s, not 2 s each)
        try:
            joined = one("\n\n".join(t.replace("\n", " ") for t in texts))
            parts = [p.strip() for p in re.split(r"\n\s*\n", joined)]
            if len(parts) == len(texts):
                return parts
        except Exception as e:  # noqa: BLE001
            log("[tr] gtx batch:", e)
    with ThreadPoolExecutor(max_workers=6) as ex:
        return list(ex.map(one, texts))
