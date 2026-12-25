"""Shared rollback behavior when a worker loses its resolution lease."""

from __future__ import annotations

from typing import Protocol

from sqlmodel import Session

from backend.modules.ontology.identity_resolution.runs.run_leases import (
    ResolutionRunLeaseLost,
)


class LeaseAssertion(Protocol):
    def assert_lease(self) -> None: ...


def assert_checkpoint_lease_or_rollback(
    session: Session,
    checkpoint_store: LeaseAssertion | None,
) -> None:
    """Reject stale terminal writes and discard their pending transaction."""

    if checkpoint_store is None:
        return
    try:
        checkpoint_store.assert_lease()
        return
    except ResolutionRunLeaseLost:
        session.rollback()
        raise


__all__ = ["assert_checkpoint_lease_or_rollback"]
