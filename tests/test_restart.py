"""«Перезапустить Claude» (app/hub.py + server/hub/ccrestart.py): only the owner's VG may; the server stops and starts the
sandbox, says in words why it could not; a dead hub is started over ssh first.  Run:  python tests/test_restart.py"""
import json, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402,F401
from app import hub, pc_remote, server, setup  # noqa: E402

C = server.create_app().test_client() if hasattr(server, "create_app") else server.app.test_client()
HUB = Path(__file__).resolve().parent.parent / "server" / "hub"


def test_app():
    own, conf, adm = setup.owner, pc_remote.configured, hub._admin
    calls = []
    try:
        setup.owner = lambda: False
        assert C.post("/api/hub/restart", json={}).status_code == 403 and C.get("/api/hub/restart").status_code == 403
        assert not C.get("/api/hub").get_json().get("owner")
        setup.owner, pc_remote.configured = (lambda: True), (lambda: True)
        hub._admin = lambda path, method="GET", body=None, timeout=30: calls.append((path, method, body)) or {"ok": True, "state": "running", "step": "x"}
        if not hub.connected():
            assert C.get("/api/hub").get_json()["owner"] is True
        assert C.post("/api/hub/restart", json={"force": True}).get_json()["state"] == "running"
        assert calls[-1] == ("/hub/admin/restart", "POST", {"force": True})
        assert C.get("/api/hub/restart").get_json()["step"] == "x"

        def dead(*a, **k):
            raise hub.HubError("нет связи с сервером")
        hub._admin = dead
        up, hub.HUB_UP = hub.HUB_UP, [sys.executable, "-c", "raise SystemExit(255)"]     # no ssh either
        assert C.post("/api/hub/restart", json={}).get_json()["state"] == "running"
        for _ in range(100):
            if hub._re["state"] != "running":
                break
            time.sleep(.05)
        assert C.get("/api/hub/restart").get_json()["error"] == "Комп не в сети"
        hub.HUB_UP = up
    finally:
        setup.owner, pc_remote.configured, hub._admin = own, conf, adm
        hub._re.update(state="idle", step="", error="")
    print("app ok")


def test_server():
    if not HUB.is_dir():                      # the public copy has no server half
        return
    sys.path.insert(0, str(HUB))
    import ccrestart as R
    R.VPN = Path(tempfile.mkdtemp()) / "v.json"
    ran = []

    def go(answer, usage=None):
        ran.clear()

        def run(cmd, timeout):
            ran.append(" ".join(cmd))
            if "/Run" in cmd:
                R.VPN.write_text(json.dumps({"tun": 1, "killswitch": 1, "t": time.time() + 5}), encoding="utf-8-sig")
            return answer(cmd)
        R._run = run
        r = R.start(lambda *a, **k: usage or {}, {}, False)
        assert r["ok"] and r["state"] in ("running", "done", "error"), r
        for _ in range(200):
            if R.st["state"] != "running":
                return R.st
            time.sleep(.05)
        raise AssertionError("hangs")
    s = go(lambda c: (0, ""))
    assert s["state"] == "done" and not any("--shutdown" in x for x in ran), (s, ran)
    s = go(lambda c: (-1, "timeout") if "--terminate" in c else (0, ""))
    assert s["state"] == "done" and any("--shutdown" in x for x in ran)
    s = go(lambda c: (1, "Wsl/Service/CreateInstance/CreateVm/HCS/HCS_E_HYPERV_NOT_INSTALLED") if c[-1] == "true" else (0, ""))
    assert s["state"] == "error" and "виртуализация" in s["error"] and "VGClaudeNet" in ran[-1]
    s = go(lambda c: (0, ""), {"error": "no sign-in"})
    assert "вход" in s["error"]

    class P:
        def poll(self): return None
        def terminate(self): self.dead = True
    p = P()
    assert R.start(lambda *a, **k: {}, {"d:c": p}, False) == {"ok": False, "busy": 1} and not hasattr(p, "dead")
    print("server ok")


if __name__ == "__main__":
    test_app()
    test_server()