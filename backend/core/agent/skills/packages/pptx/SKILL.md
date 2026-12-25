# Skill: PowerPoint deck (.pptx)

Create and edit PowerPoint presentations, with a strict render-and-verify
workflow. Use this whenever the deliverable is a `.pptx` — a deck from scratch,
an edit of an existing deck, or slides built from project data.

You author with `python-pptx` in `run_python`, reach for the staged helper
library `lodge_skills.pptx` for clean, consistently themed slides, and you do
NOT deliver until you have rendered the deck and inspected the actual slides.

## Non-negotiable: render -> inspect slides -> iterate

You do not *know* a deck is good until you have rendered it and looked at the
slides. Reading the text or the XML hides the defects that matter most in
slides: text overflowing off the edge, a title colliding with body content,
an unreadable table, a chart with no legend, a near-empty slide.

Shipping gate — before `deliver_file`, every time:
1. `run_python` action=verify_document path="outputs/<file>.pptx"
2. It renders the leading slides as images and returns them with a structural
   summary that covers every slide (empty slides, leftover placeholders,
   duplicated slides). If you are vision-capable you will see the slide images
   — inspect every one.
3. If anything is wrong, fix the deck and verify AGAIN. Repeat until every
   slide looks finished.

This is the same loop as the docx skill, applied slide by slide.

## Look at the source too, before you match it

`run_python` action=inspect_file path="inputs/<file>" renders a staged
attachment — PDF, image, pptx/docx/xlsx — to page images and returns them.
Four pages per call; page through with `from_page=5`, `9`, ... until you have
seen all of `total_pages`.

Do this FIRST whenever the deck must follow an attached template, brand deck,
or reference design. Extracted text carries none of the slide geometry, master
layout, typography, or color you would be matching. Inspect the source, note
the design explicitly, build against those observations, then compare your
render to it slide by slide. Never claim your deck matches a reference you
have not looked at.

## The helper library

After `load_skill(name="pptx")`, these are importable inside `run_python`:

    from lodge_skills.pptx import (
        # structure
        new_presentation, add_title_slide, add_section_slide, add_closing_slide,
        # content
        add_bullets_slide, add_two_content_slide, add_table_slide,
        add_image_slide, add_chart_slide,
        # polish
        add_speaker_notes, set_footer, normalize_fonts,
        # read
        audit_deck,
    )

`new_presentation(title, subtitle)` returns a 16:9 deck with a styled title
slide. Each `add_*_slide` applies a consistent professional theme (deep navy
primary, blue accent, neutral text) so you don't restyle every shape by hand.
`audit_deck` is a quick objective read (slide count, empty slides, words per
slide, overlong bullets, images/tables/charts); treat it as a signal, then
confirm visually with verify_document. Use real `python-pptx` directly for
anything the helpers don't cover.

## Default workflow (covers most tasks)
1. If editing an existing deck, open it and read ALL of it — every slide's
   shapes and tables.
2. Plan the slide list from real source material, not from general knowledge.
   Read the documents and pull the data first (search, stage_query), then make
   each content slide carry a specific, sourced fact (a figure, date, finding,
   or short quote). Then build with the helpers. Pull real data with
   action=stage_query and turn it into `add_table_slide` / `add_chart_slide`;
   if data is missing, say so on the slide and in your summary — never
   fabricate numbers. Cut any slide you cannot back with something specific.
3. verify_document -> inspect slides -> fix -> re-verify until clean.
4. `deliver_file`. Deliver only the requested `.pptx` — the rendered slides
   are internal QA, not deliverables. For a revision of a deck you already
   delivered in this conversation, keep the filename identical and re-deliver:
   the existing deliverable is revised in place (same asset, version bumped,
   links stay valid). Use `deliver_as_new=true` only when the operator wants a
   genuinely separate deck next to the old one.

## Deeper guides (load on demand)
Pull these only when the task needs them, with
`load_skill(name="pptx", doc="<path>")`:
- `tasks/create_edit.md` — authoring and editing patterns (slide layouts,
  bullets and levels, two-column slides, tables, images, charts, speaker
  notes, footers, building slides from staged data).
- `tasks/verify_render.md` — what the slide render does and does not validate,
  and how to read the slide images.

## Quality reminders (these are where weak decks come from)
- Ground every slide in real source material. Build from the documents and data
  you actually pulled, not from general knowledge or what sounds plausible. Each
  content slide should rest on a specific fact — a number, date, finding, or
  short quote — that a reader could trace to a source. A "Sources" line does not
  redeem vague generalities in the bullets above it.
- Cut filler slides. A slide whose bullets are generic or aspirational and could
  appear in almost any deck on the topic (an "Overview", "Why this matters", or
  "Looking ahead" with nothing concrete) is padding. Every slide must earn its
  place with specific content; if you cannot make it specific, cut it rather
  than pad to a slide count.
- One idea per slide. A slide is a headline plus a few supporting points, not
  a wall of text. If a slide needs more than ~6 bullets or a paragraph, split
  it or move detail into speaker notes (`add_speaker_notes`).
- Real content, not scaffolding. A title over an empty body, a slide that just
  says "Overview", or "TBD"/"[insert]" placeholders are unfinished.
- Watch overflow. Long bullets and big tables run off the slide — the
  structural scan cannot see this; the render can. This is the single most
  common deck defect, so look for it on every slide.
- Charts and tables come from real numbers. Build `add_chart_slide` /
  `add_table_slide` from staged data, not invented figures.
- Consistent look. Use the helpers' theme; call `normalize_fonts` if you mixed
  fonts. Keep ASCII punctuation. Don't leak tool/citation tokens into slides.
- A deck is done when the rendered slides look complete and correct — not when
  the code ran without error. If `verify_document` reports the renderer is
  unavailable (0 slides), you cannot confirm the deck and must surface that —
  do not deliver an unrendered deck.
