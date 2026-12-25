"""Branch promotion uses the shared identity-namespace invariant."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    IdentityNamespace,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.project_branches.merge_resolution_contracts import (
    promote_branch_resolution_contract,
)

pytestmark = pytest.mark.integration


def test_branch_promotion_registers_missing_property_namespace(
    db_session: Session,
    project: Project,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"promotion-{uuid.uuid4()}",
    )
    entity_type = EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="game",
        display_name="Game",
        properties=[{"name": "gameid", "type": "string"}],
    )
    db_session.add_all([branch, entity_type])
    db_session.commit()
    with selected_branch_scope(branch.id):
        branch_contract = EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type_name="game",
            version=1,
            enabled=True,
            strategy="deterministic_only",
            hard_identifier_namespaces=["gameid"],
            main_base_version=None,
        )
        db_session.add(branch_contract)
        db_session.commit()
        db_session.refresh(branch_contract)
        branch_contract_id = branch_contract.id
        db_session.expunge(branch_contract)

    promote_branch_resolution_contract(
        db_session,
        contract=branch_contract,
        actor_id=project.owner_id,
    )
    db_session.commit()

    namespace = db_session.exec(
        select(IdentityNamespace).where(
            col(IdentityNamespace.tenant_id) == project.tenant_id,
            col(IdentityNamespace.name) == "gameid",
        )
    ).one()
    promoted = db_session.exec(
        select(EntityResolutionContract).where(
            col(EntityResolutionContract.project_id) == project.id,
            col(EntityResolutionContract.project_branch_id).is_(None),
            col(EntityResolutionContract.enabled).is_(True),
        )
    ).one()
    assert namespace.metadata_json["property"] == "gameid"
    assert promoted.id != branch_contract_id
    assert promoted.version == 1
    assert promoted.hard_identifier_namespaces == ["gameid"]
