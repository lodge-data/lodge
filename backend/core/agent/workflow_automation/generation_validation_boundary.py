"""Boundary node (connector/analytics/ontology/writeback) payload validation."""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.agent.workflow_automation.generation_validation_helpers import (
    _AUTOMATION_ANALYTICS_NODE_TYPES,
    _AUTOMATION_ONTOLOGY_NODE_TYPES,
    _AUTOMATION_WRITEBACK_NODE_TYPES,
    _dependency_target,
)
from backend.models.pipelines.enums import ManagedPipelineNodeType


def validate_boundary_node_payload(session, project, payload: dict[str, Any]) -> None:
    from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
    from backend.modules.managed_pipelines.validation.refs import validate_node_config

    for index, raw in enumerate(payload.get("connector_nodes") or []):
        if not isinstance(raw, dict):
            raise ValueError(f"connector_nodes[{index}] must be an object")
        if raw.get("node_type") != ManagedPipelineNodeType.CONNECTOR_SYNC.value:
            raise ValueError("connector_nodes must use node_type connector_sync")
        _validate_connector_node(session, project, raw, f"connector_nodes[{index}]")

    has_default_writeback_upstream = bool(
        payload.get("analytics_nodes")
        or payload.get("ontology_nodes")
        or payload.get("functions")
        or payload.get("agent_nodes")
        or payload.get("connector_nodes")
    )
    for index, raw in enumerate(payload.get("analytics_nodes") or []):
        if not isinstance(raw, dict):
            raise ValueError(f"analytics_nodes[{index}] must be an object")
        node_type = str(raw.get("node_type") or "")
        if node_type not in _AUTOMATION_ANALYTICS_NODE_TYPES:
            allowed = ", ".join(sorted(_AUTOMATION_ANALYTICS_NODE_TYPES))
            raise ValueError(f"analytics_nodes[{index}].node_type must be one of: {allowed}")
        try:
            validate_node_config(
                session,
                project,
                _boundary_node_spec(raw, f"analytics_nodes[{index}]"),
            )
        except ManagedPipelineValidationError as exc:
            raise ValueError(f"analytics_nodes[{index}]: {exc}") from exc

    for index, raw in enumerate(payload.get("ontology_nodes") or []):
        if not isinstance(raw, dict):
            raise ValueError(f"ontology_nodes[{index}] must be an object")
        _resolve_operation_type_name(session, project, raw, index)
        node_type = str(raw.get("node_type") or "")
        if node_type not in _AUTOMATION_ONTOLOGY_NODE_TYPES:
            allowed = ", ".join(sorted(_AUTOMATION_ONTOLOGY_NODE_TYPES))
            raise ValueError(f"ontology_nodes[{index}].node_type must be one of: {allowed}")
        try:
            validate_node_config(
                session,
                project,
                _ontology_node_spec(raw, f"ontology_nodes[{index}]"),
            )
        except ManagedPipelineValidationError as exc:
            raise ValueError(f"ontology_nodes[{index}]: {exc}") from exc

    for index, raw in enumerate(payload.get("writeback_nodes") or []):
        if not isinstance(raw, dict):
            raise ValueError(f"writeback_nodes[{index}] must be an object")
        node_type = str(raw.get("node_type") or "")
        if node_type not in _AUTOMATION_WRITEBACK_NODE_TYPES:
            allowed = ", ".join(sorted(_AUTOMATION_WRITEBACK_NODE_TYPES))
            raise ValueError(f"writeback_nodes[{index}].node_type must be one of: {allowed}")
        # Missing delivery targets are intentionally normalized into disabled
        # placeholder nodes so the draft workflow remains testable. Full config
        # validation resumes as soon as an operator enables/configures delivery.
        if raw.get("enabled", True) is False and (
            raw.get("config") or {}
        ).get("configuration_required") is True:
            continue
        try:
            validate_node_config(
                session,
                project,
                _boundary_node_spec(
                    raw,
                    f"writeback_nodes[{index}]",
                    assume_dependency=has_default_writeback_upstream,
                ),
            )
        except ManagedPipelineValidationError as exc:
            raise ValueError(f"writeback_nodes[{index}]: {exc}") from exc

    for index, raw in enumerate(payload.get("nodes") or []):
        if not isinstance(raw, dict):
            raise ValueError(f"nodes[{index}] must be an object")
        raise ValueError(
            "nodes is not accepted for Pipeline workflow generation; "
            "use connector_nodes for first-party ingestion, functions[] for "
            "generated function code, agent_nodes for durable Lodge agent tasks, "
            "analytics_nodes for stream analytics, ontology_nodes for "
            "ontology reads (ontology_query) and row enrichment (geocode, "
            "web_enrich), and writeback_nodes for managed outputs"
        )


