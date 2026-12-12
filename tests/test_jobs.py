"""Jobs panel + Mac/PC lanes (IMG and VS): a job waiting for a busy PC never holds up the Mac, it can be pulled back
to the Mac, queued jobs reorder and switch lanes, cancel stops the PC job. Fake FLUX worker, fake PC (no network).
Run:  python tests/test_jobs.py"""
import json, sys, threading, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402  (isolated HOME + VM/VPN stubs)
from app import img, jobs, pc_remote, server, vs  # noqa: E402

ROOT = T.ROOT
img.VENV_PY = Path(sys.executable)
img.WORKER = ROOT / "tests" / "fixtures" / "fake_img_worker.py"
img.downloading = lambda: False
img.memory = lambda: {"avail_gb": 30.0, "heavy": []}

# ---- fake PC: online, but «busy with a game» until PC["free"] = True
PC = {"online": True, "free": False, "jobs": {}, "cancelled": []}
pc_remote.health = lambda max_age=10.0: {"online": PC["online"], "busy": "" if PC["free"] else "занят: cs2.exe"}


def _submit(kind, file, params):
    jid = f"pc{len(PC['jobs']) + 1}"
    PC["jobs"][jid] = {"kind": kind, "t": time.time()}
    return jid


def _status(jid):
    j = PC["jobs"][jid]
    if jid in PC["cancelled"]:
        return {"status": "cancelled"}
    if not PC["free"]:
        return {"status": "waiting", "note": "занят: cs2.exe"}
    return {"status": "done"}


def _fetch(jid, dest):
    import zipfile
    with zipfile.ZipFile(dest, "w") as z:
        z.writestr("0.png", b"\x89PNG fake")
        z.writestr("0.json", json.dumps({"device": "RTX"}))
    return Path(dest)


pc_remote.submit, pc_remote.status, pc_remote.fetch = _submit, _status, _fetch
pc_remote.cancel = lambda jid: PC["cancelled"].append(jid)
app = server.create_app()
C = app.test_client()


def install():
    d = img.model_dir()
    for f in img.MODEL["files"]:
        (d / f).parent.mkdir(parents=True, exist_ok=True)
        (d / f).write_text("{}")
    (Path.home() / "fake_img.json").write_text(json.dumps({"step_s": 0.01}))


def wait(cond, t=20, msg="timeout"):
    end = time.time() + t
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(0.03)
    raise AssertionError(msg)


def item(mode, jid):
    return next((i for i in C.get("/api/jobs").get_json()["items"] if i["mode"] == mode and i["id"] == jid), None)


def act(mode, jid, action, where=None):
    return C.post("/api/jobs/action", json={"mode": mode, "id": jid, "action": action, "where": where})


def test_img_lanes():
    install()
    r = C.post("/img/api/generate", json={"prompt": "на компе", "where": "pc"}).get_json()
    pc_gid = r["gen"]["id"]
    wait(lambda: (item("img", pc_gid) or {}).get("state") == "waiting", msg="pc job should wait for the busy PC")
    it = item("img", pc_gid)
    assert it["where"] == "pc" and "Комп занят" in it["status_text"] and it["can_where"]
    # the Mac lane is free: a Mac generation runs and finishes while the PC one keeps waiting
    r2 = C.post("/img/api/generate", json={"prompt": "на маке", "where": "mac"}).get_json()
    wait(lambda: (item("img", r2["gen"]["id"]) or {}).get("state") == "done", msg="mac job blocked by the waiting pc job")
    assert item("img", pc_gid)["state"] == "waiting"
    assert not img.generating() and img.busy()                 # PC work doesn't count as Mac memory use
    # two more queued on the PC: reorder, then move the second to the Mac
    a = C.post("/img/api/generate", json={"prompt": "pc A", "where": "pc"}).get_json()["gen"]["id"]
    b = C.post("/img/api/generate", json={"prompt": "pc B", "where": "pc"}).get_json()["gen"]["id"]
    assert img._pc_queue == [a, b]
    assert act("img", b, "up").get_json()["ok"] and img._pc_queue == [b, a]
    assert act("img", b, "where", "mac").get_json()["ok"]
    wait(lambda: (item("img", b) or {}).get("state") == "done", msg="moved job did not run on the Mac")
    assert item("img", b)["where"] == "mac"
    # pull the waiting (already submitted) one back to the Mac: the PC job is cancelled there
    assert act("img", pc_gid, "where", "mac").get_json()["ok"]
    wait(lambda: (item("img", pc_gid) or {}).get("state") == "done", msg="pulled-back job did not finish on the Mac")
    assert "pc1" in PC["cancelled"] and item("img", pc_gid)["where"] == "mac"
    # cancel the last queued PC one, then let the PC free up for nothing left
    wait(lambda: (item("img", a) or {}).get("state") == "waiting")
    assert act("img", a, "cancel").get_json()["ok"]
    wait(lambda: (item("img", a) or {}).get("state") == "cancelled")
    # a free PC finishes a job
    PC["free"] = True
    c = C.post("/img/api/generate", json={"prompt": "pc C", "where": "pc"}).get_json()["gen"]["id"]
    wait(lambda: (item("img", c) or {}).get("state") == "done", msg="free PC job did not finish")
    PC["free"] = False
    # can't move a Mac job that already runs, nor a finished one
    assert act("img", c, "where", "mac").status_code == 409
    print("img lanes ok")


