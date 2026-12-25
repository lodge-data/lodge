"""Copy a template's transforms, after the tables they read and write.

A copied transform runs the template's code on the copy's tables. It is
written the way ``POST /transforms`` writes one: validated inputs, a first
version snapshot and an asset-created event. Its schedule starts paused, and
a transform approved in the template is approved in the copy.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.transforms.storage import Transform
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle_events import publish_asset_created
from backend.modules.projects.definition_copy.ids import IdMap
from backend.modules.projects.definition_copy.report import CopyReport
from backend.modules.projects.definition_copy.template import Template
from backend.modules.transforms.input_contract import validate_transform_inputs
from backend.modules.transforms.operation_config_normalization import (
    normalize_operation_config_shape,
)
from backend.modules.versions.snapshots.transform import snapshot_transform


def copy_transforms(
    session: Session,
    template: Template,
    ids: IdMap,
    project: Project,
    actor_id: uuid.UUID | None,
    report: CopyReport,
) -> None:
    """Create each transform after the tables it reads and writes, before any pipeline runs it."""
    for asset in template.transforms:
        payload = ids.remap(asset.payload, where=f"Transform {asset.label!r}")
        validate_transform_inputs(session, project_id=project.id, inputs=payload["inputs"])
        transform = Transform(
            id=ids.created[asset.source_id],
            tenant_id=project.tenant_id,
            project_id=project.id,
            display_name=payload["display_name"],
            description=payload["description"],
            kind=payload["kind"],
            operation_kind=payload["operation_kind"],
            operation_config=normalize_operation_config_shape(
                transform_kind=payload["kind"],
                operation_kind=payload["operation_kind"],
                operation_config=payload["operation_config"],
            ),
            source_code=payload["source_code"],
            inputs=payload["inputs"],
            output_asset_kind=payload["output_asset_kind"],
            output_asset_id=(
                uuid.UUID(payload["output_asset_id"]) if payload["output_asset_id"] else None
            ),
            # Schedules start paused, as the copied pipelines' do.
            schedule_cron=None,
            auto_rerun_on_upstream=False,
            created_by=actor_id,
        )
        session.add(transform)
        session.flush()
        version = snapshot_transform(session, transform.id, label="copied", actor_id=actor_id)
        if payload["published"]:
            transform.published_version_id = version.id
            transform.published_at = datetime.now(timezone.utc)
            transform.published_by = actor_id
            session.add(transform)
        publish_asset_created(
            session,
            asset_kind=AssetKind.TRANSFORM,
            asset_id=transform.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=actor_id,
            payload={
                "name": transform.display_name,
                "kind": transform.kind,
                "operation_kind": transform.operation_kind,
            },
        )
        report.count("transforms")


__all__ = ["copy_transforms"]
