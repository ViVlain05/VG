"""Headless-browser check of the VG settings panel: the always-visible gear, «Режимы» toggles
(VC off by default; at least one stays on), the VC model download prompt and a fake install.
Saves v30_settings_*.png under the outdir (default /workspace/uploads).
Run:  VG_VC_INSTALL=fake python tests/ui_prefs.py [outdir]"""
import os, sys, threading
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402  — sets a temp HOME
os.environ["VG_VC_INSTALL"] = "fake"
os.environ.setdefault("VG_VC_VENV", str(Path(T.HOME) / "VG" / ".venv-vc"))
from app import server, prefs  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/workspace/uploads"); OUT.mkdir(parents=True, exist_ok=True)
app = server.create_app()
srv = make_server("127.0.0.1", 0, app, threaded=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_port}/"


def shot(page, name):
    page.wait_for_timeout(200)
    page.screenshot(path=str(OUT / f"v30_settings_{name}.png")); print("shot", name)


with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])
    ctx = b.new_context(viewport={"width": 1180, "height": 900}, device_scale_factor=2)
    page = ctx.new_page(); errs = []
    page.on("pageerror", lambda e: errs.append(str(e)))
    page.on("console", lambda m: errs.append(m.text) if m.type == "error" and "404" not in m.text else None)
    page.goto(URL)
    page.wait_for_function("window.VG && VG.prefs && VG.prefs.modes", timeout=15000)
    # gear is always visible (not only when the history drawer is open)
    assert page.is_visible("#gearBtn"), "settings gear hidden"
    # VC is off by default: tools menu has no VC
    page.hover("#toolsTab"); page.wait_for_timeout(350)
    sub = page.inner_text("#toolsub")
    assert "VD" in sub and "VE" in sub and "VC" not in sub, sub
    page.mouse.move(5, 500); page.wait_for_timeout(200)
    # 1. open settings — Режимы, VC off, VE rows still there
    page.click("#gearBtn")
    page.wait_for_selector("#settings:not(.hidden)")
    txt = page.inner_text("#settings")
    assert "РЕЖИМЫ" in txt and "VC" in txt, txt
    assert "МОНТАЖ (VE)" in txt and "Папка для исходников" in txt
    assert page.locator("#set-modes .mrow").count() == 7
    vc_row = page.locator("#set-modes .mrow[data-k=vc]")
    assert not vc_row.locator("input[type=checkbox]").is_checked()
    assert "не установлено" in vc_row.inner_text()
    assert vc_row.locator("button[data-act=dl]").count() == 1
    shot(page, "1_modes_vc_off")
    # 2. turn VC on → download prompt
    vc_row.locator("input[type=checkbox]").evaluate("el => { el.checked = true; el.dispatchEvent(new Event('change', {bubbles:true})); }")
    page.wait_for_selector("#prefs-ask:not(.hidden)", timeout=8000)
    shot(page, "2_download_prompt")
    # 3. start the fake install
    page.click("#prefs-askGo")
    page.wait_for_function("() => !document.querySelector('#prefs-ask') || document.querySelector('#prefs-ask').classList.contains('hidden')", timeout=5000)
    page.wait_for_function("""() => {
      const r = document.querySelector('#set-modes .mrow[data-k=vc]');
      return r && r.innerText.includes('установлено') && r.querySelector('button[data-act=rm]');
    }""", timeout=15000)
    st = page.evaluate("fetch('/api/prefs').then(r=>r.json())")
    assert st["modes"]["vc"] is True and st["models"]["vc"]["installed"] is True
    shot(page, "3_vc_installed")
    # 4. last remaining mode cannot be turned off
    # first turn all others off except CC
    page.evaluate("""async () => {
      const modes = {cc:true,img:false,vd:false,ve:false,vc:false,gm:false,vs:false};
      const r = await fetch('/api/prefs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({modes})}).then(x=>x.json());
      Object.assign(VG.prefs.modes, r.modes); VG.prefs.models = r.models; VG.prefs.apply(); VG.prefs.render();
    }""")
    page.wait_for_timeout(400)
    cc = page.locator("#set-modes .mrow[data-k=cc]")
    assert cc.locator("input").is_checked() and cc.locator("input").is_disabled()
    assert cc.locator(".tg").evaluate("el => el.classList.contains('last')")
    shot(page, "4_last_mode_locked")
    assert not errs, errs
    b.close()

try:
    from app import vc, ve, vs, gm, cc
    vc.shutdown(); ve.shutdown()
except Exception:
    pass
srv.shutdown()
print("UI OK")
