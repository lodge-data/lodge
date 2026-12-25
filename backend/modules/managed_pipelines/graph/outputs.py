"""Output asset helpers for managed pipeline graph views."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.pipelines import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.graph.common import _coerce_uuid
from backend.modules.ontology.asset_contracts.service import compile_ontology_contract

# Cap on how many recent run-nodes we scan to discover this pipeline's
# output datatables. Connector/transform outputs are stable across runs
# of a pipeline -- the most recent few hundred captures every
# realistic output set, and the cap protects long-lived pipelines
# (one with hourly runs for a year would otherwise pull >8k rows on
# every dashboard tick). 200 is generous: a pipeline that produces
# more than 200 distinct datatables in 200 runs is pathological.
_OUTPUT_ASSET_LOOKBACK_LIMIT = 200


def _pipeline_output_asset_ids(
    session: Session,
    definition_id: uuid.UUID,
    *,
    asset_kind: AssetKind,
) -> set[uuid.UUID]:
    """Asset IDs of one kind this pipeline has produced in any *recent* run.

    Reads ``ManagedPipelineRunNode.output_assets`` for the most-recent
    N run nodes (capped to bound the query cost on long-lived
    pipelines) and extracts references for the requested asset kind.
    """
    rows = session.scalars(
        select(ManagedPipelineRunNode.output_assets)
        .where(ManagedPipelineRunNode.definition_id == definition_id)
        .order_by(col(ManagedPipelineRunNode.completed_at).desc().nullslast())
        .limit(_OUTPUT_ASSET_LOOKBACK_LIMIT)
    ).all()
    out: set[uuid.UUID] = set()
    for assets in rows:
        if not isinstance(assets, list):
            continue
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            if asset.get("asset_kind") != asset_kind.value:
                continue
            asset_id = _coerce_uuid(asset.get("asset_id"))
            if asset_id is not None:
                out.add(asset_id)
    return out


def _pipeline_output_datatable_ids(session: Session, definition_id: uuid.UUID) -> set[uuid.UUID]:
    """Datatable IDs this pipeline has produced in any *recent* run."""

    return _pipeline_output_asset_ids(
        session,
        definition_id,
        asset_kind=AssetKind.DATATABLE,
    )


def _output_datatable_rows(
    session: Session,
    *,
    ids: set[uuid.UUID],
    project: Project,
) -> list[dict[str, Any]]:
    """Render the given pipeline-output datatable IDs as small UI rows.

    The IDs are sourced upstream by ``_pipeline_output_datatable_ids``;
    we accept them pre-computed so callers can share the (capped, but
    still N-row) JSONB scan instead of running it twice. Project AND
    tenant scoping are explicit defense-in-depth — the IDs already
    came from this project's run-nodes today, but a future shared-
    asset feature loosening that filter shouldn't be able to leak
    cross-tenant rows here.

    Sorted by display_name so the editor's "Generate mapping for X"
    list is stable across refreshes.
    """
    if not ids:
        return []
    tables = session.scalars(
        select(DataTable)
        .where(DataTable.tenant_id == project.tenant_id)
        .where(DataTable.project_id == project.id)
        .where(col(DataTable.id).in_(list(ids)))
    ).all()
    rows = [
        {"id": str(table.id), "display_name": table.display_name or "(unnamed)"} for table in tables
    ]
    rows.sort(key=lambda r: r["display_name"].lower())
    return rows


def _ontology_contract_rows(
    session: Session,
    *,
    project: Project,
    datatable_ids: set[uuid.UUID],
    document_ids: set[uuid.UUID],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for datatable_id in sorted(datatable_ids, key=str):
        contract = compile_ontology_contract(
            session,
            project_id=project.id,
            source_asset_kind=AssetKind.DATATABLE,
            source_asset_id=datatable_id,
            target_asset_key="tabular_ontology",
        )
        rows.append(contract.to_dict())
    for document_id in sorted(document_ids, key=str):
        contract = compile_ontology_contract(
            session,
            project_id=project.id,
            source_asset_kind=AssetKind.DOCUMENT,
            source_asset_id=document_id,
            target_asset_key="entities",
        )
        rows.append(contract.to_dict())
    return rows


__all__ = [
    "_ontology_contract_rows",
    "_output_datatable_rows",
    "_pipeline_output_asset_ids",
    "_pipeline_output_datatable_ids",
]
