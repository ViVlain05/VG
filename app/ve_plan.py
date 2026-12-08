"""VE «Задача»: plain-language task + inputs -> a plan of library steps.

Brains, in this order (VE never boots Windows or loads a 13-17 GB model just to read one sentence):
  1. the built-in rules (instant, offline) — when every part of the phrase maps to a library action;
  2. Claude Code in the VM — only if Windows is ALREADY running and the VPN country gate passes (same path VE uses);
  3. Codex CLI on the Mac — if logged in;
  4. a local model that is ALREADY in memory (Qwen3.6-27B for Cline/Qwen Chat on :47621, or VG's gpt-oss-20b);
  5. on request only (button «Спланировать локальной моделью»): load gpt-oss-20b when memory allows.
If nothing smarter is around, the rules' plan is shown with a note saying which words it did not understand.
"""
from __future__ import annotations

import json
import re
import urllib.request

try:
    from . import ve_actions as A
except ImportError:  # tests / script
    import ve_actions as A  # type: ignore

URL_RE = re.compile(r"https?://[^\s<>\"'«»]+", re.I)
NUMW = {"два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5, "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10,
        "двух": 2, "трёх": 3, "трех": 3, "четырёх": 4, "четырех": 4, "пяти": 5, "половин": 2}
TC = r"\d{1,2}(?::\d{1,2}){1,2}(?:[.,]\d+)?"
NUM = r"(\d+(?:[.,]\d+)?|" + "|".join(NUMW) + r")"


def _num(s: str) -> float:
    s = s.lower().replace(",", ".")
    for k, v in NUMW.items():
        if s.startswith(k):
            return float(v)
    return float(s)


def _ranges(text: str) -> list[list[str]]:
    out = []
    pats = [rf"(?:с|со|от)\s+({TC}|\d+\s*(?:сек\w*|с))\s+(?:до|по)\s+({TC}|\d+\s*(?:сек\w*|с))",
            rf"(?<![\d:])({TC})\s*(?:-|–|—|до|по)\s*({TC})(?![\d:])"]
    spans = []
    for p in pats:
        for m in re.finditer(p, text, re.I):
            if any(m.start() < e and m.end() > s for s, e in spans):
                continue
            a, b = A.to_seconds(m.group(1)), A.to_seconds(m.group(2))
            if a is None or b is None or b <= a:
                continue
            spans.append((m.start(), m.end()))
            out.append((m.start(), [A.tc(a).replace(".00", ""), A.tc(b).replace(".00", "")]))
    return [r for _, r in sorted(out)]


def _dur(text: str) -> float | None:
    m = re.search(rf"по\s+{NUM}\s*(сек\w*|с\b|мин\w*|м\b)", text, re.I)
    if not m:
        return None
    v = _num(m.group(1))
    return v * 60 if m.group(2).lower().startswith("м") else v


