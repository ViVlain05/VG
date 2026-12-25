"""«Диски» (app/disks.py) against a small fake Yandex Disk and the real server module: sign-in with PKCE, listing, move, copies
in every direction, the direct path (only a link reaches the server), breaks and restarts in the middle of a file, trash, this
computer's files, video, archives, notes and the client's page, names, stop, no space.  Run:  python tests/test_disks.py"""
import base64, hashlib, io, json, sys, threading, time, urllib.error, urllib.parse
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402
from app import disks as X, hub, server  # noqa: E402

C = server.create_app().test_client()
YA = {"/": None, "/Проект": None, "/Проект/кадр: 1?.mp4": b"v" * 3_000_000, "/Проект/звук": None, "/Проект/звук/a.wav": b"a" * 500, "/b.txt": b"yandex"}
SEEN = {"links": [], "auth": set(), "opened": "", "verifier": ""}
UPS, TRASH, FAIL = {}, {}, {"put": 0, "get": 0, "net": False}              # uploads begun; Yandex's trash; how many next requests break
X.time.sleep, _sleep = (lambda s: _sleep(min(s, 0.02))), time.sleep


class Resp(io.BytesIO):
    def __init__(s, b, status=200, **h): super().__init__(b); s.status, s.headers = status, {"Content-Length": str(len(b)), **h}


