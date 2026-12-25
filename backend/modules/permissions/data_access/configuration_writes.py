"""Issue narrowly scoped receipts for non-owner configuration transactions."""

import uuid
from collections.abc import Iterable

from sqlalchemy import text
from sqlmodel import Session


def authorize_configuration_write(
    session: Session,
    project_id: uuid.UUID,
    actor_id: uuid.UUID,
    *,
    operation: str,
    targets: Iterable[str],
) -> None:
    # Worker and migration sessions already own these tables. Request sessions
    # never do, so they must prove the exact checked operation to PostgreSQL.
    if not session.scalar(text("SELECT row_security_active('access_rules'::regclass)")):
        return
    from backend.modules.permissions.data_access.admin_writes import authorize_admin_transaction

    authorize_admin_transaction(session, project_id, actor_id, operation=operation, targets=targets)
