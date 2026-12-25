"""Identity scopes distinguish every required subject from alternative matches."""

import uuid

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.evaluation import TraversalBudget, classify_record
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.modules.permissions.data_access.tuples import PrincipalGrants

DIMENSION, FIRST, SECOND = (uuid.uuid4() for _ in range(3))


def _evaluate(values, *, match, namespace=None):
    rule = ClassificationRule.model_validate(
        {
            "selector": {"asset_kinds": ["entity"]},
            "scopes": [
                {
                    "dimension_id": DIMENSION,
                    "match": match,
                    "values": {
                        "source": "field",
                        "path": ["properties", "subjects"],
                        "identity_namespace": namespace,
                    },
                }
            ],
        }
    )
    keys = {"first": FIRST, "second": SECOND}
    return classify_record(
        [rule],
        AssetKind.ENTITY,
        {"properties": {"subjects": values}},
        resolve_keys=lambda wanted: {
            dimension: frozenset(keys[value] for value in names if value in keys)
            for dimension, names in wanted.items()
        },
        related=lambda *_: (),
        budget=TraversalBudget(100),
    ).record


def test_every_subject_is_required_and_an_empty_subject_set_never_opens():
    requirement = _evaluate(["first", "second"], match="all")
    assert not PrincipalGrants(keys=frozenset({FIRST})).permits(requirement)
    assert PrincipalGrants(keys=frozenset({FIRST, SECOND})).permits(requirement)
    assert not PrincipalGrants(dimensions=frozenset({DIMENSION})).permits(
        _evaluate([], match="all")
    )


def test_alternative_subject_matches_keep_their_existing_any_semantics():
    requirement = _evaluate(["first", "second"], match="any")
    assert PrincipalGrants(keys=frozenset({FIRST})).permits(requirement)
    assert not PrincipalGrants().permits(requirement)


def test_identity_normalization_is_the_same_as_verified_subject_bindings():
    requirement = _evaluate(["  FIRST ", "Second"], match="all", namespace="employee_id")
    assert not PrincipalGrants(keys=frozenset({FIRST})).permits(requirement)
    assert PrincipalGrants(keys=frozenset({FIRST, SECOND})).permits(requirement)


def test_invalid_normalized_identities_remain_closed():
    requirement = _evaluate(["invalid-orcid"], match="all", namespace="orcid")
    assert not PrincipalGrants(dimensions=frozenset({DIMENSION})).permits(requirement)
