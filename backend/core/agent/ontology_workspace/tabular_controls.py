"""Tabular ontology ingest actions for the agent's ontology control.

The DataTable -> live-ontology path (profile -> mapping contract ->
materialize) existed only as admin API routes for the Ontology Studio
UI; the agent's control surface could define schema but never create
world state from tables - engagements over tabular sources stalled (or
worse, faked world state through sandbox proposal targets). These
handlers reuse the exact service layer the admin routes call, so
validation, versioning, approval bookkeeping, and projection behavior
are identical to the UI path.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import col, select

from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    visible_scoped_row_or_none,
)
from backend.core.ontology.branch_visibility import is_main_owned, is_owned_by
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_ontology_purge import (
    TabularOntologyMappingPurgeRun,
)
from backend.modules.asset_graph.assets.tabular_ontology import (
    TABULAR_ONTOLOGY_PARTITION_SPEC,
)
from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
from backend.modules.ontology.entity_types.crud import get_type_definition_by_name
from backend.modules.ontology.projection.async_runs import (
    enqueue_materialization_run,
    request_run_cancellation,
)
from backend.modules.ontology.tabular_mapping import (
    MappingValidationError,
    create_manual_tabular_mapping,
    ensure_fresh_profile,
)
from backend.modules.ontology.tabular_mapping.foreign_targets import (
    require_readable_foreign_targets,
)
from backend.modules.ontology.tabular_mapping.purge_runs import (
    enqueue_mapping_purge_run,
    request_mapping_purge_cancellation,
)
from backend.modules.ontology.tabular_mapping.refresh_pause import set_automatic_refresh_paused
from backend.modules.ontology.tabular_mapping.retirement import retire_tabular_mapping

from .shared import _uuid
from .tabular_run_payloads import _mapping_payload, _purge_run_payload, _run_payload

_PROFILE_COLUMN_LIMIT = 60


def _table_or_error(session, project: Project, raw_id: Any) -> DataTable:
    """Resolve an operator-supplied datatable id inside the active scope.

    A branch working copy is a *new row with a new id* -- the first mutation
    inside a branch snapshots the table via ``create_table_from_dataframe``
    rather than editing the original. So one table can be two rows, and an id
    discovered from one scope is not a key in the other.

    A raw ``session.get`` here therefore rejected ids that name a real table
    in this project, with a message claiming the opposite: search returned the
    asset, creating a mapping against it failed as "not in this project".
    ``visible_scoped_row_or_none`` follows the logical-id link that
    copy-on-write records, so either id resolves to the copy this scope owns.
    """
    table_id = _uuid(raw_id, "datatable_id")
    table = visible_scoped_row_or_none(session, DataTable, table_id)
    if table is not None and (
        table.project_id != project.id or table.tenant_id != project.tenant_id
    ):
        table = None
    if table is None:
        raise ValueError(_unresolved_table_message(session, project, table_id))
    return table


def _mapping_or_error(session, project: Project, raw_id: Any) -> TabularOntologyMapping:
    """Resolve an operator-supplied mapping id inside the active scope.

    Same shape as ``_table_or_error``: once a branch has forked a Main-owned
    mapping the operator still holds the Main id, and a raw ``session.get``
    would hand back the Main row the branch is forbidden to mutate.
    """
    mapping_id = _uuid(raw_id, "mapping_id")
    mapping = visible_scoped_row_or_none(session, TabularOntologyMapping, mapping_id)
    if mapping is not None and (
        mapping.project_id != project.id or mapping.tenant_id != project.tenant_id
    ):
        mapping = None
    if mapping is None:
        raise ValueError(_unresolved_mapping_message(session, project, mapping_id))
    return mapping


def _unresolved_mapping_message(session, project: Project, mapping_id: uuid.UUID) -> str:
    """Say why the id did not resolve rather than claiming it does not exist."""
    row = session.exec(
        select(TabularOntologyMapping)
        .where(col(TabularOntologyMapping.id) == mapping_id)
        .execution_options(include_all_project_branches=True)
    ).first()
    if row is None or row.project_id != project.id or row.tenant_id != project.tenant_id:
        return "mapping_id does not reference a mapping in this project"
    current = current_project_branch_id()
    if not is_main_owned(row) and not is_owned_by(row, current):
        return (
            f"mapping_id {mapping_id} is the copy owned by another project "
            "branch. Use the id visible from the branch you are working in; "
            f"here that mapping is {row.name!r}."
        )
    return (
        f"mapping_id {mapping_id} names {row.name!r}, which is not visible from "
        "the current branch. Check out the branch that owns it, or work from Main."
    )


def _unresolved_table_message(session, project: Project, table_id: uuid.UUID) -> str:
    """Say why the id did not resolve, naming the id that would.

    An id that belongs to another branch is a different problem from one that
    does not exist, and the operator can only act on the difference if the
    error draws it.
    """
    row = session.exec(
        select(DataTable)
        .where(col(DataTable.id) == table_id)
        .execution_options(include_all_project_branches=True)
    ).first()
    if row is None or row.project_id != project.id or row.tenant_id != project.tenant_id:
        return "datatable_id does not reference a table in this project"
    current = current_project_branch_id()
    if not is_main_owned(row) and not is_owned_by(row, current):
        return (
            f"datatable_id {table_id} is the copy owned by another project "
            "branch. Use the id visible from the branch you are working in; "
            f"here that table is {row.display_name!r}."
        )
    return (
        f"datatable_id {table_id} names {row.display_name!r}, which is not "
        "visible from the current branch. Check out the branch that owns it, "
        "or work from Main."
    )


def profile_table(session, *, project: Project, tool_input: dict[str, Any]) -> dict[str, Any]:
    """Profile a DataTable for mapping authorship (refreshes on schema drift)."""
    table = _table_or_error(session, project, tool_input.get("datatable_id"))
    profile = ensure_fresh_profile(session, datatable=table, tenant_id=project.tenant_id)
    session.flush()
    return {
        "datatable_id": str(table.id),
        "display_name": table.display_name,
        "profile_id": str(profile.id),
        "row_count": profile.row_count,
        "column_count": len(profile.column_profiles or []),
        "column_profiles": (profile.column_profiles or [])[:_PROFILE_COLUMN_LIMIT],
        "candidate_keys": profile.candidate_keys or [],
        "candidate_relationships": profile.candidate_relationships or [],
        "warnings": profile.warnings or [],
    }


def create_table_mapping(
    session,
    *,
    project: Project,
    actor_id: uuid.UUID | None,
    reader: AuthUser | uuid.UUID | None,
    tool_input: dict[str, Any],
) -> dict[str, Any]:
    """Author + activate a mapping contract (agent-authored config).

    ``reader`` is the agent's credential, so a foreign target is checked against
    its project list as well as the person's access; a bare id only when the
    agent has no credential.

    Mirrors the manual-mapping admin route: a short proposal row for the
    audit trail, then the shared approval path so entity/relationship
    type validation, versioning, and supersede behavior stay identical.
    Validation failures return the validator's message verbatim - it
    names the exact config key to fix.
    """
    table = _table_or_error(session, project, tool_input.get("datatable_id"))
    raw_config = tool_input.get("mapping_config")
    if not isinstance(raw_config, dict) or not raw_config:
        raise ValueError(
            "mapping_config (object) is required: entity_type, stratum "
            "(world|operational), identity_columns, aggregation, "
            "name_column/name_template, property_mappings, relationship_mappings"
        )
    # The approval path auto-creates a missing entity type (and even
    # un-deprecates one) because on the admin route a human clicking
    # Approve IS the consent. The agent gets no such shortcut: types
    # must pre-exist and be active.
    _require_active_entity_type(session, project, str(raw_config.get("entity_type") or ""))
    try:
        require_readable_foreign_targets(
            session, user_or_id=reader, project_id=project.id, mapping_config=raw_config
        )
        mapping = create_manual_tabular_mapping(
            session,
            datatable=table,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=actor_id,
            mapping_config=raw_config,
            title=f"{table.display_name} agent ontology mapping",
            proposed_by="agent",
        )
    except MappingValidationError as exc:
        raise ValueError(str(exc)) from exc
    session.flush()
    return _mapping_payload(mapping, table)


def _require_active_entity_type(session, project: Project, name: str) -> None:
    if not name.strip():
        raise ValueError("mapping_config.entity_type is required")
    row = get_type_definition_by_name(
        session, tenant_id=project.tenant_id, project_id=project.id, name=name.strip()
    )
    if row is None:
        raise ValueError(
            f"entity type {name!r} does not exist - create it with "
            "create_entity_type before mapping a table onto it"
        )
    if row.deprecated_at is not None:
        raise ValueError(
            f"entity type {name!r} is deprecated - undeprecate_entity_type before mapping onto it"
        )


def materialize_table_mapping(
    session, *, project: Project, actor_id: uuid.UUID | None, tool_input: dict[str, Any]
) -> dict[str, Any]:
    """Queue an active mapping's projection for worker execution."""
    mapping = _mapping_or_error(session, project, tool_input.get("mapping_id"))
    if mapping.status != "active":
        raise ValueError(f"mapping is {mapping.status}; only active mappings materialize")
    table = session.get(DataTable, mapping.datatable_id)
    if table is None:
        raise ValueError("the mapping's source table no longer exists")
    add_partition_key(session, TABULAR_ONTOLOGY_PARTITION_SPEC, str(mapping.id))
    run = enqueue_materialization_run(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=actor_id,
        include_inferred_relationships=(tool_input.get("include_inferred_relationships") is True),
        force_rebuild=tool_input.get("force_rebuild") is True,
        relationship_refresh=tool_input.get("relationship_refresh") is True,
    )
    session.flush()
    return _run_payload(run)


