"""One live window of a machine telemetry connector: ledger to stream tables.

Each window reads the messages the ledger holds after the connector's cursor
(accepted and ignored ones; rejected messages could not be read and never will),
interprets them under the connector's current mapping, and appends one
row per reading to the table of the stream it belongs to. Tables are append-only
and each window's rows are one append keyed on the window's ledger range, so a
window repeated after a crash adds nothing twice. Nothing here writes entities,
time series or state: the pipeline's mapping step does that from the tables.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Iterable

import pandas as pd
from sqlalchemy import func, literal, tuple_
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.base import utcnow
from backend.models.connectors.machine_intake import MachineRawEnvelope
from backend.models.connectors.stream_states import ConnectorStreamState
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.machine_intake import metrics
from backend.modules.machine_intake.config import IntakeMapping, StreamSpec
from backend.modules.machine_intake.decode import Delivery, decode_delivery
from backend.modules.machine_intake.feeds import feed_for, feed_source, frame_for
from backend.modules.machine_intake.interpret import interpret
from backend.modules.machine_intake.retention import payload_bytes
from backend.modules.ontology.observations.mapping_bindings import find_entities_for_rows
from backend.modules.ontology.observations.positional import (
    active_mapping,
    append_observations,
)

SessionFactory = Callable[[], Session]
#: The connector stream whose cursor a window advances.
CURSOR_STREAM = "messages"
#: Stream-state rows named this way hold each stream table's high-water mark.
STREAM_MARK_PREFIX = "stream:"
#: Ledger dispositions a window reads. Ignored messages are re-read because a
#: mapping that gained a stream since they arrived may now accept them.
READABLE_DISPOSITIONS = ("accepted", "ignored")
#: Base columns added after the first telemetry tables were written.
OPTIONAL_BASE_COLUMNS = ("received_at",)


@dataclass(frozen=True, order=True)
class WindowCursor:
    """Position in an endpoint's ledger: the last envelope a window consumed."""

    received_at: datetime
    envelope_id: uuid.UUID

    def as_state(self) -> dict[str, str]:
        return {"received_at": self.received_at.isoformat(), "envelope_id": str(self.envelope_id)}

    @classmethod
    def from_state(cls, state: dict[str, Any] | None) -> WindowCursor | None:
        if not state or not state.get("received_at") or not state.get("envelope_id"):
            return None
        return cls(
            received_at=datetime.fromisoformat(str(state["received_at"])),
            envelope_id=uuid.UUID(str(state["envelope_id"])),
        )


@dataclass
class WindowReadings:
    """Interpreted rows of one window, by stream name, and where the window ended."""

    envelopes: int = 0
    # Where the window started (exclusive) and ended (inclusive) in the ledger.
    started_after: WindowCursor | None = None
    cursor: WindowCursor | None = None
    rows: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    # The ledger position each row came from, parallel to ``rows``.
    positions: dict[str, list[WindowCursor]] = field(default_factory=dict)

    def row_count(self) -> int:
        return sum(len(items) for items in self.rows.values())

    def append_key(self, connector_id: uuid.UUID, stream: str) -> str:
        """The same messages give the same key, so a repeated window appends nothing."""

        start = self.started_after.as_state() if self.started_after else {}
        end = self.cursor.as_state() if self.cursor else {}
        material = f"{connector_id}:{stream}:{sorted(start.items())}:{sorted(end.items())}"
        return f"telemetry-window:{hashlib.sha256(material.encode()).hexdigest()}"


def _readable_after(endpoint_id: uuid.UUID, cursor: WindowCursor | None) -> list[Any]:
    """The ledger rows a window reads: readable messages after ``cursor``."""

    clauses: list[Any] = [
        col(MachineRawEnvelope.source_id) == endpoint_id,
        col(MachineRawEnvelope.disposition).in_(READABLE_DISPOSITIONS),
    ]
    if cursor is not None:
        clauses.append(
            tuple_(col(MachineRawEnvelope.received_at), col(MachineRawEnvelope.id))
            > tuple_(literal(cursor.received_at), literal(cursor.envelope_id))
        )
    return clauses


def has_unread(session: Session, *, connector_id: uuid.UUID, endpoint_id: uuid.UUID) -> bool:
    """Whether a window would read anything now: one indexed probe, no lock, no write."""

    state = session.get(ConnectorStreamState, (connector_id, CURSOR_STREAM))
    cursor = WindowCursor.from_state(state.state_json if state else None)
    probe = select(MachineRawEnvelope.id).where(*_readable_after(endpoint_id, cursor)).limit(1)
    return session.exec(probe).first() is not None


def count_unread(
    session: Session, *, connector_id: uuid.UUID, endpoint_id: uuid.UUID, cap: int
) -> int:
    """How many messages a window would read now, counting at most ``cap``."""

    state = session.get(ConnectorStreamState, (connector_id, CURSOR_STREAM))
    cursor = WindowCursor.from_state(state.state_json if state else None)
    unread = (
        select(MachineRawEnvelope.id)
        .where(*_readable_after(endpoint_id, cursor))
        .limit(cap)
        .subquery()
    )
    return int(session.exec(select(func.count()).select_from(unread)).one())


