"""VD — video downloader (ex-VidLoad): Flask blueprint around the yt-dlp CLI."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

import requests
from flask import Blueprint, Response, abort, jsonify, request, send_file, stream_with_context

from .common import (BIN, CACHE, IS_WIN, ROOT, STORES, SUP, SYS_PATH, THUMBS, log, open_path, read_json, reveal,
                     small_thumb, write_json)

VENV_BIN = Path(sys.executable).parent          # ~/VG/.venv/bin, or the python inside the portable VG.app
YTDLP = str(VENV_BIN / "yt-dlp")
PY = str(VENV_BIN / "python")
if IS_WIN:                                       # Windows build: the setup's yt-dlp.exe (self-updates with -U)
    YTDLP = str(BIN / "yt-dlp.exe")
SETTINGS_FILE = SUP / "vd_settings.json"
COOKIES_FILE = SUP / "cookies.txt"
SAFARI_COPY = SUP / "safari.binarycookies"   # kept fresh by the VG.app launcher (it has Full Disk Access)
SAFARI_TXT = SUP / "safari_cookies.txt"
DOWNLOAD_DIR = Path.home() / "Downloads" / "VidLoad"
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

ENV = dict(os.environ)
ENV["PATH"] = os.pathsep.join([str(VENV_BIN), SYS_PATH])
ENV["PYTHONUNBUFFERED"] = "1"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"

HIST = STORES["vd"]
_lock = threading.Lock()
INFOS: dict[str, dict] = {}
JOBS: dict[str, dict] = {}
UPDATE = {"state": "idle", "version": None, "message": ""}

bp = Blueprint("vd", __name__)


def ytdlp_version() -> str | None:
    try:
        out = subprocess.run([YTDLP, "--version"], capture_output=True, text=True, timeout=30, env=ENV)
        return out.stdout.strip() or None
    except Exception:
        return None


_cookie_lock = threading.Lock()


def _safari_copy_to_txt() -> str | None:
    """The launcher mirrors Safari's cookie file into Application Support; convert it for yt-dlp.
    v33: under a lock, written to a temp file and swapped in atomically (parallel lookups used to rewrite it in place
    while another yt-dlp was reading it -> «Sign in to confirm you're not a bot» for batch items)."""
    try:
        if not SAFARI_COPY.exists() or SAFARI_COPY.stat().st_size == 0:
            return None
        with _cookie_lock:
            if SAFARI_TXT.exists() and SAFARI_TXT.stat().st_size > 0 and SAFARI_TXT.stat().st_mtime >= SAFARI_COPY.stat().st_mtime:
                return str(SAFARI_TXT)
            from yt_dlp.cookies import parse_safari_cookies
            from yt_dlp.utils import YoutubeDLCookieJar
            src = parse_safari_cookies(SAFARI_COPY.read_bytes())
            tmp = SAFARI_TXT.with_suffix(f".tmp{os.getpid()}_{threading.get_ident()}")
            jar = YoutubeDLCookieJar(str(tmp))
            for c in src:
                jar.set_cookie(c)
            jar.save(ignore_discard=True, ignore_expires=True)
            os.chmod(tmp, 0o600)
            os.replace(tmp, SAFARI_TXT)
        return str(SAFARI_TXT)
    except Exception as e:  # noqa: BLE001
        log("[safari-copy] failed:", e)
        return None


COOKIE_SYNC = SUP / "cookie_sync.json"   # written by the native VG.app launcher


def cookie_sync_state() -> str | None:
    """'ok' / 'denied' / 'missing' / 'error' from the launcher's Safari-cookie mirror, None if unknown."""
    try:
        return json.loads(COOKIE_SYNC.read_text()).get("state")
    except Exception:  # noqa: BLE001
        return None


def cookie_sources() -> list[list[str]]:
    """Fallback auth sources, tried in order after a plain attempt fails."""
    srcs: list[list[str]] = []
    if COOKIES_FILE.exists() and COOKIES_FILE.stat().st_size > 0:
        srcs.append(["--cookies", str(COOKIES_FILE)])
    apps, home_apps = Path("/Applications"), Path.home() / "Applications"

    def has(name: str) -> bool:
        return (apps / name).exists() or (home_apps / name).exists()

    if has("Google Chrome.app"):
        srcs.append(["--cookies-from-browser", "chrome"])
    safari_txt = _safari_copy_to_txt()
    if safari_txt:
        srcs.append(["--cookies", safari_txt])
    srcs.append(["--cookies-from-browser", "safari"])
    if has("Firefox.app"):
        srcs.append(["--cookies-from-browser", "firefox"])
    for app, key in (("Brave Browser.app", "brave"), ("Microsoft Edge.app", "edge"),
                     ("Opera.app", "opera"), ("Vivaldi.app", "vivaldi"), ("Chromium.app", "chromium")):
        if has(app):
            srcs.append(["--cookies-from-browser", key])
    return srcs


# -web_embedded: since Nov 2026 YouTube binds a PO token to that client and cuts long downloads with 403
# (yt-dlp issue #17989); without it yt-dlp falls back to the tv client, which works with cookies.
BASE_ARGS = ["--no-playlist", "--no-warnings", "--ignore-config", "--no-colors",
             "--extractor-args", "youtube:player_client=default,-web_embedded"]


COOKIE_TMP = SUP / "cache" / "vd_cookies"


def private_auth(auth: list[str]) -> tuple[list[str], Path | None]:
    """yt-dlp rewrites a --cookies file when it exits; give every run its own copy so parallel / back-to-back runs never
    read a half-written shared file.  -> (args, temp path to delete)."""
    if len(auth) == 2 and auth[0] == "--cookies" and Path(auth[1]).exists():
        COOKIE_TMP.mkdir(parents=True, exist_ok=True)
        dst = COOKIE_TMP / f"c_{uuid.uuid4().hex[:10]}.txt"
        with _cookie_lock:
            dst.write_bytes(Path(auth[1]).read_bytes())
        os.chmod(dst, 0o600)
        return ["--cookies", str(dst)], dst
    return list(auth), None


AUTH_RE = re.compile(r"sign in|not a bot|login|cookies|confirm your age", re.I)


def _error_text(stderr: str) -> str:
    lines = [l for l in stderr.splitlines() if l.startswith("ERROR")]
    msg = lines[-1] if lines else (stderr.strip().splitlines() or ["Неизвестная ошибка"])[-1]
    return re.sub(r"^ERROR:\s*", "", msg)[:400]


def _friendly(msg: str) -> str:
    low = msg.lower()
    if "unsupported url" in low:
        return "Эта ссылка не поддерживается"
    if "login" in low or "cookies" in low or "empty media" in low or "private" in low or "sign in" in low:
        st = cookie_sync_state()
        if st == "denied":
            return ("macOS не даёт VG читать куки Safari. Настройки → Конфиденциальность и безопасность → "
                    "Полный доступ к диску: удали VG (−), добавь заново (+) и перезапусти VG")
        if st == "missing":
            return "Не нашёл куки Safari. Открой Safari, зайди в YouTube под своим аккаунтом и попробуй снова"
        return ("YouTube просит вход. Открой youtube.com в Safari, проверь, что ты в аккаунте, "
                "и попробуй ещё раз через пару секунд")
    if "403" in low:
        return "YouTube оборвал загрузку (ошибка 403). Попробуй ещё раз или выбери другое качество"
    if "no video formats" in low:
        return "В этой ссылке нет видео"
    return msg


_PIN_RE = re.compile(r"https?://(?:[\w-]+\.)?pinterest\.[a-z.]+/pin/(?:[^/?#]*--)?(\d+)", re.I)


def _fix_pinterest(url: str) -> str:
    """pin.it short links redirect to a regional pinterest domain (e.g. .ru) that often
    drops connections behind VPN; resolve the redirect by hand and use pinterest.com."""
    m = _PIN_RE.match(url)
    if m:
        return f"https://www.pinterest.com/pin/{m.group(1)}/"
    if not re.match(r"https?://(www\.)?pin\.it/", url, re.I):
        return url
    cur = url
    for _ in range(6):
        try:
            p = subprocess.run(["curl", "-sS", "-m", "15", "-o", "/dev/null", "-w", "%{redirect_url}", cur],
                               capture_output=True, text=True, timeout=20)
        except Exception:
            break
        nxt = p.stdout.strip()
        if not nxt:
            break
        m = _PIN_RE.match(nxt)
        if m:
            return f"https://www.pinterest.com/pin/{m.group(1)}/"
        cur = nxt
    return url


def run_info(url: str):
    """yt-dlp -J; plain first, then with cookies. Returns (info, auth_args)."""
    url = _fix_pinterest(url)
    srcs = cookie_sources()
    # YouTube: look up with the same Safari cookies the download will need. A plain lookup sometimes passes while the
    # download of the same link is bot-checked, and the format ids differ between the two (v33 root cause of batch fails).
    yt = re.search(r"(^|\.|//)(youtube\.com|youtu\.be)/", url)
    first = [a for a in srcs if a[0] == "--cookies"] if yt else []
    attempts: list[list[str]] = first + [[]] + [a for a in srcs if a not in first]
    last_err = "Не получилось"
    for auth in attempts:
        args, tmp = private_auth(auth)
        try:
            p = subprocess.run([YTDLP, "-J", *BASE_ARGS, *args, "--", url],
                               capture_output=True, text=True, timeout=120, env=ENV)
        except subprocess.TimeoutExpired:
            last_err = "Сайт слишком долго отвечает"
            continue
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)
        out = p.stdout.strip()
        if p.returncode == 0 and out and out != "null":
            try:
                info = json.loads(out)
            except Exception:
                last_err = "Не смог разобрать ответ"
                continue
            if info.get("_type") in ("playlist", "multi_video"):
                entries = [e for e in (info.get("entries") or []) if e and e.get("formats")]
                if not entries:
                    last_err = "В этой ссылке нет видео"
                    continue
                first = entries[0]
                first.setdefault("webpage_url", url)
                info = first
            if not info.get("formats") and not info.get("url"):
                last_err = "В этой ссылке нет видео"
                continue
            return info, auth
        last_err = _error_text(p.stderr)
        log("[vd info-fail]", auth[:1], last_err)
        if "unsupported url" in last_err.lower():
            break
        if _TT_RE.search(url) and "blocked" in last_err.lower():
            break                                  # region block: cookies won't help
    if _TT_RE.search(url):
        try:
            return _tiktok_mirror(url), []
        except Exception as e:  # noqa: BLE001
            log("[vd tiktok-mirror]", e)
    raise RuntimeError(_friendly(last_err))


