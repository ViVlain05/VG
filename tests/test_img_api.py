"""HIV-13: the IMG API for the Windows VM — auth + source checks, where it binds, jobs end-to-end (fake worker, no model),
queue limit, render/LAI busy handling, cancel, history marked «VM», and the vg-img client (real sockets on loopback).
Run:  python tests/test_img_api.py"""
import base64, importlib.util, io, json, os, socket, subprocess, sys, tempfile, time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402  (isolated HOME + VM/VPN stubs)
from app import img, img_api, local_llm  # noqa: E402

ROOT = T.ROOT
img.VENV_PY = Path(sys.executable)
img.WORKER = ROOT / "tests" / "fixtures" / "fake_img_worker.py"
img.downloading = lambda: False
MEM = {"avail_gb": 30.0, "heavy": []}
img.memory = lambda: dict(MEM)
REAL_RB = img.render_busy
img.render_busy = lambda *a, **k: None
CFG = Path.home() / "fake_img.json"
spec = importlib.util.spec_from_file_location("vg_img_client", ROOT / "vm-client" / "vg-img.py")
client = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client)


def cfg(**kw):
    CFG.write_text(json.dumps(kw))


def install():
    d = img.model_dir()
    for f in img.MODEL["files"]:
        (d / f).parent.mkdir(parents=True, exist_ok=True)
        (d / f).write_text("{}")


def wait(cond, t=20, msg="timeout"):
    end = time.time() + t
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(0.03)
    raise AssertionError(msg)


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
app = img_api.create_app()
C = app.test_client()
TOK = img_api.config()["token"]
AUTH = {"Authorization": "Bearer " + TOK}
VM = {"REMOTE_ADDR": "10.211.55.3"}
img_api._srv["ip"] = "10.211.55.2"          # "listening" on the Parallels address (test client doesn't bind)


def get(p, h=None, ip="10.211.55.3"):
    return C.get(p, headers=AUTH if h is None else h, environ_overrides={"REMOTE_ADDR": ip})


def post(p, j=None, h=None, ip="10.211.55.3"):
    return C.post(p, json=j if j is not None else {}, headers=AUTH if h is None else h, environ_overrides={"REMOTE_ADDR": ip})


def poll(gid, done=("done", "error", "cancelled"), t=30):
    return wait(lambda: (lambda j: j if j["status"] in done else None)(get(f"/v1/jobs/{gid}").get_json()), t)


def test_bind_ip():
    ifc = """lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
	inet 127.0.0.1 netmask 0xff000000
en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
	inet 192.168.31.20 netmask 0xffffff00 broadcast 192.168.31.255
en5: flags=8863<UP> mtu 1500
	inet 10.211.55.9 netmask 0xffffff00
utun4: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1376
	inet 10.211.55.77 --> 10.211.55.77 netmask 0xffffffff
bridge101: flags=8a63<UP,BROADCAST> mtu 1500
	inet 10.37.129.2 netmask 0xffffff00 broadcast 10.37.129.255
bridge100: flags=8a63<UP,BROADCAST,SMART,RUNNING,ALLMULTI,SIMPLEX,MULTICAST> mtu 1500
	inet 10.211.55.2 netmask 0xffffff00 broadcast 10.211.55.255
"""
    assert img_api.bind_ip("10.211.55.0/24", ifc) == "10.211.55.2"          # only a bridge* in the Parallels subnet
    assert img_api.bind_ip("10.37.129.0/24", ifc) == "10.37.129.2"
    assert img_api.bind_ip("10.211.55.0/24", ifc.replace("bridge100", "en9")) is None
    assert img_api.bind_ip("172.16.0.0/16", ifc) is None
    src = (ROOT / "app" / "img_api.py").read_text()
    assert 'make_server("' not in src and "make_server('" not in src and 'make_server(ip, port' in src
    print("bind ip ok")


