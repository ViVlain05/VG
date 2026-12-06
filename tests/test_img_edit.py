"""HIV-14: IMG edits on a picture (regions -> Klein box table + composite back), the edit-mode detector (lazy, small,
optional), images dropped from Safari / pasted (drops.py), and the chat UI files. Fake workers, no MLX.
Run:  python tests/test_img_edit.py"""
import base64, io, json, os, struct, subprocess, sys, threading, time, zlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_img as TI  # noqa: E402  (isolated HOME, fake FLUX worker, app client)
from app import drops, img, img_det, img_edit_ops as ops  # noqa: E402

ROOT, C, wait, finished, gen_of = TI.ROOT, TI.C, TI.wait, TI.finished, TI.gen_of
img_det.VENV_PY = Path(sys.executable)
img_det.WORKER = ROOT / "tests" / "fixtures" / "fake_det_worker.py"
DCFG = Path.home() / "fake_det.json"


def png_bytes(w=16, h=12, rgba=False):
    px = b"\xff\xff\xff\xff" if rgba else b"\x80\x40\x20"
    raw = b"".join(b"\0" + px * w for _ in range(h))
    ch = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)  # noqa: E731
    return (b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6 if rgba else 2, 0, 0, 0))
            + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b""))


def src_image(name="src.png"):
    p = Path.home() / "Pictures" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(png_bytes())
    return str(p.resolve())


def test_compose():
    regs = [{"box": [0.1, 0.2, 0.4, 0.5], "text": "сделай красным", "label": "brick"},
            {"box": [0.5, 0.5, 0.9, 0.9], "text": "убери", "ref": 1}]
    cap, rows = ops.compose(regs, "")
    assert "<edit_1> (brick): сделай красным" in cap and "<edit_2>: убери (look: ref_image_1)" in cap
    assert "Keep everything else exactly as in ref_image_0" in cap
    assert rows[0] == {"id": "edit_1", "from": "ref_image_0", "src_bbox": [0.2, 0.1, 0.5, 0.4], "tgt_bbox": [0.2, 0.1, 0.5, 0.4],
                       "desc": "brick: сделай красным"}                       # [y0, x0, y1, x1] like flux3_mlx/bbox.py
    cap2, rows2 = ops.compose(regs, "сделай ночь", "annotated", 2)
    assert rows2 == [] and "ref_image_2 is the same picture with numbered coloured marks" in cap2 and "mark 1 (red, brick)" in cap2
    assert "Overall: сделай ночь." in cap2 and "lighting" not in cap2      # overall changes: no «keep the lighting»
    assert ops.compose([], "сделай ночь")[0].startswith("Edit ref_image_0. сделай ночь.")
    assert ops.norm_box([0.5, 0.9, 0.1, 0.2]) == [0.1, 0.2, 0.5, 0.9] and ops.norm_box([0.1, 0.1, 0.105, 0.5]) is None
    assert ops.norm_box(["x", 1, 2, 3]) is None and ops.norm_box([-1, -1, 2, 2]) == [0.0, 0.0, 1.0, 1.0]
    print("compose ok")


def test_florence_parse():
    a = ops.parse_florence("<s>microphone<loc_611><loc_294><loc_953><loc_513><loc_117><loc_300><loc_402><loc_531>"
                           "table<loc_0><loc_545><loc_998><loc_998></s>")     # real <OD> output on the M5 (smoke image)
    assert [o["label"] for o in a] == ["microphone", "microphone", "table"] and a[0]["box"] == [0.6115, 0.2945, 0.9535, 0.5135]
    b = ops.parse_florence("<s>a silver microphone<loc_612><loc_294><loc_953><loc_513>wall<loc_0><loc_0><loc_999><loc_999>lamp<loc_10><loc_10><loc_100><loc_200>")
    m = ops.merge_objects(a, b)
    assert [o["label"] for o in m] == ["microphone", "microphone", "table", "lamp"]   # dup + whole-frame dropped
    assert ops.parse_florence("") == [] and ops.parse_florence("garbage<loc_1>") == []
    print("florence parse ok")


