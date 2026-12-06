"""VD «Вырезать кусок» (HIV-7 v28): preview stream choice, storyboard, the Range proxy, and a real partial download
(yt-dlp --download-sections from a local HTTP server) with exact cuts.  Run:  python tests/test_vd_trim.py
Uses a real yt-dlp when VG_TEST_YTDLP points to one (box: /tmp/ytvenv/bin/yt-dlp), otherwise a fake that checks the args."""
import http.server, json, os, re, subprocess, sys, tempfile, threading, time
from pathlib import Path
os.environ["HOME"] = tempfile.mkdtemp(prefix="vgvdt")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import server, vd  # noqa: E402

TMP = Path(os.environ["HOME"])
SRC = TMP / "www" / "clip.mp4"
SRC.parent.mkdir()
subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=12", "-f", "lavfi",
                "-i", "sine=f=440:d=12", "-c:v", "libx264", "-preset", "ultrafast", "-g", "250", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                str(SRC)], check=True)
(SRC.parent / "sb_0.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 4000)


class H(http.server.SimpleHTTPRequestHandler):
    """Static files with Range support (python's server ignores Range)."""
    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(SRC.parent), **k)

    def log_message(self, *a):
        pass

    def do_GET(self):
        p = Path(self.translate_path(self.path))
        rng = self.headers.get("Range")
        if not p.is_file() or not rng:
            return super().do_GET()
        data = p.read_bytes()
        m = re.match(r"bytes=(\d+)-(\d*)", rng)
        a = int(m.group(1)); b = int(m.group(2)) if m.group(2) else len(data) - 1
        self.send_response(206)
        self.send_header("Content-Type", "video/mp4"); self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Range", f"bytes {a}-{b}/{len(data)}"); self.send_header("Content-Length", str(b - a + 1))
        self.end_headers(); self.wfile.write(data[a:b + 1])


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_port}"

YT = [  # trimmed yt-dlp -J of a YouTube video: storyboards, progressive 18, DASH video/audio
    {"format_id": "sb2", "format_note": "storyboard", "ext": "mhtml", "protocol": "mhtml", "vcodec": "none", "acodec": "none", "width": 80, "height": 45,
     "rows": 10, "columns": 10, "fps": 0.5, "fragments": [{"url": "https://i.ytimg.com/sb/x/storyboard3_L1/M0.jpg", "duration": 200.0}]},
    {"format_id": "sb0", "format_note": "storyboard", "ext": "mhtml", "protocol": "mhtml", "vcodec": "none", "acodec": "none", "width": 320, "height": 180,
     "rows": 3, "columns": 3, "fps": 0.5, "fragments": [{"url": f"{BASE}/sb_0.jpg", "duration": 18.0}, {"url": "https://i.ytimg.com/sb/x/M1.jpg", "duration": 18.0}]},
    {"format_id": "18", "ext": "mp4", "protocol": "https", "vcodec": "avc1.42001E", "acodec": "mp4a.40.2", "width": 640, "height": 360, "url": f"{BASE}/clip.mp4",
     "http_headers": {"User-Agent": "UA-test", "Referer": "https://www.youtube.com/"}},
    {"format_id": "134", "ext": "mp4", "protocol": "https", "vcodec": "avc1.4d401e", "acodec": "none", "width": 640, "height": 360, "url": "https://x/134"},
    {"format_id": "137", "ext": "mp4", "protocol": "https", "vcodec": "avc1.640028", "acodec": "none", "width": 1920, "height": 1080, "url": "https://x/137", "tbr": 4000},
    {"format_id": "140", "ext": "m4a", "protocol": "https", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 129, "url": "https://x/140"},
]


def test_choice():
    pv = vd.preview_format({"formats": YT})
    assert pv["kind"] == "mp4" and pv["url"].endswith("/clip.mp4") and pv["audio"] and pv["headers"]["Referer"].startswith("https://www.youtube")
    sb = vd.storyboard({"formats": YT})
    assert sb["w"] == 320 and sb["rows"] == 3 and sb["cols"] == 3 and abs(sb["tile"] - 2.0) < 1e-9 and len(sb["frags"]) == 2
    # no progressive: muted DASH video-only preview at ≤480p
    pv = vd.preview_format({"formats": [f for f in YT if f["format_id"] != "18"]})
    assert pv["url"] == "https://x/134" and not pv["audio"]
    # Pinterest: HLS only -> WebKit plays the manifest itself; the Pinterest fix is still in place
    pin = [{"format_id": "V_HLSV3_MOBILE-450", "ext": "mp4", "protocol": "m3u8_native", "vcodec": "avc1.64080D", "acodec": "none", "width": 234, "height": 416,
            "url": "https://v1.pinimg.com/a/450.m3u8", "manifest_url": "https://v1.pinimg.com/a/master.m3u8"},
           {"format_id": "V_HLSV3_MOBILE-2400", "ext": "mp4", "protocol": "m3u8_native", "vcodec": "avc1.64081F", "acodec": "none", "width": 720,
            "height": 1280, "url": "https://v1.pinimg.com/a/2400.m3u8"}]
    pv = vd.preview_format({"formats": pin})
    assert pv["kind"] == "hls" and pv["url"].endswith("master.m3u8")
    assert vd._fix_pinterest("https://ru.pinterest.com/pin/some-title--1102326446308305319/") == "https://www.pinterest.com/pin/1102326446308305319/"
    # a direct file (generic extractor): codecs unknown
    pv = vd.preview_format({"url": f"{BASE}/clip.mp4", "ext": "mp4", "protocol": "http"})
    assert pv and pv["kind"] == "mp4"
    assert vd.section_name(80, 225.5) == "[01.20-03.45]" and vd.section_name(3700, 3725) == "[1.01.40-1.02.05]"
    print("choice ok")


