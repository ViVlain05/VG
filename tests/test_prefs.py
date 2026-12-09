"""App-wide settings: mode visibility (VC off by default; at least one stays on) and the VC model
install / uninstall path (VG_VC_INSTALL=fake — never hits the network or the real Mac models).
Run:  python tests/test_prefs.py"""
import json, os, shutil, sys, tempfile, time
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="vgprefs")
os.environ["HOME"] = HOME
os.environ["VG_VC_INSTALL"] = "fake"
os.environ["VG_VC_VENV"] = str(Path(HOME) / "VG" / ".venv-vc")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from flask import Flask  # noqa: E402
from app import prefs  # noqa: E402

app = Flask(__name__)
app.register_blueprint(prefs.bp)
C = app.test_client()


def test_defaults():
    r = C.get("/api/prefs").get_json()
    assert r["ok"] and r["modes"]["vc"] is False
    assert all(r["modes"][k] is True for k in ("cc", "img", "vd", "ve", "gm", "vs"))
    assert r["models"]["vc"]["installed"] is False
    assert r["models"]["vc"]["status"] == "не установлено"
    assert r["models"]["vc"]["managed"] is True
    # other packs are listed but not deletable from here
    for k in ("img", "cc", "gm"):
        assert k in r["models"] and r["models"][k]["managed"] is False
    print("defaults ok")


def test_persist_and_last_mode():
    r = C.post("/api/prefs", json={"modes": {"vc": True, "gm": False}}).get_json()
    assert r["ok"] and r["modes"]["vc"] is True and r["modes"]["gm"] is False
    assert r["vc_needs_models"] is True          # enabled, but the fake pack isn't on disk yet
    r2 = C.get("/api/prefs").get_json()
    assert r2["modes"]["vc"] is True and r2["modes"]["gm"] is False
    # can't turn every mode off
    all_off = {k: False for k in r["modes"]}
    bad = C.post("/api/prefs", json={"modes": all_off})
    assert bad.status_code == 400 and bad.get_json()["modes"]["vc"] is True
    # turning everything off except one is fine
    only = {k: False for k in r["modes"]}; only["vd"] = True
    r3 = C.post("/api/prefs", json={"modes": only}).get_json()
    assert r3["ok"] and r3["modes"]["vd"] is True and r3["modes"]["cc"] is False
    C.post("/api/prefs", json={"modes": {**{k: True for k in r["modes"]}, "vc": False}})
    print("persist ok")


def test_install_and_uninstall_fake():
    r = C.post("/api/prefs/models/img/install").get_json()
    # only VC is managed
    assert r["ok"] is False
    r = C.post("/api/prefs/models/vc/install").get_json()
    assert r["ok"] and r["models"]["vc"]["job"]["state"] == "running"
    # wait for the fake installer
    st = None
    for _ in range(40):
        time.sleep(0.1)
        st = C.get("/api/prefs").get_json()["models"]["vc"]
        if st["installed"] or (st.get("job") or {}).get("state") == "error":
            break
    assert st and st["installed"] and st["status"] == "установлено", st
    venv = Path(os.environ["VG_VC_VENV"])
    models = Path(HOME) / "Library" / "Application Support" / "VG" / "models" / "vc"
    assert (venv / "bin" / "python").exists()
    assert (models / "DeepFilterNet3" / "config.ini").is_file()
    assert (models / "voice-isolator-v1" / "voice-isolator-v1.safetensors").is_file()
    # enabling now does not ask for a download
    r = C.post("/api/prefs", json={"modes": {"vc": True}}).get_json()
    assert r["vc_needs_models"] is False
    # uninstall removes the fake pack and nothing else
    other = Path(HOME) / "Library" / "Application Support" / "VG" / "models" / "FLUX-keep"
    other.mkdir(parents=True)
    (other / "w.bin").write_bytes(b"x" * 100)
    r = C.post("/api/prefs/models/vc/uninstall").get_json()
    assert r["ok"] and r["models"]["vc"]["installed"] is False
    assert not venv.exists() and not models.exists()
    assert (other / "w.bin").is_file()
    print("install/uninstall ok")


def test_accent():
    assert C.get("/api/prefs").get_json()["accent"] == "orange"          # default = original Claude orange
    r = C.post("/api/prefs", json={"accent": "blue"}).get_json()
    assert r["ok"] and r["accent"] == "blue"
    bad = C.post("/api/prefs", json={"accent": "pink"})
    assert bad.status_code == 400 and bad.get_json()["accent"] == "blue"
    # changing modes keeps the accent, changing the accent keeps the modes
    C.post("/api/prefs", json={"modes": {"gm": False}})
    r = C.get("/api/prefs").get_json()
    assert r["accent"] == "blue" and r["modes"]["gm"] is False
    C.post("/api/prefs", json={"accent": "white"})
    r = C.get("/api/prefs").get_json()
    assert r["accent"] == "white" and r["modes"]["gm"] is False
    C.post("/api/prefs", json={"modes": {"gm": True}, "accent": "orange"})
    print("accent ok")


def test_order():
    o = C.get("/api/prefs").get_json()["order"]
    assert o["ai"][0] == "claude" and o["tools"][0] == "vd"
    r = C.post("/api/prefs", json={"order": {"tools": ["gm", "vd", "junk", "gm"]}}).get_json()
    assert r["order"]["tools"] == ["gm", "vd", "ve", "tr", "vc", "vs"] and r["order"]["ai"][0] == "claude"   # cleaned, rest kept
    r = C.post("/api/prefs", json={"order": {"ai": ["grok", "lai"]}}).get_json()
    assert r["order"]["ai"][:3] == ["grok", "lai", "claude"] and r["order"]["tools"][0] == "gm"
    assert C.post("/api/prefs", json={"order": "x"}).status_code == 400
    js = (Path(__file__).resolve().parent.parent / "app" / "static" / "index.html").read_text()
    assert 'id="set-tabs"' in js and 'id="set-orderAi"' in js and 'data-tab="ve"' in js
    print("order ok")


def test_unknown_uninstall():
    r = C.post("/api/prefs/models/img/uninstall")
    assert r.status_code == 400
    print("guard ok")


if __name__ == "__main__":
    try:
        test_defaults()
        test_persist_and_last_mode()
        test_install_and_uninstall_fake()
        test_accent()
        test_order()
        test_unknown_uninstall()
        print("all ok")
    finally:
        shutil.rmtree(HOME, ignore_errors=True)
