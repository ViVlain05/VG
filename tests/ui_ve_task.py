"""Headless-browser check of the VE «Задача» UI (box only; playwright + /usr/bin/google-chrome).
Run:  python tests/ui_ve_task.py [outdir]  -> asserts the UI flow and saves v28_*.png"""
import subprocess, sys, threading, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402
from app import server, ve, ve_actions as A, ve_task as VT  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/workspace/uploads"); OUT.mkdir(parents=True, exist_ok=True)
RB = {"v": None}
VT.RENDER_BUSY = lambda: RB["v"]
VT.WAIT_POLL = 0.2
# show the Mac's program set on the box (only for the picture: Topaz / Premiere are not on the box)
_real = A.programs


def fake_programs(force=False):
    p = {k: dict(v) for k, v in _real(force).items()}
    for k in ("topaz_video", "premiere", "topaz_photo", "shutter_encoder", "pluraleyes", "gigaam", "yt-dlp"):
        p[k]["found"] = True
        p[k]["path"] = p[k].get("path") or "/Applications/x"
    return p


A.programs = fake_programs
W = Path(T.HOME) / "Movies" / "Интервью Игоря"
W.mkdir(parents=True)
FF = A.ffmpeg()
for n, d in (("A001.mp4", 95), ("A002.mp4", 40)):
    subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=1280x720:r=25:d={d}", "-f", "lavfi", "-i",
                    f"aevalsrc='if(lt(mod(t\\,7)\\,5)\\,0.4*sin(2*PI*330*t)\\,0)':s=48000:d={d}", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(W / n)], check=True)
(W / "zoom_audio.m4a").write_bytes(b"")  # shows up as "1 аудио" in the summary? (empty -> skipped by probe) keep it simple
(W / "zoom_audio.m4a").unlink()

app = server.create_app()
srv = make_server("127.0.0.1", 0, app, threaded=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_port}/"


def shot(page, name):
    page.evaluate("document.getElementById('ve-cards').scrollTop = 0"); page.wait_for_timeout(150)
    page.screenshot(path=str(OUT / f"v28_{name}.png")); print("shot", name)


with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    ctx = b.new_context(viewport={"width": 1180, "height": 860}, device_scale_factor=2)
    page = ctx.new_page(); errs = []
    page.on("pageerror", lambda e: errs.append(str(e)))
    page.on("console", lambda m: errs.append(m.text) if m.type == "error" and "404" not in m.text else None)
    page.on("response", lambda r: errs.append(f"404 {r.url}") if r.status == 404 and "favicon" not in r.url else None)
    page.goto(URL)
    page.evaluate("VG.switchMode('ve')"); page.wait_for_timeout(700)
    # 1. "+" menu
    page.click("#ve-plus"); page.wait_for_selector("#ve-plusmenu")
    shot(page, "1_plus_menu")
    page.click("#ve-text")
    # 2. a folder dropped + words
    page.evaluate(f"window.onNativeDrop([{str(W)!r}])")
    page.wait_for_selector("#ve-chips .tinv")
    page.fill("#ve-text", "прогони через Topaz в 4К, потом нарежь на 3 части")
    page.wait_for_timeout(300)
    assert "2 видео" in page.inner_text("#ve-chips"), page.inner_text("#ve-chips")
    shot(page, "2_input_with_folder")
    page.keyboard.press("Enter")
    page.wait_for_selector(".tcard .tstep")
    page.wait_for_timeout(500)
    card = page.locator(".tcard").first
    assert card.locator(".tstep").count() == 2 and "Topaz" in card.inner_text(), card.inner_text()
    shot(page, "3_plan_topaz_split")
    # dismiss it (we can't run Topaz on the box)
    card.locator('.tctl [data-a="dismiss"]').click(); page.wait_for_timeout(500)
    # 4. a real chain: cut + remove pauses + compress, edit a param, add a step
    page.evaluate(f"window.onNativeDrop([{str(W / 'A001.mp4')!r}])")
    page.fill("#ve-text", "вырежи с 0:05 до 1:20, убери паузы и сожми до 5 мб")
    page.keyboard.press("Enter")
    page.wait_for_selector(".tcard .tstep")
    card = page.locator(".tcard").first
    inp = card.locator('.tstep input[data-k="target_mb"]')
    inp.fill("4"); inp.press("Enter"); inp.evaluate("e => e.dispatchEvent(new Event('change', {bubbles:true}))")
    page.wait_for_timeout(500)
    card.locator('.tadd select').select_option("frames"); page.wait_for_timeout(600)
    assert card.locator(".tstep").count() == 4
    shot(page, "4_plan_edit")
    # 5. render busy -> the confirm dialog: choose «wait», card shows waiting
    RB["v"] = {"app": "Adobe Premiere Pro", "cpu": 420}
    page.once("dialog", lambda d: d.dismiss())
    card.locator('[data-a="run"]').click()
    page.wait_for_selector(".tcard.waiting_render", timeout=8000); page.wait_for_timeout(400)
    shot(page, "5_waiting_render")
    RB["v"] = None                               # render finished -> starts by itself
    page.wait_for_selector(".tcard.running .tstep.running .bar", timeout=15000)
    page.wait_for_function("(() => { const r = document.querySelector('.tcard .tstep.running .tsp'); return r && parseInt(r.textContent) >= 15; })()", timeout=30000)
    shot(page, "6_progress")
    page.wait_for_selector(".tcard.done", timeout=180000); page.wait_for_timeout(500)
    card.locator(".tlog summary").click(); page.wait_for_timeout(200)
    assert card.locator(".tres button").count() >= 2
    shot(page, "7_done")
    # 6. free-form shell: a forbidden command is shown as such
    page.evaluate(f"window.onNativeDrop([{str(W / 'A002.mp4')!r}])")
    n0 = page.locator(".tcard").count()
    page.fill("#ve-text", "сделай прокси для монтажа")
    page.keyboard.press("Enter"); page.wait_for_function(f"document.querySelectorAll('.tcard').length > {n0}")
    page.wait_for_timeout(400)
    tid = page.evaluate("document.querySelector('.tcard').dataset.id")
    assert VT.TASKS[tid].d["plan"][0]["params"]["codec"] == "prores_proxy"
    T_ = VT.TASKS[tid]
    VT._plan_from_client(T_, [{"action": "convert", "params": {"format": "mov", "codec": "prores_proxy", "height": 540}},
                              {"action": "shell", "params": {"command": "rm -rf {in}"}},
                              {"action": "shell", "params": {"command": "ffmpeg -i {in} -vf hflip {out}"}}])
    T_.d["notes"] = ["Шаги 2–3 добавлены вручную: «Своя команда» проверяется теми же правилами, что агент Qwen Chat"]
    T_.save()
    page.wait_for_timeout(2600)
    shot(page, "8_shell_guard")
    assert not errs, errs
    b.close()
srv.shutdown()
print("ui ok")
