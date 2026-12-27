"""CC — Claude Code mode: projects (folders, nestable) and chats, stored in ~/Library/Application Support/VG/cc/.

Nothing here runs claude yet (the CLI in the Windows VM is not logged in). A message is stored and the chat waits with
status "waiting_backend". The model is ready for the real run:

  * every chat has `session_id` (None until the first run) -> later calls use `claude -p --resume <session_id>`;
  * the run goes through ve_llm (the CA country gate, the VM, \\\\Mac\\Home paths): see `guest_path()`;
  * `claude -p --output-format stream-json --verbose` events are folded into chat["run"] by `apply_event()`:
    session id, the live action line ("Читаю файл…", "Запускаю: …") and % done from the TodoWrite plan.

Files:
  cc/state.json          {"version", "settings", "projects": [...], "chats": [meta...]}
  cc/chats/<id>.json     {"messages": [...]}   (kept apart so the index stays small)
  cc/session_ops.json    Claude Code session files to delete/archive/restore inside the VM. Applied only when the Mac
                         passes the country gate and Windows is ALREADY running (never boots the VM for this);
                         otherwise they wait and are retried every few minutes.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import threading
import unicodedata
import time
import uuid
from pathlib import Path

from flask import Blueprint, jsonify, request, send_file

from .common import HOME, IS_WIN, SUP, log, read_json, write_json

CC = SUP / "cc"
STATE = CC / "state.json"
CHATS = CC / "chats"
DEFAULT_ROOT = HOME / "Монтаж"
# the models the picker offers, top to bottom (Dima, 2026-12-05): Sonnet first (the default), Fable last (used least).
MODEL_LIST = [
    ("claude-sonnet-5-6", "Sonnet 5.6", "по умолчанию"), ("claude-sonnet-5-5", "Sonnet 5.5", ""),
    ("claude-opus-5-6", "Opus 5.6", ""), ("claude-opus-5-5", "Opus 5.5", ""), ("claude-opus-4-8", "Opus 4.8", ""), ("claude-opus-4-6", "Opus 4.6", ""),
    ("claude-fable-5-2", "Fable 5.2", "самая мощная, быстрее всех тратит лимит"),
]
BASE_MODELS = tuple(MODEL_LIST)             # what the code knows; app/cc_models.py adds what Anthropic has now
MODELS = tuple(k for k, _, _ in MODEL_LIST)
DEFAULT_MODEL = "claude-sonnet-5-6"
# older settings / chats -> the nearest model still in the list (the last pick is kept, just under its new id)
MODEL_ALIAS = {"opus": "claude-opus-5-5", "sonnet": "claude-sonnet-5-6", "claude-opus-5": "claude-opus-5-5",
               "claude-opus-4-7": "claude-opus-4-8", "claude-sonnet-5": "claude-sonnet-5-5",
               "claude-sonnet-4-6": "claude-sonnet-5-5", "claude-fable-5-1": "claude-fable-5-2", "claude-fable-5": "claude-fable-5-2"}


def norm_model(m) -> str:
    if m in MODELS:
        return m
    m = MODEL_ALIAS.get(m, m)
    if m in MODELS:
        return m
    from .cc_models import parse                 # retired or not known yet: the newest of the same family
    p = parse(m)
    same = [k for k in MODELS if p and parse(k)[0] == p[0]]
    return same[0] if same else DEFAULT_MODEL if DEFAULT_MODEL in MODELS else MODELS[0]


def set_models(rows: list[dict]) -> None:
    """Anthropic's list ({id, name, ctx}) -> the picker (cc_models.merged)."""
    global MODELS
    from .cc_models import merged
    MODEL_LIST[:] = merged(list(BASE_MODELS), rows)
    MODELS = tuple(k for k, _, _ in MODEL_LIST)
    for r in rows or []:
        if r.get("id") in MODELS and r.get("ctx"):
            CTX_WINDOW[r["id"]] = int(r["ctx"])


EFFORTS = ("low", "medium", "high", "extra", "max")

# How effort reaches Claude Code (docs: code.claude.com/docs/en/model-config "Adjust effort level" + "ultracode",
# /cli-reference `--effort`, /env-vars `CLAUDE_CODE_EFFORT_LEVEL`). CLI levels: low, medium, high, xhigh, max.
# We always set CLAUDE_CODE_EFFORT_LEVEL=<level>: it has the highest precedence, so nothing saved in the guest's settings
# (`modelSettings`, `effortLevel`, /effort) can override Dmitry's pick.   extra -> xhigh (Claude Code's name).
# Ultra is NOT a level but a switch on top of any level = Claude Code's Ultracode. Documented combination:
#   `--effort ultracode` turns ultracode on (and would set xhigh), and "If CLAUDE_CODE_EFFORT_LEVEL ... sets the
#   session's level, ultracode stays on at that level" -> ultra ON:  --effort ultracode + CLAUDE_CODE_EFFORT_LEVEL=<lvl>
#   ultra OFF: --effort <lvl> + CLAUDE_CODE_EFFORT_LEVEL=<lvl>.
# Keeping ultracode on at a level other than xhigh needs Claude Code >= 2.1.284 (guest CLI was 2.1.330). Ultracode is
# unavailable if the model lacks xhigh or workflows are off — then Claude Code runs without it (documented fallback).
EFFORT_CLI = {"low": "low", "medium": "medium", "high": "high", "extra": "xhigh", "max": "max"}
CLI_MIN_ULTRACODE = (2, 1, 284)
PERMISSION_MODE = "bypassPermissions"      # full access (same as ve_llm.PERMISSION_MODE; see there)
WAITING = "Ожидает подключения Claude Code"
WAITING_LOCAL = "В очереди к локальной модели"
ENGINES = ("claude", "local", "grok", "codex")
WAITING_GROK = "Отправляю в Grok"
WAITING_CODEX = "Отправляю в Codex"
# CLI engines on this Mac signed in with the user's own subscription: module name, tab, waiting text, display name
CLI = {"grok": {"tab": "GROK", "name": "Grok", "wait": WAITING_GROK,
                "title": "Grok — твоя подписка SuperGrok, на этом Mac"},
       "codex": {"tab": "Codex", "name": "Codex", "wait": WAITING_CODEX,
                 "title": "Codex — GPT по твоему аккаунту ChatGPT, на этом Mac"}}


def guest() -> bool:
    """This VG is another device paired to the owner's server by a code: Claude Code runs there (app/hub.py)."""
    try:
        from . import hub, setup
        return not setup.owner() and hub.claude_on()
    except Exception:  # noqa: BLE001
        return False


def claude_ok() -> bool:
    from . import setup
    return setup.owner() or guest()


HUB_PREFIX = "hub://"
_hubp: dict = {"t": 0.0, "v": None}


def hub_projects(s: dict, max_age: float = 60) -> None:
    """Guest: mirror the server's projects of this device as Claude Code projects (path hub://<name>)."""
    from . import hub
    if _hubp["v"] is None or time.time() - _hubp["t"] > max_age:
        try:
            _hubp.update(t=time.time(), v=[p["name"] for p in hub.projects()])
        except Exception as e:  # noqa: BLE001
            log("[cc] hub projects:", e)
            _hubp["t"] = time.time()
            if _hubp["v"] is None:
                return
    have = {p["path"] for p in s["projects"]}
    for n in _hubp["v"] or []:
        if HUB_PREFIX + n not in have:
            s["projects"].append({"id": "h" + uuid.uuid5(uuid.NAMESPACE_URL, n).hex[:10], "name": n, "path": HUB_PREFIX + n,
                                  "parent": None, "created": time.time(), "open": True, "engine": "claude", "hub": True})


def proj_engine(p: dict) -> str:
    """Which AI a project belongs to; projects from before the split (untagged) are Claude Code's."""
    return (p or {}).get("engine") or "claude"


def cli_mod(eng: str):
    if eng == "grok":
        from . import grok
        return grok
    if eng == "codex":
        from . import codex_cc
        return codex_cc
    return None


def engine_on(eng: str) -> bool:
    try:
        from . import prefs
        return prefs.engine_on(eng)
    except Exception:  # noqa: BLE001
        return True
# Claude Code chats run on a device (app/devices.py): "mac" = the Windows VM here, "pc" = the WSL sandbox of the home PC
# (its own VPN), reached over ssh. A chat keeps its device: the session lives on that machine.
PC_SSH = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15",
          "-o", "ServerAliveCountMax=3", "pc", "wsl", "-d", "vgclaude", "--", "/usr/local/bin/vgcc-turn"]
PC_FILE_MAX = 150 << 20                  # one file sent with a message to the PC (Dima, 2026-12-06)
PC_FILES_TOTAL = 1 << 30                 # all files of one message together; any number of files
WAITING_PC = "Ожидает Claude Code на компе"
WAITING_HUB = "Отправляю на сервер"
# Plain chats (no project, cwd ~ by default) are kept until they go unopened this long; pruned at startup.
# 180 days: approved by Dmitry. A chat is a few KB–a few hundred KB of JSON, so this is about history, not disk.
PLAIN_CHAT_DAYS = 180
INTERRUPTED = "Прервано: VPN"            # the kill-switch (ve_guard) cut the turn; «Продолжить» resumes the session
CONTINUE_TEXT = "Связь прерывалась (VPN). Продолжай с того места, где остановился."

OPS = CC / "session_ops.json"
OPS_EVERY = 300.0

bp = Blueprint("cc", __name__)
_lock = threading.RLock()


def _id(prefix: str) -> str:
    return prefix + time.strftime("%y%m%d%H%M%S") + uuid.uuid4().hex[:4]


def _norm(p) -> str:
    """macOS hands out decomposed Unicode (й = и + ˘) from the folder dialog: compare paths in NFC."""
    return unicodedata.normalize("NFC", str(Path(str(p)).expanduser()))


def _short(p: str | Path) -> str:
    return re.sub(r"^/Users/[^/]+", "~", str(p))


# ------------------------------------------------------------------ store
def _blank() -> dict:
    now = time.time()
    return {"version": 1,
            "settings": {"root": str(DEFAULT_ROOT), "model": DEFAULT_MODEL, "effort": "high", "ultra": False, "cwd": str(DEFAULT_ROOT),
                         "project": "p_montage", "engine": "claude", "local_model": "gpt-oss-20b", "local_effort": "medium",
                         "grok_model": "default", "codex_model": "default"},
            "projects": [{"id": "p_montage", "name": DEFAULT_ROOT.name, "path": str(DEFAULT_ROOT), "parent": None,
                          "created": now, "open": True}],
            "chats": []}


def load() -> dict:
    with _lock:
        s = read_json(STATE, None)
        if not isinstance(s, dict) or s.get("version") != 1:
            s = _blank()
        b = _blank()
        s.setdefault("settings", {})
        for k, v in b["settings"].items():
            s["settings"].setdefault(k, v)
        s["settings"]["model"] = norm_model(s["settings"].get("model"))   # the last pick stays; old ids map to the list
        for c in s.get("chats") or []:
            if (c.get("engine") or "claude") in ("claude", "pc") and c.get("model") not in MODELS:   # pc: migrated below
                c["model"] = norm_model(c.get("model"))
        if s["settings"].get("effort") == "ultra":        # v8 had Ultra as a level -> max + the Ultra switch
            s["settings"]["effort"], s["settings"]["ultra"] = "max", True
        if s["settings"].get("effort") not in EFFORTS:
            s["settings"]["effort"] = "high"
        s["settings"]["ultra"] = bool(s["settings"].get("ultra"))
        if s["settings"].get("engine") not in ENGINES:
            s["settings"]["engine"] = "claude"
        for c in s.get("chats") or []:
            if c.get("engine") == "pc":                  # the short-lived «PC» tab -> a Claude Code chat on the PC
                c["engine"], c["device"] = "claude", "pc"
            if c.get("effort") == "ultra":
                c["effort"], c["ultra"] = "max", True
        s.setdefault("projects", [])
        s.setdefault("chats", [])
        return s


def save(s: dict) -> None:
    with _lock:
        CC.mkdir(parents=True, exist_ok=True)
        write_json(STATE, s)


def messages(cid: str) -> list[dict]:
    return (read_json(CHATS / f"{cid}.json", {}) or {}).get("messages") or []


def msgs_out(c: dict | None, msgs: list[dict]) -> list[dict]:
    """Messages for the UI: assistant messages get media_info (existing videos/audio/images they name or produced)."""
    from . import media
    try:
        return media.with_media(msgs, (c or {}).get("cwd"))
    except Exception as e:  # noqa: BLE001
        log("[cc] media scan:", e)
        return msgs


def save_messages(cid: str, msgs: list[dict]) -> None:
    CHATS.mkdir(parents=True, exist_ok=True)
    write_json(CHATS / f"{cid}.json", {"messages": msgs})


def _proj(s: dict, pid: str | None) -> dict | None:
    return next((p for p in s["projects"] if p["id"] == pid), None) if pid else None


def _chat(s: dict, cid: str | None) -> dict | None:
    return next((c for c in s["chats"] if c["id"] == cid), None) if cid else None


def _descendants(s: dict, pid: str) -> set[str]:
    out, todo = set(), [pid]
    while todo:
        cur = todo.pop()
        out.add(cur)
        todo += [p["id"] for p in s["projects"] if p.get("parent") == cur and p["id"] not in out]
    return out


def public(s: dict) -> dict:
    gst = guest()
    if gst:                                           # a paired device: its server projects only + its own limits
        hub_projects(s)
    projs = [dict(p, short=p["name"] + " · на сервере", exists=True) if p.get("hub")
             else dict(p, short=p["path"], exists=True, win=True) if is_win(p["path"])
             else dict(p, short=_short(p["path"]), exists=Path(p["path"]).is_dir()) for p in s["projects"]]
    if gst:
        projs = [p for p in projs if proj_engine(p) != "claude" or p.get("hub")]
    chats = sorted((c for c in s["chats"] if not c.get("hidden")), key=lambda c: c.get("updated") or 0, reverse=True)
    ops = read_json(OPS, [])
    st = dict(s["settings"], cwd_short=_short(s["settings"].get("cwd") or ""))
    ep = _engines_public()
    lim = guest_limits() if gst else owner_limits()
    if st.get("engine") not in ep["enabled"]:          # the engine was turned off: new chats go to the first one left
        first = next((e["key"] for e in ep["engines"] if e["key"] in ENGINES), None)
        if first:
            st["engine"] = first
    if gst and st.get("engine", "claude") == "claude":  # Claude runs on the server: only its projects, no local folders
        st["hub"] = True
        if not any(p["id"] == st.get("project") and p.get("hub") for p in projs):
            st.update(project=None, cwd=str(HOME), cwd_short="~")
    return {"settings": st, "projects": projs, "chats": chats, "models": MODELS, "model_list": [{"key": k, "label": l, "note": n} for k, l, n in MODEL_LIST], "efforts": EFFORTS, "limits": lim,
            "pending_ops": len(ops) if isinstance(ops, list) else 0, **ep}


def guest_limits() -> dict:
    """Paired device: storage on the server (of its 10 GB), its own share of the 5-hour window (30 % by default, each
    device separately — Dima, 2026-12-08) and its own weekly share (10 %). Each bar is 0–100 % of the device's share."""
    from . import hub
    m = hub.me_cached()
    out = {}
    if (m.get("storage") or {}).get("quota"):
        u, q = m["storage"]["used"], m["storage"]["quota"]
        out["storage"] = {"pct": round(100.0 * u / q, 1), "used": u, "quota": q}
    L = m.get("limits") or {}
    f = m.get("five") or {}
    if f.get("limit"):
        res = f.get("resets") or (L.get("five_hour") or {}).get("resets")
        sp = 0.0 if res and float(res) < time.time() else float(f.get("spent") or 0)
        out["five_hour"] = {"pct": round(100.0 * sp / f["limit"], 1), "resets": res, "share": f["limit"], "spent": sp}
    elif L.get("five_hour"):                             # an older server: the shared window, as before
        out["five_hour"] = L["five_hour"]
    b = m.get("budget") or {}
    if b.get("limit"):
        out["seven_day"] = {"pct": round(100.0 * b.get("spent", 0) / b["limit"], 1), "resets": (L.get("seven_day") or {}).get("resets"),
                            "share": b["limit"], "spent": b.get("spent", 0)}
    return out


_ost: dict = {"t": 0.0, "v": {}}
OWNER_CAP = 90.0      # % of the weekly plan the owner may spend through VG (Dima, 2026-12-06); devices get 10% each


def report_spend(cost, started, cid: str | None = None) -> None:
    """The owner's own Claude Code turn -> the hub's ledger (2026-12-09: each actor is charged only its own tokens).
    A paired device doesn't report: the hub counts its turns itself. `cost` is the session's running total
    (total_cost_usd); with `cid` the hub keeps only this turn's part of it (2026-12-16)."""
    try:
        cost = float(cost or 0)
    except (TypeError, ValueError):
        return
    if cost <= 0:
        return
    from . import hub
    if hub.connected() or not hub.owner_base():
        return
    body = {"cost": cost, "t0": float(started or 0), "t1": time.time()}
    if cid:
        body["cid"] = cid

    def go():
        try:
            hub._admin("/hub/admin/spend", "POST", body, timeout=20)
            _ost["t"] = 0.0                               # refresh the bars
        except Exception as e:  # noqa: BLE001
            log("[cc] spend report:", e)
    threading.Thread(target=go, daemon=True, name="hub-spend").start()


def owner_limits() -> dict:
    """Owner's bars = only his own turns (their tokens, priced by the hub), each against his share. The plan total
    (everyone + anything outside VG) rides along as `plan` for the tooltip. Without the new hub: the old subtraction."""
    lim = dict(limits_now(), **owner_storage())
    w, dev = lim.get("seven_day"), lim.pop("devices_spent", None)
    f, dev5 = lim.get("five_hour"), lim.pop("devices_spent5", None)
    own = lim.pop("own", None) or {}
    if isinstance(f, dict) and own.get("five") is not None:
        lim["five_hour"] = dict(f, pct=own["five"], plan=f.get("pct"), mine=True)
    elif dev5 and isinstance(f, dict) and f.get("resets"):      # the 5-hour bar: the owner's own part of the window
        lim["five_hour"] = dict(f, pct=round(max(0.0, f["pct"] - dev5), 1))
    if isinstance(w, dict) and own.get("week") is not None:
        lim["seven_day"] = dict(w, pct=round(100.0 * own["week"] / OWNER_CAP, 1), share=OWNER_CAP, spent=own["week"],
                                plan=w.get("pct"), mine=True)
    elif dev is not None and isinstance(w, dict) and isinstance(w.get("pct"), (int, float)):   # only with a server
        mine = round(max(0.0, w["pct"] - (dev or 0)), 1)
        lim["seven_day"] = dict(w, pct=round(100.0 * mine / OWNER_CAP, 1), share=OWNER_CAP, spent=mine)
    return lim


