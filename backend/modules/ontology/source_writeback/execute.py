"""Send planned source writes, apply the mapping's policies, and record every attempt.

Ordering. The source is written before Lodge commits its side of the edit.
Inside an operation run every write waits until all of the run's effects
succeeded (``scope.py``), and still runs inside the run's savepoint: a write
the source refuses raises, the savepoint rolls back, and neither side
changed. When one edit reaches several source cells and a later one is
refused, the cells already written are put back to the values they held, so
a refused edit leaves no source changed. If Lodge then fails to commit after
the source was written, the source holds the newer value and the next sync
brings it into Lodge: the two converge instead of silently disagreeing.

Every attempt, written or not, is a ``source_writebacks`` row (``ledger.py``).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, Callable

from sqlmodel import Session

from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    get_writer,
    write_record,
)
from backend.core.db.session import get_session
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.tables.source_writebacks import (
    STATUS_CONFLICT_REFUSED,
    STATUS_NOT_WRITTEN,
    STATUS_OVERWRITTEN,
    STATUS_QUEUED,
    STATUS_REFUSED,
    STATUS_WRITTEN,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.source_writeback import ledger
from backend.modules.ontology.source_writeback.addressing import (
    CellWrite,
    Conflict,
    Unaddressable,
    WriterCall,
    addresser_for,
)
from backend.modules.ontology.source_writeback.cells import same_value
from backend.modules.ontology.source_writeback.holds import set_hold
from backend.modules.ontology.source_writeback.outcomes import build_outcome, refusal_message
from backend.modules.ontology.source_writeback.plan import PlannedSource, PropertyPlan
from backend.modules.ontology.source_writeback.settings import (
    CONFLICT_REFUSE,
    value_key,
)

#: Outcome of a property whose source cells already hold the edited value.
STATUS_UNCHANGED = "unchanged"


class SourceWritebackRefused(OperationValidationError):
    """The edit cannot be written to its source, and its mapping refuses it."""

    def __init__(self, message: str, outcomes: list[dict[str, Any]]) -> None:
        super().__init__(message)
        self.outcomes = outcomes

    def detail(self) -> dict[str, Any]:
        return {"message": str(self), "source_writeback": self.outcomes}


@dataclass(frozen=True)
class EditContext:
    """Who made the edit and how its writes are keyed for replay."""

    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    actor_id: uuid.UUID | None
    operation_run_id: uuid.UUID | None
    #: Identifies this edit: a retried run or request replays its receipts.
    request_key: str
    #: True for writes no person triggered (rules, schedules).
    background: bool
    edited_at: datetime


@dataclass
class _Sent:
    edit: EditContext
    plan: PropertyPlan
    planned: PlannedSource
    call: WriterCall
    response: dict[str, Any]


@dataclass
class _Result:
    status: str
    reason: str | None = None
    current: dict[str, Any] = field(default_factory=dict)
    response: dict[str, Any] = field(default_factory=dict)
    already_applied: bool = False


def _before_write(edit: EditContext, settle: Callable[[], None] | None) -> Callable[[], None]:
    def check() -> None:
        if settle is not None:
            settle()
        from backend.core.policies.project_policy import (
            ProjectPolicyOperation,
            enforce_project_policy,
        )

        with get_session() as session:
            enforce_project_policy(
                session,
                project_id=edit.project_id,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
                actor_id=edit.actor_id,
            )

    return check


@contextmanager
def _preflight(edit: EditContext, call: WriterCall) -> Iterator[Callable[[], None]]:
    """Run the addresser's checks beside the write; yields a wait for their verdict.

    The checks and the write's own reads each wait on the provider, and a person
    waits for both, so they overlap. The caller must settle before it trusts or
    sends anything. Leaving the block settles too, and a refusal outranks the
    write's own error: a source Lodge may no longer touch says so, whatever else
    went wrong or was replayed.
    """
    addresser = addresser_for(call.connector_type)
    scope = copy_context()
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="writeback-preflight") as pool:
        verdict = pool.submit(scope.run, addresser.preflight, _context(edit, call), call)
        try:
            yield verdict.result
        finally:
            verdict.result()


def _context(
    edit: EditContext, call: WriterCall, settle: Callable[[], None] | None = None
) -> WriteContext:
    return WriteContext(
        session_factory=get_session,
        connector_id=call.connector_id,
        project_id=edit.project_id,
        tenant_id=edit.tenant_id,
        actor_id=edit.actor_id,
        background=edit.background,
        before_write=_before_write(edit, settle),
        settle=settle,
    )


def _write(
    edit: EditContext,
    call: WriterCall,
    record: dict[str, Any],
    suffix: str,
    settle: Callable[[], None] | None = None,
) -> dict:
    writer = get_writer(call.connector_type)
    key = writer.receipt_key(
        record_type=call.record_type,
        operation=call.operation,
        record=record,
        target_key=call.target_key,
        request_key=f"{edit.request_key}{suffix}",
    )
    return write_record(
        writer,
        _context(edit, call, settle),
        record_type=call.record_type,
        operation=call.operation,
        record=record,
        key=key,
    )


def _holds(conflict: Conflict, call: WriterCall, values: Callable[[CellWrite], Any]) -> bool:
    return all(
        write.cell.column in conflict.current
        and same_value(conflict.current[write.cell.column], values(write))
        for write in call.writes
    )


def _send(edit: EditContext, call: WriterCall, policy: str, suffix: str = "") -> _Result:
    """One writer call under one conflict policy, retried once on a moved version."""
    addresser = addresser_for(call.connector_type)
    try:
        with _preflight(edit, call) as settle:
            response = _write(edit, call, call.record, suffix, settle)
        return _Result(STATUS_WRITTEN, response=response)
    except ConnectorWriteError as exc:
        conflict = addresser.conflict(exc, call)
        if conflict is None:
            return _Result(STATUS_NOT_WRITTEN, reason=str(exc))
    current = dict(conflict.current)
    if not conflict.identity_changed and _holds(conflict, call, lambda write: write.value):
        # A retry after the write landed: the source already holds the edit.
        return _Result(STATUS_WRITTEN, current=current, already_applied=True)
    if conflict.identity_changed or conflict.retry_record is None:
        return _Result(STATUS_CONFLICT_REFUSED, reason=conflict.message, current=current)
    unchanged = _holds(conflict, call, lambda write: write.cell.read_value)
    if not unchanged and policy == CONFLICT_REFUSE:
        return _Result(STATUS_CONFLICT_REFUSED, reason=conflict.message, current=current)
    try:
        response = _write(edit, call, conflict.retry_record, f"{suffix}:retry")
    except ConnectorWriteError as exc:
        again = addresser.conflict(exc, call)
        status = STATUS_CONFLICT_REFUSED if again is not None else STATUS_NOT_WRITTEN
        return _Result(status, reason=str(exc), current=current)
    return _Result(
        STATUS_WRITTEN if unchanged else STATUS_OVERWRITTEN, current=current, response=response
    )


def _undo(session: Session, sent: list[_Sent]) -> list[str]:
    """Put back cells already written for an edit that was then refused; what failed."""
    failed: list[str] = []
    for item in reversed(sent):
        addresser = addresser_for(item.call.connector_type)
        previous = addresser.previous(item.response, item.call)
        writes = [
            CellWrite(
                cell=replace(write.cell, row={**write.cell.row, write.cell.column: write.value}),
                value=previous.get(write.cell.column, write.cell.read_value),
                check=True,
            )
            for write in item.call.writes
        ]
        try:
            reverse = addresser.address(session, writes)
            result = _send(item.edit, reverse, CONFLICT_REFUSE, ":undo")
            reason = result.reason if result.status != STATUS_WRITTEN else None
        except Unaddressable as exc:
            reason = str(exc)
        where = ", ".join(item.call.locations.values())
        if reason is not None:
            failed.append(f"{where}: {reason}")
        ledger.record(
            _attempt(item.edit, item.plan, item.planned),
            status=STATUS_NOT_WRITTEN if reason is not None else STATUS_REFUSED,
            reason=(
                f"The edit was refused, and putting back the value this cell held failed: {reason}"
                if reason is not None
                else "The edit was refused, so the value this cell held was put back."
            ),
            lodge_value=item.plan.lodge_value,
            cell=item.call.writes[0].cell,
            connector_type=item.call.connector_type,
            location=where,
        )
    return failed


def _attempt(edit: EditContext, plan: PropertyPlan, planned: PlannedSource) -> ledger.Attempt:
    return ledger.Attempt(
        project_id=edit.project_id,
        tenant_id=edit.tenant_id,
        project_branch_id=current_project_branch_id(),
        entity_id=plan.entity.id,
        property_name=plan.property_name,
        mapping_id=planned.mapping.id,
        operation_run_id=edit.operation_run_id,
        actor_id=edit.actor_id,
        background=edit.background,
    )


def _record_calls(
    edit: EditContext,
    plan: PropertyPlan,
    planned: PlannedSource,
    call: WriterCall,
    result: _Result,
    status: str,
) -> uuid.UUID | None:
    attempt = _attempt(edit, plan, planned)
    ledger_id = None
    for write in call.writes:
        ledger_id = ledger.record(
            attempt,
            status=status,
            reason=result.reason,
            lodge_value=plan.lodge_value,
            cell=write.cell,
            connector_type=call.connector_type,
            location=call.locations.get(write.cell.column),
            source_value=write.value,
            source_current_value=result.current.get(write.cell.column),
        )
    return ledger_id


def _overwritten_history(
    session: Session, edit: EditContext, plan: PropertyPlan, planned: PlannedSource, current: Any
) -> None:
    """Keep the source's newer value, which a "Lodge edit wins" write replaced, in history."""
    if plan.value_type is None:
        return
    from backend.modules.ontology.property_writes.write_plan import refresh_after_dated_writes
    from backend.modules.ontology.timeseries.observations import (
        insert_entity_timeseries_observation,
    )

    lodge_form = planned.source.config.lodge_value(current)
    insert_entity_timeseries_observation(
        session,
        entity=plan.entity,
        property_name=plan.property_name,
        observed_at=edit.edited_at - timedelta(milliseconds=1),
        value=lodge_form,
        value_type=plan.value_type,
        evidence=(
            f"The source held {value_key(current)!r} when an edit in Lodge overwrote it "
            f"(mapping {planned.mapping.name!r})."
        ),
        actor_id=edit.actor_id,
        idempotency_key=f"source-writeback:{edit.request_key}:{plan.property_name}",
    )
    refresh_after_dated_writes(session, [plan.entity], property_names=[plan.property_name])