RULES: list[tuple[str, str]] = [
    ("download", r"скача\w*|загрузи\w*|закача\w*"),
    ("topaz_video", r"топаз\w*|topaz|(?:за)?(?:ап|об|аб|ав|оп)ск[еэ]йл\w*|(?:за)?(?:ап|об|аб|ав|оп)ск[еэ]л\w*|upscale\w*|увелич\w*\s+(?:разреш|качеств)\w*|увелич\w*\s+(?:\w+\s+)?в\s+(?:[24]|два|четыре)\s*раза?|улучш\w*\s+(?:качеств|картинк|видео)\w*|"
                    r"(?:в|до)\s+4\s?[кk]\b|\b4\s?[кk]\b|2160p?|\buhd\b|шумодав\w*|убери\s+шум\w*|денойз\w*|denoise|"
                    r"плавн\w*|slow\s?-?mo\w*|слоу\s?-?мо\w*|интерпол\w*|дорис\w*"),
    ("sync", r"синхрон\w*|синк\w*|sync|plural\s*eyes|плюрал\w*"),
    ("remove_silence", r"(?:убери|вырежи|удали|выкин\w*|убрать|вырезать)\s+(?:все\s+)?(?:паузы|тишин\w*)|без\s+пауз|джамп\s*кат\w*|jump\s*cut"),
    ("split_silence", r"по\s+(?:паузам|тишине)|по\s+фразам"),
    ("split_parts", rf"на\s+{NUM}\s+(?:\w+\s+)?(?:част\w*|куск\w*|отрез\w*|фрагмент\w*)|(?:нареж|раздел|разбей|разреж|порежь)\w*\s+по\s+{NUM}\s*(?:сек|с\b|мин|м\b)"),
    ("cut", r"__RANGES__"),
    ("concat", r"склей\w*|склеить|объедин\w*|соедин\w*|в\s+один\s+файл"),
    ("speed", rf"ускор\w*|замедл\w*|в\s+{NUM}\s+раза?\s+быстр\w*"),
    ("normalize_audio", r"(?:выровня\w*\s+)?громкост\w*|нормализ\w*|loudnorm|lufs"),
    ("extract_audio", r"(?:извлеки|вытащи|достань|вытяни|сохрани|отдели|выдерни)\s+(?:\w+\s+)?(?:звук|аудио|дорожк)\w*|только\s+(?:звук|аудио)|в\s+(?:mp3|wav|m4a|flac)\b"),
    ("compress", r"сожми|ужми|сжать|сжатие|уменьш\w*\s+(?:размер|вес)\w*|до\s+\d+\s*(?:мб|mb|мегабайт)"),
    ("convert", r"конверт\w*|перегон\w*|переконверт\w*|перекодир\w*|в\s+(?:mp4|mov|prores|прорез|webm|mkv|gif|гиф|h\.?264|h\.?265|hevc)\b|вертикал\w*|9:16|1:1|квадрат\w*|в\s+(?:1080|720|2160|1440)p?\b|прокси\w*|proxy"),
    ("transcribe", r"транскри[бп]\w*|расшифр\w*|субтитр\w*|\bsrt\b|в\s+текст"),
    ("chapters", r"тайм-?код\w*|оглавлени\w*|\bглав(?:ы|ам|ами|ах)\b|разбей\s+на\s+главы|chapters?"),
    ("summary", r"выжим\w*|выжать|выжми|\bсут[ьи]\b|саммари|summary|конспект\w*|пересказ\w*|перескаж\w*|резюм\w*|тезис\w*|"
                r"кратк\w*\s+содержани\w*|о\s+ч[её]м\s+(?:видео|ролик|это)\w*"),
    ("frames", r"кадр\w*|скриншот\w*|превью\w*|thumbnail\w*|стоп-?кадр\w*"),
    ("blender", r"blender|блендер\w*"),
    ("premiere_xml", r"\bxml\b|иксэмэль|таймлайн\w*|секвенц\w*"),
    ("open_in_app", r"открой\s+(?:\w+\s+)?в\s+(?:премьер\w*|premiere|shutter|шаттер\w*|plural|плюрал\w*|topaz\s+photo|after|афтер\w*|media\s+encoder)|в\s+топаз\s+фото|topaz\s+photo|shutter\s+encoder|шаттер\w*"),
]
CUT_WORDS = r"нареж\w*|нарезать|нарезк\w*|порежь|разреж\w*|вырежи|вырезать|обрежь|обрезать|кусок|отрезок"
FILLER = (r"\b(?:и|а|потом|после|затем|этого|этот|эти|это|все|всё|весь|файл\w*|видео\w*|ролик\w*|папк\w*|исходник\w*|мне|пожалуйста|"
          r"сделай|сделать|прогони|прогнать|через|его|их|её|ее|в|на|по|с|со|из|для|до|от|к|у|результат\w*|потом|сначала|дальше|"
          r"тут|там|здесь|вот|который|которые|это|чтобы|нужно|надо|можно|хочу|ну|короче|просто|ещё|еще|только|сразу|вс[её]х?|"
          r"камер\w*|звук\w*|аудио|запис\w*|вместе|друг|другом|отдельно|кажд\w*|часть|части|сохрани|положи|рядом|программ\w*|сек\w*|мин\w*|раза?|раз|потом|затем|него|неё|них|выровня\w*|монтаж\w*|премьер\w*|давинчи|"
          r"напиши|выпиши|расставь|составь|дай|покажи|ютуб\w*|youtube|описани\w*|ссылк\w*|видос\w*|всю|весь|целиком|оттуда|"
          r"мой|мои|моё|моего|своего|свой|свои|текст\w*|главн\w*|основн\w*|fps|фпс|детал\w*|разрешени\w*|качеств\w*|"
          r"секунд\w*|кадр\w*|медленн\w*|сильн\w*|слабо|немного|чуть|побольше|поменьше|режим\w*|hevc|prores|прорез\w*)\b")