def owner_over() -> str | None:
    """A refusal when the owner has used his share of the week, else None."""
    w = owner_limits().get("seven_day") or {}
    if w.get("share") and w.get("spent", 0) >= OWNER_CAP:
        when = time.strftime("%d.%m %H:%M", time.localtime(float(w["resets"]))) if w.get("resets") else "в начале недели"
        return f"Твой лимит в VG — {OWNER_CAP:g}% недели — израсходован. Сброс: {when}"
    return None


def owner_storage() -> dict:
    """Owner: the server's precise plan usage + how much of its disk VG uses (from the hub, cached; never blocks)."""
    if time.time() - _ost["t"] > 120 and not _ost.get("busy"):
        _ost["busy"] = True

        def go():
            try:
                from . import hub
                d = hub._admin("/hub/admin/disk", timeout=45)
                v = {}
                if d.get("used") is not None and d.get("free") is not None:
                    tot = d["used"] + d["free"]
                    v["storage"] = {"pct": round(100.0 * d["used"] / tot, 1) if tot else 0, "used": d["used"], "quota": tot}
                remember_limits(d.get("limits") or {})   # limits_now() serves them from now on, even offline
                try:                                      # what the paired devices took this week (not the owner's)
                    dd = hub.devices()
                    dl = dd.get("devices") or []
                    if (dd.get("owner") or {}).get("five") is not None or (dd.get("owner") or {}).get("week") is not None:
                        v["own"] = {"five": dd["owner"].get("five"), "week": dd["owner"].get("week")}
                    v["devices_spent"] = sum(float((x.get("budget") or {}).get("spent") or 0) for x in dl)
                    v["devices_spent5"] = sum(float((x.get("five") or {}).get("spent") or 0) for x in dl)
                except Exception as e:  # noqa: BLE001
                    log("[cc] owner devices:", e)
                _ost["v"] = v
            except Exception as e:  # noqa: BLE001
                log("[cc] owner storage:", e)
            finally:
                _ost.update(t=time.time(), busy=False)
        threading.Thread(target=go, daemon=True, name="hub-disk").start()
    return _ost["v"]


def _engines_public() -> dict:
    """The AI group in the top bar lists only engines that are installed/connected (CC always; LAI once a local model is
    on disk — while it downloads it shows greyed with %; Codex etc. join here later)."""
    loc = local_public()
    m = next(iter(loc.get("models") or []), {}) or {}
    from . import setup
    own = setup.owner()                               # other installs: Claude Code on a server they were paired to by code
    gst = not own and guest()
    eng = [{"key": "claude", "tab": "CC",
            "title": "Claude Code — в Windows, VPN CA/US" if own else "Claude Code — на сервере по коду" if gst
            else "Claude Code — подключи сервер по коду (шестерёнка → Сервер)",
            "ready": own or gst, "soon": not (own or gst)},
           {"key": "local", "tab": "LAI", "title": "Local AI — " + ("на этом компьютере, без интернета" if IS_WIN
                                                                     else "gpt-oss на этом Mac, без VPN"),
            "ready": bool(m.get("installed") and m.get("runtime")), "downloading": bool(m.get("downloading")),
            "pct": m.get("pct") or 0}]
    try:                                              # IMG (FLUX 3 Image Klein) — third, fixed order CC · LAI · IMG
        from . import img
        im = img.state_public_light()
        eng.append({"key": "img", "tab": "IMG", "title": "IMG — генерация картинок (FLUX 3 Image Klein) на этом " + ("компьютере" if IS_WIN else "Mac"),
                    "ready": im["installed"], "runtime": im["runtime"], "downloading": im["downloading"], "pct": im["pct"]})
    except Exception as e:  # noqa: BLE001
        log("[cc] img engine:", e)
    cli_pub: dict = {}
    for i, key in enumerate(CLI):                     # Grok, Codex — the user's own subscription; anyone can connect them
        try:
            g = cli_mod(key).public()
            cli_pub[key] = g
            eng.insert(2 + i, {"key": key, "tab": CLI[key]["tab"], "title": CLI[key]["title"],
                               "ready": g["installed"] and g["logged_in"], "connect": not (g["installed"] and g["logged_in"]),
                               "installed": g["installed"], "installing": g["installing"]})
        except Exception as e:  # noqa: BLE001
            log(f"[cc] {key} engine:", e)
            cli_pub[key] = {}
    li = [e["key"] for e in eng].index("local")
    eng[li]["runtime"] = bool(m.get("runtime"))
    eng[li]["installed"] = bool(m.get("installed"))
    # LAI is listed once its runtime (~/VG/.venv-mlx) is installed: with the model missing/partial it still opens, so the
    # model menu can show progress or offer «Скачать» (sending is refused until the model is on disk)
    dev = {}
    try:
        from . import devices
        dev = devices.public()
    except Exception as e:  # noqa: BLE001
        log("[cc] devices:", e)
    try:                                              # engines turned off in the gear / setup are not shown at all
        from . import prefs
        p = prefs.load()
        on = {prefs.ENGINE_KEY[k] for k, v in p["engines"].items() if v and p["modes"].get("cc")}
        if p["modes"].get("img"):
            on.add("img")
    except Exception as e:  # noqa: BLE001
        log("[cc] prefs:", e)
        on = {e["key"] for e in eng}
    return {"local": loc, **cli_pub, "devices": dev, "enabled": sorted(on),
            "engines": [e for e in eng if e["key"] in on and (e["ready"] or e.get("runtime") or e.get("soon") or e.get("connect"))]}


def _waiting(c: dict | None) -> str:
    if (c or {}).get("device") == "pc":
        return WAITING_PC
    if (c or {}).get("device") == "hub":
        return WAITING_HUB
    return {"local": WAITING_LOCAL, "grok": WAITING_GROK, "codex": WAITING_CODEX}.get(engine_of(c), WAITING)


def engine_of(c: dict | None, st: dict | None = None) -> str:
    """A chat keeps the engine it started with; a new chat uses the setting."""
    if c:
        return c.get("engine") or "claude"
    return (st or {}).get("engine") or "claude"


def lai_suggest(models: list[dict]) -> list[dict]:
    """What the model menu offers to download: the best not-yet-downloaded models for this computer, by the setup
    test's hardware score (SUP/lai_probe.json); without a test, the two classic defaults."""
    from . import lai_catalog as LC
    from . import local_llm
    have = {m["key"] for m in models if m["installed"] or m["downloading"]}
    p = read_json(SUP / "lai_probe.json", None)
    if not p or "hw" not in p:
        return [{"key": k, "match": 0, "note": ""} for k in ("gpt-oss-20b", "qwen3.6-35b-a3b")
                if k in local_llm.CATALOG and k not in have]
    keys = [k for k in local_llm.CATALOG if k in LC.ROWS and k not in have]
    return [{"key": r["key"], "match": r["match"], "note": r["note"]}
            for r in LC.rank(p["hw"], None, keys) if r["fit"] != "no"][:4]


def local_public() -> dict:
    from . import local_llm
    try:
        models = [local_llm.model_info(k) for k in local_llm.CATALOG]
        return {"models": models, "efforts": list(local_llm.EFFORTS), "suggest": lai_suggest(models),
                "server": local_llm.status(), "where": local_llm.where(), "win": IS_WIN}
    except Exception as e:  # noqa: BLE001
        return {"models": [], "efforts": list(local_llm.EFFORTS), "server": {"state": "error", "error": str(e)}}


def title_from(text: str) -> str:
    t = re.sub(r"\s+", " ", text).strip()
    t = re.sub(r"https?://\S+", "ссылка", t)
    return (t[:46].rsplit(" ", 1)[0] + "…") if len(t) > 48 else (t or "Новый чат")


# ------------------------------------------------------------------ stream-json -> run state (used once claude is wired)
TOOL_WORDS = {"Read": "Читаю", "Write": "Пишу", "Edit": "Правлю", "MultiEdit": "Правлю", "Bash": "Запускаю",
              "PowerShell": "Запускаю", "Glob": "Ищу файлы", "Grep": "Ищу в файлах", "WebFetch": "Открываю",
              "WebSearch": "Ищу в интернете", "Task": "Подзадача", "TodoWrite": "Обновляю план",
              "Skill": "Читаю скилл", "Memory": "Запоминаю", "History": "Вспоминаю чаты", "Rules": "Запоминаю правило",
              "Persona": "Обновляю персонализацию",
              # the bridge (app/bridge.py): Claude on the server, hands on the user's own computer
              "mcp__vg__run": "У тебя на компьютере", "mcp__vg__read_file": "Читаю у тебя",
              "mcp__vg__write_file": "Пишу у тебя", "mcp__vg__list_dir": "Смотрю папку у тебя",
              "mcp__vg__upload_to_server": "Забираю файл на сервер", "mcp__vg__send_to_computer": "Отдаю файл тебе",
              "mcp__browser__open": "Открываю в браузере", "mcp__browser__read": "Читаю страницу", "mcp__browser__click": "Нажимаю в браузере",
              "mcp__browser__type": "Печатаю в браузере", "mcp__browser__key": "Нажимаю в браузере", "mcp__browser__scroll": "Листаю страницу",
              "mcp__browser__look": "Смотрю на страницу", "mcp__browser__go": "Листаю в браузере", "mcp__browser__tabs": "Смотрю вкладки",
              "mcp__browser__ask_user": "Ждёт тебя в браузере"}


CTX_WINDOW = {m: 1_000_000 for m in MODELS}     # fallback; the result event's modelUsage.contextWindow wins
ACTION_WORDS = (("рендер", "Идёт рендер"), ("render", "Идёт рендер"), ("ffmpeg", "Идёт рендер"),
                ("транскри", "Транскрибирует"), ("whisper", "Транскрибирует"), ("графи", "Создаёт графику"),
                ("титр", "Делает титры"), ("субтитр", "Делает субтитры"), ("план", "Составляет план"),
                ("скачива", "Скачивает"), ("скача", "Скачивает"))
ACTIVE_FORM_HINT = ("В TodoWrite поле activeForm пиши очень коротко, 1–3 слова, в 3-м лице настоящего времени, "
                    "по-русски: «Создаёт графику», «Идёт рендер», «Составляет план», «Транскрибирует».")


def new_run() -> dict:
    return {"action": "", "pct": None, "todos": [], "started": time.time(), "cost": None, "error": None,
            "eta": None, "ctx": None, "limit": None}


VERBS = {"Создаёт": "созда", "Читает": "чита|прочита|прочест", "Анализирует": "анализ|проанализ", "Монтирует": "монтир|смонтир",
         "Нарезает": "нареза|нарез", "Проверяет": "провер", "Изучает": "изуч", "Собирает": "собира|собрать|собер",
         "Экспортирует": "экспорт", "Скачивает": "скачива|скача", "Пишет": "пишу|писать|написа", "Ищет": "ищу|искать|найти|поиск",
         "Составляет": "составл|состав", "Синхронизирует": "синхрон", "Добавляет": "добавл|добав", "Обрабатывает": "обраб",
         "Загружает": "загруж|загруз", "Готовит": "готов|подготов", "Накладывает": "наклад|налож", "Сохраняет": "сохран",
         "Переводит": "перевод|перевест", "Считает": "счита|посчита|подсчит", "Удаляет": "удал", "Обновляет": "обновл|обнов"}
_NOT_VERB = ("план", "графи", "рендер")         # these keyword hits win via ACTION_WORDS before verb conversion


def _verb3(w: str) -> str:
    """'Создаю' / 'Создать' / 'Создание' -> 'Создаёт' (3rd person present). Unknown words are returned as is."""
    low = w.lower()
    for v, stems in VERBS.items():
        if re.match(rf"^({stems})", low):
            return v
    for end, rep in (("ировать", "ирует"), ("ирую", "ирует"), ("ую", "ует"), ("аю", "ает"), ("яю", "яет"),
                     ("ать", "ает"), ("ять", "яет"), ("ить", "ит")):
        if low.endswith(end) and len(low) > len(end) + 2:
            return w[: len(w) - len(end)] + rep
    return w


def _short_action(text: str) -> str:
    """One short present-tense action, 1–3 words: 'Идёт рендер', 'Создаёт графику', 'Составляет план'.
    Claude is asked for exactly this form (ACTIVE_FORM_HINT); this normalises whatever it writes anyway."""
    t = re.sub(r"\s+", " ", (text or "").strip())
    low = t.lower()
    for k, v in ACTION_WORDS:
        if k in low:
            return v
    t = re.split(r"\s+(?:и|а также|или)\s+|\s*[,.:;…(—–]\s*|\s+-\s+", t, maxsplit=1)[0].strip()
    words = t.split()
    if not words:
        return ""
    words[0] = _verb3(words[0])
    words = words[:3]
    while len(words) > 1 and words[-1].lower() in ("по", "в", "во", "на", "с", "со", "для", "из", "к", "у", "о", "об", "от", "до", "за"):
        words.pop()
    out = " ".join(words)
    return out[:1].upper() + out[1:]


def _eta(run: dict) -> None:
    """Seconds left = time per finished plan step × steps left (None until a step is done)."""
    todos = run.get("todos") or []
    done = sum(1 for x in todos if x["status"] == "completed")
    if not todos or not done:
        run["eta"] = None
        return
    if done >= len(todos):
        run["eta"] = 0
        return
    took = max(1.0, time.time() - (run.get("started") or time.time()))
    run["eta"] = round(took / done * (len(todos) - done))


def _usage(run: dict, usage: dict, model: str | None, window: int | None = None) -> None:
    if not isinstance(usage, dict):
        return
    used = sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
    used += int(usage.get("output_tokens") or 0)
    if not used:
        return
    win = window or (run.get("ctx") or {}).get("window") or CTX_WINDOW.get(norm_model(model), 200_000)
    run["ctx"] = {"used": used, "window": win, "pct": round(min(100.0, 100.0 * used / win), 1)}


def parse_questions(inp: dict) -> list[dict]:
    """AskUserQuestion input -> [{header, question, multi, options:[{label, description}]}]."""
    out = []
    for q in (inp or {}).get("questions") or []:
        opts = [{"label": str(o.get("label") or ""), "description": str(o.get("description") or "")}
                for o in q.get("options") or [] if isinstance(o, dict) and o.get("label")]
        if q.get("question"):
            out.append({"header": str(q.get("header") or ""), "question": str(q["question"]),
                        "multi": bool(q.get("multiSelect")), "options": opts})
    return out


def answer_text(questions: list[dict], answers: list) -> str:
    """The user's picks as the next turn's prompt (sent with --resume, so Claude continues the same session)."""
    lines = []
    for q, a in zip(questions, answers):
        picked = a if isinstance(a, list) else [a]
        picked = [str(x).strip() for x in picked if str(x).strip()]
        lines.append(f"{q['question']} → {', '.join(picked) if picked else '(без ответа)'}")
    return "\n".join(lines)


LIMITS = CC / "limits.json"


def parse_limits(info: dict) -> dict:
    """Subscription windows from a stream-json `rate_limit_event` -> {"five_hour": {pct, resets}, "seven_day": {...}}.
    Current CLIs (2.1.259+, seen up to 2.1.318 in public reports) put per-window numbers in
    rate_limit_info.unifiedWindows.{five_hour,seven_day}.{utilization 0..1, resetsAt epoch s}; older ones only send a
    top-level `utilization` (+ rateLimitType) near a warning threshold. Both are read. Undocumented wire format."""
    out = {}
    for k, w in ((info or {}).get("unifiedWindows") or {}).items():
        if k in ("five_hour", "seven_day") and isinstance(w, dict) and isinstance(w.get("utilization"), (int, float)):
            u = float(w["utilization"])
            out[k] = {"pct": round(u * 100 if u <= 1 else u, 1), "resets": w.get("resetsAt")}
    u, kind = (info or {}).get("utilization"), (info or {}).get("rateLimitType")
    if isinstance(u, (int, float)) and kind in ("five_hour", "seven_day") and kind not in out:
        out[kind] = {"pct": round(u * 100 if u <= 1 else u, 1), "resets": info.get("resetsAt")}
    return out


def note_limits(info: dict) -> dict:
    """Remember the plan-wide limits (they are not per chat) in cc/limits.json; returns what was parsed."""
    got = parse_limits(info)
    if got:
        cur = read_json(LIMITS, {}) or {}
        cur.update(got)
        cur["ts"] = time.time()
        CC.mkdir(parents=True, exist_ok=True)
        write_json(LIMITS, cur)
    return got


def limits_now() -> dict:
    """Limits for the UI. A window whose reset time has passed shows 0 % (it really is empty until the next turn) —
    the bars stay instead of vanishing (Dima, 2026-12-08: «лимит просто пропал»)."""
    cur = read_json(LIMITS, {}) or {}
    now = time.time()
    out = {}
    for k in ("five_hour", "seven_day"):
        v = cur.get(k)
        if isinstance(v, dict) and isinstance(v.get("pct"), (int, float)):
            out[k] = {"pct": 0.0, "resets": None} if v.get("resets") and float(v["resets"]) < now else dict(v)
    return out


def remember_limits(lim: dict) -> None:
    """Exact plan numbers from the server (hub) -> cc/limits.json, so they survive a restart / the server going away."""
    got = {k: {"pct": float(v["pct"]), "resets": v.get("resets")} for k, v in (lim or {}).items()
           if k in ("five_hour", "seven_day") and isinstance(v, dict) and isinstance(v.get("pct"), (int, float))}
    if got:
        cur = read_json(LIMITS, {}) or {}
        cur.update(got)
        cur["ts"] = time.time()
        CC.mkdir(parents=True, exist_ok=True)
        write_json(LIMITS, cur)


def _collect_io(ev: dict, io: list[str], cap: int = 200) -> None:
    """Remember what this turn's tools touched (file paths in inputs, tool_result text) for media detection."""
    if len(io) >= cap:
        return
    msg = ev.get("message") or {}
    for part in msg.get("content") or [] if isinstance(msg.get("content"), list) else []:
        if part.get("type") == "tool_use":
            inp = part.get("input") or {}
            for k in ("file_path", "path", "command", "output"):
                if isinstance(inp.get(k), str):
                    io.append(inp[k][:4000])
        elif part.get("type") == "tool_result":
            c = part.get("content")
            if isinstance(c, list):
                c = "\n".join(x.get("text", "") for x in c if isinstance(x, dict))
            if isinstance(c, str):
                io.append(c[-8000:])


