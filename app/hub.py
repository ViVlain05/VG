"""VG device hub, client side (Dima, 2026-12-06). The server (C:\\VGWorker\\hub\\hub.py on the PC) lets other devices use
Claude Code there by a one-time code. Two roles:

  owner  — this VG reaches the PC over Tailscale with the worker token (pc_remote): makes codes, lists / revokes
           devices, sees each one's storage and weekly share.
  guest  — this VG was paired by a code: ~/.config/vg/hub.json {url, token, device, name}. Claude Code chats then run on
           the server inside this device's own folder (its projects only, 10 GB, 10 % of the weekly plan limit).

Files go up compressed when that helps (text, code, documents, raw audio: gzip, lossless); already-compressed media
(mp4, mov, jpg, mp3, zip…) are sent as is — squeezing them again only costs time."""
from __future__ import annotations

import base64
import gzip
import json
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from flask import Blueprint, jsonify, request

from .common import HOME, log, read_json, write_json

bp = Blueprint("hub", __name__)
CFG = HOME / ".config" / "vg" / "hub.json"
PORT = 8792
PACKED = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".mxf", ".jpg", ".jpeg", ".png", ".webp", ".heic", ".gif",
          ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".zip", ".7z", ".rar", ".gz", ".xz", ".zst", ".pdf", ".docx",
          ".xlsx", ".pptx", ".braw", ".r3d"}
_cache: dict = {}


class HubError(RuntimeError):
    pass


# ------------------------------------------------------------------ plumbing
def _req(url: str, method: str = "GET", body=None, headers: dict | None = None, timeout: float = 30):
    h = dict(headers or {})
    data = None
    if body is not None and not isinstance(body, (bytes, bytearray)) and not hasattr(body, "read"):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        h.setdefault("Content-Type", "application/json")
    else:
        data = body
    r = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        return urllib.request.urlopen(r, timeout=timeout)
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("detail")
        except Exception:  # noqa: BLE001
            msg = None
        raise HubError(msg or f"сервер ответил {e.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        log("[hub] no connection:", url, e)
        raise HubError("нет связи с сервером") from e


def _json(resp) -> dict:
    with resp:
        return json.loads(resp.read().decode("utf-8") or "{}")


# ------------------------------------------------------------------ owner
def owner_base() -> str | None:
    from . import pc_remote
    if not pc_remote.configured():
        return None
    h = pc_remote.host().rstrip("/")
    return h.rsplit(":", 1)[0] + f":{PORT}" if h.count(":") >= 2 else h + f":{PORT}"


def _admin(path: str, method: str = "GET", body=None, timeout: float = 30) -> dict:
    from . import pc_remote
    base = owner_base()
    if not base:
        raise HubError("комп не настроен")
    return _json(_req(base + path, method, body, {"x-token": pc_remote.token()}, timeout))


def new_code(b: dict) -> dict:
    """What the person gets: {claude, budget_pct, drive_gb}."""
    return _admin("/hub/admin/code", "POST", {"claude": bool(b.get("claude")), **{k: b[k] for k in ("budget_pct", "drive_gb") if k in b}})


def devices() -> dict:
    return _admin("/hub/admin/devices", timeout=60)


def edit_device(did: str, b: dict) -> dict:
    return _admin(f"/hub/admin/device/{did}", "POST", b)


def owner() -> bool:
    """This VG is the owner's and reaches the server itself, not by a code."""
    from . import pc_remote, setup
    return bool(setup.owner() and pc_remote.configured())


# «Перезапустить Claude» (Dima, 2026-12-27): the server does it itself (server/hub/ccrestart.py). When the hub there does not
# answer either, it is started again over ssh first.
_re: dict = {"state": "idle", "step": "", "error": ""}
_relock = threading.Lock()
HUB_UP = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "pc", "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
          "-Command", "\"& C:\\VGWorker\\hubrestart.ps1; schtasks /Run /TN VGHub\""]


def _revive(force: bool) -> None:
    try:
        r = subprocess.run(HUB_UP, capture_output=True, stdin=subprocess.DEVNULL, timeout=90)
        if r.returncode == 255:
            raise HubError("Комп не в сети")
        for i in range(12):
            try:
                _admin("/hub/ping", timeout=5)
                break
            except HubError:
                if i == 11:
                    raise HubError("Сервер на компе не запустился") from None
                time.sleep(3)
        _admin("/hub/admin/restart", "POST", {"force": force})
        _re.update(state="idle", step="", error="")             # from here the server tells how it goes
    except Exception as e:  # noqa: BLE001
        log("[hub] revive:", e)
        _re.update(state="error", step="", error=str(e)[:200] if isinstance(e, HubError) else "Комп не отвечает")


