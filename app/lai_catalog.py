"""Local AI catalog + the hardware score (Dima, 2026-12-07): ~45 open models from 0.8B to 320B, each with its real
download (GGUF for llama.cpp on Windows, MLX for Apple Silicon), size, active parameters (MoE) and a rough quality
score. The setup test measures the computer and rates every model: does it fit, how fast will it answer, how good
is it — and recommends the best 3 for this machine.

Rows were checked against Hugging Face on 2026-12-07: every GGUF architecture is supported by the llama.cpp build VG
ships (b13032); MLX rows only where the installed mlx_lm has the model type. q = rough quality (0-100) from size,
generation and public benchmarks — a guide for ranking, not a measurement.
"""
from __future__ import annotations

import math
import re

# key: (label, family, q, total B, active B, gguf repo, ((file, bytes), ...), mlx repo | "", mlx bytes)
# family: "harmony" gpt-oss · "qwen" Qwen3.x-style thinking switch + <tool_call> · "generic" everything else
ROWS: dict[str, tuple] = {
    "qwen3.5-0.8b": ("Qwen3.5 0.8B", "qwen", 18, 0.75, 0.75, "unsloth/Qwen3.5-0.8B-GGUF",
                     (("Qwen3.5-0.8B-UD-Q4_K_XL.gguf", 558772480),), "mlx-community/Qwen3.5-0.8B-4bit", 625229487),
    "lfm2.5-1.2b": ("LFM2.5 1.2B", "generic", 22, 1.2, 1.2, "LiquidAI/LFM2.5-1.2B-Instruct-GGUF",
                    (("LFM2.5-1.2B-Instruct-Q4_K_M.gguf", 730895168),),
                    "lmstudio-community/LFM2.5-1.2B-Instruct-MLX-8bit", 1243645837),
    "qwen3.5-2b": ("Qwen3.5 2B", "qwen", 30, 1.9, 1.9, "unsloth/Qwen3.5-2B-GGUF",
                   (("Qwen3.5-2B-UD-Q4_K_XL.gguf", 1339752704),), "mlx-community/Qwen3.5-2B-4bit", 1722271785),
    "llama-3.2-3b": ("Llama 3.2 3B", "generic", 26, 3.2, 3.2, "unsloth/Llama-3.2-3B-Instruct-GGUF",
                     (("Llama-3.2-3B-Instruct-UD-Q4_K_XL.gguf", 2060886464),),
                     "mlx-community/Llama-3.2-3B-Instruct-4bit", 1807496278),
    "smollm3-3b": ("SmolLM3 3B", "qwen", 30, 3.1, 3.1, "ggml-org/SmolLM3-3B-GGUF",
                   (("SmolLM3-Q4_K_M.gguf", 1915305312),), "mlx-community/SmolLM3-3B-4bit", 1730051993),
    "granite-4.1-3b": ("Granite 4.1 3B", "generic", 32, 3.2, 3.2, "ibm-granite/granite-4.1-3b-GGUF",
                       (("granite-4.1-3b-Q4_K_M.gguf", 2099501664),), "mlx-community/granite-4.1-3b-4bit", 2127162429),
    "gemma-4-e2b": ("Gemma 4 E2B", "generic", 34, 4.6, 2.3, "unsloth/gemma-4-E2B-it-GGUF",
                    (("gemma-4-E2B-it-UD-Q4_K_XL.gguf", 3184496736),),
                    "lmstudio-community/gemma-4-E2B-it-MLX-4bit", 4339886573),
    "ministral-3-3b": ("Ministral 3 3B", "generic", 33, 3.4, 3.4, "ggml-org/Ministral-3-3B-Instruct-2512-GGUF",
                       (("Ministral-3-3B-Instruct-2512-Q8_0.gguf", 3651679744),),
                       "mlx-community/Ministral-3-3B-Instruct-2512-4bit", 2745210934),
    "phi-4-mini": ("Phi-4 mini", "generic", 33, 3.8, 3.8, "unsloth/Phi-4-mini-instruct-GGUF",
                   (("Phi-4-mini-instruct-Q4_K_M.gguf", 2491874272),), "", 0),
    "qwen3-4b-2507": ("Qwen3 4B 2507", "qwen", 40, 4.0, 4.0, "unsloth/Qwen3-4B-Instruct-2507-GGUF",
                      (("Qwen3-4B-Instruct-2507-UD-Q4_K_XL.gguf", 2546340960),),
                      "mlx-community/Qwen3-4B-Instruct-2507-4bit", 2263022417),
    "qwen3.5-4b": ("Qwen3.5 4B", "qwen", 44, 4.2, 4.2, "unsloth/Qwen3.5-4B-GGUF",
                   (("Qwen3.5-4B-UD-Q4_K_XL.gguf", 2912109728),), "mlx-community/Qwen3.5-4B-4bit", 3034300695),
    "gemma-4-e4b": ("Gemma 4 E4B", "generic", 45, 7.5, 4.2, "unsloth/gemma-4-E4B-it-GGUF",
                    (("gemma-4-E4B-it-UD-Q4_K_XL.gguf", 5126306944),),
                    "lmstudio-community/gemma-4-E4B-it-MLX-4bit", 6829300498),
    "nemotron-3.5-bolt-e4b": ("Nemotron 3.5 Bolt E4B", "generic", 45, 7.0, 4.2,
                              "unsloth/NVIDIA-Nemotron-3.5-Bolt-E4B-GGUF",
                              (("NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL.gguf", 5060482240),), "", 0),
    "qwen3-8b": ("Qwen3 8B", "qwen", 48, 8.2, 8.2, "unsloth/Qwen3-8B-GGUF",
                 (("Qwen3-8B-UD-Q4_K_XL.gguf", 5135722304),), "mlx-community/Qwen3-8B-4bit", 4607835174),
    "ministral-3-8b": ("Ministral 3 8B", "generic", 47, 8.5, 8.5, "ggml-org/Ministral-3-8B-Instruct-2512-GGUF",
                       (("Ministral-3-8B-Instruct-2512-Q8_0.gguf", 9028867840),),
                       "mlx-community/Ministral-3-8B-Instruct-2512-4bit", 5596684559),
    "qwen3.5-9b": ("Qwen3.5 9B", "qwen", 55, 9.0, 9.0, "unsloth/Qwen3.5-9B-GGUF",
                   (("Qwen3.5-9B-UD-Q4_K_XL.gguf", 5966095584),), "lmstudio-community/Qwen3.5-9B-MLX-4bit", 5950221142),
    "ornith-1.0-9b": ("Ornith 1.0 9B", "qwen", 55, 9.0, 9.0, "unsloth/Ornith-1.0-9B-GGUF",
                      (("Ornith-1.0-9B-UD-Q4_K_XL.gguf", 5980251232),), "", 0),
    "gemma-4-12b": ("Gemma 4 12B", "generic", 58, 11.9, 11.9, "unsloth/gemma-4-12b-it-GGUF",
                    (("gemma-4-12b-it-UD-Q4_K_XL.gguf", 7366423360),), "", 0),       # MLX: gemma4_unified not in mlx_lm yet
    "qwen3-14b": ("Qwen3 14B", "qwen", 56, 14.8, 14.8, "unsloth/Qwen3-14B-GGUF",
                  (("Qwen3-14B-UD-Q4_K_XL.gguf", 9159818624),), "lmstudio-community/Qwen3-14B-MLX-4bit", 8307898514),
    "ministral-3-14b": ("Ministral 3 14B", "generic", 55, 13.5, 13.5, "ggml-org/Ministral-3-14B-Instruct-2512-GGUF",
                        (("Ministral-3-14B-Instruct-2512-Q8_0.gguf", 14359311264),),
                        "mlx-community/Ministral-3-14B-Instruct-2512-4bit", 8424582838),
    "gpt-oss-20b": ("gpt-oss-20b", "harmony", 62, 20.9, 3.6, "ggml-org/gpt-oss-20b-GGUF",
                    (("gpt-oss-20b-MXFP4.gguf", 12109566624),), "mlx-community/gpt-oss-20b-MXFP4-Q8", 12104218243),
    "lfm2.5-24b-a2b": ("LFM2.5 24B-A2B", "generic", 55, 24.0, 2.3, "unsloth/LFM2.5-24B-A2B-GGUF",
                       (("LFM2.5-24B-A2B-UD-Q4_K_XL.gguf", 14876901632),),
                       "lmstudio-community/LFM2-24B-A2B-MLX-4bit", 13415177584),
    "mistral-small-3.2-24b": ("Mistral Small 3.2 24B", "generic", 58, 23.6, 23.6,
                              "unsloth/Mistral-Small-3.2-24B-Instruct-2506-GGUF",
                              (("Mistral-Small-3.2-24B-Instruct-2506-UD-Q4_K_XL.gguf", 14548880928),), "", 0),
    "devstral-small-2-24b": ("Devstral Small 2 24B", "generic", 63, 23.6, 23.6,
                             "unsloth/Devstral-Small-2-24B-Instruct-2512-GGUF",
                             (("Devstral-Small-2-24B-Instruct-2512-UD-Q4_K_XL.gguf", 14506151072),),
                             "mlx-community/Devstral-Small-2-24B-Instruct-2512-4bit", 15102831624),
    "gemma-4-26b-a4b": ("Gemma 4 26B-A4B", "generic", 66, 25.2, 4.0, "unsloth/gemma-4-26B-A4B-it-GGUF",
                        (("gemma-4-26B-A4B-it-UD-Q4_K_XL.gguf", 17010980576),),
                        "lmstudio-community/gemma-4-26B-A4B-it-QAT-MLX-4bit", 15608838574),
    "qwen3.6-27b": ("Qwen3.6 27B", "qwen", 72, 26.9, 26.9, "unsloth/Qwen3.6-27B-GGUF",
                    (("Qwen3.6-27B-UD-Q4_K_XL.gguf", 17612564704),), "lmstudio-community/Qwen3.6-27B-MLX-4bit", 16054541599),
    "qwen3.8-27b": ("Qwen3.8 27B", "qwen", 76, 27.3, 27.3, "unsloth/Qwen3.8-27B-GGUF",
                    (("Qwen3.8-27B-UD-Q4_K_XL.gguf", 17659407264),), "lmstudio-community/Qwen3.8-27B-MLX-4bit", 16054541599),
    "glm-4.7-flash": ("GLM-4.7 Flash", "qwen", 68, 29.9, 3.0, "unsloth/GLM-4.7-Flash-GGUF",
                      (("GLM-4.7-Flash-UD-Q4_K_XL.gguf", 17520169312),), "mlx-community/GLM-4.7-Flash-4bit", 16852441819),
    "qwen3-30b-a3b-2507": ("Qwen3 30B-A3B 2507", "qwen", 62, 30.5, 3.3, "unsloth/Qwen3-30B-A3B-Instruct-2507-GGUF",
                           (("Qwen3-30B-A3B-Instruct-2507-UD-Q4_K_XL.gguf", 17690497440),),
                           "lmstudio-community/Qwen3-30B-A3B-Instruct-2507-MLX-4bit", 17174780668),
    "qwen3-coder-30b-a3b": ("Qwen3 Coder 30B-A3B", "qwen", 64, 30.5, 3.3, "unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF",
                            (("Qwen3-Coder-30B-A3B-Instruct-UD-Q4_K_XL.gguf", 17665334432),),
                            "lmstudio-community/Qwen3-Coder-30B-A3B-Instruct-MLX-4bit", 17174780668),
    "inkling-2-mini": ("Inkling 2 Mini", "generic", 72, 26.1, 4.1, "unsloth/Inkling-2-Mini-GGUF",
                       (("Inkling-2-Mini-UD-Q4_K_XL.gguf", 17629760736),), "", 0),     # MLX: inkling2_loop not in mlx_lm yet
    "gemma-4-31b": ("Gemma 4 31B", "generic", 70, 30.7, 30.7, "unsloth/gemma-4-31B-it-GGUF",
                    (("gemma-4-31B-it-UD-Q4_K_XL.gguf", 18822970304),), "lmstudio-community/gemma-4-31B-it-MLX-4bit", 18412016832),
    "qwen3.6-35b-a3b": ("Qwen3.6-35B-A3B", "qwen", 70, 34.7, 3.0, "unsloth/Qwen3.6-35B-A3B-GGUF",
                        (("Qwen3.6-35B-A3B-UD-Q3_K_XL.gguf", 16845511648),),
                        "unsloth/Qwen3.6-35B-A3B-UD-MLX-3bit", 17392633006),
    "seed-oss-36b": ("Seed-OSS 36B", "generic", 68, 36.2, 36.2, "unsloth/Seed-OSS-36B-Instruct-GGUF",
                     (("Seed-OSS-36B-Instruct-UD-Q4_K_XL.gguf", 22030273696),),
                     "lmstudio-community/Seed-OSS-36B-Instruct-MLX-4bit", 20337267064),
    "nemotron-3.5-lightning-30b": ("Nemotron 3.5 Lightning 30B-A3B", "generic", 66, 32.9, 3.5,
                                   "unsloth/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-GGUF",
                                   (("NVIDIA-Nemotron-3.5-Lightning-30B-A3B-UD-Q4_K_XL.gguf", 25505724480),), "", 0),
    "qwen4-35b-a3b": ("Qwen4 35B-A3B", "qwen", 78, 56.4, 3.5, "unsloth/Qwen4-35B-A3B-GGUF",
                      (("UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf", 24719106144),
                       ("UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf", 11520258240)), "", 0),
    "llama-3.3-70b": ("Llama 3.3 70B", "generic", 64, 70.6, 70.6, "unsloth/Llama-3.3-70B-Instruct-GGUF",
                      (("Llama-3.3-70B-Instruct-UD-Q4_K_XL.gguf", 42664577632),),
                      "mlx-community/Llama-3.3-70B-Instruct-4bit", 39688567605),
    "qwen3-next-80b-a3b": ("Qwen3-Next 80B-A3B", "qwen", 72, 79.7, 3.0, "unsloth/Qwen3-Next-80B-A3B-Instruct-GGUF",
                           (("Qwen3-Next-80B-A3B-Instruct-UD-Q4_K_XL.gguf", 46067137312),), "", 0),
    "nemotron-3.5-bolt-74b": ("Nemotron 3.5 Bolt 74B-A9B", "generic", 76, 74.0, 9.0,
                              "unsloth/NVIDIA-Nemotron-3.5-Bolt-74B-A9B-GGUF",
                              (("UD-Q4_K_XL/NVIDIA-Nemotron-3.5-Bolt-74B-A9B-UD-Q4_K_XL-00001-of-00003.gguf", 7876160),
                               ("UD-Q4_K_XL/NVIDIA-Nemotron-3.5-Bolt-74B-A9B-UD-Q4_K_XL-00002-of-00003.gguf", 49524981280),
                               ("UD-Q4_K_XL/NVIDIA-Nemotron-3.5-Bolt-74B-A9B-UD-Q4_K_XL-00003-of-00003.gguf", 686620928)), "", 0),
    "gpt-oss-120b": ("gpt-oss-120b", "harmony", 78, 116.8, 5.1, "ggml-org/gpt-oss-120b-GGUF",
                     (("gpt-oss-120b-MXFP4.gguf", 63387346208),), "lmstudio-community/gpt-oss-120b-MLX-8bit", 124168924424),
    "glm-4.5-air": ("GLM-4.5 Air", "qwen", 74, 110.5, 12.0, "unsloth/GLM-4.5-Air-GGUF",
                    (("UD-Q4_K_XL/GLM-4.5-Air-UD-Q4_K_XL-00001-of-00002.gguf", 49580287296),
                     ("UD-Q4_K_XL/GLM-4.5-Air-UD-Q4_K_XL-00002-of-00002.gguf", 18140784576)), "", 0),
    "qwen3.5-122b-a10b": ("Qwen3.5 122B-A10B", "qwen", 82, 122.1, 10.0, "unsloth/Qwen3.5-122B-A10B-GGUF",
                          (("UD-Q4_K_XL/Qwen3.5-122B-A10B-UD-Q4_K_XL-00001-of-00003.gguf", 10943552),
                           ("UD-Q4_K_XL/Qwen3.5-122B-A10B-UD-Q4_K_XL-00002-of-00003.gguf", 49640779424),
                           ("UD-Q4_K_XL/Qwen3.5-122B-A10B-UD-Q4_K_XL-00003-of-00003.gguf", 27378273056)),
                          "mlx-community/Qwen3.5-122B-A10B-4bit", 69593636939),
    "qwen3.8-flash-next": ("Qwen3.8 Flash Next", "qwen", 86, 176.9, 12.0, "unsloth/Qwen3.8-Flash-Next-GGUF",
                           (("UD-Q4_K_XL/Qwen3.8-Flash-Next-UD-Q4_K_XL-00001-of-00004.gguf", 10946618),
                            ("UD-Q4_K_XL/Qwen3.8-Flash-Next-UD-Q4_K_XL-00002-of-00004.gguf", 49720539552),
                            ("UD-Q4_K_XL/Qwen3.8-Flash-Next-UD-Q4_K_XL-00003-of-00004.gguf", 32803030176),
                            ("UD-Q4_K_XL/Qwen3.8-Flash-Next-UD-Q4_K_XL-00004-of-00004.gguf", 28800138432)), "", 0),
    "glm-5.3-flash": ("GLM-5.3 Flash", "qwen", 88, 320.8, 24.0, "unsloth/GLM-5.3-Flash-GGUF",
                      (("UD-Q4_K_XL/GLM-5.3-Flash-UD-Q4_K_XL-00001-of-00006.gguf", 9429984),
                       ("UD-Q4_K_XL/GLM-5.3-Flash-UD-Q4_K_XL-00002-of-00006.gguf", 49198039200),
                       ("UD-Q4_K_XL/GLM-5.3-Flash-UD-Q4_K_XL-00003-of-00006.gguf", 49988626304),
                       ("UD-Q4_K_XL/GLM-5.3-Flash-UD-Q4_K_XL-00004-of-00006.gguf", 48700701344),
                       ("UD-Q4_K_XL/GLM-5.3-Flash-UD-Q4_K_XL-00005-of-00006.gguf", 49026026752),
                       ("UD-Q4_K_XL/GLM-5.3-Flash-UD-Q4_K_XL-00006-of-00006.gguf", 2784497888)), "", 0),
}