def apply_event(chat: dict, run: dict, ev: dict) -> str | None:
    """Fold one `claude -p --output-format stream-json` event into the chat/run. Returns final text on "result".
    run: action (short words), pct/todos/eta from TodoWrite, ctx {used, window, pct} from usage, limit (plan usage %)
    from rate-limit events. chat["question"] is set by an AskUserQuestion tool_use (answered via /api/chat/<id>/answer)."""
    t = ev.get("type")
    if t == "system" and ev.get("subtype") == "init" and ev.get("session_id"):
        chat["session_id"] = ev["session_id"]
        run["action"] = "Начинает"
    elif t == "system" and ev.get("subtype") == "compact_boundary":   # «Сжать» (/compact) or Claude's own auto-compact
        pre = int((ev.get("compact_metadata") or {}).get("pre_tokens") or 0)
        win = (run.get("ctx") or chat.get("ctx") or {}).get("window") or CTX_WINDOW.get(norm_model(chat.get("model")), 200_000)
        run["ctx"], run["compacted"] = None, pre or True
        chat["ctx"] = {"used": 0, "window": win, "pct": 0, "compacted": pre, "ts": time.time()}
        run["action"] = "Сжимает контекст"
    elif t == "assistant":
        msg = ev.get("message") or {}
        _usage(run, msg.get("usage") or {}, chat.get("model"))
        for part in (msg.get("content") or []):
            if part.get("type") == "tool_use":
                name, inp = part.get("name") or "", part.get("input") or {}
                if name == "TodoWrite":
                    todos = [{"text": x.get("content") or x.get("activeForm") or "", "active": x.get("activeForm") or "",
                              "status": x.get("status")} for x in inp.get("todos") or []]
                    run["todos"] = todos
                    if todos:
                        done = sum(1 for x in todos if x["status"] == "completed")
                        run["pct"] = round(100.0 * done / len(todos), 1)
                        # the task plan outlives the turn: the pill above the composer (CC and LAI alike)
                        chat["plan"] = {"todos": todos, "pct": run["pct"], "done": done, "total": len(todos),
                                        "ts": time.time()}
                        cur = next((x for x in todos if x["status"] == "in_progress"), None)
                        if cur:
                            run["action"] = _short_action(cur["active"] or cur["text"]) or run["action"]
                        _eta(run)
                    continue
                if name == "AskUserQuestion":
                    qs = parse_questions(inp)
                    if qs:
                        chat["question"] = {"id": part.get("id"), "questions": qs, "ts": time.time()}
                        chat["status"], chat["status_text"] = "question", "Ждёт ответа"
                        run["action"] = "Ждёт ответа"
                    continue
                what = inp.get("file_path") or inp.get("path") or inp.get("pattern") or inp.get("command") \
                    or inp.get("url") or inp.get("query") or inp.get("description") or ""
                what = Path(what).name if inp.get("file_path") else str(what)
                run["detail"] = (TOOL_WORDS.get(name, name) + (": " + what[:80] if what else "")).strip()
                if not any(x["status"] == "in_progress" for x in run.get("todos") or []):
                    sa = _short_action(what) if name in ("Bash", "PowerShell") else ""
                    run["action"] = sa if sa in {v for _, v in ACTION_WORDS} else TOOL_WORDS.get(name, name)
            elif part.get("type") == "text" and part.get("text", "").strip():
                if not any(x["status"] == "in_progress" for x in run.get("todos") or []):
                    run["action"] = "Пишет ответ"
    elif t == "rate_limit_event":
        lim = note_limits(ev.get("rate_limit_info") or {})
        if lim:
            run["limit"] = lim
    elif t == "result":
        if ev.get("session_id"):
            chat["session_id"] = ev["session_id"]
        run["cost"] = ev.get("total_cost_usd")
        if (chat.get("engine") or "claude") == "claude":
            report_spend(run["cost"], run.get("started"), chat.get("id"))
        mu = next(iter((ev.get("modelUsage") or {}).values()), None) or {}
        if mu.get("contextWindow"):
            run["ctx"] = dict(run.get("ctx") or {"used": 0, "pct": 0}, window=int(mu["contextWindow"]))
            if run["ctx"]["used"]:
                run["ctx"]["pct"] = round(min(100.0, 100.0 * run["ctx"]["used"] / run["ctx"]["window"]), 1)
        if (run.get("ctx") or {}).get("used"):        # outlives the turn: the load signal next to the chat's input
            chat["ctx"] = dict(run["ctx"], ts=time.time())
        run["pct"] = 100.0 if not ev.get("is_error") else run["pct"]
        run["eta"] = 0 if not ev.get("is_error") else None
        if ev.get("is_error"):
            run["error"] = str(ev.get("result") or "ошибка")[:300]
        if chat.get("compacting") and not ev.get("is_error"):   # the «Сжать» turn: no reply bubble, just the line
            chat.pop("compacting", None)
            if not run.get("compacted"):                         # no boundary event seen: assume it worked
                chat["ctx"] = {"used": 0, "window": (chat.get("ctx") or {}).get("window") or 200_000, "pct": 0,
                               "compacted": True, "ts": time.time()}
            return ""
        return str(ev.get("result") or "")
    return None


def is_win(p) -> bool:
    r"""C:\Users\... — a folder on the Windows VM's own disk, not on the Mac."""
    return bool(re.match(r"^[A-Za-z]:[\\/]", str(p or "")))


def guest_path(mac_path: str) -> str:
    r"""How the Windows VM sees a Mac path (Parallels shares "All host disks"):
    ~/Монтаж/Максим -> \\Mac\Home\Монтаж\Максим, /Volumes/UNTITLED/X -> \\Mac\UNTITLED\X, other /... -> \\Mac\AllFiles\..."""
    if not mac_path:
        return ""
    if is_win(mac_path):              # a folder inside Windows itself (imported Claude Code projects): as is
        return str(mac_path)
    p = Path(str(mac_path)).expanduser()
    if not p.is_absolute():
        return ""
    try:
        rel, root = p.relative_to(HOME).parts, "\\\\Mac\\Home"
    except ValueError:
        parts = p.parts
        if len(parts) >= 3 and parts[1] == "Volumes":
            rel, root = parts[3:], "\\\\Mac\\" + parts[2]
        else:
            rel, root = parts[1:], "\\\\Mac\\AllFiles"
    return root + "".join("\\" + x for x in rel)


def effort_args(effort: str | None, ultra: bool = False) -> tuple[list[str], dict[str, str]]:
    """VG effort level + Ultra switch -> (claude CLI args, environment) — see EFFORT_CLI."""
    lvl = EFFORT_CLI.get(effort or "", EFFORT_CLI["high"])
    return ["--effort", "ultracode" if ultra else lvl], {"CLAUDE_CODE_EFFORT_LEVEL": lvl}


def build_command(chat: dict) -> tuple[list[str], dict[str, str]]:
    """The claude call this chat makes on its next turn: (argv, extra environment). Model and effort are read from the
    chat every turn, so a change in the pickers applies to the next message of the same session (--resume)."""
    model = norm_model(chat.get("model"))
    eargs, env = effort_args(chat.get("effort"), bool(chat.get("ultra")))
    cmd = ["claude", "-p", "--output-format", "stream-json", "--verbose", "--model", model] + eargs \
        + ["--permission-mode", PERMISSION_MODE, "--append-system-prompt", ACTIVE_FORM_HINT]
    if chat.get("session_id"):
        cmd += ["--resume", chat["session_id"]]
    return cmd, env


def run_cmd_script(chat: dict, exe: str, cwd_guest: str, prompt_file: str, out_file: str, mcp: str = "") -> str:
    """The Windows batch file ve_llm drops into \\\\Mac\\Home\\.vg_llm\\<id>\\run.cmd for one turn (stdin = prompt)."""
    cmd, env = build_command(chat)
    if mcp:                                  # VG's browser as tools (app/web_mcp.js); «ask_user» may wait ten minutes
        cmd, env = cmd + ["--mcp-config", mcp], {**env, "MCP_TOOL_TIMEOUT": "900000"}
    lines = ["@echo off", "chcp 65001 >nul"]
    lines += [f"set {k}={v}" for k, v in env.items()]
    if cwd_guest:
        lines.append(f'pushd "{cwd_guest}"')
    args = " ".join(a if re.fullmatch(r"[\w.\-]+", a) else f'"{a}"' for a in cmd[1:])
    lines.append(f'"{exe}" {args} < "{prompt_file}" > "{out_file}" 2>&1')
    return "\r\n".join(lines) + "\r\n"


def check_cli_help(help_text: str, version: str = "") -> dict:
    """Startup check (run once the CLI is logged in): does this claude understand our effort levels?
    Feed it the output of `claude --help` (and `claude --version`). Pure function — no VM, no network here."""
    h = help_text or ""
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", version or "")
    ver = tuple(int(x) for x in m.groups()) if m else None
    out = {"effort_flag": "--effort" in h, "stream_json": "stream-json" in h, "resume": "--resume" in h,
           "permission_mode": "--permission-mode" in h and PERMISSION_MODE in h,
           "xhigh": "xhigh" in h, "ultracode": "ultracode" in h or bool(ver and ver >= (2, 1, 203)),
           "ultracode_at_max": bool(ver and ver >= CLI_MIN_ULTRACODE), "version": ".".join(map(str, ver)) if ver else None}
    out["ok"] = out["effort_flag"] and out["stream_json"] and out["resume"] and out["permission_mode"]
    out["levels"] = {k: out["effort_flag"] and (k != "extra" or out["xhigh"]) for k in EFFORTS}
    out["ultra_any_level"] = out["effort_flag"] and out["ultracode"] and out["ultracode_at_max"]
    return out


def verify_cli(vm: str) -> dict:
    """Run `claude --version` + `claude --help` in the guest (through ve_llm: Mac country gate first; nothing is sent to
    Anthropic). Call manually once Claude Code in Windows is logged in:  python -c "from app import cc; print(cc.verify_cli('Windows 11'))"."""
    from . import ve_llm
    info = ve_llm.probe_claude(vm, force=True)
    exe = (info or {}).get("path")
    if not exe:
        return {"ok": False, "error": (info or {}).get("error") or "claude не найден"}
    _, ver = ve_llm.guest(vm, ["cmd", "/c", exe, "--version"], 60)
    _, hlp = ve_llm.guest(vm, ["cmd", "/c", exe, "--help"], 60)
    return check_cli_help(hlp, ver)


# ------------------------------------------------------------------ Claude Code sessions inside the VM
_ops_lock = threading.RLock()
_ops_kick = threading.Event()


def queue_ops(chats: list[dict], op: str) -> int:
    """Remember what to do with these chats' Claude Code sessions (only chats that have one). Chats imported from
    Windows are left alone: their session files are the originals of the Claude app there."""
    new = [{"op": op, "session_id": c["session_id"], "cwd": c.get("cwd"), "chat": c["id"], "ts": time.time(), "tries": 0}
           for c in chats if c.get("session_id") and not c.get("imported")]
    if not new:
        return 0
    with _ops_lock:
        ops = read_json(OPS, [])
        ops = [o for o in (ops if isinstance(ops, list) else []) if o["session_id"] not in {n["session_id"] for n in new}]
        ops += new                      # the latest wish for a session wins (archive -> restore -> delete)
        CC.mkdir(parents=True, exist_ok=True)
        write_json(OPS, ops)
    _ops_kick.set()
    return len(new)


SESSION_PS = r"""
$ProgressPreference = 'SilentlyContinue'
$root = Join-Path $env:USERPROFILE '.claude\projects'
$arch = Join-Path $env:USERPROFILE '.claude\projects-archive'
$sid = '__SID__'; $op = '__OP__'
$from = if ($op -eq 'restore') { $arch } else { $root }
$hits = @(Get-ChildItem $from -Recurse -File -Filter "$sid.jsonl" -ErrorAction SilentlyContinue)
foreach ($f in $hits) {
  $dir = $f.Directory; $side = Join-Path $dir.FullName $sid      # subagent transcripts live in <sid>\ next to it
  if ($op -eq 'delete') {
    Remove-Item -LiteralPath $f.FullName -Force
    if (Test-Path $side) { Remove-Item -LiteralPath $side -Recurse -Force }
  } else {
    $to = Join-Path $(if ($op -eq 'restore') { $root } else { $arch }) $dir.Name
    New-Item -ItemType Directory -Force -Path $to | Out-Null
    Move-Item -LiteralPath $f.FullName -Destination $to -Force
    if (Test-Path $side) { Move-Item -LiteralPath $side -Destination $to -Force }
  }
}
"VG_SESSION $op $($hits.Count)"
"""


def _session_op(vm: str, o: dict) -> bool:
    """True when done (or nothing to do). Raises/false when the guest is not reachable now."""
    from . import ve_llm
    sid = re.sub(r"[^0-9A-Za-z_-]", "", str(o.get("session_id") or ""))
    if not sid or o.get("op") not in ("delete", "archive", "restore"):
        return True
    rc, out = ve_llm.guest_ps(vm, SESSION_PS.replace("__SID__", sid).replace("__OP__", o["op"]), 60)
    return bool(re.search(r"VG_SESSION \w+ \d+", out))


def apply_ops() -> int:
    """Try the queued session operations now. Never starts the VM; never runs anything without the CA gate."""
    from . import ve_llm
    with _ops_lock:
        ops = read_json(OPS, [])
        if not isinstance(ops, list) or not ops:
            return 0
        ok, country = ve_llm.gate(force=True)
        if not ok:
            return 0
        vm = ve_llm.vm_pick(None)
        if not vm or vm.get("state") != "running":
            return 0
        left, done = [], 0
        for o in ops:
            try:
                good = _session_op(vm["name"], o)
            except ve_llm.VpnBlocked:
                left.append(o)
                continue
            except Exception as e:  # noqa: BLE001
                log("[cc] session op failed:", o.get("op"), o.get("session_id"), e)
                good = False
            if good:
                done += 1
                log("[cc] session", o["op"], o["session_id"])
            else:
                o["tries"] = int(o.get("tries") or 0) + 1
                left.append(o)
        write_json(OPS, left)
        return done


def _ops_loop() -> None:
    while True:
        _ops_kick.wait(OPS_EVERY)
        _ops_kick.clear()
        try:
            apply_ops()
        except Exception as e:  # noqa: BLE001
            log("[cc] ops loop:", e)


IMPORT = CC / "import_pending.json"


def import_bundle(b: dict) -> dict:
    """Claude Code chats from Windows (Dima, 2026-12-06): {"projects": [{key,name,path}], "chats": [{session_id,
    project_key,title,cwd,model,created,updated,messages:[{role,text,ts}]}]} -> VG projects + chats. The chats keep their
    session_id and their Windows folder as cwd, so the next message resumes the same Claude Code session in the VM.
    Idempotent: a session already in VG is skipped."""
    with _lock:
        s = load()
        have = {c.get("session_id") for c in s["chats"] if c.get("session_id")}
        pids, added = {}, 0
        for p in b.get("projects") or []:
            hit = next((x for x in s["projects"] if x["path"] == p["path"]), None)
            if not hit:
                hit = {"id": _id("p"), "name": p.get("name") or Path(p["path"].replace("\\", "/")).name, "path": p["path"],
                       "parent": None, "created": time.time(), "open": False}
                s["projects"].append(hit)
            pids[p.get("key")] = hit["id"]
        for c in b.get("chats") or []:
            sid = c.get("session_id")
            if not sid or sid in have or not c.get("messages"):
                continue
            cid = _id("c")
            first = next((m["text"] for m in c["messages"] if m.get("role") == "user"), "")
            now = time.time()
            msgs = [{"id": f"m{cid[1:]}{i:04d}", "role": m["role"], "text": m.get("text") or "",
                     **({"files": []} if m["role"] == "user" else {}), "ts": m.get("ts") or now}
                    for i, m in enumerate(c["messages"]) if m.get("role") in ("user", "assistant")]
            save_messages(cid, msgs)
            s["chats"].append({"id": cid, "title": (c.get("title") or title_from(first))[:80],
                               "project": pids.get(c.get("project_key")), "cwd": c.get("cwd"), "engine": "claude",
                               "device": "mac", "model": norm_model(c.get("model")), "effort": "high", "ultra": False,
                               "created": c.get("created") or now, "updated": c.get("updated") or now,
                               "session_id": sid, "status": "done", "status_text": "", "run": None,
                               "imported": "windows", "opened": now})
            have.add(sid)
            added += 1
        save(s)
        return {"projects": len(pids), "chats": added}


def import_pending() -> None:
    """A bundle dropped at cc/import_pending.json is merged once at startup and renamed to import_done.json."""
    if not IMPORT.exists():
        return
    try:
        r = import_bundle(json.loads(IMPORT.read_text(encoding="utf-8")))
        IMPORT.replace(IMPORT.with_name("import_done.json"))
        log("[cc] imported Claude Code chats:", r)
    except Exception as e:  # noqa: BLE001
        log("[cc] import failed:", e)


WAIT_EVERY = 10.0         # how often a message parked on «Жду VPN …» checks again (Dima, 2026-12-08)
_wait_th: dict = {"t": None}


def _wait_ready(kind: str, chat: dict | None = None) -> bool:
    """vm_vpn: Windows runs and exits through CA/US (checked inside Windows); pc_vpn: the PC's sandbox VPN is up."""
    if kind == "turn":                 # _wait_loop itself looks whether the answer before is over
        return True
    if kind == "login":
        from . import cc_mirror
        return cc_mirror.signed_in()
    if kind in ("vm_vpn", "vm_off"):
        from . import ve_llm
        vm = ve_llm.vm_pick() or {}
        return vm.get("state") == "running" and ve_llm.gate(force=False, vm=vm["name"])[0]
    if kind == "away":                 # Windows is off and the server was not ready: whichever comes first
        from . import cc_away
        return cc_away.ready()
    if kind == "back":                 # Windows is on again: the answers from the server are being added to the conversation
        from . import cc_away
        return cc_away.settled(chat or {})
    if kind == "app":                  # the Claude app was working in this chat (app/cc_mirror.py); run_turn looks again
        from . import cc_mirror
        return not cc_mirror.busy(chat or {})
    if kind == "pc_vpn":
        from . import pc_remote
        h = pc_remote.health(max_age=8)
        return bool(h.get("online") and (h.get("cc") or {}).get("ok"))
    return False


def _wait_loop() -> None:
    """Messages parked until a VPN is there (chat["wait"]): sent as soon as it is. Claude never starts before."""
    while True:
        time.sleep(WAIT_EVERY)
        try:
            parked = [c for c in load()["chats"] if c.get("wait") and (c.get("status") == "waiting_backend" or c["wait"] == "turn")
                      and c.get("pending") and not c.get("archived")]
            ready: dict[str, bool] = {}
            for c in parked:
                kind = c["wait"]
                k = f"{kind}:{c['id']}" if kind in ("app", "back") else kind         # each chat on its own
                if k not in ready:
                    try:
                        ready[k] = _wait_ready(kind, c)
                    except Exception as e:  # noqa: BLE001
                        log("[cc] wait check:", k, e)
                        ready[k] = False
                t = _running.get(c["id"])
                if ready[k] and not (t and t.is_alive()):
                    log("[cc] VPN is there, sending", c["id"], k)
                    _update_chat(c["id"], lambda x: x.update(wait=None))
                    start_turn(c["id"])
        except Exception as e:  # noqa: BLE001
            log("[cc] wait loop:", e)


