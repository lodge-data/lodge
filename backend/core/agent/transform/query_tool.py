"""Read-only transform workspace agent tool."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func
from sqlmodel import col, select

from backend.core.agent.asset_access import (
    admitted_agent_assets,
    admitted_agent_rows,
    require_agent_asset,
)
from backend.core.agent.contracts import Tool
from backend.core.agent.project_capabilities import require_project_capabilities
from backend.core.auth.base import AuthUser
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_project_export_controls,
)
from backend.core.publishing.service import list_visible_publications
from backend.core.publishing.transform import TransformPublishAdapter
from backend.models.assets.versions import AssetVersion
from backend.models.publishing import PublishedDataset
from backend.models.transforms import Transform
from backend.models.transforms.usage_events import TransformUsageEvent
from backend.modules.assets import AssetKind

# Caps both the draft and publication ``list`` results. Matches the
# 100-row limit on the draft query so the agent sees a consistent
# upper bound.
_LIST_LIMIT = 100


class QueryTransformWorkspaceTool(Tool):
    """Read-only transform workspace awareness.

    Drafts and publications are both visible, tagged ``kind: "live"``
    or ``kind: "publication"`` so the agent can route follow-up calls.
    """

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        user_id: uuid.UUID,
        *,
        fallback_workspace_id: str | None = None,
        user: AuthUser | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._fallback_workspace_id = fallback_workspace_id
        self._user = user

    def name(self) -> str:
        return "query_transform_workspace"

    def schema(self) -> dict:
        return {
            "name": "query_transform_workspace",
            "description": (
                "Inspect transform workspaces without mutating them. "
                "Covers drafts, version history, and run logs, plus "
                'published snapshots (``kind: "publication"``).'
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "list",
                            "get",
                            "read_source",
                            "list_versions",
                            "read_version",
                            "usage",
                        ],
                    },
                    "transform_id": {
                        "type": "string",
                        "description": (
                            "Transform UUID for live drafts, or PublishedDataset "
                            "UUID when ``kind=publication``. Required except for "
                            "list; defaults to the active transform when available."
                        ),
                    },
                    "version_id": {
                        "type": "string",
                        "description": "AssetVersion UUID. Required for read_version.",
                    },
                    "kind": {
                        "type": "string",
                        "enum": ["live", "publication"],
                        "description": (
                            "Defaults to ``live`` (the editable draft). Use "
                            "``publication`` to address a frozen snapshot."
                        ),
                    },
                },
                "required": ["action"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        # Body is sync SQLAlchemy I/O; off-load to a worker thread so
        # the chat-stream event loop isn't blocked while the DB call
        # runs (matches the peer query tools).
        return await asyncio.to_thread(self._execute_sync, tool_input)

    def _execute_sync(self, tool_input: dict) -> Any:
        try:
            action_raw = tool_input.get("action")
            if not isinstance(action_raw, str):
                return {"error": "action is required (string)"}
            action: str = action_raw
            kind = tool_input.get("kind") or "live"
            if action == "list":
                return self._list(kind=kind)
            if kind == "publication":
                return self._dispatch_publication(action, tool_input)
            if action == "get":
                return self._get(tool_input)
            if action == "read_source":
                return self._read_source(tool_input)
            if action == "list_versions":
                return self._list_versions(tool_input)
            if action == "read_version":
                return self._read_version(tool_input)
            if action == "usage":
                return self._usage(tool_input)
            return {"error": f"Unsupported action: {action}"}
        except (HTTPException, ValueError) as exc:
            detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
            return {"error": detail}

    def _verify_read(self, session) -> None:
        require_project_capabilities(
            session,
            self._project_id,
            self._user,
            "asset.read.metadata",
            action="read transforms",
        )
        if self._user is not None:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.TRANSFORM_READ,
            )

    def _resolve_transform_id(self, tool_input: dict) -> uuid.UUID:
        raw = tool_input.get("transform_id") or self._fallback_workspace_id
        if not raw:
            raise ValueError("transform_id is required (no active transform to fall back to)")
        try:
            return uuid.UUID(str(raw))
        except ValueError as exc:
            raise ValueError("transform_id is not a valid UUID") from exc

    @staticmethod
    def _transform_summary(row: Transform) -> dict[str, Any]:
        return {
            "kind": "live",
            "id": str(row.id),
            "display_name": row.display_name,
            "description": row.description,
            "transform_kind": row.kind,
            "version": row.version,
            "inputs": row.inputs or [],
            "output_asset_kind": row.output_asset_kind,
            "output_asset_id": str(row.output_asset_id) if row.output_asset_id else None,
            "last_run_at": row.last_run_at.isoformat() if row.last_run_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }

    @staticmethod
    def _publication_summary(pub: PublishedDataset) -> dict[str, Any]:
        payload = pub.payload or {}
        return {
            "kind": "publication",
            "id": str(pub.id),
            "display_name": pub.source_name_at_publish,
            "label": pub.label,
            "description": pub.description or payload.get("description"),
            "transform_kind": payload.get("kind"),
            "visibility": pub.visibility,
            "published_by": str(pub.published_by),
            "published_at": pub.created_at.isoformat() if pub.created_at else None,
        }

    def _load_transform(self, session, tool_input: dict) -> Transform:
        transform_id = self._resolve_transform_id(tool_input)
        row = session.get(Transform, transform_id)
        if row is None or row.project_id != self._project_id:
            raise ValueError("Transform not found")
        require_agent_asset(
            session,
            project_id=self._project_id,
            asset_kind=AssetKind.TRANSFORM,
            asset_id=row.id,
            user=self._user,
            detail="Transform not found",
        )
        return row

    def _load_publication(self, session, publication_id: uuid.UUID) -> PublishedDataset:
        row = session.get(PublishedDataset, publication_id)
        if row is None or row.project_id != self._project_id:
            raise ValueError(f"Publication {publication_id} not found")
        if row.source_type != TransformPublishAdapter.source_type:
            raise ValueError(f"Publication {publication_id} is not a transform publication")
        # Personal-tier visibility: by-id loads bypass the SQL filter
        # in ``list_visible_publications``, so the check has to live
        # here too — otherwise any user in the project could read the
        # personal output of any other user by guessing the id.
        if row.visibility == "personal" and row.published_by != self._user_id:
            raise ValueError(f"Publication {publication_id} not visible")
        require_agent_asset(
            session,
            project_id=self._project_id,
            asset_kind=AssetKind.PUBLISHED_DATASET,
            asset_id=row.id,
            user=self._user,
            detail=f"Publication {publication_id} not found",
        )
        return row

    def _list_publications(self, session) -> list[PublishedDataset]:
        return admitted_agent_assets(
            session,
            project_id=self._project_id,
            asset_kind=AssetKind.PUBLISHED_DATASET,
            rows=list_visible_publications(
                session,
                project_id=self._project_id,
                source_type=TransformPublishAdapter.source_type,
                user_id=self._user_id,
            ),
            user=self._user,
        )[:_LIST_LIMIT]

    def _list(self, *, kind: str) -> dict[str, Any]:
        with self._session_factory() as session:
            self._verify_read(session)
            publications = [self._publication_summary(p) for p in self._list_publications(session)]
            if kind == "publication":
                return {"render_hint": "transform_list", "transforms": publications}
            rows = admitted_agent_rows(
                session,
                project_id=self._project_id,
                asset_kind=AssetKind.TRANSFORM,
                statement=select(Transform)
                .where(
                    Transform.project_id == self._project_id,
                    col(Transform.archived_at).is_(None),
                )
                .order_by(col(Transform.updated_at).desc(), col(Transform.id)),
                user=self._user,
                limit=_LIST_LIMIT,
            )
            drafts = [self._transform_summary(row) for row in rows]
            return {
                "render_hint": "transform_list",
                "transforms": drafts + publications,
            }

    def _dispatch_publication(self, action: str, tool_input: dict) -> dict[str, Any]:
        if action in {"list_versions", "read_version", "usage"}:
            return {
                "error": (
                    "This action is not available for publications "
                    "(they are point-in-time snapshots, not version "
                    "histories). Use 'get' or 'read_source' instead."
                )
            }
        raw_id = tool_input.get("transform_id") or self._fallback_workspace_id
        if not raw_id:
            return {"error": "transform_id is required (publication UUID)"}
        try:
            publication_id = uuid.UUID(str(raw_id))
        except ValueError:
            return {"error": "transform_id is not a valid UUID"}
        with self._session_factory() as session:
            self._verify_read(session)
            pub = self._load_publication(session, publication_id)
            payload = pub.payload or {}
            summary = self._publication_summary(pub)
            if action == "get":
                return {
                    "render_hint": "transform_metadata",
                    "transform": summary,
                    "schedule_cron": payload.get("schedule_cron"),
                    "auto_rerun_on_upstream": payload.get("auto_rerun_on_upstream"),
                    "tests": payload.get("tests", []),
                    "version_pin": payload.get("version_pin"),
                    "version": payload.get("version"),
                    "run": payload.get("run"),
                }
            if action == "read_source":
                source = payload.get("source_code")
                if not isinstance(source, str):
                    return {
                        "error": (
                            "This publication has no captured source. Older "
                            "publications may predate source capture — "
                            "re-publish to refresh."
                        )
                    }
                return {
                    "render_hint": "transform_source",
                    "transform": summary,
                    "source_code": source,
                }
            return {"error": f"Unsupported action: {action}"}

    def _get(self, tool_input: dict) -> dict[str, Any]:
        with self._session_factory() as session:
            self._verify_read(session)
            transform = self._load_transform(session, tool_input)
            return {
                "render_hint": "transform_metadata",
                "transform": self._transform_summary(transform),
                "debug_metadata": {
                    "source_bytes": len((transform.source_code or "").encode("utf-8")),
                    "archived": transform.archived_at is not None,
                },
            }

    def _read_source(self, tool_input: dict) -> dict[str, Any]:
        with self._session_factory() as session:
            self._verify_read(session)
            transform = self._load_transform(session, tool_input)
            return {
                "render_hint": "transform_source",
                "transform": self._transform_summary(transform),
                "source_code": transform.source_code or "",
            }

    def _list_versions(self, tool_input: dict) -> dict[str, Any]:
        with self._session_factory() as session:
            self._verify_read(session)
            transform = self._load_transform(session, tool_input)
            rows = session.scalars(
                select(AssetVersion)
                .where(
                    AssetVersion.asset_kind == AssetKind.TRANSFORM.value,
                    AssetVersion.asset_id == transform.id,
                )
                .order_by(col(AssetVersion.version_number).desc())
                .limit(100)
            ).all()
            return {
                "render_hint": "transform_versions",
                "transform": self._transform_summary(transform),
                "versions": [
                    {
                        "id": str(row.id),
                        "version_number": row.version_number,
                        "label": row.label,
                        "created_at": row.created_at.isoformat(),
                    }
                    for row in rows
                ],
            }

    def _read_version(self, tool_input: dict) -> dict[str, Any]:
        raw_version_id = tool_input.get("version_id")
        if not raw_version_id:
            return {"error": "version_id is required"}
        try:
            version_id = uuid.UUID(str(raw_version_id))
        except ValueError:
            return {"error": "version_id is not a valid UUID"}
        with self._session_factory() as session:
            self._verify_read(session)
            version = session.get(AssetVersion, version_id)
            if version is None or version.asset_kind != AssetKind.TRANSFORM.value:
                return {"error": "Transform version not found"}
            transform = session.get(Transform, version.asset_id)
            if transform is None or transform.project_id != self._project_id:
                return {"error": "Transform version not found"}
            snapshot = version.snapshot or {}
            return {
                "render_hint": "transform_version_source",
                "transform": self._transform_summary(transform),
                "version": {
                    "id": str(version.id),
                    "version_number": version.version_number,
                    "label": version.label,
                    "created_at": version.created_at.isoformat(),
                },
                "source_code": snapshot.get("source_code") or "",
            }

    def _usage(self, tool_input: dict) -> dict[str, Any]:
        with self._session_factory() as session:
            self._verify_read(session)
            transform = self._load_transform(session, tool_input)
            total_runs, total_duration_ms = session.exec(
                select(
                    func.count(),
                    func.coalesce(func.sum(TransformUsageEvent.duration_ms), 0),
                ).where(
                    TransformUsageEvent.project_id == self._project_id,
                    TransformUsageEvent.transform_id == transform.id,
                )
            ).one()
            recent = session.scalars(
                select(TransformUsageEvent)
                .where(
                    TransformUsageEvent.project_id == self._project_id,
                    TransformUsageEvent.transform_id == transform.id,
                )
                .order_by(col(TransformUsageEvent.emitted_at).desc())
                .limit(10)
            ).all()
            return {
                "render_hint": "transform_usage",
                "transform": self._transform_summary(transform),
                "summary": {
                    "total_runs": int(total_runs or 0),
                    "total_duration_ms": int(total_duration_ms or 0),
                },
                "recent_runs": [
                    {
                        "id": str(row.id),
                        "outcome": row.outcome,
                        "duration_ms": row.duration_ms,
                        "output_row_count": row.output_row_count,
                        "output_bytes": row.output_bytes,
                        "runner_exit_code": row.runner_exit_code,
                        "emitted_at": row.emitted_at.isoformat(),
                    }
                    for row in recent
                ],
            }

    def is_read_only(self) -> bool:
        return True
