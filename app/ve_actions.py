"""VE «Задача» (HIV-7 v28): the library of reliable built-in actions + discovery of the programs installed on this Mac.

Every action takes the current file set and returns new files written ONLY into its own step folder; sources are never
touched (outputs get unique names, an output can never be one of the inputs). Long work reports progress through
ctx.p(fraction, message) and stops on ctx.cancelled().

Actions that produce media (cut, convert…) replace the «current files» for the next step; reports (XML, SRT, TXT, JPG
frames) are collected as results and the media set passes through unchanged.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

from .common import SYS_PATH, exe, venv_py
from .ve_os import IS_WIN, UTF8, group_kw, hw_args, open_cmd, pick_hw_encoder, program_files, quiet_kw, signal_tree

VIDEO_EXT = {".mp4", ".mov", ".mxf", ".mts", ".m2ts", ".mkv", ".avi", ".m4v", ".mpg", ".mpeg", ".webm", ".3gp", ".braw", ".r3d"}
AUDIO_EXT = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".aif", ".aiff", ".caf", ".ogg", ".opus", ".wma", ".bwf"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".heic", ".webp", ".dng", ".cr2", ".cr3", ".arw", ".nef", ".raf", ".bmp"}
OUT_PREFIX = "VG "          # our task folders next to the sources ("VG <задача> <дата>") are never scanned as inputs
OPEN_DRY = False            # tests: do not really launch GUI apps
TRANSCRIBER = None          # tests: callable(ctx, path) -> {"srt": text, "txt": text}


class Cancelled(Exception):
    pass


class StepError(Exception):
    pass


def _app(*names: str) -> Path | None:
    if IS_WIN:
        return None
    for base in (Path("/Applications"), Path.home() / "Applications"):
        for n in names:
            if (base / n).exists():
                return base / n
    return None


def _win_exe(*rels: str) -> Path | None:
    """Windows: the first <Program Files>/<rel> that exists; a '*' in rel picks the newest match (versioned folders)."""
    if not IS_WIN:
        return None
    for root in program_files():
        for rel in rels:
            try:
                hits = sorted(root.glob(rel), reverse=True) if "*" in rel else ([root / rel] if (root / rel).exists() else [])
            except OSError:
                hits = []
            for h in hits:
                if h.is_file():
                    return h
    return None


def _apps_glob(prefix: str) -> Path | None:
    if IS_WIN:
        return None
    for base in (Path("/Applications"), Path.home() / "Applications"):
        try:
            hits = sorted((p for p in base.iterdir() if p.name.startswith(prefix)), reverse=True)
        except OSError:
            continue
        for h in hits:
            if h.suffix == ".app":
                return h
            inner = h / f"{h.name}.app"            # Adobe: /Applications/Adobe Premiere Pro 2026/Adobe Premiere Pro 2026.app
            if inner.exists():
                return inner
    return None


_prog_cache: dict = {}


def programs(force: bool = False) -> dict:
    """What is installed and how VE drives it: kind = cli (runs headless) | gui (opens the files for you) | builtin."""
    if _prog_cache and not force and time.time() - _prog_cache["t"] < 60:
        return _prog_cache["v"]
    w = lambda n: shutil.which(exe(n), path=SYS_PATH)  # noqa: E731
    out: dict[str, dict] = {}

    def add(key, label, path, kind, use, app=None):
        out[key] = {"label": label, "found": bool(path) and Path(str(path)).exists(), "path": str(path) if path else None,
                    "app": str(app) if app else None, "kind": kind, "use": use}
    add("ffmpeg", "ffmpeg", w("ffmpeg"), "cli", "резка, конвертация, сжатие, звук, склейка, паузы, кадры")
    try:
        from .vd import YTDLP
    except Exception:  # noqa: BLE001
        YTDLP = ""
    add("yt-dlp", "yt-dlp", YTDLP if YTDLP and os.path.exists(YTDLP) else w("yt-dlp"), "cli", "скачивание по ссылке")
    use_tv = "апскейл / шумодав (ffmpeg из Topaz с фильтром tvai_up)"
    use_tp = "фото: откроет файлы в программе (командная строка Topaz Photo — только Enterprise)"
    use_se = "откроет файлы в программе (CLI у неё нет; то же VE делает через ffmpeg)"
    use_pe = "откроет файлы в программе; синхронизацию VE делает сам по звуку"
    use_bl = "рендер .blend без интерфейса (Blender -b)"
    adobe = (("premiere", "Premiere Pro", "Adobe Premiere Pro", "Adobe Premiere Pro.exe"),
             ("after_effects", "After Effects", "Adobe After Effects", "Support Files/AfterFX.exe"),
             ("media_encoder", "Media Encoder", "Adobe Media Encoder", "Adobe Media Encoder.exe"))
    if IS_WIN:      # Program Files; anything not found is simply marked unavailable
        tvf = _win_exe("Topaz Labs LLC/Topaz Video/ffmpeg.exe", "Topaz Labs LLC/Topaz Video AI/ffmpeg.exe")
        add("topaz_video", "Topaz Video", tvf, "cli", use_tv, tvf.parent if tvf else None)
        tp = _win_exe("Topaz Labs LLC/Topaz Photo/Topaz Photo.exe", "Topaz Labs LLC/Topaz Photo AI/Topaz Photo AI.exe")
        add("topaz_photo", "Topaz Photo", tp, "gui", use_tp, tp)
        se = _win_exe("Shutter Encoder/Shutter Encoder.exe")
        add("shutter_encoder", "Shutter Encoder", se, "gui", use_se, se)
        pe = _win_exe("Red Giant/PluralEyes*/PluralEyes*.exe", "Maxon/PluralEyes*/PluralEyes*.exe", "PluralEyes*/PluralEyes*.exe")
        add("pluraleyes", "PluralEyes", pe, "gui", use_pe, pe)
        for key, label, prefix, rel in adobe:
            a = _win_exe(f"Adobe/{prefix} */{rel}", f"Adobe/{prefix}/{rel}")
            add(key, label, a, "gui", "VE пишет XML (FCP7) и может открыть его в Premiere" if key == "premiere" else "откроет файлы в программе", a)
        bl = _win_exe("Blender Foundation/Blender*/blender.exe") or w("blender")
        add("blender", "Blender", bl, "cli", use_bl, bl)
    else:
        tv = _app("Topaz Video.app", "Topaz Video AI.app")
        add("topaz_video", "Topaz Video", tv / "Contents/MacOS/ffmpeg" if tv else None, "cli", use_tv, tv)
        tp = _app("Topaz Photo.app", "Topaz Photo AI.app")
        add("topaz_photo", "Topaz Photo", tp, "gui", use_tp, tp)
        se = _app("Shutter Encoder.app")
        add("shutter_encoder", "Shutter Encoder", se, "gui", use_se, se)
        pe = _app("PluralEyes 4.app", "PluralEyes.app")
        add("pluraleyes", "PluralEyes", pe, "gui", use_pe, pe)
        for key, label, prefix, _rel in adobe:
            a = _apps_glob(prefix)
            add(key, label, a, "gui", "VE пишет XML (FCP7) и может открыть его в Premiere" if key == "premiere" else "откроет файлы в программе", a)
        bl = _app("Blender.app")
        add("blender", "Blender", (bl / "Contents/MacOS/Blender") if bl else w("blender"), "cli", use_bl, bl)
    add("gigaam", "GigaAM", venv_py(Path.home() / "GigaAM/.venv"), "builtin", "транскрибация (воркер VG)")
    add("ve_sync", "Синхронизация VG", Path(__file__).resolve().parent / "ve_sync.py", "builtin",
        "синхронизация камер и звука по звуковой волне + XML мультикам")
    _prog_cache.update(t=time.time(), v=out)
    return out


def ffmpeg() -> str:
    return programs()["ffmpeg"]["path"] or "ffmpeg"


def ffprobe() -> str:
    return shutil.which(exe("ffprobe"), path=SYS_PATH) or "ffprobe"


_enc_cache: dict = {}


def encoders(ff: str | None = None) -> set[str]:
    ff = ff or ffmpeg()
    if ff not in _enc_cache:
        try:
            txt = subprocess.run([ff, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=20,
                                 **UTF8, **quiet_kw()).stdout
            _enc_cache[ff] = {ln.split()[1] for ln in txt.splitlines() if re.match(r"^\s*[VAS][\w.]{5}\s+\S+", ln)}
        except Exception:  # noqa: BLE001
            _enc_cache[ff] = set()
    return _enc_cache[ff]


# ------------------------------------------------------------------------------------------------ media helpers
def kind_of(p: Path) -> str:
    e = p.suffix.lower()
    if e in VIDEO_EXT:
        return "video"
    if e in AUDIO_EXT:
        return "audio"
    if e in IMAGE_EXT:
        return "image"
    return "blend" if e == ".blend" else "other"


def natural_key(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def _made_f() -> Path:
    from .common import SUP
    return SUP / "ve_made.json"


def mark_made(out: Path, src: Path) -> None:
    """Results lie next to their sources since 2026-12-25: remember them, so the next task on that FOLDER takes the
    sources only (a file the user picks by hand is always taken)."""
    from .common import read_json, write_json
    d = read_json(_made_f(), {})
    d = {k: v for k, v in list(d.items())[-3000:]}
    d[str(out)] = str(src)
    write_json(_made_f(), d)


def expand_inputs(paths: list, depth: int = 3) -> list[Path]:
    """Files and folders -> media/image/blend files in natural order; skips hidden files and VE's own task folders."""
    from .common import read_json
    out: list[Path] = []
    made = read_json(_made_f(), {})

    def walk(d: Path, lvl: int):
        try:
            items = sorted(d.iterdir(), key=lambda x: natural_key(x.name))
        except OSError:
            return
        for x in items:
            if x.name.startswith(".") or x.name.startswith(OUT_PREFIX):
                continue
            if x.is_dir():
                if lvl < depth and not x.name.endswith((".app", ".prproj", ".fcpbundle", ".photoslibrary")):
                    walk(x, lvl + 1)
            elif kind_of(x) != "other" and not (str(x) in made and Path(made[str(x)]).exists()):
                out.append(x)
    for raw in paths:
        p = Path(os.path.expanduser(str(raw)))
        if p.is_dir():
            walk(p, 1)
        elif p.is_file():
            out.append(p)
    seen, res = set(), []
    for p in out:
        if str(p) not in seen:
            seen.add(str(p))
            res.append(p)
    return res


