"""Media cards in chats: path detection (text, tool output, VM paths), the Range streaming endpoint, reveal/open, and
media found live in a Local AI turn and retroactively in old messages.  Run:  python tests/test_media.py"""
import json, os, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402  (isolated HOME + VM/VPN stubs)
from app import cc, local_agent, media  # noqa: E402
C, H = T.C, T.H


def _work():
    d = Path.home() / "Работа" / f"m{int(time.time() * 1000) % 100000}"
    d.mkdir(parents=True)
    return d


def test_detect():
    d = _work()
    v = d / "Pinterest video #1102326446308305319 (720p).mp4"
    v.write_bytes(b"\0" * 100)
    (d / "clip.mov").write_bytes(b"\0" * 10)
    (d / "old.webm").write_bytes(b"\0" * 10)
    os.utime(d / "old.webm", (time.time() - 3600, time.time() - 3600))
    (d / "notes.txt").write_text("x")
    t = f"Скачал видео: **{v.name}** — 273 МБ. Ещё `clip.mov` и missing.mp4, и notes.txt"
    assert media.find(t, str(d)) == [str(v.resolve()), str((d / "clip.mov").resolve())]
    assert media.find("Сохранил: Pinterest video #1102326446308305319 (720p).mp4", str(d)) == [str(v.resolve())]  # spaces, no quotes
    assert media.find(f"Файл: {v}", None) == [str(v.resolve())]                                                     # absolute
    rel = d.relative_to(Path.home())
    unc = "\\\\Mac\\Home\\" + "\\".join(rel.parts) + "\\clip.mov"                                                   # CC in the VM
    assert media.find(f"Готово: {unc}", None) == [str((d / "clip.mov").resolve())]
    # tool output: only files made during the turn become cards (an `ls` of old videos doesn't)
    out = "old.webm\nclip.mov\n"
    assert media.find("Готово", str(d), extra=[out], since=time.time() - 60) == [str((d / "clip.mov").resolve())]
    assert len(media.find(" ".join(f"v{i}.mp4" for i in range(9)), str(d))) == 0
    print("detect ok")


def test_safe_path():
    d = _work()
    f = d / "a.mp4"
    f.write_bytes(b"x")
    assert media.safe_path(str(f), media_only=True) == f.resolve()
    assert media.safe_path("/etc/passwd") is None and media.safe_path("/etc/hosts", need_file=False) is None
    assert media.safe_path(str(d), media_only=True) is None                       # a folder isn't streamable
    assert media.safe_path(str(d), need_file=False) == d.resolve()                 # ... but can be revealed
    (d / "x.txt").write_text("t")
    assert media.safe_path(str(d / "x.txt"), media_only=True) is None
    link = d / "evil.mp4"
    link.symlink_to("/etc/hosts")
    assert media.safe_path(str(link), media_only=True) is None                    # canonical path checked
    assert media.safe_path("a.mp4") is None and media.safe_path("") is None and media.safe_path("/x\x00.mp4") is None
    print("safe path ok")


def test_range_stream():
    d = _work()
    f = d / "big clip.mp4"
    data = bytes(range(256)) * 12000                                               # ~3 MB
    f.write_bytes(data)
    u = "/cc/api/media?path=" + str(f).replace(" ", "%20")
    r = C.get(u, headers={"Range": "bytes=1000-1999"})
    assert r.status_code == 206 and r.data == data[1000:2000], r.status_code
    assert r.headers["Content-Range"] == f"bytes 1000-1999/{len(data)}" and r.headers["Accept-Ranges"] == "bytes"
    assert r.headers["Content-Type"].startswith("video/mp4")
    r = C.get(u, headers={"Range": "bytes=-500"})
    assert r.status_code == 206 and r.data == data[-500:]
    r = C.get(u, headers={"Range": f"bytes={len(data) - 10}-"})
    assert r.status_code == 206 and r.data == data[-10:]
    r = C.get(u)
    assert r.status_code == 200 and len(r.data) == len(data)
    r.close()
    assert C.get(u, headers={"Range": f"bytes={len(data) + 5}-"}).status_code == 416
    for bad in ("/etc/passwd", str(d), str(d / "nope.mp4"), "../../etc/hosts"):
        assert C.get("/cc/api/media?path=" + bad).status_code == 404, bad
    print("range ok")


