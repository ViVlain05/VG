"""Device hub, client side (app/hub.py + cc.py guest mode) against a fake hub server:
pair by code -> name; projects live on the server; a chat turn streams back; files go up (gzip when it helps);
the bars show storage / 5 h / the device's weekly share.  Run:  python tests/test_hub.py"""
import gzip, json, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402
from app import cc, hub, server, setup  # noqa: E402

SEEN = {"files": {}, "turns": [], "projects": ["Старый"]}
TOK = "tok-123"


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _j(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _auth(self):
        if self.headers.get("Authorization") != "Bearer " + TOK:
            self._j(401, {"detail": "устройство не подключено"})
            return False
        return True

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n)

    def do_GET(self):
        if self.path == "/hub/ping":
            return self._j(200, {"ok": True})
        if not self._auth():
            return
        if self.path == "/hub/me":
            return self._j(200, {"name": "Neo", "storage": {"used": 2 << 30, "quota": 10 << 30}, "budget": {"spent": 2.5, "limit": 10},
                                 "five": {"spent": 6.0, "limit": 30, "resets": time.time() + 3600},
                                 "limits": {"five_hour": {"pct": 30, "resets": time.time() + 3600}, "seven_day": {"pct": 40, "resets": time.time() + 86400}}})
        if self.path == "/hub/projects":
            return self._j(200, {"projects": [{"name": n, "bytes": 1} for n in SEEN["projects"]]})

    def do_POST(self):
        b = self._body()
        if self.path == "/hub/pair":
            j = json.loads(b)
            if j["code"] != "ABC123":
                return self._j(403, {"detail": "Код неверный или устарел — попроси новый"})
            SEEN["auth"] = self.headers.get("Authorization")
            return self._j(200, {"token": None if SEEN["auth"] else TOK, "device": "d1", "name": j["name"], "claude": SEEN.get("claude", True)})
        if not self._auth():
            return
        if self.path == "/hub/projects":
            n = json.loads(b)["name"]
            SEEN["projects"].append(n)
            return self._j(200, {"ok": True, "name": n})
        if self.path == "/hub/turn":
            j = json.loads(b)
            SEEN["turns"].append(j)
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.end_headers()
            for ev in ({"type": "system", "subtype": "init", "session_id": "s-hub-1"},
                       {"type": "assistant", "message": {"content": [{"type": "text", "text": "ok"}]}},
                       {"type": "result", "subtype": "success", "result": "ответ сервера: " + j["prompt"]}):
                self.wfile.write((json.dumps(ev, ensure_ascii=False) + "\n").encode())
                self.wfile.flush()

    def do_PUT(self):
        if not self._auth():
            return
        b = self._body()
        if self.headers.get("Content-Encoding") == "gzip":
            b = gzip.decompress(b)
        name = self.path.rsplit("/", 1)[1]
        import base64
        real = base64.urlsafe_b64decode(name + "=" * (-len(name) % 4)).decode()
        SEEN["files"][real] = (b, self.headers.get("Content-Encoding"))
        return self._j(200, {"ok": True, "name": real, "bytes": len(b)})


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
HOST = f"http://127.0.0.1:{srv.server_address[1]}"
setup.owner = lambda: False
C = server.create_app().test_client()


def test_pair():
    r = C.post("/api/hub/check", json={"code": "ABC123"}).get_json()
    assert not r["ok"] and "адреса" in r["error"]
    r = C.post("/api/hub/check", json={"code": f"ABC123@{HOST}"}).get_json()
    assert r["ok"], r
    r = C.post("/api/hub/pair", json={"code": f"XXX999@{HOST}", "name": "Neo"}).get_json()
    assert not r["ok"] and "Код неверный" in r["error"]
    assert not cc.guest()
    eng = {e["key"]: e for e in cc._engines_public()["engines"]}
    assert eng["claude"]["soon"]
    SEEN["claude"] = False                                  # a plain code: the server and feedback, no Claude Code
    r = C.post("/api/hub/pair", json={"code": f"abc123@{HOST}", "name": "Neo"}).get_json()
    assert r["ok"] and not r["claude"] and hub.connected() and not cc.guest(), r
    assert {e["key"]: e for e in cc._engines_public()["engines"]}["claude"]["soon"]
    assert C.get("/api/feedback").get_json()["on"]
    SEEN["claude"] = True                                   # then a Claude code: the same device, its token stays
    r = C.post("/api/hub/pair", json={"code": f"abc123@{HOST}"}).get_json()
    assert r["ok"] and r["name"] == "Neo" and r["claude"] and SEEN["auth"] == "Bearer " + TOK, r
    assert cc.guest() and hub.cfg()["token"] == TOK
    eng = {e["key"]: e for e in cc._engines_public()["engines"]}
    assert eng["claude"]["ready"]
    print("pair ok")


