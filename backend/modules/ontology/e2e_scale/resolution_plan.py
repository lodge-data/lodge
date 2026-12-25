"""Resolution-run plan used by the ontology E2E scale harness."""

from __future__ import annotations

import time
import uuid
from typing import Any

from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_scale.progress import ScaleProgressCallback, emit_progress
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError


def run_resolution_plan(
    session: Session,
    *,
    project: Project,
    entity_types: tuple[str, ...],
    progress_callback: ScaleProgressCallback | None = None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    graph_changing_run_ids: list[uuid.UUID] = []
    for entity_type in entity_types:
        contract = _active_contract(session, project=project, entity_type=entity_type)
        started = time.perf_counter()
        emit_progress(
            progress_callback,
            stage="contract_resolution",
            status="started",
            entity_type=entity_type,
            contract_id=str(contract.id),
        )
        try:
            result = ir.run_contract_resolution(
                session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                contract_id=contract.id,
                apply_auto_merge=True,
                compile_graph_revision=False,
            )
        except InvalidResolutionContractError as exc:
            rows.append(
                {
                    "entity_type": entity_type,
                    "contract_id": str(contract.id),
                    "run_id": None,
                    "status": "error",
                    "error": str(exc),
                    "duration_sec": round(time.perf_counter() - started, 3),
                    "counts": {},
                    "candidate_summary": {},
                    "stage_timings_sec": {},
                    "graph_revision_compile_stage_timings_sec": {},
                    "graph_revision_membership_apply_strategy": None,
                    "graph_revision_id": None,
                    "activated_revision_id": None,
                }
            )
            emit_progress(
                progress_callback,
                stage="contract_resolution",
                status="failed",
                entity_type=entity_type,
                contract_id=str(contract.id),
                error=str(exc),
                duration_sec=round(time.perf_counter() - started, 3),
            )
            continue
        row_stage_timings = dict(
            (result.run.metadata_json or {}).get("resolution_stage_timings_sec") or {}
        )
        if int((result.run.counts or {}).get("graph_changing_decisions") or 0) > 0:
            graph_changing_run_ids.append(result.run.id)
        rows.append(
            {
                "entity_type": entity_type,
                "contract_id": str(contract.id),
                "run_id": str(result.run.id),
                "status": result.run.status,
                "duration_sec": round(time.perf_counter() - started, 3),
                "counts": dict(result.run.counts or {}),
                "candidate_summary": dict(
                    (result.run.metadata_json or {}).get("candidate_summary") or {}
                ),
                "stage_timings_sec": row_stage_timings,
                "graph_revision_compile_stage_timings_sec": {},
                "graph_revision_membership_apply_strategy": None,
                "graph_revision_id": (
                    str(result.graph_revision.id) if result.graph_revision is not None else None
                ),
                "activated_revision_id": None,
            }
        )
        emit_progress(
            progress_callback,
            stage="contract_resolution",
            status="completed",
            entity_type=entity_type,
            contract_id=str(contract.id),
            run_id=str(result.run.id),
            duration_sec=round(time.perf_counter() - started, 3),
            counts=dict(result.run.counts or {}),
        )
    if graph_changing_run_ids:
        _compile_and_activate_batch_revision(
            session,
            project=project,
            rows=rows,
            graph_changing_run_ids=graph_changing_run_ids,
            progress_callback=progress_callback,
        )
    return rows


def _compile_and_activate_batch_revision(
    session: Session,
    *,
    project: Project,
    rows: list[dict[str, Any]],
    graph_changing_run_ids: list[uuid.UUID],
    progress_callback: ScaleProgressCallback | None,
) -> None:
    compile_started = time.perf_counter()
    emit_progress(
        progress_callback,
        stage="graph_revision_compile",
        status="started",
        run_count=len(graph_changing_run_ids),
    )
    revision = ir.create_entity_graph_revision(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="entity_resolution_run_batch",
        source_run_ids=graph_changing_run_ids,
        actor_id=None,
        label=f"Entity resolution batch ({len(graph_changing_run_ids)} runs)",
    )
    compile_duration = round(time.perf_counter() - compile_started, 6)
    emit_progress(
        progress_callback,
        stage="graph_revision_compile",
        status="completed",
        run_count=len(graph_changing_run_ids),
        revision_id=str(revision.id),
        duration_sec=compile_duration,
    )
    activation_started = time.perf_counter()
    emit_progress(
        progress_callback,
        stage="graph_revision_activation",
        status="started",
        revision_id=str(revision.id),
    )
    activated_revision = ir.activate_entity_graph_revision(
        session,
        revision_id=revision.id,
        tenant_id=project.tenant_id,
    )
    activation_duration = round(time.perf_counter() - activation_started, 6)
    emit_progress(
        progress_callback,
        stage="graph_revision_activation",
        status="completed",
        revision_id=str(activated_revision.id),
        duration_sec=activation_duration,
    )
    compile_stage_timings = dict(
        (revision.metadata_json or {}).get("compile_stage_timings_sec") or {}
    )
    activation_stage_timings = dict(
        (activated_revision.metadata_json or {}).get("activation_stage_timings_sec") or {}
    )
    flattened_compile_stage_timings = {
        f"graph_revision_compile.{stage_name}": elapsed
        for stage_name, elapsed in compile_stage_timings.items()
    }
    flattened_activation_stage_timings = {
        f"graph_revision_activation.{stage_name}": elapsed
        for stage_name, elapsed in activation_stage_timings.items()
    }
    graph_changing_run_id_values = {str(run_id) for run_id in graph_changing_run_ids}
    for row in rows:
        if row["run_id"] not in graph_changing_run_id_values:
            continue
        row["graph_revision_id"] = str(revision.id)
        row["activated_revision_id"] = str(activated_revision.id)
        row["graph_revision_compile_stage_timings_sec"] = compile_stage_timings
        row["graph_revision_membership_apply_strategy"] = (revision.metadata_json or {}).get(
            "membership_apply_strategy"
        )
        row["stage_timings_sec"] = {
            **row["stage_timings_sec"],
            "graph_revision_compile": compile_duration,
            "graph_revision_activation": activation_duration,
            "batch_graph_revision_compile": compile_duration,
            "batch_graph_revision_activation": activation_duration,
            **flattened_compile_stage_timings,
            **flattened_activation_stage_timings,
        }


def _active_contract(
    session: Session,
    *,
    project: Project,
    entity_type: str,
) -> EntityResolutionContract:
    stmt = (
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project.id)
        .where(col(EntityResolutionContract.entity_type_name) == entity_type)
        .where(col(EntityResolutionContract.enabled).is_(True))
        .order_by(col(EntityResolutionContract.version).desc(), col(EntityResolutionContract.id))
        .limit(1)
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id) == project.tenant_id)
    contract = session.exec(stmt).one_or_none()
    if contract is None:
        raise RuntimeError(f"no active resolution contract for {entity_type!r}")
    return contract


__all__ = ["run_resolution_plan"]
