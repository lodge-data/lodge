"""Completed card context, shared only while the project remains caller-invariant.

Data freshness is explicit (the brief's ``as_of``), independent of authorization.
Every hit rechecks the policy-owned caller-invariance proof across all entity
types and relationships. Restricted projects always use the governed live read.
Snapshots are durable and replaced atomically, so an unvisited card does not
depend on a warm browser or Redis. A card is rebuilt only when what it read
changes (``insights/freshness.py``); its score trend, which the hourly scorer
writes outside the data version, is read live with every hit.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_brief_snapshots import EntityBriefSnapshot
from backend.models.projects.projects import Project
from backend.modules.ontology.insights.service import brief_score_trend
from backend.modules.ontology.read_cache.fence import read_fence
from backend.modules.ontology.read_cache.identity import request_identity

SURFACE = "network.entity_brief.completed_refresh"
# A completed refresh intentionally survives ordinary data writes. Its format
# version never substitutes for the current policy proof on every read.
FORMAT = "entity-brief-completed-v3"


@dataclass(frozen=True)
class BriefRequest:
    score_property: str | None
    signal_days: int
    glance_properties: tuple[str, ...]

    def identity(self, entity_id: uuid.UUID, project: Project) -> str:
        return request_identity(
            surface=SURFACE,
            project_id=project.id,
            tenant_id=project.tenant_id,
            branch_id=current_project_branch_id(),
            capability_class=(),
            spec={
                "format": FORMAT,
                "entity_id": str(entity_id),
                "score_property": self.score_property,
                "signal_days": self.signal_days,
                "glance_properties": self.glance_properties,
            },
        )


def caller_invariant(session: Session, project_id: uuid.UUID) -> bool:
    # All types: a subject, nearby hit or named signal may have another type.
    return read_fence(
        session, project_id=project_id, entity_type=None, relationships=True
    ).invariant


def snapshot_query(*, entity: Entity, project: Project, request: BriefRequest):
    return (
        select(EntityBriefSnapshot)
        .where(col(EntityBriefSnapshot.request_key) == request.identity(entity.id, project))
        .where(col(EntityBriefSnapshot.entity_id) == entity.id)
        .where(col(EntityBriefSnapshot.project_id) == project.id)
        .where(col(EntityBriefSnapshot.tenant_id) == project.tenant_id)
        .where(owned_by_clause(EntityBriefSnapshot, current_project_branch_id()))
    )


def read_prepared_brief(
    session: Session, *, entity: Entity, project: Project, request: BriefRequest
) -> dict[str, Any] | None:
    if not settings.read_cache_enabled:
        return None
    snapshot = session.exec(
        snapshot_query(entity=entity, project=project, request=request)
    ).one_or_none()
    if snapshot is None or not caller_invariant(session, project.id):
        return None
    return {
        **snapshot.payload,
        "trend": brief_score_trend(session, entity=entity, now=datetime.now(timezone.utc)),
        "completed_refresh": True,
    }
