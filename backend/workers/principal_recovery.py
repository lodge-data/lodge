"""Recover a queued job's recorded viewer without opening the system pool."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text

from backend.core.middleware.principal_context import AccessPrincipal, in_http_request
from backend.core.middleware.tenant_context import get_tenant_id, set_current_tenant_id


def recover_job_principal(message: Any) -> AccessPrincipal | None:
    from backend.workers.access_context import principal_worker_active
    from backend.workers.runtime import get_session

    if not principal_worker_active() or in_http_request():
        raise RuntimeError("principal recovery requires an explicit principal worker scope")
    if not message.args:
        raise ValueError("principal job requires a persisted identifier")
    job = uuid.UUID(str(message.args[0]))
    with get_session() as session:
        row = session.execute(
            text("SELECT * FROM lodge_worker_principal(:actor, :job)"),
            {"actor": message.actor_name, "job": job},
        ).one_or_none()
    if row is None:
        return None
    kind, principal_id, tenant = row
    if kind not in ("user", "service_account"):
        # No persisted job records the project a guest or app principal reads.
        raise ValueError("a queued job cannot restore a guest or app principal")
    ambient = get_tenant_id()
    if ambient is not None and ambient != tenant:
        raise ValueError("queued job tenant does not match its persisted owner")
    set_current_tenant_id(tenant)
    return AccessPrincipal(kind, principal_id)
