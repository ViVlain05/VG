"""App-wide preferences: which modes are visible, and on-demand install/remove of mode models (VC for now)."""
from __future__ import annotations

import hashlib
import os
import shutil
import stat
import subprocess
import threading
import time
import zipfile
from pathlib import Path

from flask import Blueprint, jsonify, request

from .common import BIN, HOME, IS_WIN, ROOT, SUP, SYS_PATH, exe, has_nvidia, log, read_json, venv_py, write_json

bp = Blueprint("prefs", __name__)

MODES = ["tg", "web", "sp", "dk", "cc", "img", "vd", "ve", "vc", "gm", "vs", "tr"]
DEFAULT_ON = {m: m not in ("vc", "tg", "web") for m in MODES}   # Voice Cleaner is hidden until the user turns it on
META = {
    "tg": {"name": "TG", "title": "Telegram внутри VG — перетаскивай картинки на доску", "group": "tools"},
    "web": {"name": "WEB", "title": "Браузер внутри VG — искать и перетаскивать на доску", "group": "tools"},
    "sp": {"name": "SP", "title": "Доска — идеи, контент-план, материалы (как Miro)", "group": "tools"},
    "dk": {"name": "DISK", "title": "Диски: сервер, Яндекс, Google", "group": "tools"},
    "cc": {"name": "CC / LAI", "title": "Claude Code и локальная модель на Mac", "group": "ai"},
    "img": {"name": "IMG", "title": "Картинки FLUX на этом Mac", "group": "ai"},
    "vd": {"name": "VD", "title": "Загрузка видео", "group": "tools"},
    "ve": {"name": "VE", "title": "Монтаж", "group": "tools"},
    "vc": {"name": "VC", "title": "Voice Cleaner — чистый голос для подкаста", "group": "tools"},
    "gm": {"name": "GM", "title": "Расшифровка GigaAM", "group": "tools"},
    "vs": {"name": "VS", "title": "Перевод голоса", "group": "tools"},
    "tr": {"name": "TR", "title": "Переводчик RU ↔ EN (текст и фото)", "group": "tools"},
}
# AI engines inside CC are separate modes (Dima, 2026-12-06): one picks only LAI, only Claude Code, only Codex…
# An engine that is off is gone from the CC tabs and from its settings; CC itself shows while any engine is on.
ENGINES = ["claude", "lai", "grok", "codex"]
ENGINE_KEY = {"claude": "claude", "lai": "local", "grok": "grok", "codex": "codex"}     # pref -> cc.py engine key
DEFAULT_ENG = {"claude": True, "lai": True, "grok": True, "codex": False}
ENGINE_META = {
    "claude": {"name": "CC", "title": "Claude Code — агент в Windows / на компе"},
    "lai": {"name": "LAI", "title": "Свой ИИ-чат — модель на этом Mac, без интернета"},
    "grok": {"name": "GROK", "title": "Grok — по своей подписке SuperGrok"},
    "codex": {"name": "Codex", "title": "Codex — GPT по своему аккаунту ChatGPT"},
}
PREFS_F = SUP / "prefs.json"
ACCENTS = ("orange", "blue", "green", "purple", "white")   # accent of CC · LAI · IMG; orange = original Claude look
DEFAULT_ACCENT = "orange"

# Inworld Voice Isolator v1 (pinned revision) — same constants as install_vc.sh used to have.
ISO_SHA256 = "647335a6aeb4dc706b895532c209d51e0e84a4849d17b339f00d4392a050ae53"
ISO_REV = "9b0285b3fe8403aa8e2f1dbb2165a80a4294c970"
ISO_HF = f"https://huggingface.co/inworld/voice-isolator/resolve/{ISO_REV}"
ISO_NAME = "voice-isolator-v1"
DFN3_ZIP = "https://github.com/Rikorose/DeepFilterNet/raw/main/models/DeepFilterNet3.zip"
VC_WHEELS = (
    "torch==2.11.0", "torchaudio==2.11.0", "deepfilternet==0.5.6", "inworld-voice-isolation==1.0.0",
    "numpy<2", "scipy", "soundfile", "soxr", "pedalboard",
)
VC_BYTES_HINT = 850_000_000                 # ~850 MB (venv + weights), for the UI before anything is on disk