def test_open_reveal():
    d = _work()
    f = d / "a.mp4"
    f.write_bytes(b"x")
    calls = []
    old = cc._mac_open
    cc._mac_open = calls.append
    try:
        assert C.post("/cc/api/media/open", json={"path": str(f), "how": "reveal"}).get_json()["ok"]
        assert C.post("/cc/api/media/open", json={"path": str(f), "how": "open"}).get_json()["ok"]
        assert C.post("/cc/api/media/open", json={"path": str(d)}).get_json()["ok"]            # a folder: reveal
        assert C.post("/cc/api/media/open", json={"path": "/etc/hosts"}).status_code == 404
        assert C.post("/cc/api/media/open", json={"path": str(d / "nope.mp4")}).status_code == 404
    finally:
        cc._mac_open = old
    assert calls == [["-R", str(f.resolve())], [str(f.resolve())], ["-R", str(d.resolve())]]
    print("open/reveal ok")


def test_live_and_retro():
    T._fake_model()
    d = _work()
    # live: the model downloads a video with bash and only says «готово» — the card comes from the tool output
    m = T.Mock([H("commentary", json.dumps({"command": "head -c 4096 /dev/zero > 'Ролик (720p).mp4' && echo 'Saved: Ролик (720p).mp4'"}), "bash"),
                H("final", "Готово, скачал.")])
    c = T._new_local_chat("Скачай видео", str(d))
    C.post("/cc/api/settings", json={"model": "gpt-oss-20b", "chat": c["id"]})
    assert local_agent.run_local_turn(c["id"], url_for=lambda k: m.url) == "Готово, скачал."
    last = cc.messages(c["id"])[-1]
    assert last["media"] == [str((d / "Ролик (720p).mp4").resolve())], last
    r = C.get(f"/cc/api/chat/{c['id']}").get_json()
    mi = r["messages"][-1]["media_info"]
    assert mi[0]["name"] == "Ролик (720p).mp4" and mi[0]["size"] == 4096 and mi[0]["kind"] == "video" and mi[0]["playable"]
    # retroactive: an old message that only names a file in the chat folder
    (d / "old clip.mov").write_bytes(b"\0" * 10)
    msgs = cc.messages(c["id"])
    msgs.append({"id": "mold", "role": "assistant", "text": "Вот файл: **old clip.mov**", "ts": time.time()})
    cc.save_messages(c["id"], msgs)
    r = C.get(f"/cc/api/chat/{c['id']}").get_json()
    assert [x["name"] for x in r["messages"][-1]["media_info"]] == ["old clip.mov"]
    assert "media_info" not in json.dumps(cc.messages(c["id"]))                    # computed, never stored
    (d / "old clip.mov").unlink()
    assert "media_info" not in C.get(f"/cc/api/chat/{c['id']}").get_json()["messages"][-1]  # gone from disk: no card
    # CC: tool_result text from Claude's stream-json feeds the same detector
    io = []
    cc._collect_io({"type": "user", "message": {"content": [{"type": "tool_result", "content": [
        {"type": "text", "text": "[download] Destination: Ролик (720p).mp4"}]}]}}, io)
    cc._collect_io({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Write",
                                                                  "input": {"file_path": "C:\\x\\a.txt"}}]}}, io)
    assert media.find("Готово", str(d), extra=io, since=time.time() - 60) == [str((d / "Ролик (720p).mp4").resolve())]
    js = (T.ROOT / "app" / "static" / "cc.js").read_text()
    assert 'preload="metadata"' in js and "Показать в Finder" in js and "/api/media/open" in js
    print("live + retro ok")


if __name__ == "__main__":
    test_detect()
    test_safe_path()
    test_range_stream()
    test_open_reveal()
    test_live_and_retro()
    print("all ok")