_TT_RE = re.compile(r"(^|\.|//)tiktok\.com/", re.I)


def _tiktok_mirror(url: str) -> dict:
    """TikTok blocks Russian IPs for many posts, but its CDN files still load. tikwm.com resolves the post to a direct
    no-watermark mp4 link; yt-dlp then reads that link as a plain file."""
    r = requests.get("https://www.tikwm.com/api/", params={"url": url, "hd": 1}, headers={"User-Agent": UA}, timeout=30)
    d = (r.json() or {}).get("data") or {}
    media = d.get("hdplay") or d.get("play")
    if not media:
        raise RuntimeError((r.json() or {}).get("msg") or "нет ссылки на видео")
    if media.startswith("/"):
        media = "https://www.tikwm.com" + media
    p = subprocess.run([YTDLP, "-J", *BASE_ARGS, "--", media], capture_output=True, text=True, timeout=120, env=ENV)
    if p.returncode != 0 or not p.stdout.strip():
        raise RuntimeError(_error_text(p.stderr))
    info = json.loads(p.stdout)
    au = d.get("author") or {}
    info.update(id=str(d.get("id") or info.get("id")), title=(d.get("title") or "").strip() or f"TikTok {d.get('id')}",
                webpage_url=media, original_url=url, extractor_key="TikTok", extractor="tiktok",
                uploader=au.get("nickname") or au.get("unique_id"), duration=d.get("duration") or info.get("duration"),
                thumbnail=d.get("origin_cover") or d.get("cover"), thumbnails=None)
    log("[vd tiktok-mirror] ok", d.get("id"))
    return info


