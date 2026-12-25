from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func
from sqlmodel import col, select

from backend.config import settings as dlp_settings
from backend.core.agent import permissions
from backend.core.agent._source_refs import source_ref
from backend.core.agent.contracts import Tool
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.publication.control_format import (
    SOURCE_TYPES,
    limit,
    optional_source_type,
    optional_text,
    optional_uuid,
    payload_summary,
    required_source_type,
    required_text,
    required_uuid,
    summary,
    visibility,
)
from backend.core.agent.tool_previews import control_preview
from backend.core.auth.base import AuthUser
from backend.core.auth.project_access import verify_project_access
from backend.core.ops.audit_log import record_event
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_project_export_controls,
)
from backend.core.publishing.service import (
    PayloadTooLargeError,
    count_descendants_by_parent,
    list_visible_publications,
    load_lineage,
    publish,
    resolve_source_kind,
)
from backend.core.registry import get_workspace_module_by_type
from backend.models.communications.conversations import Conversation
from backend.models.publishing import PublishedDataset
from backend.modules.compliance.dlp import (
    SURFACE_PUBLICATION,
    DlpScanResult,
    scan_payload,
)
from backend.modules.permissions.data_access.export_admission import require_source_export

_PUBLISH_IDEMPOTENCY_WINDOW = timedelta(minutes=5)


