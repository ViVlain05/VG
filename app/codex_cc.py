"""Codex (OpenAI) as a CC chat engine (Dima, 2026-12-06): the `codex` CLI signed in with the user's ChatGPT plan.
Same shape as app/grok.py: public() / models() / install() / login() / run().

  install:  the setup component «codex» (GitHub release -> VG/bin/codex), or Homebrew's /opt/homebrew/bin/codex
  sign in:  `codex login` in Terminal (browser opens) -> ~/.codex/auth.json
  a turn:   codex exec --json --skip-git-repo-check -c sandbox_mode="workspace-write" -C DIR -   (prompt on stdin)
            later turns:  codex exec resume --json … <thread_id> -        (thread_id comes in «thread.started»)
Runs on this Mac directly: no Windows VM, no VPN gate."""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from .common import BIN, HOME, IS_WIN, SYS_PATH, exe, log, run_in_terminal

AUTH = HOME / ".codex" / "auth.json"
SANDBOX = ['-c', 'sandbox_mode="workspace-write"', '-c', 'sandbox_workspace_write.network_access=true']
MODELS = [{"key": "default", "label": "GPT", "note": "модель по умолчанию из Codex"}]
_st: dict = {"t": 0.0, "v": None}
TOOL_LABELS = {"command_execution": "Терминал", "file_change": "Правит файлы", "web_search": "Ищет в сети",
               "todo_list": "Планирует", "reasoning": "Думает"}


def binary() -> str | None:
    from .ve_parse import codex_bin
    b = codex_bin()
    if b:
        return b
    p = BIN / exe("codex")
    return str(p) if p.exists() and os.access(p, os.X_OK) else None


def _env() -> dict:
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join([str(BIN), SYS_PATH, env.get("PATH", "")])
    env.setdefault("TERM", "dumb")
    return env


def logged_in(force: bool = False) -> bool:
    """`codex login status` -> «Logged in using ChatGPT» / «Not logged in». Cached a minute."""
    now = time.time()
    if not force and _st["v"] is not None and now - _st["t"] < 60:
        return _st["v"]
    b = binary()
    ok = False
    if b:
        try:
            r = subprocess.run([b, "login", "status"], capture_output=True, text=True, timeout=20, env=_env())
            out = (r.stdout + r.stderr).lower()
            ok = r.returncode == 0 and "logged in" in out and "not logged" not in out
        except Exception as e:  # noqa: BLE001
            log("[codex] login status:", e)
    _st.update(t=now, v=ok)
    return ok


def logged_in_cached() -> bool:
    if _st["v"] is None or time.time() - _st["t"] > 60:
        if not _st.get("busy"):
            _st["busy"] = True

            def go():
                try:
                    logged_in(force=True)
                finally:
                    _st["busy"] = False
            threading.Thread(target=go, daemon=True, name="codex-status").start()
    return _st["v"] if _st["v"] is not None else AUTH.exists()


EFFORTS = ("low", "medium", "high")


def models() -> list[dict]:
    return [dict(m) for m in MODELS]


def _job() -> dict:
    from . import setup
    return setup.JOBS.get("codex") or {}


def public() -> dict:
    b = binary()
    job = _job()
    return {"installed": bool(b), "logged_in": bool(b) and logged_in_cached(), "models": models(),
            "installing": job.get("state") in ("queued", "running"), "error": job.get("error") or ""}


def install() -> None:
    from . import setup
    setup.enqueue(["codex"])


def login() -> None:
    b = binary()
    if not b:
        raise RuntimeError("Codex ещё не установлен")
    _st["v"] = None
    run_in_terminal(f'"{b}" login' if IS_WIN else f"{b} login")


def set_api_key(key: str) -> None:
    """Sign in with the user's own OpenAI API key (pay per request): `codex login --with-api-key` reads it from stdin
    and keeps it in ~/.codex/auth.json (Codex's own store)."""
    key = (key or "").strip()
    b = binary()
    if not b:
        raise RuntimeError("Codex ещё не установлен")
    if not re.fullmatch(r"sk-[A-Za-z0-9_-]{20,}", key):
        raise RuntimeError("Это не похоже на ключ OpenAI (начинается с sk-)")
    r = subprocess.run([b, "login", "--with-api-key"], input=key, capture_output=True, text=True, timeout=60, env=_env(),
                       creationflags=0x08000000 if IS_WIN else 0)
    _st["v"] = None
    if r.returncode != 0:
        raise RuntimeError("Codex не принял ключ: " + ((r.stderr or r.stdout).strip()[-200:] or f"код {r.returncode}"))


