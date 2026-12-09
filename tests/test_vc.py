"""VC (Voice Cleaner): queue, presets, render wait, stop / resume, memory policy, preview, outputs next to the sources
(never overwriting them), video with the new sound — against a fake worker; plus an end-to-end run with the REAL worker
(DeepFilterNet3 + DSP) when the VC venv exists (VG_VC_PY or ~/VG/.venv-vc).  Never touches the VM, Premiere or models
of other modes.   Run:  python tests/test_vc.py"""
import hashlib, json, os, re, shutil, subprocess, sys, tempfile, time, wave
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="vgvc")
os.environ["HOME"] = HOME
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
REAL_PY = os.environ.get("VG_VC_PY") or str(ROOT / ".venv-vc" / "bin" / "python")
from flask import Flask  # noqa: E402
from app import cline_llm, img, local_llm, vc  # noqa: E402

FAKE = ROOT / "tests" / "fixtures" / "fake_vc_worker.py"
vc.VENV_PY, vc.WORKER = Path(sys.executable), FAKE
vc.MEMORY = lambda: {"avail_gb": 20.0}
vc.RENDER_BUSY = lambda: None
vc.WAIT_POLL = 0.2
img.VENV_PY = Path("/nonexistent")
LOG = Path(HOME) / "fake_vc.log"
os.environ["FAKE_VC_LOG"] = str(LOG)
app = Flask(__name__)
app.register_blueprint(vc.bp, url_prefix="/vc")
C = app.test_client()
SRC = Path(HOME) / "Podcasts"
SRC.mkdir()
FF = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"


def ff(*a):
    subprocess.run([FF, "-v", "error", "-y", *a], check=True)


def md5(p):
    return hashlib.md5(Path(p).read_bytes()).hexdigest()


def st():
    return C.get("/vc/api/state").get_json()


def wait(cond, t=20, msg="timeout"):
    t0 = time.time()
    while time.time() - t0 < t:
        s = st()
        if cond(s):
            return s
        time.sleep(0.1)
    raise AssertionError(msg + ": " + json.dumps(st(), ensure_ascii=False)[:1500])


ff("-f", "lavfi", "-i", "sine=f=220:d=3", "-ar", "48000", str(SRC / "ep1.wav"))
ff("-f", "lavfi", "-i", "sine=f=330:d=3", "-ar", "44100", "-ac", "2", str(SRC / "ep2.mp3"))
ff("-f", "lavfi", "-i", "testsrc=s=160x90:d=3:r=25", "-f", "lavfi", "-i", "sine=f=440:d=3", "-shortest", "-c:v", "libx264",
   "-pix_fmt", "yuv420p", "-c:a", "aac", str(SRC / "cam.mp4"))
(SRC / "notes.txt").write_text("x")
SUMS = {p.name: md5(p) for p in SRC.iterdir()}


def test_add_and_analyze():
    r = C.post("/vc/api/add", json={"paths": [str(SRC)]}).get_json()
    assert r["ok"] and len(r["added"]) == 3, r                       # folder -> 3 media files, notes.txt ignored
    s = wait(lambda s: all(i["status"] == "ready" for i in s["items"]), msg="analysis")
    names = sorted(i["name"] for i in s["items"])
    assert names == ["cam.mp4", "ep1.wav", "ep2.mp3"], names
    cam = next(i for i in s["items"] if i["name"] == "cam.mp4")
    assert cam["video"] and cam["kind"] == "video"
    ep2 = next(i for i in s["items"] if i["name"] == "ep2.mp3")
    assert ep2["sr"] == 44100 and ep2["ch"] == 2 and abs(ep2["dur"] - 3.0) < 0.2
    assert cam["analysis"]["auto"]["tech"] == 65 and cam["analysis"]["reasons"]
    assert "wave" not in cam["analysis"]                                 # state stays light; the wave has its own route
    w = C.get(f"/vc/api/item/{cam['id']}/wave").get_json()
    assert w["wave"] == [0.1, 0.5, 0.3, 0.8]
    r = C.post("/vc/api/add", json={"paths": [str(SRC / "ep1.wav")]}).get_json()
    assert r["skipped"] == ["ep1.wav"] and not r["added"]             # already queued


