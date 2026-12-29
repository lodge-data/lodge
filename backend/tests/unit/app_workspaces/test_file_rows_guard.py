"""Apps read rows of data from the ontology, never out of a project file."""

from __future__ import annotations

import pytest

from backend.modules.app_workspaces.file_rows_guard import check_file_rows, file_rows_findings
from backend.modules.app_workspaces.static_analysis import analyze_sources

_FETCH = (
    'import { getFileContent } from "@lodge/sdk";\n'
    "export const load = async (id: string) => {\n"
    "  const { buffer } = await getFileContent(id);\n"
    "  return new TextDecoder().decode(buffer);\n"
    "};\n"
)


@pytest.mark.parametrize(
    "parser",
    [
        'import Papa from "papaparse";\nconst rows = (t: string) => Papa.parse<Row>(t).data;',
        'import { parse } from "papaparse";\nexport const rows = (t: string) => parse(t).data;',
        "export const rows = (b: ArrayBuffer) => XLSX.utils.sheet_to_json(XLSX.read(b).Sheets.A);",
        "export const rows = async (b: ArrayBuffer) => { await wb.xlsx.load(b); };",
        "export const rows = (t: string) => t.split(/\\r?\\n/).map((l) => l.split(','));",
        'export const rows = (t: string) => t.split("\\n").map((l) => l.split(","));',
    ],
)
def test_refuses_an_app_that_parses_rows_out_of_a_project_file(parser: str) -> None:
    app = {"src/lib/load.ts": _FETCH, "src/lib/rows.ts": parser}
    with pytest.raises(ValueError, match="src/lib/rows.ts parses rows out of a project file"):
        check_file_rows(None, app)
    assert "file_rows_in_app" in {finding.kind for finding in analyze_sources(app, {})}


@pytest.mark.parametrize(
    "app",
    [
        # Opening a file as a document.
        {"src/Doc.tsx": _FETCH + "export const Doc = ({ t }) => <pre>{t}</pre>;"},
        {"src/Doc.tsx": _FETCH + "export const lines = (t: string) => t.split('\\n');"},
        # Writing an export.
        {"src/a.ts": _FETCH, "src/b.ts": "const out = await wb.xlsx.writeBuffer();"},
        {"src/a.ts": _FETCH, "src/b.ts": "const out = Papa.unparse(rows);"},
        # A spreadsheet the person picks in the app.
        {
            "src/a.ts": _FETCH,
            "src/b.tsx": '<input type="file" onChange={(e) => Papa.parse(e.target.files[0])} />',
        },
        # Parsing with no project file read.
        {"src/b.ts": "export const tags = (t: string) => Papa.parse(t);"},
        # Splitting a caption and an id list while showing a picture.
        {
            "src/a.ts": "export const src = (id: string) => getFileUrl(id);",
            "src/b.ts": 'const t = (v: string) => v.split("\\n")[0]; const i = ids.split(",");',
        },
        # A comment is not code.
        {"src/a.ts": _FETCH + "// was Papa.parse(text)\n/* XLSX.read(b) */\n"},
    ],
)
def test_allows_documents_exports_and_picked_files(app: dict[str, str]) -> None:
    assert file_rows_findings(app) == []
    check_file_rows(None, app)


def test_an_app_that_already_parses_a_file_can_still_be_edited() -> None:
    legacy = {"src/a.ts": _FETCH, "src/b.ts": "export const r = Papa.parse(t);"}
    check_file_rows(legacy, {**legacy, "src/title.ts": 'export const title = "Orders";'})
    with pytest.raises(ValueError, match="Data file in app source refused"):
        check_file_rows({"src/a.ts": _FETCH}, legacy)
