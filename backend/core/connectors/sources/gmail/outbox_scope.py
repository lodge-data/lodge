"""Outbox-scoped Gmail thread selection and inbound reply verification."""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import getaddresses
from typing import Any, Callable

from sqlmodel import Session, col, or_, select

from backend.core.connectors.sources.base import StreamRecord
from backend.core.connectors.sources.gmail.config import _PREVIEW_THREAD_LIMIT, _json_list
from backend.core.utils.datetime import parse_iso_instant, to_aware_utc
from backend.models.communications.outbox import OutboxMessage
from backend.models.knowledge.entity_profiles import EntityProfile

_THREAD_ID_PROPERTY = "provider_thread_id"
_SENT_AT_PROPERTY = "sent_at"
_OUTBOUND_LABELS = frozenset({"SENT", "DRAFT"})
_SPAM_TRASH_LABELS = frozenset({"SPAM", "TRASH"})
_RECIPIENT_BATCH_SIZE = 10
_QUERY_LOOKBACK_MARGIN = timedelta(days=1)
_SAFE_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+$")


@dataclass(frozen=True)
class OutboxTargets:
    """Sent threads and recipients this project is allowed to watch for replies."""

    thread_ids: dict[str, datetime | None] = field(default_factory=dict)
    recipient_sent_after: dict[str, datetime | None] = field(default_factory=dict)

    @property
    def is_empty(self) -> bool:
        return not self.thread_ids and not self.recipient_sent_after

    @property
    def earliest_recipient_sent_at(self) -> datetime | None:
        moments = [moment for moment in self.recipient_sent_after.values() if moment is not None]
        return min(moments) if moments else None


def load_project_outbox_targets(
    session_factory: Callable[[], Session],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    connector_id: uuid.UUID | None = None,
) -> OutboxTargets:
    """Load sent Gmail threads and Outbox recipients scoped to one project (and mailbox)."""
    thread_ids: dict[str, datetime | None] = {}
    recipient_sent_after: dict[str, datetime | None] = {}

    with session_factory() as session:
        profile_stmt = select(EntityProfile.action_writeback).where(
            col(EntityProfile.project_id) == project_id,
            col(EntityProfile.action_writeback)["properties"].has_key(  # noqa: W601
                _THREAD_ID_PROPERTY
            ),
        )
        for action_writeback in session.exec(profile_stmt).all():
            properties = (action_writeback or {}).get("properties") or {}
            thread_id = properties.get(_THREAD_ID_PROPERTY)
            if not isinstance(thread_id, str) or not thread_id.strip():
                continue
            normalized_id = thread_id.strip()
            sent_at = _parse_timestamp(properties.get(_SENT_AT_PROPERTY))
            existing = thread_ids.get(normalized_id)
            if normalized_id not in thread_ids or _is_earlier(sent_at, existing):
                thread_ids[normalized_id] = sent_at

        outbox_stmt = select(
            OutboxMessage.recipient,
            OutboxMessage.completed_at,
            OutboxMessage.attempted_at,
            OutboxMessage.provider_thread_id,
        ).where(
            col(OutboxMessage.project_id) == project_id,
            col(OutboxMessage.status) == "sent",
        )
        if tenant_id is None:
            outbox_stmt = outbox_stmt.where(col(OutboxMessage.tenant_id).is_(None))
        else:
            outbox_stmt = outbox_stmt.where(col(OutboxMessage.tenant_id) == tenant_id)
        if connector_id is not None:
            outbox_stmt = outbox_stmt.where(
                or_(
                    col(OutboxMessage.connector_id) == connector_id,
                    col(OutboxMessage.connector_id).is_(None),
                )
            )

        for recipient, completed_at, attempted_at, thread_id in session.exec(outbox_stmt).all():
            sent_at = _parse_timestamp(completed_at) or _parse_timestamp(attempted_at)
            if isinstance(thread_id, str) and thread_id.strip():
                normalized_tid = thread_id.strip()
                if normalized_tid not in thread_ids or _is_earlier(
                    sent_at, thread_ids[normalized_tid]
                ):
                    thread_ids[normalized_tid] = sent_at
            for address in _extract_addresses([str(recipient or "")]):
                if address not in recipient_sent_after or _is_earlier(
                    sent_at, recipient_sent_after[address]
                ):
                    recipient_sent_after[address] = sent_at

    return OutboxTargets(
        thread_ids=thread_ids,
        recipient_sent_after=recipient_sent_after,
    )


