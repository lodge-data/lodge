"""Export action records as a governed pipeline input."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session, col, select

from backend.api.ontology.operation_graph_visibility import graph_snapshot_ids
from backend.api.ontology.operations_context import _run_reads_with_context
from backend.core.authz.memo import authz_memo_scope
from backend.core.authz.resolver import resolve_project_authz
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import owned_by_clause, owner_of
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OPERATION_RUN_STATUSES,
    OntologyOperationRun,
)
from backend.models.modeling.serving import ModelInferenceRequest
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.ontology_query_filters import query_limit_exceeded_error
from backend.modules.modeling.serving_intents import operation_request_ids, require_serving_intent
from backend.modules.ontology.operations.external_task_verification_refresh import (
    verification_subject_entity_ids,
)
from backend.modules.ontology.operations.query_filters import tenant_filter
from backend.modules.ontology.operations.run_queries import _readable_target_runs

_MAX_ACTION_HISTORY_BYTES = 32 * 1024 * 1024


def action_rows(
    session: Session,
    project: Project,
    actor_id: uuid.UUID,
    config: dict[str, Any],
    *,
    limit: int,
    origin_keys: Iterable[str] = (),
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str], list[str]]:
    """Return complete admitted action records and their live access sources."""
    from backend.modules.managed_pipelines.runtime.action_key_scope import require_action_key_scope
    from backend.modules.managed_pipelines.runtime.snapshot_access import _require_project_reader

    origin_keys = tuple(origin_keys)
    _require_project_reader(session, project.id, ontology=True, actions=True)
    require_action_key_scope(session, project.id, origin_keys)
    actor = session.get(User, actor_id)
    with authz_memo_scope():
        authz = (
            resolve_project_authz(session, project.id, actor) if actor and actor.is_active else None
        )
    if authz is None or not authz.can("operation.run.read"):
        raise ManagedPipelineValidationError("The pipeline actor cannot read action history")

    stmt = select(OntologyOperationRun).where(
        OntologyOperationRun.project_id == project.id,
        owned_by_clause(OntologyOperationRun, current_project_branch_id()),
    )
    stmt = tenant_filter(stmt, OntologyOperationRun, project.tenant_id)
    type_id = config.get("action_type_id")
    if type_id:
        try:
            stmt = stmt.where(OntologyOperationRun.operation_type_id == uuid.UUID(str(type_id)))
        except (TypeError, ValueError) as exc:
            raise ManagedPipelineValidationError("action_type_id must be a UUID") from exc
    status = config.get("action_status")
    if status:
        if status not in OPERATION_RUN_STATUSES:
            raise ManagedPipelineValidationError("Unknown action status")
        stmt = stmt.where(OntologyOperationRun.status == status)
    start = _time_bound(config.get("created_from"), "created_from")
    end = _time_bound(config.get("created_before"), "created_before")
    if start is not None and end is not None and start >= end:
        raise ManagedPipelineValidationError("Action history start must be before its end")
    if start is not None:
        stmt = stmt.where(col(OntologyOperationRun.created_at) >= start)
    if end is not None:
        stmt = stmt.where(col(OntologyOperationRun.created_at) < end)
    stmt = _readable_target_runs(stmt, project.id, operation="export")
    result = session.exec(
        stmt.order_by(col(OntologyOperationRun.created_at).desc(), col(OntologyOperationRun.id))
        .limit(limit + 1)
        .execution_options(stream_results=True, yield_per=128)
    )
    runs: list[OntologyOperationRun] = []
    input_bytes = 0
    try:
        for run in result:
            if len(runs) == limit:
                raise query_limit_exceeded_error(
                    "action runs", limit, "the type, status, or time range"
                )
            input_bytes += _encoded_size(run.model_dump(mode="json"))
            if input_bytes > _MAX_ACTION_HISTORY_BYTES:
                raise ManagedPipelineValidationError(
                    "Action history exceeds the 32 MiB size limit; narrow the time range"
                )
            runs.append(run)
    finally:
        result.close()
    reads = _run_reads_with_context(session, runs, caller_capabilities=authz.capabilities)
    from backend.api.ontology.operation_graph_visibility import temporal_sources_visibility

    temporal_export = temporal_sources_visibility(session, runs, operation="export")
    sources: set[tuple[str, uuid.UUID]] = set()
    possible_entities: set[uuid.UUID] = set()
    temporal_sources: set[tuple[str, str, tuple[str, ...]]] = set()
    for run, read in zip(runs, reads, strict=True):
        if (
            read.parameters_withheld
            or read.policy_decision_withheld
            or read.result_withheld
            or read.source_refs_withheld
            or not temporal_export.get(run.id, False)
            or not _contains_saved_value(run.result, read.result)
        ):
            raise ManagedPipelineValidationError("An action's complete content is unavailable")
        graph_entities, relationships, valid = graph_snapshot_ids(run)
        verification_entities, verification_valid = verification_subject_entity_ids(run)
        if not valid or not verification_valid:
            raise ManagedPipelineValidationError("An action's input evidence is unavailable")
        sources.add(("ontology_operation", run.id))
        possible_entities.update({run.target_entity_id, *graph_entities, *verification_entities})
        sources.update(("relationship", identity) for identity in relationships)
        graph_index = (run.result or {}).get("graph_snapshot_index") or {}
        for source in graph_index.get("timeseries_sources", []):
            temporal_sources.add(
                (source["datatable_id"], source["mapping_id"], tuple(source["columns"]))
            )
        for value in (run.parameters or {}).values():
            try:
                possible_entities.add(uuid.UUID(str(value)))
            except (TypeError, ValueError, AttributeError):
                pass
    if possible_entities:
        entities = session.exec(
            select(Entity.id).where(
                Entity.project_id == project.id,
                col(Entity.id).in_(possible_entities),
            )
        ).all()
        sources.update(("entity", identity) for identity in entities)

    model_sources, read_tuples, export_tuples = _inference_sources(session, project, runs)
    from backend.modules.managed_pipelines.runtime.snapshot_access import _require_model_sources

    _require_model_sources(session, project.id, model_sources, "export")
    require_action_key_scope(session, project.id, origin_keys)
    if temporal_sources:
        require_action_key_scope(session, project.id, origin_keys, scope="read:documents")
    # The API read adds transient review forms, display labels, and pipeline
    # deliverables. Export the persisted action record only; those derived
    # surfaces have separate source and access rules of their own.
    record_fields = set(OntologyOperationRun.model_fields) - {"origin_api_key_ids"}
    rows = [read.model_dump(mode="json", include=record_fields) for read in reads]
    if _encoded_size(rows) > _MAX_ACTION_HISTORY_BYTES:
        raise ManagedPipelineValidationError(
            "Action history exceeds the 32 MiB size limit; narrow the time range"
        )
    return (
        rows,
        [
            {"asset_kind": kind, "asset_id": str(identity)}
            for kind, identity in sorted(sources, key=lambda item: (item[0], str(item[1])))
        ]
        + [
            {
                "asset_kind": "datatable",
                "asset_id": table,
                "properties": list(columns),
                "temporal_action_source": True,
            }
            for table, _mapping, columns in sorted(temporal_sources)
        ]
        + [
            {"asset_kind": "tabular_ontology_mapping", "asset_id": mapping}
            for _table, mapping, _columns in sorted(temporal_sources)
        ]
        + model_sources,
        read_tuples,
        export_tuples,
    )


def _encoded_size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _time_bound(value: Any, name: str) -> datetime | None:
    if value is None or value == "":
        return None
    try:
        parsed = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        parsed = None
    if parsed is None or parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ManagedPipelineValidationError(f"{name} must be a timestamp with a time zone")
    return parsed


def _contains_saved_value(saved: Any, rendered: Any) -> bool:
    """Reject withheld history while allowing the reader's added context."""
    if isinstance(saved, dict):
        return isinstance(rendered, dict) and all(
            key in rendered and _contains_saved_value(value, rendered[key])
            for key, value in saved.items()
        )
    if isinstance(saved, list):
        return (
            isinstance(rendered, list)
            and len(saved) == len(rendered)
            and all(_contains_saved_value(a, b) for a, b in zip(saved, rendered, strict=True))
        )
    return saved == rendered


