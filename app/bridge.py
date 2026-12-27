"""The bridge (Dima, 2026-12-07): Claude Code thinks on the server (the home PC's WSL sandbox: the owner over ssh, a
paired device through the hub) and works with its hands on the computer the user sits at — this one, through VG.

  server: vgbridge-mcp gives Claude the tools mcp__vg__run / read_file / write_file / list_dir / upload_to_server /
          send_to_computer; a call travels in the turn's stream as {"type": "vg_bridge", id, tool, input}
  here:   execute() runs it and the answer goes back (ssh: the turn's stdin; hub: POST /hub/bridge/<cid>)

Off by default: the user turns it on for this computer (Settings → Сервер «Claude может работать на этом компьютере»).
Every call shows in the chat like any other tool (cc.TOOL_WORDS) and is logged here."""
from __future__ import annotations

import base64
import os
import platform
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from flask import Blueprint, jsonify, request

from .common import HOME, IS_WIN, log, read_json, write_json

bp = Blueprint("bridge", __name__)
CFG = HOME / ".config" / "vg" / "bridge.json"
OUT_MAX = 30_000              # characters of a command's output / a file read that go back to Claude
READ_MAX = 400_000            # bytes of a text file read at once
LIST_MAX = 400
RUN_DEF, RUN_MAX = 120, 3600
NOWIN = 0x08000000            # CREATE_NO_WINDOW


# ------------------------------------------------------------------ settings
def enabled() -> bool:
    return bool((read_json(CFG, {}) or {}).get("on"))


def set_enabled(on: bool) -> None:
    CFG.parent.mkdir(parents=True, exist_ok=True)
    c = read_json(CFG, {}) or {}
    c["on"] = bool(on)
    c["asked"] = True                 # the user decided (in the chat's question or in Settings): don't ask again
    write_json(CFG, c)
    log("[bridge]", "on" if on else "off")


def os_key() -> str:
    return "windows" if IS_WIN else "mac" if platform.system() == "Darwin" else "linux"


def info() -> dict | None:
    """What the server needs to know about this computer (None = bridge off)."""
    if not enabled():
        return None
    name = (socket.gethostname() or "").split(".")[0] or ("Windows" if IS_WIN else "Mac")
    from . import web_hands
    return {"os": os_key(), "name": name[:60], "home": str(HOME), "browser": web_hands.available()}


# ------------------------------------------------------------------ execution
def _path(p) -> Path:
    s = str(p or "").strip()
    if not s:
        raise ValueError("не указан путь")
    if not IS_WIN:                    # a path from inside Windows: its copy on the Mac (app/cc_away.py)
        from . import cc_away
        s = cc_away.to_mac(s)
    p = Path(os.path.expandvars(os.path.expanduser(s)))
    return p if p.is_absolute() else HOME / p


def _clip(t: str, n: int = OUT_MAX) -> str:
    return t if len(t) <= n else t[: n // 3] + f"\n…[пропущено {len(t) - n} символов]…\n" + t[-(n * 2 // 3):]


def run_cmd(inp: dict) -> tuple[bool, str]:
    cmd = str(inp.get("command") or "").strip()
    if not cmd:
        return False, "Пустая команда"
    t = min(RUN_MAX, max(5, int(float(inp.get("timeout_sec") or RUN_DEF))))
    cwd = _path(inp["cwd"]) if inp.get("cwd") else HOME
    if not cwd.is_dir():
        return False, f"Нет такой папки: {cwd}"
    if IS_WIN:
        argv = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $OutputEncoding=[Text.Encoding]::UTF8; " + cmd]
        kw = {"creationflags": NOWIN}
    else:
        argv = [os.environ.get("SHELL") or "/bin/zsh", "-lc", cmd]
        kw = {}
    try:
        r = subprocess.run(argv, cwd=str(cwd), capture_output=True, timeout=t, stdin=subprocess.DEVNULL, **kw)
    except subprocess.TimeoutExpired as e:
        out = ((e.stdout or b"") + (e.stderr or b"")).decode("utf-8", "replace")
        return False, _clip(out) + f"\n[остановлено: дольше {t} с]"
    except OSError as e:
        return False, f"Не запустилось: {e}"
    out = (r.stdout or b"").decode("utf-8", "replace").replace("\r\n", "\n")
    err = (r.stderr or b"").decode("utf-8", "replace").replace("\r\n", "\n")
    text = out + (("\n[stderr]\n" + err) if err.strip() else "")
    return r.returncode == 0, _clip(text.strip() or "(пусто)") + f"\n[код выхода {r.returncode}]"


def read_file(inp: dict) -> tuple[bool, str]:
    p = _path(inp.get("path"))
    if not p.is_file():
        return False, f"Нет такого файла: {p}"
    size = p.stat().st_size
    with open(p, "rb") as f:
        raw = f.read(READ_MAX)
    if b"\0" in raw[:8192]:
        return False, f"Это не текст (двоичный файл, {size} байт). Чтобы обработать — upload_to_server."
    lines = raw.decode("utf-8", "replace").splitlines()
    off = max(1, int(inp.get("offset") or 1))
    lim = int(inp.get("limit") or 0) or len(lines)
    part = lines[off - 1: off - 1 + lim]
    body = "\n".join(f"{i:>6}\t{ln}" for i, ln in enumerate(part, off))
    more = "\n[файл обрезан: читай дальше с offset]" if size > READ_MAX or off - 1 + lim < len(lines) else ""
    return True, _clip(body, OUT_MAX * 3) + more


def write_file(inp: dict) -> tuple[bool, str]:
    p = _path(inp.get("path"))
    p.parent.mkdir(parents=True, exist_ok=True)
    data = str(inp.get("content") or "")
    with open(p, "a" if inp.get("append") else "w", encoding="utf-8", newline="") as f:
        f.write(data)
    return True, f"Записано: {p} ({len(data.encode('utf-8'))} байт)"


def list_dir(inp: dict) -> tuple[bool, str]:
    p = _path(inp.get("path") or "~")
    if not p.is_dir():
        return False, f"Нет такой папки: {p}"
    rows = []
    for i, e in enumerate(sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))):
        if i >= LIST_MAX:
            rows.append(f"… и ещё (показано {LIST_MAX})")
            break
        try:
            rows.append(f"{e.name}/" if e.is_dir() else f"{e.name}  ({e.stat().st_size} байт)")
        except OSError:
            rows.append(e.name)
    return True, f"{p}\n" + ("\n".join(rows) or "(пусто)")


