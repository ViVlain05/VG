"""Headless-browser check of the Qwen Chat UI against the fake model (box only; needs playwright + chromium).
Run:  python tests/ui_qwenchat.py [outdir]   -> asserts UI behaviour and saves screenshots (v26_*.png)"""
import os, sys, tempfile, threading, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="vgqcui")
os.environ["HOME"] = HOME
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures"))
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/workspace/uploads"); OUT.mkdir(parents=True, exist_ok=True)
import test_qwenchat as TQ  # noqa: E402  (fake model, fake mic, fake GigaAM, app)
from werkzeug.serving import make_server  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

srv = make_server("127.0.0.1", TQ.free_port(), TQ.app, threaded=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_port}/"
life = TQ.life
# some history for the sidebar
for t in ("Как работает async в Python", "Рецепт борща", "Письмо клиенту про сроки", "Разбор договора аренды"):
    cid = TQ.new_chat(); TQ.stream({"chat_id": cid, "text": t, "depth": "none"}); time.sleep(0.05)
txt = Path(HOME) / "договор_аренды.txt"; txt.write_text("Договор аренды №5\n" * 40)
pdf = Path(HOME) / "отчёт.pdf"; pdf.write_bytes(TQ.pdf_bytes("Report"))
png = Path(HOME) / "фото.png"
from PIL import Image  # noqa: E402
Image.new("RGB", (320, 200), (200, 120, 60)).save(png)


def done(page, n_ai):
    page.wait_for_function(f"document.querySelectorAll('.msg.ai').length >= {n_ai} && document.querySelector('.msg.ai.last .acts button') && !document.querySelector('#send.stop')", timeout=15000)


def shot(page, name):
    page.screenshot(path=str(OUT / f"v26_{name}.png")); print("shot", name)


with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    ctx = b.new_context(viewport={"width": 1120, "height": 760}, device_scale_factor=2, permissions=["clipboard-read", "clipboard-write"])
    page = ctx.new_page(); errs = []
    page.on("pageerror", lambda e: errs.append(str(e)))
    page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    # 1. loading state first
    life.s = {"state": "loading", "message": "", "kind": None, "can_force": False}
    page.goto(URL); page.wait_for_selector("#banner .spin"); shot(page, "1_loading")
    life.s = {"state": "ready"}; page.wait_for_selector("#banner", state="hidden", timeout=6000)
    # 2. empty state + sidebar
    assert "Чем помочь" in page.inner_text("#msgs") and page.locator("#list .item").count() == 4
    shot(page, "2_empty")
    # 3. a normal-depth question with thinking
    page.click('#depth button[data-d="normal"]')
    page.fill("#in", "Напиши функцию проверки палиндрома на Python")
    page.click("#send")
    page.wait_for_selector(".msg.ai .think", timeout=5000)
    done(page, 1)
    assert page.locator(".msg.ai.last .think").get_attribute("open") is None            # collapsed by default
    assert "Раздумья" in page.inner_text(".msg.ai.last .think summary")
    assert page.locator(".msg.ai.last .md-code").count() == 1 and page.locator(".msg.ai.last .md-copy").count() == 1
    shot(page, "3_answer_thinking_collapsed")
    page.click(".msg.ai.last .think summary"); page.wait_for_timeout(200)
    shot(page, "4_thinking_expanded")
    page.click(".msg.ai.last .think summary")
    page.click(".msg.ai.last .md-copy"); page.wait_for_timeout(200)
    assert "is_palindrome" in page.evaluate("navigator.clipboard.readText()")
    # 4. copy the answer, regenerate replaces the answer
    page.click(".msg.ai.last .acts button:has-text('Копировать')")
    n0 = page.locator(".msg.ai").count()
    page.click(".msg.ai.last .acts button:has-text('Повторить')"); page.wait_for_selector("#send.stop"); done(page, n0)
    assert page.locator(".msg.ai").count() == n0
    # 5. depth none -> no thinking block
    page.click('#depth button[data-d="none"]'); page.fill("#in", "а теперь без раздумий"); page.keyboard.press("Enter")
    done(page, n0 + 1)
    assert page.locator(".msg.ai.last .think").count() == 0
    assert TQ.FC.State.requests[-1]["chat_template_kwargs"] == {"enable_thinking": False}
    # 6. attachments (text + pdf + image) and deep depth
    page.click('#depth button[data-d="deep"]')
    page.set_input_files("#file", [str(txt), str(pdf), str(png)])
    page.wait_for_selector("#files .chip >> nth=2")
    page.fill("#in", "Кратко перескажи договор и скажи, что на картинке")
    shot(page, "5_attachments_deep")
    page.click("#send"); page.wait_for_selector(".msg.user .chips")
    done(page, n0 + 2)
    assert "договор_аренды.txt" in page.inner_text(".msg.user >> nth=-1") and page.locator("#files .chip").count() == 0
    sent = TQ.FC.State.requests[-1]["messages"][-1]["content"]
    assert "Договор аренды №5" in sent and "Report" in sent and "Рыжий кот" in sent
    # 7. voice
    page.click("#mic"); page.wait_for_selector("#mic.rec"); shot(page, "6_recording")
    page.click("#mic"); page.wait_for_function("document.querySelector('#in').value.includes('привет это тест голоса')", timeout=8000)
    shot(page, "7_voice_text"); page.fill("#in", "")
    # 8. Stop
    page.fill("#in", "[[SLOW]] длинный ответ"); page.click("#send"); page.wait_for_selector("#send.stop")
    page.wait_for_function("(document.querySelector('.msg.ai:last-child .body')||{innerText:''}).innerText.includes('слово слово')")
    shot(page, "8_streaming_stop_button")
    page.click("#send.stop"); page.wait_for_selector("#send:not(.stop)", timeout=4000)
    assert page.locator(".msg.ai.last .acts button:has-text('Повторить')").count() == 1
    # 9. refusals: memory (force offered), render (no force)
    life.s = {"state": "refused", "message": "Свободно 6.1 ГБ, нужно около 17 ГБ. Закрой тяжёлые приложения (Premiere, AE) или запусти принудительно.",
              "kind": "memory", "can_force": True}
    page.fill("#in", "привет"); page.click("#send"); page.wait_for_selector("#modal:not([hidden])")
    assert page.locator("#mbtns button:has-text('Всё равно запустить')").count() == 1; shot(page, "9_memory_refusal")
    page.click("#mbtns button:has-text('Отмена')"); page.wait_for_selector("#modal", state="hidden")
    life.s = {"state": "refused", "message": "Сейчас идёт рендер (Premiere Pro) — модель не запускаю, чтобы не тормозить его.", "kind": "render", "can_force": False}
    page.click("#send"); page.wait_for_selector("#modal:not([hidden])")
    assert page.locator("#mbtns button:has-text('Всё равно запустить')").count() == 0; shot(page, "10_render_refusal")
    page.click("#mbtns button:has-text('OK')")
    life.s = {"state": "ready"}
    # 10. history: reopen an old chat, new chat, two-step delete
    page.click("#list .item >> nth=3"); page.wait_for_selector(".msg.ai"); shot(page, "11_history_chat")
    n = page.locator("#list .item").count()
    page.click("#new"); assert "Чем помочь" in page.inner_text("#msgs")
    page.hover("#list .item >> nth=0"); page.click("#list .item >> nth=0 >> .x"); page.click("#list .item >> nth=0 >> .x")
    page.wait_for_function(f"document.querySelectorAll('#list .item').length == {n - 1}")
    assert not [e for e in errs if "favicon" not in e], errs
    b.close()
print("ui ok")
