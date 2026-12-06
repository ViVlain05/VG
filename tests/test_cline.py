"""HIV-15: the Cline model server (Qwen3.6-27B) launcher + supervisor + VG's one-heavy-model guard — with a fake mlx server,
no model. Real model checks happen on the Mac by hand. Run:  python tests/test_cline.py"""
import importlib.util, json, os, socket, subprocess, sys, threading, time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402  (isolated HOME)
from app import cline_llm, img, local_llm, server  # noqa: E402

ROOT = T.ROOT
spec = importlib.util.spec_from_file_location("cline_model", ROOT / "cline" / "cline_model.py")
cm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cm)
sys.modules["cline_model"] = cm
free = socket.socket(); free.bind(("127.0.0.1", 0)); PORT = free.getsockname()[1]; free.close()
cm.PORT, cm.BASE = PORT, f"http://127.0.0.1:{PORT}/v1"
cm.PY_MLX = Path(sys.executable)
cm.STATE, cm.LOG, cm.MODEL = cline_llm.STATE, cline_llm.STATE.parent / "models" / "cline.log", cline_llm.STATE.parent / "models" / "Q27"
os.environ["CLINE_SERVE_MODULE"] = str(ROOT / "tests" / "fixtures" / "fake_mlx_server.py")
MEM = {"avail_gb": 30.0, "heavy": []}
img.memory = lambda: dict(MEM)
img.render_busy = lambda *a, **k: None
say_log = []
cm.say = lambda *a: say_log.append(" ".join(str(x) for x in a))
cm.vg_port = lambda: None
app = server.create_app()
C = app.test_client()


def make_model(ok=True):
    cm.MODEL.mkdir(parents=True, exist_ok=True)
    (cm.MODEL / "config.json").write_text("{}")
    (cm.MODEL / "model.safetensors.index.json").write_text(json.dumps({"weight_map": {"a": "m-1.safetensors", "b": "m-2.safetensors"}}))
    (cm.MODEL / "m-1.safetensors").write_bytes(b"x")
    if ok:
        (cm.MODEL / "m-2.safetensors").write_bytes(b"x")


def wait(cond, t=20, msg="timeout"):
    end = time.time() + t
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(0.1)
    raise AssertionError(msg)


def test_start_stop():
    make_model(ok=False)
    assert not cm.complete() and cm.cmd_start([]) == 3 and "не докачалась" in say_log[-1]       # partial download refused
    make_model()
    assert cm.complete()
    (cm.MODEL / "x.incomplete").write_text("")
    assert not cm.complete()
    (cm.MODEL / "x.incomplete").unlink()
    img.render_busy = lambda *a, **k: {"app": "Premiere Pro", "cpu": 300.0}
    assert cm.cmd_start(["--force"]) == 2 and "рендер" in say_log[-1] and not cm.state()       # never competes with a render, even with --force
    img.render_busy = lambda *a, **k: None
    MEM.update(avail_gb=9.0, heavy=["Premiere Pro", "Windows (Parallels)"])
    assert cm.cmd_start([]) == 2 and "Мало свободной памяти" in say_log[-1] and not cm.state()
    MEM.update(avail_gb=30.0, heavy=[])
    assert cm.cmd_start(["--idle", "5"]) == 0, say_log
    s = cm.state()
    assert s and s["port"] == PORT and s["idle_min"] == 5 and s["think"] is False and cm.healthy()
    assert cline_llm.running()["port"] == PORT
    args = Path(cm.LOG).read_text()
    for a in ("--host', '127.0.0.1'", "--prefill-step-size', '512'", "--temp', '0.7'", "enable_thinking", "--top-k', '20'"):
        assert a in args, (a, args[-600:])
    assert cm.cmd_start([]) == 0 and "Уже запущен" in say_log[-1]
    assert cm.cmd_test() == 0 and "is_palindrome" in say_log[-2]
    assert cm.cmd_status() == 0 and json.loads(say_log[-1])["running"] is True
    assert cm.cmd_stop() == 0 and not cm.state() and not cm.healthy()
    assert cm.cmd_status() == 1 and json.loads(say_log[-1])["running"] is False
    print("start/stop ok")


