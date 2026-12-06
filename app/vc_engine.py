"""VC (Voice Cleaner) engine — runs in the worker venv (~/VG/.venv-vc), never in the VG UI process.

analyze(path)  -> measurements of the recording (noise floor, SNR, reverb, level spread, peaks, sibilance, hum, clicks,
                  breaths, background voices) + per-file automatic settings with the reasons («что решил VC»).
process(path)  -> cleaned WAV, sample-exact (same sample rate and the same number of samples as the source track),
                  streamed in blocks so a 1.5 h podcast never sits in memory.

Chain (48 kHz inside):  de-hum (notches at the detected 50/60 Hz harmonics) -> de-click -> DeepFilterNet3 (neural noise
removal; the slider limits its attenuation) -> neural de-reverb (Mel-RoFormer, optional, blended) -> breaths / background
expander -> voice EQ (depth / clarity) -> de-esser (LR4 split band) -> leveler (offline gain curve from the analysis) -> peak compressor ->
loudness (2-pass, EBU R128 K-weighting + gating) -> limiter (-1 dBFS).
Settings are 0..100 (UI sliders); `strength` scales all of them."""
from __future__ import annotations

import json
import math
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import soxr
from scipy import signal
from scipy.ndimage import maximum_filter1d, median_filter, uniform_filter1d

