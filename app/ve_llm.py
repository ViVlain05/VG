"""LLM backends for VE: Claude Code inside the Parallels Windows VM (default), Codex on the Mac (secondary).

Claude Code does not work from Dmitry's region, so it runs in his Windows 11 VM and must go out through a CA/US VPN.
Since 2026-12-08 (Dima) the VPN runs INSIDE Windows ("vm" mode, default): the gate is the VM's own exit country,
checked from inside Windows right before every claude launch; the Mac's country no longer matters, and plain commands
in the guest (country probe, file checks) are not gated. The old "mac" mode (setting vpn_where) is described below.
THE COUNTRY GATE IS HARD (ban risk):
  * nothing here starts/resumes the VM or runs anything in the guest (prlctl exec) unless the Mac's public IP is in
    the allowed countries (default CA or US) - see gate()/guest()/vm_start();
  * right before every claude call the Mac country is re-checked without cache AND the guest's own exit country is
    checked from inside Windows; if either is not allowed (or unknown) the call is refused and claude never runs.
Read-only `prlctl list` is the only thing allowed without the gate.

How a call goes:
  * the prompt is written on the Mac to ~/.vg_llm/<id>/prompt.md together with a tiny run.cmd;
  * the guest sees the Mac home through Parallels shared folders (\\\\Mac\\Home\\.vg_llm\\<id>\\...);
  * `prlctl exec <vm> --current-user cmd /c \\\\Mac\\Home\\.vg_llm\\<id>\\run.cmd` runs
    `type prompt.md | claude -p --output-format json > out.json` as the logged-in Windows user;
  * VG reads out.json back on the Mac. No tools, no file access for Claude: everything it needs is in the prompt.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

from .common import HOME, SYS_PATH, log
from .ve_os import IS_WIN, quiet_kw
from .ve_os import notify as _os_notify

PRLCTL_CANDIDATES = ("/usr/local/bin/prlctl", "/Applications/Parallels Desktop.app/Contents/MacOS/prlctl")
STAGE = HOME / ".vg_llm"                         # no spaces: it is reached from cmd.exe as a UNC path
GUEST_HOMES = (r"\\Mac\Home", r"\\psf\Home")     # how Parallels shows the Mac home inside Windows
COUNTRY_URLS = ("https://api.country.is/", "https://ipinfo.io/country", "https://ifconfig.co/country-iso",
                "https://ipapi.co/country/")
NOTIFY_EVERY = 600.0
DEFAULT_COUNTRIES = ("CA", "US")                  # Dmitry's VPN exits (Canada or USA); setting "vpn_country" overrides
COUNTRY_NAMES = {"CA": "канадский", "US": "американский", "GB": "британский", "DE": "немецкий", "NL": "нидерландский"}
_allowed: tuple[str, ...] = DEFAULT_COUNTRIES

_lock = threading.RLock()
_cache: dict = {}
_last_notify: dict = {}


# ------------------------------------------------------------------ helpers
def _run(cmd: list[str], timeout: float, stdin: str | None = None) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout,
                           env=dict(os.environ, PATH=SYS_PATH), encoding="utf-8", errors="replace", **quiet_kw())
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    except Exception as e:  # noqa: BLE001
        return 125, str(e)


def _cached(key: str, ttl: float, fn):
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    v = fn()
    with _lock:
        _cache[key] = (time.time(), v)
    return v


def forget(*keys: str) -> None:
    with _lock:
        for k in keys or list(_cache):
            _cache.pop(k, None)


def notify(key: str, text: str, title: str = "VG", force: bool = False) -> None:
    """macOS notification, at most once per NOTIFY_EVERY for the same key; off in Settings → Доступы = silent."""
    from . import perms
    if not force and not perms.notify_on():
        return
    now = time.time()
    if not force and now - _last_notify.get(key, 0) < NOTIFY_EVERY:
        return
    _last_notify[key] = now
    _os_notify(text, title)                        # macOS Notification Center; nothing on Windows


def calm(key: str) -> None:
    _last_notify.pop(key, None)


# ------------------------------------------------------------------ VPN / country
def public_country(force: bool = False) -> str | None:
    def probe():
        import requests
        for u in COUNTRY_URLS:
            try:
                r = requests.get(u, timeout=6, headers={"User-Agent": "curl/8"})
                if r.status_code != 200:
                    continue
                t = r.text.strip()
                if t.startswith("{"):
                    t = str(json.loads(t).get("country") or "")
                t = t.strip().upper()
                if re.fullmatch(r"[A-Z]{2}", t):
                    return t
            except Exception:
                continue
        return None
    if force:
        forget("country")
    return _cached("country", 20, probe)


def vpn_services() -> list[dict]:
    """VPNs macOS knows about (scutil --nc list): name, kind, connected."""
    if IS_WIN:
        return []
    rc, out = _run(["scutil", "--nc", "list"], 5)
    res = []
    for line in out.splitlines():
        m = re.search(r"\((Connected|Disconnected|Connecting|Disconnecting)\).*?VPN \(([^)]+)\)\s+\"(.*?)(?:\"|\s+\[VPN:|$)", line)
        if m:
            res.append({"state": m.group(1), "kind": m.group(2), "name": m.group(3).strip()})
    return res


def allowed_from(settings: dict | None) -> tuple[str, ...]:
    v = (settings or {}).get("vpn_country")
    if isinstance(v, str):
        v = [x for x in re.split(r"[,\s]+", v) if x]
    v = tuple(str(x).strip().upper() for x in (v or []) if re.fullmatch(r"[A-Za-z]{2}", str(x).strip()))
    return v or DEFAULT_COUNTRIES


def set_allowed(countries) -> tuple[str, ...]:
    global _allowed
    _allowed = tuple(countries) or DEFAULT_COUNTRIES
    return _allowed


def allowed() -> tuple[str, ...]:
    return _allowed


def vpn_word(countries=None) -> str:
    """«канадский VPN» for one country, «VPN CA/US» for several."""
    c = tuple(countries or _allowed)
    return (COUNTRY_NAMES.get(c[0], "") + " VPN").strip() if len(c) == 1 and c[0] in COUNTRY_NAMES \
        else "VPN " + "/".join(c)


class VpnBlocked(RuntimeError):
    """The country gate said no: nothing was started and claude was not run."""
    def __init__(self, where: str, country: str | None):
        self.where, self.country = where, country
        super().__init__(f"{where}: страна {country or '?'} не из {'/'.join(_allowed)} — ничего не запускаю")


# Where the VPN that Claude goes out through lives (Dima, 2026-12-08): "vm" = inside the Windows VM (the VM's own exit
# country is what is checked; the Mac's country does not matter), "mac" = the old way (the Mac's VPN, the VM behind it).
WHERES = ("vm", "mac")
_where = "vm"


def where_from(settings: dict | None) -> str:
    v = (settings or {}).get("vpn_where")
    return v if v in WHERES else _where


def set_where(w: str) -> str:
    global _where
    if w in WHERES:
        _where = w
    return _where


def where() -> str:
    return _where


def gate(force: bool = False, vm: str | None = None) -> tuple[bool, str | None]:
    """Exit country in the allowed list? Unknown counts as NO (fail closed).
    vm mode: the Windows VM's own exit country (VM not running = no); mac mode: the Mac's public IP."""
    if _where == "vm" and not IS_WIN:
        if not vm:
            v = vm_pick()
            if not v or v.get("state") != "running":
                return False, None
            vm = v["name"]
        c = guest_country(vm, force)
        return (c is not None and c in _allowed), c
    c = public_country(force)
    return (c is not None and c in _allowed), c


def vpn_status(allowed_: tuple[str, ...] | None = None, force: bool = False) -> dict:
    a = tuple(allowed_ or _allowed)
    if _where == "vm" and not IS_WIN:            # the VPN is inside Windows: ask Windows (only when it runs)
        v = vm_pick() if prlctl() else None
        c = None
        if v and v.get("state") == "running":
            if force:
                c = guest_country(v["name"], True)
            else:
                hit = _cache.get("gc:" + v["name"])
                c = hit[1] if hit and time.time() - hit[0] < 300 else None
        return {"country": c, "ok": c is not None and c in a, "allowed": list(a), "word": vpn_word(a),
                "vpn": "в виртуалке", "where": "vm"}
    c = public_country(force)
    on = [v for v in vpn_services() if v["state"] == "Connected"]
    return {"country": c, "ok": c is not None and c in a, "allowed": list(a), "word": vpn_word(a),
            "vpn": ", ".join(_vpn_label(v) for v in on), "where": "mac"}


def _vpn_label(v: dict) -> str:
    k = v["kind"].lower()
    app = next((n for key, n in (("openvpn", "OpenVPN"), ("wireguard", "WireGuard"), ("happ", "Happ"),
                                  ("outline", "Outline"), ("tunnelblick", "Tunnelblick")) if key in k), v["kind"])
    name = re.sub(r"\s*\[.*$", "", v["name"]).strip()
    return app if name.lower() == app.lower() else f"{app} {name}".strip()


# ------------------------------------------------------------------ Parallels VM
def prlctl() -> str | None:
    if IS_WIN:                  # VG itself runs on Windows: there is no Parallels VM to drive, never call prlctl
        return None
    for c in PRLCTL_CANDIDATES:
        if os.path.exists(c):
            return c
    return shutil.which("prlctl", path=SYS_PATH)


def vm_list() -> list[dict]:
    p = prlctl()
    if not p:
        return []
    rc, out = _run([p, "list", "-a", "-i", "-j"], 20)
    try:
        data = json.loads(out[out.index("["):])
        return [{"name": v.get("Name"), "uuid": v.get("ID"), "state": v.get("State"), "os": v.get("OS"),
                 "home": v.get("Home"), "tools": (v.get("GuestTools") or {}).get("state")} for v in data]
    except Exception:
        rc, out = _run([p, "list", "-a"], 15)
        res = []
        for line in out.splitlines()[1:]:
            m = re.match(r"\{([^}]+)\}\s+(\S+)\s+\S+\s+(.+)$", line.strip())
            if m:
                res.append({"name": m.group(3).strip(), "uuid": m.group(1), "state": m.group(2), "os": "", "home": None,
                            "tools": None})
        return res


def vm_pick(name: str | None = None) -> dict | None:
    vms = vm_list()
    if name:
        for v in vms:
            if v["name"] == name:
                return v
    win = [v for v in vms if "win" in (v.get("os") or "").lower() or "windows" in (v["name"] or "").lower()]
    return (win or vms or [None])[0]


def vm_state(name: str) -> str:
    v = vm_pick(name)
    return (v or {}).get("state") or "missing"


def guest(name: str, args: list[str], timeout: float) -> tuple[int, str]:
    """Anything inside Windows. mac mode: refused (VpnBlocked) unless the Mac exits through an allowed country.
    vm mode: the VPN is inside Windows, so plain commands (its country probe, file checks) run freely; claude itself
    is launched only after preflight()/gate() passed on the VM's own exit country."""
    if _where != "vm":
        ok, c = gate()
        if not ok:
            raise VpnBlocked("Windows", c)
    p = prlctl()
    if not p:
        return 127, "prlctl не найден"
    return _run([p, "exec", name, "--current-user", *args], timeout)


