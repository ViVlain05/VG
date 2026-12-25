"""HIV-7 v28 VE «Задача»: rule planner, routing, the action library on real tiny media (ffmpeg), sync, guard on free-form
shell, render wait, LLM planner with fake brains, never touching sources.  Run:  python tests/test_ve_task.py"""
import json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402  (isolated HOME, VM/VPN forbidden)
from app import server, ve, ve_actions as A, ve_plan as PL, ve_task as VT  # noqa: E402

A.OPEN_DRY = True
VT.AUTO_START = False
VT.WAIT_POLL = 0.1
RB = {"v": None}
VT.RENDER_BUSY = lambda: RB["v"]
app = server.create_app()
C = app.test_client()
W = Path(T.HOME) / "Съёмка 1"
W.mkdir()
FF = A.ffmpeg()


def ff(*a):
    subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-y", *a], check=True)


SPEECH = """
import sys, wave
import numpy as np
path, secs, seed, offset = sys.argv[1], float(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4])
rng = np.random.default_rng(seed); sr = 48000; n = int((secs + 5) * sr)
env = np.zeros(n, np.float32); t = 0
while t < n:
    L = int(rng.uniform(.08, .35) * sr)
    if rng.random() < .7:
        env[t:t + L] = rng.uniform(.3, 1) * np.hanning(min(L, n - t))
    t += L + (int(rng.uniform(0, .8) * sr) if rng.random() < .3 else 0)
x = np.convolve(rng.standard_normal(n).astype(np.float32) * env, np.ones(6) / 6, "same") * 0.5
s = int(offset * sr); x = x[s:s + int(secs * sr)]
w = wave.open(path, "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes()); w.close()
"""


def speech_wav(path: Path, secs: float, seed: int, offset: float = 0.0):
    """Speech-like noise bursts (same seed = same «voice»); numpy may live in another python on the Mac (GigaAM / Homebrew)."""
    subprocess.run([A.python_numpy(), "-c", SPEECH, str(path), str(secs), str(seed), str(offset)], check=True)