def test_projects_and_turn():
    C.post("/cc/api/settings", json={"engine": "claude"})
    st = C.get("/cc/api/state").get_json()
    claude_projects = [p for p in st["projects"] if (p.get("engine") or "claude") == "claude"]
    assert [p["name"] for p in claude_projects] == ["Старый"], claude_projects    # the local «Монтаж» is hidden
    r = C.post("/cc/api/project", json={"name": "Рилсы"}).get_json()
    assert r["ok"] and "Рилсы" in SEEN["projects"], r
    pid = r["project"]["id"]
    assert cc.load()["settings"]["project"] == pid
    note = Path(T.HOME) / "заметка.txt"
    note.write_text("строка\n" * 2000)
    clip = Path(T.HOME) / "clip.mp4"
    clip.write_bytes(b"\0" * 9000)
    r = C.post("/cc/api/send", json={"text": "привет", "files": [str(note), str(clip)]}).get_json()
    assert r["ok"], r
    c = r["chat"]
    assert c["device"] == "hub" and c["status_text"] == cc.WAITING_HUB
    assert cc.run_turn_hub(c["id"]) == "ответ сервера: привет"
    t = SEEN["turns"][-1]
    assert t["project"] == "Рилсы" and set(t["files"]) == {"заметка.txt", "clip.mp4"} and "--model" in t["args"]
    assert SEEN["files"]["заметка.txt"][1] == "gzip" and SEEN["files"]["clip.mp4"][1] is None   # text packed, video as is
    assert SEEN["files"]["заметка.txt"][0] == note.read_bytes()
    c = cc._chat(cc.load(), c["id"])
    assert c["status"] == "done" and c["session_id"] == "s-hub-1"
    print("projects/turn ok")


def test_bars():
    hub.me(0)
    L = C.get("/cc/api/state").get_json()["limits"]
    assert L["storage"]["pct"] == 20.0 and L["five_hour"]["pct"] == 20.0 and L["five_hour"]["share"] == 30   # own 6 of its 30 %
    assert L["seven_day"]["pct"] == 25.0 and L["seven_day"]["share"] == 10           # 2.5 of its 10 %
    js = (T.ROOT / "app" / "static" / "cc.js").read_text()
    assert '["storage", "Сервер"]' in js
    html = (T.ROOT / "app" / "static" / "index.html").read_text()
    assert 'data-k="storage"' in html and 'id="pairm"' in html and 'id="set-hub"' in html
    r = C.post("/api/hub/leave", json={}).get_json()
    assert r["ok"] and not cc.guest() and not C.get("/api/feedback").get_json()["on"]
    print("bars ok")


def test_owner_cap():
    """Owner: the week bar is his own spend (plan minus devices) of his 90 %; at 90 % new Claude turns are refused."""
    ost, own = cc.owner_storage, setup.owner
    cc.owner_storage = lambda: {"seven_day": {"pct": 50.0, "resets": time.time() + 86400}, "devices_spent": 5.0}
    setup.owner = lambda: True
    try:
        w = cc.owner_limits()["seven_day"]
        assert w["spent"] == 45.0 and w["share"] == 90.0 and w["pct"] == 50.0, w
        assert cc.owner_over() is None
        cc.owner_storage = lambda: {"seven_day": {"pct": 97.0, "resets": time.time() + 86400}, "devices_spent": 6.0}
        assert "90%" in cc.owner_over()
        C.post("/cc/api/settings", json={"engine": "claude"})
        r = C.post("/cc/api/send", json={"text": "x"}).get_json()
        assert not r["ok"] and "90%" in r["error"], r
    finally:
        cc.owner_storage, setup.owner = ost, own
    print("owner cap ok")


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
    print("all ok")
