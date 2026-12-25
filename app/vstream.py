"""Video of any codec, played like on YouTube (Dima, 2026-12-25): the file is cut into 4-second pieces in several sizes (360…1080),
each piece is made only when somebody watches it, so a long 4K file starts in a second or two and seeks at once. HLS, the player
picks the size by the speed of the connection. The same file works in VG (app/disk_view.py) and on the server (server/hub/drive.py
uses its copy of this file; tests check they are equal).

Also here: a picture of any image file (HEIC, RAW, PSD, TIFF…) and of a moment in a video."""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

SEG = 4
RATES = {1080: 4500, 720: 2300, 480: 1100, 360: 600}                       # kbit/s at up to 30 fps
# only real media containers: a playlist disguised as a video must not make ffmpeg open other files
MEDIA = "mov,matroska,webm,avi,mxf,mpegts,mpeg,asf,flv,ogg,wav,mp3,flac,aac,aiff,w64,caf,dv,gif,h264,hevc,ape,amr,rm"
RAW_EXT = {".cr2", ".cr3", ".nef", ".arw", ".dng", ".raf", ".orf", ".rw2", ".pef", ".srw", ".raw"}
PICS = "image2,png_pipe,jpeg_pipe,tiff_pipe,webp_pipe,psd_pipe,bmp_pipe,gif,mov"
WIN, MAC = sys.platform == "win32", sys.platform == "darwin"
FLAGS = {"creationflags": 0x08000000 | 0x00004000} if WIN else {}          # no console window, below-normal priority


class MediaError(RuntimeError):
    pass


def src_opts(src: str) -> list[str]:
    if src.startswith("https://"):
        return ["-protocol_whitelist", "https,tls,tcp,http,httpproxy", "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5",
                "-rw_timeout", "20000000"]
    return ["-protocol_whitelist", "file"]


