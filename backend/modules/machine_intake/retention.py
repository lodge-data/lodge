"""Immutable raw message ledger: every received payload is stored before it is used.

Rows are keyed by ``(source, message_key)``. A redelivery with identical bytes is
a duplicate and changes nothing. A different payload under an existing key is a
conflict: the original is kept untouched and the newcomer is retained under a
distinct key as a rejected message, so neither is lost and neither is trusted.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
import zlib
from dataclasses import dataclass
from typing import Any, Literal, Sequence

from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, col, select

from backend.models.connectors.machine_intake import MachineIntakeSource, MachineRawEnvelope
from backend.modules.machine_intake.decode import MAX_STORED_PAYLOAD_BYTES
from backend.modules.machine_intake.interpret import Outcome

logger = logging.getLogger(__name__)
KEY_CONFLICT = "message_key_conflict"
PAYLOAD_NOT_RETAINABLE = "payload_exceeds_retention_limit"
_CHUNK = 500
ZLIB_LEVEL = 6

Status = Literal["inserted", "duplicate", "conflict", "not_retained"]


@dataclass(frozen=True)
class _Entry:
    index: int
    key: str
    outcome: Outcome
    digest: str
    conflict: bool = False

    def row(self, source: MachineIntakeSource) -> dict[str, Any]:
        message = self.outcome.decoded
        return {
            "id": uuid.uuid4(),
            "tenant_id": source.tenant_id,
            "project_id": source.project_id,
            "source_id": source.id,
            "message_key": self.key,
            "transport": message.delivery.transport,
            "topic": message.delivery.topic,
            "captured_at": self.outcome.captured_at,
            "received_at": message.delivery.received_at,
            "content_hash": self.digest,
            "size_bytes": len(message.delivery.payload),
            "payload": zlib.compress(message.delivery.payload, ZLIB_LEVEL),
            "payload_encoding": "zlib",
            "disposition": "rejected" if self.conflict else self.outcome.disposition,
            "rejection_code": KEY_CONFLICT if self.conflict else self.outcome.code,
        }


def payload_bytes(row: MachineRawEnvelope) -> bytes:
    """The exact bytes that were received, verified against the stored digest."""

    data = zlib.decompress(row.payload) if row.payload_encoding == "zlib" else bytes(row.payload)
    if hashlib.sha256(data).hexdigest() != row.content_hash:
        raise ValueError(f"raw envelope {row.message_key} failed integrity verification")
    return data


def retain(
    session: Session, *, source: MachineIntakeSource, outcomes: Sequence[Outcome]
) -> list[Status]:
    """Store each distinct message once; one status per outcome, in input order."""

    statuses: list[Status] = ["inserted"] * len(outcomes)
    first_seen: dict[str, str] = {}
    entries: list[_Entry] = []
    for index, outcome in enumerate(outcomes):
        message = outcome.decoded
        payload = message.delivery.payload
        if not payload or len(payload) > MAX_STORED_PAYLOAD_BYTES:
            statuses[index] = "not_retained"
            logger.error(
                "machine intake source %s received an unretainable %d-byte payload on %r",
                source.id,
                len(payload),
                message.delivery.topic,
            )
            continue
        key = message.message_key
        digest = hashlib.sha256(payload).hexdigest()
        prior = first_seen.get(key)
        if prior is None:
            first_seen[key] = digest
            entries.append(_Entry(index, key, outcome, digest))
        elif prior == digest:
            statuses[index] = "duplicate"
        else:
            statuses[index] = "conflict"
            entries.append(_Entry(index, f"{key}#conflict:{digest[:16]}", outcome, digest, True))

    stored = _store(session, source, entries)
    for entry in entries:
        if entry.conflict and entry.key not in stored:
            statuses[entry.index] = "duplicate"
    repeated = [e for e in entries if not e.conflict and e.key not in stored]
    if repeated:
        existing = dict(
            session.exec(
                select(MachineRawEnvelope.message_key, MachineRawEnvelope.content_hash)
                .where(col(MachineRawEnvelope.source_id) == source.id)
                .where(col(MachineRawEnvelope.message_key).in_([e.key for e in repeated]))
            ).all()
        )
        late: list[_Entry] = []
        for entry in repeated:
            if existing.get(entry.key) == entry.digest:
                statuses[entry.index] = "duplicate"
            else:
                statuses[entry.index] = "conflict"
                late.append(
                    _Entry(
                        entry.index,
                        f"{entry.key}#conflict:{entry.digest[:16]}",
                        entry.outcome,
                        entry.digest,
                        True,
                    )
                )
        for entry in late:
            if entry.key not in _store(session, source, [entry]):
                statuses[entry.index] = "duplicate"
    return statuses


def _store(session: Session, source: MachineIntakeSource, entries: list[_Entry]) -> set[str]:
    stored: set[str] = set()
    for start in range(0, len(entries), _CHUNK):
        rows = [entry.row(source) for entry in entries[start : start + _CHUNK]]
        stored |= set(
            session.execute(
                insert(MachineRawEnvelope)
                .values(rows)
                .on_conflict_do_nothing(index_elements=["source_id", "message_key"])
                .returning(col(MachineRawEnvelope.message_key))
            ).scalars()
        )
    return stored


__all__ = ["KEY_CONFLICT", "PAYLOAD_NOT_RETAINABLE", "Status", "payload_bytes", "retain"]
