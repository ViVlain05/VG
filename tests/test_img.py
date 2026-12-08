"""IMG mode (FLUX 3 Image Klein): generation queue, progress/ETA, sidecar JSON, «Стоп», one-heavy-model rule with Local AI,
--low-memory selection, idle unload, stray workers, history and references — against a fake worker (no MLX, no model).
Run:  python tests/test_img.py"""
import base64, json, os, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402  (isolated HOME + VM/VPN stubs)
from app import img, local_llm, server  # noqa: E402

ROOT = T.ROOT
img.VENV_PY = Path(sys.executable)
img.WORKER = ROOT / "tests" / "fixtures" / "fake_img_worker.py"
img.downloading = lambda: False
MEM = {"avail_gb": 30.0, "heavy": []}
img.memory = lambda: dict(MEM)
app = server.create_app()
C = app.test_client()
CFG = Path.home() / "fake_img.json"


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


def gen_of(sid, gid):
    s = C.get(f"/img/api/session/{sid}").get_json()["session"]
    return next(g for g in s["items"] if g["id"] == gid)


def finished(sid, gid):
    g = gen_of(sid, gid)
    return g if g["status"] in ("done", "error", "cancelled") else None


def test_not_installed():
    st = C.get("/img/api/state").get_json()
    assert st["ok"] and not st["model"]["installed"] and st["model"]["runtime"] and st["steps"] == 16
    assert [p["key"] for p in st["presets"]][:4] == ["1:1", "9:16", "16:9", "4:5"]
    r = C.post("/img/api/generate", json={"prompt": "кот"})
    assert r.status_code == 409 and "не скачана" in r.get_json()["error"]
    eng = [e for e in C.get("/cc/api/state").get_json()["engines"] if e["tab"] in ("CC", "LAI", "IMG")]  # + Codex/Grok if installed
    assert [e["tab"] for e in eng] == ["CC", "LAI", "IMG"] and not eng[2]["ready"]       # fixed order, greyed until downloaded
    print("not installed ok")


def test_generate():
    install()
    cfg(step_s=0.02)
    eng = {e["key"]: e for e in C.get("/cc/api/state").get_json()["engines"]}
    assert eng["img"]["ready"]
    r = C.post("/img/api/generate", json={"prompt": "Кот в очках, неон", "preset": "9:16", "n": 2, "seed": "5"}).get_json()
    assert r["ok"] and r["gen"]["width"] == 768 and r["gen"]["height"] == 1344 and r["gen"]["seed"] == 5
    sid, gid = r["session"], r["gen"]["id"]
    assert C.get("/api/activity").get_json()["img"] is True
    seen = wait(lambda: (lambda g: g if g["status"] == "running" and g.get("step", 0) >= 3 else None)(gen_of(sid, gid)))
    assert seen["steps"] == 16 and seen["eta"] is not None and seen["phase"] == "gen"
    g = wait(lambda: finished(sid, gid))
    assert g["status"] == "done", g
    assert [x["seed"] for x in g["results"]] == [5, 6] and all(x["exists"] for x in g["results"])
    for x in g["results"]:
        p = Path(x["path"])
        assert p.parent.parent == img.OUT_DIR and p.suffix == ".png" and "_s%d" % x["seed"] in p.name
        side = json.loads(p.with_suffix(".json").read_text())
        assert side["input_prompt"] == "Кот в очках, неон" and side["seed"] == x["seed"] and side["width"] == 768
        assert side["model"] == img.MODEL["repo"]
    st = json.loads(img.STATS.read_text())
    assert abs(st["s_per_step"] - 0.02) < 0.02 and st["load_s"] == 0.1
    s = C.get("/img/api/state").get_json()
    assert s["worker"]["state"] == "ready" and not s["busy"] and s["sessions"][0]["thumb"] == g["results"][-1]["path"]
    assert s["settings"]["preset"] == "9:16" and s["settings"]["n"] == 2
    assert C.get("/api/activity").get_json()["img"] is False
    # same session, random seed; the model stays loaded (no second «ready» load)
    pid = img._w["proc"].pid
    r2 = C.post("/img/api/generate", json={"session": sid, "prompt": "ещё", "preset": "1:1"}).get_json()
    g2 = wait(lambda: finished(sid, r2["gen"]["id"]))
    assert g2["status"] == "done" and g2["width"] == 1024 and img._w["proc"].pid == pid and 0 <= g2["seed"] < 2**32
    print("generate ok")