def test_settings():
    s = C.post("/vc/api/settings", json={"preset": "custom", "custom": {"noise": 150, "deess": -5, "bogus": 3}, "lufs": -14}).get_json()["settings"]
    assert s["preset"] == "custom" and s["custom"]["noise"] == 100 and s["custom"]["deess"] == 0 and "bogus" not in s["custom"]
    assert s["lufs"] == -14.0
    s = C.post("/vc/api/settings", json={"preset": "podcast", "lufs": -16}).get_json()["settings"]
    assert s["preset"] == "podcast"
    it = st()["items"][0]
    p = vc.params_for(vc._item(it["id"]))
    assert p["noise"] == 45 and p["lufs"] == -16.0 and p["strength"] == 100   # podcast = the file's own auto values


def test_engine_choice():
    """Model choice: DeepFilterNet3 (default) / Inworld; picking Inworld forces it on clean files; params carry the engine."""
    s = C.post("/vc/api/settings", json={"preset": "natural"}).get_json()["settings"]
    assert s["engine"] == "dfn3" and s["force"] is False
    it = vc._item(st()["items"][0]["id"])
    p = vc.params_for(it, s)
    assert p["engine"] == "dfn3" and p["noise"] == 0                                   # natural on a clean file: no network
    s = C.post("/vc/api/settings", json={"engine": "inworld"}).get_json()["settings"]
    assert s["engine"] == "inworld" and s["force"] is True                              # explicit pick = force
    p = vc.params_for(it, s)
    assert p["engine"] == "inworld" and p["noise"] == 100 and p["depth"] == 0
    s = C.post("/vc/api/settings", json={"force": False}).get_json()["settings"]
    assert vc.params_for(it, s)["noise"] == 0                                           # auto-skip back on
    s = C.post("/vc/api/settings", json={"engine": "bogus"}).get_json()["settings"]
    assert s["engine"] == "inworld"
    s = C.post("/vc/api/settings", json={"preset": "custom", "custom": {"noise": 70}, "engine": "dfn3", "force": False}).get_json()["settings"]
    p = vc.params_for(it, s)
    assert p["engine"] == "dfn3" and p["noise"] == 70
    s = C.post("/vc/api/settings", json={"preset": "podcast", "engine": "inworld", "force": True}).get_json()["settings"]
    p = vc.params_for(it, s)
    assert p["engine"] == "inworld" and p["clarity"] == 40 and p["noise"] == 100         # podcast colouring + Inworld
    e = st()["engines"]
    assert set(e) == {"dfn3", "inworld"} and "name" in e["inworld"]
    C.post("/vc/api/settings", json={"preset": "podcast", "engine": "dfn3", "force": False})


def test_inworld_not_installed():
    """Choosing Inworld without the package / weights is refused in Russian with the fix, before anything runs."""
    was = vc._iso_installed
    vc._iso_installed = lambda: False
    try:
        C.post("/vc/api/settings", json={"preset": "natural", "engine": "inworld", "force": True})
        it = st()["items"][0]
        r = C.post("/vc/api/preview", json={"id": it["id"], "t": 1.0}).get_json()
        assert r.get("ok") is False and "install_vc.sh" in r.get("error", ""), r
        assert st()["engines"]["inworld"]["ok"] is False
        # an engine that is off (clean file, no force) needs no model
        C.post("/vc/api/settings", json={"engine": "inworld", "force": False})
        r = C.post("/vc/api/preview", json={"id": it["id"], "t": 1.0}).get_json()
        assert r.get("ok") is not False, r
    finally:
        vc._iso_installed = was
        C.post("/vc/api/settings", json={"preset": "podcast", "engine": "dfn3", "force": False})
        s = wait(lambda s: True)


