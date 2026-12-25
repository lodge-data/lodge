"""What the model pipeline steps (``model_predict``, ``model_train``) share.

Both admit a model run from a step's configuration: they parse ids, confine the Data Tables they
read to the run's project, tenant and branch, resolve the compute profile the run reserves, and
act as the pipeline's actor for the checks the model-runs API applies.
"""

from __future__ import annotations

import uuid
from typing import Literal

from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.models.modeling.lifecycle import ModelAsset, ModelComputeProfile
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.managed_pipelines.service import (
    ManagedPipelineConflictError,
    ManagedPipelineValidationError,
)
from backend.modules.modeling.contracts import ModelInputBinding
from backend.modules.modeling.runtime_resolution import (
    RuntimeCatalogError,
    resolve_compute_profile,
)


def parse_uuid(value: object, field: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ManagedPipelineValidationError(f"{field} must be a UUID") from exc


def scoped_table(
    session: Session,
    *,
    project: Project,
    raw_id: object,
    field: str,
    project_branch_id: uuid.UUID | None,
    label: str,
) -> DataTable:
    """The Data Table ``raw_id`` names; refused outside this run's project, tenant and branch."""

    table = session.get(DataTable, parse_uuid(raw_id, field))
    if (
        table is None
        or table.project_id != project.id
        or table.tenant_id != project.tenant_id
        or table.project_branch_id != project_branch_id
    ):
        raise ManagedPipelineValidationError(f"{label} {field} Data Table is out of scope")
    if table.live_transaction_id is None:
        raise ManagedPipelineConflictError(f"{label} {field} has no committed transaction")
    return table


def table_binding(
    role: Literal["train", "evaluation", "prediction", "context"], table: DataTable
) -> ModelInputBinding:
    return ModelInputBinding(role=role, table_id=table.id, transaction_id=table.live_transaction_id)


def resolve_step_profile(
    session: Session, *, project: Project, model: ModelAsset, raw_profile_id: object
) -> tuple[uuid.UUID | None, ModelComputeProfile]:
    """The step's profile override (None: the model's default) and the profile it resolves to."""

    override = (
        parse_uuid(raw_profile_id, "compute_profile_id")
        if raw_profile_id not in (None, "")
        else None
    )
    try:
        selection = resolve_compute_profile(session, model=model, override=override)
    except RuntimeCatalogError as exc:
        raise ManagedPipelineValidationError(exc.message) from exc
    profile = session.get(ModelComputeProfile, selection.profile_id)
    if profile is None or profile.tenant_id != project.tenant_id:
        raise ManagedPipelineValidationError("compute profile is missing or out of scope")
    return override, profile


def actor_principal(session: Session, project: Project, actor_id: uuid.UUID | None) -> AuthUser:
    """The pipeline's actor as a principal confined to ``project``, for API permission checks."""

    from backend.modules.managed_pipelines.agent_task_conversation import (
        agent_actor,
        auth_user_for,
    )

    return auth_user_for(agent_actor(session, project, actor_id), project)