def _inference_sources(session: Session, project: Project, runs: list[OntologyOperationRun]):
    associations = operation_request_ids(session, runs)
    try:
        request_ids = {uuid.UUID(value) for value in associations.values()}
    except (TypeError, ValueError) as exc:
        raise ManagedPipelineValidationError("An action's model evidence is unavailable") from exc
    requests = (
        session.exec(
            select(ModelInferenceRequest).where(col(ModelInferenceRequest.id).in_(request_ids))
        ).all()
        if request_ids
        else []
    )
    by_id = {str(request.id): request for request in requests}
    sources: list[dict[str, Any]] = []
    reads: set[str] = set()
    exports: set[str] = set()
    for run in runs:
        request_id = associations.get(str(run.id))
        if not request_id:
            if (run.result or {}).get("adapter") == "model_inference":
                raise ManagedPipelineValidationError("An action's model evidence is unavailable")
            continue
        request = by_id.get(request_id)
        if (
            request is None
            or request.project_id != project.id
            or request.tenant_id != project.tenant_id
            or owner_of(request, session) != owner_of(run, session)
        ):
            raise ManagedPipelineValidationError("An action's model evidence is unavailable")
        try:
            evidence = require_serving_intent(session, request)
        except HTTPException as exc:
            raise ManagedPipelineValidationError(
                "An action's model evidence is unavailable"
            ) from exc
        reads.update(map(str, evidence.get("read_tuples", ())))
        exports.update(map(str, evidence.get("export_tuples", ())))
        sources.append(
            {
                "asset_kind": "model",
                "asset_id": str(request.model_id),
                "model_subject": {"kind": "inference", "id": str(request.id)},
            }
        )
    return sources, sorted(reads), sorted(exports)