def test_think_flag_and_idle():
    assert cm.cmd_start(["--think", "--idle", "0.03"]) == 0
    assert "enable_thinking" not in Path(cm.LOG).read_text().split("fake args:")[-1] and cm.state()["think"] is True
    wait(lambda: not cm.state(), 15, "idle unload")                                          # 0.03 min = ~2 s without requests
    wait(lambda: not cm.healthy(), 10, "server gone after idle")
    print("think flag + idle unload ok")


def test_vg_guard():
    fake = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    cline_llm.STATE.write_text(json.dumps({"pid": fake.pid, "port": PORT}))
    try:
        assert cline_llm.running()
        T_ = local_llm
        try:
            T_.ensure("gpt-oss-20b")
            raise AssertionError("LAI loaded next to Cline's model")
        except RuntimeError as e:
            assert "модель для Cline" in str(e) or "ещё не скачана" in str(e) or "MLX не установлен" in str(e)
        try:
            cline_llm.assert_free("FLUX")
            raise AssertionError
        except RuntimeError as e:
            assert "FLUX" in str(e) and ("Cline Qwen" in str(e) or "cline_model.py stop" in str(e))
    finally:
        fake.kill(); fake.wait()
    assert cline_llm.running() is None
    cline_llm.assert_free("FLUX")                                                             # stale file: fine
    cline_llm.STATE.unlink(missing_ok=True)
    print("vg guard ok")


def test_img_refuses_next_to_cline():
    """A real IMG generation attempt while the Cline server runs ends in a clear error and never starts FLUX."""
    import test_img as TI
    TI.install(); TI.cfg(step_s=0.01)
    fake = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    cline_llm.STATE.write_text(json.dumps({"pid": fake.pid, "port": PORT}))
    try:
        r = TI.C.post("/img/api/generate", json={"prompt": "кот"}).get_json()
        g = TI.wait(lambda: TI.finished(r["session"], r["gen"]["id"]))
        assert g["status"] == "error" and "модель для Cline" in g["status_text"] and img._w["proc"] is None, g
    finally:
        fake.kill(); fake.wait(); cline_llm.STATE.unlink(missing_ok=True)
    r = TI.C.post("/img/api/generate", json={"prompt": "кот снова"}).get_json()
    assert TI.wait(lambda: TI.finished(r["session"], r["gen"]["id"]))["status"] == "done"
    img.shutdown()
    print("IMG refuses next to Cline ok")


class _VG(BaseHTTPRequestHandler):
    busy = {}
    posted = []

    def do_GET(self):  # noqa: N802
        b = json.dumps(self.busy).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_POST(self):  # noqa: N802
        self.posted.append(self.path)
        code = 409 if self.busy.get("lai") else 200
        self.send_response(code); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"{}")

    def log_message(self, *a):
        pass


def test_free_vg_and_endpoint():
    srv = HTTPServer(("127.0.0.1", 0), _VG)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    cm.vg_port = lambda: srv.server_address[1]
    _VG.busy = {"img": True}
    assert "занят" in cm.free_vg() and not _VG.posted
    _VG.busy = {"lai": True}
    assert "Local AI" in cm.free_vg()
    _VG.busy = {}
    assert cm.free_vg() is None and _VG.posted[-1] == "/api/local/unload"
    srv.shutdown()
    cm.vg_port = lambda: None
    assert cm.free_vg() is None                                                                # VG not running: fine
    # the real VG endpoint
    local_llm._srv["users"] = 1
    assert C.post("/api/local/unload").status_code == 409
    local_llm._srv["users"] = 0
    assert C.post("/api/local/unload").get_json()["ok"] is True
    print("free_vg + endpoint ok")