# ------------------------------------------------------------------ one turn
def build_command(chat: dict) -> list[str]:
    b = binary() or "codex"
    model = ["-m", chat["model"]] if chat.get("model") and chat["model"] != "default" else []
    if chat.get("effort") in EFFORTS:            # SP board picks the GPT reasoning level (CC chats keep effort None)
        model += ["-c", f'model_reasoning_effort="{chat["effort"]}"']
    if chat.get("session_id"):
        return [b, "exec", "resume", "--json", "--skip-git-repo-check", *SANDBOX, *model, chat["session_id"], "-"]
    cwd = ["-C", chat["cwd"]] if chat.get("cwd") and Path(chat["cwd"]).is_dir() else []
    return [b, "exec", "--json", "--skip-git-repo-check", *SANDBOX, *cwd, *model, "-"]


def fold(ev: dict, acc: dict) -> None:
    """codex exec --json events: thread.started{thread_id}, turn.started, item.started/updated/completed{item:{type,…}},
    turn.completed, turn.failed{error}, error{message} (also transient «Reconnecting…»)."""
    t = str(ev.get("type") or "")
    if t == "thread.started" and ev.get("thread_id"):
        acc["session_id"] = ev["thread_id"]
        return
    if t == "turn.failed":
        acc["error"] = str((ev.get("error") or {}).get("message") or "Codex не ответил")
        return
    if t == "error":
        acc["last_error"] = str(ev.get("message") or "")
        if acc["last_error"].startswith("Reconnecting"):
            acc["action"] = "Переподключается"
        return
    if not t.startswith("item."):
        return
    it = ev.get("item") or {}
    kind = it.get("type") or ""
    if kind == "agent_message":
        if t == "item.completed" and it.get("text"):
            acc["text"] = (acc["text"].rstrip() + "\n\n" if acc.get("text") else "") + it["text"]
        acc["action"] = "Пишет ответ"
    elif kind == "mcp_tool_call":
        acc["action"] = f"Работает: {it.get('tool') or it.get('server') or 'инструмент'}"
    elif kind in TOOL_LABELS:
        acc["action"] = TOOL_LABELS[kind]


def _nice_error(e: str) -> str:
    if re.search(r"401|unauthori[sz]ed|not logged in|login", e, re.I):
        _st["v"] = False
        return "Codex не подключён: войди своим ChatGPT (вкладка Codex → «Войти»)"
    return e[-300:]


def run(chat: dict, prompt: str, stage: Path, on_update=None, timeout: float = 3600) -> dict:
    stage.mkdir(parents=True, exist_ok=True)
    cmd = build_command(chat)
    acc: dict = {"text": "", "final": "", "error": "", "action": "Начинает", "session_id": chat.get("session_id"), "cmd": cmd}
    cwd = chat.get("cwd") if chat.get("cwd") and Path(chat["cwd"]).is_dir() else str(HOME)
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         env=_env(), cwd=cwd)
    err_buf: list[str] = []
    threading.Thread(target=lambda: err_buf.append(p.stderr.read() or ""), daemon=True).start()
    try:
        p.stdin.write(prompt)
        p.stdin.close()
    except OSError:
        pass
    t0 = time.time()
    for line in p.stdout:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if isinstance(ev, dict):
            fold(ev, acc)
            if on_update:
                on_update(acc)
        if time.time() - t0 > timeout:
            p.kill()
            acc["error"] = "Codex думал слишком долго"
            break
    p.wait()
    if acc["error"]:
        acc["error"] = _nice_error(acc["error"])
    elif p.returncode and not acc["text"]:
        acc["error"] = _nice_error(acc.get("last_error") or "".join(err_buf).strip() or f"codex завершился с кодом {p.returncode}")
    acc.pop("last_error", None)
    return acc
