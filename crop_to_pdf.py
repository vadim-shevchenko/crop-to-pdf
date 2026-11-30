#!/usr/bin/env python3
"""
crop_to_pdf.py

Crop photos of documents to their document content, rotate them 90 degrees
clockwise, then crop each rotated image to a fixed size taken from its
right/top corner, and either combine the results into a single landscape PDF
or save them as individual numbered JPEG files.

Pipeline per image:
  1. Auto-detect the document content bounding box (non-background pixels)
     and crop to it (with a configurable margin).
  2. Rotate 90 degrees clockwise (exact transpose, no resampling).
  3. Crop the rotated image to --crop-width x --crop-height taken from the
     right/top corner of the rotated image (default 2396x1656). Skip this step
     with --no-fixed-crop. If a rotated image is smaller than the requested
     size it is padded with white so the output is always exactly the
     requested size.
  4. Tag the result with --dpi (default 300).

By default the images are combined into one PDF whose page size is
pixels / dpi inches. With --no-pdf, each image is saved as a separate JPEG
named <output>_NNN.jpg where NNN is the position in the name-sorted order.
In JPEG mode, --max-size limits each output file (default 1 MB) by lowering
the JPEG quality while keeping the pixel dimensions and DPI unchanged.

Usage:
    python crop_to_pdf.py --output result.pdf
    python crop_to_pdf.py --no-pdf --output cropped --input-dir ./photos \
        --crop-width 2396 --crop-height 1656 --dpi 300 --max-size 1

Requirements:
    pip install pillow numpy
"""

import argparse
import io
import sys
from pathlib import Path

import numpy as np
from PIL import Image

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"}

FILL_COLOR = (255, 255, 255)  # white padding colour
DEFAULT_QUALITY = 95
MIN_QUALITY = 1


def find_content_box(image, threshold=200):
    """
    Return (top, left, bottom, right) of the document content inside *image*.

    Content is anything darker than *threshold* on the grayscale channel,
    i.e. the document against a lighter background. Returns None when no
    content is found.
    """
    gray = np.array(image.convert("L"))
    mask = gray < threshold
    if not mask.any():
        return None

    rows = np.any(mask, axis=1)
    cols = np.any(mask, axis=0)

    top = int(np.argmax(rows))
    bottom = int(len(rows) - np.argmax(rows[::-1]))
    left = int(np.argmax(cols))
    right = int(len(cols) - np.argmax(cols[::-1]))
    return top, left, bottom, right


def crop_to_content(image, margin=20, threshold=200):
    """Crop *image* to its document content with *margin* pixels around it."""
    box = find_content_box(image, threshold)
    if box is None:
        return image

    top, left, bottom, right = box
    width, height = image.size

    top = max(0, top - margin)
    left = max(0, left - margin)
    bottom = min(height, bottom + margin)
    right = min(width, right + margin)

    return image.crop((left, top, right, bottom))


def rotate_clockwise_90(image):
    """Rotate *image* 90 degrees clockwise (exact transpose, no resampling)."""
    # ROTATE_270 counter-clockwise == 90 degrees clockwise
    return image.transpose(Image.Transpose.ROTATE_270)


def crop_fixed_from_right_top(image, crop_width, crop_height, fill=FILL_COLOR):
    """
    Return *image* cropped to exactly (crop_width, crop_height) taken from its
    right/top corner. If *image* is smaller than the requested size it is
    padded with *fill* (anchored to the right/top) so the result always has the
    requested dimensions.
    """
    rw, rh = image.size

    pad_left = max(0, crop_width - rw)
    pad_bottom = max(0, crop_height - rh)
    if pad_left or pad_bottom:
        padded = Image.new("RGB", (max(rw, crop_width), max(rh, crop_height)), fill)
        padded.paste(image, (pad_left, 0))
        image = padded
        rw, rh = image.size

    left = rw - crop_width
    top = 0
    return image.crop((left, top, left + crop_width, top + crop_height))


def collect_images(input_dir):
    """Return all supported image files in *input_dir*, sorted by file name."""
    images = [
        p for p in input_dir.iterdir()
        if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS
    ]
    return sorted(images, key=lambda p: p.name)


def process_image(path, margin, threshold, crop_width, crop_height,
                  crop_fixed=True):
    """Open, content-crop, rotate 90 CW, then fixed-crop from right/top."""
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.load()
        im = crop_to_content(im, margin=margin, threshold=threshold)
        im = rotate_clockwise_90(im)
        if crop_fixed:
            im = crop_fixed_from_right_top(im, crop_width, crop_height)
        return im


def jpeg_encoded_size(im, quality, dpi):
    """Return the encoded JPEG size in bytes for *im* at *quality* without writing to disk."""
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=quality, dpi=(dpi, dpi))
    return len(buf.getvalue())


