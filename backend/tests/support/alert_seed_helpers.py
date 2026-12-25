"""Seeding for the alerts-on-the-map tests: an operational object with a place.

The alerts surface sits on the intersection of two type declarations that no
other test module needs together. An operational rule may only target an
``operational`` stratum type, and the geographic reads only return entities
whose type carries a visible ``geo_binding``. A facility seeded for the region
probe is in the ``world`` stratum and cannot carry a rule; a lifecycle object
seeded for the rules tests declares no binding and can never appear on a map.

Everything here writes the ORM rows directly rather than going through the
authoring services, because these tests vary ``project_branch_id`` -- and a
branch is a contextvar the services read, not an argument they take.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.operational_rules import (
    OperationalRule,
    OperationalRuleFiring,
)
from backend.models.projects.projects import Project
from backend.tests.support.geo_seed_helpers import LAT_LON_BINDING, LAT_LON_PROPERTIES

#: The states the seeded type declares. ``stuck`` is the one the alerts tests
#: fire on, and it exists as a DECLARED state so the operation filter in the
#: detail panel ("which operations admit the state this object is in") has
#: something real to match against.
FACILITY_STATES: list[dict[str, str]] = [
    {"name": "running", "display_name": "Running"},
    {"name": "stuck", "display_name": "Stuck"},
]


def operational_facility_type(
    session: Session,
    project: Project,
    *,
    name: str = "facility",
    geo_binding: dict[str, Any] | None = None,
    project_branch_id: uuid.UUID | None = None,
) -> EntityTypeDefinition:
    """A type that is both placeable and in a lifecycle.

    ``geo_binding={}`` is a type that declares none, which is how a branch
    takes a whole type off its own map.
    """

    definition = EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=project_branch_id,
        name=name,
        display_name=name.replace("_", " ").title(),
        stratum=STRATUM_OPERATIONAL,
        properties=list(LAT_LON_PROPERTIES),
        geo_binding=dict(LAT_LON_BINDING) if geo_binding is None else dict(geo_binding),
        operational_config={
            "enabled": True,
            "initial_state": "running",
            "states": [dict(state) for state in FACILITY_STATES],
        },
    )
    session.add(definition)
    session.flush()
    return definition


def operation_type(
    session: Session,
    project: Project,
    *,
    name: str = "restart",
    target_entity_type: str = "facility",
    allowed_source_states: list[str] | None = None,
    resulting_state: str | None = None,
) -> OntologyOperationTypeDefinition:
    """An action the rule can propose, and the detail panel can offer."""

    definition = OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=name.replace("_", " ").title(),
        target_entity_type=target_entity_type,
        allowed_source_states=list(allowed_source_states or []),
        resulting_state=resulting_state,
    )
    session.add(definition)
    session.flush()
    return definition


def alert_rule(
    session: Session,
    project: Project,
    *,
    operation_type_id: uuid.UUID,
    name: str = "restart when stuck",
    severity: str = "warning",
    entity_type: str = "facility",
    archived_at: Any = None,
    project_branch_id: uuid.UUID | None = None,
) -> OperationalRule:
    rule = OperationalRule(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=project_branch_id,
        name=name,
        entity_type=entity_type,
        trigger_kind="state_dwell",
        trigger_config={"state": "stuck", "threshold_seconds": 3600},
        operation_type_id=operation_type_id,
        severity=severity,
        enabled=True,
        archived_at=archived_at,
    )
    session.add(rule)
    session.flush()
    return rule


def operation_run(
    session: Session,
    project: Project,
    *,
    operation_type_id: uuid.UUID,
    target_entity_id: uuid.UUID,
    status: str = "pending_approval",
    error: str | None = None,
    project_branch_id: uuid.UUID | None = None,
) -> OntologyOperationRun:
    run = OntologyOperationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=project_branch_id,
        operation_type_id=operation_type_id,
        target_entity_id=target_entity_id,
        status=status,
        error=error,
    )
    session.add(run)
    session.flush()
    return run


def rule_firing(
    session: Session,
    project: Project,
    *,
    rule_id: uuid.UUID,
    entity_id: uuid.UUID | None,
    occurrence_key: str,
    status: str = "succeeded",
    error: str | None = None,
    operation_run_id: uuid.UUID | None = None,
    project_branch_id: uuid.UUID | None = None,
) -> OperationalRuleFiring:
    firing = OperationalRuleFiring(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=project_branch_id,
        rule_id=rule_id,
        entity_id=entity_id,
        occurrence_key=occurrence_key,
        status=status,
        error=error,
        operation_run_id=operation_run_id,
    )
    session.add(firing)
    session.flush()
    return firing


__all__ = [
    "FACILITY_STATES",
    "alert_rule",
    "operation_run",
    "operation_type",
    "operational_facility_type",
    "rule_firing",
]
