#!/usr/bin/env python3
"""Long-form transcription for GigaAM v3 without pyannote or a Hugging Face token."""

from __future__ import annotations

import argparse
import hashlib
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from array import array
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Sequence, Tuple

MODEL_NAME = "v3_e2e_rnnt"
SAMPLE_RATE = 16000
MAX_CHUNK_SEC = 22.0
SILENCE_NOISE = "-30dB"
SILENCE_MIN_DUR = 0.35
CACHE_DIR = Path.home() / ".cache" / "gigaam"
CDN = "https://cdn.chatwm.opensmodel.sberdevices.ru/GigaAM"
# Official CDN currently serves an expired TLS certificate, so downloads use curl -k.
WEIGHTS = {
    "v3_e2e_rnnt.ckpt": {
        "url": f"{CDN}/v3_e2e_rnnt.ckpt",
        "md5": "2730de7545ac43ad256485a462b0a27a",
    },
    "v3_e2e_rnnt_tokenizer.model": {
        "url": f"{CDN}/v3_e2e_rnnt_tokenizer.model",
        "md5": None,
    },
}


@dataclass
class WordStamp:
    text: str
    start: float
    end: float


@dataclass
class Segment:
    start: float
    end: float
    text: str
    words: List[WordStamp] = field(default_factory=list)


ProgressCb = Callable[[dict], None]


def ffmpeg_bin() -> str:
    for candidate in (
        "/opt/homebrew/bin/ffmpeg",
        "/usr/local/bin/ffmpeg",
        shutil.which("ffmpeg"),
    ):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    raise RuntimeError(
        "ffmpeg не найден. Установи его через Homebrew: brew install ffmpeg"
    )


def ffprobe_bin() -> str:
    for candidate in (
        "/opt/homebrew/bin/ffprobe",
        "/usr/local/bin/ffprobe",
        shutil.which("ffprobe"),
    ):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    raise RuntimeError(
        "ffprobe не найден. Установи ffmpeg через Homebrew: brew install ffmpeg"
    )


def run_cmd(cmd: Sequence[str], *, capture: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        list(cmd),
        check=False,
        capture_output=capture,
        text=True,
    )


