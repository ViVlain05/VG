"""Looking at files without leaving VG (Dima, 2026-12-25): photos of any format, video of any codec with notes, documents, tables,
slides, archives; from this computer, the server and Yandex Disk alike. Pages: static/fileview.js and static/player.js.

  /api/disks/raw?d=&p=          the file itself (Range works); active content never runs: only known kinds get their type
  /api/disks/pic?d=&p=&w=       a photo or a video's frame as JPEG
  /api/disks/stream {d, p}      a video for the player -> hls under /api/disks/hls/<s|l>/<id>/…   (app/vstream.py; s = made on the server)
  /api/disks/text · /doc        a text with its encoding found out · an old Word / RTF as a page (macOS)
  /api/disks/archive · /unpack  inside ZIP, RAR, 7z (app/archive.py)
  /api/disks/notes · /share     notes on a video; the client's link (server/hub/share.py)"""
from __future__ import annotations

import hashlib
import http.client
import json
import mimetypes
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path

from flask import Response, jsonify, request, send_file, stream_with_context

from . import archive, vstream
from .common import IS_WIN, SYS_PATH, log, open_path, read_json, write_json
from .disks import D, DIR, DiskError, Local, NetError, _go, base, bp, copy, disk, join, norm, not_yet, parent

BOX = DIR / "cache"
NOTES_F = DIR / "notes.json"
_locks: dict[str, threading.Lock] = {}
_lk = threading.Lock()
_pics = threading.Semaphore(3)
_streams: vstream.Streams | None = None
SAFE_TYPES = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "gif": "image/gif", "webp": "image/webp", "avif": "image/avif", "bmp": "image/bmp", "svg": "image/svg+xml",
              "pdf": "application/pdf", "ai": "application/pdf", "mp4": "video/mp4", "m4v": "video/mp4", "mov": "video/quicktime", "webm": "video/webm", "mp3": "audio/mpeg", "m4a": "audio/mp4",
              "aac": "audio/aac", "wav": "audio/wav", "flac": "audio/flac", "aif": "audio/aiff", "aiff": "audio/aiff", "ogg": "audio/ogg", "opus": "audio/ogg"}


def which(n: str) -> str:
    import os
    return shutil.which(n, path=SYS_PATH + os.pathsep + os.environ.get("PATH", "")) or n


def streams() -> vstream.Streams:
    global _streams
    if _streams is None:
        from . import ve_os
        hw = None
        try:
            r = subprocess.run([which("ffmpeg"), "-hide_banner", "-encoders"], capture_output=True, timeout=20, stdin=subprocess.DEVNULL, **vstream.FLAGS).stdout.decode("utf-8", "replace")
            fam = ve_os.pick_hw_encoder("h264", which("ffmpeg"), set(r.split()))
            hw = fam if fam in ("videotoolbox", "nvenc") else None
        except (OSError, subprocess.TimeoutExpired):
            pass
        _streams = vstream.Streams(BOX / "hls", which("ffmpeg"), which("ffprobe"), hw, most=3, keep_gb=4)
    return _streams


def ext(p: str) -> str:
    return base(p).rsplit(".", 1)[-1].lower() if "." in base(p) else ""


def _lock(k: str) -> threading.Lock:
    with _lk:
        if len(_locks) > 2000:
            _locks.clear()
        return _locks.setdefault(k, threading.Lock())


def info(d: str, p: str) -> dict:
    if d == "local":
        f = Local.real(p)
        s = D["local"]._ask(lambda: f.stat())
        return {"size": s.st_size, "mtime": s.st_mtime, "dir": f.is_dir()}
    k = (d, parent(p))
    c = _dirs.get(k)
    if not c or time.time() - c[0] > 30 or base(p) not in c[1]:
        c = _dirs[k] = (time.time(), {x["name"]: x for x in disk(d).list(parent(p))})
        if len(_dirs) > 60:
            _dirs.pop(next(iter(_dirs)))
    x = c[1].get(base(p))
    if not x:
        _dirs.pop(k, None)
        raise DiskError("Файла больше нет, обнови папку")
    return x


