"""Settings → «Доступы»: states, the mic probe (fake VG Mic), tccutil on «off», notifications switch silences notify().
Run:  python tests/test_perms.py"""
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402  (isolated HOME + VM/VPN stubs)
from app import perms, server, vd, ve, ve_llm  # noqa: E402

CALLS = []


class FakePopen:
    def __init__(self, cmd, **kw):
        CALLS.append(cmd)
        if cmd[:3] == ["open", "-n", "-a"]:                 # VG Mic: answer like the helper does
            wav = Path(cmd[-2])
            (Path(str(wav) + MIC_ANSWER[0])).write_text("")


class FakeRun:
    def __call__(self, cmd, **kw):
        CALLS.append(cmd)


MIC_ANSWER = [".done"]
perms.subprocess.Popen = FakePopen
perms.subprocess.run = FakeRun()
ve_llm.subprocess.Popen = FakePopen
ve.MIC_APP = T.ROOT / "tests"                               # exists -> mic_available()
c = server.create_app().test_client()


def wait_probe():
    for _ in range(50):
        if not perms._probe:
            return
        time.sleep(0.1)


def test_states():
    vd.COOKIE_SYNC.parent.mkdir(parents=True, exist_ok=True)
    vd.COOKIE_SYNC.write_text(json.dumps({"state": "denied"}))
    r = c.get("/api/perms").get_json()
    assert r["disk"] == "denied" and r["mic"] == "unknown" and r["notify"] is True, r
    vd.COOKIE_SYNC.write_text(json.dumps({"state": "ok"}))
    assert c.get("/api/perms").get_json()["disk"] == "ok"
    CALLS.clear()
    c.post("/api/perms/disk", json={"on": False})
    assert CALLS == [["open", perms.PANES["disk"]]], CALLS


def test_mic():
    c.post("/api/perms/mic", json={"on": True}); wait_probe()
    assert c.get("/api/perms").get_json()["mic"] == "ok"
    assert not list(ve.MIC_DIR.glob("perm-*")), "probe files left behind"
    MIC_ANSWER[0] = ".denied"
    c.post("/api/perms/mic", json={"on": True}); wait_probe()
    assert c.get("/api/perms").get_json()["mic"] == "denied"
    CALLS.clear()
    r = c.post("/api/perms/mic", json={"on": False}).get_json()
    assert ["tccutil", "reset", "Microphone", perms.MIC_ID] in CALLS and r["mic"] == "unknown", (CALLS, r)


def test_notify():
    CALLS.clear()
    assert c.post("/api/perms/notify", json={"on": False}).get_json()["notify"] is False
    ve_llm.notify("x", "hello")
    assert not CALLS, CALLS
    c.post("/api/perms/notify", json={"on": True})
    assert any(x[0] == "osascript" for x in CALLS), CALLS          # the test notification
    CALLS.clear(); ve_llm.notify("y", "hi")
    assert CALLS


def test_settings_markup():
    html = (T.ROOT / "app" / "static" / "index.html").read_text()
    js = (T.ROOT / "app" / "static" / "app.js").read_text()
    assert 'id="set-perms"' in html and "VG.perms" in js and "/api/perms/" in js


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f(); print("ok", n)
    print("all ok")
