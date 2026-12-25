"""Select worker slots fairly and recover supervised VM workers."""

from __future__ import annotations

import logging
import os
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.ops.worker_owner_lock import stopped_owner_lock
from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering.reconcile import release_verified_worker_slot

logger = logging.getLogger(__name__)
_owner_cleanup_cursor = ""
_MAX_OWNER_SLOTS = 32


def next_worker_slot(
    session: Session, provider: str
) -> tuple[uuid.UUID, uuid.UUID | None, dict[str, Any]] | None:
    details = UsageAdmission.details
    row = session.exec(
        select(UsageAdmission)
        .where(
            UsageAdmission.metric == "compute_ms",
            UsageAdmission.payer == "lodge",
            col(UsageAdmission.actual).is_(None),
            details["kind"].astext == "job",
            details["execution_owner"]["provider"].astext == provider,
            func.coalesce(details["concurrency_released"].astext, "false") != "true",
        )
        .order_by(
            details["recovery_checked_at"].astext.asc().nulls_first(),
            col(UsageAdmission.started_at),
        )
        .limit(1)
        .with_for_update(skip_locked=True)
    ).first()
    if row is None:
        return None
    owner = row.details["execution_owner"]
    result = (row.id, row.tenant_id, owner)
    row.details = {**row.details, "recovery_checked_at": datetime.now(UTC).isoformat()}
    session.add(row)
    session.commit()
    return result


def recover_one_vm_worker_slot(session: Session) -> int:
    """Release a VM slot only while holding its stopped process tree's lock."""
    directory = settings.worker_recovery_lock_dir
    if not directory:
        return 0
    recovered = _recover_one_vm_worker_slot(session, directory)
    _remove_idle_owner_file(session, directory)
    return recovered


def _recover_one_vm_worker_slot(session: Session, directory: str) -> int:
    candidate = next_worker_slot(session, "docker_vm")
    if candidate is None:
        return 0
    _admission_id, _tenant_id, owner = candidate
    token = owner.get("execution") if isinstance(owner, dict) else None
    if not isinstance(token, str):
        return 0
    with stopped_owner_lock(directory, token) as stopped:
        if not stopped:
            return 0
        return release_owner_slots(
            session,
            owner,
            evidence=(
                f"VM worker process tree {token} no longer holds its ownership lock at "
                f"{datetime.now(UTC).isoformat()}"
            ),
        )


def release_owner_slots(session: Session, owner: dict[str, Any], *, evidence: str) -> int:
    """Release a bounded set of slots for the same independently verified owner."""
    details = UsageAdmission.details
    candidates = session.exec(
        select(UsageAdmission.id, UsageAdmission.tenant_id)
        .where(
            UsageAdmission.metric == "compute_ms",
            UsageAdmission.payer == "lodge",
            col(UsageAdmission.actual).is_(None),
            details["kind"].astext == "job",
            details["execution_owner"] == owner,
            func.coalesce(details["concurrency_released"].astext, "false") != "true",
        )
        .order_by(col(UsageAdmission.started_at), col(UsageAdmission.id))
        .limit(_MAX_OWNER_SLOTS)
    ).all()
    recovered = 0
    for admission_id, tenant_id in candidates:
        try:
            release_verified_worker_slot(
                session,
                tenant_id=tenant_id,
                admission_id=admission_id,
                expected_owner=owner,
                evidence=evidence,
            )
        except ValueError:
            session.rollback()
            logger.info("Worker admission %s changed during recovery", admission_id)
            continue
        session.commit()
        recovered += 1
    return recovered


def _remove_idle_owner_file(session: Session, directory: str) -> None:
    """Retire one stopped owner's file after every usage admission settles."""
    global _owner_cleanup_cursor
    first = following = None
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                try:
                    if str(uuid.UUID(entry.name)) != entry.name:
                        continue
                except ValueError:
                    continue
                if first is None or entry.name < first:
                    first = entry.name
                if entry.name > _owner_cleanup_cursor and (
                    following is None or entry.name < following
                ):
                    following = entry.name
    except OSError:
        logger.exception("Cannot inspect VM worker ownership directory")
        return
    token = following or first
    if token is None:
        return
    _owner_cleanup_cursor = token
    with stopped_owner_lock(directory, token) as stopped:
        if not stopped:
            return
        details = UsageAdmission.details
        open_admission = session.exec(
            select(UsageAdmission.id)
            .where(
                col(UsageAdmission.actual).is_(None),
                details["execution_owner"]["provider"].astext == "docker_vm",
                details["execution_owner"]["execution"].astext == token,
            )
            .limit(1)
        ).first()
        if open_admission is not None:
            return
        try:
            os.unlink(os.path.join(directory, token))
        except FileNotFoundError:
            # Another scheduler already removed it.
            pass