_dirs: dict[tuple, tuple] = {}


def key(d: str, p: str, extra: str = "") -> str:
    i = info(d, p)
    return hashlib.sha1(f"{d}|{p}|{i['size']}|{i['mtime']}|{extra}".encode()).hexdigest()[:24]


def here(d: str, p: str, most: int = 600 << 20) -> Path:
    """The file on this computer: itself, or a copy in the cache (cleared with VG's cache)."""
    if d == "local":
        f = Local.real(p)
        if not f.exists():
            raise DiskError("Файла больше нет")
        return f
    size = info(d, p)["size"]
    if d == "google":
        size = D["google"].measure(p, size)
    if size > most:
        raise DiskError("Файл слишком большой для просмотра, скачай его")
    k = key(d, p)
    f = BOX / "files" / k / re.sub(r'[<>:"|?*\\/\x00-\x1f]', "_", base(p))[-150:]
    with _lock(k):
        if f.exists() and f.stat().st_size == size:
            return f
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(".part")
        try:
            with disk(d).open(p) as r, open(tmp, "wb") as o:
                shutil.copyfileobj(r, o, 1 << 20)
            if tmp.stat().st_size != size:
                raise NetError("Файл пришёл не целиком, попробуй ещё раз")
            tmp.replace(f)
        except (OSError, http.client.HTTPException) as e:
            raise NetError("Передача оборвалась, попробуй ещё раз") from e
        finally:
            tmp.unlink(missing_ok=True)
    return f


def sweep() -> None:
    """The cache of looked-at files: no more than 6 GB and 7 days."""
    total = 0
    try:
        for d in sorted((x for k in ("files", "arc", "pics") for x in ((BOX / k).iterdir() if (BOX / k).exists() else [])), key=lambda x: -x.stat().st_mtime):
            total += sum(f.stat().st_size for f in d.rglob("*") if f.is_file()) if d.is_dir() else d.stat().st_size
            if total > 6e9 or time.time() - d.stat().st_mtime > 7 * 86400:
                shutil.rmtree(d, ignore_errors=True) if d.is_dir() else d.unlink(missing_ok=True)
    except OSError:
        pass


def _arg() -> tuple[str, str]:
    d, p = request.args.get("d", ""), norm(request.args.get("p"))
    disk(d)
    return d, p


def _err(e: Exception, code: int = 415) -> Response:
    return Response(str(e), code, mimetype="text/plain")


LOCKED = {"Content-Security-Policy": "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'", "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-cache"}


@bp.get("/api/disks/raw")
def api_raw():
    try:
        d, p = _arg()
        typ = SAFE_TYPES.get(ext(p), "application/octet-stream")
        hd = LOCKED if typ in ("image/svg+xml", "application/octet-stream") else {k: v for k, v in LOCKED.items() if k != "Content-Security-Policy"}
        if d == "local":
            r = send_file(D["local"]._ask(lambda: Local.real(p).resolve(strict=True)), mimetype=typ, conditional=True, max_age=0)
            r.headers.update(hd)
            return r
        rng = request.headers.get("Range", "")
        s = disk(d).open(p, 0, rng if re.fullmatch(r"bytes=\d*-\d*", rng) else "")
        out = Response(stream_with_context(_pour(s)), getattr(s, "status", 200), mimetype=typ, direct_passthrough=True)
        out.headers.update(hd)
        for k in ("Content-Length", "Content-Range"):
            if s.headers.get(k):
                out.headers[k] = s.headers[k]
        out.headers["Accept-Ranges"] = "bytes"
        return out
    except DiskError as e:
        return _err(e, 404)


def _pour(s):
    try:
        while b := s.read(1 << 18):
            yield b
    except (OSError, http.client.HTTPException) as e:
        log("[disks] raw:", type(e).__name__)
    finally:
        s.close()


