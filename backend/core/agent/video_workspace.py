"""Agent query and control tools for time-addressed video workspaces."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from sqlmodel import col, select

from backend.core.agent.asset_access import admitted_agent_page, require_agent_asset
from backend.core.agent.contracts import Tool
from backend.core.agent.loop.model_payload import PageSpec
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.project_capabilities import require_project_capabilities
from backend.core.agent.provenance import emitter_from_invocation
from backend.core.agent.tool_previews import control_preview
from backend.core.auth.base import AuthUser
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.models.assets.provenance_operations import ORIGIN_AI_CREATED
from backend.models.video import VideoAnnotation, VideoAsset, VideoWorkspace
from backend.modules.assets import AssetKind
from backend.modules.assets.video_annotation_links import (
    annotation_exceeds_duration,
    owned_marker_sources,
    validate_annotation_entity_links,
)
from backend.modules.provenance.mutation_gateway import record_asset_state_write


class _VideoWorkspaceTool(Tool):
    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        user_id: uuid.UUID | None,
        fallback_workspace_id: str | None,
        auth_user: AuthUser | None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._fallback_workspace_id = fallback_workspace_id
        self._auth_user = auth_user

    def _workspace_id(self, value: object) -> uuid.UUID:
        raw = value or self._fallback_workspace_id
        if not raw:
            raise ValueError("workspace_id is required")
        try:
            return uuid.UUID(str(raw))
        except (TypeError, ValueError) as exc:
            raise ValueError("workspace_id must be a UUID") from exc

    def _resolve(self, session, workspace_id: uuid.UUID) -> VideoWorkspace:
        row = session.get(VideoWorkspace, workspace_id)
        if row is None or row.project_id != self._project_id or row.archived_at is not None:
            raise ValueError("Video workspace not found")
        require_agent_asset(
            session,
            project_id=self._project_id,
            asset_kind=AssetKind.VIDEO_WORKSPACE,
            asset_id=row.id,
            user=self._auth_user,
            detail="Video workspace not found",
        )
        return row


class QueryVideoWorkspaceTool(_VideoWorkspaceTool):
    def name(self) -> str:
        return "query_video_workspace"

    def is_read_only(self) -> bool:
        return True

    def paged_collections(self) -> dict[str, PageSpec]:
        return {
            "workspaces": PageSpec(
                path="workspaces",
                carry_params=("action",),
            )
        }

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "Read video workspaces, their complete transcript, and time-addressed annotations."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "read"]},
                    "workspace_id": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                    "offset": {"type": "integer", "minimum": 0},
                },
                "required": ["action"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        try:
            return await asyncio.to_thread(self._execute_sync, tool_input)
        except Exception as exc:  # noqa: BLE001
            return {"error": str(exc)}

    def _execute_sync(self, tool_input: dict) -> dict[str, Any]:
        with self._session_factory() as session:
            require_project_capabilities(
                session,
                self._project_id,
                self._auth_user,
                "asset.read.content",
                action="read video workspaces",
            )
            verify_project_export_controls(
                session,
                self._project_id,
                self._auth_user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            if tool_input.get("action") == "list":
                limit = min(max(int(tool_input.get("limit", 50)), 1), 200)
                offset = max(int(tool_input.get("offset", 0)), 0)
                listing = admitted_agent_page(
                    session,
                    project_id=self._project_id,
                    asset_kind=AssetKind.VIDEO_WORKSPACE,
                    statement=select(VideoWorkspace)
                    .where(
                        VideoWorkspace.project_id == self._project_id,
                        col(VideoWorkspace.archived_at).is_(None),
                    )
                    .order_by(col(VideoWorkspace.updated_at).desc(), col(VideoWorkspace.id)),
                    user=self._auth_user,
                    limit=limit,
                    offset=offset,
                )
                rows = listing.rows
                has_more = listing.has_more
                return {
                    "workspaces": [
                        {
                            "id": str(row.id),
                            "name": row.name,
                            "video_id": str(row.video_id),
                            "annotation_count": len(row.annotations_json or []),
                            "has_transcript": bool(row.transcript_text.strip()),
                        }
                        for row in rows
                    ],
                    "offset": offset,
                    "limit": limit,
                    "has_more": has_more,
                    "next_offset": listing.next_offset if has_more else None,
                }
            if tool_input.get("action") != "read":
                return {"error": "action must be 'list' or 'read'"}
            row = self._resolve(session, self._workspace_id(tool_input.get("workspace_id")))
            return {
                "id": str(row.id),
                "name": row.name,
                "video_id": str(row.video_id),
                "description": row.description,
                "transcript_text": row.transcript_text,
                "annotations": row.annotations_json,
            }


class ControlVideoWorkspaceTool(_VideoWorkspaceTool):
    def name(self) -> str:
        return "control_video_workspace"

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        return "asset_state"

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        return control_preview(
            tool_input,
            workspace_kind="video_workspace",
            mutation_kind=self.mutation_kind(tool_input),
        )

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "Replace the full transcript or add, update, and remove "
                "time-addressed video annotations. An annotation may include entity_id "
                "to link an existing ontology record in the same project and branch."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["replace_transcript", "upsert_annotation", "remove_annotation"],
                    },
                    "workspace_id": {"type": "string"},
                    "transcript_text": {"type": "string"},
                    "annotation": {"type": "object"},
                    "annotation_id": {"type": "string"},
                },
                "required": ["action"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        try:
            return await asyncio.to_thread(self._execute_sync, tool_input)
        except Exception as exc:  # noqa: BLE001
            return {"error": str(exc)}

    def _execute_sync(self, tool_input: dict) -> dict[str, Any]:
        with self._session_factory() as session:
            require_project_capabilities(
                session,
                self._project_id,
                self._auth_user,
                "asset.write.content",
                action="edit video workspaces",
            )
            verify_project_irb_active(
                session,
                self._project_id,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            verify_project_export_controls(
                session,
                self._project_id,
                self._auth_user,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            row = self._resolve(session, self._workspace_id(tool_input.get("workspace_id")))
            action = str(tool_input.get("action") or "")
            annotations = [VideoAnnotation.model_validate(item) for item in row.annotations_json]
            locator: dict[str, Any] = {}
            if action == "replace_transcript":
                transcript = tool_input.get("transcript_text")
                if not isinstance(transcript, str):
                    raise ValueError("transcript_text is required")
                if len(transcript) > 5_000_000:
                    raise ValueError("transcript_text is too large")
                row.transcript_text = transcript
                locator = {"surface": "transcript"}
            elif action == "upsert_annotation":
                annotation = owned_marker_sources(
                    row.annotations_json or [],
                    [VideoAnnotation.model_validate(tool_input.get("annotation"))],
                )[0]
                validate_annotation_entity_links(
                    session, self._project_id, [annotation], self._auth_user
                )
                video = session.get(VideoAsset, row.video_id)
                if video is None:
                    raise ValueError("Video source not found")
                if annotation_exceeds_duration(
                    annotation.start_seconds, annotation.end_seconds, video.duration_seconds
                ):
                    raise ValueError("Annotation range exceeds the video duration")
                annotations = [item for item in annotations if item.id != annotation.id]
                annotations.append(annotation)
                annotations.sort(key=lambda item: (item.start_seconds, str(item.id)))
                row.annotations_json = [item.model_dump(mode="json") for item in annotations]
                locator = {
                    "annotation_id": str(annotation.id),
                    "start_seconds": annotation.start_seconds,
                }
                if annotation.end_seconds is not None:
                    locator["end_seconds"] = annotation.end_seconds
            elif action == "remove_annotation":
                annotation_id = uuid.UUID(str(tool_input.get("annotation_id")))
                next_annotations = [item for item in annotations if item.id != annotation_id]
                if len(next_annotations) == len(annotations):
                    raise ValueError("annotation not found")
                row.annotations_json = [item.model_dump(mode="json") for item in next_annotations]
                locator = {"annotation_id": str(annotation_id)}
            else:
                raise ValueError(f"unknown action: {action!r}")

            context = self._invocation_context
            record_asset_state_write(
                session,
                target_kind=AssetKind.VIDEO_WORKSPACE,
                target_id=row.id,
                project_id=row.project_id,
                tenant_id=row.tenant_id,
                actor_id=self._user_id,
                operation_type=action,
                tool_name=self.name(),
                unit_key="asset:whole",
                locator=locator,
                origin_class=ORIGIN_AI_CREATED,
                emitter=emitter_from_invocation(context, fallback_user_id=self._user_id),
            )
            session.add(row)
            session.commit()
            return {
                "workspace_id": str(row.id),
                "action": action,
                "annotation_count": len(row.annotations_json),
                "transcript_length": len(row.transcript_text),
            }
