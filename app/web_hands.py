"""Claude's hands in VG's browser (Dima, 2026-12-25). The tabs are the same native ones the person uses (app/panes.py); the
page (static/panes.js, VG.panes.claude) keeps the list of tabs and shows the browser beside the chat.

  Claude Code -> app/web_mcp.js (tools mcp__browser__*) -> q-<id>.json -> execute() here -> a-<id>.json
    * chats in the Windows VM: the files lie in the turn's folder on this Mac, serve() watches it
    * chats on the home PC / the server: through the bridge (app/bridge.py), only when it is on
What is never done here: typing passwords, codes and card numbers (web_page.js refuses; ask_user hands over to the person),
VG's own page, anything but http(s), Telegram's pane."""
from __future__ import annotations

import base64
import json
import re
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import quote, urlsplit

from flask import Blueprint, jsonify, request

from . import panes
from .common import SUP, log, read_json, write_json

bp = Blueprint("web_hands", __name__)
PAGE = 14_000                 # characters of a page per answer
ASK = 600.0
_tab: dict = {}               # chat -> its tab ("web:t1")
_asks: dict = {}              # id -> {"ev", "ok"}
_js_src: str | None = None


class No(Exception):
    """Said to Claude as it is."""


def available() -> bool:
    return panes.available()


# ------------------------------------------------------------------ VG's page: the list of tabs, the panel
def _ui(fn: str, *args):
    """VG.panes.claude.<fn>(…) in VG's own window; its value."""
    js = f"JSON.stringify((window.VG && VG.panes && VG.panes.claude ? VG.panes.claude.{fn}({', '.join(json.dumps(a, ensure_ascii=False) for a in args)}) : null) ?? null)"
    try:
        r = panes._window.evaluate_js(js)
        return json.loads(r) if r else None
    except Exception as e:  # noqa: BLE001
        log("[web] page:", fn, e)
        return None


def _own_port() -> str:
    try:
        return (SUP / "port").read_text().strip()
    except OSError:
        return ""


def check_url(u: str) -> None:
    p = urlsplit(u)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise No("Открываю только адреса http и https")
    if p.hostname in ("127.0.0.1", "localhost", "::1", "0.0.0.0") and str(p.port or "") == _own_port():
        raise No("Это окно самого VG, его трогать нельзя")


def to_url(q: str) -> str:
    q = str(q or "").strip()
    if not q:
        raise No("Не указан адрес")
    if re.match(r"^[a-z][a-z0-9+.\-]*:", q, re.I) and not re.match(r"^[\w.\-]+:\d+(/|$)", q):
        return q
    if re.match(r"^(localhost|\d+\.\d+\.\d+\.\d+)(:\d+)?(/|$)", q):
        return "http://" + q
    if re.match(r"^[^\s/]+\.[^\s/.]{2,}(:\d+)?([/?#]\S*)?$", q):
        return "https://" + q
    return "https://www.google.com/search?q=" + quote(q)


# ------------------------------------------------------------------ one tab
def _ensure(name: str, url: str = "", load: bool = False) -> None:
    """The native view of a tab: made when missing (off screen it still loads and can be read)."""
    def go():
        import AppKit
        import Foundation
        p = panes._panes.get(name)
        new = p is None
        if new:
            p = panes._make(name)
            p["view"].setFrame_(AppKit.NSMakeRect(0, 0, 1100, 760))
        if url and (load or new or p["view"].URL() is None):
            p["view"].loadRequest_(Foundation.NSURLRequest.requestWithURL_(Foundation.NSURL.URLWithString_(url)))
        return True
    if not panes._main(go, 6):
        raise No("Окно браузера не открылось")