def test_render_wait_then_run():
    busy = {"v": {"app": "Premiere Pro", "cpu": 300}}
    vc.RENDER_BUSY = lambda: busy["v"]
    r = C.post("/vc/api/run", json={}).get_json()
    assert r.get("need") == "render" and "Premiere Pro" in r["error"], r
    r = C.post("/vc/api/run", json={"wait": True}).get_json()
    assert r["running"]
    s = wait(lambda s: s["wait"] == "Premiere Pro", msg="render wait")
    assert all(i["status"] == "queued" for i in s["items"])
    busy["v"] = None
    s = wait(lambda s: not s["running"], t=40, msg="run")
    vc.RENDER_BUSY = lambda: None
    assert all(i["status"] == "done" for i in s["items"]), [(i["name"], i["status"], i.get("error")) for i in s["items"]]
    assert s["overall"]["pct"] == 1.0 and s["overall"]["n_done"] == 3
    out_dir = SRC / ("VG VC " + time.strftime("%Y-%m-%d"))
    outs = sorted(p.name for p in out_dir.iterdir())
    assert outs == ["cam_clean.mp4", "cam_clean.wav", "ep1_clean.wav", "ep2_clean.wav"], outs
    assert not list(out_dir.glob(".*part"))
    # the sources are untouched
    assert {p.name: md5(p) for p in SRC.iterdir() if p.is_file()} == SUMS
    # video: picture copied, sound replaced
    pr = json.loads(subprocess.run([FF.replace("ffmpeg", "ffprobe"), "-v", "error", "-show_streams", "-of", "json", str(out_dir / "cam_clean.mp4")],
                                   capture_output=True, text=True).stdout)
    kinds = sorted(x["codec_type"] for x in pr["streams"])
    assert kinds == ["audio", "video"] and any(x["codec_name"] == "h264" for x in pr["streams"])
    # the params sent were the per-file auto values (podcast preset)
    sent = [json.loads(ln)["params"] for ln in LOG.read_text().splitlines()]
    assert all(p["noise"] == 45 and p["lufs"] == -16.0 for p in sent), sent
    for i in s["items"]:
        assert i["elapsed"] is not None and i["out"].endswith("_clean.wav")


def test_rerun_never_overwrites():
    ids = [i["id"] for i in st()["items"] if i["name"] == "ep1.wav"]
    C.post("/vc/api/add", json={"paths": [str(SRC / "ep1.wav")]})       # done items may be added again
    s = wait(lambda s: sum(1 for i in s["items"] if i["name"] == "ep1.wav" and i["status"] == "ready") == 1)
    C.post("/vc/api/settings", json={"preset": "custom", "custom": {"noise": 80}})
    r = C.post("/vc/api/run", json={}).get_json()
    assert r["running"], r
    s = wait(lambda s: not s["running"], t=30)
    out_dir = SRC / ("VG VC " + time.strftime("%Y-%m-%d"))
    assert (out_dir / "ep1_clean (2).wav").exists()
    assert json.loads(LOG.read_text().splitlines()[-1])["params"]["noise"] == 80     # custom sliders used
    C.post("/vc/api/settings", json={"preset": "podcast"})
    assert {p.name: md5(p) for p in SRC.iterdir() if p.is_file()} == SUMS
    assert ids


def test_stop_and_resume():
    os.environ["FAKE_VC_STEPS"] = "40"
    vc.stop_worker()                                                     # the env applies to a fresh worker
    C.post("/vc/api/clear", json={"done_only": True})
    assert st()["items"] == []
    C.post("/vc/api/add", json={"paths": [str(SRC / "ep1.wav"), str(SRC / "ep2.mp3")]})
    wait(lambda s: all(i["status"] == "ready" for i in s["items"]))
    C.post("/vc/api/run", json={})
    wait(lambda s: any(i["status"] == "running" and i["progress"] > 0.05 for i in s["items"]), msg="running")
    s = st()
    cur = next(i for i in s["items"] if i["status"] == "running")
    assert cur["eta"] is not None and s["overall"]["pct"] > 0
    C.post("/vc/api/stop", json={})
    s = wait(lambda s: not s["running"], msg="stop")
    assert s["resumable"], s
    sts = sorted(i["status"] for i in s["items"])
    assert sts == ["queued", "stopped"], sts
    os.environ["FAKE_VC_STEPS"] = "4"
    vc.stop_worker()
    C.post("/vc/api/run", json={})                                       # «Продолжить»
    s = wait(lambda s: not s["running"] and all(i["status"] == "done" for i in s["items"]), t=40, msg="resume")
    assert not s["resumable"]


