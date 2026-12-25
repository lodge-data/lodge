"""Persisted record identifiers select exact decisions without trusting content."""

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.operation_requirements import denied_operations
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.tests.integration.access.test_access_classification_admission import _grant
from backend.tests.integration.access.test_access_rules_engine import _actor, _run, _visible
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize("operation", ["read", "export"])
@pytest.mark.parametrize("operator", ["equals", "not_in"])
@pytest.mark.parametrize(
    "dynamic,mutable_condition",
    [(False, False), (True, False), (False, True)],
    ids=["constant", "field_value", "false_predicate"],
)
def test_identifier_selection_does_not_hold_unselected_records(
    engine, owner_engine, access_fixture, operation, operator, dynamic, mutable_condition
):
    f = access_fixture
    with Session(owner_engine) as session:
        people = [
            Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="person",
                canonical_name=name,
                properties={"team": "first"},
            )
            for name in ("Selected", "Unselected")
        ]
        session.add_all(people)
        session.flush()
        selected, unselected = [person.id for person in people]
        conditions = [
            {
                "path": ["id"],
                "operator": operator,
                "values": [str(selected if operator == "equals" else unselected)],
            }
        ]
        if mutable_condition:
            conditions.append(
                {"path": ["properties", "team"], "operator": "equals", "values": ["second"]}
            )
        stored = create_rule(
            session,
            f.project,
            _actor(f),
            name="Exact saved decision",
            rule=ClassificationRule.model_validate(
                {
                    "selector": {
                        "asset_kinds": ["entity"],
                        "entity_types": ["person"],
                        "conditions": conditions,
                    },
                    "operations": [operation],
                    "scopes": [
                        {
                            "dimension_id": f.dimension,
                            "values": {"source": "field", "path": ["properties", "team"]}
                            if dynamic
                            else {"source": "constant", "values": ["first"]},
                        }
                    ],
                }
            ),
        )
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        held = set(
            session.scalars(
                text(
                    "SELECT target_id FROM lodge_private.access_record_holds "
                    "WHERE project_id=:p AND rule_id=:r"
                ),
                {"p": f.project, "r": stored.id},
            )
        )
        assert held == ({selected} if dynamic or mutable_condition else set())
        assert not session.scalar(
            text("SELECT count(*) FROM access_input_approvals WHERE rule_id=:r"),
            {"r": stored.id},
        ), "an exact configured identifier must not invent a human input approval"
        _grant(session, f, f.first)
        session.commit()
    if operation == "read":
        assert _visible(engine, f) == (
            {"Unselected"} if dynamic or mutable_condition else {"Selected", "Unselected"}
        )
    else:
        assert _visible(engine, f) == {"Selected", "Unselected"}
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            denied = denied_operations(
                session, f.project, AssetKind.ENTITY, [selected, unselected], "export"
            )
        assert set(denied) == ({selected} if dynamic or mutable_condition else set())
