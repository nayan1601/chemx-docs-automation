# V6 template-stamping corrections

This build fixes the visual issues found in V5 sample outputs.

## What changed

1. **Transparent stamping remains strict**
   - The generator does not draw any white/color rectangle behind runtime data.
   - New data is stamped directly on the blank template.

2. **Blank templates rebuilt correctly**
   - Old sample values are removed using text-only redaction.
   - PDF line-art/tables/borders/images/signatures/backgrounds are preserved.
   - The old V5 method had line breaks because redaction removed or covered parts of table borders.

3. **Delivery challan quantity/unit artifacts fixed**
   - Removed tiny vector remnants left by the old sample value in the item-row Quantity/Unit cells.
   - This fixes the visible issue around `18100` and `Kg`.

4. **Invoice broken line/white patch issue fixed**
   - Amount fields no longer cut horizontal table lines.
   - Rupee-symbol fields use DejaVu Sans when available on Ubuntu so `₹` does not become a dot/square.

5. **Baseline placement restored**
   - Generated text now uses the original detected baseline where available instead of forced vertical centering.
   - This reduces line-overlap and makes the output closer to the source PDF.

## Important

Use the templates in `templates_pdf/` from this V6 package. Do not replace them with filled sample PDFs unless you rebuild the blank templates using:

```bash
python scripts/rebuild_blank_templates_text_only.py
```

This rebuild process keeps all visual layout objects intact and removes only the old sample values.
