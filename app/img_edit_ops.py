"""IMG edits on an image (HIV-14): the prompt + Klein box table for a set of marked regions, and the image operations
the worker does around FLUX (output size, annotated copy, mask union, feathered composite back onto the original).

FLUX 3 Image Klein has no mask / inpainting input. What it does support natively (flux3_mlx/bbox.py, vendored from
BFL): reference images (ref_image_0 = the image being edited) and a bounding-box table appended to the caption —
rows {"id", "from": "ref_image_N", "src_bbox", "tgt_bbox", "desc"} on a 0-1000 canvas, cited as <id> in the caption.
So every region (an auto-detected object or a brush / lasso area) becomes one row (its bounding box + the edit text),
and after generation the worker pastes the result back onto the original only inside the (feathered) union of the
regions, so everything that was not marked stays pixel-identical. Fallback mode "annotated": no box table; an extra
reference = the original with numbered coloured marks, and the caption refers to the numbers.

Pure-python helpers (compose, norm_box) are used by VG; the image helpers import PIL lazily (worker: ~/VG/.venv-img)."""
from __future__ import annotations

import math

MARK_COLORS = [(255, 64, 64), (64, 160, 255), (60, 200, 90), (255, 170, 0), (190, 90, 255), (0, 200, 200),
               (255, 90, 190), (150, 150, 150), (255, 230, 40), (120, 80, 40)]
MAX_REGIONS = 8
PIXELS_MAX = 1_600_000


def norm_box(b) -> list[float] | None:
    """[x0, y0, x1, y1] in 0-1 (any order) -> clamped, sorted, at least 1% wide/high; None if unusable."""
    try:
        x0, y0, x1, y1 = (max(0.0, min(1.0, float(v))) for v in b)
    except (TypeError, ValueError):
        return None
    x0, x1 = sorted((x0, x1))
    y0, y1 = sorted((y0, y1))
    if x1 - x0 < 0.01 or y1 - y0 < 0.01:
        return None
    return [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)]


def _clean(text: str, n: int = 300) -> str:
    return " ".join(str(text or "").split())[:n].rstrip(" .;")


def compose(regions: list[dict], text: str = "", mode: str = "boxes", n_refs: int | None = None) -> tuple[str, list[dict]]:
    """regions: [{"box": [x0,y0,x1,y1] 0-1, "text", "label"?, "ref"?: index of its reference image (ref_image_N, N≥1)}].
    -> (caption, boxes for Flux3Klein(boxes=...)) — boxes are [] in "annotated" mode."""
    g = _clean(text, 1000)
    rows, parts = [], []
    for i, r in enumerate(regions[:MAX_REGIONS], 1):
        x0, y0, x1, y1 = r["box"]
        what = _clean(r.get("text"))
        label = _clean(r.get("label"), 60)
        ref = r.get("ref")
        tail = f" (look: ref_image_{ref})" if ref else ""
        if mode == "annotated":
            name = ["red", "blue", "green", "orange", "purple", "cyan", "pink", "grey"][(i - 1) % 8]
            parts.append(f"mark {i} ({name}{', ' + label if label else ''}): {what}{tail}")
        else:
            rid = f"edit_{i}"
            parts.append(f"<{rid}>{' (' + label + ')' if label else ''}: {what}{tail}")
            rows.append({"id": rid, "from": "ref_image_0", "src_bbox": [y0, x0, y1, x1], "tgt_bbox": [y0, x0, y1, x1],
                         "desc": (f"{label}: " if label else "") + what + tail})
    if mode == "annotated":
        n = n_refs or 1 + len({r["ref"] for r in regions if r.get("ref")})   # the marked copy is appended last
        head = (f"Edit ref_image_0. ref_image_{n} is the same picture with numbered coloured marks showing where to change it "
                f"(the marks are guides only — do not draw them).")
    elif parts:
        head = "Edit ref_image_0 only inside the marked boxes."
    else:
        head = "Edit ref_image_0."
    body = (" Changes: " + "; ".join(parts) + ".") if parts else ""
    extra = f" Overall: {g}." if g and parts else (f" {g}." if g else "")
    keep = (" Keep everything else as in ref_image_0." if g else
            " Keep everything else exactly as in ref_image_0: same composition, framing, lighting and style.")
    return (head + body + extra + keep).strip(), rows


