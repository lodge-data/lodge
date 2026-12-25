"""Table rows retain independent scope clauses and literal column names."""

import uuid

import pytest
from pydantic import ValidationError

from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.modules.permissions.data_access.table_row_rules import evaluate_table_row_rule
from backend.modules.permissions.data_access.tuples import PrincipalGrants


def test_row_clauses_do_not_flatten_same_dimension_alternatives():
    dimension, first, second, table = (uuid.uuid4() for _ in range(4))
    rule = ClassificationRule.model_validate(
        {
            "target": "table_rows",
            "table_id": str(table),
            "selector": {"asset_kinds": ["datatable"]},
            "scopes": [
                {"dimension_id": str(dimension), "values": {"source": "field", "path": [name]}}
                for name in ("department.name", "other")
            ],
        }
    )
    result = evaluate_table_row_rule(
        rule,
        [{"department.name": "first", "other": "second"}],
        lambda wanted: {
            d: frozenset({"first": first, "second": second}[value] for value in values)
            for d, values in wanted.items()
        },
    )[0]
    assert not PrincipalGrants(keys=frozenset({first})).permits(result)
    assert PrincipalGrants(keys=frozenset({first, second})).permits(result)


def test_row_rule_cannot_implicitly_change_record_or_column_policy():
    with pytest.raises(ValidationError):
        ClassificationRule.model_validate(
            {
                "target": "table_rows",
                "selector": {"asset_kinds": ["entity"]},
                "markings": [str(uuid.uuid4())],
            }
        )


@pytest.mark.parametrize("operation", ["read", "write", "export", "embed", "agent", "aggregate"])
def test_row_evaluation_preserves_a_rule_restricted_to_one_operation(operation):
    dimension, key, table = (uuid.uuid4() for _ in range(3))
    rule = ClassificationRule.model_validate(
        {
            "target": "table_rows",
            "table_id": str(table),
            "operations": [operation],
            "selector": {"asset_kinds": ["datatable"]},
            "scopes": [
                {
                    "dimension_id": str(dimension),
                    "values": {"source": "constant", "values": ["classified"]},
                }
            ],
        }
    )
    requirement = evaluate_table_row_rule(
        rule, [{"score": 12}], lambda _: {dimension: frozenset({key})}
    )[0]
    assert not requirement.is_open
    assert not PrincipalGrants().permits(requirement)
    assert PrincipalGrants(keys=frozenset({key})).permits(requirement)
