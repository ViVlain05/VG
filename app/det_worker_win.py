"""VG IMG object detector for Windows (HIV-14 edit mode): Florence-2-base-ft through plain transformers (native Florence2
support since 4.56, no trust_remote_code) — florence-community/Florence-2-base-ft (0.23 B params, ~0.47 GB on disk).
NVIDIA: CUDA fp16 in the FLUX venv (torch cu128 + transformers 5.26). AMD / Intel: CPU fp32 in .venv-img (CPU torch).
Same protocol and output as det_worker.py (the Mac's MLX one): one JSON {"id", "path"} per stdin line ->
{"ev": "result", "id", "objects": [{label, box: [x0,y0,x1,y1] 0-1}], "w", "h", "dt"} | {"ev": "error"};
"ready" once loaded / "fatal". Exits when VG (the parent) is gone.
Usage: python det_worker_win.py <parent_pid> --model DIR [--device auto|cuda|cpu]"""
import argparse
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import img_edit_ops as ops  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("parent", type=int)
ap.add_argument("--model", required=True)
ap.add_argument("--device", default="auto")
args = ap.parse_args()
sys.stdin.reconfigure(encoding="utf-8")              # VG writes UTF-8 (Cyrillic paths); Windows pipes default to the ANSI page
_out = os.fdopen(os.dup(1), "w", encoding="utf-8")   # the protocol channel; any print()/native output -> stderr
os.dup2(2, 1)
sys.stdout = sys.stderr


def emit(**ev):
    _out.write(json.dumps(ev, ensure_ascii=False) + "\n")
    _out.flush()


def alive(pid: int) -> bool:
    if os.name != "nt":                              # (lets the worker be tested on the Mac too)
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)            # never os.kill(pid, 0) on Windows: it terminates the process
    if not h:
        return False
    code = ctypes.c_ulong()
    k.GetExitCodeProcess(h, ctypes.byref(code))
    k.CloseHandle(h)
    return code.value == 259                         # STILL_ACTIVE


def watch_parent():
    while True:
        if not alive(args.parent):
            os._exit(0)
        time.sleep(2)


threading.Thread(target=watch_parent, daemon=True).start()
t0 = time.time()
try:
    import torch
    from PIL import Image, ImageOps
    from transformers import AutoProcessor, Florence2ForConditionalGeneration
    dev = args.device
    if dev == "auto":
        dev = "cuda" if torch.cuda.is_available() else "cpu"
    dtype = torch.float16 if dev == "cuda" else torch.float32
    if dev == "cpu":
        torch.set_num_threads(max(1, min(8, (os.cpu_count() or 4) - 1)))
    proc = AutoProcessor.from_pretrained(args.model)
    model = Florence2ForConditionalGeneration.from_pretrained(args.model, dtype=dtype).to(dev).eval()
except Exception as e:  # noqa: BLE001
    emit(ev="fatal", error=f"{type(e).__name__}: {e}"[:400])
    sys.exit(1)
emit(ev="ready", load_s=round(time.time() - t0, 1), device=dev)


def run(task: str, im) -> list:
    inputs = proc(text=task, images=im, return_tensors="pt")
    with torch.inference_mode():
        ids = model.generate(input_ids=inputs["input_ids"].to(dev),
                             pixel_values=inputs["pixel_values"].to(dev, dtype),
                             max_new_tokens=700, do_sample=False, num_beams=1)   # greedy, like the Mac (temperature 0)
    return ops.parse_florence(proc.batch_decode(ids, skip_special_tokens=False)[0])


for line in sys.stdin:
    try:
        job = json.loads(line)
    except ValueError:
        continue
    t = time.time()
    try:
        im = ImageOps.exif_transpose(Image.open(job["path"])).convert("RGB")   # what the model reads = what the editor shows
        w, h = im.size
        if dev == "cuda":
            torch.cuda.reset_peak_memory_stats()
        objs = ops.merge_objects(run("<OD>", im), run("<DENSE_REGION_CAPTION>", im))
        extra = {"peak_gb": round(torch.cuda.max_memory_allocated() / 1e9, 2)} if dev == "cuda" else {}
        emit(ev="result", id=job.get("id"), objects=objs, w=w, h=h, dt=round(time.time() - t, 2), **extra)
    except Exception as e:  # noqa: BLE001
        emit(ev="error", id=job.get("id"), error=f"{type(e).__name__}: {e}"[:400])
    finally:
        if dev == "cuda":
            try:
                torch.cuda.empty_cache()
            except Exception:  # noqa: BLE001
                pass
