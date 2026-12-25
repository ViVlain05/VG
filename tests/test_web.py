"""VG's browser as Claude's tools: python tests/test_web.py (no window: the page and the tab are stand-ins)."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="vg-web-")
os.environ["HOME"] = os.environ["USERPROFILE"] = HOME
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import bridge, cc, panes, web_hands as w  # noqa: E402


def no(fn, *a):
    try:
        fn(*a)
    except w.No as e:
        return str(e)
    raise AssertionError(f"allowed: {a}")


def test_urls():
    assert w.to_url("ya.ru") == "https://ya.ru" and w.to_url("localhost:3000/a") == "http://localhost:3000/a"
    assert w.to_url("https://a.b/c") == "https://a.b/c" and w.to_url("a.b:8080") == "https://a.b:8080"
    assert w.to_url("что такое vg").startswith("https://www.google.com/search?q=")
    w._own_port = lambda: "5555"
    for u in ("file:///etc/passwd", "javascript:alert(1)", "http://127.0.0.1:5555/", "http://localhost:5555/cc", "about:blank"):
        no(w.check_url, u)
    w.check_url("http://localhost:3000/")


def test_calls():
    """A call through the folder, the person's «Готово» and «Не буду»."""
    asked = []
    w.available = lambda: True
    w._ui = lambda fn, *a: asked.append((fn, a)) or ({"name": "web:t1", "url": "https://a.b/"} if fn == "tab" else None)
    w._ensure = lambda *a, **k: None
    panes.state = lambda n: {"url": "https://a.b/", "loading": False}
    w._js = lambda n, op, a=None, wait=15: {"title": "T", "url": "https://a.b/", "text": "строка\n" * 5000, "login": True}
    r = w.execute("c1", "web_read", {})
    assert r["ok"] and "ask_user" in r["text"] and "offset=14000" in r["text"]
    assert "нет строк" in w.execute("c1", "read", {"find": "xyz"})["text"]
    assert not w.execute("c1", "read_file", {"path": "/etc/passwd"})["ok"]
    d = Path(HOME) / "web"
    d.mkdir()
    live = [1]
    w.serve("c1", d, lambda: bool(live))
    p = subprocess.Popen(["bash", "-lc", f"node '{ROOT}/app/web_mcp.js'"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                         env={**os.environ, "VG_WEB_DIR": str(d)})

    def rpc(m, **k):
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": m, "params": k}) + "\n")
        p.stdin.flush()
        return json.loads(p.stdout.readline())["result"]
    assert {t["name"] for t in rpc("tools/list")["tools"]} >= {"open", "read", "click", "type", "look", "ask_user"}
    for ok in (True, False):
        threading.Timer(0.4, lambda ok=ok: [a.update(ok=ok) or a["ev"].set() for a in w._asks.values()]).start()
        r = rpc("tools/call", name="ask_user", arguments={"text": "войди"})
        assert r["isError"] is (not ok) and ("Готово" if ok else "отказался") in r["content"][0]["text"], r
    p.kill()
    live.clear()
    time.sleep(0.3)
    assert asked[-1][0] == "done" and not list(d.glob("*.json"))


def test_wiring():
    s = bridge.Session(lambda a: got.append(a), cid="c9")
    got = []
    old, w.execute = w.execute, lambda cid, tool, inp: {"ok": True, "text": cid + tool}
    assert s.handle({"type": "vg_bridge", "id": "1", "tool": "web_read", "input": {}})
    time.sleep(0.2)
    w.execute = old
    assert got == [{"id": "1", "ok": True, "text": "c9web_read"}]
    bat = cc.run_cmd_script({"model": "claude-opus-5-6", "effort": "low"}, "claude.exe", "C:\\x", "p", "o", "\\\\Mac\\Home\\m.json")
    assert '--mcp-config "\\\\Mac\\Home\\m.json"' in bat and "MCP_TOOL_TIMEOUT" in bat
    assert "--mcp-config" not in cc.run_cmd_script({"model": "claude-opus-5-6"}, "claude.exe", "C:\\x", "p", "o")
    page = (ROOT / "app" / "web_page.js").read_text(encoding="utf-8")
    assert "SECRET(el)" in page and "SECRET(box)" in page


if __name__ == "__main__":
    for f in (test_urls, test_calls, test_wiring):
        f()
        print("ok", f.__name__)
    os._exit(0)
