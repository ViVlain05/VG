"""VPN kill-switch for Claude Code in the Windows VM.

While any Claude activity runs (a CC turn, a VE cut/parse call, skills operations) VG watches the exit country.
Rule: only the allowed countries (ve_llm.allowed(), default CA or US — Dmitry's VPN exits). Non-allowed OR unknown -> trip.

Detection (aim: ~1-2 s):
  * local signals, no network: `route -n monitor` (routing-table changes: utun gone, default route moved) wakes the
    loop instantly; every 0.5 s `scutil --nc list` (the VPN service that was Connected at start is not any more) and
    the default-route interface (was utunN, now en0) — either trips at once, without waiting for an IP answer;
  * the exit IP: every 1.5 s (and right after any route event) "what is my IP" from 3 high-limit endpoints in
    parallel (1.5 s timeout); a new IP is looked up at 3 country services at once. Non-allowed (or a tie) -> trip;
    no answer at all twice in a row (~3 s) -> trip, or once right after a route change;
  * the guest's own exit country every ~20 s in the background (a prlctl exec + HTTPS from Windows: not cheap).

Trip, in this order (least leak first):
  1. `prlctl set <vm> --device-set net0 --disconnect`  — the VM's network is cut before anything else;
  2. kill VG's own Claude runs in Windows (processes whose command line has \\.vg_llm\\ — the CLI started by VG and
     its child tree; the Claude desktop app and its sessions are NOT touched);
  3. `prlctl suspend <vm>` (suspend, never stop; this pauses everything in Windows, accepted by Dmitry);
  4. macOS notification «Связь с Claude Code оборвана — VPN не CA/US»;
  5. holders see `tripped_since(t0)` and mark the chat / cut «Прервано: VPN».
Recovery: once the Mac is back in the allowed country (3 checks in a row) VG notifies, resumes the VM, reconnects
net0, verifies the guest's country (else cuts and suspends again) and leaves the «Продолжить» decision to Dmitry.
State is kept in guard.json, so a VG restart with the network still cut finishes the recovery.
"""
from __future__ import annotations

import json
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from . import ve_llm
from .common import SUP, SYS_PATH, log, read_json, write_json
from .ve_os import IS_WIN

# On Windows VG runs on the PC itself: there is no Parallels VM to cut off or suspend, so the guard is inert there
# (hold() only yields, nothing trips, no watch thread, prlctl is never called).
INERT = IS_WIN

STATE = SUP / "vpn_guard.json"
IP_EVERY, IP_TIMEOUT, LOCAL_EVERY, GUEST_EVERY = 1.5, 1.5, 0.5, 20.0
UNKNOWN_TRIP = 2                  # all IP services silent this many times in a row -> trip
GUEST_EVERY_VM = 5.0              # vm mode (VPN inside Windows): how often Windows' own exit country is asked
VM_UNKNOWN_TRIP = 4               # vm mode: Windows gave no country this many checks in a row -> trip
CA_STREAK = 3                     # allowed answers in a row before recovery starts
IP_URLS = ("https://api.country.is/", "https://ipinfo.io/country", "https://ifconfig.co/country-iso")
# the frequent check asks only "what is my IP" (high-limit endpoints); the country is looked up only when it changes
ADDR_URLS = ("https://checkip.amazonaws.com/", "https://api.ipify.org/", "https://icanhazip.com/")
MSG_TRIP = "Связь с Claude Code оборвана — VPN не {allowed}"


def msg_trip() -> str:
    return MSG_TRIP.format(allowed="/".join(ve_llm.allowed()))
KILL_PS = r"""
$me = $PID
$roots = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*\.vg_llm\*' -and $_.ProcessId -ne $me }
foreach ($p in $roots) { & taskkill.exe /PID $p.ProcessId /T /F 2>&1 | Out-Null }
"VG_KILLED=" + @($roots).Count
"""

_lock = threading.RLock()
_holders: dict[str, int] = {}
_wake = threading.Event()
_thread: threading.Thread | None = None
_state: dict = {}
_vm: dict = {"name": None}          # the VM the holders run in (known up front: no prlctl list on the trip path)