def test_files():
    for f in ("Cline + Qwen — Start.command", "Cline + Qwen — Stop.command", "README.md", "providers.json.template", "cline_app.py", "ids.py"):
        assert (ROOT / "cline" / f).exists(), f
    readme = (ROOT / "cline" / "README.md").read_text()
    assert "Cline Qwen" in readme and "/Applications" in readme
    t = json.loads((ROOT / "cline" / "providers.json.template").read_text())
    s = t["providers"]["openai-compatible"]["settings"]
    assert s["baseUrl"] == "http://127.0.0.1:47621/v1" and s["model"] == "qwen3.6-27b-local" and s["contextWindow"] == 32768
    assert s["protocol"] == "openai-chat" and s["client"] == "openai-compatible" and t["lastUsedProvider"] == "openai-compatible"
    assert "tools" in s["capabilities"] and t["providers"]["openai-compatible"]["tokenSource"] == "manual"
    print("files ok")



def test_provider_config_preserves_login():
    """Writing the local provider does not drop a Cline OAuth login and makes it the default."""
    sys.path.insert(0, str(ROOT / "cline"))
    import cline_app as ca
    home = Path.home()
    cfg = home / ".cline" / "data" / "settings"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "providers.json").write_text(json.dumps({
        "version": 1,
        "lastUsedProvider": "cline",
        "modes": {},
        "providers": {
            "openai-compatible": {"settings": {"provider": "openai-compatible", "model": "old"}, "tokenSource": "manual"},
            "cline": {"settings": {"provider": "cline", "auth": {"accessToken": "SECRET-KEEP", "refreshToken": "R"}},
                      "updatedAt": "2026-11-28T18:50:30.639Z", "tokenSource": "oauth"},
        },
    }))
    d = ca.ensure_provider_config()
    assert d["lastUsedProvider"] == "openai-compatible"
    st = d["providers"]["openai-compatible"]["settings"]
    assert st["baseUrl"] == "http://127.0.0.1:47621/v1" and st["model"] == "qwen3.6-27b-local" and st["apiKey"] == "local"
    assert d["providers"]["cline"]["settings"]["auth"]["accessToken"] == "SECRET-KEEP"
    assert d["providers"]["cline"]["tokenSource"] == "oauth"
    raw = (cfg / "providers.json").read_text()
    assert "SECRET-KEEP" in raw and "qwen3.6-27b-local" in raw
    md = json.loads((cfg / "models.json").read_text())
    oc = md["providers"]["openai-compatible"]
    assert oc["provider"]["defaultModelId"] == "qwen3.6-27b-local"
    assert list(oc["models"]) == ["qwen3.6-27b-local"]
    assert "gpt-4o" not in json.dumps(md)
    assert oc["models"]["qwen3.6-27b-local"]["name"] == "Qwen3.6-27B (local)"
    print("provider config ok")


def test_app_dialogs_and_already_running():
    sys.path.insert(0, str(ROOT / "cline"))
    import cline_app as ca
    img.memory = lambda: dict(MEM)
    img.render_busy = lambda *a, **k: None
    opened, notes, dlg = [], [], []
    ca.open_fn = lambda: opened.append("open")
    ca.notify_fn = lambda t, title=None: notes.append(t)
    ca.dialog_fn = lambda m, b, d=1: dlg.append((m, b)) or "Отмена"
    ca.cline_running_fn = lambda: False
    # already running: just open + watch (watch spawn is real; we'll stub start_watcher)
    watches = []
    ca.start_watcher = lambda: watches.append("w")  # type: ignore
    # pretend server up
    make_model()
    MEM.update(avail_gb=30.0, heavy=[])
    img.render_busy = lambda *a, **k: None
    assert cm.cmd_start(["--idle", "30"]) == 0 and cm.healthy()
    assert ca.cmd_launch() == 0 and opened == ["open"] and watches == ["w"]
    cm.cmd_stop()
    opened.clear(); notes.clear(); watches.clear()
    # memory refusal, cancel
    MEM.update(avail_gb=9.0, heavy=["Premiere Pro"])
    assert ca.cmd_launch() == 2 and not cm.state() and dlg and "Всё равно запустить" in dlg[-1][1]
    # memory refusal, force
    dlg_i = {"n": 0}
    def _force(m, b, d=1):
        dlg.append((m, b)); return "Всё равно запустить"
    ca.dialog_fn = _force
    MEM.update(avail_gb=9.0, heavy=["Premiere Pro"])
    assert ca.cmd_launch() == 0 and cm.healthy() and opened == ["open"] and watches == ["w"]
    cm.cmd_stop()
    opened.clear(); watches.clear(); dlg.clear()
    # render: no force button
    img.render_busy = lambda *a, **k: {"app": "Premiere Pro", "cpu": 200}
    def _ok(m, b, d=1):
        dlg.append((m, b)); return "OK"
    ca.dialog_fn = _ok
    MEM.update(avail_gb=30.0, heavy=[])
    assert ca.cmd_launch() == 2 and not cm.state()
    assert dlg and "Всё равно запустить" not in dlg[-1][1] and "рендер" in dlg[-1][0]
    img.render_busy = lambda *a, **k: None
    print("app dialogs ok")


