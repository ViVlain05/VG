"""VG updates (Dima, 2026-12-06): «Основное → Обновления» in the settings.

A release is one signed file, VG-<version>.vgupdate (zip):
  update.json   {"version", "notes", "remove": [paths], "pip": [requirements]}
  update.sig    Ed25519 over sha256(payload.zip) + b"|" + version, made with Dima's release key
  payload.zip   VG's code (app/, cline/, ... — what `git archive` gives), never user data
Feed: GitHub Releases of FEED_REPO -> latest.json {"version", "notes", "url", "sha256"}.
The same file can also be dropped into VG / picked in the settings (no network needed).
User data lives in ~/Library/Application Support/VG and is never touched; the code being replaced is kept in
SUP/update/backup-<old version> for a rollback. Dima's own copy (a git checkout) only checks, never installs.

Windows (VG.exe, 2026-12-06): the same package. The exe runs the code from %APPDATA%\\VG\\code (launcher/boot.py), so
an update only rewrites that folder — the exe itself is never touched (it is locked while running). Python packages ride
inside the exe: an update that needs newer ones says so with "app_min" (the bundled app version, VG_APP_VERSION from
boot.py) and is refused with «download the new VG» instead of half-working. Restart = a new VG.exe that first waits for
this process to end (boot.py --vg-wait-pid). VG_UPDATE_URL overrides the feed (testing; the signature is still checked)."""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from flask import Blueprint, jsonify, request

from . import ed25519
from .common import ROOT, SUP, log, read_json, write_json

bp = Blueprint("update", __name__)

PUBKEY = bytes.fromhex("7d90798d203dd867af35c30fa7c9be81ec50c99256d0d59d81efa1f7f4d805f3")        # Dima's release key (public half); the private one stays on his Mac
FEED_REPO = "ViVlain05/VG"                  # "owner/repo" on GitHub: its Releases carry latest.json + VG-x.y.z.vgupdate
BUNDLE_ID = "ru.hivi.vg"
DIR = SUP / "update"
STATE_F = DIR / "state.json"
CODE_DIRS = ("app", "cline", "qwenchat", "vm-client", "engines", "helpers", "launcher", "bundle", "docs", "tests")
CHECK_EVERY = 6 * 3600
ST: dict = {"state": "", "msg": "", "pct": 0}   # "" | checking | downloading | installing | restarting | error


def version() -> str:
    try:
        return (ROOT / "VERSION").read_text().strip()
    except OSError:
        return "0"


def _vt(v: str) -> tuple:
    return tuple(int(x) if x.isdigit() else 0 for x in str(v).split("."))


def newer(a: str, b: str) -> bool:
    return _vt(a) > _vt(b)


def dev_copy() -> bool:
    return (ROOT / ".git").exists()


def feed_url() -> str:
    over = os.environ.get("VG_UPDATE_URL", "").strip()
    if over:
        return over
    return f"https://github.com/{FEED_REPO}/releases/latest/download/latest.json" if FEED_REPO else ""


def app_version() -> str:
    """Version of the installed app shell (VG.exe / VG.app) — set by launcher/boot.py; "" when run from source."""
    return os.environ.get("VG_APP_VERSION", "").strip()


def state() -> dict:
    s = read_json(STATE_F, {})
    latest = s.get("latest") or {}
    return {"version": version(), "latest": latest.get("version"), "notes": latest.get("notes", ""),
            "available": bool(latest) and newer(latest.get("version", "0"), version()),
            "checked": s.get("checked"), "error": s.get("error", ""), "feed": bool(feed_url()), "dev": dev_copy(),
            "busy": busy_reason(), "auto": auto_on(), "soon": soon(), **ST}


def check() -> dict:
    if not feed_url():
        raise RuntimeError("сервер обновлений ещё не настроен")
    ST.update(state="checking", msg="")
    try:
        req = urllib.request.Request(feed_url(), headers={"User-Agent": "VG-updater"})
        with urllib.request.urlopen(req, timeout=15) as r:
            latest = json.loads(r.read().decode("utf-8"))
        DIR.mkdir(parents=True, exist_ok=True)
        write_json(STATE_F, {"latest": latest, "checked": time.time(), "error": ""})
        return state()
    except Exception as e:  # noqa: BLE001
        write_json(STATE_F, {**read_json(STATE_F, {}), "checked": time.time(), "error": _human(e)})
        raise RuntimeError(_human(e)) from e
    finally:
        ST.update(state="", msg="")