def test_img_connection_lost():
    """The worker on the PC restarts in the middle: VG waits and takes the result, no «curl: (56)» error."""
    PC["free"] = True
    ok, n = pc_remote.status, {"v": 0}

    def flaky(jid):
        n["v"] += 1
        if n["v"] <= 1:
            raise pc_remote.Offline("curl: (56) Recv failure: Connection reset by peer")
        return ok(jid)
    pc_remote.status = flaky
    try:
        g = C.post("/img/api/generate", json={"prompt": "обрыв", "where": "pc"}).get_json()["gen"]["id"]
        wait(lambda: (item("img", g) or {}).get("state") == "done", msg="a lost connection killed the PC job")
    finally:
        pc_remote.status = ok
        PC["free"] = False
    print("connection lost ok")


def test_img_brush_mask_goes_to_pc():
    """An edit painted with the brush: the mask file is in the zip, the job names it there (not a path on this Mac)."""
    import zipfile
    seen = {}

    def grab(kind, file, params):
        with zipfile.ZipFile(file) as z:
            seen.update(names=z.namelist(), job=json.loads(z.read("job.json")))
        raise RuntimeError("enough")
    real, pc_remote.submit = pc_remote.submit, grab
    src, mask = Path.home() / "src.png", Path.home() / "m.png"
    src.write_bytes(b"src"); mask.write_bytes(b"mask")
    g = {"prompt": "x", "width": None, "height": None, "seed": 1, "n": 1, "refs": [str(src)],
         "edit": {"source": str(src), "composite": True, "mode": "x", "regions": [{"box": [0, 0, 1, 1], "mask": str(mask)},
                                                                                  {"box": [0, 0, .5, .5]}]}}
    try:
        img._run_pc("gmask", g, lambda **k: None)
    except RuntimeError as e:
        assert str(e) == "enough"
    finally:
        pc_remote.submit = real
    assert "mask0.png" in seen["names"] and [r["mask"] for r in seen["job"]["edit"]["regions"]] == ["mask0.png", None]
    print("brush mask ok")


def test_vs_lanes():
    started = []
    gate = threading.Event()

    def fake_run(jid):                                     # stands in for the VoiceSwap subprocess
        j = vs.JOBS[jid]
        started.append((jid, j["_opts"].get("where")))
        j.update(state="running", stage="separate", progress=0.0)
        if j["_opts"].get("where") == "pc":
            j.update(waiting=True, msg="Комп занят (cs2.exe) — жду", pc_job="pcvs")
            while vs.JOBS[jid]["state"] == "running" and jid not in vs.MOVE:
                time.sleep(0.02)
            with vs.LOCK:
                if jid in vs.MOVE:
                    vs.MOVE.discard(jid)
                    j.update(state="queued", waiting=False, pc_job=None)
                    j["_opts"]["where"] = "mac"
                    vs.QUEUE.insert(0, jid)
                    vs.WAKE.set()
            return
        gate.wait(5)
        j.update(state="done", progress=1.0, finished=time.time(), result={"output": "/tmp/x.mp4"})

    vs.run_job = fake_run
    media = Path.home() / "a.mp3"
    media.write_bytes(b"x")
    p1 = vs.enqueue(str(media), {"where": "pc"})["id"]
    wait(lambda: (item("vs", p1) or {}).get("state") == "waiting")
    m1 = vs.enqueue(str(media), {"where": "mac"})["id"]
    wait(lambda: (item("vs", m1) or {}).get("state") == "running", msg="vs mac lane blocked")
    gate.set()
    wait(lambda: (item("vs", m1) or {}).get("state") == "done")
    assert act("vs", p1, "where", "mac").get_json()["ok"]
    wait(lambda: (item("vs", p1) or {}).get("state") == "done", msg="vs job not moved to the Mac")
    assert (p1, "mac") in started and item("vs", p1)["where"] == "mac"
    print("vs lanes ok")


