"""The Ontology Studio's Operate surfaces: the derived model and the runtime.

These two endpoints came from the retired Operations workspace router. They
read the same definition tables the rest of the Studio writes -- the model is
entity types, relationship types, and operation types projected as a graph,
and the runtime is the live objects of those types with their lifecycle state.

They live beside ``ontology.py`` rather than inside it because the derived
model needs a dozen response schemas of its own, and the workspace router is
already at its length budget.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.workspaces.ontology import get_workspace_row
from backend.core.auth.base import AuthUser
from backend.modules.ontology.entity_types import list_type_definitions
from backend.modules.ontology.operations.model_view import load_operational_model
from backend.modules.ontology.operations.runtime_models import OperationsRuntimeRead
from backend.modules.ontology.operations.runtime_view import build_operations_runtime

router = APIRouter(prefix="/ontology-workspaces", tags=["ontology-workspaces"])


class StatePill(BaseModel):
    name: str
    display_name: str
    color: Optional[str] = None
    terminal: bool = False


class ObjectNode(BaseModel):
    name: str
    display_name: str
    stratum: str
    enabled: bool
    states: list[StatePill]


class WorldNode(BaseModel):
    name: str
    display_name: str
    stratum: str
    states: list[StatePill]


class ResolvedTarget(BaseModel):
    ref: str
    entity_type: Optional[str]
    stratum: Optional[str]
    is_operational: bool


class ModelEffect(BaseModel):
    verb: str
    ref: str
    target: ResolvedTarget
    state: Optional[str] = None
    relationship_type: Optional[str] = None
    from_target: Optional[ResolvedTarget] = None
    to_target: Optional[ResolvedTarget] = None


class ActionNode(BaseModel):
    id: uuid.UUID
    name: str
    display_name: str
    description: Optional[str]
    target_entity_type: str
    parameter_schema: dict[str, Any]
    allowed_source_states: list[str]
    resulting_state: Optional[str]
    approval_policy: dict[str, Any]
    side_effect_kind: str
    execution_adapter: str
    adapter_config: dict[str, Any]
    effect_schema: dict[str, Any]
    status: str
    requires_approval: bool
    effects: list[ModelEffect]


class ModelEdge(BaseModel):
    id: str
    kind: str
    source: str
    target: str
    verbs: list[str]
    states: list[str]
    relationship_types: list[str]
    label: str


class OperationalModelRead(BaseModel):
    objects: list[ObjectNode]
    world_types: list[WorldNode]
    actions: list[ActionNode]
    edges: list[ModelEdge]


@router.get("/{workspace_id}/model", response_model=OperationalModelRead)
def get_ontology_workspace_model(
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> OperationalModelRead:
    with get_session() as session:
        row = get_workspace_row(session, workspace_id, user, "operation.type.read")
        # Returns operation types as well as runs, so it needs both reads. A
        # caller denied operation.type.read must not be able to ask a different
        # route for the same content.
        verify_project_capability(session, row.project_id, user, "operation.type.read")
        verify_project_capability(session, row.project_id, user, "operation.run.read")
        project = verify_project_access(session, row.project_id, user)
        verify_project_export_controls(
            session,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        return OperationalModelRead.model_validate(load_operational_model(session, project))


@router.get("/{workspace_id}/runtime", response_model=OperationsRuntimeRead)
def get_ontology_workspace_runtime(
    workspace_id: uuid.UUID,
    entity_type: Optional[str] = Query(default=None),
    query: Optional[str] = Query(default=None, max_length=200),
    limit: int = Query(default=200, ge=1, le=500),
    user: AuthUser = Depends(get_current_user),
) -> OperationsRuntimeRead:
    with get_session() as session:
        row = get_workspace_row(session, workspace_id, user, "operation.type.read")
        # Returns operation types as well as runs, so it needs both reads. A
        # caller denied operation.type.read must not be able to ask a different
        # route for the same content.
        verify_project_capability(session, row.project_id, user, "operation.type.read")
        verify_project_capability(session, row.project_id, user, "operation.run.read")
        project = verify_project_access(session, row.project_id, user)
        verify_project_export_controls(
            session,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        entity_types = list_type_definitions(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
        )
        result = build_operations_runtime(
            session,
            project=project,
            entity_types=entity_types,
            entity_type=entity_type,
            search_query=query,
            limit=limit,
        )
        return result
