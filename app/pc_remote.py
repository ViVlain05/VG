"""Home PC (VG Worker over Tailscale): send heavy jobs there instead of this Mac.

The PC runs C:\\VGWorker\\worker.py (FastAPI :8790, one job at a time, pauses while games use the GPU).
Token: ~/.config/vgpc/token. Host: ~/.config/vgpc/host (default — the PC's Tailscale address).
curl does the transfers (big uploads, no extra Python deps in VG's venv)."""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

CFG = Path.home() / ".config" / "vgpc"
DEFAULT_HOST = ""          # no built-in address: the owner's Mac has it in ~/.config/vgpc/host
_health: dict = {"t": 0.0, "v": None}


def host() -> str:
    try:
        return (CFG / "host").read_text().strip() or DEFAULT_HOST
    except OSError:
        return DEFAULT_HOST


def token() -> str:
    try:
        return (CFG / "token").read_text().strip()
    except OSError:
        return ""


def configured() -> bool:
    return bool(token() and host())


class Offline(RuntimeError):
    """No connection (the PC is off, its worker restarts): worth trying again, the job itself may be fine."""


def _curl(args: list[str], timeout: float, out: str | None = None) -> str:
    cmd = ["curl", "-sS", "--fail-with-body", "-m", str(int(timeout)), "-H", f"x-token: {token()}", *args]
    if out:
        cmd += ["-o", out]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        msg = (r.stdout or r.stderr or "").strip()
        if r.returncode in (7, 28):
            msg = "комп не в сети (выключен или нет Tailscale)"
        if r.returncode in (7, 18, 28, 35, 52, 55, 56):      # refused / cut off / timeout / reset
            raise Offline(msg[:300] or f"curl {r.returncode}")
        raise RuntimeError(msg[:300] or f"curl {r.returncode}")
    return r.stdout


def health(max_age: float = 10.0) -> dict:
    """{"online": bool, "busy": str, ...}; cached a few seconds (the UI polls)."""
    if not configured():
        return {"online": False, "error": "комп не настроен"}
    now = time.time()
    if _health["v"] is not None and now - _health["t"] < max_age:
        return _health["v"]
    try:
        v = {"online": True, **json.loads(_curl([f"{host()}/health"], 4))}
    except Exception as e:  # noqa: BLE001
        v = {"online": False, "error": str(e)}
    _health.update(t=now, v=v)
    if v.get("online"):
        refresh_public_ip()
    return v


def health_cached(max_age: float = 20.0) -> dict:
    """Never blocks: the last known health; a stale one is refreshed in the background (state polls call this)."""
    v = _health["v"]
    if (v is None or time.time() - _health["t"] > max_age) and not _health.get("busy"):
        def go():
            try:
                health(0)
            finally:
                _health["busy"] = False
        _health["busy"] = True
        import threading
        threading.Thread(target=go, daemon=True, name="pc-health").start()
    return v or {}


def submit(kind: str, file: str | Path, params: dict) -> str:
    out = _curl([f"{host()}/jobs", "-F", f"kind={kind}", "--form-string", f"params={json.dumps(params, ensure_ascii=False)}",
                 "-F", f"file=@{file}"], 1800)
    return json.loads(out)["id"]


def status(jid: str) -> dict:
    return json.loads(_curl([f"{host()}/jobs/{jid}"], 15))


def cancel(jid: str) -> None:
    try:
        _curl([f"{host()}/jobs/{jid}/cancel", "-X", "POST"], 10)
    except Exception:  # noqa: BLE001
        pass


def free(now: bool = False) -> dict:
    """Close games/apps on the PC: a 2-min countdown window there first (input cancels), refused while something
    renders or downloads. Blocks up to ~3.5 min -> {"result": closed|cancelled|blocked|timeout, ...}.
    now=True: the emergency reset — no window, no checks, also in the middle of the countdown."""
    out = json.loads(_curl([f"{host()}/free", "-F", f"warn={'false' if now else 'true'}",
                            "-F", f"force={'true' if now else 'false'}"], 120 if now else 230))
    _health["t"] = 0.0
    return out