SR = 48000
ASR = 32000                         # analysis rate
BLOCK_S = 10.0                      # streaming block
FFMPEG = os.environ.get("VC_FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("VC_FFPROBE", "ffprobe")
SLIDERS = ("noise", "reverb", "breaths", "tech", "level", "peaks", "deess", "depth", "clarity", "density")
DEFAULT_LUFS = -16.0
EPS = 1e-10


class Cancelled(Exception):
    pass


def db(x):
    return 10.0 * np.log10(np.maximum(x, EPS))


# ------------------------------------------------------------------------------------------------ I/O
def probe(path: str) -> dict:
    out = subprocess.run([FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", path],
                         capture_output=True, text=True, timeout=60)
    j = json.loads(out.stdout or "{}")
    a = next((s for s in j.get("streams", []) if s.get("codec_type") == "audio"), None)
    v = next((s for s in j.get("streams", []) if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), None)
    if not a:
        raise RuntimeError("В файле нет звуковой дорожки")
    dur = float(a.get("duration") or (j.get("format") or {}).get("duration") or 0)
    return {"sr": int(a.get("sample_rate") or SR), "ch": int(a.get("channels") or 1), "dur": dur, "video": bool(v),
            "codec": a.get("codec_name"), "vcodec": v.get("codec_name") if v else None,
            "format": (j.get("format") or {}).get("format_name", "")}


class Reader:
    """ffmpeg -> float32 blocks (ch, n) at the native rate (or `sr`)."""

    def __init__(self, path: str, ch: int, sr: int, start: float = 0.0, dur: float | None = None):
        args = [FFMPEG, "-v", "error", "-nostdin"]
        if start > 0:
            args += ["-ss", f"{start:.6f}"]
        args += ["-i", path]
        if dur is not None:
            args += ["-t", f"{dur:.6f}"]
        args += ["-map", "0:a:0", "-f", "f32le", "-acodec", "pcm_f32le", "-ac", str(ch), "-ar", str(sr), "-"]
        self.ch, self.sr = ch, sr
        self.p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)

    def read(self, frames: int) -> np.ndarray | None:
        need = frames * self.ch * 4
        buf = bytearray()
        while len(buf) < need:
            b = self.p.stdout.read(need - len(buf))
            if not b:
                break
            buf += b
        n = len(buf) // (4 * self.ch)
        if n == 0:
            return None
        return np.frombuffer(bytes(buf[: n * 4 * self.ch]), dtype=np.float32).reshape(n, self.ch).T.copy()

    def close(self):
        try:
            self.p.stdout.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.p.kill()
        except Exception:  # noqa: BLE001
            pass
        self.p.wait()


# ------------------------------------------------------------------------------------------------ analysis
def _hum(psd: np.ndarray, freqs: np.ndarray) -> dict:
    best = {"f0": None, "db": 0.0, "harm": []}
    df_ = freqs[1] - freqs[0]
    for f0 in (50.0, 60.0):
        proms = []
        for k in range(1, 11):
            f = f0 * k
            if f > 1000:
                break
            i = int(round(f / df_))
            pk = psd[max(0, i - 1): i + 2].max()
            nb = np.r_[psd[max(0, i - 12): max(0, i - 4)], psd[i + 5: i + 13]]
            proms.append(db(pk) - db(np.median(nb)) if len(nb) else 0.0)
        strong = [k + 1 for k, p in enumerate(proms) if p > 8.0]
        score = sum(max(0.0, p - 6.0) for p in proms)
        if len(strong) >= 2 and score > best.get("score", 0):
            best = {"f0": f0, "db": round(float(max(proms)), 1), "harm": strong, "score": score}
    best.pop("score", None)
    return best


def _voicing(x8: np.ndarray, frame: int = 320, hop: int = 80) -> np.ndarray:
    """Normalized autocorrelation peak (60..400 Hz) per 10 ms hop at 8 kHz: ~1 voiced, ~0 noise."""
    if len(x8) < frame:
        return np.zeros(0), np.zeros(0)
    n = 1 + (len(x8) - frame) // hop
    idx = np.arange(frame)[None, :] + hop * np.arange(n)[:, None]
    fr = x8[idx] * np.hanning(frame)[None, :]
    fr = fr - fr.mean(1, keepdims=True)
    F = np.fft.rfft(fr, 1024)
    ac = np.fft.irfft(np.abs(F) ** 2, 1024)[:, :frame]
    lo, hi = 8000 // 400, 8000 // 60
    pk = ac[:, lo:hi].max(1)
    lag = lo + ac[:, lo:hi].argmax(1)
    return pk / np.maximum(ac[:, 0], EPS), 8000.0 / lag


def analyze(path: str, info: dict | None = None, progress=None, cancelled=None) -> dict:
    info = info or probe(path)
    C = max(1, min(info["ch"], 2))
    rd = Reader(path, C, ASR)
    hop, win = ASR // 100, ASR // 50                    # 10 ms hop, 20 ms window
    hp = signal.butter(2, 60, "hp", fs=ASR, output="sos")
    hpc = signal.butter(4, 6000, "hp", fs=ASR, output="sos")
    zi = [signal.sosfilt_zi(hp) * 0 for _ in range(C)]
    zic = [signal.sosfilt_zi(hpc) * 0 for _ in range(C)]
    lev, sib, mid, low, flat, voic, f0s = ([[] for _ in range(C)] for _ in range(7))
    clicks = [0] * C
    psd_acc = np.zeros(16385)
    f = np.fft.rfftfreq(32768, 1 / ASR)
    psd_n = 0
    peak = np.zeros(C)
    n_tot = 0
    corr_num = corr_a = corr_b = 0.0
    tails = [np.zeros(0) for _ in range(C)]
    total = max(1.0, info["dur"] * ASR)
    window = np.hanning(win)
    freqs = np.fft.rfftfreq(win, 1 / ASR)
    b_low = (freqs >= 80) & (freqs < 250)
    b_mid = (freqs >= 2000) & (freqs < 5000)        # presence
    b_sib = (freqs >= 4500) & (freqs < 10000)
    b_flat = (freqs >= 300) & (freqs < 8000)
    wave = []
    while True:
        if cancelled and cancelled():
            rd.close()
            raise Cancelled()
        x = rd.read(int(ASR * 30))
        if x is None:
            break
        n_tot += x.shape[1]
        peak = np.maximum(peak, np.abs(x).max(1))
        if C == 2:
            corr_num += float(np.dot(x[0], x[1])); corr_a += float(np.dot(x[0], x[0])); corr_b += float(np.dot(x[1], x[1]))
        m = x.mean(0)
        wave.append(np.abs(m[: len(m) // 320 * 320]).reshape(-1, 320).max(1) if len(m) >= 320 else np.abs(m[:1]))
        if len(m) >= 32768:
            f, p = signal.welch(m, ASR, nperseg=32768, noverlap=16384)
            psd_acc += p; psd_n += 1
        for c in range(C):
            y, zi[c] = signal.sosfilt(hp, x[c], zi=zi[c])
            yy = np.r_[tails[c], y]
            nf = 1 + (len(yy) - win) // hop if len(yy) >= win else 0
            tails[c] = yy[nf * hop:] if nf > 0 else yy
            if nf > 0:
                idx = np.arange(win)[None, :] + hop * np.arange(nf)[:, None]
                fr = yy[idx]
                lev[c].append(db(np.mean(fr ** 2, 1)))
                S = np.abs(np.fft.rfft(fr * window, axis=1)) ** 2
                tot = S.sum(1) + EPS
                sib[c].append(db(S[:, b_sib].sum(1) / tot))
                mid[c].append(db(S[:, b_mid].sum(1) / tot))
                low[c].append(db(S[:, b_low].sum(1) / tot))
                Sf = S[:, b_flat] + EPS
                flat[c].append(np.exp(np.mean(np.log(Sf), 1)) / np.mean(Sf, 1))
                x8 = signal.resample_poly(yy[: (nf - 1) * hop + win], 1, 4)
                v, f0v = _voicing(x8)
                v = np.pad(v, (0, max(0, nf - len(v))))[:nf]
                f0v = np.pad(f0v, (0, max(0, nf - len(f0v))))[:nf]
                voic[c].append(v)
                f0s[c].append(f0v)
            # clicks: 1 ms energy of the >6 kHz band 18 dB over its 31 ms local median, at most 3 ms wide
            hc, zic[c] = signal.sosfilt(hpc, x[c], zi=zic[c])
            k = len(hc) // 32
            if k > 40:
                e = db(np.mean(hc[: k * 32].reshape(k, 32) ** 2, 1))
                med = median_filter(e, 15, mode="nearest")
                left = np.r_[np.full(9, 1e3), med[:-9]]          # 15 ms before (centre 9 ms back)
                right = np.r_[med[9:], np.full(9, 1e3)]          # 15 ms after
                fr_ = hc[: k * 32].reshape(k, 32)
                crest = np.abs(fr_).max(1) / np.sqrt(np.mean(fr_ ** 2, 1) + EPS)
                hit = (e - np.maximum(left, right) > 15) & (e > -62) & (crest > 3.2)
                if hit.any():
                    lab = np.diff(np.r_[0, hit.astype(np.int8), 0])
                    st, en = np.where(lab == 1)[0], np.where(lab == -1)[0]
                    clicks[c] += int(np.sum((en - st) <= 3))
        if progress:
            progress(min(0.99, n_tot / total))
    rd.close()
    if n_tot == 0:
        raise RuntimeError("Звуковая дорожка пустая")
    dur = n_tot / ASR
    psd = psd_acc / max(1, psd_n) if psd_n else None
    chans = []
    for c in range(C):
        L = np.concatenate(lev[c]) if lev[c] else np.full(1, -120.0)
        cat = lambda q: np.concatenate(q[c]) if q[c] else L * 0  # noqa: E731
        chans.append(_chan_stats(L, cat(sib), cat(low), cat(flat), cat(voic), clicks[c], dur, cat(mid), cat(f0s)))
    hum = _hum(psd, f) if psd is not None else {"f0": None, "db": 0.0, "harm": []}
    corr = corr_num / math.sqrt(max(EPS, corr_a * corr_b)) if C == 2 else 1.0
    w = np.concatenate(wave) if wave else np.zeros(1)
    pts = 2400
    if len(w) > pts:
        w = w[: len(w) // pts * pts].reshape(pts, -1).max(1)
    main = max(chans, key=lambda s: s["speech_db"])
    bw = None
    if psd is not None:
        pdb = db(psd)
        ref = np.percentile(pdb[(f > 200) & (f < 3000)], 90)
        above = np.where((pdb > ref - 55) & (f > 2000))[0]
        bw = float(f[above[-1]]) if len(above) else None
    res = {
        "dur": dur, "sr": info["sr"], "ch": info["ch"], "proc_ch": C, "dual_mono": bool(C == 2 and corr > 0.985),
        "corr": round(float(corr), 3), "peak_db": round(float(20 * np.log10(max(EPS, peak.max()))), 1),
        "hum": hum, "bandwidth_hz": round(bw) if bw else None, "chans": chans, "wave": [round(float(v), 4) for v in w],
        **{k: main[k] for k in ("noise_db", "speech_db", "snr_db", "rt60", "lra_db", "sib_db", "low_db", "pres_db", "f0_hz", "clicks_min",
                                "breaths_min", "bg_pct")},
    }
    res["crest_db"] = round(res["peak_db"] - res["speech_db"], 1)
    res["auto"], res["reasons"] = auto_params(res, "natural")
    res["auto_podcast"], res["reasons_podcast"] = auto_params(res, "podcast")
    # per style / engine / force variants (the VG side only picks one; it has no numpy stack of its own)
    res["autos"] = {f"{st}:{en}:{int(fo)}": dict(zip(("p", "why"), auto_params(res, st, en, fo)))
                    for st in ("natural", "podcast") for en in ENGINES for fo in (False, True)}
    if progress:
        progress(1.0)
    return res


def _chan_stats(L, sib, low, flat, voic, clicks, dur, pres=None, f0=None) -> dict:
    """L: 10 ms frame levels (dBFS), per-frame features."""
    valid = L > -110
    Lv = L[valid] if valid.any() else L
    noise = float(np.percentile(Lv, 10))
    p95 = float(np.percentile(Lv, 95))
    act = L > max(noise + 10, p95 - 30)
    speech = float(np.median(L[act])) if act.any() else p95
    loud = L > speech - 12                     # main voice (not quieter background)
    # short-term (3 s) level spread over speech
    st = []
    n3 = 300
    for i in range(0, len(L) - n3, 100):
        seg = L[i:i + n3]
        a = seg > speech - 15
        if a.mean() > 0.3:
            st.append(db(np.mean(10 ** (seg[a] / 10))))
    lra = float(np.percentile(st, 95) - np.percentile(st, 10)) if len(st) > 5 else 0.0
    # reverb: how fast the energy can fall after the voice stops. Dry speech has some very steep drops (stops, word ends);
    # a room puts a floor under the decay rate, so the steepest decays (10th percentile) estimate RT60.
    sm = L
    slopes = []
    i = 1
    lim = len(sm) - 50
    floor = max(noise + 8, speech - 50)
    while i < lim:
        if sm[i - 1] > speech - 6 and sm[i] < sm[i - 1] - 0.5:
            seg = sm[i - 1: i + 50]
            stop = np.where(seg < floor)[0]
            j = int(stop[0]) if len(stop) else 50
            drop = seg[0] - seg[min(j, len(seg) - 1)]
            if j >= 3 and drop > 12:
                y = seg[:j]
                k = np.polyfit(np.arange(len(y)) * 0.01, y, 1)[0]
                slopes.append(k)
            i += max(j, 5)
        else:
            i += 1
    rt60 = float(np.clip(60.0 / -np.percentile(slopes, 10), 0.05, 2.0)) if len(slopes) >= 8 else None
    sib_db = float(np.percentile(sib[loud], 90)) if loud.any() else -30.0
    low_db = float(np.median(low[loud])) if loud.any() else -10.0
    # breaths: unvoiced, noise-like, 12..40 dB under the voice, 150..900 ms, next to speech
    br = (voic < 0.35) & (flat > 0.25) & (L > speech - 40) & (L < speech - 10) & (L > noise + 6)
    breaths = 0
    if br.any():
        lab = np.diff(np.r_[0, br.astype(np.int8), 0])
        st_, en_ = np.where(lab == 1)[0], np.where(lab == -1)[0]
        for s0, e0 in zip(st_, en_):
            if 15 <= e0 - s0 <= 90:
                near = act[max(0, s0 - 100): s0].any() or act[e0: e0 + 100].any()
                breaths += int(near)
    # background voices: voiced frames clearly under the main voice
    bg = (voic > 0.5) & (L < speech - 14) & (L > noise + 8)
    bg_pct = float(100.0 * bg.sum() / max(1, (L > noise + 8).sum()))
    return {"noise_db": round(noise, 1), "speech_db": round(speech, 1), "snr_db": round(speech - noise, 1),
            "pres_db": round(float(np.median(pres[loud])) if pres is not None and loud.any() else -14.0, 1),
            "f0_hz": round(float(np.median(f0[loud & (voic > 0.6)])) if f0 is not None and (loud & (voic > 0.6)).sum() > 20 else 0.0),
            "rt60": round(rt60, 2) if rt60 is not None else None, "lra_db": round(lra, 1), "sib_db": round(sib_db, 1), "low_db": round(low_db, 1),
            "clicks_min": round(clicks / max(dur / 60, 1e-3), 1), "breaths_min": round(breaths / max(dur / 60, 1e-3), 1),
            "bg_pct": round(bg_pct, 1), "_L": L}


def _lerp(x, xs, ys):
    return float(np.interp(x, xs, ys))


ENGINES = ("dfn3", "inworld")


def _noise_auto(a: dict, style: str, engine: str, force: bool) -> tuple[int, str]:
    """The denoise amount (slider %) and its reason for this recording and engine.

    DeepFilterNet3: skipped on clean recordings (it can sound robotic on them), the amount grows as SNR drops.
    Inworld Voice Isolator: gentler on the voice, so it is used on a bit noisier-than-clean files too, and it
    has no attenuation limit of its own — the slider becomes a dry/wet mix (see _neural_fns).
    force=True (the user picked the engine explicitly and asked not to skip): never skip, even on clean files.
    """
    snr = a["snr_db"]
    head = f"Шум {a['noise_db']:.0f} дБ, речь {a['speech_db']:.0f} дБ (SNR {snr:.0f} дБ)"
    if engine == "inworld":
        v = round(_lerp(snr, [8, 15, 25, 32, 38, 44], [100, 100, 90, 60, 0, 0]))
        name = "Inworld"
        if force:
            return 100, f"{head} → {name} включён принудительно, на полную"
    else:
        name = "шумодав"
        if style == "podcast":
            v = round(_lerp(snr, [8, 15, 25, 35, 45, 60], [100, 85, 65, 45, 28, 18]))
        else:
            # skip DeepFilterNet on already-clean speech (it rewrites harmonics and can sound robotic)
            v = round(_lerp(snr, [8, 15, 22, 28, 32, 40], [85, 55, 32, 15, 0, 0]))
        if force:
            v = max(v, 45)                  # mild on clean files: ~10 dB limit + dry mix
            return v, f"{head} → DeepFilterNet3 включён принудительно, мягко ({v}%)"
    if v == 0:
        return 0, f"{head} — запись уже чистая, нейросеть не включаю"
    return v, f"{head} → " + (f"{name} {v}%" if engine == "inworld" else f"шумодав {v}%" + (" (мягко, с потолком)" if style != "podcast" else ""))


def auto_params(a: dict, style: str = "natural", engine: str = "dfn3", force: bool = False) -> tuple[dict, list]:
    """Per-file slider values + human-readable reasons.

    style='natural' (the default): clean, uncoloured voice — skip the neural denoiser on already-clean
    recordings, no 'radio' EQ or saturation. style='podcast': the 'ideal podcast' colouring.
    engine: 'dfn3' | 'inworld' (the denoiser); force: use it even on clean recordings.
    """
    p, why = {}, []
    snr = a["snr_db"]
    p["noise"], r_ = _noise_auto(a, style, engine, force)
    why.append(r_)
    rt = a["rt60"]
    if rt is None:
        p["reverb"] = 30
        why.append("Эхо комнаты оценить не вышло (мало чистых пауз) → убрать реверберацию 30%")
    else:
        p["reverb"] = round(_lerp(rt, [0.18, 0.3, 0.45, 0.7, 1.0], [0, 25, 45, 60, 70]))
        why.append(f"Эхо комнаты: RT≈{rt:.2f} с → " + (f"убрать реверберацию {p['reverb']}%" if p["reverb"] else "почти сухо, не трогаю"))
    if engine == "inworld" and p.get("reverb", 0):
        old = p["reverb"]
        p["reverb"] = round(old * 0.5)              # the model itself removes much of the late room tail
        why[-1] = why[-1].replace(f"{old}%", f"{p['reverb']}%") + " (Inworld уже убирает хвост — вдвое мягче)"
    if style != "podcast" and (rt is None or (rt is not None and rt < 0.35)):
        if p.get("reverb", 0):
            p["reverb"] = 0
            why[-1] = (f"Эхо комнаты: RT≈{rt:.2f} с — лёгкое, естественное, не трогаю" if rt is not None
                       else "Эхо комнаты оценить не вышло — в натуральном режиме не трогаю")
    if style == "podcast":
        b = 30 + (20 if a["breaths_min"] > 6 else 0) + (20 if a["bg_pct"] > 5 else 0)
    else:
        b = 0 if a["breaths_min"] < 4 and a["bg_pct"] < 5 else 20 + (15 if a["breaths_min"] > 6 else 0) + (15 if a["bg_pct"] > 5 else 0)
    p["breaths"] = b
    why.append(f"Вздохи ≈{a['breaths_min']:.0f}/мин, фоновые голоса/звуки {a['bg_pct']:.0f}% → " +
               ("не трогаю" if b == 0 else f"приглушить {b}%"))
    t = 20
    if a["hum"].get("f0"):
        t = max(t, 65)
        why.append(f"Гул {a['hum']['f0']:.0f} Гц (гармоники {', '.join(map(str, a['hum']['harm'][:6]))}) → режекция")
    if a["clicks_min"] > 10:
        t = max(t, round(_lerp(a["clicks_min"], [10, 40, 120], [40, 60, 80])))
    why.append(f"Щелчки ≈{a['clicks_min']:.0f}/мин → техно-шумы {t}%")
    p["tech"] = t
    p["level"] = round(_lerp(a["lra_db"], [3, 6, 10, 15], [35, 45, 65, 80]))
    why.append(f"Перепады громкости {a['lra_db']:.0f} дБ → выравнивание {p['level']}%")
    p["peaks"] = round(_lerp(a["crest_db"], [12, 16, 20, 26], [30, 45, 60, 75]))
    why.append(f"Пики {a['peak_db']:.1f} дБFS (на {a['crest_db']:.0f} дБ выше речи) → де-пик {p['peaks']}%")
    if style == "podcast":
        p["deess"] = round(_lerp(a["sib_db"], [-20, -14, -9, -5], [10, 20, 50, 80]))
    else:
        p["deess"] = round(_lerp(a["sib_db"], [-20, -14, -9, -5], [8, 16, 28, 35]))
    why.append(f"Сибилянты {a['sib_db']:.0f} дБ → де-эссер {p['deess']}%")
    # voice enhancement ("radio" sound) — only the Подкаст preset; «Натуральный» leaves the voice uncoloured
    f0 = a.get("f0_hz") or 0
    d = _lerp(a["low_db"], [-16, -11, -7, -4], [60, 50, 35, 20])
    if f0 > 170:
        d *= 0.7                                  # higher voice: a big low shelf only adds boom
    elif 0 < f0 < 105:
        d *= 0.8                                  # already deep: keep mud away
    p["depth"] = round(d)
    voice = (f"голос ~{f0:.0f} Гц, " if f0 else "")
    why.append(f"Глубина: {voice}низ {a['low_db']:.0f} дБ → {p['depth']}%")
    c = _lerp(a.get("pres_db", -14), [-22, -16, -11, -7], [65, 50, 35, 20])
    if a.get("bandwidth_hz") and a["bandwidth_hz"] < 9000:
        c = min(c, 30)                            # no real highs: "air" would lift only hiss
    p["clarity"] = round(c)
    why.append(f"Чёткость: присутствие 2–5 кГц {a.get('pres_db', -14):.0f} дБ → {p['clarity']}%")
    p["density"] = round(_lerp(a["crest_db"], [12, 16, 20, 26], [25, 33, 42, 50]))
    why.append(f"Плотность (радио-компрессия) → {p['density']}%")
    if style != "podcast":
        p["depth"] = p["clarity"] = p["density"] = 0
        # drop the three radio reasons and replace with one line
        why = [w for w in why if not w.startswith(("Глубина:", "Чёткость:", "Плотность"))]
        why.append("Без окраски голоса (без «радио»-эквалайзера и сатурации)")
    if a.get("bandwidth_hz") and a["bandwidth_hz"] < 9000:
        why.append(f"Полоса записи до {a['bandwidth_hz'] / 1000:.1f} кГц — узкая (телефон/сжатие), чудес по верхам не будет")
    p["strength"] = 100
    p["lufs"] = DEFAULT_LUFS
    return p, why


def leveler_curve(L: np.ndarray, speech: float, amount: float) -> np.ndarray:
    """Offline gain curve (dB, 10 ms frames) toward the median speech level; holds through pauses, never lifts quiet
    background (frames 15 dB+ under the voice don't count), ±(3+9·amount) dB, smoothed over ~1.5 s with lookahead."""
    n = len(L)
    if n == 0 or amount <= 0:
        return np.zeros(n)
    st = db(uniform_filter1d(10 ** (L / 10), 40, mode="nearest"))      # 400 ms
    act = st > speech - 15
    g = np.full(n, np.nan)
    g[act] = speech - st[act]
    if not act.any():
        return np.zeros(n)
    idx = np.arange(n)
    g = np.interp(idx, idx[act], g[act])
    g = median_filter(g, 51, mode="nearest")
    g = uniform_filter1d(g, 150, mode="nearest")
    lim = 3 + 9 * amount
    return np.clip(g * amount, -lim, lim)


# ------------------------------------------------------------------------------------------------ neural
_models: dict = {}
_model_lock = threading.Lock()
MODEL_DIR = Path(os.environ.get("VC_MODEL_DIR", str(Path.home() / "Library/Application Support/VG/models/vc")))


def device():
    import torch
    if os.environ.get("VC_DEVICE"):
        return os.environ["VC_DEVICE"]
    return "mps" if torch.backends.mps.is_available() else "cpu"


def _drop_other(keep: str) -> None:
    """One heavy neural model resident at a time: loading one denoiser unloads the other (called with _model_lock held)."""
    gone = [k for k in list(_models) if k in ("dfn3", "iso") and k != keep]
    for k in gone:
        _models.pop(k, None)
    if gone:
        try:
            import gc
            import torch
            gc.collect()
            if torch.backends.mps.is_available():
                torch.mps.empty_cache()
        except Exception:  # noqa: BLE001
            pass


def _torchaudio_shim() -> None:
    """DeepFilterNet 0.5.6 imports torchaudio.backend.common.AudioMetaData, which newer torchaudio (needed for the
    Inworld model on Apple's GPU, torch >= 2.7) no longer ships."""
    import sys
    import types
    try:
        import torchaudio.backend.common  # noqa: F401
        return
    except Exception:  # noqa: BLE001
        pass
    import torchaudio
    m, c = types.ModuleType("torchaudio.backend"), types.ModuleType("torchaudio.backend.common")
    c.AudioMetaData = getattr(torchaudio, "AudioMetaData", type("AudioMetaData", (), {}))
    m.common = c
    sys.modules["torchaudio.backend"], sys.modules["torchaudio.backend.common"] = m, c
    torchaudio.backend = m


def dfn3():
    with _model_lock:
        if "dfn3" not in _models:
            import warnings
            warnings.filterwarnings("ignore")
            import torch
            torch.set_num_threads(int(os.environ.get("VC_THREADS", "4")))
            _drop_other("dfn3")
            _torchaudio_shim()
            from df.enhance import init_df
            d = MODEL_DIR / "DeepFilterNet3"
            model, st, _ = init_df(str(d) if d.is_dir() else None, log_level="ERROR")
            model.eval()
            _models["dfn3"] = (model, st)
        return _models["dfn3"]


def run_dfn3(x: np.ndarray, atten_db: float | None) -> np.ndarray:
    import torch
    _torchaudio_shim()
    from df.enhance import enhance
    model, st = dfn3()
    with torch.no_grad():
        y = enhance(model, st, torch.from_numpy(np.ascontiguousarray(x, dtype=np.float32))[None], atten_lim_db=atten_db)
    y = y.squeeze(0).numpy()
    return y[: len(x)] if len(y) >= len(x) else np.pad(y, (0, len(x) - len(y)))


ISO_NAME = "voice-isolator-v1"
ISO_FILE = MODEL_DIR / ISO_NAME / f"{ISO_NAME}.safetensors"
ISO_SHA256 = "647335a6aeb4dc706b895532c209d51e0e84a4849d17b339f00d4392a050ae53"
ISO_CHUNK, ISO_OVERLAP = 8.0, 2.0         # seconds: the offline model's own windows
_iso_run_lock = threading.Lock()          # one pass on the (Metal) device at a time


def iso_available() -> bool:
    if os.environ.get("VC_ISO_FAKE"):
        return True
    try:
        import inworld.voice_isolation  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return ISO_FILE.is_file()


def iso(device_name: str | None = None):
    """The Inworld Voice Isolator v1 (offline, 64M): MPS on a Mac with torch >= 2.7 and a working Metal FFT, else CPU."""
    with _model_lock:
        key = "iso"
        if key not in _models:
            import torch
            _drop_other("iso")
            from inworld import voice_isolation as vi
            torch.set_num_threads(int(os.environ.get("VC_THREADS", "4")))
            dev = device_name or os.environ.get("VC_ISO_DEVICE") or None      # None -> the package's own choice
            m = vi.VoiceIsolator(str(ISO_FILE), device=dev)
            _models[key] = m
        return _models[key]


def iso_device() -> str:
    try:
        return str(iso().device)
    except Exception as e:  # noqa: BLE001
        return "error: " + str(e)[:80]


def run_iso(x: np.ndarray, wet: float = 1.0) -> np.ndarray:
    """Isolate the voice in one 48 kHz mono segment (the model's own 8 s chunks / 2 s overlap), same length.
    wet < 1 mixes the original back in (dry/wet = a limit on how far the background can drop)."""
    if os.environ.get("VC_ISO_FAKE"):
        y = (x * 0.8).astype(np.float32)
        return y if wet >= 0.99 else (wet * y + (1 - wet) * x).astype(np.float32)
    x = np.ascontiguousarray(x, dtype=np.float32)
    with _iso_run_lock:
        m = iso()
        try:
            y = m.isolate(x, SR, chunk_seconds=ISO_CHUNK, overlap_seconds=ISO_OVERLAP)
        except Exception:  # noqa: BLE001  — an MPS failure: redo it on the CPU rather than fail the file
            if str(m.device) == "cpu":
                raise
            with _model_lock:
                _models.pop("iso", None)
            y = iso("cpu").isolate(x, SR, chunk_seconds=ISO_CHUNK, overlap_seconds=ISO_OVERLAP)
    y = np.asarray(y, dtype=np.float32)
    y = y[: len(x)] if len(y) >= len(x) else np.pad(y, (0, len(x) - len(y)))
    return y if wet >= 0.99 else (wet * y + (1.0 - wet) * x).astype(np.float32)


def engines_status() -> dict:
    """Light check (loads no model): what is installed and which device Inworld would use."""
    dfn = (MODEL_DIR / "DeepFilterNet3").is_dir()
    inw = iso_available()
    dev = None
    if inw and not os.environ.get("VC_ISO_FAKE"):
        try:
            from inworld import voice_isolation as vi
            dev = str(vi.isolator.default_device())
        except Exception as e:  # noqa: BLE001
            dev = "error: " + str(e)[:80]
    return {"dfn3": {"ok": dfn}, "inworld": {"ok": inw, "device": dev, "weights": ISO_FILE.is_file()}}


DEREVERB = os.environ.get("VC_DEREVERB", "dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt")


def dereverb_available() -> bool:
    """The Mel-RoFormer de-reverb is opt-in: on speech it changed almost nothing in the tests (-52 dB difference after
    DeepFilterNet3) at ~40x the cost, so the DSP late-reverb suppressor is the default."""
    if os.environ.get("VC_DEREVERB_FAKE"):
        return True
    return os.environ.get("VC_NEURAL_DEREVERB") == "1" and (MODEL_DIR / "sep" / DEREVERB).is_file()


def run_dereverb(x: np.ndarray) -> np.ndarray:
    """Mel-RoFormer de-reverb (audio-separator) on one 48 kHz mono segment -> the dry voice, same length."""
    if os.environ.get("VC_DEREVERB_FAKE"):
        return x * 0.9
    with _model_lock:
        if "derev" not in _models:
            import logging
            from audio_separator.separator import Separator
            td = tempfile.mkdtemp(prefix="vc_sep_")
            sep = Separator(output_dir=td, model_file_dir=str(MODEL_DIR / "sep"), log_level=logging.ERROR, sample_rate=44100,
                            output_format="WAV")
            sep.load_model(DEREVERB)
            _models["derev"] = (sep, td)
        sep, td = _models["derev"]
        x44 = soxr.resample(x, SR, 44100)
        a = os.path.join(td, "seg.wav")
        sf.write(a, np.stack([x44, x44], 1), 44100, subtype="FLOAT")
        outs = sep.separate(a)
        prim = [o for o in outs if any(k in o.lower() for k in ("(noreverb)", "(dry)", "(vocals)"))] or outs[:1]
        y = None
        for o in outs:
            q = o if os.path.isabs(o) else os.path.join(td, o)
            if o == prim[0]:
                y, s = sf.read(q, always_2d=True)
            try:
                os.unlink(q)
            except OSError:
                pass
        y = soxr.resample(y.mean(1), s, SR)
    return y[: len(x)] if len(y) >= len(x) else np.pad(y, (0, len(x) - len(y)))


def dsp_dereverb(x: np.ndarray, rt60: float, amount: float) -> np.ndarray:
    """Late-reverb suppression (statistical model, Lebart / Habets): late reverb PSD = the PSD 50 ms ago decayed by the
    room's RT60; a smoothed Wiener-like gain removes it. Stateless per segment (run through Overlap)."""
    if amount <= 0 or len(x) < 4096:
        return x
    rt = float(np.clip(rt60 or 0.4, 0.2, 1.5))
    n, hop = 1024, 256
    f, t, Z = signal.stft(x, SR, nperseg=n, noverlap=n - hop, boundary="even", padded=True)
    P = np.abs(Z) ** 2
    P = signal.lfilter([0.4], [1, -0.6], P, axis=1)                # temporal smoothing of the PSD
    d = max(1, int(round(0.05 * SR / hop)))                          # 50 ms
    decay = math.exp(-2 * (3 * math.log(10) / rt) * d * hop / SR)
    late = np.zeros_like(P)
    late[:, d:] = decay * P[:, :-d]
    g = 1 - (0.6 + 0.9 * amount) * late / np.maximum(P, EPS)
    floor = 10 ** (-(4 + 10 * amount) / 20)
    g = np.clip(g, floor, 1.0)
    g = signal.lfilter([0.5], [1, -0.5], g, axis=1)                  # less musical noise
    _, y = signal.istft(Z * g, SR, nperseg=n, noverlap=n - hop, boundary=True)
    y = y[: len(x)] if len(y) >= len(x) else np.pad(y, (0, len(x) - len(y)))
    return y.astype(np.float32)


def unload_models():
    with _model_lock:
        _models.clear()
    try:
        import gc
        import torch
        gc.collect()
        if torch.backends.mps.is_available():
            torch.mps.empty_cache()
    except Exception:  # noqa: BLE001
        pass


class Overlap:
    """Streams a stateless segment processor fn(x)->y over windows of W with margin M and an F crossfade."""

    def __init__(self, fn, W: int, M: int, F: int):
        self.fn, self.W, self.M, self.F = fn, W, M, F
        self.buf = np.zeros(0, dtype=np.float32)
        self.base = 0            # absolute index of buf[0]
        self.pos = 0             # next absolute output index
        self.tail = None
        self.n_in = 0

    def feed(self, x: np.ndarray, final: bool = False) -> np.ndarray:
        self.buf = np.r_[self.buf, x.astype(np.float32)]
        self.n_in += len(x)
        out = []
        while True:
            end_need = self.pos + self.W + self.M
            if self.n_in < end_need and not (final and self.pos < self.n_in):
                break
            s = max(0, self.pos - self.M)
            e = min(self.n_in, end_need)
            y = self.fn(self.buf[s - self.base: e - self.base])
            o0 = self.pos - s
            wend = min(self.pos + self.W, self.n_in)
            seg = y[o0: o0 + (wend - self.pos)].copy()
            if self.tail is not None:
                k = min(len(self.tail), len(seg))
                r = np.linspace(0, 1, k, endpoint=False, dtype=np.float32)
                seg[:k] = self.tail[:k] * (1 - r) + seg[:k] * r
            t_end = min(len(y), o0 + (wend - self.pos) + self.F)
            self.tail = y[o0 + (wend - self.pos): t_end].copy() if t_end > o0 + (wend - self.pos) else None
            out.append(seg)
            self.pos = wend
            drop = max(0, self.pos - self.M - self.base)
            if drop:
                self.buf = self.buf[drop:]
                self.base += drop
            if self.pos >= self.n_in:
                break
        return np.concatenate(out) if out else np.zeros(0, dtype=np.float32)


# ------------------------------------------------------------------------------------------------ DSP blocks
class Env:
    """One-pole attack/release follower over frame values (python loop at frame rate)."""

    def __init__(self, att: float, rel: float):
        self.a, self.r, self.v = att, rel, None

    def run(self, x: np.ndarray) -> np.ndarray:
        out = np.empty_like(x)
        v = x[0] if self.v is None and len(x) else self.v
        a, r = self.a, self.r
        for i, xi in enumerate(x):
            v = a * v + (1 - a) * xi if xi > v else r * v + (1 - r) * xi
            out[i] = v
        self.v = v
        return out


def _coef(t_s: float, rate: float) -> float:
    return math.exp(-1.0 / max(1e-6, t_s * rate))


class Chain:
    """Stateful per-channel chain at 48 kHz after the neural stage(s)."""

    def __init__(self, p: dict, a: dict, ch_stats: dict, t0: float = 0.0):
        import pedalboard as pb
        self.p, self.a = p, a
        sp = ch_stats["speech_db"]
        self.speech = sp
        s = p.get("strength", 100) / 100.0
        self.k = {k: max(0.0, min(1.0, p.get(k, 0) / 100.0 * s)) for k in SLIDERS}
        k = self.k
        # pre: DC/rumble + hum notches
        pre = [signal.butter(2, 40 if k["depth"] < 0.05 else 65, "hp", fs=SR, output="sos")]
        hum = a.get("hum") or {}
        if hum.get("f0") and k["tech"] > 0.1:
            q = 25 + 25 * (1 - k["tech"])
            harms = [h for h in (hum.get("harm") or [1, 2, 3])][: 3 + int(5 * k["tech"])]
            for h in sorted(set([1, 2, 3] + harms)):
                b_, a_ = signal.iirnotch(hum["f0"] * h, q, fs=SR)
                pre.append(signal.tf2sos(b_, a_))
        self.pre = np.concatenate(pre)
        self.pre_zi = signal.sosfilt_zi(self.pre) * 0
        # voice EQ: depth = proximity shelf 100-200 Hz (higher for higher voices) + a mud cut at ~300 Hz;
        # clarity = presence 2-5 kHz + an air shelf at ~11 kHz
        dp, cl = k["depth"], k["clarity"]
        f0 = a.get("f0_hz") or 0
        sh = 160 if f0 > 170 else 120
        bands = []
        if dp > 0.02:
            bands += [pb.LowShelfFilter(cutoff_frequency_hz=sh, gain_db=4.5 * dp, q=0.7),
                      pb.PeakFilter(cutoff_frequency_hz=320, gain_db=-3.5 * dp, q=1.1)]
        if cl > 0.02:
            bands += [pb.PeakFilter(cutoff_frequency_hz=3300, gain_db=3.5 * cl, q=0.9),
                      pb.HighShelfFilter(cutoff_frequency_hz=11000, gain_db=3.5 * cl, q=0.7)]
        self.eq = pb.Pedalboard(bands) if bands else None
        # density: parallel "broadcast" compression + gentle tape-like saturation
        dn = k["density"]
        self.dens = dn
        self.dcomp = pb.Pedalboard([pb.Compressor(threshold_db=sp - 10, ratio=4.0, attack_ms=6, release_ms=140)]) if dn > 0.02 else None
        self.dmake = 10 ** (7.5 / 20)
        self.sat_g = 1.0 / (10 ** ((sp + 20) / 20))
        # de-esser: LR4 split at 5 kHz
        self.lp = signal.butter(2, 5000, "lp", fs=SR, output="sos"); self.lp = np.concatenate([self.lp, self.lp])
        self.hp = signal.butter(2, 5000, "hp", fs=SR, output="sos"); self.hp = np.concatenate([self.hp, self.hp])
        self.lp_zi = signal.sosfilt_zi(self.lp) * 0
        self.hp_zi = signal.sosfilt_zi(self.hp) * 0
        self.ds_env = Env(_coef(0.001, 1000), _coef(0.06, 1000))
        self.ds_thr = sp + a.get("sib_db", -14) - 2 - 10 * k["deess"]   # sibilant band level that starts reducing
        # expander (breaths / background between phrases)
        self.ex_env = Env(_coef(0.003, 100), _coef(0.12, 100))
        self.ex_g = Env(_coef(0.01, 100), _coef(0.08, 100))
        self.ex_thr = sp - (26 - 10 * k["breaths"])
        # leveler curve (10 ms frames, from the analysis of this channel)
        self.lev = leveler_curve(ch_stats["_L"], sp, k["level"]) if k["level"] > 0.02 and ch_stats.get("_L") is not None else None
        self.n = int(round(t0 * SR))         # absolute sample index (for the leveler curve)
        # peak compressor
        pk = k["peaks"]
        self.comp = pb.Pedalboard([pb.Compressor(threshold_db=sp + 12 - 8 * pk, ratio=2 + 6 * pk, attack_ms=1.5, release_ms=80)]) \
            if pk > 0.02 else None
        self.comp2 = pb.Pedalboard([pb.Compressor(threshold_db=sp - 2 - 6 * k["level"], ratio=1.6 + 1.4 * k["level"],
                                                  attack_ms=12, release_ms=180)]) if k["level"] > 0.05 else None

    def declick(self, x: np.ndarray) -> np.ndarray:
        if self.k["tech"] < 0.15 or len(x) < 2000:
            return x
        d = np.abs(x - median_filter(x, 7, mode="nearest"))
        loc = uniform_filter1d(d, 480, mode="nearest") + 1e-5
        thr = 14 - 6 * self.k["tech"]
        bad = d > thr * loc
        if not bad.any():
            return x
        bad = maximum_filter1d(bad.astype(np.uint8), 5).astype(bool)
        lab = np.diff(np.r_[0, bad.astype(np.int8), 0])
        st, en = np.where(lab == 1)[0], np.where(lab == -1)[0]
        y = x.copy()
        for s0, e0 in zip(st, en):
            if e0 - s0 <= 96:                 # ≤ 2 ms: interpolate across
                a0, b0 = max(0, s0 - 1), min(len(x) - 1, e0)
                y[s0:e0] = np.linspace(x[a0], x[b0], e0 - s0 + 2)[1:-1]
        return y

    def pre_stage(self, x: np.ndarray) -> np.ndarray:
        y, self.pre_zi = signal.sosfilt(self.pre, x, zi=self.pre_zi)
        return self.declick(y.astype(np.float32))

    def post_stage(self, x: np.ndarray) -> np.ndarray:
        n = len(x)
        y = x.astype(np.float32)
        k = self.k
        # expander (10 ms frames)
        if k["breaths"] > 0.02 and n >= 480:
            fr = 480
            m = n // fr * fr
            lv = db(np.mean(y[:m].reshape(-1, fr) ** 2, 1))
            lv = np.r_[lv, lv[-1:]] if m < n else lv
            env = self.ex_env.run(lv)
            under = np.maximum(0, self.ex_thr - env)
            gr = -np.minimum(under * (1 + 2 * k["breaths"]), 6 + 18 * k["breaths"])
            gs = self.ex_g.run(gr)
            g = np.interp(np.arange(n), np.arange(len(gs)) * fr + fr / 2, 10 ** (gs / 20))
            y = y * g.astype(np.float32)
        if self.eq is not None:
            y = self.eq(y[None], SR, reset=False)[0]
        # de-esser
        if k["deess"] > 0.02:
            lo, self.lp_zi = signal.sosfilt(self.lp, y, zi=self.lp_zi)
            hi, self.hp_zi = signal.sosfilt(self.hp, y, zi=self.hp_zi)
            fr = 48
            m = n // fr * fr
            lv = db(np.mean(hi[:m].reshape(-1, fr) ** 2, 1)) if m else np.zeros(1) - 120
            lv = np.r_[lv, lv[-1:]] if m < n else lv
            env = self.ds_env.run(lv)
            gr = -np.minimum(np.maximum(0, env - self.ds_thr) * 0.75, 4 + 8 * k["deess"])
            g = np.interp(np.arange(n), np.arange(len(gr)) * fr + fr / 2, 10 ** (gr / 20))
            y = (lo + hi * g).astype(np.float32)
        # leveler
        if self.lev is not None:
            fidx = (self.n + np.arange(n)) / 480.0
            gdb = np.interp(fidx, np.arange(len(self.lev)), self.lev)
            y = y * (10 ** (gdb / 20)).astype(np.float32)
        if self.comp2 is not None:
            y = self.comp2(y[None], SR, reset=False)[0]
        if self.dcomp is not None:
            c = self.dcomp(y[None], SR, reset=False)[0] * self.dmake
            g = self.sat_g
            c = np.tanh(c * g) / g
            a = 0.55 * self.dens
            y = ((1 - a) * y + a * c).astype(np.float32)
        if self.comp is not None:
            y = self.comp(y[None], SR, reset=False)[0]
        self.n += n
        return y.astype(np.float32)


class Limiter:
    """Peak limiter (linked channels) with 3 ms lookahead taken from the next block (no added delay): instant attack,
    ~80 ms release, hard ceiling in dBFS."""

    def __init__(self, ceiling_db: float, sr: int, look_ms: float = 3.0, rel_ms: float = 80.0):
        self.c = 10 ** (ceiling_db / 20)
        self.L = int(sr * look_ms / 1000)
        self.blk = max(1, sr // 1000)
        self.rel = _coef(rel_ms / 1000, 1000)
        self.g = 1.0
        self.prev = None

    def run(self, x: np.ndarray, ahead: np.ndarray | None = None) -> np.ndarray:
        C, n = x.shape
        if n == 0:
            return x
        prev = self.prev if self.prev is not None else np.zeros((C, 0), np.float32)
        ah = ahead[:, : self.L] if ahead is not None else np.zeros((C, 0), np.float32)
        z = np.concatenate([prev, x, ah], 1)
        need = np.minimum(1.0, self.c / np.maximum(np.abs(z).max(0), 1e-9))
        mn = -maximum_filter1d(-need, 2 * self.L + 1, mode="nearest")
        mn = mn[prev.shape[1]: prev.shape[1] + n]
        m = -(-n // self.blk)
        pad = np.r_[mn, np.full(m * self.blk - n, mn[-1])]
        gb = pad.reshape(m, self.blk).min(1)
        out = np.empty(m)
        g, r = self.g, self.rel
        for i, v in enumerate(gb):
            g = v if v < g else r * g + (1 - r) * v
            out[i] = g
        self.g = g
        gs = np.minimum(np.repeat(out, self.blk)[:n], mn)
        self.prev = x[:, -self.L:]
        return np.clip(x * gs[None, :], -self.c, self.c).astype(np.float32)


class Loudness:
    """Streaming EBU R128 integrated loudness (K-weighting, 400 ms blocks, 75% overlap, -70 LUFS / -10 LU gating)."""

    def __init__(self, sr: int, ch: int):
        b1, a1 = _kw_shelf(sr)
        b2, a2 = _kw_hp(sr)
        self.sos = np.concatenate([signal.tf2sos(b1, a1), signal.tf2sos(b2, a2)])
        self.zi = [signal.sosfilt_zi(self.sos) * 0 for _ in range(ch)]
        self.q = sr // 10        # 100 ms
        self.acc = np.zeros(0)
        self.sub = []            # 100 ms mean squares (summed over channels)

    def feed(self, x: np.ndarray):
        e = 0
        for c in range(x.shape[0]):
            y, self.zi[c] = signal.sosfilt(self.sos, x[c], zi=self.zi[c])
            e = e + y.astype(np.float64) ** 2
        self.acc = np.r_[self.acc, e]
        k = len(self.acc) // self.q
        if k:
            self.sub.extend(self.acc[: k * self.q].reshape(k, self.q).mean(1).tolist())
            self.acc = self.acc[k * self.q:]

    def integrated(self) -> float:
        s = np.array(self.sub)
        if len(s) < 4:
            return -70.0
        blocks = np.convolve(s, np.ones(4) / 4, mode="valid")
        l = -0.691 + db(blocks)
        g = blocks[l > -70]
        if not len(g):
            return -70.0
        rel = -0.691 + db(g.mean()) - 10
        g2 = blocks[(l > -70) & (l > rel)]
        return float(-0.691 + db(g2.mean())) if len(g2) else -70.0


def _kw_shelf(fs):
    f0, G, Q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    K = math.tan(math.pi * f0 / fs)
    Vh, Vb = 10 ** (G / 20), (10 ** (G / 20)) ** 0.4996667741545416
    a0 = 1 + K / Q + K * K
    b = [(Vh + Vb * K / Q + K * K) / a0, 2 * (K * K - Vh) / a0, (Vh - Vb * K / Q + K * K) / a0]
    a = [1, 2 * (K * K - 1) / a0, (1 - K / Q + K * K) / a0]
    return b, a


def _kw_hp(fs):
    f0, Q = 38.13547087602444, 0.5003270373238773
    K = math.tan(math.pi * f0 / fs)
    a0 = 1 + K / Q + K * K
    return [1, -2, 1], [1, 2 * (K * K - 1) / a0, (1 - K / Q + K * K) / a0]


# ------------------------------------------------------------------------------------------------ processing
def _neural_fns(k: dict, use_dereverb: bool, rt60: float | None = None, engine: str = "dfn3"):
    fns = []
    if k["noise"] > 0.02 and engine == "inworld":
        # the slider is a dry/wet mix: the same "how far may the background drop" scale as the DeepFilterNet limit
        att = float(np.interp(k["noise"], [0, 0.3, 0.6, 0.85, 0.97], [3, 12, 24, 40, 60]))
        wet = 1.0 if k["noise"] >= 0.97 else float(1.0 - 10 ** (-att / 20))
        fns.append(("inworld", lambda x, wet=wet: run_iso(x, wet)))
    elif k["noise"] > 0.02:
        # cap the denoiser: unlimited only at the very top of the slider. A dry/wet mix keeps
        # some of the original so mid-strength DFN cannot fully rewrite the harmonics.
        att = None if k["noise"] >= 0.97 else float(np.interp(k["noise"], [0, 0.25, 0.5, 0.8, 0.97], [4, 6, 10, 12, 24]))
        wet = 1.0 if k["noise"] >= 0.97 else float(np.interp(k["noise"], [0.15, 0.45, 0.85], [0.55, 0.75, 1.0]))
        def _dfn(x, att=att, wet=wet):
            y = run_dfn3(x, att)
            return y if wet >= 0.99 else (wet * y + (1.0 - wet) * x).astype(np.float32)
        fns.append(("dfn3", _dfn))
    if k["reverb"] > 0.05:
        if use_dereverb:                     # optional neural model (VC_NEURAL_DEREVERB=1 + the checkpoint)
            wet = k["reverb"]
            fns.append(("derev", lambda x, wet=wet: (wet * run_dereverb(x) + (1 - wet) * x).astype(np.float32)))
        else:
            fns.append(("dereverb-dsp", lambda x, a=k["reverb"], r=rt60: dsp_dereverb(x, r, a)))
    return fns


def process(path: str, out_path: str, params: dict, analysis: dict, info: dict | None = None, start: float = 0.0,
            dur: float | None = None, progress=None, cancelled=None, preview_orig: str | None = None,
            preroll: float = 3.0) -> dict:
    """Clean `path` -> `out_path` (WAV 24-bit, source rate, exact length). start/dur: a section (preview)."""
    info = info or probe(path)
    t_all = time.time()
    src_sr, C = info["sr"], max(1, min(info["ch"], 2))
    mono = analysis.get("dual_mono") or C == 1
    PC = 1 if mono else C
    s = params.get("strength", 100) / 100.0
    k = {kk: max(0.0, min(1.0, params.get(kk, 0) / 100.0 * s)) for kk in SLIDERS}
    engine = params.get("engine") if params.get("engine") in ENGINES else "dfn3"
    use_derev = dereverb_available()
    pre = min(preroll, start) if dur is not None else 0.0
    t_read = start - pre
    rd = Reader(path, C, src_sr, start=t_read, dur=(dur + pre) if dur is not None else None)
    total = int(round(((dur + pre) if dur is not None else analysis.get("dur") or info["dur"]) * src_sr))
    chans = analysis.get("chans") or []
    chains, ups, nets = [], [], []
    for c in range(PC):
        cs = dict(chans[c] if c < len(chans) else (chans[0] if chans else {"speech_db": -26.0}))
        if cs.get("_L") is None and analysis.get("_L"):
            cs["_L"] = np.asarray(analysis["_L"][c])
        chains.append(Chain(params, analysis, cs, t0=t_read))
        ups.append(soxr.ResampleStream(src_sr, SR, 1, dtype="float32") if src_sr != SR else None)
        nets.append([Overlap(fn, int(SR * {"dfn3": 20, "inworld": 36}.get(name, 30)), int(SR * (2.0 if name == "inworld" else 1.0)), int(SR * 0.05))
                     for name, fn in _neural_fns(k, use_derev, analysis.get('rt60'), engine)])
    tmp = tempfile.NamedTemporaryFile(prefix="vc_", suffix=".f32", delete=False, dir=os.path.dirname(out_path) or None)
    meter = Loudness(SR, PC)
    n_in = n_mid = 0
    blk = int(src_sr * BLOCK_S)
    origs = [] if preview_orig else None
    try:
        final = False
        while not final:
            if cancelled and cancelled():
                raise Cancelled()
            x = rd.read(blk)
            final = x is None or x.shape[1] < blk
            if x is None:
                x = np.zeros((C, 0), dtype=np.float32)
            n_in += x.shape[1]
            if origs is not None:
                origs.append(x)
            xs = [x.mean(0)] if mono else [x[c] for c in range(PC)]
            outs = []
            for c in range(PC):
                y = xs[c].astype(np.float32)
                if ups[c] is not None:
                    y = ups[c].resample_chunk(y, last=final)
                y = chains[c].pre_stage(y) if len(y) else y
                for ov in nets[c]:
                    y = ov.feed(y, final=final)
                y = chains[c].post_stage(y) if len(y) else y
                outs.append(y)
            m = min(len(o) for o in outs)
            if m:
                Y = np.stack([o[:m] for o in outs])
                meter.feed(Y)
                tmp.write(np.ascontiguousarray(Y.T, dtype=np.float32).tobytes())
                n_mid += m
            if progress:
                progress(0.92 * min(1.0, n_in / max(1, total)))
        tmp.flush()
        rd.close()
        # pass 2: loudness gain + limiter -> source rate, exact length, crop the pre-roll
        import pedalboard as pb
        n_src = n_in
        crop = int(round(pre * src_sr))
        lufs_in = meter.integrated()
        target = float(params.get("lufs", DEFAULT_LUFS))
        gain_db = float(np.clip(target - lufs_in, -30, 30)) if lufs_in > -69 else 0.0
        lim = Limiter(-1.0, SR)
        down = soxr.ResampleStream(SR, src_sr, PC, dtype="float32") if src_sr != SR else None
        out_ch = info["ch"] if info["ch"] <= 2 else 2
        sub = "PCM_24" if not preview_orig else "PCM_16"
        written = pos = 0
        lufs_out = Loudness(src_sr, out_ch)
        with sf.SoundFile(out_path, "w", src_sr, out_ch, subtype=sub, format="WAV") as w, open(tmp.name, "rb") as f:
            g = 10 ** (gain_db / 20)
            chunk = SR * 10
            fb = PC * 4

            def rd_(nfr):
                bb = f.read(nfr * fb)
                return np.frombuffer(bb, dtype=np.float32).reshape(-1, PC).T.copy() if bb else np.zeros((PC, 0), np.float32)
            cur = rd_(chunk)
            done = False
            while not done:
                if cancelled and cancelled():
                    raise Cancelled()
                nxt = rd_(chunk)
                done = nxt.shape[1] == 0
                Y = lim.run((cur * g).astype(np.float32), (nxt * g).astype(np.float32)) if cur.shape[1] else cur
                cur = nxt
                if down is not None:
                    Z = down.resample_chunk(np.ascontiguousarray(Y.T), last=done)
                    Z = Z.reshape(-1, PC).T
                else:
                    Z = Y
                if Z.shape[0] == 1 and out_ch == 2:
                    Z = np.vstack([Z, Z])
                # exact length + pre-roll crop: write the part of [pos, pos+len) inside [crop, n_src)
                lo_, hi_ = max(pos, crop), min(pos + Z.shape[1], n_src)
                if hi_ > lo_:
                    Z_ = Z[:, lo_ - pos: hi_ - pos]
                    lufs_out.feed(Z_)
                    w.write(np.ascontiguousarray(Z_.T))
                    written += Z_.shape[1]
                pos += Z.shape[1]
                if progress:
                    progress(0.92 + 0.08 * min(1.0, pos / max(1, n_src)))
            if written < n_src - crop:                    # pad to the exact length (resampler tail)
                w.write(np.zeros((n_src - crop - written, out_ch), dtype=np.float32))
        if preview_orig is not None:
            X = np.concatenate(origs, 1)[:, crop:n_src]
            if X.shape[0] == 1 and out_ch == 2:
                X = np.vstack([X, X])
            mo = Loudness(src_sr, X.shape[0]); mo.feed(X)
            lo = mo.integrated()
            gm = 10 ** (np.clip(lufs_out.integrated() - lo, -24, 24) / 20) if lo > -69 else 1.0
            sf.write(preview_orig, np.clip(X.T * gm, -1, 1), src_sr, subtype="PCM_16")
        return {"frames": n_src - crop, "sr": src_sr, "lufs_in": round(lufs_in, 1), "gain_db": round(gain_db, 1),
                "lufs_out": round(lufs_out.integrated(), 1), "secs": round(time.time() - t_all, 2),
                "dereverb": bool(use_derev and k["reverb"] > 0.05), "neural": [n for n, _ in _neural_fns(k, use_derev, analysis.get('rt60'), engine)], "engine": engine,
                "device": (iso_device() if engine == "inworld" and k["noise"] > 0.02 and not os.environ.get("VC_ISO_FAKE") else None)}
    finally:
        rd.close()
        try:
            tmp.close()
            os.unlink(tmp.name)
        except OSError:
            pass
