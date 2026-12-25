"""First-run wizard backend: fresh install vs the owner's Mac, modes saved, parts per mode, installs (fake), the LAI
computer test, Claude Code «в разработке» on other installs.  No network, no real downloads.
Run:  python tests/test_setup.py"""
import json, os, sys, tempfile, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="vgsetup")
os.environ.update(HOME=HOME, VG_SETUP_FAKE="1", VG_SETUP_FAKE_STEP="0.02")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import cc, local_llm, server, setup  # noqa: E402

cc.AUTO_RUN = False
local_llm.downloading = lambda key: False
C = server.create_app().test_client()
SUP = Path(HOME) / "Library" / "Application Support" / "VG"


def wait(cond, t=10, msg="timeout"):
    end = time.time() + t
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(0.03)
    raise AssertionError(msg)


def test_fresh():
    assert json.loads((SUP / "setup.json").read_text()) == {"done": False, "owner": False}
    h = C.get("/").get_data(as_text=True)
    assert '<html lang="ru" class="su-boot">' in h and 'src="/static/setup.js"' in h
    r = C.get("/api/setup").get_json()
    assert r["ok"] and not r["done"] and not r["owner"]
    keys = [m["key"] for m in r["modes"]]
    assert keys[:2] == ["img", "lai"] and next(m for m in r["modes"] if m["key"] == "cc").get("pair")
    print("fresh ok")


def test_cc_soon():
    eng = cc._engines_public()["engines"]
    c = next(e for e in eng if e["key"] == "claude")
    assert c["soon"] and not c["ready"] and "по коду" in c["title"]          # other installs: a server by code
    r = C.post("/cc/api/settings", json={"engine": "claude"}).get_json()
    assert r["ok"] is False and "по коду" in r["error"]
    r = C.post("/cc/api/send", json={"text": "привет", "engine": "claude"}).get_json()
    assert r["ok"] is False and "по коду" in r["error"]
    print("cc soon ok")


def test_modes_and_parts():
    assert C.post("/api/setup/modes", json={"modes": []}).status_code == 400
    r = C.post("/api/setup/modes", json={"modes": ["img", "lai", "vd", "codex"]}).get_json()
    assert r["prefs"] == {"sp": True, "tg": False, "web": False, "dk": True, "cc": True, "img": True, "vd": True, "ve": False, "vc": False, "gm": False, "vs": False, "tr": False}
    r = C.post("/api/setup/parts", json={"modes": ["img", "lai", "vd", "gm"], "lai": "gpt-oss-20b"}).get_json()
    keys = [p["key"] for p in r["parts"]]
    assert keys == ["img_runtime", "flux", "florence", "tools", "gm", "lai_runtime", "lai:gpt-oss-20b"] or \
        set(keys) == {"img_runtime", "flux", "florence", "tools", "gm", "lai_runtime", "lai:gpt-oss-20b"}, keys
    assert "uv" not in keys                                    # helper parts are not listed
    gm = next(p for p in r["parts"] if p["key"] == "gm")
    assert not gm["soon"] and not gm["installed"]               # GigaAM installs now (2026-12-06)
    vs = next(p for p in parts(["vs"]).values() if p["key"] == "vs")
    assert vs["soon"]
    assert C.post("/api/setup/lai", json={"model": "gpt-oss-20b"}).get_json()["ok"]
    assert cc.load()["settings"]["local_model"] == "gpt-oss-20b"
    print("modes/parts ok")


def parts(modes, lai=None):
    return {p["key"]: p for p in C.post("/api/setup/parts", json={"modes": modes, "lai": lai}).get_json()["parts"]}


def test_install():
    C.post("/api/setup/install", json={"parts": ["flux", "tools", "vs", "nope"]})
    wait(lambda: parts(["img", "vd"])["flux"]["installed"] and parts(["img", "vd"])["tools"]["installed"], msg="installs")
    p = parts(["img", "vd", "vs"])
    assert p["img_runtime"]["installed"]                     # pulled in as flux's dependency
    assert not p["florence"]["installed"] and not p["vs"]["installed"]   # not asked / «soon» is never queued
    os.environ["VG_SETUP_FAKE_FAIL"] = "florence"
    C.post("/api/setup/install", json={"parts": ["florence"]})
    wait(lambda: parts(["img"])["florence"]["state"] == "error")
    assert "тестовая" in parts(["img"])["florence"]["error"]
    os.environ.pop("VG_SETUP_FAKE_FAIL")
    C.post("/api/setup/install", json={"parts": ["florence"]})              # «Ещё раз»
    wait(lambda: parts(["img"])["florence"]["installed"])
    print("install ok")


def test_probe():
    r = C.post("/api/setup/probe", json={}).get_json()
    assert r["probe"]["state"] == "running"
    p = wait(lambda: (C.get("/api/setup/probe").get_json()["probe"] if
                      C.get("/api/setup/probe").get_json()["probe"]["state"] == "done" else None), t=15)
    assert p["ram_gb"] > 0 and {m["key"] for m in p["models"]} == set(local_llm.CATALOG)
    assert all(m["fit"] in ("easy", "tight", "no") for m in p["models"])
    assert setup.fit(24, 12.1e9) == "easy" and setup.fit(24, 17.4e9) == "tight" and setup.fit(16, 17.4e9) == "no"
    assert setup.fit(16, 12.1e9) == "no" and setup.fit(32, 17.4e9) == "easy" and setup.fit(8, 2.9e9) == "tight"
    print("probe ok")


def test_done_and_owner():
    assert C.post("/api/setup/done", json={}).get_json()["done"]
    assert '<html lang="ru">' in C.get("/").get_data(as_text=True)
    # the owner's Mac from before the wizard: chats/prefs exist, no setup.json -> done + owner, Claude Code stays
    (SUP / "setup.json").unlink()
    assert setup.state() == {"done": True, "owner": True}
    from app import prefs
    prefs.save_engines({"claude": True})        # the wizard above chose modes without CC: engines off are hidden now
    assert next(e for e in cc._engines_public()["engines"] if e["key"] == "claude")["ready"]
    print("owner ok")


def test_auto_parts():
    """VE on → its local model (Qwen 4B) is a part of VE and downloads by itself after an update (top-bar ring)."""
    assert "ve_router" in parts(["ve"])
    from app import prefs
    prefs.save({**prefs.load()["modes"], "ve": True})
    assert setup.auto_missing() == ["ve_router"]
    assert setup.auto_parts() == []                       # never in tests (FAKE / tests path)
    setup.enqueue(setup.auto_missing())
    jobs = C.get("/api/setup/jobs").get_json()["jobs"]
    assert any(j["key"] == "ve_router" and j["title"] == "Локальная нейронка" for j in jobs) or setup.installed("ve_router"), jobs
    wait(lambda: setup.installed("ve_router"), msg="router install")
    assert setup.auto_missing() == []
    print("auto parts ok")


if __name__ == "__main__":
    test_fresh()
    test_cc_soon()
    test_modes_and_parts()
    test_install()
    test_probe()
    test_done_and_owner()
    test_auto_parts()
    print("all ok")
