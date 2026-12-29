"""Clicks and forms from the buttons on a Slack message Lodge sent.

One address serves every workspace that uses the Slack app. A click carries only an
encrypted pointer to the message's write receipt. Lodge checks Slack's signature
over the raw body, takes the action from the receipt, finds the Lodge person whose
email Slack has confirmed for the clicker in the connected workspace, and runs the
action as that person through the same route as in Lodge. A click grants nothing:
someone who cannot run the action in Lodge cannot run it from Slack.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import parse_qs

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import func
from sqlmodel import Session, col, select
from starlette.concurrency import run_in_threadpool

from backend.api.connectors.webhooks import read_bounded_body
from backend.api.deps import verify_project_capability
from backend.api.ontology.operations import post_operation_run
from backend.api.ontology.operations_schemas import OperationRunCreate
from backend.core.auth.base import AuthUser
from backend.core.connectors.providers.slack.buttons import (
    Pointer,
    answered_values,
    form_view,
    text_blocks,
)
from backend.core.connectors.providers.slack.signing import signing_secret, valid_signature
from backend.core.connectors.providers.slack.writeback import bot_token, call_slack, escape_text
from backend.core.connectors.writers import ConnectorWriteError, WriteContext
from backend.core.db.service_endpoints import service_endpoint_scope
from backend.core.db.session import get_session
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_lookup import branch_project_and_status
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import owner_of
from backend.models.access.users import User, belongs_to
from backend.models.connectors.writeback_receipts import ConnectorWritebackReceipt
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.operations.run_scope import load_operation_run

logger = logging.getLogger(__name__)
router = APIRouter()

_REFUSED = "Slack authentication failed"
_ACTION = "slack.Message.create"


@dataclass(frozen=True)
class Click:
    """One button of one sent message, with the person who clicked it."""

    pointer: Pointer
    button: dict[str, Any]
    text: str
    channel: str
    ts: str
    context: WriteContext
    branch_id: uuid.UUID | None
    slack_user: str
    request_key: str
    person: AuthUser | None = None

    def slack(self, method: str, body: dict[str, Any] | None = None, **params: Any) -> Any:
        """Call Slack with the connection the message was sent through."""
        with service_scope(self.pointer):
            token, _ = bot_token(self.context, _ACTION)
            return call_slack(self.context, token, method, body, params=params or None)

    def tell(self, text: str) -> None:
        """A note only the person who clicked can see."""
        self.slack(
            "chat.postEphemeral", {"channel": self.channel, "user": self.slack_user, "text": text}
        )


@contextmanager
def service_scope(pointer: Pointer) -> Iterator[None]:
    with (
        selected_branch_scope(None),
        get_session() as session,
        service_endpoint_scope(session, "connector", pointer.connector_id),
    ):
        yield


@contextmanager
def _as_person(click: Click) -> Iterator[AuthUser]:
    assert click.person is not None
    with (
        tenant_scope(click.context.tenant_id),
        principal_scope(AccessPrincipal("user", click.person.user_id)),
        selected_branch_scope(click.branch_id),
    ):
        yield click.person


def _payload(body: bytes) -> tuple[dict[str, Any], Pointer]:
    """The interaction and the pointer in it. Nothing in it is trusted before the signature."""
    try:
        payload = json.loads(parse_qs(body.decode())["payload"][0])
        kind = payload["type"]
        sealed = (
            payload["actions"][0]["value"]
            if kind == "block_actions"
            else payload["view"]["private_metadata"]
        )
    except (IndexError, KeyError, TypeError, UnicodeDecodeError, ValueError):
        raise HTTPException(403, _REFUSED) from None
    pointer = Pointer.unseal(sealed)
    if pointer is None or kind not in ("block_actions", "view_submission"):
        raise HTTPException(403, _REFUSED)
    return payload, pointer


def _load_click(payload: dict[str, Any], pointer: Pointer) -> Click:
    """The message and the action run that sent it, read as the connection's project."""
    with (
        selected_branch_scope(None),
        get_session() as session,
        service_endpoint_scope(session, "connector", pointer.connector_id),
    ):
        receipt = session.get(ConnectorWritebackReceipt, pointer.receipt_id)
        if (
            receipt is None
            or receipt.connector_id != pointer.connector_id
            or receipt.tenant_id != pointer.tenant_id
            or not receipt.response
        ):
            raise HTTPException(403, _REFUSED)
        record = receipt.request["record"]
        sent_by = _sending_run(session, receipt)
        # A merged branch's messages act on Main, where its records now are.
        branch_id = owner_of(sent_by, session)
        if branch_id and branch_project_and_status(branch_id, session) != (
            receipt.project_id,
            "active",
        ):
            raise HTTPException(403, _REFUSED)
        view = payload.get("view") or {}
        return Click(
            pointer=pointer,
            button=record["buttons"][pointer.index],
            text=record["text"],
            channel=receipt.response["channel"],
            ts=receipt.response["ts"],
            context=WriteContext(
                session_factory=get_session,
                connector_id=pointer.connector_id,
                project_id=receipt.project_id,
                tenant_id=receipt.tenant_id,
                actor_id=sent_by.executed_by,
                background=sent_by.executed_by is None,
                action=_ACTION,
            ),
            branch_id=branch_id,
            slack_user=str((payload.get("user") or {}).get("id") or ""),
            request_key=f"slack:{view.get('id') or payload.get('trigger_id')}",
        )


