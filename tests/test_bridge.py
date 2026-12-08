"""The bridge (Claude on the server, hands on this computer) + chat replies / quotes / edits (Dima, 2026-12-07).
Run: .venv/bin/python tests/test_bridge.py"""
import base64, json, os, sys, tempfile
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="vgbr")
os.environ["HOME"] = HOME
_sup = Path(HOME) / "Library" / "Application Support" / "VG"
_sup.mkdir(parents=True, exist_ok=True)
(_sup / "setup.json").write_text('{"done": true, "owner": true}')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flask import Flask  # noqa: E402
from app import bridge, cc  # noqa: E402

bridge.HOME = Path(HOME)
bridge.CFG = Path(HOME) / ".config" / "vg" / "bridge.json"
cc.AUTO_RUN = False
app = Flask(__name__)
app.register_blueprint(cc.bp, url_prefix="/cc")
app.register_blueprint(bridge.bp)
C = app.test_client()


def test_toggle_and_info():
    assert C.get("/api/bridge").get_json()["on"] is False and bridge.info() is None
    assert C.post("/api/bridge", json={"on": True}).get_json()["on"] is True
    i = bridge.info()
    assert i["os"] in ("mac", "windows", "linux") and i["home"] == HOME and i["name"]
    C.post("/api/bridge", json={"on": False})


def test_execute_tools():
    d = Path(HOME) / "work"
    r = bridge.execute("write_file", {"path": str(d / "a.txt"), "content": "один\nдва\nтри\n"})
    assert r["ok"] and (d / "a.txt").read_text(encoding="utf-8") == "один\nдва\nтри\n"
    r = bridge.execute("read_file", {"path": str(d / "a.txt"), "offset": 2, "limit": 1})
    assert r["ok"] and "два" in r["text"] and "один" not in r["text"]
    r = bridge.execute("list_dir", {"path": str(d)})
    assert r["ok"] and "a.txt" in r["text"]
    r = bridge.execute("run", {"command": "echo привет", "cwd": str(d)})
    assert r["ok"] and "привет" in r["text"] and "[код выхода 0]" in r["text"]
    r = bridge.execute("run", {"command": "exit 3"})
    assert not r["ok"] and "[код выхода 3]" in r["text"]
    assert not bridge.execute("read_file", {"path": str(d / "нет.txt")})["ok"]
    (d / "b.bin").write_bytes(b"\0\1\2" * 10)
    assert "upload_to_server" in bridge.execute("read_file", {"path": str(d / "b.bin")})["text"]
    r = bridge.execute("upload_to_server", {"path": str(d / "b.bin")}, upload=lambda p: "b.bin")
    assert r["ok"] and r["name"] == "b.bin"
    assert not bridge.execute("rm_rf", {})["ok"]


def test_session_send_file():
    got = []
    s = bridge.Session(got.append)
    dest = Path(HOME) / "Downloads"
    dest.mkdir(exist_ok=True)
    data = os.urandom(3000)
    assert s.handle({"type": "vg_bridge", "id": "f1", "tool": "send_to_computer", "input": {"dest": str(dest), "name": "out.mp4", "size": 3000}})
    for i in range(0, 3000, 1000):
        s.handle({"type": "vg_bridge_data", "id": "f1", "b64": base64.b64encode(data[i:i + 1000]).decode()})
    s.handle({"type": "vg_bridge_data", "id": "f1", "end": True})
    import time
    for _ in range(50):
        if got:
            break
        time.sleep(0.05)
    assert got and got[0]["ok"] and (dest / "out.mp4").read_bytes() == data
    assert not s.handle({"type": "assistant", "message": {}})


FAKE_PC = r'''
import json, sys
req = json.loads(sys.stdin.readline())
assert req["bridge"]["os"] in ("mac", "windows", "linux")
print(json.dumps({"type": "system", "subtype": "init", "session_id": "s-br"}), flush=True)
print(json.dumps({"type": "vg_bridge", "id": "q1", "tool": "run", "input": {"command": "echo с-компа"}}), flush=True)
ans = json.loads(sys.stdin.readline())["bridge"]
assert ans["id"] == "q1"
print(json.dumps({"type": "result", "subtype": "success", "result": "получил: " + ans["text"].splitlines()[0], "session_id": "s-br"}), flush=True)
'''


