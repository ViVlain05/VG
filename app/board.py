"""SP — the board (Dima, 2026-12-21): a Miro-like space on tldraw. Boards live in ~/Documents/VG/Space/<id>/:
board.json (the tldraw document), meta.json, files/ (pasted / uploaded copies), thumbs/, exports/.
Files dropped from Finder are NOT copied: the board links the original path (an external disk may be unplugged —
the card then shows its blurred thumbnail and a red «!»: «Диск … отключён»)."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

from flask import Blueprint, abort, jsonify, request, send_file

from .common import HOME, IS_WIN, SYS_PATH, log, open_path, read_json, write_json

bp = Blueprint("board", __name__)
SPACE = HOME / "Documents" / "VG" / "Space"
TRASH = SPACE / ".trash"
IMG_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".bmp", ".tif", ".tiff", ".avif"}
VID_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
AUD_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".aif", ".aiff"}
DOC_EXT = {".pdf", ".doc", ".docx", ".rtf", ".txt", ".md", ".csv", ".xls", ".xlsx", ".ppt", ".pptx", ".key", ".pages",
           ".numbers", ".odt", ".ods", ".odp"}
TEXTUTIL_EXT = {".doc", ".docx", ".rtf", ".txt", ".md", ".odt"}     # → HTML through macOS textutil (scrollable preview)
_lock = threading.RLock()
_ID_RE = re.compile(r"^b_[a-z0-9]{6,16}$")


def _tool(name: str) -> str:
    return shutil.which(name, path=SYS_PATH) or name


def _dir(bid: str) -> Path:
    if not _ID_RE.match(bid or ""):
        abort(404)
    d = SPACE / bid
    if not (d / "meta.json").exists():
        abort(404)
    return d


def _meta(d: Path) -> dict:
    return read_json(d / "meta.json", {})


def boards() -> list[dict]:
    out = []
    if SPACE.is_dir():
        for d in SPACE.iterdir():
            m = _meta(d) if d.is_dir() and _ID_RE.match(d.name) else None
            if m:
                out.append({"id": d.name, "name": m.get("name") or "Без названия", "updated": m.get("updated") or 0,
                            "created": m.get("created") or 0})
    out.sort(key=lambda b: -b["updated"])
    return out


def new_board(name: str = "") -> dict:
    bid = "b_" + uuid.uuid4().hex[:10]
    d = SPACE / bid
    (d / "files").mkdir(parents=True, exist_ok=True)
    now = time.time()
    m = {"id": bid, "name": (name or "").strip()[:80] or "Новая доска", "created": now, "updated": now}
    write_json(d / "meta.json", m)
    return {"id": bid, "name": m["name"], "updated": now, "created": now}


def _links(d: Path) -> set[str]:
    return set(read_json(d / "links.json", []))


def _add_links(d: Path, paths: list[str]) -> None:
    with _lock:
        cur = _links(d)
        if not set(paths) <= cur:
            write_json(d / "links.json", sorted(cur | set(paths)))


def kind_of(p: Path) -> str:
    e = p.suffix.lower()
    return ("image" if e in IMG_EXT else "video" if e in VID_EXT else "audio" if e in AUD_EXT
            else "doc" if e in DOC_EXT else "file")


def missing_reason(path: str) -> str:
    """Why a linked file is not there: «Диск «X» отключён» when its volume is unplugged, else «Файл не найден»."""
    p = Path(path)
    if p.exists():
        return ""
    if IS_WIN:
        drive = p.drive
        if drive and not Path(drive + "\\").exists():
            return f"Диск {drive} отключён"
    else:
        parts = p.parts
        if len(parts) > 2 and parts[1] == "Volumes" and not Path("/Volumes", parts[2]).exists():
            return f"Диск «{parts[2]}» отключён"
    return "Файл не найден"


def _probe(p: Path) -> tuple[int, int, float]:
    try:
        r = subprocess.run([_tool("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height:stream_tags=rotate:stream_side_data=rotation:format=duration",
                            "-of", "json", str(p)], capture_output=True, text=True, timeout=20,
                           creationflags=0x08000000 if IS_WIN else 0)
        j = json.loads(r.stdout or "{}")
        st = (j.get("streams") or [{}])[0]
        w, h = int(st.get("width") or 0), int(st.get("height") or 0)
        rot = abs(int(float((st.get("tags") or {}).get("rotate") or 0)))
        for sd in st.get("side_data_list") or []:
            if "rotation" in sd:
                rot = abs(int(float(sd["rotation"])))
        if rot in (90, 270):
            w, h = h, w
        return w, h, float((j.get("format") or {}).get("duration") or 0)
    except Exception as e:  # noqa: BLE001
        log("[board] probe", p.name, e)
        return 0, 0, 0.0


def _thumb(d: Path, p: Path, kind: str) -> str:
    """A ~640px JPEG next to the board (shown blurred when the original's disk is unplugged)."""
    name = hashlib.sha1(str(p).encode()).hexdigest()[:16] + ".jpg"
    dst = d / "thumbs" / name
    if dst.exists():
        return name
    dst.parent.mkdir(parents=True, exist_ok=True)
    if kind == "doc":                                # PDF / Word / Excel / slides: macOS Quick Look draws page 1
        if p.suffix.lower() in (".txt", ".md", ".csv"):  # plain text: Quick Look gives a dark empty tile — a card is clearer
            return ""
        return name if _ql_thumb(p, dst, 640) else ""
    if kind not in ("image", "video"):
        return ""
    vf = "scale='min(640,iw)':-2"
    tries = ([["-ss", "1"], []] if kind == "video" else [[]])
    for pre in tries:
        try:
            subprocess.run([_tool("ffmpeg"), "-y", "-v", "error", *pre, "-i", str(p), "-frames:v", "1", "-vf", vf,
                            "-q:v", "4", str(dst)], capture_output=True, timeout=60,
                           creationflags=0x08000000 if IS_WIN else 0)
        except Exception as e:  # noqa: BLE001
            log("[board] thumb", p.name, e)
        if dst.exists() and dst.stat().st_size > 200:
            return name
    if kind == "image" and not IS_WIN:              # HEIC & co: macOS sips
        subprocess.run(["/usr/bin/sips", "-s", "format", "jpeg", "-Z", "640", str(p), "--out", str(dst)],
                       capture_output=True, timeout=30)
        if dst.exists() and dst.stat().st_size > 200:
            return name
    return ""


def _ql_thumb(p: Path, dst: Path, size: int) -> bool:
    """Quick Look's first-page picture (qlmanage writes <name>.png into a folder), saved as dst (jpg or png)."""
    if IS_WIN or not p.exists():
        return False
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        try:
            subprocess.run(["/usr/bin/qlmanage", "-t", "-s", str(size), "-o", td, str(p)], capture_output=True, timeout=40)
        except Exception as e:  # noqa: BLE001
            log("[board] ql", p.name, e)
            return False
        out = Path(td) / (p.name + ".png")
        if not out.exists() or out.stat().st_size < 200:
            return False
        if dst.suffix == ".png":
            shutil.copyfile(out, dst)
        else:
            subprocess.run(["/usr/bin/sips", "-s", "format", "jpeg", str(out), "--out", str(dst)], capture_output=True,
                           timeout=30)
    return dst.exists() and dst.stat().st_size > 200


def item_for(d: Path, path: str) -> dict:
    p = Path(path)
    kind = kind_of(p)
    w = h = 0
    dur = 0.0
    if kind in ("image", "video") and p.exists():
        w, h, dur = _probe(p)
    th = _thumb(d, p, kind) if p.exists() else ""
    if th and not (w and h):
        w, h, _ = _probe(d / "thumbs" / th)
    from urllib.parse import quote
    if kind in ("doc", "file", "audio") and not th:             # a compact card, not a big white sheet
        w, h = 220, 150
    return {"path": str(p), "name": p.name, "kind": kind, "ext": p.suffix.lower().lstrip("."),
            "w": w or 480, "h": h or (270 if kind == "video" else 320),
            "duration": dur, "size": p.stat().st_size if p.exists() else 0,
            "src": f"/api/board/file?b={d.name}&p={quote(str(p))}",
            "thumb": f"/api/board/{d.name}/t/{th}" if th else "", "missing": missing_reason(str(p))}


# ------------------------------------------------------------------ routes
@bp.get("/api/board/list")
def api_list():
    bs = boards()
    if not bs:
        bs = [new_board("Моя доска")]
    last = read_json(SPACE / "last.json", {}).get("id")
    return jsonify(ok=True, boards=bs, last=last if any(b["id"] == last for b in bs) else bs[0]["id"],
                   folder=str(SPACE))


@bp.post("/api/board/new")
def api_new():
    b = new_board((request.get_json(silent=True) or {}).get("name") or "")
    return jsonify(ok=True, board=b, boards=boards())


@bp.get("/api/board/<bid>")
def api_get(bid):
    d = _dir(bid)
    snap = read_json(d / "board.json", None)
    _remember(bid)
    return jsonify(ok=True, meta=_meta(d), snapshot=snap)


def _remember(bid: str) -> None:
    try:
        if read_json(SPACE / "last.json", {}).get("id") != bid:
            write_json(SPACE / "last.json", {"id": bid})
    except Exception as e:  # noqa: BLE001
        log("[board] remember", e)


@bp.post("/api/board/<bid>/save")
def api_save(bid):
    d = _dir(bid)
    b = request.get_json(silent=True) or {}
    snap = b.get("snapshot")
    if not isinstance(snap, dict):
        return jsonify(ok=False, error="нет данных"), 400
    with _lock:
        write_json(d / "board.json", snap)
        m = _meta(d)
        m["updated"] = time.time()
        write_json(d / "meta.json", m)
    return jsonify(ok=True)


@bp.post("/api/board/<bid>/rename")
def api_rename(bid):
    d = _dir(bid)
    name = ((request.get_json(silent=True) or {}).get("name") or "").strip()[:80]
    if not name:
        return jsonify(ok=False, error="пустое имя"), 400
    m = _meta(d)
    m["name"] = name
    write_json(d / "meta.json", m)
    return jsonify(ok=True, boards=boards())


@bp.post("/api/board/<bid>/delete")
def api_delete(bid):
    """Into Space/.trash (nothing is erased; the linked originals are never touched)."""
    d = _dir(bid)
    TRASH.mkdir(parents=True, exist_ok=True)
    shutil.move(str(d), str(TRASH / f"{bid}-{int(time.time())}"))
    bs = boards() or [new_board("Моя доска")]
    return jsonify(ok=True, boards=bs)


@bp.post("/api/board/<bid>/link")
def api_link(bid):
    d = _dir(bid)
    paths = [str(Path(p)) for p in (request.get_json(silent=True) or {}).get("paths") or [] if p]
    paths = [p for p in paths if Path(p).is_file()][:40]
    _add_links(d, paths)
    return jsonify(ok=True, items=[item_for(d, p) for p in paths])


def _safe_name(n: str) -> str:
    n = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", n or "").strip()[:100]
    return n or "file"


@bp.post("/api/board/<bid>/upload")
def api_upload(bid):
    """Files without a path on disk (pasted / dragged from a browser): a copy goes into the board's files/."""
    d = _dir(bid)
    out = []
    fd = d / "files"
    fd.mkdir(exist_ok=True)
    for f in request.files.getlist("f")[:40]:
        dst = fd / f"{time.strftime('%Y%m%d-%H%M%S')}_{uuid.uuid4().hex[:4]}_{_safe_name(f.filename)}"
        f.save(str(dst))
        out.append(str(dst))
    b = request.get_json(silent=True) or {}
    if b.get("data"):                                # {name, data: dataURL}
        raw = b["data"].split(",", 1)[-1]
        dst = fd / f"{time.strftime('%Y%m%d-%H%M%S')}_{uuid.uuid4().hex[:4]}_{_safe_name(b.get('name') or 'image.png')}"
        dst.write_bytes(base64.b64decode(raw))
        out.append(str(dst))
    _add_links(d, out)
    return jsonify(ok=True, items=[item_for(d, p) for p in out])


@bp.get("/api/board/file")
def api_file():
    d = _dir(request.args.get("b") or "")
    p = request.args.get("p") or ""
    inside = Path(p).resolve().is_relative_to((d / "files").resolve()) if p else False
    if not p or not (inside or p in _links(d)):
        abort(404)
    if not Path(p).is_file():
        abort(404)
    return send_file(p, conditional=True, max_age=3600)


@bp.get("/api/board/<bid>/t/<name>")
def api_thumb(bid, name):
    d = _dir(bid)
    if not re.fullmatch(r"[0-9a-f]{16}\.jpg", name):
        abort(404)
    return send_file(d / "thumbs" / name, max_age=86400)


@bp.post("/api/board/stat")
def api_stat():
    paths = (request.get_json(silent=True) or {}).get("paths") or []
    return jsonify(ok=True, missing={p: r for p in paths[:2000] if (r := missing_reason(p))})


@bp.post("/api/board/<bid>/reveal")
def api_reveal(bid):
    open_path(str(_dir(bid)))
    return jsonify(ok=True)


@bp.post("/api/board/reveal-file")
def api_reveal_file():
    p = (request.get_json(silent=True) or {}).get("path") or ""
    if p and Path(p).exists():
        open_path(p, select=True)
    return jsonify(ok=True)


@bp.post("/api/board/<bid>/export")
def api_export(bid):
    d = _dir(bid)
    b = request.get_json(silent=True) or {}
    raw = (b.get("data") or "").split(",", 1)[-1]
    if not raw:
        return jsonify(ok=False, error="пусто"), 400
    (d / "exports").mkdir(exist_ok=True)
    dst = d / "exports" / f"{_safe_name(_meta(d).get('name') or 'board')} {time.strftime('%Y-%m-%d %H-%M-%S')}.png"
    dst.write_bytes(base64.b64decode(raw))
    open_path(str(dst), select=True)
    return jsonify(ok=True, path=str(dst))


def _allowed(d: Path, p: str) -> Path:
    """Only the board's own linked files or its files/ copies."""
    if not p:
        abort(404)
    inside = Path(p).resolve().is_relative_to((d / "files").resolve())
    if not (inside or p in _links(d)) or not Path(p).is_file():
        abort(404)
    return Path(p)


_PREVIEW_CSS = """<style>body{font:15px/1.55 -apple-system,BlinkMacSystemFont,sans-serif;max-width:820px;margin:28px auto;
padding:0 28px;color:#1d1d1f;background:#fff}img{max-width:100%}table{border-collapse:collapse}td,th{border:1px solid #ddd;
padding:4px 8px}pre{white-space:pre-wrap}</style>"""


@bp.get("/api/board/preview")
def api_preview():
    """A scrollable look inside a document: Word / RTF / text → HTML (textutil), CSV → a table."""
    d = _dir(request.args.get("b") or "")
    p = _allowed(d, request.args.get("p") or "")
    e = p.suffix.lower()
    import html as _html
    if e == ".csv":
        import csv
        with open(p, newline="", encoding="utf-8", errors="replace") as fh:
            rows = list(csv.reader(fh))[:2000]
        body = "<table>" + "".join("<tr>" + "".join(f"<td>{_html.escape(c)}</td>" for c in r) + "</tr>" for r in rows) + "</table>"
        return _PREVIEW_CSS + body
    if e in (".txt", ".md"):
        return _PREVIEW_CSS + "<pre>" + _html.escape(p.read_text(encoding="utf-8", errors="replace")[:400000]) + "</pre>"
    if e in TEXTUTIL_EXT and not IS_WIN:
        r = subprocess.run(["/usr/bin/textutil", "-convert", "html", "-stdout", str(p)], capture_output=True, timeout=60)
        if r.returncode == 0 and r.stdout:
            return r.stdout.decode("utf-8", errors="replace").replace("<head>", "<head>" + _PREVIEW_CSS, 1)
    abort(404)


def _pdf(p: Path):
    from Quartz import PDFDocument                     # PDFKit (pyobjc); macOS only
    from Foundation import NSURL
    return PDFDocument.alloc().initWithURL_(NSURL.fileURLWithPath_(str(p)))


@bp.get("/api/board/doc")
def api_doc():
    """What the document reader needs: a PDF → its pages (size of each); Word / text → «html»; slides / sheets →
    one big Quick Look picture."""
    d = _dir(request.args.get("b") or "")
    p = _allowed(d, request.args.get("p") or "")
    e = p.suffix.lower()
    if e == ".pdf" and not IS_WIN:
        try:
            doc = _pdf(p)
            pages = []
            for i in range(min(doc.pageCount(), 600)):
                r = doc.pageAtIndex_(i).boundsForBox_(0)      # 0 = media box
                pages.append([round(r.size.width), round(r.size.height)])
            return jsonify(ok=True, kind="pdf", pages=pages)
        except Exception as ex:  # noqa: BLE001
            log("[board] pdf", p.name, ex)
    if e in TEXTUTIL_EXT or e == ".csv":
        return jsonify(ok=True, kind="html")
    return jsonify(ok=True, kind="image")


@bp.get("/api/board/pdfpage")
def api_pdfpage():
    """One PDF page as a crisp PNG (width w px), cached next to the board."""
    d = _dir(request.args.get("b") or "")
    p = _allowed(d, request.args.get("p") or "")
    n = int(request.args.get("n") or 0)
    w = max(200, min(2400, int(request.args.get("w") or 1400)))
    key = hashlib.sha1(f"{p}|{p.stat().st_mtime}".encode()).hexdigest()[:14]
    dst = d / "thumbs" / f"pdf_{key}_{n}_{w}.png"
    if not dst.exists():
        import AppKit
        doc = _pdf(p)
        if n < 0 or n >= doc.pageCount():
            abort(404)
        page = doc.pageAtIndex_(n)
        r = page.boundsForBox_(0)
        h = round(w * r.size.height / max(1, r.size.width))
        img = page.thumbnailOfSize_forBox_(AppKit.NSMakeSize(w, h), 0)
        rep = AppKit.NSBitmapImageRep.imageRepWithData_(img.TIFFRepresentation())
        data = rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {})
        dst.parent.mkdir(parents=True, exist_ok=True)
        data.writeToFile_atomically_(str(dst), True)
    return send_file(dst, max_age=86400)


