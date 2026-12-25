"""Who may override or discard a person's resolution decisions from the admin API."""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.modules.ontology.identity_resolution.runs.reset_human_decisions import (
    count_human_decisions,
)
from backend.modules.ontology.resolution.cannot_link_guard import (
    CannotLinkOverride,
    ProtectedCannotLinkError,
)


def person_override(
    user: AuthUser,
    *,
    actor_id: uuid.UUID,
    decision_ids: list[uuid.UUID],
    note: str | None,
) -> CannotLinkOverride | None:
    """The caller's override of ``decision_ids``, which only a signed-in person may make.

    A request carrying an API key is an agent deciding for the key's owner (the
    MCP connector authenticates that way, ``decided_via``), and a service
    account is a machine, so both are refused: a person's cannot-link changes
    only through another person's explicit decision.
    """

    if not decision_ids:
        return None
    _require_person(user, action="override a human cannot-link decision")
    return CannotLinkOverride(actor_id=actor_id, decision_ids=frozenset(decision_ids), note=note)


def confirm_human_decision_discard(
    session: Session,
    user: AuthUser,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    confirmed: int,
) -> None:
    """A restart may discard people's decisions only when a person states their count.

    The worker checks the count again before it deletes anything, so a decision
    recorded between this request and the reset refuses the reset.
    """

    _require_person(user, action="discard people's resolution decisions")
    current = count_human_decisions(session, tenant_id=tenant_id, project_id=project_id)
    if confirmed != current:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "human_decision_count_mismatch",
                "message": (
                    f"This project has {current} human resolution decision(s) (merges and "
                    f"cannot-links), not {confirmed}. Set discard_human_decisions={current} "
                    "to discard them, or omit it to keep them through the restart."
                ),
                "human_decision_count": current,
            },
        )


def _require_person(user: AuthUser, *, action: str) -> None:
    # A browser session is the only principal without granted scopes; API keys,
    # delegated project principals and app viewers all carry them
    # (require_branch_merge_permission draws the same line).
    if (
        user.principal_kind != "user"
        or user.api_key_id is not None
        or user.granted_scopes is not None
    ):
        raise HTTPException(
            status_code=403,
            detail=(
                f"Only a person signed in to Lodge can {action}. "
                "API keys, agents and service accounts cannot."
            ),
        )


def cannot_link_conflict(exc: ProtectedCannotLinkError) -> HTTPException:
    """409 naming every blocking decision, so the client can show and override them."""

    return HTTPException(status_code=409, detail=exc.detail())


__all__ = ["cannot_link_conflict", "confirm_human_decision_discard", "person_override"]