def gguf_bytes(key: str) -> int:
    return sum(b for _, b in ROWS[key][6])


def model_bytes(key: str, win: bool) -> int:
    r = ROWS[key]
    return gguf_bytes(key) if win else r[8]


def available(win: bool) -> list[str]:
    """Models this platform can run: every row on Windows (llama.cpp), rows with an MLX build on the Mac."""
    return [k for k, r in ROWS.items() if win or r[7]]


# ------------------------------------------------------------------------------------------- the hardware
# memory bandwidth (GB/s) — what decides how fast a model answers
MAC_BW = (("M5 Max", 610), ("M5 Pro", 307), ("M5", 153), ("M4 Max", 546), ("M4 Pro", 273), ("M4", 120),
          ("M3 Ultra", 819), ("M3 Max", 400), ("M3 Pro", 150), ("M3", 100), ("M2 Ultra", 800), ("M2 Max", 400),
          ("M2 Pro", 200), ("M2", 100), ("M1 Ultra", 800), ("M1 Max", 400), ("M1 Pro", 200), ("M1", 68))
GPU_BW = (("5090", 1792), ("5080", 960), ("5070 Ti", 896), ("5070", 672), ("5060 Ti", 448), ("5060", 448),
          ("4090", 1008), ("4080", 717), ("4070 Ti", 504), ("4070", 504), ("4060 Ti", 288), ("4060", 272),
          ("3090", 936), ("3080 Ti", 912), ("3080", 760), ("3070 Ti", 608), ("3070", 448), ("3060 Ti", 448),
          ("3060", 360), ("3050", 224), ("2080", 448), ("2070", 448), ("2060", 336), ("1080", 320), ("1070", 256),
          ("1660", 192), ("9070 XT", 640), ("9070", 640), ("9060", 320), ("7900 XTX", 960), ("7900 XT", 800),
          ("7900", 576), ("7800", 624), ("7700", 432), ("7600", 288), ("6950", 576), ("6900", 512), ("6800", 512),
          ("6750", 432), ("6700", 384), ("6650", 280), ("6600", 224), ("B580", 456), ("B570", 380), ("A770", 560),
          ("A750", 512), ("A580", 512))


