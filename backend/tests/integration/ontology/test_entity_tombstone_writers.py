"""Every hard delete of an entity row writes its tombstone first (G1)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import project_branch_scope, selected_branch_scope
from backend.core.ontology.purge.statements import delete_ids
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
)
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_refs import Deleted, Redirect, resolve_entity_ref
from backend.modules.ontology.entity_tombstones import (
    SurvivorDeleteRefused,
    TombstoneReason,
    surviving_member_counts,
    tombstone_entities,
)
from backend.modules.project_branches import purge as branch_purge
from backend.modules.project_branches.adoption_triggers import install_adoption_triggers
from backend.modules.project_branches.branches import record_branch_change
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.project_branches.discard import discard_uncommitted_graph_changes
from backend.modules.project_branches.foreign_target_triggers import (
    install_foreign_target_triggers,
)
from backend.tests.support.layered_merge_fixture import (
    build_layered_merge_fixture,
    run_layered_merge,
)
from backend.tests.support.merged_entities import make_entities, merge_into
from backend.tests.support.owner_privileges import schema_owner
from backend.tests.unit.access.test_revision_effective_membership_store import _member, _revision

pytestmark = pytest.mark.integration


def _tombstone(db_session: Session, entity_id: uuid.UUID) -> Any:
    """The raw row: the ORM hides another branch's tombstones, which is what a read wants."""

    db_session.expire_all()
    return db_session.execute(
        text("SELECT * FROM entity_tombstones WHERE entity_id = :id"), {"id": entity_id}
    ).one_or_none()


def _branch(db_session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"tombstones-{uuid.uuid4().hex[:8]}",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    return branch


def test_a_tombstone_records_reason_actor_and_project(
    db_session: Session, project: Project, admin_user
) -> None:
    one, two = make_entities(db_session, project, 2)
    db_session.commit()
    missing = uuid.uuid4()

    written = tombstone_entities(
        db_session,
        [one.id, two.id, missing],
        reason=TombstoneReason.BRANCH_CHANGE_DISCARDED,
        actor_id=admin_user.id,
    )
    db_session.commit()

    assert written == 2
    row = _tombstone(db_session, one.id)
    assert row is not None
    assert (row.reason, row.actor_id, row.project_id, row.tenant_id) == (
        "branch_change_discarded",
        admin_user.id,
        project.id,
        project.tenant_id,
    )
    assert row.successor_id is None
    assert _tombstone(db_session, missing) is None
    # Writing again keeps the first tombstone.
    assert tombstone_entities(db_session, [one.id], reason=TombstoneReason.BRANCH_PURGED) == 0
    assert _tombstone(db_session, one.id).reason == "branch_change_discarded"  # type: ignore[union-attr]


def test_a_survivor_cannot_be_hard_deleted_while_members_point_at_it(
    db_session: Session, project: Project
) -> None:
    survivor, first, second, other = make_entities(db_session, project, 4)
    merge_into(db_session, project, survivor, first, second)

    assert surviving_member_counts(db_session, [survivor.id, other.id]) == {survivor.id: 2}
    with pytest.raises(SurvivorDeleteRefused, match="2 merged members") as refused:
        tombstone_entities(
            db_session, [other.id, survivor.id], reason=TombstoneReason.BRANCH_PURGED
        )
    assert str(survivor.id) in str(refused.value)
    assert _tombstone(db_session, other.id) is None
    # Members and unmerged entities carry no members of their own.
    assert tombstone_entities(db_session, [first.id], reason=TombstoneReason.BRANCH_PURGED) == 1


def test_a_whole_cluster_can_be_deleted_in_one_call(db_session: Session, project: Project) -> None:
    survivor, first, second = make_entities(db_session, project, 3)
    merge_into(db_session, project, survivor, first, second)

    written = tombstone_entities(
        db_session,
        [survivor.id, first.id, second.id],
        reason=TombstoneReason.BRANCH_PURGED,
    )

    assert written == 3
    assert surviving_member_counts(db_session, [survivor.id, first.id, second.id]) == {}


def test_a_survivor_can_go_once_its_members_have_their_own_tombstones(
    db_session: Session, project: Project
) -> None:
    survivor, first = make_entities(db_session, project, 2)
    merge_into(db_session, project, survivor, first)
    assert tombstone_entities(db_session, [first.id], reason=TombstoneReason.BRANCH_PURGED) == 1

    assert tombstone_entities(db_session, [survivor.id], reason=TombstoneReason.BRANCH_PURGED) == 1


def test_only_merged_memberships_count_as_members(db_session: Session, project: Project) -> None:
    survivor, member_row = make_entities(db_session, project, 2)
    merge_into(db_session, project, survivor, member_row)
    db_session.execute(
        text("UPDATE entity_graph_revision_memberships SET membership_status = 'released'")
    )
    db_session.commit()

    assert surviving_member_counts(db_session, [survivor.id]) == {}


def test_purges_never_hard_delete_entities_through_the_shared_delete(
    db_session: Session, project: Project
) -> None:
    (entity,) = make_entities(db_session, project, 1)
    with pytest.raises(ValueError, match="archive entities"):
        delete_ids(db_session, Entity, [entity.id])


def test_discarding_a_working_copy_tombstones_it_with_its_main_entity_as_successor(
    db_session: Session, project: Project, admin_user
) -> None:
    (main,) = make_entities(db_session, project, 1)
    db_session.commit()
    branch = _branch(db_session, project)
    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session, main, resource_kind="entity", display_name=main.canonical_name
        )
        db_session.commit()
        working_id = working.id
        change = db_session.exec(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == branch.id,
                ProjectBranchChange.resource_id == working_id,
            )
        ).one()
        discard_uncommitted_graph_changes(
            db_session, branch=branch, changes=[change], actor_id=admin_user.id
        )
        db_session.commit()

    row = _tombstone(db_session, working_id)
    assert row is not None
    assert (row.reason, row.successor_id, row.actor_id) == (
        "branch_change_discarded",
        main.id,
        admin_user.id,
    )
    assert db_session.get(Entity, main.id) is not None
    assert row.owning_branch_id == branch.id
    with selected_branch_scope(branch.id):
        assert isinstance(
            resolve_entity_ref(db_session, project_id=project.id, entity_id=working_id), Deleted
        )


