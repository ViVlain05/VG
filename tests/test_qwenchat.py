"""HIV-16 Qwen Chat: attachments, chats, streaming + thinking depth + stop/regenerate against a fake model server, voice with fake
mic + fake GigaAM, image description, the bundle.  Never loads a real model.  Run:  python tests/test_qwenchat.py"""
import json, os, socket, subprocess, sys, tempfile, threading, time, urllib.request, zipfile
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="vgqc")
os.environ["HOME"] = HOME
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures"))
from qwenchat import files as F, server as QS, voice as V  # noqa: E402
import fake_chat_server as FC  # noqa: E402


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


PORT = free_port()
fake = FC.make(PORT)
threading.Thread(target=fake.serve_forever, daemon=True).start()


class Life:
    def __init__(self): self.s = {"state": "ready"}; self.started = []
    def status(self): return dict(self.s)
    def start(self, force=False): self.started.append(force); return dict(self.s)


class Rec:
    def __init__(self, d): self.d, self.on, self.cur = Path(d), False, None
    def available(self): return True
    def start(self): self.on = True; self.cur = self.d / "r.wav"; self.d.mkdir(exist_ok=True)
    def stop(self):
        if not self.on: raise ValueError("запись не идёт")
        self.on = False; self.cur.write_bytes(b"RIFF" + b"\0" * 6000); return self.cur
    def cancel(self): self.on = False


CAP = []
MEM = {"gb": 12.0}
life, home = Life(), Path(HOME) / "qc"
gm = V.GigaWorker(home / "gm", cmd=[sys.executable, str(ROOT / "tests" / "fixtures" / "fake_gm_worker.py")], state=home / "gw.json")
cfg = {"home": home, "base": f"http://127.0.0.1:{PORT}/v1", "lifecycle": life, "recorder": Rec(home / "mic"), "gm": gm,
       "caption": lambda p: (CAP.append(p) or {"caption": "Рыжий кот сидит на диване.", "ocr": "CAT CAT CAT CAT CAT shop"}), "mem_free": lambda: MEM["gb"]}
app = QS.create_app(cfg)
C = app.test_client()


def stream(body):
    r = C.post("/api/chat", json=body)
    assert r.status_code == 200, r.data
    evs = []
    for ch in r.response:
        for part in ch.decode().split("\n\n"):
            if part.startswith("data:"):
                evs.append(json.loads(part[5:]))
    return evs


def text_of(evs, t):
    return "".join(e["d"] for e in evs if e["t"] == t)


def new_chat():
    return C.post("/api/chats").get_json()["chat"]["id"]


def pdf_bytes(txt):
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    stream_ = f"BT /F1 14 Tf 20 100 Td ({txt}) Tj ET"
    objs[3] = f"<< /Length {len(stream_)} >>\nstream\n{stream_}\nendstream"
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out)); out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    x = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    return out + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n".encode()


def test_files():
    d = Path(HOME) / "f"; d.mkdir()
    (d / "a.py").write_text("print('привет')\n" * 5)
    r = F.extract(d / "a.py"); assert r["kind"] == "text" and "привет" in r["text"] and not r["truncated"]
    (d / "big.txt").write_text("x" * 50000)
    r = F.extract(d / "big.txt"); assert r["truncated"] and len(r["text"]) == F.MAX_FILE_CHARS and "не влезает" in r["note"]
    (d / "b.bin").write_bytes(b"\x00\x01" * 100)
    try: F.extract(d / "b.bin"); raise AssertionError
    except ValueError as e: assert "бинарн" in str(e)
    (d / "p.png").write_bytes(b"\x89PNG")
    assert F.extract(d / "p.png")["kind"] == "image"
    (d / "t.pdf").write_bytes(pdf_bytes("Hello Qwen PDF"))
    r = F.extract(d / "t.pdf"); assert r["kind"] == "pdf" and "Hello Qwen PDF" in r["text"], r
    with zipfile.ZipFile(d / "t.docx", "w") as z:
        z.writestr("word/document.xml", "<w:document><w:p><w:r><w:t>Док &amp; текст</w:t></w:r></w:p></w:document>")
    r = F.extract(d / "t.docx"); assert r["kind"] == "docx" and "Док & текст" in r["text"]
    print("files ok")