def test_memory_policy():
    C.post("/vc/api/add", json={"paths": [str(SRC / "ep1.wav")]})
    wait(lambda s: any(i["status"] == "ready" for i in s["items"]))
    vc.MEMORY = lambda: {"avail_gb": 2.0}
    vc._w["models"] = False
    orig_run, orig_gen = cline_llm.running, img.generating
    cline_llm.running = lambda: {"pid": 1}
    r = C.post("/vc/api/run", json={}).get_json()
    s = wait(lambda s: not s["running"])
    assert "Cline" in (s["error"] or ""), s["error"]
    cline_llm.running = lambda: None
    img.generating = lambda: True
    C.post("/vc/api/run", json={})
    s = wait(lambda s: not s["running"])
    assert "IMG" in (s["error"] or ""), s["error"]
    img.generating = orig_gen
    stopped = []
    orig_stop, orig_istop = local_llm.stop, img.stop
    local_llm.stop, img.stop = (lambda: stopped.append("lai")), (lambda: stopped.append("img"))

    class P:
        def poll(self): return None
    local_llm._srv.update(proc=P(), users=0)
    C.post("/vc/api/run", json={})
    s = wait(lambda s: not s["running"], t=30)
    assert "img" in stopped and "lai" in stopped, stopped                 # idle FLUX / Local AI make room
    assert any(i["status"] == "done" for i in s["items"])
    local_llm._srv.update(proc=None)
    local_llm.stop, img.stop, cline_llm.running = orig_stop, orig_istop, orig_run
    vc.MEMORY = lambda: {"avail_gb": 20.0}
    assert r is not None


def test_preview():
    it = next(i for i in st()["items"] if i["status"] in ("done", "ready"))
    r = C.post("/vc/api/preview", json={"id": it["id"], "t": 1.0, "params": {"noise": 90}}).get_json()
    assert r["ok"] and r["t0"] == 0.0 and r["dur"] <= 25, r
    t0 = time.time()
    while True:
        p = C.get(f"/vc/api/preview/{r['job']}").get_json()
        if p["state"] != "running" or time.time() - t0 > 15:
            break
        time.sleep(0.1)
    assert p["state"] == "done", p
    assert p["params"]["noise"] == 90.0
    for u in (p["proc"], p["orig"]):
        resp = C.get(u)
        assert resp.status_code == 200 and resp.data[:4] == b"RIFF"
        resp.close()
    r2 = C.post("/vc/api/preview", json={"id": it["id"], "t": 1.0, "params": {"noise": 90}}).get_json()
    assert r2["state"] == "done" and r2["job"].startswith("c")              # same section + settings -> cached
    resp = C.get(f"/vc/src/{it['id']}")
    assert resp.status_code == 200
    resp.close()
    bad = C.post("/vc/api/preview", json={"id": "nope", "t": 0}).get_json()
    assert not bad["ok"]


def test_history_and_release():
    h = vc.history_items()
    assert h and all(e["out"].endswith(".wav") for e in h)
    vc._ensure_worker()
    assert vc._w["proc"] is not None
    vc.release_for_heavy("FLUX")                                         # idle -> the worker goes
    assert vc._w["proc"] is None
    vc.history_remove(h[0]["id"])
    assert len(vc.history_items()) == len(h) - 1


def test_wiring():
    srv = (ROOT / "app" / "server.py").read_text()
    assert "vc=vc.busy()" in srv and "vc.shutdown()" in srv and 'url_prefix="/vc"' in srv
    js = (ROOT / "app" / "static" / "app.js").read_text()
    assert '"vc"' in js and 'TOOLS = ["vd", "ve", "tr", "vc", "gm", "vs"]' in js
    assert "vc.release_for_heavy" in (ROOT / "app" / "local_llm.py").read_text()
    assert "vc.release_for_heavy" in (ROOT / "app" / "img.py").read_text()
    html = (ROOT / "app" / "static" / "index.html").read_text()
    assert 'id="view-vc"' in html and "/static/vc.js" in html


