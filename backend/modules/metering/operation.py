"""Meter synchronous resource operations at their execution boundary."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext

from sqlmodel import Session

from backend.config import settings
from backend.core.db.session import get_control_session
from backend.core.middleware.project_context import get_project_id
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.metering.admission import settle
from backend.modules.metering.request_lease import current_lease
from backend.modules.metering.resources import admit_scoped_resources, in_tenant_cleanup

logger = logging.getLogger(__name__)


@contextmanager
def resource_operation(
    *,
    metric: str,
    quantity: int = 1,
    operation: str,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    session: Session | None = None,
    enforce: bool = True,
) -> Iterator[None]:
    """Commit admission before calling a provider; count failed attempts too."""
    if in_tenant_cleanup(tenant_id):
        # A purge is never refused by allowances or a write block.
        enforce = False
    if (
        tenant_id is None
        and settings.deployment_resource_limits is None
        and not settings.metering_enabled
    ):
        yield
        return

    # Inside an HTTP request, storage operations count against one reservation
    # per request (``request_lease``). A caller that passes its own session
    # wants the admission inside its transaction and keeps the per-call path.
    lease = current_lease() if session is None else None
    if lease is not None and lease.take(
        metric=metric,
        tenant_id=tenant_id,
        project_id=project_id,
        quantity=quantity,
        enforce=enforce,
    ):
        yield
        return

    def session_context():
        return nullcontext(session) if session is not None else get_control_session()

    with session_context() as active_session:
        rows = admit_scoped_resources(
            active_session,
            tenant_id=tenant_id,
            project_id=project_id,
            quantities={metric: quantity},
            operation_id=uuid.uuid4(),
            kind="operation",
            enforce=enforce,
        )
        reservations = [(row.id, row.tenant_id) for row in rows]
        for row in rows:
            row.details = {**row.details, "operation": operation}
        active_session.commit()
    failed = True
    try:
        yield
        failed = False
    finally:
        if reservations:
            try:
                with session_context() as active_session:
                    for admission_id, scope in reservations:
                        settle(
                            active_session,
                            admission_id=admission_id,
                            tenant_id=scope,
                            actual=quantity,
                            failed=failed,
                        )
                    active_session.commit()
            except Exception:
                logger.exception(
                    "Resource settlement failed; reservations=%s actual=%s", reservations, quantity
                )


def provider_operation(provider: str, operation: str):
    return resource_operation(
        metric="external_provider_requests",
        operation=f"{provider}.{operation}",
        tenant_id=get_tenant_id(),
        project_id=get_project_id(),
    )
