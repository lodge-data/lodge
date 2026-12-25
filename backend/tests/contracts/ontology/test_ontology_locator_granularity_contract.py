"""Locator-granularity guards for ontology graph writes."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.projects.projects import Project
from backend.modules.asset_locators import validate_asset_locator
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import start_projection_run

pytestmark = pytest.mark.unit


def test_projection_envelope_preserves_datatable_cell_locator_on_graph_writes(
    db_session: Session,
    project: Project,
) -> None:
    source_locator = {
        "row_key": "row-7",
        "identity": {"nct_id": "NCT01234567"},
        "columns": ["nct_id", "brief_title"],
        "cell": {"row_key": "row-7", "column": "brief_title"},
    }
    _run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=uuid.uuid4(),
        source_locator=source_locator,
        trigger_kind="contract_test",
        projector_id="contract_locator_test",
        write_scope="contract:datatable-row-7",
        confidence=0.91,
    )

    trial = create_entity(
        db_session,
        project.id,
        "clinical_trial",
        "Trial A",
        {"status": "Recruiting"},
        projection_envelope=envelope,
    )
    sponsor = create_entity(
        db_session,
        project.id,
        "organization",
        "Sponsor A",
        projection_envelope=envelope,
    )
    relationship = create_relationship(
        db_session,
        project.id,
        sponsor.id,
        trial.id,
        "sponsors",
        projection_envelope=envelope,
    )

    expected_source = validate_asset_locator(AssetKind.DATATABLE, source_locator)
    assert trial.source_locator == expected_source
    assert sponsor.source_locator == expected_source
    assert relationship.source_locator == expected_source
    assert trial.output_locator == {"properties": ["canonical_name", "status"]}
    assert sponsor.output_locator == {"properties": ["canonical_name"]}
    assert relationship.output_locator == {"relationship_id": str(relationship.id)}


def test_projection_envelope_preserves_document_span_locator_on_entity_write(
    db_session: Session,
    project: Project,
) -> None:
    source_locator = {
        "chunk_id": str(uuid.uuid4()),
        "chunk_index": 3,
        "start_offset": 18,
        "end_offset": 91,
    }
    _run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=uuid.uuid4(),
        source_locator=source_locator,
        trigger_kind="contract_test",
        projector_id="contract_document_locator_test",
        write_scope="contract:document-span",
    )

    entity = create_entity(
        db_session,
        project.id,
        "person",
        "Ada Lovelace",
        projection_envelope=envelope,
    )

    assert entity.source_locator == validate_asset_locator(AssetKind.DOCUMENT, source_locator)
    assert entity.output_locator == {"properties": ["canonical_name"]}
