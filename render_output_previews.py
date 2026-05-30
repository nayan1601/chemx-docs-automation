"""Render every PDF under --input-dir as a PNG image under --out-dir.

Used for visual regression checks: generate a transaction, then render
each output PDF to PNG, then compare against a known-good reference.
"""

import argparse
from pathlib import Path

import fitz


def render(pdf_path: Path, out_dir: Path, dpi: int) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = fitz.open(pdf_path)
    zoom = dpi / 72
    mat = fitz.Matrix(zoom, zoom)
    for i, page in enumerate(doc, start=1):
        pix = page.get_pixmap(matrix=mat, alpha=False)
        pix.save(out_dir / f"{pdf_path.stem}_page_{i}_{dpi}dpi.png")
    doc.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--input-dir", default="output")
    parser.add_argument("--out-dir", default="visual_verify/generated_outputs")
    args = parser.parse_args()
    input_dir = Path(args.input_dir)
    out_root = Path(args.out_dir)
    for pdf in sorted(input_dir.glob("*.pdf")):
        render(pdf, out_root / pdf.stem, args.dpi)
        print(f"Rendered {pdf}")
