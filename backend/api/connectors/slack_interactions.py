"""Clicks and forms from the buttons on a Slack message Lodge sent, and ``/lodge``.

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
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from sqlmodel import Session
from starlette.concurrency import run_in_threadpool

from backend.api.connectors import slack_commands
from backend.api.connectors.slack_click import (
    ACTION,
    REFUSED,
    SlackCall,
    active_action,
    as_person,
    choices_for,
    explained,
    identified,
    may_act,
    viewing,
)
from backend.api.connectors.webhooks import read_bounded_body
from backend.api.ontology.operations import post_operation_run
from backend.api.ontology.operations_schemas import OperationRunCreate
from backend.core.connectors.providers.slack.buttons import (
    Pointer,
    answered_values,
    form_view,
    record_options,
    text_blocks,
)
from backend.core.connectors.providers.slack.signing import signing_secret, valid_signature
from backend.core.connectors.providers.slack.writeback import escape_text
from backend.core.connectors.writers import ConnectorWriteError, WriteContext
from backend.core.db.service_endpoints import service_endpoint_scope
from backend.core.db.session import get_session
from backend.core.ontology.branch_lookup import branch_project_and_status
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import owner_of
from backend.models.connectors.writeback_receipts import ConnectorWritebackReceipt
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.operations.run_scope import load_operation_run

logger = logging.getLogger(__name__)
router = APIRouter()

#: What Slack gets back at once, and the work to do after it.
Answer = tuple[dict[str, Any] | None, Callable[[], None] | None]
_NOTHING: Answer = (None, None)


@dataclass(frozen=True, kw_only=True)
class Click(SlackCall):
    """One button of one sent message, with the person who clicked it."""

    button: dict[str, Any]
    text: str
    channel: str
    ts: str
    message_branch_id: uuid.UUID | None
    request_key: str

    @property
    def branch_id(self) -> uuid.UUID | None:
        return self.message_branch_id

    def tell(self, text: str) -> None:
        """A note only the person who clicked can see."""
        self.slack(
            "chat.postEphemeral", {"channel": self.channel, "user": self.slack_user, "text": text}
        )


def _payload(raw: str) -> tuple[dict[str, Any], Pointer]:
    """The interaction and the pointer in it. Nothing in it is trusted before the signature."""
    try:
        payload = json.loads(raw)
        kind = payload["type"]
        sealed = (
            payload["actions"][0]["value"]
            if kind == "block_actions"
            else payload["view"]["private_metadata"]
        )
    except (IndexError, KeyError, TypeError, ValueError):
        raise HTTPException(403, REFUSED) from None
    pointer = Pointer.unseal(sealed)
    if pointer is None or kind not in ("block_actions", "view_submission", "block_suggestion"):
        raise HTTPException(403, REFUSED)
    return payload, pointer


def _load_click(payload: dict[str, Any], pointer: Pointer) -> Click:
    """The message and the action run that sent it, read as the connection's project."""
    with (
        selected_branch_scope(None),
        get_session() as session,
        service_endpoint_scope(session, "connector", pointer.connector_id),
    ):
        receipt = session.get(ConnectorWritebackReceipt, pointer.source)
        if (
            receipt is None
            or receipt.connector_id != pointer.connector_id
            or receipt.tenant_id != pointer.tenant_id
            or not receipt.response
        ):
            raise HTTPException(403, REFUSED)
        record = receipt.request["record"]
        sent_by = _sending_run(session, receipt)
        # A merged branch's messages act on Main, where its records now are.
        branch_id = owner_of(sent_by, session)
        if branch_id and branch_project_and_status(branch_id, session) != (
            receipt.project_id,
            "active",
        ):
            raise HTTPException(403, REFUSED)
        assert pointer.index is not None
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
                action=ACTION,
            ),
            message_branch_id=branch_id,
            slack_user=str((payload.get("user") or {}).get("id") or ""),
            request_key=f"slack:{view.get('id') or payload.get('trigger_id')}",
        )