def probe(p: Path) -> dict:
    try:
        r = subprocess.run([ffprobe(), "-v", "error", "-show_entries",
                            "format=duration:stream=codec_type,codec_name,width,height,r_frame_rate,sample_rate,channels",
                            "-of", "json", str(p)], capture_output=True, text=True, timeout=60, **UTF8, **quiet_kw())
        d = json.loads(r.stdout or "{}")
    except Exception:  # noqa: BLE001
        d = {}
    st = d.get("streams") or []
    v = next((s for s in st if s.get("codec_type") == "video" and s.get("codec_name") not in ("mjpeg", "png")), None)
    a = next((s for s in st if s.get("codec_type") == "audio"), None)
    fps = 0.0
    if v and "/" in str(v.get("r_frame_rate") or ""):
        n, dd = v["r_frame_rate"].split("/")
        fps = float(n) / float(dd) if float(dd) else 0.0
    try:
        dur = float((d.get("format") or {}).get("duration") or 0)
    except ValueError:
        dur = 0.0
    v, a = v or {}, a or {}
    return {"duration": dur, "video": bool(v), "audio": bool(a), "width": v.get("width"), "height": v.get("height"),
            "fps": round(fps, 3), "vcodec": v.get("codec_name"), "acodec": a.get("codec_name"),
            "channels": a.get("channels"), "sample_rate": int(a.get("sample_rate") or 0)}


def unique(p: Path) -> Path:
    if not p.exists():
        return p
    for i in range(2, 10000):
        q = p.with_name(f"{p.stem} ({i}){p.suffix}")
        if not q.exists():
            return q
    raise StepError("не нашёл свободное имя файла")


def hide(p: Path) -> None:
    """A dot hides the folder on a Mac; Windows needs the attribute."""
    if IS_WIN:
        try:
            import ctypes
            ctypes.windll.kernel32.SetFileAttributesW(str(p), 2)
        except Exception:  # noqa: BLE001
            pass


def tc(sec: float) -> str:
    sec = max(0.0, float(sec))
    h, m, s = int(sec // 3600), int(sec % 3600 // 60), sec % 60
    return f"{h}:{m:02d}:{s:05.2f}" if h else f"{m}:{s:05.2f}"


def tc_name(sec: float) -> str:
    sec = int(round(sec))
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}.{m:02d}.{s:02d}" if h else f"{m:02d}.{s:02d}"


def to_seconds(v) -> float | None:
    """12.5 | '75' | '1:15' | '01:02:03.5' | '1м 15с' | '2 мин' -> seconds."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().lower().replace(",", ".")
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return float(s)
    m = re.fullmatch(r"(?:(\d+)\s*ч\w*)?\s*(?:(\d+)\s*м\w*)?\s*(?:(\d+(?:\.\d+)?)\s*с\w*)?", s)
    if m and any(m.groups()):
        h, mi, se = m.groups()
        return int(h or 0) * 3600 + int(mi or 0) * 60 + float(se or 0)
    try:
        nums = [float(x) for x in s.split(":")]
    except ValueError:
        return None
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    if len(nums) == 3:
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    return None


def safe_name(s: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\n\r\t]+', " ", str(s)).strip().strip(".")
    return re.sub(r"\s+", " ", s)[:180] or "file"


# ------------------------------------------------------------------------------------------------ step context
@dataclass
class Ctx:
    outdir: Path
    progress: object = None                       # callable(frac 0..1, msg)
    cancelled: object = None                      # callable -> bool
    log: object = None                            # callable(str)
    sources: list = field(default_factory=list)   # original inputs: never written
    procs: list = field(default_factory=list)     # running subprocesses (cancel kills them)
    manual: list = field(default_factory=list)    # notes for steps that hand over to a GUI program
    guard_ctx: object = None                      # qwenchat.guard.Ctx for free-form shell steps
    allow_ask: bool = False                       # the user confirmed the «ask» shell steps in the plan
    reports: list = field(default_factory=list)   # transcripts so far (earlier steps + .srt/.txt the user gave)
    engine: str | None = None                     # the task's LLM for chapters / summary (ve_text.engines() id)
    items: list = field(default_factory=list)     # per-file rows for the card: {"n": name, "pct": 0..100}

    def p(self, frac: float, msg: str = "") -> None:
        if callable(self.progress):
            self.progress(max(0.0, min(1.0, frac)), msg)

    def check(self) -> None:
        if callable(self.cancelled) and self.cancelled():
            raise Cancelled()

    def say(self, s: str) -> None:
        if callable(self.log):
            self.log(s)

    def sub(self, outdir: Path | None = None, progress=None) -> "Ctx":
        return Ctx(outdir or self.outdir, progress or self.progress, self.cancelled, self.log, self.sources, self.procs,
                   self.manual, self.guard_ctx, self.allow_ask, self.reports, self.engine)

    def out(self, name: str) -> Path:
        self.outdir.mkdir(parents=True, exist_ok=True)
        p = unique(self.outdir / safe_name(name))
        if str(p.resolve()) in {str(Path(s).resolve()) for s in self.sources}:
            raise StepError("файл результата совпал с исходником — отказ")
        return p


def _q(s: str) -> str:
    """Quote for the shell the «Своя команда» step runs in: bash on the Mac, PowerShell on Windows."""
    if IS_WIN:
        return s if re.fullmatch(r"[\w@%+=:,./\\-]+", s) else "'" + s.replace("'", "''") + "'"
    return s if re.fullmatch(r"[\w@%+=:,./-]+", s) else "'" + s.replace("'", "'\\''") + "'"


def _stop(p: subprocess.Popen) -> None:
    """Stop a step's tool with its whole process group (Windows: taskkill /T /F)."""
    for action in ("term", "kill"):
        signal_tree(p, action)
        try:
            p.wait(timeout=5)
            return
        except Exception:  # noqa: BLE001
            continue


def run_proc(ctx: Ctx, cmd: list[str], total: float = 0.0, label: str = "", base: float = 0.0, span: float = 1.0,
             env: dict | None = None, cwd: str | None = None, parse=None) -> str:
    """Run a command in its own process group; ffmpeg progress (-progress pipe:1) -> ctx.p(). Returns the output tail.
    parse(line) -> fraction|None lets other tools (yt-dlp, ve_sync) report progress too."""
    ctx.check()
    is_ff = Path(cmd[0]).name.lower() in ("ffmpeg", "ffmpeg.exe")
    if is_ff:
        cmd = [cmd[0], "-hide_banner", "-nostdin", "-loglevel", "error", "-progress", "pipe:1", "-nostats"] + cmd[1:]
    e = dict(os.environ, PATH=SYS_PATH + os.pathsep + os.environ.get("PATH", ""), PYTHONIOENCODING="utf-8")
    e.update(env or {})
    ctx.say("$ " + " ".join(_q(c) for c in cmd))
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, env=e, cwd=cwd,
                         **UTF8, **group_kw())
    ctx.procs.append(p)
    tail: list[str] = []
    try:
        for line in p.stdout:  # type: ignore[union-attr]
            line = line.rstrip("\n")
            if callable(ctx.cancelled) and ctx.cancelled():
                _stop(p)
                raise Cancelled()
            if is_ff and line.startswith("out_time_us=") and total > 0:
                try:
                    ctx.p(base + span * min(1.0, int(line.split("=", 1)[1]) / 1e6 / total), label)
                except ValueError:
                    pass
                continue
            if is_ff and re.match(r"^(frame|fps|stream_\d+_\d+_q|bitrate|total_size|out_time\w*|dup_frames|drop_frames|speed|progress)=", line):
                continue
            if parse:
                f = parse(line)
                if isinstance(f, tuple):
                    ctx.p(base + span * f[0], f[1] or label)
                    continue
                if f is not None:
                    ctx.p(base + span * f, label)
                    continue
            tail = (tail + [line])[-60:]
        p.wait()
    finally:
        if p in ctx.procs:
            ctx.procs.remove(p)
    if callable(ctx.cancelled) and ctx.cancelled():
        raise Cancelled()
    if p.returncode != 0:
        lines = [x.strip() for x in tail if x.strip()]
        key = [x for x in lines if re.search(r"error|invalid|no such|not found|denied|failed|unable|cannot", x, re.I)]
        msg = "\n".join((key or lines)[-3:])[-600:]
        raise StepError(f"{Path(cmd[0]).name}: {msg or 'код ' + str(p.returncode)}")
    return "\n".join(tail)


def vcodec_args(codec: str = "h264", quality: str = "high", ff: str | None = None, bitrate: int | None = None) -> list[str]:
    """Hardware when this ffmpeg / GPU can (ve_os.pick_hw_encoder: VideoToolbox on the Mac; NVENC / AMF / QSV on Windows,
    each verified by a test encode), x264/x265/prores_ks otherwise. quality: high|medium|low."""
    ff = ff or ffmpeg()
    enc = encoders(ff)
    q_vt, q_crf = {"high": (70, 16), "medium": (58, 21), "low": (45, 27)}.get(quality, (70, 16))
    if codec.startswith("prores"):
        prof = {"prores_proxy": "0", "prores_lt": "1", "prores_hq": "3"}.get(codec, "2")
        if "prores_videotoolbox" in enc:
            return ["-c:v", "prores_videotoolbox", "-profile:v", prof]
        return ["-c:v", "prores_ks", "-profile:v", prof, "-pix_fmt", "yuv422p10le"]
    rate = ["-b:v", str(bitrate)] if bitrate else None
    if codec in ("hevc", "h265"):
        hw = pick_hw_encoder("hevc", ff, enc)
        if hw == "videotoolbox":
            return ["-c:v", "hevc_videotoolbox", "-tag:v", "hvc1"] + (rate or ["-q:v", str(q_vt)])
        if hw:
            return hw_args(hw, "hevc", q_crf + 4, bitrate)
        return ["-c:v", "libx265", "-tag:v", "hvc1", "-preset", "fast"] + (rate or ["-crf", str(q_crf + 4)])
    if codec == "vp9":
        return ["-c:v", "libvpx-vp9", "-row-mt", "1"] + (rate or ["-b:v", "0", "-crf", str(q_crf + 12)])
    hw = pick_hw_encoder("h264", ff, enc)
    if hw == "videotoolbox":
        return ["-c:v", "h264_videotoolbox", "-pix_fmt", "yuv420p"] + (rate or ["-q:v", str(q_vt)])
    if hw:
        return hw_args(hw, "h264", q_crf, bitrate)
    return ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p"] + (rate or ["-crf", str(q_crf)])


def _need(files: list[Path], what: str = "видео или аудио", kinds=("video", "audio")) -> list[Path]:
    m = [f for f in files if kind_of(f) in kinds]
    if not m:
        raise StepError(f"нет подходящих файлов ({what}) для этого шага")
    return m


def _faststart(out: Path) -> list[str]:
    return ["-movflags", "+faststart"] if out.suffix.lower() in (".mp4", ".mov", ".m4v") else []


