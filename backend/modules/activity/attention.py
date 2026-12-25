"""Background work in a project whose latest run needs someone to look at it.

Each source (a connection, a pipeline, a mapping, an entity type's resolution,
a Data Map source) is judged by its most recent run only, so a failure clears itself
the moment a later run of the same source succeeds. Nothing is dismissed or
stored here; this reads the same ledgers, scopes and audience gates as the
run history beside it.

The tasks button polls this. A source with its own table (a connection, a
pipeline, a mapping, a resolution contract) gets one index probe for its newest
run instead of a ranking of the project's whole run history, and visibility
gates run on those newest runs only.

One-shot work (uploads, copies, downloads) is left out: a failed upload is
never run again, so judged by its latest run it would stay red forever. Those
failures are shown in the Copies and downloads list.

Each entry has a state. ``active`` counts toward the tasks badge. ``older``
means the source has not run since ``run_attention_stale_after_days``: still
listed, not counted. ``dismissed`` means someone acknowledged this failure in
this checkout (``run_attention_dismissals``); a newer failure of the same
source is active again.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

import sqlalchemy as sa
from sqlalchemy import cast
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Session, col

from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import ProjectAuthz
from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.core.connectors.sources.skipped_items import SKIPPED_ITEMS_KEY
from backend.core.ontology.branch_scope import (
    branch_scope_clause,
    current_project_branch_id,
    exact_branch_scope_clause,
)
from backend.core.utils.datetime import to_aware_utc
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import CONNECTOR_SYNC_JOB_TYPE, IngestionJob
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.models.knowledge.identity_resolution_resolution import EntityResolutionContract
from backend.models.knowledge.ontology_extraction_batches import OntologyExtractionBatch
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.pipelines.definitions import ManagedPipelineDefinition, ManagedPipelineNode
from backend.models.pipelines.pipeline_runs import PipelineRun
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.run_attention_dismissals import RunAttentionDismissal
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.activity.attention_reasons import plain_reason
from backend.modules.activity.connection_health import visible_connections
from backend.modules.activity.login_change import (
    ITEM_REFUSAL_KINDS,
    LoginChange,
    login_changes,
    lost_to_change,
)
from backend.modules.activity.run_status import finished_with_failures, latest_run_failed
from backend.modules.activity.service import visible_asset_reference
from backend.modules.ontology.asset_contracts.not_set_up import is_not_set_up

#: Connection states that hold every sync until someone fixes the connection.
BROKEN_CONNECTION_STATUSES = frozenset({"error", "disconnected"})
#: Connection errors that only a new sign-in or key clears. Losing access to
#: one item is not one of them: reconnecting would not bring it back.
RECONNECT_ERROR_KINDS = frozenset(
    {
        ConnectorErrorKind.AUTH_REVOKED.value,
        ConnectorErrorKind.CREDENTIALS_CORRUPTED.value,
    }
)
#: Where each run-history kind is judged here. ``None`` marks one-shot work.
RUN_KIND_SOURCES: dict[str, str | None] = {
    "sync": "connection",
    "pipeline": "pipeline",
    "extraction": "extraction",
    "resolution": "resolution",
    "projection": "projection",
    "legacy_pipeline": "legacy_pipeline",
    "ingestion": None,
}


AttentionState = Literal["active", "older", "dismissed"]


@dataclass(frozen=True)
class AttentionItem:
    kind: str
    label: str | None
    status: str
    #: What happened and what to do, in plain words (see ``attention_reasons``).
    reason: str | None
    occurred_at: datetime | None
    source_id: uuid.UUID | None = None
    run_id: uuid.UUID | None = None
    failed_items: int = 0
    error_kind: str | None = None
    needs_reconnect: bool = False
    finished_with_failures: bool = False
    #: The stored error ``reason`` was worded from, when they differ.
    detail: str | None = None
    #: For a pipeline: the connection whose sync step stopped its newest run.
    blocked_by_source_id: uuid.UUID | None = None
    #: For a connection whose login was switched to another provider account:
    #: the account it read as before, which can open the items it lost.
    sign_in_as: str | None = None
    # Names the source across runs, for dismissing it. Defaults to the kind and
    # the source id; sources without an id set their own.
    key: str | None = None
    state: AttentionState = "active"

    @property
    def source_key(self) -> str:
        if self.key:
            return self.key
        return f"{self.kind}:{self.source_id}" if self.source_id else self.kind


def _run_item(
    kind: str,
    row: Any,
    *,
    label: str | None,
    reason: str | None,
    source_id: uuid.UUID | None = None,
    failed: int = 0,
    key: str | None = None,
) -> AttentionItem | None:
    """The attention entry for a source's newest run, or None when it went fine."""
    if not latest_run_failed(row.status, failed):
        return None
    return AttentionItem(
        key=key,
        kind=kind,
        label=label,
        status=row.status,
        reason=reason,
        occurred_at=row.created_at,
        source_id=source_id,
        run_id=row.run_id,
        failed_items=failed,
        finished_with_failures=finished_with_failures(row.status, failed),
    )


