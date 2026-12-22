"""Turn a generated image into a print file: transparent, sized in inches, 300 DPI."""
from __future__ import annotations

import io

import numpy as np
from PIL import Image

DPI = 300
SIZES = {"front": (12, 16), "oversized": (15, 18), "chest": (4, 4)}  # inches, width x height
CLEAR, SOLID = 14, 56  # color distance from the background: below is removed, above is kept
ROWS = 512


class NotFlat(Exception):
    pass


def background_color(pixels: np.ndarray) -> np.ndarray:
    edge = max(2, min(pixels.shape[:2]) // 100)
    border = np.concatenate([
        pixels[:edge].reshape(-1, 3), pixels[-edge:].reshape(-1, 3),
        pixels[:, :edge].reshape(-1, 3), pixels[:, -edge:].reshape(-1, 3)])
    color = np.median(border, axis=0)
    if (np.abs(border - color).max(axis=1) > CLEAR * 1.5).mean() > 0.08:
        raise NotFlat()
    return color.astype(np.float32)


def knock_out(image: Image.Image) -> Image.Image:
    """Remove the flat background color everywhere, including inside letters and gaps.

    Edge pixels are a blend of ink and background, so the background is also
    subtracted from their color. Otherwise a halo would print around the art.
    """
    pixels = np.asarray(image.convert("RGB"))
    back = background_color(pixels)
    out = np.empty(pixels.shape[:2] + (4,), dtype=np.uint8)
    for top in range(0, len(pixels), ROWS):  # in strips, to keep 4K memory use low
        part = pixels[top:top + ROWS].astype(np.float32)
        distance = np.abs(part - back).max(axis=2)
        alpha = np.clip((distance - CLEAR) / (SOLID - CLEAR), 0, 1)
        safe = np.maximum(alpha, 1 / 255)[..., None]
        ink = np.clip((part - (1 - alpha[..., None]) * back) / safe, 0, 255)
        out[top:top + ROWS, :, :3] = np.rint(ink)
        out[top:top + ROWS, :, 3] = alpha * 255 + 0.5
    out[out[..., 3] == 0] = 0
    return Image.fromarray(out)


def build(image: Image.Image, size: str, remove: bool) -> tuple[Image.Image, dict]:
    art = image if image.mode == "RGBA" else None
    if remove:
        if not (art and art.getextrema()[3][0] < 255):  # already transparent art is left alone
            art = knock_out(image)
        box = art.getchannel("A").point(lambda a: 255 if a > 24 else 0).getbbox()
        if not box:
            raise NotFlat()
        art = art.crop(box)
    else:
        art = image.convert("RGB")
    max_w, max_h = SIZES[size]
    scale = min(max_w * DPI / art.width, max_h * DPI / art.height)
    target = (max(1, round(art.width * scale)), max(1, round(art.height * scale)))
    info = {
        "width_in": round(target[0] / DPI, 1), "height_in": round(target[1] / DPI, 1),
        "pixels": "%d × %d" % target, "native_dpi": round(DPI / scale),
    }
    return art.resize(target, Image.LANCZOS), info


def encode(art: Image.Image) -> bytes:
    out = io.BytesIO()
    art.save(out, "PNG", dpi=(DPI, DPI), compress_level=4)
    return out.getvalue()
