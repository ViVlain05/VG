"""VE ↔ Claude-in-Windows plumbing without a VM: scutil parsing, the guest call round trip (prlctl faked),
cut answer -> XML.  Run:  python tests/test_llm.py"""
import json, re, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import ve_llm, ve_reels  # noqa: E402
from app import ve_guard  # noqa: E402
# the VPN kill-switch must never touch the real VM / network from unit tests
ve_guard._prl = lambda args, timeout: (0, "")
ve_guard.ip_countries = lambda: ["CA"]
ve_guard.ip_now = lambda: ["1.1.1.1"]
ve_guard.connected_vpns = lambda: set()
ve_guard.default_iface = lambda: ""
ve_guard._route_monitor = lambda stop, kicks: None
ve_guard.GUEST_EVERY = 1e9
ve_guard.ve_llm.notify = lambda *a, **k: None     # no real macOS notifications from tests
ve_guard.STATE = Path(tempfile.mkdtemp(prefix="vgguard")) / "vpn_guard.json"

REAL = {k: getattr(ve_llm, k) for k in ("guest", "public_country", "vm_state", "vm_pick", "guest_country", "_run", "notify",
                                        "vpn_services")}


REAL_PRLCTL = ve_llm.prlctl


def restore():
    for k, v in REAL.items():
        setattr(ve_llm, k, v)
    ve_llm.forget()
    ve_llm.set_allowed(ve_llm.DEFAULT_COUNTRIES)


def fake_env(mac="CA", guest_c="CA", state="running", where="mac"):
    """No network, no prlctl: countries and VM state are what the test says. where: where the VPN lives."""
    ve_llm.set_where(where)
    ve_llm.public_country = lambda force=False: mac
    ve_llm.vm_state = lambda name: state
    ve_llm.vm_pick = lambda name=None: {"name": "VM", "state": state}
    ve_llm.guest_country = lambda name, force=True: guest_c
    ve_llm.notify = lambda *a, **k: None

SCUTIL = '''Available network connection services in the current set (*=enabled):
* (Disconnected)   20A5 VPN (com.wireguard.macos) "VPN_NL_84165439"                [VPN:com.wireguard.macos]
* (Connected)      94A3 VPN (org.openvpn.client.app) "193.233.218.191 [DedicatedVPN [VPN:org.openvpn.client.app]
* (Disconnected)   9169 VPN (su.ffg.happ)  "Happ"                           [VPN:su.ffg.happ]'''


def test_vpn():
    real = ve_llm._run
    ve_llm._run = lambda cmd, timeout, stdin=None: (0, SCUTIL)
    try:
        v = ve_llm.vpn_services()
    finally:
        ve_llm._run = real
    assert [x["state"] for x in v] == ["Disconnected", "Connected", "Disconnected"], v
    assert v[1]["kind"] == "org.openvpn.client.app"
    print("vpn ok")


def test_claude_roundtrip():
    """Fake prlctl exec: 'run' the guest batch by reading prompt.md and writing out.json like claude -p would."""
    with tempfile.TemporaryDirectory() as td:
        ve_llm.STAGE = Path(td) / ".vg_llm"
        ve_llm.STAGE.mkdir()
        ve_llm.forget()
        fake_env()
        ve_llm._cache["claude:VM"] = (9e18, {"ok": True, "path": r"C:\Users\d\.local\bin\claude.exe", "cred": True,
                                               "home": r"\\Mac\Home"})
        seen = {}

        def fake_guest(name, args, timeout):
            bat_unc = args[-1]
            cid = bat_unc.split("\\")[-2]
            d = ve_llm.STAGE / cid
            bat = (d / "run.cmd").read_text()
            assert r'type "\\Mac\Home\.vg_llm' in bat and "claude.exe\" -p --output-format json" in bat, bat
            assert "--permission-mode bypassPermissions" in bat, bat          # full access on every VE call
            seen["bat"] = bat
            seen["prompt"] = (d / "prompt.md").read_text(encoding="utf-8")
            ans = {"type": "result", "is_error": False,
                   "result": '```json\n{"segments":[{"start":"00:00:20.000","end":"00:00:26.000","label":"a"},'
                             '{"start":"00:01:10.5","end":"00:01:15","label":"b"}],"notes":"ok"}\n```'}
            (d / "out.json").write_text(json.dumps(ans, ensure_ascii=False), encoding="utf-8")
            return 0, ""
        ve_llm.guest = fake_guest
        out = ve_llm.claude_ask("VM", "Привет, нарежь ✂", timeout=10, tag="t")
        assert seen["prompt"] == "Привет, нарежь ✂"
        ve_llm.claude_ask("VM", "y", timeout=10, tag="t", model="sonnet", effort="extra")
        assert "--model sonnet --effort xhigh" in seen["bat"] and "set CLAUDE_CODE_EFFORT_LEVEL=xhigh" in seen["bat"]
        assert not any(ve_llm.STAGE.iterdir()), "staging dir not cleaned"
        data = json.loads(re.search(r"\{.*\}", out, re.S).group(0))
        assert len(data["segments"]) == 2
        # login error is recognised
        def bad_guest(name, args, timeout):
            cid = args[-1].split("\\")[-2]
            (ve_llm.STAGE / cid / "out.json").write_text(json.dumps({"is_error": True, "result": "Invalid API key · Please run /login"}))
            return 1, ""
        ve_llm._cache["claude:VM"] = (9e18, {"ok": True, "path": "claude", "cred": True, "home": r"\\Mac\Home"})
        ve_llm.guest = bad_guest
        try:
            ve_llm.claude_ask("VM", "x", timeout=5)
            raise AssertionError("no error")
        except ve_llm.LlmError as e:
            assert "залогинен" in str(e)
    restore()
    print("claude round trip ok")


