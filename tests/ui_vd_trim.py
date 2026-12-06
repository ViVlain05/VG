"""Headless-browser check of VD «Вырезать кусок» (box only; playwright + /usr/bin/google-chrome; real yt-dlp via VG_TEST_YTDLP).
Run:  python tests/ui_vd_trim.py [outdir]  -> v28_trim_*.png"""
import http.server, os, re, subprocess, sys, tempfile, threading, time
from pathlib import Path
os.environ["HOME"] = tempfile.mkdtemp(prefix="vgvdui")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import server, vd  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/workspace/uploads"); OUT.mkdir(parents=True, exist_ok=True)
TMP = Path(os.environ["HOME"]); WWW = TMP / "www"; WWW.mkdir()
DUR = 300
ff = lambda *a: subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *a], check=True)  # noqa: E731
# a 5-minute "talk" at 360p (what the preview stream would be) + YouTube-like storyboard sheets (5x5 tiles, a tile every 4 s)
ff("-f", "lavfi", "-i", f"testsrc2=s=640x360:r=25:d={DUR}", "-f", "lavfi", "-i", f"sine=f=330:d={DUR}", "-vf",
   "drawtext=text='%{pts\\:hms}':x=20:y=300:fontsize=34:fontcolor=white:box=1:boxcolor=black@0.6", "-c:v", "libx264", "-preset", "ultrafast",
   "-g", "250", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", "-shortest", str(WWW / "clip.mp4"))
ff("-i", str(WWW / "clip.mp4"), "-vf", "fps=1/4,scale=160:90,tile=5x5", "-q:v", "4", str(WWW / "M%d.jpg"))
sheets = sorted(WWW.glob("M*.jpg"), key=lambda p: int(p.stem[1:]))


class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(WWW), **k)

    def log_message(self, *a):
        pass

    def do_GET(self):
        p = Path(self.translate_path(self.path)); rng = self.headers.get("Range")
        if not p.is_file() or not rng:
            return super().do_GET()
        size = p.stat().st_size
        m = re.match(r"bytes=(\d+)-(\d*)", rng); a = int(m.group(1)); b = int(m.group(2)) if m.group(2) else size - 1
        b = min(b, size - 1)
        self.send_response(206); self.send_header("Content-Type", "video/mp4"); self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Range", f"bytes {a}-{b}/{size}"); self.send_header("Content-Length", str(b - a + 1)); self.end_headers()
        with open(p, "rb") as f:
            f.seek(a); self.wfile.write(f.read(b - a + 1))


hs = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=hs.serve_forever, daemon=True).start()
B = f"http://127.0.0.1:{hs.server_port}"
INFO = {"id": "dQw", "title": "Интервью: как мы снимали подкаст", "duration": DUR, "uploader": "Студия VG", "extractor_key": "Youtube",
        "webpage_url": f"{B}/clip.mp4", "thumbnail": None, "formats": [
            {"format_id": "sb0", "format_note": "storyboard", "ext": "mhtml", "protocol": "mhtml", "vcodec": "none", "acodec": "none", "width": 160,
             "height": 90, "rows": 5, "columns": 5, "fps": 0.25, "fragments": [{"url": f"{B}/{p.name}", "duration": 100.0} for p in sheets]},
            {"format_id": "18", "ext": "mp4", "protocol": "http", "vcodec": "avc1.42001E", "acodec": "mp4a.40.2", "width": 640, "height": 360,
             "url": f"{B}/clip.mp4", "filesize": 9_000_000},
            {"format_id": "137", "ext": "mp4", "protocol": "http", "vcodec": "avc1.640028", "acodec": "none", "width": 1920, "height": 1080,
             "url": f"{B}/clip.mp4", "filesize": 210_000_000},
            {"format_id": "22", "ext": "mp4", "protocol": "http", "vcodec": "avc1.64001F", "acodec": "none", "width": 1280, "height": 720,
             "url": f"{B}/clip.mp4", "filesize": 95_000_000},
            {"format_id": "140", "ext": "m4a", "protocol": "http", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 129, "url": f"{B}/clip.mp4",
             "filesize": 4_800_000}]}
vd.run_info = lambda url: (INFO, [])
vd._cache_thumb = lambda urls: None
vd.DOWNLOAD_DIR = TMP / "VidLoad"; vd.DOWNLOAD_DIR.mkdir()
real = os.environ.get("VG_TEST_YTDLP")
if real:
    vd.YTDLP = real
    # the local file has one format when yt-dlp re-reads it (generic extractor): any quality button downloads it
    _bo = vd.build_options
    vd.build_options = lambda info: [dict(o, selector="b") for o in _bo(info)]
