from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import (
    EntityIdentifierClaim,
    IdentityNamespace,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.claims.claims import (
    backfill_identifier_claims_for_project,
)
from backend.modules.ontology.identity_resolution.claims.projection_lineage import (
    claim_projection_lineage,
)
from backend.modules.ontology.identity_resolution.contract_admin import (
    create_resolution_contract,
)
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError


def test_contract_custom_identity_property_registers_and_backfills_claims(
    db_session: Session,
    project: Project,
) -> None:
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="athlete",
            display_name="Athlete",
            properties=[{"name": "roster_id", "type": "string", "required": True}],
        )
    )
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="athlete",
            canonical_name=name,
            aliases=[name],
            properties={"roster_id": "SOAR-204"},
            mention_count=1,
        )
        for name in ("Canonical athlete", "Enriched athlete")
    ]
    db_session.add_all(entities)
    db_session.commit()

    create_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="athlete",
        strategy="deterministic_only",
        hard_identifier_namespaces=["roster_id"],
    )
    inserted = backfill_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="athlete",
    )
    db_session.commit()

    namespace = db_session.exec(
        select(IdentityNamespace).where(col(IdentityNamespace.name) == "roster_id")
    ).one()
    claims = list(
        db_session.exec(
            select(EntityIdentifierClaim)
            .where(col(EntityIdentifierClaim.project_id) == project.id)
            .where(col(EntityIdentifierClaim.namespace_name) == "roster_id")
        )
    )
    assert namespace.metadata_json["property"] == "roster_id"
    assert inserted == 2
    assert {claim.entity_id for claim in claims} == {entity.id for entity in entities}
    assert {claim.normalized_value for claim in claims} == {"soar-204"}


def test_contract_rejects_unregistered_identity_namespace_without_property(
    db_session: Session,
    project: Project,
) -> None:
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="athlete",
            display_name="Athlete",
            properties=[{"name": "roster_id", "type": "string"}],
        )
    )
    db_session.commit()

    with pytest.raises(InvalidResolutionContractError, match="roster_number"):
        create_resolution_contract(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="athlete",
            strategy="deterministic_only",
            hard_identifier_namespaces=["roster_number"],
        )


def test_claim_backfill_preserves_orphaned_projection_lineage_as_metadata() -> None:
    orphaned_id = uuid.uuid4()
    observed: set[uuid.UUID] = set()

    projection_run_id, metadata = claim_projection_lineage(
        orphaned_id,
        valid_projection_run_ids=set(),
        orphaned_projection_run_ids=observed,
        metadata={"source": "entity.properties"},
    )

    assert projection_run_id is None
    assert observed == {orphaned_id}
    assert metadata == {
        "source": "entity.properties",
        "orphaned_projection_run_id": str(orphaned_id),
    }
