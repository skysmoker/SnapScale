from __future__ import annotations

import random
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from app.converter import convert_file

class ConverterTests(unittest.TestCase):
    def test_resize_scales_100_80_60_40(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "sample.png"
            Image.new("RGB", (200, 100), (10, 20, 30)).save(src, "PNG")

            expected = {
                100: (200, 100),
                80: (160, 80),
                60: (120, 60),
                40: (80, 40),
            }
            for scale, (w, h) in expected.items():
                res = convert_file(src, "PNG", scale_percent=scale)
                self.assertTrue(res.success, res.message)
                self.assertIsNotNone(res.output)
                assert res.output is not None
                self.assertTrue(res.output.exists())
                self.assertIn("_converted", res.output.stem)
                with Image.open(res.output) as out_img:
                    self.assertEqual(out_img.size, (w, h))

    def test_alpha_to_jpg_uses_white_background(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "transparent.png"
            Image.new("RGBA", (32, 32), (0, 0, 0, 0)).save(src, "PNG")

            res = convert_file(src, "JPG", scale_percent=100)
            self.assertTrue(res.success, res.message)
            assert res.output is not None
            with Image.open(res.output) as out_img:
                self.assertEqual(out_img.mode, "RGB")
                pixel = out_img.getpixel((10, 10))
                self.assertGreater(pixel[0], 240)
                self.assertGreater(pixel[1], 240)
                self.assertGreater(pixel[2], 240)

    def test_no_overwrite_existing_converted_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "photo.png"
            Image.new("RGB", (50, 50), (100, 150, 200)).save(src, "PNG")

            r1 = convert_file(src, "JPG", scale_percent=100)
            r2 = convert_file(src, "JPG", scale_percent=100)
            self.assertTrue(r1.success)
            self.assertTrue(r2.success)
            self.assertNotEqual(r1.output, r2.output)
            assert r1.output is not None and r2.output is not None
            self.assertTrue(r1.output.exists())
            self.assertTrue(r2.output.exists())

    def test_quality_affects_jpg_and_webp_size(self) -> None:
        rng = random.Random(42)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "noisy.png"
            img = Image.new("RGB", (240, 240))
            pixels = [
                (rng.randrange(256), rng.randrange(256), rng.randrange(256))
                for _ in range(240 * 240)
            ]
            img.putdata(pixels)
            img.save(src, "PNG")

            for fmt in ("JPG", "WEBP"):
                low = convert_file(src, fmt, scale_percent=100, quality=35)
                high = convert_file(src, fmt, scale_percent=100, quality=95)
                self.assertTrue(low.success, low.message)
                self.assertTrue(high.success, high.message)
                assert low.output is not None and high.output is not None
                self.assertLess(low.output.stat().st_size, high.output.stat().st_size)

    def test_invalid_quality_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "sample.png"
            Image.new("RGB", (20, 20), (1, 2, 3)).save(src, "PNG")

            for bad in (0, 101, -10):
                res = convert_file(src, "JPG", scale_percent=100, quality=bad)
                self.assertFalse(res.success)

    def test_output_dir_creates_folder_and_saves_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "photo.png"
            out_dir = tmp_path / "exported" / "sub"
            Image.new("RGB", (100, 50), (20, 120, 220)).save(src, format="PNG")

            res = convert_file(src, "JPG", scale_percent=80, quality=85, output_dir=out_dir)

            self.assertTrue(res.success, res.message)
            self.assertIsNotNone(res.output)
            assert res.output is not None
            self.assertTrue(res.output.exists())
            self.assertEqual(res.output.parent, out_dir)
            self.assertEqual(res.output.name, "photo_converted.jpg")

    def test_missing_file_returns_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does_not_exist.png"
            res = convert_file(missing, "PNG", scale_percent=100)
            self.assertFalse(res.success)
            self.assertIsNone(res.output)

    def test_unsupported_format_returns_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "sample.png"
            Image.new("RGB", (16, 16), (10, 20, 30)).save(src, "PNG")
            res = convert_file(src, "UNKNOWN_FMT", scale_percent=100)
            self.assertFalse(res.success)
            self.assertIsNone(res.output)

    def test_corrupted_image_returns_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "broken.png"
            bad.write_bytes(b"not a valid image payload")
            res = convert_file(bad, "JPG", scale_percent=100)
            self.assertFalse(res.success)
            self.assertIsNone(res.output)

    def test_missing_file_returns_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does_not_exist.png"
            res = convert_file(missing, "PNG", scale_percent=100)
            self.assertFalse(res.success)
            self.assertIsNone(res.output)

    def test_unsupported_format_returns_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "sample.png"
            Image.new("RGB", (16, 16), (10, 20, 30)).save(src, "PNG")
            res = convert_file(src, "UNKNOWN_FMT", scale_percent=100)
            self.assertFalse(res.success)
            self.assertIsNone(res.output)

    def test_corrupted_image_returns_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "broken.png"
            bad.write_bytes(b"not a valid image payload")
            res = convert_file(bad, "JPG", scale_percent=100)
            self.assertFalse(res.success)
            self.assertIsNone(res.output)

if __name__ == "__main__":
    unittest.main()
