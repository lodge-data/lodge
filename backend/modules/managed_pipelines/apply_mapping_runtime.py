"""Runtime for the "Map into ontology" pipeline step.

The step applies each upstream table's active ontology mapping to the rows that
arrived since the step last ran: new identities become entities, every row adds
dated time-series points, and the mapping's state, spatial and relationship
bindings apply. This is the only way rows of a live pipeline reach entities.

Observation relationships are applied after all tables' rows. Tabular
mapping relationships resolve during materialization, so their target mappings
must run before dependent mappings.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import pandas as pd
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

import backend.modules.managed_pipelines.graph.execution as _execution_graph
import backend.modules.managed_pipelines.runs.state as _run_state
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.tables.storage.tiered_read import read_rows
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.read_cursors import CONSUMER_OBSERVATION_MAPPING
from backend.models.tables.tabular_ontology import (
    MATERIALIZATION_RUN_STATUSES,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.branch_table_mapping import (
    find_active_mapping,
    mapping_for_application,
)
from backend.modules.managed_pipelines.identity_guard import guard_identity_table
from backend.modules.managed_pipelines.node_roles import DATATABLE_MATERIALIZATION_ROLE
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.managed_pipelines.table_cursors import NewRows, advance, new_rows
from backend.modules.ontology.observations.mapping_bindings import apply_relationship_rows
from backend.modules.ontology.observations.positional import active_mapping, apply_observation_rows

APPLY_MAPPING_MODE = "apply_mapping"
PROJECTION_TRIGGER_KIND = "pipeline_apply_mapping"
#: The step's phase while an ontology build of one of its mappings is in flight.
WAITING_PHASE = "waiting_for_materialization"
#: The unique index that allows one in-flight build per mapping.
ACTIVE_RUN_INDEX = "uq_tabular_ontology_runs_active_mapping"
#: A build in flight longer than this is treated as stalled, not waited on.
MAX_BUILD_WAIT = timedelta(hours=24)


@dataclass
class TableApplication:
    table: DataTable
    entity_type: str
    rows_applied: int = 0
    identities: int = 0
    state_observations: int = 0
    relationships_asserted: int = 0
    relationships_unresolved: int = 0
    failed_rows: int = 0
    full_read: bool = False

    def summary(self) -> dict[str, Any]:
        return {
            "datatable_id": str(self.table.id),
            "display_name": self.table.display_name,
            "entity_type": self.entity_type,
            "rows_applied": self.rows_applied,
            "full_read": self.full_read,
        }


@dataclass
class MappingPass:
    applied: list[TableApplication]
    unmapped: list[DataTable]

    def totals(self) -> dict[str, int]:
        return {
            "tables": len(self.applied) + len(self.unmapped),
            "rows_applied": sum(item.rows_applied for item in self.applied),
            "identities": sum(item.identities for item in self.applied),
            "state_observations": sum(item.state_observations for item in self.applied),
            "relationships_asserted": sum(item.relationships_asserted for item in self.applied),
            "relationships_unresolved": sum(item.relationships_unresolved for item in self.applied),
            "rows_failed": sum(item.failed_rows for item in self.applied),
        }


def is_apply_mapping_node(definition_node: _execution_graph.ExecutionNode) -> bool:
    return str(definition_node.config.get("mode") or "") == APPLY_MAPPING_MODE


def apply_tables(
    session: Session, *, project: Project, tables: list[DataTable], actor_id: Optional[uuid.UUID],
    require_resolved: bool = False, identity_guard: Any = None,
) -> MappingPass:
    """Apply table mappings and then their relationships.

    Each table's cursor advances in the caller's transaction, so a failed pass
    is read again and a committed one never is. Branches replay static mapping
    snapshots without reading or advancing Main's live cursor.
    """

    if identity_guard is not None and len(tables) != 1:
        raise ManagedPipelineValidationError(
            "Record identity guard requires exactly one input table"
        )
    applied: list[TableApplication] = []
    unmapped: list[DataTable] = []
    pending_edges: list[tuple[TableApplication, TabularOntologyMapping, pd.DataFrame]] = []
    branch_snapshot = current_project_branch_id() is not None
    for table in tables:
        mapping = active_mapping(session, table)
        if mapping is None:
            mapping = mapping_for_application(session, table, actor_id=actor_id)
        if mapping is None:
            if identity_guard is not None:
                raise ManagedPipelineValidationError(
                    "Record identity guard requires an active mapping"
                )
            unmapped.append(table)
            continue
        item = TableApplication(
            table=table, entity_type=str((mapping.mapping_config or {}).get("entity_type") or "")
        )
        if branch_snapshot:
            if (mapping.mapping_config or {}).get("observation_bindings"):
                raise ManagedPipelineValidationError(
                    "Incremental observation mappings can only run on Main"
                )
            pending = NewRows(
                rows=list(read_rows(session, table).rows) if table.live_transaction_id else [],
                head_transaction_id=table.live_transaction_id,
                full_read=True,
            )
        else:
            pending = new_rows(
                session,
                datatable=table,
                consumer_kind=CONSUMER_OBSERVATION_MAPPING,
                consumer_id=mapping.id,
            )
        item.full_read = pending.full_read
        if pending.rows:
            if identity_guard is not None:
                guard_identity_table(
                    session, project=project, mapping=mapping, table=table, config=identity_guard,
                    transaction_id=pending.head_transaction_id,
                )
            frame = pd.DataFrame(pending.rows)
            result = apply_observation_rows(
                session,
                project=project,
                datatable=table,
                mapping=mapping,
                frame=frame,
                materialization_source=str(table.source_path or f"datatable:{table.id}"),
                projection_trigger_kind=PROJECTION_TRIGGER_KIND,
                actor_id=actor_id,
                relationships=False,
                force_materialization=require_resolved or branch_snapshot,
            )
            item.rows_applied = result.observation_count
            item.identities = result.identity_count
            item.state_observations = result.state_observation_count
            item.relationships_unresolved = result.relationships_unresolved
            item.failed_rows = result.failed_rows
            pending_edges.append((item, mapping, frame))
        if not branch_snapshot:
            advance(
                session,
                datatable=table,
                consumer_kind=CONSUMER_OBSERVATION_MAPPING,
                consumer_id=mapping.id,
                transaction_id=pending.head_transaction_id,
            )
        applied.append(item)
    for item, mapping, frame in pending_edges:
        asserted, unresolved = apply_relationship_rows(
            session, project=project, datatable=item.table, mapping=mapping, frame=frame
        )
        item.relationships_asserted += asserted
        item.relationships_unresolved += unresolved
    return MappingPass(applied=applied, unmapped=unmapped)


def dispatch_apply_mapping_node(
    session: Session,
    *,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    actor_id: Optional[uuid.UUID],
    now: datetime,
) -> None:
    require_resolved = definition_node.config.get("require_resolved_relationships", False)
    if not isinstance(require_resolved, bool):
        raise ManagedPipelineValidationError("require_resolved_relationships must be a boolean")
    _run_state.mark_node_running(run_node, now)
    tables = _input_tables(session, project, definition_node, run_nodes)
    wanted = {str(value) for value in definition_node.config.get("datatable_ids") or []}
    if require_resolved and (not tables or wanted - {str(table.id) for table in tables}):
        raise ManagedPipelineValidationError("Required input tables are missing from this step")
    # One ontology build per mapping at a time. A build already queued or
    # running (a refresh after a referenced table changed, say) rebuilds from
    # every row, so the step waits for it and then applies only what is still
    # new, instead of colliding with it.
    blocking = _active_materialization_run(session, tables)
    if blocking is not None:
        _wait_for(session, run_node, blocking, now)
        return
    attempt = session.begin_nested()
    try:
        options: dict[str, Any] = {"require_resolved": require_resolved}
        if "identity_guard" in definition_node.config:
            if definition_node.config["identity_guard"] is None:
                raise ManagedPipelineValidationError("Invalid record identity guard configuration")
            options["identity_guard"] = definition_node.config["identity_guard"]
        result = apply_tables(session, project=project, tables=tables, actor_id=actor_id, **options)
    except IntegrityError as exc:
        # A build queued between the check above and this apply.
        if ACTIVE_RUN_INDEX not in str(exc.orig):
            raise
        if session.get_nested_transaction() is attempt:
            attempt.rollback()
        blocking = _active_materialization_run(session, tables)
        if blocking is None:
            raise
        _wait_for(session, run_node, blocking, now)
        return
    totals = result.totals()
    unresolved, failed_rows = totals["relationships_unresolved"], totals["rows_failed"]
    if require_resolved and (unresolved or failed_rows or result.unmapped):
        if session.get_nested_transaction() is attempt:
            attempt.rollback()
        raise ManagedPipelineValidationError(
            f"Ontology mapping has {failed_rows} failed row(s) and "
            f"{unresolved} unresolved relationship target(s), and "
            f"{len(result.unmapped)} unmapped table(s); the step was rolled back"
        )
    if session.get_nested_transaction() is attempt:
        attempt.commit()
    counts: dict[str, Any] = {
        "phase": "complete",
        **result.totals(),
        "tables_applied": [item.summary() for item in result.applied],
    }
    if result.unmapped:
        counts["warnings"] = [
            {
                "kind": "TableHasNoMapping",
                "message": (
                    "These tables have no active ontology mapping, so their rows were not "
                    "applied: " + ", ".join(sorted(table.display_name for table in result.unmapped))
                ),
            }
        ]
    _run_state.mark_node_succeeded(
        run_node,
        now=datetime.now(timezone.utc),
        counts=counts,
        output_assets=[
            {
                "asset_kind": AssetKind.DATATABLE.value,
                "asset_id": str(table.id),
                "role": DATATABLE_MATERIALIZATION_ROLE,
                "display_name": table.display_name,
                "row_count": int(table.row_count or 0),
            }
            for table in tables
        ],
    )
    session.add(run_node)
    session.flush()


def _wait_for(
    session: Session,
    run_node: ManagedPipelineRunNode,
    blocking: TabularOntologyMaterializationRun,
    now: datetime,
) -> None:
    stalled = _stalled_message(blocking, now)
    if stalled is not None:
        raise ManagedPipelineValidationError(stalled)
    run_node.counts = {
        "phase": WAITING_PHASE,
        "phase_label": "Waiting for an ontology build of this table",
        "materialization_run_id": str(blocking.id),
    }
    session.add(run_node)
    session.flush()


def _stalled_message(blocking: TabularOntologyMaterializationRun, now: datetime) -> str | None:
    started = blocking.created_at
    if started is None:
        return None
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    if now - started <= MAX_BUILD_WAIT:
        return None
    return (
        f"ontology build {blocking.id} of this table has been in flight since "
        f"{started.isoformat()}. It looks stalled, so the step stopped waiting for it."
    )


def is_waiting_for_materialization(run_node: ManagedPipelineRunNode) -> bool:
    return (run_node.counts or {}).get("phase") == WAITING_PHASE


def resume_when_materialization_done(
    session: Session, run_node: ManagedPipelineRunNode, now: datetime
) -> bool:
    """Hand a waiting step back to the dispatcher once the build it waits for ends.

    Returns True when the step left the waiting state: released to run, or
    failed because the build it waits on looks stalled. Waiting spends no retry
    attempt: the step never ran, so the attempt it was dispatched with is returned.
    """
    raw = (run_node.counts or {}).get("materialization_run_id")
    blocking = session.get(TabularOntologyMaterializationRun, uuid.UUID(str(raw))) if raw else None
    if blocking is not None and blocking.status in MATERIALIZATION_RUN_STATUSES.active:
        stalled = _stalled_message(blocking, now)
        if stalled is None:
            return False
        _run_state.mark_node_failed(run_node, now=now, message=stalled)
        session.add(run_node)
        return True
    run_node.status = "pending"
    run_node.started_at = None
    run_node.counts = {}
    _run_state.refund_attempt(run_node)
    session.add(run_node)
    return True


def _active_materialization_run(
    session: Session, tables: list[DataTable]
) -> TabularOntologyMaterializationRun | None:
    """An ontology build in flight for the active mapping of any of ``tables``."""
    mappings = (
        active_mapping(session, table) or find_active_mapping(session, table) for table in tables
    )
    mapping_ids = [mapping.id for mapping in mappings if mapping is not None]
    if not mapping_ids:
        return None
    return session.exec(
        select(TabularOntologyMaterializationRun)
        .where(col(TabularOntologyMaterializationRun.mapping_id).in_(mapping_ids))
        .where(
            col(TabularOntologyMaterializationRun.status).in_(MATERIALIZATION_RUN_STATUSES.active)
        )
        .limit(1)
    ).first()


def _input_tables(
    session: Session,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
) -> list[DataTable]:
    wanted = {str(value) for value in definition_node.config.get("datatable_ids") or []}
    upstream_keys = [str(dep.get("node_key")) for dep in definition_node.dependencies or []]
    if not upstream_keys:
        raise ManagedPipelineValidationError("Map into ontology needs an upstream step")
    ids: list[uuid.UUID] = []
    for key in upstream_keys:
        upstream = run_nodes.get(key)
        for asset in (upstream.output_assets if upstream is not None else None) or []:
            if (
                isinstance(asset, dict)
                and asset.get("asset_kind") == AssetKind.DATATABLE.value
                and asset.get("asset_id")
                and (not wanted or str(asset["asset_id"]) in wanted)
            ):
                table_id = uuid.UUID(str(asset["asset_id"]))
                if table_id not in ids:
                    ids.append(table_id)
    if not ids:
        return []
    rows = session.exec(
        select(DataTable)
        .where(col(DataTable.id).in_(ids))
        .where(col(DataTable.project_id) == project.id)
        .where(col(DataTable.archived_at).is_(None))
    ).all()
    by_id = {row.id: row for row in rows}
    return [by_id[table_id] for table_id in ids if table_id in by_id]


__all__ = [
    "APPLY_MAPPING_MODE",
    "MappingPass",
    "TableApplication",
    "apply_tables",
    "dispatch_apply_mapping_node",
    "is_apply_mapping_node",
    "is_waiting_for_materialization",
    "resume_when_materialization_done",
]