_job: dict = {"mode": None, "state": "idle", "pct": 0, "msg": "", "error": None}
_job_lock = threading.Lock()
_job_thread: threading.Thread | None = None


def _modes_from(raw) -> dict:
    modes = dict(DEFAULT_ON)
    if isinstance(raw, dict):
        for k in MODES:
            if k in raw:
                modes[k] = bool(raw[k])
    if not any(modes.values()):
        modes["cc"] = True
    return modes


def _engines_from(raw) -> dict:
    eng = dict(DEFAULT_ENG)
    if isinstance(raw, dict):
        for k in ENGINES:
            if k in raw:
                eng[k] = bool(raw[k])
    return eng


def load() -> dict:
    s = read_json(PREFS_F, {}) or {}
    acc = s.get("accent")
    eng = _engines_from(s.get("engines"))
    modes = _modes_from(s.get("modes"))
    if not s.get("bar2"):                    # 2026-12-25: Telegram and the browser open beside the board, not in the top bar
        modes["tg"] = modes["web"] = False
    if not any(eng.values()):
        modes["cc"] = False
        if not any(modes.values()):          # nothing at all would be left — keep CC with Claude Code
            modes["cc"], eng["claude"] = True, True
    na = []
    if IS_WIN:                                # modes this PC can't run never show
        na = [] if has_nvidia() else ["vs"]     # VS on Windows = CUDA only
        na += ["tg", "web"]                     # web panes are native macOS views (app/panes.py)
        for k in na:
            if k in modes:
                modes[k] = False
        if not any(eng.values()):
            modes["cc"] = False
    return {"modes": modes, "engines": eng, "engines_meta": ENGINE_META,
            "na": na, "order": _order_from(s.get("order")),
            "accent": acc if acc in ACCENTS else DEFAULT_ACCENT, "zoom": zoom_of(s.get("zoom"))}


# Priority of the two top groups (Dima, 2026-12-06): the user drags them in Settings → Персонализация; the first one
# that is on is the default (the AI a new chat starts with, the tool the tools button opens), menus follow this order.
# 2026-12-16: the bar is AI │ VE · AD · PH · TR; AD (audio) and PH (photo) each have their own order, IMG moved to PH.
ORDER_DEF = {"ai": ["claude", "lai", "grok", "codex"], "ad": ["gm", "vc", "vs"], "ph": ["up", "img"],
             "tools": ["vd", "ve", "tr", "vc", "gm", "vs"]}


def _order_from(raw) -> dict:
    out = {}
    for g, full in ORDER_DEF.items():
        got = [k for k in ((raw or {}).get(g) or []) if k in full] if isinstance(raw, dict) else []
        got = list(dict.fromkeys(got))
        out[g] = got + [k for k in full if k not in got]
    return out


def save_order(order: dict) -> dict:
    if not isinstance(order, dict):
        raise ValueError("неверный порядок")
    cur = read_json(PREFS_F, {}) or {}
    cur["order"] = _order_from({**_order_from(cur.get("order")), **order})
    PREFS_F.parent.mkdir(parents=True, exist_ok=True)
    write_json(PREFS_F, cur)
    return cur["order"]


def engine_on(cc_key: str) -> bool:
    """cc.py engine key (claude / local / grok / codex) -> is that engine turned on (and CC itself)."""
    p = load()
    pref = next((k for k, v in ENGINE_KEY.items() if v == cc_key), None)
    return bool(p["modes"].get("cc")) and (pref is None or p["engines"].get(pref, True))


def save_engines(engines: dict) -> dict:
    """Turn engines on/off; CC is on exactly while some engine is."""
    cur = read_json(PREFS_F, {}) or {}
    eng = _engines_from({**_engines_from(cur.get("engines")), **(engines if isinstance(engines, dict) else {})})
    modes = _modes_from(cur.get("modes"))
    modes["cc"] = any(eng.values())
    if not any(modes.values()):
        raise ValueError("нужен хотя бы один режим")
    PREFS_F.parent.mkdir(parents=True, exist_ok=True)
    cur["engines"], cur["modes"] = eng, modes
    write_json(PREFS_F, cur)
    return eng


ZOOM_MIN, ZOOM_MAX = 80, 150                       # interface scale, % (Dima, 2026-12-09: step 10)


