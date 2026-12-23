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


def test_setup_first():
    from app import setup
    asked, old = [], (ve._gm_installed, setup.enqueue)
    ve._gm_installed, setup.enqueue = (lambda: False), asked.extend
    try:
        assert "Нужно поставить" in ve.voice_setup(start=False) and not asked
        assert ve.voice_setup().startswith("Ставлю") and "gm" in asked
        setup.JOBS["gm"] = {"state": "running", "pct": 41}
        assert "41%" in ve.voice_setup(start=False)
        setup.JOBS["gm"] = {"state": "error", "error": "нет сети"}
        assert "нет сети" in ve.voice_setup(start=False)
    finally:
        ve._gm_installed, setup.enqueue = old
        setup.JOBS.pop("gm", None)


def test_uv_not_uvx():
    """uv's archive has uvx first; the file named exactly uv must be taken, and an old wrong one thrown away."""
    import io
    import tarfile
    from app import setup
    tgz = TMP / "uv.tar.gz"
    with tarfile.open(tgz, "w:gz") as t:
        for n, b in (("x/uvx", b"wrong"), ("x/uv", b"right")):
            i = tarfile.TarInfo(n); i.size = len(b); t.addfile(i, io.BytesIO(b))
    setup._fetch_bin("uv", tgz.as_uri(), "tar", lambda p: None)
    f = setup.BIN / setup.exe("uv")
    assert f.read_bytes() == b"right"
    setup._drop_fake_uv()
    assert not f.exists()


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("ok", n)