def test_watcher_stops_on_quit():
    sys.path.insert(0, str(ROOT / "cline"))
    import cline_app as ca
    img.memory = lambda: dict(MEM)
    img.render_busy = lambda *a, **k: None
    make_model()
    MEM.update(avail_gb=30.0, heavy=[])
    assert cm.cmd_start(["--idle", "30"]) == 0
    flag = {"on": True, "off_at": None}
    ca.cline_running_fn = lambda: flag["on"]
    ca.GRACE_S = 0.2
    # run watcher in a thread
    import threading
    res = {}
    def run():
        res["code"] = ca.cmd_watch()
    th = threading.Thread(target=run); th.start()
    time.sleep(0.3)
    assert cm.healthy()  # still up while "Cline" is running
    flag["on"] = False
    th.join(10)
    assert not th.is_alive() and not cm.state() and res.get("code") == 0
    print("watcher ok")


def test_install_bundle():
    sys.path.insert(0, str(ROOT / "cline"))
    import cline_app as ca
    dest = Path(os.environ["HOME"]) / "Applications" / "Cline Qwen.app"
    dest.parent.mkdir(parents=True, exist_ok=True)
    icon = dest.parent / "fake.icns"; icon.write_bytes(b"icns-fake")
    assert ca.cmd_install(dest, icon) == 0
    assert (dest / "Contents" / "MacOS" / "Cline Qwen").is_file()
    assert os.access(dest / "Contents" / "MacOS" / "Cline Qwen", os.X_OK)
    plist = (dest / "Contents" / "Info.plist").read_text()
    assert "local.vg.cline-qwen" in plist and "Cline Qwen" in plist
    assert (dest / "Contents" / "Resources" / "icon.icns").read_bytes() == b"icns-fake"
    sh = (dest / "Contents" / "MacOS" / "Cline Qwen").read_text()
    assert "cline_app.py" in sh and "Cline.app" not in sh.split("Cline Qwen")[0]
    print("install bundle ok")