def dispatch_table_mapping_materialization(payload: dict[str, Any]) -> None:
    """Dispatch a committed queued run without importing workers at tool load."""
    if payload.get("status") not in {"queued", "running"}:
        return
    from backend.workers.tabular_materialization import enqueue_tabular_materialization_run

    # Callers commit first so an immediately available worker cannot race a
    # queued run row that is still invisible to other transactions.
    enqueue_tabular_materialization_run(payload["run_id"])


def cancel_table_materialization(
    session, *, project: Project, tool_input: dict[str, Any]
) -> dict[str, Any]:
    """Request cancellation of a queued or running table projection."""
    run = session.get(
        TabularOntologyMaterializationRun,
        _uuid(tool_input.get("run_id"), "run_id"),
    )
    if run is None or run.project_id != project.id or run.tenant_id != project.tenant_id:
        raise ValueError("run_id does not reference a materialization in this project")
    request_run_cancellation(session, run=run)
    return _run_payload(run)


def retire_table_mapping(
    session, *, project: Project, actor_id: uuid.UUID | None, tool_input: dict[str, Any]
) -> dict[str, Any]:
    """Retire an active mapping while preserving its current outputs."""
    mapping = _mapping_or_error(session, project, tool_input.get("mapping_id"))
    confirm = tool_input.get("confirm_retire")
    confirmed = (
        {str(item).strip() for item in confirm if str(item).strip()}
        if isinstance(confirm, list)
        else set()
    )
    if tool_input.get("purge_entities") is True:
        raise ValueError(
            "purge_entities is not available through synchronous agent control. "
            "It can hold a database transaction for minutes after a stopped agent "
            "turn. Retire the mapping without purge; destructive ontology purge "
            "requires a worker-backed cancellable job."
        )
    if mapping.name not in confirmed:
        raise ValueError(
            "retiring this mapping stops it from materializing. Ask the operator, "
            "then resend "
            f'with confirm_retire: ["{mapping.name}"]'
        )
    mapping = retire_tabular_mapping(
        session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        actor_id=actor_id,
        confirm_mapping_name=mapping.name,
    )
    return {
        "mapping_id": str(mapping.id),
        "name": mapping.name,
        "datatable_id": str(mapping.datatable_id),
        "purged": False,
        "status": mapping.status,
    }


