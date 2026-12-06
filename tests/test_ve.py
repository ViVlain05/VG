"""Offline checks for VE: text parser, sync on synthetic offset/drift audio, resumable downloads.
Run:  python tests/test_ve.py   (needs numpy + ffmpeg)."""
import hashlib, http.server, os, random, re, shutil, subprocess, sys, tempfile, threading, time, wave
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import ve_dl, ve_sync  # noqa: E402
from app.ve_parse import parse_heuristic  # noqa: E402


def test_parse():
    p = parse_heuristic("https://disk.yandex.ru/d/abc это подкаст Максима, гость Михаил Ельвич. Сделай тизер короче")
    assert p["links"] == ["https://disk.yandex.ru/d/abc"] and p["client"] == "Максим" and p["guest"] == "Михаил Ельвич", p
    assert p["type"] == "podcast" and p["instructions"] == "Сделай тизер короче", p
    p = parse_heuristic("говорящая голова Игоря https://yadi.sk/d/q папку назови «Выпуск 3» убери паузы")
    assert p["type"] == "talking_head" and p["client"] == "Игорь" and p["folder"] == "Выпуск 3", p
    p = parse_heuristic("это подкаст максима гость михаил ельвич https://disk.yandex.ru/d/x")  # voice, lowercase
    assert p["client"] == "Максим" and p["guest"] == "Михаил Ельвич", p
    print("parse ok")


def _wav(path, x, sr=48000, ch=1):
    d = (x * 32767).astype(np.int16)
    if ch == 2:
        d = np.stack([d, d], 1).reshape(-1)
    w = wave.open(str(path), "wb"); w.setnchannels(ch); w.setsampwidth(2); w.setframerate(sr); w.writeframes(d.tobytes()); w.close()


def test_sync(tmp: Path):
    rng = np.random.default_rng(3); SR = 48000; T = 200; n = T * SR
    env = np.zeros(n, np.float32); t = 0
    while t < n:
        L = int(rng.uniform(.08, .35) * SR)
        if rng.random() < .7:
            env[t:t + L] = rng.uniform(.3, 1) * np.hanning(min(L, n - t))
        t += L + (int(rng.uniform(0, .8) * SR) if rng.random() < .3 else 0)
    src = np.convolve(rng.standard_normal(n).astype(np.float32) * env, np.ones(6) / 6, "same")

    def take(start, dur, drift=0.0, noise=.02):
        tr = start + np.arange(int(dur * SR)) / SR * (1 + drift)
        x = np.interp(tr * SR, np.arange(n), src) + noise * rng.standard_normal(int(dur * SR))
        return (x / np.abs(x).max() * .5).astype(np.float32)
    s = tmp / "src"; (s / "cam1").mkdir(parents=True); (s / "cam2").mkdir(); (s / "audio").mkdir()
    for name, start, dur, drift in (("cam1/C0001.mp4", 20, 80, 0), ("cam1/C0002.mp4", 100, 90, 0), ("cam2/B0001.mp4", 30, 150, -40e-6)):
        _wav(tmp / "a.wav", take(start, dur, drift), ch=2)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size=160x90:rate=25:duration={dur}",
                        "-i", str(tmp / "a.wav"), "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(s / name)], check=True)
    _wav(s / "audio/ZOOM0001.wav", take(5, 190, 60e-6, .005))
    rep = ve_sync.run(s, tmp / "out.xml", tmp / "sync.json", "test", tmp / "cache")
    pos = {f["file"]: f["start_sec"] for f in rep["files"]}
    k = 1 - 40e-6  # anchor = cam2 clock
    exp = {"audio/ZOOM0001.wav": 0.0, "cam1/C0001.mp4": (20 - 30) / k + (30 - 5) / k, "cam1/C0002.mp4": (100 - 30) / k + (30 - 5) / k,
           "cam2/B0001.mp4": (30 - 5) / k}
    for f, e in exp.items():
        assert abs(pos[f] - e) < 0.003, (f, pos[f], e)
    assert not rep["warnings"], rep["warnings"]
    import xml.etree.ElementTree as ET
    ET.parse(tmp / "out.xml")
    print("sync ok", {f: round(v, 4) for f, v in pos.items()}, rep["sequence"])


class _H(http.server.BaseHTTPRequestHandler):
    root = ""; drop = .05
    def log_message(self, *a): pass
    def do_GET(self):
        p = os.path.join(self.root, self.path.lstrip("/")); size = os.path.getsize(p); start = 0
        m = re.match(r"bytes=(\d+)-", self.headers.get("Range", ""))
        if m:
            start = int(m.group(1)); self.send_response(206); self.send_header("Content-Range", f"bytes {start}-{size - 1}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(size - start)); self.end_headers()
        with open(p, "rb") as f:
            f.seek(start)
            while True:
                b = f.read(128 * 1024)
                if not b or random.random() < self.drop:
                    return
                try:
                    self.wfile.write(b)
                except Exception:
                    return


class _Ctl:
    def __init__(self): self.notes = []
    def wait_ok(self): pass
    def cancelled(self): return False
    def paused(self): return False
    def kick_id(self): return 0
    def drive_ok(self): return True
    def note(self, t): self.notes.append(t) if t else None


def test_download(tmp: Path):
    data = os.urandom(6 * 1024 * 1024); (tmp / "srv").mkdir(); (tmp / "srv/f.bin").write_bytes(data)
    _H.root = str(tmp / "srv")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H); threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}/f.bin"
    ctl = _Ctl(); f = ve_dl.list_remote(url, ctl)[0]
    assert f.size == len(data)
    out = ve_dl.download_file(f, tmp / "dst", ctl, ve_dl.Progress(f.size))
    assert hashlib.md5(out.read_bytes()).digest() == hashlib.md5(data).digest()
    print("download ok (connection drops survived:", len(ctl.notes), ")")
    srv.shutdown()


if __name__ == "__main__":
    test_parse()
    with tempfile.TemporaryDirectory() as td:
        test_download(Path(td))
    with tempfile.TemporaryDirectory() as td:
        test_sync(Path(td))
