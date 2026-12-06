"""Image resizing and transcoding (JPEG, GIF, and Type 0 WBMP for WAP 1.x)."""

from __future__ import annotations

import io

from PIL import Image, ImageOps

# Guard against decompression bombs
Image.MAX_IMAGE_PIXELS = 25_000_000


class ImageError(Exception):
    """Raised when an image cannot be decoded or converted."""


def _encode_uintvar(value: int) -> bytes:
    """Encode a non-negative integer as a WAP multi-byte uintvar (7 bits per byte)."""
    if value < 0:
        raise ValueError("uintvar must be non-negative")
    out = [value & 0x7F]
    value >>= 7
    while value:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.reverse()
    return bytes(out)


def encode_wbmp(img: Image.Image) -> bytes:
    """Encode a Pillow image as a Type 0 monochrome WBMP (image/vnd.wap.wbmp)."""
    mono = img.convert("1")  # Floyd-Steinberg dithered 1-bit
    w, h = mono.size
    pixels = mono.load()

    buf = bytearray()
    buf.append(0x00)  # TypeField = 0 (B/W, no compression)
    buf.append(0x00)  # FixHeaderField = 0
    buf.extend(_encode_uintvar(w))
    buf.extend(_encode_uintvar(h))

    for y in range(h):
        byte = 0
        bit_pos = 7
        for x in range(w):
            # WBMP: 1 = white, 0 = black
            if pixels[x, y]:
                byte |= 1 << bit_pos
            bit_pos -= 1
            if bit_pos < 0:
                buf.append(byte)
                byte = 0
                bit_pos = 7
        if bit_pos != 7:
            buf.append(byte)
    return bytes(buf)


def transcode_image(
    data: bytes,
    *,
    fmt: str = "jpg",
    max_width: int = 120,
    max_height: int = 120,
) -> tuple[bytes, str]:
    """Resize an image for a vintage phone and return (bytes, content_type)."""
    fmt = fmt.lower()
    if fmt not in {"jpg", "gif", "wbmp"}:
        fmt = "jpg"

    try:
        with Image.open(io.BytesIO(data)) as im:
            im = ImageOps.exif_transpose(im)
            # Flatten transparency onto white background
            if im.mode in {"RGBA", "LA"} or (
                im.mode == "P" and "transparency" in im.info
            ):
                rgba = im.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[3])
                work = bg
            else:
                work = im.convert("RGB")
            work.thumbnail((max_width, max_height), Image.Resampling.LANCZOS)
    except Exception as exc:
        raise ImageError("Could not decode image.") from exc

    if fmt == "wbmp":
        return encode_wbmp(work), "image/vnd.wap.wbmp"

    out = io.BytesIO()
    if fmt == "gif":
        pal = work.convert("P", palette=Image.Palette.ADAPTIVE, colors=64)
        pal.save(out, format="GIF", optimize=True)
        return out.getvalue(), "image/gif"

    work.save(out, format="JPEG", quality=65, optimize=True)
    return out.getvalue(), "image/jpeg"
