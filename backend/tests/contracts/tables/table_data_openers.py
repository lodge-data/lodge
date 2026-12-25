"""Find every module that opens data table files or blobs without the governed readers."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
BACKEND = ROOT / "backend"

# Importing anything from these modules opens table storage directly.
RAW_MODULES = frozenset(
    {
        "backend.core.tables.storage.parquet",
        "backend.core.tables.storage.parquet_projection",
        "backend.core.tables.duckdb.delete_positions",
        "backend.core.tables.transactions.change_rows",
        "backend.core.tables.transactions.changes",
        "backend.core.tables.iceberg.catalog",
        "backend.core.tables.iceberg.fileio",
        "backend.core.tables.iceberg.metered_fileio",
        "backend.core.tables.iceberg.maintenance",
        "backend.core.tables.iceberg.writer",
        "pyiceberg",
    }
)
# Importing one of these names, from wherever it is re-exported, does the same.
RAW_NAMES = frozenset(
    {
        "_active_arrow_tables",
        "_filter_data_file",
        "_load_arrow_table",
        "_load_delete_positions",
        "_open_connection_with_files",
        "_parquet",
        "_resolve_active_files",
        "merge_data_files_to_parquet",
        "read_parquet_archive",
    }
)
# Reading either attribute is how a caller finds a blob to open.
RAW_ATTRIBUTES = frozenset({"parquet_object_key", "archived_parquet_key"})


def _module_name(node: ast.AST) -> str:
    return getattr(node, "module", None) or ""


def opens_table_data(source: str) -> bool:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            module = _module_name(node)
            if any(module == raw or module.startswith(raw + ".") for raw in RAW_MODULES):
                return True
            if any(alias.name in RAW_NAMES for alias in node.names):
                return True
        elif isinstance(node, ast.Import):
            if any(
                alias.name == raw or alias.name.startswith(raw + ".")
                for alias in node.names
                for raw in RAW_MODULES
            ):
                return True
        elif isinstance(node, ast.Attribute) and node.attr in RAW_ATTRIBUTES:
            return True
        elif isinstance(node, ast.Name) and node.id in RAW_NAMES:
            return True
    return False


def discover() -> set[str]:
    found: set[str] = set()
    for path in BACKEND.rglob("*.py"):
        relative = path.relative_to(ROOT).as_posix()
        if "/tests/" in relative or "/migrations/" in relative:
            continue
        if opens_table_data(path.read_text()):
            found.add(relative)
    return found
