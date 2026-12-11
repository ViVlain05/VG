"""VoiceSwap pipeline: speech translation RU<->EN with the original speaker's cloned voice.

Run as:  python -m app.pipeline <job.json>
Prints one JSON object per line on stdout: {"stage":..., "progress":0..1, "msg":...}
"""
from __future__ import annotations

import gc
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / "models"
TTS_MODEL = MODELS / "Qwen3-TTS-12Hz-1.7B-Base-8bit"
MT_MODEL = MODELS / "translategemma-12b-it-4bit"
MT_MODEL_SMALL = MODELS / "translategemma-4b-it-4bit"


def available_memory_gb() -> float:
    """Memory macOS can hand out without swapping much (free + inactive + purgeable + speculative)."""
    try:
        out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5).stdout
        page = int(re.search(r"page size of (\d+)", out).group(1))
        def g(k):
            m = re.search(rf"{k}:\s+(\d+)", out)
            return int(m.group(1)) if m else 0
        pages = g("Pages free") + g("Pages inactive") + g("Pages purgeable") + g("Pages speculative")
        return pages * page / 1e9
    except Exception:
        return 99.0
ASR_MODEL = "mlx-community/whisper-large-v3-turbo"
FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
FFPROBE = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"
RUBBERBAND = shutil.which("rubberband") or "/opt/homebrew/bin/rubberband"

SR = 44100          # mix sample rate
TTS_SR = 24000
LANG_NAME = {"ru": "Russian", "en": "English"}
TTS_LANG = {"ru": "russian", "en": "english"}
TAG = {"ru": "RU", "en": "EN"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".aif", ".aiff", ".wma"}

MAX_SPEEDUP = 1.30   # max tempo-up applied to fit a slot
MAX_SLOWDOWN = 0.92  # min tempo (slow down a bit when translation is much shorter)


# --------------------------------------------------------------------------- utils
def emit(stage: str, progress: float, msg: str = "", **extra) -> None:
    d = {"stage": stage, "progress": round(float(progress), 4), "msg": msg}
    d.update(extra)
    print(json.dumps(d, ensure_ascii=False), flush=True)


def log(*a) -> None:
    print("[pipeline]", *a, file=sys.stderr, flush=True)


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    log("run:", " ".join(str(c) for c in cmd)[:400])
    p = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, **kw)
    if p.returncode != 0:
        raise RuntimeError(f"{Path(str(cmd[0])).name} failed: {p.stderr[-1500:]}")
    return p


def probe(path: Path) -> dict:
    p = run([FFPROBE, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", path])
    return json.loads(p.stdout)


def load_mono(path: Path, sr: int) -> np.ndarray:
    p = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
                       capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode(errors="ignore")[-800:])
    return np.frombuffer(p.stdout, dtype=np.float32).copy()


def resample(x: np.ndarray, sr_in: int, sr_out: int) -> np.ndarray:
    if sr_in == sr_out or len(x) == 0:
        return x.astype(np.float32)
    from scipy.signal import resample_poly
    g = math.gcd(sr_in, sr_out)
    return resample_poly(x, sr_out // g, sr_in // g).astype(np.float32)


def rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x)) + 1e-12)) if len(x) else 0.0


def trim_silence(x: np.ndarray, sr: int, thr_db: float = -42.0, pad: float = 0.04) -> np.ndarray:
    if len(x) == 0:
        return x
    win = int(sr * 0.02)
    n = len(x) // win
    if n == 0:
        return x
    frames = x[: n * win].reshape(n, win)
    db = 20 * np.log10(np.sqrt(np.mean(frames ** 2, axis=1)) + 1e-9)
    peak = db.max()
    idx = np.where(db > max(thr_db, peak - 40))[0]
    if len(idx) == 0:
        return x[:0]
    a = max(0, idx[0] * win - int(pad * sr))
    b = min(len(x), (idx[-1] + 1) * win + int(pad * sr))
    return x[a:b]


