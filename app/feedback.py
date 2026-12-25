"""«Сообщить об ошибке» — the round button in the top right corner (Dima, 2026-12-25).

A person writes what went wrong (or an idea), drops photos / videos, and VG adds what is needed to understand it: the VG
version, the computer (model, chip, memory, system) and the end of VG's own log with names, addresses and keys cut out.
The report goes to Dima's server (server/hub/feedback.py). No connection — it waits in SUP/feedback/ and leaves by itself.
Only for people Dima gave a code to (app/hub.py) and Dima himself: the server's address comes with the code and is never in
VG's own code. Everyone else has no button.
"""
from __future__ import annotations

import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from flask import Blueprint, jsonify, request

from .common import HOME, IS_WIN, LOG, SUP, log, read_json, write_json

bp = Blueprint("feedback", __name__)
DIR = SUP / "feedback"
NAME_F = DIR / "name.json"
MB = 1 << 20
MAX_FILE, MAX_ALL, MAX_FILES = 500 * MB, 1024 * MB, 10
RETRY = 600
KEEP = 14 * 86400
_kick = threading.Event()
_started = False
_lock = threading.Lock()


# ------------------------------------------------------------------ what goes along
def scrub(s: str) -> str:
    """The log without the person in it: home folder, user name, mail, keys, link parameters."""
    home = str(HOME)
    for h in {home, home.replace("\\", "/"), home.replace("\\", "\\\\")}:
        s = s.replace(h, "~")
    s = re.sub(r"(/Users/|[\\/]+Users[\\/]+)[^\\/\s\"']+", r"\1…", s)
    s = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "…@…", s)
    s = re.sub(r"(?i)\b(bearer|token|api[_-]?key|password|passwd|secret|cookie|authorization|x-token)\b(\"?\s*[:=]\s*\"?|\s+)[^\s\"',;]+", r"\1 …", s)
    s = re.sub(r"\b(sk|ghp|gho|hf|xai|AIza)[-_A-Za-z0-9]{16,}", "…", s)
    s = re.sub(r"\b\d{6,}:[\w-]{30,}", "…", s)
    s = re.sub(r"(https?://[^\s?\"'#]+)[?#][^\s\"']*", r"\1?…", s)
    s = re.sub(r"\b[\w+/=-]{48,}\b", "…", s)
    user = HOME.name
    return re.sub(rf"(?<![\w]){re.escape(user)}(?![\w])", "…", s) if len(user) > 2 else s


def log_tail(n: int = 60000) -> str:
    try:
        with open(LOG, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - n))
            t = f.read().decode("utf-8", "replace")
    except OSError:
        return ""
    return scrub("\n".join(t.split("\n")[1:]) if len(t) >= n else t)


def _out(*cmd: str) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=12, encoding="utf-8", errors="replace",
                              creationflags=0x08000000 if IS_WIN else 0).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def env(extra: dict | None = None) -> dict:
    """The computer, enough to tell «their machine» from «our bug»."""
    from . import prefs, update
    e = {"vg": update.version(), "shell": update.app_version(), "system": platform.system(), "python": platform.python_version()}
    if IS_WIN:
        q = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; $o=Get-CimInstance Win32_OperatingSystem; $c=Get-CimInstance Win32_Processor|select -First 1;"
             "$s=Get-CimInstance Win32_ComputerSystem; @{os=$o.Caption+' '+$o.Version; cpu=$c.Name; cores=$c.NumberOfLogicalProcessors;"
             "ram_gb=[math]::Round($s.TotalPhysicalMemory/1GB); ram_free_gb=[math]::Round($o.FreePhysicalMemory/1MB,1);"
             "model=$s.Manufacturer+' '+$s.Model; gpu=@(Get-CimInstance Win32_VideoController|%{$_.Name+' '+$_.DriverVersion})}|ConvertTo-Json -Compress")
        try:
            e.update(json.loads(_out("powershell", "-NoProfile", "-Command", q)))
        except ValueError:
            e["os"] = platform.platform()
    else:
        e.update(os="macOS " + platform.mac_ver()[0], model=_out("/usr/sbin/sysctl", "-n", "hw.model"),
                 cpu=_out("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"), cores=os.cpu_count(), arch=platform.machine())
        try:
            e["ram_gb"] = round(int(_out("/usr/sbin/sysctl", "-n", "hw.memsize")) / (1 << 30))
        except ValueError:
            pass
        m = re.search(r"free percentage: (\d+)%", _out("/usr/bin/memory_pressure", "-Q"))
        if m:
            e["ram_free_pct"] = int(m.group(1))
    try:
        e["disk_free_gb"] = round(shutil.disk_usage(HOME).free / (1 << 30))
    except OSError:
        pass
    try:
        p = prefs.load()
        e["modes"] = [k for k, v in (p.get("modes") or {}).items() if v]
        e["zoom"] = p.get("zoom")
    except Exception:  # noqa: BLE001
        pass
    for k in ("mode", "window", "screen"):
        if (extra or {}).get(k):
            e[k] = str(extra[k])[:60]
    return e


# ------------------------------------------------------------------ outbox
def _box() -> list[Path]:
    return sorted((d for d in DIR.iterdir() if (d / "report.json").exists()), key=lambda d: d.stat().st_mtime) if DIR.exists() else []


