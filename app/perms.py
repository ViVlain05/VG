"""Settings → «Доступы» (Dima, 2026-12-06): every macOS permission VG needs, as a switch.

Where macOS can show its own «Разрешить» prompt, the switch triggers it (microphone, via the VG Mic helper).
Where it can't (Full Disk Access), the switch opens the exact System Settings page and the UI shows a one-line hint.
  disk    Full Disk Access for VG.app: Safari cookies for VD (state from the launcher's cookie mirror)
  mic     microphone for «VG Mic» (voice commands in VE); off = tccutil reset, macOS asks again next time
  notify  VG's own notifications (ready / errors); on = a test notification"""
from __future__ import annotations

import subprocess
import threading
import time
import uuid

from flask import Blueprint, jsonify, request

from .common import SUP, read_json, write_json

bp = Blueprint("perms", __name__)
F = SUP / "perms.json"
MIC_ID = "ru.hivi.vg.mic"
PANES = {
    "disk": "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles",
    "mic": "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
    "notify": "x-apple.systempreferences:com.apple.preference.notifications",
}
_probe: dict = {}


def prefs() -> dict:
    return {"mic": None, "notify": True, **read_json(F, {})}


def _save(**kw) -> None:
    write_json(F, {**prefs(), **kw})


def notify_on() -> bool:
    return prefs().get("notify") is not False


def disk_state() -> str:
    from . import vd
    s = vd.cookie_sync_state()
    return "ok" if s == "ok" else "denied" if s == "denied" else "unknown"


def state() -> dict:
    p = prefs()
    return {"disk": disk_state(), "mic": "probing" if _probe.get("on") else (p["mic"] or "unknown"),
            "notify": notify_on()}


def _mic_probe() -> None:
    """Run VG Mic once with the stop file already there: it asks macOS for the mic if it never asked,
    records ~0.1 s and quits. .done = allowed, .denied = refused."""
    from . import ve
    d = ve.MIC_DIR
    d.mkdir(parents=True, exist_ok=True)
    rid = "perm-" + uuid.uuid4().hex[:6]
    wav, stopf = d / f"{rid}.wav", d / f"{rid}.stop"
    stopf.write_text("stop")
    res = "unknown"
    try:
        subprocess.Popen(["open", "-n", "-a", str(ve.MIC_APP), "--args", str(wav), str(stopf)])
        t0 = time.time()
        while time.time() - t0 < 90:                     # the user may take a while to answer the prompt
            if (d / f"{rid}.wav.done").exists():
                res = "ok"
                break
            if (d / f"{rid}.wav.denied").exists():
                res = "denied"
                break
            time.sleep(0.2)
    finally:
        for f in d.glob(rid + "*"):
            f.unlink(missing_ok=True)
        _save(mic=res)
        _probe.clear()


def open_pane(k: str) -> None:
    subprocess.Popen(["open", PANES[k]])


@bp.get("/api/perms")
def api_perms():
    from . import ve
    return jsonify(ok=True, mic_app=ve.mic_available(), **state())


@bp.post("/api/perms/<k>")
def api_perm_set(k: str):
    if k not in PANES:
        return jsonify(ok=False, error="Нет такого доступа"), 404
    b = request.get_json(silent=True) or {}
    on, act = bool(b.get("on")), b.get("action") or "toggle"
    if act == "open":
        open_pane(k)
    elif k == "disk":                        # macOS has no prompt for Full Disk Access: only the settings page
        open_pane(k)
    elif k == "mic":
        from . import ve
        if not ve.mic_available():
            return jsonify(ok=False, error="Помощник микрофона не установлен")
        if on:
            if not _probe.get("on"):
                _probe["on"] = True
                threading.Thread(target=_mic_probe, daemon=True).start()
        else:
            subprocess.run(["tccutil", "reset", "Microphone", MIC_ID], capture_output=True, timeout=10)
            _save(mic="unknown")
    elif k == "notify":
        _save(notify=on)
        if on:
            from . import ve_llm
            ve_llm.notify("perm-test", "Уведомления включены", force=True)
    return jsonify(ok=True, **state())