def _ensure_waiter() -> None:
    t = _wait_th["t"]
    if not (t and t.is_alive()):
        _wait_th["t"] = threading.Thread(target=_wait_loop, name="cc-wait", daemon=True)
        _wait_th["t"].start()


def default_engine() -> str:
    """The AI the app opens on: the first one that is on and ready, by the order in Settings → Персонализация — the same
    pick as cc.js load(). It used to be LAI here and the page switched to Claude Code half a second later (2026-12-12)."""
    from . import local_llm, prefs
    p = prefs.load()
    for k in p["order"]["ai"]:
        eng = prefs.ENGINE_KEY.get(k)                # None: IMG is its own mode
        if not eng or not p["engines"].get(k):
            continue
        try:
            if eng == "claude":
                ok = claude_ok()
            elif eng == "local":
                ok = bool(local_installed()) and local_llm.VENV_PY.exists()
            else:
                g = cli_mod(eng).public()
                ok = g["installed"] and g["logged_in"]
        except Exception as e:  # noqa: BLE001
            log(f"[cc] default engine {eng}:", e)
            ok = False
        if ok:
            return eng
    return "claude"


def start() -> None:
    from . import cc_models
    cc_models.start()              # before the chats are read: a pick newer than this code must survive
    import_pending()
    threading.Thread(target=_ops_loop, name="cc-ops", daemon=True).start()
    _ensure_waiter()
    try:
        from . import ve_guard
        ve_guard.boot()            # a kill-switch trip left over from the last run: keep watching for CA, then restore
    except Exception as e:  # noqa: BLE001
        log("[cc] guard boot:", e)
    try:
        prune_plain_chats()
    except Exception as e:  # noqa: BLE001
        log("[cc] prune:", e)
    if read_json(OPS, []):
        _ops_kick.set()
    try:
        from . import cc_mirror
        cc_mirror.start()          # the chats of the Claude app in the VM and VG's are one list
    except Exception as e:  # noqa: BLE001
        log("[cc] mirror:", e)
    try:
        from . import local_llm
        local_llm.kill_stale()     # a model server left behind by a crashed VG
        first = default_engine()
        with _lock:                # local turns can't survive a restart: say so instead of spinning forever
            st = load()
            st["settings"]["engine"] = first
            hit = [c for c in st["chats"] if (c.get("engine") == "local" or c.get("device") == "pc") and c.get("status") == "running"]
            for c in hit:
                c["status"], c["status_text"] = "error", "Прервано: VG был закрыт"
            save(st)
    except Exception as e:  # noqa: BLE001
        log("[cc] local boot:", e)


def _drop_chats(s: dict, ids: set[str]) -> list[dict]:
    gone = [c for c in s["chats"] if c["id"] in ids]
    s["chats"] = [c for c in s["chats"] if c["id"] not in ids]
    for c in gone:
        for f in (f"{c['id']}.json", f"{c['id']}.local.json"):      # + the local engine's transcript
            try:
                (CHATS / f).unlink()
            except OSError:
                pass
    return gone


def prune_plain_chats(now: float | None = None) -> int:
    """Delete plain chats (no project) not opened for PLAIN_CHAT_DAYS (their Claude sessions are queued for deletion
    like a manual delete). Project chats are never touched. Returns how many went."""
    now = now or time.time()
    cut = now - PLAIN_CHAT_DAYS * 86400
    with _lock:
        s = load()
        old = {c["id"] for c in s["chats"] if not c.get("project") and not c.get("src")       # imported: never
               and c.get("status") not in ("running", "question")
               and (c.get("opened") or c.get("updated") or c.get("created") or now) < cut}
        if not old:
            return 0
        gone = _drop_chats(s, old)
        save(s)
    queue_ops([c for c in gone if c.get("session_id")], "delete")
    log("[cc] pruned", len(gone), f"plain chats unopened for {PLAIN_CHAT_DAYS}+ days")
    return len(gone)


# ------------------------------------------------------------------ API
@bp.get("/api/models")
def api_models():
    return jsonify(ok=True, model_list=[{"key": k, "label": l, "note": n} for k, l, n in MODEL_LIST])


@bp.post("/api/claude-login")
def api_claude_login():
    from . import cc_mirror
    try:
        cc_mirror.login_window()
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, error=str(e)[:200])
    return jsonify(ok=True)


@bp.get("/api/state")
def api_state():
    return jsonify(ok=True, **public(load()))


@bp.get("/api/chat/<cid>")
def api_chat(cid):
    s = load()
    c = _chat(s, cid)
    if not c:
        return jsonify(ok=False, error="Чат не найден"), 404
    if time.time() - (c.get("opened") or 0) > 3600:      # «last opened» for the plain-chat retention (hourly is enough)
        c = _update_chat(cid, lambda x: x.update(opened=time.time())) or c
    return jsonify(ok=True, chat=c, messages=msgs_out(c, messages(cid)))


# ---- LAI: per-chat pinned rules («Правила чата») + pinned base files (paths; read on demand, never injected whole)
RULES_MAX = 3000           # characters (~1K tokens) — always in the prompt, never trimmed, so it must stay small
RULES_FILES = 8


def clean_rules(text, files) -> dict:
    t = str(text or "").strip()[:RULES_MAX]
    fs, seen = [], set()
    for f in files or []:
        f = _norm(str(f or "").strip()) if str(f or "").strip() else ""
        if f and f not in seen:
            seen.add(f)
            fs.append(f)
    return {"text": t, "files": fs[:RULES_FILES], "updated": time.time()}


def add_note(cid: str, text: str, kind: str = "note") -> None:
    """A subtle line in the conversation (rules updated, earlier turns folded) — UI only, never sent to a model."""
    msgs = messages(cid)
    msgs.append({"id": _id("m"), "role": "note", "kind": kind, "text": text, "ts": time.time()})
    save_messages(cid, msgs)


@bp.route("/api/chat/<cid>/rules", methods=["GET", "POST"])
def api_chat_rules(cid):
    s = load()
    c = _chat(s, cid)
    if not c:
        return jsonify(ok=False, error="Чат не найден"), 404
    if request.method == "POST":
        b = request.get_json(silent=True) or {}
        old = c.get("rules") or {}
        files = b["files"] if "files" in b else old.get("files") or []
        if b.get("pin"):
            files = list(files) + [b["pin"]]
        r = clean_rules(b["text"] if "text" in b else old.get("text"), files)
        if b.get("pin") and _norm(b["pin"]) not in r["files"]:
            return jsonify(ok=False, error=f"Закрепить можно до {RULES_FILES} файлов")
        c = _update_chat(cid, lambda x: x.update(rules=r)) or c
    return jsonify(ok=True, rules=c.get("rules") or {"text": "", "files": []}, chat=c)


CONTINUE_WORD = re.compile(r"^\s*(продолж\w*|дальше|давай дальше|go on|continue)[\s.!…]*$", re.I)


@bp.post("/api/settings")
def api_settings():
    b = request.get_json(silent=True) or {}
    s = load()
    st = s["settings"]
    c = _chat(s, b.get("chat"))
    from . import setup
    if b.get("engine") == "claude" and not claude_ok():
        return jsonify(ok=False, error="Claude Code: подключи сервер по коду (шестерёнка → Сервер)")
    if b.get("device"):                                  # the «Авто / Комп / Mac» chip next to the project
        from . import devices
        p = read_json(devices.F, {})
        if b["device"] == "auto" or b["device"] in devices.known():
            p.setdefault("route", {})["cc"] = b["device"]
            write_json(devices.F, p)
    if b.get("engine") in ENGINES and not c:
        old = st.get("engine") or "claude"
        if b["engine"] != old:                     # each AI keeps its own projects: remember / restore the selection
            sel = st.setdefault("sel", {})
            sel[old] = {"project": st.get("project"), "cwd": st.get("cwd")}
            nxt = sel.get(b["engine"]) or {}
            p = _proj(s, nxt.get("project"))
            if p and proj_engine(p) == b["engine"] and not p.get("archived"):
                st["project"], st["cwd"] = p["id"], p["path"]
            else:
                st["project"], st["cwd"] = None, nxt.get("cwd") if nxt.get("cwd") and not nxt.get("project") else str(HOME)
        st["engine"] = b["engine"]
        if b["engine"] == "local" and st.get("local_model") in local_installed():
            from . import local_llm
            local_llm.warm(st["local_model"])      # load while the user types; the idle timer still applies
    if engine_of(c, st) == "local":
        from . import local_llm
        if b.get("model") in local_llm.CATALOG:
            changed = b["model"] != ((c or {}).get("model") or st.get("local_model"))
            st["local_model"] = b["model"]     # remembered: new local chats start with the last picked model
            if c:
                c["model"] = b["model"]
            if changed and b["model"] in local_installed() and not (c and c.get("status") == "running"):
                local_llm.warm(b["model"])      # one model in memory: loading this one unloads the other
        if b.get("effort") in local_llm.EFFORTS:
            st["local_effort"] = b["effort"]
            if c:
                c["effort"] = b["effort"]
        c = None                                   # Claude-only keys below don't apply
        b = {k: v for k, v in b.items() if k not in ("model", "effort", "ultra")}
    elif engine_of(c, st) in CLI:
        e = engine_of(c, st)
        if b.get("model") in [m["key"] for m in cli_mod(e).models()]:
            st[f"{e}_model"] = b["model"]
            if c:
                c["model"] = b["model"]
        c = None
        b = {k: v for k, v in b.items() if k not in ("model", "effort", "ultra")}
    if b.get("model") in MODELS:
        st["model"] = b["model"]
    if b.get("effort") in EFFORTS:
        st["effort"] = b["effort"]
    if "ultra" in b:
        st["ultra"] = bool(b["ultra"])
    if c:                    # an open chat takes the new model/effort/ultra for its next turn (claude --resume ...)
        for k, allowed in (("model", MODELS), ("effort", EFFORTS)):
            if b.get(k) in allowed:
                c[k] = b[k]
        if "ultra" in b:
            c["ultra"] = bool(b["ultra"])
    if b.get("plain"):                 # a plain chat: no project, the whole home folder
        st["project"], st["cwd"] = None, str(HOME)
    elif "project" in b:
        p = _proj(s, b.get("project"))
        st["project"] = p["id"] if p else None
        if p:
            st["cwd"] = p["path"]
    if b.get("cwd"):
        st["cwd"] = _norm(b["cwd"])
        hit = next((p for p in s["projects"] if p["path"] == st["cwd"] and proj_engine(p) == (st.get("engine") or "claude")), None)
        st["project"] = hit["id"] if hit else None
    save(s)
    return jsonify(ok=True, **public(s))


@bp.post("/api/project")
def api_project():
    """Create a project: a name under a parent project (a sub-folder is made) or an existing folder (path)."""
    b = request.get_json(silent=True) or {}
    s = load()
    name = re.sub(r"[/:\\]+", " ", str(b.get("name") or "")).strip()
    if guest() and (b.get("engine") or s["settings"].get("engine") or "claude") == "claude":
        from . import hub                          # a paired device: projects live on the server, in its folder
        if not name:
            return jsonify(ok=False, error="Назови проект")
        try:
            name = hub.mkproj(name)
        except hub.HubError as e:
            return jsonify(ok=False, error=str(e))
        _hubp["t"] = 0.0
        hub_projects(s, 0)
        p = next((x for x in s["projects"] if x.get("path") == HUB_PREFIX + name), None)
        if p:
            s["settings"]["project"], s["settings"]["cwd"] = p["id"], p["path"]
        save(s)
        return jsonify(ok=True, project=p, **public(s))
    parent = _proj(s, b.get("parent"))
    path = str(b.get("path") or "").strip()
    if path:
        path = _norm(path)
        if not Path(path).is_dir():
            return jsonify(ok=False, error="Папка не найдена")
        name = name or Path(path).name
        if not parent:   # an existing folder inside a known project becomes its child
            eng0 = b.get("engine") if b.get("engine") in ENGINES else (s["settings"].get("engine") or "claude")
            parent = max((p for p in s["projects"] if path.startswith(p["path"].rstrip("/") + "/") and proj_engine(p) == eng0),
                         key=lambda p: len(p["path"]), default=None)
    else:
        if not name:
            return jsonify(ok=False, error="Назови проект")
        base = Path(parent["path"]) if parent else Path(s["settings"].get("root") or DEFAULT_ROOT).parent
        path = _norm(base / name)
        try:
            Path(path).mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return jsonify(ok=False, error=f"Не создал папку: {e}")
    eng = b.get("engine") if b.get("engine") in ENGINES else (s["settings"].get("engine") or "claude")
    # each engine keeps its own project list (the same folder may be a project in several); untagged = Claude Code
    if any(p["path"] == path and proj_engine(p) == eng for p in s["projects"]):
        return jsonify(ok=False, error="Такой проект уже есть")
    p = {"id": _id("p"), "name": name, "path": path, "parent": parent["id"] if parent else None,
         "created": time.time(), "open": True, "engine": eng}
    s["projects"].append(p)
    if parent:
        parent["open"] = True
    save(s)
    log("[cc] project", name, path)
    return jsonify(ok=True, project=p, **public(s))


@bp.post("/api/project/<pid>/<action>")
def api_project_action(pid, action):
    b = request.get_json(silent=True) or {}
    s = load()
    p = _proj(s, pid)
    if not p:
        return jsonify(ok=False, error="Проект не найден"), 404
    if action == "toggle":
        p["open"] = not p.get("open", True) if "open" not in b else bool(b["open"])
    elif action == "rename":
        n = str(b.get("name") or "").strip()
        if n:
            p["name"] = n           # only the label; the folder on disk stays as is
    elif action == "reveal":
        if p.get("hub"):
            return jsonify(ok=False, error="Этот проект лежит на сервере")
        if is_win(p["path"]):
            return jsonify(ok=False, error="Эта папка внутри Windows: " + p["path"])
        if not Path(p["path"]).is_dir():
            return jsonify(ok=False, error="Папки нет на диске: " + _short(p["path"]))
        _mac_open([p["path"]])
        return jsonify(ok=True, **public(s))
    elif action == "rebind":   # new folder for new chats; old chats keep theirs (their sessions live there)
        path = _norm(b.get("path") or "")
        if not path or not Path(path).is_dir():
            return jsonify(ok=False, error="Папка не найдена")
        if any(x["path"] == path and x["id"] != pid for x in s["projects"]):
            return jsonify(ok=False, error="Эта папка уже у другого проекта")
        if s["settings"].get("project") == pid:
            s["settings"]["cwd"] = path
        p["path"] = path
    elif action in ("archive", "restore"):
        tree = _descendants(s, pid)
        arch = action == "archive"
        for x in s["projects"]:
            if x["id"] in tree:
                x["archived"] = arch
        chats = [c for c in s["chats"] if c.get("project") in tree]
        for c in chats:
            c["archived"] = arch
        queue_ops(chats, action)
        up = p.get("parent")
        while not arch and up:                       # a restored sub-project needs its parents visible
            par = _proj(s, up)
            if not par:
                break
            par["archived"] = False
            up = par.get("parent")
        if arch and s["settings"].get("project") in tree:
            s["settings"]["project"] = None
    elif action == "delete":   # forget the project, its sub-projects and their chats (+ sessions); files stay
        tree = _descendants(s, pid)
        s["projects"] = [x for x in s["projects"] if x["id"] not in tree]
        gone = _drop_chats(s, {c["id"] for c in s["chats"] if c.get("project") in tree})
        queue_ops(gone, "delete")
        if s["settings"].get("project") in tree:
            s["settings"]["project"] = None
    save(s)
    return jsonify(ok=True, **public(s))


@bp.post("/api/<any(grok, codex):eng>/<action>")
def api_cli(eng: str, action: str):
    """GROK / Codex tab, setup screen: install the CLI, or open Terminal for `<cli> login` (the user signs in themselves)."""
    m = cli_mod(eng)
    try:
        if action == "install":
            m.install()
        elif action == "login":
            m.login()
        elif action == "check":
            m.logged_in(force=True)
            if hasattr(m, "about"):
                m.about(force=True)
        elif action == "relogin" and hasattr(m, "relogin"):
            m.relogin()
        elif action == "apikey":               # the user's own API key, typed into VG (pay per request)
            m.set_api_key(str((request.get_json(silent=True) or {}).get("key") or ""))
        else:
            return jsonify(ok=False, error="нет такого действия"), 404
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, error=str(e), **{eng: m.public()})
    return jsonify(ok=True, **{eng: m.public()})