@bp.get("/api/disks/pic")
def api_pic():
    """A small or a large picture. The server makes its own, Yandex has its own small ones."""
    try:
        d, p = _arg()
        w = max(64, min(3000, int(request.args.get("w") or 256)))
        video = ext(p) in VIDEO
        f = BOX / "pics" / (key(d, p, str(w)) + ".jpg")
        if not f.exists():
            f.parent.mkdir(parents=True, exist_ok=True)
            with _pics:
                if not f.exists():
                    if d == "server":
                        with D["server"]._req("GET", f"/hub/drive/thumb?p={urllib.parse.quote(p, safe='')}&w={w}", timeout=70) as r:
                            _put(f, r.read(40 << 20))
                    elif d == "yandex" and (video or w <= 512):
                        u = D["yandex"].pics.get(p) or D["yandex"].call("GET", "/resources", path="disk:" + p, preview_size="M", fields="preview").get("preview")
                        if not u:
                            raise DiskError("Картинки нет")
                        with D["yandex"].open_url(re.sub(r"([?&]size=)[^&]*", lambda m: m[1] + ("XL" if w > 300 else "M"), u)) as r:
                            _put(f, r.read(40 << 20))
                    elif d == "google" and (b := D["google"].picture(p, w)):
                        _put(f, b)
                    elif d == "google" and video:
                        raise DiskError("Картинки нет")
                    elif video:
                        vstream.shot(which("ffmpeg"), str(here(d, p)), f, 1.0, w)
                    else:
                        vstream.picture(which("ffmpeg"), here(d, p, 300 << 20), f, w)
        r = send_file(f, mimetype="image/jpeg", conditional=True, max_age=86400)
        r.headers["X-Content-Type-Options"] = "nosniff"
        return r
    except (DiskError, vstream.MediaError, ValueError) as e:
        return _err(e)
    except (OSError, http.client.HTTPException):
        return _err(DiskError("Картинка не пришла"))


VIDEO = {"mp4", "mov", "mkv", "m4v", "avi", "webm", "mxf", "mts", "m2ts", "wmv", "flv", "mpg", "mpeg", "3gp"}


def _put(f: Path, b: bytes) -> None:
    if not b:
        raise DiskError("Картинки нет")
    tmp = f.with_name(f".{threading.get_ident()}.{f.name}")
    tmp.write_bytes(b)
    tmp.replace(f)


# ------------------------------------------------------------------ video
@bp.post("/api/disks/stream")
def api_stream():
    b = request.get_json(silent=True) or {}

    def f():
        d, p = b.get("d"), norm(b.get("p"))
        dk = disk(d)
        srv = D["server"].on()
        raw = f"/api/disks/raw?d={d}&p={urllib.parse.quote(p, safe='')}"
        if d == "server" or d == "yandex" and srv:                            # the server is fast and has the cloud next door
            body = {"p": p} if d == "server" else {"url": dk.link(p), "key": p, "size": info(d, p)["size"]}
            i = D["server"].j("POST", "/hub/drive/stream", body, 60)
            return {"info": i, "hls": f"/api/disks/hls/s/{i['id']}/", "raw": raw, "far": True}
        try:
            i = streams().open(key(d, p), str(Local.real(p)) if d == "local" else dk.link(p))
        except vstream.MediaError as e:
            raise DiskError(str(e)) from None
        return {"info": i, "hls": f"/api/disks/hls/l/{i['id']}/", "raw": raw, "far": d != "local"}
    return _go(f)


