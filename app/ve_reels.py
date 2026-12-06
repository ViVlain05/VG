"""Reels by timecodes: cut the synced multicam into one sequence of short pieces — no AI involved.

Timecodes are what the client writes while watching *the source video* (the main camera file), so by default they are
file time of the primary camera, not timeline time of the synced sequence. The primary camera is the video device with
the longest total recording (the same one ve_sync puts on V1). If that camera has several files (C0001, C0002 …) the
timecodes are read as running through them back to back in name order. With «по синхрону» in the phrase the timecodes
are taken as positions on the synced sequence instead.

The reels sequence is cut out of the synced XML itself: for every range all clips of all tracks (every camera, its
audio and the mic) that overlap it are trimmed to it and placed one after another, with a short gap between reels and
a sequence marker at the start of each one.
"""
from __future__ import annotations

import copy
import re
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

TICKS = 254016000000
GAP_SEC = 1.0

# --------------------------------------------------------------------- timecodes
TC = r"\d{1,2}(?:[:.]\d{1,2}){1,2}"
RANGE_RES = [
    re.compile(rf"(?<![\d:.])({TC})\s*(?:-|–|—|−|до|по)\s*({TC})(?![\d:])", re.I),
    re.compile(rf"\b(?:с|со|от)\s+({TC})\s+(?:до|по)\s+({TC})(?![\d:])", re.I),
]


def tc_seconds(s: str) -> float | None:
    """'12:30' -> 750, '1:02:10' -> 3730, '12.30' -> 750 (voice transcripts like dots)."""
    parts = re.split(r"[:.]", s.strip())
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    if len(nums) == 2:
        m, sec = nums
        h = 0
    elif len(nums) == 3:
        h, m, sec = nums
    else:
        return None
    if sec >= 60 or (len(nums) == 3 and m >= 60):
        return None
    return float(h * 3600 + m * 60 + sec)


def find_ranges(text: str) -> list[tuple[float, float, str]]:
    """All 'a-b' / 'с a по b' ranges in order of appearance: (start_sec, end_sec, original text)."""
    hits = []
    for rx in RANGE_RES:
        for m in rx.finditer(text or ""):
            a, b = tc_seconds(m.group(1)), tc_seconds(m.group(2))
            if a is None or b is None or b <= a:
                continue
            hits.append((m.start(), m.end(), a, b, m.group(0)))
    hits.sort()
    out, last_end = [], -1
    for s, e, a, b, raw in hits:
        if s < last_end:  # the same range matched by both patterns
            continue
        out.append((a, b, raw.strip()))
        last_end = e
    return out


def fmt_tc(sec: float) -> str:
    sec = int(round(sec))
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


# --------------------------------------------------------------------- source time -> sequence time
def primary_camera(report: dict) -> list[dict]:
    """Files of the main camera in name order (the video device with the longest total duration)."""
    devs: dict[str, list[dict]] = {}
    for f in report.get("files") or []:
        if f.get("kind") == "video" and f.get("method") != "не синхронизирован":
            devs.setdefault(f.get("device") or f["file"], []).append(f)
    if not devs:
        return []
    best = sorted(devs, key=lambda d: (-sum(x.get("duration", 0) for x in devs[d]), d))[0]
    return sorted(devs[best], key=lambda f: _natural(f["file"]))


