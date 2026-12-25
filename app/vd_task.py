"""VD voice/text task -> time range («скачай всё после 21 секунды», «обрежь с 1:10 по 2:35», «первые 30 секунд»,
«последнюю минуту», «с 21 секунды до конца», «полторы минуты», «минута двадцать»).  Deterministic first; an
already-loaded local model is asked only when nothing could be parsed (never loads a model just for this)."""
from __future__ import annotations

import json
import re

UNITS = {"h": 3600.0, "m": 60.0, "s": 1.0}
ONES = {"ноль": 0, "один": 1, "одна": 1, "одну": 1, "одной": 1, "одного": 1, "два": 2, "две": 2, "двух": 2, "три": 3, "трех": 3,
        "четыре": 4, "четырех": 4, "пять": 5, "пяти": 5, "шесть": 6, "шести": 6, "семь": 7, "семи": 7, "восемь": 8, "восьми": 8,
        "девять": 9, "девяти": 9, "десять": 10, "десяти": 10, "одиннадцать": 11, "одиннадцати": 11, "двенадцать": 12,
        "двенадцати": 12, "тринадцать": 13, "тринадцати": 13, "четырнадцать": 14, "четырнадцати": 14, "пятнадцать": 15,
        "пятнадцати": 15, "шестнадцать": 16, "шестнадцати": 16, "семнадцать": 17, "семнадцати": 17, "восемнадцать": 18,
        "восемнадцати": 18, "девятнадцать": 19, "девятнадцати": 19}
TENS = {"двадцать": 20, "двадцати": 20, "тридцать": 30, "тридцати": 30, "сорок": 40, "сорока": 40, "пятьдесят": 50,
        "пятидесяти": 50, "шестьдесят": 60, "шестидесяти": 60, "семьдесят": 70, "семидесяти": 70, "восемьдесят": 80,
        "восьмидесяти": 80, "девяносто": 90, "девяноста": 90}
HUNDREDS = {"сто": 100, "ста": 100, "двести": 200, "двухсот": 200, "триста": 300, "трехсот": 300}
ORD = {"перв": 1, "втор": 2, "трет": 3, "четверт": 4, "пят": 5, "шест": 6, "седьм": 7, "восьм": 8, "девят": 9, "десят": 10,
       "двадцат": 20, "тридцат": 30, "сороков": 40, "пятидесят": 50}
PREP_START = {"с", "со", "от", "после", "начиная", "начная", "из"}
PREP_END = {"до", "по"}
FIRST = re.compile(r"^(перв(ые|ую|ый|ая|ой|ых)|начал\w*)$")
LAST = re.compile(r"^последн\w*$")
END_W = re.compile(r"^(конц\w*|конец)$")
FILLER = {"и", "секунд", "кусок", "отрезок", "фрагмент", "видео", "ролик", "ролика"}


def _unit(w: str) -> str | None:
    if re.match(r"^(час(а|ов|ик)?|ч)$", w):
        return "h"
    if re.match(r"^(мин(ут\w*)?|минут\w*|м)$", w):
        return "m"
    if re.match(r"^(сек(унд\w*)?|секунд\w*)$", w):
        return "s"
    return None


def _ordinal(w: str) -> int | None:
    for stem, v in ORD.items():
        if w.startswith(stem) and re.match(r"^" + stem + r"(ой|ую|ая|ый|ого|ые|ых|ом|ей|ью)$", w):
            return v
    return None


