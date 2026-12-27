"""Google Drive (app/gdrive.py) against a small fake Google: sign-in over 127.0.0.1, sections, namesakes, documents, uploads with
breaks, a stranger's files, a client's link, trash, no copies to other clouds.  Run:  python tests/test_gdrive.py"""
import base64, hashlib, io, json, re, sys, threading, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402
from app import disk_view, disks as X, gdrive as W, server  # noqa: E402

C = server.create_app().test_client()
W.time.sleep, _sleep = (lambda s: _sleep(min(s, 0.02))), time.sleep
F, N, UPS, SEEN = {}, [0], {}, {"open": "", "tok": 0, "auth": set(), "ver": "", "ch": ""}
FAIL = {"put": 0, "get": 0, "code": [], "dead": False}
FD = W.FOLDER


def add(name, body=b"", mime="video/mp4", up="root", own=True, **k):
    N[0] += 1; i = f"file{N[0]:08d}"
    F[i] = {"id": i, "name": name, "mimeType": mime, "b": body, "parents": [up] if up else [], "own": own, "trashed": False, "modifiedTime": f"2026-12-20T10:{N[0]:02d}:00.000Z",
            "capabilities": {"canTrash": own, "canRename": own, "canMoveItemWithinDrive": own, "canDownload": True}, **k}
    return i


PR = add("Проект", mime=FD); A1 = add("кадр.mp4", b"1" * 700_000, up=PR); A2 = add("кадр.mp4", b"2" * 900, up=PR); SL = add("звук/музыка.wav", b"s" * 50, "audio/wav", PR)
DOC = add("Смета", mime=W.G + "document"); FORM = add("Анкета", mime=W.G + "form", up=PR)
CL = add("Исходники клиента", mime=FD, up=None, own=False, sharedWithMeTime="2026-12-26T10:00:00.000Z", sharingUser={"displayName": "Аня"}); CV = add("интервью.mp4", bytes(range(256)) * 20000, up=CL, own=False)
OLD = add("ааа.mp4", b"o" * 9, up=None, own=False, sharedWithMeTime="2026-12-01T10:00:00.000Z")
SC = add("ярлык", mime=W.SHORT, up=PR, shortcutDetails={"targetId": PR, "targetMimeType": FD})
LNK = add("по ссылке.mp4", b"L" * 77, up=None, own=False, hidden=True, resourceKey="0-key")


class Resp(io.BytesIO):
    def __init__(s, b=b"", status=200, **h): super().__init__(b); s.status, s.headers = status, {"Content-Length": str(len(b)), **h}
    def read(s, n=-1):
        if FAIL["get"] > 0 and s.tell() > 0: FAIL["get"] -= 1; raise ConnectionResetError("break")
        return super().read(min(n, 300_000) if n and n > 0 else n)


def out(f):
    return {k: v for k, v in f.items() if k not in ("b", "own", "trashed", "hidden", "starred")} | ({"size": str(len(f["b"]))} if not f["mimeType"].startswith(W.G) else {}) | ({"thumbnailLink": "https://lh3.googleusercontent.com/x=s220"} if f["mimeType"] == "video/mp4" else {}) | {"webViewLink": f"https://drive.google.com/file/d/{f['id']}/view"}


