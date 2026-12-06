"""HIV-13: IMG generation for code running in the Parallels Windows VM (Claude Code, scripts) — a small HTTP API on the Mac.

* Its own Flask app on its own socket, bound ONLY to the Parallels shared-network host address (10.211.55.x, the
  bridge interface the VM's net0 uses) — never 0.0.0.0, never the LAN, never localhost-visible UI routes.  Every request
  must also come from that subnet and carry `Authorization: Bearer <token>`.
* The token lives in ~/Library/Application Support/VG/img_vm_api.json (mode 600); VG's settings show / copy / regenerate it.
* The pipeline is img.py's (one heavy model, queue, low-memory logic, history): a job is `img.submit(source="vm")`; it is
  saved to ~/Pictures/VG IMG/<date>/ and listed in the IMG history marked «VM».  The API layer knows nothing of the UI.
* Safety for renders: a VM job is refused/failed ("busy_render") while Premiere / After Effects / Media Encoder / the VM
  are working hard; nothing is ever killed or unloaded because of an API call except the idle Local AI model, as in the UI.

Endpoints (JSON, UTF-8), base http://<host-ip>:<port>/v1 :
  GET  /status                      model, queue, memory, render, limits
  POST /jobs                        {prompt, refs:[{name,data}], aspect|size, n, seed, upsample, session, client} -> 202 {id}
  GET  /jobs/<id>                   status, step N/16, eta, results (+ error)
  GET  /jobs/<id>/images/<k>        the PNG
  POST /jobs/<id>/cancel
"""
from __future__ import annotations

import base64
import hmac
import ipaddress
import json
import re
import secrets
import subprocess
import threading
import time
import uuid
from pathlib import Path

from flask import Flask, Response, jsonify, request, send_file
from werkzeug.serving import make_server

from . import img
from .common import SUP, SYS_PATH, log, read_json, write_json

CONF = SUP / "img_vm_api.json"
DEFAULT_PORT = 47615
SUBNET = "10.211.55.0/24"                      # Parallels "Shared" network (the VM's net0); override: "subnet" in the config
MAX_REF_BYTES = 40_000_000
VERSION = 1
_lock = threading.RLock()
_srv: dict = {"server": None, "thread": None, "ip": None, "port": None, "error": None}
_mgr: threading.Thread | None = None
_stop = threading.Event()
_seen: dict = {"last": None, "last_ip": None}


# ------------------------------------------------------------------ config + token
def _new_token() -> str:
    return "vgimg_" + secrets.token_urlsafe(32)


def config() -> dict:
    with _lock:
        c = read_json(CONF, None)
        if not isinstance(c, dict) or not c.get("token"):
            c = {"enabled": True, "token": _new_token(), "port": DEFAULT_PORT, "subnet": SUBNET, "created": time.time()}
            _write(c)
        return c


def _write(c: dict) -> None:
    SUP.mkdir(parents=True, exist_ok=True)
    write_json(CONF, c)
    try:
        CONF.chmod(0o600)
    except OSError:
        pass


def regenerate() -> dict:
    with _lock:
        c = config()
        c.update(token=_new_token(), created=time.time())
        _write(c)
        log("[img-api] token regenerated")
        return c


def set_enabled(on: bool) -> dict:
    with _lock:
        c = config()
        c["enabled"] = bool(on)
        _write(c)
    _wake.set()
    return c


def token_ok(given: str) -> bool:
    return hmac.compare_digest(str(given or "").encode(), str(config()["token"]).encode())


# ------------------------------------------------------------------ where to listen
def _ifconfig() -> str:
    try:
        return subprocess.run(["ifconfig"], capture_output=True, text=True, timeout=5, env={"PATH": SYS_PATH}).stdout
    except Exception:  # noqa: BLE001
        return ""


def bind_ip(subnet: str | None = None, text: str | None = None) -> str | None:
    """The Mac's own address inside the Parallels shared subnet, taken from a bridge* interface (never en0 / a VPN)."""
    net = ipaddress.ip_network(subnet or config().get("subnet") or SUBNET, strict=False)
    cur = None
    for ln in (text if text is not None else _ifconfig()).splitlines():
        m = re.match(r"^(\S+?):\s+flags=", ln)
        if m:
            cur = m.group(1)
            continue
        m = re.match(r"^\s+inet (\d+\.\d+\.\d+\.\d+) ", ln)
        if m and cur and cur.startswith("bridge"):
            ip = ipaddress.ip_address(m.group(1))
            if ip in net and not ip.is_loopback:
                return str(ip)
    return None


