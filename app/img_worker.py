"""VG IMG worker: runs under ~/VG/.venv-img, holds FLUX 3 Image Klein (flux3-mlx) in memory and renders jobs.
Protocol: one JSON job per stdin line, JSON events on stdout ({"ev": ready|step|done|error|cancelled}).
SIGUSR1 cancels the running job (checked between denoising steps); the process exits when VG (the parent) is gone,
so a crashed VG never leaves ~11–14 GB of weights in memory.
Edits (HIV-14): a job may carry "boxes" (Klein box table) and "edit" {source, regions, composite, annotate}: the source
is ref_image_0, the output keeps its aspect, and with composite the result is pasted back only inside the feathered
region union (img_edit_ops.composite), so unmarked areas stay identical to the original.
Usage: python img_worker.py <parent_pid> --model DIR [--upsampler DIR] [--low-memory]"""
import argparse
import json
import os
import signal
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import img_edit_ops as ops  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("parent", type=int)
ap.add_argument("--model", required=True)
ap.add_argument("--upsampler")
ap.add_argument("--low-memory", action="store_true")
args = ap.parse_args()
_out = os.fdopen(os.dup(1), "w", encoding="utf-8")   # the protocol channel; any print()/native output -> stderr
os.dup2(2, 1)
sys.stdout = sys.stderr
_lock = threading.Lock()


def emit(**ev):
    with _lock:
        _out.write(json.dumps(ev, ensure_ascii=False) + "\n")
        _out.flush()


def watch_parent():
    while True:
        try:
            os.kill(args.parent, 0)
        except OSError:
            os._exit(0)
        if os.getppid() == 1:
            os._exit(0)
        time.sleep(2)


threading.Thread(target=watch_parent, daemon=True).start()
cancel = threading.Event()
signal.signal(signal.SIGUSR1, lambda *_: cancel.set())


class Cancelled(Exception):
    pass


t0 = time.time()
try:
    import mlx.core as mx
    from PIL import Image, ImageOps
    from flux3_mlx import Flux3Klein
    pipe = Flux3Klein.from_pretrained(args.model, upsampler=args.upsampler or None, low_memory=args.low_memory)
except Exception as e:  # noqa: BLE001
    emit(ev="fatal", error=f"{type(e).__name__}: {e}")
    sys.exit(1)
emit(ev="ready", load_s=round(time.time() - t0, 1), low_memory=args.low_memory, upsampler=bool(args.upsampler))

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        job = json.loads(line)
    except ValueError:
        continue
    jid = job.get("id")
    cancel.clear()
    started = time.time()
    last = [started]

    def progress(i, n):
        if cancel.is_set():
            raise Cancelled()
        now = time.time()
        emit(ev="step", id=jid, i=i, n=n, dt=round(now - last[0], 2), elapsed=round(now - started, 1))
        last[0] = now
        if cancel.is_set():
            raise Cancelled()
    try:
        mx.reset_peak_memory()
        edit = job.get("edit") or None
        w, h = job.get("width"), job.get("height")
        refs = [Image.open(p) for p in job.get("refs") or []]
        src = None
        if edit:
            src = ImageOps.exif_transpose(Image.open(edit["source"])).convert("RGB")
            if not w or not h:
                w, h = ops.edit_size(*src.size)
            refs = [src] + refs[1:]                   # refs[0] is the source file itself
            if edit.get("annotate"):
                refs.append(ops.annotate(src, edit.get("regions") or []))
        image, record = pipe(job["prompt"], refs or None, job.get("boxes") or None, w, h, job.get("steps"),
                             None, job.get("seed"), upsample=bool(job.get("upsample")) and bool(args.upsampler),
                             callback=progress)
        if edit and edit.get("composite") and edit.get("regions"):
            image = ops.composite(image, src, edit["regions"])
            record["composited"] = True
        out = job["out"]
        os.makedirs(os.path.dirname(out), exist_ok=True)
        image.save(out)
        record.update(generate_s=round(time.time() - started, 1), peak_memory_gb=round(mx.get_peak_memory() / 1e9, 2),
                      low_memory=args.low_memory)
        emit(ev="done", id=jid, path=out, record=record)
    except Cancelled:
        emit(ev="cancelled", id=jid)
    except Exception as e:  # noqa: BLE001
        emit(ev="error", id=jid, error=f"{type(e).__name__}: {e}"[:400])
    finally:
        try:
            mx.clear_cache()
        except Exception:  # noqa: BLE001
            pass