def test_chat_basic_and_depth():
    cid = new_chat()
    FC.State.requests.clear()
    evs = stream({"chat_id": cid, "text": "Напиши is_palindrome", "depth": "none"})
    assert evs[0]["t"] == "start" and evs[-1]["t"] == "done" and not text_of(evs, "reasoning")
    assert "```python" in text_of(evs, "content")
    rq = FC.State.requests[-1]
    assert rq["model"] == "qwen3.6-27b-local" and rq["chat_template_kwargs"] == {"enable_thinking": False} and rq["stream"] is True
    assert rq["messages"][0]["role"] == "system" and rq["messages"][-1]["content"] == "Напиши is_palindrome"
    evs = stream({"chat_id": cid, "text": "а теперь с раздумьями", "depth": "normal"})
    rq = FC.State.requests[-1]
    assert rq["chat_template_kwargs"] == {"enable_thinking": True} and rq["temperature"] == 1.0 and rq["top_p"] == 0.95
    assert text_of(evs, "reasoning") and evs[-1]["think_s"] >= 0
    c = C.get(f"/api/chats/{cid}").get_json()["chat"]
    assert [m["role"] for m in c["messages"]] == ["user", "assistant", "user", "assistant"] and c["messages"][3]["reasoning"]
    assert c["title"] == "Напиши is_palindrome" and c["depth"] == "normal"
    # reasoning of earlier turns is NOT sent back, but the answers are
    assert len(rq["messages"]) == 4 and all("reasoning" not in m for m in rq["messages"])
    lst = C.get("/api/chats").get_json()["chats"]; assert lst[0]["id"] == cid
    C.post(f"/api/chats/{cid}/rename", json={"title": "Пример"}); assert C.get(f"/api/chats/{cid}").get_json()["chat"]["title"] == "Пример"
    assert C.delete(f"/api/chats/{cid}").get_json()["ok"] and C.get(f"/api/chats/{cid}").status_code == 404
    print("chat + depth ok")


def test_regenerate_and_errors():
    cid = new_chat()
    stream({"chat_id": cid, "text": "привет", "depth": "none"})
    n = len(FC.State.requests)
    evs = stream({"chat_id": cid, "regenerate": True, "depth": "none"})
    assert len(FC.State.requests) == n + 1 and evs[-1]["t"] == "done"
    c = C.get(f"/api/chats/{cid}").get_json()["chat"]; assert [m["role"] for m in c["messages"]] == ["user", "assistant"]   # replaced, not appended
    cid2 = new_chat()
    evs = stream({"chat_id": cid2, "text": "[[FAIL]]", "depth": "none"})
    assert evs[-1]["t"] == "error" and "Не получилось" in evs[-1]["d"]
    assert C.post("/api/chat", json={"chat_id": cid2, "text": "  "}).status_code == 400
    assert C.post("/api/chat", json={"chat_id": "nope", "text": "x"}).status_code == 404
    print("regenerate + errors ok")


def test_stop_saves_partial():
    cid = new_chat()
    r = C.post("/api/chat", json={"chat_id": cid, "text": "[[SLOW]]", "depth": "none"})
    it = iter(r.response); got = ""
    while got.count("слово") < 2:
        got += next(it).decode()
    r.response.close()                                   # the browser aborted the fetch (Stop)
    time.sleep(0.6)
    c = C.get(f"/api/chats/{cid}").get_json()["chat"]
    assert c["messages"][-1]["role"] == "assistant" and c["messages"][-1]["content"].startswith("слово") and c["messages"][-1].get("stopped")
    print("stop keeps partial ok")


