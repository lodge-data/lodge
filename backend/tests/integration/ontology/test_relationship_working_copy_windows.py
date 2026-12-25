"""A branch copy retains relationships of the logical entity's merged members."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityGraphRevisionMembership
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.read_models.entity_windows import (
    relationship_read_model_windows_for_entities,
)
from backend.modules.ontology.read_models.revision_entity_relationship_windows import (
    canonical_relationship_windows_for_entities,
)
from backend.modules.ontology.read_models.revision_relationship_rows import (
    canonical_relationship_rows_for_project,
)
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.tests.integration.network.network_bundled_fixtures import _seed
from backend.tests.unit.network.test_entity_graph_revision_relationship_integrity import _revision

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_logical_endpoint_follows_its_merged_working_copy(db_session, project):
    source, _, logical, overlap, physical, bundled = _seed(db_session, project, None)
    branch = ProjectBranch(
        project_id=project.id, tenant_id=project.tenant_id, name=str(uuid.uuid4())
    )
    winner = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type=logical.entity_type,
        canonical_name="Merged recipient",
    )
    db_session.add_all([branch, winner])
    db_session.flush()
    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session, logical, resource_kind="entity", display_name=logical.canonical_name
        )
        revision = _revision(db_session, project, revision_number=1, status="active")
        db_session.add(
            EntityGraphRevisionMembership(
                project_id=project.id,
                tenant_id=project.tenant_id,
                revision_id=revision.id,
                member_entity_id=working.id,
                canonical_entity_id=winner.id,
                membership_status="merged",
            )
        )
        working.archived_at = datetime.now(UTC)
        project.active_entity_graph_revision_id = revision.id
        db_session.add_all([working, project])
        db_session.flush()
        for selected_id in (logical.id, working.id, winner.id):
            windows = canonical_relationship_windows_for_entities(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                entity_ids=[selected_id],
                limit_per_entity=10,
            )
            window = windows[selected_id]
            assert {row.relationship_id for row in window.rows} == {physical.id, bundled}
            assert all(row.canonical_to_entity_id == winner.id for row in window.rows)
            rows = canonical_relationship_rows_for_project(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                to_entity_id=selected_id,
                limit=10,
            )
            assert {row.relationship_id for row in rows} == {physical.id, bundled}
        outgoing = canonical_relationship_windows_for_entities(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=[source.id],
            limit_per_entity=10,
        )[source.id]
        assert {row.relationship_id for row in outgoing.rows} == {overlap.id, bundled}
        assert (
            next(
                row for row in outgoing.rows if row.relationship_id == bundled
            ).canonical_to_entity_id
            == winner.id
        )

    main = canonical_relationship_windows_for_entities(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_ids=[logical.id, winner.id],
        limit_per_entity=10,
    )
    assert {row.relationship_id for row in main[logical.id].rows} == {physical.id, bundled}
    assert main[winner.id].rows == []


def test_working_copy_reads_bundled_relationships_of_merged_member(
    db_session: Session,
    project: Project,
) -> None:
    canonical = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="person",
        canonical_name="Canonical recipient",
    )
    branch = ProjectBranch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name=str(uuid.uuid4()),
    )
    db_session.add_all([canonical, branch])
    db_session.flush()
    source, _, member, _, physical, bundled = _seed(db_session, project, branch.id)
    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session,
            canonical,
            resource_kind="entity",
            display_name=canonical.canonical_name,
        )
        revision = _revision(db_session, project, revision_number=1, status="active")
        db_session.add(
            EntityGraphRevisionMembership(
                project_id=project.id,
                tenant_id=project.tenant_id,
                revision_id=revision.id,
                member_entity_id=member.id,
                canonical_entity_id=canonical.id,
                membership_status="merged",
            )
        )
        member.archived_at = datetime.now(UTC)
        project.active_entity_graph_revision_id = revision.id
        db_session.add_all([member, project])
        db_session.flush()
        window = canonical_relationship_windows_for_entities(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=[working.id],
            limit_per_entity=10,
        )[working.id]
        assert window.total == 2
        assert {row.relationship_id for row in window.rows} == {bundled, physical.id}
        assert window.canonical_entity_id == working.id
        assert all(row.canonical_to_entity_id == working.id for row in window.rows)
        assert (
            next(
                row for row in window.rows if row.relationship_id == bundled
            ).canonical_from_entity_id
            == source.id
        )
        for selected_id in (canonical.id, working.id, member.id):
            rows = canonical_relationship_rows_for_project(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                to_entity_id=selected_id,
                limit=10,
            )
            assert {row.relationship_id for row in rows} == {bundled, physical.id}
        hydrated = relationship_read_model_windows_for_entities(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=[working.id],
            limit_per_entity=10,
        )[working.id]
        assert len(hydrated.rows) == 2
        assert all(row["direction"] == "incoming" for row in hydrated.rows)


@pytest.mark.parametrize("archived", [False, True])
def test_unmerged_working_copy_retains_inherited_edges_without_exposing_archived_copy(
    db_session: Session,
    project: Project,
    archived: bool,
) -> None:
    source, _, target, _, physical, bundled = _seed(db_session, project, None)
    branch = ProjectBranch(
        project_id=project.id, tenant_id=project.tenant_id, name=str(uuid.uuid4())
    )
    db_session.add(branch)
    db_session.flush()
    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session,
            target,
            resource_kind="entity",
            display_name=target.canonical_name,
        )
        if archived:
            working.archived_at = datetime.now(UTC)
            db_session.add(working)
        db_session.flush()
        windows = canonical_relationship_windows_for_entities(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=[working.id, source.id],
            limit_per_entity=10,
        )
        assert {row.relationship_id for row in windows[working.id].rows} == (
            set() if archived else {bundled, physical.id}
        )
        assert (bundled in {row.relationship_id for row in windows[source.id].rows}) is not archived
    main = canonical_relationship_windows_for_entities(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_ids=[target.id, working.id],
        limit_per_entity=10,
    )
    assert {row.relationship_id for row in main[target.id].rows} == {bundled, physical.id}
    assert main[working.id].rows == []
