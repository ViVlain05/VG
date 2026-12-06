"""Headless-browser check of the VD one-line input (v32): link + typed / spoken task in the SAME line (mic only inserts the
text, Enter sends) -> the card already has the trim applied (blue scissors with the range, no trim window) -> pick a quality
-> only that piece downloads; ambiguous -> inline «Так понял?»; several links + «из всех 1440 первые 10 секунд» -> auto-queued,
nearest lower resolution marked, per-item + total progress (real yt-dlp via VG_TEST_YTDLP).  The mic is mocked (GigaAM runs
only on the Mac).  Run:  python tests/ui_vd_task.py [outdir]  -> v32_line_*.png"""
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
TITLES = {"a1": "Подкаст, выпуск 1", "b2": "Подкаст, выпуск 2", "c3": "Подкаст, выпуск 3", "d4": "Отрывок 4", "e5": "Отрывок 5"}
for k in TITLES:                      # yt-dlp re-reads the local file by name -> distinct files for distinct batch items
    os.link(WWW / "clip.mp4", WWW / f"podcast_{k}.mp4") if not (WWW / f"podcast_{k}.mp4").exists() else None
vd.run_info = lambda url: (dict(INFO, id=url[-3:], title=TITLES.get(url[-2:], INFO["title"]),
                                webpage_url=f"{B}/podcast_{url[-2:]}.mp4" if url[-2:] in TITLES else INFO["webpage_url"]), [])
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
    page.wait_for_timeout(250)
    page.screenshot(path=str(OUT / f"v32_line_{name}.png")); print("shot", name)