def _scoped(model: Any, project: Project) -> tuple[sa.ColumnElement[bool], ...]:
    return (
        col(model.project_id) == project.id,
        col(model.tenant_id) == project.tenant_id,
        exact_branch_scope_clause(model),
    )


def _run_columns(model: Any, columns: Iterable[Any]) -> list[Any]:
    return [col(model.id).label("run_id"), col(model.created_at), *columns]


def _newest(model: Any) -> tuple[Any, Any]:
    return (col(model.created_at).desc(), col(model.id).desc())


def _latest_per_parent(
    session: Session,
    parent_columns: Iterable[Any],
    parent_where: Iterable[Any],
    run_model: Any,
    run_columns: Iterable[Any],
    run_where: Iterable[Any],
) -> list[Any]:
    """Each parent row joined to its newest matching run (correlated in ``run_where``)."""
    latest = (
        sa.select(*_run_columns(run_model, run_columns))
        .where(*run_where)
        .order_by(*_newest(run_model))
        .limit(1)
        .lateral("latest")
    )
    statement = sa.select(*parent_columns, latest).join(latest, sa.true()).where(*parent_where)
    return list(session.execute(statement).all())


def _latest_per_key(
    run_model: Any, keys: list[Any], run_columns: Iterable[Any], run_where: Iterable[Any]
) -> Any:
    """The newest run for each key, as a subquery to gate on afterwards."""
    return (
        sa.select(*_run_columns(run_model, run_columns))
        .where(*run_where)
        .order_by(*keys, *_newest(run_model))
        .distinct(*keys)
        .subquery()
    )


def _connections(session: Session, project: Project, user: AuthUser) -> list[AttentionItem]:
    connections = visible_connections(session, project, user)
    if not connections:
        return []
    job = IngestionJob
    ranked = _latest_per_key(
        job,
        [col(job.connector_id)],
        [col(job.connector_id), col(job.status), col(job.failed_files), col(job.error_message)],
        [
            *_scoped(job, project),
            col(job.job_type) == CONNECTOR_SYNC_JOB_TYPE,
            col(job.connector_id).in_([row.id for row in connections]),
        ],
    )
    latest = {row.connector_id: row for row in session.execute(sa.select(ranked))}
    skipped_by_connection = _skipped_items(session, [row.id for row in connections])
    changes = login_changes(session, connections)
    items: list[AttentionItem] = []
    for connector in connections:
        sync = latest.get(connector.id)
        failed_sync = sync if sync and latest_run_failed(sync.status, sync.failed_files) else None
        broken = connector.status in BROKEN_CONNECTION_STATUSES
        change = changes.get(connector.id)
        if not (broken or connector.consecutive_failures > 0 or failed_sync):
            skipped = skipped_by_connection.get(connector.id)
            if skipped and sync is not None:
                items.append(_skipped_item(connector, sync, skipped, change))
            continue
        failed = sync.failed_files if sync else 0
        stored_reason = failed_sync.error_message if failed_sync else None
        # A login switched to another account explains items it can no longer open.
        explained = change if connector.last_error_kind in ITEM_REFUSAL_KINDS else None
        items.append(
            AttentionItem(
                kind="connection",
                label=_connection_label(connector),
                status=failed_sync.status if failed_sync and not broken else connector.status,
                reason=explained.connection_sentence() if explained else stored_reason,
                detail=stored_reason if explained else None,
                sign_in_as=explained.before if explained else None,
                occurred_at=connector.last_error_at
                or (sync.created_at if sync else connector.last_sync_at),
                source_id=connector.id,
                run_id=sync.run_id if sync else None,
                failed_items=failed,
                error_kind=connector.last_error_kind,
                needs_reconnect=connector.status == "disconnected"
                or connector.last_error_kind in RECONNECT_ERROR_KINDS,
                finished_with_failures=failed_sync is not None
                and finished_with_failures(failed_sync.status, failed),
            )
        )
    return items


