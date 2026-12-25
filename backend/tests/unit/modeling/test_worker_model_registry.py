"""Worker bootstrap model-registration checks."""

from __future__ import annotations

from sqlalchemy.sql.ddl import sort_tables
from sqlmodel import SQLModel


def test_worker_bootstrap_registers_cross_surface_foreign_key_tables() -> None:
    """Worker SQLModel metadata must include tables referenced by worker-created rows."""

    import backend.workers  # noqa: F401

    table_names = {table.name for table in SQLModel.metadata.tables.values()}
    assert "conversations" in table_names
    assert "published_datasets" in table_names
    assert "ontology_studio_views" in table_names
    assert sort_tables(SQLModel.metadata.tables.values())
