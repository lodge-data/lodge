"""Native HTTP admission recorded on the exact originating agent message."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import HTTPException
from sqlmodel import Session, col, select

from backend.core.auth.api_key_origin import current_api_key_origin
from backend.core.auth.base import AuthUser
from backend.core.auth.request_identity import verified_http_caller, verified_http_caller_scope
from backend.core.authz.memo import authz_memo_scope
from backend.core.authz.resolver import resolve_project_authz
from backend.core.middleware.principal_context import get_access_principal, in_http_request
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.communications.conversations import (
    NATIVE_MODEL_ADMISSIONS_KEY,
    Conversation,
    Message,
)
from backend.modules.ontology.identity_resolution.model_delegation import (
    MODEL_DELEGATION_INTENT,
    native_model_admission_scope,
    seal_native_agent_admission,
    verify_native_agent_admission,
)
from backend.modules.permissions.disclosure import is_public_disclosure

NativeModelAdmissionRef = tuple[uuid.UUID, uuid.UUID]
_SCHEMA = "lodge.m2.native_agent.v1"


def _native_http_caller(caller: AuthUser) -> bool:
    principal = get_access_principal()
    verified = verified_http_caller()
    return (
        in_http_request()
        and verified is not None
        and verified == caller
        and not is_public_disclosure()
        and principal is not None
        and principal.kind == "user"
        and principal.principal_id == caller.user_id
        and caller.principal_kind == "user"
        and not caller.public_app_viewer
        and caller.api_key_id is None
        and caller.granted_scopes is None
        and caller.granted_project_ids is None
        and not caller.delegated_project_authority
        and not caller.force_password_change
        and not current_api_key_origin()
    )


def save_native_model_admission(
    session_factory,
    *,
    project_id: uuid.UUID,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID | None,
    caller: AuthUser,
) -> NativeModelAdmissionRef | None:
    """Only actual native HTTP may save intent; empty origin is never proof by itself."""
    if not _native_http_caller(caller):
        return None
    with session_factory() as session:
        conversation = session.get(Conversation, conversation_id)
        person = session.get(User, uuid.UUID(caller.user_id))
        authz = resolve_project_authz(session, project_id, caller)
        if conversation is None or person is None or conversation.user_id != person.id:
            raise HTTPException(404, "The native agent admission is unavailable")
        if (
            conversation.project_id != project_id
            or conversation.origin_api_key_ids
            or person is None
            or not person.is_active
            or person.force_password_change
            or authz is None
            or not authz.can("agent.use")
        ):
            return None
        if message_id is not None:
            message = session.get(Message, message_id)
        else:
            # Checkpoint resume has no new user message. Bind one exact saved
            # assistant row now; tools never look up the latest message later.
            message = session.exec(
                select(Message)
                .where(Message.conversation_id == conversation_id, Message.role == "assistant")
                .order_by(col(Message.created_at).desc(), col(Message.id).desc())
            ).first()
        if message is None or message.conversation_id != conversation_id:
            return None
        metadata = dict(message.metadata_json or {})
        stored = metadata.get(NATIVE_MODEL_ADMISSIONS_KEY)
        admissions = dict(stored) if isinstance(stored, dict) else {}
        identifier = uuid.uuid4()
        admissions[str(identifier)] = seal_native_agent_admission(
            {
                "schema": _SCHEMA,
                "kind": "native_user",
                "actor_id": caller.user_id,
                "project_id": str(project_id),
                "tenant_id": str(conversation.tenant_id) if conversation.tenant_id else None,
                "conversation_id": str(conversation_id),
                "message_id": str(message.id),
                "admission_id": str(identifier),
                "project_branch_id": (
                    str(conversation.project_branch_id) if conversation.project_branch_id else None
                ),
                "intent": MODEL_DELEGATION_INTENT,
                "admitted_at": utcnow().isoformat(),
            }
        )
        metadata[NATIVE_MODEL_ADMISSIONS_KEY] = admissions
        message.metadata_json = metadata
        session.add(message)
        session.commit()
        return message.id, identifier


@contextmanager
def agent_model_admission_scope(
    session_factory,
    *,
    project_id: uuid.UUID,
    caller: AuthUser,
    admission: NativeModelAdmissionRef | None,
    conversation_id: uuid.UUID | None,
) -> Iterator[None]:
    """Read saved native intent lazily, only when a model operation needs it."""

    def native_actor(_session: Session, requested_project: uuid.UUID) -> uuid.UUID | None:
        if (
            admission is None
            or requested_project != project_id
            or caller.principal_kind != "user"
            or caller.public_app_viewer
            or caller.api_key_id is not None
            or caller.granted_scopes is not None
            or caller.granted_project_ids is not None
            or caller.delegated_project_authority
            or current_api_key_origin()
            or is_public_disclosure()
        ):
            return None
        message_id, admission_id = admission
        with authz_memo_scope(enabled=False), session_factory() as proof:
            from backend.core.agent.authorized_tools import agent_principal

            current_caller = agent_principal(proof, None, caller)
            if (
                not current_caller.user_id
                or current_caller.user_id != caller.user_id
                or current_caller.force_password_change
            ):
                return None
            message = proof.get(Message, message_id)
            if message is None:
                return None
            conversation = proof.get(Conversation, message.conversation_id)
            entries = (message.metadata_json or {}).get(NATIVE_MODEL_ADMISSIONS_KEY)
            saved = entries.get(str(admission_id)) if isinstance(entries, dict) else None
            person = proof.get(User, uuid.UUID(caller.user_id))
            authz = resolve_project_authz(proof, project_id, current_caller)
            if (
                not isinstance(saved, dict)
                or not verify_native_agent_admission(saved)
                or saved.get("schema") != _SCHEMA
                or saved.get("kind") != "native_user"
                or saved.get("intent") != MODEL_DELEGATION_INTENT
                or saved.get("actor_id") != caller.user_id
                or saved.get("project_id") != str(project_id)
                or saved.get("message_id") != str(message.id)
                or saved.get("admission_id") != str(admission_id)
                or saved.get("project_branch_id")
                not in (
                    None,
                    str(current_project_branch_id()) if current_project_branch_id() else None,
                )
                or conversation is None
                or conversation.id != conversation_id
                or saved.get("conversation_id") != str(conversation.id)
                or saved.get("tenant_id")
                != (str(conversation.tenant_id) if conversation.tenant_id else None)
                or conversation.project_id != project_id
                or conversation.user_id != (person.id if person is not None else None)
                or conversation.origin_api_key_ids
                or person is None
                or not person.is_active
                or person.force_password_change
                or authz is None
                or not authz.can("agent.use")
            ):
                return None
            return person.id

    with (
        verified_http_caller_scope(None),
        native_model_admission_scope(native_actor if admission is not None else None),
    ):
        yield
