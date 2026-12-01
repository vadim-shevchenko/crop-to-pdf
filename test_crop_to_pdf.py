"""Tests for content-box detection in crop_to_pdf.py."""

import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from crop_to_pdf import (
    DEFAULT_MIN_INK_FRACTION,
    DEFAULT_THRESHOLD,
    crop_to_content,
    find_content_box,
    main,
    process_image,
)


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
                path, margin=0, threshold=DEFAULT_THRESHOLD,
                crop_width=2396, crop_height=1656, crop_fixed=False,
                min_ink_fraction=DEFAULT_MIN_INK_FRACTION,
            )

        width, height = rotated.size
        self.assertLessEqual(width, 700)   # rotated width = cropped height
        self.assertLessEqual(height, 480)  # rotated height = cropped width

    def test_cli_accepts_min_ink_fraction(self):
        """The new tuning knob must be reachable from the command line."""
        with tempfile.TemporaryDirectory() as directory:
            photo = Path(directory) / "page.png"
            gradient_photo().save(photo)
            output = Path(directory) / "result.pdf"
            status = main([
                "--input-dir", directory, "--output", str(output),
                "--no-fixed-crop", "--min-ink-fraction", "0.01",
            ])
            self.assertEqual(status, 0)
            self.assertTrue(output.is_file())


if __name__ == "__main__":
    unittest.main()