def guest_ps(name: str, script: str, timeout: float = 40) -> tuple[int, str]:
    """PowerShell in the guest; the script goes as -EncodedCommand so no quoting survives the trip."""
    enc = base64.b64encode(("$ProgressPreference='SilentlyContinue';[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
                            + script).encode("utf-16-le")).decode()
    return guest(name, ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc], timeout)


def guest_alive(name: str) -> bool:
    try:
        rc, out = guest(name, ["cmd", "/c", "echo VG_OK"], 20)
    except VpnBlocked:
        return False
    return "VG_OK" in out


GUEST_COUNTRY = r"""
$ProgressPreference = 'SilentlyContinue'
$c = ''
foreach ($u in 'https://api.country.is/', 'https://ipinfo.io/country', 'https://ifconfig.co/country-iso') {
  try { $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 8 -Uri $u -Headers @{ 'User-Agent' = 'curl/8' }
        $t = [string]$r.Content
        if ($t.Trim().StartsWith('{')) { $t = [string](($t | ConvertFrom-Json).country) }
        $t = $t.Trim().ToUpper(); if ($t -match '^[A-Z]{2}$') { $c = $t; break } } catch {}
}
"VG_COUNTRY=$c"
"""


def guest_country(name: str, force: bool = True) -> str | None:
    """The guest's own exit country (a couple of tiny HTTPS GETs from Windows). force=False: an answer from the last
    15 s will do (a refusal or no answer is never reused)."""
    if not force:
        hit = _cache.get("gc:" + name)
        if hit and time.time() - hit[0] < 15 and hit[1]:
            return hit[1]
    for _ in range(2):                            # the guest can be slow/busy (renders); one retry
        rc, out = guest_ps(name, GUEST_COUNTRY, 75)
        m = re.search(r"VG_COUNTRY=([A-Z]{2})", out)
        if m:
            with _lock:
                _cache["gc:" + name] = (time.time(), m.group(1))
            return m.group(1)
    with _lock:
        _cache["gc:" + name] = (time.time(), None)
    return None