def save(kind: str, text: str, files: list[str], name: str = "", with_log: bool = True, extra: dict | None = None) -> str:
    text = (text or "").strip()
    ps = [Path(os.path.expanduser(str(f))) for f in files or []]
    if not text and not ps:
        raise ValueError("Напиши пару слов, что случилось")
    if len(ps) > MAX_FILES:
        raise ValueError(f"Не больше {MAX_FILES} файлов за раз")
    for p in ps:
        if not p.is_file():
            raise ValueError(f"Файл не найден: {p.name}")
        if p.stat().st_size > MAX_FILE:
            raise ValueError(f"{p.name} больше 500 МБ")
    if sum(p.stat().st_size for p in ps) > MAX_ALL:
        raise ValueError("Все файлы вместе больше 1 ГБ")
    rid = secrets.token_hex(8)
    d = DIR / f".new_{rid}"
    d.mkdir(parents=True)
    try:
        fl = []
        for i, p in enumerate(ps):                  # copies: the person may move or delete the original before it is sent
            shutil.copyfile(p, d / str(i))
            fl.append({"name": p.name, "size": (d / str(i)).stat().st_size})
        name = (name or "").strip()[:60]
        write_json(NAME_F, {"name": name})
        write_json(d / "report.json", {"id": rid, "key": secrets.token_urlsafe(24), "kind": "idea" if kind == "idea" else "bug",
                                       "text": text[:20000], "name": name, "env": env(extra), "log": log_tail() if with_log else "", "files": fl})
        d.rename(DIR / rid)
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        raise
    return rid


def door() -> tuple[str, dict] | None:
    """(server, who I am) — by this device's own code, or the owner over Tailscale; None = not connected."""
    from . import hub, pc_remote
    c = hub.cfg()
    if c:
        return c["url"], {"Authorization": "Bearer " + c["token"]}
    base = hub.owner_base()
    return (base, {"x-token": pc_remote.token()}) if base else None


def _req(method: str, path: str, data=None, headers: dict | None = None, timeout: float = 30) -> dict:
    d = door()
    if not d:
        raise OSError("not connected")
    r = urllib.request.Request(d[0] + path, data=data, method=method, headers={**(headers or {}), **d[1]})
    with urllib.request.urlopen(r, timeout=timeout) as a:
        return json.loads(a.read().decode("utf-8") or "{}")


def send(d: Path) -> bool:
    """One report. True = it arrived (or the server will never take it); False = try later."""
    b = read_json(d / "report.json", None)
    if not b:
        shutil.rmtree(d, ignore_errors=True)
        return True
    h = {"x-key": b["key"]}
    try:
        got = _req("POST", "/hub/feedback", json.dumps(b, ensure_ascii=False).encode("utf-8"), {"Content-Type": "application/json"})
        if not got.get("done"):
            for i, f in enumerate(b["files"]):
                if i in (got.get("have") or []):
                    continue
                with open(d / str(i), "rb") as fh:
                    _req("PUT", f"/hub/feedback/{b['id']}/{i}", fh, {**h, "Content-Type": "application/octet-stream",
                                                                    "Content-Length": str(f["size"])}, timeout=3600)
            _req("POST", f"/hub/feedback/{b['id']}/done", b"", h)
    except urllib.error.HTTPError as e:
        log("[feedback] server:", e.code)
        if e.code in (400, 413):
            shutil.rmtree(d, ignore_errors=True)
            return True
        return False
    except (OSError, ValueError) as e:
        log("[feedback] not sent:", type(e).__name__)
        return False
    shutil.rmtree(d, ignore_errors=True)
    log("[feedback] sent", b["id"])
    return True


def flush() -> int:
    """Send everything that waits; how many are still here."""
    with _lock:
        for d in _box():
            if time.time() - d.stat().st_mtime > KEEP:
                shutil.rmtree(d, ignore_errors=True)
                continue
            if not send(d):
                break
        return len(_box())


def start() -> None:
    global _started
    if _started:
        return
    _started = True

    def loop():
        time.sleep(20)
        while True:
            _kick.clear()
            left = 0
            try:
                left = flush()
            except Exception as e:  # noqa: BLE001
                log("[feedback]", e)
            _kick.wait(RETRY if left else None)
    threading.Thread(target=loop, daemon=True, name="feedback").start()


# ------------------------------------------------------------------ routes
@bp.get("/api/feedback")
def api_state():
    return jsonify(ok=True, on=door() is not None, name=(read_json(NAME_F, {}) or {}).get("name") or "", waiting=len(_box()))


@bp.post("/api/feedback")
def api_send():
    b = request.get_json(silent=True) or {}
    if not door():
        return jsonify(ok=False, error="Сначала подключись к серверу по коду"), 403
    try:
        rid = save(b.get("kind") or "bug", b.get("text") or "", b.get("files") or [], b.get("name") or "", b.get("log") is not False,
                   b.get("env") if isinstance(b.get("env"), dict) else None)
    except ValueError as e:
        return jsonify(ok=False, error=str(e))
    except OSError as e:
        log("[feedback] save:", e)
        return jsonify(ok=False, error="Не получилось сохранить: проверь место на диске")
    small = sum(f.stat().st_size for f in (DIR / rid).iterdir()) < 8 * MB
    if small:                                       # quick ones: say at once whether it arrived
        t = threading.Thread(target=flush, daemon=True)
        t.start()
        t.join(12)
    sent = not (DIR / rid).exists()
    if not sent:
        _kick.set()
    return jsonify(ok=True, sent=sent, sending=not small)