def test_pc_turn_with_bridge():
    from app import pc_remote
    cc.PC_SSH = [sys.executable, "-c", FAKE_PC]
    pc_remote.health = lambda max_age=10.0: {"online": True, "cc": {"installed": True, "ok": True}}
    C.post("/api/bridge", json={"on": True})
    s = cc.load()
    c = {"id": cc._id("c"), "title": "t", "project": None, "cwd": HOME, "engine": "claude", "device": "pc",
         "model": cc.DEFAULT_MODEL, "effort": "high", "ultra": False, "created": 1, "updated": 1, "session_id": None,
         "status": "waiting_backend", "status_text": "", "run": None}
    s["chats"].append(c)
    cc.save(s)
    m = {"id": cc._id("m"), "role": "user", "text": "что у меня в папке?", "files": [], "ts": 1}
    cc.save_messages(c["id"], [m])
    cc._update_chat(c["id"], lambda x: x.update(pending=m["id"]))
    assert cc.run_turn_pc(c["id"]) == "получил: с-компа"
    C.post("/api/bridge", json={"on": False})


def _chat_with(msgs):
    s = cc.load()
    c = {"id": cc._id("c"), "title": "t", "project": None, "cwd": HOME, "engine": "claude", "device": "mac",
         "model": cc.DEFAULT_MODEL, "effort": "high", "ultra": False, "created": 1, "updated": 1, "session_id": "sess-1",
         "status": "done", "status_text": "", "run": None}
    s["chats"].append(c)
    cc.save(s)
    cc.save_messages(c["id"], msgs)
    return c


def test_reply_and_quote():
    c = _chat_with([{"id": "m1", "role": "user", "text": "сделай план", "files": [], "ts": 1},
                    {"id": "m2", "role": "assistant", "text": "1. Снять\n2. Смонтировать\n3. Сдать", "ts": 2}])
    r = C.post("/cc/api/send", json={"chat": c["id"], "text": "подробнее про это", "reply": {"id": "m2", "quote": "2. Смонтировать"}}).get_json()
    last = r["messages"][-1]
    assert last["text"] == "подробнее про это" and last["reply"]["quote"] == "2. Смонтировать" and last["reply"]["role"] == "assistant"
    sent = cc._with_history(cc._chat(cc.load(), c["id"]), last)["text"]
    assert "> 2. Смонтировать" in sent and sent.endswith("подробнее про это") and "Снять" not in sent
    r = C.post("/cc/api/send", json={"chat": c["id"], "text": "и это", "reply": {"id": "m2"}}).get_json()
    sent = cc.compose(cc._chat(cc.load(), c["id"]), r["messages"][-1])["text"]
    assert "> 1. Снять" in sent and "> 3. Сдать" in sent and "твоё сообщение" in sent
    r = C.post("/cc/api/send", json={"chat": c["id"], "text": "без ответа", "reply": {"id": "нет"}}).get_json()
    assert "reply" not in r["messages"][-1]


def test_edit_resends_with_history():
    c = _chat_with([{"id": "m1", "role": "user", "text": "привет", "files": [], "ts": 1},
                    {"id": "m2", "role": "assistant", "text": "здравствуй", "ts": 2},
                    {"id": "m3", "role": "user", "text": "сделай 3 рилса", "files": [], "ts": 3},
                    {"id": "m4", "role": "assistant", "text": "готово, 3 рилса", "ts": 4}])
    r = C.post(f"/cc/api/chat/{c['id']}/edit", json={"mid": "m3", "text": "сделай 5 рилсов"}).get_json()
    assert r["ok"], r
    ms = r["messages"]
    assert [m["role"] for m in ms] == ["user", "assistant", "user"] and ms[-1]["text"] == "сделай 5 рилсов" and ms[-1]["edited"]
    ch = cc._chat(cc.load(), c["id"])
    assert ch["session_id"] is None and ch["pending"] == ms[-1]["id"] and ch["rehist"] and ch["status"] == "waiting_backend"
    sent = cc._with_history(ch, ms[-1])["text"]
    assert "Пользователь: привет" in sent and "Ты: здравствуй" in sent and "3 рилса" not in sent and sent.endswith("сделай 5 рилсов")
    assert not cc._chat(cc.load(), c["id"]).get("rehist")              # only the first turn after the edit
    assert not C.post(f"/cc/api/chat/{c['id']}/edit", json={"mid": "m2", "text": "x"}).get_json()["ok"]   # not the AI's
    cc._update_chat(c["id"], lambda x: x.update(status="running"))
    assert "Подожди" in C.post(f"/cc/api/chat/{c['id']}/edit", json={"mid": ms[-1]["id"], "text": "y"}).get_json()["error"]


def test_edit_first_message_no_history():
    c = _chat_with([{"id": "m1", "role": "user", "text": "раз", "files": [], "ts": 1},
                    {"id": "m2", "role": "assistant", "text": "два", "ts": 2}])
    r = C.post(f"/cc/api/chat/{c['id']}/edit", json={"mid": "m1", "text": "три"}).get_json()
    ch = cc._chat(cc.load(), c["id"])
    assert len(r["messages"]) == 1 and not ch.get("rehist")
    assert cc._with_history(ch, r["messages"][0])["text"] == "три"


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
            print(k, "ok")