def set_table_mapping_refresh_paused(
    session,
    *,
    project: Project,
    actor_id: uuid.UUID | None,
    tool_input: dict[str, Any],
    paused: bool,
) -> dict[str, Any]:
    """Pause or resume a mapping's automatic re-runs; a manual materialize still runs."""
    mapping = _mapping_or_error(session, project, tool_input.get("mapping_id"))
    mapping = set_automatic_refresh_paused(
        session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        actor_id=actor_id,
        paused=paused,
    )
    return _mapping_payload(mapping, None)


def start_table_mapping_purge(
    session,
    *,
    project: Project,
    actor_id: uuid.UUID | None,
    tool_input: dict[str, Any],
) -> dict[str, Any]:
    """Queue a safe preview or exact-name-confirmed destructive purge."""

    mapping = _mapping_or_error(session, project, tool_input.get("mapping_id"))
    dry_run = tool_input.get("action") == "preview_table_mapping_purge"
    run = enqueue_mapping_purge_run(
        session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        actor_id=actor_id,
        dry_run=dry_run,
        scope=str(tool_input.get("purge_scope") or "all"),
        confirm_mapping_name=(str(tool_input.get("confirm_purge") or "").strip() or None),
        preview_run_id=(_uuid(tool_input.get("run_id"), "run_id") if not dry_run else None),
    )
    session.flush()
    return _purge_run_payload(run)


