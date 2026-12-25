"""Whether a connection is in service: may sync, take events, release its sign-in and act.

Repeated rate limits, outages or network failures put a connection in error so
the person sees it, but nothing is wrong with its sign-in or settings. Its
pipelines keep starting syncs on their schedules (backing off as failures
grow), and those syncs must be able to run: the first success returns the
connection to active on its own. An error that retrying cannot fix holds the
connection until someone repairs it.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlmodel import Session, col

from backend.core.connectors.sources.errors import TRANSIENT_KIND_VALUES
from backend.models.access.users import User
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig


def connection_in_service(status: str, last_error_kind: str | None) -> bool:
    return status == "active" or (status == "error" and last_error_kind in TRANSIENT_KIND_VALUES)


def in_service_clause() -> sa.ColumnElement[bool]:
    """``connection_in_service`` as a SQL condition on ``ConnectorConfig``."""
    return sa.or_(
        col(ConnectorConfig.status) == "active",
        sa.and_(
            col(ConnectorConfig.status) == "error",
            col(ConnectorConfig.last_error_kind).in_(TRANSIENT_KIND_VALUES),
        ),
    )


def stopped_connection_reason(
    session: Session, connector: ConnectorConfig, *, name_owner: bool = False
) -> str | None:
    """Why a connection stopped by its last error cannot run, and who can restart it.

    None for a connection out of service for another reason (paused, being
    set up, disconnected): its caller's own message already fits those.
    ``name_owner`` adds the owner's display name, for readers who manage the
    project's pipelines and can already see who owns each login; provider and
    writer errors can travel further, so they say only "its owner".

    The connection exists, so "connect an account" or "unavailable" sends the
    reader to the wrong fix. Only a login's owner can resume it, by saving the
    connection's settings or signing in again, so the sentence names them.
    """
    if connector.status != "error":
        return None
    stopped = f"{connector.display_name} is stopped by the error from its last sync."
    account = session.get(ConnectorAccount, connector.account_id) if connector.account_id else None
    if account is None:
        return f"{stopped} Open the connection and save it, or sign in again, to start it again."
    person = (
        session.get(User, account.owner_user_id)
        if name_owner and account.owner_user_id is not None
        else None
    )
    who = f"its owner, {person.display_name}," if person is not None else "its owner"
    return (
        f"{stopped} Ask {who} to open the connection and save it, or sign in again, "
        "to start it again."
    )