def _sending_run(session: Session, receipt: ConnectorWritebackReceipt) -> OntologyOperationRun:
    try:
        run_id = uuid.UUID(receipt.request_key)
    except ValueError:
        raise HTTPException(403, _REFUSED) from None
    run = load_operation_run(session, run_id, project_id=receipt.project_id)
    if run is None:
        raise HTTPException(403, _REFUSED)
    return run


def _lodge_person(click: Click) -> AuthUser:
    """The member of the message's organization whose email Slack confirmed for the clicker."""
    team = click.slack("auth.test")["team_id"]
    profile = click.slack("users.info", user=click.slack_user)["user"]
    email = (profile.get("profile") or {}).get("email")
    if (
        profile.get("team_id") != team
        or profile.get("deleted")
        or profile.get("is_bot")
        or profile.get("is_email_confirmed") is not True
        or not isinstance(email, str)
        or not email.strip()
    ):
        raise ConnectorWriteError("Slack has not confirmed your email, so Lodge cannot match you.")
    tenant_id = click.context.tenant_id
    with service_scope(click.pointer), get_session() as session:
        matches = session.exec(
            select(User).where(func.lower(User.email) == email.strip().lower())
        ).all()
        if (
            len(matches) != 1
            or not matches[0].is_active
            or not belongs_to(session, matches[0], tenant_id)
        ):
            raise ConnectorWriteError(
                "Your Slack email is not a member of this organization in Lodge."
            )
        person = matches[0]
        # Never an administrator, and never past this message's project.
        return AuthUser(
            user_id=str(person.id),
            email=person.email,
            display_name=person.display_name,
            tenant_id=tenant_id,
            granted_project_ids=[click.context.project_id],
        )


def _action(session: Session, click: Click, person: AuthUser) -> OntologyOperationTypeDefinition:
    verify_project_capability(
        session, click.context.project_id, person, "operation.run.propose", detail="Not allowed"
    )
    action = session.exec(
        select(OntologyOperationTypeDefinition).where(
            OntologyOperationTypeDefinition.project_id == click.context.project_id,
            OntologyOperationTypeDefinition.name == click.button["action"],
            OntologyOperationTypeDefinition.status == "active",
        )
    ).first()
    if action is None:
        raise ConnectorWriteError("This action is no longer available.")
    return action


def _choices(session: Session, project_id: uuid.UUID) -> Callable[[str], list[tuple[str, str]]]:
    """The records of a type the person can see, by name."""

    def read(entity_type: str) -> list[tuple[str, str]]:
        rows = session.exec(
            select(Entity.id, Entity.canonical_name)
            .where(
                Entity.project_id == project_id,
                Entity.entity_type == entity_type,
                col(Entity.archived_at).is_(None),
            )
            .order_by(func.lower(Entity.canonical_name), col(Entity.id))
        ).all()
        return [(str(entity_id), name) for entity_id, name in rows]

    return read


