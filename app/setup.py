"""First-run setup (Dima, 2026-12-05): a fresh VG asks which modes are needed, then downloads only their engines and
models. Everything else stays off and can be turned on later in the gear.

- COMPONENTS: what can be downloaded: python environments (uv), Hugging Face models, single tools (yt-dlp, ffmpeg, uv,
  codex). Each knows how to tell it is already there, so on a Mac that already has it nothing is fetched twice.
- MODES: the plain-language list the wizard shows, and which components each mode needs.
- probe(): the 10-second check for the local AI: chip, memory, free disk, memory speed -> which models fit easily or
  barely.
- setup.json: {"done": bool, "owner": bool}. The owner's Mac (Dima's) keeps Claude Code; on other installs it is shown
  as «в разработке».
"""
from __future__ import annotations

import os
import platform
import shutil
import json
import re
import subprocess
import tarfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from flask import Blueprint, jsonify, request, send_file

from .common import BIN, IS_WIN, ROOT, SUP, SYS_PATH, exe, has_nvidia, log, read_json, write_json

bp = Blueprint("setup", __name__)
SETUP_F = SUP / "setup.json"
FAKE = os.environ.get("VG_SETUP_FAKE") == "1"          # tests: installs only pretend (tiny files, no network)
PY = "3.12"


# ------------------------------------------------------------------------------------------------ first run
def state() -> dict:
    s = read_json(SETUP_F, None)
    if not isinstance(s, dict):
        # a VG that has been used before (chats, prefs) is the owner's Mac from before the wizard existed
        from . import cc
        old = (SUP / "prefs.json").exists() or Path(cc.STATE).exists() or any((SUP / "history").glob("*.json"))
        s = {"done": bool(old), "owner": bool(old)}
        write_json(SETUP_F, s)
    return {"done": bool(s.get("done")), "owner": bool(s.get("owner"))}


def owner() -> bool:
    return state()["owner"]


def finish() -> dict:
    s = state()
    s["done"] = True
    write_json(SETUP_F, s)
    return s


# ------------------------------------------------------------------------------------------------ components
def _img():
    from . import img
    return img


def _llm():
    from . import local_llm
    return local_llm


def _venv_py(name: str) -> Path:
    return ROOT / name / ("Scripts/python.exe" if IS_WIN else "bin/python")


def _drop_fake_uv() -> None:
    """VG up to 1.2.1.2 saved uvx (0.3 MB) under the name uv: throw it away so the real one (tens of MB) is downloaded."""
    p = BIN / exe("uv")
    try:
        if p.is_file() and 0 < p.stat().st_size < 3_000_000:
            p.unlink()
            log("[setup] wrong uv removed")
    except OSError:
        pass


_drop_fake_uv()


def _bin(name: str) -> str | None:
    p = BIN / exe(name)
    if p.exists():
        return str(p)
    return shutil.which(name, path=SYS_PATH)


def _hf_done(d: Path, files) -> bool:
    return d.is_dir() and all((d / f).is_file() for f in files) and not any(d.rglob("*.incomplete"))


def _dir_bytes(d: Path) -> int:
    n = 0
    if d.exists():
        for f in d.rglob("*"):
            try:
                if f.is_file() and not f.is_symlink():
                    n += f.stat().st_size
            except OSError:
                pass
    return n


ARCH = "aarch64" if platform.machine() == "arm64" else "x86_64"
FFM = "arm64" if ARCH == "aarch64" else "amd64"

COMPONENTS: dict[str, dict] = {
    "uv": {"title": "Установщик пакетов", "kind": "bin", "bytes": 40e6, "hidden": True,
           "url": f"https://github.com/astral-sh/uv/releases/latest/download/uv-{ARCH}-apple-darwin.tar.gz",
           "bins": ("uv",)},
    "tools": {"title": "yt-dlp и ffmpeg", "sub": "скачивание и обработка видео", "kind": "bin", "bytes": 110e6,
              "items": [("yt-dlp", "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_macos", "raw"),
                        ("ffmpeg", f"https://ffmpeg.martin-riedl.de/redirect/latest/macos/{FFM}/release/ffmpeg.zip", "zip"),
                        ("ffprobe", f"https://ffmpeg.martin-riedl.de/redirect/latest/macos/{FFM}/release/ffprobe.zip", "zip")],
              "bins": ("yt-dlp", "ffmpeg", "ffprobe")},
    "img_runtime": {"title": "Движок картинок", "sub": "MLX для Apple Silicon", "kind": "venv", "bytes": 1.0e9,
                    "venv": ".venv-img", "pkgs": ("flux3-mlx==0.1.0", "mlx-vlm==0.8.1")},
    "flux": {"title": "FLUX 3 Klein", "sub": "модель, которая рисует картинки", "kind": "hf", "bytes": 10_341_068_297,
             "model": lambda: _img().MODEL, "exclude": ("gallery/*",), "needs": "img_runtime"},
    "florence": {"title": "Florence-2", "sub": "находит объекты на фото для правок", "kind": "hf", "bytes": 547e6,
                 "model": lambda: __import__("app.img_det", fromlist=["MODEL"]).MODEL, "needs": "img_runtime",
                 "loose": True},
    "lai_runtime": {"title": "Движок локального ИИ", "sub": "MLX для Apple Silicon", "kind": "venv", "bytes": 400e6,
                    "venv": ".venv-mlx", "pkgs": ("mlx-lm==0.32.2",)},
    "vc": {"title": "Чистка звука", "sub": "DeepFilterNet + Inworld", "kind": "vc", "bytes": 850e6},
    "codex": {"title": "Codex", "sub": "ИИ от OpenAI · вход через ChatGPT", "kind": "bin", "bytes": 60e6,
              "url": f"https://github.com/openai/codex/releases/latest/download/codex-{ARCH}-apple-darwin.tar.gz",
              "bins": ("codex",)},
    "grok": {"title": "Grok", "sub": "ИИ от xAI · вход своей подпиской SuperGrok", "kind": "grok", "bytes": 120e6},
    "gm": {"title": "GigaAM", "sub": "распознавание русской речи", "kind": "gm", "bytes": 1.3e9},
    "vs": {"title": "VoiceSwap", "sub": "перевод и клонирование голоса", "kind": "soon", "bytes": 11.5e9},
    # VE's «распознаватель» (2026-12-08): a small local model reads the VE prompt and hands out the work
    "ve_router": {"title": "Локальная нейронка", "sub": "Qwen 4B · задачи монтажа и перевод «Подробно»", "kind": "router", "bytes": 3.0e9,
                  "needs": "lai_runtime", "repo": "mlx-community/Qwen3.5-4B-MLX-4bit", "dir": "Qwen3.5-4B-MLX-4bit"},
}
ROUTER_GGUF = ("https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/resolve/main/Qwen3.5-4B-UD-Q4_K_XL.gguf",
               "Qwen3.5-4B-GGUF", "Qwen3.5-4B-UD-Q4_K_XL.gguf", 2_912_109_728)
