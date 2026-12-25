"""Capture every successful output's exact source evidence before it is persisted."""

from __future__ import annotations

import json
import uuid
from typing import NoReturn

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.tables.access.selected_stream import open_governed_table_selection
from backend.models.access.users import User
from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.actor_access import actor_reader, run_actor
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineAccessRefreshing,
    ManagedPipelineSealRefused,
    ManagedPipelineSnapshotRefused,
    ManagedPipelineValidationError,
)
from backend.modules.managed_pipelines.runtime.snapshot_access import (
    SNAPSHOT,
    capture_snapshot,
    require_output_snapshot,
    require_snapshot_reference,
    requires_snapshot,
)
from backend.modules.permissions.data_access.record_holds import (
    classification_still_applying,
    datatable_ids,
    table_held,
)


def table_evidence(session: Session, project: Project, actor: uuid.UUID, sources: list[dict]):
    reads: set[str] = set()
    exports: set[str] = set()
    for source in sources:
        if source.get("asset_kind") != "datatable":
            continue
        table = session.get(DataTable, uuid.UUID(source["asset_id"]))
        account = session.get(User, actor)
        if table is None or account is None or table.project_id != project.id:
            _raise_if_refreshing(session, [source])
            raise ManagedPipelineValidationError("Pipeline table input is unavailable")
        user = AuthUser(
            user_id=str(actor),
            email=account.email,
            display_name=account.display_name,
            tenant_id=account.tenant_id,
            is_admin=account.is_admin,
        )
        try:
            with session.begin_nested():
                with open_governed_table_selection(
                    session, table, user, operation="read", complete=True
                ) as selection:
                    for batch in selection:
                        reads.update(str(value) for value in batch.tuple_ids)
                        exports.update(
                            str(value) for value in batch.operation_tuple_ids.get("export", ())
                        )
        except (DBAPIError, PermissionError) as exc:
            if classification_still_applying(exc):
                raise ManagedPipelineAccessRefreshing() from exc
            if isinstance(exc, DBAPIError) and not _is_access_refusal(exc):
                raise
            _raise_if_refreshing(session, [source], exc)
            raise ManagedPipelineSealRefused(
                f"The person this pipeline runs as can no longer read {table.display_name}"
            ) from exc
    return sorted(reads), sorted(exports)


def _raise_if_refreshing(session: Session, assets: list, cause: Exception | None = None) -> None:
    """Raise a wait when access recalculation explains why these tables are hidden."""
    tables = datatable_ids(assets)
    if tables and table_held(session, tables):
        raise ManagedPipelineAccessRefreshing() from cause


def _is_access_refusal(exc: DBAPIError) -> bool:
    """Postgres insufficient_privilege, which the access functions raise to refuse."""
    return getattr(exc.orig, "pgcode", None) == "42501"


def _wait_if_refreshing(
    session: Session,
    references: list[dict],
    run_nodes: dict[str, ManagedPipelineRunNode],
    refused: ManagedPipelineSnapshotRefused,
) -> NoReturn:
    """Wait out a receipt refusal that a running access refresh explains.

    A record hold on any table the run reads or wrote refuses its receipts
    until the access worker classifies that table; only a refusal with no hold
    in force is the run actor's lost access.
    """
    outputs = (asset for node in run_nodes.values() for asset in node.output_assets or [])
    _raise_if_refreshing(session, [*references, *outputs], refused)
    raise refused


def has_unsealed_outputs(run_node: ManagedPipelineRunNode) -> bool:
    return any(
        isinstance(asset, dict) and requires_snapshot(asset) and SNAPSHOT not in asset
        for asset in run_node.output_assets or []
    )


def seal_node_outputs(
    session: Session,
    *,
    project: Project,
    definition_node,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    **_kwargs,
) -> None:
    if run_node.status != "succeeded" or not run_node.output_assets:
        return
    from backend.modules.managed_pipelines.runtime.outbound_access import source_references

    run = session.get(ManagedPipelineRun, run_node.run_id)
    if run is None:
        raise ManagedPipelineValidationError("Pipeline run is unavailable")
    actor = run_actor(session, project, run)
    references = source_references(session, run, definition_node, run_nodes)
    parents = [ref for ref in references if "snapshot" in ref]
    input_receipt = input_snapshot(session, project, run_node, actor)
    if input_receipt:
        parents = [input_receipt]
    sources = [] if input_receipt else [ref for ref in references if "snapshot" not in ref]
    outputs = []
    for asset in run_node.output_assets:
        with actor_reader(session, project, actor) as reader:
            if SNAPSHOT in asset:
                try:
                    require_output_snapshot(reader, run_node, asset, operation="read")
                except ManagedPipelineSnapshotRefused as refused:
                    _wait_if_refreshing(session, references, run_nodes, refused)
                outputs.append(asset)
                continue
            own = []
            if asset.get("asset_id") and asset.get("asset_kind") in {
                kind.value for kind in AssetKind
            }:
                own = [{"asset_kind": asset["asset_kind"], "asset_id": asset["asset_id"]}]
            if not requires_snapshot(asset):
                outputs.append(asset)
                continue
            selected = sources + own
            reads, exports = table_evidence(reader, project, actor, selected)
        outputs.append(
            capture_snapshot(
                session,
                project,
                run_node,
                asset,
                actor_id=actor,
                sources=selected,
                parents=parents,
                table_read_tuples=reads,
                table_export_tuples=exports,
            )
        )
    run_node.output_assets = outputs
    session.add(run_node)