def _js(name: str, op: str, a: dict | None = None, wait: float = 15) -> dict:
    global _js_src
    if _js_src is None:
        _js_src = Path(__file__).with_name("web_page.js").read_text(encoding="utf-8")
    ev, box = threading.Event(), {}

    def go():
        import WebKit
        p = panes._panes.get(name)
        if not p:
            ev.set()
            return

        def done(res, err):
            box.update(r=str(res) if err is None and res is not None else None, e=str(err or ""))
            ev.set()
        p["view"].callAsyncJavaScript_arguments_inFrame_inContentWorld_completionHandler_(
            _js_src, {"op": op, "a": a or {}}, None, WebKit.WKContentWorld.defaultClientWorld(), done)
    from PyObjCTools import AppHelper
    AppHelper.callAfter(go)
    if not ev.wait(wait):
        raise No("Страница не отвечает")
    if not box.get("r"):
        raise No("Страница не дала себя прочитать" + (": " + box["e"][:160] if box.get("e") else ""))
    r = json.loads(box["r"])
    if r.get("error"):
        raise No(r["error"])
    return r


def _settle(name: str, most: float = 14, first: float = 0.35) -> dict:
    """Wait until the tab has loaded (or time is up)."""
    end = time.time() + most
    time.sleep(first)
    quiet = 0
    st = {}
    while time.time() < end:
        st = panes.state(name)
        quiet = quiet + 1 if not st.get("loading") else 0
        if quiet >= 2:
            break
        time.sleep(0.2)
    return st


def _mine(cid: str) -> str:
    """The tab this chat works in: its own, else the one the person has open."""
    n = _tab.get(cid)
    t = _ui("tab", n or "")
    if not t or not t.get("url"):
        raise No("В браузере ничего не открыто: вызови open")
    check_url(t["url"])
    _ensure(t["name"], t["url"])
    _tab[cid] = t["name"]
    st = panes.state(t["name"])
    if st.get("url", "").startswith("http"):
        check_url(st["url"])
    return t["name"]


def _page(name: str, offset: int = 0, find: str = "", most: int = PAGE) -> str:
    r = _js(name, "read")
    text = r["text"]
    if find:
        low = find.lower()
        text = "\n".join(x for x in text.splitlines() if low in x.lower()) or f"(нет строк с «{find}»)"
    offset = max(0, int(offset or 0))
    part = text[offset:offset + most]
    more = f"\n…[дальше ещё {len(text) - offset - most} символов: read с offset={offset + most}]" if len(text) > offset + most else ""
    login = "\nПохоже, здесь вход: пароль вводит сам пользователь, вызови ask_user." if r.get("login") else ""
    if panes.state(name).get("loading"):
        login += "\n(Страница ещё грузится: если чего-то не хватает, вызови read ещё раз.)"
    return f"{r['title']}\n{r['url']}{login}\n\n<страница>\n{part or '(пусто)'}\n</страница>{more}"


def _click(name: str, ref) -> str:
    r = _js(name, "spot", {"ref": ref})
    done = False
    if r.get("free"):
        def go():
            import AppKit
            p = panes._panes.get(name)
            v = p and p["view"]
            if not v or v.isHidden() or v.window() is None:
                return False
            z = float(v.magnification()) * float(v.pageZoom())
            at = v.convertPoint_toView_(AppKit.NSMakePoint(r["x"] * z, r["y"] * z if v.isFlipped() else v.bounds().size.height - r["y"] * z), None)
            now = AppKit.NSProcessInfo.processInfo().systemUptime()
            for i, (kind, what) in enumerate(((AppKit.NSEventTypeMouseMoved, "mouseMoved_"), (AppKit.NSEventTypeLeftMouseDown, "mouseDown_"),
                                              (AppKit.NSEventTypeLeftMouseUp, "mouseUp_"))):
                e = AppKit.NSEvent.mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_(
                    kind, at, 0, now + i * 0.03, v.window().windowNumber(), None, 0, 0 if i == 0 else 1, 1.0 if i == 1 else 0.0)
                getattr(v, what)(e)
            return True
        done = bool(panes._main(go))
    if not done:
        _js(name, "press", {"ref": ref})
    return r.get("what") or ""