def restart(force: bool) -> dict:
    with _relock:
        if _re["state"] == "running":
            return {"ok": True, **_re}
        try:
            r = _admin("/hub/admin/restart", "POST", {"force": force}, timeout=10)
            _re.update(state="idle", step="", error="")
            return r
        except HubError as e:
            if "нет связи" not in str(e):
                raise
        _re.update(state="running", step="Запускаю сервер на компе", error="")
    threading.Thread(target=_revive, args=(force,), daemon=True, name="hub-revive").start()
    return {"ok": True, **_re}


def restart_state() -> dict:
    return {"ok": True, **_re} if _re["state"] != "idle" else _admin("/hub/admin/restart", timeout=8)


# ------------------------------------------------------------------ guest
def cfg() -> dict:
    c = read_json(CFG, {}) or {}
    return c if c.get("url") and c.get("token") else {}


def connected() -> bool:
    return bool(cfg())


def claude_on() -> bool:
    """Connected AND allowed to use Claude Code there: that takes a code of its own (Dima, 2026-12-25)."""
    c = cfg()
    return bool(c) and c.get("claude", True)


def parse_pair(s: str) -> tuple[str, str]:
    """«K7P4QX@desktop.tail1234.ts.net» (or a full https link) -> (code, base url)."""
    s = (s or "").strip().replace(" ", "")
    if "@" not in s:
        raise HubError("В коде нет адреса сервера — скопируй его целиком (вида ABC123@….ts.net)")
    code, host = s.split("@", 1)
    host = host.strip("/")
    url = host if host.startswith(("http://", "https://")) else "https://" + host
    return code.upper().replace("-", ""), url


def pair(pair_str: str, name: str) -> dict:
    code, url = parse_pair(pair_str)
    old = cfg()
    old = old if old.get("url") == url else {}           # already connected there: the code adds Claude Code to this device
    name = (name or old.get("name") or "").strip()[:40]
    if not name:
        raise HubError("Назови устройство")
    j = _json(_req(url + "/hub/pair", "POST", {"code": code, "name": name},
                   {"Authorization": "Bearer " + old["token"]} if old else None))
    c = {"url": url, "token": j.get("token") or old["token"], "device": j["device"], "name": j["name"],
         "claude": j.get("claude", True), "since": old.get("since") or time.time()}
    CFG.parent.mkdir(parents=True, exist_ok=True)
    write_json(CFG, c)
    try:
        CFG.chmod(0o600)
    except OSError:
        pass
    _cache.clear()
    log("[hub] paired as", j["name"], "with", url)
    return c


def leave() -> None:
    CFG.unlink(missing_ok=True)
    _cache.clear()


def _g(path: str, method: str = "GET", body=None, headers: dict | None = None, timeout: float = 30):
    c = cfg()
    if not c:
        raise HubError("это устройство не подключено к серверу")
    return _req(c["url"] + path, method, body, {"Authorization": "Bearer " + c["token"], **(headers or {})}, timeout)


def me(max_age: float = 30) -> dict:
    """{name, storage {used, quota}, budget {spent, limit}, limits {five_hour, seven_day}} — cached; never raises."""
    v = _cache.get("me")
    if v and time.time() - v[0] < max_age:
        return v[1]
    try:
        d = _json(_g("/hub/me", timeout=20))
        d["online"] = True
        c = cfg()
        if c and "claude" in d and d["claude"] != c.get("claude", True):       # given or taken away by the owner
            write_json(CFG, {**c, "claude": d["claude"]})
    except HubError as e:
        d = {"online": False, "error": str(e), **((v or (0, {}))[1])}
        d["online"] = False
    _cache["me"] = (time.time(), d)
    return d


def me_cached() -> dict:
    v = _cache.get("me")
    if (not v or time.time() - v[0] > 30) and not _cache.get("busy") and connected():
        _cache["busy"] = True

        def go():
            try:
                me(0)
            finally:
                _cache["busy"] = False
        threading.Thread(target=go, daemon=True, name="hub-me").start()
    return (v or (0, {}))[1]


