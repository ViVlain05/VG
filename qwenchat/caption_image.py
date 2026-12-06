"""One-shot image description for Qwen Chat (runs under ~/VG/.venv-img): Florence-2 base (0.55 GB) -> a detailed caption + OCR text.
Usage: python caption_image.py IMAGE MODEL_DIR   -> prints one JSON line {"caption","ocr"} (or {"error"})."""
import json
import os
import sys
import tempfile

try:
    from mlx_vlm import generate, load
    from PIL import Image, ImageOps

    path, model_dir = sys.argv[1], sys.argv[2]
    im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    im.thumbnail((1280, 1280))
    tmp = os.path.join(tempfile.gettempdir(), f"qc_cap_{os.getpid()}.png")
    im.save(tmp)
    model, proc = load(model_dir)

    def run(task, n):
        r = generate(model, proc, prompt=task, image=[tmp], max_tokens=n, temperature=0.0, verbose=False)
        t = getattr(r, "text", r)
        for tok in ("</s>", "<s>", "<pad>"):
            t = t.replace(tok, " ")
        return " ".join(str(t).split())

    out = {"caption": run("<MORE_DETAILED_CAPTION>", 220), "ocr": run("<OCR>", 500)}
    os.unlink(tmp)
    sys.stdout = sys.__stdout__
    print(json.dumps(out, ensure_ascii=False))
except Exception as e:  # noqa: BLE001
    print(json.dumps({"error": f"{type(e).__name__}: {e}"[:300]}, ensure_ascii=False))
