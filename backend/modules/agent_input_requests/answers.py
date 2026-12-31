"""Answer validation: an answer must fit its card and match what really exists.

``invite`` and ``connect`` answers are claims about project state ("I added
this person", "I connected this source"). They are checked against that state
so an agent never resumes on a claim that is not true.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.connectors.service_state import connection_in_service
from backend.models.access.users import User
from backend.models.agent_input_requests import AgentInputRequest
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.agent_input_requests.schemas import MAX_FREE_TEXT_ANSWER_CHARS
from backend.modules.communications.email_sender import is_email_shaped

INVITE_ROLES = ("member", "admin")


class InputAnswerError(ValueError):
    """The answer does not fit the card, or claims state that does not exist."""


def validate_answer(
    session: Session,
    *,
    project: Project,
    request: AgentInputRequest,
    answer: Any,
    user_id: uuid.UUID,
) -> Any:
    """Return the normalized answer to store, or raise ``InputAnswerError``."""

    if request.kind == "choose":
        values = [str(option.get("value")) for option in request.options]
        if not isinstance(answer, str) or answer not in values:
            raise InputAnswerError(f"answer must be one of the option values: {values}")
        return answer
    if request.kind == "confirm":
        if not isinstance(answer, bool):
            raise InputAnswerError("answer must be true or false")
        return answer
    if request.kind == "free_text":
        if not isinstance(answer, str) or not answer.strip():
            raise InputAnswerError("answer must be non-empty text")
        if len(answer) > MAX_FREE_TEXT_ANSWER_CHARS:
            raise InputAnswerError(
                f"answer is {len(answer)} characters; the limit is {MAX_FREE_TEXT_ANSWER_CHARS}"
            )
        return answer
    if request.kind == "invite":
        return _validate_invite(session, project=project, answer=answer)
    if request.kind == "connect":
        return _validate_connect(
            session, project=project, request=request, answer=answer, user_id=user_id
        )
    raise InputAnswerError(f"unknown card kind {request.kind!r}")


def _validate_invite(session: Session, *, project: Project, answer: Any) -> dict[str, str]:
    if not isinstance(answer, dict) or set(answer) != {"email", "role"}:
        raise InputAnswerError('answer must be {"email": ..., "role": "member" or "admin"}')
    email = answer.get("email")
    role = answer.get("role")
    if not isinstance(email, str) or not is_email_shaped(email.strip()):
        raise InputAnswerError("answer.email must be an email address")
    if role not in INVITE_ROLES:
        raise InputAnswerError(f"answer.role must be one of {list(INVITE_ROLES)}")
    normalized = email.strip().lower()
    user_id = session.exec(select(User.id).where(func.lower(User.email) == normalized)).first()
    is_member = user_id is not None and (
        user_id == project.owner_id
        or session.exec(
            select(ProjectMember.id).where(
                col(ProjectMember.project_id) == project.id,
                col(ProjectMember.user_id) == user_id,
            )
        ).first()
        is not None
    )
    if not is_member:
        raise InputAnswerError(
            f"{normalized} is not a member of this project yet. Add them to the project, "
            "then answer the card."
        )
    return {"email": normalized, "role": str(role)}


def _validate_connect(
    session: Session,
    *,
    project: Project,
    request: AgentInputRequest,
    answer: Any,
    user_id: uuid.UUID,
) -> dict[str, Any]:
    if (
        not isinstance(answer, dict)
        or answer.get("connected") is not True
        or set(answer) != {"connected", "connector_type", "connector_id"}
    ):
        raise InputAnswerError("answer must identify the connection that was completed")
    if answer.get("connector_type") != request.connector_type:
        raise InputAnswerError(
            f"this card asks for a {request.connector_type} connection, "
            f"not {answer.get('connector_type')!r}"
        )
    try:
        connector_id = uuid.UUID(str(answer["connector_id"]))
    except (TypeError, ValueError):
        raise InputAnswerError("answer.connector_id must identify a connection") from None
    connector = session.exec(
        select(ConnectorConfig).where(
            col(ConnectorConfig.id) == connector_id,
            col(ConnectorConfig.project_id) == project.id,
            col(ConnectorConfig.tenant_id) == project.tenant_id,
            col(ConnectorConfig.connector_type) == request.connector_type,
        )
    ).first()
    if connector is None or not connection_in_service(connector.status, connector.last_error_kind):
        raise InputAnswerError(
            "This connection is unavailable. Connect it again, then answer the card."
        )
    from starlette.exceptions import HTTPException

    from backend.core.connectors.security.accounts import require_credential_release

    try:
        require_credential_release(session, connector, actor_id=user_id)
        requester_id = request.requested_by_user_id
        if requester_id != user_id:
            require_credential_release(
                session, connector, actor_id=requester_id, background=requester_id is None
            )
        if request.payload.get("require_background") is True and requester_id is not None:
            require_credential_release(session, connector, actor_id=requester_id, background=True)
    except HTTPException as exc:
        if exc.status_code != 403:
            raise
        raise InputAnswerError(
            "This connection does not have the access needed for this setup. "
            "Check its access settings."
        ) from exc
    return {
        "connected": True,
        "connector_type": request.connector_type,
        "connector_id": str(connector_id),
    }


__all__ = ["INVITE_ROLES", "InputAnswerError", "validate_answer"]