# ---------------------------------------------------------------- formats
def _codec_rank(vcodec: str | None) -> int:
    """Editor-friendly first: H.264/HEVC, then AV1, then VP9."""
    v = (vcodec or "").lower()
    if v.startswith(("avc", "h264")):
        return 4
    if v.startswith(("hev", "hvc", "h265", "bytevc1")):
        return 4
    if v.startswith(("av01", "av1")):
        return 2
    if v.startswith(("vp09", "vp9", "vp8")):
        return 1
    if v in ("", "unknown"):
        return 3
    return 0


def _has_video(f) -> bool:
    v = f.get("vcodec")
    if v == "none":
        return False
    if v is None and f.get("acodec") not in (None, "none") and not f.get("height"):
        return False
    return bool(f.get("height") or f.get("width") or (v and v != "none"))


def _has_audio(f) -> bool:
    return f.get("acodec") != "none"


def _is_audio_only(f) -> bool:
    """An audio-only format. Pinterest's HLS audio rendition comes as vcodec='none' with acodec=None (unknown), so an
    unknown acodec counts as audio when the format is explicitly video-less or named as audio."""
    if _has_video(f):
        return False
    a = f.get("acodec")
    if a == "none":
        return False
    if a is not None:
        return True
    return f.get("vcodec") == "none" or "audio" in str(f.get("format_id") or "").lower() \
        or "audio" in str(f.get("format_note") or "").lower()


def _size(f, duration) -> float | None:
    s = f.get("filesize") or f.get("filesize_approx")
    if not s and f.get("tbr") and duration:
        s = f["tbr"] * 1000 / 8 * duration
    return s or None


def _audio_key(f):
    note = (f.get("format_note") or "").lower()
    fid = str(f.get("format_id") or "")
    acodec = (f.get("acodec") or "").lower()
    return (
        f.get("language_preference") or 0,
        0 if ("drc" in note or "drc" in fid) else 1,
        1 if acodec.startswith(("mp4a", "aac")) or f.get("ext") == "m4a" else 0,
        1 if (f.get("protocol") or "").startswith("http") and "m3u8" not in (f.get("protocol") or "") else 0,
        f.get("abr") or f.get("tbr") or 0,
    )


def _video_key(f, need_audio: bool):
    note = (f.get("format_note") or "").lower()
    proto = f.get("protocol") or ""
    return (
        0 if "watermark" in note else 1,
        1 if (not need_audio or _has_audio(f)) else 0,
        round(f.get("fps") or 0),
        _codec_rank(f.get("vcodec")),
        1 if proto.startswith("http") and "m3u8" not in proto else 0,
        f.get("tbr") or 0,
        f.get("preference") or 0,
    )


def _label(p: int) -> tuple[str, str]:
    tag = {4320: "8K", 2160: "4K", 1440: "2K", 1080: "Full HD", 720: "HD"}.get(p, "")
    if not tag:
        if p >= 4000:
            tag = "8K"
        elif p >= 2000:
            tag = "4K"
        elif p >= 1400:
            tag = "2K"
    return f"{p}p", tag


def build_options(info: dict) -> list[dict]:
    duration = info.get("duration")
    formats = info.get("formats") or []
    if not formats and info.get("url"):
        formats = [info]
    audios = [f for f in formats if _is_audio_only(f)]
    best_audio = max(audios, key=_audio_key) if audios else None
    need_audio = best_audio is None

    groups: dict[int, list] = {}
    for f in formats:
        if not _has_video(f):
            continue
        if (f.get("format_note") or "").lower().startswith("storyboard") or f.get("ext") == "mhtml":
            continue
        w, h = f.get("width"), f.get("height")
        if not (w or h):
            continue
        p = min(x for x in (w, h) if x)
        groups.setdefault(p, []).append(f)

    opts = []
    for p in sorted(groups, reverse=True):
        best = max(groups[p], key=lambda f: _video_key(f, need_audio))
        fps = round(best.get("fps") or 0)
        label, tag = _label(p)
        if fps > 30:
            label += str(fps)
        size = _size(best, duration)
        if best.get("acodec") == "none" and best_audio is not None:
            selector = f"{best['format_id']}+{best_audio['format_id']}"
            asz = _size(best_audio, duration)
            size = (size + asz) if (size and asz) else size
        else:
            selector = best["format_id"]
        opts.append({"key": f"v{p}", "label": label, "tag": tag,
                     "codec": (best.get("vcodec") or "").split(".")[0], "size": size,
                     "selector": selector, "kind": "video"})
    if best_audio is not None:
        opts.append({"key": "audio", "label": "Только звук", "tag": (best_audio.get("ext") or "").upper(),
                     "codec": (best_audio.get("acodec") or "").split(".")[0],
                     "size": _size(best_audio, duration), "selector": best_audio["format_id"], "kind": "audio"})
    if not opts:
        opts.append({"key": "best", "label": "Лучшее", "tag": "", "codec": "", "size": None,
                     "selector": "bv*+ba/b", "kind": "video"})
    return opts


# ---------------------------------------------------------------- partial download (HIV-7 v28): preview + storyboard
def _is_storyboard(f) -> bool:
    return (f.get("format_note") or "").lower().startswith("storyboard") or f.get("ext") == "mhtml"


