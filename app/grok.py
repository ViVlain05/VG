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


KEY_FILE = HOME / ".config" / "vg" / "xai_api_key"     # «Ключ API xAI» sign-in (pay per request at console.x.ai)


def api_key() -> str:
    try:
        return KEY_FILE.read_text().strip()
    except OSError:
        return ""


def _env() -> dict:
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join(str(d) for d in BIN_DIRS) + os.pathsep + env.get("PATH", "/usr/bin:/bin")
    env.setdefault("TERM", "dumb")
    k = api_key()
    if k:
        env["XAI_API_KEY"] = k
    return env


def set_api_key(key: str) -> None:
    """Sign in with the user's own xAI API key: sign the session out (a session token wins over the key), keep the key
    in ~/.config/vg (owner-only), every run gets XAI_API_KEY. An empty key removes it."""
    key = (key or "").strip()
    b = binary()
    if not b:
        raise RuntimeError("Grok ещё не установлен")
    if key and not re.fullmatch(r"xai-[A-Za-z0-9_-]{20,}", key):
        raise RuntimeError("Это не похоже на ключ xAI (начинается с xai-)")
    if key:
        try:
            subprocess.run([b, "logout"], capture_output=True, text=True, timeout=30, env=_env(),
                           creationflags=0x08000000 if IS_WIN else 0)
        except Exception as e:  # noqa: BLE001
            log("[grok] logout:", e)
        KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
        KEY_FILE.write_text(key)
        try:
            os.chmod(KEY_FILE, 0o600)
        except OSError:
            pass
    else:
        KEY_FILE.unlink(missing_ok=True)
    _st["v"] = None
    _about.update(t=0.0, v={})


def logged_in(force: bool = False) -> bool:
    """`grok whoami` says «Not logged in» when there is no valid sign-in. Cached a minute."""
    now = time.time()
    if not force and _st["v"] is not None and now - _st["t"] < 60:
        return _st["v"]
    b = binary()
    ok = False
    if b and api_key():
        ok = True
    elif b:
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


# Grok Build 2.x («unified», 2026-12): the CLI signs in through a Cursor session. Signed in with an account that has no
# SuperGrok, every turn fails with Cursor's «You've hit your usage limit: Get Cursor Pro…», while the SuperGrok limit is
# untouched. `grok about` shows the plan of the account the CLI really uses («Subscription Tier  Free»).
FREE_TIERS = {"free", "hobby", "unknown"}
WRONG_PLAN_RE = re.compile(r"cursor pro|usage limit|subscription tier\s+free|upgrade to (?:super)?grok", re.I)
_about: dict = {"t": 0.0, "v": {}, "busy": False}


def about(force: bool = False) -> dict:
    """{tier, email} of the account the CLI signs in with (`grok about`); cached 5 min."""
    if not force and _about["v"] and time.time() - _about["t"] < 300:
        return _about["v"]
    b, v = binary(), {}
    if b:
        try:
            r = subprocess.run([b, "about"], capture_output=True, text=True, timeout=25, env=_env())
            for line in (r.stdout or "").splitlines():
                m = re.match(r"\s*(Subscription Tier|User Email|CLI Version)\s{2,}(.+?)\s*$", line)
                if m:
                    v[{"Subscription Tier": "tier", "User Email": "email", "CLI Version": "version"}[m.group(1)]] = m.group(2)
        except Exception as e:  # noqa: BLE001
            log("[grok] about:", e)
    _about.update(t=time.time(), v=v)
    return v


def about_cached() -> dict:
    if (not _about["v"] or time.time() - _about["t"] > 300) and not _about["busy"]:
        _about["busy"] = True

        def go():
            try:
                about(force=True)
            finally:
                _about["busy"] = False
        threading.Thread(target=go, daemon=True, name="grok-about").start()
    return _about["v"]


def wrong_plan(error: str = "") -> bool:
    """True when Grok answers from an account without SuperGrok (a free Cursor sign-in), not from the user's plan."""
    if error and WRONG_PLAN_RE.search(error):
        return True
    if api_key():                      # paid per request: no plan to be wrong about
        return False
    t = (about_cached().get("tier") or "").strip().lower()
    return bool(t) and t in FREE_TIERS and logged_in_cached()


def relogin() -> None:
    """Sign out of the wrong account and sign in again: Terminal opens `grok logout; grok login`, the browser opens,
    the user signs in with the account that has SuperGrok. VG never sees the password."""
    b = binary()
    if not b:
        raise RuntimeError("Grok ещё не установлен")
    KEY_FILE.unlink(missing_ok=True)
    try:
        subprocess.run([b, "logout"], capture_output=True, text=True, timeout=30, env=_env(),
                       creationflags=0x08000000 if IS_WIN else 0)
    except Exception as e:  # noqa: BLE001
        log("[grok] logout:", e)
    _st["v"] = None
    _about.update(t=0.0, v={})
    run_in_terminal(f'"{b}" login' if IS_WIN else f"{b} login")


def public() -> dict:
    b = binary()
    job = _st.get("job") or {}
    a = about_cached() if b else {}
    return {"installed": bool(b), "logged_in": bool(b) and logged_in_cached(), "models": models(),
            "installing": job.get("state") == "running", "error": job.get("error", ""),
            "tier": "ключ API" if api_key() else a.get("tier", ""), "account": "" if api_key() else a.get("email", ""),
            "auth": "key" if api_key() else "session", "wrong_plan": bool(b) and wrong_plan()}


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
    """Sign-in happens in Terminal: `grok login` asks «Sign in with Grok / with Cursor», then the browser opens and the
    user signs in. A saved API key goes away (a session sign-in is the choice now)."""
    b = binary()
    if not b:
        raise RuntimeError("Grok ещё не установлен")
    KEY_FILE.unlink(missing_ok=True)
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
