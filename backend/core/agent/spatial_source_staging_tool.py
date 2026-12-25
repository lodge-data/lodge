"""Attach a governed spatial source file to the active agent sandbox."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import PurePosixPath
from typing import Any

from sqlmodel import select

from backend.core.agent.contracts import Tool
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.project_capabilities import require_project_capabilities
from backend.core.agent.provenance import provenance_marker, record_agent_action
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_project_export_controls,
)
from backend.core.spatial.site_model_scope import visible_site_model_query
from backend.models.automation import AgentProjectAsset
from backend.models.communications.conversations import Conversation
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind


class StageSpatialModelSourceTool(Tool):
    """Make an existing scan blob available to the next shell invocation."""

    def __init__(
        self,
        session_factory: Any,
        project_id: uuid.UUID,
        *,
        user_id: uuid.UUID,
        auth_user: Any | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "stage_spatial_model_source"

    def search_hint(self) -> str:
        return "stage download spatial scan source GLB into shell sandbox inputs"

    def is_read_only(self) -> bool:
        return False

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        return "asset_write"

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview:
        model_id = str(tool_input.get("site_model_id") or "(missing)")
        return ToolPreview(
            summary="Attach a spatial scan source to this agent conversation",
            subject=f"site-model:{model_id}",
            details=[("site model", model_id), ("destination", "next shell inputs/")],
            reversible=True,
        )

    def schema(self) -> dict[str, Any]:
        return {
            "name": self.name(),
            "description": (
                "Attach the exact source GLB for a governed spatial model to the active "
                "conversation. The next execute_shell or run_python call stages the complete "
                "blob under inputs/<filename>; use this before scan-space fitting, triangle "
                "segmentation, collision validation, or bidirectional CAD evaluation. This "
                "does not duplicate or modify the source File asset."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "site_model_id": {"type": "string", "format": "uuid"},
                },
                "required": ["site_model_id"],
                "additionalProperties": False,
            },
        }

    async def execute(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(self._run, tool_input)
        except Exception as exc:  # noqa: BLE001 - tool failures are operator-facing
            return {"ok": False, "error": str(exc)}

    def _run(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        context = self._invocation_context
        if context is None or context.conversation_id is None:
            raise ValueError("spatial source staging requires an active conversation")
        model_id = uuid.UUID(str(tool_input.get("site_model_id")))
        actor = self._auth_user or self._user_id
        with self._session_factory() as session:
            require_project_capabilities(
                session,
                self._project_id,
                self._auth_user,
                "ontology.data.read",
                action="stage spatial model source",
            )
            verify_project_export_controls(
                session,
                self._project_id,
                user=actor,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            model = session.exec(visible_site_model_query(model_id)).first()
            if model is None or model.project_id != self._project_id or model.status != "ready":
                raise ValueError("site model is not a ready model in this project")
            source = session.get(FileAsset, model.source_file_id)
            if source is None or source.deleted_at is not None or not source.blob_key:
                raise ValueError("site model source is unavailable")
            conversation = session.get(Conversation, context.conversation_id)
            project = session.get(Project, self._project_id)
            if conversation is None or conversation.project_id != self._project_id:
                raise ValueError("active conversation is not in this project")
            if project is None or source.project_id != self._project_id:
                raise ValueError("spatial source is not in this project")

            attached = session.exec(
                select(AgentProjectAsset)
                .where(AgentProjectAsset.project_id == self._project_id)
                .where(AgentProjectAsset.conversation_id == conversation.id)
                .where(AgentProjectAsset.asset_kind == AssetKind.FILE.value)
                .where(AgentProjectAsset.asset_id == source.id)
            ).first()
            metadata = {
                "source": "spatial_model_source",
                "role": "spatial_scan_source",
                "site_model_id": str(model.id),
                "filename": source.filename,
                "content_type": source.content_type,
                "size_bytes": source.size_bytes,
            }
            if attached is None:
                attached = AgentProjectAsset(
                    tenant_id=project.tenant_id,
                    project_id=self._project_id,
                    conversation_id=conversation.id,
                    asset_kind=AssetKind.FILE.value,
                    asset_id=source.id,
                    display_name=model.name,
                    summary=f"Exact source scan for {model.name}",
                    metadata_json=metadata,
                    created_by=self._user_id,
                )
            else:
                attached.display_name = model.name
                attached.summary = f"Exact source scan for {model.name}"
                attached.metadata_json = metadata
            session.add(attached)
            provenance_records = int(
                record_agent_action(
                    session,
                    context=context,
                    target_kind=AssetKind.FILE,
                    target_id=source.id,
                    action="stage_spatial_model_source",
                    tenant_id=project.tenant_id,
                    user_id=self._user_id,
                    target_locator={"surface": "original_blob"},
                    extra={"site_model_id": str(model.id)},
                )
            )
            result = {
                "ok": True,
                "site_model_id": str(model.id),
                "source_ref": {"kind": "file", "id": str(source.id)},
                "filename": PurePosixPath(source.filename or f"{model.id}.glb").name,
                "size_bytes": source.size_bytes,
            }
            session.commit()

        result["staged_path"] = f"inputs/{result['filename']}"
        result["available_on_next_shell_call"] = True
        return provenance_marker(result, records=provenance_records)


__all__ = ["StageSpatialModelSourceTool"]
