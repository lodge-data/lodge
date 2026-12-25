"""Typed input/output compatibility for managed-pipeline step wiring.

The first-class node registry declares the product-level ports. This
module resolves concrete bindings for graph display and existing
service validation: connector fan-out can represent primitive asset
bundles, transforms can consume tables or documents, and legacy
single-table consumers continue to validate against concrete
DataTable-backed mappings.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any, Optional

from sqlmodel import Session

import backend.modules.managed_pipelines.typed_io.bindings as _bindings
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines.definitions import ManagedPipelineNode
from backend.models.pipelines.enums import ManagedPipelineNodeType
from backend.models.pipelines.schemas import ManagedPipelineNodeSpec
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms.storage import Transform
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.function_typed_io import (
    declared_function_inputs,
    declared_function_output,
)
from backend.modules.managed_pipelines.node_roles import (
    GEOCODED_ROWS_ROLE,
    MODEL_CANDIDATE_VERSION_ROLE,
    MODEL_PREDICTIONS_ROLE,
    ONTOLOGY_ENTITIES_ROLE,
    ONTOLOGY_OPERATION_RUNS_ROLE,
    PROPERTY_WRITEBACK_ROWS_ROLE,
    WEB_ENRICHED_ROWS_ROLE,
)
from backend.modules.managed_pipelines.typed_io.common import (
    DOWNSTREAM_CONSUMER_KINDS,
    INPUT_BINDINGS_KEY,
    MODEL_VERSION_ASSET_KIND,
    PRIMITIVE_ASSET_BUNDLE,
    WRITEBACK_DELIVERABLE_KINDS,
    DeclaredAsset,
)
from backend.modules.managed_pipelines.typed_io.common import coerce_uuid as _coerce_uuid
from backend.modules.managed_pipelines.typed_io.table_lookup import (
    _batch_datatables,
    _get_datatable,
)

_configured_upstream_node_keys = _bindings.configured_upstream_node_keys
_connector_input_bindings = _bindings.connector_input_bindings
_input_entry_for_binding = _bindings.input_entry_for_binding
_transform_dynamic_input_bindings = _bindings.transform_dynamic_input_bindings


def _config_of(node: ManagedPipelineNode | ManagedPipelineNodeSpec) -> Mapping[str, Any]:
    return node.config or {}


def _datatable_to_declared(
    table: Optional[DataTable],
    fallback_id: uuid.UUID,
    *,
    role: Optional[str] = None,
) -> DeclaredAsset:
    """Build a ``DeclaredAsset`` from a (possibly missing) DataTable row.

    Centralizes the "loaded row → DeclaredAsset" mapping that
    ``declared_output`` and ``declared_inputs`` both perform for
    datatable assets, so display name and column count formatting
    can't drift between input and output paths.
    """
    if table is None:
        return DeclaredAsset(
            asset_kind=AssetKind.DATATABLE.value,
            asset_id=fallback_id,
            role=role,
        )
    return DeclaredAsset(
        asset_kind=AssetKind.DATATABLE.value,
        asset_id=table.id,
        display_name=table.display_name,
        column_count=len(table.columns or []),
        role=role,
    )


def _get_connector(
    session: Session, connector_id: uuid.UUID, project: Project
) -> Optional[ConnectorConfig]:
    row = visible_scoped_row_or_none(session, ConnectorConfig, connector_id)
    if row is None or row.project_id != project.id:
        return None
    return row


def _connector_label(connector: ConnectorConfig) -> str:
    return connector.display_name or connector.connector_type


def _get_transform(
    session: Session, transform_id: uuid.UUID, project: Project
) -> Optional[Transform]:
    row = session.get(Transform, transform_id)
    if row is None or row.project_id != project.id:
        return None
    return row


def declared_output(
    session: Session,
    node: ManagedPipelineNode | ManagedPipelineNodeSpec,
    project: Project,
) -> Optional[DeclaredAsset]:
    """Return the typed output this node produces, or ``None``.

    Connector syncs produce primitive asset bundles — represented as a
    single ``DeclaredAsset`` with ``asset_id=None`` so the UI can label
    the band without pretending the connector is table-only.
    Terminal nodes and node kinds we don't model yet return ``None``.
    """
    config = _config_of(node)
    node_type = node.node_type

    if node_type == ManagedPipelineNodeType.CONNECTOR_SYNC.value:
        # Local: the node registry imports typed IO.
        from backend.modules.managed_pipelines.nodes.connectors import is_live_connector_type

        connector_id = _coerce_uuid(config.get("connector_id"))
        connector = (
            _get_connector(session, connector_id, project) if connector_id is not None else None
        )
        if connector is None:
            label = "Primitive assets synced by connector"
        elif is_live_connector_type(connector.connector_type):
            label = f"Live DataTables from {_connector_label(connector)}"
        else:
            label = f"Primitive assets synced by {_connector_label(connector)}"
        return DeclaredAsset(
            asset_kind=PRIMITIVE_ASSET_BUNDLE,
            asset_id=None,
            display_name=label,
        )

    if node_type == ManagedPipelineNodeType.DATATABLE_MATERIALIZATION.value:
        table_id = _coerce_uuid(config.get("datatable_id"))
        if table_id is None:
            return None
        return _datatable_to_declared(_get_datatable(session, table_id, project), table_id)

    if node_type == ManagedPipelineNodeType.TRANSFORM_RUN.value:
        transform_id = _coerce_uuid(config.get("transform_id"))
        if transform_id is None:
            return None
        transform = _get_transform(session, transform_id, project)
        if transform is None:
            return None
        out_kind = transform.output_asset_kind
        out_id = transform.output_asset_id
        if out_kind is None and out_id is None:
            return DeclaredAsset(
                asset_kind=AssetKind.DATATABLE.value,
                asset_id=None,
                display_name=transform.display_name,
            )
        if out_kind != AssetKind.DATATABLE.value or out_id is None:
            return DeclaredAsset(
                asset_kind=out_kind or "unknown",
                asset_id=out_id,
                display_name=transform.display_name,
            )
        table = _get_datatable(session, out_id, project)
        # Fall back to the transform's display name when the bound
        # output table has been hard-deleted; the asset_id still
        # disambiguates it for the UI's deep-link.
        if table is None:
            return DeclaredAsset(
                asset_kind=AssetKind.DATATABLE.value,
                asset_id=out_id,
                display_name=transform.display_name,
            )
        return _datatable_to_declared(table, out_id)

    if node_type == ManagedPipelineNodeType.FUNCTION_RUN.value:
        function_id = _coerce_uuid(config.get("function_id"))
        return declared_function_output(session, function_id, project)

    if node_type == ManagedPipelineNodeType.ONTOLOGY_QUERY.value:
        return DeclaredAsset(
            asset_kind=PRIMITIVE_ASSET_BUNDLE,
            asset_id=None,
            display_name="Actions"
            if config.get("record_kind") == "actions"
            else "Ontology objects",
            role=(
                ONTOLOGY_OPERATION_RUNS_ROLE
                if config.get("record_kind") == "actions"
                else ONTOLOGY_ENTITIES_ROLE
            ),
        )

    if node_type == ManagedPipelineNodeType.GEOCODE.value:
        return DeclaredAsset(
            asset_kind=PRIMITIVE_ASSET_BUNDLE,
            asset_id=None,
            display_name="Geocoded rows",
            role=GEOCODED_ROWS_ROLE,
        )

    if node_type == ManagedPipelineNodeType.WEB_ENRICH.value:
        return DeclaredAsset(
            asset_kind=PRIMITIVE_ASSET_BUNDLE,
            asset_id=None,
            display_name="Web-enriched rows",
            role=WEB_ENRICHED_ROWS_ROLE,
        )

    if node_type == ManagedPipelineNodeType.MODEL_PREDICT.value:
        # The prediction table is per (model version, input) and is only known
        # once the run finalizes, so the declared output is dynamic.
        return DeclaredAsset(
            asset_kind=AssetKind.DATATABLE.value,
            asset_id=None,
            display_name="Model predictions",
            role=MODEL_PREDICTIONS_ROLE,
        )

    if node_type == ManagedPipelineNodeType.MODEL_TRAIN.value:
        # The candidate version exists only once training finishes.
        return DeclaredAsset(
            asset_kind=MODEL_VERSION_ASSET_KIND,
            asset_id=None,
            display_name="Candidate model version",
            role=MODEL_CANDIDATE_VERSION_ROLE,
        )

    if node_type == ManagedPipelineNodeType.PROPERTY_WRITEBACK.value:
        return DeclaredAsset(
            asset_kind=PRIMITIVE_ASSET_BUNDLE,
            asset_id=None,
            display_name="Written rows",
            role=PROPERTY_WRITEBACK_ROWS_ROLE,
        )

    if node_type == ManagedPipelineNodeType.AGENT_RUN.value:
        return DeclaredAsset(
            asset_kind=PRIMITIVE_ASSET_BUNDLE,
            asset_id=None,
            display_name=str(config.get("output_name") or "Agent task outputs"),
            role=str(config.get("row_output_role") or "").strip() or None,
        )

    if node_type == ManagedPipelineNodeType.STREAM_ANALYTICS.value:
        return DeclaredAsset(
            asset_kind=PRIMITIVE_ASSET_BUNDLE,
            asset_id=None,
            display_name="Stream analytics outputs",
        )

    return None


def declared_inputs(
    session: Session,
    node: ManagedPipelineNode | ManagedPipelineNodeSpec,
    project: Project,
) -> list[DeclaredAsset]:
    """Return typed primitive inputs a downstream node consumes.

    For ``transform_run`` we surface every datatable referenced in the
    bound transform's ``inputs`` list, unless the pipeline node declares
    runtime upstream bindings. Runtime-bound transform inputs are dynamic
    (``asset_id=None``) because the upstream output table is only known
    during a run. Connector nodes can also consume upstream datatables via
    ``config.input_bindings``; this lets a connector such as Firecrawl run
    downstream of a contacts table without pretending the connector is a
    transform.
    """
    if node.node_type not in DOWNSTREAM_CONSUMER_KINDS:
        return []

    config = _config_of(node)

    if node.node_type == ManagedPipelineNodeType.CONNECTOR_SYNC.value:
        return _connector_input_bindings(config)

    if node.node_type == ManagedPipelineNodeType.DATATABLE_MATERIALIZATION.value:
        table_id = _coerce_uuid(config.get("datatable_id"))
        if table_id is None:
            return [
                DeclaredAsset(
                    asset_kind=AssetKind.DATATABLE.value,
                    asset_id=None,
                    display_name="Upstream DataTable",
                )
            ]
        return [_datatable_to_declared(_get_datatable(session, table_id, project), table_id)]

    if node.node_type == ManagedPipelineNodeType.TRANSFORM_RUN.value:
        transform_id = _coerce_uuid(config.get("transform_id"))
        if transform_id is None:
            return []
        transform = _get_transform(session, transform_id, project)
        if transform is None:
            return []
        dynamic_inputs = _transform_dynamic_input_bindings(config, transform.inputs or [])
        if dynamic_inputs:
            return dynamic_inputs
        eligible: list[tuple[uuid.UUID, Optional[str]]] = []
        for entry in transform.inputs or []:
            if not isinstance(entry, dict):
                continue
            # Query inputs and other AssetKinds are not eligible for
            # upstream-link matching in v1 (they don't correspond to a
            # single upstream datatable id).
            if entry.get("kind") != AssetKind.DATATABLE.value:
                continue
            table_id = _coerce_uuid(entry.get("id"))
            if table_id is None:
                continue
            role = str(entry.get("name") or "") or None
            eligible.append((table_id, role))

        loaded = _batch_datatables(session, [tid for tid, _ in eligible], project)
        return [
            _datatable_to_declared(loaded.get(table_id), table_id, role=role)
            for table_id, role in eligible
        ]

    if node.node_type == ManagedPipelineNodeType.FUNCTION_RUN.value:
        function_id = _coerce_uuid(config.get("function_id"))
        return declared_function_inputs(session, function_id, project)

    if node.node_type in {
        ManagedPipelineNodeType.GEOCODE.value,
        ManagedPipelineNodeType.WEB_ENRICH.value,
    }:
        return [
            DeclaredAsset(
                asset_kind=PRIMITIVE_ASSET_BUNDLE,
                asset_id=None,
                display_name="Rows to enrich",
            )
        ]

    if node.node_type in {
        ManagedPipelineNodeType.PROPERTY_WRITEBACK.value,
        ManagedPipelineNodeType.CONNECTOR_WRITE.value,
    }:
        return [
            DeclaredAsset(
                asset_kind=PRIMITIVE_ASSET_BUNDLE,
                asset_id=None,
                display_name="Rows to write",
            )
        ]

    if node.node_type == ManagedPipelineNodeType.VIDEO_ANNOTATIONS.value:
        return [
            DeclaredAsset(
                asset_kind=PRIMITIVE_ASSET_BUNDLE,
                asset_id=None,
                display_name="Rows to place on the video",
            )
        ]

    if node.node_type == ManagedPipelineNodeType.MODEL_PREDICT.value:
        # Either the table to score or, for a video model, its context table;
        # both are produced by the upstream step at run time.
        return [
            DeclaredAsset(
                asset_kind=AssetKind.DATATABLE.value,
                asset_id=None,
                display_name="Prediction input or context table",
            )
        ]

    if node.node_type == ManagedPipelineNodeType.MODEL_TRAIN.value:
        return [
            DeclaredAsset(
                asset_kind=AssetKind.DATATABLE.value,
                asset_id=None,
                display_name="Training and held-out tables",
            )
        ]

    if node.node_type == ManagedPipelineNodeType.AGENT_RUN.value:
        return [
            DeclaredAsset(
                asset_kind=PRIMITIVE_ASSET_BUNDLE,
                asset_id=None,
                display_name="Pipeline context",
            ),
            DeclaredAsset(
                asset_kind=AssetKind.DATATABLE.value,
                asset_id=None,
                display_name="Input tables",
            ),
            DeclaredAsset(
                asset_kind=AssetKind.DOCUMENT.value,
                asset_id=None,
                display_name="Input documents",
            ),
            DeclaredAsset(
                asset_kind=AssetKind.DOCUMENT_WORKSPACE.value,
                asset_id=None,
                display_name="Input documents",
            ),
        ]

    if node.node_type == ManagedPipelineNodeType.STREAM_ANALYTICS.value:
        return [
            DeclaredAsset(
                asset_kind=AssetKind.DATATABLE.value,
                asset_id=None,
                display_name="Event stream or time-series table",
            )
        ]

    if node.node_type in {
        ManagedPipelineNodeType.NOTIFICATION.value,
        ManagedPipelineNodeType.EXTERNAL_WEBHOOK.value,
    }:
        # The writeback runtime and this declaration share
        # WRITEBACK_DELIVERABLE_KINDS so the wireable kinds cannot drift
        # from the attachable kinds. Notifications additionally accept a
        # primitive bundle upstream (e.g. an ontology_query's inline rows):
        # the rows are rendered into the message body instead of an
        # artifact link. External webhooks are data-writebacks built around
        # a concrete artifact, so they keep the artifact-kind-only contract.
        declared = [
            DeclaredAsset(asset_kind=kind, asset_id=None, display_name=display_name)
            for kind, display_name in WRITEBACK_DELIVERABLE_KINDS
        ]
        if node.node_type == ManagedPipelineNodeType.NOTIFICATION.value:
            declared.append(
                DeclaredAsset(
                    asset_kind=PRIMITIVE_ASSET_BUNDLE,
                    asset_id=None,
                    display_name="Query rows",
                )
            )
        return declared

    # ``DOWNSTREAM_CONSUMER_KINDS`` is exhaustively handled above; the
    # early guard at the top of this function rejects everything else.
    # Returning [] makes a future fourth consumer kind safe-by-default
    # (no IO match, validate_upstream_link will reject any link to it)
    # until a real DeclaredAsset path is wired for that kind.
    return []


__all__ = [
    "DOWNSTREAM_CONSUMER_KINDS",
    "DeclaredAsset",
    "INPUT_BINDINGS_KEY",
    "PRIMITIVE_ASSET_BUNDLE",
    "declared_inputs",
    "declared_output",
]