@bp.get("/api/board/<bid>/big")
def api_big(bid):
    """A large Quick Look picture of slides / spreadsheets (what textutil can't turn into a page)."""
    d = _dir(bid)
    p = _allowed(d, request.args.get("p") or "")
    dst = d / "thumbs" / ("big_" + hashlib.sha1(str(p).encode()).hexdigest()[:16] + ".png")
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.exists() and not _ql_thumb(p, dst, 1600):
        abort(404)
    return send_file(dst, max_age=600)


@bp.post("/api/board/open-file")
def api_open_file():
    """Open in its own app (Word, Excel, Preview…) to edit."""
    p = (request.get_json(silent=True) or {}).get("path") or ""
    if p and Path(p).is_file():
        open_path(p)
        return jsonify(ok=True)
    return jsonify(ok=False, error="Файл не найден")


_MEDIA_CT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif", "image/avif": ".avif",
             "image/heic": ".heic", "video/mp4": ".mp4", "video/quicktime": ".mov", "video/webm": ".webm"}


@bp.post("/api/board/<bid>/fetch")
def api_fetch(bid):
    """A picture / video dragged in from the browser pane: download a copy into files/. Not media → media=False
    (the page then puts the link as text)."""
    d = _dir(bid)
    url = str((request.get_json(silent=True) or {}).get("url") or "").strip()
    fd = d / "files"
    fd.mkdir(exist_ok=True)
    if url.startswith("data:"):
        try:
            head, raw = url.split(",", 1)
            ct = head[5:].split(";")[0]
            if ct not in _MEDIA_CT:
                return jsonify(ok=False, media=False)
            dst = fd / f"{time.strftime('%Y%m%d-%H%M%S')}_{uuid.uuid4().hex[:4]}_image{_MEDIA_CT[ct]}"
            dst.write_bytes(base64.b64decode(raw))
        except Exception as e:  # noqa: BLE001
            return jsonify(ok=False, error=str(e))
    else:
        if not re.match(r"^https?://", url, re.I):
            return jsonify(ok=False, media=False)
        import urllib.request
        from .drops import UA, sniff
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "image/avif,image/webp,image/*,video/*;q=0.9,*/*;q=0.5"})
            with urllib.request.urlopen(req, timeout=25) as r:  # noqa: S310 (scheme checked)
                ct = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                if not (ct.startswith("image/") or ct.startswith("video/")):
                    return jsonify(ok=False, media=False)
                raw = r.read(400_000_001)
        except Exception as e:  # noqa: BLE001
            log("[board] fetch", url[:120], e)
            return jsonify(ok=False, media=False, error="не скачалось")
        if len(raw) > 400_000_000:
            return jsonify(ok=False, error="Файл больше 400 МБ")
        ext = _MEDIA_CT.get(ct) or ("." + sniff(raw[:16]) if sniff(raw[:16]) else "")
        if not ext:
            return jsonify(ok=False, media=False)
        stem = _safe_name(Path(url.split("?")[0].split("#")[0]).stem)[:50] or "image"
        dst = fd / f"{time.strftime('%Y%m%d-%H%M%S')}_{uuid.uuid4().hex[:4]}_{stem}{ext}"
        dst.write_bytes(raw)
    _add_links(d, [str(dst)])
    return jsonify(ok=True, items=[item_for(d, str(dst))])