def test_country_gate():
    """Not CA/US (or unknown) -> no VM start/resume, no prlctl exec, claude never launched."""
    assert ve_llm.allowed_from({}) == ("CA", "US") and ve_llm.allowed_from({"vpn_country": "us, ca"}) == ("US", "CA")
    assert ve_llm.vpn_word(("CA",)) == "канадский VPN" and ve_llm.vpn_word() == "VPN CA/US"
    calls = []
    try:
        ve_llm._run = lambda cmd, timeout, stdin=None: (calls.append(cmd), (0, ""))[1]
        real_popen = ve_llm.subprocess.Popen
        ve_llm.subprocess.Popen = lambda *a, **k: calls.append(a)
        for mac in ("NL", None, "RU"):
            ve_llm.forget()
            fake_env(mac=mac, state="suspended")
            assert ve_llm.vm_start("VM", None) == "blocked"
            try:
                REAL["guest"]("VM", ["cmd", "/c", "echo"], 5)
                raise AssertionError("guest ran without gate")
            except ve_llm.VpnBlocked:
                pass
            assert ve_llm.guest_alive("VM") is False
            pr = ve_llm.probe_claude("VM", force=True)
            assert pr.get("blocked") and "claude:VM" not in ve_llm._cache, pr
            fake_env(mac=mac, state="running")
            ve_llm._cache["claude:VM"] = (9e18, {"ok": True, "path": "claude", "cred": True, "home": r"\\Mac\Home"})
            try:
                ve_llm.claude_ask("VM", "x", timeout=5)
                raise AssertionError("claude ran without CA")
            except ve_llm.VpnBlocked as e:
                assert e.where == "Mac"
        assert calls == [], calls
        # Mac is CA but Windows exits elsewhere (or unknown): refuse, claude not launched
        launched = []
        for g in ("NL", None):
            ve_llm.forget()
            fake_env(mac="CA", guest_c=g)
            ve_llm.guest = lambda name, args, timeout: (launched.append(args), (0, ""))[1]
            ve_llm._cache["claude:VM"] = (9e18, {"ok": True, "path": "claude", "cred": True, "home": r"\\Mac\Home"})
            try:
                ve_llm.claude_ask("VM", "x", timeout=5)
                raise AssertionError("claude ran with guest not CA")
            except ve_llm.VpnBlocked as e:
                assert e.where == "Windows"
        assert launched == [], launched
        # a stopped VM is never booted by claude_ask itself
        fake_env(mac="CA", state="stopped")
        try:
            ve_llm.claude_ask("VM", "x", timeout=5)
            raise AssertionError("no error")
        except ve_llm.LlmError:
            pass
        assert launched == []
    finally:
        ve_llm.subprocess.Popen = real_popen
        restore()
    print("country gate ok")