def fake(method, url, data=None, headers=None, timeout=0, follow=True):
    u = urllib.parse.urlsplit(url); q = dict(urllib.parse.parse_qsl(u.query)); h = headers or {}
    def err(c, why="", **hd): raise urllib.error.HTTPError(url, c, "x", hd, io.BytesIO(json.dumps({"error": {"errors": [{"reason": why}]}}).encode()))
    if u.hostname == "oauth2.googleapis.com":
        b = dict(urllib.parse.parse_qsl(data.decode())); assert b["client_id"] == "vg.apps.googleusercontent.com" and b["client_secret"] == "sec"
        if b["grant_type"] == "refresh_token":
            if FAIL["dead"]: raise urllib.error.HTTPError(url, 400, "x", {}, io.BytesIO(b'{"error":"invalid_grant"}'))
            assert b["refresh_token"] == "REF"
        else: assert b["code"] == "CODE" and b["redirect_uri"].startswith("http://127.0.0.1:"); SEEN["ver"] = b["code_verifier"]
        SEEN["tok"] += 1
        return Resp(json.dumps({"access_token": f"TOK{SEEN['tok']}", "expires_in": 3600, "scope": SEEN.get("scope", W.SCOPE), **({"refresh_token": "REF"} if b["grant_type"] != "refresh_token" else {})}).encode())
    if q.get("uploadType") is None and u.path.startswith("/upload/session/"):
        k = u.path.rsplit("/", 1)[1]; s = UPS.get(k); r = h.get("Content-Range", "")
        if method == "DELETE": UPS.pop(k, None); err(499)
        if s is None: err(404)
        if FAIL["put"] > 0 and data:
            FAIL["put"] -= 1; s["b"] += data[:(len(data) // 2) >> 18 << 18]; raise ConnectionResetError("break")
        m = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", r)
        if m: assert int(m[1]) == len(s["b"]) and int(m[2]) - int(m[1]) + 1 == len(data) and (len(data) % (256 << 10) == 0 or int(m[2]) + 1 == int(m[3])), r
        s["b"] += data
        if len(s["b"]) >= s["size"]: UPS.pop(k); add(s["name"], s["b"], up=s["up"]); return Resp(b"{}")
        err(308, **({"Range": f"bytes=0-{len(s['b']) - 1}"} if s["b"] else {}))
    if u.hostname not in ("www.googleapis.com", "lh3.googleusercontent.com"): raise AssertionError(url)
    if h.get("Authorization") != f"Bearer TOK{SEEN['tok']}": err(401)
    if FAIL["code"]: err(*FAIL["code"].pop())
    if u.hostname == "lh3.googleusercontent.com": SEEN["pic"] = url; return Resp(b"\xff\xd8pic")
    J = lambda o: Resp(json.dumps(o).encode())  # noqa: E731
    if u.path.startswith("/upload/"):
        b = json.loads(data); N[0] += 1; UPS[str(N[0])] = {"name": b["name"], "up": b["parents"][0], "size": int(h["X-Upload-Content-Length"]), "b": b""}
        return Resp(Location=f"https://www.googleapis.com/upload/session/{N[0]}")
    p = u.path.removeprefix("/drive/v3")
    if p == "/about": return J({"user": {"emailAddress": "me@test"}, "storageQuota": {"usage": "100", "limit": "30000000", "usageInDriveTrash": "5"}})
    if p == "/drives": return J({"drives": [{"id": "team000001", "name": "Студия"}]})
    if p == "/files/trash": [F.pop(k) for k in [k for k, f in F.items() if f["trashed"]]]; return Resp()
    if p == "/files" and method == "POST": b = json.loads(data); return J(out(F[add(b["name"], mime=b["mimeType"], up=b["parents"][0])]))
    if p == "/files":
        s, fs = q["q"], [f for f in F.values() if not f.get("hidden")]; assert q["includeItemsFromAllDrives"] == "true"
        fs = [f for f in fs if f["trashed"] == ("trashed=true" in s)]
        m = re.search(r"'([\w-]+)' in parents", s)
        if m: fs = [f for f in fs if m[1] in f["parents"]]
        if "sharedWithMe" in s: fs = sorted([f for f in fs if f.get("sharedWithMeTime")], key=lambda f: f["sharedWithMeTime"], reverse=True)
        if "in owners" in s: fs = [f for f in fs if f["own"]]
        if "starred" in s: fs = [f for f in fs if f.get("starred")]
        if "mimeType!=" in s: fs = [f for f in fs if f["mimeType"] != FD]
        if q.get("orderBy", "").startswith("quota"): fs.sort(key=lambda f: -len(f["b"]))
        a = int(q.get("pageToken") or 0); return J({"files": [out(f) for f in fs[a:a + 2]], **({"nextPageToken": str(a + 2)} if len(fs) > a + 2 else {})})
    i, _, more = p.removeprefix("/files/").partition("/"); f = F.get(i)
    if not f: err(404, "notFound")
    if f.get("hidden") and h.get("X-Goog-Drive-Resource-Keys") != f"{i}/0-key": err(404, "notFound")
    if more == "export": SEEN["exp"] = SEEN.get("exp", 0) + 1; return Resp(b"PK-docx-" + f["name"].encode())
    if method == "PATCH":
        b = json.loads(data)
        if not f["own"]: err(403, "insufficientFilePermissions")
        f.update(b)
        if q.get("addParents"): assert q["removeParents"] in f["parents"]; f["parents"] = [q["addParents"]]
        return J(out(f))
    if method == "DELETE": F.pop(i); return Resp()
    if q.get("alt") == "media":
        b, r = f["b"], h.get("Range")
        if not r: return Resp(b)
        a, z = r[6:].split("-"); a, z = int(a), int(z) if z else len(b) - 1; return Resp(b[a:z + 1], 206, **{"Content-Range": f"bytes {a}-{z}/{len(b)}"})
    return J(out(f))


X._http = fake
W.open_path = lambda u, **k: SEEN.update(open=u)
P = lambda u, **b: C.post("/api/disks" + u, json=b).get_json()  # noqa: E731
LS = lambda p: [x["name"] for x in P("/list", d="google", p=p)["items"]]  # noqa: E731


def done(r, t=20):
    assert r["ok"], r
    end = time.time() + t
    while time.time() < end:
        j = next(j for j in C.get("/api/disks/jobs").get_json()["jobs"] if j["id"] == r["job"])
        if j["state"] != "run": return j
        _sleep(0.03)
    raise AssertionError(j)


def test_login():
    g = lambda: next(d for d in C.get("/api/disks").get_json()["disks"] if d["id"] == "google")  # noqa: E731
    assert not g()["can"] and not P("/google/login")["ok"]
    dl = Path(T.HOME) / "Downloads"; dl.mkdir(exist_ok=True)
    (dl / "client_secret_1.json").write_text(json.dumps({"web": {"client_id": "no.apps.googleusercontent.com"}})); assert not g()["can"]
    (dl / "client_secret_2.json").write_text(json.dumps({"installed": {"client_id": "vg.apps.googleusercontent.com", "client_secret": "sec"}}))
    assert g()["can"] and not g()["on"] and W.APP_F.stat().st_mode & 0o77 == 0 and not P("/list", d="google", p="/")["ok"]
    def enter(**more):
        assert P("/google/login")["ok"]; q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(SEEN["open"]).query)); assert q["code_challenge_method"] == "S256" and q["scope"] == W.SCOPE
        assert P("/google/wait")["wait"]
        try: urllib.request.urlopen(q["redirect_uri"] + "/?code=EVIL&state=bad"); raise AssertionError
        except urllib.error.HTTPError as e: assert e.code == 404
        t = urllib.request.urlopen(q["redirect_uri"] + "/?" + urllib.parse.urlencode({"state": q["state"], "code": "CODE", **more})).read().decode()
        _sleep(0.05); return q, t, P("/google/wait")
    q, t, w = enter(error="access_denied"); assert w["error"] == "Вход отменён" and not w["on"]
    SEEN["scope"] = "openid"; assert "галочку" in enter()[2]["error"] and not W.D.on(); SEEN.pop("scope")
    q, t, w = enter(); assert w["on"] and not w["error"] and "подключён" in t, w
    assert base64.urlsafe_b64encode(hashlib.sha256(SEEN["ver"].encode()).digest()).decode().rstrip("=") == q["code_challenge"]
    s = C.get("/api/disks").get_data(as_text=True); assert "TOK" not in s and "sec" not in s and g()["on"] and W.TOK_F.stat().st_mode & 0o77 == 0
    print("login ok")


