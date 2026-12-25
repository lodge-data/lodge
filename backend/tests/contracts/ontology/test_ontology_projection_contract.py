"""Contract tests for guarded ontology projection writes."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.provenance.properties import record_entity_property_provenance
from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import (
    ProjectionContractError,
    ProjectionEnvelopeRequiredError,
    generated_entity_projection_column_values,
    projection_column_values,
    start_projection_run,
)

pytestmark = pytest.mark.unit


def _envelope(session: Session, project: Project):
    run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=project.id,
        source_locator={"row_key": "row-1", "identity": {"id": "A1"}},
        trigger_kind="test",
        projector_id="test_projector",
        write_scope=f"test:{project.id}",
        confidence=0.7,
        stage_statuses={"entity_projection": {"status": "running"}},
    )
    return run, envelope


def test_registry_rejects_entity_write_without_projection_envelope(
    db_session: Session,
    project: Project,
) -> None:
    with pytest.raises(ProjectionEnvelopeRequiredError):
        create_entity(
            db_session,
            project.id,
            "account",
            "Acme",
        )


def test_registry_attaches_projection_envelope_to_entity_and_relationship(
    db_session: Session,
    project: Project,
) -> None:
    project.tenant_id = uuid.uuid4()
    db_session.add(project)
    db_session.commit()

    run, envelope = _envelope(db_session, project)
    source = create_entity(
        db_session,
        project.id,
        "account",
        "Acme",
        {"risk_score": 83},
        projection_envelope=envelope,
    )
    target = create_entity(
        db_session,
        project.id,
        "organization",
        "Beta",
        projection_envelope=envelope,
    )
    relationship = create_relationship(
        db_session,
        project.id,
        source.id,
        target.id,
        "owns",
        projection_envelope=envelope,
    )

    db_session.commit()

    persisted_run = db_session.get(OntologyProjectionRun, run.id)
    assert persisted_run is not None
    assert source.projection_run_id == run.id
    assert source.tenant_id == project.tenant_id
    assert source.source_asset_kind == "datatable"
    assert source.source_asset_id == project.id
    assert source.source_locator == {"row_key": "row-1", "identity": {"id": "A1"}}
    assert source.output_locator == {"properties": ["canonical_name", "risk_score"]}
    assert source.projector_id == "test_projector"
    assert source.write_scope == f"test:{project.id}"
    assert source.confidence == 0.7
    assert source.review_status == "accepted"
    assert relationship.projection_run_id == run.id
    assert relationship.tenant_id == project.tenant_id
    assert relationship.output_locator == {"relationship_id": str(relationship.id)}


def test_registry_rejects_project_mismatched_projection_envelope(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    _run, envelope = _envelope(db_session, project)
    other_project = Project(
        id=uuid.uuid4(),
        name="Other Project",
        owner_id=admin_user.id,
    )
    db_session.add(other_project)
    db_session.commit()

    with pytest.raises(ProjectionContractError):
        create_entity(
            db_session,
            other_project.id,
            "account",
            "Acme",
            projection_envelope=envelope,
        )


def test_registry_rejects_relationship_endpoint_outside_project(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    _run, envelope = _envelope(db_session, project)
    source = create_entity(
        db_session,
        project.id,
        "account",
        "Acme",
        projection_envelope=envelope,
    )
    other_project = Project(
        id=uuid.uuid4(),
        name="Other Project",
        owner_id=admin_user.id,
    )
    db_session.add(other_project)
    db_session.commit()

    target = Entity(
        project_id=other_project.id,
        entity_type="organization",
        canonical_name="Beta",
        aliases=["Beta"],
        properties={},
        mention_count=1,
    )
    db_session.add(target)
    db_session.commit()

    with pytest.raises(ProjectionContractError):
        create_relationship(
            db_session,
            project.id,
            source.id,
            target.id,
            "owns",
            projection_envelope=envelope,
        )


def test_registry_rejects_relationship_endpoint_tenant_mismatch(
    db_session: Session,
    project: Project,
) -> None:
    project.tenant_id = uuid.uuid4()
    db_session.add(project)
    db_session.commit()

    _run, envelope = _envelope(db_session, project)
    source = create_entity(
        db_session,
        project.id,
        "account",
        "Acme",
        projection_envelope=envelope,
    )
    target = Entity(
        tenant_id=uuid.uuid4(),
        project_id=project.id,
        entity_type="organization",
        canonical_name="Beta",
        aliases=["Beta"],
        properties={},
        mention_count=1,
    )
    db_session.add(target)
    db_session.commit()

    with pytest.raises(ProjectionContractError):
        create_relationship(
            db_session,
            project.id,
            source.id,
            target.id,
            "owns",
            projection_envelope=envelope,
        )


def test_property_provenance_rejects_missing_projection_envelope(
    db_session: Session,
    project: Project,
) -> None:
    entity = Entity(
        project_id=project.id,
        entity_type="account",
        canonical_name="Acme",
        aliases=["Acme"],
        properties={},
        mention_count=1,
    )
    db_session.add(entity)
    db_session.flush()

    with pytest.raises(ProjectionEnvelopeRequiredError):
        record_entity_property_provenance(
            db_session,
            project_id=project.id,
            entity_id=entity.id,
            property_name="risk_score",
            value=83,
            source_kind=AssetKind.DATATABLE,
            source_id=project.id,
            tenant_id=project.tenant_id,
        )


def test_property_provenance_attaches_projection_run(
    db_session: Session,
    project: Project,
) -> None:
    run, envelope = _envelope(db_session, project)
    entity = create_entity(
        db_session,
        project.id,
        "account",
        "Acme",
        projection_envelope=envelope,
    )
    row = record_entity_property_provenance(
        db_session,
        project_id=project.id,
        entity_id=entity.id,
        property_name="risk_score",
        value=83,
        source_kind=AssetKind.DATATABLE,
        source_id=project.id,
        tenant_id=project.tenant_id,
        projection_envelope=envelope,
    )
    db_session.commit()

    saved = db_session.scalar(select(type(row)).where(col(type(row).id) == row.id))
    assert saved is not None
    assert saved.projection_run_id == run.id
    assert saved.projector_id == "test_projector"
    assert saved.write_scope == f"test:{project.id}"
    assert saved.review_status == "accepted"


def test_generated_entity_projection_values_match_validated_contract(
    db_session: Session,
    project: Project,
) -> None:
    _run, envelope = _envelope(db_session, project)
    relationship_id = uuid.uuid4()

    assert generated_entity_projection_column_values(
        envelope,
        properties=["canonical_name", "risk_score"],
    ) == projection_column_values(
        envelope,
        output_locator={"properties": ["canonical_name", "risk_score"]},
    )
    assert generated_entity_projection_column_values(
        envelope,
        relationship_id=relationship_id,
    ) == projection_column_values(
        envelope,
        output_locator={"relationship_id": str(relationship_id)},
    )


def test_generated_entity_projection_values_reject_invalid_targets(
    db_session: Session,
    project: Project,
) -> None:
    _run, envelope = _envelope(db_session, project)

    with pytest.raises(ProjectionContractError):
        generated_entity_projection_column_values(
            envelope,
            properties=["canonical_name"],
            relationship_id=uuid.uuid4(),
        )
    with pytest.raises(ProjectionContractError):
        generated_entity_projection_column_values(envelope, properties=[""])
    with pytest.raises(ProjectionContractError):
        generated_entity_projection_column_values(envelope, relationship_id="not-a-uuid")


def test_production_entity_rows_are_created_only_in_registry() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    pattern = re.compile(r"\b(Entity|EntityRelationship)\(")
    offenders: list[str] = []
    allowed_hot_path_buffers = {
        "backend/modules/ontology/tabular_mapping/materialization/entities.py",
        "backend/modules/ontology/tabular_mapping/materialization/relationships.py",
        "backend/modules/ontology/tabular_mapping/materialization/row_relationships.py",
        # Local search benchmark fixture seeds a tiny project-scoped ontology
        # and records an explicit FixtureGap; production projection paths
        # must still go through the registry.
        "backend/scripts/seeds/seed_search_benchmark.py",
    }
    for path in (repo_root / "backend").rglob("*.py"):
        relative = path.relative_to(repo_root).as_posix()
        if (
            relative.startswith("backend/tests/")
            or relative.startswith("backend/migrations/")
            or relative == "backend/models/knowledge/entities.py"
            or relative == "backend/core/ontology/registry/core.py"
            or relative == "backend/core/ontology/registry/relationships.py"
            or relative in allowed_hot_path_buffers
        ):
            continue
        text = path.read_text()
        if pattern.search(text):
            offenders.append(relative)

    assert offenders == []
