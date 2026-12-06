"""VG IMG worker for Windows without NVIDIA (AMD / Intel GPUs): FLUX 3 Image Klein through stable-diffusion.cpp's Vulkan
build (sd-cli.exe). GGUF weights: the Klein transformer (Q8_0), Qwen3-VL-4B text encoder (Q4_K_M), the FLUX.2 VAE.
Same protocol as img_worker.py: one JSON job per stdin line, JSON events on stdout ({"ev": ready|step|done|error|
cancelled|fatal}); a stdin line {"cmd": "cancel"} stops the running job (kills sd-cli).
sd-cli loads the weights for every job (--offload-to-cpu keeps an 8 GB card enough): slower to start, nothing resident.
Usage: python img_worker_sd.py <parent_pid> --model DIR --sd PATH_TO_sd-cli.exe"""
import argparse
import ctypes
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import img_edit_ops as ops  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("parent", type=int)
ap.add_argument("--model", required=True)
ap.add_argument("--sd", required=True)
ap.add_argument("--upsampler")
ap.add_argument("--low-memory", action="store_true")
args = ap.parse_args()
_out = os.fdopen(os.dup(1), "w", encoding="utf-8")
os.dup2(2, 1)
sys.stdout = sys.stderr
_lock = threading.Lock()
FILES = {"diffusion": "flux3-image-klein-Q8_0.gguf", "llm": "Qwen3VL-4B-Instruct-Q4_K_M.gguf", "vae": "ae.safetensors"}
STEP = re.compile(r"(\d+)\s*/\s*(\d+)")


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
            p = _cur.get("proc")
            if p and p.poll() is None:
                p.kill()
            os._exit(0)
        time.sleep(2)


_cur: dict = {"proc": None}
cancel = threading.Event()
jobs: queue.Queue = queue.Queue()


def read_stdin():
    sys.stdin.reconfigure(encoding="utf-8")       # VG writes UTF-8; Windows' default (cp1251) breaks Cyrillic paths
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if msg.get("cmd") == "cancel":
            cancel.set()
            p = _cur.get("proc")
            if p and p.poll() is None:
                p.kill()
        else:
            jobs.put(msg)
    os._exit(0)


missing = [f for f in FILES.values() if not os.path.isfile(os.path.join(args.model, f))]
if missing or not os.path.isfile(args.sd):
    emit(ev="fatal", error="нет файлов: " + ", ".join(missing or [args.sd]))
    sys.exit(1)
threading.Thread(target=watch_parent, daemon=True).start()
threading.Thread(target=read_stdin, daemon=True).start()
emit(ev="ready", load_s=0.0, low_memory=False, upsampler=False, device="Vulkan (stable-diffusion.cpp)")

while True:
    job = jobs.get()
    jid = job.get("id")
    cancel.clear()
    started = last = time.time()
    tmp_files = []
    try:
        from PIL import Image, ImageOps
        edit = job.get("edit") or None
        w, h = job.get("width"), job.get("height")
        refs = list(job.get("refs") or [])
        src = None
        if edit:
            src = ImageOps.exif_transpose(Image.open(edit["source"])).convert("RGB")
            if not w or not h:
                w, h = ops.edit_size(*src.size)
            refs = [edit["source"]] + refs[1:]
            if edit.get("annotate"):
                a = job["out"] + ".annot.png"
                ops.annotate(src, edit.get("regions") or []).save(a)
                refs.append(a)
                tmp_files.append(a)
        steps = int(job.get("steps") or 16)
        out = job["out"]
        os.makedirs(os.path.dirname(out), exist_ok=True)
        m = args.model
        cmd = [args.sd, "--diffusion-model", os.path.join(m, FILES["diffusion"]), "--llm", os.path.join(m, FILES["llm"]),
               "--vae", os.path.join(m, FILES["vae"]), "-p", job["prompt"], "--cfg-scale", "1.0", "--steps", str(steps),
               "--sampling-method", "euler", "--offload-to-cpu", "--seed", str(int(job.get("seed") or 0)), "-o", out]
        if w and h:
            cmd += ["-W", str(int(w)), "-H", str(int(h))]
        for r in refs[:10]:
            cmd += ["-r", r]
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=os.path.dirname(args.sd),
                             creationflags=0x08000000)
        _cur["proc"] = p
        buf, i_seen, tail = b"", 0, []
        while True:
            ch = p.stdout.read(256)
            if not ch:
                break
            buf += ch
            parts = re.split(rb"[\r\n]", buf)
            buf = parts.pop()
            for raw in parts:
                s = raw.decode("utf-8", "replace").strip()
                if not s:
                    continue
                tail = (tail + [s])[-8:]
                mm = STEP.search(s)
                if mm and int(mm.group(2)) == steps and int(mm.group(1)) > i_seen:     # the sampling bar, not loading
                    i_seen = int(mm.group(1))
                    now = time.time()
                    emit(ev="step", id=jid, i=i_seen, n=steps, dt=round(now - last, 2), elapsed=round(now - started, 1))
                    last = now
        rc = p.wait()
        if cancel.is_set():
            emit(ev="cancelled", id=jid)
            continue
        if rc != 0 or not os.path.isfile(out):
            raise RuntimeError(f"sd-cli завершился с кодом {rc}: " + " | ".join(tail[-3:]))
        record = {"steps": steps, "device": "Vulkan (stable-diffusion.cpp)"}
        if edit and edit.get("composite") and edit.get("regions"):
            img = ops.composite(Image.open(out).convert("RGB"), src, edit["regions"])
            img.save(out)
            record["composited"] = True
        im = Image.open(out)
        record.update(width=im.width, height=im.height, generate_s=round(time.time() - started, 1))
        emit(ev="done", id=jid, path=out, record=record)
    except Exception as e:  # noqa: BLE001
        emit(ev="error", id=jid, error=f"{type(e).__name__}: {e}"[:400])
    finally:
        _cur["proc"] = None
        for f in tmp_files:
            try:
                os.remove(f)
            except OSError:
                pass