def normalize(text: str) -> list[str]:
    t = str(text or "").lower().replace("ё", "е")
    t = re.sub(r"(\d)\s*[,.]\s*(\d)", r"\1.\2", t)                        # 1,5 -> 1.5
    t = t.replace("полминуты", "30 секунд").replace("пол минуты", "30 секунд").replace("полчаса", "30 минут")
    t = re.sub(r"(\d)\s*[-–—]\s*(\d)", r"\1 - \2", t)
    toks = re.findall(r"\d+(?::\d+){1,2}(?:\.\d+)?|\d+(?:\.\d+)?|[a-zа-я]+|-", t)
    out: list[str] = []
    i = 0
    while i < len(toks):
        w = toks[i]
        if w in ("полторы", "полтора"):
            out.append("1.5"); i += 1; continue
        val, j = 0, i
        seen = False
        if j < len(toks) and toks[j] in HUNDREDS:
            val += HUNDREDS[toks[j]]; j += 1; seen = True
        if j < len(toks) and toks[j] in TENS:
            val += TENS[toks[j]]; j += 1; seen = True
            o = _ordinal(toks[j]) if j < len(toks) else None
            if o is not None and o < 10:
                val += o; j += 1
            elif j < len(toks) and toks[j] in ONES and ONES[toks[j]] < 10:
                val += ONES[toks[j]]; j += 1
        elif j < len(toks) and toks[j] in ONES:
            val += ONES[toks[j]]; j += 1; seen = True
        if seen:
            if j < len(toks) and toks[j] == "с" and j + 1 < len(toks) and toks[j + 1] == "половиной":
                val += 0.5; j += 2
            out.append(str(val)); i = j; continue
        o = _ordinal(w)
        prev = out[-1] if out else ""
        if o is not None and (prev in PREP_START or prev in PREP_END) and not FIRST.match(w):
            out.append(str(o)); i += 1; continue
        if o is not None and prev in PREP_START | PREP_END and w.startswith("перв"):
            out.append("1"); i += 1; continue
        out.append(w); i += 1
    return out


def _num(w: str) -> float | None:
    try:
        return float(w)
    except ValueError:
        return None


def _tc(w: str) -> float | None:
    if ":" not in w:
        return None
    parts = w.split(":")
    try:
        v = [float(p) for p in parts]
    except ValueError:
        return None
    sec = 0.0
    for p in v:
        sec = sec * 60 + p
    return sec


def groups(toks: list[str]) -> list[dict]:
    """Time expressions: [{"v": seconds|None, "unit": "h|m|s|None", "i": first token, "j": after last}]."""
    out, i = [], 0
    while i < len(toks):
        w = toks[i]
        tcv = _tc(w)
        if tcv is not None:
            out.append({"v": tcv, "unit": "tc", "i": i, "j": i + 1}); i += 1; continue
        n, u = _num(w), _unit(w)
        if n is None and u is None:
            i += 1; continue
        start, total, unit, last_u = i, 0.0, None, None
        while i < len(toks):
            n = _num(toks[i]); u = _unit(toks[i])
            if n is not None:
                u2 = _unit(toks[i + 1]) if i + 1 < len(toks) else None
                if u2:
                    if last_u and UNITS[u2] >= UNITS[last_u]:
                        break
                    total += n * UNITS[u2]; last_u = u2; unit = unit or u2; i += 2; continue
                if last_u in ("h", "m"):                          # «минута двадцать», «1 час 20»
                    total += n * (60.0 if last_u == "h" else 1.0); last_u = "m" if last_u == "h" else "s"; i += 1; continue
                if last_u is None:
                    total = n; i += 1; unit = None; last_u = "?"
                break
            if u and last_u is None:                              # «минуту», «минута двадцать»
                total += UNITS[u]; last_u = u; unit = u; i += 1; continue
            break
        if i == start:
            i += 1; continue
        out.append({"v": total, "unit": unit, "i": start, "j": i})
    return out


