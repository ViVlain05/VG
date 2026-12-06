"""Runs under ~/VG/.venv-mlx: starts `mlx_lm.server` (localhost only) and kills it as soon as VG (the parent) is gone,
so a crashed or force-quit VG never leaves 12+ GB of model weights in memory.
Usage: python mlx_serve.py <parent_pid> <mlx_lm.server args...>"""
import os
import signal
import subprocess
import sys
import time

parent = int(sys.argv[1])
child = subprocess.Popen([sys.executable, "-m", "mlx_lm.server", *sys.argv[2:]])


def bye(*_):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(10)
        except subprocess.TimeoutExpired:
            child.kill()
    sys.exit(0)


signal.signal(signal.SIGTERM, bye)
signal.signal(signal.SIGINT, bye)
while child.poll() is None:
    try:
        os.kill(parent, 0)
    except OSError:
        bye()
    if os.getppid() == 1:            # reparented: VG died
        bye()
    time.sleep(2)
sys.exit(child.returncode or 0)