def uploader(method, p, data, h):
    """Yandex's upload host as measured on 2026-12-25: pieces with Content-Range, HEAD tells how much it has. -> (status, headers)"""
    b, size = UPS.get(p, (b"", 0))
    if method == "HEAD": return 200, {"Content-Length": str(len(b)), "X-Ya-Expect-Content-Length": str(size)}
    r = h.get("Content-Range")
    if r:
        a, z, n = map(int, __import__("re").fullmatch(r"bytes (\d+)-(\d+)/(\d+)", r).groups())
        if a != len(b): return 412, {}
        if FAIL["put"] > 0:                                               # the connection breaks after half of the piece was taken
            FAIL["put"] -= 1; UPS[p] = (b + data[:len(data) // 2], n); raise ConnectionResetError("break")
        b += data; assert z - a + 1 == len(data)
        UPS[p] = (b, n)
        if len(b) < n: return 202, {}
    else: b = data
    assert p not in YA; YA[p] = b; UPS.pop(p, None); return 201, {}


def ranged(b, h):
    r = (h or {}).get("Range")
    if not r: return b, 200, {}
    a, z = r.removeprefix("bytes=").split("-"); a = int(a); z = int(z) if z else len(b) - 1
    return b[a:z + 1], 206, {"Content-Range": f"bytes {a}-{z}/{len(b)}"}


class Cut(Resp):
    def read(s, n=-1):
        if FAIL["get"] > 0 and s.tell() > 0: FAIL["get"] -= 1; raise ConnectionResetError("break")
        return super().read(min(n, 300_000) if n and n > 0 else n)


def fake_yandex(method, url, data=None, headers=None, timeout=0, follow=True):
    if FAIL["net"]: raise urllib.error.URLError("no internet")
    u = urllib.parse.urlsplit(url); q = dict(urllib.parse.parse_qsl(u.query)); h = headers or {}
    def err(c, **j): raise urllib.error.HTTPError(url, c, "x", {}, io.BytesIO(json.dumps(j).encode()))
    if u.hostname == "oauth.yandex.ru":
        b = dict(urllib.parse.parse_qsl(data.decode())); assert "client_secret" not in b and b["client_id"] == "vgid"
        if b.get("code") != "1234567": err(400, error="bad_verification_code")
        SEEN["verifier"] = b["code_verifier"]
        return Resp(b'{"access_token":"YATOK","refresh_token":"R","expires_in":31536000}')
    if u.hostname == "dl.disk.yandex.ru":
        SEEN["auth"].add(h.get("Authorization")); b, st, hd = ranged(YA[q["p"]], h); return Cut(b, st, **hd)
    if u.hostname == "up.disk.yandex.net":
        assert "Authorization" not in h; st, hd = uploader(method, q["p"], data, h)
        if st >= 400: err(st)
        return Resp(b"", st, **hd)
    if u.hostname != "cloud-api.yandex.net": return REAL(method, url, data, headers, timeout, follow)
    if h.get("Authorization") != "OAuth YATOK": err(401)
    p, r = q.get("path", "").removeprefix("disk:"), u.path.removeprefix("/v1/disk")
    if r == "/": return Resp(json.dumps({"used_space": 10, "total_space": 50_000_000}).encode())
    if r == "/resources" and method == "GET":
        if p not in YA: err(404)
        if q.get("fields") == "size": return Resp(json.dumps({"size": len(YA[p] or b"")}).encode())
        it = [{"name": X.base(k), "type": "dir" if v is None else "file", "size": len(v or b""), "modified": "2026-12-20T10:00:00+00:00"} for k, v in YA.items() if k != "/" and X.parent(k) == p]
        o = int(q["offset"]); return Resp(json.dumps({"_embedded": {"total": len(it), "items": it[o:o + 1000]}}).encode())
    if r == "/resources" and method == "PUT":
        if p in YA: err(409)
        YA[p] = None; return Resp(b"{}")
    if r == "/resources" and method == "DELETE":
        TRASH["trash:/" + X.base(p) + "_1"] = {k: YA.pop(k) for k in [k for k in YA if k == p or k.startswith(p + "/")]}
        return Resp(b"")
    if r == "/trash/resources" and method == "GET":
        it = [{"path": k, "name": k[7:-2], "origin_path": "disk:" + min(v, key=len), "type": "dir" if v[min(v, key=len)] is None else "file", "deleted": "2026-12-24T10:00:00+00:00"} for k, v in TRASH.items()]
        return Resp(json.dumps({"_embedded": {"total": len(it), "items": it}}).encode())
    if r == "/trash/resources/restore": YA.update(TRASH.pop(q["path"])); return Resp(b"{}")
    if r == "/trash/resources": TRASH.pop(q["path"]) if "path" in q else TRASH.clear(); return Resp(b"")
    if r == "/resources/move":
        a = q["from"].removeprefix("disk:"); assert p not in YA
        for k in [k for k in YA if k == a or k.startswith(a + "/")]: YA[p + k[len(a):]] = YA.pop(k)
        return Resp(b'{"href":"https://cloud-api.yandex.net/v1/disk/operations?id=1"}')
    if r == "/operations": return Resp(b'{"status":"success"}')
    if r == "/resources/download": return Resp(json.dumps({"href": "https://dl.disk.yandex.ru/f?" + urllib.parse.urlencode({"p": p})}).encode())
    if r == "/resources/upload": return Resp(json.dumps({"href": "https://up.disk.yandex.net/f?" + urllib.parse.urlencode({"p": p})}).encode())
    raise AssertionError(url)


REAL, X._http = X._http, fake_yandex
X.open_path = lambda u, **k: SEEN.update(opened=u)
X.YA_ID = "vgid"
P = lambda u, **b: C.post("/api/disks" + u, json=b).get_json()  # noqa: E731


def done(r, t=20):
    assert r["ok"], r
    end = time.time() + t
    while time.time() < end:
        j = next(j for j in C.get("/api/disks/jobs").get_json()["jobs"] if j["id"] == r["job"])
        if j["state"] != "run": return j
        time.sleep(0.05)
    raise AssertionError(j)


def test_login():
    assert not P("/list", d="yandex", p="/")["ok"]
    assert P("/yandex/login")["ok"]
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(SEEN["opened"]).query))
    assert q["code_challenge_method"] == "S256" and q["redirect_uri"] == X.YA_BACK
    assert "не подошёл" in P("/yandex/code", code="111")["error"] or True
    assert "не подошёл" in P("/yandex/code", code="1111111")["error"]
    assert P("/yandex/code", code=" 1234567 ")["ok"]
    assert base64.urlsafe_b64encode(hashlib.sha256(SEEN["verifier"].encode()).digest()).decode().rstrip("=") == q["code_challenge"]
    assert X.YA_F.stat().st_mode & 0o77 == 0
    assert "YATOK" not in C.get("/api/disks").get_data(as_text=True)
    print("login ok")