@bp.get("/api/disks/hls/<where>/<sid>/<path:rest>")
def api_hls(where, sid, rest):
    if not re.fullmatch(r"[0-9a-f]{24}", sid) or not re.fullmatch(r"master\.m3u8|\d+/index\.m3u8|\d+/\d+\.ts|t/[\d.]+\.jpg", rest):
        return "", 404
    typ = "video/mp2t" if rest.endswith(".ts") else "image/jpeg" if rest.endswith(".jpg") else "application/vnd.apple.mpegurl"
    age = {"Cache-Control": "no-store" if rest.endswith("m3u8") else "private, max-age=3600"}
    try:
        if where == "s":
            r = D["server"]._req("GET", f"/hub/drive/stream/{sid}/{rest}", timeout=45)
            return Response(stream_with_context(_pour(r)), mimetype=typ, headers={**age, **({"Content-Length": r.headers["Content-Length"]} if r.headers.get("Content-Length") else {})})
        s = streams()
        if rest == "master.m3u8":
            return Response(s.master(sid), mimetype=typ, headers=age)
        q, f = rest.split("/")
        if q == "t":
            return send_file(s.frame(sid, float(f[:-4])), mimetype=typ, max_age=3600)
        if f == "index.m3u8":
            return Response(s.playlist(sid), mimetype=typ, headers=age)
        return send_file(s.segment(sid, int(q), int(f[:-3])), mimetype=typ, max_age=3600)
    except (KeyError, ValueError):
        return "", 404
    except (DiskError, vstream.MediaError) as e:
        return _err(e, getattr(e, "code", 503) if getattr(e, "code", 503) in (404, 503) else 503)


# ------------------------------------------------------------------ notes and the client's link
_nl = threading.Lock()


@bp.post("/api/disks/notes")
def api_notes():
    b = request.get_json(silent=True) or {}

    def f():
        d, p = b.get("d"), norm(b.get("p"))
        disk(d)
        if d == "server":
            s = D["server"]
            return s.j("POST", "/hub/drive/notes", {**{k: b.get(k) for k in ("op", "id", "t", "text", "done") if k in b}, "p": p}) if b.get("op") else s.j("GET", "/hub/drive/notes?p=" + s._q(p))
        with _nl:
            all_ = read_json(NOTES_F, {}) or {}
            ns, op = all_.setdefault(f"{d}:{p}", []), b.get("op")
            t = str(b.get("text") or "").strip()[:3000]
            x = next((x for x in ns if x["id"] == b.get("id")), None)
            if op == "add" and t:
                ns.append({"id": secrets.token_hex(5), "t": round(float(b.get("t") or 0), 2), "text": t, "who": "Я", "client": False, "at": time.time(), "done": False})
            elif op == "done" and x:
                x["done"] = bool(b.get("done"))
            elif op == "edit" and x and t:
                x["text"] = t
            elif op == "del" and x:
                ns.remove(x)
            if not ns:
                all_.pop(f"{d}:{p}")
            if op:
                DIR.mkdir(parents=True, exist_ok=True)
                write_json(NOTES_F, all_)
            return {"notes": sorted(ns, key=lambda x: (x["t"], x["at"])), "link": ""}
    return _go(f)


@bp.post("/api/disks/share")
def api_share():
    """The link for the client. A file from another disk is copied to the server first, into «Для клиентов» (job in the answer)."""
    b = request.get_json(silent=True) or {}

    def f():
        s = D["server"]
        if not s.on():
            raise DiskError("Ссылки работают через сервер: подключись по коду")
        op = b.get("op") or "make"
        if op == "list":
            return s.j("GET", "/hub/drive/shares")
        if op == "close":
            return s.j("POST", "/hub/drive/unshare", {"id": b.get("id")})
        d, p = b.get("d"), norm(b.get("p"))
        disk(d)
        if d != "server":
            not_yet(disk(d), s)
            i = info(d, p)
            s.mkdir("/Для клиентов")
            x = next((x for x in s.list("/Для клиентов") if x["name"] == base(p) and x["size"] == i["size"]), None)
            if not x:
                return {"job": copy(disk(d), [{"p": p, "dir": False, "size": i["size"]}], s, "/Для клиентов")["id"], "p": "/Для клиентов/" + base(p)}
            p = "/Для клиентов/" + x["name"]
        return {**s.j("POST", "/hub/drive/share", {"p": p, **({"dl": bool(b["dl"])} if "dl" in b else {})}), "p": p}
    return _go(f)


