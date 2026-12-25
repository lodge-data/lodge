"""Token-authenticated batch ingest for gateways that can POST but not publish MQTT."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import APIRouter, HTTPException, Request, status
from starlette.concurrency import run_in_threadpool

from backend.api.machine_intake.schemas import IngestReceipt, MessageReceipt
from backend.core.db.service_endpoints import service_endpoint_scope
from backend.core.db.session import get_session
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.modules.machine_intake.http_envelope import MAX_BODY_BYTES, EnvelopeError, parse_batch
from backend.modules.machine_intake.ingest import (
    BatchResult,
    IntakeProcessingError,
    process_batch,
    record_error,
)
from backend.modules.machine_intake.limits import admit
from backend.modules.machine_intake.sources import (
    IngestionBlocked,
    SourceContext,
    authenticate_token,
    connector_for,
    ensure_ingestion_allowed,
)

logger = logging.getLogger(__name__)
router = APIRouter()
_BEARER = re.compile(r"^Bearer ([^\s]+)$")
_UNAUTHORIZED = HTTPException(
    status.HTTP_401_UNAUTHORIZED,
    "Unknown or revoked gateway token. Send the token shown when it was issued for the "
    "machine telemetry connector as 'Authorization: Bearer <token>'.",
    headers={"WWW-Authenticate": "Bearer"},
)


async def _read_body(request: Request) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY_BYTES:
            raise HTTPException(
                413,
                f"Request body exceeds {MAX_BODY_BYTES // (1024 * 1024)} MiB; "
                "send smaller batches.",
            )
        body.extend(chunk)
    return bytes(body)


@contextmanager
def _authorize(authorization: str) -> Iterator[SourceContext]:
    """Resolve the token to a source it may ingest for, and act as its project owner."""

    match = _BEARER.match(authorization)
    if current_project_branch_id() is not None or match is None:
        raise _UNAUTHORIZED
    with get_session() as session:
        endpoint = authenticate_token(session, match.group(1))
        if endpoint is None:
            raise _UNAUTHORIZED
        with service_endpoint_scope(session, "connector", endpoint.connector_config_id):
            connector = connector_for(session, endpoint)
            if connector is None:
                raise _UNAUTHORIZED
            try:
                ensure_ingestion_allowed(session, connector)
            except IngestionBlocked as exc:
                raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
            context = SourceContext.of(endpoint, connector)
            session.close()
            yield context


def _receipt(batch: BatchResult) -> IngestReceipt:
    return IngestReceipt(
        received=len(batch.results),
        accepted=batch.count("accepted"),
        duplicate=batch.count("duplicate"),
        ignored=batch.count("ignored"),
        rejected=batch.count("rejected"),
        results=[
            MessageReceipt(
                index=item.index,
                message_key=item.message_key,
                status=item.status,  # type: ignore[arg-type]
                code=item.code,
            )
            for item in batch.results
        ],
    )


def _ingest(authorization: str, body: bytes, content_type: str) -> IngestReceipt:
    with _authorize(authorization) as ctx:
        return _store(ctx, body, content_type)


def _store(ctx: SourceContext, body: bytes, content_type: str) -> IngestReceipt:
    try:
        deliveries = parse_batch(body, content_type)
    except EnvelopeError as exc:
        raise HTTPException(422, str(exc)) from exc
    verdict = admit(ctx.id, len(deliveries), len(body))
    if not verdict.admitted:
        record_error(get_session, ctx, verdict.reason)
        raise HTTPException(
            429, verdict.reason, headers={"Retry-After": str(max(1, verdict.retry_after))}
        )
    try:
        return _receipt(process_batch(get_session, ctx, deliveries))
    except IntakeProcessingError as exc:
        logger.warning("machine telemetry endpoint %s could not retain a batch: %s", ctx.id, exc)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "The batch could not be stored. Send it again; redelivery is idempotent.",
            headers={"Retry-After": "5"},
        ) from exc


@router.post("/ingest", response_model=IngestReceipt)
async def ingest_machine_messages(request: Request) -> IngestReceipt:
    """Accept a batch of Sparkplug and MES messages for the connector the token names.

    The body is JSON (``{"messages": [{"topic", "payload"}]}``) or NDJSON with one
    ``{"topic", "payload"}`` object per line. Every message is retained verbatim;
    the connector's live pipeline turns accepted messages into table rows. The response reports
    each message as accepted,
    duplicate, ignored (valid but not mapped) or rejected (with a reason code).
    """

    body = await _read_body(request)
    authorization = request.headers.get("authorization", "")
    content_type = request.headers.get("content-type", "")
    return await run_in_threadpool(lambda: _ingest(authorization, body, content_type))
