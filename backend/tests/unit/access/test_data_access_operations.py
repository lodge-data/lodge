"""A disclosure-only rule cannot change an ordinary read's access requirements."""

import uuid

import pytest
from pydantic import ValidationError

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.evaluation import TraversalBudget, classify_record
from backend.modules.permissions.data_access.rule_store import definition_of, parse_rule
from backend.modules.permissions.data_access.rules import ALL_OPERATIONS, ClassificationRule


def _rule(operations):
    return ClassificationRule.model_validate(
        {
            "selector": {"asset_kinds": ["entity"]},
            "markings": [uuid.uuid4()],
            "operations": operations,
        }
    )


def _result(rule, operation):
    return classify_record(
        [rule],
        AssetKind.ENTITY,
        {"id": uuid.uuid4()},
        resolve_keys=lambda _: {},
        related=lambda *_: (),
        budget=TraversalBudget(100),
        operation=operation,
    )


def test_operations_are_preserved_canonically_and_default_to_all():
    rule = _rule(["export", "agent"])
    assert definition_of(rule)["operations"] == ["agent", "export"]
    assert parse_rule(definition_of(rule)) == rule
    legacy = definition_of(rule)
    del legacy["operations"]
    assert parse_rule(legacy).operations == ALL_OPERATIONS


@pytest.mark.parametrize("operations", [[], ["unknown"], [None]])
def test_an_unenforced_operation_cannot_be_configured(operations):
    with pytest.raises(ValidationError):
        _rule(operations)


def test_read_export_and_agent_have_independent_effects():
    rule = _rule(["export"])
    assert _result(rule, "read").record.is_open
    assert _result(rule, "agent").record.is_open
    assert _result(rule, "export").record.markings == rule.markings
    assert _result(rule, None).record.markings == rule.markings
