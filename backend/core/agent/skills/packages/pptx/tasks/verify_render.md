# Task: verify by rendering

`run_python action=verify_document path="outputs/deck.pptx"` renders the deck
server-side (LibreOffice Impress) to slide images and returns them with a
structural summary that covers every slide.

## What it returns
- Slide images — the leading slides (capped for token budget, so a long deck
  shows only the first few). If your model is vision-capable, you will see
  them. LOOK at every one. The structural summary below covers the slides the
  preview does not show.
- `structure`: slide count, empty slides, slides without a title, total words,
  leftover-placeholder signals, and a padding signal (duplicated slides).
- `rendered_page_count`: the deck's true slide count.
- `render_note`: present only when rendering was unavailable; fall back to the
  structural summary and `audit_deck`.

## What rendering is good and bad at
- Great for: text overflow off the slide, title/body collisions, table
  legibility and whether a table runs off the edge, chart readability and
  legend, image fit, overall visual consistency, near-empty slides.
- Not reliable for: speaker notes (they are not on the slide canvas — verify
  notes structurally if they matter), and exact corporate-font substitution if
  a font is not installed on the renderer.

## How to read the slides
Inspect every slide at full size — do not spot-check before final delivery.
Check that:
- each content slide has a clear title and real, specific content (not a
  heading over an empty body, not "Overview" with nothing under it),
- no text overflows the slide edge and no shapes overlap — the most common
  deck defect, and invisible to the structural scan,
- tables fit and are readable; charts have legible labels and a legend,
- the visual style (colors, fonts, spacing) is consistent across slides.

If anything is off, fix the source and verify again. Only deliver once the
latest render looks finished. LibreOffice sometimes prints alarming stderr even
on a good render — trust the slide images if they exist and look right.
