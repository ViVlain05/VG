"""Jobs panel: every heavy job of VG in one list, like Media Encoder's queue (Dima, 2026-12-05).

Each mode keeps its own runner, now with two lanes: this Mac and the home PC. A job that waits for a busy or
offline PC never holds up the Mac lane, and it can be moved back to the Mac (or a queued one to the PC).
Providers: img.queue_items()/queue_action(), vs.queue_items()/queue_action()."""
from __future__ import annotations

import threading
import time

from flask import Blueprint, jsonify, request

from . import img, pc_remote, vs

bp = Blueprint("jobs", __name__)
PROVIDERS = {"img": img, "vs": vs}
ACTIVE = ("running", "waiting", "queued")
# «освободить комп»: "" | running | done | error; now = the emergency reset runs; n = the latest press (older answers are dropped)
FREE: dict = {"state": "", "text": "", "t": 0.0, "now": False, "blocked": False, "n": 0}


def _free_run(n: int, now: bool = False) -> None:
    try:
        r = pc_remote.free(now=True) if now else pc_remote.free()
        if FREE["n"] != n:
            return
        res = r.get("result")
        closed = r.get("closed") or []
        closed = [closed] if isinstance(closed, str) else closed
        text = {"closed": "Комп твой" + (f": закрыл {len(closed)} прогр." if closed else ""),
                "cancelled": "За компом кто-то есть — отменили", "blocked": "Не закрыл: " + str(r.get("reason") or ""),
                "timeout": "Комп не ответил"}.get(res, str(res))
        FREE.update(state="done" if res == "closed" else "error", text=text, t=time.time(), blocked=res == "blocked")
    except Exception as e:  # noqa: BLE001
        if FREE["n"] == n:
            FREE.update(state="error", text=str(e)[:200], t=time.time(), blocked=False)


def free_state() -> dict:
    if FREE["state"] in ("done", "error") and time.time() - FREE["t"] > (30 if FREE["blocked"] else 8):
        FREE.update(state="", text="", blocked=False)
    return {"state": FREE["state"], "text": FREE["text"],     # can_now: a second press offers the emergency reset
            "can_now": FREE["blocked"] or (FREE["state"] == "running" and not FREE["now"])}


def items() -> list[dict]:
    out = []
    for m in PROVIDERS.values():
        try:
            out += m.queue_items()
        except Exception:  # noqa: BLE001 — one broken mode must not hide the others
            pass
    active = [i for i in out if i["state"] in ACTIVE]
    done = sorted((i for i in out if i["state"] not in ACTIVE), key=lambda i: i.get("ended") or 0, reverse=True)[:15]
    order = {"running": 0, "waiting": 1, "queued": 2}
    active.sort(key=lambda i: (order[i["state"]], i["where"] != "mac", i.get("pos") or 0, i.get("created") or 0))
    return active + done


@bp.get("/api/jobs")
def api_jobs():
    it = items()
    return jsonify(ok=True, items=it, active=sum(1 for i in it if i["state"] in ACTIVE),
                   waiting=sum(1 for i in it if i["state"] == "waiting"), pc=pc_remote.health(), free=free_state())


@bp.post("/api/jobs/pcfree")
def api_pcfree():
    """The panel's «освободить комп» button: 2-min window on the PC, then games and apps close (runs in background).
    {"now": true} — pressed again and confirmed (Dima, 2026-12-12): close everything at once, no countdown, no checks."""
    now = bool((request.get_json(silent=True) or {}).get("now"))
    if FREE["state"] == "running" and (FREE["now"] or not now):
        return jsonify(ok=True, free=free_state())
    if not pc_remote.health(max_age=5).get("agent"):
        return jsonify(ok=False, error="На компе никто не вошёл в Windows — закрывать нечего"), 409
    FREE.update(state="running", t=time.time(), now=now, blocked=False, n=FREE["n"] + 1,
                text="Закрываю всё прямо сейчас…" if now else "На компе окно с отсчётом 2:00 — потом закрою игры")
    threading.Thread(target=_free_run, args=(FREE["n"], now), name="pc-free", daemon=True).start()
    return jsonify(ok=True, free=free_state())


@bp.post("/api/jobs/pcmode")
def api_pcmode():
    """«Отдать комп»: our jobs there stop and wait. «Взять» goes through pcfree; directly only when nobody is logged on."""
    m = (request.get_json(silent=True) or {}).get("mode")
    if m not in ("dima", "human"):
        return jsonify(ok=False, error="не понял режим"), 400
    if m == "dima" and pc_remote.health(max_age=5).get("agent"):
        return jsonify(ok=False, error="за компом может быть человек — нужен отсчёт"), 409
    try:
        pc_remote.set_mode(m)
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, error=str(e)[:200]), 502
    return jsonify(ok=True, pc=pc_remote.health(max_age=0))


@bp.post("/api/pc/ccvpn")
def api_ccvpn():
    """Red bar «VPN выключен»: reconnect the Claude Code sandbox VPN on the PC (answer comes via /api/jobs -> pc.cc.reply)."""
    try:
        return jsonify(ok=True, id=pc_remote.cc_reconnect())
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, error=str(e)[:200]), 502


@bp.post("/api/jobs/action")
def api_action():
    b = request.get_json(silent=True) or {}
    m = PROVIDERS.get(b.get("mode"))
    if not m or not b.get("id") or b.get("action") not in ("up", "down", "where", "cancel"):
        return jsonify(ok=False, error="не понял действие"), 400
    why = m.queue_action(b["id"], b["action"], b.get("where"))
    if why:
        return jsonify(ok=False, error=why, items=items()), 409
    return jsonify(ok=True, items=items())
