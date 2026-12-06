"""Codex engine in CC (app/codex_cc.py) + AI engines as separate modes (prefs.engines).
A fake `codex` CLI: the first turn opens a thread (thread.started), the next resumes it (`exec resume <id>`).
Run:  python tests/test_codex.py"""
import json, os, stat, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402  (isolated HOME + stubs)
from app import cc, codex_cc, prefs, server  # noqa: E402

BIN = Path(tempfile.mkdtemp())
LOG = BIN / "calls.jsonl"
FAKE = f"""#!{sys.executable}
import json, sys
a = sys.argv[1:]
prompt = sys.stdin.read() if a and a[-1] == "-" else ""
open({str(LOG)!r}, "a").write(json.dumps([a, prompt]) + "\\n")
if a[:2] == ["login", "status"]:
    print("Logged in using ChatGPT"); sys.exit(0)
if a and a[0] == "exec":
    if "сломайся" in prompt:
        print(json.dumps({{"type": "thread.started", "thread_id": "t-x"}}))
        print(json.dumps({{"type": "error", "message": "Reconnecting... 1/5 (401 Unauthorized)"}}))
        print(json.dumps({{"type": "turn.failed", "error": {{"message": "unexpected status 401 Unauthorized"}}}}))
        sys.exit(1)
    tid = a[-2] if "resume" in a else "t-1"        # … <thread_id> -
    print(json.dumps({{"type": "thread.started", "thread_id": tid}}))
    print(json.dumps({{"type": "turn.started"}}))
    print(json.dumps({{"type": "item.started", "item": {{"id": "i0", "type": "reasoning", "text": ""}}}}))
    print(json.dumps({{"type": "item.completed", "item": {{"id": "i1", "type": "agent_message", "text": "Смотрю."}}}}))
    print(json.dumps({{"type": "item.started", "item": {{"id": "i2", "type": "command_execution", "command": "ls"}}}}))
    print(json.dumps({{"type": "item.completed", "item": {{"id": "i2", "type": "command_execution", "command": "ls", "exit_code": 0}}}}))
    print(json.dumps({{"type": "item.completed", "item": {{"id": "i3", "type": "agent_message", "text": "Ответ: " + prompt[:20]}}}}))
    print(json.dumps({{"type": "turn.completed", "usage": {{}}}}))
"""
g = BIN / "codex"
g.write_text(FAKE)
g.chmod(g.stat().st_mode | stat.S_IEXEC)
os.environ["VG_CODEX"] = str(g)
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
    codex_cc.fold({"type": "thread.started", "thread_id": "abc"}, acc)
    codex_cc.fold({"type": "item.started", "item": {"type": "command_execution"}}, acc)
    assert acc["session_id"] == "abc" and acc["action"] == "Терминал"
    codex_cc.fold({"type": "item.completed", "item": {"type": "agent_message", "text": "a"}}, acc)
    codex_cc.fold({"type": "item.completed", "item": {"type": "agent_message", "text": "b"}}, acc)
    assert acc["text"] == "a\n\nb"
    codex_cc.fold({"type": "turn.failed", "error": {"message": "boom"}}, acc)
    assert acc["error"] == "boom"


def test_engines_prefs():
    prefs.save_engines({"claude": True, "lai": True, "grok": False, "codex": True})
    keys = [e["key"] for e in cc._engines_public()["engines"]]
    assert "codex" in keys and "grok" not in keys, keys
    # only Codex: CC stays, the others are gone from the tabs; the stored engine falls back to Codex
    prefs.save_engines({"claude": False, "lai": False, "grok": False, "codex": True})
    ep = cc._engines_public()
    assert [e["key"] for e in ep["engines"] if e["key"] != "img"] == ["codex"], ep["engines"]
    assert cc.public(cc.load())["settings"]["engine"] == "codex"
    r = C.post("/cc/api/send", json={"text": "к клоду", "engine": "claude"}).get_json()
    assert not r["ok"] and "выключен" in r["error"]
    # all engines off -> CC mode is off
    prefs.save_engines({"codex": False})
    assert prefs.load()["modes"]["cc"] is False
    # gear API
    d = C.post("/api/prefs", json={"engines": {"codex": True, "claude": True}}).get_json()
    assert d["engines"]["codex"] and d["engines"]["claude"] and d["modes"]["cc"]
    # setup: choosing LAI + Codex turns on exactly those engines
    r = C.post("/api/setup/modes", json={"modes": ["lai", "codex", "vd"]}).get_json()
    assert r["ok"] and r["engines"] == {"claude": False, "lai": True, "grok": False, "codex": True}, r
    print("engines prefs ok")


