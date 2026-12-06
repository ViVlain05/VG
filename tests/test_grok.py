"""Grok engine (app/grok.py + cc.py): a fake `grok` CLI; first turn fixes the session (-s), the next resumes it (-r);
streaming events fold into the answer; not signed in -> a clear error; the GROK tab offers «подключить».
Run:  python tests/test_grok.py"""
import json, os, stat, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402  (isolated HOME + stubs)
from app import cc, grok, server  # noqa: E402

BIN = Path(tempfile.mkdtemp())
LOG = BIN / "calls.jsonl"
FAKE = f"""#!{sys.executable}
import json, sys
a = sys.argv[1:]
open({str(LOG)!r}, "a").write(json.dumps(a) + "\\n")
if a and a[0] == "whoami":
    print("dima@x.ai"); sys.exit(0)
if "--prompt-file" in a:
    assert "-p" not in a        # real grok: --single conflicts with --prompt-file
    prompt = open(a[a.index("--prompt-file") + 1]).read()
    if "сломайся" in prompt:
        print("Error: Not signed in", file=sys.stderr); sys.exit(1)
    sid = a[a.index("-s") + 1] if "-s" in a else a[a.index("-r") + 1]
    print(json.dumps({{"type": "available_commands", "tools": ["read_file"]}}))
    print(json.dumps({{"type": "thought", "data": "..."}}))
    print(json.dumps({{"type": "text", "data": "Смот"}}))
    print(json.dumps({{"type": "text", "data": "рю."}}))
    print(json.dumps({{"type": "tool_call", "toolName": "read_file", "status": "pending", "rawInput": {{}}}}))
    print(json.dumps({{"type": "tool_call_update", "status": "completed", "content": []}}))
    print(json.dumps({{"type": "text", "data": "Привет! " + prompt[:20]}}))
    print(json.dumps({{"type": "usage", "usage": {{}}}}))
    print(json.dumps({{"type": "end", "stopReason": "end_turn", "sessionId": sid}}))
"""
g = BIN / "grok"
g.write_text(FAKE)
g.chmod(g.stat().st_mode | stat.S_IEXEC)
grok.BIN_DIRS = [BIN]
C = server.create_app().test_client()


def calls():
    return [json.loads(x) for x in LOG.read_text().splitlines()] if LOG.exists() else []


def wait_done(cid):
    cc.start_turn(cid)
    for _ in range(100):
        c = cc._chat(cc.load(), cid)
        if c["status"] in ("done", "error"):
            return c
        time.sleep(0.1)
    raise AssertionError("turn did not finish")


def test_fold():
    acc = {"text": "", "final": "", "error": ""}
    for ev in ({"type": "text_delta", "delta": "a"}, {"type": "text_delta", "delta": "b"}):
        grok.fold(ev, acc)
    assert acc["text"] == "ab"
    grok.fold({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "целиком"}]}}, acc)
    assert acc["text"] == "целиком"
    grok.fold({"type": "result", "result": "итог"}, acc)
    assert acc["final"] == "итог"
    grok.fold({"type": "error", "message": "нет входа"}, acc)
    assert acc["error"] == "нет входа"
    # real Grok Build 2.x schema
    acc = {"text": "", "final": "", "error": ""}
    grok.fold({"type": "thought", "data": "hm"}, acc)
    assert acc["action"] == "Думает" and acc["text"] == ""
    grok.fold({"type": "text", "data": "При"}, acc)
    grok.fold({"type": "text", "data": "вет"}, acc)
    grok.fold({"type": "tool_call", "toolName": "write", "title": "write"}, acc)
    assert acc["action"] == "Пишет файл"
    grok.fold({"type": "tool_call_update", "status": "completed", "content": [{"type": "text", "text": "x"}]}, acc)
    grok.fold({"type": "text", "data": "Готово"}, acc)
    grok.fold({"type": "end", "stopReason": "end_turn", "sessionId": "s-1"}, acc)
    assert acc["text"] == "Привет\n\nГотово" and acc["session_id"] == "s-1" and not acc["error"], acc


def test_engine_tab_and_turns():
    grok._st.update(v=None, t=0)
    assert grok.logged_in(force=True)
    eng = {e["key"]: e for e in cc._engines_public()["engines"]}
    assert eng["grok"]["ready"] and eng["grok"]["tab"] == "GROK"
    C.post("/cc/api/settings", json={"engine": "grok"})
    r = C.post("/cc/api/send", json={"text": "здравствуй"}).get_json()
    assert r["ok"], r
    cid = r["chat"]["id"]
    assert r["chat"]["engine"] == "grok" and r["chat"]["device"] == "mac"
    c = wait_done(cid)
    assert c["status"] == "done" and c["session_id"], c
    sid = c["session_id"]
    m = cc.messages(cid)
    assert m[-1]["role"] == "assistant" and m[-1]["text"].startswith("Смотрю.\n\nПривет! здравствуй"), m[-1]
    first = [a for a in calls() if "--prompt-file" in a][-1]
    assert "-s" in first and first[first.index("-s") + 1] == sid and "-r" not in first
    assert "--output-format" in first and "streaming-json" in first
    C.post("/cc/api/send", json={"chat": cid, "text": "ещё"})
    wait_done(cid)
    second = [a for a in calls() if "--prompt-file" in a][-1]
    assert second[second.index("-r") + 1] == sid and "-s" not in second
    C.post("/cc/api/send", json={"chat": cid, "text": "сломайся"})
    c = wait_done(cid)
    assert c["status"] == "error" and "Grok не подключён" in c["status_text"], c
    # model pick for grok chats
    C.post("/cc/api/settings", json={"model": "default", "chat": cid})
    print("grok turns ok")


def test_not_connected():
    grok.BIN_DIRS = [Path(tempfile.mkdtemp())]
    old = os.environ.get("PATH", "")
    os.environ["PATH"] = "/usr/bin:/bin"
    try:
        eng = {e["key"]: e for e in cc._engines_public()["engines"]}
        assert eng["grok"]["connect"] and not eng["grok"]["ready"]
        C.post("/cc/api/settings", json={"engine": "grok"})
        r = C.post("/cc/api/send", json={"text": "привет", "chat": None}).get_json()
        assert not r["ok"] and "Grok не подключён" in r["error"]
        assert C.post("/cc/api/grok/login", json={}).get_json()["ok"] is False      # not installed yet
    finally:
        os.environ["PATH"] = old
        grok.BIN_DIRS = [BIN]
    print("not connected ok")


def test_setup_and_ui():
    from app import setup
    assert "grok" in setup.MODE and setup.comp("grok")["kind"] == "grok"
    js = (T.ROOT / "app" / "static" / "cc.js").read_text()
    assert 'grok: "GROK"' in js and "cliConnect" in js and "cliLoginMenu" in js and '"relogin" : "login"' in js
    assert "/api/${k}/apikey" in js and "Sign in with Grok" in js and "Grok Bot" in js
    print("setup/ui ok")


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
    print("all ok")