IMAGE_OPS = r'''
import sys, json; sys.path.insert(0, sys.argv[1])
import img_edit_ops as e
from PIL import Image, ImageDraw
src = Image.new("RGB", (1024, 768), (200, 200, 200)); gen = Image.new("RGB", (512, 384), (255, 0, 0))
m = Image.new("RGBA", (512, 384), (0, 0, 0, 0)); ImageDraw.Draw(m).ellipse([300, 200, 400, 300], fill=(255, 255, 255, 255)); m.save(sys.argv[2])
regs = [{"box": [0.1, 0.1, 0.3, 0.3]}, {"box": [0.5, 0.5, 0.8, 0.8], "mask": sys.argv[2]}]
c = e.composite(gen, src, regs)
a = e.annotate(src, regs)
print(json.dumps({"size": c.size, "outside": c.getpixel((5, 5)), "box": c.getpixel((200, 150)), "mask": c.getpixel((700, 500)),
                  "near_mask_outside": c.getpixel((560, 420)), "ann_changed": a.getpixel((int(0.1 * 1024), 120)) != (200, 200, 200),
                  "sizes": [e.edit_size(1368, 768), e.edit_size(4000, 3000), e.edit_size(300, 4000)]}))
'''


def _pil_python():
    for py in (sys.executable, str(ROOT / ".venv-img" / "bin" / "python"), "/usr/bin/python3"):
        if Path(py).exists() and subprocess.run([py, "-c", "import PIL, numpy"], capture_output=True).returncode == 0:
            return py
    return None


def test_image_ops():
    py = _pil_python()
    if not py:
        print("image ops SKIPPED (no PIL anywhere)")
        return
    out = subprocess.run([py, "-c", IMAGE_OPS, str(ROOT / "app"), str(Path.home() / "m.png")], capture_output=True, text=True, timeout=60)
    r = json.loads(out.stdout.strip().splitlines()[-1]) if out.returncode == 0 else None
    assert r, out.stderr[-800:]
    assert r["size"] == [1024, 768] and r["outside"] == [200, 200, 200] and r["box"] == [255, 0, 0] and r["mask"] == [255, 0, 0]
    assert r["near_mask_outside"] == [200, 200, 200] and r["ann_changed"]                 # unmarked pixels stay identical
    assert r["sizes"][0] == [1360, 768] and r["sizes"][1][0] * r["sizes"][1][1] <= 1_600_000 and r["sizes"][2][1] <= 2048
    assert all(v % 16 == 0 for s in r["sizes"] for v in s)
    print("image ops ok (" + py + ")")


