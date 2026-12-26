"""Decide, before anything is sent, what one edit writes to which source cells.

Planning reads Lodge only: the entity's contributions, the mapping's settings,
the stored lineage, the synced rows and each connection's permissions. Every
property ends in one of three states: no source (Lodge's own property,
nothing to write), writer calls to send, or a reason it cannot be written.
Provider calls happen afterwards, only once every property has been planned,
so a property that cannot be written stops the edit before any source
changes.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, field, replace
from typing import Any, Mapping

from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.connectors.configs import ConnectorConfig
from backend.models.knowledge.entities import Entity
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.source_writeback.addressing import (
    CellWrite,
    Unaddressable,
    WriterCall,
    addresser_for,
)
from backend.modules.ontology.source_writeback.cells import (
    PropertySource,
    property_sources,
    same_value,
)
from backend.modules.ontology.source_writeback.holds import holds_of, snapshot
from backend.modules.ontology.source_writeback.readiness import (
    check_target,
    queues,
    source_tables,
)
from backend.modules.ontology.source_writeback.settings import (
    CONFLICT_REFUSE,
    WritebackSettings,
    value_key,
)
from backend.modules.ontology.source_writeback.targets import UNTRACED_REASON

BRANCH_REASON = (
    "This edit was made on a branch. Lodge writes it to the source when the branch merges "
    "into Main, under the same conflict policy as an edit on Main."
)


@dataclass
class PlannedSource:
    """One mapping's view of one edited property."""

    source: PropertySource
    lodge_value: Any
    calls: list[WriterCall] = field(default_factory=list)
    unwritable: str | None = None
    #: Cells that already hold the value: nothing to send for them.
    unchanged: int = 0
    #: Made on a branch: written when the branch merges, not now.
    on_branch: bool = False
    #: Writable once a setup step is done (an edit permission, a reconnect, a
    #: column to pick): kept in Lodge and queued until then. ``calls`` are the
    #: writes it will make, if Lodge knows the cells yet.
    waiting: bool = False

    @property
    def deferred(self) -> bool:
        """Kept in Lodge for now rather than refused: written at the merge or once set up."""
        return self.on_branch or self.waiting

    def wait(self, reason: str) -> None:
        self.waiting = True
        self.unwritable = reason

    @property
    def mapping(self) -> TabularOntologyMapping:
        return self.source.mapping

    @property
    def settings(self) -> WritebackSettings:
        return self.source.settings


@dataclass
class PropertyPlan:
    entity: Entity
    property_name: str
    lodge_value: Any
    #: The history value type when the property is time-varying, else ``None``.
    value_type: str | None
    sources: list[PlannedSource] = field(default_factory=list)


