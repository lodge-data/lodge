"""Provider-authenticated push ingestion; receipts precede asynchronous processing."""

import uuid

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from backend.core.connectors.webhooks.dispatch import dispatch_received_events
from backend.core.connectors.webhooks.receipt import accept_webhook
from backend.core.connectors.webhooks.signatures import MAX_BODY_BYTES
from backend.core.connectors.webhooks.verifiers import VerifiedWebhook
from backend.core.db.service_endpoints import service_endpoint_scope
from backend.core.db.session import get_session

router = APIRouter()


class WebhookReceipt(BaseModel):
    event_id: str
    status: str = "accepted"


def _accept(connector_id: uuid.UUID, body: bytes, headers: dict) -> VerifiedWebhook:
    with (
        get_session() as session,
        service_endpoint_scope(session, "connector", connector_id),
    ):
        return accept_webhook(session, connector_id, body, headers)


@router.post(
    "/{connector_id}/webhook",
    status_code=202,
    response_model=WebhookReceipt,
    responses={200: {"content": {"text/plain": {}}, "description": "Provider acknowledgement"}},
)
async def receive_connector_webhook(
    connector_id: uuid.UUID, request: Request, background_tasks: BackgroundTasks
) -> WebhookReceipt | PlainTextResponse:
    body = await read_bounded_body(request)
    verified = await run_in_threadpool(lambda: _accept(connector_id, body, dict(request.headers)))
    background_tasks.add_task(dispatch_received_events, connector_id)
    if verified.acknowledgement is not None:
        # Providers such as Dropbox Sign redeliver unless the body says received.
        return PlainTextResponse(
            verified.acknowledgement, status_code=200, background=background_tasks
        )
    return WebhookReceipt(event_id=verified.event_id)


async def read_bounded_body(request: Request) -> bytes:
    """The request body, refused with 413 before it exceeds ``MAX_BODY_BYTES``."""
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY_BYTES:
            raise HTTPException(413, "Webhook exceeds 4 MiB")
        body.extend(chunk)
    return bytes(body)
