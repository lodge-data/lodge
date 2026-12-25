"""Sensor helpers for managed pipeline graph views."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlmodel import Session, col, select

from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.registry import SourceRegistryError
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import ManagedPipelineNode, ManagedPipelineNodeType
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.transforms import Transform
from backend.models.workspaces.network_mappings import NetworkMapping
from backend.modules.asset_graph.sensors import SensorDefinition, all_sensors, matches
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.nodes import (
    base_definition_for_node_type,
    definition_for_node_config,
)

_CONNECTOR_OUTPUT_EVENT_BY_KIND = {
    "tables": "datatable.materialized",
    "documents": "document.chunks.materialized",
}


def _connector_emitted_verbs(
    session: Session,
    project: Project,
    node: ManagedPipelineNode,
) -> set[str]:
    config = node.config or {}
    connector_type: str | None = None
    connector_config: dict[str, Any] = {}
    raw_connector_id = config.get("connector_id")
    connector_id = _coerce_uuid_or_none(raw_connector_id)
    if connector_id is not None:
        connector = visible_scoped_row_or_none(session, ConnectorConfig, connector_id)
        if (
            connector is not None
            and connector.project_id == project.id
            and connector.tenant_id == project.tenant_id
        ):
            connector_type = connector.connector_type
            connector_config = dict(connector.config_json or {})
    if connector_type is None and isinstance(config.get("connector_type"), str):
        connector_type = str(config["connector_type"])
    if connector_type is None:
        return set()
    try:
        source_cls = SourceRegistry.get(connector_type)
    except SourceRegistryError:
        return set()
    try:
        output_kinds = source_cls.preview_output_kinds(connector_config)
    except Exception:
        output_kinds = tuple(getattr(source_cls, "OUTPUT_KINDS", ()) or ())
    return {
        event
        for output_kind in output_kinds
        if (event := _CONNECTOR_OUTPUT_EVENT_BY_KIND.get(output_kind))
    }


def _transform_emitted_verbs(
    session: Session,
    project: Project,
    node: ManagedPipelineNode,
) -> set[str]:
    transform_id = _coerce_uuid_or_none((node.config or {}).get("transform_id"))
    if transform_id is None:
        return set()
    transform = session.get(Transform, transform_id)
    if (
        transform is None
        or transform.project_id != project.id
        or transform.tenant_id != project.tenant_id
    ):
        return set()
    output_kind = transform.output_asset_kind or AssetKind.DATATABLE.value
    if output_kind == AssetKind.DATATABLE.value:
        return {"datatable.materialized"}
    if output_kind == AssetKind.DOCUMENT.value:
        return {"document.chunks.materialized"}
    return set()


def _coerce_uuid_or_none(value: Any) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _pipeline_emitted_verbs(
    session: Session,
    project: Project,
    nodes: list[ManagedPipelineNode],
) -> frozenset[str]:
    emitted: set[str] = set()
    for node in nodes:
        if node.node_type == ManagedPipelineNodeType.CONNECTOR_SYNC.value:
            emitted |= _connector_emitted_verbs(session, project, node)
            continue
        if node.node_type == ManagedPipelineNodeType.TRANSFORM_RUN.value:
            emitted |= _transform_emitted_verbs(session, project, node)
            continue
        definition = definition_for_node_config(
            node.node_type,
            node.config or {},
        ) or base_definition_for_node_type(node.node_type)
        if definition is not None:
            emitted |= set(definition.emitted_events)
    return frozenset(emitted)


def _tabular_ontology_bindings(
    session: Session,
    datatable_ids: set[uuid.UUID],
    *,
    project_id: uuid.UUID,
) -> list[dict[str, Any]]:
    if not datatable_ids:
        return []
    # Defense-in-depth: scope by project_id even though the
    # datatable_ids already came from this project's pipeline outputs.
    # Keeps cross-tenant leak impossible if a future shared-asset
    # feature loosens the upstream filter.
    mappings = session.scalars(
        select(TabularOntologyMapping)
        .where(TabularOntologyMapping.project_id == project_id)
        .where(col(TabularOntologyMapping.datatable_id).in_(list(datatable_ids)))
        .where(TabularOntologyMapping.status == "active")
        .order_by(col(TabularOntologyMapping.created_at).asc())
    ).all()
    if not mappings:
        return []
    mapping_ids = [m.id for m in mappings]
    # Only completed runs count as "last ran". An in-flight or failed
    # run that *started* later than a completed one would otherwise
    # shadow the actual last-fresh-data timestamp -- the operator
    # wants to know when fresh data last landed, not the most recent
    # attempt. Order by ``completed_at`` so the first hit per mapping
    # is the genuine latest-completed run.
    runs = session.scalars(
        select(TabularOntologyMaterializationRun)
        .where(col(TabularOntologyMaterializationRun.mapping_id).in_(mapping_ids))
        .where(TabularOntologyMaterializationRun.status == "completed")
        .order_by(col(TabularOntologyMaterializationRun.completed_at).desc().nullslast())
    ).all()
    latest_by_mapping: dict[uuid.UUID, TabularOntologyMaterializationRun] = {}
    for run in runs:
        if run.completed_at is None:
            continue
        latest_by_mapping.setdefault(run.mapping_id, run)
    bindings: list[dict[str, Any]] = []
    for mapping in mappings:
        latest_run = latest_by_mapping.get(mapping.id)
        bindings.append(
            {
                "kind": "tabular_ontology_mapping",
                "id": str(mapping.id),
                "label": mapping.name,
                "datatable_id": str(mapping.datatable_id),
                "last_run_status": latest_run.status if latest_run else None,
                "last_run_at": (
                    latest_run.completed_at.isoformat()
                    if latest_run and latest_run.completed_at is not None
                    else None
                ),
            }
        )
    return bindings


def _network_mapping_bindings(
    session: Session,
    datatable_ids: set[uuid.UUID],
    *,
    project_id: uuid.UUID,
) -> list[dict[str, Any]]:
    if not datatable_ids:
        return []
    mappings = session.scalars(
        select(NetworkMapping)
        .where(NetworkMapping.project_id == project_id)
        .where(col(NetworkMapping.node_table_id).in_(list(datatable_ids)))
        .order_by(col(NetworkMapping.created_at).asc())
    ).all()
    return [
        {
            "kind": "network_mapping",
            "id": str(mapping.id),
            "label": mapping.display_name,
            "datatable_id": str(mapping.node_table_id),
            "last_run_status": None,
            "last_run_at": None,
        }
        for mapping in mappings
    ]


_SENSOR_BINDINGS_FETCHERS: dict[
    str,
    tuple[Any, str],
] = {
    "tabular-ontology-on-datatable-materialized": (
        _tabular_ontology_bindings,
        "tabular_ontology_mapping",
    ),
    "network-mappings-on-datatable-materialized": (
        _network_mapping_bindings,
        "network_mapping",
    ),
}


def _sensor_relevant_to_pipeline(
    sensor_defn: SensorDefinition, emitted_verbs: frozenset[str]
) -> bool:
    if not emitted_verbs:
        return False
    for verb in emitted_verbs:
        if matches(verb, sensor_defn.verb_patterns):
            return True
    return False


def _sensor_rows_for_pipeline(
    session: Session,
    *,
    project: Project,
    nodes: list[ManagedPipelineNode],
    output_dt_ids: set[uuid.UUID],
) -> list[dict[str, Any]]:
    """``output_dt_ids`` is passed in so callers (build_pipeline_graph)
    can share one ``_pipeline_output_datatable_ids`` scan with the
    ``output_datatables`` lookup. Independent calls would each run the
    JSONB-scan over up to 200 run nodes -- cheap individually, but
    repeated on every dashboard tick."""
    emitted = _pipeline_emitted_verbs(session, project, nodes)
    rows: list[dict[str, Any]] = []
    for sensor_defn in all_sensors():
        if not _sensor_relevant_to_pipeline(sensor_defn, emitted):
            continue
        bindings: list[dict[str, Any]] = []
        binding_target: Optional[str] = None
        fetcher_entry = _SENSOR_BINDINGS_FETCHERS.get(sensor_defn.name)
        if fetcher_entry is not None:
            fetcher, binding_target = fetcher_entry
            bindings = fetcher(session, output_dt_ids, project_id=project.id)
        rows.append(
            {
                "name": sensor_defn.name,
                "verb_patterns": list(sensor_defn.verb_patterns),
                "target_asset_keys": sorted(sensor_defn.targets),
                "description": sensor_defn.description,
                "enabled": True,
                "bindings": bindings,
                "binding_target": binding_target,
            }
        )
    return rows


__all__ = ["_sensor_rows_for_pipeline"]