def fade(x: np.ndarray, sr: int, ms: float = 12) -> np.ndarray:
    n = min(len(x) // 2, int(sr * ms / 1000))
    if n > 1:
        x = x.copy()
        r = np.linspace(0, 1, n, dtype=np.float32)
        x[:n] *= r
        x[-n:] *= r[::-1]
    return x


def tempo(x: np.ndarray, sr: int, factor: float, work: Path) -> np.ndarray:
    """Change speed without pitch change. factor>1 = faster/shorter."""
    if abs(factor - 1.0) < 0.015 or len(x) == 0:
        return x
    src, dst = work / "_t_in.wav", work / "_t_out.wav"
    sf.write(src, x, sr, subtype="FLOAT")
    try:
        run([RUBBERBAND, "-q", "-3", "-T", f"{factor:.4f}", src, dst])
    except Exception as e:  # fall back to ffmpeg atempo
        log("rubberband failed, using atempo:", e)
        run([FFMPEG, "-y", "-v", "error", "-i", src, "-filter:a", f"atempo={factor:.4f}", dst])
    y, _ = sf.read(dst, dtype="float32")
    if y.ndim > 1:
        y = y.mean(axis=1)
    return y


def spell_numbers(text: str, lang: str) -> str:
    """Write digits as words so the reference transcript matches what is actually spoken."""
    try:
        from num2words import num2words
    except Exception:
        return text

    def rep(m):
        t = m.group(0).replace(",", ".")
        try:
            if "." in t:
                return num2words(float(t), lang=lang)
            n = int(t)
            if lang == "en" and 1100 <= n <= 2099 and len(t) == 4 and n % 100 != 0 and not (2000 <= n <= 2009):
                return num2words(n, lang="en", to="year")
            return num2words(n, lang=lang)
        except Exception:
            return t
    return re.sub(r"\d+(?:[.,]\d+)?", rep, text)


def norm_words(text: str, lang: str) -> list[str]:
    t = spell_numbers(text, lang).lower().replace("ё", "е")
    return re.findall(r"[a-zа-я']+", t)


def similarity(a: str, b: str, lang: str) -> float:
    import difflib
    wa, wb = norm_words(a, lang), norm_words(b, lang)
    if not wa or not wb:
        return 0.0
    return difflib.SequenceMatcher(None, " ".join(wa), " ".join(wb)).ratio()


def free_mlx() -> None:
    gc.collect()
    try:
        import mlx.core as mx
        mx.clear_cache()
    except Exception:
        pass


def fmt_srt(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


# --------------------------------------------------------------------------- stages
def separate(wav: Path, work: Path, on_progress) -> tuple[Path, Path | None]:
    """Demucs two-stem split. Returns (vocals, background)."""
    out = work / "demucs"
    cmd = [sys.executable, "-m", "demucs", "--two-stems", "vocals", "-n", "htdemucs",
           "-o", out, "--float32", wav]
    env = dict(os.environ, PYTORCH_ENABLE_MPS_FALLBACK="1")
    for dev in ("mps", "cpu"):
        log("demucs device", dev)
        p = subprocess.Popen([str(c) for c in cmd[:3]] + ["-d", dev] + [str(c) for c in cmd[3:]],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env, bufsize=1)
        tail = []
        buf = ""
        while True:
            ch = p.stdout.read(1)
            if not ch:
                break
            if ch in "\r\n":
                line = buf.strip()
                buf = ""
                if line:
                    tail = (tail + [line])[-20:]
                    m = re.search(r"(\d+)%\|", line)
                    if m:
                        on_progress(int(m.group(1)) / 100)
            else:
                buf += ch
        p.wait()
        voc = out / "htdemucs" / wav.stem / "vocals.wav"
        bg = out / "htdemucs" / wav.stem / "no_vocals.wav"
        if p.returncode == 0 and voc.exists():
            return voc, bg
        log("demucs failed on", dev, "\n".join(tail))
    raise RuntimeError("Не удалось отделить голос от фона (demucs)")


def transcribe(vocals16: np.ndarray, lang: str | None, on_progress) -> dict:
    import mlx_whisper
    res = mlx_whisper.transcribe(
        vocals16,
        path_or_hf_repo=ASR_MODEL,
        language=lang,
        word_timestamps=True,
        condition_on_previous_text=False,
        hallucination_silence_threshold=2.0,
        verbose=None,
    )
    free_mlx()
    return res


def build_segments(res: dict) -> list[dict]:
    """Split whisper output into sentence-level segments with word timing."""
    words = []
    for s in res.get("segments", []):
        for w in s.get("words", []) or []:
            t = w.get("word", "")
            if not t.strip():
                continue
            words.append({"w": t, "s": float(w["start"]), "e": float(w["end"]),
                          "p": float(w.get("probability", 1.0))})
    segs: list[list[dict]] = []
    cur: list[dict] = []

    def close():
        nonlocal cur
        if cur:
            segs.append(cur)
        cur = []

    for i, w in enumerate(words):
        if cur and (w["s"] - cur[-1]["e"] > 0.9):
            close()
        cur.append(w)
        dur = cur[-1]["e"] - cur[0]["s"]
        txt = w["w"].strip()
        end_sent = bool(re.search(r"[.!?…]+[\"»”)]*$", txt))
        if end_sent and dur > 1.2:
            close()
        elif dur > 11 and re.search(r"[,;:—–-]$", txt):
            close()
        elif dur > 16:
            close()
    close()

    out = []
    for ws in segs:
        text = "".join(w["w"] for w in ws).strip()
        text = re.sub(r"\s+", " ", text)
        if not re.search(r"\w", text):
            continue
        out.append({
            "start": ws[0]["s"], "end": ws[-1]["e"], "text": text,
            "conf": float(np.mean([w["p"] for w in ws])),
        })
    # merge very short fragments into neighbour when adjacent
    merged: list[dict] = []
    for s in out:
        if merged and (s["end"] - s["start"] < 0.8 or len(s["text"]) < 6) and s["start"] - merged[-1]["end"] < 0.4:
            m = merged[-1]
            m["end"] = s["end"]
            m["text"] = (m["text"] + " " + s["text"]).strip()
            m["conf"] = (m["conf"] + s["conf"]) / 2
        else:
            merged.append(s)
    return merged


class Translator:
    def __init__(self):
        from mlx_lm import load
        path = MT_MODEL
        avail = available_memory_gb()
        if (avail < 10.0 or not (MT_MODEL / ".done").exists()) and (MT_MODEL_SMALL / ".done").exists():
            path = MT_MODEL_SMALL
        log(f"translator: {path.name} (available memory {avail:.1f} GB)")
        self.name = path.name
        self.model, self.tok = load(str(path))

    def translate(self, text: str, src: str, dst: str, prev: str = "") -> str:
        from mlx_lm import generate
        from mlx_lm.sample_utils import make_sampler
        sname, dname = LANG_NAME[src], LANG_NAME[dst]
        instr = (f"You are a professional {sname} ({src}) to {dname} ({dst}) translator. "
                 f"Your goal is to accurately convey the meaning and nuances of the original {sname} text "
                 f"while adhering to {dname} grammar, vocabulary, and cultural sensitivities.\n"
                 f"Produce only the {dname} translation, without any additional explanations or commentary. "
                 f"Please translate the following {sname} text into {dname}:\n\n\n{text}")
        prompt = f"<bos><start_of_turn>user\n{instr}<end_of_turn>\n<start_of_turn>model\n"
        out = generate(self.model, self.tok, prompt=prompt, max_tokens=max(64, len(text) * 2),
                       sampler=make_sampler(temp=0.0), verbose=False)
        out = out.split("<end_of_turn>")[0].strip()
        out = re.sub(r"\s+", " ", out).strip().strip('"').strip()
        return out or text

    def close(self):
        del self.model, self.tok
        free_mlx()


class Voice:
    def __init__(self):
        from mlx_audio.tts.utils import load_model
        self.model = load_model(str(TTS_MODEL))

    def embed(self, x24: np.ndarray) -> np.ndarray:
        import mlx.core as mx
        e = self.model.extract_speaker_embedding(mx.array(x24.astype(np.float32)), sr=TTS_SR)
        v = np.array(e).reshape(-1).astype(np.float32)
        return v / (np.linalg.norm(v) + 1e-9)

    def say(self, text: str, lang: str, ref24: np.ndarray, ref_text: str | None, seed: int = 0,
            expected: float = 5.0) -> np.ndarray:
        import mlx.core as mx
        mx.random.seed(1234 + seed)
        max_tokens = int(min(1500, max(60, expected * 12.5 * 2.6 + 40)))
        chunks = []
        for r in self.model.generate(text=text, lang_code=TTS_LANG[lang], ref_audio=mx.array(ref24),
                                     ref_text=ref_text, max_tokens=max_tokens, temperature=0.8,
                                     split_pattern="", verbose=False):
            chunks.append(np.array(r.audio, copy=False).astype(np.float32).reshape(-1))
        audio = np.concatenate(chunks) if chunks else np.zeros(0, np.float32)
        sr = getattr(self.model, "sample_rate", TTS_SR)
        return resample(audio, sr, TTS_SR)

    def close(self):
        del self.model
        free_mlx()


SPK_MODEL = MODELS / "spkrec-ecapa-voxceleb"


def diarize(segs: list[dict], vocals16: np.ndarray, max_speakers: int) -> None:
    """Assign seg['spk'] by clustering ECAPA speaker embeddings (speechbrain)."""
    for s in segs:
        s["spk"] = 0
    if max_speakers <= 1 or len(segs) < 2:
        return
    import torch
    from speechbrain.inference.speaker import EncoderClassifier
    src = str(SPK_MODEL) if (SPK_MODEL / "embedding_model.ckpt").exists() else "speechbrain/spkrec-ecapa-voxceleb"
    enc = EncoderClassifier.from_hparams(source=src, savedir=str(SPK_MODEL), run_opts={"device": "cpu"})
    embs, idx = [], []
    for i, s in enumerate(segs):
        if s["end"] - s["start"] < 1.0:
            continue
        a, b = int(s["start"] * 16000), int(s["end"] * 16000)
        with torch.no_grad():
            e = enc.encode_batch(torch.tensor(vocals16[a:b])[None]).squeeze().numpy().astype(np.float32)
        embs.append(e / (np.linalg.norm(e) + 1e-9))
        idx.append(i)
    del enc
    gc.collect()
    if len(embs) < 2:
        return
    E = np.stack(embs)
    from sklearn.cluster import AgglomerativeClustering
    labels = AgglomerativeClustering(n_clusters=None, metric="cosine", linkage="average",
                                     distance_threshold=0.62).fit(E).labels_
    dur: dict[int, float] = {}
    for k, i in zip(labels, idx):
        dur[k] = dur.get(k, 0) + segs[i]["end"] - segs[i]["start"]
    keep = [k for k, d in sorted(dur.items(), key=lambda kv: -kv[1]) if d >= 4.0][:max_speakers] or [max(dur, key=dur.get)]
    cent = {k: E[labels == k].mean(0) for k in keep}
    for k in cent:
        cent[k] /= np.linalg.norm(cent[k]) + 1e-9
    remap = {k: n for n, k in enumerate(keep)}
    for e, k, i in zip(E, labels, idx):
        if k not in remap:
            k = max(cent, key=lambda c: float(e @ cent[c]))
        segs[i]["spk"] = remap[k]
    for i, s in enumerate(segs):
        if i not in idx:
            j = min(idx, key=lambda j: abs(segs[j]["start"] - s["start"]))
            s["spk"] = segs[j]["spk"]


def pick_reference(segs: list[dict], spk: int, vocals24: np.ndarray, lang: str) -> tuple[np.ndarray, str]:
    """Pick ~6-14 s of clean speech of one speaker with its transcript."""
    mine = [s for s in segs if s.get("spk", 0) == spk]
    best, best_score = None, -1e9
    # candidate windows of consecutive own segments
    for i in range(len(mine)):
        group = [mine[i]]
        for j in range(i + 1, len(mine)):
            if mine[j]["start"] - group[-1]["end"] > 0.8 or mine[j]["end"] - group[0]["start"] > 14.5:
                break
            group.append(mine[j])
        for k in range(1, len(group) + 1):
            g = group[:k]
            d = g[-1]["end"] - g[0]["start"]
            conf = float(np.mean([s["conf"] for s in g]))
            score = conf * 10 - abs(d - 10) * (0.6 if d < 10 else 0.3)
            if d < 3:
                score -= 20
            if any(re.search(r"\d", x["text"]) for x in g):
                score -= 4
            if score > best_score:
                best, best_score = g, score
    if best is None:
        best = mine[:1]
    a = max(0, int((best[0]["start"] - 0.08) * TTS_SR))
    b = min(len(vocals24), int((best[-1]["end"] + 0.15) * TTS_SR))
    ref = vocals24[a:b].copy()
    peak = float(np.max(np.abs(ref))) if len(ref) else 1.0
    if peak > 0:
        ref = ref / peak * 0.9
    text = spell_numbers(" ".join(s["text"] for s in best), lang)
    ref = np.concatenate([fade(ref.astype(np.float32), TTS_SR, 8), np.zeros(int(0.35 * TTS_SR), np.float32)])
    return ref, text


# --------------------------------------------------------------------------- main
def core(orig: Path, work: Path, job: dict, duration: float, mix_len: int) -> dict:
    """Separation, ASR, translation, voices, synthesis, timing and mix -> mixed.wav + voice.wav in work/.
    Runs here (MLX) or on the home PC (CUDA, pc/vs_pc.py swaps the model backends)."""
    direction = job.get("direction", "auto")
    keep_bg = bool(job.get("keep_background", True))
    max_spk = int(job.get("max_speakers", 3))
    # 1. separation
    if keep_bg:
        emit("separate", 0.0, "Отделяю голос от музыки и шумов")
        vocals_path, bg_path = separate(orig, work, lambda p: emit("separate", p, "Отделяю голос от музыки и шумов"))
    else:
        vocals_path, bg_path = orig, None
    emit("separate", 1.0, "")

    vocals16 = load_mono(vocals_path, 16000)
    vocals24 = load_mono(vocals_path, TTS_SR)
    vocals44 = load_mono(vocals_path, SR)

    # 2. ASR
    emit("asr", 0.05, "Распознаю речь")
    forced = None if direction == "auto" else direction.split("-")[0]
    res = transcribe(vocals16, forced, None)
    src_lang = forced or res.get("language", "ru")
    if src_lang not in ("ru", "en"):
        # whisper picked something else; choose by script
        txt = res.get("text", "")
        src_lang = "ru" if re.search(r"[а-яА-ЯёЁ]", txt) else "en"
    dst_lang = "en" if src_lang == "ru" else "ru"
    segs = build_segments(res)
    if not segs:
        raise RuntimeError("Не нашёл речи в файле")
    emit("asr", 1.0, f"Язык: {TAG[src_lang]} → {TAG[dst_lang]}, фраз: {len(segs)}",
         src=src_lang, dst=dst_lang)

    # 3. translate
    emit("translate", 0.0, "Перевожу")
    tr = Translator()
    for i, s in enumerate(segs):
        s["tr"] = tr.translate(s["text"], src_lang, dst_lang)
        emit("translate", (i + 1) / len(segs), f"Перевожу {i + 1}/{len(segs)}")
    tr.close()
    del tr
    free_mlx()

    # 4. voices
    emit("voices", 0.0, "Запоминаю голос")
    diarize(segs, vocals16, max_spk)
    voice = Voice()
    speakers = sorted({s["spk"] for s in segs})
    refs = {}
    for k in speakers:
        refs[k] = pick_reference(segs, k, vocals24, src_lang)
        sf.write(work / f"ref_{k}.wav", refs[k][0], TTS_SR)
    emit("voices", 1.0, f"Голосов: {len(speakers)}", speakers=len(speakers))

    # 5. synthesis
    emit("tts", 0.0, "Озвучиваю")
    import mlx_whisper
    qa_scores = []
    for i, s in enumerate(segs):
        orig_d = s["end"] - s["start"]
        ref, ref_text = refs[s["spk"]]
        exp = max(orig_d, len(s["tr"]) / (14.0 if dst_lang == "ru" else 15.0))
        best = None  # (score, audio)
        for attempt in range(3):
            y = trim_silence(voice.say(s["tr"], dst_lang, ref, ref_text, seed=i * 7 + attempt, expected=exp), TTS_SR)
            d = len(y) / TTS_SR
            score = 0.0
            if 0.3 * exp < d < 2.5 * exp + 1.0:
                try:
                    r = mlx_whisper.transcribe(resample(y, TTS_SR, 16000), path_or_hf_repo=ASR_MODEL,
                                               language=dst_lang, word_timestamps=True,
                                               condition_on_previous_text=False, verbose=None)
                    heard = r.get("text", "")
                    score = similarity(s["tr"], heard, dst_lang)
                    # cut leaked words at the start (continuation of the reference clip)
                    words = [w for sg in r.get("segments", []) for w in sg.get("words", [])]
                    for k in range(1, min(4, len(words))):
                        rest = "".join(w["word"] for w in words[k:])
                        sc = similarity(s["tr"], rest, dst_lang)
                        if sc > score + 0.04:
                            cut = max(0, int((words[k]["start"] - 0.05) * TTS_SR))
                            y, score = fade(y[cut:], TTS_SR, 10), sc
                            log(f"segment {i}: cut {k} leaked word(s) at start")
                            break
                except Exception as e:
                    log("qa failed", e)
                    score = 0.8
            log(f"segment {i} attempt {attempt}: {d:.2f}s score {score:.2f}")
            if best is None or score > best[0]:
                best = (score, y)
            if score >= 0.9:
                break
        s["audio"] = best[1]
        s["qa"] = round(best[0], 3)
        qa_scores.append(best[0])
        emit("tts", (i + 1) / len(segs), f"Озвучиваю {i + 1}/{len(segs)}")
    free_mlx()
    voice.close()
    del voice
    free_mlx()

    # 6. timing + mix
    emit("mix", 0.0, "Свожу дорожку")
    track = np.zeros(mix_len + SR * 30, dtype=np.float32)
    cursor = 0.0
    srt = []
    stretch_log = []
    for i, s in enumerate(segs):
        y = resample(s.pop("audio"), TTS_SR, SR)
        if len(y) == 0:
            continue
        nxt = segs[i + 1]["start"] if i + 1 < len(segs) else duration
        start = max(s["start"] - 0.2, cursor + 0.05, 0.0)
        start = min(start, max(s["start"], cursor))
        slot = max(0.3, nxt - start - 0.06)
        d = len(y) / SR
        factor = 1.0
        if d > slot:
            cap = MAX_SPEEDUP
            if d / MAX_SPEEDUP - slot > 0.8 or i + 1 == len(segs):
                cap = 1.45   # allow a bit more when it would otherwise drift a lot / run past the end
            factor = min(cap, d / slot)
        elif d < (s["end"] - s["start"]) * 0.8:
            factor = max(MAX_SLOWDOWN, d / (s["end"] - s["start"]))
        if factor != 1.0:
            y = tempo(y, SR, factor, work)
        stretch_log.append(round(factor, 3))
        # loudness: match original vocal level of this segment
        a, b = int(s["start"] * SR), int(s["end"] * SR)
        target = rms(vocals44[a:b])
        g = target / (rms(y) + 1e-9) if target > 1e-4 else 1.0
        y = fade(y * float(np.clip(g, 0.25, 6.0)), SR)
        p = int(start * SR)
        track[p:p + len(y)] += y
        end = start + len(y) / SR
        cursor = end
        srt.append((start, end, s["tr"]))
    over = cursor - duration
    if over > 0.05:
        log(f"dub runs {over:.2f}s past the end; trimmed")
    track = track[:mix_len]
    track[-int(0.05 * SR):] *= np.linspace(1, 0, int(0.05 * SR), dtype=np.float32)
    if bg_path is not None:
        bg, bsr = sf.read(bg_path, dtype="float32", always_2d=True)
        if bsr != SR:
            bg = np.stack([resample(bg[:, c], bsr, SR) for c in range(bg.shape[1])], 1)
        if bg.shape[1] == 1:
            bg = np.repeat(bg, 2, 1)
        n = min(len(bg), mix_len)
        mix = np.zeros((mix_len, 2), np.float32)
        mix[:n] = bg[:n, :2]
    else:
        mix = np.zeros((mix_len, 2), np.float32)
    mix += track[:, None]
    peak = float(np.max(np.abs(mix))) if len(mix) else 1.0
    if peak > 0.98:
        mix *= 0.98 / peak
    mixed = work / "mixed.wav"
    sf.write(mixed, mix, SR, subtype="FLOAT")
    voice_only = work / "voice.wav"
    sf.write(voice_only, track, SR, subtype="FLOAT")
    emit("mix", 0.5, "Сохраняю")
    return {"src": src_lang, "dst": dst_lang, "srt": srt, "segs": segs, "speakers": speakers,
            "stretch": stretch_log, "qa": qa_scores, "mixed": mixed, "voice": voice_only}


def remote_core(orig: Path, work: Path, job: dict, duration: float, mix_len: int) -> dict:
    """core() on the home PC (VG Worker over Tailscale): only the audio goes up (FLAC), the dub comes back."""
    import zipfile
    cfg = Path.home() / ".config" / "vgpc"
    token = (cfg / "token").read_text().strip()
    try:
        host = (cfg / "host").read_text().strip()
    except OSError:
        raise RuntimeError("Не настроен адрес компа: ~/.config/vgpc/host (например http://<tailscale-ip>:8790)")

    def curl(args, timeout, out=None):
        cmd = ["curl", "-sS", "--fail-with-body", "-m", str(int(timeout)), "-H", f"x-token: {token}", *args]
        if out:
            cmd += ["-o", str(out)]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("комп: " + ((r.stdout or r.stderr).strip()[:300] or f"curl {r.returncode}")
                               if r.returncode not in (7, 28) else "комп не в сети (выключен или нет Tailscale)")
        return r.stdout

    while True:                                     # offline PC: wait (VG can move the job back to the Mac meanwhile)
        try:
            curl([f"{host}/health"], 8)
            break
        except RuntimeError as e:
            if "не в сети" not in str(e):
                raise
            emit("separate", 0.0, "Комп не в сети — жду", waiting=True)
            time.sleep(5)
    emit("separate", 0.0, "Отправляю звук на комп", waiting=False)
    flac = work / "orig.flac"
    run([FFMPEG, "-y", "-v", "error", "-i", orig, "-c:a", "flac", "-sample_fmt", "s16", flac])
    params = {k: job.get(k) for k in ("direction", "keep_background", "max_speakers")}
    jid = json.loads(curl([f"{host}/jobs", "-F", "kind=voiceswap", "--form-string", f"params={json.dumps(params)}",
                           "-F", f"file=@{flac}"], 1800))["id"]
    log("remote job", jid)
    emit("separate", 0.0, "На компе: в очереди", pc_job=jid, waiting=True)
    last, lost = None, 0.0
    while True:
        try:
            j = json.loads(curl([f"{host}/jobs/{jid}"], 20))
            lost = 0.0
        except RuntimeError as e:                   # the PC's worker restarts now and then and goes on with the same job
            lost = lost or time.time()
            if not str(e).startswith(("комп не в сети", "комп: curl:")) or time.time() - lost > 300:
                raise
            time.sleep(3)
            continue
        st = j.get("status")
        if st == "done":
            break
        if st in ("error", "cancelled"):
            raise RuntimeError("комп: " + str(j.get("error") or "остановлено")[:300])
        ex = j.get("extra") or {}
        if st == "waiting":
            cur = ("separate", 0.0, "Комп занят (" + (j.get("note") or "игра") + ") — жду", True)
        elif st == "queued":
            cur = ("separate", 0.0, "На компе: в очереди", True)
        elif ex.get("stage"):
            cur = (ex["stage"], float(ex.get("progress", 0)), (ex.get("msg") or "") + " · на компе", False)
        else:
            cur = ("separate", 0.0, j.get("note") or "Комп готовит модели", False)
        if cur != last:
            emit(*cur[:3], waiting=cur[3])
            last = cur
        time.sleep(2)
    z = work / "remote.zip"
    curl([f"{host}/jobs/{jid}/result"], 1800, out=z)
    with zipfile.ZipFile(z) as zf:
        zf.extractall(work / "remote")
    meta = json.loads((work / "remote" / "meta.json").read_text(encoding="utf-8"))
    mixed, voice_only = work / "mixed.wav", work / "voice.wav"
    run([FFMPEG, "-y", "-v", "error", "-i", work / "remote" / "mixed.flac", "-c:a", "pcm_f32le", mixed])
    run([FFMPEG, "-y", "-v", "error", "-i", work / "remote" / "voice.flac", "-c:a", "pcm_f32le", voice_only])
    emit("mix", 0.5, "Сохраняю")
    return {"src": meta["src"], "dst": meta["dst"], "srt": [tuple(x) for x in meta["srt"]], "segs": meta["segs"],
            "speakers": list(range(meta["speakers"])), "stretch": meta["stretch"], "qa": meta["qa"],
            "mixed": mixed, "voice": voice_only}


def process(job: dict) -> dict:
    t0 = time.time()
    src_path = Path(job["input"]).expanduser()
    out_dir = Path(job.get("out_dir") or (Path.home() / "Downloads" / "VoiceSwap")).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    work = Path(job["work"]).expanduser()
    work.mkdir(parents=True, exist_ok=True)
    direction = job.get("direction", "auto")   # auto | ru-en | en-ru
    keep_bg = bool(job.get("keep_background", True))
    max_spk = int(job.get("max_speakers", 3))

    emit("prepare", 0.0, "Готовлю файл")
    info = probe(src_path)
    has_video = any(s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic", 0) == 0
                    for s in info["streams"]) and src_path.suffix.lower() not in AUDIO_EXT
    if not any(s.get("codec_type") == "audio" for s in info["streams"]):
        raise RuntimeError("В файле нет звуковой дорожки")
    duration = float(info["format"].get("duration") or 0)
    orig = work / "orig.wav"
    run([FFMPEG, "-y", "-v", "error", "-i", src_path, "-vn", "-ac", "2", "-ar", str(SR), "-c:a", "pcm_f32le", orig])
    mix_len = sf.info(orig).frames
    duration = mix_len / SR
    emit("prepare", 1.0, f"Длительность {duration:.0f} с", duration=duration)

    if job.get("where") == "pc":
        r = remote_core(orig, work, job, duration, mix_len)
    else:
        r = core(orig, work, job, duration, mix_len)
    src_lang, dst_lang, srt, segs = r["src"], r["dst"], r["srt"], r["segs"]
    speakers, stretch_log, qa_scores = r["speakers"], r["stretch"], r["qa"]
    mixed, voice_only = r["mixed"], r["voice"]

    # 7. export
    tag = TAG[dst_lang]
    stem = f"{src_path.stem} ({tag})"
    ext = src_path.suffix.lower()

    def unique(p: Path) -> Path:
        n, q = 2, p
        while q.exists():
            q = p.with_name(f"{p.stem} {n}{p.suffix}")
            n += 1
        return q

    if has_video:
        first = ext if ext in (".mp4", ".mov", ".m4v", ".mkv") else ".mp4"
        tried = []
        out = None
        for e in dict.fromkeys([first, ".mp4", ".mkv"]):
            cand = unique(out_dir / f"{stem}{e}")
            cmd = [FFMPEG, "-y", "-v", "error", "-i", src_path, "-i", mixed, "-map", "0:v:0", "-map", "1:a:0",
                   "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", "-map_metadata", "0",
                   "-metadata:s:a:0", f"language={'rus' if dst_lang == 'ru' else 'eng'}"]
            if e in (".mp4", ".mov", ".m4v"):
                cmd += ["-movflags", "+faststart"]
            if e in (".mp4", ".m4v") and any(s.get("codec_name") == "hevc" for s in info["streams"]):
                cmd += ["-tag:v", "hvc1"]
            try:
                run(cmd + [cand])
                out = cand
                break
            except Exception as ex:
                tried.append(str(ex)[-200:])
                cand.unlink(missing_ok=True)
        if out is None:
            raise RuntimeError("Не удалось собрать видео: " + " | ".join(tried))
    else:
        enc = {".mp3": (".mp3", ["-c:a", "libmp3lame", "-b:a", "256k"]),
               ".wav": (".wav", ["-c:a", "pcm_s16le"]),
               ".flac": (".flac", ["-c:a", "flac"]),
               ".aif": (".aif", ["-c:a", "pcm_s16be"]), ".aiff": (".aiff", ["-c:a", "pcm_s16be"])}
        oext, codec = enc.get(ext, (".m4a", ["-c:a", "aac", "-b:a", "256k"]))
        out = unique(out_dir / f"{stem}{oext}")
        run([FFMPEG, "-y", "-v", "error", "-i", mixed, *codec, out])
    srt_path = unique(out.with_suffix(".srt"))
    with open(srt_path, "w", encoding="utf-8") as f:
        for n, (a, b, t) in enumerate(srt, 1):
            f.write(f"{n}\n{fmt_srt(a)} --> {fmt_srt(b)}\n{t}\n\n")
    voice_out = None
    if job.get("save_voice", False):
        voice_out = unique(out_dir / f"{stem} голос.wav")
        run([FFMPEG, "-y", "-v", "error", "-i", voice_only, "-c:a", "pcm_s16le", voice_out])

    # transcript for debugging / history
    with open(work / "segments.json", "w", encoding="utf-8") as f:
        json.dump([{k: v for k, v in s.items()} for s in segs], f, ensure_ascii=False, indent=1)
    elapsed = time.time() - t0
    result = {"output": str(out), "srt": str(srt_path), "voice": str(voice_out) if voice_out else None,
              "src": src_lang, "dst": dst_lang, "duration": duration, "elapsed": elapsed,
              "segments": len(segs), "speakers": len(speakers), "stretch": stretch_log,
              "qa": [round(q, 2) for q in qa_scores]}
    emit("done", 1.0, "Готово", result=result)
    return result


def main() -> None:
    job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    try:
        process(job)
    except Exception as e:
        traceback.print_exc()
        emit("error", 0, str(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