def test_budget_cut():
    cid = new_chat(); FC.State.requests.clear()
    evs = stream({"chat_id": cid, "text": "[[LONGTHINK]] реши", "depth": "normal"})
    reqs = [r for r in FC.State.requests if "messages" in r]
    assert len(reqs) == 2 and reqs[0]["chat_template_kwargs"]["enable_thinking"] and not reqs[1]["chat_template_kwargs"]["enable_thinking"]
    assert "Итог после обрыва" in text_of(evs, "content") and any(e["t"] == "note" and "лимит" in e["d"] for e in evs)
    assert reqs[1]["messages"][-1]["role"] == "system" and "Думаю дальше" in reqs[1]["messages"][-1]["content"]
    print("thinking budget ok")


def test_attachments():
    cid = new_chat(); FC.State.requests.clear()
    d = Path(HOME) / "att"; d.mkdir()
    (d / "notes.md").write_text("СЕКРЕТНОЕ-СЛОВО-123")
    r = C.post("/api/attach", data={"files": [(open(d / "notes.md", "rb"), "notes.md")]}, content_type="multipart/form-data").get_json()
    assert r["files"][0]["kind"] == "text" and not r["errors"]
    (d / "x.bin").write_bytes(b"\0" * 50)
    r2 = C.post("/api/attach_path", json={"paths": [str(d / "x.bin"), str(d / "notes.md")]}).get_json()
    assert len(r2["files"]) == 1 and "бинарн" in r2["errors"][0]
    stream({"chat_id": cid, "text": "что в файле?", "attachments": [r["files"][0]["id"]], "depth": "none"})
    sent = FC.State.requests[-1]["messages"][-1]["content"]
    assert "СЕКРЕТНОЕ-СЛОВО-123" in sent and sent.endswith("что в файле?") and "notes.md" in sent
    stream({"chat_id": cid, "text": "и ещё", "depth": "none"})                  # the document stays in the conversation context
    assert any("СЕКРЕТНОЕ-СЛОВО-123" in m["content"] for m in FC.State.requests[-1]["messages"])
    # only an attachment, no text
    cid3 = new_chat()
    evs = stream({"chat_id": cid3, "text": "", "attachments": [r2["files"][0]["id"]], "depth": "none"}); assert evs[-1]["t"] == "done"
    print("attachments ok")


def test_images():
    cid = new_chat(); FC.State.requests.clear(); CAP.clear()
    d = Path(HOME) / "img"; d.mkdir(); (d / "cat.png").write_bytes(b"\x89PNG\r\n")
    a = C.post("/api/attach_path", json={"paths": [str(d / "cat.png")]}).get_json()["files"][0]
    assert a["kind"] == "image" and C.get(f"/api/attach/{a['id']}/raw").status_code == 200
    evs = stream({"chat_id": cid, "text": "что на фото?", "attachments": [a["id"]], "depth": "none"})
    sent = FC.State.requests[-1]["messages"][-1]["content"]
    assert "Рыжий кот" in sent and "CAT CAT CAT shop" in sent and "CAT CAT CAT CAT" not in sent and "сама картинка недоступна" in sent and len(CAP) == 1
    assert any(e["t"] == "note" and "Описываю" in e["d"] for e in evs)
    stream({"chat_id": cid, "regenerate": True, "depth": "none"}); assert len(CAP) == 1        # cached, not re-described
    MEM["gb"] = 1.0                                                                          # low memory -> skipped with a note
    cid2 = new_chat(); a2 = C.post("/api/attach_path", json={"paths": [str(d / "cat.png")]}).get_json()["files"][0]
    evs = stream({"chat_id": cid2, "text": "?", "attachments": [a2["id"]], "depth": "none"})
    assert len(CAP) == 1 and any("не хватает памяти" in e.get("d", "") for e in evs)
    MEM["gb"] = 12.0
    print("images ok")


def test_clean_ocr():
    assert QS.clean_ocr("Новый чат Модель не загружена") == "" and QS.clean_ocr("") == ""
    assert QS.clean_ocr("OPEN OPEN OPEN OPEN OPEN 24h") == "OPEN OPEN OPEN 24h" and "CAT" in QS.clean_ocr("CAT")
    print("clean ocr ok")