AUTO_PARTS = {"ve": ["ve_router"]}      # an enabled mode gets these by itself (after an update too): the top-bar ring shows it


if IS_WIN:            # Windows downloads (x64): the same tools as .exe, from the same projects' releases
    COMPONENTS["uv"].update(url="https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip",
                            how="zip")
    COMPONENTS["tools"]["items"] = [
        ("yt-dlp", "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe", "raw"),
        ("ffmpeg", "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip", "zip"),
        ("ffprobe", "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip", "zip")]
    COMPONENTS["codex"].update(url="https://github.com/openai/codex/releases/latest/download/codex-x86_64-pc-windows-msvc.exe",
                               how="raw")
    COMPONENTS["lai_runtime"] = {"title": "Движок локального ИИ", "sub": "llama.cpp (Vulkan: NVIDIA, AMD, Intel)",
                                 "kind": "llama", "bytes": 40e6}
    # IMG on Windows = the home PC's tested stack (NVIDIA only): torch CUDA 12.8 + diffusers 0.43 (FLUX 3 modular blocks)
    COMPONENTS["img_runtime"] = {"title": "Движок картинок", "sub": "PyTorch + CUDA (видеокарта NVIDIA)", "kind": "venv",
                                 "bytes": 3.5e9, "venv": ".venv-img",
                                 "pkgs_args": ("--index-url", "https://pypi.org/simple", "--extra-index-url",
                                               "https://download.pytorch.org/whl/cu128", "--index-strategy",
                                               "unsafe-best-match"),
                                 "pkgs": ("torch==2.11.0+cu128", "diffusers==0.43.0", "transformers==5.26.0",
                                          "accelerate==1.16.0", "safetensors", "pillow", "numpy", "huggingface_hub[cli]")}
    COMPONENTS["flux"].update(bytes=19.4e9)
    from . import img_det as _det   # Florence on Windows: transformers port, CUDA in the FLUX venv / CPU torch in .venv-img
    COMPONENTS["florence"].update(bytes=_det.MODEL["bytes"], runtime=_det.runtime_ok)
    if not has_nvidia():     # AMD / Intel: stable-diffusion.cpp (Vulkan) + GGUF weights, a tiny venv for the worker (Pillow)
        COMPONENTS["img_runtime"] = {"title": "Движок картинок", "sub": "stable-diffusion.cpp (Vulkan: AMD, Intel)",
                                     "kind": "sdcpp", "bytes": 80e6, "venv": ".venv-img", "pkgs": ("pillow",)}
        COMPONENTS["flux"].update(bytes=9.0e9)
        COMPONENTS["florence"].update(bytes=_det.MODEL["bytes"] + 150e6, venv=".venv-img", pkgs=_det.CPU_PKGS,
                                      pkgs_args=_det.CPU_PKGS_ARGS)   # + CPU torch (~115 MB) and transformers
    # VS on Windows = the home PC's tested CUDA stack (NVIDIA only); the translator runs in VG's llama-server
    COMPONENTS["vs"] = {"title": "VoiceSwap", "sub": "перевод и клонирование голоса (NVIDIA)", "kind": "vs_win",
                        "bytes": 16e9, "needs": "lai_runtime",
                        "pkgs_args": ("--index-url", "https://pypi.org/simple", "--extra-index-url",
                                      "https://download.pytorch.org/whl/cu128", "--index-strategy", "unsafe-best-match"),
                        "pkgs": ("torch==2.8.0+cu128", "torchaudio==2.8.0+cu128", "demucs==4.1.0", "faster-whisper==1.2.1",
                                 "qwen-tts==0.1.1", "transformers==4.57.3", "accelerate==1.12.0", "speechbrain==1.1.2",
                                 "huggingface_hub==0.36.2", "scikit-learn", "soundfile", "scipy", "num2words", "numpy",
                                 "sentencepiece")}
    # VE's sync script runs in its own python (the frozen VG.exe can't run scripts): numpy is all it needs
    COMPONENTS["ve_runtime"] = {"title": "Движок синхронизации", "sub": "Python + numpy", "kind": "venv", "bytes": 60e6,
                                "venv": ".venv-ve", "pkgs": ("numpy",)}
    COMPONENTS["ve_router"].update(bytes=ROUTER_GGUF[3])
WIN_MODES = ("img", "lai", "vd", "ve", "gm", "tr", "vc", "codex", "grok", "cc") + (("vs",) if IS_WIN and has_nvidia() else ())


def lai_component(key: str) -> dict:
    m = _llm().CATALOG[key]
    return {"title": m["label"], "sub": "модель для чата", "kind": "lai", "bytes": m["bytes"], "lai": key,
            "needs": "lai_runtime"}


def comp(key: str) -> dict:
    if key.startswith("lai:"):
        return lai_component(key[4:])
    return COMPONENTS[key]


def gm_complete() -> bool:
    """GigaAM really usable: its venv, our transcribe.py AND torch inside the venv. 2026-12-09: an install broken off
    after the venv (a certificate error at «пакеты») still counted as installed — the mic recorded, then failed."""
    from . import gm
    root = gm.GIGA_ROOT
    if not (Path(gm.GIGA_PY).exists() and (root / "transcribe.py").exists()):
        return False
    if (root / ".vg-ok").exists():
        return True
    if not (Path.home() / ".cache" / "gigaam" / "v3_e2e_rnnt.ckpt").exists():      # 2026-12-24: packages in, model still downloading
        return False
    venv = root / ".venv"
    return any(venv.glob("Lib/site-packages/torch/__init__.py")) or any(venv.glob("lib/python*/site-packages/torch/__init__.py"))


