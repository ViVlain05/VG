"""One list of Claude Code chats for VG and the Claude app: python tests/test_mirror.py (no VM, no network)."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="vg-mirror-")
os.environ["HOME"] = os.environ["USERPROFILE"] = HOME
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import cc, cc_mirror, cc_win, ve_llm  # noqa: E402

SID, APP, CWD = "11111111-2222-3333-4444-555555555555", "local_aaaa", "C:\\Users\\x\\Music\\VG"
cc.AUTO_RUN = False


def row(uid, par, ty, content=None, **kw):
    o = {"uuid": uid, "parentUuid": par, "type": ty, "timestamp": kw.pop("ts", "2026-12-25T10:00:00.000Z"), **kw}
    if content is not None:
        o["message"] = {"role": ty, "content": content}
    return o


def talk(rows):
    p = Path(HOME) / ".claude" / "projects" / "C--x"
    p.mkdir(parents=True, exist_ok=True)
    f = p / (SID + ".jsonl")
    f.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return f


def test_reading():
    cc_win.PROJECTS = str(Path(HOME) / ".claude" / "projects")
    cc_win.CACHE = str(Path(HOME) / "cache")
    human = {"origin": {"kind": "human"}}
    rows = [row("u1", None, "user", "<system-reminder>x</system-reminder>\nпривет", **human),
            row("a1", "u1", "assistant", [{"type": "text", "text": "Смотрю."}]),
            row("t1", "a1", "assistant", [{"type": "tool_use", "name": "Read", "input": {}}]),
            row("r1", "t1", "user", [{"type": "tool_result", "content": "секретный вывод"}]),
            row("q1", "r1", "attachment", attachment={"type": "queued_command", "prompt": "и ещё", "origin": {"kind": "human"}}),
            row("a2", "q1", "assistant", [{"type": "text", "text": "Готово."}]),
            row("a2b", "a2", "assistant", [{"type": "text", "text": "Всё."}]),
            row("n1", "a2b", "user", "<task-notification>done</task-notification>", origin={"kind": "task-notification"}),
            row("a3", "n1", "assistant", [{"type": "text", "text": "Фон закончен."}]),
            row("x1", "a3", "user", "брошенная ветка", **human),
            row("u2", "a3", "user", '@"\\\\Mac\\Home\\Фото\\1.jpg" глянь', **human),
            row("e1", "u2", "assistant", [{"type": "text", "text": "Failed to authenticate"}], isApiErrorMessage=True),
            row("s1", "u2", "assistant", [{"type": "text", "text": "побочное"}], isSidechain=True)]
    f = talk(rows)
    t = cc_win.Talk(SID)
    assert t.update() and not t.update()
    m, act = t.messages()
    assert [(x["role"], x["text"]) for x in m] == [("user", "привет"), ("assistant", "Смотрю."), ("user", "и ещё"),
        ("assistant", "Готово.\n\nВсё."), ("assistant", "Фон закончен."), ("user", "глянь")], m
    assert m[-1]["files"] == ["\\\\Mac\\Home\\Фото\\1.jpg"] and act == ""
    assert cc_mirror.mac_path(m[-1]["files"][0]) == str(cc.HOME / "Фото/1.jpg")
    t.keep()
    # a compaction keeps the thread; a half-written last line waits
    more = json.dumps(row("c1", None, "system", logicalParentUuid="u2")) + "\n" + \
        json.dumps(row("c2", "c1", "user", "summary", isCompactSummary=True)) + "\n" + \
        json.dumps(row("t2", "c2", "assistant", [{"type": "tool_use", "name": "Bash", "input": {}}])) + "\n"
    half = json.dumps(row("a9", "t2", "assistant", [{"type": "text", "text": "Ок"}]))
    with open(f, "a", encoding="utf-8") as h:
        h.write(more + half[:20])
    t = cc_win.Talk(SID)                    # a restart: goes on from the cache
    assert t.off > 0 and t.update()
    m, act = t.messages()
    assert len(m) == 6 and act == "Bash", (len(m), act)
    with open(f, "a", encoding="utf-8") as h:
        h.write(half[20:] + "\n")
    t.update()
    assert t.messages()[0][-1]["text"] == "Ок"
    assert cc_win.split_files("текст\n\nФайлы:\n\\\\Mac\\Home\\a b.mp4") == ("текст", ["\\\\Mac\\Home\\a b.mp4"])
    assert cc_win.typed("<command-name>/compact</command-name>") == ""


def index(**kw):
    r = {"app_id": APP, "sid": SID, "title": "Чат", "cwd": CWD, "archived": False, "model": "claude-opus-5-6", "effort": "xhigh",
         "created": 1000, "updated": 2000, "status": "idle", "act": "", "rev": "r1", "prior": []}
    r.update(kw)
    return r


def put(rev, msgs):
    d = cc_mirror.folder()
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{APP}.json").write_text(json.dumps({"rev": rev, "msgs": msgs}, ensure_ascii=False), encoding="utf-8")


def msg(k, role, text, ts):
    return {"key": k, "role": role, "text": text, "ts": ts, **({"files": []} if role == "user" else {})}


def only():
    s = cc.load()
    assert len(s["chats"]) == 1, s["chats"]
    return s["chats"][0]


def test_apply():
    one = [msg("k1", "user", "привет", 2000), msg("k2", "assistant", "здравствуй", 2001)]
    put("r1", one)
    assert not cc_mirror.apply([index()])
    c = only()
    assert c["title"] == "Чат" and c["session_id"] == SID and c["effort"] == "extra" and c["device"] == "mac" and c["status"] == "done"
    p = next(x for x in cc.load()["projects"] if x["id"] == c["project"])
    assert p["path"] == CWD and p["name"] == "VG"
    assert cc_mirror.apply([index()]) is False and only()["id"] == c["id"]
    # the app works: seen here; then it is done
    cc_mirror.apply([index(status="busy", act="Read")])
    assert only()["status"] == "running" and "приложении" in only()["run"]["action"] and cc_mirror.busy(only()) and not cc.busy()
    cc_mirror.apply([index()])
    assert only()["status"] == "done" and not only()["run"]
    # a message typed in VG waits: the app's news does not touch the chat until it is over
    s = cc.load()
    ms = cc.messages(c["id"]) + [{"id": "mine", "role": "user", "text": "из VG", "files": ["/tmp/a.png"], "ts": 3000}]
    cc.save_messages(c["id"], ms)
    s["chats"][0].update(pending="mine", status="waiting_backend")
    cc.save(s)
    three = one + [msg("k3", "user", "из VG", 3001), msg("k4", "assistant", "шаг\n\nответ", 3005)]
    put("r2", three)
    assert cc_mirror.apply([index(rev="r2")]) and len(cc.messages(c["id"])) == 3
    s = cc.load()
    s["chats"][0].update(pending=None, status="done", updated=3006)
    cc.save(s)
    cc.save_messages(c["id"], ms + [{"id": "ans", "role": "assistant", "text": "ответ", "ts": 3006, "media": [1]}])
    assert not cc_mirror.apply([index(rev="r2")])
    got = cc.messages(c["id"])
    assert [m["text"] for m in got] == ["привет", "здравствуй", "из VG", "шаг\n\nответ"], got
    assert got[2]["id"] == "mine" and got[2]["files"] == ["/tmp/a.png"] and got[3]["media"] == [1]
    # what never reached Claude stays; the talk going on in the app clears an old error
    s = cc.load()
    s["chats"][0].update(status="error", status_text="Claude не ответил", updated=4000)
    cc.save(s)
    cc.save_messages(c["id"], got + [{"id": "lost", "role": "user", "text": "потерялось", "files": [], "ts": 4000}])
    put("r3", three + [msg("k5", "assistant", "ещё", 3100)])
    cc_mirror.apply([index(rev="r3")])
    assert cc.messages(c["id"])[-1]["id"] == "lost" and only()["status"] == "error"
    put("r4", three + [msg("k6", "user", "в приложении", 5000)])
    cc_mirror.apply([index(rev="r4", title="Новое имя")])
    assert only()["status"] == "done" and only()["title"] == "Новое имя" and cc.messages(c["id"])[-1]["text"] == "в приложении"
    # another session of the same chat after a rewind in the app; archive follows; a name given in VG stays
    s = cc.load()
    s["chats"][0]["title"] = "Моё"
    cc.save(s)
    put("r5", three)
    cc_mirror.apply([index(rev="r5", sid=SID.replace("1", "9"), prior=[SID], title="Новое имя")])
    assert only()["session_id"].startswith("9") and only()["title"] == "Моё"
    cc_mirror.apply([index(rev="", archived=True, title="Новое имя")])
    assert only()["archived"] is True
    # deleted in VG: does not come back, and the app's file is left alone
    s = cc.load()
    cc_mirror.drop(s["chats"])
    assert cc.queue_ops(s["chats"], "delete") == 0
    s["chats"] = []
    cc.save(s)
    cc_mirror.apply([index(rev="r5")])
    assert cc.load()["chats"] == []


def test_old_import():
    """A chat brought over once (before the mirror) is recognised by its session, not doubled."""
    s = cc.load()
    s["chats"] = [{"id": "old", "title": "VG", "project": None, "cwd": "C:\\deep\\er", "engine": "claude", "device": "mac",
                   "session_id": SID, "imported": "windows", "status": "done", "updated": 100}]
    cc.save(s)
    cc.save_messages("old", [])
    (cc_mirror.dropped_file()).unlink()
    put("r1", [msg("k1", "user", "привет", 2000)])
    cc_mirror.apply([index(sid=SID.replace("1", "7"), prior=[SID])])
    assert only()["id"] == "old" and only()["cwd"] == CWD and len(cc.messages("old")) == 1


def test_turn_gate():
    calls = []
    cc_mirror.available = lambda: True
    cc_mirror._tool = lambda vm, *a, **k: calls.append(a) or ans[0]
    ans = ["busy"]
    c = {"id": "c", "session_id": SID, "cwd": CWD}
    assert "приложение" in cc_mirror.before(c, "vm")
    ans[0] = "freed"
    assert cc_mirror.before(c, "vm") is None and calls[-1] == ("free", SID)
    ans[0] = ""                             # Windows did not answer: the turn itself will say what is wrong
    assert cc_mirror.before(c, "vm") is None
    ans[0] = "failed"                       # no answer from Windows: better wait than split the talk in two
    assert cc_mirror.before(c, "vm")
    n = len(calls)
    assert cc_mirror.before({**c, "cwd": "/Users/x"}, "vm") is None and cc_mirror.before({**c, "session_id": None}, "vm") is None
    assert len(calls) == n
    s = cc.load()
    s["chats"] = [{"id": "new", "session_id": SID, "cwd": CWD, "engine": "claude", "device": "mac", "status": "done"}]
    cc.save(s)
    ans[0] = "ok"
    cc_mirror.after("new", "vm")
    cc_mirror.after("new", "vm")
    assert [a for a in calls[n:]] == [("open", SID)] and only()["app_open"]


def test_queue():
    """Windows is off: everything typed waits, then goes as one turn per chat, in order."""
    from flask import Flask
    app = Flask("t")
    app.register_blueprint(cc.bp, url_prefix="/cc")
    web = app.test_client()
    s = cc.load()
    s["chats"] = []
    pid = next(p["id"] for p in s["projects"] if p["path"] == CWD)
    cc.save(s)
    cc._ensure_waiter = lambda: None
    ve_llm.vm_pick = lambda name=None: {"name": "w", "state": "stopped"}
    cc.AUTO_RUN = True

    def send(text, chat=None, files=()):
        r = web.post("/cc/api/send", json={"text": text, "chat": chat, "files": list(files), "project": pid, "engine": "claude"}).get_json()
        assert r["ok"], r
        cc._running[r["chat"]["id"]].join(5)
        return r["chat"]["id"]
    a = send("один", files=["/tmp/1.png"])
    send("два", a)
    send("три", a, ["/tmp/3.png"])
    b = send("другой чат")
    for x in (a, b):
        c = cc._chat(cc.load(), x)
        assert c["status"] == "waiting_backend" and c["wait"] == "vm_off" and c["pending"], c
    c = cc._chat(cc.load(), a)
    ms = cc.messages(a)
    got = cc._with_history(c, ms[-1])
    assert got["text"] == "один\n\nдва\n\nтри" and got["files"] == ["/tmp/1.png", "/tmp/3.png"], got
    assert [m["text"] for m in ms] == ["один", "два", "три"]
    # one more typed at the very start of the turn: it waits for the next, without what is already going
    r = cc.new_run()
    r["msg"] = ms[-1]["id"]
    send("четыре", a)
    cc._update_chat(a, lambda x: cc._begin(x, r))
    c = cc._chat(cc.load(), a)
    assert c["status"] == "running" and c["pending"] == cc.messages(a)[-1]["id"] and c["wait"] == "turn"
    assert cc._with_history(c, cc.messages(a)[-1])["text"] == "четыре"
    # the app shows the three as one; here they stay three, with their files
    cc_mirror.folder().mkdir(parents=True, exist_ok=True)
    m = cc_mirror.merge(ms, [msg("k", "user", "один\n\nдва\n\nтри", 9e9), msg("l", "assistant", "ок", 9e9 + 1)])
    assert [x["text"] for x in m] == ["один", "два", "три", "ок"] and m[2]["files"] == ["/tmp/3.png"], m
    # Windows is back: every chat goes
    ve_llm.vm_pick = lambda name=None: {"name": "w", "state": "running"}
    ve_llm.gate = lambda **k: (True, "CA")
    assert cc._wait_ready("vm_off") and cc._wait_ready("turn")
    cc_mirror.signed_out()
    assert not cc._wait_ready("login")
    cc.AUTO_RUN = False


def test_subchats():
    a, b = SID.replace("1", "5"), SID.replace("1", "6")
    put("p1", [msg("p", "user", "основа", 1), msg("q", "assistant", "ответ основы", 2)])
    d = cc_mirror.folder()
    for i in ("local_up", "local_kid"):
        (d / f"{i}.json").write_text(json.dumps({"rev": "p1", "msgs": [msg("p", "user", "основа", 1), msg("q", "assistant", "ответ основы", 2)]}))
    up, kid = index(app_id="local_up", sid=a, rev="p1", title="Zhenya"), index(app_id="local_kid", sid=b, rev="p1", title="Белки", parent="local_up")
    cc_mirror.apply([kid, up])
    by = {c.get("app_id"): c for c in cc.load()["chats"]}
    assert by["local_kid"]["parent"] == by["local_up"]["id"] and not by["local_up"].get("parent")
    from app import server
    r = server.create_app().test_client().post("/cc/api/send", json={"chat": None, "parent": by["local_up"]["id"], "text": "вопрос"}).get_json()
    c = r["chat"]
    assert c["parent"] == by["local_up"]["id"] and c["cwd"] == by["local_up"]["cwd"] and c["project"] == by["local_up"]["project"], r
    sent = cc._with_history(c, r["messages"][-1])["text"]
    assert "ответ основы" in sent and sent.endswith("вопрос") and sent.startswith("<system-reminder>")
    assert cc._with_history({**c, "session_id": "x"}, r["messages"][-1])["text"] == "вопрос"


if __name__ == "__main__":
    ve_llm.STAGE = Path(HOME) / ".vg_llm"
    for f in (test_reading, test_apply, test_old_import, test_turn_gate, test_queue, test_subchats):
        t = time.time()
        f()
        print("ok", f.__name__, f"{time.time() - t:.2f}s")