def set_mode(mode: str) -> None:
    """Whose PC it is: "dima" = the owner's jobs take all of it, "human" = they stop and wait (the person there has the
    same switch on the screen). free() switches to "dima" by itself once the apps are closed."""
    _curl([f"{host()}/mode", "-F", f"mode={mode}"], 15)
    _health["t"] = 0.0


def cc_reconnect() -> str:
    """Restart the VPN of the Claude Code sandbox on the PC; the result arrives in health()["cc"]["reply"]."""
    out = json.loads(_curl([f"{host()}/cc/reconnect", "-X", "POST"], 10))
    _health["t"] = 0.0
    return out["id"]


# ------------------------------------------------------------------ power on over the internet (Wake-on-LAN)
# The parents' router (TP-Link TL-WR840N) has no WoL button, so: a magic packet to the home's public address, the
# router forwards UDP 9 to the PC's fixed LAN address (static ARP binding keeps that working while the PC is off).
# ~/.config/vgpc/wol.json {"mac": "A8:A1:59:14:63:93", "host": "<public ip or ddns name>", "port": 9}; while the PC is
# online VG refreshes "host" with its current public IP (ssh pc), so a changed home IP is picked up.
WOL = CFG / "wol.json"
_ip_check = {"t": 0.0}


def wol_cfg() -> dict:
    try:
        return json.loads(WOL.read_text())
    except (OSError, ValueError):
        return {}


def wol_ready() -> bool:
    c = wol_cfg()
    return bool(c.get("mac") and c.get("host"))


def magic_packet(mac: str) -> bytes:
    hx = "".join(ch for ch in mac if ch in "0123456789abcdefABCDEF")
    if len(hx) != 12:
        raise ValueError("MAC-адрес компа неверный")
    return b"\xff" * 6 + bytes.fromhex(hx) * 16


def wake() -> dict:
    """Send the magic packet (a few times, ports 9 and 7). The PC needs ~30–60 s to boot and join Tailscale."""
    import socket
    c = wol_cfg()
    if not (c.get("mac") and c.get("host")):
        raise RuntimeError("Включение по сети не настроено")
    pkt = magic_packet(c["mac"])
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for _ in range(3):
            for port in {int(c.get("port") or 9), 7}:
                s.sendto(pkt, (c["host"], port))
            time.sleep(0.2)
    finally:
        s.close()
    c["woke"] = time.time()
    _save_wol(c)
    _health["t"] = 0.0
    return {"ok": True, "host": c["host"]}


def _save_wol(c: dict) -> None:
    CFG.mkdir(parents=True, exist_ok=True)
    tmp = WOL.with_suffix(".tmp")
    tmp.write_text(json.dumps(c, ensure_ascii=False, indent=1))
    tmp.replace(WOL)


def refresh_public_ip(every: float = 3600) -> None:
    """While the PC is online: learn the home's public IP (it may change) for the next wake. Background, hourly."""
    c = wol_cfg()
    if not c.get("mac") or c.get("fixed_host") or time.time() - _ip_check["t"] < every:
        return
    _ip_check["t"] = time.time()

    def go():
        try:
            r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "pc", "powershell", "-NoProfile",
                                "-Command", "(Invoke-WebRequest -UseBasicParsing -TimeoutSec 8 https://api.ipify.org).Content"],
                               capture_output=True, text=True, timeout=30)
            ip = (r.stdout or "").strip()
            import ipaddress
            ipaddress.IPv4Address(ip)
            cur = wol_cfg()
            if cur.get("host") != ip:
                cur["host"] = ip
                _save_wol(cur)
        except Exception:  # noqa: BLE001
            pass
    import threading
    threading.Thread(target=go, daemon=True, name="pc-ip").start()


def fetch(jid: str, dest: str | Path) -> Path:
    _curl([f"{host()}/jobs/{jid}/result"], 1800, out=str(dest))
    return Path(dest)