@bp.post("/api/send")
def api_send():
    """Store a user message (new chat if no id). Claude is not called yet: the chat waits for the backend."""
    b = request.get_json(silent=True) or {}
    text = str(b.get("text") or "").strip()
    files = [str(f) for f in (b.get("files") or []) if f]
    if not text and not files:
        return jsonify(ok=False, error="Пустое сообщение")
    s = load()
    st = s["settings"]
    c = _chat(s, b.get("chat"))
    now = time.time()
    if not c:
        up = _chat(s, b.get("parent"))               # a chat inside a chat: the same AI, project and folder
        if up:
            b = {**b, "engine": engine_of(up), "project": up.get("project"), "cwd": up.get("cwd"),
                 "device": up.get("device") if up.get("device") in ("mac", "pc") else b.get("device")}
        proj = _proj(s, b.get("project") if "project" in b else st.get("project"))
        eng = b.get("engine") if b.get("engine") in ENGINES else st.get("engine", "claude")
        if proj and proj_engine(proj) != eng:           # another AI's project: this one doesn't see it
            proj = None
        cwd = _norm(b.get("cwd") or (proj or {}).get("path") or st.get("cwd") or DEFAULT_ROOT)
        from . import setup
        if eng == "claude" and not claude_ok():
            return jsonify(ok=False, error="Claude Code: подключи сервер по коду (шестерёнка → Сервер)")
        if not engine_on(eng) and b.get("engine") not in ENGINES:     # stored engine got turned off -> first one left
            eng = next((e["key"] for e in _engines_public()["engines"] if e["key"] in ENGINES), eng)
        if not engine_on(eng):
            return jsonify(ok=False, error="Этот ИИ выключен в настройках (шестерёнка → Режимы)")
        if eng in CLI:
            g = cli_mod(eng).public()
            if not (g["installed"] and g["logged_in"]):
                return jsonify(ok=False, error=f"{CLI[eng]['name']} не подключён: вкладка {CLI[eng]['tab']} → «Подключить»")
            c = {"id": _id("c"), "title": title_from(text or Path(files[0]).name), "project": proj["id"] if proj else None,
                 "cwd": cwd, "engine": eng, "model": st.get(f"{eng}_model") or "default", "effort": None, "ultra": False,
                 "device": "mac", "created": now, "updated": now, "session_id": None, "status": "waiting_backend",
                 "status_text": CLI[eng]["wait"], "run": None}
        elif eng == "local":
            from . import local_llm
            lm = b.get("model") if b.get("model") in local_llm.CATALOG else st.get("local_model") or "gpt-oss-20b"
            if lm not in local_installed():
                return jsonify(ok=False, error="Локальная модель ещё не скачана")
            c = {"id": _id("c"), "title": title_from(text or Path(files[0]).name), "project": proj["id"] if proj else None,
                 "cwd": cwd, "engine": "local", "model": lm,
                 "effort": b.get("effort") if b.get("effort") in local_llm.EFFORTS else st.get("local_effort", "medium"),
                 "ultra": False, "created": now, "updated": now, "session_id": None, "status": "waiting_backend",
                 "status_text": WAITING_LOCAL, "run": None}
        else:
            gst = guest()
            if gst:                                      # paired device: only its server projects, chats run there
                if proj and not proj.get("hub"):
                    proj = None
                cwd = proj["path"] if proj else HUB_PREFIX
            c = {"id": _id("c"), "title": title_from(text or Path(files[0]).name), "project": proj["id"] if proj else None,
                 "cwd": cwd, "engine": "claude",
                 "device": "hub" if gst else "mac" if is_win(cwd) else _pick_device(b.get("device")),
                 "model": b.get("model") if b.get("model") in MODELS else st["model"],
                 "effort": b.get("effort") if b.get("effort") in EFFORTS else st["effort"],
                 "ultra": bool(b["ultra"]) if "ultra" in b else bool(st.get("ultra")),
                 "created": now, "updated": now, "session_id": None, "status": "waiting_backend",
                 "status_text": WAITING_HUB if gst else WAITING, "run": None}
        if up:
            c["parent"] = up["id"]
            c["brief"] = True
        s["chats"].append(c)
    if engine_of(c) == "claude" and c.get("device") != "hub":
        from . import setup
        over = setup.owner() and owner_over()
        if over:
            return jsonify(ok=False, error=over)
    msgs = messages(c["id"])
    msg = {"id": _id("m"), "role": "user", "text": text, "files": files, "ts": now}
    rp = make_reply(msgs, b.get("reply"))
    if rp:
        msg["reply"] = rp
    if c.get("limit_hit") and not files and CONTINUE_WORD.match(text or ""):
        msg["kind"] = "continue"       # typed «продолжай» after the LAI step limit = the «Продолжить» button
    prev = next((m for m in msgs if m["id"] == c.get("pending")), None) if c.get("pending") else None
    if prev and engine_of(c) != "local":       # still in the queue (Windows off, no VPN): the next turn takes them all
        msg["with"] = [*(prev.get("with") or []), prev["id"]]
    msgs.append(msg)
    t = _running.get(c["id"])
    if t and t.is_alive() and engine_of(c) != "local":
        c["wait"] = "turn"             # typed while Claude answers: goes right after this answer (_wait_loop)
        _ensure_waiter()
    c["updated"] = now
    c["status"], c["status_text"] = "waiting_backend", _waiting(c)
    c["pending"] = msg["id"]           # the message the backend will pick up once claude is wired
    c.pop("compacting", None)          # a «Сжать» that failed must not swallow this reply
    save_messages(c["id"], msgs)
    save(s)
    log("[cc] message stored", c["id"], len(text), "chars,", len(files), "files")
    if AUTO_RUN:
        start_turn(c["id"])
    return jsonify(ok=True, chat=c, messages=msgs_out(c, msgs), **public(s))


HIDDEN_KEEP = {"figma": 30 * 86400}       # kinds with their own list of chats: a month after the last turn, not a day


def hidden_turn(text: str, files: list[str] | None = None, model: str = "sonnet", effort: str = "low",
                kind: str = "tr", engine: str = "claude", cid: str | None = None, title: str = "Перевод") -> str:
    """One AI turn for a tool (the translator 2026-12-09; the SP board's chat 2026-12-21, any engine) through the same
    routes as CC — the VM, the PC or the owner's server for a paired device — with its VPN gates and per-actor limits.
    The chat is hidden from the CC lists and removed a day later. `cid` = a follow-up in that hidden chat (same session).
    Returns the chat id; poll hidden_result()."""
    engine = engine if engine in ENGINES else "claude"
    if engine == "claude" and not claude_ok():
        raise RuntimeError("Claude Code не подключён: шестерёнка → Сервер, или настрой Windows / комп")
    if engine in CLI:
        g = cli_mod(engine).public()
        if not (g["installed"] and g["logged_in"]):
            raise RuntimeError(f"{CLI[engine]['name']} не подключён: вкладка {CLI[engine]['tab']} → «Подключить»")
    s = load()
    now = time.time()
    s["chats"] = [c for c in s["chats"] if not c.get("hidden") or now - (
        c.get("updated") or 0 if c["hidden"] in HIDDEN_KEEP else c.get("created") or 0) < HIDDEN_KEEP.get(c["hidden"], 86400)]
    gst = guest()
    if engine == "claude" and not gst and setup_owner_over():
        raise RuntimeError(setup_owner_over())
    if engine == "local":
        from . import local_llm
        model = model if model in local_llm.CATALOG else s["settings"].get("local_model") or "gpt-oss-20b"
        if model not in local_installed():
            raise RuntimeError("Локальная модель ещё не скачана")
        effort = effort if effort in local_llm.EFFORTS else "medium"
    elif engine in CLI:
        model = model if model in [m["key"] for m in cli_mod(engine).models()] else "default"
        effort = effort if engine == "codex" and effort in ("low", "medium", "high") else None
    else:
        model = model if model in MODELS else s["settings"]["model"]
        effort = effort if effort in EFFORTS else None
    msg = {"id": _id("m"), "role": "user", "text": text, "files": list(files or []), "ts": now}
    c = _chat(s, cid) if cid else None
    if c and c.get("hidden") == kind and engine_of(c) == engine and c.get("status") not in ("running", "waiting_backend"):
        c.update(model=model, effort=effort, updated=now, status="waiting_backend", status_text="", pending=msg["id"])
        msgs = messages(c["id"]) + [msg]
    else:
        c = {"id": _id("c"), "title": title, "project": None, "cwd": HUB_PREFIX if gst and engine == "claude" else str(HOME),
             "engine": engine, "device": ("hub" if gst else _pick_device("auto")) if engine == "claude" else "mac",
             "model": model, "effort": effort, "ultra": False, "hidden": kind,
             "created": now, "updated": now, "session_id": None, "status": "waiting_backend", "status_text": "", "run": None}
        c["pending"] = msg["id"]
        s["chats"].append(c)
        msgs = [msg]
    save_messages(c["id"], msgs)
    save(s)
    start_turn(c["id"])
    return c["id"]


def setup_owner_over() -> str | None:
    from . import setup
    return owner_over() if setup.owner() else None


def compact_chat(s: dict, c: dict) -> list[dict]:
    """«Сжать контекст»: Claude Code's own /compact as this chat's next turn. Returns the messages; ValueError = why not."""
    if engine_of(c) != "claude" or not c.get("session_id"):
        raise ValueError("Сжимать пока нечего")
    if c.get("status") in ("running", "question") or c.get("pending"):
        raise ValueError("Дождись, пока Claude закончит ход")
    now = time.time()
    msgs = messages(c["id"])
    m = {"id": _id("m"), "role": "user", "text": "/compact", "files": [], "ts": now, "kind": "compact"}
    msgs.append(m)
    save_messages(c["id"], msgs)
    c.update(pending=m["id"], compacting=True, updated=now, status="waiting_backend", status_text=_waiting(c))
    save(s)
    if AUTO_RUN:
        start_turn(c["id"])
    return msgs


def hidden_compact(cid: str) -> None:
    """The same for a hidden_turn chat (the bar in Figma); poll hidden_result() until it is done."""
    s = load()
    c = _chat(s, cid)
    if not c or not c.get("hidden"):
        raise ValueError("Сжимать пока нечего")
    compact_chat(s, c)


def hidden_drop(cid: str) -> None:
    """Delete a hidden chat with its Claude session (a chat deleted in the Figma bar). A running one stays till it expires."""
    s = load()
    c = _chat(s, cid)
    if not c or not c.get("hidden") or c.get("status") in ("running", "question") or c.get("pending"):
        return
    queue_ops(_drop_chats(s, {cid}), "delete")
    save(s)


def limits_view() -> dict:
    """The plan bars as in CC's side panel: a paired device sees its own share, the owner his own."""
    lim = guest_limits() if guest() else owner_limits()
    return {k: {"pct": v.get("pct"), "resets": v.get("resets")} for k, v in lim.items() if k in ("five_hour", "seven_day") and isinstance(v, dict)}


def hidden_ctx(cid: str | None) -> dict | None:
    """How full a hidden chat's context is: {used, window, pct[, compacted]}; live while a turn runs."""
    c = _chat(load(), cid) if cid else None
    if not c:
        return None
    live = (c.get("run") or {}).get("ctx") or {}
    return live if live.get("used") else c.get("ctx") or None


def hidden_result(cid: str) -> dict:
    """{state: running|done|error|waiting, text, error, why} of a hidden_turn chat."""
    c = _chat(load(), cid)
    if not c:
        return {"state": "error", "error": "запрос потерялся — попробуй ещё раз"}
    st = c.get("status")
    if st == "error":
        return {"state": "error", "error": c.get("status_text") or "ошибка"}
    if st == "waiting_backend" and c.get("wait"):
        return {"state": "waiting", "why": c.get("status_text") or "жду"}
    if st in ("running", "waiting_backend") or c.get("pending"):
        return {"state": "running", "why": (c.get("run") or {}).get("action") or ""}
    msgs = messages(cid)                                            # only what came after the last question: an older
    last = max((i for i, m in enumerate(msgs) if m.get("role") == "user"), default=-1)     # answer is not this one
    if last >= 0 and msgs[last].get("kind") == "compact":          # «Сжать» has no answer to wait for
        return {"state": "done", "text": ""}
    ans = [m for m in msgs[last + 1:] if m.get("role") == "assistant" and (m.get("text") or "").strip()]
    if not ans and time.time() - (c.get("updated") or 0) < 5:      # the status lands a moment before the message
        return {"state": "running", "why": ""}
    return {"state": "done", "text": ans[-1]["text"].strip() if ans else ""}


@bp.post("/api/chat/<cid>/<action>")
def api_chat_action(cid, action):
    b = request.get_json(silent=True) or {}
    s = load()
    c = _chat(s, cid)
    if not c:
        return jsonify(ok=False, error="Чат не найден"), 404
    if action == "rename":
        n = re.sub(r"\s+", " ", str(b.get("title") or "")).strip()
        if n:
            c["title"] = n[:80]
    elif action == "move":
        p = _proj(s, b.get("project"))
        c["project"] = p["id"] if p else None
    elif action in ("archive", "restore"):
        c["archived"] = action == "archive"
        if not c["archived"] and c.get("project"):      # restoring a chat brings its project back too
            for x in s["projects"]:
                if x["id"] == c["project"]:
                    x["archived"] = False
        queue_ops([c], action)
    elif action == "delete":
        from . import cc_mirror
        cc_mirror.drop([c])
        queue_ops(_drop_chats(s, {cid}), "delete")
    elif action == "edit":         # one of the user's messages, edited: the rest goes, it is sent again
        try:
            c = edit_message(cid, str(b.get("mid") or ""), b.get("text"))
        except ValueError as e:
            return jsonify(ok=False, error=str(e))
        return jsonify(ok=True, chat=c, messages=msgs_out(c, messages(cid)), **public(load()))
    elif action == "continue" and engine_of(c) == "local":   # LAI: the step limit ran out -> fresh budget, same history
        if not c.get("limit_hit"):
            return jsonify(ok=False, error="Нечего продолжать")
        now = time.time()
        msgs = messages(cid)
        m = {"id": _id("m"), "role": "user", "text": "Продолжай", "files": [], "ts": now, "kind": "continue"}
        msgs.append(m)
        save_messages(cid, msgs)
        c["pending"] = m["id"]
        c["status"], c["status_text"], c["updated"] = "waiting_backend", WAITING_LOCAL, now
        save(s)
        if AUTO_RUN:
            start_turn(cid)
        return jsonify(ok=True, chat=c, messages=msgs_out(c, msgs), **public(s))
    elif action == "continue" and c.get("wrong_plan"):   # Grok signed in again with SuperGrok: send the last message again
        msgs = messages(cid)
        last = next((m for m in reversed(msgs) if m.get("role") == "user"), None)
        if not last:
            return jsonify(ok=False, error="Нечего повторять")
        if cli_mod("grok").wrong_plan():
            return jsonify(ok=False, error="У Grok всё ещё тариф Free: лимит не вернулся")
        now = time.time()
        c.update(pending=last["id"], wrong_plan=False, error=None, status="waiting_backend", status_text=CLI["grok"]["wait"],
                 updated=now)
        save(s)
        if AUTO_RUN:
            start_turn(cid)
        return jsonify(ok=True, chat=c, messages=msgs_out(c, msgs), **public(s))
    elif action == "continue":     # «Продолжить» after the kill-switch: same session (--resume), VM back when CA
        if c.get("status") != "interrupted":
            return jsonify(ok=False, error="Нечего продолжать")
        now = time.time()
        msgs = messages(cid)
        if c.get("session_id"):
            m = {"id": _id("m"), "role": "user", "text": CONTINUE_TEXT, "files": [], "ts": now, "kind": "continue"}
            msgs.append(m)
            save_messages(cid, msgs)
            c["pending"] = m["id"]
        else:                      # the session never started: send the cut message again
            c["pending"] = c.get("interrupted")
        c["status"], c["status_text"], c["updated"] = "waiting_backend", WAITING, now
        save(s)
        if AUTO_RUN:
            continue_turn(cid)
        return jsonify(ok=True, chat=c, messages=msgs_out(c, msgs), **public(s))
    elif action == "compact":      # the load signal's «Сжать»: Claude Code's own /compact on this chat's session
        try:
            msgs = compact_chat(s, c)
        except ValueError as e:
            return jsonify(ok=False, error=str(e))
        return jsonify(ok=True, chat=c, messages=msgs_out(c, msgs), **public(s))
    elif action == "answer":       # the user's picks for Claude's AskUserQuestion -> next turn of the same session
        q = c.get("question") or {}
        qs = q.get("questions") or []
        ans = b.get("answers") or []
        if not qs or len(ans) != len(qs):
            return jsonify(ok=False, error="Нет вопроса или ответ неполный")
        now = time.time()
        msgs = messages(cid)
        msg = {"id": _id("m"), "role": "user", "text": answer_text(qs, ans), "files": [], "ts": now, "kind": "answer",
               "answers": ans, "question_id": q.get("id")}
        msgs.append(msg)
        c.pop("question", None)
        loc = engine_of(c) == "local"
        if isinstance(c.get("run"), dict):
            c["run"]["action"] = "Ожидает модель" if loc else "Ожидает Claude Code"
        c["pending"], c["updated"] = msg["id"], now
        c["status"], c["status_text"] = "waiting_backend", _waiting(c)
        save_messages(cid, msgs)
        save(s)
        if AUTO_RUN:
            start_turn(cid)
        return jsonify(ok=True, chat=c, messages=msgs_out(c, msgs), **public(s))
    save(s)
    return jsonify(ok=True, **public(s))


def seed_demo(s: dict) -> dict:
    """Demo chats for UI previews only (used by the headless preview script, never by the app itself)."""
    now = time.time()
    pid = s["projects"][0]["id"]
    todos = [("Изучить исходники и синхрон", "completed"), ("Составить план монтажа", "completed"),
             ("Нарезать рилсы по таймкодам", "completed"), ("Создать графику и титры", "in_progress"),
             ("Отрендерить 4 ролика", "pending"), ("Проверить звук и экспорт", "pending")]
    run = {"action": "Создаёт графику", "detail": "Запускаю: python titles.py", "pct": 50.0, "started": now - 1260,
           "todos": [{"text": t, "active": t, "status": st} for t, st in todos], "eta": 1260, "cost": None,
           "error": None, "ctx": {"used": 412_000, "window": 1_000_000, "pct": 41.2}, "limit": None}
    c1 = {"id": "c_demo1", "title": "Рилсы Максим — 4 шт по таймкодам", "project": pid, "cwd": s["projects"][0]["path"],
          "model": "claude-opus-5-5", "effort": "extra", "created": now - 1300, "updated": now - 5, "session_id": "demo-1",
          "status": "running", "status_text": "", "run": run}
    q = {"id": "toolu_demo", "ts": now, "questions": [
        {"header": "Формат", "question": "В каком формате рендерить рилсы?", "multi": False, "options": [
            {"label": "9:16, 1080×1920", "description": "Reels / Shorts / TikTok"},
            {"label": "4:5, 1080×1350", "description": "Лента Instagram"},
            {"label": "Оба", "description": "Два комплекта файлов"}]},
        {"header": "Титры", "question": "Что добавить в ролики?", "multi": True, "options": [
            {"label": "Субтитры", "description": "Крупные, по словам"},
            {"label": "Плашка с именем", "description": "Первые 3 секунды"},
            {"label": "Логотип", "description": "В углу весь ролик"}]}]}
    run2 = dict(new_run(), action="Ждёт ответа", pct=20.0, started=now - 300,
                todos=[{"text": "Изучить материал", "active": "", "status": "completed"},
                       {"text": "Уточнить формат", "active": "", "status": "in_progress"},
                       {"text": "Смонтировать", "active": "", "status": "pending"},
                       {"text": "Отрендерить", "active": "", "status": "pending"},
                       {"text": "Экспорт", "active": "", "status": "pending"}],
                ctx={"used": 88_000, "window": 1_000_000, "pct": 8.8})
    c2 = {"id": "c_demo2", "title": "Интервью — вертикальные нарезки", "project": pid, "cwd": s["projects"][0]["path"],
          "model": "claude-sonnet-5-5", "effort": "high", "created": now - 400, "updated": now - 60, "session_id": "demo-2",
          "status": "question", "status_text": "Ждёт ответа", "run": run2, "question": q}
    s["chats"] = [x for x in s["chats"] if not x["id"].startswith("c_demo")] + [c1, c2]
    save_messages("c_demo1", [
        {"id": "m1", "role": "user", "ts": now - 1300, "files": [],
         "text": "Сделай 4 рилса из папки Максим по таймкодам 00:41–01:20, 03:05–03:50, 07:12–08:00, 11:30–12:10. Синхрон с главной камеры."},
        {"id": "m2", "role": "assistant", "ts": now - 1200,
         "text": "Понял. Нашёл 3 камеры и отдельный звук, синхрон по главной камере. Составляю план и начинаю нарезку."},
        {"id": "m3", "role": "user", "ts": now - 600, "files": [], "text": "Добавь крупные субтитры, как в прошлый раз."}])
    write_json(LIMITS, {"five_hour": {"pct": 34.0, "resets": now + 2 * 3600 + 900},
                        "seven_day": {"pct": 62.0, "resets": now + 3 * 86400}, "ts": now})
    save_messages("c_demo2", [{"id": "m1", "role": "user", "ts": now - 400, "files": [],
                               "text": "Нарежь интервью на вертикальные ролики"}])
    save(s)
    return s


