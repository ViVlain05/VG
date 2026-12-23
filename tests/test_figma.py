"""The bar inside Figma: the listener's guard, the answer parser, the turn loop, no stale answers. No AI, no network."""
import base64
import os
import sys
import tempfile
import time
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ["HOME"] = TMP
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import cc, figma  # noqa: E402

assert str(figma.CONF).startswith(TMP), "tests must not touch the real settings"
c = figma.create_app().test_client()
TOK = {"X-VG-Token": figma.conf()["token"]}
BASE = f"http://localhost:{figma.PORT}"
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 20).decode()


def test_guard():
    assert c.get("/figma/ping", base_url=BASE).status_code == 401
    assert c.get("/figma/ping", base_url="http://evil.test:47616", headers=TOK).status_code == 403
    r = c.options("/figma/send", base_url=BASE)
    assert r.status_code == 204 and "X-VG-Token" in r.headers["Access-Control-Allow-Headers"]
    assert c.get("/figma/ping", base_url=BASE, headers=TOK).json["ok"] and figma.conf()["linked"]


def test_split():
    assert figma.split_answer("Готово.") == {"say": "Готово.", "code": ""}
    assert figma.split_answer("Рисую.\n```figma\nreturn 1\n```") == {"say": "Рисую.", "code": "return 1"}
    assert figma.split_answer("```figma\nconst s = `a`;\nreturn s\n```\nвсё") == {"say": "всё", "code": "const s = `a`;\nreturn s"}


def test_install():
    figma.install()
    ui = (figma.DEST / "ui.html").read_text(encoding="utf-8")
    assert figma.conf()["token"] in ui and "__VG_" not in ui
    assert "localhost:47616" in (figma.DEST / "manifest.json").read_text(encoding="utf-8")
    assert figma.conf()["token"] not in (figma.DEST / "code.js").read_text(encoding="utf-8")


def test_plugin_js_parses():
    import re, shutil, subprocess
    node = shutil.which("node") or shutil.which("node", path="/opt/homebrew/bin:/usr/local/bin")
    if not node:
        return
    ui = re.findall(r"<script>(.*?)</script>", (figma.SRC / "ui.html").read_text(encoding="utf-8"), re.S)[-1]
    for name, js in (("ui.js", ui), ("code.js", (figma.SRC / "code.js").read_text(encoding="utf-8"))):
        p = Path(TMP) / name
        p.write_text(js, encoding="utf-8")
        assert subprocess.run([node, "--check", str(p)], capture_output=True).returncode == 0, name


def test_send_and_result():
    calls, state = [], {"state": "done", "text": "ок\n```figma\nreturn 2\n```"}
    old = cc.hidden_turn, cc.hidden_result
    cc.hidden_turn = lambda text, **k: calls.append((text, k)) or "c1"
    cc.hidden_result = lambda cid: dict(state)
    try:
        p = lambda **b: c.post("/figma/send", json=b, base_url=BASE, headers=TOK).json
        assert p(text="кнопка", context="CTX", image=PNG)["chat"] == "c1"
        t, k = calls[-1]
        assert "Figma Plugin API" in t and "CTX" in t and t.endswith("Запрос: кнопка") and len(k["files"]) == 1 and k["cid"] is None
        assert p(chat="c1", result="OK: 1")["ok"]
        t, k = calls[-1]
        assert "Plugin API" not in t and "OK: 1" in t and k["cid"] == "c1" and not k["files"]
        r = c.get("/figma/result?chat=c1", base_url=BASE, headers=TOK).json
        assert r["say"] == "ок" and r["code"] == "return 2"
        state.update(state="running")                          # stopped: the old session is busy -> a new one, with the rules
        assert p(chat="c1", text="ещё", history="H")["ok"] and calls[-1][1]["cid"] is None and "Plugin API" in calls[-1][0]
        assert not p(chat="c1", result="x")["ok"]
    finally:
        cc.hidden_turn, cc.hidden_result = old