def test_edit_api():
    TI.install()
    TI.cfg(step_s=0.005)
    src = src_image()
    ref = src_image("ref.png")
    mask = "data:image/png;base64," + base64.b64encode(png_bytes(8, 6, True)).decode()
    body = {"source": src, "text": "", "regions": [
        {"kind": "box", "box": [0.61, 0.29, 0.95, 0.51], "text": "сделай микрофон золотым", "label": "microphone", "ref": ref},
        {"kind": "mask", "box": [0.1, 0.6, 0.3, 0.9], "text": "убери кружку", "mask": mask},
        {"kind": "box", "box": [0.2, 0.2, 0.2, 0.2], "text": "пустая рамка"},          # degenerate -> dropped
        {"kind": "box", "box": [0.2, 0.2, 0.5, 0.5], "text": "   "}]}                   # no text -> dropped
    r = C.post("/img/api/edit", json=body).get_json()
    assert r["ok"], r
    g, sid = r["gen"], r["session"]
    assert g["preset"] == "edit" and g["width"] is None and g["refs"] == [src, ref]
    e = g["edit"]
    assert e["composite"] is True and e["mode"] == "boxes" and len(e["regions"]) == 2
    assert e["regions"][0]["ref"] == ref and e["regions"][1]["kind"] == "mask" and Path(e["regions"][1]["mask"]).parent == img.EDITS
    assert [b["id"] for b in g["boxes"]] == ["edit_1", "edit_2"] and g["boxes"][1]["src_bbox"] == [0.6, 0.1, 0.9, 0.3]
    assert "<edit_1> (microphone): сделай микрофон золотым (look: ref_image_1)" in g["caption"] and "<edit_2>" in g["caption"]
    assert g["prompt"] == "microphone: сделай микрофон золотым; убери кружку" and g["edit_of"] == {"path": src}
    done = wait(lambda: finished(sid, g["id"]))
    assert done["status"] == "done", done
    rec = done["results"][0]["record"]
    assert rec["composited"] and rec["boxes"] == g["boxes"] and rec["caption"] == g["caption"]   # the job carried caption + boxes
    assert rec["edit"]["source"] == src and rec["edit"]["annotate"] is False
    assert rec["edit"]["regions"][1]["mask"] == e["regions"][1]["mask"] and rec["edit"]["regions"][0]["mask"] is None
    # «Ещё вариант»: reuse the stored mask; a mask path outside img/edits is ignored (the region becomes a box)
    again = C.post("/img/api/edit", json={"source": src, "session": sid, "regions": [
        {"kind": "mask", "box": [0.1, 0.6, 0.3, 0.9], "text": "убери кружку", "mask_path": e["regions"][1]["mask"]},
        {"kind": "mask", "box": [0.1, 0.1, 0.3, 0.3], "text": "x", "mask_path": "/etc/hosts"}]}).get_json()
    assert again["ok"] and again["session"] == sid
    ar = again["gen"]["edit"]["regions"]
    assert ar[0]["mask"] == e["regions"][1]["mask"] and ar[1]["kind"] == "box" and "mask" not in ar[1]
    # follow-up text in the chat (no regions): overall edit, no composite, extra refs cited
    fu = C.post("/img/api/edit", json={"source": src, "session": sid, "text": "сделай ночь, неон", "refs": [ref, "/etc/hosts"],
                                       "edit_of": {"gen": g["id"], "k": 0, "path": src}}).get_json()
    assert fu["ok"] and fu["gen"]["edit"]["composite"] is False and fu["gen"]["boxes"] == [] and fu["gen"]["refs"] == [src, ref]
    assert "Use ref_image_1 as references" in fu["gen"]["caption"] and fu["gen"]["prompt"] == "сделай ночь, неон"
    # regions + overall text: composite off by default (overall changes), forced on when asked
    both = C.post("/img/api/edit", json={"source": src, "session": sid, "text": "теплее", "regions": body["regions"][:1]}).get_json()["gen"]
    assert both["edit"]["composite"] is False
    forced = C.post("/img/api/edit", json={"source": src, "session": sid, "text": "теплее", "composite": True, "mode": "annotated",
                                           "regions": body["regions"][:1]}).get_json()["gen"]
    assert forced["edit"]["composite"] is True and forced["boxes"] == [] and "ref_image_2 is the same picture" in forced["caption"]
    wait(lambda: not img.generating(), 30)
    f = gen_of(sid, forced["id"])["results"][0]["record"]
    assert f["edit"]["annotate"] is True and f["edit"]["composite"] is True
    s = C.get(f"/img/api/session/{sid}").get_json()["session"]
    assert len(s["items"]) == 5                                                     # one chat: every edit is a message
    # errors
    assert C.post("/img/api/edit", json={"source": src}).status_code == 400
    assert C.post("/img/api/edit", json={"source": "/etc/hosts", "text": "x"}).status_code == 400
    assert C.post("/img/api/edit", json={"source": str(Path.home() / "nope.png"), "text": "x"}).status_code == 400
    assert C.post("/img/api/edit", json={"source": src, "regions": [{"kind": "mask", "box": [0, 0, 1, 1], "text": "x",
                                                                     "mask": "data:image/png;base64,AAAA"}]}).get_json()["gen"]["edit"]["regions"][0]["kind"] == "box"
    wait(lambda: not img.generating(), 30)
    print("edit api ok")