@bp.post("/api/board/<bid>/import")
def api_import(bid):
    """A file VG itself just saved (a Telegram picture read out of its pane, in VG's drops/): copy it into files/."""
    from .common import SUP
    d = _dir(bid)
    p = Path(str((request.get_json(silent=True) or {}).get("path") or ""))
    if not p.is_file() or not p.resolve().is_relative_to((SUP / "drops").resolve()):
        abort(404)
    fd = d / "files"
    fd.mkdir(exist_ok=True)
    dst = fd / p.name
    shutil.copyfile(p, dst)
    _add_links(d, [str(dst)])
    return jsonify(ok=True, items=[item_for(d, str(dst))])


def _out(d: Path, src: Path, tag: str, ext: str) -> Path:
    (d / "exports").mkdir(exist_ok=True)
    return d / "exports" / f"{_safe_name(src.stem)[:70]}{tag} {time.strftime('%H-%M-%S')}.{ext}"


def _ff(args: list[str], timeout: int = 1200) -> bool:
    r = subprocess.run([_tool("ffmpeg"), "-y", "-v", "error", *args], capture_output=True, text=True, timeout=timeout,
                       creationflags=0x08000000 if IS_WIN else 0)
    if r.returncode:
        log("[board] ffmpeg", (r.stderr or "")[-400:])
    return r.returncode == 0


