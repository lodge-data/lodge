"""Network workspace update tool for managed pipeline agent tasks."""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.agent.contracts import Tool
from backend.models.assets.edges import EMITTER_KIND_AGENT, EmitterEnvelope
from backend.models.assets.provenance_operations import ORIGIN_AI_CREATED
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.workspaces.network import NetworkWorkspace
from backend.models.workspaces.network_entities import NetworkWorkspaceEntity
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle_events import publish_asset_created
from backend.modules.lineage import record_edge
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.provenance.mutation_gateway import record_asset_state_write

MAX_NETWORK_UPDATE_ITEMS = 500
MAX_WORKSPACE_NAME_LENGTH = 256


class AgentTaskNetworkUpdateTool(Tool):
    """Pin verified project entities into an entities-backed network workspace."""

    def __init__(
        self,
        session_factory,
        *,
        project_id: uuid.UUID,
        user_id: uuid.UUID,
        run_node_id: uuid.UUID,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._run_node_id = run_node_id

    def name(self) -> str:
        return "update_network_workspace"

    def schema(self) -> dict[str, Any]:
        return {
            "name": self.name(),
            "description": (
                "Persist a managed pipeline update to a Lodge network workspace by "
                "pinning existing project entity IDs. Use query_project_sql first to "
                "resolve entity IDs. Do not invent entities; unresolved labels are "
                "reported and skipped."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "workspace_name": {
                        "type": "string",
                        "description": "Network workspace name to create or reuse.",
                    },
                    "summary": {
                        "type": "string",
                        "description": "Short audit summary of why these entities were pinned.",
                    },
                    "entity_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Existing Lodge entity UUIDs to pin.",
                    },
                    "entity_labels": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Optional labels to resolve exactly against canonical_name when "
                            "an entity ID is not available."
                        ),
                    },
                    "source": {
                        "type": "string",
                        "description": "Optional source note, such as the manifest filename.",
                    },
                },
                "additionalProperties": False,
            },
        }

    async def execute(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        workspace_name = str(
            tool_input.get("workspace_name") or "Project evidence network updates"
        ).strip()[:MAX_WORKSPACE_NAME_LENGTH]
        if not workspace_name:
            workspace_name = "Project evidence network updates"
        summary = str(tool_input.get("summary") or "").strip()
        source = str(tool_input.get("source") or "").strip()
        raw_entity_ids = tool_input.get("entity_ids") or []
        raw_entity_labels = tool_input.get("entity_labels") or []
        if not isinstance(raw_entity_ids, list):
            return _error("entity_ids must be a list")
        if not isinstance(raw_entity_labels, list):
            return _error("entity_labels must be a list")
        if len(raw_entity_ids) > MAX_NETWORK_UPDATE_ITEMS:
            return _error(f"entity_ids cannot exceed {MAX_NETWORK_UPDATE_ITEMS} items")
        if len(raw_entity_labels) > MAX_NETWORK_UPDATE_ITEMS:
            return _error(f"entity_labels cannot exceed {MAX_NETWORK_UPDATE_ITEMS} items")

        with self._session_factory() as session:
            project = session.get(Project, self._project_id)
            if project is None:
                return _error("Project not found")
            if project.tenant_id is None:
                return _error("Project tenant scope is required to update a network workspace")
            entities, invalid_entity_ids = _load_entities_by_id(
                session,
                project=project,
                raw_entity_ids=raw_entity_ids,
            )
            label_entities, unresolved_labels = _load_entities_by_label(
                session,
                project=project,
                raw_labels=raw_entity_labels,
                existing_ids={entity.id for entity in entities},
            )
            entities.extend(label_entities)
            if not entities:
                return {
                    "render_hint": "network_workspace_update",
                    "updated": False,
                    "message": (
                        "No existing project entities were resolved; "
                        "network workspace was not updated."
                    ),
                    "invalid_entity_ids": invalid_entity_ids,
                    "unresolved_labels": unresolved_labels,
                }

            emitter = EmitterEnvelope(
                emitter_kind=EMITTER_KIND_AGENT,
                user_id=self._user_id,
                tool_name=self.name(),
                run_id=self._run_node_id,
            )
            workspace, created = _get_or_create_workspace(
                session,
                project=project,
                workspace_name=workspace_name,
                summary=summary,
                emitter=emitter,
                user_id=self._user_id,
                run_node_id=self._run_node_id,
            )
            pinned: list[dict[str, Any]] = []
            already_pinned: list[dict[str, Any]] = []
            for entity in entities:
                existing = session.exec(
                    select(NetworkWorkspaceEntity).where(
                        NetworkWorkspaceEntity.tenant_id == project.tenant_id,
                        NetworkWorkspaceEntity.workspace_id == workspace.id,
                        NetworkWorkspaceEntity.entity_id == entity.id,
                    )
                ).first()
                if existing is not None:
                    already_pinned.append(_entity_summary(entity))
                    continue
                pin = NetworkWorkspaceEntity(
                    tenant_id=project.tenant_id,
                    workspace_id=workspace.id,
                    entity_id=entity.id,
                    created_by=self._user_id,
                )
                session.add(pin)
                session.flush()
                record_edge(
                    session,
                    upstream_kind=AssetKind.ENTITY,
                    upstream_id=entity.id,
                    downstream_kind=AssetKind.NETWORK_WORKSPACE,
                    downstream_id=workspace.id,
                    edge_type="placed_on",
                    tenant_id=project.tenant_id,
                    created_by=self._user_id,
                    edge_metadata={
                        "pin_id": str(pin.id),
                        "entity_id": str(entity.id),
                        "source": source or None,
                        "summary": summary or None,
                        "managed_pipeline_run_node_id": str(self._run_node_id),
                    },
                    downstream_locator={
                        "pin_id": str(pin.id),
                        "entity_id": str(entity.id),
                    },
                    emitter=emitter,
                )
                pinned.append(_entity_summary(entity))
            workspace.settings_json = {
                **(workspace.settings_json or {}),
                "last_agent_update": {
                    "summary": summary,
                    "source": source,
                    "run_node_id": str(self._run_node_id),
                    "pinned_count": len(pinned),
                    "resolved_count": len(entities),
                    "unresolved_labels": unresolved_labels,
                },
                "highlight_entity_ids": [str(entity.id) for entity in entities],
            }
            record_asset_state_write(
                session,
                target_kind=AssetKind.NETWORK_WORKSPACE,
                target_id=workspace.id,
                project_id=project.id,
                tenant_id=project.tenant_id,
                actor_id=self._user_id,
                operation_type="agent_network_update",
                tool_name=self.name(),
                unit_key="asset:network_workspace_state",
                locator={},
                origin_class=ORIGIN_AI_CREATED,
                emitter=emitter,
                metadata_json={
                    "summary": summary,
                    "source": source,
                    "run_node_id": str(self._run_node_id),
                    "pinned_count": len(pinned),
                    "already_pinned_count": len(already_pinned),
                },
            )
            session.add(workspace)
            session.commit()
            return {
                "render_hint": "network_workspace_update",
                "updated": True,
                "workspace_id": str(workspace.id),
                "workspace_name": workspace.name,
                "created_workspace": created,
                "pinned": pinned,
                "already_pinned": already_pinned,
                "invalid_entity_ids": invalid_entity_ids,
                "unresolved_labels": unresolved_labels,
                "message": (
                    f"Updated network workspace '{workspace.name}' with "
                    f"{len(pinned)} new pinned entit"
                    f"{'y' if len(pinned) == 1 else 'ies'}."
                ),
            }


def _get_or_create_workspace(
    session: Session,
    *,
    project: Project,
    workspace_name: str,
    summary: str,
    emitter: EmitterEnvelope,
    user_id: uuid.UUID,
    run_node_id: uuid.UUID,
) -> tuple[NetworkWorkspace, bool]:
    existing = session.exec(
        select(NetworkWorkspace)
        .where(NetworkWorkspace.project_id == project.id)
        .where(NetworkWorkspace.tenant_id == project.tenant_id)
        .where(NetworkWorkspace.source_type == "entities")
        .where(func.lower(NetworkWorkspace.name) == workspace_name.lower())
        .where(col(NetworkWorkspace.archived_at).is_(None))
        .order_by(col(NetworkWorkspace.updated_at).desc())
    ).first()
    if existing is not None:
        # The lookup is by name, so inside a branch it resolves through the
        # read overlay to Main's workspace. Pinning entities onto that row and
        # rewriting its settings_json is rejected at flush, which failed the
        # whole automation run. Fork into the branch first, exactly as the
        # network workspace update route does.
        return (
            ensure_working_copy(
                session,
                existing,
                resource_kind=AssetKind.NETWORK_WORKSPACE.value,
                display_name=existing.name,
                actor_id=user_id,
            ),
            False,
        )

    workspace_id = uuid.uuid4()
    record_asset_state_write(
        session,
        target_kind=AssetKind.NETWORK_WORKSPACE,
        target_id=workspace_id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=user_id,
        operation_type="agent_create_network_workspace",
        tool_name="update_network_workspace",
        unit_key="asset:whole",
        locator={},
        origin_class=ORIGIN_AI_CREATED,
        emitter=emitter,
        metadata_json={"summary": summary, "run_node_id": str(run_node_id)},
    )
    workspace = NetworkWorkspace(
        id=workspace_id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        name=workspace_name,
        description=summary or "Network workspace updated by a managed pipeline.",
        source_type="entities",
        settings_json={},
    )
    session.add(workspace)
    session.flush()
    publish_asset_created(
        session,
        asset_kind=AssetKind.NETWORK_WORKSPACE,
        asset_id=workspace.id,
        project_id=workspace.project_id,
        tenant_id=project.tenant_id,
        actor_id=user_id,
        payload={"name": workspace.name, "source_type": workspace.source_type},
    )
    return workspace, True


def _load_entities_by_id(
    session: Session,
    *,
    project: Project,
    raw_entity_ids: list[Any],
) -> tuple[list[Entity], list[str]]:
    entities: list[Entity] = []
    invalid: list[str] = []
    seen: set[uuid.UUID] = set()
    for raw in raw_entity_ids:
        try:
            entity_id = uuid.UUID(str(raw))
        except (TypeError, ValueError):
            invalid.append(str(raw))
            continue
        if entity_id in seen:
            continue
        seen.add(entity_id)
        entity = session.get(Entity, entity_id)
        if (
            entity is None
            or entity.project_id != project.id
            or entity.tenant_id != project.tenant_id
            or entity.archived_at is not None
        ):
            invalid.append(str(entity_id))
            continue
        entities.append(entity)
    return entities, invalid


def _load_entities_by_label(
    session: Session,
    *,
    project: Project,
    raw_labels: list[Any],
    existing_ids: set[uuid.UUID],
) -> tuple[list[Entity], list[str]]:
    entities: list[Entity] = []
    unresolved: list[str] = []
    for raw in raw_labels:
        label = _normalize_label(str(raw or ""))
        if not label:
            continue
        matches = list(
            session.exec(
                select(Entity)
                .where(Entity.project_id == project.id)
                .where(Entity.tenant_id == project.tenant_id)
                .where(col(Entity.archived_at).is_(None))
                .where(func.lower(func.trim(Entity.canonical_name)) == label)
                .order_by(col(Entity.mention_count).desc(), col(Entity.updated_at).desc())
                .limit(2)
            ).all()
        )
        if len(matches) != 1:
            unresolved.append(str(raw))
            continue
        entity = matches[0]
        if entity.id in existing_ids:
            continue
        existing_ids.add(entity.id)
        entities.append(entity)
    return entities, unresolved


def _normalize_label(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip()).lower()


def _entity_summary(entity: Entity) -> dict[str, Any]:
    return {
        "entity_id": str(entity.id),
        "label": entity.canonical_name,
        "entity_type": entity.entity_type,
        "mention_count": entity.mention_count,
    }


def _error(message: str) -> dict[str, Any]:
    return {
        "render_hint": "network_workspace_update",
        "updated": False,
        "message": message,
        "error": message,
    }