def installed(key: str) -> bool:
    c = comp(key)
    k = c["kind"]
    if FAKE:
        return (SUP / "fake_setup" / key).exists()
    if k == "venv":
        return _venv_py(c["venv"]).exists()
    if k == "hf":
        m = c["model"]()
        return _hf_done(_img().MODELS_DIR / m["dir"], m.get("files") or ("config.json",)) and \
            (not c.get("runtime") or c["runtime"]())
    if k == "lai":
        return c["lai"] in _llm().installed()
    if k == "llama":
        return _llm().VENV_PY.exists()
    if k == "vs_win":
        from . import vs
        return vs.models_ready()["ok"]
    if k == "sdcpp":
        return _venv_py(c["venv"]).exists() and _img().SD_CLI.exists()
    if k == "bin":
        return all(_bin(b) for b in c["bins"])
    if k == "vc":
        from . import prefs
        return prefs.vc_installed()
    if k == "grok":
        from . import grok
        return bool(grok.binary())
    if k == "gm":
        from . import gm
        return gm_complete()
    if k == "router":
        from . import ve_route
        return ve_route.model_path() is not None
    if k == "soon":
        if key == "vs":
            from . import vs
            return Path(vs.VS_PY).exists()
    return False


# Modes the wizard offers, in plain words. "parts" = components; "lai" adds the model picked after the test.
MODES = [
    {"key": "img", "pref": "img", "icon": "img", "name": "Картинки", "tag": "IMG",
     "text": "Рисует картинки по описанию прямо на компьютере: обложки, превью, кадры. Без интернета и подписок.",
     "parts": ["img_runtime", "flux", "florence"]},
    {"key": "lai", "pref": "cc", "eng": "lai", "icon": "chat", "name": "Свой ИИ-чат", "tag": "LAI",
     "text": "Нейросеть вроде ChatGPT, но живёт на твоём компьютере: работает без интернета, ничего не уходит наружу.",
     "parts": ["lai_runtime"], "lai": True},
    {"key": "vd", "pref": "vd", "icon": "down", "name": "Скачать видео", "tag": "VD",
     "text": "Вставил ссылку с YouTube, Instagram, TikTok — получил файл в лучшем качестве.",
     "parts": ["tools"]},
    {"key": "ve", "pref": "ve", "icon": "cut", "name": "Монтаж", "tag": "VE",
     "text": "Скачивает исходники подкаста по ссылке, синхронизирует камеры и звук, делает черновую нарезку.",
     "parts": ["tools", "ve_router"]},
    {"key": "gm", "pref": "gm", "icon": "text", "name": "Речь в текст", "tag": "GM",
     "text": "Расшифровывает видео и аудио в текст и субтитры SRT. Отлично понимает русский.",
     "parts": ["tools", "gm"]},
    {"key": "vs", "pref": "vs", "icon": "voice", "name": "Перевод голоса", "tag": "VS",
     "text": "Переводит речь в видео на другой язык, сохраняя голос человека.",
     "parts": ["tools", "vs"]},
    {"key": "tr", "pref": "tr", "icon": "tr", "name": "Переводчик", "tag": "TR",
     "text": "Переводит текст и фото RU ↔ EN: перевод ложится прямо поверх картинки. Быстро — за пару секунд, "
             "подробно — локальной нейронкой Qwen 4B, без подписок.",
     "parts": ["ve_router"]},
    {"key": "vc", "pref": "vc", "icon": "wave", "name": "Чистый звук", "tag": "VC",
     "text": "Убирает шум, эхо и гул из записи голоса — как в студии.",
     "parts": ["vc"]},
    {"key": "codex", "pref": "cc", "eng": "codex", "icon": "codex", "name": "Codex", "tag": "Codex",
     "text": "ИИ-помощник от OpenAI: помогает с монтажом и текстом. Нужен вход через аккаунт ChatGPT.",
     "parts": ["codex"]},
    {"key": "grok", "pref": "cc", "eng": "grok", "icon": "grok", "name": "Grok", "tag": "GROK",
     "text": "ИИ от xAI по твоей подписке SuperGrok: чат и работа с файлами. После установки — вход через браузер.",
     "parts": ["grok"]},
    {"key": "cc", "pref": "cc", "eng": "claude", "icon": "cc", "name": "Claude Code", "tag": "CC",
     "text": "ИИ-агент, который сам работает с файлами и проектами. Работает на сервере — подключение по коду.",
     "parts": [], "pair": True},
]
if IS_WIN:
    MODES[0] = dict(MODES[0], parts=["img_runtime", "flux", "florence"],   # Florence: CUDA (NVIDIA) / CPU (AMD, Intel)
                    text=MODES[0]["text"] + " Нужна видеокарта от 8 ГБ: NVIDIA — быстрее, AMD и Intel — тоже работают.")
    for _m in MODES:
        if _m["key"] == "ve":
            _m["parts"] = ["tools", "ve_runtime", "codex", "ve_router"]   # the cut goes through Codex on Windows
        if _m["key"] == "vs":
            _m["text"] += " Нужна видеокарта NVIDIA от 8 ГБ."
MODE = {m["key"]: m for m in MODES}




def comp_public(key: str) -> dict:
    c = comp(key)
    job = JOBS.get(key) or {}
    have = installed(key)
    return {"key": key, "title": c["title"], "sub": c.get("sub", ""), "bytes": int(c["bytes"]), "installed": have,
            "soon": c["kind"] == "soon" and not have, "hidden": bool(c.get("hidden")),
            "state": "done" if have else job.get("state", "idle"), "pct": 100 if have else job.get("pct", 0),
            "msg": job.get("msg", ""), "error": job.get("error")}