# ------------------------------------------------------------------------------------------------ cut / split
def cut_one(ctx: Ctx, src: Path, a: float, b: float, accurate: bool = True, base: float = 0.0, span: float = 1.0,
            name: str | None = None) -> Path:
    info = probe(src)
    if info["duration"]:
        b = min(b, info["duration"])
    if b - a <= 0.05:
        raise StepError(f"пустой отрезок {tc(a)}–{tc(b)} в {src.name}")
    suf = src.suffix if src.suffix.lower() not in (".mts", ".m2ts", ".avi", ".mpg", ".mpeg") or not accurate else ".mp4"
    out = ctx.out(name or f"{src.stem} [{tc_name(a)}-{tc_name(b)}]{suf}")
    if not accurate:
        cmd = [ffmpeg(), "-ss", f"{a:.3f}", "-to", f"{b:.3f}", "-i", str(src), "-map", "0", "-c", "copy",
               "-avoid_negative_ts", "make_zero", str(out)]
    else:
        if info["video"] and out.suffix.lower() not in (".mp4", ".mov", ".m4v", ".mkv"):
            out = out.with_suffix(".mp4")
        cmd = [ffmpeg(), "-ss", f"{a:.3f}", "-i", str(src), "-t", f"{b - a:.3f}", "-map", "0:v:0?", "-map", "0:a?"]
        if info["video"]:
            cmd += vcodec_args("prores" if (info["vcodec"] or "").startswith("prores") and out.suffix.lower() == ".mov" else "h264")
        if info["audio"]:
            if out.suffix.lower() in (".wav", ".aif", ".aiff") or (out.suffix.lower() == ".mov" and (info["vcodec"] or "").startswith("prores")):
                cmd += ["-c:a", "pcm_s16le"]
            elif out.suffix.lower() in (".mp3",):
                cmd += ["-c:a", "libmp3lame", "-q:a", "2"]
            elif out.suffix.lower() in (".flac",):
                cmd += ["-c:a", "flac"]
            else:
                cmd += ["-c:a", "aac", "-b:a", "256k"]
        cmd += _faststart(out) + [str(out)]
    run_proc(ctx, cmd, b - a, f"Режу {src.name} {tc(a)}–{tc(b)}", base, span)
    return out


def parse_ranges(p: dict) -> list[tuple[float, float]]:
    out = []
    for r in p.get("ranges") or []:
        if isinstance(r, dict):
            a, b = to_seconds(r.get("start")), to_seconds(r.get("end"))
        elif isinstance(r, (list, tuple)) and r:
            a, b = to_seconds(r[0]), (to_seconds(r[1]) if len(r) > 1 else None)
        else:
            m = re.match(r"\s*([\d:.,]+)\s*[-–—]\s*([\d:.,]+)\s*$", str(r))
            a, b = (to_seconds(m.group(1)), to_seconds(m.group(2))) if m else (None, None)
        if a is not None:
            out.append((a, b if b is not None else 10.0 ** 7))
    return out


def a_cut(ctx: Ctx, files: list[Path], p: dict) -> list[Path]:
    rs = parse_ranges(p)
    if not rs:
        raise StepError("не заданы отрезки (начало и конец)")
    srcs = _need(files)
    res, n, i = [], len(srcs) * len(rs), 0
    for s in srcs:
        parts = []
        for a, b in rs:
            parts.append(cut_one(ctx, s, a, b, bool(p.get("accurate", True)), i / n, 1 / n))
            i += 1
        if p.get("join") and len(parts) > 1:
            res.append(concat_files(ctx, parts, f"{s.stem} (склейка отрезков){parts[0].suffix}"))
            for x in parts:
                x.unlink(missing_ok=True)            # our own intermediate parts inside the step folder
        else:
            res += parts
    return res


def a_split_parts(ctx: Ctx, files: list[Path], p: dict) -> list[Path]:
    srcs = _need(files)
    res = []
    for k, s in enumerate(srcs):
        dur = probe(s)["duration"]
        if not dur:
            raise StepError(f"не знаю длительность {s.name}")
        every = to_seconds(p.get("every"))
        if every:
            edges = [x * every for x in range(int(math.ceil(dur / every)))] + [dur]
        else:
            n = max(1, min(500, int(float(p.get("n") or 2))))
            edges = [dur * x / n for x in range(n)] + [dur]
        rs = [(edges[x], edges[x + 1]) for x in range(len(edges) - 1) if edges[x + 1] - edges[x] > 0.2]
        for x, (a, b) in enumerate(rs):
            res.append(cut_one(ctx, s, a, b, bool(p.get("accurate", True)), (k + x / len(rs)) / len(srcs), 1 / len(srcs) / len(rs),
                               name=f"{s.stem} часть {x + 1:02d} из {len(rs)}{s.suffix}"))
    return res


def detect_silence(ctx: Ctx, src: Path, noise_db: float = -35, min_silence: float = 0.7) -> tuple[list[tuple[float, float]], float]:
    dur = probe(src)["duration"]
    ctx.check()
    r = subprocess.run([ffmpeg(), "-hide_banner", "-nostdin", "-i", str(src), "-map", "0:a:0", "-af",
                        f"silencedetect=noise={noise_db}dB:d={min_silence}", "-f", "null", "-"],
                       capture_output=True, text=True, timeout=7200, env=dict(os.environ, PATH=SYS_PATH), **UTF8, **quiet_kw())
    if r.returncode != 0 and ("matches no streams" in r.stderr or "Stream map" in r.stderr):
        raise StepError(f"в {src.name} нет звука — паузы искать не по чему")
    sil, start = [], None
    for ln in r.stderr.splitlines():
        m = re.search(r"silence_start: (-?[\d.]+)", ln)
        if m:
            start = max(0.0, float(m.group(1)))
        m = re.search(r"silence_end: ([\d.]+)", ln)
        if m and start is not None:
            sil.append((start, float(m.group(1))))
            start = None
    if start is not None:
        sil.append((start, dur))
    return sil, dur


def speech_segments(sil: list[tuple[float, float]], dur: float, pad: float = 0.15, min_len: float = 1.0) -> list[tuple[float, float]]:
    segs, cur = [], 0.0
    for a, b in sil:
        if a - cur > 0:
            segs.append((max(0.0, cur - pad), min(dur, a + pad)))
        cur = b
    if dur - cur > 0.05:
        segs.append((max(0.0, cur - pad), dur))
    merged: list[list[float]] = []
    for a, b in segs:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged if b - a >= min_len]


def a_split_silence(ctx: Ctx, files: list[Path], p: dict) -> list[Path]:
    srcs = _need(files)
    res = []
    for k, s in enumerate(srcs):
        ctx.p(k / len(srcs), f"Ищу паузы в {s.name}…")
        sil, dur = detect_silence(ctx, s, float(p.get("noise_db", -35)), float(p.get("min_silence", 0.8)))
        segs = speech_segments(sil, dur, float(p.get("pad", 0.15)), float(p.get("min_len", 2.0)))
        if not segs:
            raise StepError(f"в {s.name} не нашлось звука выше порога")
        for x, (a, b) in enumerate(segs):
            res.append(cut_one(ctx, s, a, b, True, (k + x / len(segs)) / len(srcs), 1 / len(srcs) / len(segs),
                               name=f"{s.stem} фрагмент {x + 1:03d} [{tc_name(a)}]{s.suffix}"))
    return res


def a_remove_silence(ctx: Ctx, files: list[Path], p: dict) -> list[Path]:
    srcs = _need(files)
    res = []
    for k, s in enumerate(srcs):
        ctx.p(k / len(srcs), f"Ищу паузы в {s.name}…")
        sil, dur = detect_silence(ctx, s, float(p.get("noise_db", -35)), float(p.get("min_silence", 0.6)))
        segs = speech_segments(sil, dur, float(p.get("pad", 0.12)), 0.25)
        if not segs:
            raise StepError(f"в {s.name} не нашлось звука выше порога")
        tmp = ctx.outdir / f".parts_{k}"
        sub = ctx.sub(tmp)
        isv = probe(s)["video"]
        parts = [cut_one(sub, s, a, b, True, (k + 0.9 * x / len(segs)) / len(srcs), 0.9 / len(srcs) / len(segs),
                         name=f"p{x:05d}{'.mp4' if isv else s.suffix}") for x, (a, b) in enumerate(segs)]
        out = concat_files(ctx, parts, f"{s.stem} (без пауз){parts[0].suffix}")
        shutil.rmtree(tmp, ignore_errors=True)        # only our own intermediate parts
        kept = sum(b - a for a, b in segs)
        ctx.say(f"{s.name}: убрал {tc(max(0.0, dur - kept))} пауз, осталось {tc(kept)}")
        res.append(out)
    return res


def concat_files(ctx: Ctx, parts: list[Path], name: str, reencode: bool | None = None) -> Path:
    out = ctx.out(name)
    infos = [probe(x) for x in parts]
    same = len({(i["vcodec"], i["width"], i["height"], round(i["fps"] or 0), i["acodec"], i["channels"]) for i in infos}) == 1
    total = sum(i["duration"] for i in infos)
    if same and not reencode:
        lst = ctx.outdir / f".concat_{os.getpid()}_{int(time.time() * 1000)}.txt"
        lst.write_text("".join("file '" + x.as_posix().replace("'", "'\\''") + "'\n" for x in parts), encoding="utf-8")
        try:
            run_proc(ctx, [ffmpeg(), "-f", "concat", "-safe", "0", "-i", str(lst), "-map", "0", "-c", "copy"] + _faststart(out) + [str(out)],
                     total, "Склеиваю…")
        finally:
            lst.unlink(missing_ok=True)
        return out
    v = any(i["video"] for i in infos)
    w = max((i["width"] or 0) for i in infos) or 1920
    h = max((i["height"] or 0) for i in infos) or 1080
    fps = max((i["fps"] or 0) for i in infos) or 25
    cmd, fl = [ffmpeg()], []
    for x in parts:
        cmd += ["-i", str(x)]
    for k, i in enumerate(infos):
        if v:
            if i["video"]:
                fl.append(f"[{k}:v:0]scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,"
                          f"setsar=1,fps={fps:g},format=yuv420p[v{k}]")
            else:
                fl.append(f"color=c=black:s={w}x{h}:r={fps:g}:d={i['duration']:.3f},format=yuv420p[v{k}]")
        fl.append(f"[{k}:a:0]aresample=48000,aformat=channel_layouts=stereo[a{k}]" if i["audio"] else
                  f"anullsrc=r=48000:cl=stereo,atrim=0:{i['duration']:.3f}[a{k}]")
    ins = "".join((f"[v{k}]" if v else "") + f"[a{k}]" for k in range(len(parts)))
    fl.append(f"{ins}concat=n={len(parts)}:v={1 if v else 0}:a=1" + ("[v][a]" if v else "[a]"))
    if v and out.suffix.lower() not in (".mp4", ".mov", ".mkv"):
        out = out.with_suffix(".mp4")
    cmd += ["-filter_complex", ";".join(fl)] + (["-map", "[v]"] + vcodec_args("h264") if v else []) + ["-map", "[a]"]
    cmd += (["-c:a", "aac", "-b:a", "256k"] if v or out.suffix.lower() in (".m4a", ".mp4") else
            ["-c:a", "pcm_s16le"] if out.suffix.lower() == ".wav" else []) + _faststart(out) + [str(out)]
    run_proc(ctx, cmd, total, "Склеиваю (с перекодированием)…")
    return out


def a_concat(ctx: Ctx, files: list[Path], p: dict) -> list[Path]:
    srcs = _need(files)
    if len(srcs) < 2:
        raise StepError("для склейки нужно хотя бы два файла")
    if p.get("order", "name") == "name":
        srcs = sorted(srcs, key=lambda x: natural_key(x.name))
    return [concat_files(ctx, srcs, p.get("name") or f"{srcs[0].stem} (склейка {len(srcs)}){srcs[0].suffix}", p.get("reencode"))]