def _human(e: Exception) -> str:
    s = str(e)
    if "404" in s:
        return "обновлений пока нет"
    if "urlopen" in s or "timed out" in s or "Name or service" in s or "nodename" in s:
        return "нет связи с сервером обновлений"
    return s[:200]


def busy_reason() -> str:
    """Never swap code under a running job."""
    try:
        from . import jobs, vd
        if any(i["state"] in ("running", "waiting", "queued") and i.get("where") != "pc" for i in jobs.items()):
            return "идёт задача — обновлю, когда закончится"
        if vd.busy():
            return "идёт загрузка видео"
        from . import cc
        if any(c.get("status") == "running" and not c.get("app_busy") for c in cc.load()["chats"]):
            return "работает чат — обновлю, когда он закончит"
        from . import img
        if img.generating():
            return "идёт генерация картинки"
    except Exception:  # noqa: BLE001
        pass
    import importlib
    for name, why in (("tr", "идёт перевод"), ("vc", "идёт обработка голоса"), ("gm", "идёт расшифровка"), ("vs", "идёт перевод голоса"),
                      ("ve", "идёт монтаж"), ("disks", "идёт копирование файлов"),
                      ("disk_view", "идёт просмотр видео")):
        try:
            if importlib.import_module("." + name, __package__).busy():
                return why
        except Exception:  # noqa: BLE001
            continue
    return ""


AUTO_IDLE = 120          # an update waits until VG has been idle (no chats / jobs / downloads) this long
# Dima, 2026-12-25: a switch in the settings; whoever is working in VG hears about the restart five minutes before it,
# with nobody there it happens quietly.
NOTICE = 300.0           # the warning before a restart
PRESENT = 600.0          # touched VG within this long = somebody works here
TYPING = 20.0            # time is up in the middle of a word: wait for a pause
LATER = 3 * 3600.0       # «Позже»
_person: dict = {"t": 0.0, "typing": 0.0}
_plan: dict = {}         # {"at", "version"}: the restart the person was told about


def auto_on() -> bool:
    return bool((read_json(DIR / "settings.json", {}) or {}).get("auto", True))


def _set(**kv) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    write_json(DIR / "settings.json", {**(read_json(DIR / "settings.json", {}) or {}), **kv})


def soon() -> dict | None:
    """The announced restart: {in: seconds, version}."""
    return {"in": max(0, int(_plan["at"] - time.time())), "version": _plan["version"]} if _plan else None


def alive(active: bool, typing: bool = False) -> None:
    """The page: somebody touched VG just now / is typing."""
    now = time.time()
    if active:
        _person["t"] = now
    if typing:
        _person["typing"] = now


def _present(now: float) -> bool:
    if now - _person["t"] < PRESENT:
        return True
    if sys.platform != "darwin":
        return False
    try:                 # the browser and Telegram panes are native: their clicks never reach the page
        import AppKit
        import Quartz
        return bool(AppKit.NSApp and AppKit.NSApp.isActive()) and \
            Quartz.CGEventSourceSecondsSinceLastEventType(0, 0xFFFFFFFF) < PRESENT
    except Exception:  # noqa: BLE001
        return False


def _tell(version_: str) -> None:
    try:
        from . import ve_llm
        ve_llm.notify("vg-update", f"Через 5 минут VG перезапустится и обновится до {version_}", force=True)
    except Exception as e:  # noqa: BLE001
        log("[update] notice:", e)


