"""Spreadsheet workspace publication adapter."""

from __future__ import annotations

import uuid
from typing import Any, ClassVar

from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.publishing.base import PublishAdapter
from backend.models.assets.versions import AssetVersion
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.modules.assets import AssetKind
from backend.modules.versions.snapshots.spreadsheet import build_spreadsheet_snapshot


class SpreadsheetPublishAdapter(PublishAdapter):
    """Freeze a spreadsheet workbook state into a citable payload."""

    source_type: ClassVar[str] = "spreadsheet"
    schema_version: ClassVar[int] = 1

    def build_snapshot(
        self,
        session: Session,
        source_id: uuid.UUID,
        *,
        project_id: uuid.UUID,
        source_version_id: uuid.UUID | None = None,
        actor: AuthUser | None = None,
    ) -> tuple[dict[str, Any], str]:
        workspace = session.get(SpreadsheetWorkspace, source_id)
        if workspace is None or workspace.project_id != project_id:
            raise LookupError(f"Spreadsheet workspace {source_id} not found")
        if workspace.archived_at is not None:
            raise LookupError(f"Spreadsheet workspace {source_id} is archived")
        if source_version_id is not None:
            return self._payload_from_version(session, workspace, source_version_id)
        return self._payload_from_live(workspace), workspace.name

    def _payload_from_live(self, workspace: SpreadsheetWorkspace) -> dict[str, Any]:
        return {
            **build_spreadsheet_snapshot(workspace),
            "schema_version": self.schema_version,
            "source_type": self.source_type,
            "version_pin": None,
        }

    def _payload_from_version(
        self,
        session: Session,
        workspace: SpreadsheetWorkspace,
        version_id: uuid.UUID,
    ) -> tuple[dict[str, Any], str]:
        version = session.get(AssetVersion, version_id)
        if version is None:
            raise LookupError(f"Asset version {version_id} not found")
        if version.asset_kind != AssetKind.SPREADSHEET_WORKSPACE.value:
            raise LookupError(
                f"Asset version {version_id} is kind {version.asset_kind!r}, "
                f"expected {AssetKind.SPREADSHEET_WORKSPACE.value!r}"
            )
        if version.asset_id != workspace.id:
            raise LookupError(
                f"Asset version {version_id} belongs to spreadsheet "
                f"{version.asset_id}, not {workspace.id}"
            )

        snapshot = version.snapshot or {}
        raw_frozen_name = snapshot.get("name")
        frozen_name = str(raw_frozen_name) if raw_frozen_name is not None else workspace.name
        return (
            {
                **snapshot,
                "schema_version": self.schema_version,
                "source_type": self.source_type,
                "version_pin": {
                    "version_number": version.version_number,
                    "captured_at": version.created_at.isoformat(),
                    "label": version.label,
                },
            },
            frozen_name,
        )


__all__ = ["SpreadsheetPublishAdapter"]
