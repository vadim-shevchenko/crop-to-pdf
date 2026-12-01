# crop-to-pdf

`crop-to-pdf` is a small Python command-line utility for turning photos of documents into clean output files. For each input image, it can auto-detect and crop to the document content, apply a fixed manual crop (`WxH+X+Y`) from a chosen source corner, or skip cropping entirely. It can optionally rotate the result, then either combine all processed images into a single PDF or save them as numbered JPEG files.

## Usage

### Default mode — combine into a single PDF
`--output` is the PDF file name. Images are sorted by name and each becomes one page.

```bash
python3 crop_to_pdf.py --output result.pdf
# manual crop of 1656x2396 from the source's top-left corner (the final
# right/top corner after rotation), then rotate clockwise:
python3 crop_to_pdf.py --input-dir ./photos --output result.pdf \
    --crop 1656x2396+0+0 --crop-anchor tl --rotate 90 \
    --dpi 300
# manual crop from the source's bottom-left corner (the final top-left
# corner after rotation), then rotate clockwise:
python3 crop_to_pdf.py --input-dir ./photos --output result.pdf \
    --crop 1656x2396+0+0 --crop-anchor bl --rotate 90 \
    --dpi 300
```

### `--no-pdf` mode — save individual numbered JPEG files
With `--no-pdf`, PDF creation is skipped. `--output` becomes the prefix for the
output JPEG files, which are numbered according to the name-sorted order:
`<output>_001.jpg`, `<output>_002.jpg`, ...

Without `--crop`, each image is auto-cropped to its detected content and then
rotated, so it keeps its rotated size. Add `--crop` to crop the source image to
a fixed size before rotation; the manual crop replaces the automatic content
crop. Add `--no-crop` to skip cropping entirely and only rotate. `--max-size`
caps each file in MB (default 1.0) by lowering JPEG quality while keeping
dimensions and DPI unchanged.

```bash
# JPEG output, prefixed 'cropped', max 1 MB per file, no cropping
python3 crop_to_pdf.py --no-pdf --output cropped --no-crop --max-size 1

# Custom size cap (e.g. 500 KB) and a manual crop from the bottom-right corner
python3 crop_to_pdf.py --no-pdf --output cropped --input-dir ./photos \
    --crop 2396x1656+0+0 --crop-anchor br --dpi 300 --max-size 0.5
```

### Options

| Argument | Default | Description |
|----------|---------|-------------|
| `-o, --output` | (required) | PDF file name, or JPEG prefix with `--no-pdf` |
| `--no-pdf` | off | Save numbered JPEGs instead of a PDF |
| `--no-crop` | off | Skip all cropping (automatic and `--crop`); rotation still applies |
| `-i, --input-dir` | `.` | Directory with source images |
| `-g, --glob` | `*` | Glob pattern for source file names (e.g. `'scan-*.jpg'`); matched against names in `--input-dir`, not subdirectories |
| `--margin` | 0 | Extra margin (px) around detected content; used only without `--crop` |
| `--threshold` | 155 | Grayscale darkness threshold for content detection (0-255); used only without `--crop` |
| `--min-ink-fraction` | 0.01 | Minimum fraction of dark pixels required in a row/column to count as content; used only without `--crop` |
| `--rotate` | 0 | Clockwise rotation in degrees: 0, 90, 180 or 270; applied after cropping (automatic or `--crop`) |
| `--crop` | none | Crop the source image to `WxH+X+Y` before rotation; replaces automatic content cropping |
| `--crop-anchor` | `tl` | Corner of the source the `--crop` X/Y offsets are measured from: `tl`, `tr`, `bl`, `br` |
| `--dpi` | 300 | Target resolution (dpi) |
| `--max-size` | 1.0 | Max JPEG file size in MB (`--no-pdf` only) |

When `--crop` is supplied, the cropped source is exactly the requested pixel
size before rotation, padding with white where needed. `--margin`,
`--threshold`, and `--min-ink-fraction` only affect the automatic crop and are
ignored when `--crop` is supplied. `--no-crop` disables both the automatic and
manual crops; it takes precedence over `--crop`, and all crop-related options
are ignored when it is set.

### Cropping and rotation
Without `--crop`, each source image is first cropped to its detected document
content, then rotated. With `--crop`, the manual crop is applied to the source
image instead and the automatic content crop is skipped, so the crop
coordinates refer to the original photo; the cropped result is then rotated.
With `--no-crop`, the source image is passed through unchanged (apart from
rotation), so the output keeps the full source dimensions.

`--rotate` turns the cropped image clockwise by 0, 90, 180 or 270 degrees using
an exact transpose (no resampling). The default is `0`.

`--crop WxH+X+Y` crops the source image to exactly `WxH` before rotation. X and
Y are non-negative shifts measured inward from `--crop-anchor`:

| Anchor | Crop box position on the source |
|--------|-------------------------------|
| `tl` | left = X, top = Y |
| `tr` | right = width − X, top = Y |
| `bl` | left = X, bottom = height − Y |
| `br` | right = width − X, bottom = height − Y |

For example, `--crop 1656x2396+20+10 --crop-anchor tl --rotate 90` takes a
1656×2396 box 20 px in from the left edge and 10 px down from the top edge of
the portrait source, then rotates it clockwise into a 2396×1656 page. If the
crop box would extend past an image edge, white padding is added
so the cropped source is always exactly `WxH`; rotation may swap these
dimensions. `--crop-anchor` has no effect unless `--crop` is supplied.

Anchor names always refer to the **source image**, not the rotated page. To
target a corner of the final page, choose the source anchor that rotation moves
there. For a 90° clockwise rotation:

| Final page corner | Required source anchor |
|-------------------|------------------------|
| `tl` | `bl` |
| `tr` | `tl` |
| `bl` | `br` |
| `br` | `tr` |

The mapping changes with `--rotate`; without rotation, the anchor names refer
to the same corner in both the source and the output.

### Content detection
This automatic crop applies only when both `--crop` and `--no-crop` are
omitted. A row or column
counts as content only when at least `--min-ink-fraction` of its pixels are
darker than `--threshold`. This ignores isolated dark pixels
(JPEG noise, shadows, speckles) that would otherwise stretch the box to the
image edges. If the page edge is visible as a sustained brightness step, the
box expands to include the page's blank margins. For a photo where the page is
shaded but the surround is bright, lower `--threshold` (e.g. 130-155) and/or
raise `--min-ink-fraction` (e.g. 0.02) until the reported crop looks right.

### Selecting input files
`--glob` filters image files in `--input-dir` by their file name. Only files with
a supported image extension are processed, regardless of the pattern.

```bash
python3 crop_to_pdf.py --input-dir ./photos --glob 'scan-*.jpg' --output result.pdf
```

Requirements: `pip install pillow numpy`
