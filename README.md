# Usage

## Default mode — combine into a single landscape PDF
`--output` is the PDF file name. Images are sorted by name and each becomes one page.

```bash
python3 crop_to_pdf.py --output result.pdf
# or for another image set:
python3 crop_to_pdf.py --input-dir ./photos --output result.pdf \
    --crop-width 2396 --crop-height 1656 --dpi 300 --margin 25 --threshold 155
```

## `--no-pdf` mode — save individual numbered JPEG files
With `--no-pdf`, PDF creation is skipped. `--output` becomes the prefix for the
output JPEG files, which are numbered according to the name-sorted order:
`<output>_001.jpg`, `<output>_002.jpg`, ...

Each JPEG is cropped/rotated to `2396×1656` (default) at `--dpi` (default 300),
unless `--no-fixed-crop` is set, which keeps each image at its rotated size.
`--max-size` caps each file in MB (default 1.0) by lowering JPEG quality while
keeping dimensions and DPI unchanged.

```bash
# JPEG output, prefixed 'cropped', max 1 MB per file
python3 crop_to_pdf.py --no-pdf --output cropped --max-size 1

# Custom size cap (e.g. 500 KB) and input directory
python3 crop_to_pdf.py --no-pdf --output cropped --input-dir ./photos \
    --crop-width 2396 --crop-height 1656 --dpi 300 --max-size 0.5
```

## Options

| Argument | Default | Description |
|----------|---------|-------------|
| `-o, --output` | (required) | PDF file name, or JPEG prefix with `--no-pdf` |
| `--no-pdf` | off | Save numbered JPEGs instead of a PDF |
| `--no-fixed-crop` | off | Skip the fixed right/top corner crop (step 3); images keep their rotated size |
| `-i, --input-dir` | `.` | Directory with source images |
| `--margin` | 20 | Extra margin (px) around detected content |
| `--threshold` | 155 | Grayscale darkness threshold for content (0-255) |
| `--min-ink-fraction` | 0.01 | Minimum fraction of dark pixels required in a row/column to count as content |
| `--crop-width` | 2396 | Final cropped width in pixels (ignored with `--no-fixed-crop`) |
| `--crop-height` | 1656 | Final cropped height in pixels (ignored with `--no-fixed-crop`) |
| `--dpi` | 300 | Target resolution (dpi) |
| `--max-size` | 1.0 | Max JPEG file size in MB (`--no-pdf` only) |

## Content detection

A row or column counts as content only when at least `--min-ink-fraction` of
its pixels are darker than `--threshold`. This ignores isolated dark pixels
(JPEG noise, shadows, speckles) that would otherwise stretch the box to the
image edges. If the page edge is visible as a sustained brightness step, the
box expands to include the page's blank margins. For a photo where the page is
shaded but the surround is bright, lower `--threshold` (e.g. 130-155) and/or
raise `--min-ink-fraction` (e.g. 0.02) until the reported crop looks right.

Requirements: `pip install pillow numpy`