def test_cut_waits_without_touching_vm():
    """ve.cut_missing: not CA/US -> «VPN CA/US (сейчас NL)», vm_start never called."""
    from app import ve
    started = []
    saved = (ve.prompt_ready, ve.cut_backend, ve_llm.vm_start)
    try:
        fake_env(mac="NL", state="stopped")
        ve.prompt_ready = lambda kind=None: True
        ve.cut_backend = lambda force=False, probe_guest=False, where=None: {
            "backend": "claude", "vpn": {"ok": True, "country": "CA"},   # stale cached "ok" must not be trusted
            "vm": {"name": "VM", "state": "stopped"}, "claude": None, "codex": {"logged_in": False}}
        ve_llm.vm_start = lambda *a, **k: started.append(a)
        miss, st = ve.cut_missing(None, "podcast", start_vm=True)
        assert miss == ["VPN CA/US (сейчас NL)"], miss
        assert started == []
        fake_env(mac="CA", state="stopped")
        ve_llm.vpn_services = lambda: []
        miss, st = ve.cut_missing(None, "podcast", start_vm=True)
        assert miss == ["запуск Windows"] and len(started) == 1, (miss, started)
    finally:
        ve.prompt_ready, ve.cut_backend, ve_llm.vm_start = saved
        restore()
    print("cut gate ok")


def test_cut_xml():
    """Claude's segments (transcript time of the main audio) -> sequence time -> one XML with all tracks."""
    from app.ve import _tc_parse, _srt_compact
    fx = ROOT / "tests" / "fixtures" / "reels"
    rep = json.loads((fx / "sync.json").read_text())
    main = [f for f in rep["files"] if f["kind"] == "audio"][0]
    k = main["drift_ppm"] * 1e-6
    segs = [(main["start_sec"] + _tc_parse(a) * (1 + k), main["start_sec"] + _tc_parse(b) * (1 + k))
            for a, b in (("00:01:00.000", "00:01:06.000"), ("1:50", "1:54.5"))]
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "c.xml"
        info = ve_reels.build_reels_xml(fx / "sync.xml", rep, segs, out, "c", ref="sync", gap_sec=0.0, label="Кусок")
        assert info["reels"] == 2 and abs(info["duration"] - 10.5) < 0.1, info
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "t.srt"
        p.write_text("1\n00:00:01,000 --> 00:00:02,500\nПривет\n\n2\n00:00:03,000 --> 00:00:04,000\nмир\n", encoding="utf-8")
        assert _srt_compact(p) == "00:00:01.000–00:00:02.500 Привет\n00:00:03.000–00:00:04.000 мир"
    print("cut xml ok")


def test_cut_skill():
    """VE cut: installed Claude skill picked automatically, used live by name; Opus + medium by default."""
    from app import ve
    items = [{"name": "obsion-montazh", "description": "пайплайн монтажа и моушна кодом (HTML + GSAP)", "source": "user"},
             {"name": "podcast-montazh", "description": "Монтаж видеоподкаста из синхронизированного XML Premiere Pro в готовый XML",
              "source": "user", "path": r"C:\Users\v\.claude\skills\podcast-montazh\SKILL.md"},
             {"name": "podcast-montazh", "description": "старая копия XML подкаста", "source": "app"},
             {"name": "pdf", "description": "PDF", "source": "app"}]
    conf = {}
    saved = (ve.settings, ve._skill_items, ve.prompt_file_ready)
    ve.settings = lambda: dict(conf)
    ve._skill_items = lambda: items
    try:
        assert ve.auto_cut_skill(items) == "podcast-montazh" and ve.auto_cut_skill(items[3:]) == ""
        sk = ve.cut_skill()
        assert sk["name"] == "podcast-montazh" and sk["source"] == "user" and sk["auto"] and sk["path"].endswith("SKILL.md")
        assert ve.cut_conf() == {"cut_skill": "", "cut_model": "opus", "cut_effort": "medium"}
        assert ve.prompt_ready("podcast")
        conf.update(cut_skill="obsion-montazh", cut_model="sonnet", cut_effort="bogus")
        assert ve.cut_skill()["name"] == "obsion-montazh" and not ve.cut_skill()["auto"]
        assert ve.cut_conf()["cut_model"] == "sonnet" and ve.cut_conf()["cut_effort"] == "medium"
        conf.update(cut_skill="not-scanned-yet")                 # chosen by hand, cache empty: trusted
        ve._skill_items = lambda: []
        assert ve.cut_skill()["name"] == "not-scanned-yet"
        conf.clear()
        ve.prompt_file_ready = lambda kind="podcast": False
        assert ve.cut_skill() is None and not ve.prompt_ready()   # nothing at all -> waits for «скилл нарезки»
        # prompt: skill by name + Mac paths as Windows sees them (\\Mac\UNTITLED, \\Mac\Home) + exact output path
        class J:
            d = {"parsed": {"type": "podcast", "client": "Максим", "guest": "Михаил", "instructions": "тизер короче"},
                 "dir": "/Volumes/UNTITLED/ИСХОДНИКИ/Максим/Выпуск 3",
                 "outputs": {"sync_xml": "/Volumes/UNTITLED/ИСХОДНИКИ/Максим/Выпуск 3/Выпуск 3 — синхрон.xml"}}
        out = Path("/Volumes/UNTITLED/ИСХОДНИКИ/Максим/Выпуск 3/Выпуск 3 — монтаж.xml")
        pr = ve.build_skill_prompt(J(), "podcast-montazh", Path(str(ve.HOME) + "/Downloads/t.srt"), 12.5, out)
        assert pr.startswith("Используй скилл `podcast-montazh`")
        assert r"\\Mac\UNTITLED\ИСХОДНИКИ\Максим\Выпуск 3\Выпуск 3 — синхрон.xml" in pr
        assert r"сохрани ровно сюда: \\Mac\UNTITLED\ИСХОДНИКИ\Максим\Выпуск 3\Выпуск 3 — монтаж.xml" in pr
        assert r"\\Mac\Home\Downloads\t.srt" in pr and "12.500" in pr and "тизер короче" in pr and "VG:PLACEHOLDER" not in pr
    finally:
        ve.settings, ve._skill_items, ve.prompt_file_ready = saved
    print("cut skill ok")