# ------------------------------------------------------------------ image side (PIL; runs in the worker)
def edit_size(w: int, h: int, max_pixels: int = PIXELS_MAX) -> tuple[int, int]:
    """Output size for an edit: the source aspect, multiples of 16, ≤ max_pixels, sides 256–2048."""
    s = min(1.0, math.sqrt(max_pixels / float(w * h)))
    ow, oh = max(256, min(2048, int(w * s) // 16 * 16)), max(256, min(2048, int(h * s) // 16 * 16))
    return ow, oh


def region_mask(size, regions: list[dict], pad: float = 0.015):
    """Union of the regions as an L mask (255 = edited) at `size`: boxes (padded) and painted masks (alpha or luminance)."""
    from PIL import Image, ImageDraw, ImageOps
    W, H = size
    m = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(m)
    p = pad * max(W, H)
    for r in regions:
        mp = r.get("mask")
        if mp:
            im = Image.open(mp)
            a = im.getchannel("A") if "A" in im.getbands() else ImageOps.grayscale(im)
            a = a.resize((W, H), Image.Resampling.BILINEAR).point(lambda v: 255 if v > 24 else 0)
            m.paste(255, (0, 0), a)
        elif r.get("box"):
            x0, y0, x1, y1 = r["box"]
            d.rectangle([x0 * W - p, y0 * H - p, x1 * W + p, y1 * H + p], fill=255)
    return m


def feather(mask, grow: int | None = None, blur: int | None = None):
    from PIL import ImageFilter
    W, H = mask.size
    grow = grow if grow is not None else max(3, int(max(W, H) * 0.012))
    blur = blur if blur is not None else max(2, int(max(W, H) * 0.01))
    k = grow * 2 + 1
    m = mask.filter(ImageFilter.MaxFilter(min(k, 61))) if grow else mask
    return m.filter(ImageFilter.GaussianBlur(blur)) if blur else m


def composite(gen, src, regions: list[dict]):
    """The generated image inside the feathered region union, the original everywhere else (at the original's size)."""
    from PIL import Image
    src = src.convert("RGB")
    g = gen.convert("RGB")
    if g.size != src.size:
        g = g.resize(src.size, Image.Resampling.LANCZOS)
    mask = feather(region_mask(src.size, regions))
    return Image.composite(g, src, mask)


def annotate(src, regions: list[dict]):
    """A copy of the original with numbered coloured outlines (fallback reference for the 'annotated' mode)."""
    from PIL import ImageChops, ImageDraw, ImageFilter
    im = src.convert("RGB").copy()
    W, H = im.size
    d = ImageDraw.Draw(im)
    lw = max(3, int(max(W, H) * 0.005))
    for i, r in enumerate(regions, 1):
        c = MARK_COLORS[(i - 1) % len(MARK_COLORS)]
        if r.get("mask"):
            m = region_mask((W, H), [r], 0)
            outline = ImageChops.subtract(m.filter(ImageFilter.MaxFilter(min(lw * 2 + 1, 61))), m)
            im.paste(c, (0, 0), outline)
            bb = m.getbbox() or (0, 0, 1, 1)
        else:
            x0, y0, x1, y1 = r["box"]
            bb = (int(x0 * W), int(y0 * H), int(x1 * W), int(y1 * H))
            d.rectangle(bb, outline=c, width=lw)
        rr = max(12, int(max(W, H) * 0.018))
        cx, cy = bb[0] + rr, max(rr, bb[1] - rr // 2)
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=c)
        d.text((cx, cy), str(i), fill=(255, 255, 255), anchor="mm", font_size=int(rr * 1.3))
    return im


# ------------------------------------------------------------------ detector output (Florence-2 <OD> / <DENSE_REGION_CAPTION>)
def parse_florence(text: str) -> list[dict]:
    """'<s>microphone<loc_611><loc_294><loc_953><loc_513><loc_117>…table<loc_0>…' -> [{label, box: [x0,y0,x1,y1] 0-1}].
    A label may be followed by several boxes; coordinates are 1000 bins over the image."""
    import re
    t = re.sub(r"</?s>|<pad>", "", str(text or ""))
    out = []
    for m in re.finditer(r"([^<]*)((?:<loc_\d+>){4,})", t):
        label = " ".join(m.group(1).split())[:60]
        locs = [int(v) for v in re.findall(r"<loc_(\d+)>", m.group(2))]
        for k in range(0, len(locs) - 3, 4):
            b = norm_box([(min(999, v) + 0.5) / 1000.0 for v in locs[k:k + 4]])
            if b and label:
                out.append({"label": label, "box": b})
    return out


def _iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / u if u > 0 else 0.0


def merge_objects(*lists, max_area: float = 0.9, limit: int = 40) -> list[dict]:
    """Union of detections; near-duplicates (IoU > 0.8) keep the first; whole-frame boxes dropped."""
    out: list[dict] = []
    for lst in lists:
        for o in lst or []:
            b = o["box"]
            if (b[2] - b[0]) * (b[3] - b[1]) > max_area:
                continue
            if any(_iou(b, x["box"]) > 0.8 for x in out):
                continue
            out.append({"label": o["label"], "box": b})
    return out[:limit]
