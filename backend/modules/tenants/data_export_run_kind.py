"""Shared runtime declaration for organization data export jobs.

Separate from :mod:`backend.modules.tenants.data_export_runs` because the
dispatch function reaches the worker module, and the run's read model needs
the kind to compute health without importing the lifecycle helpers.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from backend.core.runtime import RunKind
from backend.models.tenants.data_exports import TENANT_DATA_EXPORT_STATUSES, TenantDataExport


def _actor() -> Any:
    """The actor ``dispatch`` sends to; imported on use (the worker imports back)."""

    from backend.workers.tenant_data_exports import run_tenant_data_export

    return run_tenant_data_export


def dispatch_tenant_data_export(
    *,
    run_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
) -> None:
    """Offer a queued export; the worker claims its execution lease.

    An export belongs to the organization, not to a branch, so the selected
    branch is never forwarded.
    """

    _actor().send(str(run_id))


TENANT_DATA_EXPORT_RUN_KIND = RunKind(
    name="tenant_data_export",
    model=TenantDataExport,
    statuses=TENANT_DATA_EXPORT_STATUSES,
    work_unit="table",
    lease_ttl=timedelta(minutes=5),
    heartbeat_interval=timedelta(seconds=60),
    reclaim_grace=timedelta(minutes=5),
    # Progress is written every few thousand rows and after every file, so a
    # silent half hour means the worker is stuck, not busy.
    stall_after=timedelta(minutes=30),
    queued_stall_after=timedelta(minutes=5),
    dispatch_ttl=timedelta(minutes=2),
    max_duration=timedelta(hours=24),
    # A worker restarted by a deploy loses its local scratch archive, and a
    # fresh attempt rebuilds the archive from the start without side effects.
    max_attempts=3,
    statement_timeout=timedelta(minutes=30),
    lock_timeout=timedelta(seconds=10),
    branch_scoped=False,
    dispatch=dispatch_tenant_data_export,
    offer_actor=_actor,
)


__all__ = ["TENANT_DATA_EXPORT_RUN_KIND", "dispatch_tenant_data_export"]