def auto_step(now: float | None = None, idle: dict | None = None) -> str:
    """One tick of the auto-updater: check the feed every 6 h; when a newer signed version is there, install it
    as soon as nothing has been running for AUTO_IDLE seconds — quietly when nobody is at VG, else five minutes after a
    warning. Switched off in the settings: only the check. Returns what it did (for tests / the log)."""
    now = now or time.time()
    idle = idle if idle is not None else _idle
    if not feed_url() or dev_copy():
        return "off"
    if now - (read_json(STATE_F, {}).get("checked") or 0) > CHECK_EVERY - 60:
        try:
            check()
        except Exception:  # noqa: BLE001
            return "check failed"
    st = state()
    if not st["available"]:
        _plan.clear()
        return "latest"
    if not auto_on():
        _plan.clear()
        return "manual"
    failed = read_json(STATE_F, {}).get("failed") or {}
    if failed.get("version") == st["latest"] and now - (failed.get("t") or 0) < CHECK_EVERY:
        return "failed"                   # don't re-download a failing update every minute; the button still works
    if busy_reason() or ST.get("state") in ("checking", "downloading", "installing", "restarting"):
        idle["since"] = 0
        _plan.clear()                     # something started meanwhile: a new warning once it is over
        return "busy"
    idle["since"] = idle.get("since") or now
    if now - idle["since"] < AUTO_IDLE:
        return "waiting"
    if not _plan:
        if now < ((read_json(DIR / "settings.json", {}) or {}).get("later") or 0):
            return "later"
        if _present(now):
            _plan.update(at=now + NOTICE, version=st["latest"])
            _tell(st["latest"])
            return "warned"
    elif now < _plan["at"]:
        return "countdown"
    elif now - _person["typing"] < TYPING:
        return "typing"
    _plan.clear()
    ST.update(state="installing", msg="Обновляюсь…", pct=0)
    threading.Thread(target=_install, args=(_download,), name="vg-update", daemon=True).start()
    return "installing"


_idle: dict = {}


# ---------------------------------------------------------------- the package
def read_package(data: bytes) -> tuple[dict, bytes]:
    """-> (update.json, payload.zip bytes) or raises: the signature must be Dima's."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        meta = json.loads(z.read("update.json").decode("utf-8"))
        sig = z.read("update.sig")
        payload = z.read("payload.zip")
    except (zipfile.BadZipFile, KeyError, ValueError) as e:
        raise RuntimeError("это не файл обновления VG") from e
    msg = hashlib.sha256(payload).digest() + b"|" + str(meta.get("version", "")).encode()
    if not ed25519.verify(PUBKEY, msg, sig):
        raise RuntimeError("подпись не совпала — файл не от разработчика VG или повреждён")
    return meta, payload


def _safe(name: str) -> bool:
    p = Path(name)
    return bool(name) and not p.is_absolute() and ".." not in p.parts and p.parts[0] in CODE_DIRS + ("VERSION",)


def apply(meta: dict, payload: bytes) -> None:
    """Back up the code being replaced, write the new files, remove the listed ones, then extra pip packages."""
    if dev_copy():
        raise RuntimeError("это рабочая копия разработчика (git) — обновляется через git")
    new = str(meta.get("version", ""))
    if not newer(new, version()):
        raise RuntimeError(f"уже стоит {version()} — это обновление не новее ({new})")
    need, have = str(meta.get("app_min") or ""), app_version()
    if need and have and newer(need, have):
        raise RuntimeError(f"для {new} нужна новая версия самого VG ({need}+, сейчас {have}) — скачай и установи её")
    why = busy_reason()
    if why:
        raise RuntimeError(why)
    ST.update(state="installing", msg="Устанавливаю…", pct=0)
    z = zipfile.ZipFile(io.BytesIO(payload))
    names = [n for n in z.namelist() if not n.endswith("/")]
    bad = [n for n in names if not _safe(n)]
    if bad:
        raise RuntimeError(f"в обновлении лишний файл: {bad[0]}")
    backup = DIR / f"backup-{version()}"
    shutil.rmtree(backup, ignore_errors=True)
    for d in CODE_DIRS + ("VERSION",):
        src = ROOT / d
        if src.is_dir():
            shutil.copytree(src, backup / d, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "build"))
        elif src.is_file():
            backup.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, backup / d)
    try:
        for i, n in enumerate(names):
            dst = ROOT / n
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_name(dst.name + ".vgnew")
            with z.open(n) as f, open(tmp, "wb") as out:
                shutil.copyfileobj(f, out)
            mode = (z.getinfo(n).external_attr >> 16) & 0o777
            if mode:
                os.chmod(tmp, mode | 0o200)       # keep it writable (on Windows a read-only file blocks the next update)
            _replace(tmp, dst)
            ST["pct"] = int(90 * (i + 1) / max(1, len(names)))
        for n in meta.get("remove") or []:
            if _safe(n) and (ROOT / n).is_file():
                (ROOT / n).unlink()
        if meta.get("pip") and not getattr(sys, "frozen", False):    # VG.exe has no pip (packages ride in the exe)
            ST.update(msg="Ставлю пакеты…")
            subprocess.run([sys.executable, "-m", "pip", "install", "-q", *meta["pip"]], check=True,
                           capture_output=True, timeout=1800)
    except Exception:
        rollback(backup)
        raise
    try:              # the freshness stamp boot.py compares: an older VG.exe started later must not undo this update
        (ROOT / "BUILD").write_text(time.strftime("%Y%m%d%H%M") + "\n")
    except OSError:
        pass
    log(f"[update] {version()} installed (backup {backup.name})")
    write_json(STATE_F, {**read_json(STATE_F, {}), "installed": {"version": new, "t": time.time()}})
    ST.update(pct=100)


def rollback(backup: Path) -> None:
    for d in CODE_DIRS + ("VERSION",):
        src = backup / d
        if src.is_dir():
            shutil.copytree(src, ROOT / d, dirs_exist_ok=True)
        elif src.is_file():
            shutil.copy2(src, ROOT / d)
    log(f"[update] rolled back to {backup.name}")


def _replace(src: Path, dst: Path) -> None:
    """os.replace. Windows can't rename over a file someone has open (VG's own server streaming app/static/intro.mp4
    to the window, an antivirus peek): wait a moment, then overwrite it in place — Python / Flask open files with
    read+write sharing, so that works where the rename doesn't."""
    for i in range(5):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if sys.platform != "win32":
                raise
            time.sleep(0.2)
    shutil.copyfile(src, dst)
    os.unlink(src)


