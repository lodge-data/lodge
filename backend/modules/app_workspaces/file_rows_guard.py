"""Refuse app source that reads rows of data out of a project file.

An app is built on the ontology. An app that downloads a CSV or spreadsheet and
parses it in the browser keeps the columns, links and meaning of that data in its
own code, where no other app, person or agent can use them. The rows belong in
typed records, loaded through a table mapping.

Reading a file for what it is stays allowed: showing a PDF, a picture or a text
document, writing an export, and reading a spreadsheet a person picks in the app.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from backend.modules.app_workspaces.static_analysis_types import SCRIPT_EXTENSIONS, Finding

_READS_PROJECT_FILE = re.compile(r"\b(?:getFileContent|getFileUrl)\s*\(")
_PICKS_LOCAL_FILE = re.compile(r"""type\s*[=:]\s*\{?\s*["']file["']|\bdataTransfer\b""")

# Calls that turn a file into rows. ``XLSX.write`` and ``wb.xlsx.writeBuffer`` are exports.
_PARSES_ROWS = re.compile(
    r"\bPapa\s*\.\s*parse\s*(?:<|\()"
    r"|\bXLSX\s*\.\s*read\s*\("
    r"|\bsheet_to_json\s*(?:<|\()"
    r"|\.\s*xlsx\s*\.\s*load\s*\("
    r"|\b(?:csvParse|tsvParse|csvParseRows|tsvParseRows|parseCsv|parseCSV)\s*(?:<|\()"
)
_IMPORTS_PAPA_PARSE = re.compile(r"""import\s*\{[^}]*\bparse\b[^}]*\}\s*from\s*["']papaparse["']""")
_SPLITS_LINES = re.compile(r"""\.\s*split\s*\(\s*(?:/[^/\n]*\\n[^/\n]*/|["'`](?:\\r)?\\n["'`])""")
_SPLITS_CELLS = re.compile(r"""\.\s*split\s*\(\s*(?:["'`](?:,|;|\\t)["'`]|/[^/\n]*,[^/\n]*/)""")
# Splitting text by hand is only row parsing when the app decodes a file it downloaded.
_DECODES_TEXT = re.compile(r"\bnew\s+TextDecoder\b|\.\s*text\s*\(\s*\)")
_COMMENTS = re.compile(r"/\*.*?\*/|(?m:^\s*//.*$)", re.DOTALL)


def _parses_rows(source: str, decodes_text: bool) -> bool:
    if _PARSES_ROWS.search(source) or _IMPORTS_PAPA_PARSE.search(source):
        return True
    return bool(decodes_text and _SPLITS_LINES.search(source) and _SPLITS_CELLS.search(source))


def file_rows_findings(source_files: Mapping[str, str]) -> list[Finding]:
    """The script that parses rows, when the app also downloads a project file."""
    scripts = {
        path: _COMMENTS.sub(" ", content)
        for path, content in source_files.items()
        if path.lower().endswith(SCRIPT_EXTENSIONS) and isinstance(content, str)
    }
    if not any(_READS_PROJECT_FILE.search(source) for source in scripts.values()):
        return []
    if any(_PICKS_LOCAL_FILE.search(source) for source in scripts.values()):
        return []
    decodes_text = any(_DECODES_TEXT.search(source) for source in scripts.values())
    return [
        Finding(
            kind="file_rows_in_app",
            path=path,
            message=(
                f"{path} parses rows out of a project file. Apps read rows of data from the "
                "project's ontology: define an object type for each real thing in the file, "
                "link them, load the file through a table mapping, then read the records with "
                "@lodge/sdk (listEntities, listRelationships). Apps may still open documents, "
                "pictures and videos."
            ),
        )
        for path, source in sorted(scripts.items())
        if _parses_rows(source, decodes_text)
    ]


def check_file_rows(before: Mapping[str, str] | None, after: Mapping[str, str]) -> None:
    """Refuse a write that starts parsing file rows; an app that already did can still be edited."""
    findings = file_rows_findings(after)
    if findings and not file_rows_findings(before or {}):
        raise ValueError(f"Data file in app source refused: {findings[0].message}")


__all__ = ["check_file_rows", "file_rows_findings"]
