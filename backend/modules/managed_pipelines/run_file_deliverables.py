"""File deliverables a pipeline run produced, for reviewer surfaces.

Lives beside the agent-task output machinery that WRITES these asset rows
(``agent_task_outputs*``), so the ``output_assets`` shape and the
``ontology_entities`` handoff convention are interpreted next to their
producer instead of in an API module.
"""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel
from sqlmodel import Session, col, select

from backend.models.file_asset import FileAsset
from backend.models.pipelines.runs import ManagedPipelineRunNode


class RunFileDeliverable(BaseModel):
    """One reviewer-facing file document a pipeline run delivered."""

    file_id: str
    filename: str
    content_type: str
    size_bytes: int


def _asset_uuid(asset: dict[str, Any], key: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(asset.get(key)))
    except (TypeError, ValueError, AttributeError):
        return None


def run_file_deliverables(
    session: Session,
    run_ids: set[uuid.UUID],
) -> dict[uuid.UUID, list[RunFileDeliverable]]:
    """File deliverables per pipeline run, keyed by run id.

    Typed machine handoffs (row bundles for downstream action nodes) are
    delivered as files too, but they are not reviewer documents: each bundle
    records its backing file as ``source_asset_id``, so those file ids are
    excluded. Sandbox runs materialize no file rows (their outputs stay
    inline in the test archive), so they contribute nothing.
    """
    if not run_ids:
        return {}
    rows = session.exec(
        select(
            ManagedPipelineRunNode.run_id,
            ManagedPipelineRunNode.project_id,
            ManagedPipelineRunNode.output_assets,
        ).where(col(ManagedPipelineRunNode.run_id).in_(run_ids))
    ).all()
    project_by_run: dict[uuid.UUID, uuid.UUID] = {
        run_id: project_id for run_id, project_id, _assets in rows
    }
    handoff_file_ids: set[uuid.UUID] = set()
    for _run_id, _project_id, output_assets in rows:
        for asset in output_assets or []:
            if not isinstance(asset, dict) or asset.get("role") != "ontology_entities":
                continue
            source_id = _asset_uuid(asset, "source_asset_id")
            if source_id is not None:
                handoff_file_ids.add(source_id)
    file_ids_by_run: dict[uuid.UUID, dict[uuid.UUID, None]] = {}
    for run_id, _project_id, output_assets in rows:
        for asset in output_assets or []:
            if not isinstance(asset, dict) or asset.get("asset_kind") != "file":
                continue
            file_id = _asset_uuid(asset, "asset_id")
            if file_id is None or file_id in handoff_file_ids:
                continue
            file_ids_by_run.setdefault(run_id, {})[file_id] = None
    all_file_ids = {file_id for bucket in file_ids_by_run.values() for file_id in bucket}
    if not all_file_ids:
        return {}
    files_by_id = {
        row.id: row
        for row in session.exec(
            select(FileAsset).where(col(FileAsset.id).in_(all_file_ids))
        ).all()
    }
    # An asset_id in output_assets is producer-written; requiring the file
    # row's project to match the run's project means a stray or malicious
    # cross-project id can never surface another project's file metadata.
    return {
        run_id: [
            RunFileDeliverable(
                file_id=str(file_id),
                filename=files_by_id[file_id].filename,
                content_type=files_by_id[file_id].content_type,
                size_bytes=files_by_id[file_id].size_bytes,
            )
            for file_id in bucket
            if file_id in files_by_id
            and files_by_id[file_id].project_id == project_by_run.get(run_id)
        ]
        for run_id, bucket in file_ids_by_run.items()
    }


__all__ = ["RunFileDeliverable", "run_file_deliverables"]
