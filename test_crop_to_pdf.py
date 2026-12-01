import argparse
import io
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from PIL import Image

from crop_to_pdf import (
    CropSpec,
    collect_images,
    crop_from_anchor,
    main,
    parse_crop,
    rotate_clockwise,
)


class CollectImagesTests(unittest.TestCase):
    def test_collect_images_filters_by_glob_pattern(self):
        with tempfile.TemporaryDirectory() as tmp:
            input_dir = Path(tmp)
            for name in ("scan-001.jpg", "scan-002.jpg", "report.tif", "notes.txt"):
                (input_dir / name).touch()

            names = [p.name for p in collect_images(input_dir, "scan-*.jpg")]

        self.assertEqual(names, ["scan-001.jpg", "scan-002.jpg"])

    def test_collect_images_without_pattern_keeps_all_supported_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            input_dir = Path(tmp)
            for name in ("scan-001.jpg", "report.tif", "notes.txt"):
                (input_dir / name).touch()

            names = [p.name for p in collect_images(input_dir)]

        self.assertEqual(names, ["report.tif", "scan-001.jpg"])


class MainGlobTests(unittest.TestCase):
    def test_glob_argument_limits_which_images_are_processed(self):
        with tempfile.TemporaryDirectory() as tmp:
            input_dir = Path(tmp)
            for name in ("alpha-1.png", "alpha-2.png", "beta-1.png"):
                Image.new("RGB", (4, 4), "white").save(input_dir / name)
            output = input_dir / "result.pdf"
            log = io.StringIO()
            with redirect_stdout(log):
                status = main([
                    "-i", str(input_dir),
                    "--glob", "alpha-*.png",
                    "-o", str(output),
                ])

            self.assertEqual(status, 0)
            self.assertIn("Found 2 image(s)", log.getvalue())
            self.assertTrue(output.is_file())


class RotateClockwiseTests(unittest.TestCase):
    def test_rotation_maps_pixels_clockwise_for_every_supported_angle(self):
        image = Image.new("L", (2, 3))
        image.putdata(list(range(6)))
        expected = {
            0: [0, 1, 2, 3, 4, 5],
            90: [4, 2, 0, 5, 3, 1],
            180: [5, 4, 3, 2, 1, 0],
            270: [1, 3, 5, 0, 2, 4],
        }

        for degrees, pixels in expected.items():
            with self.subTest(degrees=degrees):
                self.assertEqual(list(rotate_clockwise(image, degrees).get_flattened_data()), pixels)


class ParseCropTests(unittest.TestCase):
    def test_parse_crop_returns_width_height_and_offsets(self):
        crop = parse_crop("2396x1656+10+20")

        self.assertEqual((crop.width, crop.height, crop.x, crop.y), (2396, 1656, 10, 20))

    def test_parse_crop_rejects_invalid_geometry(self):
        invalid = (
            "2396x1656",
            "2396x1656+10",
            "0x1656+10+20",
            "2396x0+10+20",
            "2396x1656+-1+20",
            "2396x1656+10+-20",
            "2396X1656+10+20",
        )

        for value in invalid:
            with self.subTest(value=value), self.assertRaises(argparse.ArgumentTypeError):
                parse_crop(value)


class CropFromAnchorTests(unittest.TestCase):
    def test_crop_origin_is_measured_from_each_anchor(self):
        image = Image.new("L", (5, 5))
        image.putdata(list(range(25)))
        expected = {
            "tl": [6, 7, 11, 12],
            "tr": [7, 8, 12, 13],
            "bl": [11, 12, 16, 17],
            "br": [12, 13, 17, 18],
        }

        for anchor, pixels in expected.items():
            with self.subTest(anchor=anchor):
                cropped = crop_from_anchor(image, CropSpec(2, 2, 1, 1), anchor)
                self.assertEqual(list(cropped.get_flattened_data()), pixels)

    def test_top_left_crop_pads_white_on_the_opposite_edges(self):
        image = Image.new("RGB", (2, 2))
        image.putdata([(v, v, v) for v in range(4)])
        white = (255, 255, 255)

        cropped = crop_from_anchor(image, CropSpec(3, 3, 0, 0), "tl")

        self.assertEqual(
            list(cropped.get_flattened_data()),
            [(0, 0, 0), (1, 1, 1), white,
             (2, 2, 2), (3, 3, 3), white,
             white, white, white],
        )

    def test_bottom_right_crop_pads_white_on_the_opposite_edges(self):
        image = Image.new("RGB", (2, 2))
        image.putdata([(v, v, v) for v in range(4)])
        white = (255, 255, 255)

        cropped = crop_from_anchor(image, CropSpec(3, 3, 0, 0), "br")

        self.assertEqual(
            list(cropped.get_flattened_data()),
            [white, white, white,
             white, (0, 0, 0), (1, 1, 1),
             white, (2, 2, 2), (3, 3, 3)],
        )


def quadrant_image():
    """6x6 image with a dark border and white/grey/black 2x2 quadrants."""
    pixels = []
    for y in range(6):
        for x in range(6):
            if x in (0, 5) or y in (0, 5):
                pixels.append((10, 10, 10))
            elif x in (1, 2) and y in (1, 2):
                pixels.append((250, 250, 250))
            elif x in (3, 4) and y in (3, 4):
                pixels.append((0, 0, 0))
            else:
                pixels.append((120, 120, 120))
    image = Image.new("RGB", (6, 6))
    image.putdata(pixels)
    return image


def mean_brightness(image):
    pixels = list(image.get_flattened_data())
    return sum(sum(pixel) / len(pixel) for pixel in pixels) / len(pixels)


class MainCropTests(unittest.TestCase):
    def save_single_jpeg(self, source, *options):
        input_dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, input_dir, ignore_errors=True)
        source.save(input_dir / "scan.png")
        log = io.StringIO()
        with redirect_stdout(log), redirect_stderr(log):
            status = main([
                "-i", str(input_dir), "--no-pdf", "-o", str(input_dir / "out"), *options,
            ])
        self.assertEqual(status, 0, log.getvalue())
        with Image.open(input_dir / "out_001.jpg") as saved:
            return saved.copy()

    def test_without_crop_keeps_rotated_dimensions(self):
        source = Image.new("RGB", (2, 3), (10, 10, 10))

        saved = self.save_single_jpeg(source, "--rotate", "90")

        self.assertEqual(saved.size, (3, 2))

    def test_default_rotation_and_anchor_without_crop_leave_dimensions_unchanged(self):
        source = Image.new("RGB", (2, 3), (10, 10, 10))

        saved = self.save_single_jpeg(source, "--crop-anchor", "br")

        self.assertEqual(saved.size, (2, 3))

    def test_crop_anchor_defaults_to_top_left(self):
        saved = self.save_single_jpeg(quadrant_image(), "--crop", "2x2+1+1")

        self.assertGreater(mean_brightness(saved), 220)

    def test_crop_anchor_selects_each_corner(self):
        expected = {"tl": 250, "tr": 120, "bl": 120, "br": 0}

        for anchor, brightness in expected.items():
            with self.subTest(anchor=anchor):
                saved = self.save_single_jpeg(
                    quadrant_image(), "--crop", "2x2+1+1", "--crop-anchor", anchor,
                )
                self.assertLess(abs(mean_brightness(saved) - brightness), 30)

    def test_crop_is_applied_after_rotation(self):
        saved = self.save_single_jpeg(
            quadrant_image(), "--rotate", "90", "--crop", "2x2+1+1",
            "--crop-anchor", "tr",
        )

        self.assertGreater(mean_brightness(saved), 220)


if __name__ == "__main__":
    unittest.main()
