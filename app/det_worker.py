"""VG IMG object detector (HIV-14 edit mode): Florence-2-base-ft (MLX bf16, ~0.55 GB on disk, ~1.8 GB MLX peak, 0.8 GB RSS) via mlx-vlm,
under ~/VG/.venv-img. Lazy: VG starts it only when an image is opened in the editor; it unloads after a few idle minutes.
Protocol: one JSON {"id", "path"} per stdin line -> {"ev": "result", "id", "objects": [{label, box: [x0,y0,x1,y1] 0-1}],
"w", "h", "dt"} | {"ev": "error"}; "ready" once loaded / "fatal". Exits when VG (the parent) is gone.
Usage: python det_worker.py <parent_pid> --model DIR"""
import argparse
import json
import os
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import img_edit_ops as ops  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("parent", type=int)
ap.add_argument("--model", required=True)
args = ap.parse_args()
_out = os.fdopen(os.dup(1), "w", encoding="utf-8")
os.dup2(2, 1)
sys.stdout = sys.stderr


def emit(**ev):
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
t0 = time.time()
try:
    import mlx.core as mx
    from PIL import Image, ImageOps
    from mlx_vlm import generate, load
    model, proc = load(args.model)
except Exception as e:  # noqa: BLE001
    emit(ev="fatal", error=f"{type(e).__name__}: {e}"[:400])
    sys.exit(1)
emit(ev="ready", load_s=round(time.time() - t0, 1))


def run(task: str, path: str) -> list:
    r = generate(model, proc, prompt=task, image=[path], max_tokens=700, temperature=0.0, verbose=False)
    return ops.parse_florence(getattr(r, "text", r))


for line in sys.stdin:
    try:
        job = json.loads(line)
    except ValueError:
        continue
    t = time.time()
    tmp = None
    try:
        raw = Image.open(job["path"])
        rotated = (raw.getexif() or {}).get(0x0112, 1) not in (1, None)
        im = ImageOps.exif_transpose(raw).convert("RGB")
        w, h = im.size
        if rotated or raw.format not in ("PNG", "JPEG"):     # what the model reads must match what the editor shows
            tmp = os.path.join(tempfile.gettempdir(), f"vg_det_{os.getpid()}.png")
            im.save(tmp)
        src = tmp or job["path"]
        objs = ops.merge_objects(run("<OD>", src), run("<DENSE_REGION_CAPTION>", src))
        emit(ev="result", id=job.get("id"), objects=objs, w=w, h=h, dt=round(time.time() - t, 2),
             peak_gb=round(mx.get_peak_memory() / 1e9, 2))
    except Exception as e:  # noqa: BLE001
        emit(ev="error", id=job.get("id"), error=f"{type(e).__name__}: {e}"[:400])
    finally:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass
        try:
            mx.clear_cache()
        except Exception:  # noqa: BLE001
            pass