def input_snapshot(
    session: Session, project: Project, node: ManagedPipelineRunNode, actor: uuid.UUID
):
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(actor))):
        return session.scalar(
            text("SELECT lodge_pipeline_input_snapshot(:project,:run,:node)"),
            {"project": project.id, "run": node.run_id, "node": node.id},
        )


def seal_node_inputs(
    session: Session, *, project: Project, definition_node, run_node, run_nodes, **_kwargs
):
    """Capture before work starts; resumed jobs reuse the original input floor."""
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.modules.managed_pipelines.runtime.outbound_access import source_references

    if not definition_node.enabled:
        return
    run = session.get(ManagedPipelineRun, run_node.run_id)
    if run is None:
        raise ManagedPipelineValidationError("Pipeline run is unavailable")
    actor = run_actor(session, project, run)
    existing = input_snapshot(session, project, run_node, actor)
    if existing:
        with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(actor))):
            try:
                require_snapshot_reference(session, project.id, run.id, existing, operation="read")
            except ManagedPipelineSnapshotRefused as refused:
                references = source_references(session, run, definition_node, run_nodes)
                _wait_if_refreshing(session, references, run_nodes, refused)
        return
    if run_node.started_at is not None:
        raise ManagedPipelineValidationError(
            "This running step has no saved input access evidence. Rerun it."
        )
    references = source_references(session, run, definition_node, run_nodes)
    sources = [ref for ref in references if "snapshot" not in ref]
    parents = [ref for ref in references if "snapshot" in ref]
    with actor_reader(session, project, actor) as reader:
        reads, exports = table_evidence(reader, project, actor, sources)
    capture_snapshot(
        session,
        project,
        run_node,
        {"input_node": str(run_node.id)},
        actor_id=actor,
        sources=sources,
        parents=parents,
        purpose="input",
        table_read_tuples=reads,
        table_export_tuples=exports,
    )


def seal_unread_inputs(session: Session, *, project: Project, run_node) -> None:
    """Record that a step the engine skipped without running it read no inputs.

    Its saved state is a skip reason naming steps and statuses, which quotes no
    input content, so the receipt names no sources. A step that already sealed
    its inputs before it was skipped keeps that receipt.
    """
    run = session.get(ManagedPipelineRun, run_node.run_id)
    if run is None:
        raise ManagedPipelineValidationError("Pipeline run is unavailable")
    actor = run_actor(session, project, run)
    if input_snapshot(session, project, run_node, actor):
        return
    capture_snapshot(
        session,
        project,
        run_node,
        {"input_node": str(run_node.id)},
        actor_id=actor,
        sources=[],
        parents=[],
        purpose="input",
        table_read_tuples=[],
        table_export_tuples=[],
    )


def seal_function_inputs(session, project, node, actor, inputs: list[dict], *, reader) -> None:
    """Include dynamic connector-document expansion in the actual function checkpoint."""
    previous = input_snapshot(session, project, node, actor)
    if previous is None:
        raise ManagedPipelineValidationError("The function has no saved input access evidence")
    sources = [
        {"asset_kind": item["asset_kind"], "asset_id": item["asset_id"]}
        for item in inputs
        if item.get("asset_kind") in {kind.value for kind in AssetKind} and item.get("asset_id")
    ]
    reads, exports = table_evidence(reader, project, actor, sources)
    evidence = reader.scalar(
        text("SELECT lodge_pipeline_snapshot_source_evidence(:project,CAST(:sources AS jsonb))"),
        {"project": project.id, "sources": json.dumps(sources)},
    )
    reads.extend(evidence["read_tuples"])
    exports.extend(evidence["export_tuples"])
    capture_snapshot(
        session,
        project,
        node,
        {"function_inputs": inputs},
        actor_id=actor,
        sources=sources,
        parents=[previous],
        purpose="input",
        table_read_tuples=reads,
        table_export_tuples=exports,
    )
