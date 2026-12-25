# Task: transform a .docx

Two kinds of transform: restructuring the document (library functions) and
changing its format (a run_python action).

## Restructure (in `run_python`, via `lodge_skills.docx`)

    from lodge_skills.docx import (
        extract_tables_to_csv,  # each table -> rows, or write CSVs
        merge_documents,        # append several .docx into one
        split_by_heading,       # one .docx per heading at a level
        apply_style_pack,       # set fonts/sizes/colors on named styles
    )

    rows = extract_tables_to_csv('inputs/source.docx')          # list of tables
    extract_tables_to_csv('inputs/source.docx', out_prefix='outputs/t')  # write CSVs

    res = merge_documents(['inputs/a.docx', 'inputs/b.docx'], 'outputs/combined.docx')
    # res = {"path": ..., "images_transferred": N}

    parts = split_by_heading('inputs/report.docx', level=1, out_prefix='outputs/section')

    import docx
    d = docx.Document('inputs/r.docx')
    apply_style_pack(d, {
        'Heading 1': {'name': 'Calibri', 'size_pt': 16, 'color': '1F4E79', 'bold': True},
        'Normal':    {'name': 'Calibri', 'size_pt': 11},
    })
    d.save('outputs/restyled.docx')

`merge_documents` and `split_by_heading` carry text, tables, and images
across documents (each image is copied with a fresh unique media partname).
`merge_documents` returns `images_transferred`. Always confirm the result
with `verify_document`.

## Change format (run_python action)

    run_python action=convert_document path="outputs/report.docx" to_format="pdf"

Supported: `pdf`, `html`, `txt`, `odt`, `docx`. Conversion runs server-side
(LibreOffice). The output lands under `outputs/`; deliver it with
`deliver_file` or inspect it. Markdown export is not available through this
path.

## Always finish with the loop
After any restructure, `verify_document` the result and inspect the pages
before delivering.