# ------------------------------------------------------------------ Claude Code skills (in the Windows VM)
SKILLS = CC / "skills.json"          # last scan, so the list shows while Windows is off
SKILL_NAME = re.compile(r"^[\w.\-]{1,64}$")
SCAN_PS = r"""
$h = $env:USERPROFILE; $out = New-Object System.Collections.ArrayList
function Add-Skill($f, $src) {
  try { $t = [IO.File]::ReadAllText($f, [Text.Encoding]::UTF8) } catch { return }
  if ($t.Length -gt 120000) { $t = $t.Substring(0, 120000) }
  $i = Get-Item $f
  [void]$out.Add(@{ path = $i.FullName; dir = $i.Directory.FullName; folder = $i.Directory.Name; source = $src;
                    mtime = ([DateTimeOffset]$i.LastWriteTimeUtc).ToUnixTimeSeconds(); text = $t })
}
$us = Join-Path $h '.claude\skills'
if (Test-Path $us) {
  Get-ChildItem $us -Directory | Where-Object { $_.Name -ne 'synced' } | ForEach-Object {
    $f = Join-Path $_.FullName 'SKILL.md'; if (Test-Path $f) { Add-Skill $f 'user' } }
  $sy = Join-Path $us 'synced'
  if (Test-Path $sy) { Get-ChildItem $sy -Recurse -Depth 2 -Filter SKILL.md | ForEach-Object { Add-Skill $_.FullName 'app' } }
}
$pl = Join-Path $h '.claude\plugins'
if (Test-Path $pl) { Get-ChildItem $pl -Recurse -Depth 6 -Filter SKILL.md -ErrorAction SilentlyContinue |
  Where-Object { $_.FullName -notmatch 'node_modules' } | Select-Object -First 80 | ForEach-Object { Add-Skill $_.FullName 'plugin' } }
'VG_SKILLS=' + (ConvertTo-Json -InputObject @($out) -Depth 4 -Compress)
"""


def parse_frontmatter(text: str) -> dict:
    """name / description from a SKILL.md YAML header (also the folded `description: >` form)."""
    m = re.match(r"\ufeff?---\s*\r?\n(.*?)\r?\n---", text or "", re.S)
    out = {"name": "", "description": ""}
    if not m:
        return out
    lines = m.group(1).splitlines()
    for i, ln in enumerate(lines):
        k = re.match(r"^(name|description):\s*(.*)$", ln)
        if not k:
            continue
        val = k.group(2).strip()
        if val in (">", "|", ">-", "|-", ""):
            more = []
            for nx in lines[i + 1:]:
                if nx.startswith((" ", "\t")):
                    more.append(nx.strip())
                else:
                    break
            val = " ".join(more)
        out[k.group(1)] = val.strip().strip('"').strip("'")
    return out


def _skill_item(raw: dict) -> dict:
    fm = parse_frontmatter(raw.get("text") or "")
    return {"name": fm["name"] or raw.get("folder") or "", "description": fm["description"], "source": raw.get("source"),
            "path": raw.get("path"), "dir": raw.get("dir"), "folder": raw.get("folder"), "mtime": raw.get("mtime"),
            "text": raw.get("text") or ""}


def project_skills(s: dict | None = None) -> list[dict]:
    """<project>/.claude/skills/*/SKILL.md — read straight from the Mac (no VM needed)."""
    out, seen = [], set()
    for p in (s or load())["projects"]:
        root = Path(p["path"]) / ".claude" / "skills"
        if not root.is_dir() or str(root) in seen:
            continue
        seen.add(str(root))
        for f in sorted(root.glob("*/SKILL.md")):
            try:
                t = f.read_text(encoding="utf-8", errors="replace")[:120000]
            except OSError:
                continue
            out.append(_skill_item({"path": str(f), "dir": str(f.parent), "folder": f.parent.name, "source": "project",
                                    "mtime": int(f.stat().st_mtime), "text": t, "project": p["name"]}) | {"project": p["name"]})
    return out


def _vm_running() -> str:
    from . import ve_llm
    vm = ve_llm.vm_pick() or {}
    if vm.get("state") != "running":
        raise RuntimeError("Windows не запущена — включи виртуалку, VG сам её не запускает")
    return vm["name"]


def skills_scan() -> dict:
    """Scan the VM's skills (Mac country gate first; only when Windows is ALREADY running) and cache the list."""
    from . import ve_llm
    vm = _vm_running()
    from . import ve_guard
    with ve_guard.hold("skills:scan", vm):
        rc, out = ve_llm.guest_ps(vm, SCAN_PS, 120)
    i = out.find("VG_SKILLS=")
    if i < 0:
        raise RuntimeError("Не прочитал скиллы в Windows: " + out.strip()[-200:])
    raw = json.loads(out[i + len("VG_SKILLS="):].strip() or "[]")
    items = [_skill_item(x) for x in (raw if isinstance(raw, list) else [raw]) if isinstance(x, dict)]
    data = {"ts": time.time(), "items": items}
    CC.mkdir(parents=True, exist_ok=True)
    write_json(SKILLS, data)
    return data


def skills_list(refresh: bool = False) -> dict:
    """VM skills (fresh scan if asked and possible, else the cache) + project skills from the Mac."""
    err, data = None, read_json(SKILLS, {}) or {}
    if refresh:
        try:
            data = skills_scan()
        except Exception as e:  # noqa: BLE001  (VPN gate, VM off, …): show the cache
            err = str(e)
    items = list(data.get("items") or []) + project_skills()
    order = {"user": 0, "project": 1, "app": 2, "plugin": 3}
    items.sort(key=lambda x: (order.get(x.get("source"), 9), (x.get("name") or "").lower()))
    return {"items": items, "ts": data.get("ts"), "error": err, "cached": not refresh or bool(err)}


def find_skill(name: str) -> dict | None:
    """A skill by name from the cache (user skills win over app/plugin copies)."""
    for it in skills_list()["items"]:
        if it.get("name") == name or it.get("folder") == name:
            return it
    return None


def _stage_skill(src: Path) -> tuple[Path, str]:
    """Folder / .zip / SKILL.md on the Mac -> a staging folder ~/.vg_llm/skillup/<id>/<name>/ (Windows reads it there)."""
    import zipfile
    from . import ve_llm
    tmp = ve_llm.STAGE / "skillup" / uuid.uuid4().hex[:8]
    tmp.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        root = src
    elif src.suffix.lower() == ".zip":
        ex = tmp / "_zip"
        with zipfile.ZipFile(src) as z:
            for n in z.namelist():
                if n.startswith("/") or ".." in Path(n).parts:
                    raise RuntimeError("В архиве странные пути — не распаковываю")
            z.extractall(ex)
        hits = sorted(ex.rglob("SKILL.md"), key=lambda f: len(f.parts))
        hits = [h for h in hits if "__MACOSX" not in h.parts]
        if not hits:
            raise RuntimeError("В архиве нет SKILL.md")
        root = hits[0].parent
    elif src.name.lower() == "skill.md" or src.suffix.lower() == ".md":
        root = None
    else:
        raise RuntimeError("Нужна папка скилла, .zip или SKILL.md")
    md = (root / "SKILL.md") if root else src
    if not md.exists():
        raise RuntimeError("В папке нет SKILL.md")
    fm = parse_frontmatter(md.read_text(encoding="utf-8", errors="replace"))
    name = re.sub(r"[^\w.\-]+", "-", fm["name"] or (root.name if root and root.name != "_zip" else src.stem)).strip("-.")
    if not SKILL_NAME.match(name or ""):
        raise RuntimeError("Не понял имя скилла (поле name: в SKILL.md)")
    dst = tmp / name
    if root:
        shutil.copytree(root, dst, ignore=shutil.ignore_patterns(".DS_Store", "__MACOSX", ".git"))
    else:
        dst.mkdir()
        shutil.copyfile(src, dst / "SKILL.md")
    return dst, name


def skill_upload(mac_path: str, replace: bool = False) -> dict:
    """Install a skill into %USERPROFILE%\\.claude\\skills\\<name>\\ (country gate; Windows must already run)."""
    from . import ve_llm
    vm = _vm_running()
    src = Path(_norm(mac_path))
    if not src.exists():
        raise RuntimeError("Файл не найден")
    staged, name = _stage_skill(src)
    try:
        g = guest_path(str(staged))
        ps = (f"$src = '{g}'; $dst = Join-Path $env:USERPROFILE '.claude\\skills\\{name}'; "
              f"New-Item -ItemType Directory -Force (Join-Path $env:USERPROFILE '.claude\\skills') | Out-Null; "
              f"if (Test-Path $dst) {{ if (-not ${str(replace).lower()}) {{ 'VG_EXISTS'; exit }}; Remove-Item -Recurse -Force $dst }}; "
              f"Copy-Item -Recurse -Force $src $dst; if (Test-Path (Join-Path $dst 'SKILL.md')) {{ 'VG_OK' }} else {{ 'VG_FAIL' }}")
        from . import ve_guard
        with ve_guard.hold("skills:upload", vm):
            rc, out = ve_llm.guest_ps(vm, ps, 180)
    finally:
        shutil.rmtree(staged.parent, ignore_errors=True)
    if "VG_EXISTS" in out:
        return {"ok": False, "exists": True, "name": name}
    if "VG_OK" not in out:
        raise RuntimeError("Не скопировал в Windows: " + out.strip()[-200:])
    log("[cc] skill installed", name)
    skills_scan()
    return {"ok": True, "name": name}


def skill_delete(item_path: str) -> dict:
    """Delete a user skill (in the VM) or a project skill (on the Mac). App/plugin skills are managed by their owner."""
    from . import ve_llm
    it = next((x for x in skills_list()["items"] if x.get("path") == item_path), None)
    if not it:
        raise RuntimeError("Скилл не найден")
    if it["source"] == "project":
        shutil.rmtree(it["dir"])
        return {"ok": True}
    if it["source"] != "user" or not SKILL_NAME.match(it.get("folder") or ""):
        raise RuntimeError("Этот скилл ставит приложение Claude или плагин — удаляй его там")
    vm = _vm_running()
    ps = (f"$d = Join-Path $env:USERPROFILE '.claude\\skills\\{it['folder']}'; "
          f"if (Test-Path (Join-Path $d 'SKILL.md')) {{ Remove-Item -Recurse -Force $d; 'VG_OK' }} else {{ 'VG_MISSING' }}")
    from . import ve_guard
    with ve_guard.hold("skills:delete", vm):
        rc, out = ve_llm.guest_ps(vm, ps, 120)
    if "VG_OK" not in out and "VG_MISSING" not in out:
        raise RuntimeError("Не удалил: " + out.strip()[-200:])
    log("[cc] skill deleted", it["folder"])
    skills_scan()
    return {"ok": True}


def _skills_pub(d: dict) -> dict:
    return dict(d, items=[{k: v for k, v in x.items() if k != "text"} for x in d["items"]])


@bp.get("/api/skills")
def api_skills():
    return jsonify(ok=True, **_skills_pub(skills_list(refresh=bool(request.args.get("refresh")))))


@bp.get("/api/skill")
def api_skill():
    p = request.args.get("path") or ""
    it = next((x for x in skills_list()["items"] if x.get("path") == p), None)
    if not it:
        return jsonify(ok=False, error="Скилл не найден"), 404
    return jsonify(ok=True, skill=it)


@bp.post("/api/skills/upload")
def api_skill_upload():
    b = request.get_json(silent=True) or {}
    try:
        r = skill_upload(str(b.get("path") or ""), bool(b.get("replace")))
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, error=str(e))
    return jsonify(**r, **_skills_pub(skills_list()))


@bp.post("/api/skills/delete")
def api_skill_delete():
    b = request.get_json(silent=True) or {}
    try:
        skill_delete(str(b.get("path") or ""))
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, error=str(e))
    return jsonify(ok=True, **_skills_pub(skills_list()))


# ------------------------------------------------------------------ running a turn in the Windows VM
_running: dict[str, threading.Thread] = {}
_pc_procs: dict[str, subprocess.Popen] = {}        # live ssh turns to the PC (killed when VG quits)
AUTO_RUN = True          # a new message starts its turn right away (when the gate/VM/CLI allow; else it waits)


def busy() -> bool:
    return any(t.is_alive() for t in _running.values())


# ------------------------------------------------------------------ media in chats (player card + Finder buttons)
@bp.get("/api/media")
def api_media():
    """Stream a local media file to the in-chat player. HTTP Range (206) via Werkzeug's conditional send_file, so a
    273 MB video seeks without being read into memory. Only existing regular media files in the user's folders."""
    from . import media
    p = media.safe_path(request.args.get("path") or "", media_only=True)
    if not p:
        return jsonify(ok=False, error="Файл не найден"), 404
    r = send_file(str(p), mimetype=media.MIME.get(p.suffix.lower()) or None, conditional=True, max_age=0, etag=True)
    r.headers["Accept-Ranges"] = "bytes"
    r.headers["Cache-Control"] = "no-store"
    return r


def _mac_open(args: list[str]) -> None:
    from .common import open_path
    open_path(args[-1], select=args[0] == "-R")


@bp.post("/api/media/open")
def api_media_open():
    """«Показать в Finder» (open -R: the folder with the file selected) / «Открыть» (default app, e.g. QuickTime)."""
    from . import media
    b = request.get_json(silent=True) or {}
    how = b.get("how") if b.get("how") in ("reveal", "open", "copy_image", "download") else "reveal"
    p = media.safe_path(b.get("path") or "", need_file=False)
    if not p:
        return jsonify(ok=False, error="Файл не найден"), 404
    if how == "copy_image":
        try:
            copy_image(Path(p))
        except Exception as e:  # noqa: BLE001
            return jsonify(ok=False, error=f"Не скопировалось: {e}")
        return jsonify(ok=True, path=str(p))
    if how == "download":
        import shutil as _sh
        dl = Path.home() / "Downloads"
        dl.mkdir(exist_ok=True)
        dst = dl / Path(p).name
        n = 2
        while dst.exists():
            dst = dl / f"{Path(p).stem} ({n}){Path(p).suffix}"
            n += 1
        _sh.copy2(p, dst)
        return jsonify(ok=True, path=str(dst))
    _mac_open(["-R", str(p)] if how == "reveal" else [str(p)])
    return jsonify(ok=True, path=str(p))


def linked_file(raw: str, cwd: str | None) -> Path | None:
    """[text](file) in an answer -> the file: absolute or from the chat's folder, %20, «:12» / «#L12» after the name."""
    from urllib.parse import unquote
    from . import cc_away, media
    s = str(raw or "").strip()
    if s.lower().startswith("file://"):
        s = re.sub(r"^/(?=[A-Za-z]:)", "", s[7:])
    cut = re.sub(r"(?::\d+(?:[:-]\d+)?|#[\w-]*)$", "", s)
    for x in dict.fromkeys((s, unquote(s), cut, unquote(cut))):
        if not x:
            continue
        if not (is_win(x) or x.startswith(("/", "~", "\\\\"))):
            if not cwd:
                continue
            x = f"{cwd}\\{x}" if is_win(cwd) or cwd.startswith("\\\\") else os.path.join(os.path.expanduser(cwd), x)
        if not IS_WIN:
            x = cc_away.to_mac(x)              # \\Mac\Home, and the Mac's copy of a folder of the virtual machine
            if is_win(x):                      # the virtual machine's own disk: out of the Mac's reach
                continue
        p = media.safe_path(x)
        if p:
            return p
    return None


@bp.get("/api/file")
def api_file():
    """What the viewer (fileview.js) needs to show a file linked in an answer. Only looks it up, never starts it."""
    from .disks import Local
    c = _chat(load(), request.args.get("chat")) or {}
    raw, cwd = request.args.get("path") or "", c.get("cwd")
    p = linked_file(raw, cwd)
    if not p:
        vm = not IS_WIN and (is_win(raw) or is_win(cwd) and not raw.startswith(("/", "~", "\\\\")))
        return jsonify(ok=False, error="Файл лежит на диске виртуалки, с Мака его не видно" if vm else "Файл не найден")
    return jsonify(ok=True, p=Local.virt(p), name=p.name, size=p.stat().st_size)


def copy_image(p: Path) -> None:
    """The picture itself into the clipboard (paste into Telegram, Figma, Photoshop…), not its path."""
    if IS_WIN:
        ps = ("Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
              "$i=[System.Drawing.Image]::FromFile($env:VG_IMG); [System.Windows.Forms.Clipboard]::SetImage($i); $i.Dispose()")
        r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps], capture_output=True, text=True, timeout=30,
                           env=dict(os.environ, VG_IMG=str(p)), creationflags=0x08000000)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or "powershell").strip()[-200:])
        return
    from AppKit import NSBitmapImageRep, NSData, NSPasteboard
    data = NSData.dataWithContentsOfFile_(str(p))
    if data is None:
        raise RuntimeError("файл не читается")
    pb = NSPasteboard.generalPasteboard()
    pb.clearContents()
    types = ["public.png", "public.tiff"]
    pb.declareTypes_owner_(types, None)
    rep = NSBitmapImageRep.imageRepWithData_(data)
    png = data if p.suffix.lower() == ".png" else (rep.representationUsingType_properties_(4, {}) if rep else None)
    if png is not None:
        pb.setData_forType_(png, "public.png")
    if rep is not None:
        pb.setData_forType_(rep.TIFFRepresentation(), "public.tiff")


def local_installed() -> list[str]:
    from . import local_llm
    return local_llm.installed()


# ------------------------------------------------------------------ Local AI personalization (gear panel when LAI)
@bp.get("/api/lai/skills")
def api_lai_skills():
    from . import lai
    return jsonify(ok=True, items=[{k: v for k, v in x.items() if k != "text"} for x in lai.skills()], ts=time.time())


@bp.get("/api/lai/skill")
def api_lai_skill():
    from . import lai
    x = lai.skill_text(request.args.get("path") or "")
    return jsonify(ok=True, skill=x) if x else (jsonify(ok=False, error="Скилл не найден"), 404)


@bp.post("/api/lai/skills/upload")
def api_lai_skill_upload():
    from . import lai
    b = request.get_json(silent=True) or {}
    try:
        r = lai.skill_upload(str(b.get("path") or ""), bool(b.get("replace")))
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, error=str(e)[:300])
    if r.get("exists"):
        return jsonify(ok=False, exists=True, name=r["name"])
    return api_lai_skills_with(name=r["name"])


def api_lai_skills_with(**kw):
    from . import lai
    return jsonify(ok=True, items=[{k: v for k, v in x.items() if k != "text"} for x in lai.skills()], ts=time.time(), **kw)


@bp.post("/api/lai/skills/delete")
def api_lai_skill_delete():
    from . import lai
    try:
        lai.skill_delete(str((request.get_json(silent=True) or {}).get("path") or ""))
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, error=str(e)[:300])
    return api_lai_skills_with()


