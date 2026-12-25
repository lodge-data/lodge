"""Retracting a decision must retract the merge it made.

A revision inherits its parent's memberships. Without a status re-check the
inheritance is unconditional, so a decision returned to 'proposed' leaves the
query that builds new revisions while its merge rides the parent chain into
every descendant -- the retraction changes nothing anyone can observe.

On the archive corpus 4,798 sub-floor merges were retracted by an auto-merge
confidence floor and still arrived in the live graph, because rev77 inherited
them from rev76 from rev75, all the way back to the revision that made them.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_PROPOSED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    create_entity_graph_revision,
)

pytestmark = pytest.mark.unit


def _entity(project: Project, name: str) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name=name,
    )


def _decision(project: Project, keeper: Entity, retired: Entity, status: str):
    return EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        pair_key=f"{min(str(keeper.id), str(retired.id))}:{max(str(keeper.id), str(retired.id))}",
        source_entity_id=keeper.id,
        candidate_entity_id=retired.id,
        winner_entity_id=keeper.id,
        retired_entity_id=retired.id,
        source_kind="learned_auto",
        evidence_label="test",
        evidence_value="test",
        status=status,
    )


def _seed(db_session: Session, project: Project, parent_status: str):
    """Parent revision holds keeper<-retired; a fresh accepted decision touches
    keeper so the compile expands around it and pulls the parent membership in.

    Expansion is what materialises inherited memberships: a revision with no
    affected entities inherits nothing, so the parent merge has to be reachable
    from something this compile actually decides.
    """

    keeper = _entity(project, "Keeper")
    retired = _entity(project, "Retired")
    third = _entity(project, "Third")
    db_session.add_all([keeper, retired, third])
    db_session.flush()

    parent_decision = _decision(project, keeper, retired, parent_status)
    fresh_decision = _decision(project, keeper, third, RESOLUTION_DECISION_ACCEPTED)
    db_session.add_all([parent_decision, fresh_decision])
    db_session.flush()

    parent = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="test",
        metadata_json={},
    )
    db_session.add(parent)
    db_session.flush()
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=parent.id,
            canonical_entity_id=keeper.id,
            member_entity_id=retired.id,
            membership_status="merged",
            source_decision_id=parent_decision.id,
        )
    )
    project.active_entity_graph_revision_id = parent.id
    db_session.add(project)
    db_session.commit()
    return keeper, retired, third, fresh_decision, parent.id


def _child_member_ids(db_session: Session, project: Project, exclude: uuid.UUID) -> set:
    revision = db_session.exec(
        select(EntityGraphRevision)
        .where(EntityGraphRevision.project_id == project.id)
        .where(EntityGraphRevision.id != exclude)
        .order_by(EntityGraphRevision.revision_number.desc())  # type: ignore[union-attr]
    ).first()
    assert revision is not None
    statement = text(
        "WITH RECURSIVE "
        + effective_revision_membership_cte(revision_param="revision_id")
        + " SELECT member_entity_id FROM effective_revision_memberships"
    )
    return {
        row.member_entity_id
        for row in db_session.execute(statement, {"revision_id": revision.id}).all()
    }


def test_an_accepted_parent_merge_is_still_inherited(db_session: Session, project: Project) -> None:
    keeper, retired, third, fresh, parent_id = _seed(
        db_session, project, RESOLUTION_DECISION_ACCEPTED
    )
    create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=[fresh.id],
    )
    db_session.commit()
    members = _child_member_ids(db_session, project, exclude=parent_id)
    assert retired.id in members, "an accepted merge must survive into the child"
    assert third.id in members


def test_a_retracted_parent_merge_is_not_inherited(db_session: Session, project: Project) -> None:
    """The point: proposed again means un-merged, in the graph too."""

    keeper, retired, third, fresh, parent_id = _seed(
        db_session, project, RESOLUTION_DECISION_PROPOSED
    )
    create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=[fresh.id],
    )
    db_session.commit()
    members = _child_member_ids(db_session, project, exclude=parent_id)
    assert retired.id not in members, "a retracted merge must not ride the parent chain"
    assert third.id in members, "the fresh accepted merge still applies"
