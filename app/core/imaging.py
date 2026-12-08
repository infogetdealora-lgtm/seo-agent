"""Image compression on our own server: no paid API, no third-party upload.

One image in, a smaller image out. The original bytes are never modified and
never stored, and the monthly cap is a plan feature (`img_compress`), so the
number lives in the plans table, not in this module (parent, 2026-12-08).
"""
from __future__ import annotations

import io

from PIL import Image

MAX_PIXELS = 40_000_000   # a phone photo is ~12 MP; this refuses a bomb
MAX_WIDTH = 2400          # wider than any page needs, and the big saving
QUALITY = 82


def compress(data: bytes) -> tuple:
    """Return (bytes, mime, info) for the compressed image."""
    im = Image.open(io.BytesIO(data))
    im.load()
    if im.width * im.height > MAX_PIXELS:
        raise ValueError("too_large")
    info = {"in_bytes": len(data), "width": im.width, "height": im.height}
    source = (im.format or "").upper()
    keep_png = source in ("PNG", "GIF", "WEBP") and (
        im.mode in ("RGBA", "LA", "P") or "transparency" in im.info)
    if not keep_png and im.mode not in ("RGB", "L"):
        im = im.convert("RGB")
    if im.width > MAX_WIDTH:
        height = round(im.height * MAX_WIDTH / im.width)
        im = im.resize((MAX_WIDTH, height), Image.LANCZOS)
    buf = io.BytesIO()
    if keep_png:
        im.save(buf, format="PNG", optimize=True)
        mime, ext = "image/png", "png"
    else:
        im.save(buf, format="JPEG", quality=QUALITY, optimize=True, progressive=True)
        mime, ext = "image/jpeg", "jpg"
    out = buf.getvalue()
    info.update({"out_bytes": len(out), "mime": mime, "ext": ext,
                 "width": im.width, "height": im.height})
    return out, mime, info