def _accept_interaction(body: bytes, timestamp: str, signature: str) -> tuple[Click, dict] | None:
    """Check a delivery and open the button's form, or return the run it asks for."""
    payload, pointer = _payload(body)
    if not valid_signature(
        signing_secret(pointer.tenant_id), body=body, timestamp=timestamp, signature=signature
    ):
        raise HTTPException(403, _REFUSED)
    click = _load_click(payload, pointer)
    submitted = payload["type"] == "view_submission"
    try:
        click = replace(click, person=_lodge_person(click))
        with _as_person(click) as person, get_session() as session:
            action = _action(session, click, person)
            if submitted or not click.button.get("ask"):
                state = ((payload.get("view") or {}).get("state") or {}).get("values") or {}
                return click, answered_values(click.button, action.parameter_schema, state)
            view = form_view(
                click.button,
                action.parameter_schema,
                sealed=pointer.seal(),
                choices=_choices(session, click.context.project_id),
            )
        click.slack("views.open", {"trigger_id": payload["trigger_id"], "view": view})
    except (ConnectorWriteError, HTTPException) as exc:
        _report(click, exc)
    return None


def _report(click: Click, exc: Exception) -> None:
    detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
    if isinstance(exc, HTTPException) and exc.status_code in (403, 404):
        detail = "You do not have access to do this in Lodge."
    if not isinstance(detail, str):
        detail = detail.get("message") if isinstance(detail, dict) else None
    try:
        click.tell(f"That did not go through. {detail or 'Try again, or do it in Lodge.'}")
    except ConnectorWriteError:
        logger.warning("could not tell a Slack user their click failed", exc_info=True)


def run_click(click: Click, parameters: dict[str, Any]) -> None:
    """Run the action as the person, then show the result on the message."""
    try:
        with _as_person(click) as person:
            with get_session() as session:
                action_id = _action(session, click, person).id
            run = post_operation_run(
                OperationRunCreate(
                    operation_type_id=action_id,
                    target_entity_id=uuid.UUID(click.button["record"]),
                    parameters=parameters,
                    source_refs=[
                        {"kind": "slack_message", "receipt_id": str(click.pointer.receipt_id)}
                    ],
                    execute=True,
                ),
                project_id=click.context.project_id,
                app_workspace_id=None,
                idempotency_key=click.request_key,
                user=person,
            )
        if run.status in ("failed", "cancelled", "rejected"):
            raise ConnectorWriteError("Lodge could not finish it.")
        _show_done(click, waiting=run.status == "pending_approval")
    except (ConnectorWriteError, HTTPException) as exc:
        _report(click, exc)
    except Exception:
        logger.exception("a Slack button run failed")
        _report(click, ConnectorWriteError("Try again, or do it in Lodge."))


def _show_done(click: Click, *, waiting: bool) -> None:
    label = click.button["label"].strip()
    if click.button.get("keep"):
        click.tell(f"{label}: sent for approval." if waiting else f"{label}: saved.")
        return
    assert click.person is not None
    said = f"{label} · {click.person.display_name}" + (" · waiting for approval" if waiting else "")
    line = {"type": "mrkdwn", "text": escape_text(said)}
    click.slack(
        "chat.update",
        {
            "channel": click.channel,
            "ts": click.ts,
            "text": f"{click.text}\n{escape_text(said)}",
            "blocks": [*text_blocks(click.text), {"type": "context", "elements": [line]}],
        },
    )


@router.post("/slack/interactions", include_in_schema=False)
async def receive_slack_interaction(request: Request, background: BackgroundTasks) -> Response:
    body = await read_bounded_body(request)
    timestamp = request.headers.get("x-slack-request-timestamp", "")
    signature = request.headers.get("x-slack-signature", "")
    accepted = await run_in_threadpool(lambda: _accept_interaction(body, timestamp, signature))
    # Slack waits three seconds, so the action runs after the answer.
    if accepted is not None:
        background.add_task(run_click, *accepted)
    return Response(status_code=200)
