#!/usr/bin/env python3
"""VE sync: line up every camera and audio file of a shoot by their sound (no AI) and write a Premiere XML
(FCP7 xmeml v4) with the full multicam timeline.

    python ve_sync.py <sources_dir> <out_xml> <out_json> [--name NAME] [--cache DIR]

Progress lines on stdout:  @@ {"p": 0.42, "msg": "..."}
Handles: several cameras, cameras split into several files, several audio recorders / tracks, clock drift
(audio clips are split into short segments whose in-points follow the drift, like the HIV-5 mic fix).
Needs only numpy + ffmpeg/ffprobe.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np

SR = 8000            # analysis sample rate
HOP = 80             # envelope hop (10 ms)
ESR = SR // HOP      # envelope rate, 100 Hz
TICKS = 254016000000  # Premiere ticks per second
VIDEO_EXT = {".mp4", ".mov", ".mxf", ".mts", ".m2ts", ".mkv", ".avi", ".m4v", ".mpg", ".mpeg", ".webm", ".braw", ".r3d", ".3gp"}
AUDIO_EXT = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".aif", ".aiff", ".caf", ".ogg", ".opus", ".wma", ".bwf"}
IS_WIN = sys.platform == "win32"
# runs as a plain script (no app package): VG's own bin folder is worked out here, like app/common.py does
_BIN = (Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "VG" / "bin" if IS_WIN
        else Path.home() / "Library" / "Application Support" / "VG" / "bin")
_PATH = os.pathsep.join([os.environ.get("PATH", ""), str(_BIN)] if IS_WIN else
                        [os.environ.get("PATH", ""), "/opt/homebrew/bin", "/usr/local/bin", str(_BIN)])
_TXT = {"encoding": "utf-8", "errors": "replace"}            # ffprobe JSON / ffmpeg logs are UTF-8 (file names!)
_NOWIN = {"creationflags": 0x08000000} if IS_WIN else {}      # no console windows from the helper ffmpeg calls


def _tool(name: str) -> str:
    n = name + (".exe" if IS_WIN else "")
    return shutil.which(n, path=_PATH) or (str(_BIN / n) if IS_WIN else f"/opt/homebrew/bin/{name}")


FFMPEG = _tool("ffmpeg")
FFPROBE = _tool("ffprobe")


def emit(p: float, msg: str = "") -> None:
    print("@@ " + json.dumps({"p": round(max(0.0, min(1.0, p)), 4), "msg": msg}, ensure_ascii=False), flush=True)


@dataclass
class Media:
    path: Path
    rel: str
    duration: float
    has_video: bool
    width: int = 0
    height: int = 0
    fps: float = 0.0
    channels: int = 0
    sample_rate: int = 48000
    audio_streams: int = 0
    created: str = ""
    device: str = ""
    order: int = 0
    # results
    placed: bool = False
    pos: float = 0.0          # timeline second where the file's t=0 lands
    k: float = 0.0            # clock drift: timeline = pos + t*(1+k)
    score: float = 0.0
    matched_to: str = ""
    method: str = ""
    env: np.ndarray | None = field(default=None, repr=False)
    raw_path: Path | None = None

    @property
    def kind(self) -> str:
        return "video" if self.has_video else "audio"


# ------------------------------------------------------------------ probing
def natural_key(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def probe(path: Path, root: Path) -> Media | None:
    try:
        r = subprocess.run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
                           capture_output=True, text=True, timeout=120, **_TXT, **_NOWIN)
        d = json.loads(r.stdout or "{}")
    except Exception:
        return None
    streams = d.get("streams") or []
    v = [s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")]
    a = [s for s in streams if s.get("codec_type") == "audio"]
    dur = float((d.get("format") or {}).get("duration") or 0)
    if dur <= 0 or (not v and not a):
        return None
    m = Media(path=path, rel=str(path.relative_to(root)), duration=dur, has_video=bool(v))
    if v:
        s = v[0]
        m.width, m.height = int(s.get("width") or 0), int(s.get("height") or 0)
        num, _, den = (s.get("r_frame_rate") or s.get("avg_frame_rate") or "25/1").partition("/")
        try:
            m.fps = float(num) / float(den or 1)
        except Exception:
            m.fps = 25.0
    if a:
        m.audio_streams = len(a)
        m.channels = int(a[0].get("channels") or 1) if len(a) == 1 else len(a)
        m.sample_rate = int(a[0].get("sample_rate") or 48000)
    tags = (d.get("format") or {}).get("tags") or {}
    m.created = tags.get("creation_time") or tags.get("date") or ""
    return m


def scan(root: Path) -> list[Media]:
    files = [p for p in root.rglob("*") if p.is_file() and not p.name.startswith(".")
             and p.suffix.lower() in VIDEO_EXT | AUDIO_EXT and ".vg" not in p.parts]
    files.sort(key=lambda p: natural_key(str(p.relative_to(root))))
    out = []
    for p in files:
        m = probe(p, root)
        if m:
            out.append(m)
    return out


def assign_devices(media: list[Media]) -> None:
    """A device = one camera angle or one recorder. Same folder + same name prefix + same kind/format."""
    for m in media:
        # C9734 -> C, Cam1_003 -> Cam, "2026-11-21 17-37-37" (OBS) -> rec
        stem = re.sub(r"[\d\s_\-.()]+$", "", m.path.stem) or "rec"
        parent = str(Path(m.rel).parent)
        fmt = f"{m.width}x{m.height}@{round(m.fps, 2)}" if m.has_video else f"a{m.channels}"
        m.device = f"{parent}|{stem.lower()}|{m.kind}|{fmt}"
    by: dict[str, list[Media]] = {}
    for m in media:
        by.setdefault(m.device, []).append(m)
    for lst in by.values():
        lst.sort(key=lambda m: (m.created or "", natural_key(m.path.name)))
        for i, m in enumerate(lst):
            m.order = i


# ------------------------------------------------------------------ audio
def extract(m: Media, cache: Path, on_bytes=None) -> None:
    """Decode the first audio stream (all channels mixed) to 8 kHz mono int16 (cached) + 100 Hz envelope."""
    if not m.audio_streams:
        return
    key = re.sub(r"[^\w.-]", "_", m.rel)[-120:]
    st = m.path.stat()
    raw = cache / f"{key}.{int(st.st_size)}.{int(st.st_mtime)}.s16"
    if not raw.exists():
        tmp = raw.with_suffix(".tmp")
        cmd = [FFMPEG, "-nostdin", "-v", "error", "-i", str(m.path), "-map", "0:a:0", "-ac", "1", "-ar", str(SR),
               "-f", "s16le", "-progress", "pipe:2", "-y", str(tmp)]
        p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, **_TXT, **_NOWIN)
        for line in p.stderr:  # type: ignore[union-attr]
            if line.startswith("out_time_us=") and on_bytes:
                try:
                    on_bytes(min(m.duration, int(line.split("=")[1]) / 1e6))
                except ValueError:
                    pass
        if p.wait() != 0 or not tmp.exists():
            tmp.unlink(missing_ok=True)
            return
        tmp.replace(raw)
    m.raw_path = raw
    x = np.memmap(raw, dtype=np.int16, mode="r")
    n = len(x) // HOP
    if n < ESR * 2:
        return
    fr = x[: n * HOP].reshape(n, HOP).astype(np.float32)
    e = np.log(np.sqrt((fr * fr).mean(axis=1)) + 30.0)
    # remove slow level changes (1 s moving average) so mics with different gain still match
    k = ESR
    ker = np.ones(k, dtype=np.float32) / k
    e = e - np.convolve(e, ker, mode="same")
    e = (e - e.mean()) / (e.std() + 1e-6)
    m.env = e.astype(np.float32)


def raw_audio(m: Media) -> np.ndarray:
    return np.memmap(m.raw_path, dtype=np.int16, mode="r") if m.raw_path else np.zeros(0, np.int16)


def xcorr_full(a: np.ndarray, b: np.ndarray, min_overlap: int) -> tuple[int, float, float]:
    """Find lag L (in samples) so that b[t] ~ a[t + L]. Returns (lag, normalized score, peak ratio)."""
    n = len(a) + len(b) - 1
    nf = 1 << (n - 1).bit_length()
    A = np.fft.rfft(a, nf)
    B = np.fft.rfft(b, nf)
    c = np.fft.irfft(A * np.conj(B), nf)
    # c[L] for L >= 0 is sum a[t+L] b[t]; negative lags wrap to the end
    lags = np.concatenate([np.arange(0, len(a)), np.arange(-(len(b) - 1), 0)])
    vals = np.concatenate([c[: len(a)], c[nf - (len(b) - 1):]]) if len(b) > 1 else c[: len(a)]
    overlap = np.minimum(len(a), lags + len(b)) - np.maximum(0, lags)
    ok = overlap >= min_overlap
    if not ok.any():
        return 0, 0.0, 0.0
    norm = np.where(ok, vals / np.maximum(overlap, 1), -np.inf)
    i = int(np.argmax(norm))
    best = float(norm[i])
    # second best peak at least 1 s away
    excl = np.abs(lags - lags[i]) < ESR
    rest = np.where(excl, -np.inf, norm)
    second = float(np.max(rest)) if np.isfinite(rest).any() else 0.0
    ratio = best / second if second > 1e-6 else 10.0
    return int(lags[i]), best, ratio


def refine(ref: Media, m: Media, coarse_off: float) -> tuple[float, float, int]:
    """Sample-accurate offset + drift of m against ref. coarse_off: m[t] ~ ref[t + coarse_off] (seconds).

    Returns (offset_at_t0, drift_k, n_windows) with m[t] ~ ref[t*(1+k) + offset].
    """
    a, b = raw_audio(ref), raw_audio(m)
    win, search = 3 * SR, int(0.06 * SR)
    t_lo = max(0.0, -coarse_off) + 1.0
    t_hi = min(m.duration, ref.duration - coarse_off) - 4.0
    if t_hi - t_lo < 4:
        return coarse_off, 0.0, 0
    pts = []
    for t in np.linspace(t_lo, t_hi, num=min(24, max(3, int((t_hi - t_lo) / 60) + 3))):
        s = int(t * SR)
        seg = b[s: s + win].astype(np.float64)
        if len(seg) < win or seg.std() < 30:
            continue
        r0 = int((t + coarse_off) * SR) - search
        if r0 < 0:
            continue
        ref_seg = a[r0: r0 + win + 2 * search].astype(np.float64)
        if len(ref_seg) < win + 2 * search:
            continue
        seg = seg - seg.mean()
        ref_seg = ref_seg - ref_seg.mean()
        nf = 1 << (len(ref_seg) + win).bit_length()
        c = np.fft.irfft(np.fft.rfft(ref_seg, nf) * np.conj(np.fft.rfft(seg, nf)), nf)[: 2 * search + 1]
        # local energy normalisation
        e2 = np.convolve(ref_seg ** 2, np.ones(win), mode="valid")[: 2 * search + 1]
        nc = c / np.sqrt(np.maximum(e2, 1e-9) * (seg ** 2).sum())
        k = int(np.argmax(np.abs(nc)))
        q = float(abs(nc[k]))
        d = 0.0
        if 0 < k < len(nc) - 1:
            y0, y1, y2 = abs(nc[k - 1]), abs(nc[k]), abs(nc[k + 1])
            den = y0 - 2 * y1 + y2
            d = 0.5 * (y0 - y2) / den if den else 0.0
        off = (r0 + k + d - s) / SR
        pts.append((t, off, q))
    good = [p for p in pts if p[2] > 0.25]
    if len(good) < 2:
        return coarse_off, 0.0, len(good)
    P = np.array(good)
    for _ in range(2):  # robust line fit: drop outliers
        A = np.polyfit(P[:, 0], P[:, 1], 1) if len(P) >= 2 else np.array([0.0, P[0, 1]])
        res = np.abs(P[:, 1] - np.polyval(A, P[:, 0]))
        keep = res < max(0.002, 3 * np.median(res))
        if keep.all() or keep.sum() < 2:
            break
        P = P[keep]
    slope, icpt = float(A[0]), float(A[1])
    if len(P) < 3 or abs(slope) > 2e-3:  # not enough evidence or absurd drift
        slope = 0.0
        icpt = float(np.median(P[:, 1]))
    return icpt, slope, len(P)


# ------------------------------------------------------------------ placement
def place_all(media: list[Media]) -> list[str]:
    warns = []
    with_audio = [m for m in media if m.env is not None]
    if not media:
        return warns
    vids = [m for m in with_audio if m.has_video]
    anchor = max(vids or with_audio or media, key=lambda m: m.duration)
    anchor.placed, anchor.pos, anchor.k, anchor.method = True, 0.0, 0.0, "anchor"
    cache: dict[tuple[str, str], tuple[int, float, float]] = {}
    pending = [m for m in with_audio if m is not anchor]
    while pending:
        best = None
        for m in pending:
            for r in [x for x in with_audio if x.placed]:
                key = (r.rel, m.rel)
                if key not in cache:
                    mo = int(min(len(r.env), len(m.env), 20 * ESR) * 0.8)
                    cache[key] = xcorr_full(r.env, m.env, max(mo, 5 * ESR))
                lag, sc, ratio = cache[key]
                quality = sc * min(ratio, 3.0)
                if sc > 0.18 and ratio > 1.25 and (best is None or quality > best[0]):
                    best = (quality, m, r, lag, sc)
        if best is None:
            break
        _, m, r, lag, sc = best
        off, k, nwin = refine(r, m, lag / ESR)
        # m[t] ~ r[t(1+k) + off] ; r on timeline: T = r.pos + t_r (1 + r.k)
        m.pos = r.pos + off * (1 + r.k)
        m.k = (1 + k) * (1 + r.k) - 1
        m.placed, m.score, m.matched_to, m.method = True, sc, r.rel, f"audio ({nwin} окон)"
        pending.remove(m)
    # files without a match: put them right after the previous file of the same device
    for m in sorted(media, key=lambda x: (x.device, x.order)):
        if m.placed:
            continue
        prev = [x for x in media if x.device == m.device and x.order < m.order and x.placed]
        if prev:
            p = max(prev, key=lambda x: x.order)
            m.pos, m.placed, m.method = p.pos + p.duration * (1 + p.k), True, "после предыдущего файла камеры"
            warns.append(f"{m.rel}: не нашёл по звуку, поставил сразу после {p.path.name}")
        else:
            m.pos, m.placed, m.method = 0.0, True, "не синхронизирован"
            warns.append(f"{m.rel}: не получилось синхронизировать по звуку, стоит в начале на отдельной дорожке")
    shift = -min(m.pos for m in media)
    for m in media:
        m.pos += shift
    return warns


# ------------------------------------------------------------------ XML
def seq_rate(fps: float) -> tuple[int, bool]:
    for nominal, ntsc in ((24, True), (30, True), (60, True)):
        if abs(fps - nominal * 1000 / 1001) < 0.01:
            return nominal, True
    return max(1, int(round(fps or 25))), False


def pathurl(p: Path) -> str:
    if IS_WIN:      # file://localhost/C:/Папка/файл.mp4
        return "file://localhost/" + urllib.parse.quote(p.resolve().as_posix().lstrip("/"), safe="/:")
    return "file://localhost" + urllib.parse.quote(str(p.resolve()), safe="/")


def rate_xml(tb: int, ntsc: bool) -> str:
    return f"<rate><timebase>{tb}</timebase><ntsc>{'TRUE' if ntsc else 'FALSE'}</ntsc></rate>"


def build_xml(media: list[Media], name: str, out: Path) -> dict:
    vids = [m for m in media if m.has_video]
    ref = max(vids, key=lambda m: m.duration) if vids else None
    tb, ntsc = seq_rate(ref.fps if ref else 25)
    fps = tb * 1000 / 1001 if ntsc else float(tb)
    width, height = (ref.width, ref.height) if ref else (1920, 1080)
    R = rate_xml(tb, ntsc)
    has_ext_audio = any(not m.has_video and m.audio_streams for m in media)

    def fr(sec: float) -> int:
        return int(round(sec * fps))

    # tracks: one video track per camera device (biggest first); audio tracks per device x channel
    devs: dict[str, list[Media]] = {}
    for m in media:
        devs.setdefault(m.device, []).append(m)
    vdevs = sorted([d for d in devs if devs[d][0].has_video],
                   key=lambda d: (-(sum(x.duration for x in devs[d])), d))
    adevs = sorted([d for d in devs if not devs[d][0].has_video], key=lambda d: d)
    # an unsynced file gets its own track so it does not overlap
    file_ids: dict[str, str] = {}
    clip_n = [0]
    defined: set[str] = set()

    def file_xml(m: Media) -> str:
        fid = file_ids.setdefault(m.rel, f"file-{len(file_ids) + 1}")
        if fid in defined:
            return f'<file id="{fid}"/>'
        defined.add(fid)
        media_x = ""
        if m.has_video:
            media_x += (f"<video><samplecharacteristics>{R}<width>{m.width}</width><height>{m.height}</height>"
                        f"<anamorphic>FALSE</anamorphic><pixelaspectratio>square</pixelaspectratio>"
                        f"<fielddominance>none</fielddominance></samplecharacteristics></video>")
        if m.audio_streams:
            media_x += (f"<audio><samplecharacteristics><depth>16</depth><samplerate>{m.sample_rate}</samplerate>"
                        f"</samplecharacteristics><channelcount>{max(1, m.channels)}</channelcount></audio>")
        return (f'<file id="{fid}"><name>{escape(m.path.name)}</name><pathurl>{escape(pathurl(m.path))}</pathurl>'
                f"{R}<duration>{fr(m.duration)}</duration>"
                f"<timecode>{R}<string>00:00:00:00</string><frame>0</frame><displayformat>NDF</displayformat></timecode>"
                f"<media>{media_x}</media></file>")

    def clip(m: Media, start_s: float, end_s: float, in_s: float, kind: str, trackindex: int, enabled: bool,
             links: list[tuple[str, str, int]] | None = None, cid: str | None = None) -> tuple[str, str]:
        if cid is None:
            clip_n[0] += 1
            cid = f"clipitem-{clip_n[0]}"
        st, en = fr(start_s), fr(end_s)
        if en <= st:
            return cid, ""
        if kind == "audio":
            # the timeline start snaps to a frame; shift the (sub-frame, tick-accurate) audio in-point by the same
            # amount so the sound stays exactly where the sync put it
            in_s = max(0.0, in_s + (st / fps - start_s) / (1 + m.k))
        fin = int(math.floor(in_s * fps + 1e-6))
        tin = int(round(in_s * TICKS))
        tout = tin + int(round((en - st) / fps * TICKS))
        src = (f"<sourcetrack><mediatype>{kind}</mediatype><trackindex>{trackindex}</trackindex></sourcetrack>"
               if kind == "audio" else "")
        lk = "".join(f"<link><linkclipref>{c}</linkclipref><mediatype>{mt}</mediatype><trackindex>{ti}</trackindex></link>"
                     for c, mt, ti in (links or []))
        ptype = ' premiereChannelType="mono"' if kind == "audio" else ""
        mid = file_ids.setdefault(m.rel, f"file-{len(file_ids) + 1}").replace("file-", "masterclip-")
        x = (f'<clipitem id="{cid}"{ptype}><masterclipid>{mid}</masterclipid>'
             f"<name>{escape(m.path.name)}</name><enabled>{'TRUE' if enabled else 'FALSE'}</enabled>"
             f"<duration>{fr(m.duration)}</duration>{R}<start>{st}</start><end>{en}</end>"
             f"<in>{fin}</in><out>{fin + en - st}</out><pproTicksIn>{tin}</pproTicksIn><pproTicksOut>{tout}</pproTicksOut>"
             f"{file_xml(m)}{src}{lk}</clipitem>")
        return cid, x

    def segments(m: Media, tol_frames: float = 0.25) -> list[tuple[float, float, float]]:
        """(timeline_start, timeline_end, source_in) pieces; drift split so the error stays under tol_frames."""
        total = m.duration * (1 + m.k)
        if abs(m.k) * m.duration < (tol_frames / fps):
            return [(m.pos, m.pos + m.duration, 0.0)]
        seg = max(5.0, (tol_frames / fps) / abs(m.k))
        out, t = [], 0.0
        while t < total - 1e-6:
            e = min(total, t + seg)
            out.append((m.pos + t, m.pos + e, t / (1 + m.k)))
            t = e
        return out

    vtracks: list[list[str]] = []
    atracks: list[tuple[list[str], str]] = []  # (clips, label)
    unsync = [m for m in media if m.method == "не синхронизирован"]
    # video devices
    for d in vdevs:
        files = [m for m in devs[d] if m not in unsync]
        if not files:
            continue
        vi = len(vtracks)
        vt: list[str] = []
        nch = max(1, min(2, max((m.channels for m in files), default=0))) if any(m.audio_streams for m in files) else 0
        a_lists: list[list[str]] = [[] for _ in range(nch)]
        for m in files:
            for (ts, te, tin) in segments(m, 0.5):
                clip_n[0] += 1
                vid = f"clipitem-{clip_n[0]}"
                aids = []
                for c in range(nch if m.audio_streams else 0):
                    clip_n[0] += 1
                    aids.append(f"clipitem-{clip_n[0]}")
                links = [(vid, "video", vi + 1)] + [(a, "audio", len(atracks) + 1 + c) for c, a in enumerate(aids)]
                _, x = clip(m, ts, te, tin, "video", 1, True, links, cid=vid)
                vt.append(x)
                for c, aid in enumerate(aids):
                    _, x = clip(m, ts, te, tin, "audio", min(c + 1, max(1, m.channels)), not has_ext_audio, links, cid=aid)
                    a_lists[c].append(x)
        vtracks.append(vt)
        label = Path(files[0].rel).parent.name or files[0].path.stem
        for c in range(nch):
            atracks.append((a_lists[c], f"{label} ch{c + 1}"))
    # audio-only devices: one track per channel, drift-split segments
    for d in adevs:
        files = [m for m in devs[d] if m not in unsync and m.audio_streams]
        if not files:
            continue
        nch = max(1, min(8, max(m.channels for m in files)))
        lists: list[list[str]] = [[] for _ in range(nch)]
        for m in files:
            for (ts, te, tin) in segments(m):
                for c in range(min(nch, m.channels or 1)):
                    _, x = clip(m, ts, te, tin, "audio", c + 1, True)
                    if x:
                        lists[c].append(x)
        for c in range(nch):
            atracks.append((lists[c], f"{files[0].path.stem} ch{c + 1}"))
    # unsynced files: their own tracks
    for m in unsync:
        if m.has_video:
            _, x = clip(m, m.pos, m.pos + m.duration, 0.0, "video", 1, False)
            vtracks.append([x])
        if m.audio_streams:
            _, x = clip(m, m.pos, m.pos + m.duration, 0.0, "audio", 1, False)
            atracks.append(([x], m.path.stem))
    end = max((m.pos + m.duration * (1 + m.k) for m in media), default=0.0)
    vx = "".join(f"<track>{''.join(t)}<enabled>TRUE</enabled><locked>FALSE</locked></track>" for t in vtracks)
    ax = "".join(f'<track>{"".join(t)}<enabled>TRUE</enabled><locked>FALSE</locked></track>' for t, _ in atracks)
    xml = (f'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="4"><sequence id="sequence-1">'
           f"<uuid>{uuid.uuid4()}</uuid><duration>{fr(end)}</duration>{R}<name>{escape(name)}</name>"
           f"<media><video><format><samplecharacteristics>{R}<width>{width}</width><height>{height}</height>"
           f"<anamorphic>FALSE</anamorphic><pixelaspectratio>square</pixelaspectratio><fielddominance>none</fielddominance>"
           f"<colordepth>24</colordepth></samplecharacteristics></format>{vx}</video>"
           f"<audio><numOutputChannels>2</numOutputChannels><format><samplecharacteristics><depth>16</depth>"
           f"<samplerate>48000</samplerate></samplecharacteristics></format>{ax}</audio></media>"
           f"<timecode>{R}<string>00:00:00:00</string><frame>0</frame><displayformat>NDF</displayformat></timecode>"
           f"</sequence></xmeml>\n")
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(xml, encoding="utf-8")
    tmp.replace(out)
    return {"fps": fps, "timebase": tb, "ntsc": ntsc, "width": width, "height": height, "duration": end,
            "video_tracks": len(vtracks), "audio_tracks": len(atracks)}


# ------------------------------------------------------------------ main
def run(src: Path, out_xml: Path, out_json: Path, name: str, cache: Path) -> dict:
    emit(0.0, "Смотрю файлы…")
    media = scan(src)
    if not media:
        raise SystemExit("В папке нет видео или аудио")
    assign_devices(media)
    emit(0.02, f"Файлов: {len(media)}")
    cache.mkdir(parents=True, exist_ok=True)
    total = sum(m.duration for m in media if m.audio_streams) or 1.0
    done = [0.0]
    for m in media:
        base = done[0]
        extract(m, cache, lambda t, b=base: emit(0.02 + 0.68 * (b + t) / total, f"Читаю звук: {m.path.name}"))
        done[0] += m.duration if m.audio_streams else 0
        emit(0.02 + 0.68 * done[0] / total, f"Читаю звук: {m.path.name}")
    emit(0.72, "Сопоставляю по звуку…")
    warns = place_all(media)
    emit(0.92, "Собираю XML…")
    info = build_xml(media, name, out_xml)
    report = {
        "sequence": info, "warnings": warns,
        "files": [{"file": m.rel, "kind": m.kind, "device": m.device, "start_sec": round(m.pos, 5),
                   "drift_ppm": round(m.k * 1e6, 2), "duration": round(m.duration, 3), "score": round(m.score, 3),
                   "matched_to": m.matched_to, "method": m.method} for m in media],
    }
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    emit(1.0, "Готово")
    return report


def main() -> None:
    try:        # progress lines carry Russian text; a Windows pipe would otherwise use the ANSI code page and fail
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out_xml")
    ap.add_argument("out_json")
    ap.add_argument("--name", default="Синхрон")
    ap.add_argument("--cache", default="")
    a = ap.parse_args()
    src = Path(a.src)
    cache = Path(a.cache) if a.cache else Path(a.out_json).parent / ".vg" / "sync_cache"
    try:
        run(src, Path(a.out_xml), Path(a.out_json), a.name, cache)
    except SystemExit as e:
        print(f"@@ {json.dumps({'error': str(e)}, ensure_ascii=False)}", flush=True)
        sys.exit(2)


if __name__ == "__main__":
    main()
