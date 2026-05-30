"""Make a digital PDF look like it was scanned from paper.

The "scanned look" is achieved by, per page:
    1. Rasterizing the page at a realistic scan DPI (default 200)
    2. Converting to grayscale (most office scanners produce B/W or 8-bit gray)
    3. Boosting contrast slightly (scans tend to be higher-contrast than originals)
    4. Sharpening slightly (scanner ICC profiles usually sharpen)
    5. Applying a small random rotation (real paper is never perfectly aligned)
    6. Re-encoding as JPEG inside the PDF (real scans are JPEG/JBIG2)

This is purely cosmetic — the original digital packet still exists alongside
it.  The scanned-look version is bigger (~3-5× larger because rasterized) and
is no longer text-searchable, which is realistic for paper scans.

Use cases
─────────
* You print, sign, scan, and re-upload some dispatch packets (e.g. for cases
  where customs/transport demands paper signatures), and you want every
  packet to look visually consistent regardless of source.
* You want the packet to look like a physical document instead of a
  computer-generated PDF.

Honesty note
────────────
"Scanned-look" PDFs do NOT contain a real ink signature, do NOT prove paper
existed, and do NOT alter the legal validity of the underlying invoice/COA/DC
- they are the same legitimate documents, rendered to look scanned.  Do not
use this feature to misrepresent the provenance of a document.

Performance
───────────
A 7-page dispatch packet at 200 DPI takes ~3-4 seconds on a modest server
and produces a ~2-4 MB file (vs ~200 KB for the vector original).  Raise DPI
to 300 for higher quality (≈2× slower, ≈2× file size).
"""

from __future__ import annotations

import io
import random
from pathlib import Path

import fitz
from PIL import Image, ImageEnhance

from .logging_config import get_logger

log = get_logger(__name__)

# Defaults tuned to look like a typical office Konica/Canon scanner at 200 DPI.
DEFAULT_DPI               = 200
DEFAULT_GRAYSCALE         = True
DEFAULT_MAX_ROTATION_DEG  = 0.6
DEFAULT_CONTRAST          = 1.08
DEFAULT_SHARPNESS         = 1.10
DEFAULT_JPEG_QUALITY      = 78


def apply_scan_effect(
    input_pdf: Path,
    output_pdf: Path,
    *,
    dpi: int                  = DEFAULT_DPI,
    grayscale: bool           = DEFAULT_GRAYSCALE,
    max_rotation_deg: float   = DEFAULT_MAX_ROTATION_DEG,
    contrast: float           = DEFAULT_CONTRAST,
    sharpness: float          = DEFAULT_SHARPNESS,
    jpeg_quality: int         = DEFAULT_JPEG_QUALITY,
    seed: int | None          = None,
) -> Path:
    """Re-render a PDF to look like it was scanned from paper.

    Args:
        input_pdf:        Source vector PDF.
        output_pdf:       Destination (will be overwritten).
        dpi:              Rasterization DPI.  150 = fast/low-quality,
                          200 = realistic office scan, 300 = high-end.
        grayscale:        Convert to 8-bit gray (true to most B/W scans).
        max_rotation_deg: Maximum random rotation per page (±deg).
        contrast:         Pillow Contrast factor.  1.0 = no change.
        sharpness:        Pillow Sharpness factor.  1.0 = no change.
        jpeg_quality:     JPEG encoding quality (50-95).  Scans usually
                          land between 70 and 85.
        seed:             RNG seed for reproducible rotation/skew.  Leave
                          ``None`` for genuine per-run randomness.

    Returns:
        ``output_pdf`` so the call can be chained.

    Raises:
        FileNotFoundError: ``input_pdf`` does not exist.
        ValueError:        ``input_pdf`` cannot be opened as a PDF.
    """
    if not Path(input_pdf).is_file():
        raise FileNotFoundError(f"Input PDF not found: {input_pdf}")
    if dpi < 72 or dpi > 600:
        raise ValueError(f"dpi must be between 72 and 600 (got {dpi})")
    if not (0 <= max_rotation_deg <= 5):
        raise ValueError(f"max_rotation_deg must be in [0, 5] (got {max_rotation_deg})")
    if not (50 <= jpeg_quality <= 95):
        raise ValueError(f"jpeg_quality must be in [50, 95] (got {jpeg_quality})")

    rng   = random.Random(seed)
    src   = fitz.open(input_pdf)
    out   = fitz.open()
    zoom  = dpi / 72.0
    mat   = fitz.Matrix(zoom, zoom)

    try:
        for page in src:
            # 1. Rasterize the page
            pix = page.get_pixmap(matrix=mat, alpha=False)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)

            # 2. Grayscale
            if grayscale:
                img = img.convert("L")

            # 3. Contrast
            if contrast != 1.0:
                img = ImageEnhance.Contrast(img).enhance(contrast)

            # 4. Sharpness
            if sharpness != 1.0:
                img = ImageEnhance.Sharpness(img).enhance(sharpness)

            # 5. Random small rotation, white background
            angle = rng.uniform(-max_rotation_deg, max_rotation_deg)
            if abs(angle) > 0.01:
                bg = 255 if grayscale else (255, 255, 255)
                img = img.rotate(
                    angle, resample=Image.BICUBIC, fillcolor=bg, expand=False,
                )

            # 6. JPEG encode + insert as full-page image
            buf = io.BytesIO()
            (img if grayscale else img.convert("RGB")).save(
                buf, format="JPEG", quality=jpeg_quality, optimize=True,
            )
            new_page = out.new_page(
                width=page.rect.width, height=page.rect.height,
            )
            new_page.insert_image(new_page.rect, stream=buf.getvalue())

        out.save(output_pdf, garbage=4, deflate=True)
        log.info(
            "scan-effect: pages=%d dpi=%d gray=%s rot=±%.1f° out=%s",
            src.page_count, dpi, grayscale, max_rotation_deg, output_pdf,
        )
    finally:
        src.close()
        out.close()

    return Path(output_pdf)