def test_stop_and_queue():
    cfg(step_s=0.15)
    a = C.post("/img/api/generate", json={"prompt": "долгая"}).get_json()
    b = C.post("/img/api/generate", json={"session": a["session"], "prompt": "в очереди"}).get_json()
    sid = a["session"]
    assert gen_of(sid, b["gen"]["id"])["status"] == "queued"
    wait(lambda: gen_of(sid, a["gen"]["id"]).get("step", 0) >= 2)
    assert C.post("/img/api/stop", json={"gen": b["gen"]["id"]}).get_json()["ok"]                    # drop the queued one
    assert gen_of(sid, b["gen"]["id"])["status"] == "cancelled"
    pid = img._w["proc"].pid
    assert C.post("/img/api/stop", json={"gen": a["gen"]["id"]}).get_json()["ok"]                    # «Стоп» between steps
    g = wait(lambda: finished(sid, a["gen"]["id"]))
    assert g["status"] == "cancelled" and not g["results"] and g.get("step", 0) < 16
    time.sleep(0.3)
    assert gen_of(sid, b["gen"]["id"])["status"] == "cancelled" and not gen_of(sid, b["gen"]["id"])["results"]
    assert img._w["proc"].pid == pid and img._w["state"] == "ready"                                  # model stays loaded
    assert C.post("/img/api/stop", json={"gen": a["gen"]["id"]}).status_code == 409
    print("stop + queue ok")


def test_error():
    cfg(fail=True)
    r = C.post("/img/api/generate", json={"prompt": "сломайся"}).get_json()
    g = wait(lambda: finished(r["session"], r["gen"]["id"]))
    assert g["status"] == "error" and "boom" in g["status_text"]
    cfg(step_s=0.01)
    print("error ok")


def test_lai_exclusion():
    cfg(step_s=0.1)
    # LAI can't load while an image renders …
    r = C.post("/img/api/generate", json={"prompt": "занято"}).get_json()
    wait(lambda: img._current["gen"])
    try:
        img.release_for_lai()
        raise AssertionError("must refuse")
    except RuntimeError as e:
        assert "IMG" in str(e)
    T._fake_model()
    try:                                                # local_llm.ensure() goes through the same gate
        local_llm.ensure("gpt-oss-20b")
        raise AssertionError("must refuse")
    except RuntimeError as e:
        assert "IMG" in str(e)
    wait(lambda: finished(r["session"], r["gen"]["id"]))
    # … and when idle, LAI's load unloads FLUX
    assert img._w["proc"] is not None
    img.release_for_lai()
    assert img._w["proc"] is None and img.worker_public()["state"] == "stopped"
    # IMG start unloads a resident LAI server; waits while a LAI turn is answering
    srv = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    stopped = []
    real_stop = local_llm.stop
    local_llm.stop = lambda: (stopped.append(1), srv.terminate(), srv.wait(), local_llm._srv.update(proc=None))
    local_llm._srv.update(proc=srv, users=1)
    try:
        cfg(step_s=0.01)
        r = C.post("/img/api/generate", json={"prompt": "после LAI"}).get_json()
        wait(lambda: "Local AI" in (gen_of(r["session"], r["gen"]["id"]).get("status_text") or ""), msg="no waiting note")
        assert not stopped and srv.poll() is None                                     # never cut a LAI answer
        local_llm._srv["users"] = 0
        g = wait(lambda: finished(r["session"], r["gen"]["id"]))
        assert g["status"] == "done" and stopped and srv.poll() is not None
    finally:
        local_llm.stop = real_stop
        local_llm._srv.update(proc=None, users=0)
    print("LAI exclusion ok")


def test_low_memory():
    MEM.update(avail_gb=30.0, heavy=["Windows (Parallels)"])
    st = C.get("/img/api/state").get_json()["memory"]
    assert st["low_memory"] and "Parallels" in st["note"] and not st["tight"]
    r = C.post("/img/api/generate", json={"prompt": "экономно"}).get_json()
    g = wait(lambda: finished(r["session"], r["gen"]["id"]))
    assert g["low_memory"] and g["results"][0]["record"]["low_memory"] and img._w["low_memory"]
    assert "--low-memory" in " ".join(img._w["proc"].args)
    MEM.update(avail_gb=9.0, heavy=[])
    st = C.get("/img/api/state").get_json()["memory"]
    assert st["low_memory"] and not st["tight"] and st["note"] == ""   # economy mode, no permanent note
    MEM.update(avail_gb=1.5, heavy=[])
    st = C.get("/img/api/state").get_json()["memory"]
    assert st["low_memory"] and st["tight"] and st["note"] == ""       # < 2 GB -> one-time pop-up in the UI
    MEM.update(avail_gb=30.0, heavy=[])
    assert not C.get("/img/api/state").get_json()["memory"]["low_memory"]
    r = C.post("/img/api/generate", json={"session": r["session"], "prompt": "полная память"}).get_json()
    g = wait(lambda: finished(r["session"], r["gen"]["id"]))
    assert not g["results"][0]["record"]["low_memory"] and "--low-memory" not in " ".join(img._w["proc"].args)  # reloaded
    print("low memory ok")


