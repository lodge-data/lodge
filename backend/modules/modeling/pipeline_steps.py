"""The pipeline Predict steps that run a model, and switching them to an approved version.

Approving a version does not change what any pipeline runs: each ``model_predict`` step names
one version. Switching is a separate, explicit act by someone who may change the pipelines, and
it goes through the ordinary definition update, so it writes a new definition version and leaves
the pipeline's triggers (and their ids, which callers such as upload webhooks hold) untouched.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace

from sqlmodel import Session, col, select

from backend.models.modeling.lifecycle import ModelAsset, ModelVersion
from backend.models.modeling.lifecycle_enums import ModelVersionState
from backend.models.pipelines import ManagedPipelineDefinition, ManagedPipelineNode
from backend.models.pipelines.enums import ManagedPipelineNodeType
from backend.models.pipelines.schemas import ManagedPipelineDefinitionUpdate
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.definitions.service import update_pipeline_definition
from backend.modules.managed_pipelines.definitions.state import (
    definition_nodes,
    rows_to_node_specs,
)
from backend.modules.modeling.errors import ModelAdmissionError


@dataclass(frozen=True)
class PipelineModelStep:
    definition_id: uuid.UUID
    definition_name: str
    node_key: str
    display_name: str | None
    model_version_id: uuid.UUID
    version: int


def _model_versions(session: Session, model: ModelAsset) -> dict[uuid.UUID, ModelVersion]:
    rows = session.exec(
        select(ModelVersion).where(
            ModelVersion.model_id == model.id,
            ModelVersion.project_branch_id == model.project_branch_id,
        )
    ).all()
    return {row.id: row for row in rows}


def _version_id(config: dict) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(config.get("model_version_id")))
    except (TypeError, ValueError):
        return None


def _steps(
    session: Session,
    definitions: list[ManagedPipelineDefinition],
    versions: dict[uuid.UUID, ModelVersion],
) -> list[PipelineModelStep]:
    names = {definition.id: definition.name for definition in definitions}
    if not names:
        return []
    nodes = session.exec(
        select(ManagedPipelineNode)
        .where(
            col(ManagedPipelineNode.definition_id).in_(list(names)),
            ManagedPipelineNode.node_type == ManagedPipelineNodeType.MODEL_PREDICT.value,
        )
        .order_by(col(ManagedPipelineNode.node_key))
    ).all()
    steps = []
    for node in nodes:
        version_id = _version_id(node.config or {})
        version = versions.get(version_id) if version_id is not None else None
        if version is not None:
            steps.append(
                PipelineModelStep(
                    definition_id=node.definition_id,
                    definition_name=names[node.definition_id],
                    node_key=node.node_key,
                    display_name=node.display_name,
                    model_version_id=version.id,
                    version=version.version,
                )
            )
    return steps


def model_pipeline_steps(
    session: Session, *, model: ModelAsset, definitions: list[ManagedPipelineDefinition]
) -> list[PipelineModelStep]:
    """Every Predict step in ``definitions`` that runs a version of ``model``."""

    return _steps(session, definitions, _model_versions(session, model))


def switch_pipeline_steps(
    session: Session,
    *,
    project: Project,
    model: ModelAsset,
    version_id: uuid.UUID,
    definitions: list[ManagedPipelineDefinition],
    actor_id: uuid.UUID,
) -> list[PipelineModelStep]:
    """Point every Predict step of ``model`` in ``definitions`` at the approved ``version_id``.

    A definition whose steps already run that version is left alone, so no empty definition
    version is written. A definition without a step running this model is refused rather than
    silently skipped: the caller named it, so it expected a change there. Returns the steps as
    they now are.
    """

    versions = _model_versions(session, model)
    version = versions.get(version_id)
    if version is None:
        raise ModelAdmissionError(
            "model_version_not_found", "Model version not found", status_code=404
        )
    if version.state != ModelVersionState.APPROVED.value:
        raise ModelAdmissionError(
            "model_version_not_approved",
            "Only an approved version can run in a pipeline. Approve it first.",
            status_code=409,
        )
    steps = _steps(session, definitions, versions)
    for definition in definitions:
        mine = [step for step in steps if step.definition_id == definition.id]
        if not mine:
            raise ModelAdmissionError(
                "pipeline_has_no_model_step",
                f"Pipeline {definition.name!r} has no Predict step that runs this model",
                status_code=409,
            )
        if all(step.model_version_id == version.id for step in mine):
            continue
        keys = {step.node_key for step in mine}
        specs = rows_to_node_specs(definition_nodes(session, definition.id))
        for spec in specs:
            if spec.node_key in keys:
                spec.config = {**(spec.config or {}), "model_version_id": str(version.id)}
        update_pipeline_definition(
            session,
            project=project,
            definition_id=definition.id,
            body=ManagedPipelineDefinitionUpdate(nodes=specs),
            actor_id=actor_id,
        )
    return [replace(step, model_version_id=version.id, version=version.version) for step in steps]


__all__ = ["PipelineModelStep", "model_pipeline_steps", "switch_pipeline_steps"]