def read_window(
    session: Session,
    *,
    endpoint_id: uuid.UUID,
    mapping: IntakeMapping,
    cursor: WindowCursor | None,
    limit: int,
) -> WindowReadings:
    """Interpret up to ``limit`` readable messages after ``cursor``, oldest first.

    Ignored messages are re-read because a mapping that gained a stream since
    they arrived may now accept them; resetting the cursor re-applies history.
    """

    statement = (
        select(MachineRawEnvelope)
        .where(*_readable_after(endpoint_id, cursor))
        .order_by(col(MachineRawEnvelope.received_at), col(MachineRawEnvelope.id))
        .limit(limit)
    )
    envelopes = list(session.exec(statement).all())
    readings = WindowReadings(envelopes=len(envelopes), started_after=cursor)
    if not envelopes:
        return readings
    last = envelopes[-1]
    readings.cursor = WindowCursor(received_at=last.received_at, envelope_id=last.id)
    event_id_fields = tuple(
        dict.fromkeys(sel.event_id_field for s in mapping.streams for sel in s.selectors)
    )
    decoded = [
        decode_delivery(
            Delivery(
                topic=row.topic,
                payload=payload_bytes(row),
                transport=row.transport,  # type: ignore[arg-type]
                received_at=row.received_at,
            ),
            event_id_fields=event_id_fields or ("eventId",),
        )
        for row in envelopes
    ]
    for envelope, outcome in zip(envelopes, interpret(mapping, decoded)):
        if outcome.disposition != "accepted":
            continue
        position = WindowCursor(received_at=envelope.received_at, envelope_id=envelope.id)
        for stream_name, row in outcome.rows:
            readings.positions.setdefault(stream_name, []).append(position)
            readings.rows.setdefault(stream_name, []).append(
                {**row, "received_at": envelope.received_at}
            )
    return readings


@dataclass(frozen=True)
class StreamTableWrite:
    stream: str
    datatable_id: uuid.UUID
    display_name: str
    rows: int


def append_window(
    session: Session,
    *,
    project: Project,
    connector_id: uuid.UUID,
    connector_name: str,
    mapping: IntakeMapping,
    readings: WindowReadings,
) -> list[StreamTableWrite]:
    """Append a window's rows to each stream's table, in mapping order.

    Mapping order matters for ``defer_identity_to``: a stream that defers to
    another sees the other stream's identities from this window as well as the
    entities that already exist, so one place never becomes two rows' worth of
    entities.
    """

    frames: dict[str, pd.DataFrame] = {}
    writes: list[StreamTableWrite] = []
    arrived = [stream.name for stream in mapping.streams if readings.rows.get(stream.name)]
    existing = stream_tables(
        session, project_id=project.id, connector_id=connector_id, streams=arrived
    )
    marks = _stream_marks(session, connector_id, arrived)
    for stream in mapping.streams:
        if stream.name not in marks:
            continue
        rows = _unseen(marks[stream.name], stream.name, readings)
        mark = marks[stream.name]
        if not rows:
            continue
        frame = _keep_schema(frame_for(stream, rows), existing.get(stream.name))
        frame = _without_deferred(session, project, connector_id, stream, frame, frames)
        frames[stream.name] = frame
        if frame.empty:
            continue
        feed = feed_for(connector_id, connector_name, mapping, stream)
        table, _mapping = append_observations(
            session,
            project=project,
            feed=feed,
            frame=frame,
            connector_config_id=connector_id,
            # Appends, not upserts: an append-only history is what the mapping
            # step reads exactly, window by window, instead of the whole table.
            append_key=readings.append_key(connector_id, stream.name),
        )
        mark.state_json = max(readings.positions[stream.name]).as_state()
        session.add(mark)
        writes.append(
            StreamTableWrite(
                stream=stream.name,
                datatable_id=table.id,
                display_name=table.display_name,
                rows=int(len(frame)),
            )
        )
        metrics.ROWS_WRITTEN.inc(len(frame))
    return writes


def _keep_schema(frame: pd.DataFrame, table: DataTable | None) -> pd.DataFrame:
    """Leave out base columns a table created before they existed does not have.

    Widening a table changes its schema, and a schema change makes the next
    reader of its history read the whole table once. Tables written before
    ``received_at`` existed keep their columns, so their live windows stay exact.
    """

    if table is None:
        return frame
    known = {str(column.get("name")) for column in table.columns or []}
    missing = [name for name in OPTIONAL_BASE_COLUMNS if name not in known]
    return frame.drop(columns=missing) if missing else frame


def stream_mark_name(stream: str) -> str:
    """The connector stream-state row holding a stream table's high-water mark."""

    return f"{STREAM_MARK_PREFIX}{stream}"


