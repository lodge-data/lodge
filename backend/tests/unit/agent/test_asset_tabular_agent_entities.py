"""Tests for row-agent DataTable ontology extraction asset."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlmodel import Session

from backend.core.tables.storage.tiered_read import TieredReadResult
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.asset_graph.assets import tabular_agent_entities as asset
from backend.modules.asset_graph.runtime.runner import RunContext
from backend.modules.assets import AssetKind
from backend.modules.ontology.tabular_mapping.projectors.agent_entity import (
    tabular_agent_entity_write_scope,
)

pytestmark = pytest.mark.unit


def test_tabular_agent_asset_sends_rows_as_full_context_chunks(
    db_session: Session,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
    project: Project,
) -> None:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Combined contacts",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[
            {"name": "contact_id", "type": "TEXT"},
            {"name": "full_name", "type": "TEXT"},
            {"name": "markdown", "type": "TEXT"},
            {"name": "lodge_document_text", "type": "TEXT"},
            {"name": "agent_status", "type": "TEXT"},
        ],
        row_count=1,
        pk_columns=["contact_id"],
    )
    db_session.add(table)
    db_session.commit()
    long_markdown = "Owen works at Medical Informatics Engineering. " + ("x" * 12000)
    captured: dict[str, Any] = {}

    def fake_read_rows(
        session: Session,
        datatable: DataTable,
        *,
        limit: int | None = None,
        transaction_id: uuid.UUID | None = None,
    ) -> TieredReadResult:
        del session, limit, transaction_id
        assert datatable.id == table.id
        return TieredReadResult(
            rows=[
                {
                    "contact_id": "c1",
                    "full_name": "Owen Marlow",
                    "markdown": long_markdown,
                    "lodge_document_text": "internal doc text",
                    "agent_status": "ok",
                }
            ],
            columns=["contact_id", "full_name", "markdown", "lodge_document_text", "agent_status"],
            source="transaction",
        )

    async def fake_resolve(**kwargs):
        captured.update(kwargs)
        return {"created": 1, "merged": 0, "failed_batches": [], "run_id": "fake-run"}

    monkeypatch.setattr(asset, "read_rows", fake_read_rows)
    monkeypatch.setattr(asset, "_resolve_fn", fake_resolve)
    monkeypatch.setattr(asset, "_session_factory_override", session_factory)

    result = asset.materialize_tabular_agent_entities(
        context=RunContext(
            session=db_session,
            upstream={},
            now=datetime.now(timezone.utc),
            partition_key=str(table.id),
        )
    )

    assert result["entities_created"] == 1
    assert captured["datatable_id"] == table.id
    assert captured["tenant_id"] == table.tenant_id
    rows = captured["rows"]
    assert len(rows) == 1
    assert rows[0]["identity"] == {"contact_id": "c1"}
    assert long_markdown in rows[0]["content"]
    assert "lodge_document_text" not in rows[0]["content"]
    assert "agent_status" not in rows[0]["content"]
    projection_run = db_session.get(OntologyProjectionRun, uuid.UUID(result["projection_run_id"]))
    assert projection_run is not None
    assert projection_run.status == "completed"
    assert projection_run.completed_at is not None


def test_tabular_agent_asset_does_not_delete_existing_entities_before_failed_rerun(
    db_session: Session,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
    project: Project,
) -> None:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Contacts",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "name", "type": "TEXT"}],
        row_count=1,
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada Lovelace",
        aliases=["Ada Lovelace"],
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=table.id,
        write_scope=tabular_agent_entity_write_scope(table.id),
    )
    db_session.add(table)
    db_session.add(entity)
    db_session.flush()
    contribution = OntologyEntityContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=table.id,
        write_scope=tabular_agent_entity_write_scope(table.id),
        contribution_key="tabular-agent:existing",
        extractor_id="tabular_agent_entity_projector",
        entity_type="person",
        entity_name="Ada Lovelace",
        canonical_entity_id=entity.id,
        status="projected",
    )
    db_session.add(contribution)
    db_session.commit()

    def fake_read_rows(
        session: Session,
        datatable: DataTable,
        *,
        limit: int | None = None,
        transaction_id: uuid.UUID | None = None,
    ) -> TieredReadResult:
        del session, datatable, limit, transaction_id
        return TieredReadResult(rows=[{"name": "Ada"}], columns=["name"], source="transaction")

    async def fake_resolve(**kwargs):
        del kwargs
        raise RuntimeError("model unavailable")

    monkeypatch.setattr(asset, "read_rows", fake_read_rows)
    monkeypatch.setattr(asset, "_resolve_fn", fake_resolve)
    monkeypatch.setattr(asset, "_session_factory_override", session_factory)

    with pytest.raises(RuntimeError, match="model unavailable"):
        asset.materialize_tabular_agent_entities(
            context=RunContext(
                session=db_session,
                upstream={},
                now=datetime.now(timezone.utc),
                partition_key=str(table.id),
            )
        )

    db_session.refresh(entity)
    assert entity.archived_at is None
    assert db_session.get(OntologyEntityContribution, contribution.id) is not None
