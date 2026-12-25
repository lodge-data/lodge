"""What a project's open sign-in requests show the people in it.

The teammate asked sees, for each source, what their login must allow and
which of their logins already fit; editors also see requests waiting on others.
"""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlmodel import Session, col, select

from backend.api.connectors.login_request_flow import person_name
from backend.api.connectors.switch_account import check_login, runs_unattended
from backend.api.deps import hydrate_users_by_id
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.login_requests import ConnectorLoginRequest


def _needs(
    session: Session, connector: ConnectorConfig, actions: dict[uuid.UUID, list[str]]
) -> dict:
    """What the teammate's login must allow so the source loses nothing."""
    current = actions.get(connector.account_id) if connector.account_id is not None else None
    return {
        "allowed_actions": list(current) if current is not None else ["read"],
        "background": runs_unattended(session, connector),
    }


def _fitting_logins(
    session: Session, connector: ConnectorConfig, own: list[ConnectorAccount], user_id: uuid.UUID
) -> list[dict]:
    """The teammate's logins the source can switch to with nothing lost, newest first.

    The same checks the answer runs, so every login offered is one that works.
    """
    fitting: list[dict] = []
    for account in own:
        if account.connector_type != connector.connector_type or account.id == connector.account_id:
            continue
        try:
            lost = check_login(session, connector, account, actor_id=user_id)
        except HTTPException:
            continue
        if not lost:
            fitting.append(
                {
                    "id": str(account.id),
                    "display_name": account.display_name,
                    "created_at": account.created_at.isoformat(),
                }
            )
    return fitting


def list_open(
    session: Session, *, user_id: uuid.UUID, project_id: uuid.UUID, can_edit: bool
) -> dict:
    """Open requests in the project: those for the caller, and (for editors) the rest."""
    statement = (
        select(ConnectorLoginRequest)
        .where(ConnectorLoginRequest.project_id == project_id)
        .where(ConnectorLoginRequest.status == "pending")
        .order_by(col(ConnectorLoginRequest.created_at))
    )
    if not can_edit:
        statement = statement.where(ConnectorLoginRequest.recipient_user_id == user_id)
    rows = session.exec(statement).all()
    people_ids = {row.requested_by_user_id for row in rows} | {
        row.recipient_user_id for row in rows
    }
    people = {
        person_id: person_name(person)
        for person_id, person in hydrate_users_by_id(session, list(people_ids)).items()
    }
    visible = [
        (row, connector)
        for row in rows
        if (connector := visible_scoped_row_or_none(session, ConnectorConfig, row.connector_id))
        is not None
    ]
    incoming_accounts = {
        connector.account_id
        for row, connector in visible
        if row.recipient_user_id == user_id and connector.account_id is not None
    }
    actions = (
        {
            account_id: list(allowed)
            for account_id, allowed in session.exec(
                select(ConnectorAccount.id, ConnectorAccount.allowed_actions).where(
                    col(ConnectorAccount.id).in_(incoming_accounts)
                )
            ).all()
        }
        if incoming_accounts
        else {}
    )
    incoming_types = {
        connector.connector_type for row, connector in visible if row.recipient_user_id == user_id
    }
    own = (
        list(
            session.exec(
                select(ConnectorAccount)
                .where(ConnectorAccount.owner_user_id == user_id)
                .where(col(ConnectorAccount.connector_type).in_(incoming_types))
                .where(ConnectorAccount.status == "active")
                .order_by(col(ConnectorAccount.created_at).desc(), col(ConnectorAccount.id))
            ).all()
        )
        if incoming_types
        else []
    )
    incoming: list[dict] = []
    outgoing: list[dict] = []
    for row, connector in visible:
        item = {
            "id": str(row.id),
            "connector_id": str(row.connector_id),
            "connector_name": connector.display_name,
            "connector_type": row.connector_type,
            "requested_by": {
                "id": str(row.requested_by_user_id),
                "name": people.get(row.requested_by_user_id),
            },
            "recipient": {
                "id": str(row.recipient_user_id),
                "name": people.get(row.recipient_user_id),
            },
            "created_at": row.created_at.isoformat(),
        }
        if row.recipient_user_id == user_id:
            incoming.append(
                {
                    **item,
                    "needs": _needs(session, connector, actions),
                    "logins": _fitting_logins(session, connector, own, user_id),
                }
            )
        else:
            outgoing.append(item)

    # Requests sent together share a timestamp; name order keeps them stable.
    def order(item: dict) -> tuple[str, str]:
        return (item["created_at"], item["connector_name"].lower())

    return {
        "incoming": sorted(incoming, key=order),
        "outgoing": sorted(outgoing, key=order),
        "can_ask": can_edit,
    }


__all__ = ["list_open"]
