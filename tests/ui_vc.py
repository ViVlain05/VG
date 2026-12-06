"""Headless-browser check of the VC (Voice Cleaner) UI (box only; playwright + /usr/bin/google-chrome) with the REAL worker
when VG_VC_PY points to a VC venv (else the fake one).  Run:  python tests/ui_vc.py [outdir]  -> saves v29_*.png"""
import os, subprocess, sys, threading, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402
from app import server, vc  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/workspace/uploads"); OUT.mkdir(parents=True, exist_ok=True)
ROOT = Path(__file__).resolve().parent.parent
REAL = os.environ.get("VG_VC_PY")
if REAL:
    vc.VENV_PY, vc.WORKER = Path(REAL), ROOT / "app" / "vc_worker.py"
    vc.MODELS = Path(os.environ.get("VG_VC_MODELS", vc.MODELS))
else:
    vc.VENV_PY, vc.WORKER = Path(sys.executable), ROOT / "tests" / "fixtures" / "fake_vc_worker.py"
RB = {"v": None}
vc.RENDER_BUSY = lambda: RB["v"]
vc.MEMORY = lambda: {"avail_gb": 16.0}
vc.WAIT_POLL = 0.3
W = Path(T.HOME) / "Podcasts" / "Выпуск 12"
W.mkdir(parents=True)
FF = "ffmpeg"
SRC = os.environ.get("VC_UI_SRC", "/workspace/vc_eval/sets/B/noisy")
pods = sorted(Path(SRC).glob("*.wav"))
lst = Path(T.HOME) / "l.txt"
lst.write_text("".join(f"file '{p}'\n" for p in pods * 2))
subprocess.run([FF, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c:a", "pcm_s24le", str(W / "Подкаст 12 — гость Игорь.wav")], check=True)
subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=90", "-i", str(pods[1]), "-stream_loop", "2", "-i", str(pods[3]),
                "-filter_complex", "[1:a][2:a]concat=n=2:v=0:a=1[a]", "-map", "0:v", "-map", "[a]", "-t", "90", "-c:v", "libx264", "-preset", "ultrafast",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", str(W / "Камера A — интро.mp4")], check=True)
subprocess.run([FF, "-v", "error", "-y", "-i", str(pods[4]), "-c:a", "aac", "-b:a", "128k", str(W / "Голосовое для рилса.m4a")], check=True)

app = server.create_app()
srv = make_server("127.0.0.1", 0, app, threaded=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_port}/"


def shot(page, name):
    page.wait_for_timeout(200)
    page.screenshot(path=str(OUT / f"v29_{name}.png")); print("shot", name)


with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])
    ctx = b.new_context(viewport={"width": 1180, "height": 900}, device_scale_factor=2)
    page = ctx.new_page(); errs = []
    page.on("pageerror", lambda e: errs.append(str(e)))
    page.on("console", lambda m: errs.append(m.text) if m.type == "error" and "404" not in m.text else None)
    page.goto(URL)
    page.evaluate("""async () => {
      const r = await fetch('/api/prefs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({modes:{vc:true}})}).then(x=>x.json());
      Object.assign(VG.prefs.modes, r.modes); VG.prefs.models = r.models || VG.prefs.models; VG.prefs.apply();
    }""")
    page.evaluate("VG.switchMode('vc')"); page.wait_for_timeout(800)
    assert page.is_visible("#view-vc .logo")
    # tools menu lists VC
    page.hover("#toolsTab"); page.wait_for_timeout(300)
    assert "VC" in page.inner_text("#toolsub"), page.inner_text("#toolsub")
    page.mouse.move(5, 500); page.wait_for_timeout(300)
    # 1. drop a folder -> analysis -> queue
    page.evaluate(f"window.onNativeDrop([{str(W)!r}])")
    page.wait_for_function("document.querySelectorAll('#vc-list .row').length === 3", timeout=20000)
    page.wait_for_function("[...document.querySelectorAll('#vc-list .chip')].every(c => c.textContent === 'Готов')", timeout=180000)
    page.click("#vc-list .row:nth-child(1) .rh .nm")
    page.wait_for_selector("#vc-list .row.open .why li")
    assert "что решил vc" in page.inner_text("#vc-list .row.open").lower()
    shot(page, "1_queue_auto")
    # 1b. the model selector: DeepFilterNet3 (default) / Inworld Voice Isolator; Inworld pick turns «не пропускать чистые» on
    assert page.is_visible("#vc-engine"), "model selector hidden"
    txt = page.inner_text("#vc-engine")
    assert "DeepFilterNet3 (быстрая)" in txt and "Inworld Voice Isolator (качество)" in txt, txt
    s0 = page.evaluate("fetch('/vc/api/state').then(r => r.json())")
    assert s0["settings"]["engine"] == "dfn3", s0["settings"]
    page.click("#vc-engine button[data-e=inworld]"); page.wait_for_timeout(700)
    s1 = page.evaluate("fetch('/vc/api/state').then(r => r.json())")
    assert s1["settings"]["engine"] == "inworld" and s1["settings"]["force"] is True, s1["settings"]
    assert page.is_checked("#vc-optForce")
    assert page.inner_text("#vc-engNote").strip()
    page.evaluate("document.getElementById('view-vc').scrollTop = 0")
    shot(page, "1b_engine_inworld")
    page.click("#vc-engine button[data-e=dfn3]"); page.wait_for_timeout(500)
    if page.is_checked("#vc-optForce"):
        page.click("#vc-optForce"); page.wait_for_timeout(500)
    s2 = page.evaluate("fetch('/vc/api/state').then(r => r.json())")
    assert s2["settings"]["engine"] == "dfn3" and not s2["settings"]["force"], s2["settings"]
    shot(page, "1c_engine_dfn3")
    # 2. custom panel with sliders
    page.click("#vc-preset button[data-p=custom]"); page.wait_for_timeout(600)
    assert page.locator("#vc-sliders input[type=range]").count() == 11
    page.locator("#vc-sliders input[data-k=reverb]").fill("70")
    page.locator("#vc-sliders input[data-k=reverb]").dispatch_event("input")
    page.wait_for_timeout(700)
    s = page.evaluate("fetch('/vc/api/state').then(r => r.json())")
    assert s["settings"]["preset"] == "custom" and s["settings"]["custom"]["reverb"] == 70, s["settings"]
    page.evaluate("document.getElementById('view-vc').scrollTop = 0")
    shot(page, "2_custom_sliders")
    # 3. preview player, A/B
    page.click("#vc-list .row:nth-child(1) .rh .ic")
    page.wait_for_selector("#vc-player:not(.hidden)")
    page.wait_for_function("document.getElementById('vc-pStatus').textContent.startsWith('Готово')", timeout=120000)
    page.click("#vc-pPlay"); page.wait_for_timeout(1500)
    playing = page.evaluate("VG.modes.vc.P.playing && VG.modes.vc.P.srcs.length === 2")
    assert playing, page.evaluate("[VG.modes.vc.P.playing, VG.modes.vc.P.srcs.length, document.getElementById('vc-pStatus').textContent]")
    page.click("#vc-ab button[data-m=A]"); page.wait_for_timeout(300)
    assert page.evaluate("VG.modes.vc.P.gains.A.gain.value > 0.5 || VG.modes.vc.P.mode === 'A'")
    page.click("#vc-ab button[data-m=B]"); page.wait_for_timeout(600)
    shot(page, "3_preview_ab")
    page.click("#vc-pPlay"); page.wait_for_timeout(200)
    # back to the podcast preset, run, progress
    page.click("#vc-preset button[data-p=podcast]"); page.wait_for_timeout(400)
    page.click("#vc-pClose")
    page.click("#vc-run")
    page.wait_for_function("document.querySelector('#vc-list .chip.running')", timeout=60000)
    page.wait_for_function("parseInt(document.getElementById('vc-ovPct').textContent) >= 8", timeout=240000)
    page.click("#vc-list .row:nth-child(1) .rh .nm")       # collapse the first, show the running one expanded
    page.wait_for_timeout(300)
    page.evaluate("document.querySelector('#vc-list .row.running .rh .nm')?.click()")
    page.wait_for_timeout(900)
    shot(page, "4_progress")
    page.wait_for_function("!document.querySelector('#vc-run').classList.contains('stop')", timeout=900000)
    page.wait_for_timeout(1200)
    st = page.evaluate("fetch('/vc/api/state').then(r => r.json())")
    assert all(i["status"] == "done" for i in st["items"]), [(i["name"], i["status"], i.get("error")) for i in st["items"]]
    page.evaluate("document.querySelectorAll('#vc-list .row.open .rh .nm').forEach(e => e.click())"); page.wait_for_timeout(300)
    page.click("#vc-list .row:nth-child(2) .rh .nm"); page.wait_for_timeout(500)
    shot(page, "5_done")
    outs = sorted(p.name for p in (W / ("VG VC " + time.strftime("%Y-%m-%d"))).iterdir())
    print("outputs:", outs)
    assert any(o.endswith("_clean.mp4") for o in outs) and sum(o.endswith("_clean.wav") for o in outs) == 3
    # render wait dialog
    C = st["items"][0]["id"]
    RB["v"] = {"app": "Premiere Pro", "cpu": 320}
    page.evaluate(f"fetch('/vc/api/item/{C}/reanalyze', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:'{{}}'}})")
    page.wait_for_function("[...document.querySelectorAll('#vc-list .chip')].some(c => c.textContent === 'Готов')", timeout=60000)
    page.click("#vc-run"); page.wait_for_selector("#vc-ask:not(.hidden)")
    shot(page, "6_render_ask")
    page.click("#vc-askNo")
    RB["v"] = None
    assert not errs, errs
    b.close()
vc.shutdown()
srv.shutdown()
print("UI OK")
