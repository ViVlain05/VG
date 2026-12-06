"""Grok CLI signed in with a free (Cursor) account instead of SuperGrok: VG must notice it (app/grok.py).
Run: .venv/bin/python tests/test_grok_plan.py"""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import grok  # noqa: E402

ABOUT = """About Grok Build

CLI Version         2.0.13
Latest              2.0.13 (up to date)
Model               Auto
Subscription Tier   Free
User Email          someone@example.com
"""
ORIG = {k: getattr(grok, k) for k in ("binary", "about_cached", "logged_in_cached", "run_in_terminal")}
ORIG_RUN = grok.subprocess.run


def restore():
    for k, v in ORIG.items():
        setattr(grok, k, v)
    grok.subprocess.run = ORIG_RUN


def test_about_parses():
    grok.binary = lambda: "/x/grok"
    grok.subprocess.run = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout=ABOUT, stderr="")
    a = grok.about(force=True)
    assert a == {"tier": "Free", "email": "someone@example.com", "version": "2.0.13"}, a


def test_wrong_plan_by_error_text():
    grok.about_cached = lambda: {}
    assert grok.wrong_plan("You've hit your usage limit: Get Cursor Pro for more Agent usage")
    assert not grok.wrong_plan("network error")


def test_wrong_plan_by_tier():
    grok.logged_in_cached = lambda: True
    grok.about_cached = lambda: {"tier": "Free"}
    assert grok.wrong_plan()
    grok.about_cached = lambda: {"tier": "SuperGrok"}
    assert not grok.wrong_plan()
    grok.about_cached = lambda: {}
    assert not grok.wrong_plan()


def test_relogin_logs_out_then_opens_login():
    calls = []
    grok.binary = lambda: "/x/grok"
    grok.subprocess.run = lambda cmd, **kw: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", "")
    grok.run_in_terminal = lambda c: calls.append(c)
    grok.relogin()
    assert calls[0] == ["/x/grok", "logout"], calls
    assert calls[1].endswith("login"), calls


def test_api_key_sign_in():
    import tempfile
    calls = []
    grok.binary = lambda: "/x/grok"
    grok.subprocess.run = lambda cmd, **kw: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", "")
    old = grok.KEY_FILE
    grok.KEY_FILE = Path(tempfile.mkdtemp()) / "xai_api_key"
    try:
        try:
            grok.set_api_key("not-a-key")
            raise AssertionError("bad key accepted")
        except RuntimeError:
            pass
        grok.set_api_key("xai-" + "a" * 40)
        assert calls == [["/x/grok", "logout"]], calls          # the session goes: it would win over the key
        assert grok.api_key() == "xai-" + "a" * 40
        assert grok._env()["XAI_API_KEY"] == grok.api_key()
        assert grok.logged_in(force=True) and not grok.wrong_plan()
        assert (grok.KEY_FILE.stat().st_mode & 0o077) == 0      # owner-only
        grok.set_api_key("")
        assert not grok.api_key() and "XAI_API_KEY" not in grok._env() or "XAI_API_KEY" in __import__("os").environ
    finally:
        grok.KEY_FILE.unlink(missing_ok=True)
        grok.KEY_FILE = old


def test_codex_api_key():
    from app import codex_cc
    got = {}
    ob, orun = codex_cc.binary, codex_cc.subprocess.run
    codex_cc.binary = lambda: "/x/codex"
    codex_cc.subprocess.run = lambda cmd, **kw: got.update(cmd=cmd, input=kw.get("input")) or subprocess.CompletedProcess(cmd, 0, "", "")
    try:
        codex_cc.set_api_key("sk-" + "b" * 40)
        assert got["cmd"] == ["/x/codex", "login", "--with-api-key"] and got["input"] == "sk-" + "b" * 40
        try:
            codex_cc.set_api_key("xai-zzz")
            raise AssertionError("bad key accepted")
        except RuntimeError:
            pass
    finally:
        codex_cc.binary, codex_cc.subprocess.run = ob, orun


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            try:
                fn()
            finally:
                restore()
            print("ok", name)
