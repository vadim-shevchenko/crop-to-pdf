# Usage

## Default mode — combine into a single landscape PDF
`--output` is the PDF file name. Images are sorted by name and each becomes one page.

```bash
python3 crop_to_pdf.py --output result.pdf
# robust crop of a photographed page, rotate clockwise, then crop 2396x1656
# from the right/top corner (the original auto-crop pipeline):
python3 crop_to_pdf.py --input-dir ./photos --output result.pdf \
    --rotate 90 --fixed-crop --dpi 300 --margin 25 --threshold 155
# rotate clockwise, then crop 2396x1656 from the top-left corner:
python3 crop_to_pdf.py --input-dir ./photos --output result.pdf \
    --rotate 90 --crop 2396x1656+0+0 --crop-anchor tl \
    --dpi 300 --margin 25 --threshold 155
```

## `--no-pdf` mode — save individual numbered JPEG files
With `--no-pdf`, PDF creation is skipped. `--output` becomes the prefix for the
output JPEG files, which are numbered according to the name-sorted order:
`<output>_001.jpg`, `<output>_002.jpg`, ...

By default each image is kept at its rotated size. Add `--crop` or `--fixed-crop`
to produce a fixed size instead. `--max-size` caps each file in MB (default 1.0)
by lowering JPEG quality while keeping dimensions and DPI unchanged.

```bash
# JPEG output, prefixed 'cropped', max 1 MB per file, no cropping
python3 crop_to_pdf.py --no-pdf --output cropped --max-size 1

# Custom size cap (e.g. 500 KB) and input directory
python3 crop_to_pdf.py --no-pdf --output cropped --input-dir ./photos \
    --crop 2396x1656+0+0 --crop-anchor br --dpi 300 --max-size 0.5
```

## Options

| Argument | Default | Description |
|----------|---------|-------------|
| `-o, --output` | (required) | PDF file name, or JPEG prefix with `--no-pdf` |
| `--no-pdf` | off | Save numbered JPEGs instead of a PDF |
| `-i, --input-dir` | `.` | Directory with source images |
| `-g, --glob` | `*` | Glob pattern for source file names (e.g. `'scan-*.jpg'`); matched against names in `--input-dir`, not subdirectories |
| `--margin` | 20 | Extra margin (px) around detected content |
| `--threshold` | 155 | Grayscale darkness threshold for content (0-255) |
| `--min-ink-fraction` | 0.01 | Minimum fraction of dark pixels required in a row/column to count as content |
| `--rotate` | 0 | Clockwise rotation in degrees: 0, 90, 180 or 270; applied after content cropping and before any fixed crop |
| `--crop` | none | Crop geometry `WxH+X+Y` applied after rotation; omit to keep the rotated size |
| `--crop-anchor` | `tl` | Corner the `--crop` X/Y offsets are measured from: `tl`, `tr`, `bl`, `br` |
| `--fixed-crop` | off | Crop to `--crop-width` x `--crop-height` from the right/top corner after rotation (replaces `--no-fixed-crop` from the original auto-crop script) |
| `--no-fixed-crop` | off | Explicitly disable the right/top corner crop; accepted for compatibility (the crop is off by default) |
| `--crop-width` | 2396 | Width used by `--fixed-crop`; specifying it enables `--fixed-crop` |
| `--crop-height` | 1656 | Height used by `--fixed-crop`; specifying it enables `--fixed-crop` |
| `--dpi` | 300 | Target resolution (dpi) |
| `--max-size` | 1.0 | Max JPEG file size in MB (`--no-pdf` only) |

`--crop` and `--fixed-crop` cannot be combined; both produce exactly the
requested pixel size, padding with white where needed.

## Rotation and cropping
`--rotate` turns each content-cropped image clockwise by 0, 90, 180 or 270
degrees using an exact transpose (no resampling). The default is `0`.

`--crop WxH+X+Y` crops the rotated image to exactly `WxH`. X and Y are
non-negative shifts measured inward from `--crop-anchor`:

| Anchor | Crop box position |
|--------|-------------------|
| `tl` | left = X, top = Y |
| `tr` | right = width − X, top = Y |
| `bl` | left = X, bottom = height − Y |
| `br` | right = width − X, bottom = height − Y |

For example, `--crop 2396x1656+10+20 --crop-anchor tr` takes a 2396×1656 box
10 px in from the right edge and 20 px down from the top edge. If the box would
extend past an image edge, white padding is added so the result is always
exactly `WxH`. `--crop-anchor` has no effect unless `--crop` is supplied.

`--fixed-crop` is the shorthand for the original auto-crop behaviour: it takes
a `--crop-width` x `--crop-height` box from the right/top corner, equivalent to
`--crop WxH+0+0 --crop-anchor tr`.

## Content detection
A row or column counts as content only when at least `--min-ink-fraction` of
its pixels are darker than `--threshold`. This ignores isolated dark pixels
(JPEG noise, shadows, speckles) that would otherwise stretch the box to the
image edges. If the page edge is visible as a sustained brightness step, the
box expands to include the page's blank margins. For a photo where the page is
shaded but the surround is bright, lower `--threshold` (e.g. 130-155) and/or
raise `--min-ink-fraction` (e.g. 0.02) until the reported crop looks right.

## Selecting input files
`--glob` filters image files in `--input-dir` by their file name. Only files with
a supported image extension are processed, regardless of the pattern.

```bash
python3 crop_to_pdf.py --input-dir ./photos --glob 'scan-*.jpg' --output result.pdf
```

Requirements: `pip install pillow numpy`