def preview_format(info: dict) -> dict | None:
    """A light stream for the trim player: progressive (video+audio) MP4 around 360–480p via plain HTTP(S) first, then
    video-only MP4 (muted preview), then HLS (WebKit plays it natively). Returns {url, headers, kind, height, audio}."""
    fmts = [f for f in (info.get("formats") or ([info] if info.get("url") else [])) if f.get("url") and not _is_storyboard(f)]
    def h(f):
        return min(x for x in (f.get("height"), f.get("width"), 10_000) if x)

    def score(f):
        hh = h(f)
        return (0 if hh <= 480 else 1, -hh if hh <= 480 else hh)
    plain = lambda f: f.get("vcodec") is None and f.get("acodec") is None  # noqa: E731  (generic direct file: codecs unknown)
    http = [f for f in fmts if str(f.get("protocol") or "https").startswith("http") and "m3u8" not in str(f.get("protocol") or "")
            and "dash" not in str(f.get("protocol") or "") and (_has_video(f) or plain(f))
            and (f.get("ext") in ("mp4", "m4v", "mov") or (f.get("vcodec") or "").startswith(("avc", "h264")))]
    prog = [f for f in http if f.get("acodec") not in (None, "none") or plain(f)]
    for group, audio in ((prog, True), ([f for f in http if f not in prog], False)):
        if group:
            f = min(group, key=score)
            return {"url": f["url"], "headers": f.get("http_headers") or {}, "kind": "mp4", "height": f.get("height"), "audio": audio}
    hls = [f for f in fmts if "m3u8" in str(f.get("protocol") or "") and _has_video(f)]
    if hls:
        f = min(hls, key=score)
        return {"url": f.get("manifest_url") or f["url"], "headers": f.get("http_headers") or {}, "kind": "hls",
                "height": f.get("height"), "audio": True}
    return None


def storyboard(info: dict) -> dict | None:
    """YouTube storyboard sprites (sb0..sb3): the biggest one; each fragment is a rows×columns sheet of tiles."""
    sbs = [f for f in info.get("formats") or [] if _is_storyboard(f) and f.get("fragments") and f.get("rows") and f.get("columns")]
    if not sbs:
        return None
    f = max(sbs, key=lambda x: (x.get("width") or 0) * (x.get("height") or 0))
    frags = [{"url": fr.get("url") or (f.get("fragment_base_url", "") + fr.get("path", "")), "d": fr.get("duration")} for fr in f["fragments"]]
    per = f["rows"] * f["columns"]
    tile = (1 / f["fps"]) if f.get("fps") else ((frags[0]["d"] or 0) / per if frags and frags[0]["d"] else None)
    if not tile:
        return None
    return {"rows": f["rows"], "cols": f["columns"], "w": f.get("width") or 160, "h": f.get("height") or 90, "tile": tile,
            "frags": [x["url"] for x in frags], "headers": f.get("http_headers") or {}}


def section_name(start: float, end: float) -> str:
    def t(x):
        x = int(x)
        return f"{x // 3600}.{x % 3600 // 60:02d}.{x % 60:02d}" if x >= 3600 else f"{x // 60:02d}.{x % 60:02d}"
    return f"[{t(start)}-{t(end)}]"


def _thumb_candidates(info: dict) -> list[str]:
    thumbs = [t for t in (info.get("thumbnails") or []) if t.get("url")]
    thumbs.sort(key=lambda t: (t.get("preference") or 0, (t.get("width") or 0) * (t.get("height") or 0)), reverse=True)
    urls = [t["url"] for t in thumbs]
    if info.get("thumbnail"):
        urls.insert(1 if urls else 0, info["thumbnail"])
    seen, out = set(), []
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out[:8]


def _cache_thumb(urls: list[str]) -> str | None:
    """Big preview for the screen: lives in cache/ and is wiped after a day."""
    if not urls:
        return None
    name = hashlib.sha1(urls[0].encode()).hexdigest()[:20] + ".jpg"
    path = CACHE / name
    if path.exists():
        return name
    for url in urls:
        try:
            r = requests.get(url, headers={"User-Agent": UA}, timeout=15)
            ctype = r.headers.get("content-type", "")
            if r.ok and len(r.content) > 1500 and ("image" in ctype or not ctype):
                path.write_bytes(r.content)
                return name
        except Exception:
            continue
    return None


def _history_thumb(name: str | None) -> str | None:
    if not name:
        return None
    src = CACHE / name
    dst = THUMBS / name
    if dst.exists():
        return name
    if src.exists() and small_thumb(src, dst):
        return name
    return None