@bp.post("/api/board/<bid>/export-media")
def api_export_media(bid):
    """A video from the board as MP4 / MOV / GIF into the board's exports/ (shown in Finder)."""
    d = _dir(bid)
    b = request.get_json(silent=True) or {}
    src = _allowed(d, b.get("path") or "")
    fmt = (b.get("fmt") or "mp4").lower()
    if fmt not in ("mp4", "mov", "gif"):
        return jsonify(ok=False, error="формат?"), 400
    dst = _out(d, src, "", fmt)
    if fmt == "gif":
        vf = "fps=12,scale='min(540,iw)':-2:flags=lanczos,split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer"
        ok = _ff(["-i", str(src), "-t", "60", "-vf", vf, "-loop", "0", str(dst)])
    else:
        ok = (src.suffix.lower() in (".mp4", ".mov", ".m4v") and _ff(["-i", str(src), "-map", "0", "-c", "copy",
              *(["-movflags", "+faststart"] if fmt == "mp4" else []), str(dst)], 300)) or \
             _ff(["-i", str(src), "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
                  "-c:a", "aac", "-b:a", "192k", str(dst)])
    if not ok or not dst.exists():
        return jsonify(ok=False, error="Не получилось сохранить")
    open_path(str(dst), select=True)
    return jsonify(ok=True, path=str(dst))


