"""VoiceSwap on Windows (NVIDIA): the Mac pipeline (pipeline.py, Dima's VoiceSwap) with its MLX backends swapped for the
CUDA ones that run on the home PC (C:\\VGWorker\\vs\\vs_pc.py):
  ASR / QA     mlx_whisper            -> faster-whisper large-v3-turbo (CUDA, float16)
  separation   demucs on MPS          -> demucs on CUDA
  translation  TranslateGemma 12B MLX -> TranslateGemma 12B GGUF Q4_K_M in VG's llama-server (4B Q8 if it can't load)
  voice        Qwen3-TTS MLX 8-bit    -> Qwen3-TTS 1.7B Base (qwen-tts, CUDA, bf16)
Usage (VG's vs.py): python vs_win.py <job.json>   — the same job spec and the same JSON progress lines as on the Mac.
Env from VG: VG_LLAMA (llama-server.exe), VG_VS_MODELS (speaker model folder), HF_HOME (all HF downloads).
Install-time: python vs_win.py --download  (fetches every model once, so the first job doesn't)."""
from __future__ import annotations

import gc
import json
import os
import subprocess
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
ASR_REPO = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
MT_REPO, MT_FILE = "mradermacher/translategemma-12b-it-GGUF", "translategemma-12b-it.Q4_K_M.gguf"
MT_SMALL_REPO, MT_SMALL_FILE = "mradermacher/translategemma-4b-it-GGUF", "translategemma-4b-it.Q8_0.gguf"
TTS_REPO = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"
SPK_REPO = "speechbrain/spkrec-ecapa-voxceleb"
MODELS = Path(os.environ.get("VG_VS_MODELS") or Path(__file__).resolve().parent / "models")
LLAMA_SERVER = Path(os.environ.get("VG_LLAMA") or "llama-server.exe")
MT_PORT = int(os.environ.get("VG_VS_MT_PORT") or 8793)


def download() -> None:
    from huggingface_hub import hf_hub_download, snapshot_download
    steps = [("распознавание речи", lambda: snapshot_download(ASR_REPO)),
             ("голос", lambda: snapshot_download(TTS_REPO)),
             ("переводчик", lambda: hf_hub_download(MT_REPO, MT_FILE)),
             ("голоса спикеров", lambda: snapshot_download(SPK_REPO, local_dir=str(MODELS / "spkrec-ecapa-voxceleb")))]
    for i, (name, fn) in enumerate(steps):
        print(json.dumps({"dl": name, "i": i, "n": len(steps)}, ensure_ascii=False), flush=True)
        fn()
    import demucs.pretrained                       # htdemucs weights (torch hub cache)
    demucs.pretrained.get_model("htdemucs")
    (MODELS / ".models-ok").write_text("ok", encoding="utf-8")
    print(json.dumps({"dl": "done"}), flush=True)


if len(sys.argv) > 1 and sys.argv[1] == "--download":
    MODELS.mkdir(parents=True, exist_ok=True)
    download()
    sys.exit(0)

import numpy as np  # noqa: E402
import torch  # noqa: E402
import pipeline as P  # noqa: E402

_asr = None


def free_gpu() -> None:
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


def _whisper():
    global _asr
    if _asr is None:
        from faster_whisper import WhisperModel
        _asr = WhisperModel(ASR_REPO, device="cuda", compute_type="float16")
    return _asr


def fw_transcribe(audio, path_or_hf_repo=None, language=None, word_timestamps=True, condition_on_previous_text=False,
                  hallucination_silence_threshold=None, verbose=None, **_kw) -> dict:
    """mlx_whisper.transcribe() look-alike (the pipeline imports mlx_whisper for ASR and for QA of each dub)."""
    segs, info = _whisper().transcribe(np.asarray(audio, np.float32), language=language, beam_size=5,
                                       word_timestamps=word_timestamps,
                                       condition_on_previous_text=condition_on_previous_text,
                                       hallucination_silence_threshold=hallucination_silence_threshold)
    out, text = [], []
    for s in segs:
        out.append({"start": s.start, "end": s.end, "text": s.text,
                    "words": [{"word": w.word, "start": w.start, "end": w.end, "probability": w.probability}
                              for w in (s.words or [])]})
        text.append(s.text)
    return {"segments": out, "text": "".join(text), "language": info.language}


def separate(wav: Path, work: Path, on_progress):
    out = work / "demucs"
    p = subprocess.run([sys.executable, "-m", "demucs", "--two-stems", "vocals", "-n", "htdemucs", "-o", str(out),
                        "--float32", "-d", "cuda", str(wav)], capture_output=True, text=True,
                       creationflags=0x08000000)
    voc = out / "htdemucs" / wav.stem / "vocals.wav"
    bg = out / "htdemucs" / wav.stem / "no_vocals.wav"
    if p.returncode == 0 and voc.exists():
        return voc, bg
    raise RuntimeError("Не удалось отделить голос от фона (demucs): " + (p.stderr or "")[-600:])