def _sending_run(session: Session, receipt: ConnectorWritebackReceipt) -> OntologyOperationRun:
    try:
        run_id = uuid.UUID(receipt.request_key)
    except ValueError:
        raise HTTPException(403, REFUSED) from None
    run = load_operation_run(session, run_id, project_id=receipt.project_id)
    if run is None:
        raise HTTPException(403, REFUSED)
    return run


def _action(session: Session, click: Click) -> OntologyOperationTypeDefinition:
    return active_action(
        session, click, OntologyOperationTypeDefinition.name == click.button["action"]
    )


def _accept(body: bytes, timestamp: str, signature: str) -> Answer:
    """Check a delivery, then open a form, offer choices, or return the work it asks for."""

    def signed(secret: str | None) -> bool:
        return valid_signature(secret, body=body, timestamp=timestamp, signature=signature)

    try:
        fields = {name: values[0] for name, values in parse_qs(body.decode()).items()}
    except UnicodeDecodeError:
        raise HTTPException(403, REFUSED) from None
    if "payload" not in fields:
        return slack_commands.receive_command(fields, signed)
    payload, pointer = _payload(fields["payload"])
    if not signed(signing_secret(pointer.tenant_id)):
        raise HTTPException(403, REFUSED)
    if pointer.index is None:
        return slack_commands.receive_interaction(payload, pointer)
    click = _load_click(payload, pointer)
    if payload["type"] == "block_suggestion":
        return _suggest(click, payload), None
    return _clicked(click, payload)


def _suggest(click: Click, payload: dict[str, Any]) -> dict[str, Any]:
    asked = {item["name"]: item.get("choose") for item in click.button.get("ask") or []}
    wanted = asked.get(payload.get("block_id"))
    if not wanted:
        return {"options": []}
    try:
        with as_person(viewing(click)) as person, get_session() as session:
            may_act(session, click, person)
            found = choices_for(session, click.context.project_id)(
                str(wanted), str(payload.get("value") or "")
            )
    except (ConnectorWriteError, HTTPException):
        return {"options": []}
    return {"options": record_options(found)}


def _clicked(click: Click, payload: dict[str, Any]) -> Answer:
    submitted = payload["type"] == "view_submission"
    try:
        click = identified(click)
        with as_person(click) as person, get_session() as session:
            may_act(session, click, person)
            action = _action(session, click)
            if submitted or not click.button.get("ask"):
                state = ((payload.get("view") or {}).get("state") or {}).get("values") or {}
                values = answered_values(click.button, action.parameter_schema, state)
                return None, lambda: run_click(click, values)
            view = form_view(
                click.button,
                action.parameter_schema,
                sealed=click.pointer.seal(viewer=(click.slack_user, person.user_id)),
                choices=choices_for(session, click.context.project_id),
            )
        click.slack("views.open", {"trigger_id": payload["trigger_id"], "view": view})
    except (ConnectorWriteError, HTTPException) as exc:
        _report(click, exc)
    return _NOTHING


def _report(click: Click, exc: Exception) -> None:
    try:
        click.tell(explained(exc))
    except ConnectorWriteError:
        logger.warning("could not tell a Slack user their click failed", exc_info=True)


def run_click(click: Click, parameters: dict[str, Any]) -> None:
    """Run the action as the person, then show the result on the message."""
    try:
        with as_person(click) as person:
            with get_session() as session:
                may_act(session, click, person)
                action_id = _action(session, click).id
            run = post_operation_run(
                OperationRunCreate(
                    operation_type_id=action_id,
                    target_entity_id=uuid.UUID(click.button["record"]),
                    parameters=parameters,
                    source_refs=[
                        {"kind": "slack_message", "receipt_id": str(click.pointer.source)}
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
    answer, work = await run_in_threadpool(lambda: _accept(body, timestamp, signature))
    # Slack waits three seconds, so the action runs after the answer.
    if work is not None:
        background.add_task(work)
    return Response(status_code=200) if answer is None else JSONResponse(answer)
