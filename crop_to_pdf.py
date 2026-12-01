#!/usr/bin/env python3
"""
crop_to_pdf.py

Crop photos of documents to their document content, optionally rotate them
clockwise, optionally crop from a chosen corner, and either combine the
results into a single landscape PDF or save them as numbered JPEG files.

Pipeline per image:
  1. Auto-detect the document content bounding box (non-background pixels)
     and crop to it (with a configurable margin).
  2. Rotate clockwise by --rotate (0/90/180/270, default 0; exact transpose,
     no resampling).
  3. If --crop WxH+X+Y is given, crop the rotated image to exactly WxH. X and Y
     shift inward from --crop-anchor (tl/tr/bl/br, default tl). If the box
     extends past an image edge, white padding is added so the output always
     has the requested size. No crop is applied when --crop is omitted.
  4. Tag the result with --dpi (default 300).

By default the images are combined into one PDF whose page size is
pixels / dpi inches. With --no-pdf, each image is saved as a separate JPEG
named <output>_NNN.jpg where NNN is the position in the name-sorted order.
In JPEG mode, --max-size limits each output file (default 1 MB) by lowering
the JPEG quality while keeping the pixel dimensions and DPI unchanged.

Usage:
    python crop_to_pdf.py --output result.pdf
    python crop_to_pdf.py --input-dir ./photos --output result.pdf \
        --crop 2396x1656+0+0 --crop-anchor tr --rotate 90 --dpi 300
    python crop_to_pdf.py --no-pdf --output cropped --input-dir ./photos \
        --crop 2396x1656+0+0 --dpi 300 --max-size 1

Requirements:
    pip install pillow numpy
"""

import argparse
import fnmatch
import io
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"}

FILL_COLOR = (255, 255, 255)  # white padding colour
DEFAULT_QUALITY = 95
MIN_QUALITY = 1

CROP_PATTERN = re.compile(r"^(\d+)x(\d+)\+(\d+)\+(\d+)$")


@dataclass(frozen=True)
class CropSpec:
    """Requested crop geometry: width, height, and offsets from the anchor."""

    width: int
    height: int
    x: int
    y: int


def parse_crop(value):
    """Parse a WxH+X+Y crop geometry into a *CropSpec* for argparse."""
    match = CROP_PATTERN.fullmatch(value)
    if not match:
        raise argparse.ArgumentTypeError(
            f"invalid crop '{value}': expected WxH+X+Y with non-negative integers"
        )
    width, height, x, y = (int(part) for part in match.groups())
    if width <= 0 or height <= 0:
        raise argparse.ArgumentTypeError("crop width and height must be positive")
    return CropSpec(width, height, x, y)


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


ROTATIONS = {
    0: None,
    90: Image.Transpose.ROTATE_270,
    180: Image.Transpose.ROTATE_180,
    270: Image.Transpose.ROTATE_90,
}


def rotate_clockwise(image, degrees):
    """Rotate *image* clockwise by 0/90/180/270 degrees without resampling."""
    try:
        transpose = ROTATIONS[degrees]
    except KeyError as exc:
        raise ValueError(f"unsupported rotation: {degrees}") from exc
    return image if transpose is None else image.transpose(transpose)


def crop_origin(image_size, crop, anchor):
    """Return the crop box's top-left corner for *anchor* on *image_size*."""
    width, height = image_size
    left = width - crop.x - crop.width if anchor in ("tr", "br") else crop.x
    top = height - crop.y - crop.height if anchor in ("bl", "br") else crop.y
    return left, top


def crop_from_anchor(image, crop, anchor, fill=FILL_COLOR):
    """
    Crop exactly crop.width x crop.height from *image*, measuring X/Y inward
    from *anchor* (tl/tr/bl/br). White padding is added where the box extends
    past an image edge.
    """
    if anchor not in ("tl", "tr", "bl", "br"):
        raise ValueError(f"unknown crop anchor: {anchor}")

    left, top = crop_origin(image.size, crop, anchor)
    pad_left = max(0, -left)
    pad_top = max(0, -top)
    pad_right = max(0, left + crop.width - image.width)
    pad_bottom = max(0, top + crop.height - image.height)

    if pad_left or pad_top or pad_right or pad_bottom:
        canvas = Image.new(
            "RGB",
            (image.width + pad_left + pad_right, image.height + pad_top + pad_bottom),
            fill,
        )
        canvas.paste(image, (pad_left, pad_top))
        image = canvas
        left, top = crop_origin(image.size, crop, anchor)

    return image.crop((left, top, left + crop.width, top + crop.height))


def collect_images(input_dir, pattern="*"):
    """Return supported image files in *input_dir* whose name matches *pattern*, sorted."""
    images = [
        p for p in input_dir.iterdir()
        if p.is_file()
        and p.suffix.lower() in IMAGE_EXTENSIONS
        and fnmatch.fnmatchcase(p.name, pattern)
    ]
    return sorted(images, key=lambda p: p.name)


def process_image(path, margin, threshold, crop=None, crop_anchor="tl", rotate=0):
    """Open, content-crop, rotate clockwise, then optionally crop from *crop_anchor*."""
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.load()
        im = crop_to_content(im, margin=margin, threshold=threshold)
        im = rotate_clockwise(im, rotate)
        if crop is not None:
            im = crop_from_anchor(im, crop, crop_anchor)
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
        "-g", "--glob",
        default="*",
        help="Glob pattern for source file names in --input-dir (default: '*')",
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
        "--rotate",
        type=int,
        choices=(0, 90, 180, 270),
        default=0,
        help="Clockwise rotation in degrees after content cropping (default: 0)",
    )
    parser.add_argument(
        "--crop",
        type=parse_crop,
        metavar="WxH+X+Y",
        default=None,
        help="Crop to WxH after rotation, with X/Y shifted inward from --crop-anchor. "
             "No crop is applied when omitted.",
    )
    parser.add_argument(
        "--crop-anchor",
        choices=("tl", "tr", "bl", "br"),
        default="tl",
        help="Corner the --crop offsets are measured from: tl, tr, bl, br (default: tl)",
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

    image_paths = collect_images(input_dir, args.glob)
    if not image_paths:
        print(f"Error: no images found in '{input_dir}'", file=sys.stderr)
        return 1

    print(f"Found {len(image_paths)} image(s) in '{input_dir}'")

    processed = []
    for path in image_paths:
        try:
            im = process_image(path, args.margin, args.threshold,
                               crop=args.crop, crop_anchor=args.crop_anchor,
                               rotate=args.rotate)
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