class Translator:
    """TranslateGemma GGUF in a private llama-server (VG's llama.cpp), started here and stopped in close()."""

    def __init__(self):
        import time
        import urllib.request
        from huggingface_hub import hf_hub_download
        free = torch.cuda.mem_get_info()[0] / 1e9 if torch.cuda.is_available() else 0
        try:
            path = hf_hub_download(MT_REPO, MT_FILE)
            layers = -1 if free > 8.6 else max(0, int(48 * (free - 1.3) / 7.3))   # 12B Q4_K_M ≈ 7.3 GB / 48 layers
            self.name = f"translategemma-12b Q4_K_M ({layers if layers >= 0 else 48}/48 слоёв на GPU)"
        except Exception as e:  # noqa: BLE001
            P.log("12B GGUF unavailable, using 4B:", e)
            path, layers = hf_hub_download(MT_SMALL_REPO, MT_SMALL_FILE), -1
            self.name = "translategemma-4b Q8_0"
        P.log("translator:", self.name, f"(free VRAM {free:.1f} GB)")
        self.url = f"http://127.0.0.1:{MT_PORT}"
        self.log = open(MODELS / "llama-server.log", "w", encoding="utf-8", errors="replace")
        self.proc = subprocess.Popen([str(LLAMA_SERVER), "-m", path, "-ngl", str(999 if layers < 0 else layers),
                                      "-c", "4096", "--host", "127.0.0.1", "--port", str(MT_PORT), "-np", "1"],
                                     stdout=self.log, stderr=subprocess.STDOUT, cwd=str(LLAMA_SERVER.parent),
                                     creationflags=0x08000000)
        import atexit
        atexit.register(self.close)
        t0 = time.time()
        while True:
            if self.proc.poll() is not None:
                raise RuntimeError(f"llama-server не запустился (код {self.proc.returncode})")
            try:
                with urllib.request.urlopen(self.url + "/health", timeout=2) as r:
                    if r.status == 200:
                        break
            except Exception:  # noqa: BLE001 — 503 while loading, refused before it listens
                pass
            if time.time() - t0 > 300:
                self.close()
                raise RuntimeError("llama-server не загрузил переводчик за 5 минут")
            time.sleep(1)
        P.log(f"translator ready in {time.time() - t0:.0f} s")

    def _complete(self, prompt: str, n: int) -> str:
        import urllib.request
        body = json.dumps({"prompt": prompt, "n_predict": n, "temperature": 0.0, "stop": ["<end_of_turn>"],
                           "cache_prompt": False}).encode("utf-8")
        req = urllib.request.Request(self.url + "/completion", data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=600) as r:
            return json.loads(r.read().decode("utf-8")).get("content", "")

    def translate(self, text: str, src: str, dst: str, prev: str = "") -> str:
        import re
        sname, dname = P.LANG_NAME[src], P.LANG_NAME[dst]
        instr = (f"You are a professional {sname} ({src}) to {dname} ({dst}) translator. "
                 f"Your goal is to accurately convey the meaning and nuances of the original {sname} text "
                 f"while adhering to {dname} grammar, vocabulary, and cultural sensitivities.\n"
                 f"Produce only the {dname} translation, without any additional explanations or commentary. "
                 f"Please translate the following {sname} text into {dname}:\n\n\n{text}")
        prompt = f"<start_of_turn>user\n{instr}<end_of_turn>\n<start_of_turn>model\n"
        out = self._complete(prompt, max(64, len(text) * 2)).split("<end_of_turn>")[0].strip()
        out = re.sub(r"\s+", " ", out).strip().strip('"').strip()
        return out or text

    def close(self):
        p = getattr(self, "proc", None)
        if p is not None and p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                p.kill()
        if getattr(self, "log", None) and not self.log.closed:
            self.log.close()
        free_gpu()

    def __del__(self):
        try:
            self.close()
        except Exception:  # noqa: BLE001
            pass


class Voice:
    def __init__(self):
        from qwen_tts import Qwen3TTSModel
        self.model = Qwen3TTSModel.from_pretrained(TTS_REPO, device_map="cuda:0", dtype=torch.bfloat16)

    def say(self, text: str, lang: str, ref24: np.ndarray, ref_text: str | None, seed: int = 0,
            expected: float = 5.0) -> np.ndarray:
        torch.manual_seed(1234 + seed)
        max_tokens = int(min(1500, max(60, expected * 12.5 * 2.6 + 40)))
        kw = dict(text=text, language=P.LANG_NAME[lang], ref_audio=(ref24.astype(np.float32), P.TTS_SR), ref_text=ref_text)
        try:
            wavs, sr = self.model.generate_voice_clone(**kw, max_new_tokens=max_tokens, temperature=0.8)
        except TypeError:
            wavs, sr = self.model.generate_voice_clone(**kw)
        audio = np.asarray(wavs[0] if isinstance(wavs, (list, tuple)) else wavs, np.float32).reshape(-1)
        return P.resample(audio, int(sr), P.TTS_SR)

    def close(self):
        del self.model
        free_gpu()


# swap the backends in the shared pipeline
sys.modules["mlx_whisper"] = types.SimpleNamespace(transcribe=fw_transcribe)
P.separate, P.Translator, P.Voice, P.free_mlx = separate, Translator, Voice, free_gpu
P.available_memory_gb = lambda: 99.0
P.SPK_MODEL = MODELS / "spkrec-ecapa-voxceleb"


def main() -> None:
    job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    job["where"] = "local"                           # no «remote core» from Windows: this PC is the GPU
    P.process(job)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        P.emit("error", 0, str(e))
        sys.exit(1)
