"""VG IMG worker for Windows (NVIDIA): FLUX 3 Image Klein through diffusers + CUDA — the same recipe that runs on the home
PC (8 GB RTX 3070 Ti): weights stored in FP8 and up-cast per layer, text encoder and transformer take turns on the GPU
(auto CPU offload), no 9B prompt upsampler.
Same protocol as img_worker.py: one JSON job per stdin line, JSON events on stdout ({"ev": ready|step|done|error|
cancelled|fatal}). No SIGUSR1 on Windows: a stdin line {"cmd": "cancel"} cancels the running job (between steps).
Usage: python img_worker_win.py <parent_pid> --model DIR [--low-memory]"""
import argparse
import ctypes
import json
import os
import queue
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


def alive(pid: int) -> bool:
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return False
    code = ctypes.c_ulong()
    k.GetExitCodeProcess(h, ctypes.byref(code))
    k.CloseHandle(h)
    return code.value == 259


def watch_parent():
    while True:
        if not alive(args.parent):
            os._exit(0)
        time.sleep(2)


threading.Thread(target=watch_parent, daemon=True).start()
cancel = threading.Event()
jobs: queue.Queue = queue.Queue()


def read_stdin():
    sys.stdin.reconfigure(encoding="utf-8")       # VG writes UTF-8; Windows' default (cp1251) breaks Cyrillic paths
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if msg.get("cmd") == "cancel":
            cancel.set()
        else:
            jobs.put(msg)
    os._exit(0)                                       # VG closed the pipe


class Cancelled(Exception):
    pass


def local_index(model_dir: str) -> None:
    """The mirror's modular_model_index.json names the gated upstream repo: point every component at this folder."""
    f = os.path.join(model_dir, "modular_model_index.json")
    with open(f, encoding="utf-8") as fh:
        idx = json.load(fh)
    changed = False
    for k, v in idx.items():
        if isinstance(v, list) and len(v) == 3 and isinstance(v[2], dict) and "pretrained_model_name_or_path" in v[2]:
            if k.startswith("prompt_upsampler"):
                continue
            if v[2]["pretrained_model_name_or_path"] != model_dir:
                v[2]["pretrained_model_name_or_path"] = model_dir
                changed = True
    if changed:
        with open(f, "w", encoding="utf-8") as fh:
            json.dump(idx, fh, indent=2)


t0 = time.time()
try:
    import gc
    import torch
    from PIL import Image, ImageOps
    if not torch.cuda.is_available():
        raise RuntimeError("нужна видеокарта NVIDIA (CUDA не найдена)")
    from diffusers import ComponentsManager
    from diffusers.hooks import apply_layerwise_casting
    from diffusers.modular_pipelines.flux3 import Flux3DistilledAutoBlocks
    local_index(args.model)
    blocks = Flux3DistilledAutoBlocks()
    blocks.sub_blocks.pop("prompt_upsampler")
    cm = ComponentsManager()
    cm.enable_auto_cpu_offload(device="cuda", memory_reserve_margin="1.5GB")
    pipe = blocks.init_pipeline(args.model, components_manager=cm)
    dt = {"vae": torch.float32, "default": torch.bfloat16}

    def load(names):
        try:
            pipe.load_components(names=names, dtype=dt)
        except TypeError:
            pipe.load_components(names=names, torch_dtype=dt)

    big = ("text_encoder", "transformer")             # one at a time, each cast to FP8 right away: RAM peak ~11 GB
    for name in big:
        load([name])
        m = getattr(pipe, name, None)
        if m is not None:
            apply_layerwise_casting(m, storage_dtype=torch.float8_e4m3fn, compute_dtype=torch.bfloat16)
        gc.collect()
    rest = [n for n in pipe.pretrained_component_names if n not in big]
    if rest:
        load(rest)
    gpu = torch.cuda.get_device_name(0)
except Exception as e:  # noqa: BLE001
    emit(ev="fatal", error=f"{type(e).__name__}: {e}"[:400])
    sys.exit(1)

_cur: dict = {"id": None, "i": 0, "n": 16, "started": 0.0, "last": 0.0}


def on_step(*_a, **_k):
    if cancel.is_set():
        raise Cancelled()
    if not _cur["id"]:
        return
    _cur["i"] += 1
    now = time.time()
    emit(ev="step", id=_cur["id"], i=_cur["i"], n=_cur["n"], dt=round(now - _cur["last"], 2),
         elapsed=round(now - _cur["started"], 1))
    _cur["last"] = now


pipe.transformer.register_forward_pre_hook(on_step)
threading.Thread(target=read_stdin, daemon=True).start()
emit(ev="ready", load_s=round(time.time() - t0, 1), low_memory=args.low_memory, upsampler=False, device=gpu)

while True:
    job = jobs.get()
    jid = job.get("id")
    cancel.clear()
    try:
        edit = job.get("edit") or None
        w, h = job.get("width"), job.get("height")
        refs = [Image.open(p).convert("RGB") for p in job.get("refs") or []]
        src = None
        if edit:
            src = ImageOps.exif_transpose(Image.open(edit["source"])).convert("RGB")
            if not w or not h:
                w, h = ops.edit_size(*src.size)
            refs = [src] + refs[1:]
            if edit.get("annotate"):
                refs.append(ops.annotate(src, edit.get("regions") or []))
        steps = int(job.get("steps") or 16)
        _cur.update(id=jid, i=0, n=steps, started=time.time(), last=time.time())
        kw = dict(prompt=job["prompt"], generator=torch.Generator().manual_seed(int(job.get("seed") or 0)),
                  output="images", num_inference_steps=steps)
        if w and h:
            kw.update(width=int(w), height=int(h))
        if refs:
            kw["image"] = refs if len(refs) > 1 else refs[0]
        torch.cuda.reset_peak_memory_stats()
        image = pipe(**kw)[0]
        record = {"steps": steps, "width": image.width, "height": image.height, "device": gpu}
        if edit and edit.get("composite") and edit.get("regions"):
            image = ops.composite(image, src, edit["regions"])
            record["composited"] = True
        out = job["out"]
        os.makedirs(os.path.dirname(out), exist_ok=True)
        image.save(out)
        record.update(generate_s=round(time.time() - _cur["started"], 1),
                      peak_vram_gb=round(torch.cuda.max_memory_allocated() / 1e9, 2))
        emit(ev="done", id=jid, path=out, record=record)
    except Cancelled:
        emit(ev="cancelled", id=jid)
    except Exception as e:  # noqa: BLE001
        emit(ev="error", id=jid, error=f"{type(e).__name__}: {e}"[:400])
    finally:
        _cur["id"] = None
        try:
            torch.cuda.empty_cache()
        except Exception:  # noqa: BLE001
            pass
