"""Freshness-gated resolution of agent-task deliverable candidates."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlmodel import Session, select

from backend.core.utils.datetime import to_aware_utc
from backend.models.assets.edges import AssetEdge
from backend.models.communications.conversations import Conversation
from backend.models.documents.documents import Document
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.agent_task_outputs_helpers import (
    _produced_during_run,
    document_workspace_has_generated_content,
)


def _fresh_run_deliverable(
    session: Session,
    *,
    project: Project,
    asset_kind: str,
    asset_id: uuid.UUID,
    started_at: datetime | None,
) -> dict[str, Any] | None:
    """Resolve a candidate output and keep it only if produced this run.

    Returns ``{"display_name": ..., "preview_text": ...}`` for a valid fresh
    deliverable, or ``None`` for missing, out-of-project, empty, or stale
    candidates. The freshness signal differs per asset kind — see the inline
    comments on each branch.
    """
    if asset_kind == AssetKind.DOCUMENT_WORKSPACE.value:
        workspace = session.get(DocumentWorkspace, asset_id)
        if workspace is None or workspace.project_id != project.id:
            return None
        if not document_workspace_has_generated_content(workspace):
            return None
        # Freshness signal: updated_at. Document workspaces can be created
        # before the run (template seeding, reopened tabs) and written during
        # it; every content write bumps updated_at via TimestampMixin's
        # onupdate and there is no dedicated materialization timestamp, so
        # updated_at is the narrowest "written during this run" signal.
        if not _produced_during_run(workspace.updated_at, started_at):
            return None
        return {
            "display_name": workspace.name,
            "preview_text": workspace.materialized_text,
        }
    if asset_kind == AssetKind.DOCUMENT.value:
        document = session.get(Document, asset_id)
        if document is None or document.project_id != project.id:
            return None
        # Freshness signal: created_at. Documents are ingestion artifacts
        # whose content is fixed at creation — agent writes flow through
        # document workspaces and file assets, so a deliverable document is
        # always a new row. updated_at would also bump on metadata-only
        # changes (rename, reprocessing) and over-credit stale rows.
        if not _produced_during_run(document.created_at, started_at):
            return None
        return {"display_name": document.title, "preview_text": None}
    if asset_kind == AssetKind.FILE.value:
        file_asset = session.get(FileAsset, asset_id)
        if file_asset is None or file_asset.project_id != project.id:
            return None
        # Freshness signal: created_at. File bytes are written exactly once
        # by create_file_asset when the row is created, so creation time is
        # production time; updated_at can drift on metadata edits that add
        # no new bytes.
        if not _produced_during_run(file_asset.created_at, started_at):
            return None
        return {
            "display_name": file_asset.name,
            "preview_text": file_asset.preview_text,
            "size_bytes": file_asset.size_bytes,
        }
    if asset_kind == AssetKind.DATATABLE.value:
        table = session.get(DataTable, asset_id)
        if table is None or table.project_id != project.id or table.tenant_id != project.tenant_id:
            return None
        # deliver_table can refresh an existing table in place, so updated_at
        # is the production signal rather than the original creation time.
        if not _produced_during_run(table.updated_at, started_at):
            return None
        return {
            "display_name": table.display_name,
            "preview_text": None,
            "row_count": int(table.row_count or 0),
        }
    return None


def _ontology_operation_display_name(
    session: Session,
    operation_run: OntologyOperationRun,
) -> str:
    """Human label for a governed operation output: "<operation>: <target>"."""
    operation_type = session.get(OntologyOperationTypeDefinition, operation_run.operation_type_id)
    operation_label = (
        (operation_type.display_name or operation_type.name)
        if operation_type is not None
        else "Ontology operation"
    )
    target = session.get(Entity, operation_run.target_entity_id)
    if target is not None and (target.canonical_name or "").strip():
        return f"{operation_label}: {target.canonical_name}"
    return operation_label


def _fresh_run_ontology_operations(
    session: Session,
    *,
    project: Project,
    conversation: Conversation,
    started_at: datetime | None,
) -> list[tuple[OntologyOperationRun, str]]:
    """Governed ontology operations the agent executed during THIS run.

    The operator can instruct an agent task to create ontology ENTITIES
    through governed operations (propose + execute, e.g. draft_outreach_email
    producing email_draft entities) rather than a file. A succeeded operation
    run is therefore a first-class, in fact stronger, deliverable.

    The propose/control tools record a ``CONVERSATION -> ONTOLOGY_OPERATION``
    ``agent_action`` edge for the transition they applied
    (``backend.core.agent.provenance.record_agent_action``). That edge is the
    uniform freshness signal: ``AssetEdge`` carries no ``project_branch_id``
    column, so the edge is written and committed on every run. We
    keep only operations whose acting edge landed at/after ``run_node``'s
    ``started_at`` — the same produced-this-run guarantee files get — so a
    prior run's operations are never credited.

    Only terminal ``succeeded`` runs count: that is the sole state where the
    operation's effect (entity creation) has applied, so a run that merely
    proposed or cancelled an operation still produces nothing.
    """
    if started_at is None:
        return []
    from backend.core.agent.provenance import EDGE_TYPE_AGENT_ACTION

    started = to_aware_utc(started_at)
    edges = session.exec(
        select(AssetEdge)
        # conversation_id is not FK-validated to tenant, so scope by tenant
        # explicitly (see AssetEdge docstring) alongside the conversation.
        .where(AssetEdge.tenant_id == project.tenant_id)
        .where(AssetEdge.upstream_kind == AssetKind.CONVERSATION.value)
        .where(AssetEdge.upstream_id == conversation.id)
        .where(AssetEdge.downstream_kind == AssetKind.ONTOLOGY_OPERATION.value)
        .where(AssetEdge.edge_type == EDGE_TYPE_AGENT_ACTION)
    ).all()
    fresh_run_ids: set[uuid.UUID] = set()
    for edge in edges:
        if _produced_during_run(edge.created_at, started):
            fresh_run_ids.add(edge.downstream_id)
    results: list[tuple[OntologyOperationRun, str]] = []
    for run_id in fresh_run_ids:
        operation_run = session.get(OntologyOperationRun, run_id)
        if operation_run is None or operation_run.project_id != project.id:
            continue
        if operation_run.status != "succeeded":
            continue
        results.append((operation_run, _ontology_operation_display_name(session, operation_run)))
    # Stable ordering for deterministic run panels/tests.
    results.sort(key=lambda item: (to_aware_utc(item[0].created_at), str(item[0].id)))
    return results


def _created_entity_rows(
    operation_runs: list[OntologyOperationRun],
) -> list[dict[str, Any]]:
    """Entity rows the given operations' ``create_entity`` effects produced.

    A succeeded operation records every typed effect it applied under
    ``result['graph_effects']['applied']`` (see
    ``backend.modules.ontology.operations.effects.execute_effect_schema`` and
    ``service._execute_operation_run_scoped``). Each ``create_entity`` entry
    carries the ``entity_id``/``entity_type``/``canonical_name`` of the row it
    brought into being. That recorded set is exactly the entities the operation
    created — not the operation's target (which ``update_target_properties``
    touches) nor a linked endpoint (the person a ``drafted_to`` relationship
    points at) — and it is written identically for test and live runs because
    execution never branches on test mode. Rows are deduped by ``entity_id`` so
    an entity two operations touched is emitted once, in first-seen order for
    deterministic run panels/tests.
    """
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for run in operation_runs:
        result = run.result if isinstance(run.result, dict) else {}
        graph_effects = result.get("graph_effects")
        applied = graph_effects.get("applied") if isinstance(graph_effects, dict) else None
        if not isinstance(applied, list):
            continue
        for effect in applied:
            if not isinstance(effect, dict) or effect.get("kind") != "create_entity":
                continue
            entity_id = effect.get("entity_id")
            if not entity_id or str(entity_id) in seen:
                continue
            seen.add(str(entity_id))
            rows.append(
                {
                    "entity_id": str(entity_id),
                    "entity_type": effect.get("entity_type"),
                    "canonical_name": effect.get("canonical_name"),
                }
            )
    return rows


def _created_entities_display_name(rows: list[dict[str, Any]]) -> str:
    count = len(rows)
    noun = "entity" if count == 1 else "entities"
    if count == 1:
        name = str(rows[0].get("canonical_name") or "").strip()
        if name:
            return f"Created {noun}: {name}"
    return f"Created {count} {noun}"


__all__ = [
    "_created_entities_display_name",
    "_created_entity_rows",
    "_fresh_run_deliverable",
    "_fresh_run_ontology_operations",
    "_ontology_operation_display_name",
]
