"""VPN kill-switch (ve_guard) with everything faked: no network, no prlctl, nothing suspended.
Run:  python tests/test_guard.py"""
import os, sys, tempfile, threading, time
HOME = tempfile.mkdtemp(prefix="vgguard")
os.environ["HOME"] = HOME
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import ve_guard as G, ve_llm  # noqa: E402

CALLS, NOTES = [], []
NET = {"ip": ["CA", "CA", "CA"], "vpns": {"DedicatedVPN"}, "iface": "utun4"}
VM = {"state": "running", "guest": "CA"}


def fake_prl(args, timeout):
    CALLS.append(tuple(args[:4]) if args[0] != "exec" else ("exec", args[1], "kill" if "vg_llm" in G.KILL_PS else "?"))
    if args[0] == "suspend":
        VM["state"] = "suspended"
    if args[0] == "resume":
        VM["state"] = "running"
    return 0, "VG_KILLED=1" if args[0] == "exec" else ""


def setup():
    G._prl = fake_prl
    G.ip_countries = lambda: list(NET["ip"])
    G.ip_now = lambda: ([] if not NET["ip"] else [{"CA": "1.1.1.1", "US": "2.2.2.2", "NL": "3.3.3.3"}[NET["ip"][0]]])
    G.connected_vpns = lambda: set(NET["vpns"])
    G.default_iface = lambda: NET["iface"]
    G._route_monitor = lambda stop, kicks: None
    G.GUEST_EVERY = 3600
    ve_llm.notify = lambda key, text, title="VG": NOTES.append(text)
    ve_llm.public_country = lambda force=False: NET["ip"][0] if NET["ip"] else None
    ve_llm.vm_state = lambda name: VM["state"]
    ve_llm.vm_pick = lambda name=None: {"name": "Windows 11", "state": VM["state"]}
    ve_llm.guest_country = lambda name, force=True: VM["guest"]
    ve_llm.set_allowed(ve_llm.DEFAULT_COUNTRIES)          # CA or US
    ve_llm.set_where("mac")                               # the old tests: the VPN on the Mac (vm mode: test_vm_mode)


def reset():
    CALLS.clear(); NOTES.clear()
    NET.update(ip=["CA", "CA", "CA"], vpns={"DedicatedVPN"}, iface="utun4")
    VM.update(state="running", guest="CA")
    for _ in range(80):                     # the previous watch loop is gone (it ends once nothing is tripped/held)
        G.STATE.unlink(missing_ok=True); G._state.clear()
        if not (G._thread and G._thread.is_alive()):
            break
        time.sleep(0.1)
    G.STATE.unlink(missing_ok=True); G._state.clear()
    CALLS.clear(); NOTES.clear()


def wait_trip(limit=6.0):
    t = time.time()
    while time.time() - t < limit:
        if G.interrupted():
            return time.time() - t
        time.sleep(0.05)
    return None


def test_verdict():
    assert G.verdict([], ("CA",)) == "unknown"
    assert G.verdict(["CA", "CA", "US"], ("CA",)) == "ok"
    assert G.verdict(["US"], ("CA",)) == "bad" and G.verdict(["CA", "US"], ("CA",)) == "bad"   # a tie fails closed
    both = G.ve_llm.DEFAULT_COUNTRIES                                   # Dmitry: Canada OR USA
    assert both == ("CA", "US") and G.verdict(["US", "US"], both) == "ok" and G.verdict(["CA", "US", "US"], both) == "ok"
    assert G.verdict(["NL"], both) == "bad" and G.verdict(["US", "NL"], both) == "bad" and G.verdict([], both) == "unknown"
    look = []
    saved = (G.ip_now, G.ip_countries)
    G.ip_countries = lambda: look.append(1) or ["CA"]
    G.ip_now = lambda: ["1.1.1.1"]
    known = set()
    assert G.exit_verdict(known) == ("ok", ["CA"]) and G.exit_verdict(known)[0] == "ok" and len(look) == 1  # cached IP
    G.ip_now = lambda: ["9.9.9.9"]; G.ip_countries = lambda: look.append(1) or ["NL"]
    assert G.exit_verdict(known) == ("bad", ["NL"]) and len(look) == 2       # new IP -> looked up at once
    G.ip_countries = lambda: []
    assert G.exit_verdict(known)[0] == "unknown"                            # new IP, nobody knows where: fail closed
    G.ip_now, G.ip_countries = saved
    print("verdict ok")


def test_trip_order():
    reset()
    G.trip("тест", "Windows 11")
    assert CALLS == [("set", "Windows 11", "--device-set", "net0"), ("exec", "Windows 11", "kill"), ("suspend", "Windows 11")], CALLS
    assert NOTES == ["Связь с Claude Code оборвана — VPN не CA/US"]
    s = G.status()
    assert s["tripped"] and s["net_cut"] and s["suspended"] and G.tripped_since(time.time() - 5)
    G.trip("ещё раз")                         # idempotent while tripped
    assert len(CALLS) == 3
    # the kill targets only VG's own runs (\.vg_llm\ in the command line), never the Claude desktop app by name
    assert r"\.vg_llm\\" in G.KILL_PS.replace("\\*", "\\") or ".vg_llm" in G.KILL_PS
    assert "/IM" not in G.KILL_PS and "claude.exe" not in G.KILL_PS.lower()
    print("trip order ok")


def test_detect_ip_drop():
    reset()
    with G.hold("cc:test", "Windows 11"):
        time.sleep(0.6)
        assert not G.interrupted()
        NET["ip"] = ["NL", "NL", "NL"]          # exit IP flips, VPN service still says Connected
        lat = wait_trip()
    assert lat is not None and lat < 2.2, lat
    assert CALLS[0][:4] == ("set", "Windows 11", "--device-set", "net0")
    print(f"ip drop detected in {lat:.2f}s")