def _connector_types(session: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    found: dict[uuid.UUID, str] = {}
    for connector_id in ids:
        connector = session.get(ConnectorConfig, connector_id)
        if connector is not None:
            found[connector_id] = connector.connector_type
    return found


def _plan_source(session: Session, planned: PlannedSource) -> None:
    source = planned.source
    if source.unwritable == UNTRACED_REASON:
        # A person names the column in the review; the edit waits for it.
        planned.wait(UNTRACED_REASON)
        return
    if source.unwritable is not None:
        planned.unwritable = source.unwritable
        return
    if source.unsourced:
        return
    known, value = source.config.source_value(planned.lodge_value)
    if not known:
        planned.unwritable = (
            f"No source value is declared for {value_key(planned.lodge_value)!r} in "
            f"{source.property_name!r}'s value map, so Lodge does not know what to write."
        )
        return
    # Every write is armed against the value Lodge read: a refused write is
    # how a "Lodge edit wins" write learns the newer source value it keeps.
    refuse_changes = source.settings.conflict == CONFLICT_REFUSE
    by_row: dict[tuple[uuid.UUID, str], list[CellWrite]] = defaultdict(list)
    for cell in source.cells:
        if same_value(cell.read_value, value):
            planned.unchanged += 1
            continue
        by_row[(cell.table.id, cell.row_id)].append(CellWrite(cell=cell, value=value, check=True))
    connector_ids = {writes[0].cell.table.connector_config_id for writes in by_row.values()}
    types = _connector_types(session, {item for item in connector_ids if item is not None})
    for writes in by_row.values():
        table = writes[0].cell.table
        connector_type = types.get(table.connector_config_id) if table.connector_config_id else None
        if connector_type is None:
            planned.unwritable = f"The connection that syncs {table.display_name!r} is gone."
            planned.calls = []
            return
        try:
            addresser = addresser_for(connector_type)
            if refuse_changes and not addresser.conflict_checked:
                raise Unaddressable(
                    f"{connector_type} cannot confirm a record is unchanged before writing, and "
                    "this mapping refuses to overwrite source changes. Choose 'Lodge edit wins' "
                    "to write it anyway."
                )
            planned.calls.append(addresser.address(session, writes))
        except Unaddressable as exc:
            planned.unwritable = str(exc)
            planned.calls = []
            return


def _preflight(session: Session, project_id: uuid.UUID, planned: PlannedSource) -> None:
    """Refuse now what the connection would refuse: no edit permission, not in service."""
    pairs = {
        (write.cell.table.id, write.cell.column) for call in planned.calls for write in call.writes
    }
    if not pairs:
        return
    tables = source_tables(session, project_id, {table_id for table_id, _ in pairs})
    found = [
        check_target(tables.get(table_id), column, planned.settings.conflict)
        for table_id, column in sorted(pairs, key=str)
    ]
    blocking = [item for item in found if item is not None]
    if not blocking:
        return
    refused = next((item for item in blocking if not queues(item)), None)
    if refused is not None:
        planned.unwritable = refused.reason
        planned.calls = []
        return
    # Only a setup step stands between the edit and its source.
    planned.wait(blocking[0].reason)


def _expect(source: PropertySource, lodge_value: Any) -> None:
    """Arm every cell's write against ``lodge_value``'s source form instead of the snapshot."""
    known, expected = source.config.source_value(lodge_value)
    if known:
        source.cells = [
            replace(cell, row={**cell.row, cell.column: expected}) for cell in source.cells
        ]


def plan_edit(
    session: Session,
    entity: Entity,
    values: Mapping[str, Any],
    *,
    temporal: Mapping[str, str],
    branch_baseline: bool = False,
) -> list[PropertyPlan]:
    """What writing ``values`` (property -> Lodge value) to ``entity``'s sources takes.

    On a branch the plan is made in full, so an edit that could never be
    written is flagged or refused now, but a writable one is deferred: it is
    written when the branch merges. ``branch_baseline`` is that merge: each
    write expects the source value the branch edit was made against, so a
    source changed since then is a conflict under the mapping's policy, as it
    would be for an edit on Main.
    """
    resolved = property_sources(session, entity, list(values))
    holds = holds_of(entity.properties)
    on_branch = current_project_branch_id() is not None
    plans: list[PropertyPlan] = []
    for name, sources in resolved.items():
        plan = PropertyPlan(entity, name, values[name], temporal.get(name))
        for source in sources:
            planned = PlannedSource(source=source, lodge_value=values[name])
            hold = snapshot(holds, name, source.mapping.id)
            if branch_baseline and hold and not hold.get("written"):
                _expect(source, hold.get("baseline"))
            elif hold.get("written") and not same_value(hold.get("value"), values[name]):
                # The last successful edit may be newer than the source snapshot.
                # Compare against that write, including when moving back to the old stage.
                _expect(source, hold["value"])
            _plan_source(session, planned)
            _preflight(session, entity.project_id, planned)
            if on_branch and (planned.calls or planned.waiting):
                # Keep planned.calls so send_plans records the exact planned cell
                # targets as a branch dry-run preview without writing externally;
                # merge replays the edit on Main under the same conflict policy.
                planned.waiting = False
                planned.on_branch = True
                planned.unwritable = BRANCH_REASON
            plan.sources.append(planned)
        plans.append(plan)
    return plans


__all__ = ["BRANCH_REASON", "PlannedSource", "PropertyPlan", "plan_edit"]