# ---------------------------------------------------------------- download
PROG_RE = re.compile(r"^VLPROG (\S+) (\S+) (\S+) (\S+) (\S+) (\S+)")
TIME_RE = re.compile(r"\btime=\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
SPEED_RE = re.compile(r"\bspeed=\s*([\d.]+)x")


def _clock(x: float) -> str:
    x = int(round(x))
    return f"{x // 3600}:{x % 3600 // 60:02d}:{x % 60:02d}" if x >= 3600 else f"{x // 60}:{x % 60:02d}"


def _num(s: str):
    try:
        return float(s)
    except Exception:
        return None


def _download(job_id: str) -> None:
    job = JOBS[job_id]
    info = INFOS[job["token"]]
    opt = job["option"]
    sec = job.get("section")
    seg = f" {section_name(sec['start'], sec['end'])}" if sec else ""
    name = "%(title).120B"
    if info.get("direct"):                       # mirror link: yt-dlp only sees the CDN hash, use the real post title
        name = re.sub(r'[\\/:*?"<>|%\x00-\x1f]+', " ", info["title"]).strip()[:100] or "video"
    out_tmpl = str(DOWNLOAD_DIR / f"{name} ({opt['label']}){seg}.%(ext)s")
    path_file = SUP / f"path_{job_id}.txt"
    auth_args, auth_tmp = private_auth(info["auth"])
    args = [YTDLP, *BASE_ARGS, *auth_args,
            "-f", opt["selector"],
            "-o", out_tmpl,
            "--newline", "--progress",
            "--progress-template",
            "download:VLPROG %(progress.downloaded_bytes)s %(progress.total_bytes)s "
            "%(progress.total_bytes_estimate)s %(progress.speed)s %(progress.eta)s %(info.format_id)s",
            "--print-to-file", "after_move:filepath", str(path_file),
            "--no-mtime", "--windows-filenames",
            "--trim-filenames", "180"]
    if sec:
        # only this piece: yt-dlp hands the section to ffmpeg; accurate = re-encode around the cuts so it starts exactly there
        args += ["--download-sections", f"*{sec['start']:.3f}-{sec['end']:.3f}"]
        if sec["accurate"]:
            args += ["--force-keyframes-at-cuts"]
    if opt["kind"] == "video":
        # Always MP4 (AV1/VP9/H.264/HEVC all fit, stream copy only). Never .mov: new ffmpeg refuses AV1 in MOV.
        args += ["--merge-output-format", "mp4", "--remux-video", "mp4"]
    args += ["--", info["url"]]

    parts = opt["selector"].split("+")
    est = {fid: info["sizes"].get(fid) for fid in parts}
    done_bytes: dict[str, float] = {}
    total_bytes: dict[str, float] = {}

    def attempt(cmd) -> tuple[int, str]:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, env=ENV)
        job["pid"] = p.pid
        tail: list[str] = []
        for line in p.stdout:  # type: ignore[union-attr]
            line = line.rstrip("\n")
            m = PROG_RE.match(line)
            if m:
                dl, tot, tot_est, speed, eta, fid = m.groups()
                fid = fid if fid in est else (parts[0] if len(parts) == 1 else fid)
                d, t = _num(dl), _num(tot) or _num(tot_est)
                if d is not None:
                    done_bytes[fid] = d
                if t:
                    total_bytes[fid] = t
                totals = [total_bytes.get(x) or est.get(x) for x in parts]
                if all(totals):
                    pct = sum(done_bytes.get(x, 0) for x in parts) / sum(totals) * 100  # type: ignore[arg-type]
                elif t and d is not None:
                    pct = d / t * 100
                else:
                    pct = job["percent"]
                job.update(state="downloading", percent=max(job["percent"], min(pct, 99.5)),
                           speed=_num(speed), eta=_num(eta), downloaded=sum(done_bytes.values()))
                continue
            if sec:
                tm = TIME_RE.search(line)
                if tm:
                    t = int(tm.group(1)) * 3600 + int(tm.group(2)) * 60 + float(tm.group(3))
                    span = max(0.1, sec["end"] - sec["start"])
                    sp = SPEED_RE.search(line)
                    rate = float(sp.group(1)) if sp else None
                    job.update(state="downloading", percent=max(job["percent"], min(t / span * 100, 99.5)),
                               eta=((span - t) / rate) if rate else None, speed=None)
                    continue
            if "[Merger]" in line or "[VideoRemuxer]" in line or "[FixupM3u8]" in line or "[Fixup" in line:
                job.update(state="merging", eta=None, speed=None)
            tail.append(line)
            tail = tail[-40:]
        p.wait()
        return p.returncode, "\n".join(tail)

    code, log_text = attempt(args)
    # YouTube sometimes cuts a long download with 403 (expired media URL): re-run, yt-dlp resumes the .part
    tries = 0
    while (code != 0 and job["state"] != "cancelled" and tries < 4
           and re.search(r"HTTP Error 403|timed out|Connection reset|IncompleteRead|Read timed out", log_text)):
        tries += 1
        log("[vd] resume after transient error, try", tries)
        job.update(state="downloading", speed=None, eta=None)
        time.sleep(2)
        code, log_text = attempt(args)
    # «Sign in to confirm you're not a bot» on the download itself: retry with fresh cookies from every source
    if code != 0 and job["state"] != "cancelled" and AUTH_RE.search(_error_text(log_text)):
        log("[vd dl-fail]", info["auth"][:1], _error_text(log_text)[:200])
        n = len(BASE_ARGS) + 1
        for src in cookie_sources():
            if job["state"] == "cancelled":
                break
            time.sleep(3)
            a2, t2 = private_auth(src)
            alt = args[:n] + a2 + args[n + len(auth_args):]
            # other cookies -> other YouTube client -> other format ids: ask by quality instead of by id
            fi = alt.index("-f")
            if opt["kind"] == "audio":
                alt[fi + 1] = "bestaudio[ext=m4a]/bestaudio/best"
            elif re.match(r"^v\d+$", opt["key"]):
                alt[fi + 1:fi + 2] = ["bv*+ba/b", "-S", f"res:{opt['key'][1:]}"]
            else:
                alt[fi + 1] = "bv*+ba/b"
            job.update(state="downloading", speed=None, eta=None)
            code, log_text = attempt(alt)
            if t2:
                t2.unlink(missing_ok=True)
            if code == 0:
                log("[vd] download ok after auth retry with", src[:1])
                info["auth"] = src
                break
            log("[vd dl-fail]", src[:1], _error_text(log_text)[:200])
            if not AUTH_RE.search(_error_text(log_text)) and "could not find" not in log_text and "Operation not permitted" not in log_text:
                break
    if code != 0 and job["state"] != "cancelled":
        if opt["kind"] == "video" and ("merg" in log_text.lower() or "remux" in log_text.lower()
                                       or "ffmpeg" in log_text.lower()):
            alt = list(args)
            alt[alt.index("--merge-output-format") + 1] = "mkv"
            alt[alt.index("--remux-video") + 1] = "mkv"
            job.update(state="downloading", percent=0)
            code, log_text = attempt(alt)
    if auth_tmp:
        auth_tmp.unlink(missing_ok=True)
    if job["state"] == "cancelled":
        return
    path = None
    if path_file.exists():
        lines = [l for l in path_file.read_text(encoding="utf-8").splitlines() if l.strip()]
        path = lines[-1] if lines else None
        path_file.unlink(missing_ok=True)
    if code == 0 and path and Path(path).exists():
        path = _fix_container(path)
        size = Path(path).stat().st_size
        job.update(state="done", percent=100, path=path, size=size, speed=None, eta=None)
        HIST.add({
            "id": job_id,
            "url": info.get("page") or info["url"],
            "title": info["title"],
            "thumb": _history_thumb(info.get("thumb_file")),
            "quality": opt["label"] + (f" · {opt['tag']}" if opt.get("tag") and opt["kind"] == "video" else "")
            + (f" · кусок {_clock(sec['start'])}–{_clock(sec['end'])}" if sec else ""),
            "codec": opt.get("codec"),
            "path": path,
            "size": size,
            "site": info.get("site"),
            "uploader": info.get("uploader"),
            "date": datetime.now().strftime("%d.%m.%Y %H:%M"),
            "ts": time.time(),
        })
    else:
        if code != 0:
            log("[vd dl-error]", info.get("url"), opt.get("key"), _error_text(log_text)[:300])
        job.update(state="error", error=_friendly(_error_text(log_text)) if code != 0 else "Файл не найден после загрузки")