def rules_plan(text: str, inputs: list | None = None) -> dict:
    t = " " + (text or "").strip() + " "
    low = t.lower()
    links = URL_RE.findall(t)
    clean = URL_RE.sub(" ", low)
    clean = re.sub(r"['\"«‘“](?:~|/|[a-z]:[\\/])[^'\"»’”\n]+['\"»’”]", lambda m: " " * len(m.group(0)), clean)   # 'quoted paths'
    clean = re.sub(r"(?:(?<=\s)|^)(?:~?/|[a-z]:[\\/]|\\\\)\S+", lambda m: " " * len(m.group(0)), clean)   # file paths
    hits: list[tuple[int, str, dict]] = []
    used: list[tuple[int, int]] = []

    def mark(m):
        used.append((m.start(), m.end()))
    for action, rx in RULES:
        if action == "cut":
            rs = _ranges(clean)
            if rs:
                pos = re.search(TC, clean)
                hits.append((pos.start() if pos else 0, "cut", {"ranges": rs}))
                for m in re.finditer(rf"(?:с|со|от)?\s*{TC}\s*(?:-|–|—|до|по)?\s*(?:{TC})?|\d+\s*сек\w*", clean):
                    mark(m)
            continue
        if action == "chapters":            # «нарежь по таймкодам 1:20-3:45» is a cut, «сделай таймкоды» is chapters
            ms = list(re.finditer(rx, clean, re.I))
            for mm in ms:
                mark(mm)
            real = [mm for mm in ms if not mm.group(0).startswith("тайм")
                    or not re.search(r"(?:по|в|на)\s+$", clean[max(0, mm.start() - 4):mm.start()])]
            explicit = re.search(r"(?:сделай|напиши|выпиши|расставь|составь|нужны)\s+(?:\w+\s+)?тайм-?код", clean)
            if real and (explicit or not _ranges(clean) or any(not x.group(0).startswith("тайм") for x in real)):
                hits.append((real[0].start(), "chapters", {}))
            continue
        m = re.search(rx, clean, re.I)
        if not m:
            continue
        for mm in re.finditer(rx, clean, re.I):
            mark(mm)
        hits.append((m.start(), action, params_for(action, clean, m)))
    acts = [a for _, a, _ in hits]
    # «нарежь» without saying how: by pauses (the usual talking-head cut); timecodes / parts win when present
    cm = re.search(CUT_WORDS, clean)
    if cm:
        for mm in re.finditer(CUT_WORDS, clean):
            mark(mm)
        if not any(a in acts for a in ("cut", "split_parts", "split_silence", "remove_silence")):
            hits.append((cm.start(), "split_silence", {}))
    if links and "download" not in [a for _, a, _ in hits]:
        hits.append((-1, "download", {}))
    if any(a == "sync" for _, a, _ in hits):
        hits = [h for h in hits if not (h[1] == "premiere_xml")]          # sync already writes the multicam XML
    if any(a == "topaz_video" for _, a, _ in hits):                    # «в 2 раза плавнее, 60 кадров, до 4К» belong to Topaz
        drop = set()
        if re.search(r"плавн|slow|слоу|замедл", clean):
            drop.add("speed")
        if re.search(r"кадр\w*\s+в\s+сек|\d+\s*кадр", clean) and not re.search(r"скриншот|превью|стоп-?кадр|кадры\s+(?:из|каждые)", clean):
            drop.add("frames")
        conv = re.sub(r"(?:в|до)\s+(?:1080|720|2160|1440)p?\b|\b4\s?[кk]\b", " ", clean)
        if not re.search(dict(RULES)["convert"], conv, re.I):
            drop.add("convert")
        hits = [h for h in hits if h[1] not in drop]
    if any(a == "remove_silence" for _, a, _ in hits):
        hits = [h for h in hits if h[1] != "split_silence"]
    if any(a == "cut" for _, a, _ in hits) and any(a == "concat" for _, a, _ in hits):
        hits = [(i, a, ({**p, "join": True} if a == "cut" else p)) for i, a, p in hits if a != "concat"]
    hits.sort(key=lambda h: (_order_key(h[1]), h[0]))
    steps = []
    for _, a, p in hits:
        prm = {**A.defaults(a), **p}
        if a == "download":
            prm["urls"] = links
        if a == "split_parts" and prm.get("every"):
            prm["n"] = None
        steps.append({"action": a, "params": prm})
    # what we did not understand
    rest = list(clean)
    for s, e in used:
        rest[s:e] = " " * (e - s)
    rest_s = re.sub(FILLER, " ", "".join(rest), flags=re.I)
    rest_s = re.sub(r"[\s,.;:!?()«»\"'—–-]+", " ", rest_s).strip()
    unknown = [w for w in rest_s.split() if len(w) > 2 and not re.fullmatch(r"\d+|[a-z]?\d+[a-zа-я]*", w)]
    conf = 1.0 if steps and not unknown else (0.5 if steps else 0.0)
    return {"steps": steps, "unknown": unknown, "confidence": conf, "links": links, "brain": "rules"}


