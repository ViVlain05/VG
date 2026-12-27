"""One set of Claude Code chats for VG and for the Claude app in the Windows VM (Dima, 2026-12-25: «чтобы я мог сесть,
работать внутри VG, и я продолжу с того же места»).

Both keep a conversation in the same file inside Windows, so nothing is copied back: VG continues the app's session with
`claude --resume`, the app reads VG's turns from that file. What this module adds:
  * app -> VG: app/cc_win.py runs in Windows and writes the app's chats to ~/.vg_llm/mirror; apply() folds them into VG's
    list (new chats, messages, titles, archive, «работает»). While VG's own turn runs, that chat is left alone.
  * VG -> app: before() and after() a turn end the app's idle process of that chat (it holds an old copy in memory and
    would drop VG's turns); a working one makes VG's message wait. A chat born in VG is shown in the app after its first turn.
Only for the owner's Mac with the VM; everything here is silent when there is no Windows, no Python in it, or no app."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from .common import log, read_json, write_json

EVERY = 2.0
STALE = 90.0               # no word from Windows for this long: «работает» in the app can't be known any more
_st: dict = {"proc": None, "py": None, "py_t": 0.0, "seen": 0.0, "sig": None, "rows": {}, "started": False}
_apply_lock = threading.Lock()


def folder() -> Path:
    from . import ve_llm
    return ve_llm.STAGE / "mirror"


def dropped_file() -> Path:
    from . import cc
    return cc.CC / "mirror_dropped.json"


def available() -> bool:
    """The owner's Mac with Parallels, and Claude's network rule set to «VPN is inside Windows»."""
    from . import cc, setup, ve_llm
    return bool(ve_llm.prlctl()) and setup.owner() and not cc.guest() and ve_llm.where() == "vm"


def _vm() -> str | None:
    from . import ve_llm
    v = ve_llm.vm_pick() or {}
    return v["name"] if v.get("state") == "running" else None


FIND_PY = r"""
$p = @(Get-Command python -All -ErrorAction SilentlyContinue | ForEach-Object Source | Where-Object { $_ -notmatch 'WindowsApps' })
$p += Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\*\python.exe", 'C:\Program Files\Python*\python.exe' -ErrorAction SilentlyContinue | ForEach-Object FullName
$h = @('\\Mac\Home', '\\psf\Home') | Where-Object { Test-Path "$_\.vg_llm" } | Select-Object -First 1
"VG_PY=" + ($p | Select-Object -First 1) + "|" + $h
"""


def _python(vm: str) -> tuple[str, str] | None:
    """(python.exe in Windows, how Windows sees the Mac's home); looked up again after ten minutes if missing."""
    if _st["py"]:
        return _st["py"]
    if time.time() - _st["py_t"] < 600:
        return None
    from . import ve_llm
    _st["py_t"] = time.time()
    _, out = ve_llm.guest_ps(vm, FIND_PY, 60)
    m = re.search(r"VG_PY=([^|\r\n]+)\|([^\r\n]+)", out)
    if not m:
        log("[mirror] no Python in Windows:", out.strip()[-200:])
        return None
    _st["py"] = (m.group(1).strip(), m.group(2).strip())
    return _st["py"]


def _put_script() -> None:
    d = folder()
    d.mkdir(parents=True, exist_ok=True)
    for n in ("cc_carry.py", "cc_win.py"):
        src, dst = Path(__file__).with_name(n), d / n
        if not dst.exists() or dst.read_bytes() != src.read_bytes():
            shutil.copyfile(src, dst)


def _tool(vm: str, *args: str, timeout: float = 60) -> str:
    """One short command of cc_win.py in Windows; its last line («VG_FREE …»), '' without Python there, «failed» = no answer."""
    from . import ve_llm
    py = _python(vm)
    if not py:
        return ""
    _put_script()
    for n in range(3):                      # Parallels refuses a command now and then («PrlJob_GetRetCode»): once more
        _, out = ve_llm.guest(vm, [py[0], "-X", "utf8", "-B", py[1] + "\\.vg_llm\\mirror\\cc_win.py", *args], timeout)
        m = re.findall(r"VG_(?:FREE|OPEN) (\w+)", out)
        if m:
            return m[-1]
        log("[mirror]", args[0], "failed:", out.strip()[-300:])
        time.sleep(1 + n)
    return "failed"


# ------------------------------------------------------------------ the helper in Windows
def _beat() -> None:
    try:
        write_json(folder() / "beat", time.time())
    except OSError as e:
        log("[mirror] beat:", e)


def _ensure() -> None:
    """Keep one cc_win.py loop running in Windows. It stops by itself when VG is gone (no beat)."""
    from . import ve_llm
    p = _st["proc"]
    if p and p.poll() is None:
        return
    if p:
        log("[mirror] helper ended, code", p.returncode)
        _st["proc"] = None
        _st["wait"] = time.time() + 20
        return
    if time.time() < _st.get("wait", 0):
        return
    _st["wait"] = time.time() + 20                  # Windows asleep / no Python: look again a bit later
    if not available():
        return
    vm = _vm()
    py = _python(vm) if vm else None
    if not py:
        return
    _put_script()
    _beat()
    g = py[1] + "\\.vg_llm\\mirror"
    _st["proc"] = subprocess.Popen([ve_llm.prlctl(), "exec", vm, "--current-user", py[0], "-X", "utf8", "-B", g + "\\cc_win.py",
                                    "loop", g], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    log("[mirror] following the Claude app's chats")


def _loop() -> None:
    n = 0
    while True:
        try:
            _ensure()
            if n % 5 == 0:
                _beat()
            n += 1
            tick()
            from . import cc_away
            cc_away.tick()
        except Exception as e:  # noqa: BLE001
            log("[mirror]", type(e).__name__, e)
        time.sleep(EVERY)


def start() -> None:
    if _st["started"]:
        return
    from . import ve_llm
    if not ve_llm.prlctl():
        return
    _st["started"] = True
    _forget_running()                  # «работает» left over from the last run
    threading.Thread(target=_loop, name="cc-mirror", daemon=True).start()


def stop() -> None:
    """VG quits: the helper sees another owner and goes at once instead of a minute later."""
    if not _st["started"]:
        return
    try:
        write_json(folder() / "owner.json", "none")
    except OSError:
        pass


def tick() -> None:
    p = folder() / "index.json"
    alive = bool(_st["proc"] and _st["proc"].poll() is None)
    if alive:
        _st["seen"] = time.time()
    if not alive and time.time() - _st["seen"] > STALE:
        if _st["rows"]:
            _st["rows"], _st["sig"] = {}, None
            _forget_running()
        return
    try:
        m = p.stat().st_mtime_ns
    except OSError:
        return
    if m == _st["sig"] and not _st.get("again"):
        return
    d = read_json(p, None)
    if not isinstance(d, dict):
        return
    _st["sig"] = m
    _st["again"] = apply(d.get("chats") or [])


def _forget_running() -> None:
    from . import cc
    with cc._lock:
        s = cc.load()
        hit = [c for c in s["chats"] if c.get("app_busy")]
        for c in hit:
            _idle(c)
        if hit:
            cc.save(s)


# ------------------------------------------------------------------ app -> VG
def _norm(t) -> str:
    return re.sub(r"\s+", " ", str(t or "")).strip()


def _same(vg: tuple, app: tuple) -> bool:
    """The same message, both as (role, text): VG may have sent more than its bubble shows (a quote above it), or kept
    only the end of an answer."""
    return vg[0] == app[0] and (vg[1] == app[1] or bool(vg[1]) and app[1].endswith(vg[1]))


def mac_path(p: str) -> str:
    r"""\\Mac\Home\X -> ~/X as the Mac knows it (the way back of cc.guest_path)."""
    from . import cc
    m = re.match(r"^\\\\(?:Mac|psf)\\([^\\]+)\\?(.*)$", p, re.I)
    if not m:
        return p
    share, rest = m.group(1), m.group(2).replace("\\", "/")
    root = cc.HOME if share.lower() == "home" else Path("/") if share.lower() == "allfiles" else Path("/Volumes") / share
    return str(root / rest)


_login: dict = {"t": 0.0, "ok": True}


def signed_out() -> None:
    _login.update(t=time.time(), ok=False)


def signed_in() -> bool:
    """Claude Code in Windows is signed in again (asked once in 30 s; only files are read there, nothing is sent)."""
    if _login["ok"] or time.time() - _login["t"] < 30:
        return _login["ok"]
    _login["t"] = time.time()
    from . import ve_llm
    vm = _vm()
    exe = (ve_llm.probe_claude(vm) or {}).get("path") if vm else None
    if exe:
        _, out = ve_llm.guest(vm, ["cmd", "/c", exe, "auth", "status"], 40)
        _login["ok"] = bool(re.search(r'"loggedIn"\s*:\s*true', out))
    return _login["ok"]


def login_window() -> None:
    """«Войти»: a window in Windows with Claude Code's own sign-in; the person signs in there. RuntimeError = why not."""
    from . import ve_llm
    vm = _vm()
    if not vm:
        raise RuntimeError("Виртуалка с Windows выключена")
    exe = str((ve_llm.probe_claude(vm, force=True) or {}).get("path") or "")
    if not exe or "'" in exe:
        raise RuntimeError("Claude Code в Windows не найден")
    inner = f"& '{exe}' auth login --claudeai; Start-Sleep 4"
    _, out = ve_llm.guest_ps(vm, "Start-Process powershell -ArgumentList '-NoProfile','-Command',\"%s\"; 'VG_LOGIN'" % inner, 40)
    if "VG_LOGIN" not in out:
        raise RuntimeError("Виртуалка не ответила, попробуй ещё раз")


def _several(olds: list[tuple], i: int, key: tuple) -> int:
    """How many user messages of VG from the i-th on make up this one of the app (sent together from the queue); 0 = no."""
    text = ""
    for k in range(i, len(olds)):
        if olds[k][0] != "user":
            break
        text = _norm(text + " " + olds[k][1])
        if k > i and key[1] == text:
            return k - i + 1
        if not key[1].startswith(text):
            break
    return 0


def merge(old: list[dict], new: list[dict]) -> list[dict]:
    """The app's view of the conversation with VG's own extras (its ids, files, media cards, replies) kept on the same
    messages, plus the last things typed in VG that never reached Claude."""
    out, i = [], 0
    img = folder() / "img"
    old = [o for o in old if o.get("role") in ("user", "assistant")]
    olds = [(o["role"], _norm(o.get("text"))) for o in old]
    for m in new:
        key = (m["role"], _norm(m["text"]))
        if m["role"] == "user":
            at = next((k for k in range(i, len(old)) if _several(olds, k, key)), None)
            if at is not None:                       # its own bubbles stay as they were typed
                n = _several(olds, at, key)
                out += old[at:at + n]
                i = at + n
                continue
        hit = next((k for k in range(i, len(old)) if _same(olds[k], key)), None)
        files = [mac_path(f) for f in m.get("files") or []] + [str(img / n) for n in m.get("img") or []]
        base = {"id": "w" + m["key"].replace("-", "")[:20], "role": m["role"], "text": m["text"], "ts": m["ts"]}
        if m["role"] == "user":
            base["files"] = files
        if hit is not None:
            o = old[hit]
            keep = {k: v for k, v in o.items() if k not in ("text", "ts") or m["role"] == "user" and k == "text"}
            if m["role"] == "user" and o.get("files"):
                keep["files"] = o["files"]
            elif m["role"] == "user":
                keep["files"] = files
            base.update(keep)
            i = hit + 1
        out.append(base)
    last = max((m["ts"] or 0 for m in new), default=0)
    out += [o for o in old[i:] if o.get("role") == "user" and (o.get("ts") or 0) > last]
    return out


def _idle(c: dict) -> None:
    c.pop("app_busy", None)
    if c.get("status") == "running":
        c["status"], c["status_text"], c["run"] = "done", "", None


def _project(s: dict, cwd: str) -> str:
    from . import cc
    key = cwd.rstrip("\\/").lower()
    for p in s["projects"]:
        if str(p.get("path") or "").rstrip("\\/").lower() == key and cc.proj_engine(p) == "claude":
            return p["id"]
    p = {"id": cc._id("p"), "name": cwd.rstrip("\\/").replace("/", "\\").split("\\")[-1] or cwd, "path": cwd.rstrip("\\/"),
         "parent": None, "created": time.time(), "open": False}
    s["projects"].append(p)
    return p["id"]


def _effort(e: str) -> str:
    return {"xhigh": "extra"}.get(e, e if e in ("low", "medium", "high", "max") else "high")


def _mine(cc, c: dict) -> bool:
    """VG's own turn (running, waiting, parked): the app's copy is behind, hands off."""
    t = cc._running.get(c["id"])
    return bool(t and t.is_alive() or c.get("away") or c.get("pending") or c.get("status") == "waiting_backend"
                or c.get("status") == "running" and not c.get("app_busy"))


def apply(rows: list[dict]) -> bool:
    """Fold the app's list into VG's. True = something was left for later (a chat busy here, a file half-written)."""
    from . import cc
    with _apply_lock:
        _st["rows"] = {r["app_id"]: r for r in rows}
        gone = set(read_json(dropped_file(), []) or [])
        later, news = False, {}
        s = cc.load()
        by = {c["app_id"]: c for c in s["chats"] if c.get("app_id")}
        by_sid = {c["session_id"]: c for c in s["chats"] if c.get("session_id") and not c.get("app_id")
                  and not c.get("hidden") and cc.engine_of(c) == "claude" and c.get("device") not in ("pc", "hub")}
        for r in rows:                                   # read the changed conversations before taking the lock
            c = by.get(r["app_id"]) or next((by_sid[x] for x in [r["sid"], *(r.get("prior") or [])] if x in by_sid), None)
            if r["app_id"] in gone or r["archived"] or not r.get("rev") or c and c.get("app_rev") == r["rev"]:
                continue
            d = read_json(folder() / f"{r['app_id']}.json", None)
            if isinstance(d, dict) and d.get("rev") == r["rev"]:
                news[r["app_id"]] = d["msgs"]
            else:
                later = True
        with cc._lock:
            s = cc.load()
            before = json.dumps(s, ensure_ascii=False, sort_keys=True)
            by = {c["app_id"]: c for c in s["chats"] if c.get("app_id")}
            by_sid = {c["session_id"]: c for c in s["chats"] if c.get("session_id") and not c.get("app_id")
                      and not c.get("hidden") and cc.engine_of(c) == "claude" and c.get("device") not in ("pc", "hub")}
            for r in rows:
                if r["app_id"] in gone:
                    continue
                c = by.get(r["app_id"]) or next((by_sid[x] for x in [r["sid"], *(r.get("prior") or [])] if x in by_sid), None)
                msgs = news.get(r["app_id"])
                if not c:
                    if r["archived"] or not msgs:
                        continue
                    c = {"id": cc._id("c"), "title": "", "project": _project(s, r["cwd"]), "cwd": r["cwd"], "engine": "claude",
                         "device": "mac", "model": cc.norm_model(r["model"]), "effort": _effort(r["effort"]), "ultra": False,
                         "created": r["created"] or time.time(), "updated": r["updated"] or time.time(), "session_id": r["sid"],
                         "status": "done", "status_text": "", "run": None, "opened": time.time()}
                    s["chats"].append(c)
                if _mine(cc, c):
                    later = True
                    continue
                later = _row(cc, c, r, msgs) or later
            ids = {c["app_id"]: c["id"] for c in s["chats"] if c.get("app_id")}
            for r in rows:                                   # chats inside a chat, as in the app
                kid, up = ids.get(r["app_id"]), ids.get(r.get("parent") or "")
                if kid and up and kid != up:
                    cc._chat(s, kid)["parent"] = up
            if json.dumps(s, ensure_ascii=False, sort_keys=True) != before:
                cc.save(s)
        return later


def _row(cc, c: dict, r: dict, msgs: list[dict] | None) -> bool:
    c["app_id"], c["session_id"], c["cwd"], c["imported"] = r["app_id"], r["sid"], r["cwd"], "windows"
    if r["title"] and r["title"] != c.get("app_title"):
        c["title"], c["app_title"] = r["title"][:80], r["title"]
    if r["archived"] != bool(c.get("app_arch")):
        c["archived"] = c["app_arch"] = r["archived"]
    if msgs is not None:
        if not cc.messages(c["id"]) or c.get("app_rev") != r["rev"]:
            cc.save_messages(c["id"], merge(cc.messages(c["id"]), msgs))
        c["app_rev"] = r["rev"]
        last = max((m["ts"] or 0 for m in msgs), default=0)
        # while the app works, the chat's place in the list is by the question, not by every step: two chats at work would
        # keep swapping places
        place = max((m["ts"] or 0 for m in msgs if m["role"] == "user"), default=0) or last if r["status"] not in ("", "idle") else last
        if last > (c.get("updated") or 0) + 2 or not c.get("updated"):
            c["updated"] = max(place, c.get("updated") or 0) or last
            for k in ("question", "limit_hit", "interrupted", "error"):      # the talk went on in the app
                c.pop(k, None)
            if c.get("status") in ("question", "error", "interrupted"):
                c["status"], c["status_text"] = "done", ""
        elif c.get("status") == "done" and last:
            c["updated"] = last
    if r["status"] not in ("", "idle"):
        ask = r["status"] == "waiting"
        run = c.get("run") if c.get("app_busy") and isinstance(c.get("run"), dict) else cc.new_run()
        run["action"] = "Ждёт тебя в приложении Claude" if ask else \
            (cc.TOOL_WORDS.get(r["act"]) or "Работает") + " · в приложении Claude"
        c.update(status="running", status_text="", run=run, app_busy=True)
    elif c.get("app_busy"):
        _idle(c)
    return False


def drop(chats: list[dict]) -> None:
    """Deleted in VG: it goes only from VG's list (the app keeps its own), and must not come back with the next look."""
    ids = [c["app_id"] for c in chats if c.get("app_id")]
    if ids:
        write_json(dropped_file(), sorted(set(read_json(dropped_file(), []) or []) | set(ids)))


# ------------------------------------------------------------------ VG -> app
def busy(c: dict) -> bool:
    """The app works in this chat right now (as last seen)."""
    return (_st["rows"].get(c.get("app_id") or "") or {}).get("status") not in (None, "", "idle")


def before(c: dict, vm: str) -> str | None:
    """Right before VG's turn in a chat that has a session: None = go, else why the message has to wait."""
    from . import cc
    if not c.get("session_id") or not cc.is_win(c.get("cwd")) or not available():
        return None
    r = _tool(vm, "free", c["session_id"])
    if r == "busy":
        return "Жду: в этом чате сейчас работает приложение Claude"
    if r == "tasks":
        return "Жду: в приложении Claude ещё идёт фоновая задача этого чата"
    if r == "failed":                        # going on blindly could split the conversation in two
        return "Жду: виртуалка не отвечает, пробую ещё"
    return None


def after(cid: str, vm: str) -> None:
    """After VG's turn: the app may have opened the chat meanwhile with the old text in memory; a chat born here appears there."""
    from . import cc
    try:
        c = cc._chat(cc.load(), cid)
        if not c or c.get("hidden") or not c.get("session_id") or not cc.is_win(c.get("cwd")) or not available():
            return
        if c.get("app_id"):
            _tool(vm, "free", c["session_id"])
        elif c.get("status") in ("done", "question") and not c.get("app_open"):
            if _tool(vm, "open", c["session_id"]) == "ok":
                cc._update_chat(cid, lambda x: x.update(app_open=True, imported="windows"))
                log("[mirror] shown in the Claude app:", cid)
    except Exception as e:  # noqa: BLE001
        log("[mirror] after turn:", e)
