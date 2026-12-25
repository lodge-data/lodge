"""An action can target a world record (a part, a vendor, a person), which has no states."""

from __future__ import annotations

from typing import Any

import pytest
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    STRATUM_WORLD,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_ONE,
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    OperationValidationError,
    available_operation_types_for_entity,
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.object_state import current_state_for_entity

pytestmark = pytest.mark.unit

_REVIEW_STATES = {
    "enabled": True,
    "initial_state": "open",
    "states": [
        {"name": "open", "display_name": "Open"},
        {"name": "blocked", "display_name": "Blocked"},
    ],
}


def _types(session: Session, project: Project) -> None:
    session.add_all(
        [
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="vendor",
                display_name="Vendor",
                stratum=STRATUM_WORLD,
                operational_config={},
                properties=[{"name": "status_note", "type": "string"}],
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="purchase_order",
                display_name="Purchase order",
                stratum=STRATUM_OPERATIONAL,
                operational_config=_REVIEW_STATES,
            ),
            RelationshipTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="supplied_by",
                display_name="Supplied by",
                from_entity_type="purchase_order",
                to_entity_type="vendor",
                cardinality=CARDINALITY_MANY_TO_ONE,
                properties=[],
            ),
        ]
    )
    session.commit()


def _entity(session: Session, project: Project, entity_type: str, name: str) -> Entity:
    row = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        properties={},
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _vendor_action(session: Session, project: Project, admin_user, effects: list[dict[str, Any]]):
    return create_operation_type(
        session,
        project=project,
        name="hold_vendor",
        display_name="Hold vendor",
        target_entity_type="vendor",
        parameter_schema={
            "type": "object",
            "properties": {"order_ids": {"type": "array", "items": {"type": "string"}}},
        },
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        effect_schema={"version": 1, "effects": effects},
        actor_id=admin_user.id,
    )


