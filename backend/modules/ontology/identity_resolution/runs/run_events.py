"""Durable terminal-state domain events for identity-resolution runs.

A resolution run used to reach ``completed``/``failed``/``cancelled`` without
announcing it, so every consumer had to poll ``entity_resolution_runs``. These
events give the run lifecycle the same durable footprint the decision lifecycle
already has: a ``domain_events`` row written in the run's own transaction.

All three terminal states publish. A consumer that only learned about
completion would wait forever on a run that failed or was cancelled, which is
the exact failure mode the event exists to remove.

The payload carries enough to act without re-querying: identity of the run and
its contract, the final status, and the diagnostic counts that decide whether
the run actually changed anything. ``activation_gate_blocked`` and
``embedding_ann_blind_entities`` are included because a run can complete
successfully having merged nothing -- blocked by the activation gate, or blind
to entities with no embedding for the active model version. Counts absent from
the run row stay ``None`` rather than collapsing to ``0``; "not tracked by this
run shape" and "tracked and zero" are different facts.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_CANCELLED,
    RESOLUTION_RUN_COMPLETED,
    RESOLUTION_RUN_FAILED,
    EntityResolutionRun,
)
from backend.modules.events.bus import build_domain_event, publish_and_persist

logger = logging.getLogger(__name__)

RESOLUTION_RUN_COMPLETED_EVENT = "entity.resolution.run.completed"
RESOLUTION_RUN_FAILED_EVENT = "entity.resolution.run.failed"
RESOLUTION_RUN_CANCELLED_EVENT = "entity.resolution.run.cancelled"
RESOLUTION_RUN_EVENT_ASSET_KIND = "entity_resolution_run"

_VERB_BY_STATUS: dict[str, str] = {
    RESOLUTION_RUN_COMPLETED: RESOLUTION_RUN_COMPLETED_EVENT,
    RESOLUTION_RUN_FAILED: RESOLUTION_RUN_FAILED_EVENT,
    RESOLUTION_RUN_CANCELLED: RESOLUTION_RUN_CANCELLED_EVENT,
}


def _optional_int(counts: dict[str, Any], key: str) -> int | None:
    value = counts.get(key)
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _optional_bool(counts: dict[str, Any], key: str) -> bool | None:
    value = counts.get(key)
    return None if value is None else bool(value)


def resolution_run_event_payload(
    run: EntityResolutionRun, *, operational_only: bool = False
) -> dict[str, Any]:
    """Build the bounded terminal-state payload for ``run``.

    Deliberately not a dump of ``metadata_json``: that holds per-stage stats,
    candidate summaries, and sampled review packages, which are unbounded and
    belong in the run row, not in an event a consumer reads by the thousand.
    """

    counts = dict(run.counts or {})
    cycle_run_id = dict((run.metadata_json or {}).get("resolution_cycle") or {}).get("cycle_run_id")
    payload = {
        "run_id": str(run.id),
        "project_id": str(run.project_id),
        "tenant_id": str(run.tenant_id) if run.tenant_id is not None else None,
        "contract_id": str(run.contract_id) if run.contract_id is not None else None,
        "contract_version": run.contract_version,
        "entity_type_name": run.entity_type_name,
        "status": run.status,
        "engine": run.engine,
        # Set on the per-pass runs a convergence cycle creates; ``None`` on the
        # run an operator or agent enqueued, which is the one they wait on.
        "cycle_run_id": str(cycle_run_id) if cycle_run_id is not None else None,
        "started_at": run.started_at.isoformat() if run.started_at is not None else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at is not None else None,
        "error_text": run.error_text,
        "counts": {
            "entities_scanned": _optional_int(counts, "entities_scanned"),
            "decisions_written": _optional_int(counts, "decisions_written"),
            "auto_merge": _optional_int(counts, "auto_merge"),
            "review": _optional_int(counts, "review")
            if "review" in counts
            else _optional_int(counts, "review_total"),
            "activation_gate_blocked": _optional_bool(counts, "activation_gate_blocked"),
            "embedding_ann_blind_entities": _optional_int(counts, "embedding_ann_blind_entities"),
            "resolution_complete": _optional_bool(counts, "resolution_complete"),
        },
    }
    if operational_only:
        from backend.modules.ontology.identity_resolution.runs.operational_reads import (
            operational_run_fields,
        )

        safe = operational_run_fields(run)
        payload.update(
            counts=safe["counts"],
            progress=safe["progress"],
            error_text=safe["error_text"],
            results_withheld=True,
        )
    return payload


def publish_resolution_run_terminal_event(
    session: Session,
    *,
    run: EntityResolutionRun,
) -> None:
    """Persist the terminal-state event for ``run`` in the caller's transaction.

    The verb is derived from ``run.status``, so callers publish after they have
    set the terminal status and cannot drift verb from state.

    Publication never breaks a run. The write happens inside a SAVEPOINT: if
    building, persisting, or dispatching the event fails, the savepoint rolls
    back and the caller's transaction stays usable, so the run still records the
    status it reached. The run row is the durable record; the event is a
    notification derived from it.
    """

    from backend.modules.ontology.identity_resolution.runs.operational_reads import is_model_run

    verb = _VERB_BY_STATUS.get(run.status)
    if verb is None:
        logger.error(
            "Refusing to publish a resolution run event for non-terminal status=%s run_id=%s",
            run.status,
            run.id,
        )
        return
    try:
        with session.begin_nested():
            publish_and_persist(
                session,
                build_domain_event(
                    verb,
                    tenant_id=run.tenant_id,
                    actor_id=run.created_by,
                    asset_kind=RESOLUTION_RUN_EVENT_ASSET_KIND,
                    asset_id=run.id,
                    project_id=run.project_id,
                    payload=resolution_run_event_payload(
                        run, operational_only=is_model_run(session, run)
                    ),
                ),
            )
    except Exception:
        logger.exception(
            "Failed to publish %s domain event for resolution run_id=%s",
            verb,
            run.id,
        )


__all__ = [
    "RESOLUTION_RUN_CANCELLED_EVENT",
    "RESOLUTION_RUN_COMPLETED_EVENT",
    "RESOLUTION_RUN_EVENT_ASSET_KIND",
    "RESOLUTION_RUN_FAILED_EVENT",
    "publish_resolution_run_terminal_event",
    "resolution_run_event_payload",
]