def _shot(name: str) -> str:
    """What the tab shows now, as a JPEG (base64)."""
    ev, box = threading.Event(), {}

    def go():
        import AppKit
        import WebKit
        v = panes._panes[name]["view"]
        was = bool(v.isHidden())
        if was:                                  # a hidden view draws nothing: there, but fully transparent, for a moment
            v.setAlphaValue_(0.0)
            v.setHidden_(False)
        cfg = WebKit.WKSnapshotConfiguration.alloc().init()
        cfg.setSnapshotWidth_(min(1200, v.bounds().size.width))

        def done(img, err):
            try:
                if img is not None:
                    rep = AppKit.NSBitmapImageRep.alloc().initWithData_(img.TIFFRepresentation())
                    w = rep.pixelsWide()
                    if w > 1400:                  # Retina: half is enough for Claude
                        small = AppKit.NSImage.alloc().initWithSize_((1200, rep.pixelsHigh() * 1200 / w))
                        rep2 = AppKit.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
                            None, 1200, int(small.size().height), 8, 4, True, False, AppKit.NSDeviceRGBColorSpace, 0, 0)
                        AppKit.NSGraphicsContext.saveGraphicsState()
                        AppKit.NSGraphicsContext.setCurrentContext_(AppKit.NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep2))
                        img.drawInRect_(AppKit.NSMakeRect(0, 0, 1200, int(small.size().height)))
                        AppKit.NSGraphicsContext.restoreGraphicsState()
                        rep = rep2
                    d = rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypeJPEG, {AppKit.NSImageCompressionFactor: 0.72})
                    box["d"] = base64.b64encode(bytes(d)).decode()
            except Exception as e:  # noqa: BLE001
                log("[web] shot:", e)
            finally:
                if was and not panes._panes.get(name, {}).get("shown"):
                    v.setHidden_(True)
                v.setAlphaValue_(1.0)
                ev.set()
        v.takeSnapshotWithConfiguration_completionHandler_(cfg, done)
    from PyObjCTools import AppHelper
    AppHelper.callAfter(go)
    ev.wait(12)
    if not box.get("d"):
        raise No("Снимок не получился: прочитай страницу через read")
    return box["d"]


def _ask(cid: str, name: str, text: str) -> str:
    aid = uuid.uuid4().hex[:10]
    box = _asks[aid] = {"ev": threading.Event(), "ok": False}
    try:
        _ui("ask", {"id": aid, "text": text, "tab": name, "chat": cid})
        try:
            from . import cc
            cc._update_chat(cid, lambda x: x["run"].update(action="Ждёт тебя в браузере") if isinstance(x.get("run"), dict) else None)
        except Exception:  # noqa: BLE001
            pass
        came = box["ev"].wait(ASK)
    finally:
        _asks.pop(aid, None)
        _ui("asked", aid)
    if not came:
        raise No("Пользователь не ответил за 10 минут. Скажи в чате, что нужно сделать, и закончи ход.")
    if not box["ok"]:
        raise No("Пользователь отказался это делать.")
    _settle(name, 6)
    return "Пользователь нажал «Готово».\n\n" + _page(name, most=5000)