def _clock(x: float) -> str:
    x = max(0.0, float(x)); h, m, s = int(x // 3600), int(x % 3600 // 60), x % 60
    ss = (f"{s:04.1f}" if abs(s - round(s)) > 0.05 else f"{int(round(s)):02d}")
    return f"{h}:{m:02d}:{ss}" if h else f"{m}:{ss}"


def parse(text: str, duration: float | None = None) -> dict:
    """-> {ok, start, end, ambiguous, notes[], understood} ; end None = to the end when the duration is unknown."""
    toks = normalize(text)
    gs = groups(toks)
    dur = float(duration or 0) or None
    notes: list[str] = []
    ambiguous = False
    if not gs and not any(LAST.match(t) or FIRST.match(t) for t in toks):
        return {"ok": False, "error": "Не нашёл в задаче времени", "tokens": toks}
    # unit-less numbers take the unit of an explicit neighbour, else seconds (ambiguous)
    ref = next((g["unit"] for g in gs if g["unit"] in UNITS), None)
    for g in gs:
        if g["unit"] is None:
            if ref:
                g["v"] *= UNITS[ref]; g["unit"] = ref
            else:
                g["unit"] = "s"; ambiguous = True; notes.append("без единиц — понял как секунды")

    def role(g):
        k = g["i"] - 1
        while k >= 0 and toks[k] in FILLER:
            k -= 1
        w = toks[k] if k >= 0 else ""
        if w in PREP_START or (w == "с" and k > 0 and toks[k - 1] == "начиная"):
            return "start"
        if w in PREP_END:
            return "end"
        if w == "-":
            return "end"
        if FIRST.match(w):
            return "first"
        if LAST.match(w):
            return "last"
        return None

    first_kw = any(FIRST.match(t) for t in toks)
    last_kw = any(LAST.match(t) for t in toks)
    to_end = any(END_W.match(t) for t in toks)
    roles = [role(g) for g in gs]
    a = b = None
    if last_kw and not any(r in ("start", "end") for r in roles):
        n = gs[0]["v"] if gs else 60.0
        if not gs:
            notes.append("«последнюю» без числа — понял как минуту")
        if dur is None:
            return {"ok": False, "error": "Сайт не сообщил длину видео — «последние…» не посчитать", "tokens": toks}
        a, b = dur - n, dur
    elif first_kw and not any(r in ("start", "end") for r in roles):
        n = gs[0]["v"] if gs else 60.0
        a, b = 0.0, n
    else:
        st = [g for g, r in zip(gs, roles) if r == "start"]
        en = [g for g, r in zip(gs, roles) if r == "end"]
        free = [g for g, r in zip(gs, roles) if r is None]
        if st:
            a = st[0]["v"]
        if en:
            b = en[0]["v"]
        if a is None and b is None and len(free) >= 2:
            a, b = free[0]["v"], free[1]["v"]
        elif a is not None and b is None and free and free[0]["i"] < st[0]["i"]:
            b = a + free[0]["v"]                                   # «30 секунд начиная с 1:00»
        elif a is None and b is not None and free and free[0]["i"] < en[0]["i"]:
            a = free[0]["v"]                                       # «1:10 - 2:35», «10 секунд до 20»
        elif a is None and b is None and len(free) == 1:
            a = free[0]["v"]; ambiguous = True; notes.append("одно время без «с/до» — понял как «с этого момента до конца»")
        if a is None:
            a = 0.0
        if b is None or to_end:
            b = dur
    if b is not None and a > b:
        a, b = b, a; ambiguous = True; notes.append("начало было позже конца — поменял местами")
    if dur is not None:
        if a < 0:
            a = 0.0
        if a >= dur:
            return {"ok": False, "error": f"Начало {_clock(a)} дальше конца видео ({_clock(dur)})", "tokens": toks}
        if b is not None and b > dur + 0.05:
            ambiguous = True; notes.append(f"конец {_clock(b)} дальше длины видео — обрезал до {_clock(dur)}"); b = dur
    if b is not None and b - a < 0.2:
        return {"ok": False, "error": "Кусок получился пустой", "tokens": toks}
    und = f"с {_clock(a)} до " + (("конца (" + _clock(b) + ")") if (dur and b is not None and abs(b - dur) < 0.05) else (_clock(b) if b is not None else "конца"))
    if b is not None:
        und += f" · {_clock(b - a)}"
    notes = list(dict.fromkeys(notes))
    return {"ok": True, "start": round(a, 3), "end": None if b is None else round(b, 3), "ambiguous": ambiguous,
            "notes": notes, "understood": und, "source": "rules"}


LLM_PROMPT = ("Из задачи пользователя про обрезку видео длиной {dur} секунд верни только JSON "
              '{{"start": секунды, "end": секунды}} (end = {dur}, если до конца). Задача: «{text}»')


def llm_fallback(text: str, duration: float | None) -> dict | None:
    """Ask the local model ONLY if one is already loaded and ready; never starts one."""
    try:
        from . import local_llm
        st = local_llm.status()
        if st.get("state") != "ready" or not st.get("url"):
            return None
        import urllib.request
        body = json.dumps({"model": st.get("model") or "local", "max_tokens": 80, "temperature": 0,
                           "messages": [{"role": "user", "content": LLM_PROMPT.format(dur=round(duration or 0, 1), text=text)}]}).encode()
        req = urllib.request.Request(st["url"] + "/v1/chat/completions", data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            out = json.loads(r.read().decode())["choices"][0]["message"]["content"]
        m = re.search(r"\{[^{}]*\}", out or "")
        if not m:
            return None
        j = json.loads(m.group(0))
        a, b = float(j.get("start") or 0), float(j.get("end") if j.get("end") is not None else (duration or 0))
        if duration:
            a, b = max(0.0, a), min(float(duration), b)
        if b - a < 0.2:
            return None
        return {"ok": True, "start": round(a, 3), "end": round(b, 3), "ambiguous": True, "source": "llm",
                "notes": ["разобрала локальная модель — проверь"], "understood": f"с {_clock(a)} до {_clock(b)} · {_clock(b - a)}"}
    except Exception:  # noqa: BLE001
        return None


def parse_task(text: str, duration: float | None = None) -> dict:
    r = parse(text, duration)
    if r.get("ok"):
        return r
    alt = llm_fallback(text, duration)
    return alt or r


# ---------------- v32: one input line (links + task), batch intent (audio / max / resolution) ----------------
URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"'«»]+", re.I)
RES = (4320, 2160, 1440, 1080, 720, 480, 360, 240, 144)
_AUDIO = re.compile(r"(аудио\w*|звук\w*|музык\w*|mp3|m4a|audio)", re.I)
_COVER = re.compile(r"\b(обложк\w*|превью\w*|превьюшк\w*|thumbnails?|preview)\b", re.I)
_BOTH = re.compile(r"(обложк\w*|превью\w*)\s+(и|плюс|вместе\s+с)\s+(сам[оиы]\w*\s+)?(видео|видос\w*|ролик\w*)|"
                   r"(видео|видос\w*|ролик\w*)\s+(и|плюс|с|вместе\s+с)\s+(обложк\w*|превью\w*)", re.I)
_MAX = re.compile(r"(максимал\w*|наилучш\w*|лучш\w*|наивысш\w*|самом\s+высок\w*|самое\s+высокое|высш\w*\s+качеств\w*|\bmax\b|\bмакс\b)", re.I)
_RESW = [(re.compile(r"\b(8\s*[кk])\b", re.I), 4320), (re.compile(r"\b(4\s*[кk]|uhd)\b", re.I), 2160),
         (re.compile(r"\b(2\s*[кk]|qhd)\b", re.I), 1440), (re.compile(r"\b(фулл\s*hd|full\s*hd|fhd|фулхд|фулл\s*эйч\s*ди)\b", re.I), 1080)]
_RESN = re.compile(r"(?<![\d:.,])(\d{3,4})(?:\s*(?:p|р|п|пикс\w*)(?!\w)|(?![\d:.,])(?!\s*(?:сек|с\b|мин|м\b|час|ч\b)))", re.I)
_ALL = re.compile(r"(?:\b(?:из|во|в|у|для|со)\s+)?\b(всех|каждого|каждом|каждый)\b(?:\s+(?:этих|эти)?\s*(?:видос\w*|видео|ролик\w*|ссылок|ссылк\w*))?", re.I)
_QWORDS = re.compile(r"\b(только|в|во|качеств\w*|разрешени\w*|скачай|скачать|скачивай|дорожк\w*|отдельно|формат\w*|видео|видос\w*|"
                     r"ролик\w*|ссылк\w*|этих|эти|их|мне|пожалуйста|все|всё|из)\b", re.I)


def split_input(text: str) -> dict:
    """«https://a https://b из всех только аудио» -> {links: [...], task: "из всех только аудио"}."""
    text = text or ""
    links = []
    for m in URL_RE.finditer(text):
        u = m.group(0).rstrip(".,;:!?)]")
        if u.lower().startswith("www."):
            u = "https://" + u
        if u not in links:
            links.append(u)
    task = re.sub(r"\s+", " ", URL_RE.sub(" ", text)).strip(" ,;")
    return {"links": links, "task": task}


def intent(text: str) -> dict:
    """Batch/quality intent of a task: {quality: 'audio'|'max'|<height>|None, all: bool, rest: text left for the time parser}."""
    t = (text or "").replace("ё", "е")
    q = None
    rest = t
    cover = bool(_COVER.search(t))                 # «скачать обложки» (Dima, 2026-12-25): the picture, not the video
    video_too = bool(_BOTH.search(t))
    if cover:
        rest = re.sub(r"\b(?:вместе\s+)?(?:с|и|плюс)\s+(?=обложк|превью)", " ", rest, flags=re.I)      # «1080 с обложкой»: not seconds
        rest = _COVER.sub(" ", rest)
    if _AUDIO.search(t):
        q = "audio"; rest = _AUDIO.sub(" ", rest)
    else:
        for rx, h in _RESW:
            if rx.search(rest):
                q = h; rest = rx.sub(" ", rest); break
        if q is None:
            for m in _RESN.finditer(rest):
                if int(m.group(1)) in RES:
                    q = int(m.group(1)); rest = rest[:m.start()] + " " + rest[m.end():]; break
        if q is None and _MAX.search(rest):
            q = "max"
        rest = _MAX.sub(" ", rest)
    every = bool(_ALL.search(t))
    rest = _ALL.sub(" ", rest)
    if q is not None or cover:
        rest = _QWORDS.sub(" ", rest)
    if cover:
        rest = re.sub(r"\b(и|с|от|к|для|плюс|вместе|сам[оиы]\w*|картинк\w*|фото)\b(?!\s*\d)", " ", rest, flags=re.I)
    rest = re.sub(r"\s+", " ", rest).strip(" ,.;")
    return {"quality": q, "all": every, "rest": rest, "cover": cover, "video": bool(q) or video_too or not cover}


QLABEL = {"audio": "только звук", "max": "максимальное качество"}


def quality_label(q) -> str:
    return QLABEL.get(q) or (f"{q}p" if q else "")


def pick(options: list[dict], quality) -> dict | None:
    """Choose the quality button for an intent.  A missing resolution -> the nearest lower one (marked), else the lowest above."""
    if not quality:
        return None
    opts = list(options or [])
    vids = [(int(o["key"][1:]), o) for o in opts if o.get("kind") == "video" and re.match(r"^v\d+$", o.get("key") or "")]
    vids.sort(key=lambda x: -x[0])
    if quality == "audio":
        a = next((o for o in opts if o.get("kind") == "audio"), None)
        if a:
            return {"key": a["key"], "label": a["label"], "note": ""}
        o = (vids[-1][1] if vids else next(iter(opts), None))
        return o and {"key": o["key"], "label": o["label"], "note": "отдельного звука нет — взял видео"}
    if quality == "max":
        o = vids[0][1] if vids else next((o for o in opts if o.get("key") == "best"), None) or next(iter(opts), None)
        return o and {"key": o["key"], "label": o["label"], "note": ""}
    want = int(quality)
    if not vids:
        o = next((o for o in opts if o.get("key") == "best"), None)
        return o and {"key": o["key"], "label": o["label"], "note": f"разрешения не известны — взял лучшее"}
    low = [x for x in vids if x[0] <= want]
    p, o = low[0] if low else vids[-1]
    note = "" if p == want else (f"нет {want}p — взял ближайшее ниже: {o['label']}" if low else f"нет {want}p и ниже — взял {o['label']}")
    return {"key": o["key"], "label": o["label"], "note": note}


def plan(text: str, duration: float | None = None, options: list[dict] | None = None) -> dict:
    """Full task: quality intent + optional trim.  -> {ok, quality, quality_label, all, trim|None, pick|None, error?}"""
    it = intent(text)
    trim = None
    if it["cover"] and not it["video"]:
        return {"ok": True, "cover": True, "video": False, "quality": None, "quality_label": "обложка", "all": it["all"],
                "trim": None, "pick": None}
    if it["rest"]:
        r = parse(it["rest"], duration)
        if r.get("ok"):
            trim = r
        elif it["quality"] is None and not it["cover"]:
            trim = llm_fallback(text, duration)
            if not trim:
                e = r.get("error") or ""
                return {"ok": False, "error": "Не понял задачу" if not e or e.startswith("Не нашёл") else e, "quality": None,
                        "all": it["all"]}
    elif it["quality"] is None and not it["cover"]:
        return {"ok": False, "error": "Не понял задачу", "quality": None, "all": it["all"]}
    return {"ok": True, "cover": it["cover"], "video": it["video"], "quality": it["quality"], "quality_label": quality_label(it["quality"]), "all": it["all"],
            "trim": trim, "pick": pick(options, it["quality"]) if options is not None else None}