@bp.route("/api/lai/persona", methods=["GET", "POST"])
def api_lai_persona():
    from . import lai
    if request.method == "POST":
        b = request.get_json(silent=True) or {}
        return jsonify(ok=True, persona=lai.set_persona(b.get("about") or "", b.get("style") or ""))
    return jsonify(ok=True, persona=lai.persona())


@bp.post("/api/lai/persona/undo")
def api_lai_persona_undo():
    from . import lai
    b = request.get_json(silent=True) or {}
    try:
        p = lai.undo_persona(str(b.get("id") or ""))
    except ValueError as e:
        return jsonify(ok=False, error=str(e))
    cid, mid = b.get("chat"), b.get("msg")
    if cid and mid:                                    # the note in the chat shows «отменено»
        msgs = messages(cid)
        for m in msgs:
            if m.get("id") == mid:
                m["undone"] = True
        save_messages(cid, msgs)
    return jsonify(ok=True, persona=p, messages=msgs_out(_chat(load(), cid), messages(cid)) if cid else None)


@bp.route("/api/lai/memory", methods=["GET", "POST"])
def api_lai_memory():
    from . import lai
    if request.method == "POST":
        b = request.get_json(silent=True) or {}
        try:
            if b.get("add"):
                lai.remember(b["add"])
            if b.get("delete"):
                lai.forget(b["delete"])
            if b.get("edit"):
                lai.edit_fact(b["edit"], b.get("text") or "")
        except ValueError as e:
            return jsonify(ok=False, error=str(e))
    return jsonify(ok=True, facts=lai.facts()[::-1])


@bp.get("/api/local/status")
def api_local_status():
    return jsonify(ok=True, local=local_public())


@bp.post("/api/local/download")
def api_local_download():
    from . import local_llm
    key = (request.get_json(silent=True) or {}).get("model") or "gpt-oss-20b"
    if key not in local_llm.CATALOG:
        return jsonify(ok=False, error="Нет такой модели")
    local_llm.start_download(key)
    return jsonify(ok=True, local=local_public())


@bp.post("/api/local/where")
def api_local_where():
    """Run local models on this Mac or on the home PC (an OpenAI-compatible server there)."""
    from . import local_llm
    w = (request.get_json(silent=True) or {}).get("where")
    if w == "pc" and not local_llm.pc_status()["online"]:
        return jsonify(ok=False, error="На компе пока нет запущенной модели — оставляю MacBook", local=local_public())
    local_llm.set_where(w)
    return jsonify(ok=True, local=local_public())


@bp.post("/api/local/stop")
def api_local_stop():
    from . import local_llm
    if any(t.is_alive() for cid, t in _running.items() if engine_of(_chat(load(), cid)) == "local"):
        return jsonify(ok=False, error="Локальная модель сейчас работает")
    local_llm.stop()
    return jsonify(ok=True, local=local_public())


def _update_chat(cid: str, fn) -> dict | None:
    with _lock:
        s = load()
        c = _chat(s, cid)
        if c:
            fn(c)
            save(s)
        return c


REPLY_SHOW = 280          # what the bubble shows of the message being answered
REPLY_QUOTE = 4000        # what the AI gets of it
BRIEF_MAX = 30000         # a chat inside a chat starts with the last part of the outer one
REHIST_MAX = 60000        # an edited message re-sends the conversation before it (fresh session), capped


def make_reply(msgs: list[dict], r) -> dict | None:
    """{id, quote?} from the composer -> the stored reply: whose message, a short excerpt, the selected fragment."""
    if not isinstance(r, dict):
        return None
    m = next((x for x in msgs if x.get("id") == r.get("id")), None)
    quote = str(r.get("quote") or "").strip()[:REPLY_QUOTE]
    if not m and not quote:
        return None
    src = quote or str((m or {}).get("text") or "")
    out = {"id": (m or {}).get("id"), "role": (m or {}).get("role") or "assistant",
           "text": re.sub(r"\s+", " ", src).strip()[:REPLY_SHOW]}
    if quote:
        out["quote"] = quote
    return out


def compose(c: dict | None, msg: dict | None) -> dict | None:
    """What the AI actually gets for a user message (the bubble keeps only what was typed):
    • a reply / a selected fragment -> quoted above the text;
    • the first turn after an edit (chat["rehist"]) -> the conversation before it, since the edit starts a fresh session."""
    if not msg or not c:
        return msg
    text = msg.get("text") or ""
    r = msg.get("reply")
    if isinstance(r, dict):
        full = r.get("quote")
        if not full and r.get("id"):
            full = next((str(m.get("text") or "") for m in messages(c["id"]) if m.get("id") == r["id"]), "")
        full = (full or r.get("text") or "")[:REPLY_QUOTE]
        if full:
            whose = "твоё сообщение" if r.get("role") == "assistant" else "своё прошлое сообщение"
            part = "фрагмент из ответа" if r.get("quote") and r.get("role") == "assistant" else \
                "фрагмент" if r.get("quote") else whose
            q = "\n".join("> " + ln for ln in full.splitlines())
            text = f"(Отвечаю на {part}:)\n{q}\n\n{text}"
    if c.get("rehist") and not c.get("session_id"):
        prev = []
        for m in messages(c["id"]):
            if m.get("id") == msg.get("id") or m.get("id") in (msg.get("with") or []):
                break
            if m.get("role") in ("user", "assistant") and (m.get("text") or "").strip():
                prev.append(("Пользователь: " if m["role"] == "user" else "Ты: ") + m["text"])
        hist = "\n\n".join(prev)
        if len(hist) > REHIST_MAX:
            hist = "…\n" + hist[-REHIST_MAX:]
        if hist:
            text = (f"Продолжение нашего разговора (сообщение ниже пользователь отредактировал). Переписка до него:\n\n"
                    f"<history>\n{hist}\n</history>\n\nСообщение:\n{text}")
        _update_chat(c["id"], lambda x: x.pop("rehist", None))
    if c.get("brief") and not c.get("session_id") and c.get("parent"):       # the first turn of a chat inside a chat
        up = _chat(load(), c["parent"]) or {}
        hist = "\n\n".join(("Пользователь: " if m["role"] == "user" else "Ты: ") + m["text"] for m in messages(c["parent"])
                           if m.get("role") in ("user", "assistant") and (m.get("text") or "").strip())
        if hist:
            cut = "…\n" if len(hist) > BRIEF_MAX else ""
            text = (f"<system-reminder>\nЭто отдельный подчат внутри чата «{up.get('title') or ''}». Ниже последние сообщения основного чата: "
                    f"они только для контекста, работай над тем, что пользователь пишет здесь.\n<history>\n{cut}{hist[-BRIEF_MAX:]}\n</history>\n"
                    f"</system-reminder>\n\n{text}")
        if engine_of(c) == "local":                    # it has no session: said once; the others — until their session is there
            _update_chat(c["id"], lambda x: x.pop("brief", None))
    return {**msg, "text": text} if text != (msg.get("text") or "") else msg


def edit_message(cid: str, mid: str, text: str) -> dict:
    """Edit one of the user's messages: everything from it on goes, the new text is sent again in a fresh session that
    gets the conversation before it (compose). Not while the AI is working."""
    text = str(text or "").strip()
    with _lock:
        s = load()
        c = _chat(s, cid)
        if not c:
            raise ValueError("Чат не найден")
        t = _running.get(cid)
        if (t and t.is_alive()) or c.get("status") == "running":
            raise ValueError("Подожди, пока ИИ закончит ответ (или останови его)")
        msgs = messages(cid)
        i = next((k for k, m in enumerate(msgs) if m.get("id") == mid and m.get("role") == "user"), None)
        if i is None:
            raise ValueError("Сообщение не найдено")
        old = msgs[i]
        if not text and not old.get("files"):
            raise ValueError("Пустое сообщение")
        now = time.time()
        new = {"id": _id("m"), "role": "user", "text": text, "files": old.get("files") or [], "ts": now, "edited": True}
        if old.get("with") and c.get("pending") == old["id"]:
            new["with"] = old["with"]          # the ones before it are still waiting too
        if old.get("reply") and any(m.get("id") == old["reply"].get("id") for m in msgs[:i]) or \
                (old.get("reply") or {}).get("quote"):
            new["reply"] = old["reply"]
        msgs = msgs[:i] + [new]
        save_messages(cid, msgs)
        had = bool(c.get("session_id")) or engine_of(c) == "local"
        for k in ("app_id", "app_rev", "app_title", "app_arch", "app_open", "imported", "away"):    # a new session: the talk before
            c.pop(k, None)                                          # the edit stays in the Claude app and comes back as its chat
        c.update(session_id=None, pending=new["id"], updated=now, status="waiting_backend", status_text=_waiting(c),
                 error=None)
        for k in ("question", "plan", "limit_hit", "interrupted"):
            c.pop(k, None)
        if had and i > 0:
            c["rehist"] = True
        save(s)
    if engine_of(c) == "local":
        try:
            from . import local_agent
            local_agent.save_transcript(cid, [])
        except Exception as e:  # noqa: BLE001
            log("[cc] local transcript reset:", e)
    log("[cc] message edited", cid, mid)
    if AUTO_RUN:
        start_turn(cid)
    return c


def _with_history(c: dict | None, msg: dict | None) -> dict | None:
    """A chat imported from ChatGPT / Grok / Claude (app/chats_io.py): its first turn here carries the old conversation.
    Then replies / quotes / an edit (compose)."""
    from . import chats_io
    msg = _with_queued(c, msg)
    return compose(c, msg if (c or {}).get("rehist") else chats_io.with_history(c, msg))


def _with_queued(c: dict | None, msg: dict | None) -> dict | None:
    """Messages typed one after another while nothing could be sent (msg["with"]) go as one turn, in their order."""
    if not c or not msg or not msg.get("with"):
        return msg
    by = {m["id"]: m for m in messages(c["id"])}
    all_ = [by[i] for i in msg["with"] if i in by] + [msg]
    return {**msg, "text": "\n\n".join(m["text"] for m in all_ if m.get("text")), "files": [f for m in all_ for f in m.get("files") or []]}


def _begin(x: dict, run: dict) -> None:
    """The turn of message run["msg"] starts. One typed in this very moment stays pending, without what is already going."""
    p = x.get("pending")
    x.update(status="running", status_text="", run=run, error=None)
    if not p or not run.get("msg") or p == run["msg"]:
        x["pending"] = None
        return
    x["wait"] = "turn"
    msgs = messages(x["id"])
    sent = {run["msg"], *next((m.get("with") or [] for m in msgs if m["id"] == run["msg"]), [])}
    for m in msgs:
        if m["id"] == p and m.get("with"):
            m["with"] = [i for i in m["with"] if i not in sent]
    save_messages(x["id"], msgs)


def _prompt_for(msg: dict) -> str:
    text = msg.get("text") or ""
    fl = [guest_path(f) or f for f in msg.get("files") or []]
    if fl:
        text += ("\n\n" if text else "") + "Файлы:\n" + "\n".join(fl)
    return text


# node can't start a script that lies on the Mac's shared folder (\\\\Mac\\Home has no package.json to look for): read, then run
WEB_MCP_RUN = "eval(require('fs').readFileSync(process.env.VG_WEB_JS, 'utf8').replace(/^#!.*/, ''))"
SIGNED_OUT = re.compile(r"Failed to authenticate|claude auth login|Please run /login|Invalid API key|OAuth token has expired", re.I)
SIGN_IN_AGAIN = "В очереди: в виртуалке закончился вход в Claude Code"


def run_turn(cid: str, timeout: float = 3600) -> str:
    """Send the chat's pending message to Claude Code in the VM (claude -p --output-format stream-json, --resume when
    the chat has a session) and fold the events into the chat while it runs. Returns the final text.
    Country preflight first (Mac + guest); never boots the VM. Raises ve_llm.VpnBlocked / LlmError."""
    from . import ve_llm
    s = load()
    c = _chat(s, cid)
    if not c or not c.get("pending"):
        raise ve_llm.LlmError("нечего отправлять")
    msg = _with_history(c, next((m for m in messages(cid) if m["id"] == c["pending"]), None))
    if not msg:
        raise ve_llm.LlmError("сообщение не найдено")
    vm = (ve_llm.vm_pick() or {})
    if vm.get("state") != "running":
        raise ve_llm.LlmError("Windows не запущена")
    ve_llm.preflight(vm["name"])
    info = ve_llm.probe_claude(vm["name"])
    if not info.get("ok") or not info.get("home"):
        raise ve_llm.LlmError("Claude Code в Windows не найден")
    from . import cc_away, cc_mirror
    why = cc_away.home(c)                          # said on the server while Windows was off: first into the conversation
    if why:
        _update_chat(cid, lambda x: x.update(status="waiting_backend", status_text=why, wait="back"))
        _ensure_waiter()
        return ""
    why = cc_mirror.before(c, vm["name"])          # the Claude app holds this chat: it lets go, or the message waits
    if why:
        _update_chat(cid, lambda x: (x.update(status="waiting_backend", status_text=why, wait="app"), x.pop("app_busy", None)))
        _ensure_waiter()
        log("[cc] turn waits for the Claude app:", cid)
        return ""
    tag = f"cc-{cid}-{uuid.uuid4().hex[:5]}"
    d = ve_llm.STAGE / tag
    d.mkdir(parents=True, exist_ok=True)
    (d / "prompt.md").write_text(_prompt_for(msg), encoding="utf-8")
    g = info["home"] + "\\.vg_llm\\" + tag
    from . import web_hands
    mcp = ""
    if web_hands.available() and not c.get("hidden"):
        (d / "web").mkdir(exist_ok=True)
        shutil.copyfile(Path(__file__).with_name("web_mcp.js"), d / "web_mcp.js")
        write_json(d / "mcp.json", {"mcpServers": {"browser": {"command": "node", "args": ["-e", WEB_MCP_RUN],
                                                           "env": {"VG_WEB_DIR": g + "\\web", "VG_WEB_JS": g + "\\web_mcp.js"}}}})
        mcp = g + "\\mcp.json"
    bat = run_cmd_script(c, info["path"], guest_path(c.get("cwd") or ""), g + "\\prompt.md", g + "\\out.jsonl", mcp)
    (d / "run.cmd").write_bytes(bat.encode("utf-8"))
    run = new_run()
    run["msg"] = msg["id"]
    run["action"] = "Начинает"
    _update_chat(cid, lambda x: _begin(x, run))
    ok, cc_ = ve_llm.gate(force=True, vm=vm["name"])   # last look right before launching
    if not ok:
        _update_chat(cid, lambda x: x.update(status="waiting_backend", status_text=WAITING, pending=x.get("pending") or msg["id"]))
        raise ve_llm.VpnBlocked("Windows" if ve_llm.where() == "vm" else "Mac", cc_)
    from . import ve_guard
    box = {}
    t0 = time.time()

    def call():
        with ve_guard.hold(f"cc:{cid}", vm["name"]):    # VPN kill-switch watches for the whole turn
            box.update(r=ve_llm.guest(vm["name"], ["cmd", "/c", g + "\\run.cmd"], timeout))
    th = threading.Thread(target=call, daemon=True)
    th.start()
    if mcp:
        web_hands.serve(cid, d / "web", th.is_alive)
    seen, final, out = 0, None, d / "out.jsonl"
    io: list[str] = []                                  # tool inputs/results of this turn -> media cards

    def drain() -> None:
        nonlocal seen, final
        if not out.exists():
            return
        lines = out.read_text(encoding="utf-8", errors="replace").splitlines()
        new = lines[seen:] if th.is_alive() else lines[seen:]
        if th.is_alive() and new and not lines[-1].endswith("}"):
            new = new[:-1]                       # the last line may still be being written
        if not new:
            return
        seen += len(new)
        with _lock:
            s2 = load()
            c2 = _chat(s2, cid)
            if not c2:
                return
            for ln in new:
                try:
                    ev = json.loads(ln)
                except ValueError:
                    continue
                _collect_io(ev, io)
                r = apply_event(c2, run, ev)
                if r is not None:
                    final = r
            c2["run"] = run
            save(s2)

    while th.is_alive():
        th.join(1.0)
        drain()
    drain()
    rc = (box.get("r") or (None, ""))[0]
    shutil.rmtree(d, ignore_errors=True)
    now = time.time()
    if ve_guard.tripped_since(t0):
        def cut(x: dict) -> None:
            x.update(status="interrupted", status_text=INTERRUPTED, updated=now, interrupted=msg["id"])
            x.pop("question", None)
            if isinstance(x.get("run"), dict):
                x["run"]["action"] = INTERRUPTED
        _update_chat(cid, cut)
        raise ve_llm.VpnInterrupted(INTERRUPTED)

    def finish(x: dict) -> None:
        x["updated"] = now
        if final is not None and not run.get("error"):
            x["status"], x["status_text"] = ("question" if x.get("question") else "done"), ""
        elif x.get("question"):
            x["status"], x["status_text"] = "question", "Ждёт ответа"
        else:
            x["status"], x["status_text"] = "error", (run.get("error") or ("Claude не ответил" + (f" (код {rc})" if rc else "")))
    signed_out = bool(run.get("error") and SIGNED_OUT.search(str(run["error"])))
    if signed_out:                                          # nothing was answered: no English error among the messages
        run["error"], final = SIGN_IN_AGAIN, None

        def park(x: dict) -> None:
            x.update(status="waiting_backend", status_text=SIGN_IN_AGAIN, wait="login", run=None, updated=now,
                     pending=x.get("pending") or msg["id"])
        _update_chat(cid, park)
        cc_mirror.signed_out()
        _ensure_waiter()
        log("[cc] signed out in Windows, the message waits:", cid)
        return ""
    c = _update_chat(cid, finish)
    if final:
        msgs = messages(cid)
        m = {"id": _id("m"), "role": "assistant", "text": final, "ts": now}
        try:
            from . import media
            md = media.find(final, (c or {}).get("cwd"), extra=io, since=t0)
            if md:
                m["media"] = md
        except Exception as e:  # noqa: BLE001
            log("[cc] media:", e)
        msgs.append(m)
        save_messages(cid, msgs)
    cc_mirror.after(cid, vm["name"])
    if final is None and not (c or {}).get("question"):
        raise ve_llm.LlmError((c or {}).get("status_text") or "Claude не ответил")
    return final or ""


class PcError(RuntimeError):
    pass


_pc_kick: dict = {"t": 0.0}


def _pick_device(want: str | None = None) -> str:
    """Device for a new Claude Code chat: the chip's choice, or Settings → Устройства («Авто» = first free in order)."""
    try:
        from . import devices
        return devices.resolve("cc", want if want in ("auto", "mac", "pc") else None)
    except Exception as e:  # noqa: BLE001
        log("[cc] device pick:", e)
        return "mac"


def run_turn_grok(cid: str, timeout: float = 3600) -> str:
    return run_turn_cli(cid, timeout)


