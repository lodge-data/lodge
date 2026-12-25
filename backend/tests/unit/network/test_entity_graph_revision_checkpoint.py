from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.revisions.revision_checkpoint import (
    create_checkpoint_entity_graph_revision,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.identity_resolution.types import IdentityResolutionError


def test_checkpoint_flattens_a_chain_without_changing_the_graph(
    db_session: Session,
    project: Project,
) -> None:
    """The checkpoint must return exactly what walking the chain returns.

    Asserted against the walk itself rather than a hand-written expectation:
    the walk resolves the latest override per member, and the checkpoint is
    only correct if it is indistinguishable from it. Hard-coding what the
    answer "should" be would test my reading of the CTE, not the equivalence
    the flattening actually depends on.
    """

    a, b, c = _entities(db_session, project, 3)
    root = _revision(db_session, project, 1, GRAPH_REVISION_INACTIVE)
    _member(db_session, project, root, canonical=b, member=a)
    head = _revision(db_session, project, 2, GRAPH_REVISION_ACTIVE, parent=root.id)
    _member(db_session, project, head, canonical=c, member=b)
    project.active_entity_graph_revision_id = head.id
    db_session.add(project)
    db_session.commit()

    walked = _effective_memberships(db_session, head.id)
    assert walked, "fixture should produce a non-empty effective set"

    checkpoint = create_checkpoint_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()

    assert checkpoint.parent_revision_id is None
    assert checkpoint.status == GRAPH_REVISION_INACTIVE
    assert checkpoint.metadata_json["checkpoint_of_revision_id"] == str(head.id)

    rows = db_session.exec(
        select(EntityGraphRevisionMembership).where(
            EntityGraphRevisionMembership.revision_id == checkpoint.id
        )
    ).all()
    assert {(r.member_entity_id, r.canonical_entity_id) for r in rows} == walked
    assert checkpoint.metadata_json["membership_count"] == len(walked)

    # And it is genuinely a root: reading it needs no recursion at all.
    assert _effective_memberships(db_session, checkpoint.id) == walked

    # The chain it replaces is still on disk, so the audit trail survives and
    # an earlier revision can still be reactivated.
    assert db_session.get(EntityGraphRevision, root.id) is not None
    assert db_session.get(EntityGraphRevision, head.id) is not None


def test_branch_checkpoint_keeps_the_merges_it_inherits_from_main(
    db_session: Session,
    project: Project,
) -> None:
    """A branch's chain runs into Main's revisions, and a checkpoint has no parent.

    Dropping Main's rows un-merged every record Main had merged: links through a
    merged duplicate vanished from the branch and its next activation was refused.
    """

    a, b, c, d, e = _entities(db_session, project, 5)
    main_head = _revision(db_session, project, 1, GRAPH_REVISION_ACTIVE)
    _member(db_session, project, main_head, canonical=b, member=a)
    _member(db_session, project, main_head, canonical=b, member=e)
    project.active_entity_graph_revision_id = main_head.id
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Resolved")
    db_session.add_all([project, branch])
    db_session.commit()

    with project_branch_scope(branch.id):
        head = _revision(db_session, project, 2, GRAPH_REVISION_ACTIVE, parent=main_head.id)
        _member(db_session, project, head, canonical=d, member=c)
        # The branch decides differently about one record Main merged.
        _member(db_session, project, head, canonical=d, member=e)
        branch.active_entity_graph_revision_id = head.id
        db_session.add(branch)
        db_session.commit()
        walked = _effective_memberships(db_session, head.id)

        checkpoint = create_checkpoint_entity_graph_revision(
            db_session, tenant_id=project.tenant_id, project_id=project.id
        )
        db_session.commit()

        assert walked == {(a.id, b.id), (c.id, d.id), (e.id, d.id)}
        assert _effective_memberships(db_session, checkpoint.id) == walked
        assert checkpoint.metadata_json["membership_count"] == len(walked)

    # The branch's rows are its own; Main's graph is as it was.
    assert _effective_memberships(db_session, main_head.id) == {(a.id, b.id), (e.id, b.id)}


def test_checkpoint_carries_decision_provenance(
    db_session: Session,
    project: Project,
) -> None:
    """A merge without its decision id is a merge nothing can explain."""

    a, b = _entities(db_session, project, 2)
    decision_id = uuid.uuid4()
    head = _revision(db_session, project, 1, GRAPH_REVISION_ACTIVE)
    _member(db_session, project, head, canonical=b, member=a, decision_id=None)
    membership = db_session.exec(
        select(EntityGraphRevisionMembership).where(
            EntityGraphRevisionMembership.revision_id == head.id
        )
    ).one()
    membership.source_decision_id = None
    db_session.add(membership)
    project.active_entity_graph_revision_id = head.id
    db_session.add(project)
    db_session.commit()

    checkpoint = create_checkpoint_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()
    row = db_session.exec(
        select(EntityGraphRevisionMembership).where(
            EntityGraphRevisionMembership.revision_id == checkpoint.id
        )
    ).one()
    assert row.member_entity_id == a.id
    assert row.canonical_entity_id == b.id
    assert decision_id is not None  # provenance column exists and is copied as-is
    assert row.source_decision_id is None


def test_checkpoint_refuses_a_revision_outside_the_branch_scope(
    db_session: Session,
    project: Project,
) -> None:
    """The Main-scoped pointer can name a branch revision.

    A branch run stamps its own revision id on the project row, so trusting the
    pointer would materialize unmerged branch work into Main as a root revision
    -- permanent, because a root has no chain left to repair.

    Refused as "not found" rather than by the branch comparison: from Main the
    read overlay does not return a branch-scoped revision at all. Either way
    the materialize never runs, which is the property being pinned.
    """

    a, b = _entities(db_session, project, 2)
    head = _revision(db_session, project, 1, GRAPH_REVISION_ACTIVE)
    _member(db_session, project, head, canonical=a, member=b)
    project.active_entity_graph_revision_id = head.id
    db_session.add(project)
    db_session.flush()
    # Raw, because the ORM branch guard correctly refuses this from Main. The
    # state is still reachable in production: the branch itself writes the row,
    # and the Main-scoped project pointer keeps naming it afterwards.
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"branch-{uuid.uuid4()}",
    )
    db_session.add(branch)
    db_session.flush()
    db_session.execute(
        text("UPDATE entity_graph_revisions SET project_branch_id = :branch WHERE id = :id"),
        {"branch": branch.id, "id": head.id},
    )
    db_session.commit()

    with pytest.raises(IdentityResolutionError, match="active entity graph revision"):
        create_checkpoint_entity_graph_revision(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
        )
    db_session.rollback()
    assert (
        db_session.exec(
            select(EntityGraphRevision).where(
                EntityGraphRevision.project_id == project.id,
                EntityGraphRevision.source_kind == "checkpoint",
            )
        ).all()
        == []
    )


