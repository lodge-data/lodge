"""Remove a deleted organization's stored data and rows.

``purge_tenant`` deletes every row the tenant owns, but three kinds of data
live outside those rows and would outlive it: the per-asset PostgreSQL table
behind each data table, the Iceberg table (catalog entry and files) behind an
Iceberg data table, and the files under the tenant's object-storage prefix.
``purge_organization`` removes those first, then the rows, in four steps:

1. **Claim.** A short transaction locks the tenant row, checks it is
   soft-deleted and not claimed by a live run, stamps
   ``Tenant.purge_claimed_at`` and commits, which releases the lock.
2. **Final usage.** The usage an administrator's deletion froze is charged
   (``billing.closure.charge_final_usage``), before the invoices go with the
   rows.
3. **Storage.** Iceberg tables, stored files and per-asset tables are removed
   with no tenant lock held. They cannot roll back, so they go before the rows.
4. **Rows.** One short transaction re-locks the tenant, checks the claim is
   still this run's, deletes its guests through the guest service (their rows
   are guarded against bulk deletes by any role), then every other row and
   the tenant (``purge_tenant``), proves nothing is left, and commits.

Every step is idempotent. A run that fails releases its claim and the next
run retries at once; a run that dies leaves the claim to expire after
``PURGE_LEASE``. Either way the next run finds what is left and finishes.

``purge_requested_organizations`` is the every-minute scheduled task that
finishes an organization its own administrator deleted
(``Tenant.purge_requested_at``). It runs in the scheduler's system scope,
because a purge must see every row of the tenant, including projects no
single member can read.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta

from sqlalchemy import update
from sqlmodel import Session, col, or_, select

from backend.core.db.owner_operations import drop_asset_table
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.project_branches.namespace import assert_main_branch_external_mutation
from backend.models.access.guests import Guest
from backend.models.base import utcnow
from backend.models.tables.data_tables import DataTable
from backend.models.tenants.tenants import Tenant
from backend.modules.billing.closure import charge_final_usage
from backend.modules.guests.admin import remove_guest
from backend.modules.metering.resources import tenant_cleanup
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.tenants.lifecycle import (
    PurgeResult,
    TenantLifecycleError,
    lock_purgeable_tenant,
    purge_tenant,
)

logger = logging.getLogger(__name__)

#: Organizations one run of the scheduled task purges; the rest wait a minute.
_PURGES_PER_RUN = 20

#: How long a claim holds off another run. As long as the scheduled task may
#: run (its ``running_timeout``), so a live purge is never taken over.
PURGE_LEASE = timedelta(hours=2)


class PurgeInProgressError(TenantLifecycleError):
    """Raised when another run holds a live claim on the tenant's purge."""


def _remove_iceberg_tables(tables: list[DataTable]) -> None:
    iceberg = [table for table in tables if table.storage_format == "iceberg"]
    if not iceberg:
        return
    from backend.core.tables.iceberg.writer import drop_datatable_table

    for table in iceberg:
        drop_datatable_table(table, strict=True)


def _remove_stored_files(tenant_id: uuid.UUID) -> int:
    with tenant_scope(tenant_id):
        storage = get_object_storage()
        keys = list(storage.list())
        for key in keys:
            storage.delete(key)
    return len(keys)


def _remove_guests(session: Session, tenant_id: uuid.UUID) -> None:
    """Delete guests through the reviewed service before the row walk.

    Guest rows are guarded per row against the connecting role, so even the
    owner-run walk cannot delete them in bulk. Deleting each guest this way
    cascades to its sessions, links, credentials, identities and consents
    under the guest's receipt.
    """
    with tenant_scope(tenant_id):
        guests = session.exec(select(Guest).where(col(Guest.tenant_id) == tenant_id)).all()
        for guest in guests:
            remove_guest(session, guest)


def _claim(session: Session, tenant_id: uuid.UUID) -> tuple[datetime, list[DataTable]]:
    """Claim the purge and read the tenant's data tables; commits, releasing the lock."""
    tenant = lock_purgeable_tenant(session, tenant_id)
    claimed_at = utcnow()
    if tenant.purge_claimed_at is not None and tenant.purge_claimed_at > claimed_at - PURGE_LEASE:
        raise PurgeInProgressError(f"Tenant {tenant_id} is already being purged")
    tenant.purge_claimed_at = claimed_at
    session.add(tenant)
    with tenant_scope(tenant_id):
        tables = list(session.exec(select(DataTable).where(DataTable.tenant_id == tenant_id)).all())
    # Detached copies keep their loaded values across the commit, so the
    # storage step reads no row and holds no transaction open.
    for table in tables:
        session.expunge(table)
    session.commit()
    return claimed_at, tables


