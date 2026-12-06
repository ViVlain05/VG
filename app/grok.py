"""Grok in VG (Dima, 2026-12-06): xAI's own CLI «Grok Build» (`grok`) signed in with the user's SuperGrok / X Premium+
subscription — no API key. Works for every VG user: install + sign in from VG (setup screen or the GROK tab).

  install:  curl -fsSL https://grok.com/product/build/install.sh | bash      -> ~/.local/bin/grok
  sign in:  `grok login` in Terminal (browser opens; the user signs in there) -> ~/.grok/auth.json
  a turn:   grok -p --prompt-file F --output-format streaming-json --cwd DIR --permission-mode bypassPermissions
            first turn  -s <uuid>  (VG picks the session id), later turns  -r <uuid>  (same conversation)
Runs on this Mac directly: no Windows VM, no VPN gate."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

from .common import HOME, IS_WIN, exe, log, run_in_terminal

BIN_DIRS = [HOME / ".local" / "bin", HOME / ".grok" / "bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
INSTALL_URL = "https://grok.com/product/build/install.sh"
INSTALL_PS1 = "https://grok.com/product/build/install.ps1"     # Windows: -> %USERPROFILE%\.grok\bin\grok.exe
AUTH = HOME / ".grok" / "auth.json"
MODELS_CACHE = HOME / ".grok" / "models_cache.json"
PERMISSION_MODE = "bypassPermissions"
_st: dict = {"t": 0.0, "v": None, "job": None}


def binary() -> str | None:
    for d in BIN_DIRS:
        p = d / exe("grok")
        if p.exists() and os.access(p, os.X_OK):
            return str(p)
    return shutil.which("grok")


def _env() -> dict:
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join(str(d) for d in BIN_DIRS) + os.pathsep + env.get("PATH", "/usr/bin:/bin")
    env.setdefault("TERM", "dumb")
    return env


def logged_in(force: bool = False) -> bool:
    """`grok whoami` says «Not logged in» when there is no valid sign-in. Cached a minute."""
    now = time.time()
    if not force and _st["v"] is not None and now - _st["t"] < 60:
        return _st["v"]
    b = binary()
    ok = False
    if b:
        try:
            r = subprocess.run([b, "whoami"], capture_output=True, text=True, timeout=20, env=_env())
            out = (r.stdout + r.stderr).strip()
            ok = r.returncode == 0 and bool(out) and "not logged in" not in out.lower() and "not signed in" not in out.lower()
        except Exception as e:  # noqa: BLE001
            log("[grok] whoami:", e)
    _st.update(t=now, v=ok)
    return ok


def logged_in_cached() -> bool:
    """Never blocks (the UI polls): the last answer, refreshed in the background; before the first answer —
    «there is a sign-in file»."""
    if _st["v"] is None or time.time() - _st["t"] > 60:
        if not _st.get("busy"):
            _st["busy"] = True

            def go():
                try:
                    logged_in(force=True)
                finally:
                    _st["busy"] = False
            threading.Thread(target=go, daemon=True, name="grok-whoami").start()
    return _st["v"] if _st["v"] is not None else AUTH.exists()


def models() -> list[dict]:
    """[{key, label}] from the CLI's own model cache (filled once signed in); «default» always first."""
    out = [{"key": "default", "label": "Grok", "note": "модель по умолчанию"}]
    try:
        d = json.loads(MODELS_CACHE.read_text())
        items = d.get("models") if isinstance(d, dict) else d
        for m in items or []:
            k = m.get("id") or m.get("name") if isinstance(m, dict) else str(m)
            if k and k != "default" and all(x["key"] != k for x in out):
                out.append({"key": k, "label": (m.get("display_name") or m.get("name") or k) if isinstance(m, dict) else k, "note": ""})
    except Exception:  # noqa: BLE001
        pass
    return out


def public() -> dict:
    b = binary()
    job = _st.get("job") or {}
    return {"installed": bool(b), "logged_in": bool(b) and logged_in_cached(), "models": models(),
            "installing": job.get("state") == "running", "error": job.get("error", "")}


def install() -> None:
    """The official installer, in the background (a minute or so)."""
    if (_st.get("job") or {}).get("state") == "running":
        return
    _st["job"] = {"state": "running"}

    def go():
        try:
            cmd = (["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", f"irm {INSTALL_PS1} | iex"]
                   if IS_WIN else ["/bin/bash", "-c", f"curl -fsSL {INSTALL_URL} | bash"])
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=600, env=_env())
            if r.returncode != 0 or not binary():
                raise RuntimeError((r.stderr or r.stdout or "установка не удалась").strip()[-300:])
            _st["job"] = {"state": "done"}
        except Exception as e:  # noqa: BLE001
            log("[grok] install:", e)
            _st["job"] = {"state": "error", "error": str(e)[:300]}
    threading.Thread(target=go, daemon=True, name="grok-install").start()


def login() -> None:
    """Sign-in happens in Terminal: `grok login` opens the browser, the user signs in with their subscription."""
    b = binary()
    if not b:
        raise RuntimeError("Grok ещё не установлен")
    _st["v"] = None
    run_in_terminal(f'"{b}" login' if IS_WIN else f"{b} login")