def _connection_label(connector: Any) -> str:
    return connector.display_name or connector.connector_type.replace("_", " ")


def _skipped_items(
    session: Session, connector_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[dict[str, str]]]:
    """The configured items each connection's last finished sync skipped.

    Reads only that key of the summary, not the whole summary.
    """
    summary = cast(col(ConnectorConfig.last_sync_summary), JSONB)
    rows = session.execute(
        sa.select(col(ConnectorConfig.id), summary[SKIPPED_ITEMS_KEY]).where(
            col(ConnectorConfig.id).in_(connector_ids),
            summary.has_key(SKIPPED_ITEMS_KEY),  # noqa: W601
        )
    )
    return {
        connector_id: [item for item in items if isinstance(item, dict)]
        for connector_id, items in rows
        if isinstance(items, list) and items
    }


#: Items named in a Run health reason; the connection page lists every one.
_SKIPPED_NAMED = 10


def _skipped_reason(skipped: list[dict[str, str]]) -> str:
    """The skipped items by name, then what to do about each kind."""
    names = ", ".join(
        f"{item.get('kind')} {item.get('label') or item.get('item')}"
        for item in skipped[:_SKIPPED_NAMED]
    )
    if len(skipped) > _SKIPPED_NAMED:
        names += f", and {len(skipped) - _SKIPPED_NAMED} more listed on the connection page"
    reasons = dict.fromkeys(str(item.get("reason")) for item in skipped if item.get("reason"))
    return f"The last sync skipped {names}. " + " ".join(reasons)


def _skipped_item(
    connector: Any, sync: Any, skipped: list[dict[str, str]], change: LoginChange | None
) -> AttentionItem:
    """A connection whose last sync worked but could not read some of its items.

    Items lost to a switch of account are counted in one sentence that names
    the account to sign in as. Any others are listed as before.
    """
    lost = lost_to_change(skipped, change)
    reason = _skipped_reason(skipped)
    if change is not None and lost:
        others = [item for item in skipped if item not in lost]
        reason = change.items_sentence(len(lost), str(lost[0].get("kind") or "item"))
        if others:
            reason += " " + _skipped_reason(others)
    return AttentionItem(
        kind="connection",
        label=_connection_label(connector),
        status=sync.status,
        reason=reason,
        sign_in_as=change.before if change is not None and lost else None,
        occurred_at=sync.created_at,
        source_id=connector.id,
        run_id=sync.run_id,
        failed_items=len(skipped),
        error_kind=None,
        finished_with_failures=True,
    )


