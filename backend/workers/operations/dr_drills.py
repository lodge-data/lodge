"""Dramatiq actors for disaster-recovery drills.

The admin API only creates durable drill rows and enqueues these actors. The
expensive work runs in the worker process so a PITR restore command or slow S3
probe cannot occupy an API worker thread.
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import time
import uuid

import dramatiq

import backend.core.ops.pitr_drill as pitr_drill_ops
import backend.modules.object_storage.restore_drill as object_storage_drill
import backend.workers.runtime as _runtime
from backend.config import settings
from backend.core.ops._text_redact import redact_text
from backend.core.ops.audit_log import record_event
from backend.models.operations.pitr_restore_drills import (
    STATUS_CANCELLED,
    STATUS_RUNNING,
    PitrRestoreDrill,
)

logger = logging.getLogger(__name__)


def _get_session():
    return _runtime.get_session()


def _decode_process_output(value: bytes | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode(errors="replace")
    return value


def _refresh_settings() -> None:
    try:
        from backend.core.settings.store import load_overrides

        with _get_session() as session:
            load_overrides(session)
    except Exception:
        logger.debug("Failed to refresh settings overrides for DR drill worker")


def _finalize_unverified_pitr_drill(
    *,
    drill_id: uuid.UUID,
    outcome: str,
    details: dict,
) -> None:
    with _get_session() as session:
        row = session.get(PitrRestoreDrill, drill_id)
        if row is None or row.status != STATUS_RUNNING:
            return
        command_error = details.get("error")
        if not command_error and outcome == "failure":
            command_error = details.get("stderr") or details.get("stdout")
        if not command_error:
            command_error = (
                "PITR drill command completed without recording verification result."
            )
        pitr_drill_ops.record_drill_finish(
            session,
            drill_id,
            result=pitr_drill_ops.VerifyResult(
                passed=False,
                error=str(command_error),
            ),
        )


def _pitr_drill_was_cancelled(drill_id: uuid.UUID) -> bool:
    with _get_session() as session:
        row = session.get(PitrRestoreDrill, drill_id)
        return row is not None and row.status == STATUS_CANCELLED


def _object_storage_drill_was_cancelled(drill_id: uuid.UUID) -> bool:
    with _get_session() as session:
        row = session.get(object_storage_drill.ObjectStorageRestoreDrill, drill_id)
        return (
            row is not None
            and row.status == object_storage_drill.STATUS_CANCELLED
        )


def _record_object_storage_drill_progress(
    drill_id: uuid.UUID,
    *,
    phase: str,
    message: str,
) -> None:
    with _get_session() as session:
        object_storage_drill.record_drill_progress(
            session,
            drill_id,
            phase=phase,
            message=message,
        )


def _terminate_process_group(process: subprocess.Popen[str]) -> tuple[str, str]:
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        return process.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        return process.communicate()


@dramatiq.actor(max_retries=0, time_limit=14_400_000)  # 4 hours
def run_pitr_restore_drill(
    drill_id: str,
    command: str,
    actor_email: str | None,
    ip_address: str | None,
    user_agent: str | None,
) -> None:
    _refresh_settings()
    parsed_drill_id = uuid.UUID(drill_id)
    with _get_session() as session:
        row = pitr_drill_ops.claim_queued_drill(session, parsed_drill_id)
        if row is None:
            logger.info("PITR drill %s was not queued; skipping worker run", drill_id)
            return
        pitr_drill_ops.record_drill_progress(
            session,
            parsed_drill_id,
            phase="command_starting",
            message="Worker is launching the configured PITR restore drill command.",
        )

    env = os.environ.copy()
    env.setdefault("LODGE_PITR_DRILL_SOURCE", "manual")
    env["LODGE_PITR_DRILL_ID"] = drill_id
    process: subprocess.Popen[str] | None = None
    try:
        process = subprocess.Popen(
            ["/bin/sh", "-lc", command],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            text=True,
            start_new_session=True,
        )
        deadline = time.monotonic() + settings.pitr_drill_command_timeout_seconds
        while process.poll() is None:
            if _pitr_drill_was_cancelled(parsed_drill_id):
                stdout, stderr = _terminate_process_group(process)
                outcome = STATUS_CANCELLED
                details = {
                    "returncode": process.returncode,
                    "stdout": redact_text(stdout.strip()),
                    "stderr": redact_text(stderr.strip()),
                    "cancelled": True,
                }
                break
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(
                    cmd=command,
                    timeout=settings.pitr_drill_command_timeout_seconds,
                )
            time.sleep(2)
        else:
            stdout, stderr = process.communicate()
            outcome = "success" if process.returncode == 0 else "failure"
            details = {
                "returncode": process.returncode,
                "stdout": redact_text(stdout.strip()),
                "stderr": redact_text(stderr.strip()),
            }
        if outcome == STATUS_CANCELLED:
            _finalize_unverified_pitr_drill(
                drill_id=parsed_drill_id,
                outcome=outcome,
                details=details,
            )
            with _get_session() as session:
                record_event(
                    session=session,
                    event_type="dr.pitr_restore_drill.command.complete",
                    outcome=outcome,
                    actor_email=actor_email,
                    target_type="pitr_restore_drill",
                    target_id=drill_id,
                    ip_address=ip_address,
                    user_agent=user_agent,
                    details=details,
                )
            return
    except subprocess.TimeoutExpired as exc:
        if process is not None:
            stdout, stderr = _terminate_process_group(process)
        else:
            stdout = _decode_process_output(exc.stdout)
            stderr = _decode_process_output(exc.stderr)
        outcome = "failure"
        with _get_session() as session:
            pitr_drill_ops.record_drill_progress(
                session,
                parsed_drill_id,
                phase="timed_out",
                message=(
                    "PITR drill command exceeded the configured timeout; "
                    "marking the drill as failed."
                ),
            )
        details = {
            "returncode": None,
            "stdout": redact_text((stdout or "").strip()),
            "stderr": redact_text((stderr or "").strip()),
            "error": (
                "PITR drill command timed out after "
                f"{settings.pitr_drill_command_timeout_seconds}s"
            ),
        }
    except Exception as exc:  # noqa: BLE001
        outcome = "failure"
        details = {
            "returncode": None,
            "error": redact_text(f"{type(exc).__name__}: {exc}"),
        }

    _finalize_unverified_pitr_drill(
        drill_id=parsed_drill_id,
        outcome=outcome,
        details=details,
    )
    with _get_session() as session:
        record_event(
            session=session,
            event_type="dr.pitr_restore_drill.command.complete",
            outcome=outcome,
            actor_email=actor_email,
            target_type="pitr_restore_drill",
            target_id=drill_id,
            ip_address=ip_address,
            user_agent=user_agent,
            details=details,
        )


@dramatiq.actor(max_retries=0, time_limit=3_600_000)  # 1 hour
def run_object_storage_restore_drill(
    drill_id: str,
    sample_size: int,
    actor_email: str | None,
    ip_address: str | None,
    user_agent: str | None,
) -> None:
    _refresh_settings()
    parsed_drill_id = uuid.UUID(drill_id)
    with _get_session() as session:
        row = object_storage_drill.claim_queued_drill(session, parsed_drill_id)
        if row is None:
            logger.info(
                "Object-storage drill %s was not queued; skipping worker run",
                drill_id,
            )
            return
        try:
            result = object_storage_drill.run_drill(
                session,
                sample_size=sample_size,
                should_cancel=lambda: _object_storage_drill_was_cancelled(
                    parsed_drill_id
                ),
                progress=lambda phase, message: _record_object_storage_drill_progress(
                    parsed_drill_id,
                    phase=phase,
                    message=message,
                ),
            )
        except ValueError as exc:
            result = object_storage_drill.DrillResult(sample_size=0, error=str(exc))
        object_storage_drill.record_drill_finish(session, parsed_drill_id, result=result)
        record_event(
            session=session,
            event_type="dr.object_storage_restore_drill.complete",
            outcome="success" if result.passed else "failure",
            actor_email=actor_email,
            target_type="object_storage_restore_drill",
            target_id=drill_id,
            ip_address=ip_address,
            user_agent=user_agent,
            details={
                "sample_size": result.sample_size,
                "success_count": result.success_count,
                "failure_count": result.failure_count,
                **({"error": result.error} if result.error else {}),
            },
        )


__all__ = [
    "run_object_storage_restore_drill",
    "run_pitr_restore_drill",
]