def public() -> dict:
    from . import prefs
    st = state()
    return {"ok": True, **st, "modes": [dict(m) for m in MODES if not IS_WIN or m["key"] in WIN_MODES],
            "prefs": prefs.load()["modes"], "lai_models": [{"key": k, "label": v["label"], "bytes": v["bytes"]}
                                                          for k, v in _llm().CATALOG.items()]}


# ------------------------------------------------------------------------------------------------ installer
JOBS: dict[str, dict] = {}
_queue: list[str] = []
_lock = threading.Lock()
_runner: threading.Thread | None = None


def enqueue(keys: list[str]) -> None:
    global _runner
    with _lock:
        for k in _with_needs(keys):
            if installed(k) or k in _queue or (JOBS.get(k) or {}).get("state") == "running" or comp(k)["kind"] == "soon":
                continue
            _queue.append(k)
            JOBS[k] = {"state": "queued", "pct": 0, "msg": "в очереди", "error": None}
        if _queue and not (_runner and _runner.is_alive()):
            _runner = threading.Thread(target=_loop, name="setup", daemon=True)
            _runner.start()


def auto_parts() -> list[str]:
    """Parts an enabled mode needs but this machine lacks (a mode got a new part in an update, or it was just turned
    on in the gear): queued by themselves, the top-bar download ring shows the progress. Not before the wizard is done
    (it lists the parts itself) and never in tests."""
    import sys
    if FAKE or os.environ.get("VG_NO_AUTODL") or not state()["done"] or \
            any(re.search(r"[\\/]tests[\\/]", a or "") for a in sys.argv[:1]):
        return []
    keys = auto_missing()
    if keys:
        log("[setup] auto parts:", keys)
        enqueue(keys)
    return keys


def auto_missing() -> list[str]:
    from . import prefs
    modes = prefs.load()["modes"]
    return [k for m, ks in AUTO_PARTS.items() if modes.get(m) for k in ks if k in COMPONENTS and not installed(k)]


def auto_parts_later(delay: float = 0.0) -> None:
    def go():
        try:
            auto_parts()
        except Exception as e:  # noqa: BLE001
            log("[setup] auto parts failed:", e)
    t = threading.Timer(delay, go)
    t.daemon = True
    t.start()


def _with_needs(keys: list[str]) -> list[str]:
    out: list[str] = []

    def add(k):
        if k in out:
            return
        c = comp(k)
        if c["kind"] in ("venv", "gm", "vc") and not FAKE:     # vc: Windows has no uv (2026-12-07 bug)
            add("uv")
        if c.get("needs"):
            add(c["needs"])
        out.append(k)

    for k in keys:
        add(k)
    return out


def net_error(msg: str) -> str:
    """A download error people can act on. 2026-12-08: uv said «invalid peer certificate: UnknownIssuer» while the
    provider was intercepting HTTPS (an outage / whitelist mode); an antivirus scanning HTTPS looks the same."""
    low = msg.lower()
    if "peer certificate" in low or "certificate_verify_failed" in low or "unknownissuer" in low:
        import re as _re
        hosts = sorted(set(_re.findall(r"https?://([^/\s'\"`]+)", msg)))
        return ("Сеть подменяет сертификат сайта" + (f" ({', '.join(hosts[:2])})" if hosts else "")
                + " — сбой у провайдера или антивирус проверяет HTTPS. Попробуй позже или с VPN")
    return msg


def _loop() -> None:
    while True:
        with _lock:
            if not _queue:
                return
            k = _queue.pop(0)
        j = JOBS[k]
        j.update(state="running", pct=0, msg="начинаю", error=None)
        try:
            _install(k, j)
            j.update(state="done", pct=100, msg="готово")
            log("[setup] installed", k)
        except Exception as e:  # noqa: BLE001
            j.update(state="error", msg="не вышло", error=net_error(str(e))[:300])
            log("[setup] failed", k, e)