def _pipelines(session: Session, project: Project) -> list[AttentionItem]:
    run = ManagedPipelineRun
    definition = ManagedPipelineDefinition
    rows = _latest_per_parent(
        session,
        [col(definition.id).label("definition_id"), col(definition.name)],
        [
            col(definition.project_id) == project.id,
            col(definition.tenant_id) == project.tenant_id,
            col(definition.archived_at).is_(None),
            branch_scope_clause(definition),
            visible_asset_reference(sa.literal("workflow_automation"), col(definition.id)),
        ],
        run,
        [col(run.status), col(run.terminal_error_summary)],
        [*_scoped(run, project), col(run.definition_id) == col(definition.id)],
    )
    items = (
        _run_item(
            "pipeline",
            row,
            label=row.name,
            reason=row.terminal_error_summary,
            source_id=row.definition_id,
        )
        for row in rows
    )
    failed = [item for item in items if item]
    blocked_by = _failed_connection_steps(session, [item.run_id for item in failed if item.run_id])
    return [
        replace(item, blocked_by_source_id=blocked_by.get(item.run_id) if item.run_id else None)
        for item in failed
    ]


def _failed_connection_steps(
    session: Session, run_ids: list[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """The connection each run's failed or blocked sync step reads, by run."""
    if not run_ids:
        return {}
    run_node = ManagedPipelineRunNode
    node = ManagedPipelineNode
    config = cast(col(node.config), JSONB)
    connector_id = config["connector_id"].astext
    rows = session.execute(
        sa.select(col(run_node.run_id), connector_id)
        .join(node, col(node.id) == col(run_node.node_id))
        .where(
            col(run_node.run_id).in_(run_ids),
            col(run_node.status).in_(("failed", "blocked")),
            config.has_key("connector_id"),
        )
        .order_by(col(run_node.run_id), col(run_node.created_at))
    ).all()
    blocked_by: dict[uuid.UUID, uuid.UUID] = {}
    for run_id, value in rows:
        try:
            blocked_by.setdefault(run_id, uuid.UUID(value))
        except (TypeError, ValueError):
            continue
    return blocked_by


def _mappings(session: Session, project: Project) -> list[AttentionItem]:
    run = TabularOntologyMaterializationRun
    mapping = TabularOntologyMapping
    rows = _latest_per_parent(
        session,
        [col(mapping.id).label("mapping_id"), col(mapping.name)],
        [
            col(mapping.project_id) == project.id,
            col(mapping.tenant_id) == project.tenant_id,
            col(mapping.status) == "active",
            branch_scope_clause(mapping),
            visible_asset_reference(sa.literal("datatable"), col(mapping.datatable_id)),
        ],
        run,
        [col(run.status), col(run.error), col(run.failed_row_count)],
        [*_scoped(run, project), col(run.mapping_id) == col(mapping.id)],
    )
    items = (
        _run_item(
            "mapping",
            row,
            label=row.name,
            reason=row.error,
            source_id=row.mapping_id,
            failed=row.failed_row_count,
        )
        for row in rows
    )
    return [item for item in items if item]


def _resolution(session: Session, project: Project) -> list[AttentionItem]:
    """One entry per entity type, judged by its newest run across contract versions.

    Every edit or source sync of a contract mints a new version row, so the
    newest run per contract row would report each superseded version's last
    failure as a separate source. Those versions are one entity type's
    resolution, and its newest run is the only one that says how it stands.
    """
    run = EntityResolutionRun
    contract = EntityResolutionContract
    rows = _latest_per_parent(
        session,
        [col(contract.id).label("contract_id")],
        [
            # A tenant-wide contract (no project) still runs per project.
            sa.or_(col(contract.project_id) == project.id, col(contract.project_id).is_(None)),
            col(contract.tenant_id) == project.tenant_id,
            branch_scope_clause(contract),
        ],
        run,
        [col(run.status), col(run.error_text), col(run.entity_type_name)],
        [
            *_scoped(run, project),
            col(run.contract_id) == col(contract.id),
            sa.func.jsonb_extract_path_text(
                run.metadata_json, "resolution_cycle", "cycle_run_id"
            ).is_(None),
        ],
    )
    # A few version rows per type, each one index probe: cheaper than ranking
    # the project's whole run history, so the reduction stays here.
    newest_per_type: dict[str, Any] = {}
    for row in sorted(rows, key=lambda row: (row.created_at, row.run_id)):
        newest_per_type[row.entity_type_name] = row
    items = (
        _run_item(
            "resolution",
            row,
            label=row.entity_type_name,
            reason=row.error_text,
            source_id=row.contract_id,
        )
        for row in newest_per_type.values()
    )
    return [item for item in items if item]


def _extraction(session: Session, project: Project) -> list[AttentionItem]:
    batch = OntologyExtractionBatch
    row = session.execute(
        sa.select(
            *_run_columns(batch, [col(batch.status), col(batch.failed), col(batch.last_error)])
        )
        .where(*_scoped(batch, project))
        .order_by(*_newest(batch))
        .limit(1)
    ).first()
    item = row and _run_item(
        "extraction", row, label=None, reason=row.last_error, failed=row.failed
    )
    return [item] if item else []


def _projection(session: Session, project: Project) -> list[AttentionItem]:
    run = OntologyProjectionRun
    # Every run of a source competes for newest, so a later run through the
    # source's mapping supersedes an older failure. When that newest run is
    # the mapping's own Data Map step it is reported with the mapping, not here.
    ranked = _latest_per_key(
        run,
        [col(run.source_asset_kind), col(run.source_asset_id)],
        [
            col(run.source_asset_kind),
            col(run.source_asset_id),
            col(run.source_materialization_id),
            col(run.status),
            col(run.failure_summary),
            col(run.metadata_json)["contract_blockers"].label("contract_blockers"),
        ],
        _scoped(run, project),
    )
    rows = [
        row
        for row in session.execute(
            sa.select(ranked).where(
                ranked.c.source_materialization_id.is_(None),
                visible_asset_reference(ranked.c.source_asset_kind, ranked.c.source_asset_id),
            )
        )
        if latest_run_failed(row.status, 0)
        # Blocked only because nobody set the source up for the Data Map. The
        # sensors no longer record these, so ones written before that change
        # must not stay on the badge either.
        and not is_not_set_up(row.source_asset_kind, row.contract_blockers)
    ]
    names = _table_names(
        session, [row.source_asset_id for row in rows if row.source_asset_kind == "datatable"]
    )
    items = (
        _run_item(
            "projection",
            row,
            label=names.get(row.source_asset_id),
            reason=row.failure_summary,
            source_id=row.source_asset_id,
        )
        for row in rows
    )
    return [item for item in items if item]


def _table_names(session: Session, table_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not table_ids:
        return {}
    statement = sa.select(col(DataTable.id), col(DataTable.display_name)).where(
        col(DataTable.id).in_(table_ids)
    )
    return {row.id: row.display_name for row in session.execute(statement)}


def _legacy_pipelines(session: Session, project: Project) -> list[AttentionItem]:
    run = PipelineRun
    ranked = _latest_per_key(
        run,
        [col(run.pipeline_type)],
        [col(run.pipeline_type), col(run.status), col(run.failed_items)],
        [
            col(run.project_id) == project.id,
            col(run.tenant_id) == project.tenant_id,
            col(run.job_id).is_(None),
        ],
    )
    items = (
        _run_item(
            "legacy_pipeline",
            row,
            label=row.pipeline_type.replace("_", " ").capitalize(),
            reason=None,
            failed=row.failed_items,
            key=f"legacy_pipeline:{row.pipeline_type}",
        )
        for row in session.execute(sa.select(ranked))
    )
    return [item for item in items if item]


def project_attention(
    session: Session,
    project: Project,
    user: AuthUser,
    authz: ProjectAuthz,
    *,
    can_view_managed_pipelines: bool,
    can_view_mappings: bool,
    stale_after: timedelta,
    now: datetime | None = None,
) -> list[AttentionItem]:
    """Every source whose latest run failed, newest first, for this viewer.

    The gates match the run history's: each ledger is read only under the
    capability that lets this viewer see it there. Each entry carries its
    state (see the module docstring).
    """
    items: list[AttentionItem] = []
    if authz.can("connector.read"):
        items += _connections(session, project, user)
    if authz.can("pipeline.read") and can_view_managed_pipelines:
        items += _pipelines(session, project)
    if authz.can("ontology.build.read"):
        if can_view_mappings:
            items += _mappings(session, project)
        items += _extraction(session, project)
        items += _projection(session, project)
    if authz.can("ontology.data.read") and authz.can("ontology.identity_resolution.read"):
        items += _resolution(session, project)
    if authz.can("pipeline.read") and current_project_branch_id() is None:
        items += _legacy_pipelines(session, project)
    items = _point_pipelines_at_connections([_in_plain_words(item) for item in items])
    dismissals = checkout_dismissals(session, project)
    cutoff = (now or datetime.now(timezone.utc)) - stale_after
    items = [replace(item, state=_state(item, dismissals, cutoff)) for item in items]
    items.sort(key=_newest_first)
    return items


def _in_plain_words(item: AttentionItem) -> AttentionItem:
    if item.sign_in_as is not None:
        # Already worded here, with the stored error kept as its detail.
        return item
    plain = plain_reason(item.reason, kind=item.kind, label=item.label)
    if plain is None:
        return item
    return replace(item, reason=plain.text, detail=plain.detail)


def _point_pipelines_at_connections(items: list[AttentionItem]) -> list[AttentionItem]:
    """A pipeline stopped by a failing connection names it instead of repeating it.

    The pipeline's run copies its connection step's error, so both entries
    would read the same. The connection entry is where the fix is, so the
    pipeline's entry points there and keeps its own error as detail. It points
    only at a connection entry the reader can see in the same list.
    """
    connection_labels = {
        item.source_id: item.label
        for item in items
        if item.kind == "connection" and item.source_id and item.label
    }
    pointed: list[AttentionItem] = []
    for item in items:
        connection = (
            connection_labels.get(item.blocked_by_source_id)
            if item.kind == "pipeline" and item.blocked_by_source_id
            else None
        )
        if connection is None:
            pointed.append(item)
            continue
        pointed.append(
            replace(
                item,
                reason=(
                    f"Stopped at its {connection} connection step, which failed. The "
                    f"{connection} connection entry says what to fix."
                ),
                detail=item.detail or item.reason,
            )
        )
    return pointed


def checkout_scope(project: Project) -> tuple[sa.ColumnElement[bool], ...]:
    """The dismissal rows of this project's current checkout (Main is NULL)."""
    row = RunAttentionDismissal
    return (
        col(row.project_id) == project.id,
        col(row.tenant_id) == project.tenant_id,
        col(row.checkout_branch_id).is_not_distinct_from(current_project_branch_id()),
    )


def checkout_dismissals(session: Session, project: Project) -> dict[str, RunAttentionDismissal]:
    """This checkout's acknowledgements, by source key."""
    statement = sa.select(RunAttentionDismissal).where(*checkout_scope(project))
    return {dismissal.source_key: dismissal for dismissal in session.scalars(statement)}


def is_dismissed(item: AttentionItem, dismissal: RunAttentionDismissal | None) -> bool:
    """Whether this failure is the one acknowledged, or an older one."""
    if dismissal is None:
        return False
    if item.occurred_at is None and item.run_id is None:
        # A source broken with no run or time to point at, like a disconnected
        # connection, stays dismissed until it reports a failure that has one.
        return dismissal.dismissed_through is None and dismissal.dismissed_run_id is None
    if item.occurred_at is not None and dismissal.dismissed_through is not None:
        return to_aware_utc(item.occurred_at) <= to_aware_utc(dismissal.dismissed_through)
    return item.run_id is not None and item.run_id == dismissal.dismissed_run_id


def _state(
    item: AttentionItem, dismissals: dict[str, RunAttentionDismissal], cutoff: datetime
) -> AttentionState:
    if is_dismissed(item, dismissals.get(item.source_key)):
        return "dismissed"
    if item.occurred_at is not None and to_aware_utc(item.occurred_at) < cutoff:
        return "older"
    return "active"


def _newest_first(item: AttentionItem) -> tuple[bool, float, str]:
    at = item.occurred_at
    if at is None:
        return (True, 0.0, item.kind)
    return (False, -to_aware_utc(at).timestamp(), item.kind)