app = server.create_app()
C = app.test_client()


def info_for(url, formats=None, duration=12.0):
    i = {"id": "x", "title": "Тестовое видео", "duration": duration, "webpage_url": url, "extractor_key": "Generic", "ext": "mp4"}
    if formats:
        i["formats"] = formats
    else:
        i.update(url=url, protocol="http")
    return i


def test_routes():
    vd.run_info = lambda url: (info_for(url, YT), [])
    vd._cache_thumb = lambda urls: None
    r = C.post("/vd/api/info", json={"url": "https://www.youtube.com/watch?v=abc"}).get_json()
    assert r["ok"] and r["preview"]["url"] == f"/vd/preview/{r['token']}" and r["storyboard"]["frags"][0] == f"/vd/sb/{r['token']}/0"
    full = SRC.read_bytes()
    g = C.get(r["preview"]["url"], headers={"Range": "bytes=100-199"})
    assert g.status_code == 206 and g.data == full[100:200] and g.headers["Content-Range"].startswith("bytes 100-199/"), (g.status_code, g.headers)
    g = C.get(r["storyboard"]["frags"][0])
    assert g.status_code == 200 and g.data.startswith(b"\xff\xd8")
    assert C.get(f"/vd/sb/{r['token']}/7").status_code == 404 and C.get("/vd/preview/nope").status_code == 404
    bad = C.post("/vd/api/download", json={"token": r["token"], "key": r["options"][0]["key"], "start": 5, "end": 5.1})
    assert bad.status_code == 400
    print("routes ok")


def wait(job, t=90):
    end = time.time() + t
    seen = []
    while time.time() < end:
        j = C.get(f"/vd/api/job/{job}").get_json()
        seen.append(j.get("percent") or 0)
        if j["state"] in ("done", "error"):
            return j, seen
        time.sleep(0.2)
    raise AssertionError("timeout")


def dur(p):
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p],
                                capture_output=True, text=True).stdout.strip())


def test_partial_download():
    vd.DOWNLOAD_DIR = TMP / "dl"; vd.DOWNLOAD_DIR.mkdir()
    real = os.environ.get("VG_TEST_YTDLP")
    argfile = TMP / "args.json"
    if real and Path(real).exists():
        vd.YTDLP = real
    else:   # fake yt-dlp: records the args, prints ffmpeg-like progress, cuts with ffmpeg like yt-dlp would
        fake = TMP / "yt-dlp"
        fake.write_text(f"""#!{sys.executable}
import json, re, subprocess, sys, time
a = sys.argv[1:]
json.dump(a, open({str(argfile)!r}, "w"))
sec = a[a.index("--download-sections") + 1] if "--download-sections" in a else None
s, e = (float(x) for x in sec[1:].split("-")) if sec else (0, 12)
out = a[a.index("-o") + 1].replace("%(title).120B", "Тестовое видео").replace("%(ext)s", "mp4")
for t in (0.8, 1.6, 2.4):
    print(f"frame=1 fps=0 size=1kB time=00:00:0{{t:.2f}} bitrate=1k speed=4.0x", flush=True); time.sleep(0.35)
subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(s), "-i", {str(SRC)!r}, "-t", str(e - s), "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", out], check=True)
open(a[a.index("--print-to-file") + 2], "w").write(out + "\\n")
""")
        fake.chmod(0o755)
        vd.YTDLP = str(fake)
    vd.run_info = lambda url: (info_for(url), [])
    r = C.post("/vd/api/info", json={"url": f"{BASE}/clip.mp4"}).get_json()
    assert r["ok"] and r["preview"]["kind"] == "mp4", r
    key = r["options"][0]["key"]
    j = C.post("/vd/api/download", json={"token": r["token"], "key": key, "start": 3.0, "end": 7.5}).get_json()
    job, seen = wait(j["job"])
    assert job["state"] == "done", job
    assert "[00.03-00.07]" in Path(job["path"]).name, job["path"]
    d = dur(job["path"])
    assert abs(d - 4.5) < 0.25, d                               # accurate cut: 4.5 s, not snapped to the 10 s GOP
    if not real:
        a = json.loads(argfile.read_text())
        assert a[a.index("--download-sections") + 1] == "*3.000-7.500" and "--force-keyframes-at-cuts" in a
        assert any(0 < x < 100 for x in seen), seen             # progress from ffmpeg time= lines
    # fast (keyframe) mode drops the re-encode flag; the whole range is a normal download
    vd.YTDLP_CALLS = []
    j = C.post("/vd/api/download", json={"token": r["token"], "key": key, "start": 0, "end": 12}).get_json()
    assert vd.JOBS[j["job"]]["section"] is None
    wait(j["job"])
    j = C.post("/vd/api/download", json={"token": r["token"], "key": key, "start": 1, "end": 4, "accurate": False}).get_json()
    assert vd.JOBS[j["job"]]["section"] == {"start": 1.0, "end": 4.0, "accurate": False}
    job, _ = wait(j["job"])
    assert job["state"] == "done", job
    print("partial download ok", "(real yt-dlp)" if real else "(fake yt-dlp)", round(d, 2), "progress seen:", sorted(set(round(x) for x in seen))[:8])


if __name__ == "__main__":
    test_choice()
    test_routes()
    test_partial_download()
    srv.shutdown()
    print("all ok")
