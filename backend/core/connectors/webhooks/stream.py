"""Materialize complete signed events through the governed connector table path."""

import asyncio
import json
from datetime import datetime, timezone

from sqlalchemy import update
from sqlmodel import col, select

from backend.core.connectors.sources.base import Stream, StreamRecord
from backend.core.connectors.sources.manufacturing_api import ManufacturingApiError
from backend.core.connectors.sources.tabular_sync import commit_tabular_table
from backend.models.connectors.webhook_events import ConnectorWebhookEvent


def event_source_path(source) -> str:
    return f"{source.connector_type}:webhook_events"


def _scope(connector):
    return (
        ConnectorWebhookEvent.connector_id == connector.id,
        ConnectorWebhookEvent.project_id == connector.project_id,
        ConnectorWebhookEvent.tenant_id == connector.tenant_id,
    )


def dispatched_event_ids(context: dict | None, *, enabled: bool) -> list[str] | None:
    """The receipts a webhook dispatch asks this run to process, validated."""
    if context is None or "webhook_event_ids" not in context:
        return None
    ids = context["webhook_event_ids"]
    if (
        not enabled
        or not isinstance(ids, list)
        or not ids
        or len(ids) > 500
        or any(not isinstance(value, str) or len(value) != 64 for value in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("Invalid or disabled webhook dispatch")
    return ids


def inbox_events(session_factory, connector, event_ids) -> list[ConnectorWebhookEvent]:
    """The named receipts in dispatch order; ``LookupError`` if any is outside scope."""
    with session_factory() as session:
        events = session.exec(
            select(ConnectorWebhookEvent).where(
                *_scope(connector), col(ConnectorWebhookEvent.event_id).in_(event_ids)
            )
        ).all()
    if len(events) != len(event_ids):
        raise LookupError("Webhook receipt is missing or outside connector scope")
    by_id = {event.event_id: event for event in events}
    return [by_id[event_id] for event_id in event_ids]


def mark_processed(session_factory, connector, event_ids) -> None:
    with session_factory() as session:
        session.execute(
            update(ConnectorWebhookEvent)
            .where(*_scope(connector), col(ConnectorWebhookEvent.event_id).in_(event_ids))
            .values(processed_at=datetime.now(timezone.utc))
        )
        session.commit()


def _load_events(source, event_ids):
    try:
        events = inbox_events(source._session_factory, source._connector, event_ids)
    except LookupError as exc:
        raise ManufacturingApiError(str(exc)) from None
    rows = []
    for event in events:
        payload = json.loads(event.raw_body)
        rows.append(
            {
                "event_id": event.event_id,
                "event_type": payload["type"],
                "event_created": payload.get("created"),
                "received_at": event.received_at.isoformat(),
                "data": json.dumps(payload["data"], ensure_ascii=False),
                "source_payload": event.raw_body,
            }
        )
    return rows


def acknowledge_events(source) -> None:
    if source._webhook_event_ids:
        mark_processed(source._session_factory, source._connector, source._webhook_event_ids)


class WebhookEventStream(Stream):
    name = "webhook_events"
    primary_key = "event_id"
    state_mode = "internal"
    emit_documents = False

    def __init__(self, source):
        self.source = source

    async def read_records(self, sync_mode, stream_state=None):
        source = self.source
        rows, byte_count = [], 0
        ids = source._webhook_event_ids
        # Fetch at most 16 bounded receipts per database round trip.
        for offset in range(0, len(ids), 16):
            source.api.check_cancelled()
            batch = await asyncio.to_thread(_load_events, source, ids[offset : offset + 16])
            for row in batch:
                source.api.check_cancelled()
                rows.append(row)
                byte_count += len(row["source_payload"].encode())
                if byte_count >= 4 * 1024 * 1024 or len(rows) >= 500:
                    await asyncio.to_thread(self._commit, rows)
                    rows, byte_count = [], 0
                yield StreamRecord(data={"source_record": row})
        if rows:
            await asyncio.to_thread(self._commit, rows)

    def _commit(self, rows):
        source = self.source
        source.api.check_cancelled()
        summary = commit_tabular_table(
            session_factory=source._session_factory,
            connector=source._connector,
            rows=rows,
            display_name=f"{source.spec().display_name} events",
            source_path=event_source_path(source),
            key_columns=["event_id"],
        )
        previous = source._tables.get(self.name, {})
        source._tables[self.name] = {**summary, "rows": previous.get("rows", 0) + len(rows)}
