"""Per-kind content serializers for the lineage bundle export.

Every user-facing ``AssetKind`` ships a concrete content serializer that
materializes the asset's canonical content into bytes the bundle ZIP packages
alongside the manifest. The registry in this module is the single source of
truth for serializer coverage.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

import backend.modules.lineage.bundle.serializers_common as _common
import backend.modules.lineage.bundle.serializers_primitives as _primitives
import backend.modules.lineage.bundle.serializers_workspaces as _workspaces
from backend.core.auth.base import AuthUser
from backend.modules.assets import AssetKind, model_for

SerializedAsset = _common.SerializedAsset
SerializeError = _common.SerializeError
Serializer = _common.Serializer
_conversation_message_metadata = _common._conversation_message_metadata
_enum_value = _common._enum_value
_json_bytes = _common._json_bytes
_json_default = _common._json_default
_maybe_str = _common._maybe_str
_row_to_dict = _common._row_to_dict

_DATATABLE_ROW_CAP = _primitives._DATATABLE_ROW_CAP
_serialize_connector = _primitives._serialize_connector
_serialize_datatable = _primitives._serialize_datatable
_serialize_document = _primitives._serialize_document
_serialize_entity = _primitives._serialize_entity
_serialize_file = _primitives._serialize_file
_serialize_model = _primitives._serialize_model
_serialize_ontology_operation = _primitives._serialize_ontology_operation
_serialize_tabular_ontology_mapping = _primitives._serialize_tabular_ontology_mapping
_serialize_transform = _primitives._serialize_transform
_serialize_video = _primitives._serialize_video

_INVALID_SHEET_NAME_CHARS = _workspaces._INVALID_SHEET_NAME_CHARS
_sanitize_sheet_name = _workspaces._sanitize_sheet_name
_serialize_conversation = _workspaces._serialize_conversation
_serialize_app_workspace = _workspaces._serialize_app_workspace
_serialize_document_workspace = _workspaces._serialize_document_workspace
_serialize_network_mapping = _workspaces._serialize_network_mapping
_serialize_network_workspace = _workspaces._serialize_network_workspace
_serialize_ontology_workspace = _workspaces._serialize_ontology_workspace
_serialize_ontology_studio = _workspaces._serialize_ontology_studio
_serialize_published_dataset = _workspaces._serialize_published_dataset
_serialize_spreadsheet_workspace = _workspaces._serialize_spreadsheet_workspace
_serialize_workflow_automation = _workspaces._serialize_workflow_automation
_serialize_video_workspace = _workspaces._serialize_video_workspace
_to_int_or_none = _workspaces._to_int_or_none


def _serialize_datatable_without_exporter(session: Session, asset: Any) -> SerializedAsset:
    """Fail-closed adapter so DATATABLE keeps its uniform dict entry.

    Table rows are exported through the governed export selection, which runs
    as the exporting viewer. ``serialize_asset`` dispatches DATATABLE with that
    viewer before consulting the dict; reaching this entry means no viewer was
    supplied, so nothing is exported.
    """
    raise SerializeError(f"datatable {asset.id} requires its exporting viewer")


SERIALIZERS: dict[AssetKind, Serializer] = {
    AssetKind.CONNECTOR: _serialize_connector,
    AssetKind.DOCUMENT: _serialize_document,
    AssetKind.ENTITY: _serialize_entity,
    AssetKind.FILE: _serialize_file,
    AssetKind.VIDEO: _serialize_video,
    AssetKind.MODEL: _serialize_model,
    AssetKind.ONTOLOGY_OPERATION: _serialize_ontology_operation,
    AssetKind.TABULAR_ONTOLOGY_MAPPING: _serialize_tabular_ontology_mapping,
    AssetKind.TRANSFORM: _serialize_transform,
    AssetKind.WORKFLOW_AUTOMATION: _serialize_workflow_automation,
    AssetKind.DATATABLE: _serialize_datatable_without_exporter,
    AssetKind.DOCUMENT_WORKSPACE: _serialize_document_workspace,
    AssetKind.NETWORK_MAPPING: _serialize_network_mapping,
    AssetKind.NETWORK_WORKSPACE: _serialize_network_workspace,
    AssetKind.APP_WORKSPACE: _serialize_app_workspace,
    AssetKind.ONTOLOGY_WORKSPACE: _serialize_ontology_workspace,
    AssetKind.ONTOLOGY_STUDIO: _serialize_ontology_studio,
    AssetKind.VIDEO_WORKSPACE: _serialize_video_workspace,
    AssetKind.SPREADSHEET_WORKSPACE: _serialize_spreadsheet_workspace,
    AssetKind.PUBLISHED_DATASET: _serialize_published_dataset,
    AssetKind.CONVERSATION: _serialize_conversation,
}


def serialize_asset(
    session: Session, kind: AssetKind, asset: Any, *, exporter: AuthUser | None = None
) -> SerializedAsset:
    """Serialize as the current governed caller; table reads require its viewer."""
    if kind == AssetKind.DATATABLE:
        if exporter is None:
            return _serialize_datatable_without_exporter(session, asset)
        return _serialize_datatable(session, asset, exporter=exporter)
    serializer = SERIALIZERS[kind]
    return serializer(session, asset)


def load_asset(session: Session, kind: AssetKind, asset_id: uuid.UUID) -> Any | None:
    """Resolve ``kind`` to its SQLModel class and load the row by id."""
    model = model_for(kind)
    return session.get(model, asset_id)
