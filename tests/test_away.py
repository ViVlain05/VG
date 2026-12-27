"""Work with Windows switched off: copies of folders both ways, the end of a conversation, the way back (app/cc_carry.py,
app/cc_away.py).  No network, no VM.  Run:  python tests/test_away.py"""
import json, os, sys, tempfile, time
from pathlib import Path
T = Path(tempfile.mkdtemp(prefix="vgaway"))
os.environ["HOME"] = str(T)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import cc_carry as K  # noqa: E402
from app import cc, cc_away as A, cc_mirror, bridge  # noqa: E402

OLD = time.time() - 1000


def put(p, text, t=OLD):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    os.utime(p, (t, t))


def pair(n):
    return T / n / "w", T / n / "m", {}


def go(w, m, st, **k):
    return K.sync(str(w), str(m), st, str(T / "tw"), str(T / "tm"), **k)


def test_sync():
    w, m, st = pair("s1")
    put(w / "a.txt", "1"); put(w / "д" / "й.txt", "2"); put(w / "node_modules" / "x.js", "no"); put(w / ".git" / "HEAD", "no")
    assert go(w, m, st)["copied"] == 2 and (m / "д" / "й.txt").read_text() == "2" and not (m / "node_modules").exists() and not (m / ".git").exists()
    assert go(w, m, st) == {"copied": 0, "left": 0, "conflicts": 0, "trashed": 0}
    put(m / "a.txt", "mac", OLD + 50); put(m / "new.txt", "n")                   # work on the Mac
    assert go(w, m, st)["copied"] == 2 and (w / "a.txt").read_text() == "mac" and (w / "new.txt").read_text() == "n"
    put(w / "a.txt", "win2", OLD + 100); put(m / "a.txt", "mac2!", OLD + 200)      # both
    r = go(w, m, st)
    assert r["conflicts"] == 1 and (w / "a.txt").read_text() == (m / "a.txt").read_text() == "mac2!"
    assert [p.read_text() for p in w.glob("a (из Windows*")] == ["win2"]
    go(w, m, st)
    assert [p.read_text() for p in m.glob("a (из Windows*")] == ["win2"]
    (m / "new.txt").unlink()
    assert go(w, m, st)["trashed"] == 1 and not (w / "new.txt").exists() and list((T / "tw").rglob("new.txt"))
    (w / "д" / "й.txt").unlink(); put(m / "д" / "й.txt", "changed", OLD + 300)      # deleted here, edited there: the edit wins
    go(w, m, st)
    assert (w / "д" / "й.txt").read_text() == "changed"
    put(w / "fresh.txt", "x", time.time())
    assert go(w, m, st)["left"] == 1 and not (m / "fresh.txt").exists()


def test_sync_mishaps():
    w, m, st = pair("s2")
    for i in range(100):
        put(w / f"{i}.txt", str(i))
    go(w, m, st)
    for i in range(60):
        (m / f"{i}.txt").unlink()
    r = go(w, m, st)
    assert r["trashed"] == 0 and r["copied"] == 60 and len(list(w.iterdir())) == 100 == len(list(m.iterdir()))
    import shutil
    shutil.rmtree(m); go(w, m, st)
    assert len(list(m.iterdir())) == 100
    shutil.rmtree(w)
    assert not any(go(w, m, st).values()) and len(list(m.iterdir())) == 100
    w, m, st = pair("s3")
    put(w / "s.md", "win"); go(w, m, st, oneway=True); put(m / "s.md", "edited", OLD + 9); put(m / "mine.md", "m")
    go(w, m, st, oneway=True)
    assert (w / "s.md").read_text() == "win" == (m / "s.md").read_text() and not (w / "mine.md").exists()


def row(u, par, role, text, **k):
    return {"uuid": u, "parentUuid": par, "type": role, "message": {"role": role, "content": text}, "timestamp": "2026-12-25T10:00:00Z", "cwd": "C:\\X", **k}


def test_tail_and_back():
    p = T / "p" / "slug" / "s.jsonl"
    p.parent.mkdir(parents=True)
    img = [{"type": "image", "source": {"type": "base64", "data": "A" * 9000}}, {"type": "text", "text": "вот"}]
    rows = [row("1", None, "user", "old"), {"type": "system", "subtype": "compact_boundary", "uuid": "2", "parentUuid": None, "timestamp": "x"},
            row("3", "2", "user", "про \"compact_boundary\""), row("4", "3", "user", img), row("5", "4", "assistant", "ok", isSidechain=True), row("6", "4", "assistant", "end")]
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))
    cut = K.last_boundary(str(p))
    out, base, ts = K.tail(str(p), cut)
    assert [json.loads(x)["uuid"] for x in out] == ["2", "3", "4", "6"] and base == "6" and "AAAA" not in "".join(out)
    size = p.stat().st_size
    assert K.last_boundary(str(p), size, cut) == cut
    new = [row("7", "6", "user", "дальше", cwd="/home/x"), row("8", "7", "assistant", "готово", cwd="/home/x")]
    d = {"sid": "s", "base": "6", "cwd": "C:\\Users\\me\\Music\\X", "lines": new}
    assert K.bring_back(json.loads(json.dumps(d)), str(p), str(T / "p")) == "ok"
    got = [json.loads(x) for x in p.read_text().splitlines()]
    assert [g.get("uuid") for g in got] == list("12345678") and got[-1]["cwd"].endswith("Music\\X") and p.read_bytes()[:size].count(b"\n") == 6
    assert K.bring_back(json.loads(json.dumps(d)), str(p), "") == "ok" and len(p.read_text().splitlines()) == 8        # twice = once
    assert K.bring_back({**d, "lines": [row("9", "6", "user", "z")]}, str(p), "") == "split" and len(p.read_text().splitlines()) == 8
    assert K.bring_back({**d, "sid": "n", "base": None}, None, str(T / "p")) == "ok" and (T / "p" / "C--Users-me-Music-X" / "n.jsonl").exists()