# ------------------------------------------------------------------ small seams (tests replace these)
def _prl(args: list[str], timeout: float) -> tuple[int, str]:
    if INERT:
        return 127, "prlctl не нужен в Windows"
    p = ve_llm.prlctl()
    if not p:
        return 127, "prlctl не найден"
    return ve_llm._run([p, *args], timeout)


def _probe(url: str) -> str | None:
    import requests
    try:
        r = requests.get(url, timeout=IP_TIMEOUT, headers={"User-Agent": "curl/8"})
        if r.status_code != 200:
            return None
        t = r.text.strip()
        if t.startswith("{"):
            t = str(json.loads(t).get("country") or "")
        t = t.strip().upper()
        return t if re.fullmatch(r"[A-Z]{2}", t) else None
    except Exception:  # noqa: BLE001
        return None


_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="guard-ip")


def ip_countries() -> list[str]:
    """Countries the exit IP maps to, asked in parallel (answers that came within IP_TIMEOUT)."""
    futs = [_pool.submit(_probe, u) for u in IP_URLS]
    out = []
    for f in futs:
        try:
            c = f.result(timeout=IP_TIMEOUT + 0.5)
        except Exception:  # noqa: BLE001
            c = None
        if c:
            out.append(c)
    return out


def _addr(url: str) -> str | None:
    import requests
    try:
        r = requests.get(url, timeout=IP_TIMEOUT, headers={"User-Agent": "curl/8"})
        t = r.text.strip() if r.status_code == 200 else ""
        return t if re.fullmatch(r"[0-9a-fA-F.:]{3,45}", t) else None
    except Exception:  # noqa: BLE001
        return None


def ip_now() -> list[str]:
    """The Mac's current public IP(s), asked in parallel."""
    futs = [_pool.submit(_addr, u) for u in ADDR_URLS]
    out = []
    for f in futs:
        try:
            a = f.result(timeout=IP_TIMEOUT + 0.5)
        except Exception:  # noqa: BLE001
            a = None
        if a:
            out.append(a)
    return out


def exit_verdict(known_ok: set) -> tuple[str, list[str]]:
    """ok / bad / unknown for the exit right now. Same IP as an already verified one -> ok without a country lookup."""
    addrs = ip_now()
    if addrs and set(addrs) <= known_ok:
        return "ok", addrs
    ans = ip_countries()
    v = verdict(ans, ve_llm.allowed())
    if v == "ok" and addrs:
        known_ok.update(addrs)
    if v == "unknown" and not addrs:
        return "unknown", []
    if v == "unknown":                 # the IP is new and nobody can say where it is: fail closed
        return "unknown", addrs
    return v, ans


def verdict(answers: list[str], allowed: tuple[str, ...]) -> str:
    """ok | bad | unknown. One wrong country with no allowed answer is enough (fail closed)."""
    if not answers:
        return "unknown"
    good = sum(1 for a in answers if a in allowed)
    return "ok" if good > len(answers) - good else "bad"


def default_iface() -> str:
    rc, out = ve_llm._run(["route", "-n", "get", "default"], 2)
    m = re.search(r"interface:\s*(\S+)", out)
    return m.group(1) if m else ""


def connected_vpns() -> set[str]:
    return {v["name"] for v in ve_llm.vpn_services() if v["state"] == "Connected"}


def local_signal(base: dict) -> str | None:
    """A reason to trip from local state alone (no network), compared with the baseline taken at start."""
    now = connected_vpns()
    gone = [n for n in base.get("vpns") or () if n not in now]
    if gone:
        return f"VPN отключился ({gone[0]})"
    was, cur = base.get("iface") or "", default_iface()
    tun = ("utun", "ipsec", "ppp", "tun", "wg")
    if was.startswith(tun) and cur and not cur.startswith(tun):     # off the tunnel (utun6 -> utun7 is left to the IP check)
        return f"маршрут ушёл с {was} на {cur}"
    return None


# ------------------------------------------------------------------ state
def _load() -> dict:
    global _state
    if not _state:
        _state = read_json(STATE, {}) or {}
    return _state


def _save(**kw) -> dict:
    with _lock:
        s = _load()
        s.update(kw)
        write_json(STATE, s)
        return dict(s)


