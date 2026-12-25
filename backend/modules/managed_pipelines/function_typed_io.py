"""Typed IO declarations for generated function nodes."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlmodel import Session

from backend.models.automation import Function
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.typed_io.common import PRIMITIVE_ASSET_BUNDLE, DeclaredAsset


def declared_function_output(
    session: Session,
    function_id: uuid.UUID | None,
    project: Project,
) -> DeclaredAsset:
    function = _get_function(session, function_id, project)
    outputs = function.output_schema if function is not None else []
    if len(outputs) == 1 and isinstance(outputs[0], dict):
        return DeclaredAsset(
            asset_kind=str(outputs[0].get("asset_kind") or PRIMITIVE_ASSET_BUNDLE),
            asset_id=None,
            display_name=function.name if function is not None else "Function output",
            role=str(outputs[0].get("role") or "function_output"),
        )
    return DeclaredAsset(
        asset_kind=PRIMITIVE_ASSET_BUNDLE,
        asset_id=None,
        display_name=function.name if function is not None else "Function outputs",
    )


def declared_function_inputs(
    session: Session,
    function_id: uuid.UUID | None,
    project: Project,
) -> list[DeclaredAsset]:
    function = _get_function(session, function_id, project)
    declared: list[DeclaredAsset] = []
    for entry in function.input_schema if function is not None else []:
        if not isinstance(entry, dict):
            continue
        declared.append(_declared_input(entry))
    if declared:
        return declared
    return [
        DeclaredAsset(
            asset_kind=PRIMITIVE_ASSET_BUNDLE,
            asset_id=None,
            display_name="Upstream assets",
        )
    ]


def _get_function(
    session: Session,
    function_id: uuid.UUID | None,
    project: Project,
) -> Optional[Function]:
    if function_id is None:
        return None
    row = session.get(Function, function_id)
    if row is None or row.project_id != project.id:
        return None
    return row


def _declared_input(entry: dict[str, Any]) -> DeclaredAsset:
    return DeclaredAsset(
        asset_kind=str(entry.get("asset_kind") or PRIMITIVE_ASSET_BUNDLE),
        asset_id=None,
        display_name=str(entry.get("label") or entry.get("name") or "Input"),
        role=str(entry.get("name") or entry.get("role") or "function_input"),
    )
