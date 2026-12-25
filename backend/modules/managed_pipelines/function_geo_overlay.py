"""A function file output that publishes itself as a map overlay.

A file output may carry ``geo_overlay``::

    {"asset_kind": "file", "filename": "noise.png", "content_type": "image/png",
     "content_base64": "...",
     "geo_overlay": {"key": "noise_contours", "label": "Modelled noise (dBA)",
                     "bounds": [-77.62, 37.05, -77.58, 37.08], "opacity": 0.75,
                     "draw_order": 10, "entity_id": "<site or run id>",
                     "legend": {"title": "dBA", "stops": [{"color": "#fde725",
                                                           "label": "55"}]}}}

Lodge stores the file as usual and then publishes it as the project overlay
``key``, replacing the previous run's image under the same key, so a re-run
updates the map without anyone re-pointing a pane or an app.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.core.ontology.branch_scope import BranchScopeViolation
from backend.models.automation import Function
from backend.models.file_asset import FUNCTION_OUTPUT_FILE_SOURCE, FileAsset
from backend.models.pipelines import ManagedPipelineRun
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.actor_access import actor_reader, run_actor
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.ontology.geo.raster_overlays import (
    RasterOverlayError,
    RasterOverlayNotFound,
    RasterOverlaySettings,
    parse_overlay_settings,
    require_bound_entity,
    require_overlay_key,
    require_overlay_writes_allowed,
    upsert_raster_overlay,
)

GEO_OVERLAY_OUTPUT_FIELD = "geo_overlay"


@dataclass(frozen=True)
class OutputOverlay:
    key: str
    settings: RasterOverlaySettings


def admit_output_overlay(output: dict[str, Any], *, index: int) -> OutputOverlay | None:
    """The overlay a file output declares, checked before its file is written."""

    declaration = output.get(GEO_OVERLAY_OUTPUT_FIELD)
    if declaration is None:
        return None
    where = f"outputs[{index}].{GEO_OVERLAY_OUTPUT_FIELD}"
    if not isinstance(declaration, dict):
        raise ManagedPipelineValidationError(f"{where} must be an object")
    try:
        require_overlay_writes_allowed()
        key = require_overlay_key(str(declaration.get("key") or ""))
        overlay_settings = parse_overlay_settings(
            {name: value for name, value in declaration.items() if name != "key"}
        )
    except (RasterOverlayError, BranchScopeViolation) as exc:
        raise ManagedPipelineValidationError(f"{where}: {exc}") from exc
    return OutputOverlay(key=key, settings=overlay_settings)


def run_person(session: Session, project: Project, run_node: ManagedPipelineRunNode) -> uuid.UUID:
    """The person a function run acts for."""

    run = session.get(ManagedPipelineRun, run_node.run_id)
    if run is None:
        raise ManagedPipelineValidationError("Pipeline run is unavailable")
    return run_actor(session, project, run)


def publish_output_overlay(
    session: Session,
    *,
    project: Project,
    function: Function,
    run_node: ManagedPipelineRunNode,
    overlay: OutputOverlay,
    file_asset: FileAsset,
    data: bytes,
    index: int,
) -> None:
    """Publish the stored output file as its declared overlay (caller commits).

    A bound entity is checked under the person the run acts for, the same
    authority the function read its inputs with.
    """

    where = f"outputs[{index}].{GEO_OVERLAY_OUTPUT_FIELD}"
    try:
        entity_id = None
        if overlay.settings.entity_id is not None:
            person = run_person(session, project, run_node)
            with actor_reader(session, project, person) as reader:
                entity_id = require_bound_entity(reader, project, overlay.settings.entity_id)
        upsert_raster_overlay(
            session,
            project=project,
            key=overlay.key,
            overlay_settings=overlay.settings,
            entity_id=entity_id,
            file_asset=file_asset,
            actor=None,
            actor_id=function.created_by,
            data=data,
            provenance={
                "source": FUNCTION_OUTPUT_FILE_SOURCE,
                "function_id": str(function.id),
                "managed_pipeline_run_id": str(run_node.run_id),
                "managed_pipeline_run_node_id": str(run_node.id),
            },
        )
    except (RasterOverlayError, RasterOverlayNotFound, BranchScopeViolation) as exc:
        raise ManagedPipelineValidationError(f"{where}: {exc}") from exc


__all__ = [
    "GEO_OVERLAY_OUTPUT_FIELD",
    "OutputOverlay",
    "admit_output_overlay",
    "publish_output_overlay",
]