class PublicationControlTool(Tool):
    """Create and inspect frozen publication snapshots in build mode."""

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        *,
        user_id: uuid.UUID,
        auth_user: AuthUser,
        conversation_id: uuid.UUID | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._user = auth_user
        self._conversation_id = conversation_id

    def name(self) -> str:
        return "control_publication"

    def search_hint(self) -> str | None:
        return "publish or inspect frozen citable workspace snapshots"

    def schema(self) -> dict:
        source_types = sorted(SOURCE_TYPES)
        return {
            "name": self.name(),
            "description": (
                "Build-mode publication controls for citable frozen snapshots. "
                "Use publish to freeze a live workspace/asset, list to find "
                "existing snapshots, read to inspect one frozen payload, and "
                "lineage to inspect publication ancestry/children."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["list", "publish", "read", "lineage"],
                    },
                    "source_type": {
                        "type": "string",
                        "enum": source_types,
                        "description": "Source workspace type for list/publish filters.",
                    },
                    "source_id": {
                        "type": "string",
                        "description": "Live source workspace/asset UUID to publish.",
                    },
                    "source_name": {
                        "type": "string",
                        "description": (
                            "Exact live source display name. Used only when source_id is omitted."
                        ),
                    },
                    "publication_id": {
                        "type": "string",
                        "description": "Published snapshot UUID for read/lineage.",
                    },
                    "label": {
                        "type": "string",
                        "description": "Human-facing publication label for publish.",
                    },
                    "description": {
                        "type": "string",
                        "description": "Optional publication description.",
                    },
                    "visibility": {
                        "type": "string",
                        "enum": ["personal", "org"],
                        "description": "Defaults to personal. Org requires admin.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "List limit, default 20, max 100.",
                    },
                },
                "required": ["action"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        try:
            action = tool_input.get("action")
            if action == "list":
                return self._list(tool_input)
            if action == "publish":
                return self._publish(tool_input)
            if action == "read":
                return self._read(tool_input)
            if action == "lineage":
                return self._lineage(tool_input)
            return {"error": "Unsupported action. Use list, publish, read, or lineage."}
        except HTTPException as exc:
            return {"error": str(exc.detail)}
        except (LookupError, PayloadTooLargeError, ValueError) as exc:
            return {"error": str(exc)}

    def _list(self, tool_input: dict) -> dict[str, Any]:
        source_type = optional_source_type(tool_input.get("source_type"))
        limit_value = limit(tool_input.get("limit"))
        with self._session_factory() as session:
            self._verify(session)
            rows = list_visible_publications(
                session,
                project_id=self._project_id,
                source_type=source_type,
                user_id=self._user_id,
            )[:limit_value]
            desc_counts = count_descendants_by_parent(session, [row.id for row in rows])
            return {
                "render_hint": "publication_list",
                "row_count": len(rows),
                "publications": [
                    summary(row, descendant_count=desc_counts.get(row.id, 0)) for row in rows
                ],
                "source_refs": [self._ref(row) for row in rows],
            }

    def _publish(self, tool_input: dict) -> dict[str, Any]:
        source_type = required_source_type(tool_input.get("source_type"))
        source_id = self._resolve_source_id(source_type, tool_input)
        label = required_text(tool_input.get("label"), "label")
        visibility_value = visibility(tool_input.get("visibility"))
        description = optional_text(tool_input.get("description"))

        if visibility_value == "org" and not self._user.is_admin:
            raise ValueError("Admin privileges required to publish org-wide")

        with self._session_factory() as session:
            self._verify(session)
            parent_id = self._parent_publication_id(session, tool_input)
            existing = self._recent_identical_publication(
                session,
                source_type=source_type,
                source_id=source_id,
                label=label,
                visibility=visibility_value,
                description=description,
                parent_publication_id=parent_id,
            )
            if existing is not None:
                return {
                    "render_hint": "publication_detail",
                    "publication": self._detail(existing),
                    "source_refs": [self._ref(existing)],
                    "idempotent_reuse": True,
                    "message": (
                        "Reused the existing recent publication for the same "
                        "source, label, visibility, description, and parent."
                    ),
                }
            self._require_source_export(session, source_type, source_id)
            row = publish(
                session,
                project_id=self._project_id,
                source_type=source_type,
                source_id=source_id,
                user_id=self._user_id,
                visibility=visibility_value,
                label=label,
                description=description,
                parent_publication_id=parent_id,
                source_version_id=optional_uuid(tool_input.get("source_version_id")),
                actor=self._user,
            )
            self._scan_and_commit(session, row, source_type=source_type, source_id=source_id)
            session.refresh(row)
            return {
                "render_hint": "publication_detail",
                "publication": self._detail(row),
                "source_refs": [self._ref(row)],
            }

    def _read(self, tool_input: dict) -> dict[str, Any]:
        publication_id = required_uuid(tool_input.get("publication_id"), "publication_id")
        with self._session_factory() as session:
            self._verify(session)
            row = self._load_visible(session, publication_id)
            return {
                "render_hint": "publication_detail",
                "publication": self._detail(row),
                "source_refs": [self._ref(row)],
            }

    def _lineage(self, tool_input: dict) -> dict[str, Any]:
        publication_id = required_uuid(tool_input.get("publication_id"), "publication_id")
        with self._session_factory() as session:
            self._verify(session)
            # ``load_lineage`` walks the family by id alone, across projects and
            # tenants; every row shown here must be this project's and visible.
            current = self._load_visible(session, publication_id)
            _, ancestors, children, siblings = load_lineage(session, current.id)
            ancestors = [row for row in ancestors if self._in_scope(row)]
            children = [row for row in children if self._in_scope(row)]
            siblings = [row for row in siblings if self._in_scope(row)]
            return {
                "render_hint": "publication_lineage",
                "current": summary(current),
                "ancestors": [summary(row) for row in ancestors],
                "children": [summary(row) for row in children],
                "siblings": [summary(row) for row in siblings],
                "source_refs": [self._ref(current)],
            }

    def _in_scope(self, row: PublishedDataset) -> bool:
        return row.project_id == self._project_id and self._is_visible(row)

    def _verify(self, session) -> None:
        verify_project_access(
            session,
            self._project_id,
            self._user,
            capability="asset.read.content",
        )
        verify_project_export_controls(
            session,
            self._project_id,
            self._user,
            operation=ProjectPolicyOperation.PUBLICATION_WRITE,
        )

    def _require_source_export(self, session, source_type: str, source_id: uuid.UUID) -> None:
        """A publication carries its source's content outside the source's access
        rules, so publishing requires publication.create and export of the
        source, as the route does."""
        source_kind = resolve_source_kind(session, source_type, source_id)
        if source_kind is None:
            raise LookupError("Publication source not found")
        # The route requires publication.create on the project; an agent acting
        # for the person holds no more authority than the person does.
        verify_project_access(
            session,
            self._project_id,
            self._user,
            capability="publication.create",
        )
        require_source_export(session, self._project_id, source_kind, source_id)

    def _resolve_source_id(self, source_type: str, tool_input: dict) -> uuid.UUID:
        raw_id = tool_input.get("source_id")
        if raw_id:
            return required_uuid(raw_id, "source_id")
        source_name = required_text(tool_input.get("source_name"), "source_name")
        module = get_workspace_module_by_type(source_type)
        if module is None or module.model_loader is None or not module.name_column:
            raise ValueError(f"Cannot resolve {source_type} by name; pass source_id")
        model = module.model_loader()
        name_col = getattr(model, module.name_column)
        with self._session_factory() as session:
            self._verify(session)
            rows = session.scalars(
                select(model)
                .where(getattr(model, "project_id") == self._project_id)
                .where(func.lower(name_col) == source_name.lower())
            ).all()
            if not rows:
                raise ValueError(f"No {source_type} source named {source_name!r}")
            if len(rows) > 1:
                raise ValueError(
                    f"Multiple {source_type} sources named {source_name!r}; pass source_id"
                )
            return rows[0].id

    def _parent_publication_id(self, session, tool_input: dict) -> uuid.UUID | None:
        raw_parent = tool_input.get("parent_publication_id")
        if raw_parent:
            parent_id = required_uuid(raw_parent, "parent_publication_id")
            parent = session.get(PublishedDataset, parent_id)
            if parent is None or parent.project_id != self._project_id:
                raise ValueError("Parent publication not found")
            self._require_visible(parent)
            return parent.id
        raw_conversation = tool_input.get("from_conversation_id") or self._conversation_id
        if not raw_conversation:
            return None
        conversation_id = required_uuid(raw_conversation, "from_conversation_id")
        conv = session.get(Conversation, conversation_id)
        if (
            conv is None
            or conv.project_id != self._project_id
            or str(conv.user_id) != self._user.user_id
            or conv.seeded_from_artifact_id is None
        ):
            return None
        parent = session.get(PublishedDataset, conv.seeded_from_artifact_id)
        if parent is None or not self._in_scope(parent):
            return None
        return parent.id

    def _recent_identical_publication(
        self,
        session,
        *,
        source_type: str,
        source_id: uuid.UUID,
        label: str,
        visibility: str,
        description: str | None,
        parent_publication_id: uuid.UUID | None,
    ) -> PublishedDataset | None:
        """Return a just-created matching publication to make retries idempotent.

        The LLM can retry a publish tool call when it is trying to satisfy
        multi-asset instructions. Without a short idempotency window, those
        retries create multiple immutable rows with the same label and source
        seconds apart. Older publications are left alone so users can still
        intentionally republish a refreshed snapshot under the same label.
        """
        cutoff = datetime.now(timezone.utc) - _PUBLISH_IDEMPOTENCY_WINDOW
        stmt = (
            select(PublishedDataset)
            .where(PublishedDataset.project_id == self._project_id)
            .where(PublishedDataset.source_type == source_type)
            .where(PublishedDataset.source_id == source_id)
            .where(PublishedDataset.label == label)
            .where(PublishedDataset.visibility == visibility)
            .where(PublishedDataset.published_by == self._user_id)
            .where(PublishedDataset.description == description)
            .where(PublishedDataset.parent_publication_id == parent_publication_id)
            .where(PublishedDataset.created_at >= cutoff)
            .order_by(col(PublishedDataset.created_at).desc())
        )
        return session.exec(stmt).first()

    def _scan_and_commit(
        self,
        session,
        row: PublishedDataset,
        *,
        source_type: str,
        source_id: uuid.UUID,
    ) -> None:
        if not dlp_settings.dlp_scan_enabled:
            record_event(
                session=session,
                event_type="dlp.scan_disabled",
                actor=self._user,
                outcome="success",
                target_type=SURFACE_PUBLICATION,
                target_id=str(row.id),
                details={
                    "dlp_scan_enabled": False,
                    "source_type": source_type,
                    "source_id": str(source_id),
                },
                required=True,
            )
            session.commit()
            return

        dlp_result = scan_payload(row.payload)
        if dlp_result.truncated and not dlp_result.has_findings:
            dlp_result = DlpScanResult(
                findings={"TRUNCATED_INCOMPLETE_SCAN": 1},
                scanned_bytes=dlp_result.scanned_bytes,
                truncated=True,
            )
        if dlp_result.has_findings and dlp_settings.dlp_block_on_findings:
            session.delete(row)
            session.flush()
            record_event(
                session=session,
                event_type="dlp.scan",
                actor=self._user,
                outcome="failure",
                target_type=SURFACE_PUBLICATION,
                target_id=str(source_id),
                details={
                    **dlp_result.to_dict(),
                    "blocked": True,
                    "source_type": source_type,
                    "source_id": str(source_id),
                },
                required=True,
            )
            raise ValueError(
                f"DLP block: {dlp_result.total_count} sensitive pattern(s) detected "
                f"across {len(dlp_result.findings)} category(ies). De-identify the "
                "source before publishing."
            )
        record_event(
            session=session,
            event_type="dlp.scan",
            actor=self._user,
            outcome=("failure" if dlp_result.has_findings else "success"),
            target_type=SURFACE_PUBLICATION,
            target_id=str(row.id),
            details=dlp_result.to_dict(),
            required=True,
        )
        session.commit()

    def _load_visible(self, session, publication_id: uuid.UUID) -> PublishedDataset:
        row = session.get(PublishedDataset, publication_id)
        if row is None or row.project_id != self._project_id:
            raise ValueError("Publication not found")
        self._require_visible(row)
        return row

    def _require_visible(self, row: PublishedDataset) -> None:
        if not self._is_visible(row):
            raise ValueError("Publication not found")

    def _is_visible(self, row: PublishedDataset) -> bool:
        return row.visibility == "org" or row.published_by == self._user_id

    def _detail(self, row: PublishedDataset) -> dict[str, Any]:
        payload = row.payload or {}
        detail = summary(row)
        detail.update(
            {
                "payload_keys": sorted(payload.keys()),
                "payload_summary": payload_summary(payload),
            }
        )
        return detail

    def _ref(self, row: PublishedDataset) -> dict[str, Any]:
        return source_ref(
            kind="published_dataset",
            asset_id=row.id,
            label=row.label,
            locator={"source_type": row.source_type},
            edge_type="cites",
        )

    # Read actions from this tool's own dispatch enum. Classifying these
    # as writes did more than over-prompt: a non-read kind also obliges
    # the provenance contract, which then rejected every listing for
    # emitting no lineage, so capability discovery failed outright.
    _READ_ACTIONS = frozenset(["lineage", "list", "read"])

    # Read actions taken from this tool's own dispatch, not guessed.
    _READ_ACTIONS = frozenset(["lineage", "list", "read"])

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        action = str(tool_input.get("action") or "").strip()
        if action in self._READ_ACTIONS:
            return permissions.READ
        # Gated, but deliberately ``unclassified`` rather than a named write
        # kind. A named kind also obliges the provenance contract in the loop,
        # and these tools do not emit lineage markers -- naming them turned
        # every call into a hard rejection. Classifying them properly means
        # teaching them provenance first; until then they prompt, which is
        # the protection that was actually wanted.
        return permissions.UNCLASSIFIED

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        return control_preview(
            tool_input,
            workspace_kind="publication",
            mutation_kind=self.mutation_kind(tool_input),
            irreversible_actions=("unpublish", "delete"),
        )