def preflight(name: str) -> None:
    """Right before claude. vm mode: Windows runs and its own exit country (no cache) is allowed.
    mac mode: the Mac country (no cache) and the guest's country must both be allowed. Else VpnBlocked."""
    if _where == "vm" and not IS_WIN:
        if vm_state(name) != "running":
            raise LlmError(f"Windows не запущена ({vm_state(name)})")
        from . import ve_guard
        ve_guard.ensure_net(name)                 # a net0 cut left by the old (mac-mode) kill-switch
        g = guest_country(name)
        if g is None or g not in _allowed:
            raise VpnBlocked("Windows", g)
        return
    ok, c = gate(force=True)
    if not ok:
        raise VpnBlocked("Mac", c)
    from . import ve_guard
    ve_guard.ensure_net(name)                     # a net0 cut left by the kill-switch comes back only now (CA ok)
    if vm_state(name) != "running":
        raise LlmError(f"Windows не запущена ({vm_state(name)})")
    g = guest_country(name)
    if g is None or g not in _allowed:
        raise VpnBlocked("Windows", g)
    ok, c = gate(force=True)                      # and once more, in case the VPN dropped meanwhile
    if not ok:
        raise VpnBlocked("Mac", c)


def vm_start(name: str, home: str | None) -> str:
    """Wake the VM. Suspended/paused -> resume (silent). Stopped -> start through the Parallels window, because a
    cold start of this VM always asks about TPM and only a person can answer «Start anyway».
    vm mode: waking Windows starts no Claude (its VPN is inside), so no gate here; claude still waits for preflight."""
    ok, c = (True, None) if _where == "vm" else gate(force=True)
    if not ok:
        log("[ve] vm_start refused: country", c)
        return "blocked"
    st = vm_state(name)
    p = prlctl()
    if st in ("suspended", "paused"):
        _run([p, "resume", name], 120)
        return "resuming"
    if st == "stopped":
        pvm = str(Path(home).parent) if home and home.endswith("config.pvs") else (home or "")
        if pvm and Path(pvm).exists():
            subprocess.Popen(["open", pvm])          # macOS only: prlctl() is None on Windows, so no VM gets here
        else:
            _run([p, "start", name], 60)
        notify("vm-start", "Запускаю Windows для нарезки. Если Parallels спросит про TPM — «Запустить всё равно».")
        return "starting"
    return st


