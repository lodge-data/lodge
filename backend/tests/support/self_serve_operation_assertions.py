from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.modules.ontology.operations import create_operation_run, execute_operation_run


def assert_recovery_route_round_trip(
    session: Session,
    *,
    exception: Entity,
    shipment: Entity,
    operations: list[OntologyOperationTypeDefinition],
    actor: Any,
) -> None:
    by_name = {operation.name: operation for operation in operations}
    _execute(session, by_name["dispatch_recovery_route"], exception, actor)
    session.refresh(exception)
    session.refresh(shipment)
    assert exception.properties["route_plan_name"] == "El Paso cross-dock recovery"
    assert exception.properties["delay_hours"] == 24
    assert exception.properties["units_at_risk"] == 2400
    assert (
        shipment.properties["planned_route"]["geometry"]
        == (exception.properties["recovery_route"]["geometry"])
    )
    assert [route["route_kind"] for route in shipment.properties["planned_route"]["routes"]] == [
        "planned",
        "alternative",
    ]
    assert (
        shipment.properties["planned_route"]["routes"][1]["geometry"]
        == exception.properties["baseline_route"]["geometry"]
    )

    _execute(session, by_name["restore_original_route"], exception, actor)
    session.refresh(exception)
    session.refresh(shipment)
    assert exception.properties["delay_hours"] == 72
    assert exception.properties["units_at_risk"] == 8400
    assert (
        shipment.properties["planned_route"]["geometry"]
        == (exception.properties["baseline_route"]["geometry"])
    )
    assert (
        shipment.properties["planned_route"]["routes"][1]["geometry"]
        == exception.properties["recovery_route"]["geometry"]
    )

    _execute(session, by_name["dispatch_recovery_route"], exception, actor)
    session.refresh(exception)


def _execute(
    session: Session,
    operation: OntologyOperationTypeDefinition,
    target: Entity,
    actor: Any,
) -> None:
    run = create_operation_run(
        session,
        operation_type=operation,
        target_entity=target,
        parameters={},
        actor_id=actor.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    execute_operation_run(
        session,
        run=run,
        actor_id=actor.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    session.flush()
    assert run.status == "succeeded"
