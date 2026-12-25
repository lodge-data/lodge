"""Recoverable Library transfer actor; content always runs as its live viewer."""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta

import dramatiq
from sqlalchemy import or_
from sqlmodel import Session, col, select

from backend.core.db.session import get_session
from backend.models.assets.library_transfers import LibraryTransfer
from backend.models.base import utcnow

logger = logging.getLogger(__name__)


@dramatiq.actor(queue_name="background", max_retries=0, time_limit=24 * 60 * 60 * 1000)
def run_library_transfer(job_id: str) -> None:
    from backend.modules.library.transfers.archive_run import cleanup_terminal_archive, run_archive
    from backend.modules.library.transfers.control import (
        TransferCancelled,
        TransferControl,
        TransferLeaseLost,
        claim,
    )
    from backend.modules.library.transfers.copy_run import run_copy
    from backend.modules.library.transfers.plan import build_plan
    from backend.modules.object_storage.read_bindings import viewer_binding_scope
    from backend.modules.object_storage.tenant_scoped import project_storage_scope

    claimed = claim(uuid.UUID(job_id))
    if claimed is None:
        cleanup_terminal_archive(uuid.UUID(job_id))
        return
    lease, admitted = claimed
    control = TransferControl(uuid.UUID(job_id), lease)
    project, tenant, request = admitted["project_id"], admitted["tenant_id"], admitted["request"]
    try:
        with (
            viewer_binding_scope(request["binding"]) as user,
            project_storage_scope(tenant, project),
        ):
            with get_session() as session:
                build_plan(session, project, user, request, control)
        if request["operation"] == "copy":
            run_copy(project, tenant, request, control)
            control.finish("succeeded")
        elif request["operation"] == "download":
            run_archive(project, tenant, request, control)
        else:
            raise ValueError("Unsupported Library transfer")
    except TransferCancelled:
        control.finish("cancelled")
    except TransferLeaseLost:
        logger.info("Library transfer delivery %s no longer owns its lease", job_id)
    except Exception:
        logger.exception("Library transfer %s failed", job_id)
        control.finish(
            "failed", error="The transfer could not complete. Check source access and try again."
        )


def recover_library_transfers(session: Session) -> int:
    """Redeliver bounded stale jobs; claim() prevents concurrent execution."""
    now = utcnow()
    jobs = session.exec(
        select(LibraryTransfer.id, LibraryTransfer.tenant_id)
        .where(
            or_(
                (col(LibraryTransfer.state) == "queued")
                & (col(LibraryTransfer.updated_at) < now - timedelta(minutes=2)),
                (col(LibraryTransfer.state) == "running")
                & (col(LibraryTransfer.lease_until) < now),
                col(LibraryTransfer.state).in_(("failed", "cancelled"))
                & col(LibraryTransfer.archive_key).is_not(None),
            )
        )
        .order_by(col(LibraryTransfer.updated_at), col(LibraryTransfer.id))
        .limit(25)
    ).all()
    dispatched = 0
    for job, tenant in jobs:
        try:
            run_library_transfer.send_with_options(
                args=(str(job),), tenant_id=str(tenant) if tenant else None
            )
            dispatched += 1
        except Exception:
            logger.exception("Cannot recover Library transfer %s", job)
    return dispatched
