"""Rebind sweep: close the curation loop without new LLM spend.

Parked observations hold verbatim payloads precisely so a vocabulary fix can
recover them later. This sweep is that recovery:

Pass 1 (re-bind): re-run binding over unresolved observations WITHOUT the
embedding lane - a post-bind sweep should recover what the operator just
taught (exact/alias/string matching), never let the embedding threshold
sneak decisions in.

Pass 2 (project): resolved relation drops whose payload names both endpoint
entities become edges through ``project_relation_group`` - the SAME
net-polarity code and contribution keys as live extraction, so a later
re-extraction upserts instead of duplicating.

Triggered by operator actions (chained after bind/promote, or the manual
"Recover parked items" button) - vocabulary only changes through operators,
so there is nothing for a cron to notice.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_resolution_observations import (
    RESOLUTION_RESOLVED,
    RESOLUTION_UNRESOLVED,
    OntologyRawObservation,
)
from backend.modules.ontology.vocabulary_resolution.service import (
    ResolutionResult,
    resolve_relationship_surface,
)

# ONLY predicate-unresolved drops: endpoint-unbound rows can never project
# from a sweep (their parked problem is the missing entity, not the
# predicate), so rebinding them would silently drain their triage group.
REBIND_KINDS = ("relation_predicate_unresolved",)

OUTCOME_PROJECTED = "projected"
OUTCOME_MISSING_ENDPOINT = "skipped_missing_endpoint"
OUTCOME_PAYLOAD_INSUFFICIENT = "skipped_payload_insufficient"
OUTCOME_SELF_LOOP = "skipped_self_loop"


@dataclass
class RebindSweepReport:
    observations_scanned: int = 0
    rebound: int = 0
    edges_created: int = 0
    edges_flagged_review: int = 0
    denials_recorded: int = 0
    skipped_missing_endpoint: int = 0
    skipped_payload_insufficient: int = 0
    skipped_self_loop: int = 0
    documents_touched: int = 0
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "observations_scanned": self.observations_scanned,
            "rebound": self.rebound,
            "edges_created": self.edges_created,
            "edges_flagged_review": self.edges_flagged_review,
            "denials_recorded": self.denials_recorded,
            "skipped_missing_endpoint": self.skipped_missing_endpoint,
            "skipped_payload_insufficient": self.skipped_payload_insufficient,
            "skipped_self_loop": self.skipped_self_loop,
            "documents_touched": self.documents_touched,
            "notes": self.notes,
        }


def run_rebind_sweep(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> RebindSweepReport:
    """Re-bind unresolved relation drops, then project the recoverable ones."""

    report = RebindSweepReport()

    stmt = select(OntologyRawObservation).where(
        col(OntologyRawObservation.project_id) == project_id,
        col(OntologyRawObservation.observation_kind).in_(REBIND_KINDS),
        col(OntologyRawObservation.projected_at).is_(None),
    )
    from sqlalchemy import or_ as sa_or

    tenant_col = col(OntologyRawObservation.tenant_id)
    if tenant_id is None:
        stmt = stmt.where(tenant_col.is_(None))
    else:
        # Legacy NULL-tenant rows belong to the project too (same convention
        # as the queue's _base_filters, so bind and sweep see the same rows).
        stmt = stmt.where(sa_or(tenant_col == tenant_id, tenant_col.is_(None)))
    observations = list(session.scalars(stmt))
    report.observations_scanned = len(observations)
    if not observations:
        return report

    # Pass 1: resolve predicates for still-unresolved rows (no embedding
    # lane). Parked drops repeat the same few surfaces heavily, so memoize by
    # (predicate, endpoint types) - one defs scan per distinct surface instead
    # of per row.
    resolution_cache: dict[tuple[str, str | None, str | None], ResolutionResult] = {}
    for observation in observations:
        if observation.resolution_status != RESOLUTION_UNRESOLVED:
            continue
        payload = observation.raw_value or {}
        predicate = str(payload.get("predicate") or observation.raw_name or "")
        cache_key = (
            predicate,
            payload.get("subject_entity_type"),
            payload.get("object_entity_type"),
        )
        resolution = resolution_cache.get(cache_key)
        if resolution is None:
            resolution = resolve_relationship_surface(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                raw_predicate=predicate,
                from_entity_type=payload.get("subject_entity_type"),
                to_entity_type=payload.get("object_entity_type"),
                embedding=None,
            )
            resolution_cache[cache_key] = resolution
        if resolution.resolved and resolution.canonical_relationship_type:
            observation.resolution_status = RESOLUTION_RESOLVED
            observation.canonical_target_kind = "relationship_type"
            observation.canonical_relationship_type = resolution.canonical_relationship_type
            observation.extractor = {
                **(observation.extractor or {}),
                "rebound_by": "rebind_sweep",
            }
            session.add(observation)
            report.rebound += 1

    # Pass 2: project every resolved-but-unprojected drop whose payload names
    # both endpoints. Group per document so each document gets ONE recovery
    # projection run with the same projector/write-scope as extraction.
    projectable: dict[uuid.UUID, list[OntologyRawObservation]] = defaultdict(list)
    for observation in observations:
        if observation.resolution_status != RESOLUTION_RESOLVED:
            continue
        if not observation.canonical_relationship_type:
            continue
        if observation.source_asset_id is None:
            _mark(observation, OUTCOME_PAYLOAD_INSUFFICIENT, None)
            session.add(observation)
            report.skipped_payload_insufficient += 1
            continue
        projectable[observation.source_asset_id].append(observation)

    from backend.core.ontology.extraction.single_pass import project_relation_group
    from backend.modules.assets import AssetKind
    from backend.modules.ontology.document_entity_projection_runs import (
        document_entity_projector_id,
        document_entity_write_scope,
    )
    from backend.modules.ontology.projection.contract import (
        PROJECTION_RUN_STATUS_COMPLETED,
        complete_projection_run,
        start_projection_run,
    )

    for document_id, rows in projectable.items():
        run, envelope = start_projection_run(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            source_asset_kind=AssetKind.DOCUMENT,
            source_asset_id=document_id,
            trigger_kind="rebind_sweep",
            projector_id=document_entity_projector_id(document_id),
            write_scope=document_entity_write_scope(document_id),
        )
        run_created = 0
        run_flagged = 0
        run_denied = 0
        groups: dict[
            tuple[uuid.UUID, uuid.UUID, str],
            list[tuple[str, str, dict[str, Any] | None]],
        ] = {}
        group_rows: dict[tuple[uuid.UUID, uuid.UUID, str], list[OntologyRawObservation]] = {}
        for observation in rows:
            payload = observation.raw_value or {}
            subject_id = _uuid_or_none(payload.get("subject_entity_id"))
            object_id = _uuid_or_none(payload.get("object_entity_id"))
            if subject_id is None or object_id is None:
                _mark(observation, OUTCOME_PAYLOAD_INSUFFICIENT, run.id)
                session.add(observation)
                report.skipped_payload_insufficient += 1
                continue
            subject = session.get(Entity, subject_id)
            target = session.get(Entity, object_id)
            if (
                subject is None
                or target is None
                or subject.archived_at is not None
                or target.archived_at is not None
                or subject.project_id != project_id
                or target.project_id != project_id
            ):
                # Endpoint deleted/archived since parking: categorical skip,
                # not an error - a future re-extraction recreates it.
                _mark(observation, OUTCOME_MISSING_ENDPOINT, run.id)
                session.add(observation)
                report.skipped_missing_endpoint += 1
                continue
            if subject_id == object_id:
                _mark(observation, OUTCOME_SELF_LOOP, run.id)
                session.add(observation)
                report.skipped_self_loop += 1
                continue
            evidence_locator = payload.get("evidence_locator")
            if evidence_locator is not None and not isinstance(evidence_locator, dict):
                _mark(observation, OUTCOME_PAYLOAD_INSUFFICIENT, run.id)
                session.add(observation)
                report.skipped_payload_insufficient += 1
                continue
            key = (
                subject_id,
                object_id,
                str(observation.canonical_relationship_type),
            )
            groups.setdefault(key, []).append(
                (
                    str(payload.get("polarity") or "asserted"),
                    str(payload.get("evidence_context") or ""),
                    evidence_locator,
                )
            )
            group_rows.setdefault(key, []).append(observation)
        for (from_id, to_id, rel_type), items in groups.items():
            _edge, created, flagged, denied = project_relation_group(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                document_id=document_id,
                from_entity_id=from_id,
                to_entity_id=to_id,
                relationship_type=rel_type,
                items=items,
                projection_envelope=envelope,
            )
            run_created += created
            run_flagged += flagged
            run_denied += denied
            for observation in group_rows[(from_id, to_id, rel_type)]:
                _mark(observation, OUTCOME_PROJECTED, run.id)
                session.add(observation)
        report.edges_created += run_created
        report.edges_flagged_review += run_flagged
        report.denials_recorded += run_denied
        report.documents_touched += 1
        complete_projection_run(
            session,
            run,
            status=PROJECTION_RUN_STATUS_COMPLETED,
            metadata={
                "rebind_sweep": {
                    "edges_created": run_created,
                    "edges_flagged_review": run_flagged,
                    "denials_recorded": run_denied,
                }
            },
        )
    session.flush()
    return report


def _mark(
    observation: OntologyRawObservation,
    outcome: str,
    run_id: uuid.UUID | None,
) -> None:
    observation.projected_at = utcnow()
    observation.projection_outcome = outcome
    observation.recovered_projection_run_id = run_id


def _uuid_or_none(value: object) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


__all__ = ["REBIND_KINDS", "RebindSweepReport", "run_rebind_sweep"]
