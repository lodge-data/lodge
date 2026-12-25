# Skill: Word document (.docx)

Create, edit, redline, and comment on Word documents, with a strict
render-and-verify workflow. Use this whenever the deliverable is a `.docx`
— a report from scratch, an edit of an existing document, or a fill of a
supplied template.

You author with `python-docx` in `run_python`, reach for the staged
helper library `lodge_skills.docx` for the fiddly operations, and you do
NOT deliver until you have rendered the document and inspected the actual
pages.

## Non-negotiable: render -> inspect pages -> iterate

You do not *know* a document is good until you have rendered it and looked
at the pages. Reading the text or the XML hides layout defects: clipping,
overlap, broken tables, missing glyphs, spacing drift, a blank cover, a
header in the wrong place.

Shipping gate — before `deliver_file`, every time:
1. `run_python` action=verify_document path="outputs/<file>.docx"
2. It renders the leading pages and returns them. If you are vision-capable
   you will see the page images — inspect every page. Read the structural
   summary too (headings, tables, word counts).
3. If anything is wrong, fix the document and verify AGAIN. Repeat until the
   pages look finished.

This loop is the same for a from-scratch report and a one-line edit. It is
how you catch the things text inspection cannot show.

## Look at the source too, before you match it

`run_python` action=inspect_file path="inputs/<file>" renders a staged
attachment — PDF, image, docx/pptx/xlsx — to page images and returns them.
Four pages per call; page through longer sources with `from_page=5`, `9`, and
so on until you have seen all of `total_pages`.

Do this FIRST whenever the task depends on how the source looks: "recreate
this", "match this format", "use this template", "make it look the same".
`pypdf.extract_text()` gives you words in reading order and nothing else — no
page geometry, no cover treatment, no typeface, no color, no rules, no table
styling. A recreation built from extracted text is a text document that
happens to share the source's sentences.

When you are matching a design, work in this loop:
1. inspect_file the source; note the layout explicitly — margins, title block,
   fonts and weights, colors, rules, header/footer, table style, spacing.
2. Author your version against those observations.
3. verify_document your output and put the two renders side by side, page 1
   against page 1, page 2 against page 2.
4. Fix the largest visual difference and repeat.

Never state that your version matches the source unless you have looked at
both renders. If the source will not render, say that outright and describe
what you did instead — an unverified fidelity claim is a false claim, and it
is worse than an acknowledged limitation.

## The helper library

After `load_skill(name="docx")`, these are importable inside `run_python`:

    from lodge_skills.docx import (
        # create
        new_document, add_section, add_figure, set_cover_page,
        add_toc, page_break, add_data_table,
        # edit
        find_replace_everywhere,   # body, tables, headers/footers AND
                                   # text boxes; handles split runs
        clone_section, clone_table, delete_section, move_section,
        # transform
        extract_tables_to_csv, merge_documents, split_by_heading,
        apply_style_pack,
        # read / polish
        audit_structure, normalize_base_font,
    )

`find_replace_everywhere` exists because `python-docx`'s `paragraphs` do
NOT see text boxes (cover titles, callouts) and Word splits a single word
across multiple runs — naive `replace` misses both. Use it for any text
substitution. `audit_structure` is a quick objective read of the document;
treat its findings as signals, then confirm visually with verify_document.
To change format (pdf/html/txt), use the run_python action
`convert_document` — see `tasks/transform.md`.

## Default workflow (covers most tasks)
0. If the task references an attached file, inspect_file it before anything
   else — see it, don't just parse it.
1. If editing/filling an existing file, open it and read ALL of it —
   paragraphs AND tables (and remember text boxes are invisible to
   `python-docx`; the render shows them).
2. Author or edit with `python-docx` + the helpers. Pull real data with
   action=stage_query; if data is missing, say so in the document and your
   summary — never fabricate values.
3. verify_document -> inspect pages -> fix -> re-verify until clean.
4. `deliver_file`. Deliver only the requested `.docx` — the rendered pages
   are internal QA, not deliverables. For a revision of a document you
   already delivered in this conversation, keep the filename identical and
   re-deliver: the existing deliverable is revised in place (same asset,
   version bumped, links stay valid). Use `deliver_as_new=true` only when
   the operator wants a genuinely separate document next to the old one.

## Deeper guides (load on demand)
Pull these only when the task needs them, with
`load_skill(name="docx", doc="<path>")`:
- `tasks/create_edit.md` — authoring and editing patterns (headings,
  styles, tables, images, headers/footers, cloning sections).
- `tasks/transform.md` — restructure (merge/split/extract/restyle) and
  format conversion (pdf/html/txt via convert_document).
- `tasks/verify_render.md` — what the render does and doesn't validate, and
  how to read the page images.
- `ooxml/comments.md` — adding/removing comments and tracked-change
  redlines (handled server-side via the document workspace / UNO path).

## Quality reminders (these are where weak documents come from)
- FILL means write the real content the section calls for. Replacing a
  placeholder with "N/A", "-", or blank is NOT filling it — it is blanking
  it. A heading over an empty or "N/A" body is an unfinished section. Every
  section the template defines must carry substantive, specific content.
- Do NOT destroy structure with raw paragraph edits. Never set
  `paragraph.text = "Heading\nbody"` — that fuses a heading and its body
  into one mis-styled paragraph. Keep the heading as the heading and add
  body as separate paragraph(s) after it (`add_section`, or insert
  paragraphs); use `find_replace_everywhere` to swap placeholder text in
  place without touching styles or splitting runs.
- Use the helper library; do not fall back to naive `python-docx` text
  assignment on the first error. `find_replace_everywhere` takes either
  `(path, {"old": "new"})` or `(path, "old", "new")` — both work. Raw
  `paragraph.text =` loses run formatting and never touches text boxes.
- Consistent fonts (use `normalize_base_font`) and ASCII punctuation.
- Don't leak tool/citation tokens into the document text.
- A document is done when the rendered pages look complete and correct —
  not when the code ran without error. If `verify_document` reports the
  renderer is unavailable (0 pages), you cannot confirm the document and
  must surface that — do not deliver an unrendered document.
