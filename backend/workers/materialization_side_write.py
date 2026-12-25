"""Lease-fenced commits for independently persisted materialization ledgers."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from contextlib import nullcontext

from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.runtime import apply_run_timeouts, lock_run_for_commit
from backend.core.runtime.contract import RunKind


def commit_materialization_side_write(
    *,
    get_session: Callable[[], Session],
    tenant_id: uuid.UUID | None,
    run_kind: RunKind,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    check_lease: Callable[[], None],
    operation: Callable[[Session], None],
    source_session: Session | None = None,
) -> None:
    """Commit an idempotent side ledger only while the caller owns the run."""

    with tenant_scope(tenant_id), get_session() as session:
        from backend.modules.ontology.tabular_mapping.materialization.input_writes import (
            materialization_side_input_writer,
        )

        admission = (
            materialization_side_input_writer(
                source_session, session, run_id=run_id, lease_token=lease_token
            )
            if source_session is not None
            else nullcontext()
        )
        with admission:
            apply_run_timeouts(session, run_kind)
            operation(session)
            check_lease()
            lock_run_for_commit(session, run_kind, run_id, lease_token)
            session.commit()


__all__ = ["commit_materialization_side_write"]