def _record_deferred(
    edit: EditContext, plan: PropertyPlan, planned: PlannedSource, *, status: str
) -> list[dict[str, Any]]:
    """Record a deferred edit (queued on Main, or held on a branch until merge):
    one row per planned cell, or one row when its cells are not known yet."""
    outcomes = []
    calls: list[WriterCall | None] = list(planned.calls) or [None]
    for call in calls:
        result = _Result(status, reason=planned.unwritable)
        ledger_id = (
            _record_calls(edit, plan, planned, call, result, status)
            if call is not None
            else ledger.record(
                _attempt(edit, plan, planned),
                status=status,
                reason=planned.unwritable,
                lodge_value=plan.lodge_value,
            )
        )
        outcomes.append(
            build_outcome(
                plan,
                planned,
                status,
                reason=planned.unwritable,
                call=call,
                ledger_id=ledger_id,
            )
        )
    return outcomes


def _first_current(results: list[_Result]) -> Any:
    for result in results:
        for value in result.current.values():
            return value
    return None


def send_plans(
    session: Session, plans: list[tuple[PropertyPlan, EditContext]]
) -> list[dict[str, Any]]:
    """Write every planned property; raise ``SourceWritebackRefused`` when one is refused."""
    outcomes: list[dict[str, Any]] = []
    refused: list[dict[str, Any]] = []
    sent: list[_Sent] = []
    finished: list[tuple[PropertyPlan, PlannedSource, list[_Result], EditContext]] = []
    row_changes: dict[tuple[uuid.UUID, str], dict[str, Any]] = {}
    for plan, edit in plans:
        for planned in plan.sources:
            attempt = _attempt(edit, plan, planned)
            if planned.waiting:
                # Kept in Lodge and queued: written once Lodge may edit the source.
                outcomes.extend(_record_deferred(edit, plan, planned, status=STATUS_QUEUED))
                continue
            if planned.on_branch:
                # Branch edits never mutate external sources: record each planned
                # cell as a preview so reviewers see what merge will write.
                outcomes.extend(_record_deferred(edit, plan, planned, status=STATUS_NOT_WRITTEN))
                continue
            if planned.unwritable is not None:
                # Nothing stays in Lodge only: an edit that cannot reach its source is
                # refused.
                ledger_id: uuid.UUID | None = ledger.record(
                    attempt,
                    status=STATUS_REFUSED,
                    reason=planned.unwritable,
                    lodge_value=plan.lodge_value,
                )
                refused.append(
                    build_outcome(
                        plan,
                        planned,
                        STATUS_REFUSED,
                        reason=planned.unwritable,
                        ledger_id=ledger_id,
                    )
                )
                continue
            if not planned.calls:
                ledger.resolve_open(
                    session,
                    mapping_id=planned.mapping.id,
                    project_id=edit.project_id,
                    entity_id=plan.entity.id,
                    property_name=plan.property_name,
                    resolved_by=edit.actor_id,
                )
                outcomes.append(build_outcome(plan, planned, STATUS_UNCHANGED))
                continue
            results: list[_Result] = []
            for call in planned.calls:
                # A preceding field of this edit can also be a row identity check.
                # Keep that check, but compare it with the value just confirmed.
                key = (call.connector_id, call.target_key)
                if call.connector_type == "google_drive" and key in row_changes:
                    writes = [
                        replace(w, cell=replace(w.cell, row={**w.cell.row, **row_changes[key]}))
                        for w in call.writes
                    ]
                    call = addresser_for(call.connector_type).address(session, writes)
                result = _send(edit, call, planned.settings.conflict)
                status = result.status
                if status == STATUS_NOT_WRITTEN:
                    status = STATUS_REFUSED
                ledger_id = _record_calls(edit, plan, planned, call, result, status)
                outcome = build_outcome(
                    plan,
                    planned,
                    status,
                    reason=result.reason,
                    call=call,
                    current=result.current,
                    ledger_id=ledger_id,
                )
                if status in (STATUS_WRITTEN, STATUS_OVERWRITTEN):
                    if not result.already_applied:
                        sent.append(_Sent(edit, plan, planned, call, result.response))
                    if call.connector_type == "google_drive":
                        row_changes.setdefault(key, {}).update(
                            {write.cell.column: write.value for write in call.writes}
                        )
                    outcomes.append(outcome)
                elif status in (STATUS_CONFLICT_REFUSED, STATUS_REFUSED):
                    refused.append(outcome)
                else:
                    outcomes.append(outcome)
                results.append(_Result(status, result.reason, result.current, result.response))
            finished.append((plan, planned, results, edit))
    if refused:
        failed = _undo(session, sent)
        message = refusal_message(refused, failed)
        raise SourceWritebackRefused(message, refused + outcomes)
    for plan, planned, results, edit in finished:
        statuses = {result.status for result in results}
        written = bool(statuses) and statuses <= {STATUS_WRITTEN, STATUS_OVERWRITTEN}
        if STATUS_OVERWRITTEN in statuses:
            _overwritten_history(session, edit, plan, planned, _first_current(results))
        if written:
            ledger.resolve_open(
                session,
                mapping_id=planned.mapping.id,
                project_id=edit.project_id,
                entity_id=plan.entity.id,
                property_name=plan.property_name,
                resolved_by=edit.actor_id,
            )
        set_hold(
            plan.entity,
            plan.property_name,
            baseline=planned.source.read_value,
            value=plan.lodge_value,
            written=written,
            mapping_id=planned.mapping.id,
            value_type=plan.value_type,
        )
    for plan, _ in plans:
        session.add(plan.entity)
        for planned in plan.sources:
            if planned.unwritable is not None or planned.source.unsourced:
                set_hold(
                    plan.entity,
                    plan.property_name,
                    baseline=planned.source.read_value,
                    value=plan.lodge_value,
                    written=False,
                    mapping_id=planned.mapping.id,
                    value_type=plan.value_type,
                )
    return outcomes


__all__ = [
    "STATUS_UNCHANGED",
    "EditContext",
    "SourceWritebackRefused",
    "send_plans",
]
