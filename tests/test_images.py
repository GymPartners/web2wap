"""Tests for JPEG, GIF, and WBMP image transcoding."""

from __future__ import annotations

import io
import math
import unittest

from PIL import Image

from web2wap.images import ImageError, transcode_image


def _make_png(w: int, h: int, mode: str = "RGBA") -> bytes:
    im = Image.new(mode, (w, h), (20, 90, 200, 180) if mode == "RGBA" else (20, 90, 200))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


class ImageTests(unittest.TestCase):
    def test_jpeg_resize_and_alpha_flatten(self):
        raw = _make_png(400, 200, "RGBA")
        out, ctype = transcode_image(raw, fmt="jpg", max_width=120, max_height=120)
        self.assertEqual(ctype, "image/jpeg")
        with Image.open(io.BytesIO(out)) as im:
            self.assertEqual(im.format, "JPEG")
            self.assertEqual(im.size, (120, 60))

    def test_gif_resize(self):
        raw = _make_png(300, 300, "RGB")
        out, ctype = transcode_image(raw, fmt="gif", max_width=96, max_height=96)
        self.assertEqual(ctype, "image/gif")
        with Image.open(io.BytesIO(out)) as im:
            self.assertEqual(im.format, "GIF")
            self.assertEqual(im.size, (96, 96))

    def test_wbmp_capped_to_nokia_screen_size(self):
        raw = _make_png(400, 400, "RGB")
        out, ctype = transcode_image(raw, fmt="wbmp", max_width=120, max_height=120)
        self.assertEqual(ctype, "image/vnd.wap.wbmp")
        # Square image capped to 64x64 for 96x64 Nokia screen -> 516 bytes
        self.assertEqual(out[:4], bytes([0x00, 0x00, 64, 64]))
        self.assertEqual(len(out), 4 + math.ceil(64 / 8) * 64)

    def test_wbmp_binary_format(self):
        raw = _make_png(200, 100, "RGB")
        out, ctype = transcode_image(raw, fmt="wbmp", max_width=80, max_height=80)
        self.assertEqual(ctype, "image/vnd.wap.wbmp")
        self.assertEqual(out[:4], bytes([0x00, 0x00, 80, 40]))
        expected_pixels = math.ceil(80 / 8) * 40
        self.assertEqual(len(out), 4 + expected_pixels)

    def test_rejects_oversized_dimensions(self):
        raw = _make_png(5000, 100, "RGB")
        with self.assertRaises(ImageError):
            transcode_image(raw, fmt="jpg")


if __name__ == "__main__":
    unittest.main()