# camera: 12 s, tone 3 s / silence 2 s pattern (for the pause tools)
CAM = W / "A001.mp4"
ff("-f", "lavfi", "-i", "testsrc2=s=320x240:r=25:d=12", "-f", "lavfi", "-i", "aevalsrc='if(lt(mod(t\\,5)\\,3)\\,0.5*sin(2*PI*440*t)\\,0)':s=48000:d=12",
   "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(CAM))
CAM2 = W / "A002.mp4"
ff("-f", "lavfi", "-i", "testsrc=s=320x240:r=25:d=4", "-f", "lavfi", "-i", "sine=f=660:d=4", "-c:v", "libx264", "-preset", "ultrafast",
   "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(CAM2))
SNAP = {p: (p.stat().st_size, p.stat().st_mtime) for p in W.iterdir()}


def wait_task(tid, states=("done", "error", "cancelled"), t=120):
    end = time.time() + t
    while time.time() < end:
        d = C.get("/ve/api/tasks").get_json()["tasks"]
        x = next((y for y in d if y["id"] == tid), None)
        if x and x["state"] in states:
            return x
        time.sleep(0.15)
    raise AssertionError(f"task {tid} timeout: {x}")


def sources_untouched():
    for p, (sz, mt) in SNAP.items():
        assert p.exists() and p.stat().st_size == sz and p.stat().st_mtime == mt, f"source changed: {p}"


def test_rules():
    cases = {
        "синхронизируй": ["sync"],
        "нарежь видео": ["split_silence"],
        "прогнать через Topaz и после нарезать": ["topaz_video", "split_silence"],
        "прогони через топаз в 4К, потом нарежь на 3 части": ["topaz_video", "split_parts"],
        "вырежи с 1:20 до 3:45 и 10:00-12:30, склей": ["cut"],
        "убери паузы и выровняй громкость": ["remove_silence", "normalize_audio"],
        "сожми до 50 мб": ["compress"], "извлеки звук в mp3": ["extract_audio"],
        "сделай вертикальным 9:16 в 1080": ["convert"], "транскрибируй": ["transcribe"],
        "https://youtu.be/x скачай и нарежь по 60 сек": ["download", "split_parts"],
        "синхронизируй и открой в премьере": ["sync", "open_in_app"], "сделай прокси для монтажа": ["convert"], "склей все файлы и сделай xml": ["concat", "premiere_xml"],
    }
    for text, acts in cases.items():
        r = PL.rules_plan(text)
        assert [s["action"] for s in r["steps"]] == acts, (text, r["steps"])
        assert r["confidence"] == 1.0, (text, r["unknown"])
    r = PL.rules_plan("прогони через топаз в 4К, потом нарежь на 3 части")
    assert r["steps"][0]["params"]["res"] == "4K" and r["steps"][1]["params"]["n"] == 3
    up = {
        "апскейл до 4К и в 2 раза плавнее": {"res": "4K", "slowmo": "2"},
        "сделай апскейл, 60 кадров в секунду": {"res": "4K", "fps": 60.0},
        "увеличь в 2 раза через топаз, дорисовка 40": {"res": "x2", "details": 40},
        "замедли в 4 раза плавно, до 1080": {"res": "1080p", "slowmo": "4"},
        "апскейл 4к, сильная дорисовка, hevc": {"details": 70, "codec": "hevc"},
    }
    for text, want in up.items():
        r = PL.rules_plan(text)
        assert [s["action"] for s in r["steps"]] == ["topaz_video"], (text, r["steps"])
        p = r["steps"][0]["params"]
        assert all(p.get(k) == v for k, v in want.items()), (text, p)
        assert r["confidence"] == 1.0, (text, r["unknown"])
    from app import ve_actions as A_
    info = {"width": 1280, "height": 720, "fps": 25.0}
    pl = A_.topaz_plan(info, {"res": "4K"})
    assert (pl["w"], pl["h"], pl["scale"], pl["model"]) == (3840, 2160, 4, "prob-4"), pl
    vf, tag = A_.topaz_filter({"res": "4K", "slowmo": "2", "details": 40}, info)
    assert vf.startswith("tvai_fi=model=apo-8:slowmo=2") and "scale=4" in vf and "details=0.4" in vf and vf.endswith("scale=3840:2160:flags=lanczos"), vf
    vert = A_.topaz_plan({"width": 1080, "height": 1920, "fps": 30}, {"res": "4K"})
    assert (vert["w"], vert["h"], vert["scale"]) == (2160, 3840, 2), vert
    assert A_.topaz_plan({"width": 640, "height": 360}, {})["model"] == "iris-3"
    assert "fps=60" in A_.topaz_filter({"fps": 60}, info)[0]
    # a folder dragged in as '…/На авскейл' (quotes, spaces) is the input; «заобскейлить» is an upscale
    q = W / "На авскейл"
    q.mkdir(exist_ok=True)
    txt = f"'{q}' Вот здесь все видео нужно заобскейлить"
    assert VT.paths_in_text(txt) == [str(q)], VT.paths_in_text(txt)
    assert [s["action"] for s in PL.rules_plan(txt)["steps"]] == ["topaz_video"], PL.rules_plan(txt)
    assert VT.paths_in_text(f"{q} апскейл") == [str(q)]                       # unquoted with a space too
    assert Path(VT.default_out([str(q)], "апскейл")).parent == W              # results NEXT to the folder
    # «каждый файл отдельно»: own settings and «пропустить»
    pp = {"res": "4K", "each": True, "files": {"b.mp4": {"res": "x2", "slowmo": "2"}, "c.mp4": {"skip": True}}}
    assert A_.topaz_params_for(pp, "b.mp4")["res"] == "x2" and A_.topaz_params_for(pp, "a.mp4")["res"] == "4K"
    assert A_.topaz_params_for(pp, "c.mp4")["skip"] and not A_.topaz_params_for({**pp, "each": False}, "c.mp4").get("skip")
    r = PL.rules_plan("вырежи с 1:20 до 3:45 и 10:00-12:30, склей")
    assert r["steps"][0]["params"]["ranges"] == [["1:20", "3:45"], ["10:00", "12:30"]] and r["steps"][0]["params"]["join"]
    assert PL.rules_plan("перекрась небо в фиолетовый")["confidence"] == 0.0
    # routing: podcast + link stays the old pipeline; local inputs always go to a task
    assert not VT.wants_task("https://disk.yandex.ru/d/x подкаст Максима, гость Ельвич, нарежь", [])
    assert not VT.wants_task("https://disk.yandex.ru/d/x нарежь", [])
    assert VT.wants_task("https://youtu.be/x прогони через топаз", []) and VT.wants_task("нарежь", [str(W)])
    assert VT.wants_task(f"синхронизируй {W}", [])
    print("rules + routing ok")


def test_library_direct():
    out = Path(T.HOME) / "out_direct"
    ctx = A.Ctx(outdir=out, sources=[CAM, CAM2])
    parts = A.a_cut(ctx, [CAM], {"ranges": [["0:01", "0:03"], ["0:06", "0:08.5"]], "accurate": True})
    assert len(parts) == 2 and abs(A.probe(parts[1])["duration"] - 2.5) < 0.15, [A.probe(x) for x in parts]
    fast = A.a_cut(ctx, [CAM], {"ranges": [["2", "6"]], "accurate": False})
    assert fast[0].exists() and A.probe(fast[0])["duration"] > 3
    sp = A.a_split_parts(ctx, [CAM], {"n": 3})
    assert len(sp) == 3 and all(abs(A.probe(x)["duration"] - 4) < 0.2 for x in sp)
    sil, dur = A.detect_silence(ctx, CAM, -35, 0.7)
    assert len(sil) >= 2 and abs(sil[0][0] - 3) < 0.15, sil
    segs = A.a_split_silence(ctx, [CAM], {"min_len": 1.0})
    assert len(segs) == 3, segs
    ns = A.a_remove_silence(ctx, [CAM], {})
    assert 8.0 < A.probe(ns[0])["duration"] < 9.6, A.probe(ns[0])
    cc = A.a_concat(ctx, [CAM2, CAM], {})                       # same codecs -> stream copy, natural order A001, A002
    assert abs(A.probe(cc[0])["duration"] - 16) < 0.3
    v = A.a_convert(ctx, [CAM], {"format": "mp4", "aspect": "9:16", "height": 320})
    i = A.probe(v[0]); assert i["height"] == 320 and i["width"] < i["height"], i
    g = A.a_convert(ctx, [CAM2], {"format": "gif", "height": 120})
    assert g[0].suffix == ".gif" and g[0].stat().st_size > 1000
    c = A.a_compress(ctx, [CAM], {"target_mb": 0.3})
    assert c[0].stat().st_size < 0.3 * 1.06 * 1024 * 1024, c[0].stat().st_size
    a = A.a_extract_audio(ctx, [CAM], {"format": "mp3"}); assert A.probe(a[0])["audio"] and not A.probe(a[0])["video"]
    n = A.a_normalize_audio(ctx, [CAM2], {"lufs": -16}); assert n[0].exists()
    s = A.a_speed(ctx, [CAM2], {"factor": 2}); assert abs(A.probe(s[0])["duration"] - 2) < 0.2
    f = A.a_frames(ctx, [CAM], {"every": "5"}); assert len(f) == 3 and all(x.suffix == ".jpg" for x in f)
    x = A.a_premiere_xml(ctx, [CAM, CAM2], {"mode": "sequence", "name": "Тест"})
    import xml.dom.minidom
    dom = xml.dom.minidom.parse(str(x[0]))
    want = 2 + sum(min(2, A.probe(f)["channels"] or 2) for f in (CAM, CAM2))
    assert dom.getElementsByTagName("clipitem").length == want and "file://localhost" in x[0].read_text()
    st = A.a_premiere_xml(ctx, [CAM, CAM2], {"mode": "stack"})
    assert xml.dom.minidom.parse(str(st[0])).getElementsByTagName("track").length == want
    # names never collide, sources untouched
    again = A.a_extract_audio(ctx, [CAM], {"format": "mp3"}); assert again[0] != a[0] and "(2)" in again[0].name
    o = A.Ctx(outdir=W, sources=[CAM]).out("A001.mp4")          # even writing into the source folder never reuses a source name
    assert o != CAM and not o.exists()
    sources_untouched()
    print("library ok")


def test_sync_action():
    d = Path(T.HOME) / "Синк"
    d.mkdir()
    speech_wav(d / "zoom.wav", 70, 7, 0.0)
    speech_wav(d / "cam_audio.wav", 60, 7, 4.25)
    ff("-f", "lavfi", "-i", "testsrc2=s=320x240:r=25:d=60", "-i", str(d / "cam_audio.wav"), "-c:v", "libx264", "-preset", "ultrafast",
       "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(d / "CAM_A.mp4"))
    (d / "cam_audio.wav").unlink()
    r = C.post("/ve/api/submit", json={"text": "синхронизируй", "inputs": [str(d)]}).get_json()
    t = r["task"]
    assert [s["action"] for s in t["plan"]] == ["sync"] and t["brain"]["id"] == "rules" and t["inventory"]["count"] == 2, t
    assert C.post(f"/ve/api/task/{t['id']}/run", json={}).get_json()["ok"]
    x = wait_task(t["id"])
    assert x["state"] == "done", x
    xml = [p for p in x["results"] if p.endswith(".xml")]
    rep = json.loads(Path([p for p in x["results"] if p.endswith(".json")][0]).read_text())
    assert xml and Path(xml[0]).exists() and Path(x["out_dir"]).name.startswith("VG ") and Path(x["out_dir"]).parent == d.parent
    st = {Path(f["file"]).name: f["start_sec"] for f in rep["files"]}
    assert abs((st["CAM_A.mp4"] - st["zoom.wav"]) - 4.25) < 0.05, st
    print("sync ok", st)


def test_task_flow_and_edit():
    r = C.post("/ve/api/submit", json={"text": "вырежи с 0:01 до 0:09, убери паузы и сожми", "inputs": [str(W)]}).get_json()
    t = r["task"]
    assert [s["action"] for s in t["plan"]] == ["cut", "remove_silence", "compress"], t["plan"]
    assert t["state"] == "ready" and t["beside"] and t["out_dir"] == str(W)       # a few finished files: among the sources
    # edit: drop compress, change the cut, add frames
    plan = t["plan"][:2]
    plan[0]["params"]["ranges"] = [["0:00", "0:10"]]
    plan.append({"action": "frames", "params": {"every": "4"}})
    u = C.post(f"/ve/api/task/{t['id']}/update", json={"plan": plan}).get_json()
    assert [s["action"] for s in u["task"]["plan"]] == ["cut", "remove_silence", "frames"]
    assert not u["task"]["beside"] and u["task"]["out_dir"].startswith(str(W.parent) + "/VG ")      # dozens of frames: a folder
    assert C.post(f"/ve/api/task/{t['id']}/run", json={}).get_json()["ok"]
    x = wait_task(t["id"])
    assert x["state"] == "done", x
    assert [s["status"] for s in x["plan"]] == ["done"] * 3
    media = [p for p in x["results"] if p.endswith(".mp4")]
    jpgs = [p for p in x["results"] if p.endswith(".jpg")]
    assert len(media) == 2 and len(jpgs) >= 3, x["results"]               # 2 files without pauses + frames of both
    assert (Path(x["out_dir"]) / "VG задача.txt").exists()
    sources_untouched()
    # the task folder is never picked up as an input next time
    assert all(not p.parent.name.startswith("VG ") for p in A.expand_inputs([W]))
    print("task flow + edit ok")


def test_render_wait_and_cancel():
    r = C.post("/ve/api/submit", json={"text": "сожми", "inputs": [str(CAM)]}).get_json()
    tid = r["task"]["id"]
    RB["v"] = {"app": "Premiere Pro", "cpu": 300}
    j = C.post(f"/ve/api/task/{tid}/run", json={}).get_json()
    assert not j["ok"] and j["need"] == "render" and "Premiere" in j["error"]
    assert C.post(f"/ve/api/task/{tid}/run", json={"queue": True}).get_json()["ok"]      # «Подождать»
    x = wait_task(tid, ("waiting_render",), 10)
    assert "рендер" in x["msg"]
    C.post(f"/ve/api/task/{tid}/allow_render")                                         # «Всё равно запустить»
    x = wait_task(tid, ("done", "error"), 60)
    assert x["state"] == "done", x
    RB["v"] = None
    # cancel a running step
    r = C.post("/ve/api/submit", json={"text": "", "inputs": [str(CAM)], "mode": "task"}).get_json()
    tid = r["task"]["id"]
    C.post(f"/ve/api/task/{tid}/update", json={"plan": [{"action": "shell", "params": {"command": "sleep 20", "per_file": False}}]})
    assert C.post(f"/ve/api/task/{tid}/run", json={}).get_json()["ok"]
    time.sleep(0.6)
    C.post(f"/ve/api/task/{tid}/cancel")
    x = wait_task(tid, ("cancelled",), 10)
    assert x["plan"][0]["status"] == "todo"
    print("render wait + cancel ok")


def test_shell_guard():
    r = C.post("/ve/api/submit", json={"text": "", "inputs": [str(CAM)], "mode": "task"}).get_json()
    tid = r["task"]["id"]
    bad = [{"action": "shell", "params": {"command": "rm -rf {in}"}}]
    u = C.post(f"/ve/api/task/{tid}/update", json={"plan": bad}).get_json()["task"]
    assert u["plan"][0]["verdict"]["kind"] == "deny"
    j = C.post(f"/ve/api/task/{tid}/run", json={}).get_json(); assert not j["ok"] and "запрещён" in j["error"]
    for cmd in ("pkill -f 'Adobe Premiere Pro'", "killall Claude", "prlctl stop Windows", "sudo ffmpeg -i {in} x.mp4"):
        u = C.post(f"/ve/api/task/{tid}/update", json={"plan": [{"action": "shell", "params": {"command": cmd}}]}).get_json()["task"]
        assert u["plan"][0]["verdict"]["kind"] == "deny", (cmd, u["plan"][0]["verdict"])
    ok = [{"action": "shell", "params": {"command": "ffmpeg -hide_banner -loglevel error -i {in} -vf hflip -c:a copy {out}"}}]
    u = C.post(f"/ve/api/task/{tid}/update", json={"plan": ok}).get_json()["task"]
    assert u["plan"][0]["verdict"]["kind"] == "ok", u["plan"][0]["verdict"]
    assert C.post(f"/ve/api/task/{tid}/run", json={}).get_json()["ok"]
    x = wait_task(tid)
    assert x["state"] == "done" and len(x["results"]) == 1 and Path(x["results"][0]).exists(), x
    sources_untouched()
    print("shell guard ok")


def test_llm_brains():
    calls = []
    VT.ASKERS["codex"] = lambda p: (calls.append(p) or 'Вот план: {"steps":[{"action":"convert","params":{"format":"mov","codec":"prores_proxy"},'
                                    '"why":"прокси для монтажа"},{"action":"nope"}],"question":""}')
    ve.LLM_SNAP.update(codex=True, vm_state="stopped")
    r = C.post("/ve/api/submit", json={"text": "подготовь исходники под колор в резолве", "inputs": [str(W)]}).get_json()
    t = r["task"]
    if t["state"] == "planning":
        t = wait_task(t["id"], ("ready",), 10)
    assert t["brain"]["id"] == "codex" and [s["action"] for s in t["plan"]] == ["convert"], t
    assert "A001.mp4" in calls[0] and "convert" in calls[0] and "topaz_video" in calls[0] or "Topaz" not in calls[0]
    # the brain is unreachable -> rules plan with a hint, nothing crashes
    VT.ASKERS["codex"] = lambda p: (_ for _ in ()).throw(RuntimeError("offline"))
    r = C.post("/ve/api/submit", json={"text": "сожми и перекрась небо", "inputs": [str(CAM)]}).get_json()["task"]
    if r["state"] == "planning":
        r = wait_task(r["id"], ("ready",), 10)
    assert r["brain"]["id"] == "rules" and [s["action"] for s in r["plan"]] == ["compress"] and any("не понял" in n for n in r["notes"]), r
    ve.LLM_SNAP.update(codex=False)
    assert PL.parse_llm_plan("<think>x</think>{\"steps\":[],\"question\":\"Какие таймкоды?\"}")["question"] == "Какие таймкоды?"
    print("llm brains ok")


def test_router():
    """The local «распознаватель» (Qwen 4B) plans every VE prompt; podcasts by link go to the Claude Code pipeline."""
    from app import ve_route as R
    moved = []
    VT.PIPELINE = lambda text: (moved.append(text) or "jFAKE")
    R.ASK = lambda p: '{"route":"task","steps":[{"action":"topaz_video","params":{"res":"4K","slowmo":"2"}}],"question":""'   # a «}» lost
    try:
        r = C.post("/ve/api/submit", json={"text": "сделай красиво: в 2 раза плавнее и до 4К", "inputs": [str(CAM)]}).get_json()["task"]
        if r["state"] == "planning":
            r = wait_task(r["id"], ("ready",), 10)
        assert r["brain"]["id"] == "router" and [s["action"] for s in r["plan"]] == ["topaz_video"], r
        st = r["plan"][0]
        assert st["params"]["res"] == "4K" and str(st["params"]["slowmo"]) == "2", st
        if A.programs()["topaz_video"]["found"]:
            assert st["suggest"] and st["suggest"][0]["name"] == CAM.name and "плавнее 2x" in st["suggest"][0]["extra"], st
        # a podcast link -> the pipeline job, the task card disappears
        R.ASK = lambda p: '{"route":"podcast","steps":[]}'
        r = C.post("/ve/api/submit", json={"text": "https://disk.yandex.ru/d/abc подкаст Иван, выпуск 3"}).get_json()
        assert moved and "подкаст Иван" in moved[-1], (r, moved)
        assert all("подкаст Иван" not in (x.get("text") or "") for x in C.get("/ve/api/tasks").get_json()["tasks"])
        # «скачай» by link is NOT a podcast even if the model says so
        r = C.post("/ve/api/submit", json={"text": "https://www.instagram.com/reel/xyz скачай"}).get_json()["task"]
        if r["state"] == "planning":
            r = wait_task(r["id"], ("ready",), 10)
        assert len(moved) == 1 and [s["action"] for s in r["plan"]] == ["download"], r
        assert R.balance('{"a":[{"b":1}],"c":""') == '{"a":[{"b":1}],"c":""}'
        assert json.loads(R.balance('{"s":[{"x":{"y":1}],"q":""}'))["s"][0]["x"]["y"] == 1
    finally:
        R.ASK = None
        VT.PIPELINE = None
    print("router ok")


def test_catalog_and_restart():
    c = C.get("/ve/api/task/catalog").get_json()
    assert {x["id"] for x in c["catalog"]} >= {"cut", "split_parts", "split_silence", "convert", "compress", "extract_audio", "sync",
                                                  "concat", "topaz_video", "transcribe", "premiere_xml", "shell"}
    assert c["programs"]["ffmpeg"]["found"] and "rules" in c["brains"]
    # a VG restart mid-run -> error «Продолжить», done steps are kept and skipped
    r = C.post("/ve/api/submit", json={"text": "извлеки звук и выровняй громкость", "inputs": [str(CAM2)]}).get_json()["task"]
    assert C.post(f"/ve/api/task/{r['id']}/run", json={}).get_json()["ok"]
    x = wait_task(r["id"])
    t = VT.TASKS[r["id"]]
    t.d["plan"][1].update(status="running")
    t.d["state"] = "running"
    t.save()
    VT.TASKS.clear(); VT.load_all()
    t = VT.TASKS[r["id"]]
    assert t.d["state"] == "error" and "Продолжить" in t.d["error"] and t.d["plan"][0]["status"] == "done"
    assert C.post(f"/ve/api/task/{r['id']}/retry").get_json()["ok"]
    x = wait_task(r["id"])
    assert x["state"] == "done" and sum(1 for s in x["plan"] if s["status"] == "done") == 2
    C.post(f"/ve/api/task/{r['id']}/dismiss")
    assert all(y["id"] != r["id"] for y in C.get("/ve/api/tasks").get_json()["tasks"])
    print("catalog + restart ok")


def test_slim_card_words_autostart_delete():
    # «в папку для себя» -> the project, «первые 20 минут» -> download first_min
    assert VT.project_name("Скачай в папку для себя https://disk.yandex.ru/d/x") == "Для себя"
    assert VT.project_name("скачай в папку Клиент Иванов и синхронизируй") == "Клиент Иванов"
    assert VT.project_name("Только скачай и синхронизируй") == ""
    assert VT.first_minutes("скачай только первые 20 минут") == 20 and VT.first_minutes("первый час") == 60
    assert VT.first_minutes("первые полчаса") == 30 and VT.first_minutes("скачай всё") == 0
    t = VT.new_task("скачай только первые 20 минут в папку Для себя https://www.youtube.com/watch?v=x", [])
    VT.make_plan(t, "rules")
    assert t.d["project"] == "Для себя" and t.d["out_dir"].endswith("Для себя")
    assert next(s for s in t.d["plan"] if s["action"] == "download")["params"]["first_min"] == 20
    assert t.d["state"] == "ready"                       # tests: AUTO_START off
    # auto start: a plain plan runs by itself
    VT.AUTO_START = True
    try:
        r = C.post("/ve/api/submit", json={"text": "извлеки звук", "inputs": [str(CAM2)]}).get_json()["task"]
        x = wait_task(r["id"])
        assert x["state"] == "done", x
    finally:
        VT.AUTO_START = False
    # × «удалить с исходниками»: the folder the task made goes, the inputs stay
    out = Path(x["results"][0])
    assert out.exists() and out.parent == W and CAM2.exists()
    assert C.post(f"/ve/api/task/{r['id']}/delete", json={"files": True}).get_json()["ok"]
    assert not out.exists() and CAM2.exists() and CAM.exists()
    assert all(y["id"] != r["id"] for y in C.get("/ve/api/tasks").get_json()["tasks"])
    print("slim card ok")


def test_beside_the_source():
    """2026-12-25: the result lies next to its source, no folder, no leftovers; the next run on the folder skips it."""
    d1, d2 = W / "день 1", W / "день 2"
    d1.mkdir(); d2.mkdir()
    a, b = d1 / "Город Сити.mp4", d2 / "Парк.mp4"
    shutil.copy2(CAM, a); shutil.copy2(CAM2, b)

    def run(text, inputs):
        t = C.post("/ve/api/submit", json={"text": text, "inputs": [str(x) for x in inputs]}).get_json()["task"]
        assert t["beside"], t
        C.post(f"/ve/api/task/{t['id']}/run", json={})
        x = wait_task(t["id"])
        assert x["state"] == "done", x
        return x
    x = run("вырежи с 0:01 до 0:03 и сожми", [a, b])                 # two steps: only the last result stays
    assert sorted(Path(p).parent.name for p in x["results"]) == ["день 1", "день 2"], x["results"]
    assert len(list(d1.iterdir())) == 2 and len(list(d2.iterdir())) == 2, (list(d1.iterdir()), list(d2.iterdir()))
    assert all(Path(p).exists() for s in x["plan"] for p in s["outputs"]), x["plan"]
    x = run("извлеки звук в wav", [d1])                                 # a folder: its sources only, not our own «(сжато)»
    assert [Path(p).name for p in x["results"]] == ["Город Сити.wav"] and x["out_dir"] == str(d1), x["results"]
    x = run("извлеки звук в wav", [a])                                  # never overwrites
    assert [Path(p).name for p in x["results"]] == ["Город Сити (2).wav"]
    C.post(f"/ve/api/task/{x['id']}/delete", json={"files": True})
    assert a.exists() and (d1 / "Город Сити.wav").exists() and not (d1 / "Город Сити (2).wav").exists()
    # Topaz: «upscale_<name>», with a fake Topaz (plain ffmpeg)
    pr, flt = A.programs, A.topaz_filter
    A.programs = lambda: {**pr(), "topaz_video": {"found": True, "path": FF, "app": str(W), "label": "Topaz"}}
    A.topaz_filter = lambda p, info=None: ("scale=640:480", "Topaz")
    env, A.topaz_env = A.topaz_env, lambda pr: {}
    try:
        got = A.a_topaz_video(A.Ctx(outdir=Path(T.HOME) / "tz"), [a], {"res": "x2", "codec": "h264"})
        assert got[0].name == "upscale_Город Сити.mp4", got
        got = A.a_topaz_video(A.Ctx(outdir=Path(T.HOME) / "tz"), [a], {"res": "как есть", "slowmo": "2", "codec": "h264"})
        assert got[0].name == "slowmo_Город Сити.mp4", got
    finally:
        A.programs, A.topaz_filter, A.topaz_env = pr, flt, env
    # a folder chosen by hand or named in the text wins
    t = C.post("/ve/api/submit", json={"text": "извлеки звук", "inputs": [str(a)]}).get_json()["task"]
    u = C.post(f"/ve/api/task/{t['id']}/update", json={"out_dir": str(Path(T.HOME) / "мимо")}).get_json()["task"]
    assert not u["beside"] and u["out_dir"].endswith("мимо")
    C.post(f"/ve/api/task/{t['id']}/run", json={})
    x = wait_task(t["id"])
    assert Path(x["results"][0]).parts[-3] == "мимо", x["results"]
    shutil.rmtree(d1); shutil.rmtree(d2)
    print("beside ok")


if __name__ == "__main__":
    test_beside_the_source()
    test_rules()
    test_library_direct()
    test_task_flow_and_edit()
    test_render_wait_and_cancel()
    test_shell_guard()
    test_llm_brains()
    test_router()
    test_catalog_and_restart()
    test_sync_action()
    test_slim_card_words_autostart_delete()
    print("all ok")