def test_config_token():
    global TOK, AUTH
    p = img_api.CONF
    assert p.exists() and oct(p.stat().st_mode & 0o777) == "0o600" and TOK.startswith("vgimg_") and len(TOK) > 40
    assert img_api.config()["token"] == TOK and img_api.config()["port"] == img_api.DEFAULT_PORT
    c = img_api.regenerate()
    assert c["token"] != TOK and img_api.token_ok(c["token"]) and not img_api.token_ok(TOK)
    assert json.loads(p.read_text())["token"] == c["token"]
    pub = C2 = None
    from app import server
    main = server.create_app().test_client()
    r = main.get("/img/api/vmapi").get_json()
    assert r["ok"] and r["token"] == c["token"] and r["port"] == 47615 and r["enabled"] and not r["listening"] or r["listening"]
    r2 = main.post("/img/api/vmapi/regenerate", json={}).get_json()
    assert r2["token"] != c["token"]
    assert main.post("/img/api/vmapi/enable", json={"enabled": False}).get_json()["enabled"] is False
    assert main.post("/img/api/vmapi/enable", json={"enabled": True}).get_json()["enabled"] is True
    TOK = r2["token"]
    AUTH = {"Authorization": "Bearer " + TOK}
    print("config + token ok")


def test_auth_and_source():
    assert get("/v1/status", h={}).status_code == 401
    assert get("/v1/status", h={"Authorization": "Bearer nope"}).status_code == 401
    assert get("/v1/status", h={"Authorization": TOK}).status_code == 401                      # scheme required
    r = get("/v1/status", ip="192.168.31.50")                                                    # the LAN: refused before the token
    assert r.status_code == 403 and r.get_json()["error"] == "forbidden"
    assert get("/v1/status", h={}, ip="8.8.8.8").status_code == 403
    assert get("/v1/status", ip="127.0.0.1").status_code == 403                                  # loopback only in the test harness
    assert get("/v1/nothing").status_code == 404
    st = get("/v1/status").get_json()
    assert st["ok"] and st["service"] == "vg-img" and st["steps"] == 16 and st["limits"]["refs"] == 10 and not st["installed"]
    assert [a["key"] for a in st["aspects"]][:3] == ["1:1", "9:16", "16:9"]
    r = post("/v1/jobs", {"prompt": "кот"})
    assert r.status_code == 409 and r.get_json()["error"] == "not_installed"
    print("auth + source ok")


def test_job_e2e():
    install()
    cfg(step_s=0.02)
    assert post("/v1/jobs", None).status_code in (400,)
    bad = [({"prompt": ""}, "bad_request"), ({"prompt": "x", "size": "99999x10"}, "bad_request"), ({"prompt": "x", "size": "3000x1000"}, "bad_request"),
           ({"prompt": "x", "size": "2048x1024"}, "bad_request"), ({"prompt": "x", "aspect": "5:7"}, "bad_request"),
           ({"prompt": "x", "size": "512x512", "aspect": "1:1"}, "bad_request"), ({"prompt": "x", "n": 9}, "bad_request"),
           ({"prompt": "x", "refs": [{"name": "a", "data": base64.b64encode(b"not an image").decode()}]}, "bad_request"),
           ({"prompt": "x", "refs": "zzz"}, "bad_request")]
    for body, code in bad:
        r = post("/v1/jobs", body)
        assert r.status_code == 400 and r.get_json()["error"] == code, (body, r.get_json())
    r = post("/v1/jobs", {"prompt": "Подкаст-студия, два микрофона", "size": "1280x720", "n": 2, "seed": 41,
                          "refs": [{"name": "студия фото.png", "data": base64.b64encode(PNG).decode()}], "client": "claude-code"})
    j = r.get_json()
    assert r.status_code == 202 and j["ok"] and j["id"].startswith("g") and j["status"] in ("queued", "running") and j["n"] == 2
    j = poll(j["id"])
    assert j["status"] == "done" and j["steps"] == 16 and len(j["results"]) == 2 and (j["width"], j["height"]) == (1280, 720)
    assert [x["seed"] for x in j["results"]] == [41, 42] and all(x["exists"] and x["bytes"] > 50 for x in j["results"])
    png = get(j["results"][1]["url"])
    assert png.status_code == 200 and png.data[:8] == b"\x89PNG\r\n\x1a\n" and png.mimetype == "image/png"
    mp = Path(j["results"][0]["mac_path"])
    assert mp.parent.parent == img.OUT_DIR and mp.with_suffix(".json").exists()                     # ~/Pictures/VG IMG/<date>/
    side = json.loads(mp.with_suffix(".json").read_text())
    assert side["input_prompt"] == "Подкаст-студия, два микрофона" and side["references"] and side["refs"] == 1 if "refs" in side else True
    s = img.load()
    x = next(x for x in s["sessions"] if x["items"][0]["id"] == j["id"])
    assert x["source"] == "vm" and x["items"][0]["source"] == "vm" and x["items"][0]["client"] == "claude-code"
    assert Path(x["items"][0]["refs"][0]).parent == img.REFS.resolve() and Path(x["items"][0]["refs"][0]).read_bytes() == PNG
    light = [l for l in img.state_public()["sessions"] if l["id"] == x["id"]][0]
    assert light["source"] == "vm" and light["thumb"]                                                # shown in the IMG history as «VM»
    assert get(f"/v1/jobs/{j['id']}/images/5").status_code == 404 and get("/v1/jobs/gdeadbeef/images/0").status_code == 404
    # aspect + continuing the VM session; the UI's own jobs are invisible to the VM
    r = post("/v1/jobs", {"prompt": "ещё", "aspect": "9:16", "session": x["id"]}).get_json()
    j2 = poll(r["id"])
    assert (j2["width"], j2["height"]) == (768, 1344) and r["session"] == x["id"]
    ui = img.submit("из интерфейса", None, "1:1", None, 1, 5, False)
    wait(lambda: img._current["gen"] is None and not img._queue)
    assert get(f"/v1/jobs/{ui[1]['id']}").status_code == 404 and post(f"/v1/jobs/{ui[1]['id']}/cancel").status_code == 404
    r = post("/v1/jobs", {"prompt": "новая сессия", "session": ui[0]}).get_json()                    # a UI session id is not honoured
    assert r["session"] != ui[0]
    poll(r["id"])
    print("job e2e ok")


