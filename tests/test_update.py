"""VG updates: a signed .vgupdate installs into a copy of VG (not the dev checkout), keeps a backup, refuses foreign
signatures, path tricks, older versions and the git checkout; the API drives it from a file; the settings have the blocks.
Run:  python tests/test_update.py"""
import hashlib, io, json, shutil, sys, tempfile, time, zipfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402  (isolated HOME + VM/VPN stubs)
from app import ed25519, server, update  # noqa: E402

ROOT = T.ROOT
SEED = bytes(range(32))
update.PUBKEY = ed25519.public_key(SEED)                  # a test key instead of Dima's
TMP = Path(tempfile.mkdtemp())
FAKE = TMP / "VG"                                         # an installed VG (no .git)
(FAKE / "app").mkdir(parents=True)
(FAKE / "app" / "x.py").write_text("old")
(FAKE / "app" / "gone.py").write_text("old")
(FAKE / "VERSION").write_text("1.0.0")
update.ROOT, update.DIR = FAKE, TMP / "sup" / "update"
update.STATE_F = update.DIR / "state.json"
RESTARTS = []
REAL_RESTART = update.restart
update.restart = lambda: RESTARTS.append(1)


def pkg(ver, files, seed=SEED, remove=()):
    pb = io.BytesIO()
    with zipfile.ZipFile(pb, "w") as z:
        for n, c in files.items():
            z.writestr(n, c)
    payload = pb.getvalue()
    sig = ed25519.sign(seed, hashlib.sha256(payload).digest() + b"|" + ver.encode())
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("update.json", json.dumps({"version": ver, "notes": "тест", "remove": list(remove)}))
        z.writestr("update.sig", sig)
        z.writestr("payload.zip", payload)
    return b.getvalue()


def raises(fn, part):
    try:
        fn()
    except RuntimeError as e:
        assert part in str(e), e
        return
    raise AssertionError("no error")


def test_package():
    good = pkg("1.1.0", {"app/x.py": "new", "app/y.py": "added", "VERSION": "1.1.0"}, remove=["app/gone.py"])
    meta, payload = update.read_package(good)
    assert meta["version"] == "1.1.0"
    raises(lambda: update.read_package(pkg("1.1.0", {"app/x.py": "evil"}, seed=bytes(32))), "подпись")
    raises(lambda: update.read_package(b"not a zip"), "не файл обновления")
    raises(lambda: update.apply(*update.read_package(pkg("1.2.0", {"../evil.py": "x"}))), "лишний файл")
    raises(lambda: update.apply(*update.read_package(pkg("0.9.0", {"app/x.py": "x"}))), "не новее")
    update.apply(meta, payload)
    assert (FAKE / "app" / "x.py").read_text() == "new" and (FAKE / "app" / "y.py").exists()
    assert not (FAKE / "app" / "gone.py").exists() and update.version() == "1.1.0"
    assert (update.DIR / "backup-1.0.0" / "app" / "x.py").read_text() == "old"
    (FAKE / ".git").mkdir()
    raises(lambda: update.apply(*update.read_package(pkg("1.3.0", {"app/x.py": "x"}))), "git")
    shutil.rmtree(FAKE / ".git")
    update.ST.update(state="", msg="", pct=0)              # apply() called directly leaves «installing»
    print("package ok")


def test_api():
    C = server.create_app().test_client()
    s = C.get("/api/update").get_json()
    assert s["ok"] and s["version"] == "1.1.0" and s["dev"] is False
    f = TMP / "VG-1.2.0.vgupdate"
    f.write_bytes(pkg("1.2.0", {"app/x.py": "v12", "VERSION": "1.2.0"}))
    assert C.post("/api/update/install", json={"path": str(f)}).get_json()["ok"]
    t0 = time.time()
    while not RESTARTS and time.time() - t0 < 20:
        time.sleep(0.05)
    print("installed in %.1fs" % (time.time() - t0))
    assert RESTARTS and update.version() == "1.2.0", (RESTARTS, update.version(), update.ST)
    update.ST.update(state="", msg="", pct=0)              # in VG the restart ends this process here
    bad = TMP / "bad.vgupdate"
    bad.write_bytes(pkg("1.3.0", {"app/x.py": "x"}, seed=bytes(32)))
    C.post("/api/update/install", json={"path": str(bad)})
    for _ in range(100):
        if update.ST["state"] == "error":
            break
        time.sleep(0.05)
    assert "подпись" in C.get("/api/update").get_json()["msg"] and update.version() == "1.2.0"
    assert C.post("/api/update/install", json={"path": "/nope.vgupdate"}).status_code == 404
    print("api ok")


