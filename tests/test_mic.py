"""Voice input: the GigaAM worker must start without a tz database (Windows), and a worker that dies on every start
must give an error in seconds, not after 90 s. Run: python tests/test_mic.py"""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="vg_mic_"))
os.environ["HOME"] = str(TMP)
os.environ["APPDATA"] = str(TMP)

from flask import Flask  # noqa: E402

from app import gm, ve  # noqa: E402

app = Flask(__name__)
app.register_blueprint(ve.bp, url_prefix="/ve")


def wav() -> Path:
    p = TMP / "a.wav"
    p.write_bytes(b"0" * 5000)
    return p


def test_no_tzdata():
    src = (ROOT / "engines" / "gm_worker.py").read_text(encoding="utf-8")
    assert "import ZoneInfo" not in src


def test_ok():
    gm.GIGA_PY, gm.GIGA_ROOT = sys.executable, TMP
    gm.WORKER = ROOT / "tests" / "fixtures" / "fake_gm_worker.py"
    with app.app_context():
        r = ve._mic_transcribe(wav()).get_json()
    assert r["ok"] and r["text"] == "привет это тест голоса", r
    gm.shutdown()


def test_crash_is_fast():
    bad = TMP / "bad.py"
    bad.write_text("raise SystemExit(1)", encoding="utf-8")
    gm.WORKER = bad
    t0 = time.time()
    with app.app_context():
        r = ve._mic_transcribe(wav()).get_json()
    assert not r["ok"] and "не запускается" in r["error"], r
    assert time.time() - t0 < 20


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("ok", n)