# ------------------------------------------------------------------ Claude Code in the guest
FIND_CLAUDE = r"""
$ProgressPreference = 'SilentlyContinue'
$c = @()
$g = Get-Command claude -ErrorAction SilentlyContinue; if ($g) { $c += $g.Source }
$c += "$env:USERPROFILE\.local\bin\claude.exe", "$env:APPDATA\npm\claude.cmd", "$env:LOCALAPPDATA\Programs\claude\claude.exe"
$c += (Get-ChildItem "$env:LOCALAPPDATA\Claude-Data\*\claude-code", "$env:APPDATA\Claude\claude-code" -Recurse -Filter claude.exe -ErrorAction SilentlyContinue |
       Sort-Object LastWriteTime -Descending | ForEach-Object FullName)
$hit = $c | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
$cred = Test-Path "$env:USERPROFILE\.claude\.credentials.json"
$acct = ''
try { $cj = Get-Content "$env:USERPROFILE\.claude.json" -Raw -ErrorAction Stop | ConvertFrom-Json
      if ($cj.oauthAccount) { $acct = [string]$cj.oauthAccount.organizationType; if (-not $acct) { $acct = 'oauth' } } } catch {}
$homes = @('\\Mac\Home', '\\psf\Home') | Where-Object { Test-Path "$_\.vg_llm" }
$ver = ''; if ($hit) { $ver = (& $hit --version 2>&1 | Out-String).Trim() }
[pscustomobject]@{ path = [string]$hit; version = $ver; cred = $cred; account = $acct;
                   home = [string]($homes | Select-Object -First 1);
                   user = $env:USERNAME } | ConvertTo-Json -Compress
"""


