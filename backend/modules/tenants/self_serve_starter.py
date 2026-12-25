"""Data-driven Lodge Free operational starter provisioning.

The scenario lives under ``backend/data/self_serve_operations_starter``.
This module is deliberately generic: it interprets tables, ontology contracts,
operations, and an App Workspace through the same services used by normal
customer workflows.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.thumbnails import WorkspaceThumbnail
from backend.modules.app_workspaces.service import create_app_workspace
from backend.modules.object_storage.base import ObjectStorageError
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.ontology.entity_types import create_type_definition
from backend.modules.ontology.operations import create_operation_type
from backend.modules.ontology.operations.object_state import ensure_object_state
from backend.modules.ontology.relationship_types import create_relationship_type
from backend.modules.ontology.tabular_mapping import (
    create_manual_tabular_mapping,
    materialize_tabular_ontology_mapping,
)
from backend.modules.tenants.self_serve_starter_operations import (
    StarterOperationBindingError,
    resolve_operation_adapter_config,
)

STARTER_DATA_PATH = (
    Path(__file__).parents[2] / "data" / "self_serve_operations_starter" / "definition.json"
)
logger = logging.getLogger(__name__)


class StarterDefinitionError(ValueError):
    """The packaged starter definition is incomplete or inconsistent."""


def load_starter_definition(path: Path = STARTER_DATA_PATH) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StarterDefinitionError("starter definition is unreadable") from exc
    if payload.get("version") != 1:
        raise StarterDefinitionError("starter definition version must be 1")
    project = payload.get("project")
    if (
        not isinstance(project, dict)
        or not _text(project, "name")
        or not _text(project, "description")
    ):
        raise StarterDefinitionError("starter project name and description are required")
    for key in ("entity_types", "relationship_types", "tables", "operations"):
        value = payload.get(key)
        if not isinstance(value, list) or not value:
            raise StarterDefinitionError(f"starter {key} must be a non-empty list")
    app = payload.get("app")
    if (
        not isinstance(app, dict)
        or not _text(app, "name")
        or not isinstance(app.get("source_files"), dict)
        or "src/App.tsx" not in app["source_files"]
    ):
        raise StarterDefinitionError("starter app must include a name and src/App.tsx")
    table_keys: set[str] = set()
    for table in payload["tables"]:
        if not isinstance(table, dict) or not _text(table, "key"):
            raise StarterDefinitionError("every starter table requires a key")
        key = str(table["key"])
        if key in table_keys:
            raise StarterDefinitionError(f"duplicate starter table key {key!r}")
        table_keys.add(key)
        if not isinstance(table.get("rows"), list) or not table["rows"]:
            raise StarterDefinitionError(f"starter table {key!r} requires rows")
        if not isinstance(table.get("mapping"), dict):
            raise StarterDefinitionError(f"starter table {key!r} requires a mapping")
    app["source_files"] = _load_source_files(app["source_files"], definition_path=path)
    app["thumbnail_bytes"] = _load_thumbnail(app, definition_path=path)
    return payload


def provision_operations_starter(
    session: Session,
    *,
    project: Project,
    actor_id: uuid.UUID,
    definition: dict[str, Any] | None = None,
) -> AppWorkspace:
    """Create the complete table -> ontology -> operations -> app workflow."""

    starter = definition or load_starter_definition()
    _create_entity_types(session, project=project, actor_id=actor_id, starter=starter)
    _create_relationship_types(session, project=project, actor_id=actor_id, starter=starter)

    mappings: dict[str, TabularOntologyMapping] = {}
    for table_definition in starter["tables"]:
        table = _create_table(session, project=project, definition=table_definition)
        mapping_config = _resolved_mapping_config(table_definition["mapping"], mappings)
        mapping = create_manual_tabular_mapping(
            session,
            datatable=table,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=actor_id,
            mapping_config=mapping_config,
            title=f"{table.display_name} ontology mapping",
            proposed_by="starter",
        )
        session.commit()
        run = materialize_tabular_ontology_mapping(
            session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=actor_id,
            include_inferred_relationships=False,
            materialization_context={
                "source": "lodge-free-starter",
                "definition_version": starter["version"],
                "table_key": table_definition["key"],
            },
        )
        if run.status != "completed" or run.failed_row_count:
            raise StarterDefinitionError(
                f"starter mapping {table_definition['key']!r} failed: "
                f"status={run.status} failed_rows={run.failed_row_count}"
            )
        session.commit()
        mappings[str(table_definition["key"])] = mapping

    _initialize_operational_states(session, project=project, starter=starter)
    _create_operations(session, project=project, actor_id=actor_id, starter=starter)
    app = _create_app(session, project=project, actor_id=actor_id, starter=starter)
    session.commit()
    return app


def _create_entity_types(
    session: Session, *, project: Project, actor_id: uuid.UUID, starter: dict[str, Any]
) -> None:
    for definition in starter["entity_types"]:
        create_type_definition(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=_text(definition, "name"),
            display_name=_text(definition, "display_name"),
            description=_optional_text(definition, "description"),
            properties=list(definition.get("properties") or []),
            operational_config=dict(definition.get("operational_config") or {}),
            geo_binding=dict(definition.get("geo_binding") or {}),
            geo_track_binding=dict(definition.get("geo_track_binding") or {}),
            stratum=_text(definition, "stratum"),
            icon=_optional_text(definition, "icon"),
            color=_optional_text(definition, "color"),
            created_by=actor_id,
        )


def _create_relationship_types(
    session: Session, *, project: Project, actor_id: uuid.UUID, starter: dict[str, Any]
) -> None:
    for definition in starter["relationship_types"]:
        create_relationship_type(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=_text(definition, "name"),
            display_name=_text(definition, "display_name"),
            description=_optional_text(definition, "description"),
            from_entity_type=_text(definition, "from_entity_type"),
            to_entity_type=_text(definition, "to_entity_type"),
            cardinality=_text(definition, "cardinality"),
            properties=list(definition.get("properties") or []),
            created_by=actor_id,
        )


def _create_table(session: Session, *, project: Project, definition: dict[str, Any]) -> DataTable:
    rows = definition["rows"]
    content = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()
    table = create_table_from_dataframe(
        session,
        project_id=project.id,
        display_name=_text(definition, "display_name"),
        df=pd.DataFrame(rows),
        source_filename=_text(definition, "source_filename"),
        source_path=_text(definition, "source_path"),
        content_hash=hashlib.sha256(content).hexdigest(),
        materialization_context={
            "source": "lodge-free-starter",
            "table_key": definition["key"],
        },
    )
    table.tenant_id = project.tenant_id
    table.pk_columns = list(definition.get("pk_columns") or [])
    table.expected_schema = list(table.columns)
    session.add(table)
    session.commit()
    session.refresh(table)
    if table.live_transaction_id is None:
        raise StarterDefinitionError(f"starter table {definition['key']!r} has no snapshot")
    return table


def _resolved_mapping_config(
    raw: dict[str, Any], mappings: dict[str, TabularOntologyMapping]
) -> dict[str, Any]:
    config = json.loads(json.dumps(raw))
    relationships = config.get("relationship_mappings") or []
    for relationship in relationships:
        target_key = relationship.pop("target_mapping_key", None)
        if target_key is None:
            continue
        target = mappings.get(str(target_key))
        if target is None:
            raise StarterDefinitionError(
                f"mapping depends on unavailable target_mapping_key {target_key!r}"
            )
        relationship["target_mapping_id"] = str(target.id)
    return config


def _initialize_operational_states(
    session: Session, *, project: Project, starter: dict[str, Any]
) -> None:
    operational_types = {
        _text(definition, "name")
        for definition in starter["entity_types"]
        if bool((definition.get("operational_config") or {}).get("enabled"))
    }
    if not operational_types:
        raise StarterDefinitionError("starter requires at least one operational entity type")
    entities = session.exec(
        select(Entity).where(
            Entity.project_id == project.id,
            Entity.tenant_id == project.tenant_id,
            col(Entity.entity_type).in_(operational_types),
        )
    ).all()
    for entity in entities:
        ensure_object_state(session, entity, actor_kind="materialization")


def _create_operations(
    session: Session, *, project: Project, actor_id: uuid.UUID, starter: dict[str, Any]
) -> None:
    for definition in starter["operations"]:
        try:
            adapter_config = resolve_operation_adapter_config(
                session,
                project=project,
                definition=definition,
            )
        except StarterOperationBindingError as exc:
            raise StarterDefinitionError(str(exc)) from exc
        create_operation_type(
            session,
            project=project,
            name=_text(definition, "name"),
            display_name=_text(definition, "display_name"),
            description=_optional_text(definition, "description"),
            target_entity_type=_text(definition, "target_entity_type"),
            parameter_schema=dict(definition.get("parameter_schema") or {}),
            allowed_source_states=list(definition.get("allowed_source_states") or []),
            resulting_state=_optional_text(definition, "resulting_state"),
            approval_policy=dict(definition.get("approval_policy") or {}),
            side_effect_kind=_text(definition, "side_effect_kind"),
            execution_adapter=_text(definition, "execution_adapter"),
            adapter_config=adapter_config,
            effect_schema=dict(definition.get("effect_schema") or {}),
            actor_id=actor_id,
        )


def _create_app(
    session: Session, *, project: Project, actor_id: uuid.UUID, starter: dict[str, Any]
) -> AppWorkspace:
    app = starter["app"]
    workspace = create_app_workspace(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=actor_id,
        name=_text(app, "name"),
        description=_optional_text(app, "description"),
        source_files={str(key): str(value) for key, value in app["source_files"].items()},
        source_directories=list(app.get("source_directories") or ["src"]),
        dependencies={str(key): str(value) for key, value in app["dependencies"].items()},
    )
    session.flush()
    _create_app_thumbnail(session, project=project, workspace=workspace, definition=app)
    return workspace


def _create_app_thumbnail(
    session: Session,
    *,
    project: Project,
    workspace: AppWorkspace,
    definition: dict[str, Any],
) -> None:
    thumbnail = definition.get("thumbnail")
    image = definition.get("thumbnail_bytes")
    if not isinstance(thumbnail, dict) or not isinstance(image, bytes) or not image:
        raise StarterDefinitionError("starter app requires a captured thumbnail")
    content_type = _text(thumbnail, "content_type")
    width = thumbnail.get("width")
    height = thumbnail.get("height")
    if content_type != "image/png" or not isinstance(width, int) or not isinstance(height, int):
        raise StarterDefinitionError("starter app thumbnail metadata is invalid")
    object_key = f"workspace-thumbnails/{project.tenant_id}/app/{workspace.id}"
    try:
        with tenant_scope(project.tenant_id):
            get_object_storage().put(object_key, image, content_type=content_type)
    except ObjectStorageError:
        logger.exception(
            "Starter app created without its Home preview because thumbnail storage failed: "
            "project=%s workspace=%s",
            project.id,
            workspace.id,
        )
        return
    captured_at = datetime.now(timezone.utc)
    session.add(
        WorkspaceThumbnail(
            tenant_id=project.tenant_id,
            project_id=project.id,
            workspace_kind="app",
            workspace_id=workspace.id,
            object_key=object_key,
            content_type=content_type,
            width=width,
            height=height,
            source_updated_at=workspace.updated_at or captured_at,
            captured_at=captured_at,
        )
    )


def _text(value: dict[str, Any], key: str) -> str:
    result = value.get(key)
    if not isinstance(result, str) or not result.strip():
        raise StarterDefinitionError(f"starter field {key!r} must be non-empty text")
    return result.strip()


def _optional_text(value: dict[str, Any], key: str) -> str | None:
    result = value.get(key)
    return result.strip() if isinstance(result, str) and result.strip() else None


def _load_source_files(source_files: dict[str, Any], *, definition_path: Path) -> dict[str, str]:
    loaded: dict[str, str] = {}
    for target, source in source_files.items():
        if not isinstance(target, str) or not target.strip():
            raise StarterDefinitionError("starter app source targets must be non-empty paths")
        if isinstance(source, str):
            loaded[target] = source
            continue
        asset = source.get("asset") if isinstance(source, dict) else None
        if not isinstance(asset, str) or not asset.strip():
            raise StarterDefinitionError(
                f"starter app source {target!r} must be text or an asset reference"
            )
        asset_path = (definition_path.parent / asset).resolve()
        if definition_path.parent.resolve() not in asset_path.parents:
            raise StarterDefinitionError(f"starter app asset {asset!r} escapes its data directory")
        try:
            loaded[target] = asset_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise StarterDefinitionError(f"starter app asset {asset!r} is unreadable") from exc
    return loaded


def _load_thumbnail(app: dict[str, Any], *, definition_path: Path) -> bytes:
    thumbnail = app.get("thumbnail")
    asset = thumbnail.get("asset") if isinstance(thumbnail, dict) else None
    if not isinstance(asset, str) or not asset.strip():
        raise StarterDefinitionError("starter app thumbnail asset is required")
    asset_path = (definition_path.parent / asset).resolve()
    if definition_path.parent.resolve() not in asset_path.parents:
        raise StarterDefinitionError(f"starter app thumbnail {asset!r} escapes its data directory")
    try:
        return asset_path.read_bytes()
    except OSError as exc:
        raise StarterDefinitionError(f"starter app thumbnail {asset!r} is unreadable") from exc


__all__ = [
    "STARTER_DATA_PATH",
    "StarterDefinitionError",
    "load_starter_definition",
    "provision_operations_starter",
]
