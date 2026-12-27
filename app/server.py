"""VG backend: one Flask app with the modes (VD / GM / VS, VE, VC, CC, IMG) and per-mode history."""
from __future__ import annotations

import subprocess
from html import escape

from flask import Flask, Response, jsonify, request, send_from_directory

from . import cc, devices, drops, gm, hub, img, jobs, migrate, perms, prefs, setup, tr, update, vc, vd, ve, vs
from .common import STATIC, STORES, delete_thumbs, prune_all, start_pruner


def create_app() -> Flask:
    app = Flask(__name__, static_folder=None)
    setup.state()                       # before anything writes its files: tells a fresh install from the owner's Mac
    migrate.run()
    prune_all()
    start_pruner()
    vs.start()
    ve.start()
    cc.start()
    vc.start()
    app.register_blueprint(vd.bp, url_prefix="/vd")
    app.register_blueprint(vs.bp, url_prefix="/vs")
    app.register_blueprint(gm.bp, url_prefix="/gm")
    app.register_blueprint(ve.bp, url_prefix="/ve")
    app.register_blueprint(cc.bp, url_prefix="/cc")
    app.register_blueprint(img.bp, url_prefix="/img")
    app.register_blueprint(vc.bp, url_prefix="/vc")
    app.register_blueprint(tr.bp, url_prefix="/tr")
    app.register_blueprint(drops.bp, url_prefix="/api/drop")
    app.register_blueprint(prefs.bp)
    app.register_blueprint(jobs.bp)
    app.register_blueprint(setup.bp)
    app.register_blueprint(update.bp)
    app.register_blueprint(devices.bp)
    app.register_blueprint(perms.bp)
    app.register_blueprint(hub.bp)
    from . import feedback            # «Сообщить об ошибке»
    app.register_blueprint(feedback.bp)
    feedback.start()
    from . import disk_view, disks, gdrive    # «Диски»: Yandex, the server's drive, this computer; looking at files
    app.register_blueprint(disks.bp)
    disks.start()
    from . import board               # SP — the board (tldraw)
    app.register_blueprint(board.bp)
    from . import figma               # the bar inside Figma (its own listener starts in main.py)
    app.register_blueprint(figma.bp)
    from . import web_hands
    app.register_blueprint(web_hands.bp, url_prefix="/cc")
    from . import tray                # «VG is already open»: a second start shows this window
    app.register_blueprint(tray.bp)
    from . import bridge             # Claude on the server, hands on this computer
    app.register_blueprint(bridge.bp)
    from . import sync                # the working folder: a folder here mirrors ~/sync on the server
    app.register_blueprint(sync.bp)
    if sync.cfg().get("on"):
        sync.start()
        sync.kick()
    setup.auto_parts_later(20.0)      # parts an update added to enabled modes (VE's local model) download by themselves
    from . import chats_io            # chats from ChatGPT / Grok / Claude: import, export, reading the sites
    app.register_blueprint(chats_io.blueprint())
    chats_io.start()

    @app.get("/")
    def index():
        """The page comes with the saved accent and the current AI engine already in it: no orange «Claude Code»
        flash before /api/prefs and the CC state load (Dima, 2026-12-05)."""
        page = (STATIC / "index.html").read_text(encoding="utf-8")
        try:
            page = boot_html(page)
        except Exception:  # noqa: BLE001 — never block the window over a cosmetic hint
            pass
        return Response(page, mimetype="text/html", headers={"Cache-Control": "no-cache"})

    @app.get("/static/<path:name>")
    def static_file(name):
        return send_from_directory(STATIC, name, max_age=0)

    @app.get("/api/health")
    def health():
        return jsonify(ok=True)

    @app.get("/api/activity")
    def activity():
        return jsonify(vd=vd.busy(), vs=vs.busy(), gm=gm.busy(), ve=ve.busy(), cc=cc.busy(), img=img.busy(), vc=vc.busy(), tr=tr.busy(), dk=disks.busy() or disk_view.busy())

    @app.post("/api/local/unload")
    def local_unload():
        """Cline launcher (HIV-15): free the heavy models (Local AI, FLUX) before Qwen3.6-27B loads. 409 while one is working."""
        from . import local_llm
        if img.generating() or local_llm._srv.get("users") or cc.busy():
            return jsonify(ok=False, error="busy"), 409
        img.stop()
        local_llm.stop()
        vc.release_for_heavy("Cline")
        return jsonify(ok=True)

    @app.get("/api/history/<mode>")
    def history(mode):
        if mode == "vd":
            return jsonify(items=vd.history_items())
        if mode == "vs":
            return jsonify(items=vs.history_items())
        if mode == "gm":
            return jsonify(items=gm.history_items())
        if mode == "ve":
            return jsonify(items=ve.history_items())
        if mode == "vc":
            return jsonify(items=vc.history_items())
        if mode == "tr":
            return jsonify(items=tr.history())
        return jsonify(items=[]), 404

    @app.post("/api/history/<mode>/clear")
    def history_clear(mode):
        if mode == "gm":
            gm.clear()
        elif mode == "ve":
            ve.HIST.clear()
        elif mode == "vc":
            vc.history_clear()
        elif mode == "tr":
            tr.clear()
        elif mode in STORES:
            gone = STORES[mode].clear()
            if mode == "vd":
                delete_thumbs(gone)
        return jsonify(ok=True)

    @app.post("/api/history/<mode>/<entry_id>/delete")
    def history_delete(mode, entry_id):
        if mode == "gm":
            gm.remove(entry_id)
        elif mode == "ve":
            ve.HIST.remove(entry_id)
        elif mode == "vc":
            vc.history_remove(entry_id)
        elif mode == "tr":
            tr.remove(entry_id)
        elif mode in STORES:
            gone = STORES[mode].remove(entry_id)
            if mode == "vd" and gone:
                delete_thumbs([gone])
        return jsonify(ok=True)

    @app.post("/api/open-url")
    def open_url():
        url = (request.get_json(silent=True) or {}).get("url", "")
        if url.startswith(("http://", "https://")):
            from .common import open_path
            open_path(url)
        return jsonify(ok=True)

    return app