def probe_claude(name: str, force: bool = False) -> dict:
    """Where claude is in the guest, its version, whether it has credentials, how the guest sees the Mac home."""
    def run():
        STAGE.mkdir(parents=True, exist_ok=True)
        try:
            rc, out = guest_ps(name, FIND_CLAUDE, 90)   # file checks + `claude --version` (local, no API)
        except VpnBlocked as e:
            return {"ok": None, "error": str(e), "blocked": True}
        m = re.search(r"\{.*\}", out, re.S)
        if not m:
            return {"ok": False, "error": out.strip()[-300:] or f"rc={rc}"}
        try:
            d = json.loads(m.group(0))
        except Exception:
            return {"ok": False, "error": out.strip()[-300:]}
        d["ok"] = bool(d.get("path"))
        return d
    if force:
        forget("claude:" + name)
    r = _cached("claude:" + name, 600, run)
    if r.get("blocked"):
        forget("claude:" + name)                    # never cache a refusal
    return r


# Full access for Claude in VG (Dmitry's choice): every headless call skips the approval prompts, which `-p` cannot
# answer anyway. Checked against CLI 2.1.331 `--help`: --permission-mode choices are acceptEdits, auto,
# bypassPermissions, manual, dontAsk, plan (an unknown value is a hard error). The country gate still runs first.
PERMISSION_MODE = "bypassPermissions"


class LlmError(RuntimeError):
    pass


class VpnInterrupted(LlmError):
    """The kill-switch (ve_guard) cut the run: VPN left the allowed country while Claude was working."""


