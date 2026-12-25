"""Advisories that keep stateful automations centered on durable operations."""

from __future__ import annotations

import uuid
from typing import Any, Iterable, Optional

from sqlmodel import Session, col, select

#: Nothing in a pipeline acts on an operational object any more. These node
#: types were removed; an author reaching for them is reaching for an
#: operational rule.
_GOVERNED_OPERATION_NODE_TYPES: frozenset[str] = frozenset()


def operational_authoring_advisories(
    nodes: Iterable[Any],
    *,
    session: Optional[Session] = None,
    project_id: Optional[uuid.UUID] = None,
) -> list[dict[str, str]]:
    """Flag workflows that read or deliver operational state without governing it.

    These are deliberately advisory. Operators remain free to request a
    lightweight/stateless chain explicitly; the builder receives concrete
    warnings instead of hard rejections. With ``session``/``project_id`` the
    checks become state-aware: they name the exact operational object types
    the workflow reads and the governed operations it fails to execute.
    """

    node_list = list(nodes)
    advisories = _agent_chain_advisories(node_list)
    if session is not None and project_id is not None:
        advisories.extend(_stateful_read_advisories(session, project_id, node_list))
    return advisories


def _agent_chain_advisories(node_list: list[Any]) -> list[dict[str, str]]:
    node_types = [_node_type(node) for node in node_list]
    agent_count = node_types.count("agent_run")
    has_governed_operations = any(
        node_type in _GOVERNED_OPERATION_NODE_TYPES for node_type in node_types
    )
    if agent_count < 2 or has_governed_operations:
        return []
    return [
        {
            "code": "agent_chain_without_operational_state",
            "severity": "warning",
            "message": (
                "This workflow chains multiple agent tasks without a governed "
                "operation boundary. For stateful business work, use durable "
                "ontology objects; author an operational RULE for identity, state, "
                "approvals, audit, retry, "
                "and recovery. Keep the agent-only chain only when the operator "
                "explicitly requested a lightweight/stateless design."
            ),
        }
    ]


def _stateful_read_advisories(
    session: Session,
    project_id: uuid.UUID,
    node_list: list[Any],
) -> list[dict[str, str]]:
    queried_types_by_node_key: dict[str, set[str]] = {}
    for node in node_list:
        if _node_type(node) == "ontology_query":
            queried = _queried_entity_types(_node_config(node))
            if queried:
                queried_types_by_node_key[_node_key(node)] = queried
    if not queried_types_by_node_key:
        return []

    operations_by_type = _governed_operations_by_type(
        session,
        project_id=project_id,
        entity_types=set().union(*queried_types_by_node_key.values()),
    )
    if not operations_by_type:
        return []

    advisories: list[dict[str, str]] = []
    # Coarse on purpose: any propose/execute node clears the read advisory,
    # even for other object types. An advisory that under-fires beats one
    # that nags a workflow already using the governed machinery.
    has_operation_nodes = any(
        False
        for node in node_list
    )
    if not has_operation_nodes:
        detail = "; ".join(
            f"{entity_type} ({', '.join(op_names)})"
            for entity_type, op_names in sorted(operations_by_type.items())
        )
        advisories.append(
            {
                "code": "operational_reads_without_operation_nodes",
                "severity": "warning",
                "message": (
                    "This workflow reads operational objects whose governed "
                    f"operations it never proposes or executes: {detail}. "
                    "Object states will not advance and no sends, approvals, or "
                    "transitions will happen from this workflow. Drive actions "
                    "through an operational rule (create the "
                    "needed operation type first, e.g. execution_adapter='email' "
                    "for outbound sends), or confirm this workflow is "
                    "intentionally read-only reporting."
                ),
            }
        )

    for node in node_list:
        # Only outbound-delivery notifications (email destination or an alert
        # channel) are flagged; in_app digests are the blessed human-alert use
        # of a notification node. External webhooks never carry rows (the
        # writeback runtime drops them), so they are not delivery here.
        if _node_type(node) != "notification":
            continue
        config = _node_config(node)
        is_outbound = (
            str(config.get("destination") or "").strip() == "email"
            or bool(config.get("channel_id"))
        )
        if not is_outbound:
            continue
        upstream_key = str(config.get("upstream_node_key") or "").strip()
        if not upstream_key:
            dependency_keys = _dependency_keys(node)
            upstream_key = dependency_keys[0] if dependency_keys else ""
        queried = queried_types_by_node_key.get(upstream_key) or set()
        governed = sorted(queried & set(operations_by_type))
        if not governed:
            continue
        advisories.append(
            {
                "code": "notification_delivery_of_operational_rows",
                "severity": "warning",
                "message": (
                    f"Node {_node_key(node)!r} delivers rows of the operational "
                    f"object(s) {', '.join(governed)} through a notification "
                    "node. A notification is a human alert, not a delivery "
                    "mechanism: outbound delivery of operational content "
                    "belongs in a governed operation with "
                    "execution_adapter='email', fired by an operational rule, "
                    "so every send is approved, state-tracked, and audited."
                ),
            }
        )
    return advisories


def _governed_operations_by_type(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_types: set[str],
) -> dict[str, list[str]]:
    """Map each queried operational-stratum type to its governed operation names."""
    from backend.models.knowledge.entity_type_definitions import (
        STRATUM_OPERATIONAL,
        EntityTypeDefinition,
    )
    from backend.models.knowledge.ontology_operations import (
        OntologyOperationTypeDefinition,
    )

    operational_types = set(
        session.exec(
            select(EntityTypeDefinition.name)
            .where(EntityTypeDefinition.project_id == project_id)
            .where(col(EntityTypeDefinition.name).in_(sorted(entity_types)))
            .where(EntityTypeDefinition.stratum == STRATUM_OPERATIONAL)
        ).all()
    )
    if not operational_types:
        return {}
    rows = session.exec(
        select(
            OntologyOperationTypeDefinition.target_entity_type,
            OntologyOperationTypeDefinition.name,
        )
        .where(OntologyOperationTypeDefinition.project_id == project_id)
        .where(OntologyOperationTypeDefinition.status == "active")
        .where(
            col(OntologyOperationTypeDefinition.target_entity_type).in_(
                sorted(operational_types)
            )
        )
        .order_by(col(OntologyOperationTypeDefinition.name))
    ).all()
    operations_by_type: dict[str, list[str]] = {}
    for target_entity_type, name in rows:
        operations_by_type.setdefault(target_entity_type, []).append(name)
    return operations_by_type


def _queried_entity_types(config: dict[str, Any]) -> set[str]:
    """Entity types an ontology_query node reads: plural first, legacy singular kept."""
    types: set[str] = set()
    raw_plural = config.get("entity_types")
    if isinstance(raw_plural, list):
        types.update(
            text for text in (str(item or "").strip() for item in raw_plural) if text
        )
    singular = str(config.get("entity_type") or "").strip()
    if singular:
        types.add(singular)
    return types


def _node_type(node: Any) -> str:
    return str(getattr(node, "node_type", "") or "")


def _node_key(node: Any) -> str:
    return str(getattr(node, "node_key", "") or "")


def _node_config(node: Any) -> dict[str, Any]:
    config = getattr(node, "config", None)
    return config if isinstance(config, dict) else {}


def _dependency_keys(node: Any) -> list[str]:
    keys: list[str] = []
    for dep in getattr(node, "dependencies", None) or []:
        if isinstance(dep, dict):
            key = str(dep.get("node_key") or "").strip()
        else:
            key = str(getattr(dep, "node_key", "") or "").strip()
        if key:
            keys.append(key)
    return keys


__all__ = ["operational_authoring_advisories"]
