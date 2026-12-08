"""Devices and priorities (Dima, 2026-12-06): where a job runs — this Mac, the home PC, later rented servers.

Settings → «Устройства»: the order (first = most wanted). Next to the project in CC / IMG: «Авто» or one device.
  auto  -> the first device in the order that can take the job right now (online and free); if every one is busy,
           the first one that is online (the job waits there)
  <id>  -> only that device (waits until it is free)
A CC chat keeps the device it started on (Claude Code sessions live on that machine)."""
from __future__ import annotations

import time

from flask import Blueprint, jsonify, request

from .common import SUP, read_json, write_json

bp = Blueprint("devices", __name__)
F = SUP / "devices.json"
MODES = ("cc", "img")                    # modes that can run on more than one device
NAMES = {"mac": "Этот Mac", "pc": "Комп"}


def known() -> list[str]:
    from . import pc_remote
    return ["mac"] + (["pc"] if pc_remote.configured() else [])


def prefs() -> dict:
    p = read_json(F, {})
    ids = known()
    order = [d for d in p.get("order") or [] if d in ids]
    order += [d for d in ids if d not in order]
    route = {m: (p.get("route") or {}).get(m, "auto") for m in MODES}
    route = {m: (v if v == "auto" or v in ids else "auto") for m, v in route.items()}
    return {"order": order, "route": route}


def state(dev: str, mode: str, health: dict | None = None) -> dict:
    """{"ok": can run this mode at all, "free": can start now, "note": why not}"""
    if dev == "mac":
        if mode == "cc":
            from . import setup
            return {"ok": bool(setup.owner()), "free": True, "note": "Windows на этом Mac · VPN внутри виртуалки"}
        if mode == "img":
            from . import img
            inst = img.installed()
            return {"ok": inst, "free": inst and not img.generating(), "note": "FLUX на этом Mac" if inst else "модели не скачаны"}
    if dev == "pc":
        from . import pc_remote
        h = health if health is not None else pc_remote.health_cached()
        if not h.get("online"):
            return {"ok": False, "free": False, "note": "не в сети"}
        if mode == "cc":
            cc_ = h.get("cc") or {}
            if not cc_.get("installed"):
                return {"ok": False, "free": False, "note": "Claude Code не установлен"}
            if not cc_.get("ok"):
                return {"ok": False, "free": False, "note": "VPN поднимается — сообщение подождёт"}
            return {"ok": True, "free": not cc_.get("claude"), "note": "домашний комп · свой VPN"}
        if mode == "img":
            busy = h.get("busy") or ("считает задачу" if h.get("ours") or h.get("queue") else "")
            return {"ok": True, "free": not busy, "note": busy or "свободен · RTX 3070 Ti"}
    return {"ok": False, "free": False, "note": ""}


def resolve(mode: str, want: str | None = None) -> str:
    """Device for a new job of this mode ('auto' or a device id; None = the saved route)."""
    p = prefs()
    want = want or p["route"].get(mode, "auto")
    if want != "auto" and want in p["order"]:
        return want
    sts = {d: state(d, mode) for d in p["order"]}
    for d in p["order"]:
        if sts[d]["ok"] and sts[d]["free"]:
            return d
    for d in p["order"]:
        if sts[d]["ok"]:
            return d
    return "mac"


def _power(d: str) -> dict:
    """The PC can be switched on from here (Wake-on-LAN through the parents' router) when it is offline."""
    if d != "pc":
        return {}
    from . import pc_remote
    h = pc_remote.health_cached()
    woke = pc_remote.wol_cfg().get("woke") or 0
    return {"online": bool(h.get("online")), "wol": pc_remote.wol_ready(),
            "waking": not h.get("online") and time.time() - woke < 150}


def public() -> dict:
    p = prefs()
    return {"devices": [{"id": d, "name": NAMES.get(d, d), "modes": {m: state(d, m) for m in MODES}, **_power(d)}
                        for d in p["order"]], **p}


@bp.post("/api/devices/wake")
def api_wake():
    from . import pc_remote
    try:
        pc_remote.wake()
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, error=str(e), **public())
    return jsonify(ok=True, **public())


@bp.get("/api/devices")
def api_get():
    return jsonify(ok=True, **public())


@bp.post("/api/devices")
def api_set():
    b = request.get_json(silent=True) or {}
    p = read_json(F, {})
    ids = known()
    if isinstance(b.get("order"), list):
        p["order"] = [d for d in b["order"] if d in ids]
    if isinstance(b.get("route"), dict):
        r = p.setdefault("route", {})
        for m, v in b["route"].items():
            if m in MODES and (v == "auto" or v in ids):
                r[m] = v
    write_json(F, p)
    return jsonify(ok=True, **public())