# ------------------------------------------------------------------ documents
def decode(b: bytes) -> str:
    for c in (("utf-16",) if b[:2] in (b"\xff\xfe", b"\xfe\xff") else ()) + ("utf-8-sig", "cp1251"):
        try:
            return b.decode(c)
        except UnicodeDecodeError:
            pass
    return b.decode("utf-8", "replace")


@bp.get("/api/disks/text")
def api_text():
    def f():
        d, p = _arg()
        size, most = info(d, p)["size"], 3 << 20
        with disk(d).open(p, 0, f"bytes=0-{most - 1}" if size > most else "") as r:
            b = r.read(most)
        if b"\x00" in b[:4000] and b[:2] not in (b"\xff\xfe", b"\xfe\xff"):
            raise DiskError("Это не текст")
        while size > most and b and b[-1] & 0xC0 == 0x80:                     # do not cut a letter in half
            b = b[:-1]
        if size > most and b and b[-1] >= 0xC0:
            b = b[:-1]
        return {"text": decode(b), "cut": size > most}
    return _go(f)


@bp.get("/api/disks/doc")
def api_doc():
    """What the page itself can't draw: old Word / RTF / ODT as HTML, Keynote / Pages / Numbers / old PowerPoint as a PDF or a picture."""
    def f():
        d, p = _arg()
        e = ext(p)
        if d == "local" and Local.real(p).is_dir():
            raise DiskError("Открой в программе")
        src = here(d, p)
        if e in ("doc", "rtf", "odt", "wps") and not IS_WIN:
            r = subprocess.run(["/usr/bin/textutil", "-convert", "html", "-stdout", str(src)], capture_output=True, timeout=60)
            if r.returncode or not r.stdout:
                raise DiskError("Документ не открылся")
            return {"html": r.stdout.decode("utf-8", "replace")}
        if e in ("key", "pages", "numbers"):                                  # Apple keeps a ready picture of the first page inside
            for x in archive.listing(src):
                if x["name"].lower() in ("quicklook/preview.pdf", "preview.jpg", "quicklook/thumbnail.jpg"):
                    q = archive.one(src, x["n"], BOX / "arc" / key(d, p))
                    k = secrets.token_hex(8)
                    _made[k] = q
                    return {"pdf" if q.suffix == ".pdf" else "img": f"/api/disks/made/{k}", "first": True}
        if not IS_WIN:
            t = BOX / "arc" / key(d, p, "ql")
            t.mkdir(parents=True, exist_ok=True)
            if not list(t.glob("*.png")):
                subprocess.run(["/usr/bin/qlmanage", "-t", "-s", "1600", "-o", str(t), str(src)], capture_output=True, timeout=60)
            for q in t.glob("*.png"):
                k = secrets.token_hex(8)
                _made[k] = q
                return {"img": f"/api/disks/made/{k}", "first": True}
        raise DiskError("Этот вид документа VG пока не показывает")
    return _go(lambda: _soft(f))


_made: dict[str, Path] = {}


def _soft(f):
    try:
        return f()
    except (archive.ArchiveError, vstream.MediaError) as e:
        raise DiskError(str(e)) from None
    except (OSError, subprocess.TimeoutExpired) as e:
        log("[disks] view:", type(e).__name__, e)
        raise DiskError("Не получилось открыть") from None


@bp.get("/api/disks/made/<k>")
def api_made(k):
    q = _made.get(k)
    if not q or not q.exists():
        return "", 404
    r = send_file(q, mimetype=SAFE_TYPES.get(q.suffix[1:].lower(), "application/octet-stream"), conditional=True, max_age=0)
    r.headers["X-Content-Type-Options"] = "nosniff"
    return r