@bp.post("/api/board/<bid>/clip")
def api_clip(bid):
    """«Вырезать кусок»: start…end of a video, frame-accurate, into exports/."""
    d = _dir(bid)
    b = request.get_json(silent=True) or {}
    src = _allowed(d, b.get("path") or "")
    try:
        a, z = max(0.0, float(b.get("start") or 0)), float(b.get("end") or 0)
    except (TypeError, ValueError):
        return jsonify(ok=False, error="время?"), 400
    if z - a < 0.1:
        return jsonify(ok=False, error="Кусок слишком короткий")
    dst = _out(d, src, " кусок", "mp4")
    ok = _ff(["-ss", f"{a:.3f}", "-i", str(src), "-t", f"{z - a:.3f}", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
              "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(dst)])
    if not ok or not dst.exists():
        return jsonify(ok=False, error="Не получилось вырезать")
    open_path(str(dst), select=True)
    return jsonify(ok=True, path=str(dst))


# ------------------------------------------------------------------ ✦ AI on the board
ENGINE_NAMES = {"claude": "Claude", "codex": "GPT", "grok": "Grok", "local": "Локальная"}
EFFORT_LABEL = {"low": "Low", "medium": "Medium", "high": "High", "extra": "Extra", "max": "Max"}
PROMPT = """Ты — помощник на доске VG (как Miro) у видеомонтажёра и контент-мейкера. Отвечай по-русски, коротко и по делу.
Если просят накидать идеи, план, сценарий, задачи, список — кроме короткого ответа добавь В КОНЦЕ блок:
```board
{"title": "Название группы", "items": [{"text": "текст стикера", "color": "yellow"}]}
```
Цвета: yellow, orange, green, light-green, blue, light-blue, violet, light-violet, red, light-red, grey, white.
Один стикер = одна мысль, до ~25 слов. Блок board добавляй только когда на доску правда нужно что-то положить.
Файлы на компьютере не меняй и команды не запускай, если об этом прямо не попросили."""


@bp.get("/api/board/ai/models")
def api_ai_models():
    from . import cc
    st = cc.load()["settings"]
    out = []
    try:
        if cc.claude_ok() and cc.engine_on("claude"):
            out.append({"key": "claude", "name": "Claude", "model": st.get("model") or cc.DEFAULT_MODEL,
                        "effort": st.get("effort") or "high",
                        "models": [{"key": k, "label": n, "note": note} for k, n, note in cc.MODEL_LIST],
                        "efforts": [{"key": e, "label": EFFORT_LABEL[e]} for e in cc.EFFORTS]})
    except Exception as e:  # noqa: BLE001
        log("[board ai] claude", e)
    for key in cc.CLI:
        try:
            g = cc.cli_mod(key).public()
            if g["installed"] and g["logged_in"] and cc.engine_on(key):
                out.append({"key": key, "name": ENGINE_NAMES[key], "model": st.get(f"{key}_model") or "default",
                            "effort": "medium" if key == "codex" else None,
                            "models": [{"key": m["key"], "label": m.get("label") or m["key"], "note": m.get("note") or ""}
                                       for m in cc.cli_mod(key).models()],
                            "efforts": [{"key": e, "label": EFFORT_LABEL[e]} for e in ("low", "medium", "high")]
                            if key == "codex" else []})
        except Exception as e:  # noqa: BLE001
            log(f"[board ai] {key}", e)
    try:
        from . import local_llm
        inst = cc.local_installed()
        if inst and cc.engine_on("local"):
            out.append({"key": "local", "name": ENGINE_NAMES["local"],
                        "model": st.get("local_model") if st.get("local_model") in inst else inst[0],
                        "effort": st.get("local_effort") or "medium",
                        "models": [{"key": k, "label": local_llm.CATALOG[k]["label"], "note": ""} for k in inst
                                   if k in local_llm.CATALOG],
                        "efforts": [{"key": e, "label": EFFORT_LABEL[e]} for e in local_llm.EFFORTS]})
    except Exception as e:  # noqa: BLE001
        log("[board ai] local", e)
    return jsonify(ok=True, engines=out)


@bp.post("/api/board/ai/send")
def api_ai_send():
    from . import cc
    b = request.get_json(silent=True) or {}
    text = (b.get("text") or "").strip()
    if not text:
        return jsonify(ok=False, error="пустое сообщение"), 400
    ctx = (b.get("context") or "").strip()[:12000]
    first = not b.get("chat")
    body = (PROMPT + "\n\n" if first else "") + (f"Что сейчас выделено на доске:\n{ctx}\n\n" if ctx else "") + \
        ("Запрос: " if first else "") + text
    try:
        cid = cc.hidden_turn(body, model=b.get("model") or "", effort=b.get("effort") or "", kind="board",
                             engine=b.get("engine") or "claude", cid=b.get("chat"), title="Доска")
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, error=str(e))
    return jsonify(ok=True, chat=cid)


@bp.get("/api/board/ai/result")
def api_ai_result():
    from . import cc
    r = cc.hidden_result(request.args.get("chat") or "")
    return jsonify(ok=True, **r)
