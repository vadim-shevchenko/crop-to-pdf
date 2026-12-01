import argparse
import io
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import numpy as np
from PIL import Image

from crop_to_pdf import (
    DEFAULT_MIN_INK_FRACTION,
    DEFAULT_THRESHOLD,
    CropSpec,
    collect_images,
    crop_from_anchor,
    crop_to_content,
    find_content_box,
    main,
    parse_crop,
    process_image,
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

    def test_crop_is_applied_before_rotation(self):
        # Top-left 2x2 is white, the rest is black. A top-left crop of the
        # source keeps the white quadrant; cropping after a 90-degree rotation
        # would take the black bottom-left quadrant instead.
        source = Image.new("RGB", (4, 4), (0, 0, 0))
        source.paste((255, 255, 255), (0, 0, 2, 2))

        saved = self.save_single_jpeg(
            source, "--rotate", "90", "--crop", "2x2+0+0", "--crop-anchor", "tl",
        )

        self.assertGreater(mean_brightness(saved), 220)

    def test_crop_skips_automatic_content_crop(self):
        # The black square is the detected content. Auto-cropping first would
        # reduce the image to that square, so a top-left manual crop would be
        # black. Cropping the source instead keeps the white top-left corner.
        source = Image.new("RGB", (10, 10), (255, 255, 255))
        source.paste((0, 0, 0), (5, 5, 7, 7))

        saved = self.save_single_jpeg(source, "--crop", "2x2+0+0")

        self.assertGreater(mean_brightness(saved), 220)

    def test_no_crop_skips_automatic_content_crop(self):
        # Without --no-crop the black square would be auto-cropped to 2x2.
        source = Image.new("RGB", (10, 10), (255, 255, 255))
        source.paste((0, 0, 0), (5, 5, 7, 7))

        saved = self.save_single_jpeg(source, "--no-crop")

        self.assertEqual(saved.size, (10, 10))

    def test_no_crop_overrides_manual_crop(self):
        source = Image.new("RGB", (10, 10), (255, 255, 255))
        source.paste((0, 0, 0), (5, 5, 7, 7))

        saved = self.save_single_jpeg(source, "--no-crop", "--crop", "2x2+0+0")

        self.assertEqual(saved.size, (10, 10))
        self.assertGreater(mean_brightness(saved), 220)

    def test_no_crop_still_rotates(self):
        source = Image.new("RGB", (2, 3), (10, 10, 10))

        saved = self.save_single_jpeg(source, "--no-crop", "--rotate", "90")

        self.assertEqual(saved.size, (3, 2))


def gradient_photo():
    """
    A photographed page: shaded grey page flush with the top/left, a bright
    gradient surround to the right/bottom, text, and stray dark speckles.
    The page rectangle is (0, 0, 680, 470) on a 700x1000 image.
    """
    rng = np.random.default_rng(7)
    height, width = 1000, 700
    yy, xx = np.mgrid[0:height, 0:width]
    background = np.clip(
        195 + 45 * (xx / width) + 30 * (yy / height) + rng.normal(0, 2, (height, width)),
        0, 255,
    )
    page = np.clip(185 + 10 * (xx / width) + rng.normal(0, 3, (height, width)), 0, 255)
    pixels = background.copy()
    pixels[:680, :470] = page[:680, :470]
    pixels[60:340, 60:420] = 40       # text
    pixels[655:665, 50:450] = 35      # dark rule near the page bottom
    pixels[0:6, :400] = 35            # ink touching the top/left edges
    pixels[:600, 0:6] = 35
    pixels[rng.integers(0, height, 40), rng.integers(0, width, 40)] = 0
    return Image.fromarray(pixels.astype(np.uint8), "L")


def flat_page():
    """A shaded page (50, 40, 750, 560) on a brighter uniform background."""
    pixels = np.full((800, 600), 235, dtype=np.uint8)
    pixels[50:750, 40:560] = 190
    pixels[130:350, 100:500] = 40
    return Image.fromarray(pixels, "L")


def clean_scan():
    """A pure white scan with dark text at (130, 100, 350, 500)."""
    pixels = np.full((800, 600), 255, dtype=np.uint8)
    pixels[130:350, 100:500] = 40
    return Image.fromarray(pixels, "L")


class FindContentBoxTest(unittest.TestCase):
    def test_gradient_photo_ignores_bright_surround_and_speckles(self):
        """A shaded page on a bright gradient must not return the whole photo."""
        box = find_content_box(gradient_photo())

        self.assertIsNotNone(box)
        top, left, bottom, right = box
        self.assertLessEqual(right, 480)   # page ends at x=470, not at x=700
        self.assertLessEqual(bottom, 700)  # page ends at y=680, not at y=1000

    def test_flat_page_with_wide_margins_keeps_whole_page(self):
        """A visible page edge must expand the ink box to the page rectangle."""
        box = find_content_box(flat_page())

        self.assertIsNotNone(box)
        for actual, expected in zip(box, (50, 40, 750, 560)):
            self.assertAlmostEqual(actual, expected, delta=6)

    def test_clean_scan_without_page_edge_keeps_text_box(self):
        """Page-edge detection must not fire when page and background are equal."""
        self.assertEqual(find_content_box(clean_scan()), (130, 100, 350, 500))

    def test_blank_image_has_no_content_box(self):
        """An image without dark content is left uncropped."""
        blank = Image.fromarray(np.full((50, 60), 255, dtype=np.uint8), "L")
        self.assertIsNone(find_content_box(blank))


class CropToContentTest(unittest.TestCase):
    def test_default_options_crop_the_photo_page(self):
        """The pipeline must use the robust detector, not threshold 200."""
        cropped = crop_to_content(gradient_photo(), margin=0)

        width, height = cropped.size
        self.assertLessEqual(width, 480)   # page is 470 px wide, photo is 700
        self.assertLessEqual(height, 700)  # page is 680 px tall, photo is 1000


class PipelineTest(unittest.TestCase):
    def test_process_image_forwards_min_ink_fraction(self):
        """The full pipeline must honour the density setting before rotating."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "page.png"
            gradient_photo().save(path)
            rotated = process_image(
                path, margin=0, threshold=DEFAULT_THRESHOLD, rotate=90,
                min_ink_fraction=DEFAULT_MIN_INK_FRACTION,
            )

        width, height = rotated.size
        self.assertLessEqual(width, 700)   # rotated width = cropped height
        self.assertLessEqual(height, 480)  # rotated height = cropped width

    def test_process_image_no_crop_skips_content_crop_but_rotates(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "page.png"
            gradient_photo().save(path)
            rotated = process_image(
                path, margin=0, threshold=DEFAULT_THRESHOLD, rotate=90,
                no_crop=True,
            )

        self.assertEqual(rotated.size, (1000, 700))

    def test_cli_accepts_min_ink_fraction(self):
        """The new tuning knob must be reachable from the command line."""
        with tempfile.TemporaryDirectory() as directory:
            photo = Path(directory) / "page.png"
            gradient_photo().save(photo)
            output = Path(directory) / "result.pdf"
            status = main([
                "--input-dir", directory, "--output", str(output),
                "--min-ink-fraction", "0.01",
            ])
            self.assertEqual(status, 0)
            self.assertTrue(output.is_file())

    def test_crop_and_anchor_replace_fixed_corner_crop(self):
        """A fixed crop on the source is rotated to an exact-size output."""
        with tempfile.TemporaryDirectory() as directory:
            photo = Path(directory) / "page.png"
            gradient_photo().save(photo)
            prefix = Path(directory) / "result"
            status = main([
                "--input-dir", directory, "--no-pdf", "--output", str(prefix),
                "--rotate", "90", "--crop", "4x3+0+0", "--crop-anchor", "tr",
            ])

            self.assertEqual(status, 0)
            with Image.open(prefix.with_name("result_001.jpg")) as saved:
                self.assertEqual(saved.size, (3, 4))


class RemovedFixedCropArgumentsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.input_dir = Path(tmp.name)
        Image.new("RGB", (8, 6), "white").save(self.input_dir / "page.png")

    def test_fixed_crop_flags_are_not_accepted_by_the_cli(self):
        """Only --crop and --crop-anchor may request a fixed-size crop."""
        for flag in (
            ["--fixed-crop"],
            ["--no-fixed-crop"],
            ["--crop-width", "4"],
            ["--crop-height", "3"],
        ):
            with self.subTest(flag=flag):
                log = io.StringIO()
                with redirect_stdout(log), redirect_stderr(log):
                    with self.assertRaises(SystemExit) as caught:
                        main([
                            "-i", str(self.input_dir),
                            "-o", str(self.input_dir / "out.pdf"),
                            *flag,
                        ])
                self.assertEqual(caught.exception.code, 2)
                self.assertIn("unrecognized arguments", log.getvalue())

    def test_process_image_rejects_fixed_crop_keywords(self):
        """The Python API follows the CLI in exposing only --crop-style geometry."""
        with self.assertRaises(TypeError):
            process_image(
                self.input_dir / "page.png", 0, DEFAULT_THRESHOLD,
                crop_width=4, crop_fixed=False,
            )


if __name__ == "__main__":
    unittest.main()
