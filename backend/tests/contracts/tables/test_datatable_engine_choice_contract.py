"""Every DataTable product code creates chooses its storage engine, and keeps it.

A ``DataTable(...)`` without ``storage_format`` silently takes the model's
native default, so a deployment that sends new tables to Iceberg would still
create that path's tables natively, and nothing would notice until the two
engines' behavior drifted. And a table's engine is fixed once it has
transactions: every reader dispatches on ``storage_format``, so assigning it
later strands the rows the other engine wrote.
"""

from __future__ import annotations

import ast
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[3]
EXCLUDED = ("tests", "migrations")


def _product_modules() -> list[Path]:
    return [
        path
        for path in sorted(BACKEND.rglob("*.py"))
        if path.relative_to(BACKEND).parts[0] not in EXCLUDED
    ]


def _is_datatable_call(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "DataTable"
    )


def test_every_datatable_construction_chooses_its_storage_engine() -> None:
    unchosen = []
    for path in _product_modules():
        for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
            if not _is_datatable_call(node):
                continue
            keywords = {keyword.arg for keyword in node.keywords}  # type: ignore[attr-defined]
            # ``None`` is a ``**values`` splat: a copy of an existing row, engine included.
            if "storage_format" not in keywords and None not in keywords:
                unchosen.append(f"{path.relative_to(BACKEND)}:{node.lineno}")  # type: ignore[attr-defined]

    assert unchosen == [], (
        "DataTable() without storage_format defaults to native whatever "
        "LODGE_NEW_TABLE_STORAGE_FORMAT says; pass "
        "storage_format=resolve_new_table_storage_format(): " + ", ".join(unchosen)
    )


def test_no_product_code_reassigns_a_table_s_storage_engine() -> None:
    reassigned = []
    for path in _product_modules():
        for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
            targets = (
                node.targets
                if isinstance(node, ast.Assign)
                else [node.target]
                if isinstance(node, ast.AugAssign | ast.AnnAssign)
                else []
            )
            for target in targets:
                if isinstance(target, ast.Attribute) and target.attr == "storage_format":
                    reassigned.append(f"{path.relative_to(BACKEND)}:{node.lineno}")

    assert reassigned == [], (
        "A DataTable's storage_format is fixed at creation; its transactions are "
        "readable only through the engine that wrote them: " + ", ".join(reassigned)
    )