def _resolve_operation_type_name(
    session, project, raw: dict[str, Any], index: int
) -> None:
    """operation_type_id accepts the governed operation's NAME and resolves
    it to the UUID - agents know names (send_approved_email) long before
    ids, and a name lookup round-trip was pure thrash."""
    import uuid as uuid_module

    config = raw.get("config")
    if not isinstance(config, dict):
        return
    value = str(config.get("operation_type_id") or "").strip()
    if not value:
        return
    try:
        uuid_module.UUID(value)
        return
    except ValueError:
        pass
    from sqlmodel import select

    from backend.models.knowledge.ontology_operations import (
        OntologyOperationTypeDefinition,
    )

    row = session.exec(
        select(OntologyOperationTypeDefinition)
        .where(OntologyOperationTypeDefinition.project_id == project.id)
        .where(OntologyOperationTypeDefinition.name == value)
        .where(OntologyOperationTypeDefinition.status == "active")
    ).first()
    if row is None:
        available = session.exec(
            select(OntologyOperationTypeDefinition.name)
            .where(OntologyOperationTypeDefinition.project_id == project.id)
            .where(OntologyOperationTypeDefinition.status == "active")
        ).all()
        names = ", ".join(sorted(str(name) for name in available)) or "none"
        raise ValueError(
            f"ontology_nodes[{index}].config.operation_type_id {value!r} is "
            f"neither a UUID nor a registered operation name (available: "
            f"{names})"
        )
    config["operation_type_id"] = str(row.id)


def _boundary_node_spec(
    raw: dict[str, Any],
    field: str,
    *,
    assume_dependency: bool = False,
):
    from backend.models.pipelines.schemas import (
        ManagedPipelineDependencySpec,
        ManagedPipelineNodeSpec,
    )

    node_key = str(raw.get("node_key") or "").strip()
    if not node_key:
        raise ValueError(f"{field}.node_key is required")
    config = raw.get("config")
    if config is None:
        config = {}
    if not isinstance(config, dict):
        raise ValueError(f"{field}.config must be an object")
    dependencies: list[ManagedPipelineDependencySpec] = []
    raw_dependencies = raw.get("dependencies")
    if isinstance(raw_dependencies, list):
        dependencies = [
            ManagedPipelineDependencySpec(node_key=str(index))
            for index, _raw_dependency in enumerate(raw_dependencies)
        ]
    elif assume_dependency:
        dependencies = [ManagedPipelineDependencySpec(node_key="__generated_upstream__")]
    return ManagedPipelineNodeSpec(
        node_key=node_key,
        node_type=str(raw.get("node_type") or ""),
        display_name=raw.get("display_name"),
        config=config,
        dependencies=dependencies,
        position={},
        enabled=bool(raw.get("enabled", True)),
    )


def _ontology_node_spec(raw: dict[str, Any], field: str):
    """Build an ontology node spec shaped the way the graph builder persists it.

    The graph builder mirrors addPipelineCanvasEdge: a single-dependency
    consumer node stores its upstream in ``config.upstream_node_key`` (for the
    node types whose runtime reads it). Validation must see that same config,
    otherwise a node that names one dependency would be
    rejected here for "missing operation_run_id or upstream_node_key" even
    though the persisted node is valid.
    """
    from backend.core.agent.workflow_automation.graph_builder import (
        node_type_supports_upstream_key,
    )
    from backend.modules.managed_pipelines.typed_io import UPSTREAM_KEY

    spec = _boundary_node_spec(raw, field)
    raw_dependencies = raw.get("dependencies")
    if (
        node_type_supports_upstream_key(spec.node_type)
        and isinstance(raw_dependencies, list)
        and len(raw_dependencies) == 1
        and not str((spec.config or {}).get(UPSTREAM_KEY) or "").strip()
    ):
        spec.config = {
            **(spec.config or {}),
            UPSTREAM_KEY: _dependency_target(raw_dependencies[0], 0),
        }
    return spec


def _validate_connector_node(session, project, raw: dict[str, Any], field: str) -> None:
    from backend.core.agent.workflow_automation.connector_capabilities import (
        native_extraction_routing_error,
    )
    from backend.core.agent.workflow_automation.connector_controls import (
        connector_has_credentials,
    )
    from backend.models.connectors.configs import ConnectorConfig

    config = raw.get("config")
    if not isinstance(config, dict):
        raise ValueError(f"{field}.config must be an object")
    connector_id = config.get("connector_id")
    try:
        connector_uuid = uuid.UUID(str(connector_id))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field}.config.connector_id must be a UUID") from exc
    connector = session.get(ConnectorConfig, connector_uuid)
    if (
        connector is None
        or connector.project_id != project.id
        or connector.tenant_id != project.tenant_id
        or connector.status not in ("active", "configuration_required")
    ):
        raise ValueError(
            f"{field}.config.connector_id must reference an available first-party connector"
        )
    routing_error = native_extraction_routing_error(
        connector,
        has_credentials=connector_has_credentials(connector),
    )
    if routing_error:
        raise ValueError(f"{field} {routing_error}")
    # A configure-later connector (status ``configuration_required``) is wired as
    # a normal, enabled node. Readiness is tracked on the CONNECTOR, not the node:
    # the connector graduates to ``active`` once the operator adds its required
    # settings/credentials from the connector setup UI, and the runtime gate blocks a
    # run until then with a clear message. Keeping the node enabled avoids a
    # disable/re-enable dance that previously stranded nodes after the connector
    # was configured. Per-node config completeness is enforced downstream by
    # ``validate_connector_node_config`` when the definition is persisted.
