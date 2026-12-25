"""Items a connection lost because its login now signs in as another account.

When someone confirms switching a login to a different provider account, the
login remembers the account it read as before (``previous_provider_login``).
Items shared only with that earlier account stop opening, and each one would
otherwise read as deleted or moved. Run health and the connection page name the
real cause once instead: the items are not shared with the account the login
now uses, and they were last read as the earlier one.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from sqlmodel import Session, col

from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.models.connectors.accounts import ConnectorAccount

#: Failures a change of account explains: the items it was set to read are
#: gone or refused. A revoked sign-in or a broken key has its own fix.
ITEM_REFUSAL_KINDS = frozenset(
    {ConnectorErrorKind.FOLDER_NOT_FOUND.value, ConnectorErrorKind.PERMISSION_DRIFT.value}
)


@dataclass(frozen=True)
class LoginChange:
    """The account a connection reads as now, and the one it read as before."""

    now: str
    before: str

    def items_sentence(self, count: int, kind: str) -> str:
        noun = kind if count == 1 else f"{kind}s"
        verb = "isn't" if count == 1 else "aren't"
        last = "It was" if count == 1 else "They were"
        return (
            f"{count} {noun} {verb} shared with {self.now}, the account this login now uses. "
            f"{last} last read as {self.before}. "
            f"Sign in as {self.before} again, or pick replacements."
        )

    def connection_sentence(self) -> str:
        return (
            f"The items this connection reads aren't shared with {self.now}, "
            f"the account this login now uses. They were last read as {self.before}. "
            f"Sign in as {self.before} again, or pick replacements."
        )


def _changed(now: str | None, before: str | None) -> LoginChange | None:
    if not now or not before or now.casefold() == before.casefold():
        return None
    return LoginChange(now=now, before=before)


def login_changes(session: Session, connectors: Iterable[Any]) -> dict[uuid.UUID, LoginChange]:
    """Each connection whose login was switched to another account, by connection id."""
    connectors = list(connectors)
    account_ids = {row.account_id for row in connectors if row.account_id is not None}
    accounts: dict[uuid.UUID, tuple[str | None, str | None]] = {}
    if account_ids:
        accounts = {
            account_id: (now, before)
            for account_id, now, before in session.execute(
                sa.select(
                    col(ConnectorAccount.id),
                    col(ConnectorAccount.provider_login),
                    col(ConnectorAccount.previous_provider_login),
                ).where(col(ConnectorAccount.id).in_(account_ids))
            )
        }
    changes: dict[uuid.UUID, LoginChange] = {}
    for row in connectors:
        now, before = (
            accounts.get(row.account_id, (None, None))
            if row.account_id is not None
            else (row.provider_login, row.previous_provider_login)
        )
        change = _changed(now, before)
        if change is not None:
            changes[row.id] = change
    return changes


def lost_to_change(
    skipped: list[dict[str, str]], change: LoginChange | None
) -> list[dict[str, str]]:
    """The skipped items refused to the account the login switched to."""
    if change is None:
        return []
    return [
        item for item in skipped if str(item.get("login", "")).casefold() == change.now.casefold()
    ]


__all__ = ["ITEM_REFUSAL_KINDS", "LoginChange", "login_changes", "lost_to_change"]