def _probe(path: str, entry: str) -> str:
    try:
        return subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                               f"stream={entry}", "-of", "csv=p=0", path],
                              capture_output=True, text=True, timeout=30, env=ENV).stdout.strip()
    except Exception:
        return ""


def _fix_container(path: str) -> str:
    """HEVC tagged hev1 doesn't open in QuickTime/Finder -> retag hvc1. AV1 never goes into .mov."""
    low = path.lower()
    try:
        if low.endswith(".mov") and _probe(path, "codec_name") == "av1":
            new = path[:-4] + ".mp4"
            r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", path, "-map", "0", "-c", "copy",
                                "-movflags", "+faststart", new], capture_output=True, timeout=1800, env=ENV)
            if r.returncode == 0 and Path(new).exists():
                Path(path).unlink(missing_ok=True)
                path, low = new, new.lower()
        if not low.endswith((".mp4", ".mov", ".m4v")) or _probe(path, "codec_tag_string") != "hev1":
            return path
        tmp = path + ".tmp.mp4"
        r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", path, "-map", "0", "-c", "copy",
                            "-tag:v", "hvc1", "-movflags", "+faststart", tmp], capture_output=True, timeout=900, env=ENV)
        if r.returncode == 0 and Path(tmp).exists():
            os.replace(tmp, path)
        else:
            Path(tmp).unlink(missing_ok=True)
    except Exception:
        pass
    return path


# ---------------------------------------------------------------- updater
def _do_update(force: bool = False) -> None:
    settings = read_json(SETTINGS_FILE, {})
    if not force and time.time() - settings.get("last_update", 0) < 12 * 3600:
        UPDATE.update(state="idle", version=ytdlp_version())
        return
    UPDATE.update(state="updating", message="Обновляю yt-dlp…")
    try:
        uv = "/opt/homebrew/bin/uv"
        cmd = ([uv, "pip", "install", "--python", PY, "-U", "yt-dlp[default,curl-cffi]"]
               if Path(uv).exists() else [YTDLP, "-U"])
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=600, env=ENV)
        ok = p.returncode == 0
        settings["last_update"] = time.time()
        write_json(SETTINGS_FILE, settings)
        UPDATE.update(state="idle" if ok else "error", version=ytdlp_version(),
                      message="yt-dlp обновлён" if ok else "Не удалось обновить")
    except Exception as exc:  # noqa: BLE001
        UPDATE.update(state="error", message=str(exc)[:200], version=ytdlp_version())


def start_updater(force: bool = False) -> None:
    if UPDATE.get("state") == "updating":
        return
    threading.Thread(target=_do_update, args=(force,), daemon=True, name="vd-update").start()


def busy() -> bool:
    return any(j.get("state") in ("starting", "downloading", "merging") for j in JOBS.values())


VIDEO_EXT = (".mp4", ".mov", ".mkv", ".webm", ".m4v", ".m4a", ".mp3", ".opus")


def history_items() -> list[dict]:
    items = HIST.all()
    for h in items:
        p = Path(h["path"]) if h.get("path") else None
        h["exists"] = bool(p) and p.exists()
        if p and not h["exists"]:  # renamed to another container (e.g. .mp4 -> .mov) — still the same file
            for ext in VIDEO_EXT:
                alt = p.with_suffix(ext)
                if alt.exists():
                    h["path"], h["exists"] = str(alt), True
                    break
    return items