def run_turn_cli(cid: str, timeout: float = 3600) -> str:
    """The chat's pending message to Grok / Codex (app/grok.py, app/codex_cc.py): the CLI on this Mac, the user's own
    subscription. The first turn opens a session, later turns resume it (session_id)."""
    from . import ve_llm
    s = load()
    c = _chat(s, cid)
    eng = engine_of(c)
    mod = cli_mod(eng)
    if not c or not c.get("pending"):
        raise RuntimeError("нечего отправлять")
    msg = _with_history(c, next((m for m in messages(cid) if m["id"] == c["pending"]), None))
    if not msg:
        raise RuntimeError("сообщение не найдено")
    text = msg.get("text") or ""
    if msg.get("files"):
        text += ("\n\n" if text else "") + "Файлы:\n" + "\n".join(msg["files"])
    run = new_run()
    run["msg"] = msg["id"]
    run["action"] = "Начинает"
    chat = dict(c)
    sid_before = chat.get("session_id")
    _update_chat(cid, lambda x: _begin(x, run))
    t0 = time.time()
    last = {"t": 0.0}

    def on_update(acc: dict) -> None:
        if time.time() - last["t"] < 0.4:
            return
        last["t"] = time.time()
        run["action"] = acc.get("action") or run["action"]
        _update_chat(cid, lambda x: x.update(run=dict(run)))
    acc = mod.run(chat, text, ve_llm.STAGE / f"{eng}-{cid}-{uuid.uuid4().hex[:5]}", on_update, timeout)
    final = (acc.get("final") or acc.get("text") or "").strip()
    now = time.time()

    def finish(x: dict) -> None:
        x["updated"] = now
        if not sid_before:
            x["session_id"] = acc.get("session_id") or chat.get("session_id")
        if final and not acc.get("error"):
            x["status"], x["status_text"] = "done", ""
        else:
            x["status"], x["status_text"] = "error", acc.get("error") or f"{CLI[eng]['name']} не ответил"
            # Grok answering from a free Cursor sign-in instead of the user's SuperGrok: the chat offers to sign in again
            x["wrong_plan"] = eng == "grok" and mod.wrong_plan(x["status_text"])
            if x["wrong_plan"] and not sid_before:
                x["session_id"] = None          # that session never started: «Повторить» opens a fresh one
        x["run"] = run
    _update_chat(cid, finish)
    if final:
        msgs = messages(cid)
        msgs.append({"id": _id("m"), "role": "assistant", "text": final, "ts": now})
        save_messages(cid, msgs)
    log(f"[cc] {eng} turn {cid} in {now - t0:.0f}s, {len(final)} chars")
    return final


def check_pc_files(paths: list[Path]) -> None:
    big = [p.name for p in paths if p.stat().st_size > PC_FILE_MAX]
    if big:
        raise PcError(f"Файл больше {PC_FILE_MAX >> 20} МБ — на комп так не отправить: " + ", ".join(big[:3]))
    total = sum(p.stat().st_size for p in paths)
    if total > PC_FILES_TOTAL:
        raise PcError(f"Все файлы вместе — до {PC_FILES_TOTAL >> 30} ГБ за раз (сейчас {total / (1 << 30):.1f} ГБ)")


def pc_put(cid: str, p: Path, timeout: float = 1800) -> None:
    """One file -> ~/chats/<cid>/in/<name> in the PC sandbox, streamed through ssh (vgcc-turn --put)."""
    from .hub import PACKED
    name = base64.urlsafe_b64encode(p.name.encode("utf-8")).decode().rstrip("=")
    # text / code / raw audio: ssh compresses on the way (lossless); already-packed media go as they are
    pack = PC_SSH[0] == "ssh" and p.suffix.lower() not in PACKED
    ssh = PC_SSH[:1] + (["-C"] if pack else []) + PC_SSH[1:]
    with open(p, "rb") as fh:
        r = subprocess.run(ssh + ["--put", cid, name], stdin=fh, capture_output=True, timeout=timeout)
    if r.returncode != 0:
        why = (r.stderr or b"").decode("utf-8", "replace").strip()[-200:]
        raise PcError("Не получилось отправить файл на комп" + (f": {why}" if why else "") if r.returncode != 255
                      else "Нет связи с компом (ssh)")


def _sync_before(cid: str, run: dict, prompt: str) -> str:
    """The working folder (app/sync.py): bring the user's new files up before Claude starts; tell Claude where it is."""
    from . import sync
    if not sync.enabled():
        return prompt
    run["action"] = "Синхронизирую рабочую папку"
    _update_chat(cid, lambda x: _begin(x, dict(run)))
    sync.run_once("before turn")
    note = sync.prompt_note()
    return f"{note}\n\n{prompt}" if note else prompt


def _sync_after() -> None:
    try:
        from . import sync
        if sync.enabled():
            sync.kick()                      # what Claude made in ~/sync comes down right away
    except Exception:  # noqa: BLE001
        pass


def run_turn_pc(cid: str, timeout: float = 3600, away: bool = False) -> str:
    """The chat's pending message to Claude Code on the home PC: ssh pc -> WSL sandbox vgclaude -> vgcc-turn, which runs
    `claude -p --output-format stream-json` behind the PC's own VPN + kill switch (no Mac VPN gate, no VM). Files of
    the message travel inside the request and land in the chat's folder on the PC.
    away: the chat lives in Windows, which is off (app/cc_away.py): its conversation goes there first and comes back after."""
    from . import pc_remote
    c = _chat(load(), cid)
    if not c or not c.get("pending"):
        raise PcError("нечего отправлять")
    msg = _with_history(c, next((m for m in messages(cid) if m["id"] == c["pending"]), None))
    if not msg:
        raise PcError("сообщение не найдено")
    h = pc_remote.health(max_age=5)

    def park(why: str) -> str:              # the message waits; _wait_loop sends it once the PC's VPN is up
        _update_chat(cid, lambda x: x.update(status="waiting_backend", status_text=why, wait="away" if away else "pc_vpn"))
        _ensure_waiter()
        log("[cc] pc turn parked:", cid, why)
        return ""
    if not h.get("online"):
        return park("Жду: комп не в сети")
    cc_ = h.get("cc") or {}
    if not cc_.get("ok"):
        if time.time() - _pc_kick.get("t", 0) > 120:     # ask the PC to bring its VPN up now (ccnet.ps1 reconnect)
            _pc_kick["t"] = time.time()
            try:
                pc_remote.cc_reconnect()
            except Exception as e:  # noqa: BLE001
                log("[cc] pc vpn reconnect:", e)
        return park("Жду VPN на компе — переподключаю")
    paths = [Path(f) for f in msg.get("files") or [] if Path(f).is_file()]
    check_pc_files(paths)
    run = new_run()
    run["msg"] = msg["id"]
    files = []
    for i, p in enumerate(paths):                  # streamed one by one before the turn (no base64 in the request)
        run["action"] = f"Отправляю на комп: {p.name} ({i + 1}/{len(paths)})"
        _update_chat(cid, lambda x: _begin(x, dict(run)))
        pc_put(cid, p)
        files.append({"name": p.name, "uploaded": True})
    if away:
        from . import cc_away
        run["action"] = "Переношу разговор на сервер"
        _update_chat(cid, lambda x: _begin(x, dict(run)))
        c, note, before = cc_away.take(c)
        # a resumed talk goes by its habits, not by the system prompt: the place is said in the message too (cc_win.py hides it)
        msg = {**msg, "text": f"<system-reminder>\n{note}\n</system-reminder>\n\n" + (before + "\n\n" if before else "") + (msg.get("text") or "")}
    cmd, _env = build_command(c)
    if away:
        cmd[cmd.index("--append-system-prompt") + 1] += "\n\n" + note
        cmd += ["--disallowedTools", cc_away.NOT_THERE]
    req = {"cid": cid, "args": cmd[1:], "prompt": _sync_before(cid, run, msg.get("text") or ""), "files": files}
    from . import bridge
    bri = bridge.info()
    if bri:
        req["bridge"] = bri
    run["action"] = "Начинает"
    _update_chat(cid, lambda x: _begin(x, run))
    t0 = time.time()
    p = subprocess.Popen(PC_SSH, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    _pc_procs[cid] = p
    wlock = threading.Lock()

    def answer(a: dict) -> None:          # bridge answers: one JSON line each on the turn's stdin (vgbridge-relay.js)
        with wlock:
            p.stdin.write((json.dumps({"bridge": a}, ensure_ascii=False) + "\n").encode("utf-8"))
            p.stdin.flush()

    def upload(fp: Path) -> str:
        pc_put(cid, fp)
        return fp.name
    bs = bridge.Session(answer, upload, cid) if bri else None

    def feed():
        try:
            with wlock:
                p.stdin.write((json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8"))
                p.stdin.flush()
            if not bri:
                p.stdin.close()
        except OSError:
            pass
    threading.Thread(target=feed, daemon=True).start()
    err: list[str] = []
    threading.Thread(target=lambda: err.extend(x.decode("utf-8", "replace") for x in p.stderr), daemon=True).start()
    killer = threading.Timer(timeout, p.kill)
    killer.start()
    final, io = None, []
    try:
        for raw in p.stdout:
            try:
                ev = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue
            if bs and bs.handle(ev):
                continue
            with _lock:
                s2 = load()
                c2 = _chat(s2, cid)
                if not c2:
                    continue
                _collect_io(ev, io)
                r = apply_event(c2, run, ev)
                if r is not None:
                    final = r
                c2["run"] = run
                save(s2)
        rc = p.wait()
    finally:
        killer.cancel()
        _pc_procs.pop(cid, None)
        if bs:
            from . import web_hands
            web_hands.finish(cid)
        try:
            p.stdin.close()
        except OSError:
            pass
    now = time.time()
    etxt = "".join(err).strip()
    if rc in (42, 43) or "VPN упал" in etxt:
        def cut(x: dict) -> None:
            x.update(status="interrupted", status_text="Прервано: VPN на компе", updated=now, interrupted=msg["id"])
            if isinstance(x.get("run"), dict):
                x["run"]["action"] = "Прервано: VPN на компе"
        _update_chat(cid, cut)
        pc_remote._health["t"] = 0.0
        raise PcError("VPN на компе выключен")

    def finish(x: dict) -> None:
        x["updated"] = now
        if final is not None and not run.get("error"):
            x["status"], x["status_text"] = ("question" if x.get("question") else "done"), ""
        elif x.get("question"):
            x["status"], x["status_text"] = "question", "Ждёт ответа"
        else:
            why = run.get("error") or (etxt.splitlines()[-1][:200] if etxt else "") or "Claude на компе не ответил"
            if rc == 255:
                why = "Нет связи с компом (ssh)"
            x["status"], x["status_text"] = "error", why
    c = _update_chat(cid, finish)
    if final:
        msgs = messages(cid)
        msgs.append({"id": _id("m"), "role": "assistant", "text": final, "ts": now})
        save_messages(cid, msgs)
    log(f"[cc] pc turn {cid} rc={rc} in {now - t0:.0f}s")
    return final or ""


def run_turn_hub(cid: str, timeout: float = 3600) -> str:
    """A paired device: the pending message goes to the owner's server (app/hub.py): files first (compressed when it
    helps), then the turn; claude's stream-json comes back the same way as from the PC."""
    from . import hub
    c = _chat(load(), cid)
    if not c or not c.get("pending"):
        raise PcError("нечего отправлять")
    msg = _with_history(c, next((m for m in messages(cid) if m["id"] == c["pending"]), None))
    if not msg:
        raise PcError("сообщение не найдено")
    paths = [Path(f) for f in msg.get("files") or [] if Path(f).is_file()]
    check_pc_files(paths)
    run = new_run()
    run["msg"] = msg["id"]
    names = []
    for i, p in enumerate(paths):
        run["action"] = f"Отправляю на сервер: {p.name} ({i + 1}/{len(paths)})"
        _update_chat(cid, lambda x: _begin(x, dict(run)))
        names.append(hub.put(cid, p).get("name") or p.name)
    cmd, _env = build_command(c)
    proj = _proj(load(), c.get("project"))
    req = {"cid": cid, "project": (proj or {}).get("name") if (proj or {}).get("hub") else "", "args": cmd[1:],
           "prompt": _sync_before(cid, run, msg.get("text") or ""), "files": names}
    from . import bridge
    bri = bridge.info()
    bs = None
    if bri:                      # Claude there, hands here: its calls come in the stream, answers go back by POST
        req["bridge"] = bri
        bs = bridge.Session(lambda a: hub.bridge_answer(cid, a), upload=lambda p: hub.put(cid, p).get("name") or p.name, cid=cid)
    run["action"] = "Начинает"
    _update_chat(cid, lambda x: _begin(x, run))
    t0 = time.time()
    final, err = None, ""
    try:
        for ev in hub.turn(req, timeout):
            if ev.get("type") == "vg_hub_error":
                err = ev.get("message") or "Claude на сервере не ответил"
                continue
            if bs and bs.handle(ev):
                continue
            with _lock:
                s2 = load()
                c2 = _chat(s2, cid)
                if not c2:
                    continue
                r = apply_event(c2, run, ev)
                if r is not None:
                    final = r
                c2["run"] = run
                save(s2)
    except hub.HubError as e:
        err = str(e)
    now = time.time()

    def finish(x: dict) -> None:
        x["updated"] = now
        if final is not None and not run.get("error"):
            x["status"], x["status_text"] = ("question" if x.get("question") else "done"), ""
        elif x.get("question"):
            x["status"], x["status_text"] = "question", "Ждёт ответа"
        else:
            x["status"], x["status_text"] = "error", run.get("error") or err or "Claude на сервере не ответил"
    _update_chat(cid, finish)
    if final:
        msgs = messages(cid)
        msgs.append({"id": _id("m"), "role": "assistant", "text": final, "ts": now})
        save_messages(cid, msgs)
    hub._cache.pop("me", None)
    log(f"[cc] hub turn {cid} in {now - t0:.0f}s")
    return final or ""


def continue_turn(cid: str) -> None:
    """Bring Windows back if the kill-switch left it asleep (only with the allowed country), then run the turn."""
    def go():
        from . import ve_guard, ve_llm
        if (_chat(load(), cid) or {}).get("device") != "pc" and ve_guard.interrupted():
            try:
                ok = ve_guard.restore()
            except Exception as e:  # noqa: BLE001
                log("[cc] restore failed:", e)
                ok = False
            if not ok:
                _update_chat(cid, lambda x: x.update(status="waiting_backend",
                                                     status_text=f"Ждёт: {ve_llm.vpn_word()} — тогда разбужу Windows"))
                return
        start_turn(cid)
    threading.Thread(target=go, daemon=True).start()


def start_turn(cid: str) -> bool:
    """Run the pending turn in the background (one at a time per chat)."""
    t = _running.get(cid)
    if t and t.is_alive():
        return False

    c = _chat(load(), cid)
    if engine_of(c) == "claude" and (c or {}).get("device") == "hub":  # the owner's server, by code: nothing local
        def go_hub():
            try:
                run_turn_hub(cid)
            except Exception as e:  # noqa: BLE001
                log("[cc] hub turn failed:", e)
                _update_chat(cid, lambda x: x.update(status="error", status_text=str(e)[:300])
                             if x.get("status") in ("running", "waiting_backend") else None)
            finally:
                _sync_after()
        t = threading.Thread(target=go_hub, daemon=True)
        _running[cid] = t
        t.start()
        return True
    if engine_of(c) == "claude" and (c or {}).get("device") == "pc":   # own VPN + kill switch there: no Mac gate, no VM
        def go_pc():
            try:
                run_turn_pc(cid, away=bool(c.get("away")))
            except Exception as e:  # noqa: BLE001
                log("[cc] pc turn failed:", e)
                _update_chat(cid, lambda x: x.update(status="error", status_text=str(e)[:300])
                             if x.get("status") in ("running", "waiting_backend") else None)
            finally:
                _sync_after()
        t = threading.Thread(target=go_pc, daemon=True)
        _running[cid] = t
        t.start()
        return True
    if engine_of(c) in CLI:                     # the grok / codex CLI on this Mac: no VM, no VPN gate
        def go_grok():
            try:
                run_turn_cli(cid)
            except Exception as e:  # noqa: BLE001
                log("[cc] cli turn failed:", e)
                _update_chat(cid, lambda x: x.update(status="error", status_text=str(e)[:300]))
        t = threading.Thread(target=go_grok, daemon=True)
        _running[cid] = t
        t.start()
        return True
    if engine_of(c) == "local":                 # never touches the VM / VPN gate / kill-switch
        def go_local():
            from . import local_agent
            try:
                local_agent.run_local_turn(cid)
            except local_agent.StepLimit as e:       # resumable: «Продолжить» / «продолжай»
                log("[cc] local turn hit the step limit:", cid)
                _update_chat(cid, lambda x: x.update(status="error", status_text=str(e), limit_hit=True))
            except Exception as e:  # noqa: BLE001
                log("[cc] local turn failed:", e)
                _update_chat(cid, lambda x: x.update(status="error", status_text=str(e)[:300]))
        t = threading.Thread(target=go_local, daemon=True)
        _running[cid] = t
        t.start()
        return True

    def go():
        from . import cc_away, ve_llm
        try:
            if cc_away.use(_chat(load(), cid)):          # Windows is off: Claude on the server, hands on this Mac
                try:
                    run_turn_pc(cid, away=True)
                finally:
                    cc_away.collect(cid)
                return
            run_turn(cid)
        except ve_llm.VpnInterrupted:
            log("[cc] turn cut by the VPN kill-switch", cid)
        except ve_llm.VpnBlocked as e:
            log("[cc] turn waits for the country gate:", e)
            txt = (f"Жду VPN в виртуалке ({'/'.join(ve_llm.allowed())}" + (f", сейчас {e.country})" if e.country else ")")
                   if ve_llm.where() == "vm" else f"Ждёт: {ve_llm.vpn_word()} ({e.where}: {e.country or '?'})")
            _update_chat(cid, lambda x: x.update(status="waiting_backend", status_text=txt, wait="vm_vpn"))
        except ve_llm.LlmError as e:
            log("[cc] turn failed:", e)
            if "не запущена" in str(e):              # Windows is off: the message waits for it (never booted by VG)
                _update_chat(cid, lambda x: x.update(status="waiting_backend", wait="vm_off",
                                                     status_text=cc_away.why_not(_chat(load(), cid))))
            else:
                _update_chat(cid, lambda x: x.update(status="error", status_text=str(e)[:300]) if x.get("status") == "running"
                             else x.update(status_text=str(e)[:300]))
        except Exception as e:  # noqa: BLE001
            log("[cc] turn failed:", e)
            _update_chat(cid, lambda x: x.update(status="error", status_text=str(e)[:300]) if x.get("status") == "running"
                         else x.update(status_text=str(e)[:300]))
    t = threading.Thread(target=go, daemon=True)
    _running[cid] = t
    t.start()
    return True