def test_detect_local_signal():
    reset()
    with G.hold("ve:test", "Windows 11"):
        time.sleep(0.4)
        NET["vpns"] = set()                     # OpenVPN disconnected; IP services still (stale) say CA
        lat = wait_trip()
    assert lat is not None and lat < 1.0, lat
    assert "VPN отключился" in G.status()["reason"]
    reset()
    with G.hold("ve:test", "Windows 11"):
        time.sleep(0.4)
        NET["iface"] = "en0"                    # default route moved off the tunnel
        lat = wait_trip()
    assert lat is not None and lat < 1.0 and "маршрут" in G.status()["reason"], (lat, G.status())
    print(f"local signal detected in {lat:.2f}s")


def test_unknown_trips():
    reset()
    with G.hold("cc:test", "Windows 11"):
        time.sleep(0.4)
        NET["ip"] = []                          # no answers at all: unknown counts as not Canadian
        lat = wait_trip(8)
    assert lat is not None and lat < 4.5, lat
    print(f"unknown country tripped in {lat:.2f}s")


def test_recovery():
    reset()
    with G.hold("cc:test", "Windows 11"):
        NET["ip"] = ["NL", "NL", "NL"]
        assert wait_trip() is not None
    assert VM["state"] == "suspended"
    CALLS.clear()
    NET["ip"] = ["CA", "CA", "CA"]             # VPN is back: the loop resumes Windows and reconnects net0
    t = time.time()
    while time.time() - t < 12 and not G.status().get("restored"):
        time.sleep(0.1)
    s = G.status()
    assert s["restored"] and not s["tripped"] and VM["state"] == "running", s
    assert CALLS[0][0] == "resume" and ("set", "Windows 11", "--device-set", "net0") in CALLS, CALLS
    assert any("Продолжить" in n for n in NOTES), NOTES
    # guest still exits elsewhere after resume -> cut and sleep again, stay tripped
    reset()
    G.trip("тест", "Windows 11")
    VM["guest"] = "NL"
    CALLS.clear()
    assert G.restore() is False
    assert CALLS[-2:] == [("set", "Windows 11", "--device-set", "net0"), ("suspend", "Windows 11")] and G.interrupted()
    # Mac not Canadian: restore does nothing at all
    CALLS.clear(); NET["ip"] = ["NL"]
    assert G.restore() is False and CALLS == []
    print("recovery ok")


def test_monitor_only_while_active():
    reset()
    with G.hold("skills:scan", "Windows 11"):
        assert G.status()["watching"]
    time.sleep(0.8)
    assert not G.status()["watching"] and not G.interrupted()
    print("monitor stops when idle ok")


def test_claude_ask_interrupted():
    """A trip during claude_ask -> VpnInterrupted («Прервано: VPN»), not a normal error."""
    reset()
    with tempfile.TemporaryDirectory() as td:
        ve_llm.STAGE = Path(td)
        ve_llm.preflight = lambda name: None
        ve_llm.probe_claude = lambda name, force=False: {"ok": True, "path": "claude", "home": r"\\Mac\Home"}
        ve_llm.gate = lambda force=False, vm=None: (True, "CA")

        def guest(name, args, timeout):
            G.trip("тест", name)
            return 1, ""
        ve_llm.guest = guest
        try:
            ve_llm.claude_ask("Windows 11", "x", timeout=5)
            raise AssertionError("no interrupt")
        except ve_llm.VpnInterrupted as e:
            assert str(e) == "Прервано: VPN"
    print("claude_ask interrupted ok")


def test_vm_mode():
    """2026-12-08: the VPN lives inside Windows. Only Windows' own country counts; the Mac may be anywhere; a trip
    kills VG's claude runs but never cuts net0 / suspends (the VPN in the VM must be able to come back)."""
    reset()
    ve_llm.set_where("vm")
    G.GUEST_EVERY_VM = 0.1
    try:
        NET["ip"] = ["RU", "RU", "RU"]; NET["vpns"] = set(); NET["iface"] = "en0"      # the Mac: no VPN at all
        with G.hold("cc:test", "Windows 11"):
            time.sleep(0.6)
            assert not G.interrupted(), G.status()                                    # Mac's country ignored
            VM["guest"] = "RU"                                                         # Windows' VPN dropped
            lat = wait_trip(3)
        assert lat is not None, G.status()
        assert CALLS == [("exec", "Windows 11", "kill")], CALLS                        # no net0 cut, no suspend
        assert VM["state"] == "running" and "Windows выходит через RU" in G.status()["reason"]
        VM["guest"] = "US"                                                             # VPN back inside Windows
        t = time.time()
        while time.time() - t < 5 and not G.status().get("restored"):
            time.sleep(0.05)
        assert G.status().get("restored") and not G.interrupted(), G.status()
        assert ve_llm.gate(vm="Windows 11") == (True, "US")                           # gate = Windows' country
        VM["state"] = "stopped"
        assert ve_llm.gate() == (False, None)                                          # Windows off: no
        VM.update(state="running", guest=None)
        assert ve_llm.gate(vm="Windows 11") == (False, None)                           # unknown: fail closed
    finally:
        ve_llm.set_where("mac")
        reset()
    print("vm mode ok")


if __name__ == "__main__":
    setup()
    test_verdict()
    test_trip_order()
    test_detect_ip_drop()
    test_detect_local_signal()
    test_unknown_trips()
    test_recovery()
    test_monitor_only_while_active()
    test_vm_mode()
    test_claude_ask_interrupted()
    print("all ok")
