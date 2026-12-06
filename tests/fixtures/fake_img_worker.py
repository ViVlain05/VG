"""Stand-in for app/img_worker.py (same protocol, no MLX): writes a tiny PNG per job.
Behaviour per job from $HOME/fake_img.json: {"step_s": 0.01, "fail": false, "load_s": 0}."""
import json, os, signal, struct, sys, threading, time, zlib

argv = sys.argv[1:]
parent = int(argv[0])
low = "--low-memory" in argv
ups = "--upsampler" in argv
model = argv[argv.index("--model") + 1]
cfg = lambda: json.load(open(os.path.join(os.environ["HOME"], "fake_img.json"))) if os.path.exists(os.path.join(os.environ["HOME"], "fake_img.json")) else {}  # noqa: E731
out = sys.stdout
cancel = threading.Event()
signal.signal(signal.SIGUSR1, lambda *_: cancel.set())


def emit(**e):
    out.write(json.dumps(e) + "\n")
    out.flush()


def png(path, w=8, h=8):
    raw = b"".join(b"\0" + b"\x80\x40\x20" * w for _ in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)  # noqa: E731
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "wb").write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                           + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


time.sleep(cfg().get("load_s", 0))
if not os.path.isdir(model):
    emit(ev="fatal", error="no model")
    sys.exit(1)
emit(ev="ready", load_s=0.1, low_memory=low, upsampler=ups)
print("noise on stderr", file=sys.stderr)
for line in sys.stdin:
    job = json.loads(line)
    c = cfg()
    cancel.clear()
    t0 = time.time()
    try:
        if c.get("fail"):
            raise RuntimeError("boom")
        for i in range(1, job["steps"] + 1):
            time.sleep(c.get("step_s", 0.01))
            if cancel.is_set():
                raise KeyboardInterrupt
            emit(ev="step", id=job["id"], i=i, n=job["steps"], dt=c.get("step_s", 0.01), elapsed=round(time.time() - t0, 2))
        png(job["out"])
        emit(ev="done", id=job["id"], path=job["out"], record={"caption": job["prompt"], "width": job["width"], "height": job["height"],
                                                             "refs": len(job["refs"]), "upsample": job["upsample"],
                                                             "generate_s": round(time.time() - t0, 2), "peak_memory_gb": 1.0,
                                                             "low_memory": low, "boxes": job.get("boxes"),
                                                             "edit": job.get("edit"), "composited": bool((job.get("edit") or {}).get("composite"))})
    except KeyboardInterrupt:
        emit(ev="cancelled", id=job["id"])
    except Exception as e:  # noqa: BLE001
        emit(ev="error", id=job["id"], error=str(e))
