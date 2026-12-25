"""The flip re-points every kept reference from a working copy to its Main row.

A branch edits a Main entity and a Main relationship by copy-on-write. The
merge applies each copy's edit to the logical Main row and leaves the copy
behind, so a relationship bundle the branch wrote against the copies, and a
resolution chain whose memberships name them, must name the Main rows after
the flip (``merge_layered_references``). Each statement is exercised against
the flip's own working-copy maps, and runs a second time to show it writes
nothing when nothing names a copy.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.knowledge.tabular_relationship_bundles import TabularRelationshipBundle
from backend.models.projects.projects import Project
from backend.models.workspaces.network import NetworkWorkspace
from backend.models.workspaces.network_entities import NetworkWorkspaceEntity
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    append_relationship_bundle_observation,
    new_relationship_bundle_value,
)
from backend.modules.project_branches.copy_on_write import (
    ensure_working_copy,
    record_working_copy_change,
)
from backend.modules.project_branches.merge_layered_references import (
    plan_remaps,
    remap_revision_memberships,
    remap_to_main_rows,
)
from backend.tests.integration.branches.branch_merge_helpers import (
    edit_main_entity,
    graph_entity,
    new_branch,
    stats_mapping,
)

pytestmark = pytest.mark.integration


def _written() -> tuple[list[tuple[str, int]], Any]:
    log: list[tuple[str, int]] = []
    return log, lambda stage, rows: log.append((stage, rows))


@pytest.fixture
def copies(db_session: Session, project: Project) -> dict[str, Any]:
    """Main entities and a relationship, with branch working copies of one of each."""

    edited, other, keeper = (graph_entity(project, name) for name in ("Edited", "Other", "Keeper"))
    db_session.add_all([edited, other, keeper])
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=other.id,
        to_entity_id=edited.id,
        relationship_type="knows",
    )
    db_session.add(relationship)
    _table, mapping = stats_mapping(db_session, project)
    branch = new_branch(db_session, project)
    with selected_branch_scope(branch.id):
        working = edit_main_entity(db_session, db_session.get(Entity, edited.id), title="Dr")
        working_relationship = ensure_working_copy(
            db_session,
            db_session.get(EntityRelationship, relationship.id),
            resource_kind="relationship",
            display_name="knows",
        )
        working_relationship.properties = {"since": 2020}
        db_session.add(working_relationship)
        record_working_copy_change(
            db_session, working_relationship, resource_kind="relationship", display_name="knows"
        )
        db_session.flush()
        bundle = new_relationship_bundle_value(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            mapping_id=mapping.id,
            projection_run_id=None,
            relationship_projection_run_id=None,
            source_entity_id=working.id,
            row_key="row-1",
        )
        observed = uuid.uuid4()
        for relationship_id, target in (
            (working_relationship.id, working.id),
            (observed, other.id),
            (uuid.uuid4(), working.id),
        ):
            append_relationship_bundle_observation(
                bundle,
                relationship_id=relationship_id,
                target_entity_id=target,
                evidence_id=uuid.uuid4(),
                mapping_ordinal=0,
                valid_from=datetime(2026, 1, 1, tzinfo=UTC),
                valid_to=None,
            )
        db_session.add(TabularRelationshipBundle(**bundle))
        db_session.flush()
        ids = {
            "edited": edited.id,
            "other": other.id,
            "keeper": keeper.id,
            "working": working.id,
            "relationship": relationship.id,
            "observed": observed,
            "bundle_id": bundle["bundle_id"],
        }
    db_session.commit()
    return {"branch": branch, **ids}


def test_bundle_arrays_and_source_name_main_rows(db_session: Session, copies: dict) -> None:
    branch = copies["branch"]
    plan_remaps(db_session, branch.id, uuid.uuid4(), [])
    log, done = _written()
    remap_to_main_rows(db_session, branch.id, done)

    row = db_session.execute(
        text(
            "SELECT source_entity_id, target_entity_ids, relationship_ids "
            "FROM tabular_relationship_bundles WHERE bundle_id = :id"
        ),
        {"id": copies["bundle_id"]},
    ).one()
    edited, other = copies["edited"], copies["other"]
    assert row.source_entity_id == edited
    # Order is kept: the arrays are parallel.
    assert list(row.target_entity_ids) == [edited, other, edited]
    assert list(row.relationship_ids)[:2] == [copies["relationship"], copies["observed"]]
    counts = dict(log)
    assert counts["flip.remap.tabular_relationship_bundles.source_entity_id"] == 1
    assert counts["flip.remap.tabular_relationship_bundles.target_entity_ids"] == 1
    assert counts["flip.remap.tabular_relationship_bundles.relationship_ids"] == 1

    # Nothing names a copy any more: a second pass writes nothing.
    log, done = _written()
    remap_to_main_rows(db_session, branch.id, done)
    assert not any(rows for _stage, rows in log)
    db_session.rollback()


def test_revision_memberships_name_main_rows_and_supersede_the_twin(
    db_session: Session, project: Project, copies: dict
) -> None:
    branch = copies["branch"]
    edited, working, keeper = copies["edited"], copies["working"], copies["keeper"]
    other = copies["other"]
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_INACTIVE,
        source_kind="checkpoint",
    )
    db_session.add(revision)
    db_session.flush()

    def membership(member: uuid.UUID, canonical: uuid.UUID) -> EntityGraphRevisionMembership:
        return EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            member_entity_id=member,
            canonical_entity_id=canonical,
            membership_status="merged",
        )

    # A checkpoint restating Main's decision on the Main row beside the
    # branch's decision on its copy, and a copy that absorbs another entity.
    db_session.add_all(
        [membership(edited, other), membership(working, keeper)]
        + [membership(uuid.uuid4(), working)]
    )
    db_session.flush()
    plan_remaps(db_session, branch.id, uuid.uuid4(), [])
    log, done = _written()

    written = remap_revision_memberships(db_session, [revision.id], done)

    rows = db_session.execute(
        text(
            "SELECT member_entity_id, canonical_entity_id FROM entity_graph_revision_memberships "
            "WHERE revision_id = :revision"
        ),
        {"revision": revision.id},
    ).all()
    by_member = {member: canonical for member, canonical in rows}
    assert len(rows) == 2
    assert by_member[edited] == keeper
    assert working not in by_member
    assert all(canonical != working for canonical in by_member.values())
    assert dict(log)["flip.remap.entity_graph_revision_memberships.superseded"] == 1
    assert written == 3
    assert remap_revision_memberships(db_session, [revision.id], done) == 0
    db_session.rollback()


def test_network_workspace_members_name_main_rows(
    db_session: Session, project: Project, copies: dict
) -> None:
    branch = copies["branch"]
    workspace = NetworkWorkspace(
        tenant_id=project.tenant_id, project_id=project.id, name="People", source_type="entities"
    )
    with selected_branch_scope(branch.id):
        db_session.add(workspace)
        db_session.flush()
        workspace_id = workspace.id
        db_session.add_all(
            NetworkWorkspaceEntity(
                tenant_id=project.tenant_id, workspace_id=workspace_id, entity_id=entity_id
            )
            for entity_id in (copies["working"], copies["edited"], copies["other"])
        )
        db_session.flush()
    plan_remaps(db_session, branch.id, uuid.uuid4(), [])
    log, done = _written()

    remap_to_main_rows(db_session, branch.id, done)

    members = db_session.execute(
        text("SELECT entity_id FROM network_workspace_entities WHERE workspace_id = :workspace"),
        {"workspace": workspace_id},
    ).scalars()
    assert sorted(members) == sorted([copies["edited"], copies["other"]])
    assert dict(log)["flip.remap.network_workspace_entities.superseded"] == 1
    db_session.rollback()