def test_turns():
    prefs.save_engines({"claude": True, "lai": True, "grok": True, "codex": True})
    codex_cc._st.update(v=None, t=0)
    assert codex_cc.logged_in(force=True)
    C.post("/cc/api/settings", json={"engine": "codex"})
    r = C.post("/cc/api/send", json={"text": "здравствуй"}).get_json()
    assert r["ok"], r
    cid = r["chat"]["id"]
    assert r["chat"]["engine"] == "codex" and r["chat"]["status_text"] == cc.WAITING_CODEX
    c = wait_done(cid)
    assert c["status"] == "done" and c["session_id"] == "t-1", c
    m = cc.messages(cid)
    assert m[-1]["text"] == "Смотрю.\n\nОтвет: здравствуй", m[-1]
    a, prompt = [x for x in calls() if x[0] and x[0][0] == "exec"][-1]
    assert "--json" in a and "resume" not in a and prompt.startswith("здравствуй")
    C.post("/cc/api/send", json={"chat": cid, "text": "ещё"})
    wait_done(cid)
    a, prompt = [x for x in calls() if x[0] and x[0][0] == "exec"][-1]
    assert a[:2] == ["exec", "resume"] and "t-1" in a and prompt.startswith("ещё"), a
    C.post("/cc/api/send", json={"chat": cid, "text": "сломайся"})
    c = wait_done(cid)
    assert c["status"] == "error" and "Codex не подключён" in c["status_text"], c
    js = (T.ROOT / "app" / "static" / "cc.js").read_text()
    assert 'codex: "Codex"' in js and "cliModelMenu" in js
    print("codex turns ok")


def test_own_projects():
    """Every AI has its own projects: untagged (older) ones are Claude Code's; switching AI restores its selection."""
    prefs.save_engines({"claude": True, "lai": True, "grok": True, "codex": True})
    C.post("/cc/api/settings", json={"engine": "claude"})
    s = cc.load()
    claude_proj = s["settings"]["project"]
    assert claude_proj and cc.proj_engine(cc._proj(s, claude_proj)) == "claude"
    C.post("/cc/api/settings", json={"engine": "codex"})
    st = cc.load()["settings"]
    assert st["project"] is None, st                       # Claude's project is not Codex's
    d = Path(tempfile.mkdtemp()) / "кодекс-проект"
    d.mkdir()
    r = C.post("/cc/api/project", json={"name": "Кодекс", "path": str(d)}).get_json()
    if not r.get("ok"):
        r = C.post("/cc/api/project", json={"name": str(d)}).get_json()
    pid = next(p["id"] for p in cc.load()["projects"] if p.get("engine") == "codex")
    C.post("/cc/api/settings", json={"project": pid})
    C.post("/cc/api/settings", json={"engine": "claude"})
    assert cc.load()["settings"]["project"] == claude_proj
    C.post("/cc/api/settings", json={"engine": "codex"})
    assert cc.load()["settings"]["project"] == pid
    # a new codex chat never lands in Claude's project
    codex_cc.logged_in(force=True)                         # the «сломайся» turn above marked it signed out
    r =C.post("/cc/api/send", json={"text": "x", "project": claude_proj}).get_json()
    assert r["ok"] and r["chat"]["project"] is None, r
    js = (T.ROOT / "app" / "static" / "cc.js").read_text()
    assert '(p.engine || "claude") === engNow()' in js
    print("own projects ok")


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
    print("all ok")