ORDER_FIRST = {"download": 0}
ORDER_LAST = {"chapters": 70, "summary": 75, "premiere_xml": 90, "open_in_app": 99}


def _order_key(a: str) -> int:
    return ORDER_FIRST.get(a, ORDER_LAST.get(a, 50))


def topaz_params(t: str) -> dict:
    """«апскейл до 4К, в 2 раза плавнее, 60 fps, дорисовка 40» → res / slowmo / fps / details / model / codec."""
    p: dict = {}
    if re.search(r"шум|denoise|денойз|nyx", t):
        p.update(mode="denoise", res="как есть")
    if re.search(r"\b4\s?[кk]\b|2160|4096|\buhd\b", t):
        p["res"] = "4K"
    elif re.search(r"1440|\b2\s?[кk]\b", t):
        p["res"] = "1440p"
    elif re.search(r"1080|full\s?hd|фулл?\s?hd", t):
        p["res"] = "1080p"
    else:
        mm = re.search(rf"(?:увелич\w*|апск[еэ]йл\w*|upscale\w*)\s+(?:\w+\s+)?(?:в\s+)?{NUM}\s*(?:раза?|x|х)\b|"
                       rf"\b(?:x|х)\s?([24])\b|\b([24])\s?(?:x|х)\b", t)
        if mm:
            n = mm.group(1) or mm.group(2) or mm.group(3)
            p["res"] = "x4" if _num(n) >= 3 else "x2"
    mm = re.search(rf"(?:в\s+)?{NUM}\s*раза?\s+(?:\w+\s+)?(?:плавн|медлен|замедл|slow)\w*|(?:замедл|плавн)\w*\s+(?:\w+\s+)?в\s+{NUM}\s*раза?", t)
    if mm:
        p["slowmo"] = str(int(max(1, min(8, _num(mm.group(1) or mm.group(2))))))
    elif re.search(r"плавн|slow\s?-?mo|слоу\s?-?мо|замедл", t) and not re.search(r"\d+\s*(?:fps|к/с|кадр)", t):
        p["slowmo"] = "2"
    mm = re.search(r"\b(\d{2,3}(?:[.,]\d+)?)\s*(?:fps|фпс|к/с|кадр\w*\s+в\s+сек)", t)
    if mm:
        p["fps"] = _num(mm.group(1))
    mm = re.search(r"дорис\w*\s+(?:деталей\s+)?(?:на\s+)?(\d{1,3})\s*%?", t)
    if mm:
        p["details"] = max(0, min(100, int(mm.group(1))))
    elif re.search(r"(?:сильн|максим|мощн|побольше)\w*\s+дорис|дорис\w*\s+(?:побольше|посильнее|максим)", t):
        p["details"] = 70
    elif re.search(r"(?:слаб|немного|чуть|аккуратн)\w*\s+дорис|дорис\w*\s+(?:поменьше|слаб|немного|чуть)", t):
        p["details"] = 25
    if re.search(r"лиц|iris", t):
        p["model"] = "iris-3"
    elif re.search(r"анимац|мульт|графи[кч]", t):
        p["model"] = "ghq-5"
    if re.search(r"h\.?265|hevc", t):
        p["codec"] = "hevc"
    elif re.search(r"h\.?264|\bmp4\b", t):
        p["codec"] = "h264"
    elif re.search(r"prores|прорез", t):
        p["codec"] = "prores"
    return p


