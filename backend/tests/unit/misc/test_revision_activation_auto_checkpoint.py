from __future__ import annotations

import uuid

from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.revisions.revision_checkpoint import (
    REVISION_CHAIN_CHECKPOINT_DEPTH,
    entity_graph_revision_chain_depth,
)
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    activate_entity_graph_revision,
)


def test_activation_checkpoints_once_the_chain_is_deep(
    db_session: Session,
    project: Project,
) -> None:
    """Activating on a deep chain flattens it, and old revisions survive."""

    head = _chain(db_session, project, length=REVISION_CHAIN_CHECKPOINT_DEPTH)
    canonical, member = _merged_pair(db_session, project, head)
    pending = _revision(
        db_session,
        project,
        number=REVISION_CHAIN_CHECKPOINT_DEPTH + 1,
        status=GRAPH_REVISION_INACTIVE,
        parent=head.id,
    )
    db_session.commit()

    activate_entity_graph_revision(
        db_session,
        revision_id=pending.id,
        tenant_id=project.tenant_id,
        force=True,
    )
    db_session.commit()

    # Flat: a direct select instead of a recursive walk.
    assert (
        entity_graph_revision_chain_depth(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        == 1
    )
    db_session.refresh(project)
    active = db_session.get(EntityGraphRevision, project.active_entity_graph_revision_id)
    assert active is not None
    assert active.source_kind == "checkpoint"
    assert active.parent_revision_id is None

    # The merge the chain carried is intact in the flattened revision.
    rows = db_session.exec(
        select(EntityGraphRevisionMembership).where(
            EntityGraphRevisionMembership.revision_id == active.id
        )
    ).all()
    assert {(r.member_entity_id, r.canonical_entity_id) for r in rows} == {
        (member.id, canonical.id)
    }

    # Nothing deleted -- audit trail and rollback both survive.
    retained = db_session.exec(
        select(EntityGraphRevision).where(EntityGraphRevision.project_id == project.id)
    ).all()
    assert len(retained) == REVISION_CHAIN_CHECKPOINT_DEPTH + 2


def test_activation_does_not_checkpoint_below_the_threshold(
    db_session: Session,
    project: Project,
) -> None:
    """One short of the bar is left alone -- flattening is not free."""

    head = _chain(db_session, project, length=REVISION_CHAIN_CHECKPOINT_DEPTH - 2)
    pending = _revision(
        db_session,
        project,
        number=REVISION_CHAIN_CHECKPOINT_DEPTH - 1,
        status=GRAPH_REVISION_INACTIVE,
        parent=head.id,
    )
    db_session.commit()

    activate_entity_graph_revision(
        db_session,
        revision_id=pending.id,
        tenant_id=project.tenant_id,
        force=True,
    )
    db_session.commit()

    assert (
        entity_graph_revision_chain_depth(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        == REVISION_CHAIN_CHECKPOINT_DEPTH - 1
    )
    db_session.refresh(project)
    active = db_session.get(EntityGraphRevision, project.active_entity_graph_revision_id)
    assert active is not None
    assert active.source_kind != "checkpoint"


def test_checkpoint_activation_does_not_recurse(
    db_session: Session,
    project: Project,
) -> None:
    """The checkpoint activates through this same path; the guard stops it.

    Without the source-kind check the checkpoint would see a deep chain, take
    another checkpoint, and recurse until the stack gave out.
    """

    head = _chain(db_session, project, length=REVISION_CHAIN_CHECKPOINT_DEPTH)
    pending = _revision(
        db_session,
        project,
        number=REVISION_CHAIN_CHECKPOINT_DEPTH + 1,
        status=GRAPH_REVISION_INACTIVE,
        parent=head.id,
    )
    db_session.commit()

    activate_entity_graph_revision(
        db_session,
        revision_id=pending.id,
        tenant_id=project.tenant_id,
        force=True,
    )
    db_session.commit()

    checkpoints = db_session.exec(
        select(EntityGraphRevision).where(
            EntityGraphRevision.project_id == project.id,
            EntityGraphRevision.source_kind == "checkpoint",
        )
    ).all()
    assert len(checkpoints) == 1


def _chain(db_session: Session, project: Project, *, length: int) -> EntityGraphRevision:
    parent_id: uuid.UUID | None = None
    head: EntityGraphRevision | None = None
    for number in range(1, length + 1):
        head = _revision(
            db_session,
            project,
            number=number,
            status=GRAPH_REVISION_ACTIVE if number == length else GRAPH_REVISION_INACTIVE,
            parent=parent_id,
        )
        parent_id = head.id
    assert head is not None
    project.active_entity_graph_revision_id = head.id
    db_session.add(project)
    db_session.flush()
    return head


def _revision(
    db_session: Session,
    project: Project,
    *,
    number: int,
    status: str,
    parent: uuid.UUID | None,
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


def _merged_pair(
    db_session: Session,
    project: Project,
    revision: EntityGraphRevision,
) -> tuple[Entity, Entity]:
    made = []
    for _ in range(2):
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name=f"Org {uuid.uuid4()}",
        )
        db_session.add(entity)
        made.append(entity)
    db_session.flush()
    canonical, member = made
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=canonical.id,
            member_entity_id=member.id,
            membership_status="merged",
        )
    )
    db_session.flush()
    return canonical, member