def test_real_worker():
    """REAL engine end to end (skipped without the VC venv): exact length, loudness, the source untouched."""
    if not Path(REAL_PY).exists():
        print("  (skip: no VC venv at", REAL_PY + ")")
        return
    fx = ROOT / "tests" / "fixtures" / "vc_noisy.mp3"
    vc.stop_worker()
    vc.VENV_PY, vc.WORKER = Path(REAL_PY), ROOT / "app" / "vc_worker.py"
    vc.MODELS = Path(os.environ.get("VC_MODEL_DIR") or (Path(os.path.expanduser("~")) / "x"))
    if os.environ.get("VG_VC_MODELS"):
        vc.MODELS = Path(os.environ["VG_VC_MODELS"])
    src = Path(HOME) / "Real"
    src.mkdir()
    shutil.copy(fx, src / "talk.mp3")
    s0 = md5(src / "talk.mp3")
    C.post("/vc/api/clear", json={"done_only": False})
    C.post("/vc/api/settings", json={"preset": "podcast", "lufs": -16})
    C.post("/vc/api/add", json={"paths": [str(src / "talk.mp3")]})
    s = wait(lambda s: all(i["status"] in ("ready", "error") for i in s["items"]) and s["items"], t=120, msg="real analysis")
    it = s["items"][0]
    assert it["status"] == "ready", it
    a = it["analysis"]
    assert a["snr_db"] < 40 and a["reasons"] and 0 <= a["auto"]["noise"] <= 100
    t0 = time.time()
    C.post("/vc/api/run", json={})
    s = wait(lambda s: not s["running"], t=600, msg="real run")
    it = s["items"][0]
    assert it["status"] == "done", it
    out = Path(it["out"])
    with wave.open(str(out)) as w:
        frames, sr = w.getnframes(), w.getframerate()
    dec = subprocess.run([FF, "-v", "error", "-i", str(src / "talk.mp3"), "-f", "s16le", "-ac", "1", "-"], capture_output=True).stdout
    assert sr == it["sr"] and frames == len(dec) // 2, (frames, len(dec) // 2)          # sample-exact
    e = subprocess.run([FF, "-hide_banner", "-i", str(out), "-af", "ebur128", "-f", "null", "-"], capture_output=True, text=True).stderr
    lufs = float(re.findall(r"I:\s+(-?[\d.]+) LUFS", e)[-1])
    assert abs(lufs - -16.0) < 1.0, lufs
    assert md5(src / "talk.mp3") == s0
    print(f"  real: {it['dur']:.1f} s in {time.time() - t0:.1f} s, {lufs} LUFS, neural={it['result'].get('neural')}")
    vc.stop_worker()


def _engine_py(code: str, env: dict | None = None, t: int = 900) -> str:
    e = dict(os.environ, **(env or {}))
    e["PYTHONPATH"] = str(ROOT / "app")
    r = subprocess.run([REAL_PY, "-W", "ignore", "-c", code], capture_output=True, text=True, env=e, timeout=t)
    assert r.returncode == 0, r.stderr[-1500:]
    return r.stdout


def test_engine_auto_logic():
    """auto_params: DFN3 / Inworld skip clean files, force overrides, noisy files get both; Inworld halves the DSP dereverb."""
    if not Path(REAL_PY).exists():
        print("  (skip: no VC venv)")
        return
    out = _engine_py("""
import json, vc_engine as E
base = dict(noise_db=-60, speech_db=-22, rt60=0.5, lra_db=6, sib_db=-10, low_db=-8, pres_db=-16, f0_hz=130, clicks_min=3, breaths_min=2,
            bg_pct=1, peak_db=-2, crest_db=20, hum={"f0": None, "db": 0, "harm": []}, bandwidth_hz=16000)
r = {}
for snr in (45, 38, 30, 20, 8):
    a = dict(base, snr_db=snr)
    for en in E.ENGINES:
        for fo in (False, True):
            p, why = E.auto_params(a, "natural", en, fo)
            r[f"{snr}:{en}:{int(fo)}"] = [p["noise"], p["reverb"], p["depth"], why[0]]
pp, _ = E.auto_params(dict(base, snr_db=45), "podcast", "dfn3"); pi, _ = E.auto_params(dict(base, snr_db=45), "podcast", "inworld")
r["rev"] = [pp["reverb"], pi["reverb"]]
print(json.dumps(r))""")
    import json as _j
    r = _j.loads(out)
    assert r["45:dfn3:0"][0] == 0 and r["45:inworld:0"][0] == 0 and r["38:inworld:0"][0] == 0     # clean: neither runs
    assert r["30:dfn3:0"][0] > 0 and r["30:inworld:0"][0] > 0                                       # moderate: both help
    assert r["45:inworld:1"][0] == 100 and "принудительно" in r["45:inworld:1"][3]                   # forced Inworld on a clean file
    assert 0 < r["45:dfn3:1"][0] < 60 and "принудительно" in r["45:dfn3:1"][3]                      # forced DFN3 stays mild
    assert r["8:dfn3:0"][0] >= 85 and r["8:inworld:0"][0] == 100                                    # very noisy: strong
    assert all(v[2] == 0 for k, v in r.items() if k != "rev")                                       # natural: no radio EQ
    assert r["rev"][1] == round(r["rev"][0] * 0.5)


