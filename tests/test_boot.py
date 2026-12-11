"""The page arrives with the saved accent and the current AI engine in it (no orange «Claude Code» flash at launch).
Run:  python tests/test_boot.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402,F401  (isolated HOME + VM/VPN stubs)
from app import cc, prefs, server  # noqa: E402

C = server.create_app().test_client()


def page() -> str:
    r = C.get("/")
    assert r.status_code == 200 and r.mimetype == "text/html"
    return r.get_data(as_text=True)


def test_boot():
    prefs.save_accent("orange")
    s = cc.load(); s["settings"]["engine"] = "claude"; cc.save(s)
    h = page()
    assert '<html lang="ru">' in h and '<b id="cc-logoName">Claude Code</b>' in h
    prefs.save_accent("white")
    s = cc.load(); s["settings"].update(engine="local", local_model="gpt-oss-20b", local_effort="low"); cc.save(s)
    h = page()
    assert '<html lang="ru" data-accent="white">' in h
    assert '<b id="cc-logoName">Local AI</b>' in h and '<span id="cc-modelName">gpt-oss-20b</span>' in h
    assert '<span id="cc-effortName">low</span>' in h
    assert '<b id="aiLabel">LAI</b>' in h
    s = cc.load(); s["settings"]["engine"] = "claude"; cc.save(s)
    assert '<b id="aiLabel">CC</b>' in page()
    print("boot ok")


def test_default_engine():
    """The saved priority decides before the page opens: no LAI first and Claude Code half a second later."""
    from app import local_llm
    own, inst, venv = cc.claude_ok, cc.local_installed, local_llm.VENV_PY
    try:
        cc.local_installed = lambda: ["gpt-oss-20b"]
        local_llm.VENV_PY = Path(sys.executable)
        cc.claude_ok = lambda: True
        prefs.save_order({"ai": ["claude", "lai"]}); assert cc.default_engine() == "claude"
        prefs.save_order({"ai": ["img", "lai", "claude"]}); assert cc.default_engine() == "local"
        cc.claude_ok = lambda: False
        prefs.save_order({"ai": ["claude", "lai"]}); assert cc.default_engine() == "local"     # not ready -> the next one
    finally:
        cc.claude_ok, cc.local_installed, local_llm.VENV_PY = own, inst, venv
    print("default engine ok")


if __name__ == "__main__":
    test_boot()
    test_default_engine()
    print("all ok")