def test_vm_gate():
    """2026-12-08: the VPN is inside Windows. The Mac may exit anywhere; Windows' own country decides; plain commands in
    the guest are not gated; waking Windows is not gated; claude never launches unless Windows exits via CA/US."""
    launched = []
    try:
        with tempfile.TemporaryDirectory() as td:
            ve_llm.STAGE = Path(td) / ".vg_llm"
            ve_llm.STAGE.mkdir()
            for g in ("RU", None):
                ve_llm.forget()
                fake_env(mac="RU", guest_c=g, where="vm")
                ve_llm.guest = lambda name, args, timeout: (launched.append(args), (0, ""))[1]
                ve_llm._cache["claude:VM"] = (9e18, {"ok": True, "path": "claude", "cred": True, "home": r"\\Mac\Home"})
                try:
                    ve_llm.claude_ask("VM", "x", timeout=5)
                    raise AssertionError("claude ran with Windows not CA/US")
                except ve_llm.VpnBlocked as e:
                    assert e.where == "Windows" and e.country == g
            assert launched == [], launched
            ve_llm.forget()
            fake_env(mac="RU", guest_c="US", where="vm")                 # Mac in RU, Windows' VPN in the US: fine

            def ok_guest(name, args, timeout):
                cid = args[-1].split("\\")[-2]
                (ve_llm.STAGE / cid / "out.json").write_text(json.dumps({"type": "result", "is_error": False, "result": "да"}))
                launched.append(args)
                return 0, ""
            ve_llm.guest = ok_guest
            ve_llm._cache["claude:VM"] = (9e18, {"ok": True, "path": "claude", "cred": True, "home": r"\\Mac\Home"})
            assert ve_llm.claude_ask("VM", "x", timeout=5) == "да" and len(launched) == 1
            calls = []
            ve_llm._run = lambda cmd, timeout, stdin=None: (calls.append(cmd), (0, "VG_OK"))[1]
            ve_llm.prlctl = lambda: "/usr/local/bin/prlctl"
            REAL["guest"]("VM", ["cmd", "/c", "echo VG_OK"], 5)            # not gated: no VpnBlocked
            fake_env(mac="RU", guest_c=None, state="suspended", where="vm")
            assert ve_llm.vm_start("VM", None) == "resuming"               # waking Windows starts no Claude
            assert len(calls) == 2, calls
            st = ve_llm.vpn_status()
            assert st["where"] == "vm" and st["vpn"] == "в виртуалке" and st["ok"] is False
    finally:
        ve_llm.prlctl = REAL_PRLCTL
        restore()
    print("vm gate ok")


if __name__ == "__main__":
    test_vpn()
    test_claude_roundtrip()
    test_country_gate()
    test_vm_gate()
    test_cut_waits_without_touching_vm()
    test_cut_xml()
    test_cut_skill()
    print("all ok")