def _natural(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def to_sequence(report: dict, t: float, ref: str = "source") -> float:
    if ref == "sync":
        return t
    files = primary_camera(report)
    if not files:
        return t
    acc = 0.0
    for i, f in enumerate(files):
        dur = float(f.get("duration") or 0)
        if t < acc + dur or i == len(files) - 1:
            local = max(0.0, t - acc)
            return float(f.get("start_sec") or 0) + local * (1 + float(f.get("drift_ppm") or 0) * 1e-6)
        acc += dur
    return t


# --------------------------------------------------------------------- XML slicing
def _int(el: ET.Element, tag: str, default: int = 0) -> int:
    x = el.find(tag)
    try:
        return int(x.text) if x is not None and x.text is not None else default
    except ValueError:
        return default


def _set(el: ET.Element, tag: str, val) -> None:
    x = el.find(tag)
    if x is None:
        x = ET.SubElement(el, tag)
    x.text = str(val)


def build_reels_xml(sync_xml: Path, report: dict, ranges: list[tuple[float, float]], out: Path, name: str,
                    ref: str = "source", gap_sec: float | None = None, label: str = "Рилс") -> dict:
    gap_sec = GAP_SEC if gap_sec is None else gap_sec
    tree = ET.parse(sync_xml)
    root = tree.getroot()
    seq = root.find("sequence")
    rate = seq.find("rate")
    tb = _int(rate, "timebase", 25)
    ntsc = (rate.findtext("ntsc") or "FALSE").upper() == "TRUE"
    fps = tb * 1000 / 1001 if ntsc else float(tb)

    # full <file> definitions (the first clip that uses a file carries it, later ones only reference the id)
    files_full: dict[str, ET.Element] = {}
    for f in root.iter("file"):
        if f.get("id") and len(f):
            files_full.setdefault(f.get("id"), f)

    windows = []  # (seq_start_frame, seq_end_frame, out_start_frame, label)
    pos = 0
    for i, (a, b) in enumerate(ranges):
        sa, sb = to_sequence(report, a, ref), to_sequence(report, b, ref)
        fa, fb = int(round(sa * fps)), int(round(sb * fps))
        if fb <= fa:
            continue
        windows.append((fa, fb, pos, f"{label} {i + 1} · {fmt_tc(a)}–{fmt_tc(b)}"))
        pos += (fb - fa) + int(round(gap_sec * fps))
    if not windows:
        raise ValueError("Ни один таймкод не попал в запись")
    total = windows[-1][2] + windows[-1][1] - windows[-1][0]

    used_files: set[str] = set()
    n = [0]
    pieces = 0
    for kind in ("video", "audio"):
        media = seq.find("media").find(kind)
        if media is None:
            continue
        for track in media.findall("track"):
            olds = track.findall("clipitem")
            for c in olds:
                track.remove(c)
            new_items = []
            for wi, (fa, fb, base, _) in enumerate(windows):
                idmap = {}
                for c in olds:
                    st, en = _int(c, "start"), _int(c, "end")
                    lo, hi = max(st, fa), min(en, fb)
                    if hi <= lo:
                        continue
                    nc = copy.deepcopy(c)
                    n[0] += 1
                    nid = f"reel{wi + 1}-{c.get('id')}"
                    idmap[c.get("id")] = nid
                    nc.set("id", nid)
                    shift = lo - st
                    fin = _int(c, "in") + shift
                    _set(nc, "start", base + lo - fa)
                    _set(nc, "end", base + hi - fa)
                    _set(nc, "in", fin)
                    _set(nc, "out", fin + hi - lo)
                    if nc.find("pproTicksIn") is not None:
                        tin = _int(c, "pproTicksIn") + int(round(shift / fps * TICKS))
                        _set(nc, "pproTicksIn", tin)
                        _set(nc, "pproTicksOut", tin + int(round((hi - lo) / fps * TICKS)))
                    new_items.append((wi, nc))
                    pieces += 1
            # links: point at the copies made for the same reel
            for wi, nc in new_items:
                for lk in nc.findall("link"):
                    ref_ = lk.findtext("linkclipref") or ""
                    lk.find("linkclipref").text = f"reel{wi + 1}-{ref_}"
            # put the copies before <enabled>/<locked>
            for idx, (_, nc) in enumerate(new_items):
                track.insert(idx, nc)
    # every file keeps exactly one full definition (the first clip that mentions it in document order)
    for f in root.iter("file"):
        fid = f.get("id")
        if fid in used_files:
            for ch in list(f):
                f.remove(ch)
        else:
            used_files.add(fid)
            if not len(f) and fid in files_full:
                for ch in files_full[fid]:
                    f.append(copy.deepcopy(ch))
    # drop links to clips that were not cut into the same reel (e.g. video ended before the mic)
    ids = {c.get("id") for c in root.iter("clipitem")}
    for c in root.iter("clipitem"):
        for lk in c.findall("link"):
            if lk.findtext("linkclipref") not in ids:
                c.remove(lk)
    _set(seq, "duration", total)
    _set(seq, "name", name)
    u = seq.find("uuid")
    if u is not None:
        u.text = str(uuid.uuid4())
    for m in seq.findall("marker"):
        seq.remove(m)
    tc = seq.find("timecode")
    at = list(seq).index(tc) if tc is not None else len(seq)
    for i, (fa, fb, base, label) in enumerate(windows):
        mk = ET.Element("marker")
        ET.SubElement(mk, "name").text = label
        ET.SubElement(mk, "comment").text = ""
        ET.SubElement(mk, "in").text = str(base)
        ET.SubElement(mk, "out").text = "-1"
        seq.insert(at + i, mk)
    body = ET.tostring(root, encoding="unicode")
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n' + body + "\n", encoding="utf-8")
    tmp.replace(out)
    return {"reels": len(windows), "pieces": pieces, "duration": total / fps, "fps": fps,
            "windows": [{"label": w[3], "seq_start": w[0] / fps, "seq_end": w[1] / fps, "at": w[2] / fps} for w in windows]}
