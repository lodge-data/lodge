"""Connector-derived managed-pipeline node definitions."""

from __future__ import annotations

from backend.core.connectors.sources import SourceRegistry
from backend.models.pipelines import ManagedPipelineNodeType
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.nodes.constants import (
    COMMON_UPSTREAM_OPTIONAL,
    CONNECTOR_ASSET_KIND_BY_OUTPUT_KIND,
    CONNECTOR_OUTPUT_EVENT_BY_KIND,
    NODE_PROGRESS_EVENT,
    PRIMITIVE_ASSET_BUNDLE,
)
from backend.modules.managed_pipelines.nodes.types import (
    PipelineNodeDefinition,
    PipelineNodePort,
)


def _connector_declared_output_kinds(source_cls: type) -> tuple[str, ...]:
    output_kinds = tuple(getattr(source_cls, "OUTPUT_KINDS", ()) or ())
    return output_kinds or ("documents", "tables")


def _connector_materialized_asset_kinds(source_cls: type) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            CONNECTOR_ASSET_KIND_BY_OUTPUT_KIND.get(kind, kind)
            for kind in _connector_declared_output_kinds(source_cls)
        )
    )


def _connector_output_ports(source_cls: type) -> tuple[PipelineNodePort, ...]:
    ports: list[PipelineNodePort] = [
        PipelineNodePort(
            key="assets",
            label="Primitive assets",
            asset_kind=PRIMITIVE_ASSET_BUNDLE,
            direction="output",
            cardinality="many",
        )
    ]
    for output_kind in _connector_declared_output_kinds(source_cls):
        if output_kind == "tables":
            ports.append(
                PipelineNodePort(
                    key="tables",
                    label="Synced tables",
                    asset_kind=AssetKind.DATATABLE.value,
                    direction="output",
                    cardinality="many",
                    required=False,
                )
            )
        elif output_kind == "documents":
            ports.append(
                PipelineNodePort(
                    key="documents",
                    label="Synced documents",
                    asset_kind=AssetKind.DOCUMENT.value,
                    direction="output",
                    cardinality="many",
                    required=False,
                )
            )
    return tuple(ports)


def _connector_emitted_events(source_cls: type) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            event
            for kind in _connector_declared_output_kinds(source_cls)
            if (event := CONNECTOR_OUTPUT_EVENT_BY_KIND.get(kind))
        )
    )


def is_live_source(features: dict | None) -> bool:
    """A live source receives messages as they arrive instead of syncing a snapshot."""

    return (features or {}).get("root_pipeline") == "live_mapped"


def is_live_connector_type(connector_type: str) -> bool:
    from backend.core.connectors.sources.registry import SourceRegistryError

    try:
        return is_live_source(SourceRegistry.get(connector_type).spec().features)
    except (NotImplementedError, SourceRegistryError):
        return False


_SEED_PORT = PipelineNodePort(
    key="seed",
    label="Seed DataTables",
    asset_kind=AssetKind.DATATABLE.value,
    direction="input",
    cardinality="many",
    required=False,
)


def connector_node_definition(connector_type: str) -> PipelineNodeDefinition:
    source_cls = SourceRegistry.get(connector_type)
    spec = source_cls.spec()
    live = is_live_source(spec.features)
    return PipelineNodeDefinition(
        key=f"connector:{spec.connector_type}",
        node_type=ManagedPipelineNodeType.CONNECTOR_SYNC.value,
        category="connector",
        label=spec.display_name,
        description=(
            f"Receive {spec.display_name} messages as they arrive, one DataTable row per reading."
            if live
            else f"Sync {spec.display_name} into Lodge primitive assets."
        ),
        icon="plug",
        color="sky",
        draft_config_schema={
            "type": "object",
            "properties": {
                "config": spec.config_schema,
                "credentials": spec.credentials_schema,
            },
        },
        executable_required_config=frozenset({"connector_id"}),
        step_asset=("connector", "connector_id"),
        optional_config=frozenset(
            {
                "connector_type",
                "connector_config",
                "stream_names",
                "sync_mode",
                "dispatch_mode",
                "skip_border_ontology",
                "suppress_connector_outputs",
            }
        )
        | COMMON_UPSTREAM_OPTIONAL,
        default_config={
            "connector_type": spec.connector_type,
            "dispatch_mode": "pipeline",
        },
        # Messages reach a live source from the gateway, never from upstream tables.
        input_ports=() if live else (_SEED_PORT,),
        output_ports=_connector_output_ports(source_cls),
        emitted_events=_connector_emitted_events(source_cls),
        progress_events=(NODE_PROGRESS_EVENT,),
        materialized_asset_kinds=_connector_materialized_asset_kinds(source_cls),
        runtime_handler="connector_sync",
        concrete_type=spec.connector_type,
    )


__all__ = ["connector_node_definition", "is_live_connector_type", "is_live_source"]
