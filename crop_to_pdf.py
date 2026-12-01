#!/usr/bin/env python3
"""
crop_to_pdf.py

Crop photos of documents to their document content, rotate them clockwise,
then optionally crop to a fixed size from a chosen corner, and either combine
the results into a single landscape PDF or save them as numbered JPEG files.

Pipeline per image:
  1. Auto-detect the document bounding box using dark-pixel density (which
     ignores speckles/shadows) and, when visible, the page edge; crop to it
     with a configurable margin.
  2. Rotate clockwise by --rotate (0/90/180/270, default 0; exact transpose,
     no resampling).
  3. If --crop WxH+X+Y is given, crop the rotated image to exactly WxH. X and Y
     shift inward from --crop-anchor (tl/tr/bl/br, default tl). Alternatively,
     --fixed-crop applies the original right/top corner crop of
     --crop-width x --crop-height (default 2396x1656). White padding is added
     where a crop box extends past an image edge.
  4. Tag the result with --dpi (default 300).

By default the images are combined into one PDF whose page size is
pixels / dpi inches. With --no-pdf, each image is saved as a separate JPEG
named <output>_NNN.jpg where NNN is the position in the name-sorted order.
In JPEG mode, --max-size limits each output file (default 1 MB) by lowering
the JPEG quality while keeping the pixel dimensions and DPI unchanged.

Usage:
    python crop_to_pdf.py --output result.pdf
    python crop_to_pdf.py --input-dir ./photos --output result.pdf \
        --rotate 90 --fixed-crop --dpi 300 --margin 25 --threshold 155
    python crop_to_pdf.py --input-dir ./photos --output result.pdf \
        --crop 2396x1656+10+20 --crop-anchor tr --rotate 90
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

DEFAULT_THRESHOLD = 155
DEFAULT_MIN_INK_FRACTION = 0.01
EDGE_STRIP = 30           # pixels on each side of a candidate page edge
EDGE_GAP = 3              # ignore pixels immediately around the edge itself
EDGE_SMOOTH = 5           # box filter width for the brightness profile
EDGE_MIN_CONTRAST = 10    # minimum paper-to-background brightness step

DEFAULT_CROP_WIDTH = 2396
DEFAULT_CROP_HEIGHT = 1656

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


def _ink_box(gray, threshold, min_ink_fraction):
    """Bounding box of rows/columns with a meaningful amount of dark ink."""
    mask = gray < threshold
    row_hits = mask.sum(axis=1)
    col_hits = mask.sum(axis=0)

    # A single dark pixel (JPEG noise, a shadow, a speckle) must not set a box edge.
    min_row_hits = max(1, int(np.ceil(gray.shape[1] * min_ink_fraction)))
    min_col_hits = max(1, int(np.ceil(gray.shape[0] * min_ink_fraction)))
    rows = np.flatnonzero(row_hits >= min_row_hits)
    cols = np.flatnonzero(col_hits >= min_col_hits)
    if not len(rows) or not len(cols):
        return None
    return int(rows[0]), int(cols[0]), int(rows[-1]) + 1, int(cols[-1]) + 1


def _edge_strength(before, after, profile, position, outward, threshold):
    """Strength of a paper-to-background step between two narrow strips."""
    if before.size == 0 or after.size == 0:
        return None

    # The paper side must be darker than the background side, but not ink.
    # Comparing the 75th percentile keeps a few text pixels from hiding paper.
    before_level = float(np.percentile(before, 75))
    after_level = float(np.percentile(after, 75))
    inside, outside = ((before_level, after_level) if outward > 0
                       else (after_level, before_level))
    if inside < threshold or outside < inside + EDGE_MIN_CONTRAST:
        return None

    gradient = (profile[position + 1] - profile[position] if outward > 0
                else profile[position] - profile[position + 1])
    return float(gradient)


def _page_edge(gray, box, threshold, axis, outward):
    """Find the strongest sustained page edge beyond one side of *box*."""
    top, left, bottom, right = box
    band = gray[top:bottom, :] if axis == 1 else gray[:, left:right]
    if band.size == 0:
        return 0.0, None
    length = band.shape[1] if axis == 1 else band.shape[0]
    mean_axis = 0 if axis == 1 else 1
    profile = np.convolve(band.mean(axis=mean_axis),
                          np.ones(EDGE_SMOOTH) / EDGE_SMOOTH, mode="same")
    if outward > 0:
        start, stop = (right if axis == 1 else bottom), length - 1
    else:
        start, stop = (left - 1 if axis == 1 else top - 1), -1

    best_strength, best_position = 0.0, None
    for position in range(start, stop, outward):
        low = max(0, position - EDGE_GAP - EDGE_STRIP)
        high = max(1, position - EDGE_GAP)
        if axis == 1:
            before = band[:, low:high]
            after = band[:, min(length, position + EDGE_GAP):
                         min(length, position + EDGE_GAP + EDGE_STRIP)]
        else:
            before = band[low:high, :]
            after = band[min(length, position + EDGE_GAP):
                         min(length, position + EDGE_GAP + EDGE_STRIP), :]
        strength = _edge_strength(before, after, profile, position,
                                  outward, threshold)
        if strength is not None and strength > best_strength:
            best_strength, best_position = strength, position
    return best_strength, best_position


def find_content_box(image, threshold=DEFAULT_THRESHOLD,
                     min_ink_fraction=DEFAULT_MIN_INK_FRACTION):
    """
    Return (top, left, bottom, right) of the document content inside *image*.

    A row or column counts as content only when at least *min_ink_fraction* of
    its pixels are darker than *threshold*. This ignores isolated dark pixels
    in a bright surround. When the page edge is visible as a sustained
    brightness step, the ink box is expanded to include the page's blank
    margins. Returns None when no content is found.
    """
    gray = np.array(image.convert("L"))
    box = _ink_box(gray, threshold, min_ink_fraction)
    if box is None:
        return None

    top, left, bottom, right = box
    strength, position = _page_edge(gray, box, threshold, axis=1, outward=1)
    if strength > 0:
        right = position
    strength, position = _page_edge(gray, box, threshold, axis=0, outward=1)
    if strength > 0:
        bottom = position
    strength, position = _page_edge(gray, box, threshold, axis=1, outward=-1)
    if strength > 0:
        left = position + 1
    strength, position = _page_edge(gray, box, threshold, axis=0, outward=-1)
    if strength > 0:
        top = position + 1
    return top, left, bottom, right


def crop_to_content(image, margin=20, threshold=DEFAULT_THRESHOLD,
                    min_ink_fraction=DEFAULT_MIN_INK_FRACTION):
    """Crop *image* to its document content with *margin* pixels around it."""
    box = find_content_box(image, threshold, min_ink_fraction)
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


def rotate_clockwise_90(image):
    """Rotate *image* 90 degrees clockwise (exact transpose, no resampling)."""
    return rotate_clockwise(image, 90)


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


def crop_fixed_from_right_top(image, crop_width=DEFAULT_CROP_WIDTH,
                              crop_height=DEFAULT_CROP_HEIGHT, fill=FILL_COLOR):
    """Crop to exactly crop_width x crop_height from the right/top corner."""
    return crop_from_anchor(
        image, CropSpec(crop_width, crop_height, 0, 0), "tr", fill=fill,
    )


def collect_images(input_dir, pattern="*"):
    """Return supported image files in *input_dir* whose name matches *pattern*, sorted."""
    images = [
        p for p in input_dir.iterdir()
        if p.is_file()
        and p.suffix.lower() in IMAGE_EXTENSIONS
        and fnmatch.fnmatchcase(p.name, pattern)
    ]
    return sorted(images, key=lambda p: p.name)


def process_image(path, margin, threshold, crop=None, crop_anchor="tl", rotate=None, *,
                  min_ink_fraction=DEFAULT_MIN_INK_FRACTION,
                  crop_width=None, crop_height=None, crop_fixed=None):
    """
    Open, content-crop, rotate clockwise, then crop from an anchor if requested.

    *crop* uses the main branch's WxH+X+Y geometry. *crop_fixed*, optionally
    sized with *crop_width*/*crop_height*, is the original right/top corner
    crop; it is applied before *crop* when both are supplied. Calls using those
    legacy arguments rotate 90 degrees unless *rotate* is given explicitly.
    """
    if rotate is None:
        rotate = 90 if (crop_fixed is not None
                        or crop_width is not None
                        or crop_height is not None) else 0
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.load()
        im = crop_to_content(im, margin=margin, threshold=threshold,
                             min_ink_fraction=min_ink_fraction)
        im = rotate_clockwise(im, rotate)
        if crop_width is not None or crop_height is not None:
            if crop_fixed is None:
                crop_fixed = True
        if crop_fixed:
            im = crop_fixed_from_right_top(
                im,
                crop_width if crop_width is not None else DEFAULT_CROP_WIDTH,
                crop_height if crop_height is not None else DEFAULT_CROP_HEIGHT,
            )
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
        default=DEFAULT_THRESHOLD,
        help="Grayscale darkness threshold for content detection, 0-255 "
             f"(default: {DEFAULT_THRESHOLD})",
    )
    parser.add_argument(
        "--min-ink-fraction",
        type=float,
        default=DEFAULT_MIN_INK_FRACTION,
        help="Minimum fraction of dark pixels required for a row/column to "
             f"count as content (default: {DEFAULT_MIN_INK_FRACTION})",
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
    fixed_group = parser.add_mutually_exclusive_group()
    fixed_group.add_argument(
        "--fixed-crop",
        dest="fixed_crop",
        action="store_true",
        default=None,
        help="Crop to --crop-width x --crop-height from the right/top corner after rotation",
    )
    fixed_group.add_argument(
        "--no-fixed-crop",
        dest="fixed_crop",
        action="store_false",
        help="Skip the right/top corner crop (accepted for compatibility; it is off by default)",
    )
    parser.add_argument(
        "--crop-width",
        type=int,
        default=None,
        metavar="PIXELS",
        help=f"Width for --fixed-crop (default: {DEFAULT_CROP_WIDTH}); enables it when set",
    )
    parser.add_argument(
        "--crop-height",
        type=int,
        default=None,
        metavar="PIXELS",
        help=f"Height for --fixed-crop (default: {DEFAULT_CROP_HEIGHT}); enables it when set",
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

    fixed_crop = args.fixed_crop
    if args.crop_width is not None or args.crop_height is not None:
        if fixed_crop is None:
            fixed_crop = True
    if fixed_crop is None:
        fixed_crop = False
    if fixed_crop and args.crop is not None:
        parser.error("--crop cannot be combined with --fixed-crop/--crop-width/--crop-height")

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
            im = process_image(
                path, args.margin, args.threshold,
                crop=args.crop, crop_anchor=args.crop_anchor, rotate=args.rotate,
                min_ink_fraction=args.min_ink_fraction,
                crop_width=args.crop_width, crop_height=args.crop_height,
                crop_fixed=fixed_crop,
            )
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