def test_auto():
    """A new version on the feed installs by itself, but only after VG has been idle for AUTO_IDLE seconds."""
    update.FEED_REPO = "test/feed"
    update.write_json(update.STATE_F, {"latest": {"version": "1.4.0", "url": "x"}, "checked": time.time()})
    data = pkg("1.4.0", {"app/x.py": "v14", "VERSION": "1.4.0"})
    update._download = lambda: data
    busy = ["работает чат"]
    update.busy_reason = lambda: busy[0]
    idle, t = {}, 1000.0
    assert update.auto_step(t, idle) == "busy"
    busy[0] = ""
    assert update.auto_step(t + 10, idle) == "waiting"
    assert update.auto_step(t + 10 + update.AUTO_IDLE - 1, idle) == "waiting"
    busy[0] = "идёт задача"
    assert update.auto_step(t + 200, idle) == "busy" and not idle["since"]   # busy again -> the idle clock restarts
    busy[0] = ""
    update.auto_step(t + 300, idle)
    RESTARTS.clear()
    assert update.auto_step(t + 300 + update.AUTO_IDLE, idle) == "installing"
    t0 = time.time()
    while not RESTARTS and time.time() - t0 < 20:
        time.sleep(0.05)
    assert RESTARTS and update.version() == "1.4.0"
    update.ST.update(state="", msg="", pct=0)
    assert update.auto_step(t + 900, idle) == "latest"
    update.FEED_REPO = ""
    assert update.auto_step(t + 999, idle) == "off"
    print("auto ok")


def test_person():
    """Somebody works in VG: a warning, five minutes, then the restart (not in the middle of a word). «Позже» and the switch."""
    update.FEED_REPO = "test/feed"
    update.write_json(update.STATE_F, {"latest": {"version": "1.4.5", "url": "x"}, "checked": time.time()})
    update.busy_reason = lambda: ""
    told, done, keep = [], [], (update._install, update._tell, update._present)
    update._tell, update._install = told.append, lambda fn: done.append(1)
    update._present = lambda now: now - update._person["t"] < update.PRESENT
    now = time.time()
    update._person.update(t=now, typing=0)
    idle = {"since": now - 500}
    assert update.auto_step(now, idle) == "warned" and told == ["1.4.5"] and 290 < update.soon()["in"] <= 300
    assert update.auto_step(now + 100, idle) == "countdown" and len(told) == 1
    update._person["typing"] = now + 299
    assert update.auto_step(now + 301, idle) == "typing" and not done
    assert update.auto_step(now + 330, idle) == "installing"
    time.sleep(0.1)
    assert done == [1] and update.soon() is None
    update.ST.update(state="", msg="", pct=0)
    # «Позже»
    assert update.auto_step(now, idle) == "warned"
    from flask import Flask
    app = Flask("u")
    app.register_blueprint(update.bp)
    web = app.test_client()
    assert web.post("/api/update/alive", json={"active": True}).get_json()["soon"]["version"] == "1.4.5"
    web.post("/api/update/later", json={})
    assert update.soon() is None and update.auto_step(now + 60, idle) == "later"
    assert update.auto_step(now + update.LATER + 60, idle) == "installing"        # nobody there by then: quietly
    update.ST.update(state="", msg="", pct=0)
    # work started during the countdown: the warning starts over afterwards
    update._set(later=0)
    update._person["t"] = now
    assert update.auto_step(now, idle) == "warned"
    update.busy_reason = lambda: "идёт задача"
    assert update.auto_step(now + 10, idle) == "busy" and update.soon() is None
    update.busy_reason = lambda: ""
    # the switch
    idle["since"] = now - 500
    assert web.post("/api/update/auto", json={"on": False}).get_json()["auto"] is False
    assert update.auto_step(now, idle) == "manual" and update.state()["available"]
    assert web.post("/api/update/auto", json={"on": True}).get_json()["auto"] is True
    update._install, update._tell, update._present = keep
    update._person.update(t=0, typing=0)
    update.FEED_REPO = ""
    print("person ok")