def test_context_trim():
    chat = {"messages": []}
    for i in range(30):
        chat["messages"] += [{"role": "user", "content": f"вопрос {i} " + "я" * 3000}, {"role": "assistant", "content": "ответ " + "о" * 3000}]
    chat["messages"].append({"role": "user", "content": "последний вопрос"})
    msgs, trimmed = QS.build_messages(chat, 20000)
    assert trimmed and msgs[0]["role"] == "system" and msgs[-1]["content"] == "последний вопрос" and msgs[1]["role"] == "user"
    assert sum(QS.est_tokens(m["content"]) for m in msgs) <= 20000 + 10
    print("context trim ok")


def test_think_splitter():
    sp = QS.ThinkSplitter(); out = []
    for p in ["<th", "ink>раз", "мышляю</thi", "nk>\nОтвет", " готов"]:
        out += sp.feed(p)
    out += sp.flush()
    r = "".join(t for k, t in out if k == "reasoning"); c = "".join(t for k, t in out if k == "content")
    assert r == "размышляю" and c == "Ответ готов", (r, c)
    sp = QS.ThinkSplitter(); o = sp.feed("просто текст") + sp.flush(); assert o == [("content", "просто текст")]
    print("think splitter ok")


def test_voice():
    assert C.get("/api/state").get_json()["mic"] is True
    assert C.post("/api/mic/start").get_json()["ok"]
    r = C.post("/api/mic/stop").get_json()
    assert r["ok"] and r["text"] == "привет это тест голоса", r          # timestamps stripped
    assert not C.post("/api/mic/stop").get_json()["ok"]
    assert C.post("/api/mic/start").get_json()["ok"] and C.post("/api/mic/cancel").get_json()["ok"]
    gm.stop(); assert not gm.alive()
    print("voice ok")


def test_state_and_static():
    s = C.get("/api/state").get_json(); assert s["model"]["state"] == "ready"
    assert C.post("/api/model/start", json={"force": True}).get_json() and life.started[-1] is True
    html = C.get("/").data.decode()
    for needle in ("Без раздумий", "Обычно", "Глубоко", "Новый чат", "Отправить", "app.js", "md.js"):
        assert needle in html, needle
    assert C.get("/static/app.js").status_code == 200 and C.get("/static/md.js").status_code == 200 and C.get("/static/style.css").status_code == 200
    node = subprocess.run(["which", "node"], capture_output=True, text=True).stdout.strip()
    if node:
        r = subprocess.run([node, "--check", str(ROOT / "qwenchat" / "static" / "app.js")], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
    print("state + static ok")


def test_bundle():
    import importlib
    qc = importlib.import_module("qwenchat.qwen_chat")
    dest = Path(HOME) / "Applications" / "Qwen Chat.app"; dest.parent.mkdir(exist_ok=True)
    icon = dest.parent / "i.icns"; icon.write_bytes(b"icns")
    assert qc.cmd_install(dest, icon) == 0
    exe = dest / "Contents" / "MacOS" / "Qwen Chat"
    assert exe.is_file() and os.access(exe, os.X_OK) and (dest / "Contents" / "Resources" / "icon.icns").read_bytes() == b"icns"
    sh = exe.read_text(); assert "qwenchat/qwen_chat.py" in sh and "Cline.app" not in sh and "VG.app" not in sh
    plist = (dest / "Contents" / "Info.plist").read_text(); assert "local.vg.qwen-chat" in plist and "<string>Qwen Chat</string>" in plist
    print("bundle ok")


if __name__ == "__main__":
    test_files(); test_chat_basic_and_depth(); test_regenerate_and_errors(); test_stop_saves_partial(); test_budget_cut()
    test_attachments(); test_images(); test_clean_ocr(); test_context_trim(); test_think_splitter(); test_voice(); test_state_and_static(); test_bundle()
    print("all ok")