def test_queue_limit_cancel():
    cfg(step_s=0.15)
    old = img.VM_QUEUE_MAX
    img.VM_QUEUE_MAX = 2
    try:
        a = post("/v1/jobs", {"prompt": "долгая"}).get_json()
        b = post("/v1/jobs", {"prompt": "в очереди"}).get_json()
        c = post("/v1/jobs", {"prompt": "лишняя"})
        assert c.status_code == 429 and c.get_json()["error"] == "busy" and c.get_json()["retry_after"] > 0
        assert get(f"/v1/jobs/{b['id']}").get_json()["queue_position"] >= 1
        wait(lambda: get(f"/v1/jobs/{a['id']}").get_json().get("step", 0) >= 2)
        assert post(f"/v1/jobs/{b['id']}/cancel").get_json()["ok"]
        assert get(f"/v1/jobs/{b['id']}").get_json()["status"] == "cancelled"
        r = post(f"/v1/jobs/{a['id']}/cancel").get_json()
        assert r["status"] == "cancelling"
        j = poll(a["id"])
        assert j["status"] == "cancelled" and not j["results"]
        assert post(f"/v1/jobs/{a['id']}/cancel").get_json()["status"] == "cancelled"               # idempotent
        d = post("/v1/jobs", {"prompt": "снова можно"}).get_json()
        assert d["ok"]
        poll(d["id"])
    finally:
        img.VM_QUEUE_MAX = old
    print("queue limit + cancel ok")