def _install(key: str, j: dict) -> None:
    c = comp(key)
    if FAKE:
        for i in range(5):
            time.sleep(float(os.environ.get("VG_SETUP_FAKE_STEP", "0.05")))
            j["pct"] = (i + 1) * 20
        if os.environ.get("VG_SETUP_FAKE_FAIL") == key:
            raise RuntimeError("тестовая ошибка")
        (SUP / "fake_setup").mkdir(parents=True, exist_ok=True)
        (SUP / "fake_setup" / key).write_text("ok")
        return
    k = c["kind"]
    if k == "bin":
        items = c.get("items") or [(c["bins"][0], c["url"], c.get("how", "tar"))]
        for i, (name, url, how) in enumerate(items):
            j["msg"] = f"качаю {name}"
            _fetch_bin(name, url, how, lambda p, i=i: j.update(pct=int((i + p) * 100 / len(items))))
    elif k == "venv":
        j["msg"] = "готовлю окружение Python"
        uv = _bin("uv") or "uv"
        d = ROOT / c["venv"]
        _run([uv, "venv", "--python", PY, str(d)], j)
        j.update(pct=20, msg="ставлю пакеты")
        _run([uv, "pip", "install", "--python", str(_venv_py(c["venv"])), *c.get("pkgs_args", ()), *c["pkgs"]], j)
        win_msvc(uv, _venv_py(c["venv"]), j)
    elif k == "hf":
        m = c["model"]()
        if c.get("runtime") and not c["runtime"]():           # Windows Florence: torch + transformers in the IMG venv
            if not c.get("pkgs"):
                raise RuntimeError("в «Движке картинок» нет transformers — переустанови его")
            uv = _bin("uv") or "uv"
            j.update(pct=2, msg="ставлю PyTorch (CPU) и transformers")
            if not _venv_py(c["venv"]).exists():
                _run([uv, "venv", "--python", PY, str(ROOT / c["venv"])], j)
            _run([uv, "pip", "install", "--python", str(_venv_py(c["venv"])), *c["pkgs_args"], *c["pkgs"]], j)
            win_msvc(uv, _venv_py(c["venv"]), j)
        if m.get("urls"):                              # single files from several repos (the AMD / sd.cpp set)
            d = _img().MODELS_DIR / m["dir"]
            stop = threading.Event()

            def meter():
                while not stop.wait(2):
                    j.update(pct=min(99, int(100 * _dir_bytes(d) / c["bytes"])), msg="качаю модель")
            threading.Thread(target=meter, daemon=True).start()
            try:
                for url, name, size in m["urls"]:
                    if not (d / name).is_file():
                        _llm()._http_resume(url, d / name, size)
            finally:
                stop.set()
            return
        _hf(key, m["repo"], _img().MODELS_DIR / m["dir"], c["bytes"], j, c.get("exclude", ()), m.get("include", ()))
    elif k == "llama":
        j.update(pct=10, msg="качаю llama.cpp")
        _llm().runtime_win()
    elif k == "vs_win":
        from . import vs
        uv = _bin("uv") or "uv"
        vs.VS_MODELS.mkdir(parents=True, exist_ok=True)
        if not Path(vs.VS_PY).exists():
            j.update(pct=2, msg="готовлю окружение Python")
            _run([uv, "venv", "--python", PY, str(vs.VS_ROOT / ".venv")], j)
        j.update(pct=5, msg="ставлю пакеты (torch, whisper, TTS — это долго)")
        _run([uv, "pip", "install", "--python", vs.VS_PY, *c["pkgs_args"], *c["pkgs"]], j)
        win_msvc(uv, vs.VS_PY, j)
        j.update(pct=35, msg="качаю модели")
        p = subprocess.Popen([vs.VS_PY, str(vs.VS_WIN), "--download"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             text=True, encoding="utf-8", env=vs.win_env(), cwd=str(vs.VS_WIN.parent))
        for line in p.stdout:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("dl") and ev["dl"] != "done":
                j.update(pct=35 + int(60 * ev["i"] / ev["n"]), msg="качаю: " + ev["dl"])
        if p.wait() != 0 or not installed(key):
            raise RuntimeError("модели VoiceSwap не скачались — проверь интернет и нажми ещё раз")
    elif k == "sdcpp":
        uv = _bin("uv") or "uv"
        j.update(pct=5, msg="готовлю окружение Python")
        if not _venv_py(c["venv"]).exists():
            _run([uv, "venv", "--python", PY, str(ROOT / c["venv"])], j)
        _run([uv, "pip", "install", "--python", str(_venv_py(c["venv"])), *c["pkgs"]], j)
        j.update(pct=40, msg="качаю stable-diffusion.cpp")
        _img().sd_runtime()
    elif k == "lai":
        llm = _llm()
        llm.start_download(c["lai"])
        while not installed(key):
            info = llm.model_info(c["lai"])
            j.update(pct=int(info["pct"]), msg="качаю модель")
            if not info["downloading"] and not installed(key):
                time.sleep(3)
                if not llm.model_info(c["lai"])["downloading"] and not installed(key):
                    raise RuntimeError("загрузка остановилась — проверь интернет и нажми ещё раз")
            time.sleep(2)
    elif k == "grok":
        from . import grok
        j.update(pct=10, msg="ставлю Grok")
        grok.install()
        t0 = time.time()
        while (grok._st.get("job") or {}).get("state") == "running" and time.time() - t0 < 600:
            j["pct"] = min(90, j["pct"] + 5)
            time.sleep(3)
        if not grok.binary():
            raise RuntimeError((grok._st.get("job") or {}).get("error") or "Grok не установился")
    elif k == "gm":
        _install_gm(j)
    elif k == "router":
        from . import ve_route
        if IS_WIN:
            url, sub, name, size = ROUTER_GGUF
            d = ve_route.MODELS / sub
            d.mkdir(parents=True, exist_ok=True)
            stop = threading.Event()

            def meter():
                while not stop.wait(2):
                    j.update(pct=min(99, int(100 * _dir_bytes(d) / size)), msg="качаю нейронку")
            threading.Thread(target=meter, daemon=True).start()
            try:
                _llm()._http_resume(url, d / name, size)
            finally:
                stop.set()
        else:
            _hf(key, c["repo"], ve_route.MODELS / c["dir"], c["bytes"], j)
        if not installed(key):
            raise RuntimeError("нейронка не скачалась — проверь интернет и нажми ещё раз")
    elif k == "vc":
        from . import prefs
        prefs.start_install("vc")
        while True:
            jb = prefs._job_pub()
            j.update(pct=jb.get("pct", 0), msg=jb.get("msg") or "ставлю")
            if jb["state"] == "done" or (installed(key) and jb["state"] != "running"):   # files land before the check
                return
            if jb["state"] == "error":
                raise RuntimeError(jb.get("error") or "ошибка")
            time.sleep(1)
    else:
        raise RuntimeError("этот компонент появится в следующем обновлении")


def _meter(d: Path, total: float, j: dict, lo: int, hi: int, msg: str) -> threading.Event:
    stop = threading.Event()

    def loop():
        while not stop.wait(2):
            j.update(pct=min(hi, lo + int((hi - lo) * _dir_bytes(d) / total)), msg=msg)
    threading.Thread(target=loop, daemon=True).start()
    return stop


GIGA_REPO = "https://github.com/salute-developers/GigaAM/archive/7447938d791c4f3e643386ee22c33777004293a5.tar.gz"


def _install_gm(j: dict) -> None:
    """GigaAM (MIT, Sber): its source at a pinned commit -> ~/GigaAM, our long-form transcribe.py next to it, a Python
    3.12 venv with GigaAM + Flask, then the v3 weights (~430 MB) from the official CDN."""
    from . import gm
    root = gm.GIGA_ROOT
    if not (root / "gigaam").is_dir():
        j.update(pct=2, msg="качаю GigaAM")
        tmp = SUP / "gigaam.tar.gz"
        urllib.request.urlretrieve(GIGA_REPO, tmp)
        with tarfile.open(tmp) as t:
            top = t.getmembers()[0].name.split("/")[0]
            t.extractall(SUP / "gigaam_src", filter="data")
        root.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(SUP / "gigaam_src" / top), str(root))
        shutil.rmtree(SUP / "gigaam_src", ignore_errors=True)
        tmp.unlink(missing_ok=True)
    shutil.copy2(ROOT / "engines" / "giga_transcribe.py", root / "transcribe.py")
    uv = _bin("uv") or "uv"
    if not Path(gm.GIGA_PY).exists():
        j.update(pct=10, msg="готовлю окружение Python")
        _run([uv, "venv", "--python", PY, str(root / ".venv")], j)
    j.update(pct=20, msg="ставлю пакеты (torch — это долго)")
    _run([uv, "pip", "install", "--python", gm.GIGA_PY, "-e", f"{root}[torch]", "flask", "soundfile"], j)
    win_msvc(uv, gm.GIGA_PY, j)
    j.update(pct=70, msg="качаю модель")
    stop = _meter(Path.home() / ".cache" / "gigaam", 449e6, j, 70, 99, "качаю модель")
    try:
        r = subprocess.run([gm.GIGA_PY, "-c", "import transcribe; transcribe.ensure_weights()"], cwd=str(root),
                           capture_output=True, text=True, env=base_env(), timeout=3600)
    finally:
        stop.set()
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or [""]
        log("[setup] gigaam weights:", tail[0][:300])
        raise RuntimeError(net_error(tail[0]) if "certif" in tail[0].lower()
                           else "не скачалась модель GigaAM — проверь интернет и нажми ещё раз")
    (root / ".vg-ok").write_text("1\n", encoding="utf-8")