def mac_bw(chip: str, measured: float) -> float:
    for name, bw in MAC_BW:
        if re.search(rf"\b{re.escape(name)}\b", chip or ""):
            return float(bw)
    return max(60.0, measured * 3)


def gpu_bw(gpu: str, vram: float) -> float:
    for name, bw in GPU_BW:
        if name.lower() in (gpu or "").lower():
            return float(bw)
    return 300.0 if vram >= 6 else 120.0


def hardware(win: bool, ram_gb: float, vram_gb: float = 0.0, gpu: str = "", chip: str = "",
             mem_gbs: float = 0.0) -> dict:
    """What the computer gives a model: memory it can hold, and how fast it reads it."""
    ram_bw = min(120.0, max(25.0, mem_gbs * 2))          # the copy test runs on one core: real RAM is ~2x faster
    if win:
        mem = vram_gb + max(0.0, ram_gb - 6)            # llama.cpp spreads layers: VRAM first, the rest in RAM
        bw = gpu_bw(gpu, vram_gb) if vram_gb >= 2 else ram_bw
    else:
        mem = ram_gb * 0.75 if ram_gb < 64 else ram_gb - 12   # the GPU may wire ~3/4 of unified memory
        bw = mac_bw(chip, mem_gbs)
    mem_pts = 60 * math.log2(1 + mem / 2) / math.log2(1 + 192 / 2)
    bw_pts = 40 * math.log2(1 + bw / 25) / math.log2(1 + 800 / 25)
    return {"win": win, "ram": ram_gb, "vram": vram_gb, "mem": round(mem, 1), "bw": bw, "ram_bw": ram_bw,
            "score": max(1, min(100, round(mem_pts + bw_pts)))}