def test_refs_and_sessions():
    raw = base64.b64encode(Path(wait(lambda: next(img.OUT_DIR.rglob("*.png"), None))).read_bytes()).decode()
    r = C.post("/img/api/ref", json={"name": "фото.png", "data": "data:image/png;base64," + raw}).get_json()
    assert r["ok"] and Path(r["path"]).parent == img.REFS
    assert C.post("/img/api/ref", json={"data": "data:text/plain;base64,eA=="}).status_code == 400
    bad = Path.home() / "notes.txt"
    bad.write_text("x")
    g = C.post("/img/api/generate", json={"prompt": "как на фото", "refs": [r["path"], str(bad), "/etc/hosts"], "preset": "ref"}).get_json()
    assert g["gen"]["refs"] == [str(Path(r["path"]).resolve())] and g["gen"]["width"] is None and g["gen"]["preset"] == "ref"
    done = wait(lambda: finished(g["session"], g["gen"]["id"]))
    assert done["status"] == "done" and done["results"][0]["record"]["refs"] == 1
    many = C.post("/img/api/generate", json={"prompt": "x", "refs": [r["path"]] * 3, "preset": "16:9", "n": 9}).get_json()["gen"]
    assert many["width"] == 1344 and many["n"] == img.MAX_N and len(many["refs"]) == 1
    wait(lambda: not img.generating())
    n = len(C.get("/img/api/state").get_json()["sessions"])
    s = C.post(f"/img/api/session/{g['session']}/delete", json={}).get_json()
    assert s["ok"] and len(s["sessions"]) == n - 1 and Path(done["results"][0]["path"]).exists()       # files stay
    assert C.get(f"/img/api/session/{g['session']}").status_code == 404
    print("refs + sessions ok")


def test_idle_orphans_shutdown():
    assert img._w["proc"] is not None
    old = img.IDLE_S
    img.IDLE_S = 0.4
    img._w["last_used"] = time.time()
    img._reaper = None
    img._ensure_reaper()
    wait(lambda: img._w["proc"] is None, 5, "idle unload")
    img.IDLE_S = old
    stray = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "img_worker.py", str(os.getpid()), "x"])
    time.sleep(0.2)
    assert img._kill_orphans() == 1 and stray.wait(5) is not None
    r = C.post("/img/api/generate", json={"prompt": "перед выходом"}).get_json()
    wait(lambda: finished(r["session"], r["gen"]["id"]))
    p = img._w["proc"]
    img.shutdown()
    assert p.poll() is not None and img._w["proc"] is None
    assert C.post("/img/api/unload", json={}).get_json()["ok"]
    print("idle + orphans + shutdown ok")


def test_real_worker_protocol():
    """The real worker under a python without MLX: a clean «fatal» JSON line on stdout, prints kept off the channel."""
    p = subprocess.run([sys.executable, str(ROOT / "app" / "img_worker.py"), str(os.getpid()), "--model", "/nonexistent"],
                       capture_output=True, text=True, timeout=60, input="")
    lines = [json.loads(x) for x in p.stdout.splitlines() if x.strip()]
    assert lines and lines[0]["ev"] in ("fatal",) and p.returncode == 1, (p.stdout, p.stderr[-500:])
    print("worker protocol ok")


def test_frontend():
    js = (ROOT / "app" / "static" / "img.js").read_text()
    html = (ROOT / "app" / "static" / "index.html").read_text()
    app_js = (ROOT / "app" / "static" / "app.js").read_text()
    for s in ("В Finder", "copy_image", "Скачать", "Ещё вариант", "Редактировать", "Стоп", "/api/stop", "/api/generate", "шаг ", "осталось"):
        assert s in js, s
    assert 'id="view-img"' in html and "/static/img.js" in html
    assert 'const ORDER = ["cc", "img",' in app_js and 'm === "img"' in app_js
    print("frontend ok")


if __name__ == "__main__":
    test_not_installed()
    test_generate()
    test_stop_and_queue()
    test_error()
    test_lai_exclusion()
    test_low_memory()
    test_refs_and_sessions()
    test_idle_orphans_shutdown()
    test_real_worker_protocol()
    test_frontend()
    print("all ok")