def zoom_of(v) -> int:
    try:
        z = int(round(float(v) / 10.0) * 10)
    except (TypeError, ValueError):
        return 100
    return max(ZOOM_MIN, min(ZOOM_MAX, z))


def save_zoom(v) -> int:
    PREFS_F.parent.mkdir(parents=True, exist_ok=True)
    cur = read_json(PREFS_F, {}) or {}
    cur["zoom"] = zoom_of(v)
    write_json(PREFS_F, cur)
    return cur["zoom"]


def save_accent(accent: str) -> str:
    if accent not in ACCENTS:
        raise ValueError("неизвестный цвет")
    PREFS_F.parent.mkdir(parents=True, exist_ok=True)
    cur = read_json(PREFS_F, {}) or {}
    cur["accent"] = accent
    write_json(PREFS_F, cur)
    return accent


def save(modes: dict) -> dict:
    incoming = modes if isinstance(modes, dict) else {}
    if incoming and not any(bool(incoming.get(k)) for k in MODES if k in incoming) and all(k in incoming for k in MODES):
        raise ValueError("нужен хотя бы один режим")
    modes = _modes_from(incoming)
    if not any(modes.values()):
        raise ValueError("нужен хотя бы один режим")
    PREFS_F.parent.mkdir(parents=True, exist_ok=True)
    cur = read_json(PREFS_F, {}) or {}
    cur["modes"] = modes
    cur["bar2"] = True
    if modes.get("cc") and not any(_engines_from(cur.get("engines")).values()):
        cur["engines"] = {**_engines_from(cur.get("engines")), "claude": True}
    write_json(PREFS_F, cur)
    try:                                       # a mode just turned on gets its missing parts (VE → its local model)
        from . import setup
        setup.auto_parts_later(1.0)
    except Exception:  # noqa: BLE001
        pass
    return {"modes": modes}


def dir_size(path: Path) -> int:
    """Bytes under path; does not follow symlinks, missing path is 0."""
    total = 0
    try:
        p = Path(path)
        if not p.exists():
            return 0
        if p.is_file() or p.is_symlink():
            return p.stat().st_size if p.is_file() and not p.is_symlink() else 0
        for root, dirs, files in os.walk(p, followlinks=False):
            # don't descend into symlinked subdirs
            dirs[:] = [d for d in dirs if not Path(root, d).is_symlink()]
            for n in files:
                f = Path(root, n)
                try:
                    if f.is_symlink():
                        continue
                    total += f.stat().st_size
                except OSError:
                    pass
    except OSError:
        return 0
    return total


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def vc_venv() -> Path:
    return Path(os.environ["VG_VC_VENV"]) if os.environ.get("VG_VC_VENV") else ROOT / ".venv-vc"


def vc_models() -> Path:
    return SUP / "models" / "vc"


def vc_installed() -> bool:
    """True when the venv and both weight packs are in place (Inworld checksum-verified)."""
    models = vc_models()
    if os.environ.get("VG_VC_INSTALL") == "fake" and (models / ".fake-ok").is_file():
        return venv_py(vc_venv()).exists()
    if not venv_py(vc_venv()).exists():
        return False
    if not (models / "DeepFilterNet3" / "config.ini").is_file():
        return False
    iso = models / ISO_NAME / f"{ISO_NAME}.safetensors"
    return iso.is_file() and _sha256(iso) == ISO_SHA256