# ------------------------------------------------------------------ archives
@bp.post("/api/disks/archive")
def api_archive():
    b = request.get_json(silent=True) or {}

    def f():
        d, p = b.get("d"), norm(b.get("p"))
        disk(d)
        if d == "server":
            return D["server"].j("GET", "/hub/drive/archive?p=" + D["server"]._q(p), None, 120)
        return {"items": archive.listing(here(d, p, 3 << 30))}
    return _go(lambda: _soft(f))


@bp.post("/api/disks/archive/take")
def api_take():
    """One file out of an archive, as a file of this computer: then it is looked at like any other."""
    b = request.get_json(silent=True) or {}

    def f():
        d, p, n = b.get("d"), norm(b.get("p")), int(b.get("n") or 0)
        disk(d)
        out = BOX / "arc" / key(d, p) / str(n)
        if d == "server":
            s = D["server"]
            name = re.sub(r'[<>:"|?*\\/\x00-\x1f]', "_", base("/" + str(b.get("name") or "file")))[-150:]
            q = out / name
            if not q.exists():
                out.mkdir(parents=True, exist_ok=True)
                with s._req("GET", f"/hub/drive/archive/file?p={s._q(p)}&n={n}", timeout=120) as r, open(out / ".part", "wb") as o:
                    shutil.copyfileobj(r, o, 1 << 20)
                (out / ".part").replace(q)
        else:
            q = archive.one(here(d, p, 3 << 30), n, out)
        return {"d": "local", "p": Local.virt(q), "size": q.stat().st_size}
    return _go(lambda: _soft(f))


@bp.post("/api/disks/unpack")
def api_unpack():
    b = request.get_json(silent=True) or {}

    def f():
        d, p = b.get("d"), norm(b.get("p"))
        disk(d)
        if d == "server":
            return D["server"].j("POST", "/hub/drive/unpack", {"p": p}, 1800)
        src = here(d, p, 3 << 30)
        total = sum(x["size"] for x in archive.listing(src))
        if d == "local":
            if total > shutil.disk_usage(src.parent).free - (1 << 30):
                raise DiskError("На диске не хватает места")
            q = Local.real(D["local"].mkdir(join(parent(p), archive.stem(base(p))), True))
        else:
            q = BOX / "arc" / f"un{secrets.token_hex(4)}" / archive.stem(base(p))
            q.mkdir(parents=True)
        try:
            archive.unpack(src, q, total)
        except BaseException:
            shutil.rmtree(q, ignore_errors=True)
            raise
        if d == "local":
            return {"path": Local.virt(q)}
        return {"job": copy(D["local"], [{"p": Local.virt(q), "dir": True, "size": 0}], disk(d), parent(p))["id"]}
    return _go(lambda: _soft(f))


@bp.post("/api/disks/open")
def api_open():
    """In its own program (this computer's files; others are fetched first), or shown in Finder / Explorer."""
    b = request.get_json(silent=True) or {}

    def f():
        d, p = b.get("d"), norm(b.get("p"))
        disk(d)
        q = here(d, p, 4 << 30)
        if IS_WIN and q.suffix.lower() in (".exe", ".bat", ".cmd", ".msi", ".ps1", ".vbs", ".js", ".scr", ".com", ".lnk", ".hta") and d != "local":
            raise DiskError("Программы с чужих дисков VG не запускает, сначала скачай")
        if d != "local" and q.suffix.lower() in (".app", ".command", ".sh", ".pkg", ".dmg", ".terminal", ".workflow"):
            raise DiskError("Программы с чужих дисков VG не запускает, сначала скачай")
        open_path(str(q), select=bool(b.get("show")))
    return _go(f)


def busy() -> bool:
    return bool(_streams and any(time.time() - p["seen"] < 20 for p in _streams.procs))


def stop() -> None:
    if _streams:
        _streams.stop()


threading.Thread(target=lambda: (time.sleep(90), sweep()), daemon=True, name="disks-sweep").start()
