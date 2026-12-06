"""Fake VC worker for tests/test_vc.py: the real protocol, no models. process = ffmpeg copy of the source to WAV
(slowly, with progress and cancel); preview = two short WAVs; analyze = a fixed analysis."""
import json, os, subprocess, sys, threading, time

cancel = set()
lock = threading.Lock()
DELAY = float(os.environ.get("FAKE_VC_DELAY", "0.15"))


def emit(**e):
    with lock:
        sys.stdout.write(json.dumps(e) + "\n"); sys.stdout.flush()


def work(c):
    jid = c["id"]
    try:
        if c["cmd"] == "analyze":
            for k in range(3):
                time.sleep(DELAY); emit(id=jid, ev="progress", p=(k + 1) / 4)
            a = {"dur": 3.0, "noise_db": -60.0, "speech_db": -25.0, "snr_db": 35.0, "rt60": 0.3, "lra_db": 6.0, "sib_db": -12.0,
                 "low_db": -9.0, "clicks_min": 2.0, "breaths_min": 4.0, "bg_pct": 1.0, "peak_db": -3.0, "crest_db": 22.0,
                 "hum": {"f0": 50.0, "db": 14.0, "harm": [1, 2, 3]}, "chans": [{"speech_db": -25.0}], "wave": [0.1, 0.5, 0.3, 0.8],
                 "auto": {"noise": 0, "reverb": 0, "breaths": 0, "tech": 65, "level": 45, "peaks": 60, "deess": 30, "depth": 0, "clarity": 0, "density": 0,
                          "strength": 100, "lufs": -16.0},
                 "auto_podcast": {"noise": 45, "reverb": 25, "breaths": 30, "tech": 65, "level": 45, "peaks": 60, "deess": 30, "depth": 45, "clarity": 40, "density": 45,
                          "strength": 100, "lufs": -16.0},
                 "reasons": ["Запись уже чистая, нейросеть не включаю", "Без окраски голоса"],
                 "reasons_podcast": ["Шум -60 дБ → шумодав 45%", "Гул 50 Гц → режекция"]}
            nat, pod = a["auto"], a["auto_podcast"]
            a["autos"] = {}
            for st_, base in (("natural", nat), ("podcast", pod)):
                for en in ("dfn3", "inworld"):
                    for fo in (0, 1):
                        p = dict(base)
                        p["noise"] = (100 if en == "inworld" else 45) if fo else base["noise"]
                        a["autos"][f"{st_}:{en}:{fo}"] = {"p": p, "why": [f"{st_} {en} force={fo}"]}
            if c.get("cache"):
                os.makedirs(os.path.dirname(c["cache"]), exist_ok=True)
                open(c["cache"] + ".npz", "wb").write(b"x")
            emit(id=jid, ev="done", result=a)
        elif c["cmd"] == "process":
            steps = int(os.environ.get("FAKE_VC_STEPS", "6"))
            for k in range(steps):
                if jid in cancel:
                    emit(id=jid, ev="cancelled"); return
                time.sleep(DELAY); emit(id=jid, ev="progress", p=(k + 1) / (steps + 1))
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", c["path"], "-map", "0:a:0", "-c:a", "pcm_s24le", "-f", "wav", c["out"]], check=True)
            with open(os.environ.get("FAKE_VC_LOG", os.devnull), "a") as f:
                f.write(json.dumps({"params": c["params"]}) + "\n")
            emit(id=jid, ev="done", result={"frames": 1, "lufs_out": -16.0, "neural": ["dfn3"], "wall": 1.0})
        elif c["cmd"] == "preview":
            time.sleep(DELAY)
            if jid in cancel:
                emit(id=jid, ev="cancelled"); return
            for o in (c["out"], c["orig"]):
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(c["t0"]), "-t", str(c["dur"]), "-i", c["path"], "-map", "0:a:0",
                                "-c:a", "pcm_s16le", o], check=True)
            emit(id=jid, ev="done", result={"frames": 1})
        else:
            emit(id=jid, ev="done", result={})
    except Exception as e:  # noqa: BLE001
        emit(id=jid, ev="error", error=str(e))


emit(ev="ready")
for line in sys.stdin:
    c = json.loads(line)
    if c["cmd"] == "cancel":
        cancel.add(c["id"]); continue
    threading.Thread(target=work, args=(c,), daemon=True).start()
