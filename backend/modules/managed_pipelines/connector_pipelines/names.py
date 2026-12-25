"""Naming helpers for pipelines created for a connection."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlmodel import Session

from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.definitions.service import _ensure_unique_name
from backend.modules.managed_pipelines.errors import ManagedPipelineConflictError


def _unique_connector_pipeline_name(
    session: Session,
    *,
    project: Project,
    connector: ConnectorConfig,
    exclude_id: Optional[uuid.UUID] = None,
) -> str:
    base = f"{connector.display_name} pipeline".strip()
    for suffix_number in range(1, 10_000):
        suffix = "" if suffix_number == 1 else f" {suffix_number}"
        candidate = f"{base[: 256 - len(suffix)]}{suffix}"
        try:
            _ensure_unique_name(
                session,
                project=project,
                name=candidate,
                exclude_id=exclude_id,
            )
        except ManagedPipelineConflictError:
            continue
        return candidate
    raise ManagedPipelineConflictError("could not allocate a unique pipeline name")