def test_hidden_plugin():
    """The bar over Figma <-> the invisible plugin: work goes out on its long poll, the answer comes back to the caller."""
    import threading
    from app import figma_bar
    p = lambda path, **b: c.post(path, json=b, base_url=BASE, headers=TOK).json
    assert p("/figma/agent", id="a1")["overlay"] is False                     # no VG window here -> the plugin shows its own
    seen, old = [], (figma_bar.available, figma_bar.agent_changed)
    figma_bar.available, figma_bar.agent_changed = (lambda: True), (lambda a, new: seen.append((a["id"], new, a["sel"])))
    try:
        assert "не запущен" in p("/figma/call", type="context")["error"]
        r = p("/figma/agent", id="a1", sel={"n": 1, "name": "Button"}, dark=True, quick=True)
        assert r["overlay"] and r["cmds"] == [] and seen == [("a1", True, {"n": 1, "name": "Button"})]
        p("/figma/agent", id="a1", sel={"n": 1, "name": "Button"}, dark=True, quick=True)
        assert len(seen) == 1                                                 # nothing new -> no redraw
        box = {}
        th = threading.Thread(target=lambda: box.update(p("/figma/call", type="run", code="return 1")))
        th.start()
        cmd = next(x for x in (p("/figma/agent", id="a1", dark=True)["cmds"] for _ in range(3)) if x)[0]
        assert cmd["type"] == "run" and cmd["code"] == "return 1"
        p("/figma/agent/reply", id="a1", cid=cmd["cid"], r={"ok": True, "result": "OK: 1"})
        th.join(3)
        assert box["r"]["result"] == "OK: 1"
        assert p("/figma/call", type="quit")["ok"] is False                   # only context / run from the page
        p("/figma/agent", id="a2", quick=True)                                # another file comes into view, the first one hides
        p("/figma/agent", id="a1", vis="hidden", quick=True)
        assert figma.agent_now()["id"] == "a2"
        for a in figma._agents.values():
            a["t"] -= 60
        assert figma.agent_now() is None and not figma.agents_alive()         # closed plugins are forgotten
        h = figma.bar_html("star")
        assert '"view": "star"' in h and figma.conf()["token"] in h
        assert c.get("/figma/bar", base_url=BASE, headers=TOK).status_code == 404   # the page with the token is never served
    finally:
        figma_bar.available, figma_bar.agent_changed = old


def test_no_stale_answer():
    s = cc.load()
    s["chats"].append({"id": "c_x", "title": "", "hidden": "figma", "status": "done", "updated": time.time(), "engine": "claude"})
    cc.save(s)
    cc.save_messages("c_x", [{"id": "1", "role": "user", "text": "a"}, {"id": "2", "role": "assistant", "text": "old"},
                             {"id": "3", "role": "user", "text": "b"}])
    assert cc.hidden_result("c_x")["state"] == "running"
    cc.save_messages("c_x", cc.messages("c_x") + [{"id": "4", "role": "assistant", "text": "new"}])
    assert cc.hidden_result("c_x")["text"] == "new"


def test_load_and_compact():
    """The load signal: context size comes with the result; «Сжать» = /compact in that chat, then the rules are sent again."""
    s = cc.load()
    s["chats"].append({"id": "c_l", "title": "", "hidden": "figma", "status": "done", "updated": time.time(), "engine": "claude",
                       "session_id": "s1", "model": "claude-sonnet-5-6", "ctx": {"used": 250000, "window": 1000000, "pct": 25.0}})
    cc.save(s)
    cc.save_messages("c_l", [{"id": "1", "role": "user", "text": "a"}, {"id": "2", "role": "assistant", "text": "b"}])
    get = lambda: c.get("/figma/result?chat=c_l", base_url=BASE, headers=TOK).json
    p = lambda path, **b: c.post(path, json=b, base_url=BASE, headers=TOK).json
    assert get()["ctx"]["used"] == 250000
    old, turns = (cc.start_turn, cc.hidden_turn), []
    cc.start_turn = lambda cid: None
    try:
        assert not p("/figma/compact", chat="nope")["ok"]
        assert p("/figma/compact", chat="c_l")["ok"] and cc.messages("c_l")[-1]["text"] == "/compact"
        assert get()["state"] == "running" and not p("/figma/compact", chat="c_l")["ok"]          # one at a time
        s = cc.load()
        next(x for x in s["chats"] if x["id"] == "c_l").update(status="done", pending=None, ctx={"used": 0, "window": 1000000, "pct": 0, "compacted": 250000},
                                                              run={"ctx": {"used": 0, "pct": 0, "window": 1000000}})
        cc.save(s)
        r = get()
        assert r["state"] == "done" and r["say"] == "" and r["ctx"]["used"] == 0
        cc.hidden_turn = lambda text, **k: turns.append((text, k)) or "c_l"
        p("/figma/send", chat="c_l", text="ещё", history="H")
        assert "Plugin API" in turns[0][0] and "О чём уже говорили" not in turns[0][0] and turns[0][1]["cid"] == "c_l"
    finally:
        cc.start_turn, cc.hidden_turn = old


