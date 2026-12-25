"""Automation authors prefer durable operations without losing override freedom."""

from __future__ import annotations

from types import SimpleNamespace

from backend.core.agent.workflow_automation.contract import automation_builder_contract
from backend.core.agent.workflow_automation.operational_authoring import (
    operational_authoring_advisories,
)


def _nodes(*node_types: str) -> list[SimpleNamespace]:
    return [SimpleNamespace(node_type=node_type) for node_type in node_types]


def test_contract_defaults_stateful_work_to_governed_operations() -> None:
    contract = automation_builder_contract()

    posture = contract["authoring_posture"]
    assert "not the system of record" in posture["default"]
    assert "explicitly requests" in posture["explicit_override"]
    assert "idempotent retry, resume, and recovery" in posture["required_operational_capabilities"]
    assert any("agent-to-agent row chain" in rule for rule in contract["planning_order"])


def test_multi_agent_chain_without_operations_gets_non_blocking_advisory() -> None:
    advisories = operational_authoring_advisories(_nodes("agent_run", "agent_run"))

    assert advisories == [
        {
            "code": "agent_chain_without_operational_state",
            "severity": "warning",
            "message": advisories[0]["message"],
        }
    ]
    assert "explicitly requested" in advisories[0]["message"]


def test_single_bounded_agent_task_is_not_mislabeled_stateful_chain() -> None:
    assert operational_authoring_advisories(_nodes("agent_run")) == []


def test_contract_routes_outbound_delivery_through_governed_operations() -> None:
    contract = automation_builder_contract()

    delivery_rule = next(rule for rule in contract["planning_order"] if "Outbound delivery" in rule)
    assert "execution_adapter='email'" in delivery_rule
    assert "never a notification" in delivery_rule


def _register_operational_model(session, project) -> None:
    from backend.models.knowledge.entity_type_definitions import (
        STRATUM_OPERATIONAL,
        EntityTypeDefinition,
    )
    from backend.models.knowledge.ontology_operations import (
        OntologyOperationTypeDefinition,
    )

    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="message_decision_packet",
            display_name="Message Decision Packet",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "drafting",
                "states": [
                    {"name": "drafting", "display_name": "Drafting"},
                    {"name": "approved", "display_name": "Approved"},
                    {"name": "sent", "terminal": True, "display_name": "Sent"},
                ],
            },
        )
    )
    for op_name in ("approve_message", "send_approved_message"):
        session.add(
            OntologyOperationTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=op_name,
                display_name=op_name.replace("_", " ").title(),
                target_entity_type="message_decision_packet",
            )
        )
    session.commit()


def _query_node(node_key: str, entity_type: str) -> SimpleNamespace:
    return SimpleNamespace(
        node_key=node_key,
        node_type="ontology_query",
        config={"entity_type": entity_type},
        dependencies=[],
    )


def test_notification_delivering_operational_rows_gets_advisory(db_session, project) -> None:
    _register_operational_model(db_session, project)
    nodes = [
        _query_node("load_approved_messages", "message_decision_packet"),
        SimpleNamespace(
            node_key="send_approved_email",
            node_type="notification",
            config={
                "upstream_node_key": "load_approved_messages",
                "destination": "email",
            },
            dependencies=[],
        ),
    ]

    advisories = operational_authoring_advisories(nodes, session=db_session, project_id=project.id)

    codes = [entry["code"] for entry in advisories]
    assert "notification_delivery_of_operational_rows" in codes
    message = next(
        entry["message"]
        for entry in advisories
        if entry["code"] == "notification_delivery_of_operational_rows"
    )
    assert "send_approved_email" in message
    assert "execution_adapter='email'" in message


def test_world_stratum_reads_stay_advisory_free(db_session, project) -> None:
    from backend.models.knowledge.entity_type_definitions import (
        STRATUM_WORLD,
        EntityTypeDefinition,
    )

    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="person",
            display_name="Person",
            stratum=STRATUM_WORLD,
            operational_config={},
        )
    )
    db_session.commit()
    nodes = [_query_node("load_people", "person")]

    assert operational_authoring_advisories(nodes, session=db_session, project_id=project.id) == []


def test_agent_authored_plural_entity_types_shape_fires_advisory(db_session, project) -> None:
    _register_operational_model(db_session, project)
    # The build agent's tool schema authors entity_types as an ARRAY; the
    # advisory must fire for that canonical shape, not only legacy singular.
    nodes = [
        SimpleNamespace(
            node_key="load_approved_messages",
            node_type="ontology_query",
            config={"entity_types": ["message_decision_packet"]},
            dependencies=[],
        ),
        SimpleNamespace(
            node_key="agent-prepare",
            node_type="agent_run",
            config={},
            dependencies=[],
        ),
    ]

    advisories = operational_authoring_advisories(nodes, session=db_session, project_id=project.id)

    assert "operational_reads_without_operation_nodes" in [entry["code"] for entry in advisories]


def test_in_app_digest_notification_is_not_flagged(db_session, project) -> None:
    _register_operational_model(db_session, project)
    nodes = [
        _query_node("load_approved_messages", "message_decision_packet"),
        SimpleNamespace(
            node_key="daily_digest",
            node_type="notification",
            config={
                "upstream_node_key": "load_approved_messages",
                "destination": "in_app",
            },
            dependencies=[],
        ),
    ]

    advisories = operational_authoring_advisories(nodes, session=db_session, project_id=project.id)

    assert "notification_delivery_of_operational_rows" not in [
        entry["code"] for entry in advisories
    ]