def execute(tool: str, inp: dict, upload=None, cid: str = "") -> dict:
    """One bridge call -> {ok, text[, name, image]}. upload(path) -> server file name (for upload_to_server)."""
    if tool.startswith("web_"):                      # VG's browser (app/web_hands.py)
        from . import web_hands
        return web_hands.execute(cid, tool, inp)
    t0 = time.time()
    try:
        if tool == "run":
            ok, text = run_cmd(inp)
        elif tool == "read_file":
            ok, text = read_file(inp)
        elif tool == "write_file":
            ok, text = write_file(inp)
        elif tool == "list_dir":
            ok, text = list_dir(inp)
        elif tool == "upload_to_server":
            p = _path(inp.get("path"))
            if not p.is_file():
                return {"ok": False, "text": f"Нет такого файла: {p}"}
            if not upload:
                return {"ok": False, "text": "Отправка на сервер здесь недоступна"}
            name = upload(p)
            return {"ok": True, "name": name, "text": f"{p.stat().st_size} байт"}
        else:
            return {"ok": False, "text": f"Неизвестный инструмент: {tool}"}
    except Exception as e:  # noqa: BLE001
        ok, text = False, f"Ошибка: {e}"
    log(f"[bridge] {tool} {'ok' if ok else 'fail'} {time.time() - t0:.1f}s", str(inp.get("command") or inp.get("path") or "")[:120])
    return {"ok": ok, "text": text}


class Receiver:
    """A file the server sends to this computer (send_to_computer): base64 chunks -> a temp file -> its place."""

    def __init__(self, inp: dict):
        self.inp = inp
        self.name = Path(str(inp.get("name") or "file")).name or "file"
        fd, self.tmp = tempfile.mkstemp(prefix="vgbridge-", suffix=".part")
        self.f = os.fdopen(fd, "wb")
        self.got = 0

    def add(self, b64: str) -> None:
        b = base64.b64decode(b64)
        self.got += len(b)
        self.f.write(b)

    def finish(self, error: str | None = None) -> dict:
        self.f.close()
        if error:
            os.unlink(self.tmp)
            return {"ok": False, "text": "Не получилось передать файл: " + error}
        try:
            d = _path(self.inp.get("dest") or "~/Downloads")
            dest = d / self.name if (d.is_dir() or str(self.inp.get("dest") or "").endswith(("/", "\\"))) else d
            dest.parent.mkdir(parents=True, exist_ok=True)
            import shutil
            shutil.move(self.tmp, dest)
        except Exception as e:  # noqa: BLE001
            try:
                os.unlink(self.tmp)
            except OSError:
                pass
            return {"ok": False, "text": f"Не получилось сохранить: {e}"}
        log("[bridge] received", dest, self.got, "bytes")
        return {"ok": True, "text": f"Сохранено у пользователя: {dest} ({self.got} байт)"}


class Session:
    """The bridge side of one running turn: events in, answers out through send(answer_dict)."""

    def __init__(self, send, upload=None, cid: str = ""):
        self.send, self.upload, self.cid = send, upload, cid
        self.rx: dict[str, Receiver] = {}

    def _answer(self, cid: str, r: dict) -> None:
        try:
            self.send({"id": cid, **r})
        except Exception as e:  # noqa: BLE001
            log("[bridge] answer failed:", e)

    def handle(self, ev: dict) -> bool:
        """True if the event was the bridge's (not Claude's)."""
        t = ev.get("type")
        if t == "vg_bridge":
            bid, tool, inp = str(ev.get("id") or ""), str(ev.get("tool") or ""), ev.get("input") or {}
            if tool == "send_to_computer":
                try:
                    self.rx[bid] = Receiver(inp)
                except OSError as e:
                    self._answer(bid, {"ok": False, "text": str(e)})
                return True
            threading.Thread(target=lambda: self._answer(bid, execute(tool, inp, self.upload, self.cid)), daemon=True,
                             name="bridge-call").start()
            return True
        if t == "vg_bridge_data":
            bid = str(ev.get("id") or "")
            r = self.rx.get(bid)
            if not r:
                return True
            if ev.get("b64"):
                r.add(ev["b64"])
            if ev.get("end"):
                self.rx.pop(bid, None)
                res = r.finish(ev.get("error"))
                threading.Thread(target=lambda: self._answer(bid, res), daemon=True).start()
            return True
        return False


# ------------------------------------------------------------------ routes
@bp.get("/api/bridge")
def api_state():
    return jsonify(ok=True, on=enabled(), asked=bool((read_json(CFG, {}) or {}).get("asked")), os=os_key(),
                   name=(socket.gethostname() or "").split(".")[0])


@bp.post("/api/bridge")
def api_set():
    set_enabled(bool((request.get_json(silent=True) or {}).get("on")))
    return api_state()
