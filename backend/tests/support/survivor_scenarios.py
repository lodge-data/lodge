"""Builders for the derived-survivor tests: a survivor, members, merges and splits."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution import ensure_baseline_entity_graph_revision
from backend.modules.ontology.identity_resolution.revisions.revision_read_model import (
    drop_read_model_temp_tables,
    stage_read_model_membership_tables,
)
from backend.modules.ontology.identity_resolution.revisions.revision_read_model_apply import (
    apply_read_model,
)
from backend.modules.ontology.resolution.decision_activation import apply_accepted_decisions
from backend.modules.ontology.resolution.decision_repair import repair_accepted_decision
from backend.tests.support.database_roles import system_scope
from backend.tests.support.guest_access import owner_role


@dataclass
class Member:
    properties: dict = field(default_factory=dict)
    aliases: list[str] = field(default_factory=list)


@dataclass
class Scenario:
    survivor: Entity
    members: list[Entity]
    decisions: list[EntityResolutionDecision]


def new_entity(
    session: Session,
    project: Project,
    name: str,
    *,
    number: int,
    properties: dict | None = None,
    aliases: list[str] | None = None,
    mention_count: int = 1,
) -> Entity:
    entity = Entity(
        id=uuid.UUID(int=number),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name=name,
        aliases=list(aliases or []),
        properties=dict(properties or {}),
        mention_count=mention_count,
        source_documents=[],
        context_summary=name,
    )
    session.add(entity)
    session.flush()
    return entity


def new_decision(
    session: Session, project: Project, keeper: Entity, retired: Entity
) -> EntityResolutionDecision:
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=keeper.entity_type,
        pair_key=":".join(sorted((str(keeper.id), str(retired.id)))),
        source_entity_id=keeper.id,
        candidate_entity_id=retired.id,
        source_entity_snapshot={"id": str(keeper.id)},
        candidate_entity_snapshot={"id": str(retired.id)},
        source_kind="test",
        evidence_label="same_entity",
        evidence_value="1",
        status=RESOLUTION_DECISION_ACCEPTED,
        protected=True,
        winner_entity_id=keeper.id,
        retired_entity_id=retired.id,
        resolved_outcome="same_entity",
        resolution_disposition="manual",
    )
    session.add(decision)
    session.flush()
    return decision


def build_scenario(
    session: Session,
    project: Project,
    survivor: Member,
    members: list[Member],
    *,
    base: int = 1000,
) -> Scenario:
    """A survivor and members whose ids sort in the order given."""

    keeper = new_entity(
        session,
        project,
        f"Survivor {base}",
        number=base,
        properties=survivor.properties,
        aliases=survivor.aliases,
        mention_count=50,
    )
    retired = [
        new_entity(
            session,
            project,
            f"Member {index}",
            number=base + index,
            properties=member.properties,
            aliases=member.aliases,
        )
        for index, member in enumerate(members, start=1)
    ]
    decisions = [new_decision(session, project, keeper, member) for member in retired]
    return Scenario(keeper, retired, decisions)


def merge_all(
    session: Session, project: Project, decisions: list[EntityResolutionDecision]
) -> None:
    ensure_baseline_entity_graph_revision(
        session, tenant_id=project.tenant_id, project_id=project.id
    )
    with system_scope(session):
        apply_accepted_decisions(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            decision_ids=[decision.id for decision in decisions],
            actor_id=None,
            label="test merge",
        )
    session.flush()


def split_off(session: Session, project: Project, decision: EntityResolutionDecision) -> None:
    with system_scope(session):
        repair_accepted_decision(
            session,
            decision_id=decision.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=None,
            note="different organizations",
        )
    session.flush()


def stored_row(session: Session, entity: Entity) -> dict:
    """The stored row as a reader of the entity sees it, aliases as a set."""

    session.expire_all()
    with owner_role(session):
        row = session.execute(
            text(
                "SELECT properties, aliases, archived_at IS NOT NULL AS archived, "
                "archived_reason, fold_provenance FROM entities WHERE id = :id"
            ),
            {"id": entity.id},
        ).one()
    return {
        "properties": row.properties,
        "aliases": set(row.aliases),
        "archived": row.archived,
        "reason": row.archived_reason,
        "provenance": row.fold_provenance,
    }


def reapply_from_scratch(session: Session, project: Project) -> None:
    """Rewrite the read model for the active revision as a first activation would."""

    from backend.models.projects.projects import Project as ProjectModel

    session.expire_all()
    fresh = session.get(ProjectModel, project.id)
    assert fresh is not None and fresh.active_entity_graph_revision_id is not None

    revision = session.get(EntityGraphRevision, fresh.active_entity_graph_revision_id)
    assert revision is not None
    with system_scope(session):
        staging = stage_read_model_membership_tables(
            session, revision=revision, previous_revision_id=None
        )
        try:
            apply_read_model(session, staging=staging, actor_id=revision.activated_by)
        finally:
            drop_read_model_temp_tables(session)
    session.flush()


def profile_of(session: Session, entity: Entity) -> EntityProfile:
    session.expire_all()
    with owner_role(session):
        return session.exec(select(EntityProfile).where(EntityProfile.entity_id == entity.id)).one()