def _release_claim(session: Session, tenant_id: uuid.UUID, claimed_at: datetime) -> None:
    """Clear this run's claim after a failure so the next run retries at once.

    A claim another run has since taken over is left alone. Commits.
    """
    session.rollback()
    session.execute(
        update(Tenant)
        .where(col(Tenant.id) == tenant_id, col(Tenant.purge_claimed_at) == claimed_at)
        .values(purge_claimed_at=None)
    )
    session.commit()


def _remove_storage(session: Session, tenant_id: uuid.UUID, tables: list[DataTable]) -> int:
    """Delete Iceberg tables, stored files and per-asset tables; returns the file count."""
    # The tenant is already deleted. Its storage operations are counted and its
    # gauges move, but metering does not refuse an inactive tenant here.
    with tenant_cleanup(tenant_id):
        _remove_iceberg_tables(tables)
        files = _remove_stored_files(tenant_id)
    for table in tables:
        drop_asset_table(session, table.pg_table_name)
        session.commit()
    return files


def _delete_rows(
    session: Session, tenant_id: uuid.UUID, claimed_at: datetime, actor_id: uuid.UUID | None
) -> PurgeResult:
    """Delete the rows in one short transaction, if the claim is still this run's."""
    current = session.exec(
        select(Tenant.purge_claimed_at).where(Tenant.id == tenant_id).with_for_update()
    ).first()
    if current != claimed_at:
        raise PurgeInProgressError(f"Tenant {tenant_id}'s purge claim was taken over")
    _remove_guests(session, tenant_id)
    result = purge_tenant(session, tenant_id, actor_id=actor_id)
    session.commit()
    return result


def purge_organization(
    session: Session, tenant_id: uuid.UUID, *, actor_id: uuid.UUID | None = None
) -> PurgeResult:
    """Charge a deleted organization's frozen usage, then remove its files,
    tables and rows. Commits as it goes.

    Raises ``TenantNotPurgeableError`` for a missing or live tenant and
    ``PurgeInProgressError`` while another run holds the claim. Any other
    failure releases this run's claim, so the next run retries at once, and
    propagates.
    """
    # The whole tenant goes, every branch included: never from inside one branch.
    assert_main_branch_external_mutation("organization purge")
    claimed_at, tables = _claim(session, tenant_id)
    try:
        charge_final_usage(session, tenant_id)
        files = _remove_storage(session, tenant_id, tables)
        result = _delete_rows(session, tenant_id, claimed_at, actor_id)
    except PurgeInProgressError:
        session.rollback()
        raise
    except Exception:
        _release_claim(session, tenant_id, claimed_at)
        raise
    logger.info(
        "Purged tenant %s: %d stored files, %d tables, %d rows",
        tenant_id,
        files,
        len(tables),
        result.total_rows_deleted,
    )
    return result


def _next_requested(session: Session, skip: set[uuid.UUID]) -> uuid.UUID | None:
    stale = utcnow() - PURGE_LEASE
    query = (
        select(Tenant.id)
        .where(
            col(Tenant.purge_requested_at).is_not(None),
            Tenant.status == "deleted",
            or_(col(Tenant.purge_claimed_at).is_(None), col(Tenant.purge_claimed_at) < stale),
        )
        .order_by(col(Tenant.purge_requested_at))
        .limit(1)
    )
    if skip:
        query = query.where(col(Tenant.id).not_in(skip))
    return session.exec(query).first()


def purge_requested_organizations(session: Session) -> int:
    """Purge organizations whose administrator deleted them.

    One organization's failure is logged, its claim released, and it is
    retried on the next run.
    """
    purged = 0
    tried: set[uuid.UUID] = set()
    for _ in range(_PURGES_PER_RUN):
        tenant_id = _next_requested(session, tried)
        session.rollback()
        if tenant_id is None:
            break
        tried.add(tenant_id)
        try:
            purge_organization(session, tenant_id)
            purged += 1
        except PurgeInProgressError:
            session.rollback()
        except Exception:
            logger.exception("Purging deleted tenant %s failed; it is retried", tenant_id)
            session.rollback()
    return purged


def run_organization_purge(session: Session) -> None:
    """Scheduled-task handler for ``purge_requested_organizations``."""
    purge_requested_organizations(session)


__all__ = [
    "PURGE_LEASE",
    "PurgeInProgressError",
    "purge_organization",
    "purge_requested_organizations",
    "run_organization_purge",
]