def vc_cache_dirs() -> list[Path]:
    """HF / uv caches that clearly belong to the VC packages — never a nested hit inside another wheel (e.g. mlx_audio)."""
    out: list[Path] = []
    hub = HOME / ".cache" / "huggingface" / "hub"
    if hub.is_dir():
        out += sorted(hub.glob("models--inworld--voice-isolator*"))
        locks = hub / ".locks"
        if locks.is_dir():
            out += sorted(locks.glob("models--inworld--voice-isolator*"))
    uv = HOME / ".cache" / "uv"
    pkg = {"deepfilternet", "deepfilterlib", "inworld-voice-isolation"}
    if uv.is_dir():
        for sub in ("wheels-v7/pypi", "sdists-v10/pypi", "simple-v27/pypi"):
            d = uv / sub
            if not d.is_dir():
                continue
            for p in d.iterdir():
                name = p.name.lower().removesuffix(".rkyv").replace("_", "-")
                if name in pkg:
                    out.append(p)
        arch = uv / "archive-v0"
        if arch.is_dir():
            markers = ("deepfilternet-", "deepfilterlib-", "inworld-voice-isolation-", "inworld_voice_isolation-")
            for p in arch.iterdir():
                if not p.is_dir() or p.is_symlink():
                    continue
                dists = [x.name.lower() for x in p.iterdir() if x.name.endswith(".dist-info")]
                if any(d.startswith(m) for d in dists for m in markers):
                    out.append(p)
    seen, uniq = set(), []
    for p in out:
        try:
            r = str(p.resolve()) if p.exists() else str(p)
        except OSError:
            r = str(p)
        if r not in seen:
            seen.add(r); uniq.append(p)
    return uniq


def _job_pub() -> dict:
    with _job_lock:
        return dict(_job)


def _set_job(**kw) -> None:
    with _job_lock:
        _job.update(kw)


def vc_status() -> dict:
    models, venv = vc_models(), vc_venv()
    b_models, b_venv = dir_size(models), dir_size(venv)
    caches = vc_cache_dirs()
    b_cache = sum(dir_size(p) for p in caches)
    have = vc_installed()
    job = _job_pub()
    st = "установлено" if have else "не установлено"
    if job.get("mode") == "vc" and job.get("state") == "running":
        st = job.get("msg") or "загрузка…"
    elif job.get("mode") == "vc" and job.get("state") == "error":
        st = "ошибка загрузки"
    return {
        "key": "vc",
        "managed": True,
        "installed": have,
        "status": st,
        "bytes": b_models + b_venv,
        "bytes_hint": VC_BYTES_HINT,
        "parts": {"venv": b_venv, "models": b_models, "cache": b_cache},
        "job": job if job.get("mode") == "vc" and job.get("state") != "idle" else None,
    }


def _safe_status(fn, key, managed=False):
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        log("[prefs] status", key, "failed:", exc)
        return {"key": key, "managed": managed, "installed": False, "status": "не установлено", "bytes": 0}


def img_status() -> dict:
    from . import img, img_det
    d_flux = img.model_dir()
    d_up = img.MODELS_DIR / img.UPSAMPLER["dir"]
    d_flo = img.MODELS_DIR / img_det.MODEL["dir"]
    d_venv = ROOT / ".venv-img"
    have = img.installed()
    b = dir_size(d_flux) + dir_size(d_up) + dir_size(d_flo) + dir_size(d_venv)
    bits = []
    if have:
        bits.append("FLUX установлен")
    if d_flo.is_dir():
        bits.append("Florence-2")
    return {
        "key": "img", "managed": False, "installed": have,
        "status": "установлено" if have else "не установлено",
        "bytes": b, "note": " · ".join(bits) if bits else "модели можно скачать в самом IMG",
    }


def cc_status() -> dict:
    """LAI models living under CC (Qwen / gpt-oss + the MLX venv). Never offered for deletion here."""
    from . import local_llm
    b = dir_size(ROOT / ".venv-mlx")
    names, n = [], 0
    for key in local_llm.CATALOG:
        st = local_llm.model_info(key)
        have, bb = bool(st.get("installed")), int(st.get("bytes") or 0)
        b += bb
        if have:
            n += 1
            names.append(st["label"] if st and st.get("label") else key)
    return {
        "key": "cc", "managed": False, "installed": n > 0,
        "status": "установлено" if n else "локальные модели не скачаны",
        "bytes": b, "note": ("локальные: " + ", ".join(names)) if names else "Claude Code в Windows · LAI — по желанию",
    }


def gm_status() -> dict:
    from . import gm
    from . import setup
    d = Path(getattr(gm, "GIGA_ROOT", HOME / "GigaAM"))
    some = d.is_dir() and any(d.iterdir())
    have = some and setup.gm_complete()
    err = ((setup.JOBS.get("gm") or {}).get("error") or "") if not have else ""
    return {
        "key": "gm", "managed": False, "installed": have,
        "status": "установлено" if have else ("установка не закончена" + (": " + err if err else "") if some else "не установлено"),
        "bytes": dir_size(d) if have else 0,
        "note": str(d).replace(str(HOME), "~") if have else "движок GigaAM ставится отдельно",
    }