def relaunch_cmd() -> tuple[list, dict]:
    """Windows: how to start VG again. Frozen: sys.executable IS VG.exe (never run it as python); the new one waits for
    this process to end before it touches the code (boot.py --vg-wait-pid). PyInstaller must not hand our temp
    _MEI folder to the child (it is deleted when we exit) -> PYINSTALLER_RESET_ENVIRONMENT + drop its _PYI* vars."""
    env = {k: v for k, v in os.environ.items() if not (k.startswith("_PYI") or k.startswith("_MEIPASS"))}
    if getattr(sys, "frozen", False):
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        return [sys.executable, "--vg-wait-pid", str(os.getpid())], env
    return [sys.executable, str(ROOT / "app" / "main.py")], env


def _spawn_win(cmd: list, env: dict) -> None:
    flags = 0x08000000 | 0x00000200          # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    kw = dict(env=env, cwd=str(Path(cmd[0]).parent), close_fds=True,
              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        subprocess.Popen(cmd, creationflags=flags | 0x01000000, **kw)     # + CREATE_BREAKAWAY_FROM_JOB: outlive us
    except OSError:
        subprocess.Popen(cmd, creationflags=flags, **kw)                  # not allowed in this job -> plain child


def restart() -> None:
    """Open VG again once this process is gone, then close the window (main() shuts everything down)."""
    ST.update(state="restarting", msg="Перезапускаю VG…")
    try:
        from . import tray
        tray.remember_hidden()       # working in the background: come back the same way
    except Exception:  # noqa: BLE001
        pass
    if sys.platform == "win32":
        _spawn_win(*relaunch_cmd())
    else:
        # reopen THIS VG.app (by path; the bundle id may resolve to another copy), fallback to the bundle id
        app = mac_bundle()
        target = f"open -n {_sh(app)} || open -b {BUNDLE_ID}" if app else f"open -b {BUNDLE_ID}"
        subprocess.Popen(["/bin/sh", "-c", f"while kill -0 {os.getpid()} 2>/dev/null; do sleep 0.3; done; sleep 0.5; {target}"],
                         start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # the relauncher waits for this process to end: never let a stuck thread keep it alive (Dima, 2026-12-10:
    # «нажал Обновить — закрылось и не открылось»)
    t = threading.Timer(12, lambda: os._exit(0))
    t.daemon = True
    t.start()
    try:
        import webview
        for w in list(webview.windows):
            w.destroy()
    except Exception:  # noqa: BLE001
        os._exit(0)


def restarting() -> bool:
    return ST.get("state") == "restarting"


def mac_bundle() -> str:
    """/path/VG.app this process runs from ("" when run from source)."""
    for p in (Path(sys.executable).resolve(), Path(__file__).resolve()):
        for parent in p.parents:
            if parent.suffix == ".app":
                return str(parent)
    return ""


def _sh(s: str) -> str:
    return "'" + s.replace("'", "'\\''") + "'"


def _install(data_fn) -> None:
    try:
        meta, payload = read_package(data_fn())
        apply(meta, payload)
        threading.Timer(0.8, restart).start()
    except Exception as e:  # noqa: BLE001
        ST.update(state="error", msg=str(e)[:300], pct=0)
        log(f"[update] failed: {e}")
        s = read_json(STATE_F, {})
        if data_fn is _download and s.get("latest"):          # a feed update failed (a dropped file doesn't count)
            DIR.mkdir(parents=True, exist_ok=True)
            write_json(STATE_F, {**s, "failed": {"version": s["latest"].get("version"), "t": time.time()}})


def _download() -> bytes:
    latest = read_json(STATE_F, {}).get("latest") or {}
    if not latest.get("url"):
        raise RuntimeError("сначала проверь обновления")
    ST.update(state="downloading", msg="Скачиваю…", pct=0)
    req = urllib.request.Request(latest["url"], headers={"User-Agent": "VG-updater"})
    buf = io.BytesIO()
    with urllib.request.urlopen(req, timeout=60) as r:
        total = int(r.headers.get("Content-Length") or 0)
        while chunk := r.read(1 << 16):
            buf.write(chunk)
            if total:
                ST["pct"] = int(100 * buf.tell() / total)
    data = buf.getvalue()
    if latest.get("sha256") and hashlib.sha256(data).hexdigest() != latest["sha256"]:
        raise RuntimeError("файл скачался с ошибкой — попробуй ещё раз")
    return data


def start_auto() -> None:
    """Check at start and every 6 h; a new version installs by itself once VG is idle (Dima, 2026-12-06)."""
    def run():
        time.sleep(60)
        while True:
            try:
                auto_step()
            except Exception as e:  # noqa: BLE001
                log("[update] auto:", e)
            time.sleep(5 if _plan else 60)
    threading.Thread(target=run, name="vg-update-check", daemon=True).start()


# ---------------------------------------------------------------- api
@bp.get("/api/update")
def api_state():
    return jsonify(ok=True, **state())


@bp.post("/api/update/auto")
def api_auto():
    on = bool((request.get_json(silent=True) or {}).get("on"))
    _set(auto=on, later=0)
    if not on:
        _plan.clear()
    log("[update] auto", "on" if on else "off")
    return jsonify(ok=True, **state())


@bp.post("/api/update/later")
def api_later():
    _plan.clear()
    _set(later=time.time() + LATER)
    return jsonify(ok=True, soon=None)


@bp.post("/api/update/alive")
def api_alive():
    """Every few seconds from the page: is somebody here; the answer says whether a restart is coming."""
    b = request.get_json(silent=True) or {}
    alive(bool(b.get("active")), bool(b.get("typing")))
    return jsonify(ok=True, soon=soon(), state=ST.get("state") or "")


@bp.post("/api/update/check")
def api_check():
    try:
        return jsonify(ok=True, **check())
    except Exception as e:  # noqa: BLE001
        return jsonify({**state(), "ok": False, "error": str(e)})


@bp.post("/api/update/install")
def api_install():
    """From the feed (body {}) or from a dropped / picked file (body {"path": ...})."""
    if ST["state"] in ("checking", "downloading", "installing", "restarting"):
        return jsonify(ok=True, **state())
    _plan.clear()
    path = (request.get_json(silent=True) or {}).get("path")
    if path:
        p = Path(path).expanduser()
        if not p.is_file():
            return jsonify({**state(), "ok": False, "error": "файл не найден"}), 404
        if sys.platform == "win32" and p.suffix.lower() == ".exe":
            # a new VG-x.y.z.exe picked as the update (2026-12-07): start it once we are gone — its boot.py refreshes
            # the code in %APPDATA%\VG when its build is newer; data and models stay
            ST.update(state="restarting", msg="Запускаю новую версию…")
            env = relaunch_cmd()[1]
            env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
            _spawn_win([str(p), "--vg-wait-pid", str(os.getpid())], env)

            def bye():
                try:
                    import webview
                    for w in list(webview.windows):
                        w.destroy()
                except Exception:  # noqa: BLE001
                    os._exit(0)
            threading.Timer(0.6, bye).start()
            return jsonify(ok=True, **state())
        fn = p.read_bytes
    else:
        fn = _download
    ST.update(state="installing", msg="Проверяю файл…", pct=0)
    threading.Thread(target=_install, args=(fn,), name="vg-update", daemon=True).start()
    return jsonify(ok=True, **state())