def test_proxy_aliases_any_model_and_hides_gpt4o():
    """The public port lists only qwen3.6-27b-local and rewrites gpt-4o -> default_model for mlx."""
    sys.path.insert(0, str(ROOT / "cline"))
    import cline_serve as cs
    from ids import MLX_MODEL_ID, PUBLIC_MODEL_ID

    class Inner(BaseHTTPRequestHandler):
        seen = []

        def do_GET(self):  # noqa: N802
            if self.path.startswith("/health"):
                b = b'{"status":"ok"}'
            else:
                b = json.dumps({"object": "list", "data": [{"id": "/tmp/weights", "object": "model"}]}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

        def do_POST(self):  # noqa: N802
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            Inner.seen.append(body.get("model"))
            b = json.dumps({"choices": [{"message": {"content": "ok"}}], "model": body.get("model")}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

        def log_message(self, *a):
            pass

    inner = HTTPServer(("127.0.0.1", 0), Inner)
    threading.Thread(target=inner.serve_forever, daemon=True).start()
    pub = socket.socket(); pub.bind(("127.0.0.1", 0)); pport = pub.getsockname()[1]; pub.close()
    httpd = cs.start_proxy(pport, inner.server_address[1])
    try:
        models = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{pport}/v1/models", timeout=3).read())
        ids = [m["id"] for m in models["data"]]
        assert ids == [PUBLIC_MODEL_ID] and "gpt-4o" not in json.dumps(models)
        for name in ("gpt-4o", PUBLIC_MODEL_ID, "whatever", "/Users/x/Qwen3.6-27B-4bit"):
            req = urllib.request.Request(
                f"http://127.0.0.1:{pport}/v1/chat/completions",
                data=json.dumps({"model": name, "messages": [{"role": "user", "content": "hi"}], "max_tokens": 1}).encode(),
                headers={"Content-Type": "application/json"},
            )
            r = json.loads(urllib.request.urlopen(req, timeout=3).read())
            assert r["choices"][0]["message"]["content"] == "ok"
        assert Inner.seen == [MLX_MODEL_ID] * 4, Inner.seen
    finally:
        httpd.shutdown(); inner.shutdown()
    print("proxy alias ok")


def test_qwenchat_lifecycle_and_lease():
    """HIV-16: Qwen Chat shares the Cline server: refusal states for its UI, leases, who unloads on quit."""
    sys.path.insert(0, str(ROOT / "cline"))
    import cline_app as ca
    from qwenchat import lifecycle as LC, qwen_chat as QC
    assert LC.load_cm() is cm
    make_model(); cm.cmd_stop()
    life = LC.Lifecycle(cm)
    # memory refusal -> "refused" with a force button
    MEM.update(avail_gb=6.0, heavy=[]); img.render_busy = lambda *a, **k: None
    life.start(); wait(lambda: life.status()["state"] != "loading", 15)
    st = life.status(); assert st["state"] == "refused" and st["kind"] == "memory" and st["can_force"] and "ГБ" in st["message"], st
    # render -> refused WITHOUT a force option, and --force does not help
    img.render_busy = lambda *a, **k: {"app": "Premiere Pro", "cpu": 300.0}
    life.start(force=True); wait(lambda: life.status()["state"] != "loading", 15)
    st = life.status(); assert st["state"] == "refused" and st["kind"] == "render" and not st["can_force"] and not cm.state(), st
    # force on memory works
    img.render_busy = lambda *a, **k: None
    life.start(force=True); wait(lambda: life.status()["state"] == "ready", 25)
    assert cm.lease_alive("qwenchat")
    # Cline's watcher must not unload while Qwen Chat holds a lease
    ca.cline_running_fn = lambda: False; ca.GRACE_S = 0.1
    assert ca.cmd_watch() == 0 and cm.healthy()
    # quit of Qwen Chat while Cline GUI is open keeps the model; a stale lease is ignored
    LC.cline_gui_running = lambda: True; QC.cline_gui_running = lambda: True
    assert QC.shutdown_actions() .startswith("kept") and not cm.lease_alive("qwenchat") and cm.healthy()
    # ... and unloads when it is the last one
    LC.cline_gui_running = lambda: False; QC.cline_gui_running = lambda: False
    cm.lease_set("qwenchat"); assert QC.shutdown_actions() == "stopped" and not cm.state()
    cm.lease_set("qwenchat", pid=2 ** 22 + 12345); assert not cm.lease_alive("qwenchat")      # dead pid = no lease
    cm.lease_clear("qwenchat")
    print("qwenchat lifecycle ok")


if __name__ == "__main__":
    test_start_stop()
    test_think_flag_and_idle()
    test_vg_guard()
    test_img_refuses_next_to_cline()
    test_free_vg_and_endpoint()
    test_files()
    test_provider_config_preserves_login()
    test_app_dialogs_and_already_running()
    test_watcher_stops_on_quit()
    test_install_bundle()
    test_qwenchat_lifecycle_and_lease()
    test_proxy_aliases_any_model_and_hides_gpt4o()
    print("all ok")