def claude_ask(name: str, prompt: str, timeout: float = 1800, tag: str = "call", log_dir: Path | None = None,
               model: str | None = None, effort: str | None = None) -> str:
    """Run one headless Claude Code call in the guest and return its text answer.
    The country preflight (Mac + guest) runs first; claude is never launched if it fails."""
    preflight(name)
    info = probe_claude(name)
    if not info.get("ok"):
        raise LlmError("Claude Code не найден в Windows")
    gh = info.get("home")
    if not gh:
        raise LlmError("Windows не видит папку Mac (общие папки Parallels)")
    cid = f"{time.strftime('%Y%m%d-%H%M%S')}-{tag}-{uuid.uuid4().hex[:5]}"
    d = STAGE / cid
    d.mkdir(parents=True, exist_ok=True)
    (d / "prompt.md").write_text(prompt, encoding="utf-8")
    g = gh + "\\.vg_llm\\" + cid
    extra = f" --permission-mode {PERMISSION_MODE}" + (f" --model {model}" if model in ("opus", "sonnet", "haiku") else "")
    lvl = {"extra": "xhigh"}.get(effort or "", effort)
    env = ""
    if lvl in ("low", "medium", "high", "xhigh", "max"):       # same mechanism as CC mode (cc.EFFORT_CLI)
        extra += f" --effort {lvl}"
        env = f"set CLAUDE_CODE_EFFORT_LEVEL={lvl}\r\n"
    bat = ("@echo off\r\ncd /d %TEMP%\r\n" + env +
           f'type "{g}\\prompt.md" | "{info["path"]}" -p --output-format json{extra} > "{g}\\out.json" 2> "{g}\\err.txt"\r\n'
           f'echo %ERRORLEVEL% > "{g}\\rc.txt"\r\n')
    (d / "run.cmd").write_bytes(bat.encode("utf-8"))
    try:
        ok, c = gate(force=True, vm=name)         # last look right before launching
        if not ok:
            raise VpnBlocked("Windows" if _where == "vm" else "Mac", c)
        from . import ve_guard
        t0 = time.time()
        with ve_guard.hold(f"ve:{cid}", name):   # kill-switch watches the exit IP for the whole run
            rc, out = guest(name, ["cmd", "/c", g + "\\run.cmd"], timeout)
        if ve_guard.tripped_since(t0):
            raise VpnInterrupted("Прервано: VPN")
    except (VpnBlocked, VpnInterrupted):
        shutil.rmtree(d, ignore_errors=True)
        raise
    raw = (d / "out.json").read_text(encoding="utf-8", errors="replace") if (d / "out.json").exists() else ""
    err = (d / "err.txt").read_text(encoding="utf-8", errors="replace") if (d / "err.txt").exists() else ""
    if log_dir:
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            (log_dir / "claude_last.json").write_text(raw, encoding="utf-8")
            if err.strip():
                (log_dir / "claude_err.txt").write_text(err, encoding="utf-8")
        except Exception:
            pass
    shutil.rmtree(d, ignore_errors=True)
    if rc == 124:
        raise LlmError("Claude не ответил вовремя")
    try:
        j = json.loads(raw[raw.index("{"):]) if "{" in raw else {}
    except Exception:
        j = {}
    if not j:
        msg = (err or out or raw).strip()[-400:]
        raise LlmError("Claude не ответил: " + (msg or f"код {rc}"))
    res = str(j.get("result") or "")
    if j.get("is_error"):
        low = res.lower()
        if "login" in low or "api key" in low or "auth" in low:
            forget("claude:" + name)
            raise LlmError("Claude в Windows не залогинен (claude → /login)")
        if "region" in low or "country" in low or "not available" in low:
            raise LlmError(f"Claude недоступен из этой страны — нужен {vpn_word()}")
        raise LlmError("Claude: " + res[:300])
    return res


# ------------------------------------------------------------------ backend choice / readiness
def backend_status(settings: dict, codex: dict, force: bool = False, probe_guest: bool = True) -> dict:
    """What can cut right now. Cheap by default; the guest probe is cached for 10 minutes."""
    want = settings.get("llm") or "auto"
    set_allowed(allowed_from(settings))
    set_where(where_from(settings))
    if IS_WIN:
        # VG runs on Windows itself: no Parallels VM, no VPN gate (nothing to protect) — the cut goes through Codex
        return {"choice": want, "vm": None, "claude": None, "codex": codex, "backend": "codex", "vm_unavailable": True,
                "vpn": {"country": None, "ok": False, "allowed": list(_allowed), "word": vpn_word(), "vpn": "", "na": True}}
    vm = vm_pick(settings.get("vm_name")) if prlctl() else None
    out = {"choice": want, "vm": None, "claude": None, "vpn": vpn_status(None, force), "codex": codex}
    if vm:
        out["vm"] = {"name": vm["name"], "state": vm["state"], "os": vm.get("os"), "tools": vm.get("tools")}
        if vm["state"] == "running" and probe_guest and (out["vpn"]["ok"] or _where == "vm"):
            out["claude"] = probe_claude(vm["name"], force)
        else:
            hit = _cache.get("claude:" + vm["name"])
            out["claude"] = dict(hit[1], cached=True) if hit else None
    claude_possible = bool(vm) and want in ("auto", "claude")
    out["backend"] = "claude" if claude_possible else ("codex" if want != "claude" else "claude")
    return out
