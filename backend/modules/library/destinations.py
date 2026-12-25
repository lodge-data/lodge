"""Where deferred and automated work places the assets it creates.

Automation lands in its step's output folder when the step names one, else in
its pipeline's output folder, beside the pipeline unless the pipeline names a
shared folder, and never in My files. A person's deferred upload carries the
destination its request chose.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.middleware.library_context import (
    DeferredDestination,
    capture_destination,
    deferred_destination_scope,
    get_library_folder,
    library_destination_scope,
    library_folder_scope,
)
from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.assets.folders import AssetFolder
from backend.models.pipelines.runs import ManagedPipelineRun

_SHARED_FOLDER = (
    "f.trashed_at IS NULL AND f.owner_user_id IS NULL "
    "AND f.kind NOT IN ('former_members', 'former_member')"
)


# The shared folder a placement sits in. A branch working copy is placed under
# its logical asset, so the copy's id is mapped to that first.
_PLACED_IN_SHARED_FOLDER = (
    "SELECT p.folder_id FROM asset_folder_placements p "
    "JOIN asset_folders f ON f.id = p.folder_id "
    "WHERE p.project_id = :project AND p.asset_kind = :kind "
    "AND p.logical_asset_id = coalesce(("
    "SELECT c.logical_resource_id FROM project_branch_changes c "
    "WHERE c.project_id = :project AND c.resource_kind = :kind "
    "AND c.resource_id = :asset LIMIT 1), :asset) "
    f"AND p.trashed_at IS NULL AND {_SHARED_FOLDER}"
)


def automation_folder(
    session: Session, project_id: uuid.UUID, kind: str, asset_id: uuid.UUID
) -> uuid.UUID | None:
    """The shared folder holding ``asset_id``; None (the root) for a private or departed tree."""
    return session.execute(
        text(_PLACED_IN_SHARED_FOLDER),
        {"project": project_id, "kind": kind, "asset": asset_id},
    ).scalar()


def usable_output_folder(folder: AssetFolder | None, project_id: uuid.UUID) -> bool:
    """Whether automation may write to ``folder``: shared, live and in the project."""
    return (
        folder is not None
        and folder.project_id == project_id
        and folder.trashed_at is None
        and folder.owner_user_id is None
        and folder.kind not in ("former_members", "former_member")
    )


# Where a pipeline's outputs land: its chosen folder, else the folder holding
# it. A chosen folder that was trashed or made private since falls back to the
# pipeline's own folder, which the pipeline settings show as the destination.
_PIPELINE_FOLDER = (
    "coalesce(("
    "SELECT f.id FROM managed_pipeline_definitions d "
    "JOIN asset_folders f ON f.id = d.output_folder_id "
    "WHERE d.id = :asset AND d.project_id = :project AND f.project_id = :project "
    f"AND {_SHARED_FOLDER}), ({_PLACED_IN_SHARED_FOLDER}))"
)

# A step's own folder, read from the definition's own node rows. The value is
# cast only when it has the shape of a uuid, so a malformed one reads as unset.
_STEP_FOLDER_ID = (
    "CASE WHEN n.config->>'output_folder_id' ~* "
    "'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' "
    "THEN (n.config->>'output_folder_id')::uuid END"
)
_DEFINITION_NODES = (
    "managed_pipeline_definitions d JOIN managed_pipeline_nodes n "
    "ON n.definition_id = d.id AND "
    + same_scope_sql(
        "n.project_branch_id",
        "d.project_branch_id",
        left_table="managed_pipeline_nodes",
        right_table="managed_pipeline_definitions",
    )
)


def _pipeline_params(project_id: uuid.UUID, definition_id: uuid.UUID) -> dict[str, object]:
    return {"project": project_id, "kind": "workflow_automation", "asset": definition_id}


def pipeline_output_folder(
    session: Session, project_id: uuid.UUID, definition_id: uuid.UUID
) -> uuid.UUID | None:
    """Where a pipeline's outputs land: its chosen folder, else the folder holding it.

    One statement, because every pipeline run and connector sync resolves it.
    """
    return session.execute(
        text(f"SELECT {_PIPELINE_FOLDER}"), _pipeline_params(project_id, definition_id)
    ).scalar()


def step_output_folder(
    session: Session, project_id: uuid.UUID, definition_id: uuid.UUID, node_key: str
) -> uuid.UUID | None:
    """Where one step's new outputs land: its chosen folder, else the pipeline's destination.

    A step folder that was trashed or made private since falls back to the
    pipeline's destination, the same rule the pipeline folder follows.
    """
    return session.execute(
        text(
            "SELECT coalesce(("
            f"SELECT f.id FROM {_DEFINITION_NODES} "
            f"JOIN asset_folders f ON f.id = {_STEP_FOLDER_ID} "
            "WHERE d.id = :asset AND d.project_id = :project AND n.node_key = :node "
            f"AND f.project_id = :project AND {_SHARED_FOLDER}), {_PIPELINE_FOLDER})"
        ),
        {**_pipeline_params(project_id, definition_id), "node": node_key},
    ).scalar()


@dataclass(frozen=True)
class StepPlacement:
    """Where one step's new outputs land, and whether the step chose that folder."""

    chosen_folder_id: uuid.UUID | None
    folder_id: uuid.UUID | None
    folder_name: str | None
    inherited: bool


