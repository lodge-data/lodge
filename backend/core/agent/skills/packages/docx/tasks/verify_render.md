# Task: verify by rendering

`run_python action=verify_document path="outputs/report.docx"` renders the
document server-side (LibreOffice) to leading page images and returns them
with a structural summary.

## What it returns
- Rendered page images — if your model is vision-capable, you will see
  them. LOOK at every page.
- `structure`: heading outline, paragraph/table counts, table cells,
  word counts, and advisory signals.
- `render_note`: present only when rendering was unavailable; fall back to
  the structural summary and `audit_structure`.

## What rendering is good and bad at
- Great for: layout, fonts, spacing, tables, headers/footers, cover pages,
  text-box content, page breaks, clipping/overlap.
- Not reliable for: comments (headless export often omits them). For
  comments, verify structurally (the OOXML), not visually.

## How to read the pages
Inspect at full size, page by page — do not spot-check before final
delivery. Check that:
- every section has real content (not a heading over an empty body),
- tables are filled and not broken across a page edge,
- the cover/first page shows the intended title (text boxes live here and
  are the most common silent miss),
- nothing is clipped, overlapping, or rendered as missing-glyph boxes.

If anything is off, fix the source and verify again. Only deliver once the
latest render looks finished. LibreOffice sometimes prints alarming stderr
even on a good render — trust the images if they exist and look right.