# ------------------------------------------------------------------------------------------------ convert / compress / audio
ASPECTS = {"9:16": 9 / 16, "1:1": 1.0, "4:5": 4 / 5, "16:9": 16 / 9, "4:3": 4 / 3}


def _vf(info: dict, p: dict) -> list[str]:
    f = []
    asp = p.get("aspect")
    if asp in ASPECTS and info.get("width") and info.get("height"):
        r = ASPECTS[asp]
        f.append(f"crop='if(gt(iw/ih,{r:.5f}),trunc(ih*{r:.5f}/2)*2,iw)':'if(gt(iw/ih,{r:.5f}),ih,trunc(iw/{r:.5f}/2)*2)'")
    h = int(float(p.get("height") or 0))
    if h:
        f.append(f"scale=-2:{h}:flags=lanczos")
    if p.get("fps"):
        f.append(f"fps={float(p['fps']):g}")
    return f


def a_convert(ctx: Ctx, files: list[Path], p: dict) -> list[Path]:
    srcs = _need(files)
    fmt = str(p.get("format") or "mp4").lower().lstrip(".")
    if fmt in ("mp3", "wav", "m4a", "flac", "aac"):
        return a_extract_audio(ctx, srcs, {"format": fmt})
    codec = str(p.get("codec") or ("vp9" if fmt == "webm" else "prores" if fmt == "mov" else "h264")).lower()
    if fmt == "webm" and codec not in ("vp9", "copy"):
        codec = "vp9"
    res = []
    for k, s in enumerate(srcs):
        info = probe(s)
        if fmt == "gif":
            out = ctx.out(f"{s.stem}.gif")
            vf = [x for x in _vf(info, {**p, "height": p.get("height") or 480, "fps": None})] + [f"fps={float(p.get('fps') or 12):g}"]
            run_proc(ctx, [ffmpeg(), "-i", str(s), "-filter_complex", ",".join(vf) + ",split[a][b];[a]palettegen[p];[b][p]paletteuse",
                           str(out)], info["duration"], f"GIF из {s.name}", k / len(srcs), 1 / len(srcs))
            res.append(out)
            continue
        tag = " ".join(x for x in (p.get("aspect") or "", f"{p['height']}p" if p.get("height") else "",
                                   codec if codec not in ("h264", "copy") else "") if x).replace(":", "x")
        out = ctx.out(f"{s.stem}{(' (' + tag + ')') if tag else ''}.{fmt}")
        cmd = [ffmpeg(), "-i", str(s), "-map", "0:v:0?", "-map", "0:a?"]
        vf = _vf(info, p)
        if info["video"]:
            if codec == "copy" and not vf:
                cmd += ["-c:v", "copy"]
            else:
                cmd += (["-vf", ",".join(vf)] if vf else []) + vcodec_args("h264" if codec == "copy" else codec, p.get("quality", "high"))
        if info["audio"]:
            cmd += ["-c:a", "pcm_s16le"] if codec.startswith("prores") else ["-c:a", "libopus", "-b:a", "160k"] if fmt == "webm" else \
                ["-c:a", "aac", "-b:a", "256k"]
        run_proc(ctx, cmd + _faststart(out) + [str(out)], info["duration"], f"Конвертирую {s.name}", k / len(srcs), 1 / len(srcs))
        res.append(out)
    return res


def a_compress(ctx: Ctx, files: list[Path], p: dict) -> list[Path]:
    srcs = _need(files, "видео", ("video",))
    codec = str(p.get("codec") or "hevc").lower()
    res = []
    for k, s in enumerate(srcs):
        info = probe(s)
        br, ab = None, 128_000
        if p.get("target_mb"):
            if not info["duration"]:
                raise StepError(f"не знаю длительность {s.name}")
            total = float(p["target_mb"]) * 8 * 1024 * 1024 / info["duration"] * 0.95
            ab = 128_000 if total > 900_000 else 64_000
            br = int(max(60_000, total - ab))
        out = ctx.out(f"{s.stem} (сжато).mp4")
        vf = _vf(info, p)
        target = float(p["target_mb"]) * 1024 * 1024 if p.get("target_mb") else None
        for attempt in range(3):          # hardware encoders overshoot small targets: re-encode with a lower bitrate if needed
            cmd = [ffmpeg(), "-y", "-i", str(s), "-map", "0:v:0", "-map", "0:a?"] + (["-vf", ",".join(vf)] if vf else [])
            cmd += vcodec_args(codec, p.get("quality", "medium"), bitrate=br) + ["-c:a", "aac", "-b:a", str(ab if br else 128_000), "-movflags", "+faststart", str(out)]
            run_proc(ctx, cmd, info["duration"], f"Сжимаю {s.name}" + (f" (попытка {attempt + 1})" if attempt else ""),
                     k / len(srcs), 1 / len(srcs))
            size = out.stat().st_size if out.exists() else 0
            if not target or size <= target * 1.05 or not br:
                break
            br = int(max(60_000, br * (target / size) * 0.9 - 20_000 * (attempt + 1)))
            ctx.say(f"{out.name}: {size / 1048576:.1f} МБ больше цели — пережимаю на {br // 1000} кбит/с")
        res.append(out)
    return res


AUDIO_CODECS = {"wav": ["-c:a", "pcm_s16le"], "mp3": ["-c:a", "libmp3lame", "-q:a", "2"], "m4a": ["-c:a", "aac", "-b:a", "256k"],
                "aac": ["-c:a", "aac", "-b:a", "256k"], "flac": ["-c:a", "flac"]}


def a_extract_audio(ctx: Ctx, files: list[Path], p: dict) -> list[Path]:
    srcs = [s for s in _need(files) if probe(s)["audio"]]
    if not srcs:
        raise StepError("в файлах нет звуковой дорожки")
    fmt = str(p.get("format") or "wav").lower().lstrip(".")
    if fmt not in AUDIO_CODECS:
        raise StepError(f"неизвестный аудиоформат: {fmt}")
    res = []
    for k, s in enumerate(srcs):
        out = ctx.out(f"{s.stem}.{fmt}")
        run_proc(ctx, [ffmpeg(), "-i", str(s), "-map", "0:a:0", "-vn", *AUDIO_CODECS[fmt], str(out)], probe(s)["duration"],
                 f"Звук из {s.name}", k / len(srcs), 1 / len(srcs))
        res.append(out)
    return res


def a_normalize_audio(ctx: Ctx, files: list[Path], p: dict) -> list[Path]:
    srcs = [s for s in _need(files) if probe(s)["audio"]]
    if not srcs:
        raise StepError("в файлах нет звука")
    lufs = float(p.get("lufs", -14))
    res = []
    for k, s in enumerate(srcs):
        info = probe(s)
        out = ctx.out(f"{s.stem} ({lufs:g} LUFS){s.suffix}")
        cmd = [ffmpeg(), "-i", str(s), "-map", "0:v:0?", "-map", "0:a:0", "-c:v", "copy", "-af", f"loudnorm=I={lufs:g}:TP=-1.5:LRA=11", "-ar", "48000"]
        low = s.suffix.lower()
        cmd += ["-c:a", "pcm_s16le"] if low in (".wav", ".aif", ".aiff", ".mov") else AUDIO_CODECS["mp3"] if low == ".mp3" else \
            AUDIO_CODECS["flac"] if low == ".flac" else ["-c:a", "aac", "-b:a", "256k"]
        run_proc(ctx, cmd + [str(out)], info["duration"], f"Громкость {s.name}", k / len(srcs), 1 / len(srcs))
        res.append(out)
    return res


def a_speed(ctx: Ctx, files: list[Path], p: dict) -> list[Path]:
    f = float(p.get("factor") or 2.0)
    if not 0.25 <= f <= 8:
        raise StepError("скорость можно менять от 0.25× до 8×")
    res = []
    srcs = _need(files)
    for k, s in enumerate(srcs):
        info = probe(s)
        at, rest = [], f
        while rest > 2.0:
            at.append("atempo=2.0")
            rest /= 2.0
        while rest < 0.5:
            at.append("atempo=0.5")
            rest /= 0.5
        at.append(f"atempo={rest:.4f}")
        out = ctx.out(f"{s.stem} ({f:g}x){'.mp4' if info['video'] else s.suffix}")
        cmd = [ffmpeg(), "-i", str(s)]
        if info["video"]:
            cmd += ["-filter:v", f"setpts=PTS/{f}"] + vcodec_args("h264")
        if info["audio"]:
            cmd += ["-filter:a", ",".join(at)] + (["-c:a", "aac", "-b:a", "256k"] if info["video"] else [])
        run_proc(ctx, cmd + [str(out)], info["duration"] / f, f"Скорость {s.name}", k / len(srcs), 1 / len(srcs))
        res.append(out)
    return res