def models_public() -> dict:
    return {
        "vc": vc_status(),
        "img": _safe_status(img_status, "img"),
        "cc": _safe_status(cc_status, "cc"),
        "gm": _safe_status(gm_status, "gm"),
    }


def public() -> dict:
    return {"ok": True, **load(), "models": models_public()}


def _uv() -> str:
    for p in (os.environ.get("UV"), str(BIN / exe("uv")), "/opt/homebrew/bin/uv", "/usr/local/bin/uv", shutil.which("uv")):
        if p and Path(p).is_file() and os.access(p, os.X_OK):
            return str(p)
    # No uv yet (a fresh Windows PC, VC turned on from the gear): fetch it the way the setup wizard does.
    from . import setup
    _set_job(msg="качаю установщик пакетов (uv)")
    setup._install("uv", {"pct": 0, "msg": ""})
    p = BIN / exe("uv")
    if p.is_file():
        return str(p)
    raise RuntimeError("не найден uv — нужен для окружения VC")


def _run(cmd, msg, env=None, check=True):
    log("[prefs]", msg, "·", " ".join(str(c) for c in cmd[:6]))
    env2 = os.environ.copy()
    env2["PATH"] = SYS_PATH + os.pathsep + env2.get("PATH", "")
    if env:
        env2.update(env)
    r = subprocess.run(cmd, cwd=str(ROOT), env=env2, capture_output=True, text=True)
    if check and r.returncode != 0:
        err = (r.stderr or r.stdout or "").strip().splitlines()
        raise RuntimeError(err[-1] if err else f"команда не удалась ({r.returncode})")
    return r


def _curl(url: str, dest: Path, sha: str | None, pct_from: int, pct_to: int) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    if dest.is_file() and sha and _sha256(dest) == sha:
        _set_job(pct=pct_to)
        return
    cmd = ["curl", "-fL", "--retry", "3", "--retry-delay", "2", "-o", str(part), url]
    env = os.environ.copy()
    env["PATH"] = SYS_PATH + os.pathsep + env.get("PATH", "")
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    # curl's meter is on stderr; we only need the process to finish, then verify.
    _, err = p.communicate()
    if p.returncode != 0 or not part.is_file():
        part.unlink(missing_ok=True)
        tail = (err or "").strip().splitlines()
        raise RuntimeError(tail[-1] if tail else f"не скачалось: {url}")
    if sha and _sha256(part) != sha:
        part.unlink(missing_ok=True)
        raise RuntimeError("контрольная сумма весов Inworld не совпала — файл не записываю")
    part.replace(dest)
    _set_job(pct=pct_to)


def _fake_install() -> None:
    _set_job(state="running", pct=15, msg="окружение (тест)", error=None)
    time.sleep(0.15)
    venv = vc_venv() / "bin"
    venv.mkdir(parents=True, exist_ok=True)
    py = venv / "python"
    py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    py.chmod(py.stat().st_mode | stat.S_IEXEC)
    _set_job(pct=55, msg="веса (тест)")
    time.sleep(0.15)
    models = vc_models()
    (models / "DeepFilterNet3").mkdir(parents=True, exist_ok=True)
    (models / "DeepFilterNet3" / "config.ini").write_text("[df]\n", encoding="utf-8")
    iso = models / ISO_NAME
    iso.mkdir(parents=True, exist_ok=True)
    (iso / f"{ISO_NAME}.safetensors").write_bytes(b"fake-weights")
    (iso / "LICENSE").write_text("Apache-2.0\n", encoding="utf-8")
    (models / ".fake-ok").write_text("1\n", encoding="utf-8")
    _set_job(pct=100, msg="готово", state="done")


def _win_msvc(uv: str, venv: Path) -> None:
    """Windows (2026-12-07): torch's c10.dll needs the MSVC runtime, missing on a fresh PC (WinError 126 at «проверка»).
    The msvc-runtime wheel puts the DLLs into the venv; torch\\lib is on torch's own DLL path, so a copy there is enough
    — no admin rights, no vc_redist installer."""
    from . import setup
    _set_job(msg="библиотеки Visual C++")
    setup.win_msvc(uv, venv_py(venv))


