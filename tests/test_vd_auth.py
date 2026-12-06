"""VD cookies/auth (v33): every yt-dlp run gets its own copy of the cookies file, the Safari cookies text is swapped in
atomically, and a download that hits «Sign in to confirm you're not a bot» is retried with fresh cookie sources.
Run:  python tests/test_vd_auth.py"""
import os, sys, tempfile, threading, time
from pathlib import Path
os.environ["HOME"] = tempfile.mkdtemp(prefix="vgvdauth")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import vd  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="vdauth"))


def test_private_auth():
    src = TMP / "c.txt"; src.write_text("# Netscape\nGOOD\n")
    a, t = vd.private_auth(["--cookies", str(src)])
    assert a[0] == "--cookies" and a[1] != str(src) and Path(a[1]).read_text() == src.read_text() and t == Path(a[1])
    t.unlink()
    assert vd.private_auth([]) == ([], None)
    assert vd.private_auth(["--cookies-from-browser", "safari"]) == (["--cookies-from-browser", "safari"], None)
    print("private auth ok")


def fake_ytdlp(fail_plain=True):
    """fails like YouTube's bot check unless it gets a cookies file containing GOOD; writes the output path."""
    f = TMP / "yt"
    f.write_text(f"""#!/usr/bin/env python3
import sys, pathlib
a = sys.argv[1:]
c = a[a.index("--cookies") + 1] if "--cookies" in a else None
ok = c and "GOOD" in pathlib.Path(c).read_text()
open("{TMP}/calls.log", "a").write(("cookies " + pathlib.Path(c).name if c else "plain") + " -f " + a[a.index("-f") + 1] + "\\n")
if not ok:
    print("ERROR: [youtube] x: Sign in to confirm you’re not a bot. Use --cookies-from-browser or --cookies"); sys.exit(1)
out = a[a.index("-o") + 1].replace("%(title).120B", "T").replace("%(ext)s", "m4a")
pathlib.Path(out).write_bytes(b"x" * 1000)
open(a[a.index("--print-to-file") + 2], "w").write(out + "\\n")
""")
    f.chmod(0o755)
    return str(f)


def test_download_auth_retry():
    vd.YTDLP = fake_ytdlp()
    vd.DOWNLOAD_DIR = TMP / "dl"; vd.DOWNLOAD_DIR.mkdir(exist_ok=True)
    good = TMP / "good.txt"; good.write_text("GOOD\n")
    bad = TMP / "stale.txt"; bad.write_text("stale\n")
    vd.cookie_sources = lambda: [["--cookies-from-browser", "chrome"], ["--cookies", str(good)]]
    vd.HIST.add = lambda *a, **k: None
    vd._fix_container = lambda p: p
    orig_sleep = vd.time.sleep; vd.time.sleep = lambda s: None
    try:
        vd.INFOS["t"] = {"url": "https://youtu.be/x", "title": "T", "auth": ["--cookies", str(bad)], "sizes": {}, "options": {}}
        vd.JOBS["j"] = {"token": "t", "option": {"key": "audio", "label": "Только звук", "selector": "140", "kind": "audio"},
                        "state": "starting", "percent": 0}
        vd._download("j")
        j = vd.JOBS["j"]
        assert j["state"] == "done", j
        calls = (TMP / "calls.log").read_text().split("\n")
        assert calls[0].startswith("cookies c_") and "good" not in calls[0], calls      # a private copy, not the shared file
        assert calls[0].endswith("-f 140") and calls[-2].endswith("-f bestaudio[ext=m4a]/bestaudio/best"), calls   # by quality, not id
        assert vd.INFOS["t"]["auth"] == ["--cookies", str(good)]                       # remembered for the next items
        assert bad.read_text() == "stale\n" and not list(vd.COOKIE_TMP.glob("c_*")), list(vd.COOKIE_TMP.glob("c_*"))
        # no source works -> a clear error, not a hang
        good.write_text("nope\n"); vd.INFOS["t"]["auth"] = []
        vd.JOBS["j2"] = dict(vd.JOBS["j"], state="starting", percent=0); vd.JOBS["j2"].pop("path", None)
        vd._download("j2")
        assert vd.JOBS["j2"]["state"] == "error" and "вход" in vd.JOBS["j2"]["error"], vd.JOBS["j2"]
    finally:
        vd.time.sleep = orig_sleep
    print("download auth retry ok")


def test_youtube_info_cookies_first():
    seen = []
    vd.cookie_sources = lambda: [["--cookies-from-browser", "chrome"], ["--cookies", "/x/safari.txt"]]
    orig = vd.subprocess.run
    class P: returncode = 0; stdout = '{"id": "a", "formats": [{"format_id": "18"}]}'; stderr = ""
    vd.subprocess.run = lambda cmd, **k: (seen.append(cmd), P())[1]
    vd.private_auth = (lambda f: (lambda a: (list(a), None)))(vd.private_auth)
    try:
        _, auth = vd.run_info("https://www.youtube.com/watch?v=a"); assert auth == ["--cookies", "/x/safari.txt"], auth
        _, auth = vd.run_info("https://vimeo.com/1"); assert auth == [], auth
    finally:
        vd.subprocess.run = orig
    print("youtube cookies-first ok")


def test_safari_txt_atomic():
    try:
        import yt_dlp  # noqa: F401
    except ImportError:
        print("safari atomic skipped (no yt_dlp)"); return
    # many threads asking at once must all get a complete file and never see a half-written one
    vd.SAFARI_COPY.parent.mkdir(parents=True, exist_ok=True)
    vd.SAFARI_COPY.write_bytes(b"")                     # no Safari mirror -> None, nothing written
    assert vd._safari_copy_to_txt() is None
    vd.SAFARI_TXT.write_text("# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tabc\n")
    os.utime(vd.SAFARI_TXT, (time.time() + 5, time.time() + 5))
    vd.SAFARI_COPY.write_bytes(b"cook")                 # older than the txt -> reused, not rewritten
    res = []
    ts = [threading.Thread(target=lambda: res.append(vd._safari_copy_to_txt())) for _ in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert res == [str(vd.SAFARI_TXT)] * 8 and "SID" in vd.SAFARI_TXT.read_text()
    print("safari atomic ok")


if __name__ == "__main__":
    test_private_auth()
    test_download_auth_retry()
    test_safari_txt_atomic()
    test_youtube_info_cookies_first()
    print("all ok")
