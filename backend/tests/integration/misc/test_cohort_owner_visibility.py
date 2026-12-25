"""Unordered cohort admission preserves the ordered visibility boundary."""

import uuid

import pytest
from sqlalchemy import select, text

import backend.modules.ontology.identity_resolution as ir
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.modules.ontology import entity_visibility as visibility_module
from backend.modules.ontology.entity_ordering import parse_entity_order
from backend.tests.api.ontology.test_ontology_entity_query import _seed_players
from tests.unit.ontology.test_identity_resolution_revision_activation import _merge_pairs

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("membership_threshold", [1, 512])
@pytest.mark.parametrize("branch_view", [False, True])
def test_unordered_owner_admission_matches_the_governed_page(
    db_session, project, monkeypatch, membership_threshold, branch_view
):
    monkeypatch.setattr(visibility_module, "_SET_BASED_MEMBERSHIP_THRESHOLD", membership_threshold)
    people = _seed_players(db_session, project)
    person_ids = [person.id for person in people.values()]
    ada_id = people["Ada"].id
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Owner branch")
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        replacement = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type="player",
            canonical_name="Branch Ada",
            properties={},
        )
        db_session.add(replacement)
        db_session.flush()
        replacement_id = replacement.id
        change = db_session.execute(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == branch.id,
                ProjectBranchChange.resource_kind == "entity",
                ProjectBranchChange.resource_id == replacement_id,
            )
        ).scalar_one()
        change.logical_resource_id = ada_id
        change.change_type = "updated"
        db_session.commit()

    requested = [*person_ids, replacement_id, uuid.uuid4()]
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
        selected_branch_scope(branch.id if branch_view else None),
    ):
        visibility = visibility_module.entity_visibility(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="player",
            entity_ids=requested,
            operation="aggregate",
        )
        ordered = visibility.page(
            order=parse_entity_order(None, definitions_by_name={}), limit=len(requested)
        )
        unordered = visibility.projection_rows()

    def identities(rows):
        return {
            row.entity_id: (row.entity_type, row.canonical_name, row.mention_count) for row in rows
        }

    assert identities(unordered) == identities(ordered)
    assert (replacement_id in identities(unordered)) is branch_view
    assert (ada_id in identities(unordered)) is not branch_view


@pytest.mark.parametrize("membership_available", [False, True])
def test_unordered_owner_admission_preserves_revision_membership(
    db_session, project, monkeypatch, membership_available
):
    monkeypatch.setattr(visibility_module, "_SET_BASED_MEMBERSHIP_THRESHOLD", 1)
    revision, winners, retired = _merge_pairs(db_session, project, pairs=3)
    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.id, tenant_id=project.tenant_id
    )
    for person in retired:
        person.archived_at = None
        db_session.add(person)
    db_session.commit()
    winner_ids = {person.id for person in winners}
    requested = [person.id for person in [*winners, *retired]]
    if not membership_available:
        db_session.execute(
            text("DELETE FROM entity_graph_effective_membership_completions WHERE revision_id=:id"),
            {"id": revision.id},
        )
        db_session.execute(
            text("DELETE FROM entity_graph_effective_memberships WHERE revision_id=:id"),
            {"id": revision.id},
        )

    with tenant_scope(project.tenant_id), principal_scope(
        AccessPrincipal("user", str(project.owner_id))
    ):
        visibility = visibility_module.entity_visibility(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=requested,
            operation="aggregate",
        )
        ordered = visibility.page(
            order=parse_entity_order(None, definitions_by_name={}), limit=len(requested)
        )
        unordered = visibility.projection_rows()
    assert {row.entity_id for row in ordered} == winner_ids
    assert {row.entity_id for row in unordered} == winner_ids
