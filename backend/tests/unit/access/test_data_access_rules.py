"""Rule configuration narrows the intended records and verified principals."""

import uuid

import pytest
from pydantic import ValidationError

from backend.core.authz.capabilities import Capability
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.evaluation import (
    PrincipalFacts,
    TraversalBudget,
    classify_record,
    evaluate_grant_rule,
    predicate_matches,
)
from backend.modules.permissions.data_access.rules import (
    ClassificationRule,
    FieldPredicate,
    GrantRule,
    PrincipalSelector,
)
from backend.modules.permissions.data_access.tuples import PrincipalGrants

DIMENSION, FIRST, SECOND, MARKING = (uuid.uuid4() for _ in range(4))


def _resolve(requests):
    values = {"first": FIRST, "second": SECOND}
    return {
        dimension: frozenset(values[v] for v in requested if v in values)
        for dimension, requested in requests.items()
    }


def _classification(expression, **kwargs):
    return ClassificationRule.model_validate(
        {
            "selector": {"asset_kinds": ["entity"], "entity_types": ["Person"]},
            "scopes": [{"dimension_id": DIMENSION, "values": expression}],
            **kwargs,
        }
    )


def _classify(rules, record):
    return classify_record(
        rules,
        AssetKind.ENTITY,
        {"entity_type": "Person", **record},
        resolve_keys=_resolve,
        related=lambda *_: (),
        budget=TraversalBudget(100),
    )


def test_independent_rules_stay_conjunctive_and_field_markings_do_not_hide_the_record():
    rules = [
        _classification({"source": "constant", "values": ["first"]}),
        _classification({"source": "constant", "values": ["second"]}),
        ClassificationRule.model_validate(
            {
                "selector": {"asset_kinds": ["entity"]},
                "markings": [MARKING],
                "properties": ["private_notes"],
            }
        ),
    ]
    result = _classify(rules, {})
    assert not PrincipalGrants(keys=frozenset({FIRST})).permits(result.record)
    assert PrincipalGrants(keys=frozenset({FIRST, SECOND})).permits(result.record)
    assert not PrincipalGrants().permits(result.properties["private_notes"])
    assert PrincipalGrants(clearances=frozenset({MARKING})).permits(
        result.properties["private_notes"]
    )


@pytest.mark.parametrize("record", [{}, {"department": None}, {"department": ["first", {}]}])
def test_missing_or_malformed_classification_values_fail_closed(record):
    rule = _classification({"source": "field", "path": ["department"]})
    result = _classify([rule], record)
    assert not PrincipalGrants(dimensions=frozenset({DIMENSION})).permits(result.record)


def test_claim_keys_come_only_from_verified_identity_facts():
    rule = GrantRule.model_validate(
        {
            "selector": {"source": "claim"},
            "scopes": [
                {"dimension_id": DIMENSION, "values": {"source": "claim", "path": ["department"]}}
            ],
        }
    )

    def evaluate(claims):
        return evaluate_grant_rule(
            rule,
            PrincipalFacts("user", "reader", verified_claims=claims),
            resolve_keys=_resolve,
            related=lambda *_: (),
            budget=TraversalBudget(100),
        )

    assert not evaluate({}).keys
    assert evaluate({"department": "first"}).keys == {FIRST}
    with pytest.raises(ValidationError, match="explicit claim condition"):
        GrantRule.model_validate({"selector": {"source": "claim"}, "clearances": [MARKING]})


def test_linked_record_paths_are_bounded_and_never_return_partial_grants():
    rule = GrantRule.model_validate(
        {
            "selector": {"source": "linked_entity"},
            "scopes": [
                {
                    "dimension_id": DIMENSION,
                    "values": {
                        "source": "related",
                        "path": [{"relationship_type": "parent_of", "direction": "outgoing"}],
                        "value": {"source": "field", "path": ["key"]},
                    },
                }
            ],
        }
    )
    linked = {"asset_kind": "entity", "id": str(uuid.uuid4())}
    child = {"asset_kind": "entity", "id": str(uuid.uuid4()), "key": "first"}

    def related(records, step):
        assert records == (linked,)
        assert step.relationship_type == "parent_of"
        return [child, child]

    facts = PrincipalFacts("user", "parent", linked_records=(linked,))
    assert evaluate_grant_rule(
        rule, facts, resolve_keys=_resolve, related=related, budget=TraversalBudget(2)
    ).keys == {FIRST}
    with pytest.raises(ValueError, match="evaluation budget"):
        evaluate_grant_rule(
            rule, facts, resolve_keys=_resolve, related=related, budget=TraversalBudget(1)
        )


def test_predicates_distinguish_booleans_from_numbers_and_recognize_present_objects():
    yes = FieldPredicate(path=("active",), operator="equals", values=(True,))
    assert predicate_matches({"active": True}, yes)
    assert not predicate_matches({"active": 1}, yes)
    present = FieldPredicate(path=("metadata",), operator="exists")
    assert predicate_matches({"metadata": {}}, present)
    assert not predicate_matches({}, present)


def test_capability_conditions_use_current_authority_and_project_role_scope():
    role = uuid.uuid4()
    rule = GrantRule(
        selector=PrincipalSelector(
            source="role",
            selector_id=role,
            role_scope="project",
            required_capability=Capability.ONTOLOGY_DATA_READ,
        ),
        clearances=frozenset({MARKING}),
    )

    def evaluate(**facts):
        return evaluate_grant_rule(
            rule,
            PrincipalFacts("user", "reader", **facts),
            resolve_keys=_resolve,
            related=lambda *_: (),
            budget=TraversalBudget(10),
        )

    assert not evaluate(
        roles=frozenset({role}), capabilities=frozenset({Capability.ONTOLOGY_DATA_READ})
    ).clearances
    assert not evaluate(
        project_roles=frozenset({role}),
        verified_claims={"capabilities": [Capability.ONTOLOGY_DATA_READ]},
    ).clearances
    assert evaluate(
        project_roles=frozenset({role}), capabilities=frozenset({Capability.ONTOLOGY_DATA_READ})
    ).clearances == {MARKING}


@pytest.mark.parametrize(
    "selector",
    [
        {"source": "capability"},
        {"source": "capability", "required_capability": "invented.capability"},
        {"source": "capability", "required_capability": "marking.authority.manage"},
        {"source": "group", "selector_id": str(uuid.uuid4()), "role_scope": "project"},
    ],
)
def test_grant_authority_selector_rejects_invalid_or_tenant_capabilities(selector):
    with pytest.raises(ValidationError):
        PrincipalSelector.model_validate(selector)
