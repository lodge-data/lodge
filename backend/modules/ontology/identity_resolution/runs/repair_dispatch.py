"""Worker dispatch for durable entity-resolution repair jobs."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, cast

from sqlmodel import Session

from backend.core.ontology.branch_visibility import owner_of
from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_COMPLETED,
    RESOLUTION_RUN_RUNNING,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.runs.progress import ResolutionRunProgress
from backend.modules.ontology.identity_resolution.runs.repair_receipts import has_committed_repair
from backend.modules.ontology.identity_resolution.runs.run_events import (
    publish_resolution_run_terminal_event,
)
from backend.modules.ontology.identity_resolution.runs.run_failures import (
    persist_cancelled_resolution_run,
    persist_failed_resolution_run,
)
from backend.modules.ontology.identity_resolution.types import ResolutionRunCancelled


@dataclass(frozen=True)
class _RepairRunCompletion:
    counts: dict
    metadata: dict


def execute_queued_decision_repair(
    session: Session,
    *,
    run: EntityResolutionRun,
    requested: dict,
    progress: ResolutionRunProgress | None,
) -> None:
    from backend.modules.ontology.resolution.decision_repair import repair_accepted_decision

    decision_id = _required_uuid(
        session,
        run=run,
        value=requested.get("decision_id"),
        message="repair run is missing a valid decision_id",
    )

    def apply() -> _RepairRunCompletion:
        repaired = repair_accepted_decision(
            session,
            decision_id=decision_id,
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            actor_id=run.created_by,
            note=str(requested.get("note") or "") or None,
            resolved_outcome=str(requested.get("resolved_outcome") or "distinct"),
        )
        return _RepairRunCompletion(
            counts={
                "decisions_repaired": 1,
                "retained_decisions": repaired.retained_decision_count,
            },
            metadata={
                "repair": {
                    "state": "completed",
                    "decision_id": str(decision_id),
                    "revision_id": str(repaired.revision.id),
                    "revision_number": repaired.revision.revision_number,
                }
            },
        )

    _execute_repair_job(session, run=run, progress=progress, apply=apply)


def execute_queued_decision_batch_repair(
    session: Session,
    *,
    run: EntityResolutionRun,
    requested: dict,
    progress: ResolutionRunProgress | None,
) -> None:
    from backend.modules.ontology.resolution.decision_repair_batch import (
        repair_accepted_decisions,
    )

    decision_ids = _required_uuid_list(
        session,
        run=run,
        values=requested.get("decision_ids"),
        invalid_message="batch repair run contains an invalid decision_id",
        missing_message="batch repair run is missing decision_ids",
    )
    resolved_outcomes = _required_outcomes(
        session,
        run=run,
        values=requested.get("resolved_outcomes"),
    )

    def apply() -> _RepairRunCompletion:
        repaired = repair_accepted_decisions(
            session,
            decision_ids=decision_ids,
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            actor_id=run.created_by,
            note=str(requested.get("note") or "") or None,
            resolved_outcomes=resolved_outcomes,
            checkpoint=progress.checkpoint if progress is not None else None,
        )
        return _RepairRunCompletion(
            counts={
                "decisions_repaired": repaired.repaired_decision_count,
                "retained_decisions": repaired.retained_decision_count,
            },
            metadata={
                "repair": {
                    "state": "completed",
                    "decision_count": repaired.repaired_decision_count,
                    "revision_id": str(repaired.revision_id),
                    "revision_number": repaired.revision_number,
                }
            },
        )

    _execute_repair_job(session, run=run, progress=progress, apply=apply)


def execute_queued_decision_restore(
    session: Session,
    *,
    run: EntityResolutionRun,
    requested: dict,
    progress: ResolutionRunProgress | None,
) -> None:
    from backend.modules.ontology.resolution.decision_repair import restore_repaired_decision

    decision_id = _required_uuid(
        session,
        run=run,
        value=requested.get("decision_id"),
        message="restore run is missing a valid decision_id",
    )

    def apply() -> _RepairRunCompletion:
        restored = restore_repaired_decision(
            session,
            decision_id=decision_id,
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            actor_id=run.created_by,
            note=str(requested.get("note") or "") or None,
        )
        return _RepairRunCompletion(
            counts={
                "decisions_restored": 1,
                "retained_decisions": restored.retained_decision_count,
            },
            metadata={
                "restore": {
                    "state": "completed",
                    "decision_id": str(decision_id),
                    "revision_id": str(restored.revision.id),
                    "revision_number": restored.revision.revision_number,
                }
            },
        )

    _execute_repair_job(session, run=run, progress=progress, apply=apply)


def execute_queued_decision_batch_restore(
    session: Session,
    *,
    run: EntityResolutionRun,
    requested: dict,
    progress: ResolutionRunProgress | None,
) -> None:
    from backend.modules.ontology.resolution.decision_repair_batch import (
        restore_repaired_decisions,
    )

    decision_ids = _required_uuid_list(
        session,
        run=run,
        values=requested.get("decision_ids"),
        invalid_message="batch restore run contains an invalid decision_id",
        missing_message="batch restore run is missing decision_ids",
    )
    resolved_outcomes = _required_outcomes(
        session,
        run=run,
        values=requested.get("resolved_outcomes"),
        invalid_message="batch restore run contains invalid resolved_outcomes",
    )

    def apply() -> _RepairRunCompletion:
        restored = restore_repaired_decisions(
            session,
            decision_ids=decision_ids,
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            actor_id=run.created_by,
            note=str(requested.get("note") or "") or None,
            resolved_outcomes=resolved_outcomes,
            checkpoint=progress.checkpoint if progress is not None else None,
        )
        return _RepairRunCompletion(
            counts={
                "decisions_restored": restored.restored_decision_count,
                "retained_decisions": restored.retained_decision_count,
            },
            metadata={
                "restore": {
                    "state": "completed",
                    "decision_count": restored.restored_decision_count,
                    "revision_id": str(restored.revision_id),
                    "revision_number": restored.revision_number,
                }
            },
        )

    _execute_repair_job(session, run=run, progress=progress, apply=apply)


def execute_queued_decision_batch_adjudication(
    session: Session,
    *,
    run: EntityResolutionRun,
    requested: dict,
    progress: ResolutionRunProgress | None,
) -> None:
    from backend.modules.ontology.resolution.decision_adjudication_batch import (
        adjudicate_proposed_decisions,
    )

    accepted_ids = _required_uuid_list(
        session,
        run=run,
        values=requested.get("accept_decision_ids"),
        invalid_message="batch adjudication contains an invalid accepted decision_id",
        missing_message="batch adjudication is missing accepted decision_ids",
        allow_empty=True,
    )
    rejected_ids = _required_uuid_list(
        session,
        run=run,
        values=requested.get("reject_decision_ids"),
        invalid_message="batch adjudication contains an invalid rejected decision_id",
        missing_message="batch adjudication is missing rejected decision_ids",
        allow_empty=True,
    )

    def apply() -> _RepairRunCompletion:
        result = adjudicate_proposed_decisions(
            session,
            accept_decision_ids=accepted_ids,
            reject_decision_ids=rejected_ids,
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            actor_id=run.created_by,
            note=str(requested.get("note") or "") or None,
            checkpoint=progress.checkpoint if progress is not None else None,
        )
        return _RepairRunCompletion(
            counts={
                "decisions_accepted": result.accepted_decision_count,
                "decisions_rejected": result.rejected_decision_count,
                "retained_decisions": result.retained_decision_count,
                "decisions_blocked": len(result.blocked_decision_ids),
            },
            metadata={
                "adjudication": {
                    "state": "completed",
                    "accepted_decision_count": result.accepted_decision_count,
                    "rejected_decision_count": result.rejected_decision_count,
                    "retained_decision_count": result.retained_decision_count,
                    "blocked_decision_ids": [str(value) for value in result.blocked_decision_ids],
                    "revision_id": str(result.revision_id),
                    "revision_number": result.revision_number,
                }
            },
        )

    _execute_repair_job(session, run=run, progress=progress, apply=apply)


def execute_queued_branch_resolution_rebase(
    session: Session,
    *,
    run: EntityResolutionRun,
    requested: dict,
    progress: ResolutionRunProgress | None,
) -> None:
    from backend.models.project_branches import ProjectBranch
    from backend.modules.ontology.resolution.branch_resolution_rebase import (
        REBASED_FROM_METADATA_KEY,
        REBASED_ONTO_METADATA_KEY,
        rebase_branch_resolution,
    )

    # The run is the branch's: it was queued, and is executed, in its scope.
    owner = owner_of(run, session)
    branch = session.get(ProjectBranch, owner) if owner is not None else None
    if branch is None:
        error = ValueError("branch rebase run has no branch")
        persist_failed_resolution_run(session, run=run, error=error)
        raise error

    def apply() -> _RepairRunCompletion:
        rebased = rebase_branch_resolution(
            session,
            branch=branch,
            actor_id=run.created_by,
            checkpoint=progress.checkpoint if progress is not None else None,
        )
        return _RepairRunCompletion(
            counts={"decisions_replayed": rebased.replayed_decision_count},
            metadata={
                "rebase": {
                    "state": "completed",
                    "revision_id": str(rebased.revision.id),
                    "revision_number": rebased.revision.revision_number,
                    REBASED_FROM_METADATA_KEY: str(rebased.rebased_from_revision_id),
                    REBASED_ONTO_METADATA_KEY: str(rebased.rebased_onto_revision_id),
                }
            },
        )

    _execute_repair_job(session, run=run, progress=progress, apply=apply)


def _required_uuid(
    session: Session,
    *,
    run: EntityResolutionRun,
    value: object,
    message: str,
) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        error = ValueError(message)
        persist_failed_resolution_run(session, run=run, error=error)
        raise error from exc


def _required_uuid_list(
    session: Session,
    *,
    run: EntityResolutionRun,
    values: object,
    invalid_message: str,
    missing_message: str,
    allow_empty: bool = False,
) -> list[uuid.UUID]:
    try:
        if values is None:
            raw_values: Iterable[object] = ()
        elif isinstance(values, Iterable):
            raw_values = values
        else:
            raise TypeError
        decision_ids = [uuid.UUID(str(value)) for value in raw_values]
    except (TypeError, ValueError) as exc:
        error = ValueError(invalid_message)
        persist_failed_resolution_run(session, run=run, error=error)
        raise error from exc
    if decision_ids or allow_empty:
        return decision_ids
    error = ValueError(missing_message)
    persist_failed_resolution_run(session, run=run, error=error)
    raise error


def _required_outcomes(
    session: Session,
    *,
    run: EntityResolutionRun,
    values: object,
    invalid_message: str = "batch repair run contains invalid resolved_outcomes",
) -> dict[uuid.UUID, str]:
    try:
        return {
            uuid.UUID(str(decision_id)): str(outcome)
            for decision_id, outcome in dict(cast(Any, values or {})).items()
        }
    except (TypeError, ValueError) as exc:
        error = ValueError(invalid_message)
        persist_failed_resolution_run(session, run=run, error=error)
        raise error from exc


def _execute_repair_job(
    session: Session,
    *,
    run: EntityResolutionRun,
    progress: ResolutionRunProgress | None,
    apply: Callable[[], _RepairRunCompletion],
) -> None:
    _start_run(session, run)
    try:
        _start_apply(progress)
        completion = (
            _RepairRunCompletion(counts=dict(run.counts or {}), metadata={})
            if has_committed_repair(session, run)
            else apply()
        )
        _finalize_progress(progress)
        _complete_run(
            session,
            run,
            counts=completion.counts,
            metadata=completion.metadata,
        )
    except ResolutionRunCancelled:
        _cancel_run(session, run, progress)
        return
    except Exception as exc:
        persist_failed_resolution_run(session, run=run, error=exc)
        raise
    if progress is not None:
        progress.finish()


def _start_run(session: Session, run: EntityResolutionRun) -> None:
    run.status = RESOLUTION_RUN_RUNNING
    run.started_at = utcnow()
    session.add(run)
    session.commit()


def _start_apply(progress: ResolutionRunProgress | None) -> None:
    if progress is None:
        return
    progress.stage("preflight")
    progress.checkpoint()
    progress.stage("apply")


def _finalize_progress(progress: ResolutionRunProgress | None) -> None:
    if progress is None:
        return
    progress.checkpoint()
    progress.stage("finalize")


def _complete_run(
    session: Session,
    run: EntityResolutionRun,
    *,
    counts: dict,
    metadata: dict,
) -> None:
    run.status = RESOLUTION_RUN_COMPLETED
    run.error_text = None
    run.completed_at = utcnow()
    run.counts = counts
    run.metadata_json = {**dict(run.metadata_json or {}), **metadata}
    session.add(run)
    publish_resolution_run_terminal_event(session, run=run)
    session.commit()


def _cancel_run(
    session: Session,
    run: EntityResolutionRun,
    progress: ResolutionRunProgress | None,
) -> None:
    persist_cancelled_resolution_run(session, run=run)
    if progress is not None:
        progress.cancelled()


__all__ = [
    "execute_queued_decision_batch_adjudication",
    "execute_queued_decision_batch_repair",
    "execute_queued_decision_batch_restore",
    "execute_queued_decision_repair",
    "execute_queued_decision_restore",
]
