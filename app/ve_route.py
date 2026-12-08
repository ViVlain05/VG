"""VE «распознаватель»: a small local model (Qwen3.5-4B, ~3 GB) reads the VE prompt and hands the work out.

* route "task"    — VG's own library steps (download, Topaz upscale, GigaAM transcription, cuts, chapters…);
* route "podcast" — the podcast / reels cut into a Premiere XML, done by Claude Code (the VE pipeline job).
Claude is no longer asked just to understand a phrase: it only works on the stages that need it.

Its own tiny server (not local_llm's single big-model slot, so a loaded chat model is never swapped out):
mlx_lm.server on the Mac, llama-server on Windows. Loads in ~2 s, answers in ~2 s, unloads after IDLE_S.
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

from .common import IS_WIN, ROOT, SUP, SYS_PATH, log

MODELS = SUP / "models"
MAC_DIRS = ("Qwen3.5-4B-MLX-4bit", "Qwen3.5-4B-4bit")
WIN_GGUF = "Qwen3.5-4B-UD-Q4_K_XL.gguf"
LABEL = "Локальная нейронка (Qwen 4B)"
IDLE_S = 240.0
NEED_GB = 4.0

_lock = threading.RLock()
_srv: dict = {"proc": None, "port": None, "last": 0.0}
ASK = None                  # tests: callable(prompt) -> text


def model_path() -> Path | None:
    if IS_WIN:
        for d in MODELS.glob("*"):
            f = d / WIN_GGUF
            if f.is_file():
                return f
        return None
    for n in MAC_DIRS:
        d = MODELS / n
        if (d / "config.json").exists() and any(d.glob("*.safetensors")):
            return d
    return None


def runtime() -> Path | None:
    if IS_WIN:
        from . import local_llm
        p = local_llm.LLAMA_DIR / "llama-server.exe"
    else:
        p = ROOT / ".venv-mlx" / "bin" / "python"
    return p if p.exists() else None


def _free_gb() -> float:
    try:
        from . import img
        return float(img.memory().get("avail_gb") or 0)
    except Exception:  # noqa: BLE001
        return 99.0


def ready() -> tuple[bool, str]:
    if ASK:
        return True, ""
    if not model_path():
        return False, "Qwen 4B не скачана"
    if not runtime():
        return False, "нет движка локального ИИ"
    with _lock:
        p = _srv.get("proc")
        if p and p.poll() is None:
            return True, ""
    if _free_gb() < NEED_GB:
        return False, "мало свободной памяти"
    return True, ""


def _port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _get(url: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            r.read()
        return True
    except Exception:  # noqa: BLE001
        return False


def _start() -> str:
    with _lock:
        p = _srv.get("proc")
        if p and p.poll() is None:
            _srv["last"] = time.time()
            return f"http://127.0.0.1:{_srv['port']}"
        m, rt = model_path(), runtime()
        if not m or not rt:
            raise RuntimeError("локальная нейронка не установлена")
        port = _port()
        MODELS.mkdir(parents=True, exist_ok=True)
        lf = open(MODELS / "router.log", "ab")
        if IS_WIN:
            p = subprocess.Popen([str(rt), "-m", str(m), "--host", "127.0.0.1", "--port", str(port), "--jinja", "-c", "8192",
                                  "--no-webui", "--reasoning-budget", "0"], stdout=lf, stderr=lf, cwd=str(rt.parent),
                                 creationflags=0x08000000)
        else:
            p = subprocess.Popen([str(rt), str(ROOT / "app" / "mlx_serve.py"), str(os.getpid()), "--model", str(m),
                                  "--host", "127.0.0.1", "--port", str(port), "--max-tokens", "1500"],
                                 stdout=lf, stderr=lf, start_new_session=True,
                                 env=dict(os.environ, PATH=SYS_PATH, HF_HUB_OFFLINE="1"))
        _srv.update(proc=p, port=port, last=time.time())
        log("[route] starting", m.name, "port", port)
    t0 = time.time()
    while time.time() - t0 < 90:
        if p.poll() is not None:
            raise RuntimeError("нейронка не запустилась (models/router.log)")
        if _get(f"http://127.0.0.1:{port}/health") or _get(f"http://127.0.0.1:{port}/v1/models"):
            _reaper()
            return f"http://127.0.0.1:{port}"
        time.sleep(0.3)
    stop()
    raise RuntimeError("нейронка не загрузилась за 90 с")


def stop() -> None:
    with _lock:
        p = _srv.get("proc")
        if p and p.poll() is None:
            try:
                if IS_WIN:
                    p.terminate()
                else:
                    os.killpg(p.pid, 15)
                p.wait(10)
            except Exception:  # noqa: BLE001
                try:
                    p.kill()
                except Exception:  # noqa: BLE001
                    pass
        _srv.update(proc=None, port=None)


def _reaper() -> None:
    if _srv.get("reaper") and _srv["reaper"].is_alive():
        return

    def loop():
        while True:
            time.sleep(10)
            with _lock:
                p = _srv.get("proc")
                if not p or p.poll() is not None:
                    _srv.update(proc=None, port=None)
                    return
                if time.time() - _srv["last"] > IDLE_S:
                    log("[route] idle — unloading")
                    stop()
                    return
    _srv["reaper"] = threading.Thread(target=loop, name="route-reaper", daemon=True)
    _srv["reaper"].start()


def ask(prompt: str, timeout: float = 90, max_tokens: int = 1200) -> str:
    if ASK:
        return ASK(prompt)
    base = _start()
    body = {"model": "default_model", "messages": [{"role": "user", "content": prompt}], "temperature": 0.1,
            "max_tokens": max_tokens, "chat_template_kwargs": {"enable_thinking": False}}
    req = urllib.request.Request(base + "/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        d = json.loads(urllib.request.urlopen(req, timeout=timeout).read())
    finally:
        _srv["last"] = time.time()
    return (d["choices"][0]["message"].get("content") or "").strip()


# ------------------------------------------------------------------------------------------------ the prompt
EXAMPLES = """Примеры:
«апскейл до 4К и в 2 раза плавнее» → {"route":"task","steps":[{"action":"topaz_video","params":{"res":"4K","slowmo":"2"}}]}
«https://youtu.be/x сделай таймкоды» → {"route":"task","steps":[{"action":"download","params":{"audio_only":true}},{"action":"transcribe","params":{}},{"action":"chapters","params":{}}]}
«расшифруй интервью» → {"route":"task","steps":[{"action":"transcribe","params":{}}]}
«https://disk.yandex.ru/d/abc подкаст Иван, нарежь и найди рилсы» → {"route":"podcast","steps":[]}
«синхронизируй камеры и звук» → {"route":"task","steps":[{"action":"sync","params":{}}]}
«улучши качество, 60 fps, дорисовка посильнее» → {"route":"task","steps":[{"action":"topaz_video","params":{"fps":60,"details":70}}]}
«https://www.instagram.com/reel/abc скачай» → {"route":"task","steps":[{"action":"download","params":{}}]}
«убери паузы и сделай 50 fps» → {"route":"task","steps":[{"action":"remove_silence","params":{}},{"action":"topaz_video","params":{"fps":50,"res":"как есть"}}]}"""

PROMPT = """Ты — распознаватель задач в программе видеомонтажа VG. Пойми, что хочет пользователь, и раздай работу.
route:
- "task" — шаги библиотеки VG (список ниже), выполняются по очереди, каждый над результатом предыдущего;
- "podcast" — монтаж подкаста/интервью по ссылке целиком: скачать, синхронизировать, нарезать на смысловые куски
  и рилсы в XML для Premiere (это делает Claude Code). Только когда есть ссылка и нет своих файлов.