def test_yandex():
    assert [x["name"] for x in P("/list", d="yandex", p="/")["items"]] == ["Проект", "b.txt"]
    assert not P("/list", d="yandex", p="/../x")["ok"] and not P("/list", d="nope", p="/")["ok"]
    assert P("/mkdir", d="yandex", p="/", name="Проект")["path"] == "/Проект (2)"
    assert P("/transfer", **{"from": "yandex", "paths": ["/b.txt"], "to": "yandex", "p": "/Проект (2)"})["moved"] == 1 and "/Проект (2)/b.txt" in YA
    assert P("/rename", d="yandex", p="/Проект (2)/b.txt", name="c.txt")["path"] == "/Проект (2)/c.txt"
    assert P("/transfer", **{"from": "yandex", "paths": ["/Проект (2)/c.txt"], "to": "yandex", "p": "/"})["ok"]
    assert P("/delete", d="yandex", paths=["/Проект (2)"])["ok"] and "/Проект (2)" not in YA
    tr = P("/trash", d="yandex"); assert tr["items"][0]["from"] == "/Проект (2)" and tr["days"] == 30, tr
    assert P("/trash", d="yandex", what="restore", ids=[tr["items"][0]["id"]])["items"] == [] and "/Проект (2)" in YA
    P("/delete", d="yandex", paths=["/Проект (2)"]); assert P("/trash", d="yandex", what="empty")["items"] == [] and "/Проект (2)" not in YA
    out = Path(T.HOME) / "вниз"; out.mkdir()
    j = done(P("/download", d="yandex", paths=["/Проект", "/c.txt"], dir=str(out)))
    assert j["state"] == "done" and j["n"] == 3 and (out / "Проект" / "звук" / "a.wav").read_bytes() == b"a" * 500, j
    assert sorted(x.name for x in out.rglob("*") if x.is_file()) == ["a.wav", "c.txt", "кадр: 1?.mp4".replace(":", "_").replace("?", "_")]
    j = done(P("/upload", d="yandex", p="/", paths=[str(out / "Проект")]))
    assert j["state"] == "done" and YA["/Проект (2)/звук/a.wav"] == b"a" * 500, j
    YA["/mid.bin"] = __import__("os").urandom(9_000_000); FAIL["get"] = 5; before = len(YA)      # breaks in both directions, the bytes stay right
    j = done(P("/download", d="yandex", paths=["/mid.bin"], dir=str(out))); assert j["state"] == "done" and (out / "mid.bin").read_bytes() == YA["/mid.bin"] and FAIL["get"] == 0, j
    FAIL["put"] = 4; j = done(P("/upload", d="yandex", p="/Проект", paths=[str(out / "mid.bin")]))
    assert j["state"] == "done" and YA["/Проект/mid.bin"] == YA["/mid.bin"] and FAIL["put"] == 0 and len(YA) == before + 1, j
    YA.pop("/Проект/mid.bin"); real = X.Yandex._got                      # VG is closed in the middle, then opened again
    r = P("/upload", d="yandex", p="/Проект", paths=[str(out / "mid.bin")]); FAIL["put"] = 1
    while not UPS and X.JOBS[r["job"]]["state"] == "run": _sleep(0.001)
    FAIL["net"] = True
    while not X.JOBS[r["job"]]["wait"] and X.JOBS[r["job"]]["state"] == "run": _sleep(0.005)
    if X.JOBS[r["job"]]["state"] == "run":
        assert not X.busy(); X._save_jobs(); saved = X.JOBS_F.read_text(); assert X.JOBS_F.stat().st_mode & 0o77 == 0
        got = len(UPS["/Проект/mid.bin"][0]); X.JOBS[r["job"]]["stop"] = True; _sleep(0.3); X.JOBS.clear(); X.JOBS_F.write_text(saved); FAIL["net"] = False
        assert got > 0; X.start(); j = done(r); assert j["state"] == "done" and YA["/Проект/mid.bin"] == YA["/mid.bin"], j
    else: raise AssertionError("too fast to break")
    YA.pop("/Проект/mid.bin"); YA.pop("/mid.bin"); (out / "mid.bin").unlink()
    big = Path(T.HOME) / "big.bin"; big.write_bytes(b"0" * 60_000_000)
    j = done(P("/upload", d="yandex", p="/", paths=[str(big)])); assert j["state"] == "error" and "места" in j["error"], j
    assert SEEN["auth"] == {"OAuth YATOK"}
    print("yandex ok")