def test_detector():
    src = src_image("det.png")
    for f in img_det.MODEL["files"]:
        p = img_det.model_dir() / f
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{}")
    DCFG.write_text("{}")
    TI.MEM.update(avail_gb=1.0)
    r = C.post("/img/api/detect", json={"path": src}).get_json()
    assert not r["ok"] and r["status"] == "unavailable" and "Мало свободной памяти" in r["note"] and not img_det.running()
    TI.MEM.update(avail_gb=30.0)
    r = C.post("/img/api/detect", json={"path": src}).get_json()
    assert r["ok"] and [o["label"] for o in r["objects"]] == ["microphone", "table"] and img_det.running()
    assert C.post("/img/api/detect", json={"path": src}).get_json().get("cached")
    assert C.post("/img/api/detect", json={"path": "/etc/hosts"}).status_code == 400
    DCFG.write_text(json.dumps({"fail": True}))
    os.utime(src, (time.time() + 5, time.time() + 5))                               # new mtime -> not cached
    r = C.post("/img/api/detect", json={"path": src}).get_json()
    assert not r["ok"] and r["status"] == "error" and "boom" in r["note"] and img_det.running()
    DCFG.write_text(json.dumps({"crash": True}))
    os.utime(src, (time.time() + 9, time.time() + 9))
    r = C.post("/img/api/detect", json={"path": src}).get_json()
    assert not r["ok"] and not img_det.running()
    DCFG.write_text("{}")
    os.utime(src, (time.time() + 12, time.time() + 12))
    assert C.post("/img/api/detect", json={"path": src}).get_json()["ok"]
    # FLUX in low-memory mode unloads the detector before loading
    img.stop()
    TI.MEM.update(avail_gb=10.0)
    g = C.post("/img/api/generate", json={"prompt": "low"}).get_json()
    wait(lambda: finished(g["session"], g["gen"]["id"]))
    assert not img_det.running()
    TI.MEM.update(avail_gb=30.0)
    # idle unload
    assert C.post("/img/api/detect", json={"path": src_image("det2.png")}).get_json()["ok"] and img_det.running()
    old = img_det.IDLE_S
    img_det.IDLE_S = 0.3
    img_det._st["last"] = time.time()
    img_det._reaper = None
    img_det._ensure_reaper()
    wait(lambda: not img_det.running(), 5, "detector idle unload")
    img_det.IDLE_S = old
    # not installed
    (img_det.model_dir() / "model.safetensors").unlink()
    r = C.post("/img/api/detect", json={"path": src_image("det3.png")}).get_json()
    assert r["status"] == "unavailable" and "кисть и лассо" in r["note"]
    img.shutdown()
    print("detector ok")


def test_real_det_worker_protocol():
    p = subprocess.run([sys.executable, str(ROOT / "app" / "det_worker.py"), str(os.getpid()), "--model", "/nonexistent"],
                       capture_output=True, text=True, timeout=60, input="")
    lines = [json.loads(x) for x in p.stdout.splitlines() if x.strip()]
    assert lines and lines[0]["ev"] == "fatal" and p.returncode == 1, (p.stdout, p.stderr[-400:])
    print("det worker protocol ok")