def a_frames(ctx: Ctx, files: list[Path], p: dict) -> list[Path]:
    srcs = _need(files, "видео", ("video",))
    res = []
    for k, s in enumerate(srcs):
        info = probe(s)
        ats = [x for x in (to_seconds(y) for y in (p.get("at") or [])) if x is not None]
        if not ats:
            every = to_seconds(p.get("every")) or 10.0
            ats = [x * every for x in range(int((info["duration"] or every) // every) + 1)][:500]
        ats = [t for t in ats if not info["duration"] or t < info["duration"] - 0.15] or [0.0]
        for x, t in enumerate(ats):
            out = ctx.out(f"{s.stem} кадр {tc_name(t)}.{p.get('format') or 'jpg'}")
            run_proc(ctx, [ffmpeg(), "-ss", f"{t:.3f}", "-i", str(s), "-frames:v", "1", "-q:v", "2", str(out)])
            ctx.p((k + (x + 1) / len(ats)) / len(srcs), f"Кадры из {s.name}")
            res.append(out)
    return res


# ------------------------------------------------------------------------------------------------ download / sync / transcribe
def a_download(ctx: Ctx, files: list[Path], p: dict) -> list[Path]:
    from . import vd
    urls = [str(u) for u in (p.get("urls") or ([p["url"]] if p.get("url") else [])) if str(u).startswith("http")]
    if not urls:
        raise StepError("нет ссылки для скачивания")
    h = re.sub(r"\D", "", str(p.get("quality") or ""))
    fmt = f"bv*[height<={h}]+ba/b[height<={h}]/bv*+ba/b" if h else "bv*+ba/b"
    audio = bool(p.get("audio_only"))           # transcription / summary only: the sound is enough (much smaller)
    if audio:
        fmt = "ba[ext=m4a]/ba/b"
    ctx.outdir.mkdir(parents=True, exist_ok=True)
    first = float(p.get("first_min") or 0) * 60        # «только первые 20 минут»: 0 = the whole file
    res = []
    from . import ve_dl
    for k, u in enumerate(urls):
        if ve_dl.kind_of(u) != "http":       # Yandex Disk / Google Drive / Dropbox: our own downloader (yt-dlp: «413»)
            res += _cloud_download(ctx, u, k / len(urls), 1 / len(urls), first)
            continue
        item = {"n": u.replace("https://", "").replace("http://", "").replace("www.", "")[:60], "pct": 0.0}
        ctx.items.append(item)

        def parse(ln: str, item=item):
            m = re.search(r"Destination:\s*(.+)$", ln)
            if m:
                item["n"] = Path(m.group(1).strip()).name
            m = re.search(r"VGPROG\s+([\d.]+)%", ln)
            if not m:
                return None
            item["pct"] = min(99.0, float(m.group(1)))
            return float(m.group(1)) / 100 * 0.98
        u = vd._fix_pinterest(u)
        pf = ctx.outdir / f".paths_{k}.txt"
        cmd = [vd.YTDLP, *vd.BASE_ARGS, "-f", fmt, "-o", str(ctx.outdir / "%(title).120B.%(ext)s"), "--newline",
               "--progress-template", "download:VGPROG %(progress._percent_str)s", "--print-to-file", "after_move:filepath", str(pf),
               "--no-mtime", "--windows-filenames", "--trim-filenames", "180"]
        cmd += [] if audio else ["--merge-output-format", "mp4", "--remux-video", "mp4"]
        if first:
            cmd += ["--download-sections", f"*0-{first:.0f}"]
        err = None
        for auth in [[]] + vd.cookie_sources():
            try:
                run_proc(ctx, cmd + auth + ["--", u], label="Скачиваю…", base=k / len(urls), span=1 / len(urls), parse=parse)
                err = None
                break
            except StepError as e:
                err = e
                if "unsupported url" in str(e).lower():
                    break
        if err:
            raise StepError(vd._friendly(vd._error_text(str(err))) or str(err))
        got = [ln for ln in pf.read_text(encoding="utf-8").splitlines() if ln.strip()] if pf.exists() else []
        pf.unlink(missing_ok=True)
        res += [Path(x) for x in got if Path(x).exists()]
        if got:
            item["n"] = Path(got[0]).name
        item["pct"] = 100.0
    if not res:
        raise StepError("файл не появился после загрузки")
    return res


class _DlCtl:
    """ve_dl's controller for a task step: no pause, cancel = the task's cancel, notes go to the step's line."""

    def __init__(self, ctx: Ctx):
        self.ctx = ctx

    def wait_ok(self) -> None:
        self.ctx.check()

    def cancelled(self) -> bool:
        return bool(callable(self.ctx.cancelled) and self.ctx.cancelled())

    def paused(self) -> bool:
        return False

    def kick_id(self) -> int:
        return 0

    def drive_ok(self) -> bool:
        return True

    def note(self, msg) -> None:
        if msg:
            self.ctx.p(getattr(self, "frac", 0.0), msg)


def _cloud_download(ctx: Ctx, url: str, base: float, span: float, first: float = 0.0) -> list[Path]:
    """A public cloud link (a file or a whole folder) -> files in ctx.outdir, keeping the folder structure.
    first > 0: video / audio files only up to that second — ffmpeg reads just the start over HTTP (Range), not the whole file."""
    import threading as _th
    from . import ve_dl
    ctl = _DlCtl(ctx)
    ctx.p(base, "Смотрю, что по ссылке…")
    try:
        files = [f for f in ve_dl.list_remote(url, ctl) if not ve_dl.JUNK.search(Path(f.rel).name)]
    except ve_dl.FatalError as e:
        raise StepError(str(e)) from None
    except ve_dl.Cancelled:
        raise Cancelled() from None
    if not files:
        raise StepError("по ссылке пусто")
    files.sort(key=lambda f: natural_key(f.rel))
    rows = [{"n": Path(f.rel).name, "pct": 0.0} for f in files]
    ctx.items.extend(rows)
    ctx.outdir.mkdir(parents=True, exist_ok=True)
    out = []
    if first:
        n = len(files)
        for k, (f, row) in enumerate(zip(files, rows)):
            if kind_of(Path(f.rel)) not in ("video", "audio"):
                out.append(ve_dl.download_file(f, ctx.outdir, ctl, ve_dl.Progress(f.size or 0)))
                row["pct"] = 100.0
                continue
            dest = ctx.outdir / f.rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            b0 = base + span * k / n

            def sub(frac, msg, row=row, b0=b0):
                row["pct"] = round(min(99.0, frac * 100), 1)
                ctx.p(b0 + span / n * frac, f"Первые {first / 60:g} мин: {Path(f.rel).name}")
            part = dest.with_name(dest.stem + ".part" + dest.suffix)
            net = ["-reconnect", "1", "-reconnect_on_network_error", "1", "-reconnect_delay_max", "8", "-rw_timeout", "30000000"]
            for attempt in range(4):              # a fresh link each try: Yandex drops a seek to the file's end now and then
                try:
                    href = ve_dl.direct_url(f)
                except ve_dl.FatalError as e:
                    raise StepError(str(e)) from None
                try:
                    run_proc(ctx.sub(progress=sub), [ffmpeg(), "-y", *net, "-i", href, "-t", f"{first:.0f}", "-map", "0:v?", "-map", "0:a?",
                                                    "-dn", "-c", "copy", *_faststart(dest), str(part)], first, Path(f.rel).name)
                    break
                except StepError:
                    if attempt == 3:
                        raise
                    ctx.check()
                    time.sleep(3 * (attempt + 1))
            os.replace(part, dest)
            row["pct"] = 100.0
            out.append(dest)
        return out
    total = sum(f.size or 0 for f in files)
    prog = ve_dl.Progress(total)
    stop = _th.Event()

    def tick():
        while not stop.wait(0.7):
            for f, row in zip(files, rows):
                got = prog.files.get(f.rel, 0)
                if f.size and row["pct"] < 100:
                    row["pct"] = round(min(99.9, got / f.size * 100), 1)
            if total:
                ctl.frac = base + span * min(1.0, prog.done / total) * 0.99
                sp = f" · {prog.speed / 1e6:.1f} МБ/с" if prog.speed else ""
                ctx.p(ctl.frac, f"{prog.done / 1e9:.2f} из {total / 1e9:.2f} ГБ{sp}")
    t = _th.Thread(target=tick, daemon=True)
    t.start()
    try:
        for f, row in zip(files, rows):
            out.append(ve_dl.download_file(f, ctx.outdir, ctl, prog))
            row["pct"] = 100.0
    except ve_dl.FatalError as e:
        raise StepError(str(e)) from None
    except ve_dl.Cancelled:
        raise Cancelled() from None
    finally:
        stop.set()
    return out


def python_numpy() -> str:
    import sys as _sys
    homes = {Path.home()}
    if not IS_WIN:
        import pwd
        homes.add(Path(pwd.getpwuid(os.getuid()).pw_dir))
    cands = ([] if getattr(_sys, "frozen", False) else [_sys.executable])     # frozen: that's VG.exe, not a python
    cands += [str(venv_py(Path(__file__).resolve().parent.parent / ".venv-ve"))]
    cands += [str(venv_py(h / x)) for h in homes for x in ("VG/.venv", "GigaAM/.venv")]
    cands += [] if IS_WIN else ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]
    for c in cands:
        if c and os.path.exists(c):
            try:
                if subprocess.run([c, "-c", "import numpy"], capture_output=True, timeout=30, **quiet_kw()).returncode == 0:
                    return c
            except Exception:  # noqa: BLE001
                pass
    return _sys.executable


def _link(src: Path, link: Path) -> None:
    """Symlink (Mac). Windows allows symlinks only with Developer Mode / admin: then a hard link (same drive),
    and as the last resort a copy — the source itself is only read either way."""
    try:
        os.symlink(src, link)
        return
    except OSError:
        if not IS_WIN:
            raise
    try:
        os.link(src, link)
    except OSError:
        shutil.copy2(src, link)


def a_sync(ctx: Ctx, files: list[Path], p: dict) -> list[Path]:
    srcs = _need(files)
    if len(srcs) < 2:
        raise StepError("для синхронизации нужно хотя бы два файла (камеры и/или звук)")
    stage = ctx.outdir / ".sync_src"
    stage.mkdir(parents=True, exist_ok=True)
    dup = len({x.name for x in srcs}) < len(srcs)
    for s in srcs:
        link = stage / (f"{s.parent.name}__{s.name}" if dup else s.name)
        if not link.exists():
            _link(s, link)
    name = str(p.get("name") or (srcs[0].parent.name + " синхрон"))
    xml = ctx.out(f"{safe_name(name)}.xml")
    js = xml.with_suffix(".sync.json")

    def parse(ln: str):
        if ln.startswith("@@"):
            try:
                d = json.loads(ln[2:])
                return float(d.get("p") or 0), d.get("msg") or "Синхронизирую…"
            except Exception:  # noqa: BLE001
                return 0.0
        return None
    try:
        run_proc(ctx, [python_numpy(), str(Path(__file__).resolve().parent / "ve_sync.py"), str(stage), str(xml), str(js),
                       "--name", name, "--cache", str(ctx.outdir / ".sync_cache")], label="Синхронизирую…", parse=parse)
    finally:
        shutil.rmtree(ctx.outdir / ".sync_cache", ignore_errors=True)
    if not xml.exists():
        raise StepError("синхронизация не записала XML")
    ctx.say(f"XML для Premiere: {xml.name} (исходники связаны через папку .sync_src)")
    return [xml] + ([js] if js.exists() else [])


def _gm_transcribe(ctx: Ctx, path: Path) -> dict:
    from . import gm
    if not os.path.exists(gm.GIGA_PY):
        raise StepError("GigaAM не установлен — подключи его в карточке выше (или в режиме GM)")
    jid, t0, why = None, time.time(), ""
    while jid is None:              # the worker starts lazily and loads the model (~10-60 s); GM may be busy with its own file
        ctx.check()
        try:
            r = gm._call("POST", "/api/transcribe", json={"path": str(path)})
            d = r.json()
            if r.status_code == 200 and d.get("ok"):
                jid = d["job_id"]
                break
            why = str(d.get("error") or "")
            if r.status_code == 400 or (why and "загружается" not in why and "идёт" not in why):
                raise StepError("GigaAM: " + (why or "не принял файл"))
        except StepError:
            raise
        except Exception as e:  # noqa: BLE001  (worker not listening yet)
            why = str(e)
        if time.time() - t0 > 1800:
            raise StepError("GigaAM не запустился за 30 минут" + (f": {why[:200]}" if why else ""))
        ctx.p(0.0, "Жду GigaAM (уже идёт расшифровка в GM)…" if "идёт" in why else "Загружаю GigaAM…")
        time.sleep(2)
    try:
        while True:
            ctx.check()
            time.sleep(1)
            try:
                jj = gm._call("GET", f"/api/job/{jid}", timeout=5).json().get("job") or {}
            except Exception:  # noqa: BLE001
                continue
            st = jj.get("status")
            if st == "running":
                ctx.p(float(jj.get("progress") or 0) / 100, "Транскрибация (GigaAM)…")
            elif st == "done":
                src = gm.DATA / jid
                return {k: (src / f"transcript.{k}").read_text(encoding="utf-8") for k in ("srt", "txt") if (src / f"transcript.{k}").exists()}
            elif st == "error":
                raise StepError("GigaAM: " + str(jj.get("error") or "ошибка"))
    finally:
        try:
            gm.remove(jid)
        except Exception:  # noqa: BLE001
            pass


def a_transcribe(ctx: Ctx, files: list[Path], p: dict) -> list[Path]:
    srcs = [s for s in _need(files) if probe(s)["audio"]]
    if not srcs:
        raise StepError("нет файлов со звуком")
    fn = TRANSCRIBER or _gm_transcribe
    res = []
    for k, s in enumerate(srcs):
        t = fn(ctx.sub(progress=lambda f, m, k=k: ctx.p((k + f) / len(srcs), m)), s)
        for ext in ("srt", "txt"):
            if t.get(ext):
                o = ctx.out(f"{s.stem}.{ext}")
                o.write_text(t[ext], encoding="utf-8")
                res.append(o)
    return res


# ------------------------------------------------------------------------------------------------ programs: Topaz / GUI / Blender
TOPAZ_MODELS = {"prob-4": "Proteus — универсальный (детали, шум, сжатие)", "ahq-12": "Artemis HQ — чистое видео",
                "amq-13": "Artemis MQ", "alq-13": "Artemis LQ — сильно сжатое", "iris-3": "Iris — лица, слабое качество",
                "nyx-3": "Nyx — шумодав", "thf-4": "Theia — детализация", "rhea-1": "Rhea — апскейл 4x", "ghq-5": "Gaia HQ — графика/анимация"}


def topaz_env(pr: dict) -> dict:
    app = Path(pr["app"])
    if IS_WIN:      # app = the install folder (ffmpeg.exe and models\ live there); downloaded models go to ProgramData
        pd = Path(os.environ.get("ProgramData") or "C:/ProgramData") / "Topaz Labs LLC"
        data = next((pd / n / "models" for n in ("Topaz Video", "Topaz Video AI") if (pd / n).exists()), pd / app.name / "models")
        try:
            data.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return {"TVAI_MODEL_DIR": str(app / "models"), "TVAI_MODEL_DATA_DIR": str(data)}
    data = Path.home() / "Library/Application Support/Topaz Labs LLC/Topaz Video/models"
    data.mkdir(parents=True, exist_ok=True)
    return {"TVAI_MODEL_DIR": str(app / "Contents/Resources/models"), "TVAI_MODEL_DATA_DIR": str(data)}


TOPAZ_RES = {"4K": 2160, "1440p": 1440, "1080p": 1080, "x2": -2, "x4": -4, "как есть": 0}
TOPAZ_FI = {"apo-8": "Apollo — замедление", "chr-2": "Chronos — смена FPS", "chf-3": "Chronos Fast — быстро"}


def topaz_auto_model(height: int) -> str:
    """Topaz's own advice by source height: SD → Iris (faces, weak sources); HD/FHD → Proteus; above → Proteus too."""
    return "iris-3" if height and height <= 480 else "prob-4"


def _f(v, default: float = 0.0) -> float:
    try:
        return float(v) if v not in (None, "") else default
    except (TypeError, ValueError):
        return default


def topaz_plan(info: dict, p: dict) -> dict:
    """What Topaz will do with ONE source (shown per file in the task card, used by the run). info = probe()."""
    w, h = int(info.get("width") or 0), int(info.get("height") or 0)
    fps = float(info.get("fps") or 0)
    denoise = p.get("mode") == "denoise"
    res = str(p.get("res") or ("как есть" if denoise else "4K"))
    if p.get("height") and not p.get("res"):                     # old plans: «height» / «scale»
        res = {2160: "4K", 1440: "1440p", 1080: "1080p"}.get(int(_f(p["height"])), "4K")
    elif p.get("scale") and not p.get("res") and not p.get("height"):
        res = {"1": "как есть", "2": "x2", "4": "x4"}.get(str(p["scale"]), "x2")
    model = str(p.get("model") or "auto")
    if model == "auto":
        model = "nyx-3" if denoise else topaz_auto_model(h)
    target = TOPAZ_RES.get(res, 2160)
    short = min(w, h) if w and h else h
    if target > 0 and short:
        factor = target / short
        ow, oh = (round(w * factor / 2) * 2, round(h * factor / 2) * 2) if w else (0, target)
    elif target < 0:
        factor = float(-target)
        ow, oh = w * -target, h * -target
    else:
        factor, ow, oh = 1.0, w, h
    scale = 1 if factor <= 1.0 else (2 if factor <= 2.0 else 4)
    slowmo = max(1.0, min(16.0, _f(p.get("slowmo"), 1.0)))
    out_fps = _f(p.get("fps"))
    fi = str(p.get("fi_model") or "")
    if slowmo > 1 or (out_fps and abs(out_fps - fps) > 0.01):
        fi = fi if fi in TOPAZ_FI else ("apo-8" if slowmo > 1 else "chr-2")
    else:
        fi = ""
    return {"model": model, "scale": scale, "w": ow, "h": oh, "src": f"{w}x{h}" if w else "?", "fps": fps,
            "out_fps": out_fps or fps, "slowmo": slowmo, "fi": fi, "factor": round(factor, 2),
            "details": p.get("details")}


def topaz_filter(p: dict, info: dict | None = None) -> tuple[str, str]:
    """-> (ffmpeg -vf, short tag for the file name). Interpolation first (cheaper at the source size), then the
    upscale by the model's own 1/2/4x, then an exact lanczos resize to the target (4K = 2160 on the short side)."""
    pl = topaz_plan(info or {}, p)
    chain = []
    if pl["fi"]:
        fo = [f"model={pl['fi']}", f"slowmo={pl['slowmo']:g}", "device=-2", "vram=0.9", "instances=0"]
        if pl["out_fps"] and pl["out_fps"] != pl["fps"]:
            fo.append(f"fps={pl['out_fps']:g}")
        chain.append("tvai_fi=" + ":".join(fo))
    opts = [f"model={pl['model']}", f"scale={pl['scale']}", "device=-2", "vram=0.9", "instances=0"]
    tuned = False
    for key in ("noise", "compression", "blur", "halo", "preblur", "grain"):
        if p.get(key) not in (None, ""):
            opts.append(f"{key}={float(p[key]):g}")
            tuned = True
    det = p.get("details")
    if det not in (None, "") and _f(det) > 0:                   # «Дорисовка» 0–100 → recover details 0..1
        opts.append(f"details={min(1.0, _f(det) / 100):g}")
        tuned = True
    if pl["model"].startswith("prob") and not tuned:
        opts.append("estimate=8")                       # Proteus auto-parameters, like the app's «Auto»
    if pl["scale"] > 1 or pl["model"] != "prob-4" or tuned or not pl["fi"]:
        chain.append("tvai_up=" + ":".join(opts))
    if pl["w"] and pl["h"] and pl["factor"] not in (1.0, 2.0, 4.0) and pl["factor"] > 0:
        chain.append(f"scale={pl['w']}:{pl['h']}:flags=lanczos")
    res = str(p.get("res") or "")
    tag = f"Topaz {pl['model']}" + (f" {pl['h']}p" if pl["h"] and res not in ("x2", "x4") else f" {res}" if res else "")
    if pl["slowmo"] > 1:
        tag += f" slow{pl['slowmo']:g}x"
    if pl["fi"] and pl["out_fps"] != pl["fps"]:
        tag += f" {pl['out_fps']:g}fps"
    return ",".join(chain), tag


_probe_cache: dict = {}


def probe_cached(p: Path) -> dict:
    try:
        key = (str(p), p.stat().st_mtime, p.stat().st_size)
    except OSError:
        return {}
    if key not in _probe_cache:
        if len(_probe_cache) > 400:
            _probe_cache.clear()
        _probe_cache[key] = probe(p)
    return _probe_cache[key]


PER_FILE_KEYS = ("res", "slowmo", "fps", "details", "skip")


def topaz_params_for(p: dict, name: str) -> dict:
    """«Каждый файл отдельно»: the file's own res / slowmo / fps / details / skip over the common settings."""
    own = ((p.get("files") or {}).get(name) or {}) if p.get("each") else {}
    return {**p, **{k: v for k, v in own.items() if k in PER_FILE_KEYS and v not in (None, "")}}


def topaz_suggest(files: list[Path], p: dict, limit: int = 60) -> list[dict]:
    """Per-file rows for the task card: «clip.mp4 · 1280x720 25 → 3840x2160 · Proteus · плавнее 2x»."""
    rows = []
    for f in [x for x in files if kind_of(x) == "video"][:limit]:
        pf = topaz_params_for(p, f.name)
        pl = topaz_plan(probe_cached(f), pf)
        out = f"{pl['w']}x{pl['h']}" if pl["w"] else "?"
        extra = []
        if pl["slowmo"] > 1:
            extra.append(f"плавнее {pl['slowmo']:g}x")
        if pl["fi"] and pl["out_fps"] != pl["fps"]:
            extra.append(f"{pl['out_fps']:g} fps")
        rows.append({"name": f.name, "path": str(f), "src": f"{pl['src']} · {pl['fps']:g} fps", "out": out,
                     "model": TOPAZ_MODELS.get(pl["model"], pl["model"]).split(" — ")[0], "extra": " · ".join(extra),
                     "res": str(pf.get("res") or "4K"), "slowmo": str(pf.get("slowmo") or "1"), "fps": pf.get("fps"),
                     "details": pf.get("details") or 0, "skip": bool(pf.get("skip"))})
    return rows


def a_topaz_video(ctx: Ctx, files: list[Path], p: dict) -> list[Path]:
    pr = programs()["topaz_video"]
    if not pr["found"]:
        raise StepError("Topaz Video не найден в " + ("Program Files" if IS_WIN else "/Applications"))
    srcs = [s for s in _need(files, "видео", ("video",)) if not topaz_params_for(p, s.name).get("skip")]
    if not srcs:
        raise StepError("Все файлы отмечены «пропустить»")
    codec = str(p.get("codec") or "prores")
    res = []
    common = p
    for k, s in enumerate(srcs):
        p = topaz_params_for(common, s.name)
        info = probe(s)
        vf, tag = topaz_filter(p, info)
        pl = topaz_plan(info, p)
        ext = ".mov" if codec.startswith("prores") else ".mp4"
        # «upscale_Город Сити.mov» (Dima, 2026-12-25), like Topaz itself; the model and size are in the task's log
        up = not pl["w"] or pl["w"] > (info.get("width") or 0)
        out = ctx.out(f"{'upscale' if up else 'slowmo' if pl['slowmo'] > 1 else 'enhance'}_{s.stem}{ext}")
        audio = [] if pl["slowmo"] > 1 else (["-map", "0:a?"] + (["-c:a", "pcm_s16le"] if ext == ".mov" else ["-c:a", "aac", "-b:a", "256k"]))
        cmd = [pr["path"], "-i", str(s), "-map", "0:v:0"] + audio[:2] + ["-vf", vf] + vcodec_args(codec, "high", ff=pr["path"]) + \
              audio[2:] + _faststart(out) + [str(out)]
        ctx.say(f"Topaz {k + 1}/{len(srcs)}: {s.name} {pl['src']} → {pl['w']}x{pl['h']} · {tag}"
                + (f" · {pl['fi']} slowmo {pl['slowmo']:g}" if pl["fi"] else ""))
        try:
            run_proc(ctx, cmd, info["duration"] * pl["slowmo"], f"Topaz {k + 1}/{len(srcs)}: {s.name}", k / len(srcs), 1 / len(srcs),
                     env=topaz_env(pr))
        except StepError as e:
            low = str(e).lower()
            if any(w in low for w in ("auth", "login", "token", "licen", "unauthor")):
                raise StepError("Topaz Video просит вход: открой Topaz Video, войди в аккаунт и нажми «Повторить»") from e
            raise
        res.append(out)
    return res


def a_open_in_app(ctx: Ctx, files: list[Path], p: dict) -> list[Path]:
    """Programs without a command line (Topaz Photo, Shutter Encoder, PluralEyes, AE, AME, Premiere): open the files there."""
    key = p.get("app") or "premiere"
    pr = programs().get(key)
    if not pr or not pr["found"]:
        raise StepError(f"программа не найдена: {key}")
    targets = [f for f in files if f.exists()]
    if key == "premiere" and any(f.suffix.lower() == ".xml" for f in targets):
        targets = [f for f in targets if f.suffix.lower() == ".xml"]
    if key == "topaz_photo":
        targets = [f for f in targets if kind_of(f) == "image"] or targets
    if not targets:
        raise StepError("нечего открывать")
    cmd = open_cmd(pr["app"] or pr["path"], [str(t) for t in targets])
    ctx.say("$ " + " ".join(_q(c) for c in cmd))
    if not OPEN_DRY:
        if IS_WIN:
            subprocess.Popen(cmd)                 # a GUI program: start it and go on (`open -a` returns at once too)
        else:
            subprocess.run(cmd, capture_output=True, timeout=60)
    ctx.manual.append(f"Открыл в {pr['label']}: {len(targets)} файл(ов) — дальше в программе")
    return []


def a_premiere_xml(ctx: Ctx, files: list[Path], p: dict) -> list[Path]:
    srcs = _need(files)
    name = str(p.get("name") or (srcs[0].parent.name or "Секвенция"))
    out = ctx.out(f"{safe_name(name)}.xml")
    out.write_text(build_sequence_xml(srcs, name, p.get("mode") or "sequence"), encoding="utf-8")
    return [out]


def _rate(fps: float) -> tuple[int, bool]:
    for nominal in (24, 30, 60):
        if abs(fps - nominal * 1000 / 1001) < 0.01:
            return nominal, True
    return max(1, int(round(fps or 25))), False


def _pathurl(p: Path) -> str:
    if IS_WIN:      # file://localhost/C:/Папка/файл.mp4 — what Premiere on Windows writes itself
        return "file://localhost/" + urllib.parse.quote(p.resolve().as_posix().lstrip("/"), safe="/:")
    return "file://localhost" + urllib.parse.quote(str(p.resolve()), safe="/")


def build_sequence_xml(srcs: list[Path], name: str, mode: str = "sequence") -> str:
    """FCP7 xmeml v4 for Premiere: 'sequence' = one after another on V1/A1-A2; 'stack' = every file on its own tracks from 0."""
    infos = [(s, probe(s)) for s in srcs]
    first_v = next((i for _, i in infos if i["video"]), None)
    fps = (first_v or {}).get("fps") or 25.0
    tb, ntsc = _rate(fps)
    real_fps = tb * 1000 / 1001 if ntsc else tb
    w, h = (first_v or {}).get("width") or 1920, (first_v or {}).get("height") or 1080
    rate = f"<rate><timebase>{tb}</timebase><ntsc>{'TRUE' if ntsc else 'FALSE'}</ntsc></rate>"
    vtracks: list[list[str]] = []
    atracks: list[list[str]] = []
    t = 0
    total = 1
    for n, (s, i) in enumerate(infos):
        frames = max(1, int(round((i["duration"] or 1) * real_fps)))
        start = t if mode == "sequence" else 0
        fid = f"file-{n + 1}"
        vchar = (f"<video><samplecharacteristics>{rate}<width>{i['width'] or w}</width><height>{i['height'] or h}</height>"
                 f"</samplecharacteristics></video>") if i["video"] else ""
        achar = (f"<audio><samplecharacteristics><depth>16</depth><samplerate>{i['sample_rate'] or 48000}</samplerate>"
                 f"</samplecharacteristics><channelcount>{i['channels'] or 2}</channelcount></audio>") if i["audio"] else ""
        full = (f"<file id=\"{fid}\"><name>{escape(s.name)}</name><pathurl>{_pathurl(s)}</pathurl>{rate}<duration>{frames}</duration>"
                f"<media>{vchar}{achar}</media></file>")
        refs = {"used": False}

        def clip(kind: str, ch: int) -> str:
            ref = full if not refs["used"] else f"<file id=\"{fid}\"/>"
            refs["used"] = True
            src = f"<sourcetrack><mediatype>{kind}</mediatype>" + (f"<trackindex>{ch}</trackindex>" if kind == "audio" else "") + "</sourcetrack>"
            return (f"<clipitem id=\"{kind}-{n + 1}-{ch}\"><name>{escape(s.name)}</name><enabled>TRUE</enabled><duration>{frames}</duration>"
                    f"{rate}<start>{start}</start><end>{start + frames}</end><in>0</in><out>{frames}</out>{ref}{src}</clipitem>")
        if i["video"]:
            if mode == "sequence":
                if not vtracks:
                    vtracks.append([])
                vtracks[0].append(clip("video", 1))
            else:
                vtracks.append([clip("video", 1)])
        if i["audio"]:
            chans = min(2, int(i["channels"] or 2))
            base = 0 if mode == "sequence" else len(atracks)
            for c in range(chans):
                while len(atracks) <= base + c:
                    atracks.append([])
                atracks[base + c].append(clip("audio", c + 1))
        t += frames
        total = t if mode == "sequence" else max(total, frames)
    tr = lambda cs: "".join(f"<track>{''.join(c)}<enabled>TRUE</enabled><locked>FALSE</locked></track>" for c in cs) or "<track/>"  # noqa: E731
    return ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<!DOCTYPE xmeml>\n<xmeml version=\"4\"><sequence id=\"seq-1\">"
            f"<name>{escape(name)}</name><duration>{total}</duration>{rate}<media><video><format><samplecharacteristics>{rate}"
            f"<width>{w}</width><height>{h}</height><pixelaspectratio>square</pixelaspectratio></samplecharacteristics></format>"
            f"{tr(vtracks)}</video><audio>{tr(atracks)}</audio></media></sequence></xmeml>\n")


def a_blender(ctx: Ctx, files: list[Path], p: dict) -> list[Path]:
    pr = programs()["blender"]
    if not pr["found"]:
        raise StepError("Blender не найден")
    blends = [f for f in files if f.suffix.lower() == ".blend"]
    if not blends:
        raise StepError("нужен .blend файл")
    res = []
    ctx.outdir.mkdir(parents=True, exist_ok=True)
    for b in blends:
        before = set(ctx.outdir.iterdir())
        cmd = [pr["path"], "-b", str(b), "-o", str(ctx.outdir / (safe_name(b.stem) + "_####"))]
        if p.get("format"):
            cmd += ["-F", str(p["format"]).upper()]
        fr = str(p.get("frames") or "").strip()
        m = re.fullmatch(r"(\d+)\s*-\s*(\d+)", fr)
        cmd += ["-f", fr] if re.fullmatch(r"\d+", fr) else (["-s", m.group(1), "-e", m.group(2)] if m else []) + ["-a"]

        run_proc(ctx, cmd, label=f"Blender: {b.name}", parse=lambda ln: (None if "Fra:" not in ln else (0.5, ln.strip()[:80])))
        res += sorted(set(ctx.outdir.iterdir()) - before, key=lambda x: natural_key(x.name))
    return res


def check_shell(ctx: Ctx, cmd: str):
    """Qwen Chat agent guardrails + VE's own stricter rules: VE never deletes anything by command (not even scratch
    files — results stay in the task folder) and never modifies / moves / overwrites a source file."""
    from qwenchat import guard
    c = cmd.strip()
    if guard.RM_RE.search(c) or guard.FIND_DEL_RE.search(c) or guard.PYRM_RE.search(c):
        return guard.Verdict("deny", "удаление командой запрещено: VE ничего не удаляет (лишнее — в Корзину руками)")
    srcs = [str(Path(x)) for x in ctx.sources]
    quoted = {sv for x in srcs for sv in (x, _q(x), x.replace(" ", "\\ "))}
    hit = [x for x in quoted if x and x in c]
    if hit:
        alt = "(?:" + "|".join(re.escape(h) for h in sorted(hit, key=len, reverse=True)) + ")"
        if guard.MUTATE_RE.search(c) or re.search(r">>?\s*" + alt, c) or re.search(alt + r"\s*(?:$|[;&|])", c):
            return guard.Verdict("deny", "команда меняет / перемещает / перезаписывает исходник — исходники только читаются")
    g = ctx.guard_ctx or guard.Ctx(mode="folder", root=ctx.outdir, perm="ask")
    return guard.check_shell(g, c, ctx.outdir)


def shell_commands(files: list[Path], p: dict, outdir: Path) -> list[str]:
    t = str(p.get("command") or "").strip()
    if not t:
        return []
    per_file = p.get("per_file")
    if per_file is None:
        per_file = any(x in t for x in ("{in}", "{stem}", "{name}", "{out}"))
    if per_file and files:
        out = []
        for f in files:
            o = unique(outdir / (f.stem + (p.get("ext") or f.suffix)))
            out.append(t.replace("{in}", _q(str(f))).replace("{out}", _q(str(o))).replace("{outdir}", _q(str(outdir)))
                       .replace("{stem}", _q(f.stem)).replace("{name}", _q(f.name)))
        return out
    return [t.replace("{in}", " ".join(_q(str(f)) for f in files)).replace("{outdir}", _q(str(outdir)))
            .replace("{out}", _q(str(outdir / "result")))]


def a_shell(ctx: Ctx, files: list[Path], p: dict) -> list[Path]:
    """Free-form command for everything else; the same guardrails as the Qwen Chat agent (qwenchat/guard.py)."""
    ctx.outdir.mkdir(parents=True, exist_ok=True)
    runs = shell_commands(files, p, ctx.outdir)
    if not runs:
        raise StepError("пустая команда")
    before = {x for x in ctx.outdir.rglob("*") if x.is_file()}
    for k, c in enumerate(runs):
        v = check_shell(ctx, c)
        if v.kind == "deny":
            raise StepError("команда запрещена: " + v.reason)
        if v.kind == "ask" and not ctx.allow_ask:
            raise StepError("команда требует подтверждения: " + v.reason)
        if IS_WIN:      # PowerShell; -EncodedCommand so no quoting is lost between Python, cmd line and PS
            import base64
            ctx.say("PS> " + c)
            enc = base64.b64encode(("[Console]::OutputEncoding=[Text.Encoding]::UTF8;$ProgressPreference='SilentlyContinue';"
                                    + c).encode("utf-16-le")).decode()
            sh = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc]
        else:
            sh = ["/bin/bash", "-c", c]
        run_proc(ctx, sh, cwd=str(ctx.outdir), label="Своя команда", base=k / len(runs), span=1 / len(runs))
        ctx.p((k + 1) / len(runs), "Своя команда")
    after = {x for x in ctx.outdir.rglob("*") if x.is_file()}
    return sorted(after - before, key=lambda x: natural_key(x.name))