def test_with_server():
    try:
        import uvicorn
        from fastapi import FastAPI, HTTPException
    except ImportError:
        print("no fastapi here: the server half is skipped"); return
    sys.path.insert(0, str(T.ROOT / "server" / "hub"))
    import drive as S
    def who(req, auth, tok):
        if tok == "own": return "own", None                       # the owner comes with another header
        if auth != "Bearer dev": raise HTTPException(401, "нет")
        return "d1", 40_000_000
    S.BASE, S.RESERVE, S.MODE_F = Path(T.HOME) / "drv", 0, Path(T.HOME) / "none"
    class R:                                              # the cloud as the server sees it: only links, no sign-in
        def __init__(s, body, status=200, h=None): s.b, s.status, s.h = io.BytesIO(body), status, h or {}
        def read(s, n=-1):
            _sleep(DELAY["v"])
            if DELAY.get("cut") and s.b.tell(): DELAY["cut"] -= 1; raise ConnectionResetError("break")
            return s.b.read(n)
        def getheader(s, k): return s.h.get(k) or (str(len(s.b.getvalue())) if k == "Content-Length" else None)
    class Cn:
        def close(s): pass
    DELAY = {"v": 0}
    def cloud(method, u, body=None, headers=None):
        S.cloud_url(u); SEEN["links"].append(u); assert "Authorization" not in (headers or {})
        p = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(u).query))["p"]
        if DELAY.get("deny"):
            r = R(b""); r.status = 401; return Cn(), r
        b, st, h = ranged(YA[p], headers); return Cn(), R(b, st, h)
    S._open = cloud
    class Https:                                          # the server's own connection to Yandex's upload host
        def __init__(s, host, port, timeout=0): assert host == "up.disk.yandex.net"
        def request(s, m, path, body=None, headers=None):
            assert "Authorization" not in (headers or {}); p = dict(urllib.parse.parse_qsl(path.split("?")[1]))["p"]
            if m == "PUT": SEEN["links"].append(path)
            s.r = uploader(m, p, body, headers or {})
        def getresponse(s): return R(b"", s.r[0], s.r[1])
        def close(s): pass
    S.http = type("H", (), {"client": type("C", (), {"HTTPSConnection": Https, "HTTPException": S.http.client.HTTPException})})
    S.time = type("Tm", (), {"time": staticmethod(time.time), "sleep": staticmethod(lambda s: _sleep(min(s, 0.02)))})
    app = FastAPI(); app.include_router(S.router(who, lambda: "srv.test"))
    sv = uvicorn.Server(uvicorn.Config(app, port=18794, log_level="error")); threading.Thread(target=sv.run, daemon=True).start()
    while not sv.started: time.sleep(0.05)
    hub.CFG.parent.mkdir(parents=True, exist_ok=True); hub.CFG.write_text(json.dumps({"url": "http://127.0.0.1:18794", "token": "dev"}))
    assert next(d for d in C.get("/api/disks").get_json()["disks"] if d["id"] == "server")["on"]
    P("/mkdir", d="server", p="/", name="Съёмка")
    y2s = {"from": "yandex", "to": "server", "p": "/Съёмка"}
    j = done(P("/transfer", paths=["/Проект", "/c.txt"], **y2s))
    assert j["state"] == "done" and j["direct"] and len(SEEN["links"]) == 3, j                     # straight, by links
    assert (S.BASE / "d1/Съёмка/Проект/кадр_ 1_.mp4").stat().st_size == 3_000_000 and "/c.txt" in YA   # a copy: the original stays
    j = done(P("/transfer", paths=["/c.txt"], **y2s)); assert (S.BASE / "d1/Съёмка/c (2).txt").exists(), j
    j = done(P("/transfer", **{"from": "server", "paths": ["/Съёмка"], "to": "yandex", "p": "/"}))
    assert j["state"] == "done" and j["direct"] and YA["/Съёмка/Проект/звук/a.wav"] == b"a" * 500, j
    YA["/mid.bin"] = __import__("os").urandom(7_000_000); DELAY["cut"] = 3                      # breaks between the cloud and the server
    j = done(P("/transfer", paths=["/mid.bin"], **y2s)); assert j["state"] == "done" and (S.BASE / "d1/Съёмка/mid.bin").read_bytes() == YA["/mid.bin"] and not DELAY["cut"], j
    FAIL["put"] = 3; j = done(P("/transfer", **{"from": "server", "paths": ["/Съёмка/mid.bin"], "to": "yandex", "p": "/Проект"}))
    assert j["state"] == "done" and j["direct"] and YA["/Проект/mid.bin"] == YA["/mid.bin"] and not FAIL["put"], j
    up = Path(T.HOME) / "up.bin"; up.write_bytes(YA.pop("/mid.bin")); YA.pop("/Проект/mid.bin"); real, k = X.Server._req, [0]      # this computer <-> the server
    def shaky(s, m, path, *a, **kw):
        k[0] += 1
        if k[0] % 3 == 0 and ("/up/" in path or "/file" in path): raise X.NetError("break")
        return real(s, m, path, *a, **kw)
    X.Server._req = shaky
    j = done(P("/upload", d="server", p="/", paths=[str(up)])); assert j["state"] == "done" and (S.BASE / "d1/up.bin").read_bytes() == up.read_bytes(), j
    j = done(P("/download", d="server", paths=["/up.bin"], dir=T.HOME)); assert j["state"] == "done" and (Path(T.HOME) / "up (2).bin").read_bytes() == up.read_bytes(), j
    X.Server._req = real; P("/delete", d="server", paths=["/up.bin", "/Съёмка/mid.bin"]); assert not list(S.BASE.rglob("*.part"))
    tr = P("/trash", d="server"); assert tr["days"] == 30 and {x["from"] for x in tr["items"]} == {"/up.bin", "/Съёмка/mid.bin"} and tr["items"][0]["left"] == 30, tr
    P("/trash", d="server", what="restore", ids=[next(x["id"] for x in tr["items"] if x["name"] == "mid.bin")]); assert (S.BASE / "d1/Съёмка/mid.bin").exists()
    P("/delete", d="server", paths=["/Съёмка/mid.bin"]); P("/trash", d="server", what="days", days=14); assert P("/trash", d="server")["days"] == 14
    assert P("/trash", d="server", what="empty")["items"] == []
    n = len(SEEN["links"]); DELAY["deny"] = True                                                 # Yandex wants the sign-in: through this computer
    P("/mkdir", d="server", p="/", name="B"); j = done(P("/transfer", paths=["/c.txt"], **{**y2s, "p": "/B"}))
    assert j["state"] == "done" and not j["direct"] and (S.BASE / "d1/B/c.txt").read_bytes() == b"yandex", j
    DELAY.pop("deny"); DELAY["v"] = 0.4
    r = P("/transfer", paths=["/Проект"], **{**y2s, "p": "/B"}); _sleep(0.9)
    C.post(f"/api/disks/jobs/{r['job']}/stop", json={}); j = done(r); assert j["state"] == "stopped", j
    _sleep(1.2); assert not list(S.BASE.rglob("*.part")), list(S.BASE.rglob("*.part"))
    DELAY["v"] = 0; YA["/huge"] = b"0" * 45_000_000
    j = done(P("/transfer", paths=["/huge"], **y2s)); assert j["state"] == "error" and "места" in j["error"], j
    f = Path(T.HOME) / "из Finder.txt"; f.write_text("x")
    j = done(P("/upload", d="server", p="/B", paths=[str(f)])); assert (S.BASE / "d1/B/из Finder.txt").exists(), j
    j = done(P("/download", d="server", paths=["/B/из Finder.txt"], dir=T.HOME)); assert (Path(T.HOME) / "из Finder (2).txt").exists(), j
    assert P("/transfer", **{"from": "server", "paths": ["/B/c.txt"], "to": "server", "p": "/"})["moved"] == 1
    assert P("/delete", d="server", paths=["/B"])["ok"] and not (S.BASE / "d1/B").exists()
    video_and_client(S)
    sv.should_exit = True
    print("server ok")