def test_lists():
    assert LS("/") == list(W.SECTIONS) and LS("/Мой диск") == ["Проект", "Смета.docx"]
    a = LS("/Мой диск/Проект"); assert a == ["ярлык", "Анкета", "звук_музыка.wav", "кадр (2).mp4", "кадр.mp4"], a
    r = P("/list", d="google", p="/Доступные мне"); assert r["keep"] and [x["name"] for x in r["items"]] == ["Исходники клиента", "ааа.mp4"] and r["items"][0]["who"] == "Аня", r
    assert LS("/Доступные мне/Исходники клиента") == ["интервью.mp4"] and LS("/Хранилище")[0] == "кадр.mp4" and LS("/Общие диски") == ["Студия"]
    F[A1]["trashed"] = True; assert LS("/Мой диск/Проект").count("кадр (2).mp4") == 1 and "кадр.mp4" not in LS("/Мой диск/Проект")       # the name stays with its file
    assert W.D.node("/Мой диск/Проект/кадр (2).mp4")["id"] == A2; F[A1]["trashed"] = False
    F[A1]["starred"] = True; assert LS("/Помеченные") == ["кадр.mp4"]
    s = P("/space", d="google"); assert s["quota"] == 30_000_000 and s["trash"] == 5 and s["mail"] == "me@test"
    n = SEEN["tok"]; W.save_token({"access_token": "stale", "expires_in": 3600}); assert LS("/Мой диск") and SEEN["tok"] == n + 1      # a dead token is renewed
    FAIL["code"] = [(403, "userRateLimitExceeded"), (500,)]; assert LS("/Мой диск") and not FAIL["code"]
    print("lists ok")