def test_panel():
    r = C.get("/api/jobs").get_json()
    assert r["ok"] and {i["mode"] for i in r["items"]} >= {"img", "vs"} and r["free"]["state"] == ""
    assert C.post("/api/jobs/action", json={"mode": "nope", "id": "x", "action": "up"}).status_code == 400
    print("panel ok")


def test_pcfree():
    pc_remote.health = lambda max_age=10.0: {"online": True, "busy": "занят: cs2.exe", "agent": False}
    assert C.post("/api/jobs/pcfree", json={}).status_code == 409          # nobody logged on
    pc_remote.health = lambda max_age=10.0: {"online": True, "busy": "занят: cs2.exe", "agent": True}
    go = threading.Event()
    pc_remote.free = lambda: (go.wait(5), {"result": "closed", "closed": ["cs2", "steam"]})[1]
    r = C.post("/api/jobs/pcfree", json={}).get_json()
    assert r["ok"] and r["free"]["state"] == "running"
    assert C.get("/api/jobs").get_json()["free"]["state"] == "running"
    go.set()
    wait(lambda: C.get("/api/jobs").get_json()["free"]["state"] == "done")
    assert "закрыл 2" in C.get("/api/jobs").get_json()["free"]["text"]
    pc_remote.free = lambda: {"result": "blocked", "reason": "идёт рендер/обработка: ffmpeg.exe"}
    C.post("/api/jobs/pcfree", json={})
    wait(lambda: C.get("/api/jobs").get_json()["free"]["state"] == "error")
    assert "ffmpeg" in C.get("/api/jobs").get_json()["free"]["text"]
    # blocked by a render -> the next press may reset at once; now=True reaches the worker and drops the older answer
    assert C.get("/api/jobs").get_json()["free"]["can_now"]
    go2, calls = threading.Event(), []

    def fake_free(now=False):
        calls.append(now)
        if not now:
            go2.wait(5)
            return {"result": "cancelled"}
        return {"result": "closed", "closed": ["cs2"]}
    pc_remote.free = fake_free
    assert C.post("/api/jobs/pcfree", json={}).get_json()["free"]["can_now"]
    assert C.post("/api/jobs/pcfree", json={"now": True}).get_json()["ok"]
    wait(lambda: C.get("/api/jobs").get_json()["free"]["state"] == "done")
    go2.set(); time.sleep(0.2)
    fr = C.get("/api/jobs").get_json()["free"]
    assert calls == [False, True] and fr["state"] == "done" and not fr["can_now"]
    # «Отдать комп»: straight away; taking it without the countdown only when nobody is logged on
    modes = []
    pc_remote.set_mode = modes.append
    assert C.post("/api/jobs/pcmode", json={"mode": "human"}).get_json()["ok"] and modes == ["human"]
    assert C.post("/api/jobs/pcmode", json={"mode": "dima"}).status_code == 409
    pc_remote.health = lambda max_age=10.0: {"online": True, "mode": "human", "agent": False}
    assert C.post("/api/jobs/pcmode", json={"mode": "dima"}).get_json()["ok"] and modes == ["human", "dima"]
    assert C.post("/api/jobs/pcmode", json={"mode": "x"}).status_code == 400
    print("pcfree ok")


def test_ccvpn():
    pc_remote.health = lambda max_age=10.0: {"online": True, "cc": {"installed": True, "ok": False, "tun": 0}}
    assert C.get("/api/jobs").get_json()["pc"]["cc"]["ok"] is False     # the red bar's input reaches the page
    pc_remote.cc_reconnect = lambda: "ab12cd34"
    assert C.post("/api/pc/ccvpn", json={}).get_json() == {"ok": True, "id": "ab12cd34"}

    def fail():
        raise RuntimeError("комп не в сети (выключен или нет Tailscale)")
    pc_remote.cc_reconnect = fail
    r = C.post("/api/pc/ccvpn", json={})
    assert r.status_code == 502 and "не в сети" in r.get_json()["error"]
    js = (ROOT / "app" / "static" / "app.js").read_text()
    assert "VG.ccvpn.update(this.pc)" in js and "/api/pc/ccvpn" in js
    print("ccvpn ok")


if __name__ == "__main__":
    test_img_lanes()
    test_img_connection_lost()
    test_img_brush_mask_goes_to_pc()
    test_vs_lanes()
    test_panel()
    test_pcfree()
    test_ccvpn()
    print("all ok")