def test_discarding_a_branch_survivor_is_refused_with_its_member_count(
    db_session: Session, project: Project
) -> None:
    branch = _branch(db_session, project)
    with selected_branch_scope(branch.id):
        survivor, member = make_entities(db_session, project, 2)
        for entity in (survivor, member):
            entity.project_branch_id = branch.id
        db_session.flush()
        changes = [
            record_branch_change(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                resource_kind="entity",
                resource_id=entity.id,
                display_name=entity.canonical_name,
            )
            for entity in (survivor, member)
        ]
        merge_into(db_session, project, survivor, member)
        with pytest.raises(SurvivorDeleteRefused, match="1 merged member"):
            discard_uncommitted_graph_changes(db_session, branch=branch, changes=[changes[0]])
    db_session.rollback()


def test_purging_a_branch_tombstones_every_entity_it_owned(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(branch_purge, "PURGE_DELETE_BATCH", 2)
    branch = _branch(db_session, project)
    with project_branch_scope(branch.id):
        owned = make_entities(db_session, project, 5)
        for entity in owned:
            entity.project_branch_id = branch.id
        db_session.commit()
        owned_ids = [entity.id for entity in owned]

    branch_purge.purge_branch_state(db_session, branch_id=branch.id)
    db_session.commit()

    assert all(db_session.get(Entity, entity_id) is None for entity_id in owned_ids)
    rows = [_tombstone(db_session, entity_id) for entity_id in owned_ids]
    assert [row and row.reason for row in rows] == ["branch_purged"] * 5
    assert [row and row.owning_branch_id for row in rows] == [branch.id] * 5


def test_purging_a_branch_deletes_a_cluster_whose_survivor_sorts_before_its_members(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Survivors go last, so a batch boundary never strands one behind its members."""

    monkeypatch.setattr(branch_purge, "PURGE_DELETE_BATCH", 2)
    branch = _branch(db_session, project)
    with project_branch_scope(branch.id):
        owned = make_entities(db_session, project, 5)
        for entity in owned:
            entity.project_branch_id = branch.id
        db_session.commit()
        owned_ids = [entity.id for entity in owned]
        survivor = min(owned, key=lambda entity: str(entity.id))
        members = [entity for entity in owned if entity is not survivor]
        merge_into(db_session, project, survivor, *members[:3])

    branch_purge.purge_branch_state(db_session, branch_id=branch.id)
    db_session.commit()

    assert all(db_session.get(Entity, entity_id) is None for entity_id in owned_ids)
    assert all(_tombstone(db_session, entity_id) is not None for entity_id in owned_ids)


def _branch_merge(
    db_session: Session,
    project: Project,
    branch: ProjectBranch,
    *,
    active: bool,
) -> tuple[uuid.UUID, uuid.UUID]:
    """A Main member merged into a branch-created survivor by a branch revision."""

    (member_row,) = make_entities(db_session, project, 1)
    db_session.commit()
    with project_branch_scope(branch.id):
        (survivor,) = make_entities(db_session, project, 1)
        survivor.project_branch_id = branch.id
        revision = _revision(
            db_session,
            project,
            1,
            GRAPH_REVISION_ACTIVE if active else GRAPH_REVISION_INACTIVE,
            branch_id=branch.id,
        )
        _member(db_session, project, revision, canonical=survivor, member=member_row)
        if active:
            branch.active_entity_graph_revision_id = revision.id
            db_session.add(branch)
        survivor_id = survivor.id
        db_session.commit()
    return survivor_id, member_row.id


@pytest.mark.parametrize("active", [True, False])
def test_a_branch_purge_completes_when_its_revision_merged_a_main_entity_into_a_branch_survivor(
    db_session: Session, project: Project, active: bool
) -> None:
    """The branch's memberships go before its entities, and Main never pointed at the survivor."""

    branch = _branch(db_session, project)
    survivor_id, member_id = _branch_merge(db_session, project, branch, active=active)

    branch_purge.purge_branch_state(db_session, branch_id=branch.id)
    db_session.commit()

    assert db_session.get(Entity, survivor_id) is None
    assert _tombstone(db_session, survivor_id) is not None
    assert db_session.get(Entity, member_id) is not None
    ref = resolve_entity_ref(db_session, project_id=project.id, entity_id=member_id)
    assert not isinstance(ref, Redirect)


def test_a_superseded_revision_does_not_block_deleting_the_entity_it_merged_into(
    db_session: Session, project: Project
) -> None:
    survivor, member_row = make_entities(db_session, project, 2)
    old = _revision(db_session, project, 1, GRAPH_REVISION_INACTIVE)
    _member(db_session, project, old, canonical=survivor, member=member_row)
    current = _revision(db_session, project, 2, GRAPH_REVISION_ACTIVE)
    project.active_entity_graph_revision_id = current.id
    db_session.add(project)
    db_session.commit()

    assert surviving_member_counts(db_session, [survivor.id]) == {}
    assert tombstone_entities(db_session, [survivor.id], reason=TombstoneReason.BRANCH_PURGED) == 1


def test_a_branchs_active_revision_blocks_a_delete_only_inside_that_branch(
    db_session: Session, project: Project
) -> None:
    """Main's chain does not name the merge, so Main's delete is not refused for it."""

    branch = _branch(db_session, project)
    survivor, member_row = make_entities(db_session, project, 2)
    db_session.commit()
    with project_branch_scope(branch.id):
        revision = _revision(db_session, project, 1, GRAPH_REVISION_ACTIVE, branch_id=branch.id)
        _member(db_session, project, revision, canonical=survivor, member=member_row)
        branch.active_entity_graph_revision_id = revision.id
        db_session.add(branch)
        db_session.commit()
        assert surviving_member_counts(db_session, [survivor.id]) == {survivor.id: 1}
    assert surviving_member_counts(db_session, [survivor.id]) == {}


@pytest.fixture
def triggers(db_session: Session) -> None:
    with schema_owner(db_session):
        install_foreign_target_triggers(db_session)
    with schema_owner(db_session):
        install_adoption_triggers(db_session)


def test_a_branch_merge_tombstones_the_main_entity_the_branch_deleted(
    db_session: Session, project: Project, triggers: None
) -> None:
    fixture = build_layered_merge_fixture(db_session, project)
    deleted_id = next(row_id for row_id, name in fixture.labels.items() if name == "delete")
    assert db_session.get(Entity, deleted_id) is not None

    run_layered_merge(db_session, fixture)

    assert db_session.get(Entity, deleted_id) is None
    row = _tombstone(db_session, deleted_id)
    assert row is not None
    assert row.reason == "deleted_by_branch_merge"
    assert row.project_id == project.id
    assert isinstance(
        resolve_entity_ref(db_session, project_id=project.id, entity_id=deleted_id), Deleted
    )


def test_deleting_a_project_takes_its_tombstones_with_it(
    db_session: Session, project: Project
) -> None:
    """Nothing is left to resolve ids against, so the cascade is the whole story."""

    (entity,) = make_entities(db_session, project, 1)
    db_session.commit()
    tombstone_entities(db_session, [entity.id], reason=TombstoneReason.BRANCH_PURGED)
    db_session.commit()
    entity_id, project_id = entity.id, project.id

    db_session.execute(text("DELETE FROM projects WHERE id = :id"), {"id": project_id})
    db_session.commit()

    assert _tombstone(db_session, entity_id) is None