def win_msvc(uv: str, py, j: dict | None = None) -> None:
    """Windows (2026-12-07): torch (c10.dll) and ctranslate2 need the MSVC runtime, missing on a fresh PC — import
    failed with WinError 126. The msvc-runtime wheel brings the DLLs into the venv; a copy next to the libraries that
    load them is enough (they add their own folder to the DLL path). No admin rights, no vc_redist installer."""
    if not IS_WIN:
        return
    if j is not None:
        j["msg"] = "библиотеки Visual C++"
    venv = Path(py).parent.parent
    _run([uv, "pip", "install", "--python", str(py), "msvc-runtime"], j or {})
    site = venv / "Lib" / "site-packages"
    dlls = [d for s in (venv / "Scripts", venv) for d in s.glob("*.dll")]
    for target in (site / "torch" / "lib", site / "ctranslate2"):
        if target.is_dir():
            for d in dlls:
                if not (target / d.name).exists():
                    shutil.copy2(d, target / d.name)


_ca = {"path": None}


def tls_env() -> dict:
    """Windows (2026-12-09, the brother's PC: «invalid peer certificate: UnknownIssuer» for GigaAM): an antivirus
    that checks HTTPS signs sites with its own root, which Windows trusts but uv (its own webpki roots) and
    requests (certifi) don't. Give the tools the Windows store: uv --native-tls, and a PEM of certifi + Windows roots."""
    if not IS_WIN:
        return {}
    env = {"UV_NATIVE_TLS": "1"}
    try:
        if not _ca["path"]:
            import ssl
            pems = []
            try:
                import certifi
                pems.append(Path(certifi.where()).read_text(encoding="ascii", errors="ignore"))
            except Exception:  # noqa: BLE001
                pass
            for store in ("ROOT", "CA"):
                for der, enc, _trust in ssl.enum_certificates(store):
                    if enc == "x509_asn":
                        pems.append(ssl.DER_cert_to_PEM_cert(der))
            p = SUP / "ca-bundle.pem"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("\n".join(pems), encoding="ascii", errors="ignore")
            _ca["path"] = str(p)
        env.update(SSL_CERT_FILE=_ca["path"], REQUESTS_CA_BUNDLE=_ca["path"], CURL_CA_BUNDLE=_ca["path"])
    except Exception as e:  # noqa: BLE001
        log("[setup] ca bundle:", e)
    return env


_env_noted: set = set()


def base_env(**extra) -> dict:
    """os.environ for the installers without oversized variables. Another Mac (2026-12-10): uv failed with «Argument
    list too long (os error 7)» — argv is a few words, so the environment it hands on was over macOS's 1 MB ARG_MAX."""
    env, drop = {}, []
    for k, v in os.environ.items():
        if len(k) + len(v) > 8192 and k.upper() not in ("PATH", "SYSTEMROOT"):
            drop.append(f"{k} ({len(v)})")
        else:
            env[k] = v
    if drop and tuple(drop) not in _env_noted:
        _env_noted.add(tuple(drop))
        log("[setup] dropped big env vars:", ", ".join(drop), "· env total", sum(len(k) + len(v) for k, v in os.environ.items()))
    env.update(PATH=SYS_PATH, **tls_env())
    env.update(extra)
    return env


def _run(cmd: list[str], j: dict) -> None:
    # only uv's own Python: on a Mac without Xcode tools /usr/bin/python3 is a stub uv would try to run (2026-12-10)
    env = base_env(UV_PYTHON_PREFERENCE="managed" if IS_WIN else "only-managed")
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=3600)
    if r.returncode != 0:
        log("[setup] failed cmd:", " ".join(map(str, cmd))[:300], "·", (r.stderr or r.stdout or "")[-1500:])
        raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1] if (r.stderr or r.stdout).strip() else "ошибка")


def _hf(key: str, repo: str, dest: Path, total: float, j: dict, exclude=(), include=()) -> None:
    hf = _venv_py(comp("img_runtime")["venv"]).parent / exe("hf")
    if not hf.exists() and COMPONENTS["lai_runtime"].get("venv"):
        hf = _venv_py(COMPONENTS["lai_runtime"]["venv"]).parent / exe("hf")
    cmd = [str(hf), "download", repo, "--local-dir", str(dest)]
    for e in exclude:
        cmd += ["--exclude", e]
    if include:
        cmd += ["--include", *include]
    if not hf.exists():
        raise RuntimeError("сначала нужен «Движок локального ИИ» — он ещё не поставился")
    env = base_env(HF_HUB_DISABLE_XET="1", HF_HUB_DOWNLOAD_TIMEOUT="60")
    for attempt in range(20):
        p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
        while p.poll() is None:
            j.update(pct=min(99, int(100 * _dir_bytes(dest) / total)), msg="качаю модель")
            time.sleep(2)
        if p.returncode == 0:
            return
        j["msg"] = f"связь оборвалась, продолжаю ({attempt + 1})"
        time.sleep(5)
    raise RuntimeError("не получилось скачать — проверь интернет")


