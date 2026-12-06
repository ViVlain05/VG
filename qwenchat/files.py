"""Attachments for Qwen Chat: text / code / PDF / DOCX become plain text; images are kept as files (described by Florence-2)."""
from __future__ import annotations

import re
import subprocess
import zipfile
from pathlib import Path

MAX_FILE_CHARS = 30000          # per file (~10K tokens): the model runs with a 32K context
MAX_BYTES = 60 * 1024 * 1024
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic"}


def pdf_text(path: Path) -> str:
    try:                                             # PDFKit ships with macOS (pyobjc Quartz is in the VG venv)
        from Foundation import NSURL
        from Quartz import PDFDocument
        doc = PDFDocument.alloc().initWithURL_(NSURL.fileURLWithPath_(str(path)))
        if doc is not None:
            return str(doc.string() or "")
    except Exception:  # noqa: BLE001
        pass
    for exe in ("pdftotext", "/opt/homebrew/bin/pdftotext", "/usr/local/bin/pdftotext", "/usr/bin/pdftotext"):
        try:
            r = subprocess.run([exe, "-layout", str(path), "-"], capture_output=True, timeout=60)
            if r.returncode == 0:
                return r.stdout.decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            continue
    raise RuntimeError("не получилось прочитать PDF")


def docx_text(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8", "replace")
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"<w:tab/>", "\t", xml)
    xml = re.sub(r"<[^>]+>", "", xml)
    return re.sub(r"&lt;", "<", re.sub(r"&gt;", ">", re.sub(r"&amp;", "&", xml)))


def extract(path: str | Path) -> dict:
    """-> {name, kind: text|pdf|docx|image, text, chars, truncated, note}. Raises ValueError with a Russian message."""
    p = Path(path)
    if not p.is_file():
        raise ValueError("файл не найден")
    if p.stat().st_size > MAX_BYTES:
        raise ValueError("файл больше 60 МБ")
    ext = p.suffix.lower()
    out = {"name": p.name, "kind": "text", "text": "", "chars": 0, "truncated": False, "note": ""}
    if ext in IMAGE_EXT:
        out["kind"] = "image"
        return out
    if ext == ".pdf":
        out["kind"] = "pdf"
        text = pdf_text(p)
        if len(text.strip()) < 20:
            out["note"] = "в PDF нет текстового слоя (скан) — прочитать нечего"
    elif ext == ".docx":
        out["kind"] = "docx"
        text = docx_text(p)
    else:
        raw = p.read_bytes()[:3_000_000]
        if b"\0" in raw[:8000]:
            raise ValueError("бинарный файл — такой формат не поддерживается")
        text = raw.decode("utf-8", "replace")
    text = text.replace("\r\n", "\n").strip("\n")
    out["chars"] = len(text)
    if len(text) > MAX_FILE_CHARS:
        text = text[:MAX_FILE_CHARS]
        out["truncated"] = True
        out["note"] = f"взято первые {MAX_FILE_CHARS // 1000} тыс. символов — длинный файл не влезает в контекст"
    out["text"] = text
    return out
