# Task: create / edit a .pptx

## Authoring from scratch

Plan the slide list first, then build with `lodge_skills.pptx` on top of
`python-pptx`. The helpers apply a consistent theme so you focus on content.

    from lodge_skills.pptx import (
        new_presentation, add_section_slide, add_bullets_slide,
        add_table_slide, add_chart_slide, add_image_slide,
        add_two_content_slide, add_speaker_notes, set_footer, add_closing_slide,
    )

    prs = new_presentation("Volkswagen Dieselgate", "Findings briefing")  # title slide

    add_section_slide(prs, "What happened")
    add_bullets_slide(prs, "Overview", [
        "Defeat device on 2.0L TDI engines detected emissions tests",
        ("Real-world NOx up to 40x the federal limit", 1),  # (text, indent level)
        "About 11 million vehicles worldwide; ~580,000 in the US",
    ])
    add_two_content_slide(
        prs, "Two engine families",
        ["Jetta, Golf, Passat", "Model years 2009-2015"],
        ["Touareg, Q7, A6/A7/A8", "Model years 2009-2016"],
        left_heading="2.0L (EA189)", right_heading="3.0L (EA897)",
    )

    s = add_chart_slide(prs, "US penalties ($B)",
                        ["Buyback/restitution", "Civil", "Criminal"],
                        {"USD billions": [10.0, 4.3, 2.8]},
                        chart_type="column", data_labels=True)
    add_speaker_notes(s, "Figures from the 2016-2017 settlements; approximate.")

    add_closing_slide(prs, "Questions?")
    set_footer(prs, "VW Dieselgate - Confidential")  # footer + slide numbers
    prs.save("outputs/vw_dieselgate.pptx")

Bullets accept a `str`, a `(text, level)` pair (level 0-4 sets indentation), or
`{"text":..., "level":..., "bold":...}`. Keep each content slide to one idea
and a handful of points; push detail into `add_speaker_notes`.

### Tables and charts from real data
Pull numbers with `action=stage_query`, read the CSV from `inputs/`, then:

    add_table_slide(prs, "Affected vehicles",
                    ["Model", "Engine", "Model years"], rows)
    add_chart_slide(prs, "NOx vs limit", categories, {"Measured": vals, "Limit": limits},
                    chart_type="bar")

`chart_type` is `column | bar | line | pie`. If a value is unavailable, write a
clear "data unavailable" note on the slide rather than inventing one.

### Images
`add_image_slide(prs, title, "inputs/figure.png", caption="...")` fits the image
into the content area preserving aspect ratio.

## Editing an existing deck
Open it, read every slide first, then edit in place:

    from pptx import Presentation
    prs = Presentation("inputs/source.pptx")
    for i, slide in enumerate(prs.slides):
        for shape in slide.shapes:
            if shape.has_text_frame and shape.text_frame.text.strip():
                print(i, repr(shape.text_frame.text[:80]))
            if shape.has_table:
                print(i, "table", len(shape.table.rows), "x", len(shape.table.columns))

Edit text by setting `run.text` (keeps formatting) or a paragraph's runs; add
slides with the helpers above; then save to `outputs/`. To restyle fonts across
the whole deck after edits, call `normalize_fonts(prs)`.

## Drafting a planned deck section by section
If you registered a deliverable plan (`action=plan_deliverable`) with multiple
sections, build the deck incrementally so the cascade can track it:
`mark_section_drafted` refuses unless the file changed since your last mark
("has not changed since the last drafted section"). So add one section's
slides, `prs.save("outputs/...")`, then mark that section, and repeat — each
save is a real change for the next mark to gate on. Building every slide and
saving once lets you mark only one section; the rest get rejected. For a short
deck you build in a single pass, register a single-section plan (or none)
rather than several sections you cannot mark independently.

## Always finish with the loop
After saving, `run_python action=verify_document path="outputs/..."`, inspect
every slide image, fix overflow / empty slides / unreadable tables, and
re-verify before `deliver_file`. `audit_deck(prs)` is a fast pre-check
(empty slides, overlong bullets, counts) but it is not a substitute for looking
at the rendered slides.