def _fetch_bin(name: str, url: str, how: str, progress) -> None:
    BIN.mkdir(parents=True, exist_ok=True)
    tmp = BIN / f".{name}.download"
    req = urllib.request.Request(url, headers={"User-Agent": "VG-setup"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            f.write(b)
            got += len(b)
            if total:
                progress(got / total)
    if total and got < total:          # 2026-12-10, the brother's PC: a cut-off ffmpeg zip left VG without ffmpeg
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"{name} скачался не до конца — проверь интернет и нажми ещё раз")
    out = BIN / exe(name)
    if how == "raw":
        tmp.replace(out)
    elif how == "zip":
        with zipfile.ZipFile(tmp) as z:
            member = next(n for n in z.namelist() if Path(n).name == exe(name))
            out.write_bytes(z.read(member))
        tmp.unlink()
    else:
        with tarfile.open(tmp) as t:
            files = [m for m in t.getmembers() if m.isfile() and Path(m.name).name.startswith(name)]
            # the exact name first: uv's archive begins with uvx, which was saved as uv and called itself until «Argument
            # list too long» (2026-12-24: nothing with Python could be installed on a Mac without Homebrew)
            member = next((m for m in files if Path(m.name).name == name), files[0])
            out.write_bytes(t.extractfile(member).read())
        tmp.unlink()
    if not IS_WIN:
        out.chmod(0o755)
        subprocess.run(["xattr", "-d", "com.apple.quarantine", str(out)], capture_output=True)


# ------------------------------------------------------------------------------------------------ hardware test
_probe: dict = {"state": "idle"}


def _sysctl(name: str) -> str:
    try:
        return subprocess.run(["sysctl", "-n", name], capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def _mem_speed(seconds: float = 4.0) -> float:
    """GB/s of a plain memory copy (one core) — a rough «how fast is this memory» for token speed."""
    a = bytearray(256 << 20)
    b = bytearray(256 << 20)
    mv_a, mv_b = memoryview(a), memoryview(b)
    n, t0 = 0, time.time()
    while time.time() - t0 < seconds:
        mv_b[:] = mv_a
        n += 1
    dt = time.time() - t0
    return round(n * 2 * len(a) / dt / 1e9, 1)


def fit(ram_gb: float, model_bytes: float) -> str:
    """easy: model + the system + room for work; tight: it runs, but other heavy apps must be closed; no: won't fit."""
    gbw = model_bytes / 1e9
    if gbw > ram_gb * 0.75:                       # macOS lets the GPU wire ~3/4 of the memory at most
        return "no"
    spare = ram_gb - (gbw * 1.03 + 2)             # weights + context cache and runtime (measured: Qwen 35B 17.4 GB peak)
    if spare >= 7:
        return "easy"
    if spare >= 2.5:
        return "tight"
    return "no"


def fit_win(ram_gb: float, vram_gb: float, model_bytes: float) -> str:
    """Windows: llama.cpp keeps what fits in VRAM and the rest in RAM (MoE experts run fine from RAM)."""
    need = model_bytes / 1e9 * 1.05 + 2
    room = vram_gb + max(0.0, ram_gb - 6)          # Windows + the apps keep ~6 GB of RAM for themselves
    if room - need >= 6:
        return "easy"
    if room - need >= 1:
        return "tight"
    return "no"


def _win_hw() -> tuple[str, int, str, str, float]:
    """(cpu, RAM GB, cores, GPU name, VRAM GB) on Windows; VRAM from nvidia-smi (Win32 reports at most 4 GB)."""
    import ctypes

    class MS(ctypes.Structure):
        _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                    ("avail", ctypes.c_ulonglong), ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong),
                    ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("ax", ctypes.c_ulonglong)]
    ms = MS()
    ms.l = ctypes.sizeof(MS)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
    ram = round(ms.total / 2**30)
    cpu = platform.processor() or "PC"
    q = lambda c: subprocess.run(["powershell", "-NoProfile", "-Command", c], capture_output=True, text=True,  # noqa: E731
                                 timeout=15, creationflags=0x08000000).stdout.strip()
    try:
        cpu = q("(Get-CimInstance Win32_Processor | Select-Object -First 1).Name") or cpu
        gpu = q("(Get-CimInstance Win32_VideoController | Sort-Object AdapterRAM -Descending | Select-Object -First 1).Name")
    except Exception:  # noqa: BLE001
        gpu = ""
    vram = 0.0
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, creationflags=0x08000000).stdout.strip()
        if out:
            name, mb = out.splitlines()[0].rsplit(",", 1)
            gpu, vram = name.strip(), round(int(mb) / 1024, 1)
    except Exception:  # noqa: BLE001
        pass
    if not vram and gpu and not re.search(r"Intel\(R\) (UHD|Iris|HD)|Microsoft Basic|Parallels", gpu):
        vram = _win_vram_reg()                       # AMD / Intel Arc: the 64-bit size the driver writes to the registry
    return cpu, ram, str(os.cpu_count() or ""), gpu, vram


def _win_vram_reg() -> float:
    import winreg
    best = 0
    cls = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, cls) as k:
            for i in range(32):
                try:
                    sub = winreg.EnumKey(k, i)
                except OSError:
                    break
                try:
                    with winreg.OpenKey(k, sub) as s:
                        v, _ = winreg.QueryValueEx(s, "HardwareInformation.qwMemorySize")
                        v = int.from_bytes(v, "little") if isinstance(v, bytes) else int(v)
                        best = max(best, v)
                except OSError:
                    continue
    except OSError:
        pass
    return round(best / 2**30, 1)


