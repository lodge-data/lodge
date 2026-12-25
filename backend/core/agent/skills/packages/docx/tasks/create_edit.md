# Task: create / edit a .docx

## Authoring from scratch
Build with `python-docx`. Use real heading styles so structure (and any
acceptance criteria) is detectable:

    import docx
    from docx.shared import Pt
    d = docx.Document()
    d.add_heading('Quarterly Access Review', level=0)   # Title
    d.add_heading('1. Summary', level=1)
    d.add_paragraph('...')                               # narrative
    from lodge_skills.docx import add_data_table, normalize_base_font
    add_data_table(d, ['Finding', 'Rating', 'Owner'], rows)
    normalize_base_font(d, name='Calibri', size_pt=11)
    d.save('outputs/report.docx')

Write substantive narrative, not one-liners — a section that is just a
table reads as unfinished. Pull real numbers with `action=stage_query`
and read the CSV from `inputs/`. If a value is unavailable, write a clear
"data unavailable" note rather than inventing one.

## Editing an existing document
Open it, read everything first (paragraphs AND tables), then edit:

    d = docx.Document('inputs/source.docx')
    for i, p in enumerate(d.paragraphs):
        if p.text.strip():
            print(i, repr(p.text[:100]))
    for ti, t in enumerate(d.tables):
        print('table', ti, len(t.rows), 'x', len(t.columns))

For ANY text substitution use the helper — it covers text boxes (which
`d.paragraphs` cannot see) and words split across runs:

    from lodge_skills.docx import find_replace_everywhere
    n = find_replace_everywhere('inputs/source.docx', {
        'Acme Corp': 'Acme Corporation',
        'FY24': 'FY25',
    }, save_as='outputs/edited.docx')
    print('replacements:', n)

## Repeated sections
If a template has one section/finding block and you have several items,
clone the block instead of cramming everything into one:

    from copy import deepcopy
    src = d.tables[5]._tbl
    for item in items[1:]:
        src.addnext(deepcopy(src))
    # then fill each table's cells

## Always finish with the loop
After saving, `run_python action=verify_document path="outputs/..."`,
inspect the pages, fix, and re-verify before `deliver_file`.