def source_ok(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr)
        if ip.is_loopback:
            return bool(_srv.get("ip") and _srv["ip"].startswith("127."))   # only the test harness listens on loopback
        return ip in ipaddress.ip_network(config().get("subnet") or SUBNET, strict=False)
    except ValueError:
        return False


# ------------------------------------------------------------------ the app
def _err(code: str, msg: str, status: int, **extra):
    r = jsonify(ok=False, error=code, message=msg, **extra)
    r.status_code = status
    return r


def _job(gid: str):
    for x in img.load()["sessions"]:
        for g in x["items"]:
            if g["id"] == gid and g.get("source") == "vm":          # the VM only sees its own jobs
                return x, g
    return None, None


def _pub(g: dict) -> dict:
    st = g.get("status") or "queued"
    text = g.get("status_text") or ""
    out = {"id": g["id"], "status": st, "status_text": text, "phase": g.get("phase"), "step": g.get("step", 0),
           "steps": g.get("steps", img.STEPS), "image": (g.get("img_k") or 0) + 1, "n": g["n"], "eta_s": g.get("eta"),
           "seconds_per_step": g.get("s_per_step"), "prompt": g["prompt"], "seed": g["seed"],
           "width": g.get("width"), "height": g.get("height"), "preset": g.get("preset"), "low_memory": g.get("low_memory"),
           "queue_position": None, "created": g.get("created"), "results": []}
    if st == "queued":
        try:
            out["queue_position"] = img._queue.index(g["id"]) + 1 + (1 if img._current["gen"] else 0)
        except ValueError:
            pass
    if st == "error":
        code = re.match(r"^(busy_render)\b", text)
        out["error"] = code.group(1) if code else "failed"
        out["message"] = text
    if "Local AI" in text and st == "running":
        out["waiting_for"] = "local_ai"
    for k, r in enumerate(g.get("results") or []):
        rec = r.get("record") or {}
        p = Path(r["path"])
        out["results"].append({"index": k, "seed": r.get("seed"), "width": rec.get("width"), "height": rec.get("height"),
                               "generate_s": rec.get("generate_s"), "peak_memory_gb": rec.get("peak_memory_gb"),
                               "low_memory": rec.get("low_memory"), "upsampled": rec.get("upsampled"),
                               "prompt_used": rec.get("prompt"), "mac_path": str(p), "exists": p.is_file(),
                               "bytes": p.stat().st_size if p.is_file() else 0, "url": f"/v1/jobs/{g['id']}/images/{k}"})
    return out


def _save_refs(refs, gid: str) -> list[str]:
    if refs in (None, ""):
        return []
    if not isinstance(refs, list) or len(refs) > img.MAX_REFS:
        raise ValueError(f"refs: список до {img.MAX_REFS} картинок [{{name, data}}]")
    img.REFS.mkdir(parents=True, exist_ok=True)
    out = []
    for i, r in enumerate(refs):
        data = r.get("data") if isinstance(r, dict) else r
        m = re.match(r"^data:image/[\w.+-]+;base64,(.+)$", str(data or ""), re.S)
        try:
            raw = base64.b64decode(m.group(1) if m else str(data or ""), validate=False)
        except Exception as e:  # noqa: BLE001
            raise ValueError(f"refs[{i}]: не base64") from e
        if not raw or len(raw) > MAX_REF_BYTES:
            raise ValueError(f"refs[{i}]: пусто или больше {MAX_REF_BYTES // 1_000_000} МБ")
        ext = ("png" if raw[:8] == b"\x89PNG\r\n\x1a\n" else "jpg" if raw[:3] == b"\xff\xd8\xff"
               else "webp" if raw[8:12] == b"WEBP" else "gif" if raw[:4] == b"GIF8" else None)
        if not ext:
            raise ValueError(f"refs[{i}]: нужна картинка PNG / JPG / WebP / GIF")
        name = img._slug(Path(str((r.get("name") if isinstance(r, dict) else "") or "ref")).stem, 30)
        p = img.REFS / f"vm_{gid}_{i}_{name}.{ext}"
        p.write_bytes(raw)
        out.append(str(p))
    return out


