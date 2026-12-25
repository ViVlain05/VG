"""The real hub server (server/hub/hub.py) with WSL faked: plain codes, Claude codes, the upgrade of a connected device, old
devices, a public door without a token.  Needs fastapi + httpx.  Run:  python tests/test_hub_server.py"""
import json, sys, tempfile, time
from pathlib import Path
try:
    from fastapi.testclient import TestClient
except (ImportError, RuntimeError):
    print("skipped: no fastapi / httpx here")
    sys.exit(0)
ROOT = Path(__file__).resolve().parent.parent
W = Path(tempfile.mkdtemp())
(W / "hub").mkdir()
(W / "token.txt").write_text("own")
OLD = {"devices": {"d0": {"name": "Старое", "token_sha": __import__("hashlib").sha256(b"oldtok").hexdigest(), "created": 1}}, "codes": {}}
(W / "hub" / "state.json").write_text(json.dumps(OLD))
sys.path.insert(0, str(ROOT / "server" / "hub"))
src = (ROOT / "server/hub/hub.py").read_text(encoding="utf-8").replace('Path(r"C:\\VGWorker")', f"Path({str(W)!r})", 1)
src = src.replace('threading.Thread(target=_poll_usage, daemon=True, name="usage-poll").start()', "", 1)
import types
H = types.ModuleType("hubmod"); H.__dict__["__file__"] = "hub.py"
exec(compile(src, "hub.py", "exec"), H.__dict__)
assert str(H.ROOT) == str(W)
H.vghub = lambda *a, **k: {"bytes": 0}
H.host = lambda: "srv.test"
import feedback as S
S.BASE, S.MIN_FREE = W / "fb", 0
C = TestClient(H.app)
OWN = {"x-token": "own"}
A = lambda t: {"Authorization": "Bearer " + t}  # noqa: E731
code = lambda **b: C.post("/hub/admin/code", headers=OWN, json=b).json()["code"]  # noqa: E731
pair = lambda c, **h: C.post("/hub/pair", json={"code": c, "name": "Neo"}, headers=h)  # noqa: E731

