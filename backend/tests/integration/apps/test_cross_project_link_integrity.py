"""The relationship integrity audit treats a same-tenant cross-project edge as legal."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.registry.relationships import create_relationship
from backend.models.base import utcnow
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    persist_effective_memberships,
)
from backend.modules.ontology.relationship_integrity_read import relationship_integrity_row
from backend.tests.support.branch_main_writes import projection_envelope
from backend.tests.support.cross_project_world import TYPE_NAME, add_entity, build_world
from backend.tests.support.merged_entities import merge_into
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration

ERROR_KEYS = (
    "missing_endpoint_edges",
    "cross_scope_endpoint_edges",
    "archived_endpoint_edges",
    "endpoint_type_mismatch_edges",
    "canonical_self_loop_edges",
)


def _audit(session: Session, world) -> dict:
    session.expire_all()
    return dict(
        relationship_integrity_row(
            session, world.home, active_revision_id=None, memberships_staged=False
        )
    )


def _link(session: Session, world) -> None:
    create_relationship(
        session,
        world.home.id,
        world.person.id,
        world.team.id,
        TYPE_NAME,
        projection_envelope=projection_envelope(session, world.home),
    )
    session.commit()


def _tombstone(session: Session, world, reason: str = "deleted_with_foreign_links") -> None:
    world.team.archived_at = utcnow()
    session.add(world.team)
    session.execute(
        text(
            "INSERT INTO entity_tombstones (tenant_id, entity_id, project_id, reason) "
            "VALUES (:tenant, :entity, :project, :reason)"
        ),
        {
            "tenant": world.owner.tenant_id,
            "entity": world.team.id,
            "project": world.owner.id,
            "reason": reason,
        },
    )
    session.commit()


def test_a_same_tenant_cross_project_edge_is_legal(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    _link(db_session, world)

    audit = _audit(db_session, world)

    assert audit["foreign_link_edges"] == 1
    assert {key: audit[key] for key in ERROR_KEYS} == dict.fromkeys(ERROR_KEYS, 0)
    assert audit["foreign_tombstoned_target_edges"] == 0
    assert audit["foreign_missing_target_edges"] == 0


def test_an_edge_to_a_tombstoned_foreign_target_is_reported(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    _link(db_session, world)
    _tombstone(db_session, world)

    audit = _audit(db_session, world)

    assert audit["foreign_tombstoned_target_edges"] == 1
    assert audit["foreign_missing_target_edges"] == 0
    assert audit["foreign_archived_target_edges"] == 0
    assert audit["archived_endpoint_edges"] == 0


def test_archive_and_restore_a_foreign_linked_entity_through_the_api(
    admin_client, db_session: Session, project, admin_user
) -> None:
    from backend.models.knowledge.entities import Entity
    from backend.models.knowledge.entity_tombstones import EntityTombstone

    world = build_world(db_session, project, admin_user.id)
    _link(db_session, world)
    entity_id = world.team.id
    params = {"project_id": str(world.owner.id)}

    removed = admin_client.delete(f"/api/ontology/entities/{entity_id}", params=params)
    assert removed.status_code == 204, removed.text
    db_session.expire_all()
    assert db_session.get(Entity, entity_id).archived_at is not None
    assert db_session.get(EntityTombstone, entity_id).reason == "deleted_with_foreign_links"

    restored = admin_client.post(f"/api/ontology/entities/{entity_id}/restore", params=params)
    assert restored.status_code == 204, restored.text
    db_session.expire_all()
    assert db_session.get(Entity, entity_id).archived_at is None
    assert db_session.get(EntityTombstone, entity_id) is None


def test_an_archived_foreign_target_without_a_tombstone_is_reported_separately(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    _link(db_session, world)
    world.team.archived_at = utcnow()
    db_session.add(world.team)
    db_session.commit()

    audit = _audit(db_session, world)

    assert audit["foreign_archived_target_edges"] == 1
    assert audit["foreign_tombstoned_target_edges"] == 0


def test_a_foreign_target_the_owner_merged_is_not_a_finding(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    survivor = add_entity(db_session, world.owner, "Hawks (main)", "team")
    _link(db_session, world)
    revision = merge_into(db_session, world.owner, survivor, world.team)
    persist_effective_memberships(db_session, revision=revision)
    db_session.commit()

    audit = _audit(db_session, world)

    assert audit["foreign_link_edges"] == 1
    assert audit["foreign_archived_target_edges"] == 0
    assert audit["foreign_tombstoned_target_edges"] == 0


def test_final_branch_merge_check_rejects_target_archived_after_readiness(
    db_session: Session, project, admin_user
) -> None:
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.modules.project_branches.foreign_link_checks import lock_and_check_foreign_targets
    from backend.tests.support.branch_main_writes import new_branch

    world = build_world(db_session, project, admin_user.id)
    branch = new_branch(db_session, world.home)
    with selected_branch_scope(branch.id):
        _link(db_session, world)
    lock_and_check_foreign_targets(db_session, branch.id)
    db_session.rollback()

    world.team.archived_at = utcnow()
    db_session.add(world.team)
    db_session.commit()
    with pytest.raises(ValueError, match="Cannot merge .* links"):
        lock_and_check_foreign_targets(db_session, branch.id)
    db_session.rollback()


def test_final_branch_check_preserves_the_original_redirected_endpoint(
    db_session: Session, project, admin_user
) -> None:
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.modules.project_branches.foreign_link_checks import lock_and_check_foreign_targets
    from backend.tests.support.branch_main_writes import new_branch

    world = build_world(db_session, project, admin_user.id)
    survivor = add_entity(db_session, world.owner, "Hawks (main)", "team")
    branch = new_branch(db_session, world.home)
    with selected_branch_scope(branch.id):
        _link(db_session, world)
    revision = merge_into(db_session, world.owner, survivor, world.team)
    persist_effective_memberships(db_session, revision=revision)
    db_session.commit()

    lock_and_check_foreign_targets(db_session, branch.id)
    endpoint = db_session.execute(
        text("SELECT to_entity_id FROM entity_relationships WHERE project_branch_id = :branch"),
        {"branch": branch.id},
    ).scalar_one()
    assert endpoint == world.team.id
    db_session.rollback()
    survivor.archived_at = utcnow()
    db_session.add(survivor)
    db_session.commit()
    with pytest.raises(ValueError, match="Cannot merge .* links"):
        lock_and_check_foreign_targets(db_session, branch.id)
    db_session.rollback()


@pytest.mark.parametrize("use_bulk", [False, True])
def test_branch_merge_keeps_source_endpoint_and_reads_owner_survivor(
    db_session: Session, project, admin_user, monkeypatch, use_bulk: bool
) -> None:
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.modules.ontology.read_models.revision_relationship_rows import (
        canonical_relationship_rows_for_project,
    )
    from backend.modules.project_branches import branch_checks_bulk_graph
    from backend.tests.integration.branches.branch_merge_helpers import commit_everything, merge
    from backend.tests.support.branch_main_writes import new_branch

    world = build_world(db_session, project, admin_user.id)
    survivor = add_entity(db_session, world.owner, "Hawks (main)", "team")
    branch = new_branch(db_session, world.home)
    with selected_branch_scope(branch.id):
        _link(db_session, world)
        commit_everything(db_session, branch)
    revision = merge_into(db_session, world.owner, survivor, world.team)
    persist_effective_memberships(db_session, revision=revision)
    db_session.commit()

    monkeypatch.setattr(
        branch_checks_bulk_graph, "should_use_bulk_graph_checks", lambda *args, **kwargs: use_bulk
    )
    merge(db_session, branch)

    stored = db_session.execute(
        text("SELECT to_entity_id FROM entity_relationships WHERE relationship_type = :kind"),
        {"kind": TYPE_NAME},
    ).scalar_one()
    assert stored == world.team.id
    rows = canonical_relationship_rows_for_project(
        db_session, project_id=world.home.id, tenant_id=world.home.tenant_id, limit=50
    )
    assert [row.canonical_to_entity_id for row in rows] == [survivor.id]


def test_branch_merge_refuses_a_target_archived_after_commit(
    db_session: Session, project, admin_user
) -> None:
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.tests.integration.branches.branch_merge_helpers import commit_everything, merge
    from backend.tests.support.branch_main_writes import new_branch

    world = build_world(db_session, project, admin_user.id)
    branch = new_branch(db_session, world.home)
    with selected_branch_scope(branch.id):
        _link(db_session, world)
        commit_everything(db_session, branch)
    world.team.archived_at = utcnow()
    db_session.add(world.team)
    db_session.commit()

    with pytest.raises(ValueError, match="foreign_link_targets"):
        merge(db_session, branch)


def test_a_foreign_target_in_another_tenant_is_cross_scope(
    db_session: Session, project, admin_user, provisioned_tenant
) -> None:
    world = build_world(db_session, project, admin_user.id)
    _link(db_session, world)
    with schema_owner(db_session):
        db_session.execute(
            text("UPDATE entities SET tenant_id = :tenant WHERE id = :id"),
            {"tenant": provisioned_tenant.id, "id": world.team.id},
        )

    audit = _audit(db_session, world)

    assert audit["cross_scope_endpoint_edges"] == 1


def test_edges_inside_the_project_are_audited_as_before(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    other = add_entity(db_session, world.home, "Quinn", "person")
    create_relationship(
        db_session,
        world.home.id,
        world.person.id,
        other.id,
        "knows",
        projection_envelope=projection_envelope(db_session, world.home),
    )
    db_session.commit()

    audit = _audit(db_session, world)

    assert audit["foreign_link_edges"] == 0
    assert audit["audit_total_relationships"] == 1
    assert audit["undefined_relationship_type_edges"] == 1