# ------------------------------------------------------------------ the tools
def _run(cid: str, tool: str, i: dict) -> dict:
    if tool == "open":
        url = to_url(i.get("url"))
        check_url(url)
        t = _ui("open", {"url": url, "tab": _tab.get(cid) or "", "fresh": bool(i.get("new_tab")), "chat": cid})
        if not t:
            raise No("Окно VG не отвечает")
        _tab[cid] = t["name"]
        _ensure(t["name"], url, load=True)
        _ui("show", t["name"], cid, True)
        _settle(t["name"], first=0.6)
        return {"text": _page(t["name"], most=6000)}
    if tool == "tabs":
        if i.get("id"):
            n = "web:" + re.sub(r"[^\w-]", "", str(i["id"]).removeprefix("web:"))
            if not any(t["name"] == n for t in _ui("list") or []):
                raise No("Нет такой вкладки")
            _tab[cid] = n
            n = _mine(cid)
            _ui("show", n, cid, True)
            _settle(n)
            return {"text": _page(n, most=6000)}
        rows = _ui("list") or []
        return {"text": "\n".join(f"{t['name'][4:]}{' (видна пользователю)' if t.get('on') else ''}{' (твоя)' if t['name'] == _tab.get(cid) else ''}: "
                                  f"{t.get('title') or ''} — {t.get('url') or 'пустая'}" for t in rows) or "Вкладок нет"}
    name = _mine(cid)
    _ui("show", name, cid)
    if tool == "read":
        return {"text": _page(name, i.get("offset") or 0, str(i.get("find") or ""))}
    if tool == "look":
        _settle(name, most=10, first=0.1)          # a picture of a page half-way there would show the one before
        return {"text": panes.state(name).get("url", ""), "image": _shot(name)}
    if tool == "ask_user":
        text = re.sub(r"\s+", " ", str(i.get("text") or "")).strip()[:300]
        if not text:
            raise No("Напиши, что сделать пользователю")
        return {"text": _ask(cid, name, text)}
    before = panes.state(name).get("url")
    if tool == "click":
        what = "Нажал «" + _click(name, i.get("ref")) + "»"
    elif tool == "type":
        r = _js(name, "type", {k: i.get(k) for k in ("ref", "text", "submit")})
        if i.get("submit"):
            _js(name, "key", {"key": "Enter"})
        what = f"В поле: «{r.get('value') or ''}»" + (", нажал Enter" if i.get("submit") else "")
    elif tool == "key":
        _js(name, "key", {"key": str(i.get("key") or "")})
        what = f"Нажал {i.get('key')}"
    elif tool == "scroll":
        r = _js(name, "scroll", {"to": str(i.get("to") or "down")})
        return {"text": f"Прокрутил: {r['at']} из {max(0, r['high'] - r['view'])}"}
    elif tool == "go":
        panes.nav(name, {"back": "back", "forward": "fwd", "reload": "reload"}.get(str(i.get("to")), "reload"))
        what = "Сделал"
    else:
        raise No(f"Неизвестный инструмент: {tool}")
    st = _settle(name, first=0.5)
    if st.get("url") != before:
        check_url(st.get("url") or "")
        return {"text": what + ". Открылась другая страница:\n\n" + _page(name, most=6000)}
    return {"text": what + f". Страница та же: {st.get('url') or before}. Что изменилось, покажет read."}


def execute(cid: str, tool: str, inp: dict) -> dict:
    """One call -> {ok, text[, image]}."""
    t0 = time.time()
    tool = tool.removeprefix("web_")
    try:
        if not available():
            raise No("Браузер работает только в VG на Mac")
        r = {"ok": True, **_run(cid, tool, inp if isinstance(inp, dict) else {})}
    except No as e:
        r = {"ok": False, "text": str(e)}
    except Exception as e:  # noqa: BLE001
        log("[web]", tool, type(e).__name__, e)
        r = {"ok": False, "text": f"Не получилось: {e}"}
    log(f"[web] {tool} {'ok' if r['ok'] else 'no'} {time.time() - t0:.1f}s")       # no addresses, no text: it is the person's browser
    return r


def serve(cid: str, d: Path, alive) -> None:
    """Answer the calls of a turn whose exchange folder is on this Mac (a chat in the Windows VM) until alive() is False."""
    def one(q: dict) -> None:
        r = execute(cid, str(q.get("tool") or ""), q.get("input") or {})
        if d.is_dir():
            write_json(d / f"a-{q['id']}.json", r)

    def loop() -> None:
        while alive():
            for p in list(d.glob("q-*.json")) if d.is_dir() else []:
                q = read_json(p, None)
                p.unlink(missing_ok=True)
                if isinstance(q, dict) and re.fullmatch(r"\w{4,40}", str(q.get("id") or "")):
                    threading.Thread(target=one, args=(q,), daemon=True, name="web-call").start()
            time.sleep(0.08)
        finish(cid)
    threading.Thread(target=loop, daemon=True, name="web-serve").start()


def finish(cid: str) -> None:
    """The turn is over: the «Claude работает» mark goes, an unanswered request too."""
    if available():
        _ui("done", cid)


@bp.post("/api/web/answer")
def api_answer():
    b = request.get_json(silent=True) or {}
    a = _asks.get(str(b.get("id") or ""))
    if a:
        a["ok"] = bool(b.get("ok"))
        a["ev"].set()
    return jsonify(ok=bool(a))