# ------------------------------------------------------------------ one turn
def build_command(chat: dict, prompt_file: str) -> list[str]:
    # --prompt-file is itself single-turn; adding -p (--single) makes grok refuse
    cmd = [binary() or "grok", "--prompt-file", prompt_file, "--output-format", "streaming-json",
           "--permission-mode", PERMISSION_MODE]
    cwd = chat.get("cwd")
    if cwd and Path(cwd).is_dir():
        cmd += ["--cwd", cwd]
    if chat.get("model") and chat["model"] != "default":
        cmd += ["-m", chat["model"]]
    if chat.get("session_id"):
        cmd += ["-r", chat["session_id"]]
    else:
        chat["session_id"] = str(uuid.uuid4())
        cmd += ["-s", chat["session_id"]]
    return cmd


TEXT_KEYS = ("text", "delta", "content")
TOOL_LABELS = {"read_file": "Читает файл", "write": "Пишет файл", "search_replace": "Правит файл", "Delete": "Удаляет файл",
               "run_terminal_command": "Терминал", "grep": "Ищет в коде", "glob": "Ищет файлы", "list_dir": "Смотрит папку",
               "web_search": "Ищет в сети", "web_fetch": "Читает страницу", "todo_write": "Планирует",
               "spawn_subagent": "Запускает помощника", "image_gen": "Рисует картинку"}


def fold(ev: dict, acc: dict) -> None:
    """Fold one streaming-json event into acc {text, final, error, action, session_id}. Tolerant of the exact schema:
    deltas append, whole assistant messages replace, a result / done event carries the final answer."""
    t = str(ev.get("type") or ev.get("event") or "").lower()
    if ev.get("session_id") or ev.get("sessionId"):
        acc["session_id"] = ev.get("session_id") or ev.get("sessionId")
    # Grok Build 2.x real schema: {"type":"text"|"thought","data":…}, tool_call / tool_call_update, usage, end.
    if t == "text" and isinstance(ev.get("data"), str):
        if acc.pop("_tool_gap", False) and acc.get("text"):
            acc["text"] = acc["text"].rstrip() + "\n\n"
        acc["text"] = acc.get("text", "") + ev["data"]
        acc["action"] = "Пишет ответ"
        return
    if t == "thought":
        acc["action"] = "Думает"
        return
    if t == "tool_call":
        name = ev.get("toolName") or ev.get("title") or "инструмент"
        acc["action"] = TOOL_LABELS.get(name, f"Работает: {name}")
        acc["_tool_gap"] = True
        return
    if t in ("tool_call_update", "usage", "available_commands"):
        return
    if t == "end":
        sr = str(ev.get("stopReason") or "")
        if sr and sr not in ("end_turn", "stop", "max_turns") and not acc.get("text"):
            acc["error"] = f"Grok остановился: {sr}"
        return
    if t == "error" or ev.get("is_error"):
        acc["error"] = str(ev.get("message") or ev.get("error") or ev.get("result") or "ошибка Grok")[:300]
        return
    if t in ("result", "done", "final", "complete", "completed"):
        r = ev.get("result") or ev.get("text") or ev.get("content") or ev.get("message")
        if isinstance(r, dict):
            r = r.get("text") or r.get("content")
        if isinstance(r, str) and r.strip():
            acc["final"] = r
        return
    if "tool" in t:
        name = ev.get("name") or ev.get("tool") or (ev.get("tool_call") or {}).get("name") or "инструмент"
        acc["action"] = f"Работает: {name}"
        return
    if "thinking" in t or "reasoning" in t:
        acc["action"] = "Думает"
        return
    msg = ev.get("message") if isinstance(ev.get("message"), dict) else None
    if msg and (msg.get("role") == "assistant"):
        c = msg.get("content")
        if isinstance(c, list):
            c = "".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") in (None, "text"))
        if isinstance(c, str) and c.strip():
            acc["text"] = c
            acc["action"] = "Пишет ответ"
        return
    for k in TEXT_KEYS:
        v = ev.get(k)
        if isinstance(v, str) and v:
            acc["text"] = acc.get("text", "") + v if "delta" in t or k == "delta" else (v if "message" in t else acc.get("text", "") + v)
            acc["action"] = "Пишет ответ"
            return


def run(chat: dict, prompt: str, stage: Path, on_update=None, timeout: float = 3600) -> dict:
    """Run one turn; returns acc. on_update(acc) is called as events arrive (live action line)."""
    stage.mkdir(parents=True, exist_ok=True)
    pf = stage / "prompt.md"
    pf.write_text(prompt, encoding="utf-8")
    cmd = build_command(chat, str(pf))
    acc: dict = {"text": "", "final": "", "error": "", "action": "Начинает", "session_id": chat.get("session_id"), "cmd": cmd}
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=_env(),
                         cwd=chat.get("cwd") if chat.get("cwd") and Path(chat["cwd"]).is_dir() else str(HOME))
    acc["proc"] = p
    t0 = time.time()
    plain = []
    for line in p.stdout:
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            plain.append(line)
            continue
        if isinstance(ev, dict):
            fold(ev, acc)
            if on_update:
                on_update(acc)
        if time.time() - t0 > timeout:
            p.kill()
            acc["error"] = "Grok думал слишком долго"
            break
    err = (p.stderr.read() or "").strip()
    p.wait()
    if not acc["final"] and not acc["text"] and plain:
        acc["final"] = "\n".join(plain)
    if p.returncode and not acc["error"] and not (acc["final"] or acc["text"]):
        e = err or "\n".join(plain) or f"grok завершился с кодом {p.returncode}"
        if re.search(r"not (signed|logged) in", e, re.I):
            e = "Grok не подключён: войди своей подпиской (вкладка GROK → «Войти»)"
            _st["v"] = False
        acc["error"] = e[-300:]
    acc.pop("proc", None)
    return acc