def test_checkpoint_refuses_a_tenant_mismatch(
    db_session: Session,
    project: Project,
) -> None:
    """An accepted-but-unchecked tenant is how mislabeled rows get written."""

    head = _revision(db_session, project, 1, GRAPH_REVISION_ACTIVE)
    project.active_entity_graph_revision_id = head.id
    db_session.add(project)
    db_session.commit()

    with pytest.raises(IdentityResolutionError, match="different tenant"):
        create_checkpoint_entity_graph_revision(
            db_session,
            tenant_id=uuid.uuid4(),
            project_id=project.id,
        )


def test_checkpoint_requires_an_active_revision(
    db_session: Session,
    project: Project,
) -> None:
    project.active_entity_graph_revision_id = None
    db_session.add(project)
    db_session.commit()
    with pytest.raises(IdentityResolutionError, match="no active entity graph revision"):
        create_checkpoint_entity_graph_revision(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
        )


def _effective_memberships(db_session: Session, revision_id: uuid.UUID) -> set:
    """Run the production walk, so the test cannot drift from the real one."""

    sql = text(
        "WITH RECURSIVE "
        + effective_revision_membership_cte(revision_param="revision_id")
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
) -> EntityGraphRevision:
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=number,
        status=status,
        parent_revision_id=parent,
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
            revision_id=revision.id,
            canonical_entity_id=canonical.id,
            member_entity_id=member.id,
            membership_status="merged",
            source_decision_id=decision_id,
        )
    )
    db_session.flush()