# ------------------------------------------------------------------------------------------------ catalog
def P(key, label, typ="text", **kw):
    return dict(key=key, label=label, type=typ, **kw)


CATALOG: dict[str, dict] = {
    "download": {"label": "Скачать по ссылке", "fn": a_download, "heavy": False, "media": True,
                 "params": [P("urls", "Ссылки", "list"), P("quality", "Качество", "select", options=["best", "2160", "1440", "1080", "720", "480"], default="best"),
                            P("audio_only", "Только звук", "bool", default=False),
                            P("first_min", "Только первые N минут (0 — целиком)", "float", default=0)],
                 "desc": "yt-dlp: скачать видео по ссылке (YouTube, Instagram, Pinterest, VK…). urls, quality; "
                         "audio_only=true — только звук (для расшифровки/выжимки, когда само видео не нужно); "
                         "first_min=N — только первые N минут каждого файла"},
    "cut": {"label": "Вырезать по таймкодам", "fn": a_cut, "heavy": True, "media": True,
            "params": [P("ranges", "Отрезки", "ranges"), P("accurate", "Точно по кадрам (перекодировать)", "bool", default=True),
                       P("join", "Склеить отрезки в один файл", "bool", default=False)],
            "desc": "ranges=[[\"0:10\",\"1:25\"],…]; accurate=false — быстро по ключевым кадрам; join — склеить"},
    "split_parts": {"label": "Разделить на части", "fn": a_split_parts, "heavy": True, "media": True,
                    "params": [P("n", "Число частей", "int", default=2), P("every", "или куски по (сек / мм:сс)", "text"),
                               P("accurate", "Точно по кадрам", "bool", default=True)],
                    "desc": "n равных частей или every = длина куска"},
    "split_silence": {"label": "Нарезать по паузам", "fn": a_split_silence, "heavy": True, "media": True,
                      "params": [P("noise_db", "Порог тишины, дБ", "float", default=-35), P("min_silence", "Пауза от, сек", "float", default=0.8),
                                 P("min_len", "Кусок не короче, сек", "float", default=2.0)],
                      "desc": "нарезать на фрагменты по тишине"},
    "remove_silence": {"label": "Убрать паузы", "fn": a_remove_silence, "heavy": True, "media": True,
                       "params": [P("noise_db", "Порог тишины, дБ", "float", default=-35), P("min_silence", "Пауза от, сек", "float", default=0.6)],
                       "desc": "вырезать тишину и склеить речь (джамп-кат)"},
    "concat": {"label": "Склеить файлы", "fn": a_concat, "heavy": True, "media": True,
               "params": [P("order", "Порядок", "select", options=["name", "as_is"], default="name")], "desc": "склеить текущие файлы в один"},
    "convert": {"label": "Конвертировать", "fn": a_convert, "heavy": True, "media": True,
                "params": [P("format", "Формат", "select", options=["mp4", "mov", "mkv", "webm", "gif", "mp3", "wav", "m4a"], default="mp4"),
                           P("codec", "Кодек", "select", options=["h264", "hevc", "prores", "prores_proxy", "prores_hq", "copy"], default="h264"),
                           P("height", "Высота кадра (пусто — как есть)", "int"),
                           P("aspect", "Кадрирование по центру", "select", options=["", "9:16", "1:1", "4:5", "16:9"], default=""),
                           P("fps", "FPS (пусто — как есть)", "float")],
                "desc": "format, codec, height, aspect (центр-кроп 9:16 и т.п.), fps"},
    "compress": {"label": "Сжать", "fn": a_compress, "heavy": True, "media": True,
                 "params": [P("target_mb", "Размер файла, МБ (пусто — по качеству)", "float"),
                            P("quality", "Качество", "select", options=["high", "medium", "low"], default="medium"),
                            P("codec", "Кодек", "select", options=["hevc", "h264"], default="hevc"), P("height", "Высота кадра", "int")],
                 "desc": "сжать видео до target_mb или по качеству"},
    "extract_audio": {"label": "Извлечь звук", "fn": a_extract_audio, "heavy": False, "media": True,
                      "params": [P("format", "Формат", "select", options=["wav", "mp3", "m4a", "flac"], default="wav")], "desc": "звук в отдельный файл"},
    "normalize_audio": {"label": "Выровнять громкость", "fn": a_normalize_audio, "heavy": False, "media": True,
                        "params": [P("lufs", "Громкость, LUFS", "float", default=-14)], "desc": "loudnorm до lufs"},
    "speed": {"label": "Изменить скорость", "fn": a_speed, "heavy": True, "media": True,
              "params": [P("factor", "Во сколько раз (2 = вдвое быстрее)", "float", default=2.0)], "desc": "ускорить/замедлить"},
    "frames": {"label": "Кадры (скриншоты)", "fn": a_frames, "heavy": False, "media": False,
               "params": [P("every", "Каждые, сек", "text", default="10"), P("at", "или в моменты (таймкоды)", "list")],
               "desc": "JPG-кадры каждые every секунд или в моменты at"},
    "sync": {"label": "Синхронизировать по звуку", "fn": a_sync, "heavy": True, "media": False,
             "params": [P("name", "Имя секвенции", "text")], "desc": "камеры и звук по звуковой волне -> XML мультикам для Premiere"},
    "transcribe": {"label": "Транскрибировать (GigaAM)", "fn": a_transcribe, "heavy": True, "media": False, "params": [],
                   "needs": "gigaam", "transcript": True,
                   "desc": "речь в текст локально (GigaAM): субтитры .srt + текст .txt с таймкодами [ЧЧ:ММ:СС]"},
    "chapters": {"label": "Таймкоды (главы)", "fn": lambda ctx, f, p: _text().a_chapters(ctx, f, p), "heavy": False, "media": False,
                 "needs": "llm", "preview": True,
                 "params": [P("max_items", "Глав не больше (0 — сколько выйдет)", "int", default=0)],
                 "desc": "по расшифровке (нужен шаг transcribe перед ним или .srt/.txt во входах) — список «ЧЧ:ММ:СС — тема» "
                         "для описания YouTube, через языковую модель"},
    "summary": {"label": "Выжимка (суть)", "fn": lambda ctx, f, p: _text().a_summary(ctx, f, p), "heavy": False, "media": False,
                "needs": "llm", "preview": True,
                "params": [P("length", "Объём", "select", options=["кратко", "подробно"], default="кратко"),
                           P("focus", "На что обратить внимание", "text", default="")],
                "desc": "по расшифровке — суть видео: коротко + главные мысли списком (.md), через языковую модель; "
                        "length кратко|подробно, focus — на что смотреть"},
    "topaz_video": {"label": "Апскейл (Topaz Video)", "fn": a_topaz_video, "heavy": True, "media": True, "program": "topaz_video",
                    "suggest": True,
                    "params": [P("each", "Настроить каждый файл отдельно", "bool", default=False),
                               P("res", "Разрешение", "select", options=list(TOPAZ_RES), default="4K"),
                               P("slowmo", "Замедлить", "select", options=["1", "2", "4", "8"], default="1"),
                               P("fps", "FPS (пусто — как есть)", "float"),
                               P("details", "Дорисовка деталей (0 — авто)", "range", default=0, min=0, max=100, step=5),
                               P("model", "Модель", "select", options=["auto"] + list(TOPAZ_MODELS), default="auto"),
                               P("mode", "Режим", "select", options=["upscale", "denoise"], default="upscale"),
                               P("codec", "Кодек результата", "select", options=["prores", "hevc", "h264"], default="prores")],
                    "desc": "апскейл / улучшение видео в Topaz Video (каждый файл по очереди): res 4K|1440p|1080p|x2|x4|как есть "
                            "(по умолчанию 4K); slowmo — во сколько раз плавнее/медленнее (интерполяция кадров, «в 2 раза плавнее» = 2); "
                            "fps — новая частота кадров (60 = плавные 60 к/с без замедления); details 0–100 — дорисовка деталей "
                            "(0 = авто); model auto = подобрать под каждый файл; mode denoise — шумодав"},
    "premiere_xml": {"label": "XML для Premiere", "fn": a_premiere_xml, "heavy": False, "media": False,
                     "params": [P("mode", "Раскладка", "select", options=["sequence", "stack"], default="sequence"), P("name", "Имя секвенции", "text")],
                     "desc": "FCP7 XML: sequence — подряд, stack — каждый файл на своей дорожке"},
    "open_in_app": {"label": "Открыть в программе", "fn": a_open_in_app, "heavy": False, "media": False,
                    "params": [P("app", "Программа", "select", options=["premiere", "topaz_photo", "shutter_encoder", "pluraleyes",
                                                                        "after_effects", "media_encoder"], default="premiere")],
                    "desc": "программы без командной строки: откроет текущие файлы (или XML) в ней — дальше вручную"},
    "blender": {"label": "Blender: рендер .blend", "fn": a_blender, "heavy": True, "media": False, "program": "blender",
                "params": [P("frames", "Кадры (пусто — все; 1-250; 10)", "text"),
                           P("format", "Формат", "select", options=["", "PNG", "JPEG", "FFMPEG"], default="")],
                "desc": "Blender -b: отрендерить .blend"},
    "shell": {"label": "Своя команда", "fn": a_shell, "heavy": True, "media": True,
              "params": [P("command", ("Команда PowerShell" if IS_WIN else "Команда bash") + " ({in} {out} {outdir} {stem})", "textarea"), P("per_file", "Для каждого файла", "bool", default=True)],
              "desc": "свободная команда для остального; те же запреты, что у агента Qwen Chat ("
                      + ("удаление, завершение Premiere/Claude…" if IS_WIN else "rm, kill Premiere/Claude/Parallels…") + ")"},
}


def _text():
    from . import ve_text
    return ve_text


def defaults(action: str) -> dict:
    return {p["key"]: p["default"] for p in CATALOG[action]["params"] if "default" in p}


def catalog_public() -> list[dict]:
    progs = programs()
    return [{"id": k, "label": a["label"], "params": a["params"], "desc": a["desc"], "heavy": a["heavy"], "needs": a.get("needs"),
             "available": progs[a["program"]]["found"] if a.get("program") else True} for k, a in CATALOG.items()]