def dispatch_table_mapping_purge(payload: dict[str, Any]) -> None:
    if payload.get("status") not in {"queued", "running"}:
        return
    from backend.workers.tabular_mapping_purge import enqueue_tabular_mapping_purge_run

    enqueue_tabular_mapping_purge_run(payload["run_id"])


def cancel_table_mapping_purge(
    session,
    *,
    project: Project,
    actor_id: uuid.UUID | None,
    tool_input: dict[str, Any],
) -> dict[str, Any]:
    run = session.get(
        TabularOntologyMappingPurgeRun,
        _uuid(tool_input.get("run_id"), "run_id"),
    )
    if run is None or run.project_id != project.id or run.tenant_id != project.tenant_id:
        raise ValueError("run_id does not reference a purge run in this project")
    request_mapping_purge_cancellation(
        session,
        run=run,
        actor_id=actor_id,
    )
    return _purge_run_payload(run)


def list_table_mappings(session, *, project: Project) -> dict[str, Any]:
    """Every mapping in the project with its latest materialization run."""
    mappings = session.exec(
        select(TabularOntologyMapping)
        .where(
            TabularOntologyMapping.project_id == project.id,
            TabularOntologyMapping.tenant_id == project.tenant_id,
        )
        .order_by(col(TabularOntologyMapping.created_at).desc())
    ).all()
    if not mappings:
        return {"mappings": [], "count": 0}
    tables = {
        table.id: table
        for table in session.exec(
            select(DataTable).where(
                col(DataTable.id).in_({m.datatable_id for m in mappings}),
                DataTable.project_id == project.id,
            )
        ).all()
    }
    # One query for every mapping's runs, newest-first with an id
    # tie-break; first row seen per mapping wins.
    latest_by_mapping: dict[uuid.UUID, TabularOntologyMaterializationRun] = {}
    for run in session.exec(
        select(TabularOntologyMaterializationRun)
        .where(col(TabularOntologyMaterializationRun.mapping_id).in_({m.id for m in mappings}))
        .order_by(
            col(TabularOntologyMaterializationRun.started_at).desc(),
            col(TabularOntologyMaterializationRun.id).desc(),
        )
    ).all():
        latest_by_mapping.setdefault(run.mapping_id, run)
    latest_purge_by_mapping: dict[uuid.UUID, TabularOntologyMappingPurgeRun] = {}
    for run in session.exec(
        select(TabularOntologyMappingPurgeRun)
        .where(col(TabularOntologyMappingPurgeRun.mapping_id).in_({m.id for m in mappings}))
        .order_by(
            col(TabularOntologyMappingPurgeRun.created_at).desc(),
            col(TabularOntologyMappingPurgeRun.id).desc(),
        )
    ).all():
        latest_purge_by_mapping.setdefault(run.mapping_id, run)
    payload = [
        {
            **_mapping_payload(mapping, tables.get(mapping.datatable_id)),
            "latest_run": (
                _run_payload(latest_by_mapping[mapping.id])
                if mapping.id in latest_by_mapping
                else None
            ),
            "latest_purge_run": (
                _purge_run_payload(latest_purge_by_mapping[mapping.id])
                if mapping.id in latest_purge_by_mapping
                else None
            ),
        }
        for mapping in mappings
    ]
    return {"mappings": payload, "count": len(payload)}
