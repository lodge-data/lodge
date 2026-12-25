from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, col, select

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import (
    ProjectionContractError,
    start_projection_run,
)


@pytest.fixture(autouse=True)
def projection_actor(db_session: Session, project: Project):
    """Projection writes run as the accountable project owner, as materialization does."""
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        yield


def test_registry_preserves_qualified_facts_without_inventing_dates(db_session, project):
    _, envelope = start_projection_run(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=project.id,
        trigger_kind="contract_qualified_fact",
        projector_id="contract_qualified_fact",
        write_scope=f"contract:{project.id}:qualified-fact",
    )
    person = create_entity(db_session, project.id, "person", "Person", projection_envelope=envelope)
    organization = create_entity(
        db_session, project.id, "organization", "Organization", projection_envelope=envelope
    )

    def write(year, **extra):
        return create_relationship(
            db_session,
            project.id,
            person.id,
            organization.id,
            "reported_employment",
            properties={"reporting_year": year, **extra},
            projection_envelope=envelope,
            qualifier_discriminators=["reporting_year"],
        )

    first = write(2024)
    replay = write(2024, role="Manager")
    second = write(2025)
    assert first.id == replay.id
    assert first.id != second.id
    assert first.properties["reporting_year"] == 2024
    assert second.properties["reporting_year"] == 2025
    assert all(edge.valid_from is None and edge.valid_to is None for edge in (first, second))
    for invalid in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ProjectionContractError, match="finite JSON"):
            write(invalid)


def test_registry_preserves_distinct_replayed_observation_windows(
    db_session: Session, project: Project
) -> None:
    _run, envelope = start_projection_run(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=project.id,
        trigger_kind="contract_temporal_observation",
        projector_id="contract_temporal_observation",
        write_scope=f"contract:{project.id}:temporal-observation",
    )
    device = create_entity(
        db_session,
        project.id,
        "device",
        "Device",
        projection_envelope=envelope,
    )
    person = create_entity(
        db_session,
        project.id,
        "person",
        "Person",
        projection_envelope=envelope,
    )
    first_at = datetime(2026, 8, 20, 12, 0, tzinfo=timezone.utc)
    first = create_relationship(
        db_session,
        project.id,
        device.id,
        person.id,
        "co_present",
        projection_envelope=envelope,
        valid_from=first_at,
        valid_to=first_at,
        distinct_valid_from=True,
    )
    replay = create_relationship(
        db_session,
        project.id,
        device.id,
        person.id,
        "co_present",
        projection_envelope=envelope,
        valid_from=first_at,
        valid_to=first_at + timedelta(seconds=5),
        distinct_valid_from=True,
    )
    second = create_relationship(
        db_session,
        project.id,
        device.id,
        person.id,
        "co_present",
        projection_envelope=envelope,
        valid_from=first_at + timedelta(minutes=1),
        valid_to=first_at + timedelta(minutes=1, seconds=5),
        distinct_valid_from=True,
    )
    assert replay.id == first.id
    assert replay.valid_to == first_at + timedelta(seconds=5)
    assert second.id != first.id
    assert (
        len(
            db_session.exec(
                select(EntityRelationship).where(
                    col(EntityRelationship.relationship_type) == "co_present"
                )
            ).all()
        )
        == 2
    )