def status() -> dict:
    s = dict(_load())
    s["active"] = sorted(k for k, v in _holders.items() if v > 0)
    s["watching"] = bool(_thread and _thread.is_alive())
    return s


def tripped_since(t0: float) -> bool:
    if INERT:
        return False
    s = _load()
    return bool(s.get("tripped")) and float(s.get("ts") or 0) >= t0 - 0.5


def interrupted() -> bool:
    return False if INERT else bool(_load().get("tripped"))


# ------------------------------------------------------------------ holding (who needs the watch)
@contextmanager
def hold(tag: str, vm: str | None = None):
    """`with ve_guard.hold("cc:<chat>", vm):` around anything where Claude runs in Windows."""
    if INERT:
        yield
        return
    with _lock:
        if vm:
            _vm["name"] = vm
        _holders[tag] = _holders.get(tag, 0) + 1
    _ensure_thread()
    try:
        yield
    finally:
        with _lock:
            _holders[tag] = _holders.get(tag, 1) - 1
            if _holders[tag] <= 0:
                _holders.pop(tag, None)
        _wake.set()


def _active() -> bool:
    return any(v > 0 for v in _holders.values())


def _ensure_thread() -> None:
    global _thread
    with _lock:
        if _thread and _thread.is_alive():
            return
        _thread = threading.Thread(target=_loop, name="vpn-guard", daemon=True)
        _thread.start()


def boot() -> None:
    """At VG start: if the last run left the VM cut off, keep watching until the VPN is back and restore it."""
    if INERT:
        return
    if _load().get("tripped") and not _load().get("restored"):
        _ensure_thread()


# ------------------------------------------------------------------ the trip
def trip(reason: str, vm: str | None = None) -> dict:
    """Cut, kill, suspend, tell — in that order. Idempotent while tripped."""
    if INERT:
        return status()
    with _lock:
        if _load().get("tripped") and not _load().get("restored"):
            return status()
        vm = vm or _vm["name"] or (ve_llm.vm_pick() or {}).get("name")
        t0 = time.time()
        _save(tripped=True, restored=False, ts=t0, reason=reason, vm=vm, net_cut=False, suspended=False, steps=[])
    steps = []
    if vm and _vm_mode():
        # the VPN lives inside Windows: cutting net0 or suspending would keep it from ever coming back. Kill VG's own
        # claude runs (nothing of ours talks to Anthropic any more); new ones wait for preflight on the VM's country.
        rc, out = _prl(["exec", vm, "--current-user", "powershell", "-NoProfile", "-NonInteractive",
                        "-EncodedCommand", _enc(KILL_PS)], 8)
        steps.append("kill " + (re.search(r"VG_KILLED=\d+", out or "") or [f"rc={rc}"])[0])
    elif vm:
        rc, out = _prl(["set", vm, "--device-set", "net0", "--disconnect"], 6)        # 1. no more packets from Windows
        steps.append(f"net0 off rc={rc}")
        _save(net_cut=rc == 0)
        rc, out = _prl(["exec", vm, "--current-user", "powershell", "-NoProfile", "-NonInteractive",
                        "-EncodedCommand", _enc(KILL_PS)], 8)                          # 2. VG's claude tree only
        steps.append("kill " + (re.search(r"VG_KILLED=\d+", out or "") or [f"rc={rc}"])[0])
        rc, out = _prl(["suspend", vm], 90)                                               # 3. sleep, not stop
        steps.append(f"suspend rc={rc}")
        _save(suspended=rc == 0)
    ve_llm.calm("vpn-trip")
    ve_llm.notify("vpn-trip", msg_trip())                                                  # 4.
    log(f"[guard] TRIP ({reason}) in {time.time() - t0:.1f}s:", "; ".join(steps))
    _save(steps=steps, took=round(time.time() - t0, 2))
    _wake.set()
    return status()


def _enc(script: str) -> str:
    import base64
    return base64.b64encode(("$ProgressPreference='SilentlyContinue';" + script).encode("utf-16-le")).decode()