with sync_playwright() as p:
    br = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])
    ctx = br.new_context(viewport={"width": 1180, "height": 860}, device_scale_factor=2)
    page = ctx.new_page(); errs = []
    page.on("pageerror", lambda e: errs.append(str(e)))
    said = {"text": "скачай всё после двадцать первой секунды"}
    page.route("**/ve/api/mic/start", lambda r: r.fulfill(json={"ok": True}))
    page.route("**/ve/api/mic/stop", lambda r: r.fulfill(json={"ok": True, "text": said["text"]}))
    page.goto(URL)
    page.evaluate("VG.switchMode('vd')"); page.wait_for_timeout(500)
    assert page.query_selector("#vd-task") is None and page.query_selector("#vd-taskForm") is None      # one line only
    assert page.is_visible("#vd-mic") and page.query_selector("#vd-form #vd-mic")
    Y = "https://www.youtube.com/watch?v=dQw"
    # 1. link, then the task said into the same line: the mic only inserts text, nothing is sent
    page.fill("#vd-url", Y)
    page.click("#vd-mic"); page.wait_for_timeout(600)
    assert "rec" in page.get_attribute("#vd-mic", "class")
    page.click("#vd-mic"); page.wait_for_timeout(1200)
    assert page.input_value("#vd-url") == Y + " " + said["text"], page.input_value("#vd-url")
    assert page.is_visible("#vd-search") and page.is_hidden("#vd-video"), "must not auto-send after voice"
    shot(page, "1_one_line_link_and_voice_task")
    # 2. Enter -> card with the trim already applied, no trim window, no «выберите качество…» block
    page.press("#vd-url", "Enter")
    page.wait_for_selector("#vd-video.show", timeout=20000); page.wait_for_timeout(700)
    assert page.is_hidden("#vd-trim"), "trim window must not open"
    assert "on" in page.get_attribute("#vd-trimBtn", "class") and page.inner_text("#vd-trimBtn").strip() == "0:21–5:00", page.inner_text("#vd-trimBtn")
    assert page.is_hidden("#vd-qhint") and "Выбери качество" not in page.inner_text("#vd-video")
    shot(page, "2_trim_applied_on_card")
    # scissors still opens the player prefilled, to adjust
    page.click("#vd-trimBtn"); page.wait_for_selector("#vd-trim.show"); page.wait_for_timeout(400)
    assert page.input_value("#vd-tin") == "0:21.0" and page.input_value("#vd-tout") == "5:00.0"
    page.fill("#vd-tin", "0:30"); page.keyboard.press("Enter"); page.click("#vd-tok"); page.wait_for_timeout(400)
    assert page.inner_text("#vd-trimBtn").strip() == "0:30–5:00"
    # 3. ambiguous -> compact inline «Так понял?» on the card, no modal
    page.click("#vd-newLink"); page.wait_for_selector("#vd-search:not(.hidden)"); page.wait_for_timeout(300)
    page.fill("#vd-url", Y + " с 10 до 70"); page.press("#vd-url", "Enter")
    page.wait_for_selector("#vd-video.show", timeout=20000); page.wait_for_timeout(600)
    assert page.is_hidden("#vd-trim") and page.is_visible("#vd-qhint")
    h = page.inner_text("#vd-qhint"); assert "Так понял? 0:10–1:10" in h, h
    shot(page, "3_ambiguous_inline")
    page.click("#vd-qhintOk"); page.wait_for_timeout(200); assert page.is_hidden("#vd-qhint")
    # 4. «обрежь с 1:10 по 2:35» -> click 720p -> only the piece downloads
    page.click("#vd-newLink"); page.wait_for_selector("#vd-search:not(.hidden)"); page.wait_for_timeout(300)
    page.fill("#vd-url", Y + " обрежь с 1:10 по 2:35"); page.keyboard.press("Enter")
    page.wait_for_selector("#vd-video.show", timeout=20000); page.wait_for_timeout(500)
    assert page.inner_text("#vd-trimBtn").strip() == "1:10–2:35"
    page.locator("#vd-qlist .q").nth(2).click()      # 720p
    page.wait_for_function("document.getElementById('vd-pct').textContent === 'Готово' || !document.getElementById('vd-perr').classList.contains('hidden')", timeout=120000)
    page.wait_for_timeout(300)
    shot(page, "4_piece_done")
    if real:
        assert page.inner_text("#vd-pct") == "Готово", page.inner_text("#vd-perr")
        path = next(vd.DOWNLOAD_DIR.glob("*[01.10-02.35]*.mp4"))
        d = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout)
        print("file:", path.name, "duration", d)
        assert abs(d - 85) < 0.3, (path.name, d)
    # 5. several links, no batch intent -> a card per video, quality chosen per item
    page.click("#vd-againBtn"); page.wait_for_selector("#vd-search:not(.hidden)"); page.wait_for_timeout(300)
    page.fill("#vd-url", f"{Y}&x=a1 {Y}&x=b2")
    page.press("#vd-url", "Enter")
    page.wait_for_selector("#vd-batch:not(.hidden)", timeout=20000)
    page.wait_for_function("document.querySelectorAll('#vd-blist .bqs').length === 2", timeout=20000)
    assert "выбери качество" in page.inner_text("#vd-bTotal")
    shot(page, "5_several_links_cards")
    page.click("#vd-bNew"); page.wait_for_selector("#vd-search:not(.hidden)"); page.wait_for_timeout(300)
    # 6. batch: three links + «из всех 1440 первые 10 секунд» -> auto-queued, 1080p marked as nearest lower, 10 s pieces
    page.evaluate("t => { const u = document.getElementById('vd-url'); u.focus(); }", None)
    page.evaluate("""t => { const dt = new DataTransfer(); dt.setData('text/plain', t);
        document.getElementById('vd-url').dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true})); }""",
        f"{Y}&x=a1\n{Y}&x=b2\n{Y}&x=c3")
    assert "\n" not in page.input_value("#vd-url") and page.input_value("#vd-url").count("https://") == 3, page.input_value("#vd-url")
    page.type("#vd-url", " из всех 1440 первые 10 секунд")
    page.press("#vd-url", "Enter")
    page.wait_for_selector("#vd-batch:not(.hidden)", timeout=20000)
    page.wait_for_function("document.querySelectorAll('#vd-blist .bitem').length === 3 && [...document.querySelectorAll('#vd-blist .bm')].some(e => /%|Подготовка/.test(e.textContent))", timeout=30000)
    m = page.inner_text("#vd-blist"); assert "нет 1440p" in m and "✂ 0:00–0:10" in m, m
    shot(page, "6_batch_running")
    page.wait_for_function("!document.getElementById('vd-bDone').classList.contains('hidden') || document.querySelectorAll('#vd-blist .bitem.err').length", timeout=240000)
    page.wait_for_timeout(300)
    t = page.inner_text("#vd-bTotal"); print("batch total:", t)
    shot(page, "7_batch_done")
    if real:
        assert t.startswith("3 из 3 готово · 100%"), (t, page.inner_text("#vd-blist"))
        cuts = sorted(vd.DOWNLOAD_DIR.glob("podcast_*[00.00-00.10]*"))
        assert len(cuts) == 3, cuts
        for c in cuts:
            d = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(c)], capture_output=True, text=True).stdout)
            assert abs(d - 10) < 0.3, (c.name, d)
        print("batch files:", [c.name for c in cuts])
    # 7. v33: audio-only batch where YouTube refuses one item twice -> «Повторить» + «повторить ошибки», then it works
    page.click("#vd-bAgain"); page.wait_for_selector("#vd-search:not(.hidden)"); page.wait_for_timeout(300)
    fails = {"n": 0}
    def dl_route(route):
        if "d4" in (vd.INFOS.get((route.request.post_data_json or {}).get("token"), {}).get("url") or "") and fails["n"] < 2:
            fails["n"] += 1
            return route.fulfill(json={"ok": False, "error": "YouTube просит вход. Открой youtube.com в Safari, проверь, что ты в аккаунте, и попробуй ещё раз через пару секунд"})
        route.continue_()
    page.route("**/vd/api/download", dl_route)
    page.fill("#vd-url", f"{Y}&x=d4 {Y}&x=e5 Скачай эти ссылки, только аудио.")
    page.press("#vd-url", "Enter")
    page.wait_for_selector("#vd-blist .bretry", timeout=60000)
    page.wait_for_function("!document.getElementById('vd-bRetryAll').classList.contains('hidden')", timeout=60000)
    assert fails["n"] == 2, fails                      # the first try + one quiet automatic retry
    t = page.inner_text("#vd-bTotal"); assert "1 из 2 готово" in t and "ошибок: 1" in t, t
    assert "Только звук" in page.inner_text("#vd-blist")
    shot(page, "8_batch_retry_button")
    page.click("#vd-bRetryAll")
    try:
        page.wait_for_function("!document.getElementById('vd-bDone').classList.contains('hidden') && !document.querySelector('#vd-blist .bitem.err')", timeout=60000)
    except Exception:
        print("DBG", page.inner_text("#vd-bTotal"), "|", page.inner_text("#vd-blist")); raise
    t = page.inner_text("#vd-bTotal"); assert t.startswith("2 из 2 готово · 100%"), t
    shot(page, "9_batch_retried_ok")
    assert not errs, errs
    br.close()
srv.shutdown(); hs.shutdown()
print("ui line ok")