def build_recipient_queries(
    recipients: list[str],
    *,
    earliest_sent_at: datetime | None,
    extra_query: str = "",
) -> list[str]:
    """Build bounded Gmail search queries matching sent recipients."""
    safe = sorted(
        {
            address
            for address in (item.strip().lower() for item in recipients)
            if address and _SAFE_EMAIL_RE.fullmatch(address)
        }
    )
    if not safe:
        return []

    suffix_parts: list[str] = []
    if earliest_sent_at is not None:
        floor = max(
            datetime(1970, 1, 1, tzinfo=timezone.utc),
            to_aware_utc(earliest_sent_at) - _QUERY_LOOKBACK_MARGIN,
        )
        suffix_parts.append(f"after:{int(floor.timestamp())}")
    if extra_query.strip():
        suffix_parts.append(f"({extra_query.strip()})")
    suffix = " ".join(suffix_parts)

    queries: list[str] = []
    for index in range(0, len(safe), _RECIPIENT_BATCH_SIZE):
        batch = safe[index : index + _RECIPIENT_BATCH_SIZE]
        terms = " OR ".join(f"to:{address} OR from:{address}" for address in batch)
        clause = f"({terms})"
        queries.append(f"{clause} {suffix}".strip() if suffix else clause)
    return queries


def is_inbound_message(message: dict[str, Any]) -> bool:
    """True when a Gmail message is neither SENT nor DRAFT."""
    labels = {label for label in _json_list(message.get("labelIds")) if isinstance(label, str)}
    return not bool(labels & _OUTBOUND_LABELS)


