"""VC worker (runs under ~/VG/.venv-vc): JSON lines on stdin -> events on stdout.

  {"cmd": "analyze", "id", "path", "cache"}                      -> analysis (levels go to <cache>.npz)
  {"cmd": "process", "id", "path", "out", "params", "analysis", "cache"}
  {"cmd": "preview", "id", "path", "out", "orig", "t0", "dur", "params", "analysis", "cache"}
  {"cmd": "cancel", "id"} · {"cmd": "unload"} · {"cmd": "warm"}
Events: {"ev": "ready"} · {"id", "ev": "progress", "p"} · {"id", "ev": "done", "result"} · {"id", "ev": "error", "error"} ·
{"id", "ev": "cancelled"}.  Three lanes: analysis, batch (process, in order) and preview (the newest request wins).
Exits when stdin closes or VG (argv[1]) dies."""
from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np  # noqa: E402

import vc_engine as E  # noqa: E402

_out_lock = threading.Lock()
_cancel: set = set()


def emit(**ev):
    with _out_lock:
        sys.stdout.write(json.dumps(ev, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def _load_levels(analysis: dict, cache: str | None) -> dict:
    a = dict(analysis)
    if cache and os.path.exists(cache + ".npz"):
        z = np.load(cache + ".npz")
        chans = [dict(c) for c in a.get("chans", [])]
        for i, c in enumerate(chans):
            if f"L{i}" in z:
                c["_L"] = z[f"L{i}"]
        a["chans"] = chans
    return a


def run(cmd: dict) -> None:
    jid = cmd.get("id")
    last = [0.0]

    def prog(p):
        now = time.time()
        if now - last[0] > 0.25 or p >= 1.0:
            last[0] = now
            emit(id=jid, ev="progress", p=round(float(p), 4))

    def cancelled():
        return jid in _cancel

    try:
        c = cmd["cmd"]
        if c == "analyze":
            a = E.analyze(cmd["path"], progress=prog, cancelled=cancelled)
            if cmd.get("cache"):
                os.makedirs(os.path.dirname(cmd["cache"]), exist_ok=True)
                np.savez_compressed(cmd["cache"] + ".npz", **{f"L{i}": ch.pop("_L").astype(np.float32) for i, ch in enumerate(a["chans"])})
            for ch in a["chans"]:
                ch.pop("_L", None)
            emit(id=jid, ev="done", result=a)
        elif c in ("process", "preview"):
            a = _load_levels(cmd["analysis"], cmd.get("cache"))
            t = time.time()
            if c == "process":
                r = E.process(cmd["path"], cmd["out"], cmd["params"], a, progress=prog, cancelled=cancelled)
            else:
                r = E.process(cmd["path"], cmd["out"], cmd["params"], a, start=float(cmd.get("t0", 0)), dur=float(cmd.get("dur", 25)),
                              progress=prog, cancelled=cancelled, preview_orig=cmd.get("orig"))
            r["wall"] = round(time.time() - t, 2)
            emit(id=jid, ev="done", result=r)
        elif c == "warm":
            t = time.time()
            E.dfn3()
            emit(id=jid, ev="done", result={"load_s": round(time.time() - t, 2), "dereverb": E.dereverb_available()})
        elif c == "unload":
            E.unload_models()
            emit(id=jid, ev="done", result={})
    except E.Cancelled:
        emit(id=jid, ev="cancelled")
    except Exception as e:  # noqa: BLE001
        traceback.print_exc(file=sys.stderr)
        emit(id=jid, ev="error", error=str(e)[:600] or e.__class__.__name__)
    finally:
        _cancel.discard(jid)


def lane(q: queue.Queue) -> None:
    while True:
        cmd = q.get()
        if cmd is None:
            return
        if cmd.get("id") in _cancel:
            _cancel.discard(cmd["id"])
            emit(id=cmd["id"], ev="cancelled")
            continue
        run(cmd)


def alive(pid: int) -> bool:
    """Is VG still running? (On Windows os.kill(pid, 0) would TERMINATE it — ask the kernel instead.)"""
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return code.value == 259                       # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def watchdog(ppid: int) -> None:
    while True:
        time.sleep(3)
        if not alive(ppid):
            os._exit(0)


def main() -> None:
    ppid = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 0
    if ppid:
        threading.Thread(target=watchdog, args=(ppid,), daemon=True).start()
    batch, prev, an = queue.Queue(), queue.Queue(), queue.Queue()
    for q in (batch, prev, an):
        threading.Thread(target=lane, args=(q,), daemon=True).start()
    pending_prev: list = []
    emit(ev="ready", pid=os.getpid())
    for line in sys.stdin:
        try:
            cmd = json.loads(line)
        except ValueError:
            continue
        c = cmd.get("cmd")
        if c == "cancel":
            _cancel.add(cmd.get("id"))
        elif c == "preview":
            for old in pending_prev:                 # newest wins
                _cancel.add(old)
            pending_prev[:] = [cmd.get("id")]
            prev.put(cmd)
        elif c == "analyze":
            an.put(cmd)
        elif c in ("process", "warm", "unload"):
            batch.put(cmd)
        elif c == "quit":
            break
    os._exit(0)


if __name__ == "__main__":
    main()