def restore() -> bool:
    """An allowed country (CA/US) is back: resume the VM, reconnect net0, check the guest's country. True when Windows is online from CA/US again."""
    if INERT:
        return False
    s = _load()
    vm = s.get("vm")
    if _vm_mode():
        vm = vm or (ve_llm.vm_pick() or {}).get("name")
        if not vm or ve_llm.vm_state(vm) != "running":
            return False
        if s.get("net_cut"):                              # left by the old mac-mode trip
            _prl(["set", vm, "--device-set", "net0", "--connect"], 10)
            time.sleep(2)
        g = ve_llm.guest_country(vm)
        if g not in ve_llm.allowed():
            return False
        ve_llm.calm("vpn-back")
        ve_llm.notify("vpn-back", f"VPN {'/'.join(ve_llm.allowed())} в виртуалке снова есть — можно «Продолжить» в VG")
        _save(tripped=False, restored=True, restored_ts=time.time(), net_cut=False, suspended=False)
        log("[guard] restored (vm mode), guest", g)
        return True
    ok, c = ve_llm.gate(force=True)
    if not ok or not vm:
        return False
    st = ve_llm.vm_state(vm)
    if st in ("suspended", "paused"):
        _prl(["resume", vm], 120)
        for _ in range(60):
            if ve_llm.vm_state(vm) == "running":
                break
            time.sleep(1)
    if ve_llm.vm_state(vm) != "running":
        return False
    ok, c = ve_llm.gate(force=True)                       # still CA right before the network comes back?
    if not ok:
        _prl(["suspend", vm], 90)
        return False
    _prl(["set", vm, "--device-set", "net0", "--connect"], 10)
    time.sleep(2)
    g = None
    try:
        g = ve_llm.guest_country(vm)
    except ve_llm.VpnBlocked:
        g = None
    if g not in ve_llm.allowed():
        log("[guard] guest country after resume:", g, "- cutting again")
        _prl(["set", vm, "--device-set", "net0", "--disconnect"], 6)
        _prl(["suspend", vm], 90)
        return False
    ve_llm.calm("vpn-back")
    ve_llm.notify("vpn-back", f"VPN {'/'.join(ve_llm.allowed())} снова есть, Windows проснулась — нажми «Продолжить» в VG")
    _save(tripped=False, restored=True, restored_ts=time.time(), net_cut=False, suspended=False)
    log("[guard] restored, guest", g)
    return True


def ensure_net(vm: str) -> None:
    """Before any new Claude run: a left-over cut (VG restarted mid-trip) is undone only when the country is allowed."""
    if INERT:
        return
    s = _load()
    if s.get("net_cut") and s.get("vm") == vm and (_vm_mode() or ve_llm.gate(force=True)[0]):
        _prl(["set", vm, "--device-set", "net0", "--connect"], 10)
        _save(net_cut=False)


