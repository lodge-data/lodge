"""Reusable managed-pipeline output preparation for partial runs."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from typing import Any

from sqlmodel import Session

from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineRunNode


def prepare_reused_output_assets(
    session: Session,
    reused: ManagedPipelineRunNode,
    run: ManagedPipelineRun,
    *,
    now: datetime,
) -> list[dict[str, Any]]:
    """Copy immutable output references within the selected branch."""

    del session, run, now
    return deepcopy(reused.output_assets or [])


__all__ = ["prepare_reused_output_assets"]
