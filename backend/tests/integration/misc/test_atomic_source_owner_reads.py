"""Stored and historical membership reads use one consistent SQL snapshot."""

import pytest
from sqlalchemy import text

import backend.modules.ontology.identity_resolution as ir
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.project_branches import ProjectBranch
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    invalidate_effective_memberships,
)
from backend.modules.ontology.timeseries.resolution_sources import source_owners
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from tests.unit.ontology.test_identity_resolution_revision_activation import _merge_pairs

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("store_state", ["present", "missing", "pruned_before_read"])
def test_source_owners_preserve_history_when_membership_store_changes(
    db_session, project, monkeypatch, store_state
):
    revision, winners, retired = _merge_pairs(db_session, project, pairs=1)
    keeper, member = winners[0], retired[0]
    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.id, tenant_id=project.tenant_id
    )
    db_session.commit()
    assert (
        db_session.execute(
            text("SELECT count(*) FROM entity_graph_effective_memberships WHERE revision_id=:id"),
            {"id": revision.id},
        ).scalar_one()
        > 0
    )
    if store_state == "missing":
        invalidate_effective_memberships(db_session, revision_ids=[revision.id])
        db_session.commit()

    execute = db_session.execute
    membership_queries = []

    def intercepted(statement, *args, **kwargs):
        sql = str(statement)
        if "persisted_sources" in sql:
            membership_queries.append(sql)
            if store_state == "pruned_before_read":
                # The active revision ID was already read. Pruning before the
                # membership statement must choose fallback, not lose sources.
                execute(
                    text(
                        "DELETE FROM entity_graph_effective_membership_completions "
                        "WHERE revision_id=:id"
                    ),
                    {"id": revision.id},
                )
                execute(
                    text("DELETE FROM entity_graph_effective_memberships WHERE revision_id=:id"),
                    {"id": revision.id},
                )
        return execute(statement, *args, **kwargs)

    monkeypatch.setattr(db_session, "execute", intercepted)
    owners = source_owners(
        db_session, entity_ids=[keeper.id], tenant_id=project.tenant_id, project_id=project.id
    )
    assert owners == {keeper.id: {keeper.id}, member.id: {keeper.id}}
    assert len(membership_queries) == 1
    sql = membership_queries[0]
    assert "historical_sources WHERE NOT EXISTS" in sql
    assert "persisted_sources WHERE EXISTS" in sql


def test_source_owners_without_revision_or_entities(db_session, project):
    """No active revision: an inactive compiled merge reaches no history.

    The plan side (no membership scan) is covered with the other call sites in
    ``test_revision_membership_null_guard``.
    """
    assert source_owners(db_session, entity_ids=[], tenant_id=project.tenant_id) == {}
    _, winners, retired = _merge_pairs(db_session, project, pairs=1)
    keeper, member = winners[0], retired[0]
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="no-revision")
    db_session.add(branch)
    db_session.commit()

    def owners(entity_ids):
        return source_owners(
            db_session, entity_ids=entity_ids, tenant_id=project.tenant_id, project_id=project.id
        )

    assert owners([keeper.id, member.id]) == {keeper.id: {keeper.id}, member.id: {member.id}}
    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session, keeper, resource_kind="entity", display_name=keeper.canonical_name
        )
        db_session.flush()
        assert owners([working.id, member.id]) == {
            working.id: {working.id},
            keeper.id: {working.id},
            member.id: {member.id},
        }
