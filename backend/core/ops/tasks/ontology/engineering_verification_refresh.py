"""Durably detect changed engineering-verification evidence bases."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import exists
from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.project_branches.runtime import active_project_branch_scopes
from backend.models.knowledge.engineering_verification_refresh import (
    EngineeringVerificationRefreshState,
)
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.assets import AssetKind
from backend.modules.events.bus import emit_domain_event
from backend.modules.ontology.operations.external_task_verification import (
    VERIFICATION_ASSESSMENT_SCHEMA,
)
from backend.modules.ontology.operations.external_task_verification_dispositions import (
    assessment_sha256,
    verification_assessment,
)
from backend.modules.ontology.operations.external_task_verification_refresh import (
    VERIFICATION_REFRESH_SCHEMA,
    verification_refresh_fingerprint,
    verification_refresh_statuses,
    verification_subject_entity_ids,
)

logger = logging.getLogger(__name__)
MAX_REFRESH_RUNS_PER_SCOPE = 1000


def run_scheduled_engineering_verification_refresh(session: Session) -> None:
    """Check bounded due packages in Main and every active branch."""

    totals = {"checked": 0, "changed": 0, "events": 0, "malformed": 0}
    for branch_id in list(active_project_branch_scopes(session)):
        try:
            with selected_branch_scope(branch_id):
                counts = refresh_due_engineering_verifications(session)
                session.commit()
        except Exception:
            session.rollback()
            logger.exception(
                "engineering verification refresh failed for branch scope %s",
                branch_id or "Main",
            )
            continue
        for key in totals:
            totals[key] += counts[key]
    if totals["changed"] or totals["malformed"]:
        logger.info(
            "Engineering verification refresh: checked=%d changed=%d events=%d malformed=%d",
            totals["checked"],
            totals["changed"],
            totals["events"],
            totals["malformed"],
        )


def refresh_due_engineering_verifications(
    session: Session,
    *,
    checked_at: datetime | None = None,
    max_runs: int | None = None,
) -> dict[str, int]:
    """Refresh one exact branch scope without executing or approving anything."""

    now = checked_at or datetime.now(timezone.utc)
    limit = min(
        MAX_REFRESH_RUNS_PER_SCOPE,
        max(
            1,
            max_runs
            if max_runs is not None
            else settings.scheduled_engineering_verification_refresh_max_runs_per_scope,
        ),
    )
    schema_value = OntologyOperationRun.result["resource_task"]["external_task"][
        "verification_assessment"
    ]["schema"].as_string()
    not_yet_due = exists(
        select(EngineeringVerificationRefreshState.id)
        .where(
            col(EngineeringVerificationRefreshState.operation_run_id)
            == col(OntologyOperationRun.id)
        )
        .where(col(EngineeringVerificationRefreshState.next_check_at) > now)
        .where(
            col(EngineeringVerificationRefreshState.project_branch_id).is_not_distinct_from(
                col(OntologyOperationRun.project_branch_id)
            )
        )
    )
    candidate_runs = list(
        session.exec(
            select(OntologyOperationRun)
            .where(col(OntologyOperationRun.status).in_(("succeeded", "failed")))
            .where(schema_value == VERIFICATION_ASSESSMENT_SCHEMA)
            .where(~not_yet_due)
            .order_by(
                col(OntologyOperationRun.updated_at).asc(),
                col(OntologyOperationRun.id).asc(),
            )
            .limit(limit)
            .with_for_update(skip_locked=True, of=OntologyOperationRun)
        ).all()
    )
    run_ids = [run.id for run in candidate_runs]
    states = (
        {
            state.operation_run_id: state
            for state in session.exec(
                select(EngineeringVerificationRefreshState).where(
                    col(EngineeringVerificationRefreshState.operation_run_id).in_(run_ids)
                )
            ).all()
        }
        if run_ids
        else {}
    )
    runs: list[OntologyOperationRun] = []
    entity_ids: set[uuid.UUID] = set()
    malformed = 0
    statuses: dict[uuid.UUID, dict[str, Any]] = {}
    for run in candidate_runs:
        subject_ids, valid = verification_subject_entity_ids(run)
        if not valid:
            malformed += 1
            assessment = verification_assessment(run)
            if assessment is not None:
                reasons = [{"reason": "assessment_malformed"}]
                statuses[run.id] = {
                    "schema": VERIFICATION_REFRESH_SCHEMA,
                    "status": "refresh_required",
                    "checked_at": now.isoformat(),
                    "reasons": reasons,
                    "refresh_fingerprint": verification_refresh_fingerprint(
                        assessment=assessment,
                        status="refresh_required",
                        reasons=reasons,
                    ),
                }
        else:
            runs.append(run)
            entity_ids.update(subject_ids)
    entities = (
        {
            entity.id: entity
            for entity in session.exec(select(Entity).where(col(Entity.id).in_(entity_ids))).all()
        }
        if entity_ids
        else {}
    )
    statuses.update(
        verification_refresh_statuses(
            session,
            runs,
            entities_by_id=entities,
            checked_at=now,
        )
    )
    changed = 0
    events = 0
    for run in candidate_runs:
        assessment = verification_assessment(run)
        refresh = statuses.get(run.id)
        if assessment is None or refresh is None:
            malformed += 1
            continue
        fingerprint = str(refresh["refresh_fingerprint"])
        state = states.get(run.id)
        if state is None:
            changed += 1
            state = EngineeringVerificationRefreshState(
                tenant_id=run.tenant_id,
                project_id=run.project_id,
                project_branch_id=run.project_branch_id,
                operation_run_id=run.id,
                assessment_sha256=assessment_sha256(assessment),
                refresh_fingerprint=fingerprint,
                status=str(refresh["status"]),
                reasons=list(refresh["reasons"]),
                checked_at=now,
                next_check_at=_next_check_at(assessment, now=now),
            )
        else:
            if state.refresh_fingerprint != fingerprint:
                changed += 1
            state.assessment_sha256 = assessment_sha256(assessment)
            state.refresh_fingerprint = fingerprint
            state.status = str(refresh["status"])
            state.reasons = list(refresh["reasons"])
            state.checked_at = now
            state.next_check_at = _next_check_at(assessment, now=now)
        if refresh["status"] == "current":
            # A later return to the same stale basis is a new transition and
            # must route review again, even if its fingerprint was seen before.
            state.last_event_fingerprint = None
        if refresh["status"] == "refresh_required" and state.last_event_fingerprint != fingerprint:
            emit_domain_event(
                session,
                verb="ontology.verification.refresh_required",
                actor_id=None,
                asset_kind=AssetKind.ONTOLOGY_OPERATION.value,
                asset_id=run.id,
                project_id=run.project_id,
                tenant_id=run.tenant_id,
                payload={
                    "assessment_sha256": state.assessment_sha256,
                    "refresh_fingerprint": fingerprint,
                    "status": "refresh_required",
                    "reasons": state.reasons,
                    "decision_effect": "invalidates_effective_acceptance",
                    "automatic_reassessment": False,
                    "automatic_approval": False,
                },
            )
            state.last_event_fingerprint = fingerprint
            events += 1
        session.add(state)
    return {
        "checked": len(candidate_runs),
        "changed": changed,
        "events": events,
        "malformed": malformed,
    }


def _next_check_at(assessment: dict[str, Any], *, now: datetime) -> datetime:
    interval = max(
        60,
        settings.scheduled_engineering_verification_refresh_interval_seconds,
    )
    next_check = now + timedelta(seconds=interval)
    basis = assessment.get("basis")
    captured_at = _parse_datetime(
        basis.get("world_snapshot_captured_at") if isinstance(basis, dict) else None
    )
    if captured_at is None:
        return next_check
    for criterion in assessment.get("criteria", []):
        maximum_age = (
            criterion.get("maximum_snapshot_age_seconds") if isinstance(criterion, dict) else None
        )
        if not isinstance(maximum_age, (int, float)):
            continue
        expiration = captured_at + timedelta(seconds=float(maximum_age), microseconds=1)
        if now < expiration < next_check:
            next_check = expiration
    return next_check


def _parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None


__all__ = [
    "refresh_due_engineering_verifications",
    "run_scheduled_engineering_verification_refresh",
]