class Streams:
    def __init__(self, root: Path, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe", hw: str | None = None, most: int = 4, keep_gb: float = 8):
        self.root, self.ff, self.fp, self.hw, self.most, self.keep = Path(root), ffmpeg, ffprobe, hw, most, keep_gb * 1e9
        self.items: dict[str, dict] = {}
        self.procs: list[dict] = []
        self.lock, self.shots = threading.RLock(), threading.Semaphore(2)
        self._reaper = False

    # -------------------------------------------------------------- opening
    def probe(self, src: str) -> dict:
        try:
            r = subprocess.run([self.fp, "-v", "error", *src_opts(src), "-format_whitelist", MEDIA, "-show_streams", "-show_format", "-of", "json", src],
                               capture_output=True, timeout=40, stdin=subprocess.DEVNULL, **FLAGS)
            d = json.loads(r.stdout.decode("utf-8", "replace") or "{}")
        except (subprocess.TimeoutExpired, ValueError, OSError) as e:
            raise MediaError("Не получилось прочитать видео") from e
        st = d.get("streams") or []
        v = next((s for s in st if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")), None)
        a = next((s for s in st if s.get("codec_type") == "audio"), None)
        if not v and not a:
            raise MediaError("В этом файле нет видео, которое VG умеет показать")
        w, h = int((v or {}).get("width") or 0), int((v or {}).get("height") or 0)
        rot = next((x.get("rotation") for x in (v or {}).get("side_data_list") or [] if "rotation" in x), 0) or 0
        if abs(int(rot)) % 180 == 90:
            w, h = h, w
        try:
            n, m = (v or {}).get("avg_frame_rate", "0/1").split("/")
            fps = float(n) / float(m) if float(m) else 0.0
        except ValueError:
            fps = 0.0
        dur = 0.0
        for x in ((v or a).get("duration"), (d.get("format") or {}).get("duration")):
            try:
                dur = float(x)
                break
            except (TypeError, ValueError):
                pass
        if dur <= 0:
            raise MediaError("У видео не указана длина, открой его в плеере")
        return {"dur": dur, "w": w, "h": h, "fps": round(fps, 3), "vcodec": (v or {}).get("codec_name") or "", "acodec": (a or {}).get("codec_name") or "",
                "pix": (v or {}).get("pix_fmt") or "", "trc": (v or {}).get("color_transfer") or "", "size": int((d.get("format") or {}).get("size") or 0)}

    def open(self, key: str, src: str, who: str = "") -> dict:
        """key = the same file at the same moment (path, size, time): its ready pieces are used again."""
        with self.lock:
            it = self.items.get(key)
        if not it:
            info = self.probe(src)
            it = {"key": key, "info": info, "who": set(), "seen": time.time(), "dir": self.root / key, "soft": False}
            it["dir"].mkdir(parents=True, exist_ok=True)
            with self.lock:
                it = self.items.setdefault(key, it)
        it["src"], it["seen"] = src, time.time()                             # a cloud's link is new every time
        it["who"].add(who)
        self._reap()
        return {"id": key, **it["info"], "q": self.sizes(it)}

    def get(self, key: str, who: str | None = None) -> dict:
        it = self.items.get(key)
        if not it or (who is not None and who not in it["who"]):
            raise KeyError(key)
        it["seen"] = time.time()
        return it

    def sizes(self, it: dict) -> list[int]:
        i = it["info"]
        if not i["vcodec"]:
            return [0]                                                        # sound only
        side = min(i["w"], i["h"]) or 720
        return [q for q in RATES if q <= side * 1.1] or [360]

    def rate(self, it: dict, q: int) -> int:
        return round(RATES.get(q, 128) * (1.4 if it["info"]["fps"] > 31 and q >= 720 else 1))

    # -------------------------------------------------------------- playlists
    def master(self, key: str, who=None) -> str:
        it = self.get(key, who)
        i, out = it["info"], ["#EXTM3U", "#EXT-X-VERSION:3"]
        side = min(i["w"], i["h"]) or 1
        for q in self.sizes(it):
            k = min(1, q / side) if q else 0
            res = f",RESOLUTION={round(i['w'] * k / 2) * 2}x{round(i['h'] * k / 2) * 2}" if q else ""
            out += [f"#EXT-X-STREAM-INF:BANDWIDTH={(self.rate(it, q) + 160) * 1100}{res}", f"{q}/index.m3u8"]
        return "\n".join(out) + "\n"

    def playlist(self, key: str, who=None) -> str:
        d = self.get(key, who)["info"]["dur"]
        n = max(1, math.ceil((d - 0.08) / SEG))
        out = ["#EXTM3U", "#EXT-X-VERSION:3", f"#EXT-X-TARGETDURATION:{SEG + 1}", "#EXT-X-MEDIA-SEQUENCE:0", "#EXT-X-PLAYLIST-TYPE:VOD"]
        for k in range(n):
            out += [f"#EXTINF:{min(SEG, d - k * SEG):.3f},", f"{k}.ts"]
        return "\n".join([*out, "#EXT-X-ENDLIST"]) + "\n"

    # -------------------------------------------------------------- pieces
    def _cmd(self, it: dict, q: int, n: int, out: Path, soft: bool) -> list[str]:
        i, src = it["info"], it["src"]
        c = [self.ff, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *src_opts(src), "-format_whitelist", MEDIA]
        if q and not soft:
            c += ["-hwaccel", {"nvenc": "cuda"}.get(self.hw or "", "auto")]
        c += ["-readrate", "6", "-readrate_initial_burst", "40", "-ss", str(n * SEG), "-i", src, "-sn", "-dn", "-map_metadata", "-1"]
        if q:
            f = []
            if i["fps"] > 31 and q < 720:
                f.append(f"fps={i['fps'] / 2:.3f}")
            up = i["w"] >= i["h"]
            f.append(f"scale=-2:'min(ih,{q})'" if up else f"scale='min(iw,{q})':-2")
            if i["trc"] in ("smpte2084", "arib-std-b67") and self._has("zscale"):          # HDR of a phone: normal colours on any screen
                f.append("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv")
            f.append("format=yuv420p")
            r = self.rate(it, q)
            c += ["-map", "0:v:0", "-vf", ",".join(f), "-force_key_frames", f"expr:gte(t,n_forced*{SEG})"]
            hw = None if soft else self.hw
            if hw == "nvenc":
                c += ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-forced-idr", "1"]
            elif hw == "videotoolbox":
                c += ["-c:v", "h264_videotoolbox", "-realtime", "1"]
            else:
                c += ["-c:v", "libx264", "-preset", "veryfast", "-sc_threshold", "0"]
            c += ["-profile:v", "high", "-b:v", f"{r}k", "-maxrate", f"{round(r * 1.4)}k", "-bufsize", f"{r * 2}k"]
        return c + ["-map", "0:a:0?", "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-ar", "48000", "-output_ts_offset", str(n * SEG), "-f", "hls",
                    "-hls_time", str(SEG), "-hls_list_size", "0", "-hls_segment_type", "mpegts", "-hls_flags", "temp_file", "-start_number", str(n),
                    "-hls_segment_filename", str(out / "%d.ts"), str(out / f"run{n}.m3u8")]

    _filters: dict[str, bool] = {}

    def _has(self, name: str) -> bool:
        if name not in self._filters:
            try:
                r = subprocess.run([self.ff, "-hide_banner", "-filters"], capture_output=True, timeout=15, stdin=subprocess.DEVNULL, **FLAGS)
                self._filters[name] = f" {name} ".encode() in r.stdout
            except (OSError, subprocess.TimeoutExpired):
                return False
        return self._filters[name]

    @staticmethod
    def _made(p: dict) -> int:
        """The last piece this ffmpeg has finished."""
        while True:
            try:
                if (p["dir"] / f"{p['cur'] + 1}.ts").stat().st_mtime < p["at"] - 1:
                    return p["cur"]                                           # an old piece from another run
            except OSError:
                return p["cur"]
            p["cur"] += 1

    def _kill(self, p: dict) -> None:
        try:
            p["proc"].kill()
            p["proc"].wait(5)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if p in self.procs:
            self.procs.remove(p)

    def segment(self, key: str, q: int, n: int, who=None, wait: float = 30) -> Path:
        it = self.get(key, who)
        if q not in self.sizes(it) or not 0 <= n < math.ceil(it["info"]["dur"] / SEG) + 1:
            raise KeyError(n)
        d = it["dir"] / str(q)
        f, end = d / f"{n}.ts", time.time() + wait
        mine = None
        while time.time() < end:
            if f.exists() and not (mine and self._made(mine) < n and mine["start"] <= n and mine["proc"].poll() is None):
                for p in self.procs:
                    if p["dir"] == d and p["start"] <= n:
                        p["asked"], p["seen"] = max(p["asked"], n), time.time()
                return f
            with self.lock:
                p = next((p for p in self.procs if p["dir"] == d and p["start"] <= n <= self._made(p) + 2), None)
                if p and p["proc"].poll() is not None:                        # it has ended without this piece
                    err = p["log"].read_text("utf-8", "replace")[-400:] if p["log"].exists() else ""
                    code = p["proc"].returncode
                    self._kill(p)
                    if f.exists():
                        continue
                    if code and not it["soft"]:                               # the video card refused: once more on the processor
                        it["soft"] = True
                        continue
                    if code:
                        raise MediaError("Не получилось показать это видео" + (": " + err.strip().splitlines()[-1][:140] if err.strip() else ""))
                    raise KeyError(n)                                         # past the real end
                if not p:
                    p = self._run(it, q, n, d)
                if p:
                    mine = p
                    p["seen"], p["asked"] = time.time(), max(p["asked"], n)
            time.sleep(0.08)
        raise MediaError("Видео не успевает подготовиться")

    def _run(self, it: dict, q: int, n: int, d: Path) -> dict | None:
        live = [p for p in self.procs if p["proc"].poll() is None]
        same = [p for p in live if p["dir"] == d]
        if len(same) >= 2 or len(live) >= self.most:
            old = min(same if len(same) >= 2 else live, key=lambda p: p["seen"])
            if time.time() - old["seen"] < (1.5 if old in same else 8):
                return None                                                   # everybody is watching: wait for a free place
            self._kill(old)
        d.mkdir(parents=True, exist_ok=True)
        logf = d / f"run{n}.log"
        with open(logf, "wb") as e:
            pr = subprocess.Popen(self._cmd(it, q, n, d, it["soft"]), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=e, **FLAGS)
        p = {"proc": pr, "dir": d, "start": n, "cur": n - 1, "asked": n, "seen": time.time(), "at": time.time(), "log": logf}
        self.procs.append(p)
        return p

    def frame(self, key: str, t: float, who=None) -> Path:
        """A small picture of a moment (for the time line)."""
        it = self.get(key, who)
        i = it["info"]
        if not i["vcodec"]:
            raise KeyError(key)
        step = max(1.0, i["dur"] / 120)
        k = int(max(0, min(t, i["dur"] - 0.2)) / step)
        f = it["dir"] / f"t{k}.jpg"
        if not f.exists():
            with self.shots:
                if not f.exists():
                    shot(self.ff, it["src"], f, k * step, 132)
        return f

    # -------------------------------------------------------------- order
    def _reap(self) -> None:
        with self.lock:
            if self._reaper:
                return
            self._reaper = True
        threading.Thread(target=self._reap_loop, daemon=True, name="vstream-reap").start()

    def _reap_loop(self) -> None:
        idle = 0
        while idle < 6:
            time.sleep(5)
            with self.lock:
                for p in list(self.procs):
                    if time.time() - p["seen"] > 40 or self._made(p) - p["asked"] > 25:
                        self._kill(p)
                idle = 0 if self.procs else idle + 1
        self.prune()
        with self.lock:
            self._reaper = False

    def prune(self) -> None:
        """Old pieces go; the most recently watched files stay while they fit."""
        try:
            ds = sorted((d for d in self.root.iterdir() if d.is_dir()), key=lambda d: -d.stat().st_mtime)
        except OSError:
            return
        total = 0
        for d in ds:
            total += sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
            it = self.items.get(d.name)
            if (total > self.keep or time.time() - d.stat().st_mtime > 5 * 86400) and not (it and time.time() - it["seen"] < 1800):
                shutil.rmtree(d, ignore_errors=True)
                self.items.pop(d.name, None)

    def stop(self) -> None:
        with self.lock:
            for p in list(self.procs):
                self._kill(p)


def shot(ff: str, src: str, dst: Path, t: float, h: int) -> None:
    tmp = dst.with_name(f".{os.getpid()}{threading.get_ident()}.{dst.name}")
    try:
        for at in ([t, 0.0] if t else [0.0]):
            subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *src_opts(src), "-format_whitelist", MEDIA, "-skip_frame", "nokey",
                            "-noaccurate_seek", "-ss", f"{at:.2f}", "-i", src, "-map", "0:v:0", "-frames:v", "1", "-vf", f"scale=-2:'min(ih,{h})',format=yuvj420p",
                            "-q:v", "5", str(tmp)], capture_output=True, timeout=40, stdin=subprocess.DEVNULL, **FLAGS)
            if tmp.exists() and tmp.stat().st_size:
                tmp.replace(dst)
                return
    except (OSError, subprocess.TimeoutExpired):
        pass
    finally:
        tmp.unlink(missing_ok=True)
    raise MediaError("Кадр не получился")


def inner_jpeg(p: Path) -> bytes | None:
    """The camera's own full-size JPEG inside a RAW photo."""
    b, best, i = p.read_bytes(), (0, 0), 0
    while (i := b.find(b"\xff\xd8\xff", i)) >= 0:
        k, ok = i + 2, False
        while k + 4 < len(b) and b[k] == 0xFF:
            m = b[k + 1]
            if m == 0xFF:
                k += 1
                continue
            if m in (0xC3, 0x00) or 0xD0 <= m <= 0xD9:                          # C3 = the lossless sensor data itself
                break
            if m == 0xDA:
                ok = True
                break
            k += 2 + int.from_bytes(b[k + 2:k + 4], "big")
        e = b.find(b"\xff\xd9", k) if ok else -1
        if e > 0:
            if e + 2 - i > best[1] - best[0]:
                best = (i, e + 2)
            i = e + 2
        else:
            i += 3
    return b[best[0]:best[1]] if best[1] - best[0] > 20_000 else None


def picture(ff: str, src: Path, dst: Path, side: int) -> None:
    """Any photo -> a JPEG no bigger than side."""
    ext = src.suffix.lower()
    tmp = dst.with_name(f".{os.getpid()}{threading.get_ident()}.{dst.name}")
    data = inner_jpeg(src) if ext in RAW_EXT else None
    if ext in RAW_EXT and data is None:
        raise MediaError("В этом RAW нет готового снимка")
    vf = f"scale='min(iw,{side})':'min(ih,{side})':force_original_aspect_ratio=decrease,format=yuvj420p"
    box = None
    try:
        if data is not None or "%" in str(src):                              # «100%d.jpg» would mean a sequence to ffmpeg
            box = Path(tempfile.mkdtemp(prefix="vgpic"))
            p = box / ("i.jpg" if data is not None else "i" + ext)
            p.write_bytes(data) if data is not None else shutil.copyfile(src, p)
        else:
            p = src
        if MAC and data is None:                                             # the system knows every photo format
            r = subprocess.run(["/usr/bin/sips", "-s", "format", "jpeg", "-s", "formatOptions", "82", "-Z", str(side), str(p), "--out", str(tmp)], capture_output=True, timeout=60)
        if not tmp.exists() or not tmp.stat().st_size:
            r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-protocol_whitelist", "file", "-format_whitelist", PICS, "-i", str(p),
                                "-frames:v", "1", "-vf", vf, "-q:v", "3", str(tmp)], capture_output=True, timeout=60, stdin=subprocess.DEVNULL, **FLAGS)
        if not tmp.exists() or not tmp.stat().st_size:
            raise MediaError("Эту картинку не получилось открыть")
        tmp.replace(dst)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise MediaError("Эту картинку не получилось открыть") from e
    finally:
        tmp.unlink(missing_ok=True)
        if box:
            shutil.rmtree(box, ignore_errors=True)
