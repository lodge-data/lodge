"""Keep an atomic resolution pass alive during external adjudication."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import text
from sqlmodel import Session

logger = logging.getLogger(__name__)


@contextmanager
def active_scoring_transaction(session: Session) -> Iterator[None]:
    """Suspend PostgreSQL's idle timeout only while the scorer owns this transaction.

    The worker's deadline, renewable lease, and cancellation still govern the
    active run. Committing here would expose an incomplete resolution pass.
    SET LOCAL cannot leak into a subsequent transaction on the pooled connection.
    """
    connection = session.connection()
    if connection.dialect.name != "postgresql":
        yield
        return

    transaction = connection.get_transaction()
    previous = connection.execute(text("SHOW idle_in_transaction_session_timeout")).scalar_one()
    connection.execute(text("SET LOCAL idle_in_transaction_session_timeout = 0"))

    def restore() -> None:
        if (
            not connection.closed
            and not connection.invalidated
            and session.is_active
            and transaction is not None
            and transaction.is_active
            and connection.get_transaction() is transaction
        ):
            connection.execute(
                text("SELECT set_config('idle_in_transaction_session_timeout', :value, true)"),
                {"value": previous},
            )

    try:
        yield
    except BaseException:
        try:
            restore()
        except Exception:
            # A failed database transaction cannot accept SET. Preserve the
            # scorer's original failure; the owning worker rolls it back.
            logger.exception("Could not restore scoring transaction idle timeout")
        raise
    else:
        restore()