def create_app() -> Flask:
    app = Flask("vg_img_api")
    app.config["MAX_CONTENT_LENGTH"] = 260_000_000

    @app.before_request
    def guard():
        if not source_ok(request.remote_addr or ""):
            return _err("forbidden", "Только из сети Parallels", 403)
        m = re.match(r"^Bearer\s+(\S+)$", request.headers.get("Authorization", ""))
        if not m or not token_ok(m.group(1)):
            time.sleep(0.4)                           # slows token guessing
            return _err("unauthorized", "Нужен заголовок Authorization: Bearer <токен из настроек VG>", 401)
        _seen.update(last=time.time(), last_ip=request.remote_addr)

    @app.get("/v1/status")
    def status():
        from . import local_llm
        srv = local_llm._srv
        lai = srv.get("proc") is not None and srv["proc"].poll() is None
        mem = img.memory_public()
        hit = img.render_busy()
        return jsonify(ok=True, version=VERSION, service="vg-img", model=img.MODEL["label"], installed=img.installed(),
                       upsampler=img.upsampler_installed(), steps=img.STEPS, worker=img.worker_public(),
                       busy=img.busy(), queue=len(img._queue), queue_limit=img.VM_QUEUE_MAX,
                       local_ai_loaded=bool(lai), local_ai_busy=bool(lai and srv.get("users")),
                       render=hit, memory={"avail_gb": mem["avail_gb"], "heavy": mem["heavy"], "low_memory": mem["low_memory"],
                                           "tight": mem["tight"]},
                       aspects=[{"key": k, "w": w, "h": h, "hint": hint} for k, _l, w, h, hint in img.PRESETS],
                       limits={"refs": img.MAX_REFS, "n": img.MAX_N, "min_side": img.SIZE_MIN, "max_side": img.SIZE_MAX,
                               "max_pixels": img.PIXELS_MAX, "ref_mb": MAX_REF_BYTES // 1_000_000})

    @app.post("/v1/jobs")
    def create():
        b = request.get_json(silent=True)
        if not isinstance(b, dict):
            return _err("bad_request", "Нужно тело JSON", 400)
        if not img.installed():
            return _err("not_installed", "Модель FLUX ещё не скачана", 409)
        hit = img.render_busy()
        if hit:
            return _err("busy_render", f"Сейчас идёт рендер ({hit['app']}, CPU {hit['cpu']}%) — повтори позже", 503,
                        retry_after=60, render=hit)
        gid_hint = uuid.uuid4().hex[:8]
        try:
            refs = _save_refs(b.get("refs"), gid_hint)
            size = b.get("size")
            aspect = b.get("aspect") or b.get("preset")
            if aspect and aspect != "ref" and aspect not in img.PRESET:
                raise ValueError("aspect: " + ", ".join(img.PRESET))
            if size and aspect:
                raise ValueError("укажи либо size, либо aspect")
            if b.get("n") is not None and not (1 <= int(b["n"]) <= img.MAX_N):
                raise ValueError(f"n: 1–{img.MAX_N}")
            sid, g = img.submit(b.get("prompt"), refs, aspect, size, b.get("n") or 1, b.get("seed"),
                                bool(b.get("upsample")), b.get("session"), None, "vm", str(b.get("client") or "vg-img"))
        except img.Busy:
            return _err("busy", f"Очередь занята: уже {img.VM_QUEUE_MAX} задач из VM — повтори позже", 429, retry_after=30)
        except LookupError as e:
            return _err("not_installed", str(e), 409)
        except (ValueError, TypeError) as e:
            return _err("bad_request", str(e), 400)
        if b.get("upsample") and not g["upsample"]:
            img._update_gen(g["id"], status_text="В очереди (улучшение промпта недоступно — модель не скачана)")
        r = jsonify(ok=True, session=sid, **{k: v for k, v in _pub(g).items() if k != "results"})
        r.status_code = 202
        return r

    @app.get("/v1/jobs/<gid>")
    def job(gid):
        _x, g = _job(gid)
        if not g:
            return _err("not_found", "Нет такой задачи", 404)
        return jsonify(ok=True, **_pub(g))

    @app.get("/v1/jobs/<gid>/images/<int:k>")
    def image(gid, k):
        _x, g = _job(gid)
        res = (g or {}).get("results") or []
        if not g or not (0 <= k < len(res)) or not Path(res[k]["path"]).is_file():
            return _err("not_found", "Нет такой картинки", 404)
        return send_file(res[k]["path"], mimetype="image/png", conditional=True, download_name=Path(res[k]["path"]).name)

    @app.post("/v1/jobs/<gid>/cancel")
    def cancel(gid):
        _x, g = _job(gid)
        if not g:
            return _err("not_found", "Нет такой задачи", 404)
        if g.get("status") in ("done", "error", "cancelled"):
            return jsonify(ok=True, **_pub(g))
        if not img.cancel(gid):
            return _err("not_active", "Задача уже не идёт", 409)
        return jsonify(ok=True, id=gid, status="cancelling")

    @app.errorhandler(404)
    def nf(_e):
        return _err("not_found", "Нет такого пути", 404)

    @app.errorhandler(413)
    def big(_e):
        return _err("too_large", "Запрос слишком большой", 413)

    return app


# ------------------------------------------------------------------ the listener (follows the bridge interface)
_wake = threading.Event()
POLL_S = 5.0


def _close_locked() -> None:
    s = _srv["server"]
    if s:
        try:
            s.shutdown()
            s.server_close()
        except Exception:  # noqa: BLE001
            pass
    _srv.update(server=None, thread=None, ip=None)


def listen(ip: str, port: int, app: Flask | None = None) -> None:
    """Bind exactly (ip, port). Used by the manager and by tests (127.0.0.1)."""
    with _lock:
        _close_locked()
        srv = make_server(ip, port, app or create_app(), threaded=True)
        t = threading.Thread(target=srv.serve_forever, name="vg-img-api", daemon=True)
        t.start()
        _srv.update(server=srv, thread=t, ip=ip, port=port, error=None)
    log(f"[img-api] listening on http://{ip}:{port}/v1 (Parallels network only)")


def _manage() -> None:
    while not _stop.is_set():
        try:
            c = config()
            want = bind_ip(c.get("subnet")) if c.get("enabled", True) else None
            with _lock:
                if want != _srv["ip"] or (want and _srv["port"] != c.get("port", DEFAULT_PORT)):
                    if _srv["ip"]:
                        log("[img-api] closing listener on", _srv["ip"])
                        _close_locked()
                    if want:
                        try:
                            listen(want, int(c.get("port", DEFAULT_PORT)))
                        except OSError as e:
                            _srv["error"] = f"{e.__class__.__name__}: {e}"
                            log("[img-api] cannot listen on", want, e)
                if not want and c.get("enabled", True):
                    _srv["error"] = "нет сети Parallels (запусти виртуальную машину)"
                elif not c.get("enabled", True):
                    _srv["error"] = None
        except Exception as e:  # noqa: BLE001
            log("[img-api] manager:", e)
        _wake.wait(POLL_S)
        _wake.clear()


def start() -> None:
    global _mgr
    if _mgr and _mgr.is_alive():
        return
    _stop.clear()
    _mgr = threading.Thread(target=_manage, name="vg-img-api-mgr", daemon=True)
    _mgr.start()


def stop() -> None:
    _stop.set()
    _wake.set()
    with _lock:
        _close_locked()


def public() -> dict:
    """For VG's settings (localhost UI)."""
    c = config()
    ip = _srv["ip"] or bind_ip(c.get("subnet"))
    port = int(c.get("port", DEFAULT_PORT))
    return {"enabled": bool(c.get("enabled", True)), "token": c["token"], "port": port, "subnet": c.get("subnet") or SUBNET,
            "listening": bool(_srv["server"]), "ip": ip, "url": f"http://{ip}:{port}" if ip else None, "error": _srv["error"],
            "last_request": _seen["last"], "last_ip": _seen["last_ip"], "folder_win": r"\\Mac\Home\VG\vm-client"}