def test_change():
    assert P("/mkdir", d="google", p="/Мой диск", name="Новая")["path"] == "/Мой диск/Новая" and P("/mkdir", d="google", p="/Мой диск", name="Новая")["path"] == "/Мой диск/Новая (2)"
    assert "положить нельзя" in P("/mkdir", d="google", p="/Доступные мне", name="x")["error"]
    assert P("/rename", d="google", p="/Мой диск/Смета.docx", name="Смета 2.docx")["path"].endswith("Смета 2.docx") and F[DOC]["name"] == "Смета 2"
    r = P("/transfer", **{"from": "google", "paths": ["/Мой диск/Проект/кадр (2).mp4"], "to": "google", "p": "/Мой диск/Новая"}); assert r["moved"] == 1 and F[A2]["parents"] != [PR] and F[A2]["name"] == "кадр.mp4", r
    assert LS("/Мой диск/Новая") == ["кадр (2).mp4"]
    assert "чужой" in P("/transfer", **{"from": "google", "paths": ["/Доступные мне/ааа.mp4"], "to": "google", "p": "/Мой диск"})["error"]
    assert "чужой" in P("/delete", d="google", paths=["/Доступные мне/ааа.mp4"])["error"] and not F[OLD]["trashed"]
    assert P("/delete", d="google", paths=["/Мой диск/Новая (2)"])["ok"] and "Новая (2)" not in LS("/Мой диск")
    t = P("/trash", d="google"); assert [x["name"] for x in t["items"]] == ["Новая (2)"], t
    assert P("/trash", d="google", what="restore", ids=[t["items"][0]["id"]])["items"] == [] and "Новая (2)" in LS("/Мой диск")
    P("/delete", d="google", paths=["/Мой диск/Новая (2)"]); assert P("/trash", d="google", what="empty")["items"] == []
    for a, b in (("google", "yandex"), ("google", "server"), ("yandex", "google"), ("server", "google")):
        r = P("/transfer", **{"from": a, "paths": ["/x"], "to": b, "p": "/"}); assert not r["ok"] and "недоступна" in r["error"], r
    print("change ok")