class _H(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body, ct = (png_bytes(), "image/png") if self.path.startswith("/pic") else (b"<html>no</html>", "text/html")
        self.send_response(200)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def test_drops():
    raw = png_bytes()
    r = C.post("/api/drop/upload", json={"name": "Снимок экрана.png", "data": "data:image/png;base64," + base64.b64encode(raw).decode()}).get_json()
    assert r["ok"] and Path(r["path"]).read_bytes() == raw and Path(r["path"]).parent.parent == drops.DROPS and r["path"].endswith(".png")
    assert C.post("/api/drop/upload", json={"data": "data:image/png;base64," + base64.b64encode(b"hello").decode()}).status_code == 400
    assert C.post("/api/drop/upload", json={"data": "nope"}).status_code == 400
    assert drops.sniff(b"RIFF\0\0\0\0WEBPVP8 ") == "webp" and drops.sniff(b"\0\0\0\x1cftypheic") == "heic"
    assert drops.sniff(b"\0\0\0\x1cftypavif") == "avif" and drops.sniff(b"\xff\xd8\xff\xe0") == "jpg" and drops.sniff(b"<html>") is None
    srv = HTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    r = C.post("/api/drop/fetch", json={"url": base + "/pic/photo.webp?x=1"}).get_json()        # what Safari's drag carries
    assert r["ok"] and Path(r["path"]).read_bytes() == raw and r["path"].endswith(".png") and "photo" in Path(r["path"]).name
    r = C.post("/api/drop/fetch", json={"url": base + "/page"})
    assert r.status_code == 400 and "не картинка" in r.get_json()["error"]
    assert C.post("/api/drop/fetch", json={"url": "file:///etc/hosts"}).status_code == 400
    assert C.post("/api/drop/fetch", json={"url": "data:image/png;base64," + base64.b64encode(raw).decode()}).get_json()["ok"]
    old = drops.MAX_BYTES
    drops.MAX_BYTES = 10
    assert C.post("/api/drop/fetch", json={"url": base + "/pic/a.png"}).status_code == 400
    drops.MAX_BYTES = old
    srv.shutdown()
    # dropped image path is accepted as an IMG reference and a CC attachment path
    g = C.post("/img/api/generate", json={"prompt": "как тут", "refs": [r_path := C.post("/api/drop/upload", json={"data": "data:image/png;base64," + base64.b64encode(raw).decode()}).get_json()["path"]]}).get_json()
    assert g["ok"] and g["gen"]["refs"] == [str(Path(r_path).resolve())]
    wait(lambda: not img.generating(), 30)
    img.shutdown()
    print("drops ok")


def test_frontend():
    st = ROOT / "app" / "static"
    ed, js, app_js, cc_js, html, css = ((st / f).read_text() for f in ("img_edit.js", "img.js", "app.js", "cc.js", "index.html", "vg.css"))
    main = (ROOT / "app" / "main.py").read_text()
    for s in ("Опиши свои правки…", "Сгенерировать", "Отменить", "Готово", "/api/detect", "Остальное не трогать", "undo", "redo",
              "lasso", "brush", "eraser", "zoomAt", "toDataURL(\"image/png\")", "VG.imgEditor"):
        assert s in ed, s
    assert html.index("/static/img.js") < html.index("/static/img_edit.js")
    for s in ("submitEdit", "/api/edit", "Правка этой картинки", "stopAll", "stopping", "Править в чате", "editBubble", "acceptsImages: true",
              "VG.pasteInto(t, addRefs"):
        assert s in js, s
    for s in ("VG.imagesToPaths", "/api/drop/fetch", "/api/drop/upload", "text/uri-list", "text/html", "VG.pasteInto", "VG.bindImagePaste", "nativeDropAt"):
        assert s in app_js, s
    assert "acceptsImages: true" in cc_js and "VG.pasteInto(t" in cc_js and "VG.bindImagePaste" in cc_js
    assert "def paste_any" in main and "public.tiff" in main and "readObjectsForClasses_options_" in main
    assert ".ie-pop" in css and ".send.enter.stopping" in css
    print("frontend ok")


if __name__ == "__main__":
    test_compose()
    test_florence_parse()
    test_image_ops()
    test_edit_api()
    test_detector()
    test_real_det_worker_protocol()
    test_drops()
    test_frontend()
    print("all ok")