def test_roots():
    h = T / "win"
    for x in ("Music/A", "Music/A/in", "Music/B", "AppData/Local/Temp", "Music"):
        (h / x).mkdir(parents=True, exist_ok=True)
    old, K.HOME = K.HOME, str(h)
    try:
        r = [x for x in K.roots([str(h / x) for x in ("Music/A", "Music/A/in", "Music/B", "AppData/Local/Temp", "Music", "nope/x")] + [str(h), "/etc"], str(T))]
    finally:
        K.HOME = old
    assert [x["name"] for x in r if not x.get("extra")] == ["A", "B"] and r[-1]["oneway"], r


def test_chat():
    """A Windows chat goes on without Windows and comes home."""
    vm, sent, server = {"on": False}, [], {}
    A._vm_on = lambda: vm["on"]; A.able = lambda: True; cc_mirror.available = lambda: True
    D = A.folder(); (D / "tail").mkdir(parents=True)
    win = "C:\\Users\\me\\Music\\X"
    (T / "VG-projects" / "X").mkdir(parents=True)
    (D / "carry.json").write_text(json.dumps({"folders": [{"name": "X", "win": win, "mac": "\\\\Mac\\Home\\VG-projects\\X", "ready": True}]}))
    A._c["t"] = 0
    assert A.to_mac(win + "\\a\\b.txt") == str(T / "VG-projects/X/a/b.txt") and A.to_mac(win.lower() + "yz") == win.lower() + "yz"
    assert A.to_mac("/tmp/x") == "/tmp/x" and bridge._path(win) == T / "VG-projects" / "X"
    base = [row("1", None, "user", "a"), row("2", "1", "assistant", "b")]
    (D / "tail" / "s1.jsonl").write_text("".join(json.dumps(r) + "\n" for r in base))
    (D / "tail" / "s1.json").write_text(json.dumps({"base": "2", "ts": "2026-12-25T10:00:00Z"}))
    with cc._lock:
        s = cc.load()
        s["chats"].append({"id": "c1", "title": "T", "cwd": win, "engine": "claude", "device": "mac", "session_id": "s1", "app_id": "local_1", "status": "done"})
        cc.save(s)
    chat = lambda: cc._chat(cc.load(), "c1")
    assert A.use(chat()) and not A.use({**chat(), "cwd": "C:\\Users\\me\\Music\\Other"})
    A._put = lambda cid, sid, p: (sent.append(sid), server.update({sid: [json.loads(x) for x in p.read_text().splitlines()]}))
    A._get = lambda cid, sid: server.get(sid)
    c, note, before = A.take(chat())
    assert sent == ["s1"] and str(T / "VG-projects/X") in note and win in note and before == "" and c["away"]["base"] == "2"
    server["s1"] += [row("3", "2", "user", "c"), row("4", "3", "assistant", "d")]
    assert A.collect("c1")
    A.take(chat()); assert sent == ["s1"]                                   # the second message: nothing is sent again
    server["s1"] += [row("5", "4", "user", "e"), row("6", "5", "assistant", "f")]
    A.collect("c1")
    vm["on"] = True
    assert not A.use(chat()) and "Переношу ответы" in A.home(chat())
    b = json.loads((D / "back" / "s1.json").read_text())
    assert [x["uuid"] for x in b["lines"]] == ["3", "4", "5", "6"] and b["base"] == "2" and b["cwd"] == win
    assert cc_mirror._mine(cc, chat())
    (D / "back" / "s1.done").write_text(json.dumps({"r": "ok", "t": b["t"]})); (D / "back" / "s1.json").unlink()
    assert "файлы" in A.home(chat())
    cj = json.loads((D / "carry.json").read_text()); cj["req"] = json.loads((D / "sync_req.json").read_text())
    (D / "carry.json").write_text(json.dumps(cj)); A._c["t"] = 0
    assert A.home(chat()) is None and "away" not in chat() and chat()["app_id"] == "local_1" and not list((D / "hold").iterdir())
    # said something in Windows too: two chats
    vm["on"] = False; A.take(chat()); A.collect("c1"); vm["on"] = True; A.home(chat())
    t = json.loads((D / "back" / "s1.json").read_text())["t"]
    (D / "back" / "s1.json").unlink(); (D / "back" / "s1.done").write_text(json.dumps({"r": "split", "t": t}))
    A.home(chat()); cj["req"] = t; (D / "carry.json").write_text(json.dumps(cj)); A._c["t"] = 0
    assert A.home(chat()) is None and "app_id" not in chat() and chat()["title"].endswith("(без Windows)") and chat()["rehist"]
    # the server didn't answer after a turn: the message waits, nothing is lost
    vm["on"] = False; A.take({**chat(), "session_id": "s1"}); get, A._get = A._get, lambda *a: None
    assert not A.collect("c1"); vm["on"] = True
    assert "Жду сервер" in A.home(chat()); A._get = get
    assert "Переношу" in A.home(chat())


for n, f in list(globals().items()):
    if n.startswith("test_") and __name__ == "__main__":
        f(); print("ok", n)
if __name__ == "__main__":
    print("all ok"); os._exit(0)