def test_bytes():
    o = Path(T.HOME) / "вниз"; o.mkdir(exist_ok=True); FAIL["get"] = 4
    j = done(P("/download", d="google", paths=["/Доступные мне/Исходники клиента", "/Мой диск/Смета 2.docx"], dir=str(o)))
    assert j["state"] == "done" and (o / "Исходники клиента/интервью.mp4").read_bytes() == F[CV]["b"] and (o / "Смета 2.docx").read_bytes().startswith(b"PK") and not FAIL["get"], j
    j = done(P("/download", d="google", paths=["/Мой диск/Проект"], dir=str(o))); assert j["state"] == "done" and j["n"] == 2, j       # no form, no way round through the shortcut
    j = done(P("/download", d="google", paths=["/Мой диск/Проект/Анкета"], dir=str(o))); assert "в браузере" in j["error"], j
    big = o / "big.bin"; big.write_bytes(__import__("os").urandom(9_300_001)); (o / "пусто.txt").write_bytes(b""); FAIL["put"] = 3
    j = done(P("/upload", d="google", p="/Мой диск/Новая", paths=[str(big), str(o / "пусто.txt")])); assert j["state"] == "done" and not FAIL["put"], j
    got = [f for f in F.values() if f["name"] in ("big.bin", "пусто.txt")]; assert len(got) == 2 and next(f for f in got if f["name"] == "big.bin")["b"] == big.read_bytes()
    j = done(P("/upload", d="google", p="/Доступные мне", paths=[str(big)])); assert "положить нельзя" in j["error"], j
    r = C.get("/api/disks/raw", query_string={"d": "google", "p": "/Доступные мне/Исходники клиента/интервью.mp4"}, headers={"Range": "bytes=256-259"}); assert r.status_code == 206 and r.data == bytes([0, 1, 2, 3])
    r = C.get("/api/disks/raw", query_string={"d": "google", "p": "/Мой диск/Смета 2.docx"}); assert r.data.startswith(b"PK")
    r = C.get("/api/disks/pic", query_string={"d": "google", "p": "/Мой диск/Проект/кадр.mp4", "w": 256}); assert r.data[:2] == b"\xff\xd8" and SEEN["pic"].endswith("=s256"), r.data
    assert disk_view.here("google", "/Мой диск/Смета 2.docx").read_bytes().startswith(b"PK")
    assert P("/google/web", p="/Мой диск/Проект/Анкета")["ok"] and FORM in SEEN["open"]
    huge = o / "huge"; huge.write_bytes(b"0" * 31_000_000); j = done(P("/upload", d="google", p="/Мой диск", paths=[str(huge)])); assert "места" in j["error"], j
    print("bytes ok")


def test_link():
    L = lambda u: P("/google/link", url=u)  # noqa: E731
    assert "не ссылка" in L("https://evil.com/file/d/file00000001/view")["error"] and "me@test" in L("https://drive.google.com/file/d/nosuchfile123/view")["error"]
    assert "me@test" in L(f"https://drive.google.com/file/d/{LNK}/view")["error"]
    assert L(f"https://drive.google.com/file/d/{LNK}/view?resourcekey=0-key&usp=sharing")["path"] == "/По ссылке" and LS("/По ссылке") == ["по ссылке.mp4"]
    assert L(f"https://drive.google.com/drive/folders/{CL}?usp=sharing")["path"] == "/По ссылке/Исходники клиента" and LS("/По ссылке/Исходники клиента") == ["интервью.mp4"]
    assert C.get("/api/disks/raw", query_string={"d": "google", "p": "/По ссылке/по ссылке.mp4"}).data == b"L" * 77
    assert P("/delete", d="google", paths=["/По ссылке/по ссылке.mp4"])["ok"] and LS("/По ссылке") == ["Исходники клиента"] and LNK in F
    FAIL["dead"] = True; W.save_token({"access_token": "x", "expires_in": 0.001}); r = P("/list", d="google", p="/Мой диск"); assert "войти заново" in r["error"] and not W.D.on(), r
    P("/google/logout"); assert not W.LINKS_F.exists() and W.client()
    print("link ok")


if __name__ == "__main__":
    test_login(); test_lists(); test_change(); test_bytes(); test_link(); print("all ok")
