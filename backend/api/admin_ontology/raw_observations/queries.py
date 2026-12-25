"""Shared filters, sampling, and mutation helpers over ``ontology_raw_observations``.

These are the pieces every route handler in this package composes: tenant
scoping, the windowed sample query, the group-resolve UPDATE, and the
vocabulary-decision audit trail.
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from sqlmodel import Session, col

from backend.api.admin_ontology.completeness.queries import _project_tenant_filter
from backend.api.admin_ontology.raw_observations.models import RawObservationGroupRef
from backend.models.base import utcnow
from backend.models.knowledge.ontology_resolution_observations import (
    RESOLUTION_RESOLVED,
    RESOLUTION_UNRESOLVED,
    OntologyRawObservation,
)
from backend.models.projects.projects import Project

# Kinds whose canonical binding lives on canonical_relationship_type; every
# other kind binds to canonical_entity_type. Parse and binding failures follow
# the side of the pipeline that parked them (records -> entity, relations -> edge).
RELATIONSHIP_OBSERVATION_KINDS = (
    "relationship_type",
    "relation_parse_failure",
    "relation_predicate_unresolved",
)

# The kinds the Unbound Types queue counts for its badge: unresolved type
# surfaces plus parked parse-failure and relation-binding-failure payloads.
# entity_property observations are field-level evidence, not a type queue,
# so they stay out of the badge.
UNBOUND_TYPE_KINDS = (
    "entity_type",
    "relationship_type",
    "record_parse_failure",
    "relation_parse_failure",
    "relation_predicate_unresolved",
    "relation_endpoint_unbound",
    "entity_property",
    "relationship_property",
)

DISMISSED_TARGET_KIND = "dismissed"

_MAX_SAMPLES_PER_GROUP = 3
# Rows scanned per group when collecting samples. Contexts can be empty on
# some rows, so a few extra rows are fetched to fill three non-empty samples.
_SAMPLE_ROWS_PER_GROUP = 8


def _base_filters(stmt: sa.sql.Select, *, project: Project) -> sa.sql.Select:
    stmt = stmt.where(col(OntologyRawObservation.project_id) == project.id)
    return _project_tenant_filter(stmt, OntologyRawObservation, project.tenant_id)


def _group_samples(
    session: Session,
    *,
    project: Project,
    status: str,
    group_keys: list[tuple[str, str]],
) -> dict[tuple[str, str], tuple[list[str], list[uuid.UUID]]]:
    """Up to three newest non-empty contexts + distinct source assets per group.

    One statement for all groups: a ROW_NUMBER window partitioned by the
    group key keeps the scan bounded regardless of group size.
    """

    if not group_keys:
        return {}
    row_number = (
        sa.func.row_number()
        .over(
            partition_by=(
                col(OntologyRawObservation.observation_kind),
                col(OntologyRawObservation.normalized_name),
            ),
            order_by=col(OntologyRawObservation.created_at).desc(),
        )
        .label("rn")
    )
    inner = sa.select(
        col(OntologyRawObservation.observation_kind).label("observation_kind"),
        col(OntologyRawObservation.normalized_name).label("normalized_name"),
        col(OntologyRawObservation.context).label("context"),
        col(OntologyRawObservation.source_asset_id).label("source_asset_id"),
        row_number,
    ).where(
        sa.tuple_(
            col(OntologyRawObservation.observation_kind),
            col(OntologyRawObservation.normalized_name),
        ).in_(group_keys),
        col(OntologyRawObservation.resolution_status) == status,
    )
    inner = _base_filters(inner, project=project)
    ranked = inner.subquery()
    rows = session.execute(
        sa.select(
            ranked.c.observation_kind,
            ranked.c.normalized_name,
            ranked.c.context,
            ranked.c.source_asset_id,
        )
        .where(ranked.c.rn <= _SAMPLE_ROWS_PER_GROUP)
        .order_by(ranked.c.observation_kind, ranked.c.normalized_name, ranked.c.rn)
    ).all()

    samples: dict[tuple[str, str], tuple[list[str], list[uuid.UUID]]] = {}
    for kind, name, context, source_asset_id in rows:
        contexts, sources = samples.setdefault((kind, name), ([], []))
        cleaned = (context or "").strip()
        if cleaned and cleaned not in contexts and len(contexts) < _MAX_SAMPLES_PER_GROUP:
            contexts.append(cleaned)
        if source_asset_id not in sources and len(sources) < _MAX_SAMPLES_PER_GROUP:
            sources.append(source_asset_id)
    return samples


def _resolve_group(
    session: Session,
    *,
    project: Project,
    ref: RawObservationGroupRef,
    values: dict[str, object],
) -> int:
    """Mark every unresolved row in the group resolved with ``values``."""

    stmt = (
        sa.update(OntologyRawObservation)
        .where(
            col(OntologyRawObservation.project_id) == project.id,
            col(OntologyRawObservation.observation_kind) == ref.observation_kind,
            col(OntologyRawObservation.normalized_name) == ref.normalized_name,
            col(OntologyRawObservation.resolution_status) == RESOLUTION_UNRESOLVED,
        )
        .values(
            resolution_status=RESOLUTION_RESOLVED,
            updated_at=utcnow(),
            **values,
        )
    )
    tenant_col = col(OntologyRawObservation.tenant_id)
    if project.tenant_id is None:
        stmt = stmt.where(tenant_col.is_(None))
    else:
        stmt = stmt.where(sa.or_(tenant_col == project.tenant_id, tenant_col.is_(None)))
    result = session.execute(stmt)
    return int(getattr(result, "rowcount", 0) or 0)


def _tenant_scoped_observations(project: Project):
    stmt = sa.select(OntologyRawObservation).where(
        col(OntologyRawObservation.project_id) == project.id
    )
    tenant_col = col(OntologyRawObservation.tenant_id)
    if project.tenant_id is None:
        return stmt.where(tenant_col.is_(None))
    return stmt.where(sa.or_(tenant_col == project.tenant_id, tenant_col.is_(None)))


def _record_vocabulary_decision(
    session: Session,
    *,
    project: Project,
    ref: RawObservationGroupRef,
    decision: str,
    canonical_kind: str | None,
    canonical_name: str | None,
    decided_by: uuid.UUID | None,
) -> None:
    """Append the operator's decision with the resolver's candidates at
    decision time - the training set for a learned binder (observation rows
    churn on re-extraction, so labels cannot live there)."""

    from backend.models.knowledge.ontology_vocabulary_decisions import (
        OntologyVocabularyDecision,
    )

    counts_stmt = (
        sa.select(
            sa.func.count().label("observations"),
            sa.func.count(sa.distinct(col(OntologyRawObservation.source_asset_id))).label(
                "documents"
            ),
        )
        .select_from(OntologyRawObservation)
        .where(col(OntologyRawObservation.project_id) == project.id)
        .where(col(OntologyRawObservation.observation_kind) == ref.observation_kind)
        .where(col(OntologyRawObservation.normalized_name) == ref.normalized_name)
    )
    tenant_col = col(OntologyRawObservation.tenant_id)
    if project.tenant_id is None:
        counts_stmt = counts_stmt.where(tenant_col.is_(None))
    else:
        counts_stmt = counts_stmt.where(
            sa.or_(tenant_col == project.tenant_id, tenant_col.is_(None))
        )
    counts = session.execute(counts_stmt).one()
    rows = session.scalars(
        _tenant_scoped_observations(project)
        .where(col(OntologyRawObservation.observation_kind) == ref.observation_kind)
        .where(col(OntologyRawObservation.normalized_name) == ref.normalized_name)
        .order_by(col(OntologyRawObservation.created_at))
        .limit(3)
    ).all()
    if not rows:
        return
    representative = rows[0]
    contexts = [str(row.context or "")[:500] for row in rows if row.context]
    session.add(
        OntologyVocabularyDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            decision=decision,
            observation_kind=ref.observation_kind,
            surface_raw=str(representative.raw_name or "")[:512],
            surface_normalized=ref.normalized_name[:512],
            canonical_kind=canonical_kind,
            canonical_name=canonical_name,
            observation_count=int(counts.observations),
            document_count=int(counts.documents),
            candidate_summary=list(representative.candidate_summary or [])[:10],
            sample_contexts=contexts,
            extractor=dict(representative.extractor or {}),
            decided_by=decided_by,
        )
    )