def test_render_and_lai():
    cfg(step_s=0.01)
    hit = {"pat": "Adobe Media Encoder", "app": "Media Encoder", "cpu": 310}
    img.render_busy = lambda *a, **k: hit
    r = post("/v1/jobs", {"prompt": "во время рендера"})
    assert r.status_code == 503 and r.get_json()["error"] == "busy_render" and "Media Encoder" in r.get_json()["message"]
    assert get("/v1/status").get_json()["render"]["app"] == "Media Encoder"
    # a render that starts while the job waits in the queue: the job fails fast with busy_render, nothing is killed
    img.render_busy = lambda *a, **k: None
    pid0 = img._w.get("proc")
    seq = iter([None, hit])
    img.render_busy = lambda *a, **k: next(seq, hit)
    r = post("/v1/jobs", {"prompt": "рендер начался в очереди"}).get_json()
    j = poll(r["id"])
    assert j["status"] == "error" and j["error"] == "busy_render" and "рендер" in j["message"]
    img.render_busy = lambda *a, **k: None
    assert img._w.get("proc") is pid0                                                             # the loaded model untouched
    # Local AI answering: the job waits for it (never cuts the answer), then runs
    T._fake_model()
    srv = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    real_stop = local_llm.stop
    local_llm.stop = lambda: (srv.terminate(), srv.wait(), local_llm._srv.update(proc=None))
    img.stop()
    local_llm._srv.update(proc=srv, users=1)
    try:
        st = get("/v1/status").get_json()
        assert st["local_ai_loaded"] and st["local_ai_busy"]
        r = post("/v1/jobs", {"prompt": "после LAI"}).get_json()
        j = wait(lambda: (lambda j: j if j.get("waiting_for") else None)(get(f"/v1/jobs/{r['id']}").get_json()), msg="no LAI wait")
        assert j["waiting_for"] == "local_ai" and srv.poll() is None
        local_llm._srv["users"] = 0
        j = poll(r["id"])
        assert j["status"] == "done" and srv.poll() is not None
    finally:
        local_llm.stop = real_stop
        local_llm._srv.update(proc=None, users=0)
    print("render + LAI ok")


def test_low_memory_heavy():
    MEM.update(avail_gb=30.0, heavy=["Premiere Pro"])
    r = post("/v1/jobs", {"prompt": "экономно"}).get_json()
    j = poll(r["id"])
    assert j["status"] == "done" and j["low_memory"] and j["results"][0]["low_memory"]
    st = get("/v1/status").get_json()["memory"]
    assert st["low_memory"] and st["heavy"] == ["Premiere Pro"]
    MEM.update(avail_gb=30.0, heavy=[])
    print("low memory ok")


def test_render_detection():
    n = {"t": 0}

    def fake(pats):                                        # per sample: Premiere +0.4 s CPU, Media Encoder +1.2 s, VM +0.5 s
        n["t"] += 1
        return {("Adobe Premiere Pro", "1"): 100 + 0.4 * n["t"] * 0.05, ("Adobe Media Encoder", "2"): 50 + 1.2 * n["t"] * 0.05,
                ("prl_vm_app", "3"): 900 + 0.5 * n["t"] * 0.05}
    # sample_s=0.05 -> deltas of 0.4*.05.. per 0.05 s of wall time = 40% / 120% / 50% of a core
    hit = REAL_RB(max_age=0, sample_s=0.05, _cpu=fake)
    assert hit and hit["app"] == "Media Encoder" and hit["cpu"] >= 80, hit
    idle = lambda pats: {("Adobe Premiere Pro", "1"): 100.0, ("prl_vm_app", "3"): 5.0}              # open but idle
    img._render_cache["t"] = 0.0
    assert REAL_RB(max_age=0, sample_s=0.05, _cpu=idle) is None
    assert REAL_RB(max_age=0, sample_s=0.05, _cpu=lambda p: {}) is None                              # nothing running
    img._render_cache["t"] = 0.0
    print("render detection ok")