def params_for(action: str, t: str, m) -> dict:
    p: dict = {}
    if action == "split_parts":
        mm = re.search(rf"на\s+{NUM}\s+(?:\w+\s+)?(?:част|куск|отрез|фрагмент)", t)
        if mm:
            p["n"] = int(_num(mm.group(1)))
        d = _dur(t)
        if d:
            p["every"] = A.tc(d).replace(".00", "")
            p.pop("n", None)
    elif action == "topaz_video":
        p.update(topaz_params(t))
    elif action == "convert":
        for fmt in ("mov", "webm", "mkv", "gif", "mp4"):
            if re.search(rf"\b{fmt}\b", t) or (fmt == "gif" and "гиф" in t):
                p["format"] = fmt
                break
        if re.search(r"прокси|proxy", t) and not re.search(r"prores|прорез", t):
            p.update(format="mov", codec="prores_proxy")
            p.setdefault("height", 540)
        if re.search(r"prores|прорез", t):
            p.update(format="mov", codec="prores_proxy" if "прокси" in t or "proxy" in t else "prores")
        elif re.search(r"h\.?265|hevc", t):
            p["codec"] = "hevc"
        if p.get("format") == "webm":
            p["codec"] = "copy" if False else "h264"
        if re.search(r"вертикал|9:16|рилс|reels|shorts|тикток|tiktok", t):
            p["aspect"] = "9:16"
        elif re.search(r"квадрат|1:1", t):
            p["aspect"] = "1:1"
        mm = re.search(r"\b(2160|1440|1080|720|480)p?\b", t)
        if mm:
            p["height"] = int(mm.group(1))
    elif action == "compress":
        mm = re.search(r"до\s+(\d+)\s*(?:мб|mb|мегабайт)", t)
        if mm:
            p["target_mb"] = float(mm.group(1))
        if re.search(r"сильн|максимал", t):
            p["quality"] = "low"
        mm = re.search(r"\b(1080|720|480)p?\b", t)
        if mm:
            p["height"] = int(mm.group(1))
    elif action == "extract_audio":
        mm = re.search(r"\b(mp3|wav|m4a|flac)\b", t)
        if mm:
            p["format"] = mm.group(1)
    elif action == "speed":
        mm = re.search(rf"в\s+{NUM}\s+раз", t)
        f = _num(mm.group(1)) if mm else 2.0
        p["factor"] = round(1 / f, 3) if "замедл" in t else f
    elif action == "normalize_audio":
        mm = re.search(r"(-\d+)\s*lufs", t)
        if mm:
            p["lufs"] = float(mm.group(1))
    elif action == "frames":
        mm = re.search(rf"кажд\w*\s+{NUM}?\s*(сек\w*|с\b|мин\w*)", t)
        if mm:
            v = _num(mm.group(1)) if mm.group(1) else 1.0
            p["every"] = str(v * 60 if mm.group(2).startswith("мин") else v)
    elif action == "open_in_app":
        for key, rx in (("topaz_photo", r"topaz\s+photo|топаз\s+фото"), ("shutter_encoder", r"shutter|шаттер"), ("pluraleyes", r"plural|плюрал"),
                        ("after_effects", r"after|афтер"), ("media_encoder", r"media\s+encoder|медиа\s+энкодер"), ("premiere", r"премьер|premiere")):
            if re.search(rx, t):
                p["app"] = key
                break
    elif action == "premiere_xml":
        if re.search(r"друг\s+под\s+другом|стопк|на\s+разн\w+\s+дорожк|мультикам", t):
            p["mode"] = "stack"
    return p


