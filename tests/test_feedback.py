"""«Сообщить об ошибке»: the app's outbox against the real server module (FastAPI + uvicorn when they are here), limits,
the cut-out of personal data.  Run:  python tests/test_feedback.py"""
import json, os, sys, tempfile, threading, time, urllib.error, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402  (isolated HOME)
from app import feedback as F  # noqa: E402
from app import hub, server  # noqa: E402

C = server.create_app().test_client()
W = Path(T.HOME) / "в"
W.mkdir()


def test_scrub():
    h = str(Path(T.HOME))
    s = F.scrub(f"open {h}/Видео/a.mp4 /Users/petya/x me@mail.ru token=abc123 Bearer zzz https://x.ru/v?sig=1 sk-aaaaaaaaaaaaaaaaaaaaaa "
                "123456789:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA ffmpeg: Invalid data")
    for bad in (h, "petya", "me@mail", "abc123", "zzz", "sig=1", "sk-aaa", "AAAAAAAA"):
        assert bad not in s, (bad, s)
    assert "ffmpeg: Invalid data" in s and "~/Видео/a.mp4" in s
    e = F.env({"mode": "ve"})
    assert e["vg"] and e["mode"] == "ve" and e.get("os") and e.get("ram_gb"), e
    print("scrub ok")


def test_offline_then_online():
    assert not C.get("/api/feedback").get_json()["on"]                  # no code: no button, nothing accepted
    assert C.post("/api/feedback", json={"text": "a"}).status_code == 403 and not F._box()
    cfg = lambda url: (hub.CFG.parent.mkdir(parents=True, exist_ok=True), hub.CFG.write_text(json.dumps({"url": url, "token": "dev"})))  # noqa: E731
    cfg("http://127.0.0.1:9")                                           # nobody there: kept, nothing lost
    (W / "скрин.png").write_bytes(b"x" * 3000)
    assert not C.post("/api/feedback", json={"text": " "}).get_json()["ok"]
    assert not C.post("/api/feedback", json={"text": "a", "files": [str(W / "нет.png")]}).get_json()["ok"]
    r = C.post("/api/feedback", json={"kind": "bug", "text": "не скачал обложки", "files": [str(W / "скрин.png")], "name": "Петя"}).get_json()
    assert r["ok"] and not r["sent"], r
    st = C.get("/api/feedback").get_json()
    assert st["on"] and st["waiting"] == 1 and st["name"] == "Петя", st
    (W / "скрин.png").unlink()                                          # the original may go
    try:
        import uvicorn
        from fastapi import FastAPI, HTTPException
    except ImportError:
        print("no fastapi here: the server half is skipped")
        return
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server" / "hub"))
    import feedback as S

    def admin(req, tok):
        if req.headers.get("tailscale-funnel-request") or tok != "t":
            raise HTTPException(401, "нет")
    def sender(req, auth, tok):
        if auth == "Bearer dev":
            return "d1", "Neo"
        admin(req, tok)
        return "owner", "Дима"
    S.BASE, S.BOT, S.MIN_FREE = Path(T.HOME) / "srv", Path(T.HOME) / "nobot", 0
    app = FastAPI(); app.include_router(S.router(admin, sender))
    sv = uvicorn.Server(uvicorn.Config(app, port=18792, log_level="error"))
    threading.Thread(target=sv.run, daemon=True).start()
    while not sv.started:
        time.sleep(0.05)
    URL = "http://127.0.0.1:18792"
    cfg(URL)
    assert F.flush() == 0

    def q(m, p, data=None, **h):
        if not p.startswith('/hub/admin'):
            h.setdefault('Authorization', 'Bearer dev')
        try:
            with urllib.request.urlopen(urllib.request.Request(URL + p, data=data, method=m, headers={k.replace("_", "-"): v for k, v in h.items()})) as a:
                return a.status, a.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()
    assert q("GET", "/hub/admin/feedback")[0] == 401 and q("GET", "/hub/admin/feedback", x_token="t", tailscale_funnel_request="1")[0] == 401
    rs = json.loads(q("GET", "/hub/admin/feedback", x_token="t")[1])["reports"]
    assert len(rs) == 1 and rs[0]["text"] == "не скачал обложки" and rs[0]["name"] == "Петя" and rs[0]["files"] == [{"name": "скрин.png", "size": 3000}], rs
    assert "key" not in rs[0] and "key_sha" not in rs[0] and rs[0]["env"]["vg"]
    rid = rs[0]["id"]
    assert q("GET", f"/hub/admin/feedback/{rid}/0", x_token="t") == (200, b"x" * 3000)
    assert rs[0]["device"] == "Neo"
    for who in ("", "Bearer чужой".encode().decode("latin-1")):          # a stranger who learnt the address
        assert q("POST", "/hub/feedback", b"{}", Authorization=who)[0] == 401, who
    # abuse: a foreign key, a longer body than declared, a path as an id, a huge text, too many in an hour
    assert q("PUT", f"/hub/feedback/{rid}/0", b"y", x_key="z" * 20)[0] == 404
    mk = lambda i, **k: json.dumps({"id": f"{i:016x}", "key": "k" * 20, "text": "t", **k}).encode()  # noqa: E731
    assert q("POST", "/hub/feedback", mk(1, files=[{"name": "../../a", "size": 2}]))[0] == 200
    assert q("PUT", f"/hub/feedback/{1:016x}/0", b"yyy", x_key="k" * 20)[0] == 413 and q("PUT", f"/hub/feedback/{1:016x}/0", b"y", x_key="k" * 20)[0] == 400
    assert q("POST", f"/hub/feedback/{1:016x}/done", b"", x_key="k" * 20)[0] == 409
    assert q("PUT", f"/hub/feedback/{1:016x}/0", b"yy", x_key="k" * 20)[0] == 200 and q("POST", f"/hub/feedback/{1:016x}/done", b"", x_key="k" * 20)[0] == 200
    assert q("POST", "/hub/feedback", mk(2).replace(b"0000000000000002", b"..%2f..%2fwindows"))[0] == 404
    assert q("POST", "/hub/feedback", mk(3, log="x" * 600000))[0] == 413
    assert q("POST", "/hub/feedback", mk(4, files=[{"name": "a", "size": 600 << 20}]))[0] == 413
    codes = [q("POST", "/hub/feedback", mk(100 + i))[0] for i in range(12)]
    assert codes.count(200) == 8 and codes[-1] == 429, codes
    assert q("DELETE", f"/hub/admin/feedback/{rid}", x_token="t")[0] == 200 and not (S.BASE / rid).exists()
    assert json.loads(q("POST", "/hub/admin/notify", b'{"text":"x"}', x_token="t")[1]) == {"ok": False}
    sv.should_exit = True
    print("server ok")


if __name__ == "__main__":
    test_scrub()
    test_offline_then_online()
    print("all ok")
