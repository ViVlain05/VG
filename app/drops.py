"""Images dropped or pasted into a chat input (CC, LAI, IMG) that arrive without a file path (HIV-14):
a browser image dragged from Safari (an URL / <img> in the drag data, or a File object), or a clipboard image.
They are saved under ~/Library/Application Support/VG/drops/<date>/ and handed back as ordinary file paths.
Formats WebKit/FLUX may not read (HEIC, AVIF, TIFF, BMP) are converted to PNG with macOS `sips`."""
from __future__ import annotations

import base64
import re
import shutil
import subprocess
import time
import urllib.request
import uuid
from pathlib import Path

from flask import Blueprint, jsonify, request

from .common import SUP, log

bp = Blueprint("drops", __name__)
DROPS = SUP / "drops"
MAX_BYTES = 40_000_000
KEEP_DAYS = 14
OK_EXT = {"png", "jpg", "gif", "webp"}
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15"


def sniff(raw: bytes) -> str | None:
    """Image type from the first bytes (never trust the URL / header alone)."""
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if raw[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "webp"
    if raw[4:8] == b"ftyp" and raw[8:12] in (b"avif", b"avis"):
        return "avif"
    if raw[4:8] == b"ftyp" and raw[8:12] in (b"heic", b"heix", b"mif1", b"msf1", b"hevc"):
        return "heic"
    if raw[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    if raw[:2] == b"BM":
        return "bmp"
    return None


def _slug(name: str) -> str:
    t = re.sub(r"[^\w\-]+", "_", Path(str(name or "image")).stem, flags=re.U).strip("_")
    return (t[:40] or "image")


def _prune() -> None:
    cut = time.time() - KEEP_DAYS * 86400
    for d in DROPS.glob("20*"):
        try:
            if d.is_dir() and d.stat().st_mtime < cut:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def save_bytes(raw: bytes, name: str = "image") -> Path:
    """Validate + store; returns the path (PNG/JPG/GIF/WebP). ValueError if not an image or too big."""
    if len(raw) > MAX_BYTES:
        raise ValueError("Картинка больше 40 МБ")
    ext = sniff(raw)
    if not ext:
        raise ValueError("Это не картинка")
    day = DROPS / time.strftime("%Y-%m-%d")
    day.mkdir(parents=True, exist_ok=True)
    _prune()
    p = day / f"{time.strftime('%H%M%S')}_{uuid.uuid4().hex[:4]}_{_slug(name)}.{ext}"
    p.write_bytes(raw)
    if ext not in OK_EXT:
        q = p.with_suffix(".png")
        try:
            subprocess.run(["/usr/bin/sips", "-s", "format", "png", str(p), "--out", str(q)], capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if q.is_file() and q.stat().st_size > 0:
            p.unlink(missing_ok=True)
            p = q
        else:
            p.unlink(missing_ok=True)
            raise ValueError(f"Не получилось прочитать {ext.upper()}")
    return p


TEMP_MARKS = ("/TemporaryItems/", "screencaptureui", "/var/folders/")


def is_temp(path: str) -> bool:
    """The macOS screenshot / screen-recording thumbnail (and similar file promises) hands over a file in a temp folder
    that is deleted a moment after the drop -> a «?» chip (2026-12-21)."""
    return any(m in str(path) for m in TEMP_MARKS)


def keep(path: str, wait: float = 0.4) -> Path | None:
    """Copy a temp dropped file into drops/<date>/ right away. None = it never showed up / is already gone."""
    p = Path(path)
    end = time.time() + wait
    while not (p.is_file() and p.stat().st_size > 0):           # a file promise may be written a moment after the drop
        if time.time() > end:
            return None
        time.sleep(0.1)
    try:
        if sniff(p.read_bytes()[:16]):
            return save_bytes(p.read_bytes(), p.name)
        day = DROPS / time.strftime("%Y-%m-%d")
        day.mkdir(parents=True, exist_ok=True)
        dst = day / f"{time.strftime('%H%M%S')}_{uuid.uuid4().hex[:4]}_{p.name[-80:]}"
        shutil.copy2(p, dst)
        return dst
    except (OSError, ValueError) as e:
        log("[drops] keep failed", path, e)
        return None


def from_data_url(data: str, name: str = "image") -> Path:
    m = re.match(r"^data:([\w.+/-]*);base64,(.+)$", str(data or ""), re.S)
    if not m:
        raise ValueError("Пустые данные")
    return save_bytes(base64.b64decode(m.group(2)), name)


def fetch(url: str, timeout: float = 20.0) -> Path:
    """An image dragged from a web page: download it (http/https only; data: URLs decoded)."""
    url = str(url or "").strip()
    if url.startswith("data:"):
        return from_data_url(url)
    if not re.match(r"^https?://", url, re.I):
        raise ValueError("Нужна ссылка http(s) на картинку")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "image/avif,image/webp,image/png,image/*;q=0.8,*/*;q=0.5"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (scheme checked above)
        raw = r.read(MAX_BYTES + 1)
    name = Path(urllib.request.url2pathname(url.split("?")[0].split("#")[0])).name or "image"
    log("[drops] fetched", len(raw), "bytes from", url[:120])
    return save_bytes(raw, name)


@bp.post("/upload")
def api_upload():
    b = request.get_json(silent=True) or {}
    try:
        p = from_data_url(b.get("data"), b.get("name") or "image")
    except ValueError as e:
        return jsonify(ok=False, error=str(e)), 400
    return jsonify(ok=True, path=str(p))


@bp.post("/fetch")
def api_fetch():
    b = request.get_json(silent=True) or {}
    try:
        p = fetch(b.get("url"))
    except ValueError as e:
        return jsonify(ok=False, error=str(e)), 400
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, error=f"Не скачалось: {e}"[:200]), 502
    return jsonify(ok=True, path=str(p))