def _stream_marks(
    session: Session, connector_id: uuid.UUID, streams: list[str]
) -> dict[str, ConnectorStreamState]:
    """Each stream's high-water mark row, new rows for streams without one."""

    if not streams:
        return {}
    names = {stream_mark_name(stream): stream for stream in streams}
    found = {
        row.stream_name: row
        for row in session.exec(
            select(ConnectorStreamState)
            .where(col(ConnectorStreamState.connector_id) == connector_id)
            .where(col(ConnectorStreamState.stream_name).in_(list(names)))
        ).all()
    }
    now = utcnow()
    marks: dict[str, ConnectorStreamState] = {}
    for name, stream in names.items():
        mark = found.get(name) or ConnectorStreamState(
            connector_id=connector_id, stream_name=name, state_json={}
        )
        mark.updated_at = now
        marks[stream] = mark
    return marks


def _unseen(
    mark: ConnectorStreamState, stream: str, readings: WindowReadings
) -> list[dict[str, Any]]:
    """The window's rows for ``stream`` past the stream table's high-water mark.

    A stream remembers the last ledger position it was given, so re-reading the
    ledger after its cursor is cleared appends only what a stream has not seen:
    a stream added since gets the full history, the others get nothing twice.
    """

    rows = readings.rows.get(stream) or []
    seen = WindowCursor.from_state(mark.state_json)
    if seen is None or not rows:
        return rows
    positions = readings.positions[stream]
    kept = [(row, at) for row, at in zip(rows, positions) if at > seen]
    readings.positions[stream] = [at for _, at in kept]
    return [row for row, _ in kept]


def stream_tables(
    session: Session, *, project_id: uuid.UUID, connector_id: uuid.UUID, streams: Iterable[str]
) -> dict[str, DataTable]:
    """The existing table of each named stream."""

    paths = {feed_source(connector_id, name): name for name in streams}
    rows = session.exec(
        select(DataTable)
        .where(col(DataTable.project_id) == project_id)
        .where(col(DataTable.source_path).in_(list(paths)))
        .where(col(DataTable.archived_at).is_(None))
    ).all()
    return {paths[str(row.source_path)]: row for row in rows}


def _without_deferred(
    session: Session,
    project: Project,
    connector_id: uuid.UUID,
    stream: StreamSpec,
    frame: pd.DataFrame,
    earlier: dict[str, pd.DataFrame],
) -> pd.DataFrame:
    """Drop rows whose identity belongs to a stream this one defers to."""

    if not stream.defer_identity_to or frame.empty:
        return frame
    keys = sorted(set(frame["entity_key"]))
    held: set[str] = set()
    for name in stream.defer_identity_to:
        other = earlier.get(name)
        if other is not None:
            held.update(str(key) for key in other["entity_key"])
    tables = stream_tables(
        session, project_id=project.id, connector_id=connector_id, streams=stream.defer_identity_to
    )
    for table in tables.values():
        mapping = active_mapping(session, table)
        pending = [key for key in keys if key not in held]
        if mapping is None or not pending:
            continue
        found = find_entities_for_rows(
            session,
            mapping=mapping,
            datatable=table,
            config=dict(mapping.mapping_config or {}),
            rows=[{"entity_key": key} for key in pending],
        )
        held.update(key for key, entity in zip(pending, found) if entity is not None)
    return frame[~frame["entity_key"].isin(held)].reset_index(drop=True) if held else frame


def run_window(
    session_factory: SessionFactory,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    endpoint_id: uuid.UUID,
    connector_id: uuid.UUID,
    connector_name: str,
    mapping: IntakeMapping,
    limit: int,
) -> tuple[WindowReadings, list[StreamTableWrite]]:
    """Read, append and advance the cursor in one transaction: exactly once.

    The cursor row is locked for the window, so two windows of one connector
    never read the same messages, and it advances in the same commit as the
    appended rows, so a failed window leaves both untouched.
    """

    with tenant_scope(tenant_id), session_factory() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise ValueError("the connector's project no longer exists")
        state = session.get(
            ConnectorStreamState, (connector_id, CURSOR_STREAM), with_for_update=True
        )
        readings = read_window(
            session,
            endpoint_id=endpoint_id,
            mapping=mapping,
            cursor=WindowCursor.from_state(state.state_json if state else None),
            limit=limit,
        )
        writes = append_window(
            session,
            project=project,
            connector_id=connector_id,
            connector_name=connector_name,
            mapping=mapping,
            readings=readings,
        )
        if readings.cursor is not None:
            if state is None:
                state = ConnectorStreamState(
                    connector_id=connector_id,
                    stream_name=CURSOR_STREAM,
                    tenant_id=tenant_id,
                )
            state.state_json = readings.cursor.as_state()
            state.updated_at = utcnow()
            session.add(state)
        session.commit()
    return readings, writes


__all__ = [
    "CURSOR_STREAM",
    "READABLE_DISPOSITIONS",
    "STREAM_MARK_PREFIX",
    "StreamTableWrite",
    "WindowCursor",
    "WindowReadings",
    "append_window",
    "has_unread",
    "read_window",
    "run_window",
    "stream_mark_name",
    "stream_tables",
]
