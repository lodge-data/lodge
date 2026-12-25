"""Batch application for validated review-package action rows."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionCandidate,
)
from backend.modules.ontology.cross_project_resolution.decision_guard import refuse_batch_review
from backend.modules.ontology.identity_resolution.review_action_conflicts import (
    rows_touching_retired_entities,
)
from backend.modules.ontology.resolution.decision_activation import apply_accepted_decisions
from backend.modules.ontology.resolution.decisions import (
    accept_decision,
    finalize_insufficient_context,
    reject_decision,
)

VALID_REVIEW_ACTIONS = {"accept_decision", "reject_decision"}
MAX_REVIEW_ACTION_BATCH_ROWS = 1000
DEFAULT_REVIEW_ACTION_PLAN_LIMIT = 1000
DEFAULT_MODEL_PACKAGE_ID = "lodge-model-review-compression"


@dataclass
class ReviewActionImportResult:
    applied: bool
    stats: dict[str, int]
    batch_id: str | None = None
    action_plan_path: str | None = None
    action_plan_sha256: str | None = None
    errors: list[dict[str, Any]] = field(default_factory=list)

    @property
    def verdict(self) -> str:
        if self.errors:
            return "fail"
        return "applied" if self.applied else "dry_run_pass"

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": "lodge.identity_resolution.review_action_import.v1",
            "created_at": datetime.now(UTC).isoformat(),
            "batch_id": self.batch_id,
            "action_plan": self.action_plan_path,
            "action_plan_sha256": self.action_plan_sha256,
            "applied": self.applied,
            "stats": self.stats,
            "errors": self.errors,
            "verdict": self.verdict,
        }


@dataclass
class ReviewActionPlanResult:
    package_id: str
    actions: list[dict[str, Any]]
    stats: dict[str, int]
    errors: list[dict[str, Any]] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": "lodge.identity_resolution.review_action_plan.v1",
            "created_at": datetime.now(UTC).isoformat(),
            "package_id": self.package_id,
            "actions": self.actions,
            "stats": self.stats,
            "errors": self.errors,
            "verdict": "ready" if not self.errors else "partial",
        }


def plan_review_action_rows_from_model_evidence(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type_name: str | None = None,
    package_id: str = DEFAULT_MODEL_PACKAGE_ID,
    limit: int = DEFAULT_REVIEW_ACTION_PLAN_LIMIT,
    min_merge_confidence: float = 0.995,
    min_distinct_confidence: float = 0.995,
) -> ReviewActionPlanResult:
    """Plan review actions from Lodge-owned adjudication/M3 candidate evidence.

    This is intentionally plan-only. The importer still validates every row and
    is the only path that mutates decisions.
    """

    capped_limit = max(1, min(limit, MAX_REVIEW_ACTION_BATCH_ROWS))
    stmt = (
        select(EntityResolutionCandidate, EntityResolutionDecision)
        .join(
            EntityResolutionDecision,
            col(EntityResolutionCandidate.decision_id) == col(EntityResolutionDecision.id),
        )
        .where(col(EntityResolutionCandidate.project_id) == project_id)
        .where(col(EntityResolutionCandidate.tenant_id) == tenant_id)
        .where(col(EntityResolutionDecision.project_id) == project_id)
        .where(col(EntityResolutionDecision.tenant_id) == tenant_id)
        .where(col(EntityResolutionCandidate.action) == RESOLUTION_CANDIDATE_REVIEW)
        .where(col(EntityResolutionDecision.status) == RESOLUTION_DECISION_PROPOSED)
        .order_by(col(EntityResolutionCandidate.score).desc())
        .limit(capped_limit)
    )
    if entity_type_name:
        stmt = stmt.where(col(EntityResolutionCandidate.entity_type_name) == entity_type_name)

    stats = {
        "considered": 0,
        "planned": 0,
        "accept_decision": 0,
        "reject_decision": 0,
        "skipped_missing_decision": 0,
        "skipped_missing_verdict": 0,
        "skipped_unsure": 0,
        "skipped_low_confidence": 0,
        "skipped_missing_keeper": 0,
    }
    actions: list[dict[str, Any]] = []
    seen_decisions: set[uuid.UUID] = set()

    for candidate, decision in session.exec(stmt):
        stats["considered"] += 1
        if decision.id is None or decision.id in seen_decisions:
            stats["skipped_missing_decision"] += 1
            continue
        seen_decisions.add(decision.id)
        verdict_payload = _model_verdict_payload(candidate.evidence or {})
        verdict = _model_verdict(verdict_payload)
        if verdict is None:
            stats["skipped_missing_verdict"] += 1
            continue
        if verdict == "unsure":
            stats["skipped_unsure"] += 1
            continue
        confidence = _model_confidence(verdict_payload)
        if confidence is None:
            stats["skipped_low_confidence"] += 1
            continue

        action = "accept_decision" if verdict == "merge" else "reject_decision"
        threshold = min_merge_confidence if action == "accept_decision" else min_distinct_confidence
        if confidence < threshold:
            stats["skipped_low_confidence"] += 1
            continue

        row: dict[str, Any] = {
            "package_id": package_id,
            "decision_id": str(decision.id),
            "action": action,
            "entity_type": decision.entity_type_name,
            "confidence": confidence,
            "rationale": _model_rationale(verdict_payload),
            "note": "planned from Lodge model adjudication evidence",
        }
        if action == "accept_decision":
            keeper_id = _keeper_entity_id(decision, verdict_payload)
            if keeper_id is None:
                stats["skipped_missing_keeper"] += 1
                continue
            row["keeper_entity_id"] = str(keeper_id)
        actions.append(row)
        stats["planned"] += 1
        stats[action] += 1

    return ReviewActionPlanResult(package_id=package_id, actions=actions, stats=stats)


def import_review_action_rows(
    session: Session,
    *,
    rows: list[dict[str, Any]],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None = None,
    apply: bool = False,
    batch_id: str | None = None,
    max_errors: int | None = 20,
    decided_via: str | None = None,
) -> ReviewActionImportResult:
    """Apply the rows with one graph revision only if every row validates.

    ``max_errors=None`` reports every invalid row. ``decided_via`` names the
    connection (an agent's API key) that decided for the actor.
    """
    if len(rows) > MAX_REVIEW_ACTION_BATCH_ROWS:
        return ReviewActionImportResult(
            applied=False,
            batch_id=batch_id,
            stats=_empty_stats(len(rows)),
            errors=[
                {
                    "line": None,
                    "error": (
                        f"review action batch has {len(rows)} rows; "
                        f"maximum is {MAX_REVIEW_ACTION_BATCH_ROWS}"
                    ),
                }
            ],
        )

    stats = _empty_stats(len(rows))
    errors: list[dict[str, Any]] = []
    seen_decision_ids: set[uuid.UUID] = set()
    validated: list[tuple[int, dict[str, Any], EntityResolutionDecision, uuid.UUID | None]] = []

    for line_number, row in enumerate(rows, 1):
        try:
            decision_id = _required_uuid(row, "decision_id")
            if decision_id in seen_decision_ids:
                raise ValueError(f"duplicate decision_id {decision_id}")
            seen_decision_ids.add(decision_id)
            action = _required_string(row, "action")
            if action not in VALID_REVIEW_ACTIONS:
                raise ValueError(f"invalid action {action!r}")
            decision = session.get(EntityResolutionDecision, decision_id)
            if decision is None:
                raise ValueError(f"decision {decision_id} not found")
            _validate_decision_scope(
                decision,
                row=row,
                project_id=project_id,
                tenant_id=tenant_id,
            )
            refuse_batch_review(decision)
            keeper_id = (
                _required_uuid(row, "keeper_entity_id") if action == "accept_decision" else None
            )
            validated.append((line_number, row, decision, keeper_id))
            stats["valid"] += 1
            stats[action] += 1
        except Exception as exc:
            errors.append({"line": line_number, "error": str(exc)})
    errors.extend(
        rows_touching_retired_entities(
            [
                (line_number, decision, keeper_id)
                for line_number, _, decision, keeper_id in validated
            ]
        )
    )
    if max_errors is not None:
        errors = errors[:max_errors]

    if errors or not apply:
        return ReviewActionImportResult(
            applied=False,
            batch_id=batch_id,
            stats=stats,
            errors=errors,
        )

    note_suffix = f"review package action import {batch_id or 'batch'}"
    accepted_decision_ids: list[uuid.UUID] = []
    for _line_number, row, decision, keeper_id in validated:
        note = _decision_note(row, note_suffix)
        if keeper_id is not None:
            accepted = accept_decision(
                session,
                decision_id=decision.id,
                tenant_id=tenant_id,
                keeper_entity_id=keeper_id,
                actor_id=actor_id,
                note=note,
                decided_via=decided_via,
            )
            accepted_decision_ids.append(accepted.decision.id)
        elif row.get("insufficient_context") is True:
            # Only the multi-outcome planner sets this; the admin API's row
            # model has no such field, so a caller cannot unprotect a rejection.
            finalize_insufficient_context(
                session,
                decision_id=decision.id,
                tenant_id=tenant_id,
                actor_id=actor_id,
                note=note,
            )
        else:
            reject_decision(
                session,
                decision_id=decision.id,
                tenant_id=tenant_id,
                actor_id=actor_id,
                note=note,
                decided_via=decided_via,
            )
        stats["applied"] += 1
    if accepted_decision_ids:
        apply_accepted_decisions(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            decision_ids=accepted_decision_ids,
            actor_id=actor_id,
            label=f"Review package action batch {batch_id or 'manual import'}",
        )
    return ReviewActionImportResult(
        applied=True,
        batch_id=batch_id,
        stats=stats,
    )


def import_review_action_plan_file(
    session: Session,
    *,
    action_plan_path: Path,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None = None,
    apply: bool = False,
    batch_id: str | None = None,
    max_errors: int = 20,
) -> ReviewActionImportResult:
    rows = _read_jsonl(action_plan_path)
    result = import_review_action_rows(
        session,
        rows=rows,
        project_id=project_id,
        tenant_id=tenant_id,
        actor_id=actor_id,
        apply=apply,
        batch_id=batch_id or action_plan_path.name,
        max_errors=max_errors,
    )
    result.action_plan_path = str(action_plan_path)
    result.action_plan_sha256 = hashlib.sha256(action_plan_path.read_bytes()).hexdigest()
    return result


def _empty_stats(rows: int) -> dict[str, int]:
    return {
        "rows": rows,
        "valid": 0,
        "accept_decision": 0,
        "reject_decision": 0,
        "applied": 0,
    }


def _validate_decision_scope(
    decision: EntityResolutionDecision,
    *,
    row: dict[str, Any],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> None:
    if decision.project_id != project_id:
        raise ValueError(f"decision {decision.id} belongs to another project")
    if decision.tenant_id != tenant_id:
        raise ValueError(f"decision {decision.id} belongs to another tenant")
    if decision.status != RESOLUTION_DECISION_PROPOSED:
        raise ValueError(f"decision {decision.id} is {decision.status}; expected proposed")
    entity_type = row.get("entity_type")
    if entity_type is not None and str(entity_type) != decision.entity_type_name:
        raise ValueError(f"decision {decision.id} entity_type mismatch")
    if row["action"] == "accept_decision":
        keeper_id = _required_uuid(row, "keeper_entity_id")
        if keeper_id not in {decision.source_entity_id, decision.candidate_entity_id}:
            raise ValueError(f"decision {decision.id} keeper_entity_id is not an endpoint")


def _decision_note(row: dict[str, Any], suffix: str) -> str:
    package_id = str(row.get("package_id") or "unknown-package")
    note = str(row.get("note") or row.get("rationale") or "").strip()
    pieces = [f"package={package_id}", suffix]
    if note:
        pieces.append(note)
    return "; ".join(pieces)[:2048]


def _required_string(row: dict[str, Any], key: str) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{key} is required")
    return value


def _required_uuid(row: dict[str, Any], key: str) -> uuid.UUID:
    return uuid.UUID(_required_string(row, key))


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError(f"{path}:{line_number} is not a JSON object")
            rows.append(row)
    return rows


def _model_verdict_payload(evidence: dict[str, Any]) -> dict[str, Any] | None:
    for key in ("adjudication", "m3", "reranker", "model_review"):
        value = evidence.get(key)
        if isinstance(value, dict):
            return value
    if isinstance(evidence.get("verdict"), str):
        return evidence
    # Categorical pipeline evidence (post-cutover): the outcome/confidence
    # live at the top level of the candidate evidence, not under a nested
    # adjudicator key.
    return evidence if isinstance(evidence.get("outcome"), str) else None


def _model_verdict(payload: dict[str, Any] | None) -> str | None:
    if payload is None:
        return None
    verdict = (
        str(payload.get("verdict") or payload.get("label") or payload.get("outcome") or "")
        .strip()
        .lower()
    )
    if verdict in {"merge", "same", "same_entity", "accept", "accept_decision"}:
        return "merge"
    if verdict in {"distinct", "different", "reject", "reject_decision", "not_match"}:
        return "distinct"
    if verdict in {"unsure", "insufficient_context"} or verdict.startswith("specialization"):
        # Specializations are directional; bulk accept/reject cannot express
        # them, so they stay in the queue for manual review.
        return "unsure"
    return None


def _model_confidence(payload: dict[str, Any] | None) -> float | None:
    if payload is None:
        return None
    for key in ("confidence", "verdict_confidence", "probability", "score"):
        value = payload.get(key)
        if isinstance(value, int | float):
            return max(0.0, min(1.0, float(value)))
    if str(payload.get("state") or "").lower() == "complete":
        return 1.0
    return None


def _model_rationale(payload: dict[str, Any] | None) -> str:
    if payload is None:
        return ""
    return str(payload.get("rationale") or payload.get("reason") or "")[:2000]


def _keeper_entity_id(
    decision: EntityResolutionDecision,
    payload: dict[str, Any] | None,
) -> uuid.UUID | None:
    if payload is not None:
        keeper_value = payload.get("keeper_entity_id")
        if isinstance(keeper_value, str) and keeper_value:
            try:
                keeper_id = uuid.UUID(keeper_value)
            except ValueError:
                keeper_id = None
            if keeper_id in {decision.source_entity_id, decision.candidate_entity_id}:
                return keeper_id
    endpoints = [decision.source_entity_id, decision.candidate_entity_id]
    if endpoints[0] is None or endpoints[1] is None:
        return None
    source_mentions = _snapshot_mention_count(decision.source_entity_snapshot)
    candidate_mentions = _snapshot_mention_count(decision.candidate_entity_snapshot)
    return endpoints[0] if source_mentions >= candidate_mentions else endpoints[1]


def _snapshot_mention_count(snapshot: dict[str, Any]) -> int:
    value = snapshot.get("mention_count")
    return int(value) if isinstance(value, int) and value >= 0 else 0


__all__ = [
    "DEFAULT_MODEL_PACKAGE_ID",
    "DEFAULT_REVIEW_ACTION_PLAN_LIMIT",
    "MAX_REVIEW_ACTION_BATCH_ROWS",
    "ReviewActionImportResult",
    "ReviewActionPlanResult",
    "import_review_action_plan_file",
    "import_review_action_rows",
    "plan_review_action_rows_from_model_evidence",
]
