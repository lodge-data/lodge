"""Register the agent's ontology read and governed write tools."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func
from sqlmodel import select

from backend.core.agent.entity_source_tools import (
    AttachEntitySourcesTool,
    ExtractEntitySourceFactsTool,
)
from backend.core.agent.materialize_tool import MaterializeOntologyRecordsTool
from backend.core.agent.network_traversal import TraverseOntologyTool
from backend.core.agent.ontology_correction_tool import CorrectOntologyRecordsTool
from backend.core.agent.ontology_operation_control_tool import (
    ControlOntologyOperationTool,
)
from backend.core.agent.ontology_operation_tools import (
    ProposeOntologyOperationTool,
)
from backend.core.agent.ontology_query_tool import QueryOntologyTool
from backend.core.agent.record_setup import LoadRecordsTool
from backend.core.agent.registry import ToolRegistry
from backend.core.agent.resolution_name_rule_tools import (
    ApplyResolutionNameRulesTool,
    ResolutionNameRuleReportTool,
)
from backend.core.agent.spatial_inspection_tool import (
    InspectSpatialModelTool,
    ListSpatialModelsTool,
)
from backend.core.agent.spatial_reconstruction_tool import RefineSpatialReconstructionTool
from backend.core.agent.spatial_source_staging_tool import StageSpatialModelSourceTool
from backend.core.auth.base import AuthUser
from backend.models.knowledge.entities import Entity


def register_ontology_tools(
    registry: ToolRegistry,
    *,
    session_factory: Any,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    auth_user: AuthUser | None,
    conversation_id: uuid.UUID | None = None,
) -> int:
    """Register ontology capabilities and return the project's entity count."""
    with session_factory() as session:
        entity_count = session.exec(
            select(func.count()).select_from(Entity).where(Entity.project_id == project_id)
        ).one()

    if entity_count > 0:
        # Name rules only mean something once there is a graph to resolve, and
        # the report is empty without one.
        registry.register_query(
            ResolutionNameRuleReportTool(session_factory, project_id, auth_user=auth_user)
        )
        registry.register_query(
            ApplyResolutionNameRulesTool(
                session_factory,
                project_id,
                user_id=user_id,
                auth_user=auth_user,
            )
        )
    for operation_tool_type in (
        ProposeOntologyOperationTool,
        ControlOntologyOperationTool,
    ):
        registry.register_query(
            operation_tool_type(
                session_factory,
                project_id,
                user_id=user_id,
                auth_user=auth_user,
            )
        )
    for query_tool_type in (QueryOntologyTool, TraverseOntologyTool):
        registry.register_query(
            query_tool_type(
                session_factory,
                project_id,
                user_id=user_id,
                auth_user=auth_user,
            )
        )

    registry.register_query(
        LoadRecordsTool(
            session_factory,
            project_id,
            conversation_id=conversation_id,
            user_id=user_id,
            auth_user=auth_user,
        )
    )

    # These write tools must also be available for an empty graph so the
    # agent can materialize researched records or correct records by stable ID.
    registry.register_query(
        MaterializeOntologyRecordsTool(
            session_factory,
            project_id,
            user_id=user_id,
            auth_user=auth_user,
        )
    )
    registry.register_query(
        CorrectOntologyRecordsTool(
            session_factory,
            project_id,
            user_id=user_id,
            auth_user=auth_user,
        )
    )
    registry.register_query(
        AttachEntitySourcesTool(
            session_factory,
            project_id,
            user_id=user_id,
            auth_user=auth_user,
        )
    )
    registry.register_query(
        ExtractEntitySourceFactsTool(
            session_factory,
            project_id,
            user_id=user_id,
            auth_user=auth_user,
        )
    )
    registry.register_query(
        ListSpatialModelsTool(
            session_factory,
            project_id,
            auth_user=auth_user,
        )
    )
    registry.register_query(
        InspectSpatialModelTool(
            session_factory,
            project_id,
            auth_user=auth_user,
        )
    )
    registry.register_query(
        StageSpatialModelSourceTool(
            session_factory,
            project_id,
            user_id=user_id,
            auth_user=auth_user,
        )
    )
    registry.register_query(
        RefineSpatialReconstructionTool(
            session_factory,
            project_id,
            user_id=user_id,
            auth_user=auth_user,
        )
    )
    return entity_count


__all__ = ["register_ontology_tools"]
