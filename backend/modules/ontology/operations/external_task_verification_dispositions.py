"""Human disposition and traceability for governed engineering verification."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any, Iterable

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.models.knowledge.engineering_verification_dispositions import (
    EngineeringVerificationDisposition,
)
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_verification import (
    VERIFICATION_ASSESSMENT_SCHEMA,
)
from backend.modules.ontology.operations.external_task_verification_refresh import (
    verification_refresh_statuses,
    verification_subject_entity_ids,
)

VERIFICATION_TRACEABILITY_SCHEMA = "lodge.engineering-verification-traceability.v1"
DISPOSITION_DECISIONS = {"accept", "reject", "request_revision"}


def verification_assessment(run: OntologyOperationRun) -> dict[str, Any] | None:
    result = run.result if isinstance(run.result, dict) else {}
    resource_task = result.get("resource_task")
    external = resource_task.get("external_task") if isinstance(resource_task, dict) else None
    assessment = external.get("verification_assessment") if isinstance(external, dict) else None
    if not isinstance(assessment, dict):
        return None
    if assessment.get("schema") != VERIFICATION_ASSESSMENT_SCHEMA:
        return None
    return assessment


def assessment_sha256(assessment: dict[str, Any]) -> str:
    encoded = json.dumps(assessment, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def current_verification_refresh(
    session: Session,
    *,
    run: OntologyOperationRun,
) -> dict[str, Any]:
    entity_ids, valid = verification_subject_entity_ids(run)
    if not valid:
        raise OperationValidationError("verification assessment is malformed")
    entities = (
        {
            entity.id: entity
            for entity in session.exec(
                select(Entity).where(col(Entity.id).in_(entity_ids))
            ).all()
        }
        if entity_ids
        else {}
    )
    statuses = verification_refresh_statuses(
        session,
        [run],
        entities_by_id=entities,
    )
    status = statuses.get(run.id)
    if status is None:
        raise OperationValidationError("operation run has no verification assessment")
    return status


def append_verification_disposition(
    session: Session,
    *,
    run: OntologyOperationRun,
    request_id: uuid.UUID,
    criterion_id: str,
    decision: str,
    rationale: str,
    close_requirement: bool,
    close_hazard_ids: list[uuid.UUID],
    reviewer_id: uuid.UUID,
    authority: dict[str, Any],
) -> tuple[EngineeringVerificationDisposition, bool]:
    """Append one exact-basis human decision, idempotently by request ID."""

    assessment = verification_assessment(run)
    if assessment is None:
        raise OperationValidationError("operation run has no verification assessment")
    if decision not in DISPOSITION_DECISIONS:
        raise OperationValidationError("unsupported verification disposition decision")
    if (
        authority.get("principal_kind") != "user"
        or authority.get("authentication") != "interactive_session"
    ):
        raise OperationValidationError(
            "an interactive human reviewer session is required"
        )
    rationale = rationale.strip()
    if not rationale:
        raise OperationValidationError("verification disposition rationale is required")
    criteria = assessment.get("criteria")
    if not isinstance(criteria, list):
        raise OperationValidationError("verification assessment criteria are malformed")
    criterion = next(
        (
            row
            for row in criteria
            if isinstance(row, dict) and row.get("criterion_id") == criterion_id
        ),
        None,
    )
    if criterion is None:
        raise OperationValidationError("verification criterion is not part of this assessment")
    basis_hash = assessment_sha256(assessment)
    closures = _closures(
        criterion,
        decision=decision,
        close_requirement=close_requirement,
        close_hazard_ids=close_hazard_ids,
    )
    def existing_request() -> EngineeringVerificationDisposition | None:
        statement = select(EngineeringVerificationDisposition).where(
            col(EngineeringVerificationDisposition.operation_run_id) == run.id,
            col(EngineeringVerificationDisposition.criterion_id) == criterion_id,
            col(EngineeringVerificationDisposition.request_id) == request_id,
        )
        return session.exec(statement).first()

    def validate_retry(existing: EngineeringVerificationDisposition) -> None:
        if (
            existing.assessment_sha256 != basis_hash
            or existing.decision != decision
            or existing.rationale != rationale
            or existing.closures != closures
            or existing.reviewer_id != reviewer_id
            or existing.authority != authority
        ):
            raise OperationValidationError(
                "request_id was already used with different disposition content"
            )

    existing = existing_request()
    if existing is not None:
        validate_retry(existing)
        return existing, False
    if decision == "accept":
        if assessment.get("status") != "passed" or criterion.get("status") != "passed":
            raise OperationValidationError("only passing verification evidence can be accepted")
        refresh = current_verification_refresh(session, run=run)
        if refresh.get("status") != "current":
            raise OperationValidationError("stale verification evidence cannot be accepted")
    row = EngineeringVerificationDisposition(
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        project_branch_id=run.project_branch_id,
        operation_run_id=run.id,
        criterion_id=criterion_id,
        request_id=request_id,
        assessment_sha256=basis_hash,
        decision=decision,
        rationale=rationale,
        closures=closures,
        reviewer_id=reviewer_id,
        authority=authority,
    )
    try:
        with session.begin_nested():
            session.add(row)
            session.flush()
    except IntegrityError:
        winner = existing_request()
        if winner is None:
            raise
        validate_retry(winner)
        return winner, False
    return row, True


def verification_dispositions_by_run(
    session: Session,
    runs: Iterable[OntologyOperationRun],
) -> dict[uuid.UUID, list[EngineeringVerificationDisposition]]:
    run_rows = list(runs)
    run_ids = [run.id for run in run_rows]
    if not run_ids:
        return {}
    statement = (
        select(EngineeringVerificationDisposition)
        .where(col(EngineeringVerificationDisposition.operation_run_id).in_(run_ids))
        .order_by(col(EngineeringVerificationDisposition.operation_run_id))
        .order_by(col(EngineeringVerificationDisposition.criterion_id))
        .order_by(col(EngineeringVerificationDisposition.decided_at).desc())
        .order_by(col(EngineeringVerificationDisposition.id).desc())
    )
    rows = session.exec(statement).all()
    runs_by_id = {run.id: run for run in run_rows}
    result: dict[uuid.UUID, list[EngineeringVerificationDisposition]] = {}
    for row in rows:
        run = runs_by_id.get(row.operation_run_id)
        if (
            run is None
            or row.project_id != run.project_id
            or row.tenant_id != run.tenant_id
            or row.project_branch_id != run.project_branch_id
        ):
            continue
        result.setdefault(row.operation_run_id, []).append(row)
    return result


def latest_dispositions(
    rows: Iterable[EngineeringVerificationDisposition],
) -> dict[str, EngineeringVerificationDisposition]:
    latest: dict[str, EngineeringVerificationDisposition] = {}
    for row in rows:
        latest.setdefault(row.criterion_id, row)
    return latest


def build_verification_traceability(
    *,
    assessment: dict[str, Any],
    refresh: dict[str, Any],
    dispositions: Iterable[EngineeringVerificationDisposition],
) -> dict[str, Any]:
    """Render requirement -> test -> evidence -> disposition without duplicating facts."""

    current_hash = assessment_sha256(assessment)
    latest = latest_dispositions(dispositions)
    rows: list[dict[str, Any]] = []
    for criterion in assessment.get("criteria", []):
        if not isinstance(criterion, dict):
            continue
        criterion_id = str(criterion.get("criterion_id"))
        disposition = latest.get(criterion_id)
        disposition_current = (
            disposition is not None and disposition.assessment_sha256 == current_hash
        )
        status = "review_required"
        if refresh.get("status") != "current" or (
            disposition is not None and not disposition_current
        ):
            status = "refresh_required"
        elif disposition is not None:
            status = {
                "accept": "verified" if disposition.closures else "evidence_accepted",
                "reject": "rejected",
                "request_revision": "revision_requested",
            }[disposition.decision]
        rows.append(
            {
                "criterion_id": criterion_id,
                "status": status,
                "requirement": criterion.get("requirement"),
                "hazards": criterion.get("hazards", []),
                "test": {
                    "method": criterion.get("method"),
                    "metric": criterion.get("metric"),
                    "evidence": criterion.get("evidence"),
                    "snapshot_age_seconds": criterion.get("snapshot_age_seconds"),
                    "maximum_snapshot_age_seconds": criterion.get(
                        "maximum_snapshot_age_seconds"
                    ),
                },
                "disposition": (
                    serialize_verification_disposition(disposition)
                    if disposition is not None
                    else None
                ),
            }
        )
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    overall = (
        "refresh_required"
        if counts.get("refresh_required")
        else "rejected"
        if counts.get("rejected")
        else "revision_requested"
        if counts.get("revision_requested")
        else "review_required"
        if counts.get("review_required")
        else "verified"
        if rows and all(row["status"] == "verified" for row in rows)
        else "evidence_accepted"
    )
    return {
        "schema": VERIFICATION_TRACEABILITY_SCHEMA,
        "status": overall,
        "assessment_sha256": current_hash,
        "basis": assessment.get("basis"),
        "refresh": refresh,
        "counts": counts,
        "criteria": rows,
    }


def serialize_verification_disposition(
    row: EngineeringVerificationDisposition,
) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "request_id": str(row.request_id),
        "criterion_id": row.criterion_id,
        "assessment_sha256": row.assessment_sha256,
        "decision": row.decision,
        "rationale": row.rationale,
        "closures": row.closures,
        "authority": row.authority,
        "reviewer_id": str(row.reviewer_id) if row.reviewer_id else None,
        "decided_at": row.decided_at,
    }


def _closures(
    criterion: dict[str, Any],
    *,
    decision: str,
    close_requirement: bool,
    close_hazard_ids: list[uuid.UUID],
) -> list[dict[str, Any]]:
    if decision != "accept" and (close_requirement or close_hazard_ids):
        raise OperationValidationError("only an accepted criterion can close subjects")
    if len(close_hazard_ids) != len(set(close_hazard_ids)):
        raise OperationValidationError("hazard closure IDs must be unique")
    requirement = criterion.get("requirement")
    if not isinstance(requirement, dict):
        raise OperationValidationError("verification requirement binding is malformed")
    hazards = criterion.get("hazards", [])
    if not isinstance(hazards, list) or any(not isinstance(row, dict) for row in hazards):
        raise OperationValidationError("verification hazard bindings are malformed")
    try:
        hazards_by_id = {uuid.UUID(str(row.get("entity_id"))): row for row in hazards}
    except (TypeError, ValueError, AttributeError) as exc:
        raise OperationValidationError(
            "verification hazard bindings are malformed"
        ) from exc
    unbound = set(close_hazard_ids) - set(hazards_by_id)
    if unbound:
        raise OperationValidationError("only hazards bound to the criterion can be closed")
    closures: list[dict[str, Any]] = []
    if close_requirement:
        closures.append(
            {
                "subject_kind": "requirement",
                "entity_id": requirement.get("entity_id"),
                "revision_sha256": requirement.get("revision_sha256"),
                "status": "verified",
            }
        )
    closures.extend(
        {
            "subject_kind": "hazard",
            "entity_id": str(entity_id),
            "revision_sha256": hazards_by_id[entity_id].get("revision_sha256"),
            "status": "closed",
        }
        for entity_id in close_hazard_ids
    )
    return closures


__all__ = [
    "DISPOSITION_DECISIONS",
    "VERIFICATION_TRACEABILITY_SCHEMA",
    "append_verification_disposition",
    "assessment_sha256",
    "build_verification_traceability",
    "current_verification_refresh",
    "latest_dispositions",
    "serialize_verification_disposition",
    "verification_assessment",
    "verification_dispositions_by_run",
]
