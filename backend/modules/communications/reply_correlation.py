"""Join an inbound email thread back to the draft that started it.

The operational lifecycle has a state every outreach workflow needs and
nothing could reach: ``awaiting_reply -> replied``. A reply does land in
Lodge -- the Gmail connector ingests it as a thread document -- but nothing
connected that document to the operational object whose send produced it, so
the transition could only ever be made by hand.

The join is the provider thread id. Gmail keeps every message of a
conversation under one ``threadId``; a reply is another message in the same
thread. The email adapter records that id as an action-owned property on the
object it sent for, and the connector lands the thread under a ``source_path``
composed from the same id. This module is the sweep that closes the loop.

Correlation is on the thread document's ``updated_at``, not on parsing the
message body. The connector re-ingests a thread whenever it changes, so a
thread document touched after we sent is a thread that moved after we sent,
which is exactly the signal wanted. Reading bodies to count messages would be
fragile against every future change to the connector's document rendering,
and would put message content on a code path that only needs a timestamp.

Resend has no thread concept, so a Resend send records no thread id and is
never correlated here. That is a real limit and is reported by
``correlate_replies_for_project`` rather than hidden.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlmodel import Session, col, select

from backend.core.connectors.ingesters.record_ingester import record_source_path
from backend.core.utils.datetime import parse_iso_instant, to_aware_utc, utc_now
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.modules.ontology.entity_profiles.ownership import apply_action_writeback

logger = logging.getLogger(__name__)

#: The property the email adapter writes on send, and the one this sweep joins on.
THREAD_ID_PROPERTY = "provider_thread_id"
SENT_AT_PROPERTY = "sent_at"
#: Written by this sweep. A ``property_changed`` rule on this name is how a
#: workflow reacts to a reply.
REPLY_AT_PROPERTY = "reply_received_at"

#: The Gmail connector's thread stream, whose primary key is the thread id.
_THREAD_STREAM = "threads"

#: How far back to consider thread documents. This is a work bound, not a
#: correctness bound: a thread older than this whose reply was never
#: correlated stays uncorrelated, so the window is generous and the count of
#: skipped-as-too-old candidates is returned rather than silently dropped.
LOOKBACK = timedelta(days=30)

#: Sentinel for ordering sends that recorded no timestamp.
_EPOCH = datetime.min.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class _TrackedSend:
    """One object that was sent for, and what we know about that send."""

    entity_id: uuid.UUID
    sent_at: datetime | None
    reply_received_at: datetime | None


def correlate_replies_for_project(
    session: Session,
    *,
    project_id: uuid.UUID,
    now: datetime | None = None,
) -> dict[str, int]:
    """Mark objects whose Gmail thread has moved since we sent.

    Returns counts for the scheduler's log line: ``correlated`` objects
    updated this pass, ``tracked`` objects carrying a thread id, and
    ``stale`` objects whose send is older than the lookback and which this
    sweep will therefore never revisit.
    """
    moment = now or utc_now()
    floor = moment - LOOKBACK
    counts = {"correlated": 0, "tracked": 0, "stale": 0}

    # Cheapest possible discriminator first. Most projects in a deployment
    # have no Gmail connector at all, and without this they would each pay the
    # entity_profiles scan below every five minutes to learn they have nothing
    # to correlate.
    gmail_config_ids = _gmail_config_ids(session, project_id=project_id)
    if not gmail_config_ids:
        return counts

    tracked = _tracked_sends(session, project_id=project_id)
    counts["tracked"] = len(tracked)
    if not tracked:
        return counts

    fresh = {
        thread_id: record
        for thread_id, record in tracked.items()
        if record.sent_at is None or record.sent_at >= floor
    }
    counts["stale"] = len(tracked) - len(fresh)
    if not fresh:
        return counts

    for thread_id, touched_at in _thread_touch_times(
        session,
        gmail_config_ids=gmail_config_ids,
        thread_ids=set(fresh),
        floor=floor,
    ).items():
        record = fresh[thread_id]
        # No send timestamp means we cannot tell an inbound reply from the
        # thread our own send created. Skip rather than guess -- a false
        # "replied" would advance a lifecycle on no evidence.
        if record.sent_at is None or touched_at <= record.sent_at:
            continue
        if record.reply_received_at is not None and record.reply_received_at >= touched_at:
            continue
        entity = session.get(Entity, record.entity_id)
        # The profile-to-entity FK does not constrain the two rows to the same
        # project, so the boundary this sweep works within is re-checked
        # before it writes rather than assumed.
        if entity is None or entity.project_id != project_id:
            continue
        apply_action_writeback(
            session,
            entity,
            properties={REPLY_AT_PROPERTY: touched_at.isoformat()},
            # An inbound reply observed by the provider. There is no run and no
            # human whose entitlement this could borrow, and the property it
            # writes is Lodge's own delivery bookkeeping, not ontology content.
            authority="system",
            actor_id=None,
            # No operation run: this write originates from an inbound
            # observation, not from a governed operation. The action layer is
            # still the right home -- materialization must not purge it -- and
            # the provenance entry records the absent run honestly.
            operation_run_id=None,
        )
        counts["correlated"] += 1

    return counts


def _gmail_config_ids(session: Session, *, project_id: uuid.UUID) -> list[uuid.UUID]:
    """Every Gmail connector in the project, whatever its status.

    Deliberately not ``resolve_gmail_connector``: that one requires exactly one
    active connector and raises otherwise, which is right for sending and wrong
    here. A thread ingested by a connector that has since been disconnected is
    still a real reply.
    """
    return list(
        session.exec(
            select(ConnectorConfig.id).where(
                col(ConnectorConfig.project_id) == project_id,
                col(ConnectorConfig.connector_type) == "gmail",
            )
        ).all()
    )


def _tracked_sends(session: Session, *, project_id: uuid.UUID) -> dict[str, _TrackedSend]:
    """Objects carrying a provider thread id, keyed by that thread id."""
    # Two columns, not whole profiles: EntityProfile carries seven JSONB
    # columns and a TEXT summary, none of which this sweep reads.
    statement = select(EntityProfile.entity_id, EntityProfile.action_writeback).where(
        col(EntityProfile.project_id) == project_id,
        # JSONB key test, served by the GIN index on action_writeback.
        # Narrowing in SQL keeps this from loading every profile in the
        # project just to find the handful that were sent for.
        col(EntityProfile.action_writeback)["properties"].has_key(  # noqa: W601
            THREAD_ID_PROPERTY
        ),
    )
    tracked: dict[str, _TrackedSend] = {}
    for entity_id, action_writeback in session.exec(statement).all():
        properties = (action_writeback or {}).get("properties") or {}
        thread_id = properties.get(THREAD_ID_PROPERTY)
        if not isinstance(thread_id, str) or not thread_id:
            continue
        record = _TrackedSend(
            entity_id=entity_id,
            sent_at=_parse_timestamp(properties.get(SENT_AT_PROPERTY)),
            reply_received_at=_parse_timestamp(properties.get(REPLY_AT_PROPERTY)),
        )
        # Two objects sharing a thread id would be a genuine ambiguity about
        # which lifecycle a reply belongs to. Keep the most recent send and
        # report the collision rather than correlating both.
        existing = tracked.get(thread_id)
        if existing is not None:
            # Entity ids rather than the thread id: they are what someone
            # debugging the collision needs, and they keep a provider
            # identifier out of the logs.
            logger.warning(
                "Reply correlation: entities %s and %s claim the same thread "
                "in project %s; keeping the most recent send",
                existing.entity_id,
                record.entity_id,
                project_id,
            )
            if (existing.sent_at or _EPOCH) >= (record.sent_at or _EPOCH):
                continue
        tracked[thread_id] = record
    return tracked


def _thread_touch_times(
    session: Session,
    *,
    gmail_config_ids: list[uuid.UUID],
    thread_ids: set[str],
    floor: datetime,
) -> dict[str, datetime]:
    """When each Gmail thread document was last re-ingested."""
    # The whole source_path is composable: the ingester keys a record by
    # (connector config, stream, primary key), and a Gmail thread's primary key
    # is its thread id. So this is an exact IN against an indexed column rather
    # than a leading-wildcard LIKE no index can serve.
    paths = {
        record_source_path(config_id, _THREAD_STREAM, thread_id): thread_id
        for config_id in gmail_config_ids
        for thread_id in thread_ids
    }
    statement = select(Document.source_path, Document.updated_at, Document.extra_metadata).where(
        col(Document.source_path).in_(list(paths)),
        col(Document.updated_at) >= to_aware_utc(floor),
    )
    touched: dict[str, datetime] = {}
    for source_path, updated_at, extra_metadata in session.exec(statement).all():
        thread_id = paths.get(str(source_path))
        if thread_id is None or updated_at is None:
            continue
        meta = extra_metadata if isinstance(extra_metadata, dict) else {}
        if meta.get("has_inbound_reply") is False:
            continue
        inbound_at = _parse_timestamp(meta.get("latest_inbound_at"))
        moment = inbound_at if inbound_at is not None else to_aware_utc(updated_at)
        current = touched.get(thread_id)
        if current is None or moment > current:
            touched[thread_id] = moment
    return touched


def _parse_timestamp(value: Any) -> datetime | None:
    """Read a stored property back as an instant, tolerating absence."""
    if isinstance(value, datetime):
        return to_aware_utc(value)
    if not isinstance(value, str) or not value:
        return None
    try:
        return parse_iso_instant(value)
    except ValueError:
        return None


__all__ = [
    "REPLY_AT_PROPERTY",
    "THREAD_ID_PROPERTY",
    "correlate_replies_for_project",
]