Шаги библиотеки (action: что делает. params):
{catalog}
transcribe — это расшифровка речи локально (GigaAM). Таймкоды (chapters) и выжимка (summary) идут после transcribe.
Апскейл, улучшение качества, 4К, «плавнее», slow-mo, FPS, дорисовка — один шаг topaz_video.
Параметры пиши только те, что пользователь назвал; остальное VG подставит сам.
{examples}
Входные файлы ({n}): {inputs}
Ссылки: {links}
Задача: «{task}»
Ответ — ТОЛЬКО JSON одной строкой: {{"route":"task|podcast","steps":[{{"action":"...","params":{{}}}}],"question":"если совсем непонятно — короткий вопрос, иначе пусто"}}"""


def build_prompt(task: str, files: list, links: list) -> str:
    from . import ve_actions as A
    from . import ve_plan as PL
    inv = []
    for x in files[:20]:
        i = A.probe_cached(x) if A.kind_of(x) == "video" else {}
        inv.append(f"{x.name}" + (f" ({i['width']}x{i['height']})" if i.get("width") else ""))
    more = f" …и ещё {len(files) - 20}" if len(files) > 20 else ""
    return PROMPT.format(catalog=PL.catalog_brief(), examples=EXAMPLES, n=len(files), inputs=", ".join(inv) + more or "нет",
                         links=" ".join(links) or "нет", task=task)


def balance(s: str) -> str:
    """Close the brackets a small model forgot ({"steps":[{...}],"question":""} with a «}» missing)."""
    i = s.find("{")
    if i < 0:
        return s
    stack, out, q, esc = [], [], False, False
    for ch in s[i:]:
        if q:
            out.append(ch)
            esc = (ch == "\\") and not esc
            if ch == '"' and not esc:
                q = False
            continue
        if ch == '"':
            q = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            while stack and stack[-1] != ch:          # a closer for an outer bracket: close the inner ones first
                out.append(stack.pop())
            if stack:
                stack.pop()
            else:
                continue
        out.append(ch)
        if not stack:
            break
    return "".join(out) + "".join(reversed(stack))


def parse(raw: str) -> dict | None:
    from . import ve_plan as PL
    raw = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.S)
    try:
        json.loads(re.search(r"\{.*\}", raw, re.S).group(0))
    except Exception:  # noqa: BLE001
        raw = balance(raw)
    route = "task"
    for c in reversed(re.findall(r"\{.*\}", raw, re.S)):
        try:
            d = json.loads(c)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(d, dict):
            route = "podcast" if str(d.get("route") or "").strip() == "podcast" else "task"
            break
    got = PL.parse_llm_plan(raw)
    if got is None and route != "podcast":
        return None
    got = got or {"steps": [], "question": ""}
    got["route"] = route
    return got


def merge_rules(got: dict, rules: dict) -> dict:
    """The model picks WHAT to do; numbers the user typed come from VG's rules when both saw the same step
    (a 4B model sometimes invents or drops a parameter, the regexes don't)."""
    from . import ve_actions as A
    rp = {s["action"]: s["params"] for s in rules.get("steps") or []}
    for s in got.get("steps") or []:
        if s["action"] in rp:
            mine = {k: v for k, v in rp[s["action"]].items() if v not in (None, "") and v != A.defaults(s["action"]).get(k)}
            s["params"] = {**s["params"], **mine}
    return got


def decide(got: dict, rules: dict, text: str, files: list, links: list) -> dict:
    """Sanity rails around a 4B model: a podcast only for a link with podcast words (or nothing else asked);
    when VG's rules understood every word and disagree on the steps, the rules win; typed numbers come from the rules."""
    from .ve_task import PODCAST_RE
    explicit = {s["action"] for s in rules.get("steps") or []} - {"download"}
    if got.get("route") == "podcast":
        dl_only = not explicit and not re.search(r"скача\w*|загрузи\w*|закача\w*|download", text or "", re.I)
        if not (links and not files and (PODCAST_RE.search(text or "") or dl_only)):
            got["route"] = "task"
            if not got.get("steps"):
                got["steps"] = [dict(s) for s in rules.get("steps") or []]
    if got.get("route") == "task" and rules.get("confidence") == 1.0 and rules.get("steps"):
        if not {s["action"] for s in rules["steps"]} <= {s["action"] for s in got.get("steps") or []}:   # it missed a step
            log("[route] rules win:", [s["action"] for s in got.get("steps") or []], "->", [s["action"] for s in rules["steps"]])
            got["steps"] = [dict(s, params=dict(s["params"])) for s in rules["steps"]]
    # a free-form shell step (mkdir / cp…) where VG's rules see a library step: VG's own step + the output folder do that
    if got.get("route") == "task" and rules.get("steps") and any(s["action"] == "shell" for s in got.get("steps") or []) \
            and not any(s["action"] == "shell" for s in rules["steps"]):
        log("[route] shell dropped:", [s["action"] for s in got.get("steps") or []], "->", [s["action"] for s in rules["steps"]])
        got["steps"] = [dict(s, params=dict(s["params"])) for s in rules["steps"]]
    return merge_rules(got, rules)


def route(task: str, files: list, links: list) -> dict | None:
    """-> {"route", "steps", "question"} or None (model missing / failed: the caller falls back to rules)."""
    ok, why = ready()
    if not ok:
        return None
    try:
        raw = ask(build_prompt(task, files, links))
    except Exception as e:  # noqa: BLE001
        log("[route] failed:", e)
        return None
    got = parse(raw)
    if got is None:
        log("[route] unparsed:", (raw or "")[:300])
    return got


def shutdown() -> None:
    stop()
