"""Exercise the spreadsheet handler with expiring, closing ORM sessions."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pandas as pd
import pytest
from sqlalchemy import JSON, Column, String, Uuid, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Session

from backend.core.ingestion.handlers import StructuredTableHandler
from backend.core.ingestion.structured_tables import ParsedTable
from backend.core.storage.base import FileInfo
from backend.modules.asset_locators import validate_asset_locator

pytestmark = pytest.mark.unit


class _Base(DeclarativeBase):
    pass


class _SourceFile(_Base):
    __tablename__ = "source_files"
    id = Column(Uuid, primary_key=True)
    tenant_id = Column(Uuid, nullable=True)
    name = Column(String)
    extra_metadata = Column(JSON)


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["processed", "parse_error", "empty", "table_error"])
async def test_structured_handler_retains_file_after_session_closes(monkeypatch, outcome):
    engine = create_engine("sqlite://")
    _Base.metadata.create_all(engine)
    file_id = uuid4()
    tenant_id = uuid4()
    edges = []

    def create_source(session, **kwargs):
        row = _SourceFile(id=file_id, tenant_id=tenant_id, name=kwargs["name"], extra_metadata={})
        session.add(row)
        session.flush()
        return row

    def parse_tables(data, filename):
        assert data == b"part_id,quantity\nP1,2\n"
        if outcome == "parse_error":
            raise ValueError("sensitive cell contents")
        if outcome == "empty":
            return []
        return [
            ParsedTable(
                display_name=filename,
                source_filename=filename,
                dataframe=pd.DataFrame({"part_id": ["P1"], "quantity": [2]}),
                table_index=0,
                table_count=1,
            )
        ]

    def create_table(**kwargs):
        if outcome == "table_error":
            raise ValueError("sensitive SQL detail")
        assert kwargs["source_path"] == "sources/parts.csv"
        return SimpleNamespace(
            id=uuid4(),
            display_name="parts.csv",
            row_count=1,
            columns=[{"name": "part_id"}, {"name": "quantity"}],
        )

    class Provider:
        async def read_file(self, path):
            assert path == "sources/parts.csv"
            return b"part_id,quantity\nP1,2\n"

    monkeypatch.setattr("backend.core.ingestion.handlers.upsert_connector_file", create_source)
    monkeypatch.setattr(
        "backend.core.ingestion.handlers.emit_connector_output_lineage",
        lambda *args, **kwargs: None,
    )

    def record_validated_edge(*args, **kwargs):
        validate_asset_locator(kwargs["upstream_kind"], kwargs["locator"])
        validate_asset_locator(kwargs["downstream_kind"], kwargs["downstream_locator"])
        edges.append(kwargs)

    monkeypatch.setattr("backend.core.ingestion.handlers.record_edge", record_validated_edge)
    monkeypatch.setattr("backend.core.ingestion.structured_tables.parse_file_tables", parse_tables)
    monkeypatch.setattr(
        "backend.core.tables.ingestion.core.create_table_from_dataframe", create_table
    )
    try:
        result = await StructuredTableHandler().handle(
            file_info=FileInfo(
                path="sources/parts.csv",
                name="parts.csv",
                size=22,
                modified_at=datetime.now(timezone.utc),
                mime_type="text/csv",
            ),
            provider=Provider(),
            connector=SimpleNamespace(id=uuid4(), project_id=uuid4(), tenant_id=tenant_id),
            pipeline=SimpleNamespace(object_storage=None),
            session_factory=lambda: Session(engine),
        )
        assert result.file_id == file_id
        expected = {
            "processed": "processed",
            "parse_error": "failed",
            "empty": "skipped",
            "table_error": "failed",
        }
        assert result.status == expected[outcome]
        with Session(engine) as session:
            source = session.scalars(select(_SourceFile)).one()
            assert source.id == file_id
            if outcome in {"processed", "empty"}:
                from hashlib import sha256

                assert (
                    source.extra_metadata["structured_tables_content_hash"]
                    == sha256(b"part_id,quantity\nP1,2\n").hexdigest()
                )
                assert source.extra_metadata["structured_tables_source_modified_at"]
            if outcome == "processed":
                assert source.extra_metadata["structured_table_count"] == 1
                assert source.extra_metadata["structured_tables"][0]["row_count"] == 1
                assert edges[0]["upstream_id"] == file_id
                assert edges[0]["tenant_id"] == tenant_id
            elif outcome == "empty":
                assert source.extra_metadata["structured_tables"] == []
                assert source.extra_metadata["structured_tables_synced_at"]
            else:
                assert "structured_tables_synced_at" not in source.extra_metadata
                assert "sensitive" not in result.error
    finally:
        engine.dispose()
