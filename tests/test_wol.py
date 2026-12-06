"""Power on the home PC over the internet: magic packet format, sent to the saved public address, the button only
while the PC is offline and configured. Run:  python tests/test_wol.py"""
import json, socket, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402,F401  (isolated HOME + stubs)
from app import devices, pc_remote, server  # noqa: E402

c = server.create_app().test_client()
pc_remote.configured = lambda: True


def test_packet():
    p = pc_remote.magic_packet("A8-A1-59-14-63-93")
    assert len(p) == 102 and p[:6] == b"\xff" * 6 and p[6:12] == bytes.fromhex("a8a159146393") and p[-6:] == p[6:12]
    try:
        pc_remote.magic_packet("zz")
        raise AssertionError
    except ValueError:
        pass


def test_wake_sends():
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind(("127.0.0.1", 0)); rx.settimeout(3)
    port = rx.getsockname()[1]
    pc_remote.health_cached = lambda max_age=20.0: {"online": False}
    r = c.get("/api/devices").get_json()
    pcd = next(d for d in r["devices"] if d["id"] == "pc")
    assert pcd["wol"] is False                                          # not configured -> no button
    assert c.post("/api/devices/wake").get_json()["ok"] is False
    pc_remote._save_wol({"mac": "A8:A1:59:14:63:93", "host": "127.0.0.1", "port": port})
    r = c.post("/api/devices/wake").get_json()
    assert r["ok"], r
    data, _ = rx.recvfrom(200)
    assert data == pc_remote.magic_packet("A8:A1:59:14:63:93")
    pcd = next(d for d in r["devices"] if d["id"] == "pc")
    assert pcd["wol"] and pcd["waking"] and not pcd["online"]
    pc_remote.health_cached = lambda max_age=20.0: {"online": True}
    pcd = next(d for d in c.get("/api/devices").get_json()["devices"] if d["id"] == "pc")
    assert pcd["online"] and not pcd["waking"]


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f(); print("ok", n)
    print("all ok")
