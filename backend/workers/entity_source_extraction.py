"""Cancellable worker for facts extracted from explicit entity source links."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

import dramatiq
from sqlmodel import col, select

from backend.core.jobs.cancel_flag import clear_cancel_flag, is_cancel_requested
from backend.core.jobs.failure_codes import (
    ERROR_CODE_KEY,
    failure_code,
    known_failure_code,
)
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.core.policies.project_policy import (
    ProjectPolicyError,
    ProjectPolicyOperation,
    enforce_project_policy,
)
from backend.models.assets.edges import AssetEdge
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.modules.ontology.entity_source_extraction import (
    EntitySourceExtractionCancelled,
    extract_source_link_facts,
)
from backend.workers.runtime import get_session, refresh_settings_overrides

logger = logging.getLogger(__name__)


@dramatiq.actor(queue_name="ontology_extraction", max_retries=0, time_limit=86_400_000)
def extract_entity_source_facts_actor(job_id: str) -> None:
    try:
        parsed_job_id = uuid.UUID(job_id)
    except ValueError:
        logger.warning("Invalid entity source extraction job_id=%r", job_id)
        return
    refresh_settings_overrides()
    with get_session() as session:
        job = session.scalar(
            select(IngestionJob)
            .where(col(IngestionJob.id) == parsed_job_id)
            .execution_options(include_all_project_branches=True)
        )
        if job is None or job.job_type != "entity_source_fact_extraction":
            return
        branch_id = job.project_branch_id
    with selected_branch_scope(branch_id):
        try:
            _run_job(parsed_job_id)
        except Exception as exc:  # noqa: BLE001 - persist terminal worker failure
            logger.exception("Entity source extraction job failed job=%s", parsed_job_id)
            _mark_unexpected_failure(parsed_job_id, exc)
            clear_cancel_flag(parsed_job_id)


def _run_job(job_id: uuid.UUID) -> None:
    with get_session() as session:
        job = session.get(IngestionJob, job_id)
        if job is None:
            return
        details = dict(job.result_details or {})
        link_ids = [uuid.UUID(value) for value in details.get("source_link_ids", [])]
        branch_id = job.project_branch_id
        started_by = job.started_by
        try:
            enforce_project_policy(
                session,
                project_id=job.project_id,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
                actor_id=started_by,
            )
        except ProjectPolicyError as exc:
            job.status = "failed"
            job.started_at = datetime.now(timezone.utc)
            job.completed_at = job.started_at
            job.error_message = f"Project policy blocked fact extraction: {exc}"
            job.result_details = {
                **details,
                "phase": "failed",
                "phase_label": "Fact extraction blocked by project policy",
                "errors": [{"source_link_id": "", "error": job.error_message}],
            }
            session.add(job)
            session.commit()
            clear_cancel_flag(job_id)
            return
        job.status = "running"
        job.started_at = datetime.now(timezone.utc)
        job.result_details = {
            **details,
            "phase": "extracting",
            "phase_label": "Extracting profile facts",
            "current_source_link_id": None,
            "recent_errors": [],
        }
        session.add(job)
        session.commit()

    successes: list[dict] = []
    errors: list[dict[str, Optional[str]]] = []
    for link_id in link_ids:
        if is_cancel_requested(job_id):
            _finish_job(job_id, "cancelled", successes, errors)
            clear_cancel_flag(job_id)
            return
        with get_session() as session:
            job = session.get(IngestionJob, job_id)
            if job is None:
                return
            details = dict(job.result_details or {})
            details["current_source_link_id"] = str(link_id)
            job.result_details = details
            session.add(job)
            session.commit()
        try:
            with get_session() as session:
                branch_clause = owned_by_clause(AssetEdge, branch_id)
                link = session.scalar(
                    select(AssetEdge).where(col(AssetEdge.id) == link_id, branch_clause)
                )
                if link is None:
                    raise ValueError("source link is unavailable in the job branch")
                result = extract_source_link_facts(
                    session,
                    link=link,
                    actor_id=started_by,
                    cancel_requested=lambda: is_cancel_requested(job_id),
                )
                session.commit()
                successes.append(result)
        except EntitySourceExtractionCancelled:
            _finish_job(job_id, "cancelled", successes, errors)
            clear_cancel_flag(job_id)
            return
        except Exception as exc:  # noqa: BLE001 - isolate each source link
            logger.exception("Entity source extraction failed job=%s link=%s", job_id, link_id)
            errors.append(
                {
                    "source_link_id": str(link_id),
                    "error": str(exc),
                    ERROR_CODE_KEY: failure_code(exc),
                }
            )
        _update_progress(job_id, successes, errors)

    _finish_job(job_id, "complete" if not errors else "failed", successes, errors)
    clear_cancel_flag(job_id)


def _update_progress(
    job_id: uuid.UUID,
    successes: list[dict],
    errors: list[dict[str, Optional[str]]],
) -> None:
    with get_session() as session:
        job = session.get(IngestionJob, job_id)
        if job is None:
            return
        details = dict(job.result_details or {})
        details["phase"] = "extracting"
        details["completed_source_links"] = len(successes)
        details["failed_source_links"] = len(errors)
        details["facts_extracted"] = sum(
            int(item.get("facts_extracted") or 0) for item in successes
        )
        details["recent_errors"] = errors[-20:]
        details["errors"] = errors
        job.processed_files = len(successes)
        job.failed_files = len(errors)
        job.result_details = details
        session.add(job)
        session.commit()


def _finish_job(
    job_id: uuid.UUID,
    status: str,
    successes: list[dict],
    errors: list[dict[str, Optional[str]]],
) -> None:
    with get_session() as session:
        job = session.get(IngestionJob, job_id)
        if job is None:
            return
        details = dict(job.result_details or {})
        details.update(
            {
                "phase": status,
                "phase_label": {
                    "complete": "Fact extraction complete",
                    "failed": "Fact extraction finished with errors",
                    "cancelled": "Fact extraction cancelled",
                }[status],
                "current_source_link_id": None,
                "completed_source_links": len(successes),
                "failed_source_links": len(errors),
                "facts_extracted": sum(int(item.get("facts_extracted") or 0) for item in successes),
                "recent_errors": errors[-20:],
                "errors": errors,
                "results": successes,
                # The first error is the job's error_message; its code goes with it.
                ERROR_CODE_KEY: known_failure_code(errors[0].get(ERROR_CODE_KEY))
                if errors
                else None,
            }
        )
        job.status = status
        job.processed_files = len(successes)
        job.failed_files = len(errors)
        job.error_message = errors[0]["error"] if errors else None
        job.result_details = details
        job.completed_at = datetime.now(timezone.utc)
        session.add(job)
        session.commit()


def _mark_unexpected_failure(job_id: uuid.UUID, exc: Exception) -> None:
    error = str(exc)
    with get_session() as session:
        job = session.get(IngestionJob, job_id)
        if job is None:
            return
        details = dict(job.result_details or {})
        errors = list(details.get("errors") or [])
        errors.append({"source_link_id": "", "error": error, ERROR_CODE_KEY: failure_code(exc)})
        details.update(
            {
                "phase": "failed",
                "phase_label": "Fact extraction failed",
                "current_source_link_id": None,
                "recent_errors": errors[-20:],
                "errors": errors,
                ERROR_CODE_KEY: failure_code(exc),
            }
        )
        job.status = "failed"
        job.error_message = error
        job.result_details = details
        job.completed_at = datetime.now(timezone.utc)
        session.add(job)
        session.commit()


def enqueue_entity_source_fact_extraction(job_id: uuid.UUID) -> None:
    try:
        extract_entity_source_facts_actor.send(str(job_id))
    except Exception as exc:
        _mark_enqueue_failure(job_id, str(exc))
        raise


def _mark_enqueue_failure(job_id: uuid.UUID, error: str) -> None:
    with get_session() as session:
        job = session.scalar(
            select(IngestionJob)
            .where(col(IngestionJob.id) == job_id)
            .execution_options(include_all_project_branches=True)
        )
        if job is None:
            return
        job.status = "failed"
        job.error_message = f"Could not enqueue fact extraction: {error}"
        job.completed_at = datetime.now(timezone.utc)
        job.result_details = {
            **dict(job.result_details or {}),
            "phase": "failed",
            "phase_label": "Fact extraction could not be queued",
            "errors": [{"source_link_id": "", "error": job.error_message}],
        }
        session.add(job)
        session.commit()


__all__ = ["enqueue_entity_source_fact_extraction", "extract_entity_source_facts_actor"]