# ---------------------------------------------------------------- routes
@bp.post("/api/info")
def api_info():
    url = (request.get_json(silent=True) or {}).get("url", "").strip()
    if not re.match(r"^https?://", url):
        if re.match(r"^[\w.-]+\.[a-z]{2,}/", url):
            url = "https://" + url
        else:
            return jsonify(ok=False, error="Вставь ссылку на видео"), 400
    try:
        info, auth = run_info(url)
    except RuntimeError as exc:
        return jsonify(ok=False, error=str(exc)), 200
    opts = build_options(info)
    sizes = {}
    for f in info.get("formats") or []:
        s = _size(f, info.get("duration"))
        if s:
            sizes[str(f.get("format_id"))] = s
    token = uuid.uuid4().hex[:12]
    thumb_file = _cache_thumb(_thumb_candidates(info))
    title = info.get("title") or info.get("description") or info.get("id") or "Видео"
    title = re.sub(r"\s+", " ", title).strip()
    INFOS[token] = {
        "url": info.get("webpage_url") or info.get("original_url") or url,
        "page": info.get("original_url") or url,
        "direct": bool(info.get("direct")),
        "title": title,
        "auth": auth,
        "options": {o["key"]: o for o in opts},
        "sizes": sizes,
        "thumb_file": thumb_file,
        "thumbs": cover_candidates(info),
        "site": info.get("extractor_key") or info.get("extractor"),
        "uploader": info.get("uploader") or info.get("channel"),
        "duration": info.get("duration"),
        "preview": preview_format(info),
        "storyboard": storyboard(info),
    }
    pv, sb = INFOS[token]["preview"], INFOS[token]["storyboard"]
    return jsonify(ok=True, token=token, title=title,
                   uploader=info.get("uploader") or info.get("channel"),
                   duration=info.get("duration"), site=info.get("extractor_key"),
                   thumb=f"/vd/thumb/{thumb_file}" if thumb_file else None,
                   preview=({"url": f"/vd/preview/{token}", "kind": pv["kind"], "height": pv.get("height"), "audio": pv.get("audio")}
                            if pv else None),
                   storyboard=({k: sb[k] for k in ("rows", "cols", "w", "h", "tile")} | {"frags": [f"/vd/sb/{token}/{i}" for i in range(len(sb["frags"]))]}
                               if sb else None),
                   options=[{k: o[k] for k in ("key", "label", "tag", "codec", "size", "kind")} for o in opts])


@bp.post("/api/task")
def api_task():
    """«скачай всё после 21 секунды» -> {start, end, understood, ambiguous} for the link already looked up (token)."""
    from . import vd_task
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()
    if not text:
        return jsonify(ok=False, error="Пустая задача"), 400
    dur, opts = data.get("duration"), data.get("options")
    if data.get("token") in INFOS:
        inf = INFOS[data["token"]]
        dur = inf.get("duration") or dur
        opts = [{k: o.get(k) for k in ("key", "label", "kind")} for o in (inf.get("options") or {}).values()]
    r = vd_task.plan(text, dur, opts)
    t = r.get("trim") or {}
    t.pop("tokens", None)
    for k in ("start", "end", "ambiguous", "notes", "understood", "source"):   # v31 shape kept at the top level
        if k in t:
            r[k] = t[k]
    return jsonify(r)


@bp.post("/api/split")
def api_split():
    """One input line -> {links, task, intent}: «ссылка ссылка из всех только аудио»."""
    from . import vd_task
    data = request.get_json(silent=True) or {}
    r = vd_task.split_input(data.get("text") or "")
    it = vd_task.intent(r["task"]) if r["task"] else {"quality": None, "all": False, "rest": "", "cover": False, "video": True}
    return jsonify(ok=True, links=r["links"], task=r["task"], quality=it["quality"],
                   quality_label=vd_task.quality_label(it["quality"]), all=it["all"], cover=it["cover"], video=it["video"])


def cover_candidates(info: dict) -> list[str]:
    """The video's cover, best first. YouTube: maxres → sd → hq as JPEG (yt-dlp often lists WebP first)."""
    urls = []
    if "youtube" in str(info.get("extractor_key") or info.get("extractor") or "").lower() and info.get("id"):
        vid = info["id"]
        urls = [f"https://i.ytimg.com/vi/{vid}/{n}.jpg" for n in ("maxresdefault", "sddefault", "hqdefault")]
    return list(dict.fromkeys(urls + _thumb_candidates(info)))


def save_cover(urls: list[str], title: str, dest: Path | None = None) -> Path:
    """Download the first real cover (YouTube answers a missing maxres with a ~1 KB grey stub) into the downloads folder."""
    dest = dest or DOWNLOAD_DIR
    for url in urls:
        try:
            r = requests.get(url, headers={"User-Agent": UA}, timeout=20)
        except Exception:  # noqa: BLE001
            continue
        ctype = r.headers.get("content-type", "")
        if not (r.ok and len(r.content) > 5000 and ("image" in ctype or not ctype)):
            continue
        data, ext = r.content, ".png" if "png" in ctype else ".webp" if "webp" in ctype or url.split("?")[0].endswith(".webp") else ".jpg"
        if ext == ".webp":                       # editors like JPEG better
            try:
                from io import BytesIO
                from PIL import Image
                b = BytesIO()
                Image.open(BytesIO(data)).convert("RGB").save(b, "JPEG", quality=95)
                data, ext = b.getvalue(), ".jpg"
            except Exception:  # noqa: BLE001
                pass
        base = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", title or "Обложка").strip()[:120] or "Обложка"
        dest.mkdir(parents=True, exist_ok=True)
        p = dest / f"{base} — обложка{ext}"
        n = 2
        while p.exists():
            p = dest / f"{base} — обложка {n}{ext}"
            n += 1
        p.write_bytes(data)
        log("[vd] cover saved", p, len(data), "bytes")
        return p
    raise RuntimeError("Не получилось скачать обложку")


@bp.post("/api/cover")
def api_cover():
    token = (request.get_json(silent=True) or {}).get("token")
    inf = INFOS.get(token)
    if not inf:
        return jsonify(ok=False, error="Сначала вставь ссылку заново"), 400
    try:
        p = save_cover(inf.get("thumbs") or [], inf.get("title") or "")
    except RuntimeError as e:
        return jsonify(ok=False, error=str(e))
    return jsonify(ok=True, path=str(p), name=p.name)