# ------------------------------------------------------------------ the watch loop
def _route_monitor(stop: threading.Event, kicks: list) -> None:
    try:
        p = subprocess.Popen(["route", "-n", "monitor"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                             env={"PATH": SYS_PATH})
    except Exception as e:  # noqa: BLE001
        log("[guard] route monitor unavailable:", e)
        return
    try:
        for line in p.stdout:
            if stop.is_set():
                break
            if line.startswith(("RTM_DELETE", "RTM_ADD", "RTM_CHANGE", "RTM_IFINFO", "RTM_DELADDR", "RTM_NEWADDR")):
                kicks.append(time.time())
                _wake.set()
    finally:
        p.kill()


def _vm_mode() -> bool:
    return ve_llm.where() == "vm"


def _loop_vm() -> None:
    """vm mode: the only signal is Windows' own exit country (the Mac's network is not Claude's way out)."""
    unknown, streak = 0, 0
    log("[guard] watching the VM's exit country")
    try:
        while True:
            _wake.wait(GUEST_EVERY_VM)
            _wake.clear()
            if not _vm_mode():
                return
            s = _load()
            vm = _vm["name"] or s.get("vm") or (ve_llm.vm_pick() or {}).get("name")
            if s.get("tripped") and not s.get("restored"):
                try:
                    g = ve_llm.guest_country(vm) if vm and ve_llm.vm_state(vm) == "running" else None
                except Exception:  # noqa: BLE001
                    g = None
                streak = streak + 1 if g in ve_llm.allowed() else 0
                if streak >= 2:
                    streak = 0
                    try:
                        restore()
                    except Exception as e:  # noqa: BLE001
                        log("[guard] restore failed:", e)
                continue
            if not _active():
                return
            try:
                g = ve_llm.guest_country(vm) if vm else None
            except Exception as e:  # noqa: BLE001
                log("[guard] guest check:", e)
                g = None
            if not _active():
                return
            if g and g not in ve_llm.allowed():
                trip(f"Windows выходит через {g}", vm)
                unknown = 0
                continue
            unknown = unknown + 1 if not g else 0
            if unknown >= VM_UNKNOWN_TRIP:              # Windows silent ~half a minute: fail closed
                trip("страна Windows неизвестна (нет ответа)", vm)
                unknown = 0
    finally:
        log("[guard] stopped")


def _loop() -> None:
    if _vm_mode():
        return _loop_vm()
    stop = threading.Event()
    kicks: list = []
    threading.Thread(target=_route_monitor, args=(stop, kicks), name="vpn-guard-route", daemon=True).start()
    base = {"vpns": connected_vpns(), "iface": default_iface()}
    unknown, streak, last_ip, last_local, last_guest = 0, 0, 0.0, 0.0, time.time()
    known_ok: set = set()
    guest_busy = threading.Event()
    log("[guard] watching:", base)
    try:
        while True:
            _wake.wait(0.25)
            _wake.clear()
            now = time.time()
            s = _load()
            if s.get("tripped") and not s.get("restored"):
                # ---- recovery: wait for the allowed country, then bring Windows back
                if now - last_ip >= 2.0:
                    last_ip = now
                    known_ok.clear()                 # after a trip every IP is checked by country again
                    v = verdict(ip_countries(), ve_llm.allowed())
                    streak = streak + 1 if v == "ok" else 0
                    if streak >= CA_STREAK:
                        streak = 0
                        ve_llm.calm("vpn-ca")
                        ve_llm.notify("vpn-ca", f"VPN {'/'.join(ve_llm.allowed())} вернулся — бужу Windows")
                        try:
                            if restore():
                                base = {"vpns": connected_vpns(), "iface": default_iface()}
                        except Exception as e:  # noqa: BLE001
                            log("[guard] restore failed:", e)
                continue
            if not _active():
                return
            fresh = bool(kicks) and now - kicks[-1] < 3
            # ---- local signals: immediate
            if fresh or now - last_local >= LOCAL_EVERY:
                last_local = now
                r = local_signal(base)
                if r:
                    trip(r)
                    continue
            # ---- exit IP
            if fresh or now - last_ip >= IP_EVERY:
                last_ip = now
                kicks.clear()
                v, ans = exit_verdict(known_ok)
                if v == "bad":
                    trip(f"IP сейчас {'/'.join(sorted(set(ans)))}")
                    continue
                unknown = unknown + 1 if v == "unknown" else 0
                if unknown >= (1 if fresh else UNKNOWN_TRIP):
                    trip("страна IP неизвестна (нет ответа)")
                    unknown = 0
                    continue
                if v == "ok":                       # a new VPN profile connected meanwhile: it is the baseline now
                    base = {"vpns": connected_vpns() or base["vpns"], "iface": default_iface() or base["iface"]}
            # ---- guest exit country (slow, background)
            if now - last_guest >= GUEST_EVERY and not guest_busy.is_set():
                last_guest = now
                guest_busy.set()

                def chk():
                    try:
                        vm = _vm["name"] or (ve_llm.vm_pick() or {}).get("name")
                        g = ve_llm.guest_country(vm) if vm else None
                        # only a definite wrong country trips here: a busy (rendering) Windows may just not answer
                        if g and g not in ve_llm.allowed() and _active() and not interrupted():
                            trip(f"Windows выходит через {g or '?'}", vm)
                    except ve_llm.VpnBlocked as e:
                        if _active() and not interrupted():
                            trip(f"Mac: {e.country or '?'}")
                    except Exception as e:  # noqa: BLE001
                        log("[guard] guest check:", e)
                    finally:
                        guest_busy.clear()
                threading.Thread(target=chk, daemon=True).start()
    finally:
        stop.set()
        log("[guard] stopped")