def file_md5(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_weights(progress: Optional[Callable[[str], None]] = None) -> None:
    """Download official checkpoints into the GigaAM cache if they are missing."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    curl = shutil.which("curl") or "/usr/bin/curl"
    for name, meta in WEIGHTS.items():
        path = CACHE_DIR / name
        if path.exists() and path.stat().st_size > 0:
            if meta["md5"] and file_md5(path) != meta["md5"]:
                path.unlink()
            else:
                continue
        if progress:
            progress(f"Скачиваю {name}…")
        # its own file for every process: VG closed in the middle leaves a curl behind, and two of them in one file spoil it
        for old in CACHE_DIR.glob(name + ".*part"):
            if time.time() - old.stat().st_mtime > 3600:
                old.unlink(missing_ok=True)
        tmp = path.with_name(f"{name}.{os.getpid()}.part")
        cmd = [
            curl,
            "-kL",
            "--retry",
            "5",
            "--retry-all-errors",
            "-C",
            "-",
            "-o",
            str(tmp),
            meta["url"],
        ]
        result = run_cmd(cmd, capture=True)
        if result.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
            if tmp.exists():
                tmp.unlink()
            raise RuntimeError(
                f"Не удалось скачать {name}. {result.stderr or result.stdout}"
            )
        if meta["md5"] and file_md5(tmp) != meta["md5"]:
            tmp.unlink()
            raise RuntimeError(f"Контрольная сумма не совпала для {name}")
        tmp.replace(path)


def pick_device() -> str:
    import torch

    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def load_asr_model(
    device: Optional[str] = None,
) -> Tuple[object, str, bool]:
    """Load v3_e2e_rnnt. Returns (model, device, fp16_encoder)."""
    import gigaam

    ensure_weights()
    preferred = device or pick_device()
    attempts: List[Tuple[str, bool]] = []
    if preferred == "mps":
        attempts.append(("mps", True))
        attempts.append(("mps", False))
    attempts.append(("cpu", False))

    last_error: Optional[Exception] = None
    seen = set()
    for dev, fp16 in attempts:
        key = (dev, fp16)
        if key in seen:
            continue
        seen.add(key)
        try:
            model = gigaam.load_model(
                MODEL_NAME, device=dev, fp16_encoder=fp16
            )
            return model, dev, fp16
        except Exception as exc:  # noqa: BLE001
            last_error = exc
    raise RuntimeError(f"Не удалось загрузить модель: {last_error}") from last_error


def media_duration(path: Path) -> float:
    result = run_cmd(
        [
            ffprobe_bin(),
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=nw=1:nk=1",
            str(path),
        ]
    )
    if result.returncode != 0 or not result.stdout.strip():
        raise RuntimeError(
            f"Не удалось прочитать длительность файла: {path.name}\n{result.stderr}"
        )
    return float(result.stdout.strip())


def convert_to_wav(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    result = run_cmd(
        [
            ffmpeg_bin(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(src),
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(SAMPLE_RATE),
            "-c:a",
            "pcm_s16le",
            str(dst),
        ]
    )
    if result.returncode != 0 or not dst.exists():
        raise RuntimeError(
            f"ffmpeg не смог прочитать файл {src.name}. "
            f"{result.stderr or 'Проверь, что это аудио или видео.'}"
        )


def detect_silences_ffmpeg(wav_path: Path) -> List[Tuple[float, float]]:
    result = subprocess.run(
        [
            ffmpeg_bin(),
            "-hide_banner",
            "-vn",
            "-i",
            str(wav_path),
            "-af",
            f"silencedetect=noise={SILENCE_NOISE}:d={SILENCE_MIN_DUR}",
            "-f",
            "null",
            "-",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    text = (result.stderr or "") + "\n" + (result.stdout or "")
    starts = [float(x) for x in re.findall(r"silence_start:\s*([0-9.]+)", text)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([0-9.]+)", text)]
    silences: List[Tuple[float, float]] = []
    for index, start in enumerate(starts):
        end = ends[index] if index < len(ends) else None
        if end is None or end <= start:
            continue
        silences.append((start, end))
    return silences


def detect_silences_energy(
    wav_path: Path,
    frame_ms: int = 30,
    thresh_db: float = -35.0,
    min_dur: float = SILENCE_MIN_DUR,
) -> List[Tuple[float, float]]:
    with wave.open(str(wav_path), "rb") as handle:
        channels = handle.getnchannels()
        sample_rate = handle.getframerate()
        n_frames = handle.getnframes()
        raw = handle.readframes(n_frames)
        sample_width = handle.getsampwidth()
    if channels != 1 or sample_width != 2:
        return []
    samples = array("h")
    samples.frombytes(raw)
    frame = max(1, int(sample_rate * frame_ms / 1000))
    silences: List[Tuple[float, float]] = []
    silence_start: Optional[float] = None
    total = len(samples)
    duration = total / float(sample_rate) if sample_rate else 0.0
    for index in range(0, total - frame + 1, frame):
        chunk = samples[index : index + frame]
        energy = 0
        for value in chunk:
            energy += value * value
        rms = math.sqrt(energy / len(chunk))
        db = 20.0 * math.log10(rms / 32768.0 + 1e-12)
        now = index / float(sample_rate)
        if db < thresh_db:
            if silence_start is None:
                silence_start = now
        elif silence_start is not None:
            if now - silence_start >= min_dur:
                silences.append((silence_start, now))
            silence_start = None
    if silence_start is not None and duration - silence_start >= min_dur:
        silences.append((silence_start, duration))
    return silences


def collect_silences(wav_path: Path, duration: float) -> List[Tuple[float, float]]:
    silences = detect_silences_ffmpeg(wav_path)
    if not silences and duration > MAX_CHUNK_SEC:
        silences = detect_silences_energy(wav_path)
    return silences


def plan_chunks(
    duration: float, silences: Sequence[Tuple[float, float]], max_len: float = MAX_CHUNK_SEC
) -> List[Tuple[float, float]]:
    if duration <= max_len + 0.05:
        return [(0.0, duration)]

    candidates: List[float] = []
    for start, end in silences:
        mid = (start + end) / 2.0
        if 0.25 < mid < duration - 0.25:
            candidates.append(mid)
    candidates.sort()

    chunks: List[Tuple[float, float]] = []
    cursor = 0.0
    min_keep = 1.0
    while cursor < duration - 0.05:
        remaining = duration - cursor
        if remaining <= max_len + 0.15:
            chunks.append((cursor, duration))
            break
        hard_end = cursor + max_len
        split: Optional[float] = None
        for point in candidates:
            if cursor + min_keep <= point <= hard_end:
                split = point
        if split is None:
            split = hard_end
        leftover = duration - split
        if leftover < 1.0 and remaining <= max_len + 1.0:
            chunks.append((cursor, duration))
            break
        if split <= cursor + 0.05:
            split = min(duration, cursor + max_len)
        chunks.append((cursor, split))
        cursor = split
    return chunks


def cut_chunk(src: Path, dst: Path, start: float, end: float) -> None:
    duration = max(0.05, end - start)
    result = run_cmd(
        [
            ffmpeg_bin(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-ss",
            f"{start:.3f}",
            "-t",
            f"{duration:.3f}",
            "-i",
            str(src),
            "-acodec",
            "pcm_s16le",
            str(dst),
        ]
    )
    if result.returncode != 0 or not dst.exists():
        raise RuntimeError(f"Не удалось нарезать фрагмент {start:.2f}-{end:.2f}")


def format_hhmmss(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def format_srt_time(seconds: float) -> str:
    total_ms = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(total_ms, 3600 * 1000)
    minutes, rem = divmod(rem, 60 * 1000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def write_txt(segments: Sequence[Segment], path: Path) -> None:
    lines = []
    for segment in segments:
        text = " ".join(segment.text.split())
        if not text:
            continue
        lines.append(f"[{format_hhmmss(segment.start)}] {text}")
    path.write_text("\n".join(lines).rstrip() + ("\n" if lines else ""), encoding="utf-8")


def write_srt(segments: Sequence[Segment], path: Path) -> None:
    blocks = []
    index = 1
    for segment in segments:
        text = " ".join(segment.text.split())
        if not text:
            continue
        start = segment.start
        end = segment.end
        if segment.words:
            start = segment.start + segment.words[0].start
            end = segment.start + segment.words[-1].end
        if end <= start:
            end = start + 0.4
        blocks.append(
            f"{index}\n{format_srt_time(start)} --> {format_srt_time(end)}\n{text}\n"
        )
        index += 1
    path.write_text("\n".join(blocks).rstrip() + ("\n" if blocks else ""), encoding="utf-8")


def render_txt(segments: Sequence[Segment]) -> str:
    lines = []
    for segment in segments:
        text = " ".join(segment.text.split())
        if text:
            lines.append(f"[{format_hhmmss(segment.start)}] {text}")
    return "\n".join(lines)


def transcribe_file(
    src: Path,
    *,
    model: Optional[object] = None,
    device: Optional[str] = None,
    out_txt: Optional[Path] = None,
    out_srt: Optional[Path] = None,
    progress_cb: Optional[ProgressCb] = None,
) -> dict:
    src = Path(src).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"Файл не найден: {src}")

    started = time.time()
    if model is None:
        model, device, fp16 = load_asr_model(device)
    else:
        fp16 = None
        device = device or pick_device()

    duration = media_duration(src)
    tmp = Path(tempfile.mkdtemp(prefix="gigaam_"))
    segments: List[Segment] = []
    try:
        wav_path = tmp / "audio_16k.wav"
        convert_to_wav(src, wav_path)
        wav_duration = media_duration(wav_path)
        silences = collect_silences(wav_path, wav_duration)
        windows = plan_chunks(wav_duration, silences)
        total = max(1, len(windows))
        if progress_cb:
            progress_cb(
                {
                    "stage": "split",
                    "chunks_done": 0,
                    "chunks_total": total,
                    "progress": 0,
                    "elapsed": time.time() - started,
                    "eta": None,
                    "duration": wav_duration,
                }
            )

        for index, (start, end) in enumerate(windows, start=1):
            chunk_path = tmp / f"chunk_{index:04d}.wav"
            cut_chunk(wav_path, chunk_path, start, end)
            words: List[WordStamp] = []
            text = ""
            try:
                result = model.transcribe(str(chunk_path), word_timestamps=True)
                text = (result.text or "").strip()
                if getattr(result, "words", None):
                    words = [
                        WordStamp(text=w.text, start=float(w.start), end=float(w.end))
                        for w in result.words
                    ]
            except Exception:
                result = model.transcribe(str(chunk_path), word_timestamps=False)
                text = str(result).strip()
            if text:
                segments.append(Segment(start=start, end=end, text=text, words=words))

            elapsed = time.time() - started
            eta = (elapsed / index) * (total - index) if index else None
            if progress_cb:
                progress_cb(
                    {
                        "stage": "transcribe",
                        "chunks_done": index,
                        "chunks_total": total,
                        "progress": int(round(100 * index / total)),
                        "elapsed": elapsed,
                        "eta": eta,
                        "duration": wav_duration,
                        "last_text": text,
                    }
                )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    elapsed = time.time() - started
    if out_txt is None:
        out_txt = src.with_suffix(".txt")
    if out_srt is None:
        out_srt = src.with_suffix(".srt")
    write_txt(segments, out_txt)
    write_srt(segments, out_srt)
    return {
        "source": str(src),
        "txt": str(out_txt),
        "srt": str(out_srt),
        "segments": segments,
        "text": render_txt(segments),
        "duration": duration,
        "elapsed": elapsed,
        "device": device,
        "fp16": fp16,
        "chunks": len(segments),
    }


def _print_progress(info: dict) -> None:
    if info.get("stage") != "transcribe":
        return
    done = info["chunks_done"]
    total = info["chunks_total"]
    elapsed = format_hhmmss(info["elapsed"])
    eta = format_hhmmss(info["eta"] or 0)
    percent = info["progress"]
    print(f"  [{done}/{total}] {percent}%  прошло {elapsed}  осталось ~{eta}", flush=True)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Расшифровать аудио или видео через GigaAM v3 (v3_e2e_rnnt)."
    )
    parser.add_argument("path", help="Путь к аудио- или видеофайлу")
    parser.add_argument(
        "--device",
        choices=("mps", "cpu"),
        default=None,
        help="Устройство. По умолчанию MPS, если доступен, иначе CPU.",
    )
    args = parser.parse_args(argv)
    src = Path(args.path).expanduser()
    if not src.exists():
        print(f"Файл не найден: {src}", file=sys.stderr)
        return 1
    print("Подготовка модели…", flush=True)
    try:
        result = transcribe_file(src, device=args.device, progress_cb=_print_progress)
    except Exception as exc:  # noqa: BLE001
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    speedup = (result["duration"] / result["elapsed"]) if result["elapsed"] else 0
    rtf = (result["elapsed"] / result["duration"]) if result["duration"] else 0
    print(f"Устройство: {result['device']}")
    print(f"Длительность: {format_hhmmss(result['duration'])}")
    print(f"Время работы: {result['elapsed']:.1f} сек")
    print(f"RTF: {rtf:.2f}  (в {speedup:.1f} раза быстрее реального времени)")
    print(f"Текст: {result['txt']}")
    print(f"Субтитры: {result['srt']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