def _real_install() -> None:
    _set_job(state="running", pct=4, msg="окружение Python 3.11", error=None)
    uv = _uv()
    venv = vc_venv()
    if not venv_py(venv).exists():
        _run([uv, "venv", "--python", "3.11", str(venv)], "uv venv")
    _set_job(pct=12, msg="пакеты (torch, DeepFilterNet, Inworld)")
    _run([uv, "pip", "install", "--python", str(venv_py(venv)), *VC_WHEELS], "uv pip")
    if IS_WIN:
        _win_msvc(uv, venv)
    _set_job(pct=48, msg="DeepFilterNet3")
    models = vc_models()
    models.mkdir(parents=True, exist_ok=True)
    dfn = models / "DeepFilterNet3"
    if not (dfn / "config.ini").is_file():
        tmp = models / ".dfn3-tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir()
        z = tmp / "d.zip"
        _curl(DFN3_ZIP, z, sha=None, pct_from=48, pct_to=54)
        with zipfile.ZipFile(z) as zf:              # no `unzip` on Windows
            zf.extractall(tmp)
        src = tmp / "DeepFilterNet3"
        if not src.is_dir():
            raise RuntimeError("в архиве DeepFilterNet3 нет папки модели")
        shutil.rmtree(dfn, ignore_errors=True)
        src.rename(dfn)
        shutil.rmtree(tmp, ignore_errors=True)
    _set_job(pct=58, msg="Inworld Voice Isolator (256 МБ)")
    iso = models / ISO_NAME
    iso.mkdir(parents=True, exist_ok=True)
    weights = iso / f"{ISO_NAME}.safetensors"
    _curl(f"{ISO_HF}/denoiser.safetensors", weights, ISO_SHA256, 58, 90)
    if not (iso / "LICENSE").is_file():
        _curl(f"{ISO_HF}/LICENSE", iso / "LICENSE", sha=None, pct_from=90, pct_to=92)
    if not (iso / "NOTICE").is_file():
        _curl(f"{ISO_HF}/NOTICE", iso / "NOTICE", sha=None, pct_from=92, pct_to=94)
    _set_job(pct=96, msg="проверка")
    py = venv_py(venv)
    r = _run([str(py), "-c",
              "import sys; sys.path.insert(0, 'app'); import vc_engine; vc_engine._torchaudio_shim();\n"
              "import df, soxr, pedalboard, torch\n"
              "from inworld.voice_isolation import isolator\n"
              "print('VC ok · torch', torch.__version__, '· mps', torch.backends.mps.is_available(), "
              "'· Inworld device:', isolator.default_device())"],
             "verify", check=False)
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()
        raise RuntimeError(tail[-1] if tail else "проверка окружения VC не прошла")
    if not vc_installed():
        raise RuntimeError("после установки проверка файлов не прошла")
    _set_job(pct=100, msg="готово", state="done")


def _install_thread() -> None:
    try:
        if os.environ.get("VG_VC_INSTALL") == "fake":
            _fake_install()
        else:
            _real_install()
        log("[prefs] VC models installed")
    except Exception as exc:  # noqa: BLE001
        log("[prefs] VC install failed:", exc)
        from .setup import net_error
        _set_job(state="error", error=net_error(str(exc)), msg="ошибка")


def start_install(mode: str = "vc") -> dict:
    if mode != "vc":
        raise ValueError("загрузка моделей из настроек пока только для VC")
    global _job_thread
    with _job_lock:
        if _job.get("state") == "running" and _job_thread and _job_thread.is_alive():
            return dict(_job)
        _job.update(mode="vc", state="running", pct=0, msg="начинаю…", error=None)
    _job_thread = threading.Thread(target=_install_thread, name="vg-vc-install", daemon=True)
    _job_thread.start()
    return _job_pub()


