"""Training-ready export of reviewed entity-resolution outcomes."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator, Mapping

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlmodel import Session, col, select

from backend.api.admin_entity.resolution_run_cross_project import (
    cross_project_target,
    readable_decisions,
)
from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution_constants import CROSS_PROJECT_LINK_SOURCE_KIND
from backend.models.knowledge.ontology_graph_fact_proposals import (
    GRAPH_FACT_KIND_RELATIONSHIP,
    OntologyGraphFactProposal,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.identity_resolution.decision_result_access import (
    require_decision_model_reads,
    require_proposal_model_reads,
)
from backend.modules.ontology.identity_resolution.model_result_origin import public_result_metadata
from backend.modules.permissions.data_access.export_admission import (
    require_complete_batch_export,
)

router = APIRouter(
    prefix="/admin/entity-resolution-decisions",
    tags=["admin", "ontology"],
)

M3_POLICY_VERSION = "m3_identity_ontology_policy.v3"


@router.get("/corrections/export")
def export_resolution_corrections(
    project_id: uuid.UUID = Query(),
    corrected_only: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> StreamingResponse:
    """Stream reviewed resolution outcomes as training JSONL.

    Every line carries complete entity snapshots, so every entity it names must
    be exportable. The whole population is checked before the first byte; a
    restriction that appears while streaming aborts the transfer rather than
    leaving lines out.
    """
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.identity_resolution.read")
        project = verify_project_access(session, project_id, user)
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        scoped_tenant_id = project.tenant_id or tenant_id
    for _rows, entity_ids, decisions in _correction_pages(
        project_id=project_id, tenant_id=scoped_tenant_id, corrected_only=corrected_only, user=user
    ):
        _require_exportable(project_id, entity_ids)
        _require_model_export(decisions, user=user)

    filename = f"resolution-corrections-{project_id}.jsonl"
    return StreamingResponse(
        _iter_corrections(
            project_id=project_id,
            tenant_id=scoped_tenant_id,
            corrected_only=corrected_only,
            user=user,
        ),
        media_type="application/x-ndjson",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


class CorrectionExportRevoked(RuntimeError):
    """An entity became unexportable mid-stream; the transfer must not complete."""


def _require_exportable(project_id: uuid.UUID, entity_ids: set[uuid.UUID]) -> None:
    if not entity_ids:
        return
    with get_session() as session:
        require_complete_batch_export(session, project_id, AssetKind.ENTITY, sorted(entity_ids))


def _require_model_export(decisions: list[EntityResolutionDecision], *, user: AuthUser) -> None:
    with get_session() as session:
        require_decision_model_reads(session, decisions, user=user, operation="export")


def _iter_corrections(
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    corrected_only: bool,
    user: AuthUser,
) -> Iterator[str]:
    for lines, entity_ids, decisions in _correction_pages(
        project_id=project_id, tenant_id=tenant_id, corrected_only=corrected_only, user=user
    ):
        try:
            _require_exportable(project_id, entity_ids)
            _require_model_export(decisions, user=user)
        except HTTPException as exc:
            raise CorrectionExportRevoked("Export access changed during the transfer") from exc
        yield from lines


def _correction_pages(
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    corrected_only: bool,
    user: AuthUser,
) -> Iterator[tuple[list[str], set[uuid.UUID], list[EntityResolutionDecision]]]:
    """Pages of serialized lines with the entities each page discloses."""
    yield from _decision_pages(
        project_id=project_id, tenant_id=tenant_id, corrected_only=corrected_only, user=user
    )
    yield from _specialization_pages(project_id=project_id, tenant_id=tenant_id, user=user)


def _decision_pages(
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    corrected_only: bool,
    user: AuthUser,
) -> Iterator[tuple[list[str], set[uuid.UUID], list[EntityResolutionDecision]]]:
    last_id: uuid.UUID | None = None
    while True:
        with get_session() as session:
            stmt = (
                select(EntityResolutionDecision)
                .where(col(EntityResolutionDecision.project_id) == project_id)
                .where(col(EntityResolutionDecision.resolved_outcome).is_not(None))
                .where(col(EntityResolutionDecision.predicted_outcome).is_not(None))
                .order_by(col(EntityResolutionDecision.id))
                .limit(1000)
            )
            if tenant_id is None:
                stmt = stmt.where(col(EntityResolutionDecision.tenant_id).is_(None))
            else:
                stmt = stmt.where(col(EntityResolutionDecision.tenant_id) == tenant_id)
            if corrected_only:
                stmt = stmt.where(
                    col(EntityResolutionDecision.resolution_disposition) == "corrected"
                )
            if last_id is not None:
                stmt = stmt.where(col(EntityResolutionDecision.id) > last_id)
            page = list(session.exec(stmt).all())
            rows = _exportable_cross_project_rows(session, page, user=user)
            require_decision_model_reads(session, rows, user=user, operation="export")
            entities = _decision_entities(
                session,
                rows=rows,
                project_id=project_id,
                tenant_id=tenant_id,
            )
        if not page:
            return
        lines = [
            json.dumps(_export_row(row, entities=entities), default=str, sort_keys=True) + "\n"
            for row in rows
        ]
        _require_model_export(rows, user=user)
        yield lines, _decision_entity_ids(rows), rows
        last_id = page[-1].id


def _exportable_cross_project_rows(
    session: Session, rows: list[EntityResolutionDecision], *, user: AuthUser
) -> list[EntityResolutionDecision]:
    """``rows`` without cross-project pairs the reader cannot read on the other side.

    A kept pair's other record is exported under the other project's export
    controls, so the line discloses nothing that project would refuse.
    """

    readable = readable_decisions(session, rows, user=user)
    by_project: dict[uuid.UUID, list[uuid.UUID]] = {}
    for row in readable:
        target = cross_project_target(
            row.source_kind, row.prediction_metadata or {}, row.candidate_entity_id
        )
        if target is not None and target[0] is not None and target[1] is not None:
            by_project.setdefault(target[0], []).append(target[1])
    for target_project_id, entity_ids in by_project.items():
        verify_project_export_controls(
            session,
            target_project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        require_complete_batch_export(session, target_project_id, AssetKind.ENTITY, entity_ids)
    return readable


def _specialization_pages(
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    user: AuthUser,
) -> Iterator[tuple[list[str], set[uuid.UUID], list[EntityResolutionDecision]]]:
    last_id: uuid.UUID | None = None
    while True:
        with get_session() as session:
            stmt = (
                select(OntologyGraphFactProposal)
                .where(col(OntologyGraphFactProposal.project_id) == project_id)
                .where(col(OntologyGraphFactProposal.fact_kind) == GRAPH_FACT_KIND_RELATIONSHIP)
                .where(col(OntologyGraphFactProposal.relationship_type) == "specialization_of")
                .where(
                    OntologyGraphFactProposal.review_policy["resolution_disposition"].as_string()
                    == "corrected"
                )
                .order_by(col(OntologyGraphFactProposal.id))
                .limit(1000)
            )
            if tenant_id is None:
                stmt = stmt.where(col(OntologyGraphFactProposal.tenant_id).is_(None))
            else:
                stmt = stmt.where(col(OntologyGraphFactProposal.tenant_id) == tenant_id)
            if last_id is not None:
                stmt = stmt.where(col(OntologyGraphFactProposal.id) > last_id)
            proposals = list(session.exec(stmt).all())
            decisions = require_proposal_model_reads(
                session, proposals, user=user, operation="export"
            )
            entity_ids = {
                entity_id
                for proposal in proposals
                for entity_id in (proposal.from_entity_id, proposal.to_entity_id)
                if entity_id is not None
            }
            entities = _load_entities(
                session,
                entity_ids=entity_ids,
                project_id=project_id,
                tenant_id=tenant_id,
            )
        if not proposals:
            return
        lines = []
        for proposal in proposals:
            if proposal.from_entity_id is None or proposal.to_entity_id is None:
                continue
            left_id, right_id = sorted((proposal.from_entity_id, proposal.to_entity_id), key=str)
            left = entities.get(left_id)
            right = entities.get(right_id)
            if left is None or right is None:
                continue
            row = _export_specialization_correction(proposal, left=left, right=right)
            lines.append(json.dumps(row, default=str, sort_keys=True) + "\n")
        _require_model_export(decisions, user=user)
        yield lines, entity_ids, decisions
        last_id = proposals[-1].id


def _entity_snapshot(entity: Entity) -> dict:
    return {
        "id": str(entity.id),
        "entity_type": entity.entity_type,
        "canonical_name": entity.canonical_name,
        "aliases": list(entity.aliases or []),
        "properties": dict(entity.properties or {}),
        "mention_count": entity.mention_count,
        "source_documents": [str(value) for value in entity.source_documents or []],
        "context_summary": entity.context_summary or "",
        "source_asset_kind": entity.source_asset_kind,
        "source_asset_id": (
            str(entity.source_asset_id) if entity.source_asset_id is not None else None
        ),
        "source_locator": dict(entity.source_locator or {}),
    }


def _decision_entities(
    session: Session,
    *,
    rows: list[EntityResolutionDecision],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[uuid.UUID, Entity]:
    entities = _load_entities(
        session, entity_ids=_decision_entity_ids(rows), project_id=project_id, tenant_id=tenant_id
    )
    targets: dict[uuid.UUID, set[uuid.UUID]] = {}
    for row in rows:
        target = cross_project_target(
            row.source_kind, row.prediction_metadata, row.candidate_entity_id
        )
        if target is not None and target[0] is not None and target[1] is not None:
            targets.setdefault(target[0], set()).add(target[1])
    for owner, ids in targets.items():
        with owner_main_scope(owner, session):
            entities.update(
                _load_entities(session, entity_ids=ids, project_id=owner, tenant_id=tenant_id)
            )
    return entities


def _decision_entity_ids(rows: list[EntityResolutionDecision]) -> set[uuid.UUID]:
    """Every entity a decision line names, by snapshot id or stored reference."""
    return {
        entity_id
        for row in rows
        for entity_id in (
            _snapshot_entity_id(row.source_entity_snapshot, row.source_entity_id),
            _snapshot_entity_id(row.candidate_entity_snapshot, row.candidate_entity_id),
            row.source_entity_id,
            row.candidate_entity_id,
        )
        if entity_id is not None
    }


def _load_entities(
    session: Session,
    *,
    entity_ids: set[uuid.UUID],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[uuid.UUID, Entity]:
    if not entity_ids:
        return {}
    stmt = (
        select(Entity)
        .where(col(Entity.id).in_(entity_ids))
        .where(col(Entity.project_id) == project_id)
    )
    if tenant_id is None:
        stmt = stmt.where(col(Entity.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(Entity.tenant_id) == tenant_id)
    return {entity.id: entity for entity in session.exec(stmt).all()}


def _snapshot_entity_id(
    snapshot: Mapping[str, object] | None,
    fallback: uuid.UUID | None,
) -> uuid.UUID | None:
    raw_id = (snapshot or {}).get("id")
    if raw_id is None:
        return fallback
    try:
        return uuid.UUID(str(raw_id))
    except (TypeError, ValueError, AttributeError):
        return fallback


def _enriched_snapshot(
    snapshot: Mapping[str, object] | None,
    *,
    entity: Entity | None,
) -> dict:
    stored = dict(snapshot or {})
    if entity is None:
        return stored
    current = _entity_snapshot(entity)
    for key in (
        "context_summary",
        "properties",
        "source_documents",
        "source_asset_kind",
        "source_asset_id",
        "source_locator",
    ):
        if stored.get(key) in (None, "", [], {}):
            stored[key] = current[key]
    return stored


def _export_specialization_correction(
    proposal: OntologyGraphFactProposal,
    *,
    left: Entity,
    right: Entity,
) -> dict:
    left, right = sorted((left, right), key=lambda entity: str(entity.id))
    predicted_outcome = (
        "specialization_left_to_right"
        if proposal.from_entity_id == left.id
        else "specialization_right_to_left"
    )
    resolved_outcome = str((proposal.review_policy or {}).get("resolved_outcome") or "distinct")
    return {
        "schema": "lodge.training.m3.operator_repair_gold.v1",
        "policy_version": M3_POLICY_VERSION,
        "decision_id": str(proposal.id),
        "project_id": str(proposal.project_id),
        "pair_key": f"{left.id}:{right.id}",
        "entity_type": left.entity_type if left.entity_type == right.entity_type else "*",
        "left": _entity_snapshot(left),
        "right": _entity_snapshot(right),
        "predicted_outcome": predicted_outcome,
        "predicted_confidence": proposal.confidence,
        "prediction_metadata": {
            "proposal_id": str(proposal.id),
            "review_policy": dict(proposal.review_policy or {}),
            "proposed_payload": dict(proposal.proposed_payload or {}),
        },
        "resolved_outcome": resolved_outcome,
        "outcome": resolved_outcome,
        "label": resolved_outcome,
        "label_source": "operator_repair",
        "resolution_disposition": "corrected",
        "corrected": True,
        "decision_note": proposal.decision_note,
        "source_kind": "learned_specialization",
        "decided_by": str(proposal.decided_by) if proposal.decided_by else None,
        "decided_at": proposal.decided_at.isoformat() if proposal.decided_at else None,
        "provenance": {
            "project_id": str(proposal.project_id),
            "decision_id": str(proposal.id),
            "decided_by_operator": proposal.decided_by is not None,
            "decided_at": proposal.decided_at.isoformat() if proposal.decided_at else None,
            "decision_note": proposal.decision_note,
            "label_source": "operator_repair",
        },
    }


def _export_row(
    row: EntityResolutionDecision,
    *,
    entities: Mapping[uuid.UUID, Entity] | None = None,
) -> dict:
    entities = entities or {}
    source_id = _snapshot_entity_id(row.source_entity_snapshot, row.source_entity_id)
    candidate_id = _snapshot_entity_id(
        row.candidate_entity_snapshot,
        row.candidate_entity_id,
    )
    if row.source_kind == CROSS_PROJECT_LINK_SOURCE_KIND:
        if (
            row.source_entity_id is None
            or row.candidate_entity_id is None
            or row.source_entity_id not in entities
            or row.candidate_entity_id not in entities
        ):
            raise CorrectionExportRevoked("A matched record is no longer available for export")
        left = _entity_snapshot(entities[row.source_entity_id])
        right = _entity_snapshot(entities[row.candidate_entity_id])
    else:
        left = _enriched_snapshot(
            row.source_entity_snapshot, entity=entities.get(source_id) if source_id else None
        )
        right = _enriched_snapshot(
            row.candidate_entity_snapshot,
            entity=entities.get(candidate_id) if candidate_id else None,
        )
    return {
        "schema": "lodge.training.m3.operator_repair_gold.v1",
        "policy_version": M3_POLICY_VERSION,
        "decision_id": str(row.id),
        "project_id": str(row.project_id),
        "pair_key": row.pair_key,
        "entity_type": row.entity_type_name,
        "left": left,
        "right": right,
        "predicted_outcome": row.predicted_outcome,
        "predicted_confidence": row.predicted_confidence,
        "prediction_metadata": public_result_metadata(row.prediction_metadata),
        "resolved_outcome": row.resolved_outcome,
        "outcome": row.resolved_outcome,
        "label": row.resolved_outcome,
        "label_source": "operator_repair",
        "resolution_disposition": row.resolution_disposition,
        "corrected": row.resolution_disposition == "corrected",
        "decision_note": row.decision_note,
        "source_kind": row.source_kind,
        "decided_by": str(row.decided_by) if row.decided_by else None,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "provenance": {
            "project_id": str(row.project_id),
            "decision_id": str(row.id),
            "decided_by_operator": row.decided_by is not None,
            "decided_at": row.decided_at.isoformat() if row.decided_at else None,
            "decision_note": row.decision_note,
            "label_source": "operator_repair",
        },
    }


__all__ = ["router"]