app = server.create_app()
srv = make_server("127.0.0.1", 0, app, threaded=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_port}/"


def shot(page, name):
    page.screenshot(path=str(OUT / f"v28_trim_{name}.png")); print("shot", name)


with sync_playwright() as p:
    br = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])
    ctx = br.new_context(viewport={"width": 1180, "height": 860}, device_scale_factor=2)
    page = ctx.new_page(); errs = []
    page.on("pageerror", lambda e: errs.append(str(e)))
    page.goto(URL)
    page.evaluate("VG.switchMode('vd')"); page.wait_for_timeout(500)
    page.fill("#vd-url", "https://www.youtube.com/watch?v=dQw"); page.keyboard.press("Enter")
    page.wait_for_selector("#vd-video.show"); page.wait_for_timeout(400)
    shot(page, "1_quality_with_button")
    page.click("#vd-trimBtn")
    page.wait_for_selector("#vd-trim.show")
    page.wait_for_function("document.getElementById('vd-tvideo').readyState >= 2", timeout=20000)
    # typed timecodes
    page.fill("#vd-tin", "1:20"); page.keyboard.press("Enter")
    page.fill("#vd-tout", "3:45.5"); page.keyboard.press("Enter")
    page.wait_for_timeout(600)
    assert page.input_value("#vd-tin") == "1:20.0" and page.input_value("#vd-tout") == "3:45.5"
    # drag the playhead / hover: storyboard thumb shows up
    box = page.locator("#vd-tline").bounding_box()
    page.mouse.move(box["x"] + box["width"] * 0.55, box["y"] + 30)
    page.mouse.down(); page.mouse.move(box["x"] + box["width"] * 0.6, box["y"] + 30, steps=4); page.mouse.up()
    page.mouse.move(box["x"] + box["width"] * 0.62, box["y"] + 30)
    page.wait_for_timeout(900)
    t = page.evaluate("document.getElementById('vd-tvideo').currentTime")
    assert 170 < t < 190, t
    assert "Кусок 2:25.5 из 5:00" in page.inner_text("#vd-tlen"), page.inner_text("#vd-tlen")
    shot(page, "2_player_scrub")
    # drag the right handle back to ~3:00 with the mouse
    h = page.locator("#vd-tsel .h.r").bounding_box()
    page.mouse.move(h["x"] + 7, h["y"] + 20); page.mouse.down()
    page.mouse.move(box["x"] + box["width"] * 0.6, h["y"] + 20, steps=6); page.mouse.up()
    page.wait_for_timeout(300)
    out = page.input_value("#vd-tout")
    assert out.startswith("2:5") or out.startswith("3:0"), out
    page.fill("#vd-tout", "3:45.5"); page.keyboard.press("Enter")
    # play inside the selection
    page.evaluate("document.getElementById('vd-tvideo').muted = true")
    page.click("#vd-tplay"); page.wait_for_timeout(1500)
    t = page.evaluate("document.getElementById('vd-tvideo').currentTime")
    assert 80 <= t < 84, t
    page.click("#vd-tplay")
    shot(page, "3_player_selection")
    page.click("#vd-tok"); page.wait_for_timeout(500)
    assert "1:20–3:45" in page.inner_text("#vd-trimBtn") and "on" in page.get_attribute("#vd-trimBtn", "class")   # v32: range on the lit scissors
    sizes = page.inner_text("#vd-qlist")
    shot(page, "4_quality_for_piece")
    page.locator("#vd-qlist .q").nth(2).click()      # 720p
    page.wait_for_function("document.getElementById('vd-pct').textContent === 'Готово' || !document.getElementById('vd-perr').classList.contains('hidden')", timeout=120000)
    page.wait_for_timeout(300)
    shot(page, "5_piece_done")
    assert page.inner_text("#vd-pct") == "Готово", page.inner_text("#vd-perr")
    path = next(vd.DOWNLOAD_DIR.glob("*.mp4"))
    d = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout)
    print("file:", path.name, "duration", d)
    assert "[01.20-03.45]" in path.name and abs(d - 145.5) < 0.3, (path.name, d)
    assert not errs, errs
    br.close()
srv.shutdown(); hs.shutdown()
print("ui trim ok")