def step_placements(
    session: Session, project_id: uuid.UUID, definition_id: uuid.UUID
) -> dict[str, StepPlacement]:
    """Every step's resolved destination in one statement, keyed by node key."""
    rows = session.execute(
        text(
            f"WITH pipeline AS (SELECT {_PIPELINE_FOLDER} AS id) "
            f"SELECT n.node_key, {_STEP_FOLDER_ID} AS chosen, f.id AS step_id, "
            "f.name AS step_name, p.id AS pipeline_id, pf.name AS pipeline_name "
            f"FROM {_DEFINITION_NODES} CROSS JOIN pipeline p "
            f"LEFT JOIN asset_folders f ON f.id = {_STEP_FOLDER_ID} "
            f"AND f.project_id = :project AND {_SHARED_FOLDER} "
            "LEFT JOIN asset_folders pf ON pf.id = p.id "
            "WHERE d.id = :asset AND d.project_id = :project"
        ),
        _pipeline_params(project_id, definition_id),
    ).all()
    return {
        row.node_key: StepPlacement(
            chosen_folder_id=row.chosen,
            folder_id=row.pipeline_id if row.step_id is None else row.step_id,
            folder_name=row.pipeline_name if row.step_id is None else row.step_name,
            inherited=row.step_id is None,
        )
        for row in rows
    }


def require_output_folder(session: Session, project_id: uuid.UUID, folder_id: uuid.UUID) -> None:
    """Refuse an output folder the caller cannot see or automation cannot use."""
    # Read under the caller's row policies: a folder they cannot see is absent.
    folder = session.get(AssetFolder, folder_id)
    if folder is None or folder.project_id != project_id or folder.trashed_at is not None:
        raise DestinationUnavailable("Destination folder not found")
    if not usable_output_folder(folder, project_id):
        raise DestinationUnavailable(
            "Pipeline outputs are shared with the project, so choose a folder outside My files"
        )


@contextmanager
def pipeline_destination(
    session: Session, project_id: uuid.UUID, definition_id: uuid.UUID
) -> Iterator[None]:
    """Run pipeline work so its outputs land in the pipeline's output folder, never in My files."""
    folder = pipeline_output_folder(session, project_id, definition_id)
    with library_folder_scope(folder), library_destination_scope("shared"):
        yield


@contextmanager
def step_destination(
    session: Session, project_id: uuid.UUID, definition_id: uuid.UUID, node_key: str
) -> Iterator[None]:
    """Run one step so its new outputs land in the step's folder, else the pipeline's."""
    folder = step_output_folder(session, project_id, definition_id, node_key)
    with library_folder_scope(folder), library_destination_scope("shared"):
        yield


@contextmanager
def beside_pipeline(
    session: Session, project_id: uuid.UUID, definition_id: uuid.UUID
) -> Iterator[None]:
    """Create a pipeline's own parts in the folder holding it, unless the request named one."""
    if get_library_folder() is not None:
        yield
        return
    folder = automation_folder(session, project_id, "workflow_automation", definition_id)
    with library_folder_scope(folder), library_destination_scope("shared"):
        yield


@contextmanager
def connector_destination(
    session_factory: Callable[[], Session], project_id: uuid.UUID, dispatch_context: dict | None
) -> Iterator[None]:
    """Restore the saved pipeline's destination in the separate connector worker.

    Resolve placement when execution starts, so a pipeline moved since enqueue
    uses its current folder. Do not hold a database connection during ingestion.
    Older jobs without a pipeline run use the shared root, and older jobs that
    did not record their step use the pipeline's destination.
    """
    folder = None
    if dispatch_context and dispatch_context.get("source") == "managed_pipeline":
        run_id = uuid.UUID(dispatch_context["pipeline_run_id"])
        node_key = dispatch_context.get("pipeline_node_key")
        with session_factory() as session:
            run = session.get(ManagedPipelineRun, run_id)
            if run is None or run.project_id != project_id:
                raise DestinationUnavailable("Connector pipeline run not found")
            folder = (
                step_output_folder(session, project_id, run.definition_id, node_key)
                if node_key
                else pipeline_output_folder(session, project_id, run.definition_id)
            )
    with deferred_destination_scope(DeferredDestination(folder, None)):
        yield


class DestinationUnavailable(LookupError):
    """The request named a Library folder the caller cannot use."""


def capture_request_destination(
    session: Session, project_id: uuid.UUID, user: AuthUser
) -> DeferredDestination:
    """Check and capture where a request's deferred upload should be placed.

    The worker that creates the asset runs as system work, so the folder is
    checked here, under the caller's own row policies.
    """
    person = uuid.UUID(user.user_id) if user.principal_kind == "user" else None
    destination = capture_destination(person)
    if destination.folder_id is not None:
        folder = session.get(AssetFolder, destination.folder_id)
        if folder is None or folder.project_id != project_id or folder.trashed_at is not None:
            raise DestinationUnavailable("Destination folder not found")
    return destination