def _run_probe() -> None:
    try:
        _probe.update(state="running", step="Смотрю процессор и память", pct=5)
        vram, gpu = 0.0, ""
        if IS_WIN:
            chip, ram, cores, gpu, vram = _win_hw()
            chip = chip + (f" · {gpu}" if gpu else "")
        else:
            chip = _sysctl("machdep.cpu.brand_string") or platform.processor() or "Mac"
            ram = round(int(_sysctl("hw.memsize") or 0) / 2**30)
            cores = _sysctl("hw.perflevel0.physicalcpu") or _sysctl("hw.physicalcpu")
        time.sleep(1.5)
        _probe.update(step="Проверяю свободное место", pct=20)
        free = round(shutil.disk_usage(SUP).free / 1e9)
        time.sleep(1.0)
        _probe.update(step="Меряю скорость памяти", pct=35)
        bw = 0.0 if FAKE else _mem_speed(float(os.environ.get("VG_PROBE_S", "4")))
        _probe.update(step="Подбираю модели", pct=90)
        time.sleep(1.0)
        from . import lai_catalog as LC
        hw = LC.hardware(IS_WIN, ram, vram, gpu, chip, bw)
        have = set(_llm().installed())
        models = [dict(m, installed=m["key"] in have)
                  for m in LC.rank(hw, free, [k for k in _llm().CATALOG if k in LC.ROWS])]
        best = next((x["key"] for x in models if x["rec"]), None)
        write_json(SUP / "lai_probe.json", {"hw": hw, "disk_free_gb": free, "t": time.time()})
        _probe.update(state="done", pct=100, step="Готово", chip=chip, ram_gb=ram, cores=cores, disk_free_gb=free,
                      mem_gbs=bw, models=models, best=best, apple=platform.machine() == "arm64",
                      score=hw["score"], vram_gb=vram)
    except Exception as e:  # noqa: BLE001
        _probe.update(state="error", error=str(e)[:200])


# ------------------------------------------------------------------------------------------------ routes
@bp.get("/api/setup")
def api_state():
    return jsonify(public())


@bp.get("/api/setup/intro-audio")
def api_intro_audio():
    """The intro's soundtrack: SUP/intro.m4a if this machine has its own, else the one shipped in static (Dima,
    2026-12-06: every user hears the real track); 404 -> the intro synthesizes its own music."""
    f = SUP / "intro.m4a"
    if not f.is_file():
        f = ROOT / "app" / "static" / "intro.m4a"
    if not f.is_file():
        return "", 404
    return send_file(f, mimetype="audio/mp4", max_age=0)


@bp.post("/api/setup/parts")
def api_parts():
    """Components for the chosen modes (+ the LAI model): sizes, what is already on disk, live progress."""
    b = request.get_json(silent=True) or {}
    keys: list[str] = []
    for m in b.get("modes") or []:
        for p in (MODE.get(m) or {}).get("parts", []):
            if p not in keys:
                keys.append(p)
    lai = b.get("lai")
    if "lai" in (b.get("modes") or []) and lai in _llm().CATALOG:
        keys.append("lai:" + lai)
    return jsonify(ok=True, parts=[comp_public(k) for k in keys if not comp(k).get("hidden")])


@bp.get("/api/setup/jobs")
def api_jobs():
    """Downloads still going (wizard queue + VC from the gear) for the top-bar ring; [] = hide it."""
    from . import prefs
    out = []
    with _lock:
        items = list(JOBS.items())
    for k, j in items:
        if j.get("state") in ("running", "queued", "error") and not comp(k).get("hidden"):
            out.append({"key": k, "title": comp_public(k).get("title") or k, "state": j["state"], "pct": j.get("pct", 0),
                        "msg": j.get("msg") or "", "error": j.get("error")})
    pj = prefs._job_pub()
    if pj.get("state") in ("running", "error") and pj.get("mode") == "vc" and not any(x["key"] == "vc" for x in out):
        out.append({"key": "vc", "title": "Чистка звука", "state": pj["state"], "pct": pj.get("pct", 0),
                    "msg": pj.get("msg") or "", "error": pj.get("error")})
    return jsonify(ok=True, jobs=out)


@bp.post("/api/setup/install")
def api_install():
    keys = [k for k in (request.get_json(silent=True) or {}).get("parts") or []
            if k in COMPONENTS or (k.startswith("lai:") and k[4:] in _llm().CATALOG)]
    enqueue(keys)
    return jsonify(ok=True)


@bp.post("/api/setup/modes")
def api_modes():
    """Turn on exactly the chosen modes (the rest stay off and can be enabled in the gear)."""
    from . import prefs
    chosen = set((request.get_json(silent=True) or {}).get("modes") or [])
    modes = {m: False for m in prefs.MODES}
    engines = {e: False for e in prefs.ENGINES}      # each AI engine is its own mode: only the chosen ones show in CC
    for k in chosen:
        m = MODE.get(k) or {}
        if m.get("pref"):
            modes[m["pref"]] = True
        if m.get("eng"):
            engines[m["eng"]] = True
    if not any(modes.values()):
        return jsonify(ok=False, error="Выбери хотя бы один режим"), 400
    for k in ("sp", "tg", "web"):                  # the workspace needs no downloads: on from the start (prefs hides
        modes[k] = True                               # Telegram / browser on Windows)
    modes["tr"] = "tr" in chosen or engines.get("claude", False)   # fast lane needs nothing; detailed = Claude Code
    prefs.save(modes)
    prefs.save_engines(engines)
    p = prefs.load()
    return jsonify(ok=True, prefs=p["modes"], engines=p["engines"])


@bp.post("/api/setup/lai")
def api_lai():
    """Make the picked model the local AI's default."""
    from . import cc
    key = (request.get_json(silent=True) or {}).get("model")
    if key not in _llm().CATALOG:
        return jsonify(ok=False, error="нет такой модели"), 400
    s = cc.load()
    s["settings"].update(local_model=key, engine="local")
    cc.save(s)
    return jsonify(ok=True)


@bp.post("/api/setup/probe")
def api_probe():
    if _probe.get("state") != "running":
        _probe.clear()
        _probe.update(state="running", step="Начинаю", pct=0)
        threading.Thread(target=_run_probe, name="setup-probe", daemon=True).start()
    return jsonify(ok=True, probe=dict(_probe))


@bp.get("/api/setup/probe")
def api_probe_get():
    return jsonify(ok=True, probe=dict(_probe))


@bp.post("/api/setup/done")
def api_done():
    return jsonify(ok=True, **finish())


@bp.post("/api/setup/reset")
def api_reset():
    """Show the wizard again on the next launch (gear → «Мастер установки»)."""
    s = state()
    s["done"] = False
    write_json(SETUP_F, s)
    return jsonify(ok=True)
