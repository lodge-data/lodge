"""Repair stale ontology contract blocked projection runs by recompiling contracts."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.asset_contracts.service import compile_ontology_contract
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    mark_projection_stage,
)

CONTRACT_BLOCK_FAILURE = "Ontology contract incomplete"


def ontology_contract_block_repair_plan(
    session: Session,
    *,
    project: Project,
    limit: int = 20,
) -> dict[str, Any]:
    """Recompile latest blocked ontology-contract runs and return repairable samples."""

    rows = _latest_contract_blocked_runs(session, project=project)
    samples: list[dict[str, Any]] = []
    ready = disabled = still_blocked = unsupported = 0
    for row in rows:
        result = _evaluate_blocked_run(session, project=project, row=row)
        status = result["current_contract_status"]
        if status == "ready":
            ready += 1
        elif status == "disabled":
            disabled += 1
        elif status == "unsupported_source_asset_kind":
            unsupported += 1
        else:
            still_blocked += 1
        if len(samples) < limit:
            samples.append(result)
    return {
        "summary": {
            "latest_contract_blocked_runs": len(rows),
            "repairable_runs": ready + disabled,
            "ready_runs": ready,
            "disabled_runs": disabled,
            "still_blocked_runs": still_blocked,
            "unsupported_source_asset_kind_runs": unsupported,
        },
        "samples": samples,
    }


def repair_stale_ontology_contract_blocks(
    session: Session,
    *,
    project: Project,
    limit: int | None = None,
) -> dict[str, Any]:
    """Complete latest blocked contract runs whose current compiled contract is unblocked."""

    rows = _latest_contract_blocked_runs(session, project=project, limit=limit)
    completed = 0
    skipped = 0
    samples: list[dict[str, Any]] = []
    for row in rows:
        result = _evaluate_blocked_run(session, project=project, row=row)
        run = session.get(OntologyProjectionRun, row["id"])
        if run is None:
            skipped += 1
            continue
        contract = result["current_contract"]
        if result["current_contract_status"] not in {"ready", "disabled"}:
            run.metadata_json = {
                **(run.metadata_json or {}),
                "contract_repair": {
                    "previous_blockers": result["previous_blockers"],
                    "current_contract_status": result["current_contract_status"],
                },
                "ontology_contract": contract,
                "contract_blockers": result["current_blockers"],
            }
            mark_projection_stage(
                session,
                run,
                stage="entity_projection",
                status="blocked",
                details={"reasons": result["current_blockers"]},
            )
            skipped += 1
            if len(samples) < 20:
                samples.append(result)
            continue
        run.metadata_json = {
            **(run.metadata_json or {}),
            "contract_repair": {
                "previous_blockers": result["previous_blockers"],
                "current_contract_status": result["current_contract_status"],
            },
            "ontology_contract": contract,
            "contract_blockers": [],
        }
        mark_projection_stage(
            session,
            run,
            stage="entity_projection",
            status="completed",
            details={
                "reason": "Stale contract blocker repaired after current contract recompile.",
                "current_contract_status": result["current_contract_status"],
            },
        )
        complete_projection_run(
            session,
            run,
            status="completed",
            failure_summary=None,
        )
        completed += 1
        if len(samples) < 20:
            samples.append(result)
    session.flush()
    return {
        "scanned_runs": len(rows),
        "projection_runs_completed": completed,
        "projection_runs_refreshed_blocked": skipped,
        "samples": samples,
    }


def _latest_contract_blocked_runs(
    session: Session,
    *,
    project: Project,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    sql = """
    WITH latest AS (
        SELECT DISTINCT ON (
            run.source_asset_kind,
            run.source_asset_id,
            run.projector_id,
            run.write_scope
        )
            run.id,
            run.source_asset_kind,
            run.source_asset_id,
            run.write_scope,
            run.status,
            run.failure_summary,
            run.metadata_json,
            run.created_at
        FROM ontology_projection_runs run
        WHERE run.project_id = :project_id
          AND run.tenant_id IS NOT DISTINCT FROM :tenant_id
          AND run.projector_id = 'ontology_contract'
        ORDER BY
            run.source_asset_kind,
            run.source_asset_id,
            run.projector_id,
            run.write_scope,
            run.created_at DESC,
            run.id DESC
    )
    SELECT *
    FROM latest
    WHERE status = 'blocked'
      AND failure_summary = :failure_summary
      AND (metadata_json ? 'ontology_contract' OR write_scope LIKE 'contract:%')
    """
    params: dict[str, Any] = {
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        "failure_summary": CONTRACT_BLOCK_FAILURE,
    }
    if limit is not None:
        sql += "\nLIMIT :limit"
        params["limit"] = limit
    return [dict(row) for row in session.execute(text(sql), params).mappings().all()]


def _evaluate_blocked_run(
    session: Session,
    *,
    project: Project,
    row: dict[str, Any],
) -> dict[str, Any]:
    previous_contract = dict((row.get("metadata_json") or {}).get("ontology_contract") or {})
    previous_blockers = list((row.get("metadata_json") or {}).get("contract_blockers") or [])
    try:
        source_kind = AssetKind(str(row["source_asset_kind"]))
    except ValueError:
        return _result(row, previous_blockers, "unsupported_source_asset_kind", {})
    current = compile_ontology_contract(
        session,
        project_id=project.id,
        source_asset_kind=source_kind,
        source_asset_id=row["source_asset_id"],
        target_asset_key=_target_asset_key(row, previous_contract),
    )
    return _result(row, previous_blockers, current.status, current.to_dict())


def _result(
    row: dict[str, Any],
    previous_blockers: list[Any],
    status: str,
    current_contract: dict[str, Any],
) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "source_asset_kind": row["source_asset_kind"],
        "source_asset_id": str(row["source_asset_id"]),
        "write_scope": row["write_scope"],
        "previous_blockers": previous_blockers,
        "current_contract_status": status,
        "current_blockers": current_contract.get("blocking_errors", []),
        "current_contract": current_contract,
    }


def _target_asset_key(row: dict[str, Any], previous_contract: dict[str, Any]) -> str:
    stored = str(previous_contract.get("target_asset_key") or "").strip()
    if stored:
        return stored
    parts = str(row.get("write_scope") or "").split(":")
    if len(parts) >= 4 and parts[0] == "contract":
        return parts[-1]
    return "tabular_ontology"


__all__ = [
    "CONTRACT_BLOCK_FAILURE",
    "ontology_contract_block_repair_plan",
    "repair_stale_ontology_contract_blocks",
]