# ------------------------------------------------------------------------------------------------ LLM planner
def catalog_brief() -> str:
    lines = []
    progs = A.programs()
    for k, a in A.CATALOG.items():
        if a.get("program") and not progs[a["program"]]["found"]:
            continue
        ps = ", ".join(f"{p['key']}" + (f"={json.dumps(p['default'], ensure_ascii=False)}" if "default" in p else "") +
                       (f" ({'|'.join(map(str, p['options']))})" if p.get("options") else "") for p in a["params"])
        lines.append(f"- {k}: {a['desc']}. params: {ps or '—'}")
    return "\n".join(lines)


PROMPT = """Ты — планировщик видеомонтажа на Mac. Пользователь дал задачу простыми словами и входные файлы.
Составь план из шагов библиотеки. Каждый шаг работает с результатом предыдущего (медиа-файлы),
отчёты (XML/SRT/кадры) не заменяют медиа. Исходники не меняются, всё пишется в новую папку.
Действия библиотеки:
{catalog}
Расшифровка, таймкоды, выжимка: transcribe (GigaAM, локально) пишет .srt и .txt с таймкодами; chapters и summary
работают по этой расшифровке, поэтому transcribe идёт перед ними. Для ссылки: download с audio_only=true,
если само видео не нужно → transcribe → chapters → summary. Субтитры = transcribe.
Если нужного действия нет — используй "shell" с командой bash (ffmpeg и программы из списка ниже;
плейсхолдеры {{in}} {{out}} {{outdir}} {{stem}}; без rm, sudo, kill).
Установленные программы: {programs}
Входные файлы ({n}): {inputs}
Ссылки: {links}
Задача: «{task}»
Ответ — ТОЛЬКО JSON: {{"steps":[{{"action":"...","params":{{...}},"why":"коротко по-русски"}}],"question":"если задача неясна — один уточняющий вопрос, иначе пусто"}}"""


def build_prompt(task: str, inputs: list, links: list) -> str:
    progs = A.programs()
    inv = []
    for x in inputs[:40]:
        i = A.probe(x) if A.kind_of(x) in ("video", "audio") else {}
        inv.append(f"{x.name} ({A.kind_of(x)}" + (f", {i['duration']:.0f}с" if i.get("duration") else "") +
                   (f", {i['width']}x{i['height']}" if i.get("width") else "") + ")")
    more = f" …и ещё {len(inputs) - 40}" if len(inputs) > 40 else ""
    tpl = PROMPT.replace("на Mac", "на Windows").replace("командой bash", "командой PowerShell") if A.IS_WIN else PROMPT
    return tpl.format(catalog=catalog_brief(), programs=", ".join(f"{v['label']} ({v['kind']})" for v in progs.values() if v["found"]),
                         n=len(inputs), inputs="; ".join(inv) + more or "нет", links=" ".join(links) or "нет", task=task)


def parse_llm_plan(raw: str) -> dict | None:
    raw = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.S)
    cands = re.findall(r"\{.*\}", raw, re.S)
    for c in reversed(cands):
        try:
            d = json.loads(c)
        except Exception:  # noqa: BLE001
            continue
        steps = []
        for s in d.get("steps") or []:
            a = str(s.get("action") or "")
            if a not in A.CATALOG:
                continue
            prm = {**A.defaults(a), **{k: v for k, v in (s.get("params") or {}).items() if v is not None}}
            steps.append({"action": a, "params": prm, "why": str(s.get("why") or "")[:200]})
        if steps or d.get("question"):
            return {"steps": steps, "question": str(d.get("question") or "").strip()}
    return None


def openai_ask(base: str, model: str, prompt: str, timeout: float = 240, thinking: bool | None = None,
               max_tokens: int = 2500, system: str | None = None) -> str:
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    body = {"model": model, "messages": msgs, "temperature": 0.2, "max_tokens": max_tokens}
    if thinking is not None:
        body["chat_template_kwargs"] = {"enable_thinking": thinking}
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    d = json.loads(urllib.request.urlopen(req, timeout=timeout).read())
    msg = d["choices"][0]["message"]
    return msg.get("content") or ""
