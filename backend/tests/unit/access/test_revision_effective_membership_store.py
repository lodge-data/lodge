"""The persisted effective-membership store: equivalence, fallback, staleness.

``effective_revision_membership_cte`` gained a fast path that answers from
``entity_graph_effective_memberships`` when the queried revision has a
completion certificate. Everything here is asserted against the production
walk itself (never a hand-written expectation), because the store is only
correct if it is indistinguishable from the walk — the same bar the checkpoint
tests hold.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import event, text
from sqlmodel import Session, select

from backend.core.db.owner_operations import analyze_table
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
    EntityGraphEffectiveMembership,
    EntityGraphEffectiveMembershipCompletion,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.revisions.merged_members import (
    resolution_merged_member_ids,
)
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    invalidate_effective_memberships,
    persist_effective_memberships,
)
from backend.modules.ontology.identity_resolution.revisions.revision_membership_writes import (
    bulk_upsert_memberships,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.timeseries.resolution_sources import source_owners

pytestmark = pytest.mark.unit


def _walk(
    db_session: Session,
    revision_id: uuid.UUID,
    *,
    include_self_overrides: bool = False,
) -> set[tuple[uuid.UUID, uuid.UUID]]:
    """Run the production CTE exactly as every consumer embeds it."""
    sql = text(
        "WITH RECURSIVE "
        + effective_revision_membership_cte(
            revision_param="revision_id",
            include_self_overrides=include_self_overrides,
        )
        + " SELECT member_entity_id, canonical_entity_id"
        " FROM effective_revision_memberships"
    )
    return {
        (row.member_entity_id, row.canonical_entity_id)
        for row in db_session.execute(sql, {"revision_id": revision_id}).all()
    }


def _entities(db_session: Session, project: Project, n: int) -> list[Entity]:
    made = []
    for _ in range(n):
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name=f"Entity {uuid.uuid4()}",
        )
        db_session.add(entity)
        made.append(entity)
    db_session.flush()
    return made


def _revision(
    db_session: Session,
    project: Project,
    number: int,
    status: str,
    parent: uuid.UUID | None = None,
    branch_id: uuid.UUID | None = None,
) -> EntityGraphRevision:
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=number,
        status=status,
        parent_revision_id=parent,
        project_branch_id=branch_id,
        source_kind="test",
        metadata_json={},
    )
    db_session.add(revision)
    db_session.flush()
    return revision


def _member(
    db_session: Session,
    project: Project,
    revision: EntityGraphRevision,
    *,
    canonical: Entity,
    member: Entity,
    decision_id: uuid.UUID | None = None,
) -> None:
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=revision.project_branch_id,
            revision_id=revision.id,
            canonical_entity_id=canonical.id,
            member_entity_id=member.id,
            membership_status="merged",
            source_decision_id=decision_id,
        )
    )
    db_session.flush()


def _stored_rows(db_session: Session, revision_id: uuid.UUID) -> list:
    return db_session.exec(
        select(EntityGraphEffectiveMembership).where(
            EntityGraphEffectiveMembership.revision_id == revision_id
        )
    ).all()


def _completion(db_session: Session, revision_id: uuid.UUID):
    return db_session.exec(
        select(EntityGraphEffectiveMembershipCompletion).where(
            EntityGraphEffectiveMembershipCompletion.revision_id == revision_id
        )
    ).one_or_none()


@pytest.fixture
def chain(db_session: Session, project: Project):
    """A three-revision chain with an override and a re-merge.

    root: a -> b (a merged into b)
    mid:  b -> c (b merged into c; supersedes root's canonical for b)
    head: d -> c
    The effective head set exercises latest-wins ranking and the
    canonical-reuse condition — the shapes the walk exists to resolve.
    """
    a, b, c, d = _entities(db_session, project, 4)
    root = _revision(db_session, project, 1, GRAPH_REVISION_INACTIVE)
    _member(db_session, project, root, canonical=b, member=a)
    mid = _revision(db_session, project, 2, GRAPH_REVISION_INACTIVE, parent=root.id)
    _member(db_session, project, mid, canonical=c, member=b)
    head = _revision(db_session, project, 3, GRAPH_REVISION_ACTIVE, parent=mid.id)
    _member(db_session, project, head, canonical=c, member=d, decision_id=None)
    db_session.commit()
    return root, mid, head


def test_persisted_set_is_indistinguishable_from_the_walk(
    db_session: Session, project: Project, chain
) -> None:
    _root, _mid, head = chain
    walked_default = _walk(db_session, head.id)
    walked_superset = _walk(db_session, head.id, include_self_overrides=True)
    assert walked_default, "fixture should produce a non-empty effective set"

    persisted = persist_effective_memberships(db_session, revision=head)
    db_session.commit()
    assert persisted == len(walked_superset)

    assert _walk(db_session, head.id) == walked_default
    assert _walk(db_session, head.id, include_self_overrides=True) == walked_superset


def test_empty_persisted_set_is_complete_and_never_walks(
    db_session: Session, project: Project
) -> None:
    head = _revision(db_session, project, 1, GRAPH_REVISION_ACTIVE)
    canonical, member = _entities(db_session, project, 2)
    assert persist_effective_memberships(db_session, revision=head) == 0
    db_session.commit()
    assert _stored_rows(db_session, head.id) == []
    assert _completion(db_session, head.id).membership_count == 0

    # Bypass the invalidating writer: a complete empty store must still gate
    # the recursive delta walk, which proves zero rows is a valid cache result.
    _member(db_session, project, head, canonical=canonical, member=member)
    assert _walk(db_session, head.id) == set()
    invalidate_effective_memberships(db_session, revision_ids=[head.id])
    assert _completion(db_session, head.id) is None
    assert _walk(db_session, head.id) == {(member.id, canonical.id)}


def test_the_fast_path_actually_answers_from_the_store(
    db_session: Session, project: Project, chain
) -> None:
    """Prove the persisted rows are what is served, not a coincidence.

    After persisting, delete the underlying DELTA rows out from under the
    walk with raw SQL (bypassing the invalidating writers). The CTE still
    returns the full effective set — which is only possible if the persisted
    branch answered.
    """
    root, mid, head = chain
    walked = _walk(db_session, head.id)
    persist_effective_memberships(db_session, revision=head)
    db_session.commit()

    db_session.execute(
        text(
            """
            DELETE FROM entity_graph_revision_memberships
            WHERE revision_id = ANY(CAST(:revision_ids AS uuid[]))
            """
        ),
        {"revision_ids": [root.id, mid.id, head.id]},
    )
    assert _walk(db_session, head.id) == walked

    # And without the store the same read would now see nothing — the
    # control that proves the assertion above was the fast path.
    invalidate_effective_memberships(db_session, revision_ids=[head.id])
    assert _walk(db_session, head.id) == set()


def test_bounded_merged_member_lookup_uses_persisted_effective_set(
    db_session: Session, project: Project, chain
) -> None:
    """The tabular write-window lookup must not recursively replay revisions."""

    root, mid, head = chain
    walked = _walk(db_session, head.id)
    expected = {member for member, _canonical in walked}
    persist_effective_memberships(db_session, revision=head)
    db_session.commit()

    # Destroy the delta source behind the recursive fallback without invoking
    # its invalidation hook. A correct fast-path lookup still sees the stored
    # active-revision answer and filters only at the outer result.
    db_session.execute(
        text(
            "DELETE FROM entity_graph_revision_memberships "
            "WHERE revision_id = ANY(CAST(:revision_ids AS uuid[]))"
        ),
        {"revision_ids": [root.id, mid.id, head.id]},
    )

    requested = [*expected, uuid.uuid4()]
    assert (
        resolution_merged_member_ids(
            db_session,
            project_ids={project.id},
            entity_ids=requested,
        )
        == expected
    )


def test_bounded_merged_member_lookup_matches_legacy_revision_walk(
    db_session: Session, project: Project, chain
) -> None:
    """Pre-store active revisions retain the exact override-chain answer."""

    _root, _mid, head = chain
    walked = _walk(db_session, head.id)
    expected = {member for member, _canonical in walked}
    requested = [*expected, uuid.uuid4()]

    assert not _stored_rows(db_session, head.id)
    assert (
        resolution_merged_member_ids(
            db_session,
            project_ids={project.id},
            entity_ids=requested,
        )
        == expected
    )


def test_bounded_lookup_combines_persisted_and_legacy_active_heads(
    db_session: Session, project: Project, chain
) -> None:
    """One set query preserves the union across concurrent active branches."""

    root, _mid, persisted_head = chain
    canonical, member = _entities(db_session, project, 2)
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Legacy head")
    db_session.add(branch)
    db_session.flush()
    with project_branch_scope(branch.id):
        legacy_head = _revision(
            db_session,
            project,
            4,
            GRAPH_REVISION_ACTIVE,
            parent=root.id,
            branch_id=branch.id,
        )
        _member(
            db_session,
            project,
            legacy_head,
            canonical=canonical,
            member=member,
        )
        legacy_head_id = legacy_head.id
    db_session.commit()
    expected = {
        member_id
        for revision_id in (persisted_head.id, legacy_head_id)
        for member_id, _canonical_id in _walk(db_session, revision_id)
    }
    persist_effective_memberships(db_session, revision=persisted_head)
    db_session.commit()

    assert (
        resolution_merged_member_ids(
            db_session,
            project_ids={project.id},
            entity_ids=[*expected, uuid.uuid4()],
        )
        == expected
    )


def test_a_membership_write_invalidates_the_store(
    db_session: Session, project: Project, chain
) -> None:
    """Stale fast paths are structurally impossible: writers delete the rows."""
    _root, _mid, head = chain
    persist_effective_memberships(db_session, revision=head)
    db_session.commit()
    assert _stored_rows(db_session, head.id)

    (extra,) = _entities(db_session, project, 1)
    (canonical,) = _entities(db_session, project, 1)
    from backend.models.base import utcnow

    timestamp = utcnow()
    bulk_upsert_memberships(
        db_session,
        rows=[
            {
                "tenant_id": project.tenant_id,
                "created_at": timestamp,
                "updated_at": timestamp,
                "project_id": project.id,
                "revision_id": head.id,
                "canonical_entity_id": canonical.id,
                "member_entity_id": extra.id,
                "membership_status": "merged",
                "source_decision_id": None,
                "entity_snapshot": {},
            }
        ],
    )
    db_session.commit()

    assert _stored_rows(db_session, head.id) == []
    # The walk (fallback) sees the new delta immediately.
    assert (extra.id, canonical.id) in _walk(db_session, head.id)


def test_activation_prunes_the_previous_revisions_store(
    db_session: Session, project: Project, chain
) -> None:
    """A project holds one persisted set; predecessors fall back to the walk."""
    _root, mid, head = chain
    persist_effective_memberships(db_session, revision=mid)
    db_session.commit()
    mid_walked = _walk(db_session, mid.id)
    assert _stored_rows(db_session, mid.id)

    persist_effective_memberships(db_session, revision=head, prune_revision_id=mid.id)
    db_session.commit()

    assert _stored_rows(db_session, mid.id) == []
    assert _stored_rows(db_session, head.id)
    # The pruned predecessor still answers, through the walk.
    assert _walk(db_session, mid.id) == mid_walked


def test_repersist_is_idempotent(db_session: Session, project: Project, chain) -> None:
    """Forced re-activation persists twice; the second write must not conflict."""
    _root, _mid, head = chain
    first = persist_effective_memberships(db_session, revision=head)
    second = persist_effective_memberships(db_session, revision=head, prune_revision_id=head.id)
    db_session.commit()
    assert first == second
    assert len(_stored_rows(db_session, head.id)) == second


def test_filtered_callers_never_use_the_fast_path(
    db_session: Session, project: Project, chain
) -> None:
    """member_entity_filter_sql filters deltas BEFORE ranking; the persisted
    output is not equivalent, so those callers must keep the walk."""
    cte = effective_revision_membership_cte(
        member_entity_filter_sql="membership.project_id = :project_id"
    )
    assert "entity_graph_effective_memberships" not in cte

    # And the fast-path form still carries the guard + persisted branch.
    fast = effective_revision_membership_cte()
    assert fast.count("entity_graph_effective_memberships") == 1
    assert fast.count("entity_graph_effective_membership_completions") == 2


def test_membership_cte_materialization_mode_is_explicit() -> None:
    assert " AS NOT MATERIALIZED (" in effective_revision_membership_cte(inline=True)
    assert " AS MATERIALIZED (" in effective_revision_membership_cte(materialized=True)
    bounded = effective_revision_membership_cte(
        materialized=True,
        output_member_entity_ids_param="entity_ids",
    )
    assert "ranked.member_entity_id = ANY(CAST(:entity_ids AS uuid[]))" in bounded
    assert "persisted.member_entity_id = ANY(CAST(:entity_ids AS uuid[]))" in bounded
    with pytest.raises(ValueError, match="both inline and materialized"):
        effective_revision_membership_cte(inline=True, materialized=True)


def test_persisted_read_never_scans_revision_deltas(
    db_session: Session, project: Project, chain
) -> None:
    """An empty revision chain must gate the scan, not filter its full output."""
    _root, _mid, head = chain
    persist_effective_memberships(db_session, revision=head)
    project.active_entity_graph_revision_id = head.id
    db_session.add(project)
    db_session.commit()
    unrelated = _revision(db_session, project, 4, GRAPH_REVISION_INACTIVE)
    canonical_id = _stored_rows(db_session, head.id)[0].canonical_entity_id
    db_session.execute(
        text("""
            INSERT INTO entity_graph_revision_memberships
                (id, tenant_id, project_id, revision_id, canonical_entity_id,
                 member_entity_id, membership_status, created_at, updated_at)
            SELECT gen_random_uuid(), :tenant, :project, :revision, :canonical,
                   gen_random_uuid(), 'merged', now(), now()
            FROM generate_series(1, 20000)
        """),
        {
            "tenant": project.tenant_id,
            "project": project.id,
            "revision": unrelated.id,
            "canonical": canonical_id,
        },
    )
    analyze_table(db_session, "entity_graph_revision_memberships")
    # A sequential plan exposed the production regression: the join scanned
    # all deltas even though its recursive input was empty.
    db_session.execute(text("SET LOCAL enable_indexscan = off"))
    db_session.execute(text("SET LOCAL enable_bitmapscan = off"))
    statements = []
    connection = db_session.connection()

    def record(_conn, _cursor, statement, parameters, _context, _many):
        if "persisted_sources" in statement:
            statements.append((statement, parameters))

    event.listen(connection, "before_cursor_execute", record)
    try:
        source_owners(
            db_session,
            entity_ids=[canonical_id],
            tenant_id=project.tenant_id,
            project_id=project.id,
        )
    finally:
        event.remove(connection, "before_cursor_execute", record)
    assert len(statements) == 1
    statement, parameters = statements[0]
    plan = connection.exec_driver_sql(
        "EXPLAIN (ANALYZE, FORMAT JSON) " + statement, parameters
    ).scalar_one()[0]["Plan"]

    def scans(node):
        if node.get("Relation Name") == "entity_graph_revision_memberships":
            yield node
        for child in node.get("Plans", []):
            yield from scans(child)

    delta_scans = list(scans(plan))
    assert delta_scans
    assert all(scan["Actual Loops"] == 0 for scan in delta_scans)
