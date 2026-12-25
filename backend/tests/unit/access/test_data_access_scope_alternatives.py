"""Alternative complete scopes preserve their authorization truth table."""

import itertools
import uuid

import pytest

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.evaluation import TraversalBudget, classify_record
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.modules.permissions.data_access.scope_alternatives import alternative_clauses
from backend.modules.permissions.data_access.tuples import PrincipalGrants


def test_alternative_scopes_match_every_combination_without_partial_access():
    dimension = uuid.uuid4()
    keys = {
        name: uuid.uuid4() for name in ("role-a", "subject-a", "subject-a2", "role-b", "subject-b")
    }
    rule = ClassificationRule.model_validate(
        {
            "selector": {"asset_kinds": ["entity"]},
            "scopes": [
                {
                    "dimension_id": dimension,
                    "values": {
                        "source": "alternatives",
                        "any_of": [
                            {
                                "all_of": [
                                    {
                                        "source": "constant",
                                        "values": ["role-a", "subject-a", "subject-a2"],
                                    }
                                ]
                            },
                            {"all_of": [{"source": "constant", "values": ["role-b", "subject-b"]}]},
                        ],
                    },
                }
            ],
        }
    )
    requirement = classify_record(
        [rule],
        AssetKind.ENTITY,
        {},
        resolve_keys=lambda wanted: {
            d: frozenset(keys[v] for v in values) for d, values in wanted.items()
        },
        related=lambda *_: (),
        budget=TraversalBudget(100),
    ).record
    for bits in itertools.product((False, True), repeat=len(keys)):
        held = {name for name, present in zip(keys, bits, strict=True) if present}
        expected = {"role-a", "subject-a", "subject-a2"} <= held or {"role-b", "subject-b"} <= held
        assert (
            PrincipalGrants(keys=frozenset(keys[name] for name in held)).permits(requirement)
            == expected
        )


def test_no_complete_alternative_fails_closed_and_common_requirements_are_not_lost():
    first, second = uuid.uuid4(), uuid.uuid4()
    assert alternative_clauses([], TraversalBudget(100)) == frozenset({frozenset()})
    clauses = alternative_clauses(
        [frozenset({first}), frozenset({first, second})], TraversalBudget(100)
    )
    assert clauses == frozenset({frozenset({first})})
    assert alternative_clauses([frozenset(), frozenset({first})], TraversalBudget(100)) == clauses


def test_exceeding_the_budget_raises_instead_of_returning_partial_clauses():
    keys = [uuid.uuid4() for _ in range(4)]
    with pytest.raises(ValueError, match="evaluation budget"):
        alternative_clauses([frozenset(keys[:2]), frozenset(keys[2:])], TraversalBudget(1))


def _any_option_rule(dimension: uuid.UUID) -> ClassificationRule:
    return ClassificationRule.model_validate(
        {
            "selector": {"asset_kinds": ["entity"]},
            "scopes": [
                {
                    "dimension_id": dimension,
                    "values": {
                        "source": "alternatives",
                        "any_of": [
                            {
                                "match": "any",
                                "all_of": [
                                    {"source": "field", "path": ["properties", "athletes"]},
                                    {"source": "field", "path": ["properties", "vertical"]},
                                ],
                            },
                            {"all_of": [{"source": "constant", "values": ["finance"]}]},
                        ],
                    },
                }
            ],
        }
    )


def _classify(rule: ClassificationRule, record: dict, keys: dict[str, uuid.UUID]):
    return classify_record(
        [rule],
        AssetKind.ENTITY,
        record,
        resolve_keys=lambda wanted: {
            d: frozenset(keys[v] for v in values if v in keys) for d, values in wanted.items()
        },
        related=lambda *_: (),
        budget=TraversalBudget(100),
    ).record


def test_an_any_option_accepts_any_one_of_its_keys():
    dimension = uuid.uuid4()
    keys = {name: uuid.uuid4() for name in ("a1", "a2", "a3", "vertical:volleyball", "finance")}
    record = {"properties": {"athletes": ["a1", "a2", "a3"], "vertical": "vertical:volleyball"}}
    requirement = _classify(_any_option_rule(dimension), record, keys)
    for name in keys:
        assert PrincipalGrants(keys=frozenset({keys[name]})).permits(requirement), name
    assert not PrincipalGrants(keys=frozenset({uuid.uuid4()})).permits(requirement)


def test_an_any_option_with_no_keys_leaves_the_other_alternatives_in_force():
    dimension = uuid.uuid4()
    keys = {name: uuid.uuid4() for name in ("a1", "finance")}
    requirement = _classify(_any_option_rule(dimension), {"properties": {}}, keys)
    assert PrincipalGrants(keys=frozenset({keys["finance"]})).permits(requirement)
    assert not PrincipalGrants(keys=frozenset({keys["a1"]})).permits(requirement)


def test_an_all_option_still_requires_every_value_of_a_multi_valued_source():
    dimension = uuid.uuid4()
    keys = {name: uuid.uuid4() for name in ("a1", "a2")}
    rule = ClassificationRule.model_validate(
        {
            "selector": {"asset_kinds": ["entity"]},
            "scopes": [
                {
                    "dimension_id": dimension,
                    "values": {
                        "source": "alternatives",
                        "any_of": [
                            {"all_of": [{"source": "field", "path": ["properties", "athletes"]}]}
                        ],
                    },
                }
            ],
        }
    )
    requirement = _classify(rule, {"properties": {"athletes": ["a1", "a2"]}}, keys)
    assert not PrincipalGrants(keys=frozenset({keys["a1"]})).permits(requirement)
    assert PrincipalGrants(keys=frozenset(keys.values())).permits(requirement)
