"""Receive, interpret, retain: the one path both transports feed.

Messages are decoded and interpreted under the connector's mapping without
touching the database, so every message gets an accepted, ignored or rejected
receipt, and then every payload is committed to the raw ledger with that
disposition. Nothing here writes tables or the ontology: the connector's
pipeline reads accepted messages from the ledger each live window. Redelivery
is idempotent at the ledger key.
"""

from __future__ import annotations

import logging
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Sequence

from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.base import utcnow
from backend.models.connectors.machine_intake import MachineIntakeSource
from backend.modules.machine_intake import metrics
from backend.modules.machine_intake.decode import Delivery, decode_delivery
from backend.modules.machine_intake.interpret import Outcome, interpret
from backend.modules.machine_intake.retention import (
    KEY_CONFLICT,
    PAYLOAD_NOT_RETAINABLE,
    Status,
    retain,
)
from backend.modules.machine_intake.sources import SourceContext
from backend.modules.machine_intake.window import READABLE_DISPOSITIONS

logger = logging.getLogger(__name__)
SessionFactory = Callable[[], Session]


class IntakeProcessingError(RuntimeError):
    """The batch could not be retained; nothing was stored and redelivery is safe."""


@dataclass(frozen=True)
class MessageResult:
    index: int
    message_key: str
    status: str  # accepted | duplicate | ignored | rejected
    code: str | None = None


@dataclass
class BatchResult:
    results: list[MessageResult] = field(default_factory=list)
    unmapped_metrics: int = 0
    invalid_values: int = 0

    def count(self, status: str) -> int:
        return sum(1 for item in self.results if item.status == status)


def process_batch(
    session_factory: SessionFactory, ctx: SourceContext, deliveries: Sequence[Delivery]
) -> BatchResult:
    """Interpret and retain ``deliveries`` for one receive endpoint.

    Raises ``IntakeProcessingError`` when the ledger could not be written.
    Every other outcome is a per-message result.
    """

    event_id_fields = tuple(
        dict.fromkeys(sel.event_id_field for s in ctx.mapping.streams for sel in s.selectors)
    )
    decoded = [
        decode_delivery(d, event_id_fields=event_id_fields or ("eventId",)) for d in deliveries
    ]
    outcomes = interpret(ctx.mapping, decoded)
    started = time.monotonic()
    with tenant_scope(ctx.tenant_id):
        try:
            statuses = _retain(session_factory, ctx, outcomes)
        except IntakeProcessingError:
            raise
        except Exception as exc:
            logger.exception("machine intake endpoint %s could not retain a batch", ctx.id)
            record_error(session_factory, ctx, f"{type(exc).__name__}: {exc}"[:2000])
            raise IntakeProcessingError(f"{type(exc).__name__}: {exc}") from exc
        batch = _results(outcomes, statuses)
        batch.unmapped_metrics = sum(o.unmapped_metrics for o in outcomes)
        batch.invalid_values = sum(o.invalid_values for o in outcomes)
        if any(batch.count(status) for status in READABLE_DISPOSITIONS):
            _wake_live_runs(session_factory, ctx)
    metrics.record_batch(batch, time.monotonic() - started)
    return batch


def _wake_live_runs(session_factory: SessionFactory, ctx: SourceContext) -> None:
    """Wake the connector's live pipeline runs that sleep while nothing arrives.

    The messages are already committed, so a failure here loses nothing: a
    sleeping run also checks its source on its own every few minutes.
    """

    from backend.modules.managed_pipelines.runs.stream_idle import wake_idle_runs

    try:
        with session_factory() as session:
            wake_idle_runs(
                session,
                tenant_id=ctx.tenant_id,
                project_id=ctx.project_id,
                connector_id=ctx.connector_id,
            )
    except Exception:
        logger.exception("machine intake endpoint %s could not wake its live runs", ctx.id)


def _retain(
    session_factory: SessionFactory, ctx: SourceContext, outcomes: Sequence[Outcome]
) -> list[Status]:
    with session_factory() as session:
        source = session.get(MachineIntakeSource, ctx.id, with_for_update=True)
        if source is None:
            raise IntakeProcessingError("intake source no longer exists")
        statuses = retain(session, source=source, outcomes=outcomes)
        _count(source, outcomes, statuses)
        session.add(source)
        session.commit()
    return statuses


def _count(
    source: MachineIntakeSource, outcomes: Sequence[Outcome], statuses: Sequence[Status]
) -> None:
    codes: Counter[str] = Counter()
    accepted = ignored = rejected = duplicates = 0
    for outcome, status in zip(outcomes, statuses):
        if status == "duplicate":
            duplicates += 1
        elif status == "conflict":
            rejected += 1
            codes[KEY_CONFLICT] += 1
        elif status == "not_retained":
            rejected += 1
            codes[PAYLOAD_NOT_RETAINABLE] += 1
        elif outcome.disposition == "accepted":
            accepted += 1
        elif outcome.disposition == "ignored":
            ignored += 1
            codes[outcome.code or "unknown"] += 1
        else:
            rejected += 1
            codes[outcome.code or "unknown"] += 1
    now = utcnow()
    source.messages_received += len(outcomes)
    source.messages_accepted += accepted
    source.messages_ignored += ignored
    source.messages_rejected += rejected
    source.messages_duplicate += duplicates
    merged = dict(source.rejection_counts or {})
    for code, count in codes.items():
        merged[code] = int(merged.get(code, 0)) + count
    source.rejection_counts = merged
    source.last_message_at = now
    source.last_flush_at = now
    source.updated_at = now


def _results(outcomes: Sequence[Outcome], statuses: Sequence[Status]) -> BatchResult:
    batch = BatchResult()
    for index, (outcome, status) in enumerate(zip(outcomes, statuses)):
        key = outcome.decoded.message_key
        if status == "conflict":
            item = MessageResult(index, key, "rejected", KEY_CONFLICT)
        elif status == "not_retained":
            item = MessageResult(index, key, "rejected", PAYLOAD_NOT_RETAINABLE)
        elif status == "duplicate":
            item = MessageResult(index, key, "duplicate")
        else:
            item = MessageResult(index, key, outcome.disposition, outcome.code)
        batch.results.append(item)
    return batch


def record_error(session_factory: SessionFactory, ctx: SourceContext, message: str) -> None:
    """Surface why a source is not flowing in its health, without raising."""

    try:
        with tenant_scope(ctx.tenant_id), session_factory() as session:
            source = session.get(MachineIntakeSource, ctx.id, with_for_update=True)
            if source is not None:
                source.last_error = message
                source.last_error_at = utcnow()
                session.add(source)
            session.commit()
    except Exception:
        logger.exception("machine intake source %s could not record an error", ctx.id)


__all__ = [
    "BatchResult",
    "IntakeProcessingError",
    "MessageResult",
    "SessionFactory",
    "process_batch",
    "record_error",
]
