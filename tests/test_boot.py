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
    print("boot ok")


if __name__ == "__main__":
    test_boot()
    print("all ok")