def test_windows():
    """VG.exe: feed override, app_min, a failing feed update isn't retried every minute, and the restart starts
    VG.exe itself (not as python) with --vg-wait-pid, a reset PyInstaller env, hidden + detached."""
    import os, subprocess, types
    os.environ["VG_UPDATE_URL"] = "http://127.0.0.1:9/latest.json"
    assert update.feed_url() == "http://127.0.0.1:9/latest.json" and update.state()["feed"]
    del os.environ["VG_UPDATE_URL"]
    assert update.feed_url() == ""
    os.environ["VG_APP_VERSION"] = "1.0.0"
    raises(lambda: update.apply(*_with_meta("1.5.0", {"app/x.py": "x"}, app_min="1.5.0")), "новая версия самого VG")
    assert (FAKE / "app" / "x.py").read_text() == "v14"    # refused before anything was written
    del os.environ["VG_APP_VERSION"]
    update.FEED_REPO = "test/feed"                         # a feed update that fails is parked for CHECK_EVERY
    update.write_json(update.STATE_F, {"latest": {"version": "1.6.0", "url": "x"}, "checked": time.time()})
    update._download = lambda: b"broken"
    update._install(update._download)
    assert update.read_json(update.STATE_F, {})["failed"]["version"] == "1.6.0"
    assert update.auto_step(time.time(), {}) == "failed"
    update.FEED_REPO = ""
    update.ST.update(state="", msg="", pct=0)
    a, d = TMP / "new.bin", TMP / "open.bin"               # a file held open (no rename over it on Windows)
    a.write_text("new"); d.write_text("old")
    real_rep, real_plat = os.replace, sys.platform

    def locked(s, t):
        raise PermissionError(5, "Access is denied")
    try:
        os.replace, sys.platform = locked, "win32"
        update._replace(a, d)
    finally:
        os.replace, sys.platform = real_rep, real_plat
    assert d.read_text() == "new" and not a.exists()
    calls = []

    class P:
        def __init__(self, cmd, **kw):
            calls.append((cmd, kw))
            if len(calls) == 1:
                raise PermissionError("breakaway not allowed")     # inside a job without BREAKAWAY_OK
    real = (update.subprocess.Popen, sys.platform, getattr(sys, "frozen", None), sys.executable)
    os.environ["_PYI_ARCHIVE_FILE"] = "x"
    real_wv = sys.modules.get("webview")
    try:
        update.subprocess = types.SimpleNamespace(Popen=P, DEVNULL=subprocess.DEVNULL)
        sys.modules["webview"] = types.SimpleNamespace(windows=[])    # no window to close in the test
        sys.platform, sys.frozen, sys.executable = "win32", True, str(TMP / "VG.exe")
        REAL_RESTART()
    finally:
        update.subprocess = subprocess
        if real_wv is None:
            sys.modules.pop("webview", None)
        else:
            sys.modules["webview"] = real_wv
        sys.platform, sys.executable = real[1], real[3]
        if real[2] is None:
            del sys.frozen
        del os.environ["_PYI_ARCHIVE_FILE"]
    (c1, k1), (c2, k2) = calls
    assert c1 == [str(TMP / "VG.exe"), "--vg-wait-pid", str(os.getpid())] and c2 == c1, calls
    assert k1["creationflags"] & 0x08000000 and k1["creationflags"] & 0x01000000 and not k2["creationflags"] & 0x01000000
    assert k1["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1" and "_PYI_ARCHIVE_FILE" not in k1["env"]
    assert update.ST["state"] == "restarting"
    update.ST.update(state="", msg="", pct=0)
    print("windows ok")


def _with_meta(ver, files, **extra):
    pb = io.BytesIO()
    with zipfile.ZipFile(pb, "w") as z:
        for n, c in files.items():
            z.writestr(n, c)
    payload = pb.getvalue()
    return {"version": ver, **extra}, payload


def test_ui():
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    i = [html.index(x) for x in ('<div class="shead">Основное', 'id="set-upd"', "Акцентный цвет", '<div class="shead">Режимы<',
                                 'id="set-veBlock"', "Скилл нарезки")]     # section heads (the tab buttons come first)
    assert i == sorted(i), i                              # update row first in «Основное», then modes, then the VE block
    assert '$("set-tabVe")?.classList.toggle("hidden", !this.on("ve"))' in js and ".vgupdate" in js   # «Монтаж» tab
    pub = (ROOT / "app" / "update.py").read_text(encoding="utf-8")
    assert "@@PUBKEY@@" not in pub
    print("ui ok")


if __name__ == "__main__":
    test_package()
    test_api()
    test_auto()
    test_person()
    test_windows()
    test_ui()
    print("all ok")