def _execute(session: Session, operation_type, target: Entity, admin_user, parameters):
    run = create_operation_run(
        session,
        operation_type=operation_type,
        target_entity=target,
        parameters=parameters,
        actor_id=admin_user.id,
        proposed_by_kind="managed_pipeline",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execute_operation_run(
        session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    session.commit()
    session.refresh(run)
    return run


_HOLD_EFFECTS = [
    {"kind": "update_target_properties", "properties": {"status_note": {"value": "on hold"}}},
    {
        "kind": "create_relationship",
        "relationship_type": "supplied_by",
        "from_ref": "param_all:order_ids",
        "to_ref": "target",
    },
    {"kind": "update_entity_state", "entity_ref": "param_all:order_ids", "state": "blocked"},
]


def test_an_action_on_a_vendor_changes_it_and_its_orders_without_giving_it_a_state(
    db_session: Session, project: Project, admin_user
) -> None:
    _types(db_session, project)
    vendor = _entity(db_session, project, "vendor", "Acme Castings")
    orders = [_entity(db_session, project, "purchase_order", f"PO-{i}") for i in range(3)]
    operation = _vendor_action(db_session, project, admin_user, _HOLD_EFFECTS)

    assert [op.id for op in available_operation_types_for_entity(db_session, entity=vendor)] == [
        operation.id
    ]
    run = _execute(
        db_session, operation, vendor, admin_user, {"order_ids": [str(o.id) for o in orders]}
    )

    assert run.status == "succeeded", run.error
    db_session.refresh(vendor)
    assert vendor.properties["status_note"] == "on hold"
    links = db_session.exec(
        select(EntityRelationship).where(EntityRelationship.relationship_type == "supplied_by")
    ).all()
    assert {(link.from_entity_id, link.to_entity_id) for link in links} == {
        (order.id, vendor.id) for order in orders
    }
    assert {current_state_for_entity(db_session, order) for order in orders} == {"blocked"}
    vendor_states = db_session.exec(
        select(OntologyObjectState).where(OntologyObjectState.entity_id == vendor.id)
    ).all()
    assert vendor_states == []


@pytest.mark.parametrize(
    "effect",
    [
        {"kind": "update_entity_state", "state": "blocked"},
        {"kind": "update_entity_state", "entity_ref": "target", "state": "blocked"},
        {"kind": "update_entity", "entity_ref": "target", "state": "blocked"},
    ],
)
def test_an_action_on_a_vendor_cannot_move_the_vendors_own_state(
    db_session: Session, project: Project, admin_user, effect
) -> None:
    _types(db_session, project)

    with pytest.raises(
        OperationValidationError, match=r"effect_schema\.effects\[0\]\.state.*linked operational"
    ):
        _vendor_action(db_session, project, admin_user, [effect])


def test_an_action_on_a_merged_away_vendor_is_refused_by_name(
    db_session: Session, project: Project, admin_user, monkeypatch: pytest.MonkeyPatch
) -> None:
    _types(db_session, project)
    merged = _entity(db_session, project, "vendor", "Acme Castings Inc")
    survivor = _entity(db_session, project, "vendor", "Acme Castings")
    operation = _vendor_action(db_session, project, admin_user, _HOLD_EFFECTS[:1])
    monkeypatch.setattr(
        "backend.modules.ontology.operations.merged_object_state.fold_targets",
        lambda session, *, project_id, entity_ids: {
            entity_id: survivor.id if entity_id == merged.id else entity_id
            for entity_id in entity_ids
        },
    )

    with pytest.raises(OperationValidationError, match="merged into another record") as caught:
        _execute(db_session, operation, merged, admin_user, {})
    assert str(survivor.id) not in str(caught.value)


@pytest.mark.parametrize(
    ("trigger_kind", "trigger_config"),
    [
        ("state_entered", {"state": "blocked"}),
        ("state_dwell", {"state": "blocked", "threshold_seconds": 60}),
        ("schedule", {"schedule": "0 9 * * *", "state": "blocked"}),
    ],
)
def test_a_rule_on_a_vendor_cannot_watch_a_state(
    db_session: Session, project: Project, admin_user, trigger_kind, trigger_config
) -> None:
    from backend.modules.ontology.rules.authorship import (
        OperationalRuleValidationError,
        write_operational_rule,
    )

    _types(db_session, project)
    operation = _vendor_action(db_session, project, admin_user, _HOLD_EFFECTS[:1])

    with pytest.raises(OperationalRuleValidationError, match="'vendor' has no states"):
        write_operational_rule(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=admin_user.id,
            values={
                "operation_type_id": str(operation.id),
                "name": "Hold stale vendors",
                "trigger_kind": trigger_kind,
                "trigger_config": trigger_config,
            },
        )


def test_a_rule_on_a_vendor_can_watch_a_property(
    db_session: Session, project: Project, admin_user
) -> None:
    from backend.modules.ontology.rules.authorship import write_operational_rule

    _types(db_session, project)
    operation = _vendor_action(db_session, project, admin_user, _HOLD_EFFECTS[:1])

    rule = write_operational_rule(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=admin_user.id,
        values={
            "operation_type_id": str(operation.id),
            "name": "Hold flagged vendors",
            "trigger_kind": "property_changed",
            "trigger_config": {"property": "status_note"},
        },
    )

    assert rule.entity_type == "vendor"


def test_the_validation_report_accepts_a_stateless_world_action_only(project: Project) -> None:
    from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
    from backend.modules.ontology.validation_report import _operation_type_issues

    vendor = EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="vendor",
        display_name="Vendor",
        stratum=STRATUM_WORLD,
        operational_config={},
    )

    def action(name: str, **fields: Any) -> OntologyOperationTypeDefinition:
        return OntologyOperationTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name,
            target_entity_type="vendor",
            **fields,
        )

    issues = _operation_type_issues(
        [
            action("hold_vendor", effect_schema={"version": 1, "effects": _HOLD_EFFECTS}),
            action("close_vendor", resulting_state="closed"),
            action(
                "block_vendor",
                effect_schema={
                    "version": 1,
                    "effects": [{"kind": "update_entity_state", "state": "blocked"}],
                },
            ),
        ],
        {"vendor": vendor},
    )

    assert [(issue["subject"], issue["code"]) for issue in issues] == [
        ("close_vendor", "operation_world_target_states"),
        ("block_vendor", "operation_world_target_states"),
    ]
