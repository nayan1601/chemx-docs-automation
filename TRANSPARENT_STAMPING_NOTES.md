# Transparent Stamping Notes

This version enforces transparent text stamping.

## Rule
Generated values are written as text only. The PDF generator does not draw white boxes, colored boxes, or opaque rectangles behind generated values.

## How old sample data is handled
The sample values that were already present in the original PDFs are removed once during template preparation. The files inside `templates_pdf/` are now blank master templates.

During actual PDF generation:

1. The locked blank PDF template is opened.
2. Values are stamped as transparent text overlays.
3. No rectangle fill is drawn behind any generated value.
4. Images, signatures, logos, table lines, and background colors remain from the template.

## Important
Do not replace the `templates_pdf/` files with filled sample PDFs unless the blank-template preparation is run again. If filled templates are used directly with transparent stamping, old sample text will remain visible.