def boot_html(page: str) -> str:
    attrs = ""
    if not setup.state()["done"]:                       # fresh install: the wizard is on screen from the first frame
        attrs += ' class="su-boot"'
    acc = prefs.load().get("accent")
    if acc and acc != "orange":
        attrs += f' data-accent="{escape(acc)}"'
    z = prefs.load().get("zoom") or 100
    if z != 100:                                        # the interface scale from the first frame
        attrs += f' style="zoom:{z / 100:g}"'
    page = page.replace('<html lang="ru">', f'<html lang="ru"{attrs}>', 1)
    st = cc.load()["settings"]
    cli = cc.CLI.get(st.get("engine"))                  # the tab says the engine's name from the first frame
    tab = "LAI" if st.get("engine") == "local" else cli["tab"] if cli else "CC"
    page = page.replace('<b id="aiLabel">LAI</b>', f'<b id="aiLabel">{tab}</b>', 1)
    if cli:
        page = page.replace('<b id="cc-logoName">Claude Code</b>', f'<b id="cc-logoName">{cli["name"]}</b>', 1)
    if st.get("engine") != "local":                     # Claude Code: the saved model's name from the first frame
        label = next((n for k, n, _ in cc.MODEL_LIST if k == st.get("model")), "Sonnet 5.5")
        page = page.replace('<span id="cc-modelName">Sonnet 5.5</span>', f'<span id="cc-modelName">{escape(label)}</span>', 1)
    if st.get("engine") == "local":
        from .local_llm import CATALOG
        lm = st.get("local_model") or "gpt-oss-20b"
        label = (CATALOG.get(lm) or {}).get("label") or lm
        page = (page.replace('<b id="cc-logoName">Claude Code</b>', '<b id="cc-logoName">Local AI</b>', 1)
                .replace('<span id="cc-modelName">Sonnet 5.5</span>', f'<span id="cc-modelName">{escape(label)}</span>', 1)
                .replace('<span id="cc-effortName">high</span>',
                         f'<span id="cc-effortName">{escape(st.get("local_effort") or "medium")}</span>', 1))
    return page


def shutdown_all() -> None:
    try:
        from . import local_llm
        local_llm.shutdown()              # unload the local model (12+ GB) when VG quits
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import ve_route
        ve_route.shutdown()               # the VE «распознаватель» (Qwen 4B)
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import img_api
        img_api.stop()
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import disk_view
        disk_view.stop()                  # ffmpeg of a video being watched
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import cc_mirror
        cc_mirror.stop()                  # the helper in Windows that follows the Claude app's chats
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import figma
        figma.stop()
    except Exception:  # noqa: BLE001
        pass
    try:
        img.shutdown()                    # unload FLUX (11–14 GB) too
    except Exception:  # noqa: BLE001
        pass
    ve.shutdown()
    try:
        vc.shutdown()                     # the VC worker (DeepFilterNet / de-reverb)
    except Exception:  # noqa: BLE001
        pass
    vs.shutdown_all()
    gm.shutdown()
