"""One-time import of history from VidLoad, VoiceSwap and GigaAM into VG (old apps are left untouched)."""
from __future__ import annotations

import shutil
import time
from datetime import datetime
from pathlib import Path

from .common import RETENTION, STORES, SUP, THUMBS, log, read_json, small_thumb, write_json

AS = Path.home() / "Library" / "Application Support"
FLAG = SUP / ".migrated"


def _vidload(now: float) -> int:
    src = AS / "VidLoad"
    out = []
    for h in read_json(src / "history.json", []):
        try:
            ts = datetime.strptime(h.get("date", ""), "%d.%m.%Y %H:%M").timestamp()
        except Exception:
            ts = now
        if ts < now - RETENTION["vd"]:
            continue
        thumb = None
        if h.get("thumb") and (src / "thumbs" / h["thumb"]).exists():
            if small_thumb(src / "thumbs" / h["thumb"], THUMBS / h["thumb"]):
                thumb = h["thumb"]
        out.append({**h, "thumb": thumb, "ts": ts})
    STORES["vd"].extend_old(out)
    if (src / "cookies.txt").exists() and not (SUP / "cookies.txt").exists():
        shutil.copy2(src / "cookies.txt", SUP / "cookies.txt")
    return len(out)


def _voiceswap(now: float) -> int:
    src = AS / "VoiceSwap"
    out = [{**h, "ts": h.get("time", now)} for h in read_json(src / "history.json", [])
           if h.get("time", now) >= now - RETENTION["vs"]]
    STORES["vs"].extend_old(out)
    if (src / "settings.json").exists() and not (SUP / "vs_settings.json").exists():
        shutil.copy2(src / "settings.json", SUP / "vs_settings.json")
    return len(out)


def _gigaam(now: float) -> int:
    src = AS / "GigaAM"
    hist = {h.get("id"): h for h in read_json(src / "history.json", []) if h.get("id")}
    jobs = src / "jobs"
    n = 0
    ids = set(hist) | ({d.name for d in jobs.iterdir() if d.is_dir()} if jobs.exists() else set())
    for jid in ids:
        jd = jobs / jid
        meta = {**read_json(jd / "meta.json", {}), **hist.get(jid, {})}
        if not meta:
            continue
        try:
            ts = datetime.fromisoformat(meta.get("created_at")).timestamp()
        except Exception:
            ts = jd.stat().st_mtime if jd.exists() else now
        if ts < now - RETENTION["gm"]:
            continue
        has_txt = (jd / "transcript.txt").exists()
        if meta.get("status", "done") == "done" and not has_txt:
            continue
        dst = SUP / "gm" / jid
        if (dst / "meta.json").exists():
            continue
        dst.mkdir(parents=True, exist_ok=True)
        for name in ("transcript.txt", "transcript.srt"):
            if (jd / name).exists():
                shutil.copy2(jd / name, dst / name)
        meta.pop("txt", None)
        meta.pop("srt", None)
        meta.update(id=jid, ts=ts)
        write_json(dst / "meta.json", meta)
        n += 1
    return n


def run() -> None:
    if FLAG.exists():
        return
    now = time.time()
    res = {}
    for name, fn in (("vd", _vidload), ("vs", _voiceswap), ("gm", _gigaam)):
        try:
            res[name] = fn(now)
        except Exception as exc:  # noqa: BLE001
            log("[migrate]", name, "failed:", exc)
            res[name] = f"error: {exc}"
    FLAG.write_text(str(res), encoding="utf-8")
    log("[migrate] imported", res)