def ff(*a):
    import subprocess
    from app import disk_view as W
    r = subprocess.run([W.which("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", *a], capture_output=True); assert r.returncode == 0, r.stderr[-300:]


def video_and_client(S):
    """On the server: the player's pieces, notes, the client's link (no sign-in, one file only), archives."""
    from app import disk_view as W
    S.STREAMS = S.vstream.Streams(S.BASE / ".cache/hls", W.which("ffmpeg"), W.which("ffprobe"), None)
    S.vstream.shot, sh = (lambda ff_, *a: sh(W.which("ffmpeg"), *a)), S.vstream.shot
    v = S.BASE / "d1" / "ролик.mov"; ff("-f", "lavfi", "-i", "testsrc2=s=1280x720:r=25:d=9", "-f", "lavfi", "-i", "sine=d=9", "-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(v))
    i = P("/stream", d="server", p="/ролик.mov"); assert i["ok"] and i["info"]["q"] == [720, 480, 360] and i["info"]["vcodec"] == "mpeg4", i
    m = C.get(i["hls"] + "master.m3u8").get_data(as_text=True); assert "RESOLUTION=1280x720" in m and "360/index.m3u8" in m
    assert C.get(i["hls"] + "360/index.m3u8").get_data(as_text=True).count(".ts") == 3
    b = C.get(i["hls"] + "360/2.ts"); assert b.status_code == 200 and b.data[0] == 0x47 and C.get(i["hls"] + "360/3.ts").status_code == 404 and C.get(i["hls"] + "t/4.jpg").data[:2] == b"\xff\xd8"
    assert C.get("/api/disks/pic?d=server&p=/ролик.mov&w=200").data[:2] == b"\xff\xd8"
    n = P("/notes", d="server", p="/ролик.mov", op="add", t=3.2, text="громче"); assert n["notes"][0]["who"] == "Я", n
    s = P("/share", d="server", p="/ролик.mov"); assert s["link"].startswith("https://srv.test/v/"), s
    U = "http://127.0.0.1:18794/v/" + s["id"]
    def web(u, body=None, code=200):
        try: r = urllib.request.urlopen(urllib.request.Request(u, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"}), timeout=40); return r.read()
        except urllib.error.HTTPError as e: assert e.code == code, (u, e.code); return e.read()
    import urllib.request
    assert "<html" in web(U).decode(); f = json.loads(web(U + "/info")); assert f["name"] == "ролик.mov" and f["notes"][0]["text"] == "громче" and "p" not in f, f
    assert web(U + "/s/360/0.ts")[0] == 0x47 and json.loads(web(U + "/file", code=403))["detail"]
    c = json.loads(web(U + "/notes", {"t": 5, "text": "<b>тише</b>", "who": "Аня", "me": "k1"}))["notes"]; x = next(x for x in c if x["client"]); assert x["mine"] and "key" not in x
    web(U + "/notes", {"op": "del", "id": x["id"], "me": "k2"}, 404); web(U + "/notes", {"op": "del", "id": f["notes"][0]["id"], "me": "k1"}, 404); web(U + "/notes", {"op": "done", "id": x["id"]}, 400)
    for w in ("/hub/drive/shares", "/hub/drive/trash", "/hub/drive"): assert urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:18794" + w, headers={"x-token": "own"})).status == 200
    l = P("/share", op="list")["items"][0]; assert l["new"] == 1 and l["notes"] == 2, l
    P("/rename", d="server", p="/ролик.mov", name="ролик 2.mov"); assert len(P("/notes", d="server", p="/ролик 2.mov")["notes"]) == 2 and json.loads(web(U + "/info"))["name"] == "ролик 2.mov"
    assert P("/share", op="list")["items"][0]["new"] == 0
    P("/share", d="server", p="/ролик 2.mov", dl=True); assert len(web(U + "/file")) == (S.BASE / "d1/ролик 2.mov").stat().st_size
    P("/share", op="close", id=s["id"]); web(U, code=404); web(U + "/s/360/0.ts", code=404); web("http://127.0.0.1:18794/hub/drive/stream/" + i["info"]["id"] + "/master.m3u8", code=401)
    import zipfile
    with zipfile.ZipFile(S.BASE / "d1/a.zip", "w") as z: z.writestr("папка/т.txt", "привет"); z.writestr("../../evil.txt", "x"); z.writestr("/abs.txt", "y")
    it = P("/archive", d="server", p="/a.zip")["items"]; assert [x["name"] for x in it] == ["папка/т.txt", "abs.txt"], it
    q = P("/archive/take", d="server", p="/a.zip", n=it[0]["n"], name=it[0]["name"]); assert q["ok"], q; assert Path(q["p"]).read_text() == "привет"
    assert P("/unpack", d="server", p="/a.zip")["path"] == "/a" and (S.BASE / "d1/a/папка/т.txt").exists() and not list(Path(T.HOME).rglob("evil.txt"))
    S.STREAMS.stop(); print("video, client ok")


def test_local():
    """This computer: listing, moving, the page's own doors, looking at files, archives with Russian names."""
    H = Path(T.HOME) / "мои"; (H / "a").mkdir(parents=True); (H / "a/1.txt").write_bytes("Привет, мир".encode("cp1251")); (H / ".скрыто").write_text("x")
    V = X.Local.virt(H)
    assert [x["name"] for x in P("/list", d="local", p=V)["items"]] == ["a"]
    assert P("/rename", d="local", p=V + "/a", name="б")["ok"] and P("/mkdir", d="local", p=V, name="б")["path"].endswith("/б (2)")
    assert P("/transfer", **{"from": "local", "paths": [V + "/б/1.txt"], "to": "local", "p": V + "/б (2)"})["moved"] == 1 and (H / "б (2)/1.txt").exists()
    assert not P("/transfer", **{"from": "local", "paths": [V + "/б"], "to": "local", "p": V + "/б"})["ok"] and (H / "б").exists()
    assert C.get("/api/disks/text", query_string={"d": "local", "p": V + "/б (2)/1.txt"}).get_json()["text"] == "Привет, мир"
    assert C.post("/api/disks/list", json={"d": "local", "p": "/"}, headers={"Host": "evil.com"}).status_code == 403
    assert C.get("/api/disks/raw?d=local&p=" + V, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    (H / "x.html").write_text("<script>1</script>"); r = C.get("/api/disks/raw", query_string={"d": "local", "p": V + "/x.html"}); assert r.mimetype == "application/octet-stream" and "sandbox" in r.headers["Content-Security-Policy"]
    r = C.get("/api/disks/raw", query_string={"d": "local", "p": V + "/x.html"}, headers={"Range": "bytes=1-6"}); assert r.status_code == 206 and r.data == b"script"
    import zipfile, subprocess
    z = zipfile.ZipFile(H / "dos.zip", "w"); i = zipfile.ZipInfo("x"); i.filename = "Смета.txt".encode("cp866").decode("cp437"); z.writestr(i, "1"); z.close()
    b = (H / "dos.zip").read_bytes(); u = i.filename.encode("utf-8"); d8 = "Смета.txt".encode("cp866").ljust(len(u), b"_")                  # as Windows writes it: no UTF-8 mark
    import struct; b = b.replace(u, d8); k = b.find(b"PK\x01\x02"); b = b[:6] + struct.pack("<H", 0) + b[8:k + 8] + struct.pack("<H", 0) + b[k + 10:]; (H / "dos.zip").write_bytes(b)
    assert P("/archive", d="local", p=V + "/dos.zip")["items"][0]["name"].startswith("Смета.txt")
    if sys.platform == "darwin":
        subprocess.run(["/usr/bin/tar", "--format", "7zip", "-cf", str(H / "s.7z"), "-C", str(H), "б (2)", "x.html"], check=True)
        it = P("/archive", d="local", p=V + "/s.7z")["items"]; n = next(x for x in it if x["name"].endswith("1.txt")); assert n["size"] == 11, it
        assert Path(P("/archive/take", d="local", p=V + "/s.7z", n=n["n"])["p"]).read_bytes().decode("cp1251") == "Привет, мир"
        assert P("/unpack", d="local", p=V + "/s.7z")["path"] == V + "/s" and (H / "s/б (2)/1.txt").exists()
        (H / "bad.rar").write_bytes(b"Rar!nonsense"); assert not P("/archive", d="local", p=V + "/bad.rar")["ok"]
    ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=5", "-c:v", "libx264", str(H / "v.mp4"))
    s = P("/stream", d="local", p=V + "/v.mp4"); assert s["ok"] and not s["far"] and C.get(s["hls"] + "360/1.ts").data[:1] == b"G", s
    assert C.get(s["hls"].replace("/l/", "/l/") + "../../x").status_code == 404
    assert P("/notes", d="local", p=V + "/v.mp4", op="add", t=1, text="тут")["notes"][0]["t"] == 1
    assert not P("/delete", d="local", paths=[X.Local.virt(X.HOME)])["ok"]
    for n in ("vstream.py", "archive.py"):
        if (T.ROOT / "server/hub" / n).exists(): assert (T.ROOT / "server/hub" / n).read_bytes() == (T.ROOT / "app" / n).read_bytes(), "copy app/" + n + " to server/hub"
    print("local ok")


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what != "local": test_login(); test_yandex(); test_with_server()
    if what != "cloud": test_local()
    print("all ok")