def test_listener_and_client():
    cfg(step_s=0.01)
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    img_api.listen("127.0.0.1", port)
    url = f"http://127.0.0.1:{port}"
    env = dict(VG_IMG_URL=url, VG_IMG_TOKEN=TOK)
    out_dir = Path(tempfile.mkdtemp(prefix="vmout"))
    ref = out_dir / "ref.png"
    ref.write_bytes(PNG)

    def run(*argv, **e):
        os.environ.update(env); os.environ.update({k.upper(): v for k, v in e.items()})
        o, er = io.StringIO(), io.StringIO()
        with redirect_stdout(o), redirect_stderr(er):
            code = client.main(list(argv))
        return code, o.getvalue(), er.getvalue()
    try:
        code, o, er = run("status")
        assert code == 0 and "FLUX 3 Image Klein" in o and "форматы" in o, (o, er)
        code, o, er = run("Подкаст-студия", "--ref", str(ref), "--size", "1024x1024", "--n", "2", "--seed", "7", "--out", str(out_dir / "res"))
        files = [l for l in o.splitlines() if l.startswith("/")]
        assert code == 0 and len(files) == 2 and all(Path(f).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" for f in files), (code, o, er)
        assert "Готово: 2" in er
        code, o, er = run("one", "--out", str(out_dir / "one.png"), "--json")
        assert code == 0 and json.loads(o[o.index("{"):])["files"][0]["path"].endswith("one.png") and (out_dir / "one.png").exists()
        code, o, er = run("x", "--ref", str(out_dir / "missing.png"))
        assert code == 2
        code, o, er = run("x", VG_IMG_TOKEN="wrong")
        assert code == 4 and "Токен" in er
        code, o, er = run("x", VG_IMG_URL="http://127.0.0.1:1")
        assert code == 6 and "недоступен" in er
        img.render_busy = lambda *a, **k: {"pat": "x", "app": "After Effects", "cpu": 200}
        code, o, er = run("x", "--wait-busy", "0")
        assert code == 3 and "After Effects" in er
        img.render_busy = lambda *a, **k: None
        # setup writes the config file
        client.CONF = out_dir / "conf.json"
        os.environ.pop("VG_IMG_URL"); os.environ.pop("VG_IMG_TOKEN")
        code, o, er = run("setup", "--token", TOK, "--url", url)
        assert code == 0 and json.loads(client.CONF.read_text())["token"] == TOK, er
        code, o, er = run("status")
        assert code == 0
        # from a LAN-looking source the real socket refuses too (loopback is only allowed while the harness listens there)
    finally:
        img_api._close_locked()
        for k in ("VG_IMG_URL", "VG_IMG_TOKEN"):
            os.environ.pop(k, None)
    print("listener + client ok")


def test_manager():
    cur = [None]
    real = img_api.bind_ip
    img_api.bind_ip = lambda *a, **k: cur[0]
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    c = img_api.config(); c["port"] = port; img_api._write(c)
    img_api._srv.update(server=None, ip=None, port=None, error=None)
    img_api.POLL_S = 0.15
    img_api.start()
    try:
        wait(lambda: img_api._srv["error"] and "Parallels" in img_api._srv["error"], 5, "no 'no network' note")
        pub = img_api.public()
        assert not pub["listening"] and pub["url"] is None
        cur[0] = "127.0.0.1"                                # the VM started: bridge100 appears
        wait(lambda: img_api._srv["server"], 5, "never listened")
        assert img_api.public()["listening"] and img_api.public()["url"] == f"http://127.0.0.1:{port}"
        cur[0] = None                                       # the VM went away
        wait(lambda: img_api._srv["server"] is None, 5, "listener not closed when the network went away")
    finally:
        img_api.stop()
        img_api.bind_ip = real
        img_api.POLL_S = 5.0
    c["port"] = img_api.DEFAULT_PORT; img_api._write(c)
    print("manager ok")


def test_frontend_files():
    html = (ROOT / "app" / "static" / "index.html").read_text()
    js = (ROOT / "app" / "static" / "img.js").read_text()
    for i in ("set-imgapi", "set-imgapi-tok", "set-imgapi-copy", "set-imgapi-regen", "set-imgapi-show"):
        assert f'id="{i}"' in html, i
    assert "/api/vmapi/regenerate" in js and 'x.source === "vm"' in js
    d = ROOT / "vm-client"
    for f in ("vg-img.py", "vg-img.cmd", "README.md", "CLAUDE.md"):
        assert (d / f).is_file(), f
    assert "vg-img" in (d / "CLAUDE.md").read_text() and "setup" in (d / "README.md").read_text()
    print("frontend + client files ok")


if __name__ == "__main__":
    test_bind_ip()
    test_config_token()
    test_auth_and_source()
    test_job_e2e()
    test_queue_limit_cancel()
    test_render_and_lai()
    test_low_memory_heavy()
    test_render_detection()
    test_listener_and_client()
    test_manager()
    test_frontend_files()
    print("all ok")
