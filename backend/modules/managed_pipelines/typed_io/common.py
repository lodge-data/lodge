"""Shared types and constants for managed-pipeline typed IO."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Optional

from backend.models.pipelines import ManagedPipelineNodeType
from backend.modules.assets import AssetKind

UPSTREAM_KEY = "upstream_node_key"
UPSTREAM_OUTPUT_ROLE_KEY = "upstream_output_role"
UPSTREAM_KEYS = "upstream_node_keys"
# A model_predict step's second input: the context table (e.g. a game's
# play-by-play) that accompanies a prediction video.
CONTEXT_UPSTREAM_KEY = "context_upstream_node_key"
INPUT_BINDINGS_KEY = "input_bindings"
PRIMITIVE_ASSET_BUNDLE = "primitive_asset_bundle"
# What a model_train step reports: the runs it started and the candidate version.
# Neither is a library asset kind.
MODEL_RUN_ASSET_KIND = "model_run"
MODEL_VERSION_ASSET_KIND = "model_version"

# Artifact kinds the writeback runtime can attach to a notification or
# external-webhook effect as a linkable deliverable. The typed-IO declared
# inputs for those node types and the runtime's upstream resolution both
# read this single set so they cannot drift apart.
WRITEBACK_DELIVERABLE_KINDS: tuple[tuple[str, str], ...] = (
    (AssetKind.DOCUMENT_WORKSPACE.value, "Generated document"),
    (AssetKind.DOCUMENT.value, "Generated document"),
    (AssetKind.FILE.value, "Generated file"),
    (AssetKind.DATATABLE.value, "Result table"),
)


DOWNSTREAM_CONSUMER_KINDS: frozenset[str] = frozenset(
    {
        ManagedPipelineNodeType.CONNECTOR_SYNC.value,
        ManagedPipelineNodeType.DATATABLE_MATERIALIZATION.value,
        ManagedPipelineNodeType.TRANSFORM_RUN.value,
        ManagedPipelineNodeType.FUNCTION_RUN.value,
        ManagedPipelineNodeType.ONTOLOGY_QUERY.value,
        ManagedPipelineNodeType.AGENT_RUN.value,
        ManagedPipelineNodeType.STREAM_ANALYTICS.value,
        ManagedPipelineNodeType.GEOCODE.value,
        ManagedPipelineNodeType.WEB_ENRICH.value,
        ManagedPipelineNodeType.NOTIFICATION.value,
        ManagedPipelineNodeType.EXTERNAL_WEBHOOK.value,
        ManagedPipelineNodeType.CONNECTOR_WRITE.value,
        ManagedPipelineNodeType.PROPERTY_WRITEBACK.value,
        ManagedPipelineNodeType.MODEL_PREDICT.value,
        ManagedPipelineNodeType.MODEL_TRAIN.value,
        ManagedPipelineNodeType.VIDEO_ANNOTATIONS.value,
    }
)


UPSTREAM_PRODUCER_KINDS: frozenset[str] = frozenset(
    {
        ManagedPipelineNodeType.CONNECTOR_SYNC.value,
        ManagedPipelineNodeType.DATATABLE_MATERIALIZATION.value,
        ManagedPipelineNodeType.TRANSFORM_RUN.value,
        ManagedPipelineNodeType.FUNCTION_RUN.value,
        ManagedPipelineNodeType.ONTOLOGY_QUERY.value,
        ManagedPipelineNodeType.AGENT_RUN.value,
        ManagedPipelineNodeType.STREAM_ANALYTICS.value,
        ManagedPipelineNodeType.GEOCODE.value,
        ManagedPipelineNodeType.WEB_ENRICH.value,
        ManagedPipelineNodeType.PROPERTY_WRITEBACK.value,
        ManagedPipelineNodeType.MODEL_PREDICT.value,
    }
)


@dataclass(frozen=True)
class DeclaredAsset:
    """A typed input or output asset bound to a pipeline node."""

    asset_kind: str
    asset_id: Optional[uuid.UUID]
    display_name: Optional[str] = None
    column_count: Optional[int] = None
    role: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_kind": self.asset_kind,
            "asset_id": str(self.asset_id) if self.asset_id is not None else None,
            "display_name": self.display_name,
            "column_count": self.column_count,
            "role": self.role,
        }


class UpstreamLinkError(ValueError):
    """Raised when an ``upstream_node_key`` config is invalid."""


def coerce_uuid(value: Any) -> Optional[uuid.UUID]:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None