def save_jpeg_bounded(im, path, dpi, max_size_bytes):
    """
    Save *im* as JPEG to *path* using the highest quality that keeps the file
    at or below *max_size_bytes*. Pixel dimensions and DPI are preserved.
    Returns the quality used.
    """
    lo, hi = MIN_QUALITY, DEFAULT_QUALITY
    best = MIN_QUALITY
    while lo <= hi:
        mid = (lo + hi) // 2
        size = jpeg_encoded_size(im, mid, dpi)
        if size <= max_size_bytes:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    im.save(path, format="JPEG", quality=best, dpi=(dpi, dpi))
    return best


def save_pdf(processed, dpi, output):
    """Save all processed images as one landscape PDF."""
    processed[0].save(
        output,
        save_all=True,
        append_images=processed[1:],
        format="PDF",
        resolution=float(dpi),
    )


def save_jpegs(processed, dpi, prefix, out_dir, max_size_bytes):
    """
    Save each processed image as a numbered JPEG: <prefix>_NNN.jpg.
    Returns a list of (path, quality, size_bytes) tuples.
    """
    saved = []
    for idx, im in enumerate(processed, start=1):
        out_name = f"{prefix}_{idx:03d}.jpg"
        out_path = out_dir / out_name
        quality = save_jpeg_bounded(im, out_path, dpi, max_size_bytes)
        actual_size = out_path.stat().st_size
        saved.append((out_path, quality, actual_size))
    return saved


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Crop images to document content and combine into a landscape PDF or numbered JPEGs."
    )
    parser.add_argument(
        "-i", "--input-dir",
        default=".",
        help="Directory containing the source images (default: current directory)",
    )
    parser.add_argument(
        "-o", "--output",
        required=True,
        help="Output PDF file name, or (with --no-pdf) prefix for output JPEG files",
    )
    parser.add_argument(
        "--no-pdf",
        action="store_true",
        help="Skip PDF creation; save individual numbered JPEG files instead",
    )
    parser.add_argument(
        "--no-fixed-crop",
        action="store_true",
        help="Skip the fixed right/top corner crop after rotation (step 3); "
             "images keep their rotated size. --crop-width/--crop-height are "
             "ignored when this is set.",
    )
    parser.add_argument(
        "--margin",
        type=int,
        default=20,
        help="Extra margin (pixels) kept around the detected content (default: 20)",
    )
    parser.add_argument(
        "--threshold",
        type=int,
        default=200,
        help="Grayscale darkness threshold for content detection, 0-255 (default: 200)",
    )
    parser.add_argument(
        "--crop-width",
        type=int,
        default=2396,
        help="Final cropped image width in pixels (default: 2396). Only "
             "applies when the fixed corner crop is enabled.",
    )
    parser.add_argument(
        "--crop-height",
        type=int,
        default=1656,
        help="Final cropped image height in pixels (default: 1656). Only "
             "applies when the fixed corner crop is enabled.",
    )
    parser.add_argument(
        "--dpi",
        type=int,
        default=300,
        help="Target resolution in dpi (default: 300)",
    )
    parser.add_argument(
        "--max-size",
        type=float,
        default=1.0,
        help="Maximum output JPEG file size in MB (default: 1.0). Only applies with --no-pdf.",
    )
    args = parser.parse_args(argv)

    input_dir = Path(args.input_dir)
    if not input_dir.is_dir():
        print(f"Error: input directory '{input_dir}' does not exist", file=sys.stderr)
        return 1

    image_paths = collect_images(input_dir)
    if not image_paths:
        print(f"Error: no images found in '{input_dir}'", file=sys.stderr)
        return 1

    print(f"Found {len(image_paths)} image(s) in '{input_dir}'")

    processed = []
    for path in image_paths:
        try:
            im = process_image(path, args.margin, args.threshold,
                               args.crop_width, args.crop_height,
                               crop_fixed=not args.no_fixed_crop)
            processed.append(im)
            print(f"  {path.name}: {im.size[0]}x{im.size[1]} @ {args.dpi} dpi")
        except Exception as exc:  # keep going with the remaining images
            print(f"  warning: skipping {path.name}: {exc}", file=sys.stderr)

    if not processed:
        print("Error: no images could be processed", file=sys.stderr)
        return 1

    max_size_bytes = int(args.max_size * 1024 * 1024)

    if args.no_pdf:
        prefix = args.output
        saved = save_jpegs(processed, args.dpi, prefix, input_dir, max_size_bytes)
        print(f"Saved {len(saved)} JPEG file(s) with prefix '{prefix}' in '{input_dir}' "
              f"(max {args.max_size} MB each)")
        for p, quality, size in saved:
            print(f"  {p.name}  quality={quality}  {size} bytes")
    else:
        output = Path(args.output)
        save_pdf(processed, args.dpi, output)
        print(f"Saved {len(processed)} page(s) to '{output}'")
    return 0


if __name__ == "__main__":
    sys.exit(main())