assert C.post("/hub/admin/code", json={}).status_code == 401
assert C.post("/hub/admin/code", headers={**OWN, "tailscale-funnel-request": "1"}, json={}).status_code == 401
d = pair(code(claude=False)).json()
assert d["token"] and d["claude"] is False, d
assert C.get("/hub/me", headers=A(d["token"])).json()["claude"] is False
r = C.post("/hub/turn", headers=A(d["token"]), json={"prompt": "x"})
assert r.status_code == 403 and "отдельный код" in r.json()["detail"], r.text
n = len(H.load()["devices"])
u = pair(code(claude=True), **A(d["token"])).json()                      # the second code: the same device, Claude added
assert u["token"] is None and u["device"] == d["device"] and u["claude"] and len(H.load()["devices"]) == n, u
assert C.get("/hub/me", headers=A(d["token"])).json()["claude"] is True
assert pair(code(claude=False), **A(d["token"])).json()["claude"] is True     # a plain code never takes it away
c = code(claude=True)
assert pair(c).json()["claude"] and pair(c).status_code == 403                 # one time only
assert C.post("/hub/admin/code", headers=OWN).json()["claude"] is True          # an older VG of the owner
assert C.get("/hub/me", headers=A("oldtok")).json()["claude"] is True           # devices paired before keep Claude
C.post(f"/hub/admin/device/{d['device']}", headers=OWN, json={"claude": False})
assert C.post("/hub/turn", headers=A(d["token"]), json={}).status_code == 403
s = H.load(); s["codes"]["OLDFMT"] = time.time() + 60; H.save(s)                # a code made just before the server update
assert pair("OLDFMT").json()["claude"] is True
fb = {"id": "a" * 16, "key": "k" * 20, "text": "ошибка"}
assert C.post("/hub/feedback", json=fb).status_code == 401 and C.post("/hub/feedback", json=fb, headers=A("нет".encode().hex())).status_code == 401
assert C.post("/hub/feedback", json=fb, headers=A(d["token"])).json()["ok"]     # a plain code is enough
assert C.post(f"/hub/feedback/{fb['id']}/done", headers={**A(d["token"]), "x-key": fb["key"]}).json()["ok"]
C.post("/hub/feedback", json={**fb, "id": "b" * 16}, headers=OWN); C.post(f"/hub/feedback/{'b' * 16}/done", headers={**OWN, "x-key": fb["key"]})
assert [x["device"] for x in C.get("/hub/admin/feedback", headers=OWN).json()["reports"]] == ["Neo", "Дима"]
C.post(f"/hub/admin/device/{d['device']}", headers=OWN, json={"revoke": True})
assert C.post("/hub/feedback", json={**fb, "id": "c" * 16}, headers=A(d["token"])).status_code == 401      # disconnected: closed
# settings inside the code (2026-12-25): Claude's share, the drive's size; changed later from the owner's VG
import drive as DR
DR.BASE, DR.RESERVE = W / "drive", 0
d = pair(code(claude=True, budget_pct=5, drive_gb=0.001)).json(); t = A(d["token"])
x = next(x for x in C.get("/hub/admin/devices", headers=OWN).json()["devices"] if x["id"] == d["device"])
assert x["budget"]["limit"] == 5 and x["drive"] == {"used": 0, "quota": 1073741}, x
assert C.get("/hub/drive", headers=A("чужой".encode().hex())).status_code == 401 and C.get("/hub/drive").status_code == 401
assert C.put("/hub/drive/file", params={"p": "/a.txt", "size": 5}, content=b"hello", headers=t).json()["path"] == "/a.txt"
assert C.put("/hub/drive/file", params={"p": "/a.txt", "size": 3}, content=b"two", headers=t).json()["path"] == "/a (2).txt"   # nothing is overwritten
assert C.put("/hub/drive/file", params={"p": "/b", "size": 2 << 20}, content=b"x", headers=t).status_code == 413           # over the quota
assert C.put("/hub/drive/file", params={"p": "/b", "size": 2}, content=b"xxx", headers=t).status_code == 413 and C.put("/hub/drive/file", params={"p": "/b", "size": 9}, content=b"x", headers=t).status_code == 400
for bad in ("/../state.json", "/a/../../x", "/C:/x", "/a:b", "/con", "/.trash/x", "/x."):
    assert C.get("/hub/drive/file", params={"p": bad}, headers=t).status_code == 400, bad
assert C.post("/hub/drive/mkdir", json={"p": "/Клиент"}, headers=t).json()["path"] == "/Клиент"
assert C.post("/hub/drive/move", json={"from": "/a.txt", "to": "/Клиент/b.txt"}, headers=t).json()["path"] == "/Клиент/b.txt"
assert C.post("/hub/drive/move", json={"from": "/Клиент", "to": "/Клиент/в себя"}, headers=t).status_code == 400
assert C.get("/hub/drive/file", params={"p": "/Клиент/b.txt"}, headers=t).content == b"hello"
other = A(pair(code(claude=False)).json()["token"])                               # people never see each other's files
assert C.get("/hub/drive", headers=other).json()["items"] == [] and C.get("/hub/drive/file", params={"p": "/a (2).txt"}, headers=other).status_code == 404
assert C.post("/hub/drive/delete", json={"p": "/Клиент"}, headers=t).json()["ok"]
r = C.get("/hub/drive", headers=t).json(); assert [i["name"] for i in r["items"]] == ["a (2).txt"] and r["used"] == 8, r
assert C.post("/hub/drive/empty", headers=t).json()["used"] == 3
for u in ("http://downloader.disk.yandex.ru/x", "https://evil.ru/x", "https://127.0.0.1/x", "https://yandex.ru.evil.ru/x", "https://a@b.yandex.net:8443/x", "file:///c:/x"):
    assert C.post("/hub/drive/pull", json={"url": u, "p": "/z", "size": 1}, headers=t).status_code == 400, u
C.post(f"/hub/admin/device/{d['device']}", headers=OWN, json={"drive_gb": 0, "budget_pct": 7})
assert C.get("/hub/drive", headers=t).status_code == 403
assert C.get("/hub/drive", headers=OWN).json()["quota"] > 1 << 30                   # the owner: all that is free
print("all ok")
