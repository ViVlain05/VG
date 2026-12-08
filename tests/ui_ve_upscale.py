"""Headless check of the VE «Апскейл» scene: a folder + «апскейл» -> the scene (video left, big settings right, file by
file) -> run -> the bare card with per-file percents.  Topaz is faked (no Topaz on a test box).
Run:  python tests/ui_ve_upscale.py [outdir]"""
import subprocess, sys, threading, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402
from app import server, ve_actions as A, ve_task as VT  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402
import os  # noqa: E402
SERVE = os.environ.get("UI_SERVE")          # "host:port": just serve the fake setup for a browser to look at
if not SERVE:
    from playwright.sync_api import sync_playwright  # noqa: E402

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/ui_ups"); OUT.mkdir(parents=True, exist_ok=True)
VT.RENDER_BUSY = lambda: None
_real = A.programs


def fake_programs(force=False):
    p = {k: dict(v) for k, v in _real(force).items()}
    p["topaz_video"].update(found=True, path=p["topaz_video"].get("path") or "/Applications/x")
    return p


A.programs = fake_programs
SEEN = []


def fake_topaz(ctx, files, p):
    out = []
    srcs = [s for s in files if not A.topaz_params_for(p, s.name).get("skip")]
    for k, s in enumerate(srcs):
        SEEN.append((s.name, A.topaz_params_for(p, s.name)))
        for i in range(10):
            ctx.p((k + (i + 1) / 10) / len(srcs), f"Topaz {s.name}")
            time.sleep(0.25)
        o = ctx.out(s.stem + " (Topaz).mp4"); o.write_bytes(s.read_bytes()); out.append(o)
    return out


A.CATALOG["topaz_video"]["fn"] = fake_topaz
W = Path(T.HOME) / "Movies" / "На апскейл"
W.mkdir(parents=True)
FF = A.ffmpeg()
for n, s in (("Pinterest 720.mp4", "720x1280"), ("grok-video.mp4", "1280x720")):
    subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={s}:r=25:d=4",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(W / n)], check=True)

app = server.create_app()
if SERVE:
    h, port = SERVE.rsplit(":", 1)
    print("serving", W, flush=True)
    make_server(h, int(port), app, threaded=True).serve_forever()
srv = make_server("127.0.0.1", 0, app, threaded=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_port}/"


def shot(page, name):
    page.screenshot(path=str(OUT / f"ups_{name}.png")); print("shot", name)


with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1280, "height": 820}, device_scale_factor=1)
    page = ctx.new_page(); errs = []
    page.on("pageerror", lambda e: errs.append(str(e)))
    page.goto(URL)
    page.evaluate("VG.switchMode('ve')"); page.wait_for_timeout(700)
    page.fill("#ve-text", f"'{W}' вот здесь все видео нужно заобскейлить")
    page.keyboard.press("Enter")
    page.wait_for_selector("#ups-scene .ups-tile", timeout=15000)
    page.wait_for_timeout(900)
    assert "файл 1 из 2" in page.inner_text("#ups-scene"), page.inner_text("#ups-scene")
    shot(page, "1_scene_file1")
    page.click('#ups-scene .ups-tile[data-k="res"][data-v="x2"]')
    page.click('#ups-scene .ups-tile[data-k="slowmo"][data-v="2"]')
    page.click('#ups-scene [data-u="next"]'); page.wait_for_timeout(500)
    page.click('#ups-scene .ups-tile[data-k="fps"][data-v="60"]')
    page.click('#ups-scene .ups-more summary'); page.wait_for_timeout(200)
    shot(page, "2_scene_file2_more")
    page.click('#ups-scene [data-u="next"]')      # «Запустить»
    page.wait_for_selector(".tcard.ups .ups-row .bar", timeout=15000)
    page.wait_for_timeout(1800)
    shot(page, "3_card_running")
    page.wait_for_selector(".tcard.ups.done", timeout=30000); page.wait_for_timeout(400)
    shot(page, "4_card_done")
    txt = page.inner_text(".tcard.ups")
    assert "Открыть папку" in txt and "Сделать ещё раз" in txt and "Журнал" not in txt and "Задача" not in txt, txt
    d = dict(SEEN)
    assert d["Pinterest 720.mp4"]["res"] == "x2" and str(d["Pinterest 720.mp4"]["slowmo"]) == "2", d
    assert str(d["grok-video.mp4"]["fps"]) == "60" and d["grok-video.mp4"]["res"] == "4K", d
    page.click('.tcard.ups [data-a="fold"]'); page.wait_for_timeout(300)
    shot(page, "5_card_folded")
    assert not errs, errs
    b.close()
print("ui upscale ok")