def models() -> list[dict]:
    """The Claude models the plan has now: [{id, name, ctx}] — from the server, as a guest or as its owner."""
    d = _json(_g("/hub/models", timeout=60)) if claude_on() else _admin("/hub/models", timeout=60)
    return d.get("models") or []


def projects() -> list[dict]:
    return _json(_g("/hub/projects")).get("projects") or []


def mkproj(name: str) -> str:
    return _json(_g("/hub/projects", "POST", {"name": name})).get("name") or name


def put(cid: str, p: Path, on_progress=None, timeout: float = 3600) -> dict:
    """One file into this device's inbox on the server; gzip on the fly when it's worth it (lossless)."""
    name = base64.urlsafe_b64encode(p.name.encode("utf-8")).decode().rstrip("=")
    size = p.stat().st_size
    pack = p.suffix.lower() not in PACKED and size > 4096
    raw = p.read_bytes()
    body = gzip.compress(raw, 6) if pack else raw
    if pack and len(body) > len(raw) * 0.95:          # didn't shrink: send as is
        body, pack = raw, False
    h = {"x-size": str(size), "Content-Type": "application/octet-stream"}
    if pack:
        h["Content-Encoding"] = "gzip"
    return _json(_g(f"/hub/file/{cid}/{name}", "PUT", body, h, timeout))


def turn(req: dict, timeout: float = 3600):
    """Yields claude stream-json events from the server."""
    resp = _g("/hub/turn", "POST", req, timeout=timeout)
    with resp:
        for raw in resp:
            try:
                yield json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue


def bridge_answer(cid: str, ans: dict) -> None:
    """The answer to a bridge call of the running turn (app/bridge.py)."""
    _json(_g(f"/hub/bridge/{cid}", "POST", ans, timeout=60))


def stop(cid: str) -> None:
    try:
        _json(_g(f"/hub/stop/{cid}", "POST", {}, timeout=10))
    except HubError:
        pass


def public() -> dict:
    c = cfg()
    if not c:
        return {"connected": False, "owner": owner()}
    m = me_cached()
    return {"connected": True, "claude": c.get("claude", True), "name": c["name"], "url": c["url"], "host": c["url"].split("//", 1)[-1],
            "online": m.get("online"), "storage": m.get("storage"), "budget": m.get("budget"), "five": m.get("five"),
            "limits": m.get("limits")}


# ------------------------------------------------------------------ routes
def _err(e: Exception, code: int = 400):
    return jsonify(ok=False, error=str(e)), code


@bp.post("/api/hub/code")
def api_code():
    try:
        return jsonify(ok=True, **new_code(request.get_json(silent=True) or {}))
    except HubError as e:
        return _err(e)


@bp.get("/api/hub/devices")
def api_devices():
    try:
        return jsonify(ok=True, **devices())
    except HubError as e:
        return _err(e)


@bp.post("/api/hub/device/<did>")
def api_device(did):
    try:
        return jsonify(ok=True, **edit_device(did, request.get_json(silent=True) or {}))
    except HubError as e:
        return _err(e)


@bp.post("/api/hub/pair")
def api_pair():
    b = request.get_json(silent=True) or {}
    try:
        c = pair(b.get("code") or "", b.get("name") or "")
        return jsonify(ok=True, name=c["name"], claude=c["claude"], hub=public())
    except HubError as e:
        return _err(e)


@bp.post("/api/hub/check")
def api_check():
    """Step 1 of pairing: is the code well-formed and the server reachable (before asking for the device name)."""
    try:
        _, url = parse_pair((request.get_json(silent=True) or {}).get("code") or "")
        _json(_req(url + "/hub/ping", timeout=15))
        return jsonify(ok=True, host=url.split("//", 1)[-1])
    except HubError as e:
        return _err(e)


@bp.get("/api/hub")
def api_state():
    return jsonify(ok=True, **public())


@bp.route("/api/hub/restart", methods=["GET", "POST"])
def api_restart():
    if not owner():
        return _err(HubError("Перезапускать Claude может только владелец сервера"), 403)
    try:
        if request.method == "GET":
            return jsonify(restart_state())
        return jsonify(restart(bool((request.get_json(silent=True) or {}).get("force"))))
    except HubError as e:
        return _err(e)


@bp.post("/api/hub/leave")
def api_leave():
    leave()
    return jsonify(ok=True, **public())