def test_engine_inworld_exact_length():
    """Inworld path (fake model, so it runs everywhere): sample-exact output, strength as dry/wet, engine + neural names reported."""
    if not Path(REAL_PY).exists():
        print("  (skip: no VC venv)")
        return
    fx = ROOT / "tests" / "fixtures" / "vc_noisy.mp3"
    out = _engine_py(f"""
import json, os, vc_engine as E, soundfile as sf
a = E.analyze({str(fx)!r})
res = {{}}
for en, noise in (("inworld", 100), ("inworld", 30), ("dfn3", 60)):
    p, _ = E.auto_params(a, "natural", en, True); p["engine"] = en; p["noise"] = noise
    o = os.path.join({HOME!r}, f"o_{{en}}_{{noise}}.wav")
    r = E.process({str(fx)!r}, o, p, a)
    res[f"{{en}}{{noise}}"] = [sf.info(o).frames, r["frames"], r["neural"], r["engine"], r["lufs_out"]]
print(json.dumps(res))""", {"VC_ISO_FAKE": "1", "VC_MODEL_DIR": os.environ.get("VG_VC_MODELS", "") or os.environ.get("VC_MODEL_DIR", "")})
    import json as _j
    r = _j.loads(out)
    n = r["inworld100"][1]
    assert all(v[0] == n for v in r.values()), r                                                    # same length for every engine / strength
    assert r["inworld100"][2][0] == "inworld" and r["inworld100"][3] == "inworld"
    assert r["dfn3" + "60"][2][0] == "dfn3" and r["dfn3" + "60"][3] == "dfn3"
    assert all(abs(v[4] - -16.0) < 1.0 for v in r.values()), r


def test_real_inworld():
    """The REAL Inworld Voice Isolator (offline 64M) on the test clip: needs the package and the weights; exact length, loudness,
    and the signal is kept, not muted (the synthetic fixture is very noisy, so only a weak correlation with the source is expected). Skipped without them."""
    if not Path(REAL_PY).exists():
        print("  (skip: no VC venv)")
        return
    md = os.environ.get("VG_VC_MODELS") or os.environ.get("VC_MODEL_DIR") or ""
    if not (md and (Path(md) / "voice-isolator-v1" / "voice-isolator-v1.safetensors").is_file()):
        print("  (skip: no Inworld weights in VG_VC_MODELS)")
        return
    fx = ROOT / "tests" / "fixtures" / "vc_noisy.mp3"
    out = _engine_py(f"""
import json, time, numpy as np, vc_engine as E, soundfile as sf
a = E.analyze({str(fx)!r})
p, _ = E.auto_params(a, "natural", "inworld", True); p["engine"] = "inworld"
o = {os.path.join(HOME, "real_inworld.wav")!r}
t = time.time(); r = E.process({str(fx)!r}, o, p, a); dt = time.time() - t
y, sr = sf.read(o, dtype="float32")
import subprocess
x = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", {str(fx)!r}, "-f", "f32le", "-ac", "1", "-ar", str(sr), "-"], capture_output=True).stdout, dtype="<f4")
n = min(len(x), len(y)); c = float(np.corrcoef(x[:n], y[:n])[0, 1])
print(json.dumps([len(y), len(x), r["neural"], r["lufs_out"], r["device"], round(dt, 1), round(c, 3)]))""", {"VC_MODEL_DIR": md})
    import json as _j
    n_out, n_in, neural, lufs, dev, dt, c = _j.loads(out)
    assert n_out == n_in and neural[0] == "inworld" and abs(lufs - -16.0) < 1.0 and c > 0.1, (n_out, n_in, neural, lufs, c)
    print(f"  real Inworld: {n_in / 48000:.1f} s in {dt} s on {dev}, corr {c}")


if __name__ == "__main__":
    t = [(n, f) for n, f in list(globals().items()) if n.startswith("test_")]
    ok = 0
    try:
        for n, f in t:
            f()
            print("ok", n)
            ok += 1
    finally:
        vc.shutdown()
        shutil.rmtree(HOME, ignore_errors=True)
    print(f"{ok}/{len(t)} passed")