def uninstall(mode: str = "vc") -> dict:
    if mode != "vc":
        raise ValueError("из настроек можно удалить только модели VC — остальные не трогаю")
    with _job_lock:
        if _job.get("state") == "running":
            raise RuntimeError("сейчас идёт загрузка — дождись окончания или перезапусти VG")
    try:
        from . import vc
        if hasattr(vc, "stop_worker"):
            vc.stop_worker()
    except Exception as exc:  # noqa: BLE001
        log("[prefs] stop vc worker:", exc)
    freed = 0
    for p in [vc_venv(), vc_models(), *vc_cache_dirs()]:
        if not p.exists():
            continue
        freed += dir_size(p)
        try:
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p, ignore_errors=True)
            else:
                p.unlink(missing_ok=True)
        except OSError as exc:
            log("[prefs] rm", p, exc)
    _set_job(mode="vc", state="idle", pct=0, msg="", error=None)
    log("[prefs] VC models removed, freed", freed)
    st = vc_status()
    st["freed"] = freed
    return st


def install_cli() -> int:
    """~/VG/install_vc.sh entry: run the real (or VG_VC_INSTALL=fake) installer in the foreground."""
    start_install("vc")
    while True:
        time.sleep(0.2)
        j = _job_pub()
        if j["state"] == "running":
            print(f"{j['pct']}% {j['msg']}", flush=True)
            continue
        if j["state"] == "done":
            print("VC ok", flush=True)
            return 0
        print("ошибка:", j.get("error") or j.get("msg") or "не вышло", flush=True)
        return 1


def uninstall_cli() -> int:
    try:
        st = uninstall("vc")
        print("удалено, освободилось", st.get("freed") or 0, "байт", flush=True)
        return 0
    except Exception as exc:  # noqa: BLE001
        print("ошибка:", exc, flush=True)
        return 1


# ------------------------------------------------------------------------------------------------ routes
@bp.get("/api/prefs")
def api_get():
    return jsonify(public())


@bp.post("/api/prefs")
def api_set():
    b = request.get_json(silent=True) or {}
    if "zoom" in b:
        save_zoom(b["zoom"])
    if "accent" in b:
        try:
            save_accent(b["accent"])
        except ValueError as exc:
            return jsonify({**public(), "ok": False, "error": str(exc)}), 400
    if "modes" in b:
        try:
            save(b["modes"])
        except ValueError as exc:
            return jsonify({**public(), "ok": False, "error": str(exc)}), 400
    if "order" in b:
        try:
            save_order(b["order"])
        except ValueError as exc:
            return jsonify({**public(), "ok": False, "error": str(exc)}), 400
    if "engines" in b:
        try:
            save_engines(b["engines"])
        except ValueError as exc:
            return jsonify({**public(), "ok": False, "error": str(exc)}), 400
    data = public()
    data["vc_needs_models"] = bool(data["modes"].get("vc") and not data["models"]["vc"]["installed"])
    return jsonify(data)


# UI state the page keeps in localStorage (board theme, browser tabs, split…). pywebview's private mode wipes
# localStorage every start and the page's port changes too — so it lives here, on disk (persist.js mirrors it).
UI_F = SUP / "ui_state.json"
_ui_lock = threading.Lock()


@bp.get("/api/ui-state")
def api_ui_get():
    return jsonify(read_json(UI_F, {}) or {})


@bp.post("/api/ui-state")
def api_ui_set():
    b = request.get_json(silent=True) or {}
    if not isinstance(b, dict):
        return jsonify(ok=False), 400
    with _ui_lock:
        cur = read_json(UI_F, {}) or {}
        for k, v in list(b.items())[:500]:
            k = str(k)[:120]
            if v is None:
                cur.pop(k, None)
            elif isinstance(v, str) and len(v) <= 200_000:
                cur[k] = v
        UI_F.parent.mkdir(parents=True, exist_ok=True)
        write_json(UI_F, cur)
    return jsonify(ok=True)


@bp.post("/api/prefs/models/<mode>/install")
def api_install(mode):
    try:
        start_install(mode)
    except ValueError as exc:
        return jsonify({**public(), "ok": False, "error": str(exc)}), 400
    return jsonify(public())


@bp.post("/api/prefs/models/<mode>/uninstall")
def api_uninstall(mode):
    try:
        uninstall(mode)
    except ValueError as exc:
        return jsonify({**public(), "ok": False, "error": str(exc)}), 400
    except RuntimeError as exc:
        return jsonify({**public(), "ok": False, "error": str(exc)}), 409
    return jsonify(public())