@bp.post("/api/download")
def api_download():
    data = request.get_json(silent=True) or {}
    token, key = data.get("token"), data.get("key")
    if token not in INFOS or key not in INFOS[token]["options"]:
        return jsonify(ok=False, error="Сначала вставь ссылку заново"), 400
    section = None
    if data.get("start") is not None or data.get("end") is not None:
        dur = INFOS[token].get("duration") or 0
        try:
            a = max(0.0, float(data.get("start") or 0))
            b = float(data["end"]) if data.get("end") is not None else float(dur)
        except (TypeError, ValueError):
            return jsonify(ok=False, error="Неверные таймкоды"), 400
        if dur:
            b = min(b, float(dur))
        if b - a < 0.2:
            return jsonify(ok=False, error="Кусок слишком короткий"), 400
        if not (a <= 0.01 and dur and b >= dur - 0.05):          # the whole video -> a normal download
            section = {"start": round(a, 3), "end": round(b, 3), "accurate": data.get("accurate", True) is not False}
    job_id = uuid.uuid4().hex[:12]
    JOBS[job_id] = {"token": token, "option": INFOS[token]["options"][key], "state": "starting", "section": section,
                    "percent": 0.0, "speed": None, "eta": None, "path": None, "error": None, "created": time.time()}
    threading.Thread(target=_download, args=(job_id,), daemon=True).start()
    return jsonify(ok=True, job=job_id)


@bp.get("/api/job/<job_id>")
def api_job(job_id):
    job = JOBS.get(job_id)
    if not job:
        return jsonify(ok=False), 404
    return jsonify(ok=True, **{k: job.get(k) for k in ("state", "percent", "speed", "eta", "path", "error", "size")})


@bp.post("/api/cancel/<job_id>")
def api_cancel(job_id):
    job = JOBS.get(job_id)
    if job and job.get("pid"):
        job["state"] = "cancelled"
        try:
            os.kill(job["pid"], 15)
        except Exception:
            pass
    return jsonify(ok=True)


@bp.post("/api/reveal")
def api_reveal():
    path = (request.get_json(silent=True) or {}).get("path")
    reveal(path, DOWNLOAD_DIR)
    return jsonify(ok=True)


@bp.post("/api/open-folder")
def api_open_folder():
    open_path(str(DOWNLOAD_DIR))
    return jsonify(ok=True)


@bp.get("/api/update")
def api_update_state():
    if UPDATE.get("version") is None and UPDATE.get("state") != "updating":
        UPDATE["version"] = ytdlp_version()
    fresh = SAFARI_COPY.exists() and SAFARI_COPY.stat().st_size > 0 and cookie_sync_state() != "denied"
    return jsonify(**UPDATE, cookies=COOKIES_FILE.exists(), safari=fresh)


@bp.post("/api/update")
def api_update_run():
    start_updater(force=True)
    return jsonify(ok=True)


@bp.post("/api/fda")
def api_fda():
    subprocess.Popen(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"])
    return jsonify(ok=True)


@bp.post("/api/cookies")
def api_cookies():
    path = (request.get_json(silent=True) or {}).get("path")
    if not path:
        COOKIES_FILE.unlink(missing_ok=True)
        return jsonify(ok=True, cookies=False)
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except Exception:
        return jsonify(ok=False, error="Не смог прочитать файл")
    if "\t" not in text:
        return jsonify(ok=False, error="Это не cookies.txt (нужен формат Netscape)")
    COOKIES_FILE.write_text(text, encoding="utf-8")
    os.chmod(COOKIES_FILE, 0o600)
    return jsonify(ok=True, cookies=True)


@bp.get("/thumb/<name>")
def thumb(name):
    if not re.fullmatch(r"[0-9a-f]{20}\.jpg", name):
        abort(404)
    for d in (CACHE, THUMBS):
        if (d / name).exists():
            return send_file(d / name, mimetype="image/jpeg", max_age=86400)
    abort(404)


@bp.get("/preview/<token>")
def preview(token):
    """The trim player's low-res stream, proxied with Range so seeking works (and site headers / referer are kept)."""
    pv = (INFOS.get(token) or {}).get("preview")
    if not pv:
        abort(404)
    if pv["kind"] == "hls":                      # WebKit plays HLS itself; manifests reference absolute segment URLs
        return Response(status=302, headers={"Location": pv["url"]})
    hdr = {k: v for k, v in (pv.get("headers") or {}).items() if k.lower() not in ("accept-encoding",)}
    hdr.setdefault("User-Agent", UA)
    if request.headers.get("Range"):
        hdr["Range"] = request.headers["Range"]
    try:
        r = requests.get(pv["url"], headers=hdr, stream=True, timeout=20)
    except Exception as e:  # noqa: BLE001
        log("[vd preview]", e)
        abort(502)
    keep = {k: r.headers[k] for k in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "Last-Modified")
            if k in r.headers}
    keep.setdefault("Accept-Ranges", "bytes")
    if keep.get("Content-Type", "").startswith(("application/octet", "text/plain")) or "Content-Type" not in keep:
        keep["Content-Type"] = "video/mp4"

    def gen():
        try:
            for chunk in r.iter_content(256 * 1024):
                if chunk:
                    yield chunk
        finally:
            r.close()
    return Response(stream_with_context(gen()), status=r.status_code, headers=keep, direct_passthrough=True)


@bp.get("/sb/<token>/<int:i>")
def sb_image(token, i):
    sb = (INFOS.get(token) or {}).get("storyboard")
    if not sb or not (0 <= i < len(sb["frags"])):
        abort(404)
    url = sb["frags"][i]
    path = CACHE / ("sb_" + hashlib.sha1(url.encode()).hexdigest()[:20] + ".jpg")
    if not path.exists():
        try:
            r = requests.get(url, headers={"User-Agent": UA, **(sb.get("headers") or {})}, timeout=15)
            if not r.ok:
                abort(404)
            path.write_bytes(r.content)
        except requests.RequestException:
            abort(502)
    return send_file(path, mimetype="image/jpeg", max_age=86400)


@bp.get("/hthumb/<name>")
def hthumb(name):
    if not re.fullmatch(r"[0-9a-f]{20}\.jpg", name) or not (THUMBS / name).exists():
        abort(404)
    return send_file(THUMBS / name, mimetype="image/jpeg", max_age=86400)