def rate(key: str, hw: dict, disk_free_gb: float | None = None) -> dict:
    """One model on this computer: fit (easy / tight / no), answer speed (tokens/s), match score 0-100."""
    label, fam, q, total, active, *_ = ROWS[key]
    size = model_bytes(key, hw["win"]) / 1e9
    act = size * min(1.0, active / total)                  # what one token reads (MoE: only the active experts)
    if hw["win"]:
        need = size * 1.03 + 2 + 0.05 * min(total, 60)     # weights + context cache + runtime
        fits = need <= hw["mem"]
        spare = hw["mem"] - need
        if hw["vram"] >= 2:
            f = max(0.0, min(1.0, (hw["vram"] - 1.5) / size))     # share of weights that sits in VRAM
            tps = 0.55 / (act * f / hw["bw"] + act * (1 - f) / hw["ram_bw"])
        else:
            tps = 0.55 * hw["ram_bw"] / act
    else:                                                  # calibrated on the 24 GB M5 (Qwen 35B: 17.4 GB peak)
        spare = hw["ram"] - (size * 1.03 + 2) - 1         # 1: what "tight" (>= 2.5 GB left) needs over "easy" - 6
        fits = size <= hw["mem"] and spare >= 1.5
        tps = 0.55 * hw["bw"] / act
    tps = round(tps, 1)
    if disk_free_gb is not None and disk_free_gb < size + 3:
        return {"fit": "no", "tps": tps, "match": 0, "note": f"нужно ~{round(size) + 3} ГБ на диске"}
    if not fits:
        return {"fit": "no", "tps": tps, "match": 0, "note": "Не хватит памяти"}
    if tps < 4:
        return {"fit": "no", "tps": tps, "match": 0, "note": f"Слишком медленно (~{tps:g} ток/с)"}
    fit = "easy" if spare >= 6 and tps >= 12 else "tight"
    match = q * min(1.0, tps / 25) ** 0.35 * (1.0 if fit == "easy" else 0.85)
    speed = "быстро" if tps >= 30 else "нормально" if tps >= 12 else "медленно"
    note = ("Потянет спокойно" if fit == "easy" else "С натягом — тяжёлые программы лучше закрыть") + \
        f" · {speed}, ~{round(tps)} ток/с"
    return {"fit": fit, "tps": tps, "match": round(match), "note": note}


def rank(hw: dict, disk_free_gb: float | None = None, keys: list[str] | None = None) -> list[dict]:
    """Every model for this computer, best match first; the top 3 that fit are marked recommended."""
    out = []
    for k in keys or available(hw["win"]):
        r = ROWS[k]
        out.append({"key": k, "label": r[0], "bytes": model_bytes(k, hw["win"]), "quality": r[2],
                    "params": r[3], **rate(k, hw, disk_free_gb)})
    out.sort(key=lambda x: (-x["match"], {"easy": 0, "tight": 1, "no": 2}[x["fit"]], x["bytes"]))
    n = 0
    for x in out:
        x["rec"] = x["fit"] != "no" and n < 3
        n += x["rec"]
    return out