def test_talks():
    """The bar's chats: kept, listed newest first, reopened, deleted together with the AI's session; limits for the card."""
    p = lambda path, **b: c.post(path, json=b, base_url=BASE, headers=TOK)
    get = lambda path: c.get(path, base_url=BASE, headers=TOK).json
    s = cc.load()
    old_t = time.time() - 5 * 86400
    s["chats"] += [{"id": "c_t", "title": "", "hidden": "figma", "status": "done", "created": old_t, "updated": time.time(), "engine": "claude", "session_id": "s9"}]
    cc.save(s)
    assert p("/figma/talk", id="aaaaaaaa", title="Шапка", chat="c_t", engine="claude", hist=["H"], lines=[{"c": "user", "t": "привет"}]).json["ok"]
    time.sleep(0.02)
    assert p("/figma/talk", id="bbbbbbbb", title="Плитки", lines=[]).json["ok"]
    assert p("/figma/talk", id="../x", title="", lines=[]).status_code == 400 and not get("/figma/talk?id=../figma")["ok"]
    assert [x["title"] for x in get("/figma/talks")["talks"]] == ["Плитки", "Шапка"]
    assert p("/figma/talk", id="aaaaaaaa", pin=True).json["ok"] and p("/figma/talk", id="zzzzzzzz", pin=True).status_code == 400
    assert p("/figma/talk", id="bbbbbbbb", title="Плитки", lines=[]).json["ok"]
    assert [(x["title"], bool(x["pin"])) for x in get("/figma/talks")["talks"]] == [("Шапка", True), ("Плитки", False)]
    assert p("/figma/talk", id="aaaaaaaa", title="Шапка", chat="c_t", lines=[{"c": "user", "t": "привет"}]).json["ok"]
    keep, figma.TALKS_MAX = figma.TALKS_MAX, 0
    p("/figma/talk", id="cccccccc", title="Лишний", lines=[])
    figma.TALKS_MAX = keep
    assert [x["title"] for x in get("/figma/talks")["talks"]] == ["Шапка"]          # still pinned after a new message, and outlives the clean-up
    p("/figma/talk", id="bbbbbbbb", title="Плитки", lines=[])
    r = get("/figma/talk?id=aaaaaaaa")
    assert r["talk"]["lines"][0]["t"] == "привет" and r["talk"]["chat"] == "c_t"
    old = cc.start_turn, cc.claude_ok
    cc.start_turn, cc.claude_ok = (lambda cid: None), (lambda: True)
    try:
        s = cc.load(); s["chats"].append({"id": "c_b", "hidden": "board", "status": "done", "created": old_t, "updated": old_t, "engine": "claude"}); cc.save(s)
        cc.hidden_turn("x", kind="tr")                                        # tidies up: the board's old chat goes, Figma's stays
        ids = {x["id"] for x in cc.load()["chats"]}
        assert "c_t" in ids and "c_b" not in ids
    finally:
        cc.start_turn, cc.claude_ok = old
    assert p("/figma/talk", id="aaaaaaaa", drop=True).json["ok"] and len(get("/figma/talks")["talks"]) == 1
    assert "c_t" not in {x["id"] for x in cc.load()["chats"]}
    assert get("/figma/limits")["ok"]


def test_shortcut():
    from app import hotkey
    assert hotkey.parse({"code": "KeyQ", "ctrl": True}) == (12, 4096)
    assert hotkey.parse({"code": "KeyV", "alt": True, "shift": True}) == (9, 2560)
    assert hotkey.parse({"code": "F6"}) == (97, 0)
    for bad in (None, "", {}, {"code": "KeyQ"}, {"code": "KeyQ", "shift": True}, {"code": "Escape", "ctrl": True}):
        assert hotkey.parse(bad) is None, bad


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f(); print("ok", n)
