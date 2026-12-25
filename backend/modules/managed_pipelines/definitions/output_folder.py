"""Check the Library folders a pipeline and its steps name for their outputs."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from typing import Any

from sqlmodel import Session

from backend.models.pipelines import ManagedPipelineNode, ManagedPipelineNodeSpec
from backend.models.projects.projects import Project
from backend.modules.library.destinations import (
    DestinationUnavailable,
    StepPlacement,
    require_output_folder,
    step_placements,
)
from backend.modules.managed_pipelines.definitions.state import definition_nodes
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.nodes.registry import node_produces_assets
from backend.modules.managed_pipelines.nodes.types import STEP_OUTPUT_FOLDER_KEY


def check_output_folder(session: Session, project: Project, folder_id: uuid.UUID | None) -> None:
    """Refuse a named output folder outside the project, in the trash, or in My files."""
    if folder_id is None:
        return
    try:
        require_output_folder(session, project.id, folder_id)
    except DestinationUnavailable as exc:
        raise ManagedPipelineValidationError(str(exc)) from exc


def step_destinations(
    session: Session, project_id: uuid.UUID, definition_id: uuid.UUID
) -> list[tuple[str, StepPlacement]]:
    """Where each step that creates outputs places them, in node-key order."""
    placements = step_placements(session, project_id, definition_id)
    return [
        (node.node_key, placements[node.node_key])
        for node in definition_nodes(session, definition_id)
        if node.node_key in placements and node_produces_assets(node.node_type, node.config or {})
    ]


def check_step_output_folders(
    session: Session,
    project: Project,
    nodes: Sequence[ManagedPipelineNodeSpec],
    saved: Iterable[ManagedPipelineNode] = (),
) -> None:
    """Refuse a step folder the caller cannot use, naming the step.

    Only a folder that differs from the step's saved one is checked: a saved
    folder that was trashed since already falls back to the pipeline's folder,
    and must not block saving an unrelated edit.
    """
    previous = {row.node_key: (row.config or {}).get(STEP_OUTPUT_FOLDER_KEY) for row in saved}
    for node in nodes:
        value: Any = (node.config or {}).get(STEP_OUTPUT_FOLDER_KEY)
        if value is None or value == previous.get(node.node_key):
            continue
        step = node.display_name or node.node_key
        try:
            folder_id = uuid.UUID(str(value))
        except ValueError as exc:
            raise ManagedPipelineValidationError(
                f'Step "{step}" cannot save to that folder: the folder id is not valid'
            ) from exc
        try:
            require_output_folder(session, project.id, folder_id)
        except DestinationUnavailable as exc:
            raise ManagedPipelineValidationError(
                f'Step "{step}" cannot save to that folder: {exc}'
            ) from exc