def message_internal_datetime(message: dict[str, Any]) -> datetime | None:
    """Gmail's ``internalDate`` (epoch ms) as an aware UTC datetime."""
    raw = message.get("internalDate")
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        return datetime.fromtimestamp(int(raw) / 1000, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def latest_inbound_message_at(thread: dict[str, Any]) -> datetime | None:
    """Timestamp of the newest inbound (non-SENT, non-DRAFT) message in a thread."""
    latest: datetime | None = None
    for message in _json_list(thread.get("messages")):
        if not isinstance(message, dict) or not is_inbound_message(message):
            continue
        moment = message_internal_datetime(message)
        if moment is not None and (latest is None or moment > latest):
            latest = moment
    return latest


def match_outbox_reply(
    thread: dict[str, Any],
    *,
    targets: OutboxTargets,
    allowed_label_ids: list[str] | None = None,
    include_spam_trash: bool = False,
) -> datetime | None:
    """Return latest inbound reply time when ``thread`` answers a project send."""
    messages = [item for item in _json_list(thread.get("messages")) if isinstance(item, dict)]
    if not messages:
        return None

    if not include_spam_trash:
        messages = [
            msg
            for msg in messages
            if not (
                {label for label in _json_list(msg.get("labelIds")) if isinstance(label, str)}
                & _SPAM_TRASH_LABELS
            )
        ]
        if not messages:
            return None

    if allowed_label_ids:
        allowed = set(allowed_label_ids)
        if not any(
            isinstance(label, str) and label in allowed
            for message in messages
            for label in _json_list(message.get("labelIds"))
        ):
            return None

    thread_id = str(thread.get("id") or "")
    matched = False
    sent_threshold: datetime | None = None

    if thread_id and thread_id in targets.thread_ids:
        matched = True
        sent_threshold = targets.thread_ids[thread_id]

    if targets.recipient_sent_after:
        for message in messages:
            headers = _message_header_values(message)
            candidates = (
                _extract_addresses(headers.get("from", []))
                if is_inbound_message(message)
                else _extract_addresses(headers.get("to", []) + headers.get("cc", []))
            )
            for address in candidates:
                if address not in targets.recipient_sent_after:
                    continue
                recipient_sent_at = targets.recipient_sent_after[address]
                if not matched:
                    matched = True
                    sent_threshold = recipient_sent_at
                elif _is_earlier(recipient_sent_at, sent_threshold):
                    sent_threshold = recipient_sent_at

    if not matched:
        return None

    latest_reply: datetime | None = None
    for message in messages:
        if not is_inbound_message(message):
            continue
        moment = message_internal_datetime(message)
        if moment is None:
            continue
        if sent_threshold is not None and moment <= sent_threshold:
            continue
        if latest_reply is None or moment > latest_reply:
            latest_reply = moment
    return latest_reply


def _message_header_values(message: dict[str, Any]) -> dict[str, list[str]]:
    payload = message.get("payload")
    headers = payload.get("headers") if isinstance(payload, dict) else None
    values: dict[str, list[str]] = {}
    for header in _json_list(headers):
        if not isinstance(header, dict):
            continue
        name, value = header.get("name"), header.get("value")
        if isinstance(name, str) and isinstance(value, str):
            values.setdefault(name.lower(), []).append(value.strip())
    return values


def _extract_addresses(header_values: list[str]) -> list[str]:
    normalized = (address.strip().lower() for _, address in getaddresses(header_values))
    return list(dict.fromkeys(address for address in normalized if address))


def _parse_timestamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return to_aware_utc(value)
    if not isinstance(value, str) or not value:
        return None
    try:
        return parse_iso_instant(value)
    except ValueError:
        return None


def _is_earlier(candidate: datetime | None, current: datetime | None) -> bool:
    if candidate is None:
        return False
    if current is None:
        return True
    return candidate < current


def list_outbox_candidate_threads(
    source: Any, targets: OutboxTargets
) -> list[tuple[str, dict[str, Any]]]:
    """List deduplicated Gmail thread candidates from tracked threads and recipients."""
    candidates: dict[str, dict[str, Any]] = {
        thread_id: {"id": thread_id} for thread_id in targets.thread_ids
    }
    queries = build_recipient_queries(
        list(targets.recipient_sent_after),
        earliest_sent_at=targets.earliest_recipient_sent_at,
        extra_query=source._query,
    )
    for query in queries:
        cursor: str | None = None
        while True:
            payload = source._fetch_page(
                source._threads_stream_spec(query_override=query),
                cursor=cursor,
            )
            for thread in _json_list(payload.get("threads")):
                if not isinstance(thread, dict):
                    continue
                thread_id = str(thread.get("id") or "")
                if thread_id and thread_id not in candidates:
                    candidates[thread_id] = thread
            next_cursor = payload.get("nextPageToken")
            if not isinstance(next_cursor, str) or not next_cursor:
                break
            cursor = next_cursor
    return list(candidates.items())


async def read_outbox_records(
    source: Any,
    *,
    build_document_record: Callable[..., dict[str, Any]],
) -> AsyncIterator[StreamRecord]:
    """Yield only Gmail threads carrying a verified inbound reply to a project send."""
    targets = await asyncio.to_thread(source.load_outbox_targets)
    if targets.is_empty:
        return
    candidates = await asyncio.to_thread(list_outbox_candidate_threads, source, targets)
    yielded = 0
    for thread_id, fallback in candidates:
        if source._max_threads is not None and yielded >= source._max_threads:
            return
        thread = await asyncio.to_thread(source.fetch_thread_or_none, thread_id)
        if thread is None:
            continue
        if (
            match_outbox_reply(
                thread,
                targets=targets,
                allowed_label_ids=source._label_ids,
                include_spam_trash=source._include_spam_trash,
            )
            is None
        ):
            continue
        source.messages.add_thread(thread)
        if source.messages.full:
            await asyncio.to_thread(source.messages.flush)
        yielded += 1
        yield StreamRecord(data=build_document_record(thread, fallback=fallback))


async def preview_outbox_sync(
    source: Any,
    *,
    labels: list[Any],
    warnings: list[str],
    thread_subtitle: Callable[[dict[str, Any]], str],
) -> dict[str, Any]:
    """Preview only verified inbound replies matching this project's sent outbox."""
    targets = await asyncio.to_thread(source.load_outbox_targets)
    if targets.is_empty:
        warnings.append(
            "No project outbox emails have been sent yet; only inbound replies to "
            "sent project emails will sync."
        )
        candidates: list[tuple[str, dict[str, Any]]] = []
    else:
        candidates = await asyncio.to_thread(list_outbox_candidate_threads, source, targets)
    matched_records: list[dict[str, Any]] = []
    for thread_id, fallback in candidates[:_PREVIEW_THREAD_LIMIT]:
        thread = await asyncio.to_thread(source.fetch_thread_or_none, thread_id)
        if thread is None:
            continue
        if (
            match_outbox_reply(
                thread,
                targets=targets,
                allowed_label_ids=source._label_ids,
                include_spam_trash=source._include_spam_trash,
            )
            is None
        ):
            continue
        matched_records.append(
            {
                "id": thread_id,
                "title": str(thread.get("snippet") or fallback.get("snippet") or thread_id),
                "subtitle": thread_subtitle(thread),
                "stream_name": "threads",
            }
        )
    found = len(matched_records)
    to_process = found if source._max_threads is None else min(found, source._max_threads)
    return {
        "status": "record_preview",
        "connector_type": source.connector_type,
        "stream_name": "threads",
        "query": {
            "sync_scope": source._sync_scope,
            "query": source._query,
            "label_ids": source._label_ids,
            "include_spam_trash": source._include_spam_trash,
            "max_threads": source._max_threads,
        },
        "totals": {
            "records_found": found,
            "records_to_process": to_process,
            "records_to_skip": max(0, found - to_process),
            "sample_records": len(matched_records),
            "labels_found": len(labels),
        },
        "records": matched_records,
        "warnings": warnings,
    }


__all__ = [
    "OutboxTargets",
    "build_recipient_queries",
    "is_inbound_message",
    "latest_inbound_message_at",
    "list_outbox_candidate_threads",
    "load_project_outbox_targets",
    "match_outbox_reply",
    "message_internal_datetime",
    "preview_outbox_sync",
    "read_outbox_records",
]
